"""
Utilization metrics: parsing, analysis, and sample generation.

Supported input shapes
----------------------
1. **Canonical CSV** — one row per (resource, metric, window):
     resource_id, resource_type, metric, namespace, period_start, period_end,
     avg, p95, max, min, unit, instance_type

2. **AWS Compute Optimizer CSV** — one row per resource with bundled metrics.
   Auto-detected via columns: InstanceArn, Finding, UtilizationMetricsCpuMaximum, ...

3. **Raw datapoints CSV** — one row per (resource, timestamp):
     resource_id, metric, timestamp, value
   Auto-grouped + aggregated to (avg, p50, p95, p99, max).

Right-sizing rules
------------------
EC2 / RDS CPU
  avg <  10 %  AND p95 <  30 %  → downsize 50% (≈ 2 sizes down or family swap)
  avg < 25 %   AND p95 <  60 %  → downsize 25% (1 size down)
  avg > 70 %   OR  p95 >  92 %  → upsize / scale out (cost ↑, reliability)

Memory (when present)
  avg < 30 %   → memory family swap (r-series → c/m-series) when CPU also low

Output: Findings + Recommendations attached to the invoice.
"""
from __future__ import annotations
import csv
import io
import json
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from .models import Invoice, LineItem, MetricSeries, Finding, Recommendation
from .parser import parse_date, to_float, _norm


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

CANONICAL_REQUIRED = {"resource_id", "metric"}
CANONICAL_OPTIONAL = {
    "resource_type", "namespace", "period_start", "period_end",
    "avg", "p50", "p95", "p99", "min", "max", "minimum", "maximum",
    "average", "unit", "instance_type",
}

COMPUTE_OPTIMIZER_SIGNALS = {
    "instancearn", "currentinstancetype", "finding",
    "utilizationmetricscpumaximum", "utilizationmetricscpuaverage",
}


def _detect_format(fieldnames: list[str]) -> str:
    norm = {_norm(f) for f in fieldnames}
    if "timestamp" in norm and "value" in norm and "resource_id" in {_norm(f).replace(" ", "") for f in fieldnames}:
        return "datapoints"
    if "timestamp" in norm and "value" in norm and "resourceid" in norm:
        return "datapoints"
    if len(norm & COMPUTE_OPTIMIZER_SIGNALS) >= 2:
        return "compute-optimizer"
    if {"resourceid", "metric"} <= norm or {"resource_id"} <= {_norm(f) for f in fieldnames}:
        return "canonical"
    return "canonical"


def _resource_type_from_arn(s: str) -> str:
    if not s:
        return ""
    s = s.lower()
    if "instance/" in s or s.startswith("i-") or s.startswith("ec2"):
        return "ec2"
    if ":db:" in s or s.startswith("rds-") or s.startswith("db-"):
        return "rds"
    if "volume/" in s or s.startswith("vol-"):
        return "ebs"
    if "loadbalancer/" in s or "/app/" in s or "/net/" in s:
        return "alb"
    return ""


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = max(0, min(len(s) - 1, int(round((p / 100) * (len(s) - 1)))))
    return s[idx]


@dataclass
class ParsedSeries:
    resource_id: str
    resource_type: str
    namespace: str
    metric: str
    period_start: Optional[datetime]
    period_end: Optional[datetime]
    sample_count: int
    avg: float
    p50: float
    p95: float
    p99: float
    min_v: float
    max_v: float
    unit: str
    source: str
    instance_type: str = ""


def _norm_col(name: str) -> str:
    return _norm(name).replace(" ", "")


def parse_canonical(reader: csv.DictReader) -> list[ParsedSeries]:
    out = []
    cols = {_norm_col(f): f for f in reader.fieldnames or []}

    def col(*names):
        for n in names:
            if n in cols:
                return cols[n]
        return None

    rid_c = col("resourceid", "resource_id", "resource", "instanceid")
    metric_c = col("metric", "metricname")
    type_c = col("resourcetype", "resource_type")
    ns_c = col("namespace")
    p_start = col("periodstart", "period_start", "windowstart", "starttime", "from")
    p_end = col("periodend", "period_end", "windowend", "endtime", "to")
    avg_c = col("avg", "average", "mean")
    p50_c = col("p50", "median")
    p95_c = col("p95")
    p99_c = col("p99")
    min_c = col("min", "minimum")
    max_c = col("max", "maximum")
    unit_c = col("unit")
    inst_c = col("instancetype", "instance_type")

    for row in reader:
        rid = (row.get(rid_c) or "").strip()
        metric = (row.get(metric_c) or "").strip()
        if not rid or not metric:
            continue
        out.append(ParsedSeries(
            resource_id=rid,
            resource_type=(row.get(type_c) or _resource_type_from_arn(rid)) if type_c else _resource_type_from_arn(rid),
            namespace=(row.get(ns_c) or "") if ns_c else "",
            metric=metric,
            period_start=parse_date(row.get(p_start)) if p_start else None,
            period_end=parse_date(row.get(p_end)) if p_end else None,
            sample_count=0,
            avg=to_float(row.get(avg_c)),
            p50=to_float(row.get(p50_c)),
            p95=to_float(row.get(p95_c)),
            p99=to_float(row.get(p99_c)),
            min_v=to_float(row.get(min_c)),
            max_v=to_float(row.get(max_c)),
            unit=(row.get(unit_c) or "") if unit_c else "",
            source="generic",
            instance_type=(row.get(inst_c) or "") if inst_c else "",
        ))
    return out


def parse_compute_optimizer(reader: csv.DictReader) -> list[ParsedSeries]:
    out: list[ParsedSeries] = []
    cols = {_norm_col(f): f for f in reader.fieldnames or []}

    def col(name):
        return cols.get(_norm_col(name))

    arn_c = col("InstanceArn") or col("InstanceId")
    cur_type_c = col("CurrentInstanceType")
    cpu_max = col("UtilizationMetricsCpuMaximum")
    cpu_avg = col("UtilizationMetricsCpuAverage") or col("UtilizationMetricsCpuP90")
    mem_max = col("UtilizationMetricsMemoryMaximum")
    net_in_max = col("UtilizationMetricsNetworkInBytesPerSecondMaximum")
    net_out_max = col("UtilizationMetricsNetworkOutBytesPerSecondMaximum")
    days_c = col("LookbackPeriodInDays")

    for row in reader:
        arn = (row.get(arn_c) or "").strip()
        if not arn:
            continue
        rid = arn.split("/")[-1] if "/" in arn else arn
        days = int(to_float(row.get(days_c) or 14)) or 14
        end = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        start = end - timedelta(days=days)
        inst_type = (row.get(cur_type_c) or "") if cur_type_c else ""

        def add(metric, avg, max_, unit):
            if avg is None and max_ is None:
                return
            out.append(ParsedSeries(
                resource_id=rid, resource_type="ec2", namespace="AWS/EC2",
                metric=metric, period_start=start, period_end=end,
                sample_count=days * 24,
                avg=to_float(avg), p50=to_float(avg), p95=to_float(max_) * 0.9,
                p99=to_float(max_), min_v=0.0, max_v=to_float(max_),
                unit=unit, source="compute-optimizer", instance_type=inst_type,
            ))

        add("CPUUtilization", row.get(cpu_avg) if cpu_avg else None,
            row.get(cpu_max) if cpu_max else None, "Percent")
        if mem_max:
            add("MemoryUtilization", None, row.get(mem_max), "Percent")
        if net_in_max:
            add("NetworkIn", None, row.get(net_in_max), "Bytes/Second")
        if net_out_max:
            add("NetworkOut", None, row.get(net_out_max), "Bytes/Second")
    return out


def parse_datapoints(reader: csv.DictReader) -> list[ParsedSeries]:
    cols = {_norm_col(f): f for f in reader.fieldnames or []}
    rid_c = cols.get("resourceid") or cols.get("resource_id")
    metric_c = cols.get("metric") or cols.get("metricname")
    ts_c = cols.get("timestamp") or cols.get("time")
    val_c = cols.get("value") or cols.get("average") or cols.get("avg")
    type_c = cols.get("resourcetype") or cols.get("resource_type")
    unit_c = cols.get("unit")

    grouped: dict[tuple[str, str], list[tuple[Optional[datetime], float]]] = defaultdict(list)
    units: dict[tuple[str, str], str] = {}
    types: dict[str, str] = {}

    for row in reader:
        rid = (row.get(rid_c) or "").strip()
        metric = (row.get(metric_c) or "").strip()
        if not rid or not metric:
            continue
        ts = parse_date(row.get(ts_c)) if ts_c else None
        val = to_float(row.get(val_c))
        grouped[(rid, metric)].append((ts, val))
        if unit_c and (rid, metric) not in units:
            units[(rid, metric)] = (row.get(unit_c) or "").strip()
        if type_c and rid not in types:
            types[rid] = (row.get(type_c) or "").strip()

    out: list[ParsedSeries] = []
    for (rid, metric), points in grouped.items():
        values = [v for _, v in points]
        timestamps = [t for t, _ in points if t is not None]
        out.append(ParsedSeries(
            resource_id=rid, resource_type=types.get(rid) or _resource_type_from_arn(rid),
            namespace="", metric=metric,
            period_start=min(timestamps) if timestamps else None,
            period_end=max(timestamps) if timestamps else None,
            sample_count=len(values),
            avg=statistics.fmean(values) if values else 0.0,
            p50=_percentile(values, 50),
            p95=_percentile(values, 95),
            p99=_percentile(values, 99),
            min_v=min(values) if values else 0.0,
            max_v=max(values) if values else 0.0,
            unit=units.get((rid, metric), ""),
            source="cloudwatch",
        ))
    return out


def parse_metrics_csv(content: bytes) -> list[ParsedSeries]:
    text = content.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    fmt = _detect_format(reader.fieldnames or [])
    if fmt == "compute-optimizer":
        return parse_compute_optimizer(reader)
    if fmt == "datapoints":
        return parse_datapoints(reader)
    return parse_canonical(reader)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def persist_metrics(db: Session, invoice_id: int, series: list[ParsedSeries]) -> int:
    db.query(MetricSeries).filter(MetricSeries.invoice_id == invoice_id).delete()
    for s in series:
        db.add(MetricSeries(
            invoice_id=invoice_id,
            resource_id=s.resource_id, resource_type=s.resource_type,
            namespace=s.namespace, metric=s.metric,
            period_start=s.period_start, period_end=s.period_end,
            sample_count=s.sample_count or 0,
            avg=s.avg, p50=s.p50, p95=s.p95, p99=s.p99,
            min_v=s.min_v, max_v=s.max_v,
            unit=s.unit, source=s.source, instance_type=s.instance_type,
        ))
    db.commit()
    return len(series)


# ---------------------------------------------------------------------------
# Right-sizing rules
# ---------------------------------------------------------------------------

@dataclass
class RightSizingVerdict:
    resource_id: str
    instance_type: str
    cpu_avg: float
    cpu_p95: float
    cpu_max: float
    mem_avg: Optional[float]
    verdict: str         # "downsize-large" | "downsize-1" | "ok" | "upsize"
    confidence: str
    rationale: str
    est_savings_pct: float


def evaluate_resource(rows: list[MetricSeries]) -> Optional[RightSizingVerdict]:
    cpu = next((r for r in rows if r.metric in ("CPUUtilization", "cpu", "Processor\\Total\\% Processor Time")), None)
    if not cpu:
        return None
    mem = next((r for r in rows if r.metric in ("MemoryUtilization", "MemoryUsed", "mem_used_percent")), None)

    cpu_avg = cpu.avg or 0.0
    cpu_p95 = cpu.p95 or cpu.max_v or 0.0
    cpu_max = cpu.max_v or 0.0
    mem_avg = mem.avg if mem else None

    # Aggressive downsize: very low utilisation
    if cpu_avg < 10 and cpu_p95 < 30 and cpu_max < 50:
        return RightSizingVerdict(
            resource_id=cpu.resource_id,
            instance_type=cpu.instance_type or "",
            cpu_avg=cpu_avg, cpu_p95=cpu_p95, cpu_max=cpu_max, mem_avg=mem_avg,
            verdict="downsize-large",
            confidence="high",
            rationale=(
                f"CPU avg {cpu_avg:.1f}% / p95 {cpu_p95:.1f}% / max {cpu_max:.1f}% — "
                f"resource is severely underutilised. Halving the size leaves a 2× "
                f"headroom on peak load."
            ),
            est_savings_pct=0.50,
        )
    # Conservative downsize
    if cpu_avg < 25 and cpu_p95 < 60:
        return RightSizingVerdict(
            resource_id=cpu.resource_id,
            instance_type=cpu.instance_type or "",
            cpu_avg=cpu_avg, cpu_p95=cpu_p95, cpu_max=cpu_max, mem_avg=mem_avg,
            verdict="downsize-1",
            confidence="medium",
            rationale=(
                f"CPU avg {cpu_avg:.1f}% / p95 {cpu_p95:.1f}% — "
                f"one size down keeps a >40% headroom against the p95."
            ),
            est_savings_pct=0.25,
        )
    # Hot resource — needs more capacity
    if cpu_avg > 70 or cpu_p95 > 92:
        return RightSizingVerdict(
            resource_id=cpu.resource_id,
            instance_type=cpu.instance_type or "",
            cpu_avg=cpu_avg, cpu_p95=cpu_p95, cpu_max=cpu_max, mem_avg=mem_avg,
            verdict="upsize",
            confidence="medium",
            rationale=(
                f"CPU avg {cpu_avg:.1f}% / p95 {cpu_p95:.1f}% — "
                f"resource is constrained. Upsize one tier or scale out to avoid "
                f"throttling and SLA risk. (Cost increases — not a savings move.)"
            ),
            est_savings_pct=-0.25,  # negative — flag, not a saving
        )
    return None  # OK as-is


def cost_for_resource(db: Session, invoice_id: int, resource_id: str) -> float:
    """Sum cost across line items that reference this resource_id."""
    rows = (db.query(LineItem)
              .filter(LineItem.invoice_id == invoice_id,
                      LineItem.resource_id == resource_id)
              .all())
    return sum(it.cost or 0.0 for it in rows)


def build_recommendations(db: Session, invoice: Invoice) -> tuple[list[Finding], list[Recommendation]]:
    """Walk all uploaded metrics for this invoice, evaluate right-sizing, and
    produce findings/recommendations. Existing rule-engine findings are
    preserved — these are additive (and source='utilization')."""
    rows: list[MetricSeries] = (db.query(MetricSeries)
                                  .filter(MetricSeries.invoice_id == invoice.id)
                                  .all())
    if not rows:
        return [], []
    by_resource: dict[str, list[MetricSeries]] = defaultdict(list)
    for r in rows:
        by_resource[r.resource_id].append(r)

    findings: list[Finding] = []
    recs: list[Recommendation] = []

    months = max(1.0, ((invoice.period_end - invoice.period_start).days + 1) / 30.0) \
             if invoice.period_start and invoice.period_end else 1.0

    n_idle = 0
    n_down = 0
    n_hot = 0
    total_savings = 0.0
    sample_evidence = []

    for rid, resource_rows in by_resource.items():
        verdict = evaluate_resource(resource_rows)
        if not verdict:
            continue
        cost = cost_for_resource(db, invoice.id, rid)
        monthly = cost / months if months > 0 else cost
        # If the line items don't reference this resource_id (synthetic data),
        # estimate cost from instance_type via a lookup table — fallback only.
        if monthly == 0 and verdict.instance_type:
            monthly = _ondemand_estimate(verdict.instance_type)

        savings = monthly * verdict.est_savings_pct if verdict.est_savings_pct > 0 else 0.0

        if verdict.verdict in ("downsize-large", "downsize-1"):
            n_idle += 1 if verdict.verdict == "downsize-large" else 0
            n_down += 1
            total_savings += savings
            target = _downsize_target(verdict.instance_type, verdict.verdict)
            recs.append(Recommendation(
                service="Amazon EC2" if (resource_rows[0].resource_type or "").lower() == "ec2"
                        else "Amazon RDS" if (resource_rows[0].resource_type or "").lower() == "rds"
                        else "Compute",
                kind="rightsize",
                title=f"Right-size {rid}: {verdict.instance_type or '?'} → {target or '1 size down'}",
                description=verdict.rationale + f" (Source: utilization metrics, source={resource_rows[0].source}.)",
                current_monthly=monthly,
                projected_monthly=monthly * (1 - verdict.est_savings_pct),
                est_monthly_savings=savings,
                confidence=verdict.confidence,
                effort="low",
            ))
            if len(sample_evidence) < 6:
                sample_evidence.append(
                    f"{rid} ({verdict.instance_type or '?'}): avg {verdict.cpu_avg:.0f}% / p95 {verdict.cpu_p95:.0f}%"
                )
        elif verdict.verdict == "upsize":
            n_hot += 1
            recs.append(Recommendation(
                service="Amazon EC2" if (resource_rows[0].resource_type or "").lower() == "ec2"
                        else "Amazon RDS" if (resource_rows[0].resource_type or "").lower() == "rds"
                        else "Compute",
                kind="rightsize",
                title=f"Hot resource {rid}: consider upsize / scale-out",
                description=verdict.rationale,
                current_monthly=monthly,
                projected_monthly=monthly * 1.25,
                est_monthly_savings=0.0,
                confidence=verdict.confidence,
                effort="medium",
            ))

    if n_idle + n_down > 0:
        findings.append(Finding(
            severity="high" if n_idle >= 3 else "medium",
            category="waste",
            title=f"{n_idle + n_down} resources are under-utilised",
            description=(
                f"Utilization data shows {n_idle} severely under-utilised + "
                f"{n_down - n_idle} mildly under-utilised resources. Right-sizing "
                f"these is mechanical — no architectural change."
            ),
            evidence="Examples — " + "; ".join(sample_evidence[:5]),
            est_monthly_savings=total_savings,
        ))
    if n_hot > 0:
        findings.append(Finding(
            severity="medium",
            category="capacity",
            title=f"{n_hot} resources are running hot (>70% CPU avg or >92% p95)",
            description="Reliability risk — upsize / horizontally scale before the next traffic surge.",
            evidence="See per-resource recommendations.",
            est_monthly_savings=0.0,
        ))

    return findings, recs


# Rough on-demand monthly cost for common instance types — used only when
# line-item-cost isn't directly attributable to the resource.
_ONDEMAND_MONTHLY = {
    "t3.micro": 7.5, "t3.small": 15, "t3.medium": 30, "t3.large": 60, "t3.xlarge": 120,
    "t4g.medium": 24, "t4g.large": 48, "t4g.xlarge": 96,
    "m5.large": 70, "m5.xlarge": 140, "m5.2xlarge": 280, "m5.4xlarge": 560,
    "m6i.large": 70, "m6i.xlarge": 140, "m6i.2xlarge": 280,
    "m7g.large": 56, "m7g.xlarge": 112, "m7g.2xlarge": 224,
    "c5.large": 62, "c5.xlarge": 124, "c5.2xlarge": 248,
    "c7g.large": 50, "c7g.xlarge": 100,
    "r5.large": 91, "r5.xlarge": 183, "r5.2xlarge": 365,
    "r7g.large": 73, "r7g.xlarge": 146,
    "db.m5.large": 124, "db.m5.xlarge": 248,
    "db.r5.large": 182, "db.r5.xlarge": 365,
    "db.t3.medium": 60, "db.t3.large": 120,
}


def _ondemand_estimate(instance_type: str) -> float:
    return _ONDEMAND_MONTHLY.get(instance_type, 0.0)


def _downsize_target(instance_type: str, verdict: str) -> str:
    if not instance_type:
        return ""
    parts = instance_type.split(".")
    if len(parts) != 2:
        return ""
    family, size = parts
    SIZES = ["nano", "micro", "small", "medium", "large", "xlarge",
             "2xlarge", "4xlarge", "8xlarge", "12xlarge", "16xlarge", "24xlarge"]
    if size not in SIZES:
        return ""
    idx = SIZES.index(size)
    step = 2 if verdict == "downsize-large" else 1
    new_idx = max(0, idx - step)
    return f"{family}.{SIZES[new_idx]}"


# ---------------------------------------------------------------------------
# Sample generator (no real CloudWatch needed)
# ---------------------------------------------------------------------------

def build_sample_for_aws_invoice(invoice: Invoice) -> list[ParsedSeries]:
    """Generate realistic sample utilization for the synthetic AWS sample
    invoice, distributed across its EC2/RDS line items."""
    import random
    rng = random.Random(42)
    end = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=14)

    out: list[ParsedSeries] = []

    # Walk EC2 line items, attach sample CPU/Memory series with realistic shape
    ec2_lines = [it for it in invoice.line_items
                 if it.service == "Amazon EC2" and it.instance_type and "Box" in (it.usage_type or "")]
    rds_lines = [it for it in invoice.line_items
                 if it.service == "Amazon RDS" and it.instance_type]

    # Distribute archetypes: 30% idle (avg 2-8%), 30% mildly underused (15-25%),
    # 30% normal (35-55%), 10% hot (75-90%).
    counter = 0
    for it in ec2_lines:
        n = max(1, int((it.usage_amount or 720) / 720))
        for _ in range(n):
            counter += 1
            rid = f"i-{format(counter * 0xC0FFEE, 'x')[:17]}"
            archetype = rng.choices(
                ["idle", "low", "normal", "hot"], weights=[3, 3, 3, 1], k=1
            )[0]
            if archetype == "idle":
                avg, p95, m = rng.uniform(2, 8), rng.uniform(10, 25), rng.uniform(20, 45)
            elif archetype == "low":
                avg, p95, m = rng.uniform(15, 25), rng.uniform(30, 55), rng.uniform(50, 70)
            elif archetype == "normal":
                avg, p95, m = rng.uniform(35, 55), rng.uniform(60, 78), rng.uniform(70, 88)
            else:
                avg, p95, m = rng.uniform(72, 88), rng.uniform(90, 96), rng.uniform(95, 99)

            out.append(ParsedSeries(
                resource_id=rid, resource_type="ec2", namespace="AWS/EC2",
                metric="CPUUtilization", period_start=start, period_end=end,
                sample_count=14 * 24,
                avg=round(avg, 1), p50=round(avg * 0.95, 1),
                p95=round(p95, 1), p99=round(min(99.5, p95 * 1.04), 1),
                min_v=round(max(0, avg * 0.4), 1), max_v=round(m, 1),
                unit="Percent", source="sample", instance_type=it.instance_type,
            ))
            # synthetic memory: roughly correlated with CPU
            mem_avg = max(15, min(90, avg * 1.2 + rng.uniform(-5, 12)))
            out.append(ParsedSeries(
                resource_id=rid, resource_type="ec2", namespace="CWAgent",
                metric="MemoryUtilization", period_start=start, period_end=end,
                sample_count=14 * 24,
                avg=round(mem_avg, 1), p50=round(mem_avg * 0.95, 1),
                p95=round(min(95, mem_avg * 1.3), 1), p99=round(min(99, mem_avg * 1.4), 1),
                min_v=round(max(5, mem_avg * 0.6), 1), max_v=round(min(99, mem_avg * 1.4), 1),
                unit="Percent", source="sample", instance_type=it.instance_type,
            ))

    # RDS — typically lower CPU, biased toward low utilisation
    for it in rds_lines:
        counter += 1
        rid = f"db-{format(counter * 0xBADBEEF, 'x')[:14]}"
        avg = rng.uniform(8, 22)
        p95 = avg * rng.uniform(2.0, 3.2)
        m = min(95, p95 * rng.uniform(1.05, 1.25))
        out.append(ParsedSeries(
            resource_id=rid, resource_type="rds", namespace="AWS/RDS",
            metric="CPUUtilization", period_start=start, period_end=end,
            sample_count=14 * 24,
            avg=round(avg, 1), p50=round(avg * 0.9, 1),
            p95=round(p95, 1), p99=round(p95 * 1.05, 1),
            min_v=round(avg * 0.4, 1), max_v=round(m, 1),
            unit="Percent", source="sample", instance_type=it.instance_type,
        ))
        connections = rng.uniform(4, 30)
        out.append(ParsedSeries(
            resource_id=rid, resource_type="rds", namespace="AWS/RDS",
            metric="DatabaseConnections", period_start=start, period_end=end,
            sample_count=14 * 24,
            avg=round(connections, 1), p50=round(connections, 1),
            p95=round(connections * 1.4, 1), p99=round(connections * 1.6, 1),
            min_v=round(connections * 0.4, 1), max_v=round(connections * 1.8, 1),
            unit="Count", source="sample", instance_type=it.instance_type,
        ))

    return out
