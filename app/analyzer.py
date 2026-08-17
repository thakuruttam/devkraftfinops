"""
Analysis engine.

Given an Invoice with parsed LineItems, produces:
  - Findings: alarming patterns (severity-tagged)
  - Recommendations: right-sizing + cost alternatives + commitments

All savings estimates are MONTHLY and explicitly conservative — labelled
with a confidence level so users can triage which to act on first.
"""
from __future__ import annotations
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from sqlalchemy.orm import Session

from .models import Invoice, LineItem, Finding, Recommendation


# ----- service alternatives knowledge base ----------------------------------

# Each entry: list of {title, description, est_savings_pct, effort, confidence}
# est_savings_pct is applied to the *eligible portion* of the service spend,
# which is typically the full service spend unless otherwise scoped in code.
SERVICE_ALTERNATIVES: dict[str, list[dict]] = {
    "Amazon EC2": [
        {
            "title": "Adopt Compute Savings Plans (1-yr, no upfront)",
            "description": "On-demand EC2 hours covered by a 1-year Compute Savings Plan typically save 27–34%. No upfront commitment keeps cash flow neutral; flexibility across instance family/region/OS reduces lock-in vs. Standard RIs.",
            "pct": 0.30, "effort": "low", "confidence": "high",
        },
        {
            "title": "Migrate to Graviton (m6g/c7g/r7g)",
            "description": "ARM-based Graviton offers ~20% lower price-performance vs. equivalent x86. Best fit for stateless services, containers, JVM and Python workloads. Validate with shadow traffic before cutover.",
            "pct": 0.20, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Run batch / fault-tolerant tier on Spot",
            "description": "Spot saves 70–90% for interruptible workloads (CI runners, ML training, async batch, EKS/Karpenter capacity). Mix Spot + On-demand fallback via ASG mixed-instances policy.",
            "pct": 0.50, "effort": "medium", "confidence": "medium",
        },
    ],
    "Amazon RDS": [
        {
            "title": "Right-size to Graviton (db.m7g/db.r7g)",
            "description": "Graviton DB instances cost ~10–20% less than equivalent x86 with similar or better latency. Drop-in for MySQL/PostgreSQL/Aurora with engine version >= 5.7/13.",
            "pct": 0.15, "effort": "low", "confidence": "high",
        },
        {
            "title": "RDS Reserved Instances (1-yr, all upfront)",
            "description": "Reserve baseline DB capacity for 30–40% discount vs. on-demand. Use Standard RIs only for production-stable engines/sizes.",
            "pct": 0.35, "effort": "low", "confidence": "high",
        },
        {
            "title": "Move spiky workloads to Aurora Serverless v2",
            "description": "If usage has long idle periods or large diurnal swings, Aurora Serverless v2 scales ACUs in 0.5-step increments, billed per second. Real-world savings are 30–60% for non-prod and bursty prod.",
            "pct": 0.40, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Switch storage to gp3 / Aurora I/O-Optimized",
            "description": "gp3 storage is ~20% cheaper than gp2 with higher baseline IOPS. For high-IO Aurora clusters, I/O-Optimized eliminates per-IO charges and pays back when IO > ~25% of cluster cost.",
            "pct": 0.10, "effort": "low", "confidence": "high",
        },
    ],
    "Amazon S3": [
        {
            "title": "Enable S3 Intelligent-Tiering on cold buckets",
            "description": "Auto-tiers objects to IA / Archive Instant Access / Deep Archive based on access pattern. Typical savings 30–60% for buckets with mixed access. Negligible operational risk.",
            "pct": 0.40, "effort": "low", "confidence": "high",
        },
        {
            "title": "Lifecycle policy: expire incomplete multipart uploads",
            "description": "Abandoned multipart uploads silently accrue Standard storage. A 7-day expiry rule is free and often reclaims 1–5% of S3 spend.",
            "pct": 0.03, "effort": "low", "confidence": "high",
        },
        {
            "title": "Move logs/backups to Glacier Instant / Deep Archive",
            "description": "Audit logs, CloudTrail snapshots, and DB backups older than 90 days rarely need warm access. Deep Archive is ~95% cheaper than Standard.",
            "pct": 0.30, "effort": "medium", "confidence": "medium",
        },
    ],
    "Amazon VPC": [
        {
            "title": "Replace NAT Gateway data transfer with VPC endpoints",
            "description": "Traffic to S3 and DynamoDB through NAT Gateway costs $0.045/GB processed. A Gateway VPC endpoint for S3/DynamoDB is free and removes the largest hidden NAT line item in most accounts.",
            "pct": 0.50, "effort": "low", "confidence": "high",
        },
        {
            "title": "Consolidate to one NAT Gateway per AZ (or use NAT Instance for low-volume)",
            "description": "Multi-region accounts often run 2–3× more NAT Gateways than needed. For non-prod with low egress, a t4g.nano NAT instance is ~10× cheaper than a NAT Gateway.",
            "pct": 0.40, "effort": "medium", "confidence": "medium",
        },
    ],
    "AWS Data Transfer": [
        {
            "title": "Front public egress with CloudFront",
            "description": "CloudFront-to-internet egress is cheaper than EC2/ALB-to-internet at scale, and CloudFront-to-origin within AWS is free. Often pays back from the first TB/month.",
            "pct": 0.35, "effort": "medium", "confidence": "medium",
        },
        {
            "title": "Eliminate cross-AZ chatter for stateless services",
            "description": "Cross-AZ data transfer is $0.01/GB each way. Topology-aware routing (e.g., EKS topology hints, RDS read replica placement) keeps traffic in-AZ where availability requirements allow.",
            "pct": 0.25, "effort": "high", "confidence": "low",
        },
    ],
    "Amazon CloudWatch": [
        {
            "title": "Reduce CloudWatch Logs retention + filter ingestion",
            "description": "CloudWatch Logs ingestion is $0.50/GB. Default retention is 'never expire'. Set 30/90-day retention on noisy log groups and add subscription filters that drop debug-level lines.",
            "pct": 0.45, "effort": "low", "confidence": "high",
        },
        {
            "title": "Replace high-cardinality custom metrics with EMF",
            "description": "Custom metrics at $0.30/metric/month explode with per-customer dimensions. Embedded Metric Format emits metrics from logs, costing only ingestion.",
            "pct": 0.40, "effort": "medium", "confidence": "medium",
        },
    ],
    "AWS Lambda": [
        {
            "title": "Switch Lambda functions to arm64 (Graviton)",
            "description": "20% lower per-ms cost with no code change for Python/Node/Java/Go. Update function architecture and re-deploy.",
            "pct": 0.20, "effort": "low", "confidence": "high",
        },
        {
            "title": "Tune memory with Lambda Power Tuning",
            "description": "Memory is the only knob; 'right' value often reduces both duration and cost simultaneously. Run aws-lambda-power-tuning state machine across hot functions.",
            "pct": 0.15, "effort": "low", "confidence": "medium",
        },
    ],
    "Amazon DynamoDB": [
        {
            "title": "Switch low-traffic tables to On-Demand billing",
            "description": "Provisioned at < 25% utilisation costs more than On-Demand. Inverse holds at sustained > 50% utilisation.",
            "pct": 0.30, "effort": "low", "confidence": "medium",
        },
        {
            "title": "Add TTL + auto-archive to S3",
            "description": "Most DDB cost is storage of cold rows. TTL deletes are free; pair with Streams + Firehose to land cold rows in S3 Glacier for analytics access.",
            "pct": 0.25, "effort": "medium", "confidence": "medium",
        },
    ],
    "Amazon ElastiCache": [
        {
            "title": "Reserved Nodes for steady-state caches",
            "description": "1-yr no-upfront RNs save ~30%. Caches almost always run 24×7, making them ideal RI candidates.",
            "pct": 0.30, "effort": "low", "confidence": "high",
        },
        {
            "title": "Right-size to Graviton (cache.r7g/m7g)",
            "description": "ARM cache nodes are ~20% cheaper at the same throughput. Drop-in for Redis 6+/Memcached 1.6+.",
            "pct": 0.18, "effort": "low", "confidence": "high",
        },
    ],
    "Elastic Load Balancing": [
        {
            "title": "Audit idle ALBs / orphaned NLBs",
            "description": "Each ALB costs ~$16/month + LCU. Decommission load balancers attached to retired services or fronting zero-traffic targets.",
            "pct": 0.20, "effort": "low", "confidence": "medium",
        },
    ],
    "Amazon EKS": [
        {
            "title": "Adopt Karpenter with Spot diversification",
            "description": "Karpenter consolidates nodes aggressively and bin-packs across instance families. Pair with Spot for stateless tier — typical EKS compute savings 40–60%.",
            "pct": 0.45, "effort": "medium", "confidence": "medium",
        },
    ],
    "Amazon OpenSearch": [
        {
            "title": "Move to UltraWarm / Cold tiers for old indices",
            "description": "Hot data nodes cost ~10× UltraWarm. Index State Management can transition indices > 7d to UltraWarm and > 30d to Cold automatically.",
            "pct": 0.35, "effort": "medium", "confidence": "medium",
        },
    ],
    "Amazon SageMaker": [
        {
            "title": "Use Savings Plans for SageMaker + Spot for training",
            "description": "ML Savings Plans cover Studio notebooks, training, and inference. Spot saves 70–90% on long training jobs that checkpoint.",
            "pct": 0.30, "effort": "medium", "confidence": "medium",
        },
    ],
    "Amazon Redshift": [
        {
            "title": "Reserved Nodes (1-yr) for steady warehouses",
            "description": "Up to 42% off vs. on-demand for production clusters. Pair with auto-pause for dev clusters.",
            "pct": 0.35, "effort": "low", "confidence": "high",
        },
        {
            "title": "Evaluate Redshift Serverless for spiky usage",
            "description": "Serverless bills RPU-hours and pauses when idle — strong fit for analyst-only or cron-driven workloads.",
            "pct": 0.40, "effort": "medium", "confidence": "low",
        },
    ],
    "AWS WAF": [
        {
            "title": "Consolidate WebACLs and prune unused rule groups",
            "description": "Each WebACL is $5/month and each rule is $1/month + request charges. Most accounts have 2-3× more ACLs/rules than active workloads.",
            "pct": 0.25, "effort": "low", "confidence": "medium",
        },
    ],
}


# ----- right-sizing instance heuristics -------------------------------------

# (current_family, recommended_family, savings_pct, note)
INSTANCE_FAMILY_REPLACEMENTS = [
    ("m5",  "m7g", 0.20, "Graviton (ARM) — 20% cheaper, same vCPU/memory ratio."),
    ("m5a", "m7g", 0.18, "Graviton — both better price and price-performance."),
    ("m4",  "m7g", 0.30, "m4 is 2 generations behind; m7g is faster and ~30% cheaper."),
    ("m6i", "m7g", 0.10, "m7g (Graviton) costs ~10% less for most workloads."),
    ("c5",  "c7g", 0.20, "Graviton compute-optimized — 20% cheaper, often faster."),
    ("c4",  "c7g", 0.30, "c4 is legacy; c7g is faster and cheaper."),
    ("c6i", "c7g", 0.10, "c7g (Graviton) for compute-bound workloads."),
    ("r5",  "r7g", 0.20, "Graviton memory-optimized — 20% cheaper at same memory."),
    ("r4",  "r7g", 0.30, "r4 is legacy; r7g is much faster and ~30% cheaper."),
    ("t3",  "t4g", 0.10, "t4g (Graviton) burstable — 10% cheaper than t3."),
    ("t2",  "t4g", 0.20, "t2 is legacy; move to t4g."),
]

DB_FAMILY_REPLACEMENTS = [
    ("db.m5",  "db.m7g", 0.18, "RDS Graviton instances — 18% cheaper, drop-in for MySQL/Postgres/Aurora."),
    ("db.m4",  "db.m7g", 0.28, "db.m4 is legacy. m7g is faster and ~28% cheaper."),
    ("db.r5",  "db.r7g", 0.18, "RDS Graviton memory-optimized — 18% cheaper at same memory."),
    ("db.r4",  "db.r7g", 0.28, "db.r4 is legacy."),
    ("db.t3",  "db.t4g", 0.10, "t4g burstable — drop-in cheaper."),
    ("db.m6i", "db.m7g", 0.10, "Move to Graviton for ~10% less."),
]


# ----- helpers ---------------------------------------------------------------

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


def _normalise_to_monthly(amount: float, months: float) -> float:
    return amount / months if months > 0 else amount


# ----- AWS analyzer (private; called via dispatcher below) -------------------

def _analyze_aws(db: Session, invoice: Invoice) -> tuple[list[Finding], list[Recommendation]]:
    items: list[LineItem] = list(invoice.line_items)
    months = _months_in_period(invoice)
    by_service = _spend_by(items, lambda it: it.service)
    monthly_total = _normalise_to_monthly(sum(by_service.values()), months)

    findings: list[Finding] = []
    recs: list[Recommendation] = []

    # 1. Service concentration ------------------------------------------------
    if monthly_total > 0:
        top_service, top_cost = max(by_service.items(), key=lambda kv: kv[1])
        share = top_cost / sum(by_service.values())
        if share >= 0.50:
            findings.append(Finding(
                severity="medium" if share < 0.7 else "high",
                category="concentration",
                title=f"{top_service} accounts for {share*100:.0f}% of total spend",
                description=(
                    f"Single-service concentration creates billing fragility — a price change, "
                    f"version bump or runaway resource on {top_service} will dominate your monthly variance. "
                    f"Prioritise commitment discounts and right-sizing on this service first."
                ),
                evidence=f"{top_service}: ${top_cost:,.2f} of ${sum(by_service.values()):,.2f}",
                est_monthly_savings=0.0,
            ))

    # 2. NAT Gateway data transfer (a classic hidden cost) -------------------
    nat_data = sum(it.cost for it in items if it.usage_type and "NatGateway-Bytes" in it.usage_type)
    if nat_data == 0:
        nat_data = sum(it.cost for it in items
                       if it.service == "Amazon VPC" and it.usage_type and "Bytes" in it.usage_type)
    monthly_nat = _normalise_to_monthly(nat_data, months)
    if monthly_nat >= 50:
        savings = monthly_nat * 0.6
        findings.append(Finding(
            severity="high" if monthly_nat > 500 else "medium",
            category="architecture",
            title="High NAT Gateway data-processing charges",
            description=(
                "NAT Gateway processes data at $0.045/GB. A large fraction of this is typically "
                "S3/DynamoDB traffic which can route through free Gateway VPC Endpoints instead. "
                "This is the single highest-ROI architectural fix in most AWS accounts."
            ),
            evidence=f"NAT data-processing: ${monthly_nat:,.0f}/month",
            est_monthly_savings=savings,
        ))
        recs.append(Recommendation(
            service="Amazon VPC",
            kind="architecture",
            title="Add Gateway VPC Endpoints for S3 and DynamoDB",
            description=(
                "Gateway endpoints are free of charge and short-circuit S3/DynamoDB traffic away "
                "from NAT. Implementation: one Terraform resource per VPC; no app changes required."
            ),
            current_monthly=monthly_nat,
            projected_monthly=monthly_nat * 0.4,
            est_monthly_savings=savings,
            confidence="high",
            effort="low",
        ))

    # 3. EBS gp2 -> gp3 ------------------------------------------------------
    gp2 = sum(it.cost for it in items if it.usage_type and "VolumeUsage.gp2" in it.usage_type)
    monthly_gp2 = _normalise_to_monthly(gp2, months)
    if monthly_gp2 >= 20:
        savings = monthly_gp2 * 0.20
        findings.append(Finding(
            severity="low",
            category="waste",
            title="EBS gp2 volumes detected — gp3 is 20% cheaper",
            description=(
                "gp3 is the current-generation general-purpose SSD: same durability, "
                "20% lower per-GB cost, and 3,000 baseline IOPS included. Migration is online."
            ),
            evidence=f"gp2 spend: ${monthly_gp2:,.0f}/month",
            est_monthly_savings=savings,
        ))
        recs.append(Recommendation(
            service="Amazon EC2",
            kind="rightsize",
            title="Convert all gp2 volumes to gp3",
            description="Run `modify-volume --volume-type gp3` on each. Online operation, no downtime.",
            current_monthly=monthly_gp2,
            projected_monthly=monthly_gp2 * 0.80,
            est_monthly_savings=savings,
            confidence="high",
            effort="low",
        ))

    # 4. EC2 right-sizing by family -----------------------------------------
    ec2_by_family = defaultdict(float)
    for it in items:
        if it.service == "Amazon EC2" and it.instance_type:
            fam = it.instance_type.split(".")[0].lower()
            ec2_by_family[fam] += it.cost
    for current, recommended, pct, note in INSTANCE_FAMILY_REPLACEMENTS:
        spend = _normalise_to_monthly(ec2_by_family.get(current, 0.0), months)
        if spend >= 50:
            savings = spend * pct
            recs.append(Recommendation(
                service="Amazon EC2",
                kind="rightsize",
                title=f"Migrate {current}.* fleet → {recommended}.*",
                description=note,
                current_monthly=spend,
                projected_monthly=spend * (1 - pct),
                est_monthly_savings=savings,
                confidence="high" if "Graviton" in note else "medium",
                effort="medium",
            ))

    # 5. RDS right-sizing by family -----------------------------------------
    rds_by_family = defaultdict(float)
    for it in items:
        if it.service == "Amazon RDS" and it.instance_type:
            # db.m5.large -> db.m5
            parts = it.instance_type.split(".")
            if len(parts) >= 2:
                fam = ".".join(parts[:2]).lower()
                rds_by_family[fam] += it.cost
    for current, recommended, pct, note in DB_FAMILY_REPLACEMENTS:
        spend = _normalise_to_monthly(rds_by_family.get(current, 0.0), months)
        if spend >= 50:
            savings = spend * pct
            recs.append(Recommendation(
                service="Amazon RDS",
                kind="rightsize",
                title=f"Migrate {current}.* fleet → {recommended}.*",
                description=note,
                current_monthly=spend,
                projected_monthly=spend * (1 - pct),
                est_monthly_savings=savings,
                confidence="high",
                effort="medium",
            ))

    # 6. On-demand coverage gap ---------------------------------------------
    ondemand = sum(it.cost for it in items
                   if it.service in ("Amazon EC2", "Amazon RDS", "Amazon ElastiCache")
                   and (it.line_item_type or "").lower() in ("usage", "ondemand", ""))
    discounted = sum(it.cost for it in items
                     if (it.line_item_type or "").lower() in (
                         "discountedusage", "savingsplancoveredusage", "savingsplannegation"
                     ))
    total_compute = ondemand + discounted
    monthly_ondemand = _normalise_to_monthly(ondemand, months)
    if total_compute > 0 and ondemand / total_compute > 0.6 and monthly_ondemand >= 200:
        savings = monthly_ondemand * 0.27
        findings.append(Finding(
            severity="high",
            category="coverage",
            title="Low Savings Plan / RI coverage on compute",
            description=(
                f"{(ondemand/total_compute)*100:.0f}% of EC2/RDS/Cache spend is on-demand. "
                f"Even a conservative 1-year no-upfront Compute Savings Plan covering steady-state "
                f"baseline yields ~27% savings with zero architectural change."
            ),
            evidence=f"On-demand compute: ${monthly_ondemand:,.0f}/month",
            est_monthly_savings=savings,
        ))
        recs.append(Recommendation(
            service="Amazon EC2",
            kind="commitment",
            title="Purchase 1-yr no-upfront Compute Savings Plan",
            description=(
                "Size at 70–80% of trailing-30-day baseline hourly spend. Compute SP applies "
                "across EC2, Fargate, Lambda; flexible across family/region/OS."
            ),
            current_monthly=monthly_ondemand,
            projected_monthly=monthly_ondemand * 0.73,
            est_monthly_savings=savings,
            confidence="high",
            effort="low",
        ))

    # 7. CloudWatch logs ingestion ------------------------------------------
    cw_ingest = sum(it.cost for it in items
                    if it.service == "Amazon CloudWatch"
                    and it.usage_type and "DataProcessing-Bytes" in it.usage_type)
    monthly_cw = _normalise_to_monthly(cw_ingest, months)
    if monthly_cw >= 30:
        findings.append(Finding(
            severity="medium",
            category="waste",
            title="High CloudWatch Logs ingestion",
            description=(
                "Log ingestion at $0.50/GB compounds quickly when default retention is unlimited. "
                "Set per-log-group retention (30/90 days) and drop debug-level lines via subscription filters."
            ),
            evidence=f"CloudWatch ingestion: ${monthly_cw:,.0f}/month",
            est_monthly_savings=monthly_cw * 0.45,
        ))

    # 8. Untagged spend -----------------------------------------------------
    untagged = sum(it.cost for it in items if not it.resource_id)
    total_with_resource_col = sum(it.cost for it in items)
    if total_with_resource_col > 0 and untagged / total_with_resource_col > 0.5:
        findings.append(Finding(
            severity="low",
            category="tagging",
            title="More than half of spend lacks resource attribution",
            description=(
                "Resource-level tagging is the prerequisite for chargeback and waste detection. "
                "Enable user-defined cost allocation tags and apply a default `Owner`/`Environment` "
                "tag policy via AWS Organizations SCP."
            ),
            evidence=f"Untagged: ${untagged:,.0f} of ${total_with_resource_col:,.0f}",
            est_monthly_savings=0.0,
        ))

    # 9. Service alternatives (knowledge-base driven) -----------------------
    # For each service that's >= 5% of spend OR >= $200/month, emit alternatives.
    for service, total in by_service.items():
        monthly = _normalise_to_monthly(total, months)
        if service not in SERVICE_ALTERNATIVES:
            continue
        if monthly < 100 and (monthly_total == 0 or monthly / monthly_total < 0.03):
            continue
        for alt in SERVICE_ALTERNATIVES[service]:
            savings = monthly * alt["pct"]
            recs.append(Recommendation(
                service=service,
                kind="alternative",
                title=alt["title"],
                description=alt["description"],
                current_monthly=monthly,
                projected_monthly=monthly * (1 - alt["pct"]),
                est_monthly_savings=savings,
                confidence=alt["confidence"],
                effort=alt["effort"],
            ))

    return findings, recs


# ----- public dispatcher -----------------------------------------------------

def analyze(db: Session, invoice: Invoice):
    """Run cloud-appropriate detectors and persist findings + recommendations."""
    cloud = (invoice.cloud or "aws").lower()
    if cloud == "azure":
        from .analyzer_azure import analyze_azure
        findings, recs = analyze_azure(db, invoice)
    elif cloud == "gcp":
        from .analyzer_gcp import analyze_gcp
        findings, recs = analyze_gcp(db, invoice)
    else:
        findings, recs = _analyze_aws(db, invoice)

    # Wipe and rewrite — analyzer is idempotent.
    for f in invoice.findings:
        db.delete(f)
    for r in invoice.recommendations:
        db.delete(r)
    db.flush()

    for f in findings:
        f.invoice_id = invoice.id
        db.add(f)
    for r in recs:
        r.invoice_id = invoice.id
        db.add(r)

    db.commit()
    return findings, recs
