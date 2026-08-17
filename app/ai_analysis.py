"""
LLM-driven deep-dive analysis on top of the rule-based analyzer.

What it does
------------
Given an invoice (and any prior invoices for the same account), it builds a
structured prompt and asks Claude to produce:
  - an executive summary
  - month-over-month trend observations
  - specific right-sizing recommendations (current → target with savings)
  - a 30/60/90-day execution plan
  - clarifying questions for the engineering team

The output is JSON-typed so the UI can render structured exhibits.
"""
from __future__ import annotations
import json
import os
import time
from collections import defaultdict
from typing import Optional

import httpx
from sqlalchemy.orm import Session

from .models import Invoice, LineItem, Finding, Recommendation, AIInsight, MetricSeries
from . import ai_pricing


SYSTEM_PROMPT = """You are a senior cloud cost engineer at a top consultancy.
Your job is to analyse cloud bills and produce specific, actionable right-sizing
recommendations grounded in the data shown. You write for engineering leadership
— terse, evidence-led, no hand-waving.

Rules:
- Do not invent line items, instance types, or numbers not present in the input.
- Quantify monthly savings in USD wherever the input data permits.
- "confidence" must be one of: high (mechanical move, low risk),
  medium (drop-in but needs validation), low (requires more data or migration work).
- "effort" must be one of: low (config / API call), medium (some code or testing),
  high (architectural change).
- For right-sizing, be specific about instance families and counts.
- If `utilization_metrics` is present, treat it as ground truth for right-sizing.
  Cite specific resources by id and the avg/p95/max values that justify the move.
  CPU avg < 10% with p95 < 30% is a strong downsize signal; > 70% avg is upsize.
- If the input has trend data across multiple billing periods, reason about the
  trajectory and call out anomalies.
- If the rule engine already flagged a finding, don't restate it — build on it
  with a deeper recommendation or a more precise target.

Return ONLY a JSON object, no prose, no markdown fence, exactly matching:
{
  "executive_summary": "3-4 sentences written for a CTO.",
  "trend_observations": [
    {"observation": "...", "evidence": "..."}
  ],
  "rightsizing": [
    {
      "title": "...",
      "service": "Amazon EC2",
      "current_state": "8 × m5.large on-demand",
      "target_state": "8 × m7g.large with Compute Savings Plan",
      "rationale": "...",
      "est_monthly_savings_usd": 220.50,
      "confidence": "high|medium|low",
      "effort": "low|medium|high"
    }
  ],
  "plan_30_60_90": {
    "30": ["..."],
    "60": ["..."],
    "90": ["..."]
  },
  "questions_for_engineering": ["..."],
  "estimated_total_monthly_savings_usd": 0.0
}
"""


# ---- prompt builder --------------------------------------------------------

def _service_breakdown(invoice: Invoice) -> list[dict]:
    by_service: dict[str, float] = defaultdict(float)
    instance_types: dict[str, list[str]] = defaultdict(list)
    for it in invoice.line_items:
        by_service[it.service or "Unknown"] += it.cost or 0.0
        if it.instance_type:
            instance_types[it.service or "Unknown"].append(it.instance_type)
    total = sum(by_service.values()) or 1.0
    rows = []
    for svc, cost in sorted(by_service.items(), key=lambda kv: -kv[1]):
        # frequency-rank instance types
        seen: dict[str, int] = defaultdict(int)
        for t in instance_types.get(svc, []):
            seen[t] += 1
        top_instances = sorted(seen.items(), key=lambda kv: -kv[1])[:5]
        rows.append({
            "service": svc,
            "cost_usd": round(cost, 2),
            "share_pct": round(cost / total * 100, 1),
            "top_instance_types": [{"type": t, "count": c} for t, c in top_instances],
        })
    return rows


def _months_in(invoice: Invoice) -> float:
    if invoice.period_start and invoice.period_end:
        days = max(1, (invoice.period_end - invoice.period_start).days + 1)
        return max(1.0, days / 30.0)
    return 1.0


def _history_context(db: Session, invoice: Invoice, max_months: int = 6) -> tuple[list[dict], list[int]]:
    """Pull prior invoices for the same account_id (or any if no account)."""
    if not invoice.account_id:
        return [], []
    q = (db.query(Invoice)
           .filter(Invoice.account_id == invoice.account_id,
                   Invoice.cloud == invoice.cloud,
                   Invoice.id != invoice.id)
           .order_by(Invoice.period_start.desc().nullslast())
           .limit(max_months))
    rows = []
    ids = []
    for prev in q.all():
        by_service: dict[str, float] = defaultdict(float)
        for it in prev.line_items:
            by_service[it.service or "Unknown"] += it.cost or 0.0
        top3 = sorted(by_service.items(), key=lambda kv: -kv[1])[:3]
        rows.append({
            "period": (
                f"{prev.period_start.strftime('%b %Y')}" if prev.period_start
                else "unknown"
            ),
            "total_usd": round(prev.total_cost or 0, 2),
            "top_services": [{"service": s, "cost_usd": round(c, 2)} for s, c in top3],
        })
        ids.append(prev.id)
    return rows, ids


def build_prompt(db: Session, invoice: Invoice) -> tuple[str, list[int]]:
    months = _months_in(invoice)
    services = _service_breakdown(invoice)
    history, history_ids = _history_context(db, invoice)

    # existing rule engine output
    findings = [
        {"severity": f.severity, "title": f.title, "evidence": f.evidence,
         "est_monthly_savings_usd": round(f.est_monthly_savings or 0, 2)}
        for f in invoice.findings
    ]
    recs = [
        {"kind": r.kind, "service": r.service, "title": r.title,
         "current_monthly_usd": round(r.current_monthly or 0, 2),
         "projected_monthly_usd": round(r.projected_monthly or 0, 2),
         "est_monthly_savings_usd": round(r.est_monthly_savings or 0, 2),
         "confidence": r.confidence, "effort": r.effort}
        for r in sorted(invoice.recommendations,
                        key=lambda x: -(x.est_monthly_savings or 0))[:25]
    ]

    # Utilization metrics — group by resource, summarise CPU + memory + connections
    metric_rows: list[MetricSeries] = (
        db.query(MetricSeries).filter(MetricSeries.invoice_id == invoice.id).all()
    )
    utilization: list[dict] = []
    if metric_rows:
        by_res: dict[str, list[MetricSeries]] = defaultdict(list)
        for m in metric_rows:
            by_res[m.resource_id].append(m)
        for rid, rows in list(by_res.items())[:80]:  # cap context size
            entry = {
                "resource_id": rid,
                "resource_type": rows[0].resource_type,
                "instance_type": rows[0].instance_type,
                "source": rows[0].source,
            }
            for r in rows:
                entry[r.metric] = {
                    "avg": round(r.avg or 0, 1),
                    "p95": round(r.p95 or 0, 1),
                    "max": round(r.max_v or 0, 1),
                    "unit": r.unit,
                }
            utilization.append(entry)

    payload = {
        "cloud": invoice.cloud or "aws",
        "account_or_project": invoice.account_id or "(unknown)",
        "billing_period": {
            "start": invoice.period_start.isoformat() if invoice.period_start else None,
            "end": invoice.period_end.isoformat() if invoice.period_end else None,
        },
        "currency": invoice.currency or "USD",
        "total_cost_usd": round(invoice.total_cost or 0, 2),
        "months_covered": round(months, 2),
        "monthly_run_rate_usd": round((invoice.total_cost or 0) / months, 2),
        "service_breakdown": services,
        "historical_invoices_same_account": history,
        "rule_engine_findings": findings,
        "rule_engine_recommendations": recs,
        "utilization_metrics": utilization,
    }
    return json.dumps(payload, indent=2), history_ids


# ---- LLM call --------------------------------------------------------------

def _api_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY env var is not set. "
            "Restart the server with: ANTHROPIC_API_KEY=sk-ant-... ./run.sh"
        )
    return key


def _model_id() -> str:
    return os.environ.get("AI_ANALYSIS_MODEL", "claude-sonnet-4-6").strip()


async def call_claude(user_prompt: str, max_tokens: int = 2000) -> tuple[dict, dict]:
    """Returns (parsed_json, usage_meta)."""
    api_key = _api_key()
    model = _model_id()
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "system": [
            {"type": "text", "text": SYSTEM_PROMPT,
             "cache_control": {"type": "ephemeral"}},
        ],
        "messages": [
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=180.0) as c:
        r = await c.post("https://api.anthropic.com/v1/messages",
                         headers=headers, json=body)
    duration_ms = int((time.perf_counter() - started) * 1000)
    if r.status_code >= 400:
        raise RuntimeError(f"Anthropic API {r.status_code}: {r.text[:500]}")
    data = r.json()
    text = ""
    for block in data.get("content", []):
        if block.get("type") == "text":
            text += block.get("text", "")
    # strip optional markdown fence the model may add despite instructions
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t[3:]
        if t.endswith("```"):
            t = t.rsplit("```", 1)[0]
    parsed = json.loads(t)
    usage = data.get("usage", {})
    in_tok = int(usage.get("input_tokens", 0)) + int(usage.get("cache_read_input_tokens", 0))
    out_tok = int(usage.get("output_tokens", 0))
    cost = ai_pricing.cost_for(
        ai_pricing.by_id(model) or ai_pricing.by_id("claude-sonnet-4-6"),
        ai_pricing.Scenario(
            input_tokens_per_request=in_tok,
            output_tokens_per_request=out_tok,
            requests_per_month=1,
        ),
    ).monthly_cost
    return parsed, {
        "model": model,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_usd": round(cost, 6),
        "latency_ms": duration_ms,
    }


# ---- entry point used by the FastAPI route --------------------------------

async def generate_for_invoice(db: Session, invoice: Invoice) -> AIInsight:
    user_prompt, history_ids = build_prompt(db, invoice)
    parsed, meta = await call_claude(user_prompt)

    existing = db.query(AIInsight).filter(AIInsight.invoice_id == invoice.id).first()
    if existing:
        existing.model = meta["model"]
        existing.payload = json.dumps(parsed)
        existing.input_tokens = meta["input_tokens"]
        existing.output_tokens = meta["output_tokens"]
        existing.cost_usd = meta["cost_usd"]
        existing.latency_ms = meta["latency_ms"]
        existing.history_invoice_ids = json.dumps(history_ids)
        db.commit(); db.refresh(existing)
        return existing

    row = AIInsight(
        invoice_id=invoice.id,
        model=meta["model"],
        payload=json.dumps(parsed),
        input_tokens=meta["input_tokens"],
        output_tokens=meta["output_tokens"],
        cost_usd=meta["cost_usd"],
        latency_ms=meta["latency_ms"],
        history_invoice_ids=json.dumps(history_ids),
    )
    db.add(row); db.commit(); db.refresh(row)
    return row


def has_api_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


# ---- mock fallback (when no API key is configured) -------------------------

def mock_analysis_for_invoice(db: Session, invoice: Invoice) -> AIInsight:
    """Generates a static, deterministic analysis without calling any LLM.
    Used when ANTHROPIC_API_KEY isn't configured so the UI can still demo."""
    services = _service_breakdown(invoice)
    history, history_ids = _history_context(db, invoice)
    monthly = (invoice.total_cost or 0) / _months_in(invoice)

    top_svc = services[0]["service"] if services else "(no services)"
    top_share = services[0]["share_pct"] if services else 0
    top_cost = services[0]["cost_usd"] if services else 0

    rule_findings = list(invoice.findings)
    rule_recs = sorted(invoice.recommendations,
                       key=lambda r: -(r.est_monthly_savings or 0))

    # Utilization-grounded right-sizing — pull from MetricSeries when present
    metric_rows = (db.query(MetricSeries)
                     .filter(MetricSeries.invoice_id == invoice.id).all())
    util_idle_examples: list[str] = []
    util_hot_examples: list[str] = []
    util_count = 0
    if metric_rows:
        from . import metrics as _metrics
        by_res: dict[str, list[MetricSeries]] = defaultdict(list)
        for m in metric_rows:
            by_res[m.resource_id].append(m)
        util_count = len(by_res)
        for rid, rows in by_res.items():
            v = _metrics.evaluate_resource(rows)
            if not v: continue
            if v.verdict in ("downsize-large", "downsize-1") and len(util_idle_examples) < 5:
                util_idle_examples.append(
                    f"{rid} ({v.instance_type}): avg {v.cpu_avg:.0f}% / p95 {v.cpu_p95:.0f}%"
                )
            elif v.verdict == "upsize" and len(util_hot_examples) < 3:
                util_hot_examples.append(
                    f"{rid} ({v.instance_type}): avg {v.cpu_avg:.0f}% / p95 {v.cpu_p95:.0f}% (hot)"
                )

    # Build trend observations from history
    trends = []
    if history:
        prev = history[0]["total_usd"]
        delta = (invoice.total_cost or 0) - prev
        delta_pct = (delta / prev * 100) if prev else 0
        trends.append({
            "observation": (
                f"Bill {'rose' if delta > 0 else 'fell'} ${abs(delta):,.0f} "
                f"({delta_pct:+.0f}%) versus prior period."
            ),
            "evidence": f"This period: ${invoice.total_cost:,.0f}. Prior: ${prev:,.0f}.",
        })
    if len(history) >= 3:
        totals = [invoice.total_cost or 0] + [h["total_usd"] for h in history[:3]]
        trends.append({
            "observation": "4-month trajectory available for trend forecasting.",
            "evidence": "Run-rates: " + ", ".join(f"${t:,.0f}" for t in reversed(totals)),
        })

    rightsize = []
    for r in rule_recs[:6]:
        if r.kind in ("rightsize", "commitment", "architecture"):
            rightsize.append({
                "title": r.title,
                "service": r.service,
                "current_state": f"${r.current_monthly:,.0f}/mo current",
                "target_state": f"${r.projected_monthly:,.0f}/mo target",
                "rationale": (r.description or "")[:300],
                "est_monthly_savings_usd": round(r.est_monthly_savings or 0, 2),
                "confidence": r.confidence or "medium",
                "effort": r.effort or "medium",
            })

    summary_lines = []
    summary_lines.append(
        f"This {invoice.cloud or 'AWS'} bill totals ${invoice.total_cost:,.0f} "
        f"for the period, with {top_svc} accounting for {top_share:.0f}% (${top_cost:,.0f})."
    )
    if util_count and util_idle_examples:
        summary_lines.append(
            f"Utilization data covers {util_count} resources; {len(util_idle_examples)}+ "
            f"are running well under capacity (e.g. {util_idle_examples[0]})."
        )
    if rule_findings:
        summary_lines.append(
            f"The rule engine surfaced {len(rule_findings)} findings; the highest-ROI fix "
            f"is '{rule_findings[0].title}'."
        )
    summary_lines.append(
        f"Combined right-sizing and commitment opportunities are estimated at "
        f"${sum(r['est_monthly_savings_usd'] for r in rightsize):,.0f}/month."
    )

    if util_idle_examples:
        trends.append({
            "observation": "CloudWatch evidence: multiple resources are sustained-idle.",
            "evidence": "; ".join(util_idle_examples[:5]),
        })
    if util_hot_examples:
        trends.append({
            "observation": "Capacity risk: hot resources at >70% sustained CPU.",
            "evidence": "; ".join(util_hot_examples),
        })

    payload = {
        "executive_summary": " ".join(summary_lines),
        "trend_observations": trends,
        "rightsizing": rightsize,
        "plan_30_60_90": {
            "30": [r["title"] for r in rightsize if r["effort"] == "low"][:4],
            "60": [r["title"] for r in rightsize if r["effort"] == "medium"][:4],
            "90": [r["title"] for r in rightsize if r["effort"] == "high"][:3]
                  or ["Reassess after Day-30 + Day-60 wins are realized."],
        },
        "questions_for_engineering": [
            f"Which {top_svc} workloads have steady 24×7 utilisation vs spiky / event-driven?",
            "What is the current Savings Plan / Reserved Instance commitment level?",
            "Are any compute-heavy services candidates for ARM (Graviton) migration?",
            "Which environments (prod / staging / dev) drive the bulk of this spend?",
        ],
        "estimated_total_monthly_savings_usd": sum(
            r["est_monthly_savings_usd"] for r in rightsize
        ),
        "_generated": "mock",
    }

    existing = db.query(AIInsight).filter(AIInsight.invoice_id == invoice.id).first()
    if existing:
        existing.model = "mock"
        existing.payload = json.dumps(payload)
        existing.input_tokens = 0
        existing.output_tokens = 0
        existing.cost_usd = 0.0
        existing.latency_ms = 0
        existing.history_invoice_ids = json.dumps(history_ids)
        db.commit(); db.refresh(existing)
        return existing

    row = AIInsight(
        invoice_id=invoice.id, model="mock", payload=json.dumps(payload),
        input_tokens=0, output_tokens=0, cost_usd=0.0, latency_ms=0,
        history_invoice_ids=json.dumps(history_ids),
    )
    db.add(row); db.commit(); db.refresh(row)
    return row
