"""
Azure-specific analyzer.

Findings + recommendations are derived from Azure Cost Management exports.
Identifies common Azure waste patterns (idle Public IPs, Standard HDD overspend,
Log Analytics retention, on-demand VMs without RIs/Savings Plans) and emits
service-level alternatives ranked by ROI.
"""
from __future__ import annotations
import re
from collections import defaultdict
from typing import Iterable

from sqlalchemy.orm import Session
from .models import Invoice, LineItem, Finding, Recommendation


# ----- Azure service alternatives KB ----------------------------------------

AZURE_ALTERNATIVES: dict[str, list[dict]] = {
    "Azure Virtual Machines": [
        {
            "title": "Adopt Azure Savings Plan for Compute (1-yr)",
            "description": "Savings Plans cover any VM family/region with up to 28% off pay-as-you-go. No upfront commitment; flexible across families unlike Reserved Instances.",
            "pct": 0.27, "effort": "low", "confidence": "high",
        },
        {
            "title": "Migrate D/E v3/v4 → Dasv5/Easv5 (AMD EPYC)",
            "description": "AMD-based v5 series is ~10–15% cheaper than equivalent Intel D/E v4 with comparable or better perf for general-purpose workloads.",
            "pct": 0.12, "effort": "medium", "confidence": "high",
        },
        {
            "title": "Apply Azure Hybrid Benefit to Windows + SQL VMs",
            "description": "If you have Software Assurance, AHB removes Windows licensing from VM pricing — saves ~40% on Windows VMs and up to 55% on SQL Server VMs.",
            "pct": 0.40, "effort": "low", "confidence": "medium",
        },
        {
            "title": "Run dev/test + batch on Azure Spot VMs",
            "description": "Spot pricing is 60–90% off pay-as-you-go for interruptible workloads (CI runners, batch processing, AKS spot node pools).",
            "pct": 0.60, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Auto-shutdown non-prod VMs outside business hours",
            "description": "Azure Automation or DevTest Labs can stop non-prod VMs nights and weekends — typical savings 60–70% on dev/test compute.",
            "pct": 0.65, "effort": "low", "confidence": "medium",
        },
    ],
    "Azure Storage": [
        {
            "title": "Lifecycle blobs to Cool / Archive tiers",
            "description": "Cool tier is ~50% cheaper than Hot for data accessed < monthly; Archive is ~95% cheaper for data accessed < yearly. Apply lifecycle management policies on log/backup containers.",
            "pct": 0.45, "effort": "low", "confidence": "high",
        },
        {
            "title": "Switch backups to Reserved Capacity (1-yr)",
            "description": "Reserved capacity for blob and ADLS storage saves up to 38% over pay-as-you-go for steady-state storage.",
            "pct": 0.30, "effort": "low", "confidence": "high",
        },
        {
            "title": "Standard SSD instead of Premium SSD where IOPS ≤ 6000",
            "description": "Premium SSD is overprovisioned for many workloads. Standard SSD is ~50% cheaper at sufficient performance for general OS disks.",
            "pct": 0.40, "effort": "medium", "confidence": "medium",
        },
    ],
    "Azure SQL Database": [
        {
            "title": "Move dev/test to Serverless tier with auto-pause",
            "description": "Serverless billing pauses compute when idle and bills per-second when active. Excellent fit for non-prod (60–80% savings) and bursty internal apps.",
            "pct": 0.60, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Reserved Capacity for vCore steady-state databases",
            "description": "Up to 33% off vCore-based Azure SQL with 1-yr commitment. Apply Azure Hybrid Benefit on top for ~55% combined.",
            "pct": 0.33, "effort": "low", "confidence": "high",
        },
        {
            "title": "Right-size DTU/vCore allocation",
            "description": "Most production DBs are over-provisioned by 30–50%. Use Azure Advisor recommendations or Query Performance Insight to right-size.",
            "pct": 0.25, "effort": "medium", "confidence": "medium",
        },
    ],
    "Azure Cosmos DB": [
        {
            "title": "Switch to autoscale / serverless for spiky workloads",
            "description": "Provisioned throughput at < 70% utilisation costs more than autoscale. Serverless suits dev/test and < 1M RU/s steady throughput.",
            "pct": 0.30, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Reserved Capacity (1-yr) for production",
            "description": "Up to 65% savings on baseline RU/s for stable workloads. Combine with autoscale for the burst tier.",
            "pct": 0.40, "effort": "low", "confidence": "high",
        },
    ],
    "Azure Kubernetes Service": [
        {
            "title": "AKS Spot node pool for stateless workloads",
            "description": "Run non-critical/system pods on a Spot node pool with eviction tolerance. Typical savings 60–80% on AKS compute.",
            "pct": 0.55, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Cluster Autoscaler + KEDA right-sizing",
            "description": "AKS clusters are commonly over-provisioned. KEDA scales pods on actual demand and CA right-sizes the node pool — combined 30–40% reduction.",
            "pct": 0.30, "effort": "medium", "confidence": "medium",
        },
    ],
    "Azure Application Gateway": [
        {
            "title": "Consolidate App Gateways across environments",
            "description": "Each App Gateway has fixed gateway-hour cost. Consolidate non-prod environments behind one Gateway with multi-site listeners.",
            "pct": 0.35, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Switch to Azure Front Door for global L7",
            "description": "For multi-region apps, Front Door (Standard/Premium) is more efficient than per-region App Gateway + Traffic Manager.",
            "pct": 0.25, "effort": "high", "confidence": "low",
        },
    ],
    "Azure Bandwidth": [
        {
            "title": "Front public egress with Azure Front Door / CDN",
            "description": "Front Door egress to internet is cheaper at scale and offers free origin pulls. Pays back from the first TB/month.",
            "pct": 0.30, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Eliminate cross-region replication for non-prod",
            "description": "Cross-region bandwidth (zone-redundant or geo-replicated) doubles cost. Use locally-redundant tier for non-prod.",
            "pct": 0.40, "effort": "low", "confidence": "medium",
        },
    ],
    "Azure Log Analytics": [
        {
            "title": "Cap retention to 30 days; archive cold logs to ADLS",
            "description": "Default Log Analytics retention is 31 days but legacy workspaces often default to 90+. Set 30/90-day retention per table; archive to ADLS for compliance.",
            "pct": 0.45, "effort": "low", "confidence": "high",
        },
        {
            "title": "Switch verbose tables to Basic Logs",
            "description": "Basic Logs ingestion is ~80% cheaper than Analytics Logs. Suitable for ad-hoc query / forensic data not used in dashboards or alerts.",
            "pct": 0.50, "effort": "medium", "confidence": "medium",
        },
    ],
    "Azure App Service": [
        {
            "title": "Reserved Instances for App Service Plans",
            "description": "App Service Premium v3 plans support 1-yr / 3-yr RIs at up to 35% / 55% savings.",
            "pct": 0.30, "effort": "low", "confidence": "high",
        },
        {
            "title": "Consolidate small plans onto a shared Premium v3",
            "description": "Sub-utilised Standard tier plans cost more in aggregate than a single right-sized Premium v3 with multiple slot deployments.",
            "pct": 0.25, "effort": "medium", "confidence": "medium",
        },
    ],
    "Azure Cache for Redis": [
        {
            "title": "Reserved Capacity for production Redis",
            "description": "1-yr Reserved Capacity saves up to 55% on Premium tier Redis caches with stable size.",
            "pct": 0.40, "effort": "low", "confidence": "high",
        },
    ],
    "Azure Public IP": [
        {
            "title": "Audit and release unattached Public IPs",
            "description": "Standard SKU Public IPs cost ~$3.65/month each. Most Azure accounts have 10–30% IPs detached from any resource — release them.",
            "pct": 0.50, "effort": "low", "confidence": "high",
        },
    ],
    "Azure NAT Gateway": [
        {
            "title": "Use Service Endpoints for in-region Azure traffic",
            "description": "Storage / SQL / Key Vault traffic from VNets routes through NAT Gateway by default and incurs data charges. Service Endpoints are free and bypass NAT.",
            "pct": 0.40, "effort": "low", "confidence": "high",
        },
    ],
}

# Family migrations — current → recommended, savings %, note
AZURE_VM_REPLACEMENTS = [
    ("D2 v3",   "Dasv5",  0.15, "AMD EPYC v5 series — 12–15% cheaper than Intel v3 for general-purpose workloads."),
    ("D4 v3",   "Dasv5",  0.15, "AMD EPYC v5 series."),
    ("D2s v3",  "Dasv5",  0.15, "AMD EPYC v5 series — drop-in for D2s v3."),
    ("D4s v3",  "Dasv5",  0.15, "AMD EPYC v5 series."),
    ("E4 v3",   "Easv5",  0.15, "AMD EPYC memory-optimized v5."),
    ("E4s v3",  "Easv5",  0.15, "AMD EPYC memory-optimized v5."),
    ("F2 v2",   "Fasv6",  0.20, "AMD compute-optimized — 20% cheaper at higher clock."),
]


def _spend_by(items: Iterable[LineItem], key) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for it in items:
        k = key(it)
        if k:
            out[k] += it.cost or 0.0
    return out


def _months_in_period(invoice: Invoice) -> float:
    if invoice.period_start and invoice.period_end:
        days = max(1, (invoice.period_end - invoice.period_start).days + 1)
        return max(1.0, days / 30.0)
    return 1.0


def analyze_azure(db: Session, invoice: Invoice):
    items = list(invoice.line_items)
    months = _months_in_period(invoice)
    by_service = _spend_by(items, lambda it: it.service)
    monthly_total = sum(by_service.values()) / months if months > 0 else 0

    findings: list[Finding] = []
    recs: list[Recommendation] = []

    # 1. Concentration
    if by_service:
        top, top_cost = max(by_service.items(), key=lambda kv: kv[1])
        share = top_cost / sum(by_service.values())
        if share >= 0.50:
            findings.append(Finding(
                severity="medium" if share < 0.7 else "high",
                category="concentration",
                title=f"{top} accounts for {share*100:.0f}% of spend",
                description=(
                    f"A single service dominating the bill makes Azure cost variance "
                    f"highly sensitive to changes in {top}. Prioritise commitment "
                    f"discounts and right-sizing on this service first."
                ),
                evidence=f"{top}: ${top_cost:,.2f} of ${sum(by_service.values()):,.2f}",
                est_monthly_savings=0.0,
            ))

    # 2. Standard HDD usage (cheap, but signals legacy disks; usually means SSD migration delivers perf, not cost)
    # Inverse: Premium SSD overspend on OS disks
    premium_ssd = sum(it.cost for it in items
                      if it.usage_type and "Premium SSD" in it.usage_type)
    monthly_premium = premium_ssd / months if months > 0 else 0
    if monthly_premium >= 100:
        findings.append(Finding(
            severity="low",
            category="waste",
            title="Premium SSD spend may be over-provisioned",
            description=(
                "Premium SSD pricing is 2× Standard SSD. Most OS disks and lower-tier "
                "data disks operate well under Premium IOPS thresholds. Audit by P-tier."
            ),
            evidence=f"Premium SSD: ${monthly_premium:,.0f}/month",
            est_monthly_savings=monthly_premium * 0.30,
        ))

    # 3. VM family migrations
    vm_by_family: dict[str, float] = defaultdict(float)
    for it in items:
        if it.service == "Azure Virtual Machines" and (it.usage_type or it.instance_type):
            text = f"{it.usage_type} {it.instance_type}".strip()
            for current, _, _, _ in AZURE_VM_REPLACEMENTS:
                if current.lower() in text.lower():
                    vm_by_family[current] += it.cost or 0
                    break
    for current, recommended, pct, note in AZURE_VM_REPLACEMENTS:
        spend = vm_by_family.get(current, 0) / months
        if spend >= 50:
            recs.append(Recommendation(
                service="Azure Virtual Machines",
                kind="rightsize",
                title=f"Migrate {current} VMs → {recommended}",
                description=note,
                current_monthly=spend,
                projected_monthly=spend * (1 - pct),
                est_monthly_savings=spend * pct,
                confidence="high",
                effort="medium",
            ))

    # 4. On-demand VM coverage gap
    vm_total = by_service.get("Azure Virtual Machines", 0)
    monthly_vm = vm_total / months if months > 0 else 0
    if monthly_vm >= 200:
        # Heuristic: assume most accounts < 30% covered without explicit Reservation column
        ondemand_share = 0.7  # placeholder; real CUR has PricingModel column
        for it in items:
            if it.service == "Azure Virtual Machines" and (it.line_item_type or "").lower() in ("reservation", "savingsplan"):
                ondemand_share = max(0, ondemand_share - 0.4)
                break
        if ondemand_share >= 0.5:
            savings = monthly_vm * 0.27
            findings.append(Finding(
                severity="high",
                category="coverage",
                title="Low Reservation / Savings Plan coverage on VMs",
                description=(
                    "Most VM hours appear to be pay-as-you-go. A 1-year Azure Compute "
                    "Savings Plan covers any VM family/region with ~27% savings — "
                    "lower commitment risk than Reserved Instances."
                ),
                evidence=f"VM run-rate: ${monthly_vm:,.0f}/month",
                est_monthly_savings=savings,
            ))
            recs.append(Recommendation(
                service="Azure Virtual Machines",
                kind="commitment",
                title="Buy 1-yr Azure Compute Savings Plan",
                description="Size at 70–80% of trailing-30d baseline. Flexible across VM families, regions, and OS.",
                current_monthly=monthly_vm,
                projected_monthly=monthly_vm * 0.73,
                est_monthly_savings=savings,
                confidence="high",
                effort="low",
            ))

    # 5. Public IP waste
    pip = by_service.get("Azure Public IP", 0)
    monthly_pip = pip / months if months > 0 else 0
    if monthly_pip >= 30:
        findings.append(Finding(
            severity="low",
            category="waste",
            title="Public IP spend likely contains unattached addresses",
            description=(
                "Standard SKU Public IPs cost ~$3.65/month each whether attached or not. "
                "Run `az network public-ip list --query \"[?ipConfiguration==null]\"` to find detachables."
            ),
            evidence=f"Public IP spend: ${monthly_pip:,.0f}/month",
            est_monthly_savings=monthly_pip * 0.4,
        ))

    # 6. Log Analytics retention
    la = by_service.get("Azure Log Analytics", 0)
    monthly_la = la / months if months > 0 else 0
    if monthly_la >= 50:
        findings.append(Finding(
            severity="medium",
            category="waste",
            title="Log Analytics ingestion / retention may be uncapped",
            description=(
                "Log Analytics bills both ingestion and retention. Default retention "
                "varies; reduce to 30 days, switch verbose tables to Basic Logs, "
                "and archive to ADLS for compliance retention."
            ),
            evidence=f"Log Analytics: ${monthly_la:,.0f}/month",
            est_monthly_savings=monthly_la * 0.45,
        ))

    # 7. Untagged spend
    untagged = sum(it.cost for it in items if not it.resource_id)
    total_cost = sum(it.cost for it in items)
    if total_cost > 0 and untagged / total_cost > 0.5:
        findings.append(Finding(
            severity="low",
            category="tagging",
            title="More than half of spend lacks resource attribution",
            description=(
                "Apply Azure Policy to enforce tags (Environment, CostCenter, Owner) "
                "at resource group level. Without tagging, chargeback and waste detection are blocked."
            ),
            evidence=f"Untagged: ${untagged:,.0f} of ${total_cost:,.0f}",
            est_monthly_savings=0.0,
        ))

    # 8. Service alternatives KB
    for service, total in by_service.items():
        monthly = total / months if months > 0 else 0
        if service not in AZURE_ALTERNATIVES:
            continue
        if monthly < 100 and (monthly_total == 0 or monthly / monthly_total < 0.03):
            continue
        for alt in AZURE_ALTERNATIVES[service]:
            recs.append(Recommendation(
                service=service,
                kind="alternative",
                title=alt["title"],
                description=alt["description"],
                current_monthly=monthly,
                projected_monthly=monthly * (1 - alt["pct"]),
                est_monthly_savings=monthly * alt["pct"],
                confidence=alt["confidence"],
                effort=alt["effort"],
            ))

    return findings, recs
