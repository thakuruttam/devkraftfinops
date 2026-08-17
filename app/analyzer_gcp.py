"""
GCP-specific analyzer.

Findings + recommendations are derived from Cloud Billing exports. Identifies
common GCP waste patterns (Premium-tier networking, persistent disk pd-standard
overspend, BigQuery on-demand, low CUD coverage) and emits service-level
alternatives ranked by ROI.
"""
from __future__ import annotations
from collections import defaultdict
from typing import Iterable

from sqlalchemy.orm import Session
from .models import Invoice, LineItem, Finding, Recommendation


GCP_ALTERNATIVES: dict[str, list[dict]] = {
    "Compute Engine": [
        {
            "title": "1-year Committed Use Discount on baseline",
            "description": "1-yr CUDs save 25% on Compute Engine; 3-yr saves 52%. Resource-based CUDs lock to a region+machine type; spend-based CUDs are flexible across machines.",
            "pct": 0.25, "effort": "low", "confidence": "high",
        },
        {
            "title": "Migrate N1/N2 → T2D (AMD) or C3D",
            "description": "T2D / C3D AMD machine types deliver ~10–20% better price-performance than N1/N2 for general-purpose workloads. Drop-in for most stateless services.",
            "pct": 0.15, "effort": "medium", "confidence": "high",
        },
        {
            "title": "T2A (Arm Ampere) for stateless tier",
            "description": "T2A Arm-based VMs are ~20% cheaper than equivalent x86 N2. Validate compatibility (multi-arch container images, native ARM JVMs).",
            "pct": 0.20, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Spot VMs for batch / fault-tolerant workloads",
            "description": "Spot pricing is 60–91% off on-demand. Pair with Managed Instance Groups + autohealing for resilience.",
            "pct": 0.70, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Replace pd-standard with pd-balanced",
            "description": "pd-balanced has 3× the IOPS of pd-standard at ~2× the price — but on most workloads it lets you halve the disk size, netting cheaper at higher perf.",
            "pct": 0.20, "effort": "low", "confidence": "medium",
        },
    ],
    "Cloud Storage": [
        {
            "title": "Lifecycle policies: Standard → Nearline → Coldline → Archive",
            "description": "Storage class transitions on age cut storage cost up to 80%. Standard $0.020/GB → Coldline $0.004 → Archive $0.0012.",
            "pct": 0.45, "effort": "low", "confidence": "high",
        },
        {
            "title": "Autoclass for unpredictable access patterns",
            "description": "Autoclass auto-tiers objects between Standard/Nearline/Coldline/Archive based on observed access — no lifecycle config required.",
            "pct": 0.30, "effort": "low", "confidence": "medium",
        },
        {
            "title": "Multi-region → dual-region or single-region",
            "description": "Multi-region buckets cost ~20% more than dual-region. Use only for globally-served public content; internal data fits dual-region or single.",
            "pct": 0.20, "effort": "medium", "confidence": "medium",
        },
    ],
    "Cloud SQL": [
        {
            "title": "1-year Committed Use Discount on Cloud SQL",
            "description": "Cloud SQL CUDs save 25% (1-yr) or 52% (3-yr) on vCPU + memory pricing for Postgres / MySQL / SQL Server.",
            "pct": 0.25, "effort": "low", "confidence": "high",
        },
        {
            "title": "Auto-pause Cloud SQL Postgres for non-prod",
            "description": "Cloud SQL Enterprise Plus supports near-zero downtime starts/stops; pair with Cloud Scheduler to stop nightly.",
            "pct": 0.50, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Right-size storage IOPS — use HDD for cold replicas",
            "description": "SSD performance is rarely needed on read-replica or analytics replicas. HDD is ~6× cheaper per GB.",
            "pct": 0.20, "effort": "medium", "confidence": "medium",
        },
    ],
    "BigQuery": [
        {
            "title": "Switch from on-demand to slot reservations + autoscaling",
            "description": "Reserved slots (Editions) with autoscaling can be 30–50% cheaper for steady-state analytical workloads versus on-demand $6.25/TB scanned.",
            "pct": 0.35, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Long-term storage rate on cold tables",
            "description": "Tables not modified for 90 days drop to long-term storage rate (50% off) automatically — but only if you avoid touching the metadata. Audit ETL jobs for unintended timestamp updates.",
            "pct": 0.10, "effort": "low", "confidence": "high",
        },
        {
            "title": "Partitioning + clustering + materialized views",
            "description": "Most BigQuery cost comes from full-table scans. Partition by ingestion date, cluster by hot filter columns, and materialize frequent aggregates.",
            "pct": 0.40, "effort": "high", "confidence": "medium",
        },
    ],
    "Google Kubernetes Engine": [
        {
            "title": "GKE Autopilot for new workloads",
            "description": "Autopilot bills per-pod resource request, eliminating the wasted node capacity tax. Often 25–40% cheaper than Standard for sub-100-pod clusters.",
            "pct": 0.30, "effort": "high", "confidence": "medium",
        },
        {
            "title": "Spot node pools + Cluster Autoscaler",
            "description": "Mix Spot + on-demand pools with PodDisruptionBudgets to absorb pre-emption. Typical GKE compute savings 50–70%.",
            "pct": 0.55, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Vertical Pod Autoscaler in 'Off' (recommend) mode",
            "description": "VPA Recommender reports right-size targets without applying them. Apply manually after review — common 30–50% memory/CPU savings.",
            "pct": 0.30, "effort": "medium", "confidence": "medium",
        },
    ],
    "GCP Networking": [
        {
            "title": "Premium Tier → Standard Tier for non-critical egress",
            "description": "Premium Tier routes via Google's global backbone; Standard uses the public internet. For dev/test, internal APIs, or analytics egress, Standard is ~25% cheaper.",
            "pct": 0.25, "effort": "low", "confidence": "high",
        },
        {
            "title": "Front public traffic with Cloud CDN",
            "description": "Cloud CDN cache-hit egress is ~30% cheaper than direct GCE egress, plus origin-pull is free. Pays back from the first TB/month.",
            "pct": 0.30, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Use Private Google Access to avoid egress for Google APIs",
            "description": "Traffic from VPC to Google APIs (Storage, BigQuery) goes through Cloud NAT and incurs egress unless Private Google Access is enabled — free and instant.",
            "pct": 0.40, "effort": "low", "confidence": "high",
        },
    ],
    "Cloud Logging": [
        {
            "title": "Reduce default log retention (30/30/30)",
            "description": "Default logs retention is 30 days but a lot of accounts copy logs into multi-tier sinks costing 2–3× more. Audit log routers and retention.",
            "pct": 0.40, "effort": "low", "confidence": "high",
        },
        {
            "title": "Exclusion filters on debug-level routes",
            "description": "Exclusions are free; ingestion is $0.50/GiB. Drop debug, health-check, and CDN access logs at the router.",
            "pct": 0.45, "effort": "low", "confidence": "high",
        },
    ],
    "Cloud Monitoring": [
        {
            "title": "Drop unused custom metrics",
            "description": "Custom metrics are $0.30 per million data points. High-cardinality metrics (per-customer labels) drive most spend; consolidate or sample.",
            "pct": 0.35, "effort": "medium", "confidence": "medium",
        },
    ],
    "Memorystore for Redis": [
        {
            "title": "Reserved Capacity on production Redis",
            "description": "1-yr CUD on Memorystore saves up to 25%. Caches almost always run 24×7 — strong RI candidate.",
            "pct": 0.25, "effort": "low", "confidence": "high",
        },
    ],
    "Cloud Run": [
        {
            "title": "Switch to second-gen execution environment",
            "description": "Cloud Run gen2 has lower cold-start cost and ~10% lower per-vCPU pricing on equivalent workloads.",
            "pct": 0.10, "effort": "low", "confidence": "medium",
        },
    ],
    "Cloud Spanner": [
        {
            "title": "Right-size processing units (PU mode)",
            "description": "PU mode bills in 100-PU steps (vs 1000-PU node mode). Sub-1000 PU clusters are 10× cheaper. Many small Spanner DBs over-allocate.",
            "pct": 0.30, "effort": "medium", "confidence": "medium",
        },
    ],
    "Persistent Disk": [
        {
            "title": "Snapshot lifecycle: delete old snapshots automatically",
            "description": "Snapshots accrue forever by default. Set 30/90-day expiry policies; keep monthly snapshots in Archive class.",
            "pct": 0.25, "effort": "low", "confidence": "high",
        },
    ],
}


GCP_MACHINE_REPLACEMENTS = [
    ("n1-standard", "t2d-standard", 0.18, "AMD T2D — ~18% cheaper than N1, comparable performance for general-purpose."),
    ("n1-highmem",  "t2d-standard", 0.20, "T2D handles most highmem workloads at lower cost."),
    ("n2-standard", "t2d-standard", 0.10, "T2D AMD typically 10% cheaper than N2 Intel."),
    ("e2-standard", "t2d-standard", 0.10, "T2D outperforms E2 with ~10% cost reduction at sustained load."),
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


def analyze_gcp(db: Session, invoice: Invoice):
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
                    f"GCP spend dominated by {top}. CUDs (1-yr / 3-yr) and Sustained "
                    f"Use Discounts compound here — prioritise commitment coverage on "
                    f"this service first."
                ),
                evidence=f"{top}: ${top_cost:,.2f} of ${sum(by_service.values()):,.2f}",
                est_monthly_savings=0.0,
            ))

    # 2. Compute Engine machine family migrations
    ce_total = by_service.get("Compute Engine", 0)
    monthly_ce = ce_total / months if months > 0 else 0
    machine_spend: dict[str, float] = defaultdict(float)
    for it in items:
        if it.service == "Compute Engine" and it.usage_type:
            text = it.usage_type.lower()
            for current, _, _, _ in GCP_MACHINE_REPLACEMENTS:
                if current in text:
                    machine_spend[current] += it.cost
                    break
    for current, recommended, pct, note in GCP_MACHINE_REPLACEMENTS:
        spend = machine_spend.get(current, 0) / months
        if spend >= 50:
            recs.append(Recommendation(
                service="Compute Engine",
                kind="rightsize",
                title=f"Migrate {current}-* → {recommended}-*",
                description=note,
                current_monthly=spend,
                projected_monthly=spend * (1 - pct),
                est_monthly_savings=spend * pct,
                confidence="medium" if "Arm" in note else "high",
                effort="medium",
            ))

    # 3. Compute Engine commitment gap
    if monthly_ce >= 200:
        # Look for committed use discounts in usage_type / line_item_type
        has_cud = any(
            (it.line_item_type or "").lower() in ("commitmentaffected", "commitment", "cud") or
            "committed" in (it.usage_type or "").lower()
            for it in items if it.service == "Compute Engine"
        )
        if not has_cud:
            savings = monthly_ce * 0.25
            findings.append(Finding(
                severity="high",
                category="coverage",
                title="No Committed Use Discount detected on Compute Engine",
                description=(
                    "1-year resource-based CUD = 25% off; spend-based CUD (cross-region "
                    "and cross-machine flexible) ≈ 20%. Commit to the trailing-30-day "
                    "baseline, not the peak."
                ),
                evidence=f"Compute Engine: ${monthly_ce:,.0f}/month uncommitted",
                est_monthly_savings=savings,
            ))
            recs.append(Recommendation(
                service="Compute Engine",
                kind="commitment",
                title="Buy 1-yr spend-based CUD",
                description="Spend-based CUD is the safest first commitment — flexible across machine families and regions.",
                current_monthly=monthly_ce,
                projected_monthly=monthly_ce * 0.75,
                est_monthly_savings=savings,
                confidence="high",
                effort="low",
            ))

    # 4. Storage standard tier overspend
    cs_standard = sum(it.cost for it in items
                      if it.service == "Cloud Storage" and "standard" in (it.usage_type or "").lower()
                      and "ops" not in (it.usage_type or "").lower())
    monthly_cs_std = cs_standard / months if months > 0 else 0
    if monthly_cs_std >= 50:
        findings.append(Finding(
            severity="medium",
            category="waste",
            title="Cloud Storage Standard tier dominates — lifecycle to colder tiers",
            description=(
                "Standard ($0.020/GB) is 5× Coldline and 17× Archive. Set Object Lifecycle "
                "Management rules: e.g., Nearline at 30 days, Coldline at 90, Archive at 365."
            ),
            evidence=f"Standard tier: ${monthly_cs_std:,.0f}/month",
            est_monthly_savings=monthly_cs_std * 0.45,
        ))

    # 5. Premium Tier networking
    premium_net = sum(it.cost for it in items
                      if it.service in ("GCP Networking", "Cloud Networking", "Networking")
                      and "premium" in (it.usage_type or "").lower())
    monthly_pnet = premium_net / months if months > 0 else 0
    if monthly_pnet >= 50:
        findings.append(Finding(
            severity="medium",
            category="architecture",
            title="Premium Tier networking detected",
            description=(
                "Premium Tier routes egress over Google's backbone (faster, but ~25% "
                "more expensive). For non-customer-facing egress (logs, backups, "
                "cross-region replication), Standard Tier is sufficient."
            ),
            evidence=f"Premium Tier: ${monthly_pnet:,.0f}/month",
            est_monthly_savings=monthly_pnet * 0.25,
        ))

    # 6. BigQuery on-demand spend
    bq = by_service.get("BigQuery", 0)
    monthly_bq = bq / months if months > 0 else 0
    if monthly_bq >= 200:
        findings.append(Finding(
            severity="medium",
            category="coverage",
            title="BigQuery cost concentrated — evaluate slot reservations",
            description=(
                "On-demand BigQuery is $6.25/TB scanned. Steady analytical workloads "
                "above ~$2,000/month often save 30–50% on Editions slot reservations "
                "with autoscaling."
            ),
            evidence=f"BigQuery: ${monthly_bq:,.0f}/month",
            est_monthly_savings=monthly_bq * 0.35,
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
                "Apply project labels (env, team, cost-center) and an org policy that "
                "requires labels at create time. Required for chargeback and FinOps reporting."
            ),
            evidence=f"Untagged: ${untagged:,.0f} of ${total_cost:,.0f}",
            est_monthly_savings=0.0,
        ))

    # 8. Service alternatives KB
    for service, total in by_service.items():
        monthly = total / months if months > 0 else 0
        if service not in GCP_ALTERNATIVES:
            continue
        if monthly < 100 and (monthly_total == 0 or monthly / monthly_total < 0.03):
            continue
        for alt in GCP_ALTERNATIVES[service]:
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
