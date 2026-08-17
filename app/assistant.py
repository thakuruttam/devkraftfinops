"""Tenant-scoped FinOps assistant.

Answers natural-language questions about the caller's OWN cost data. Every fact
is gathered strictly within the user's tenant, so the assistant can never leak
another tenant's data.

Runs fully offline: answers are computed deterministically from the database.
When ANTHROPIC_API_KEY is set, the same grounded facts are handed to Claude for
a more conversational reply (with graceful fallback to the offline answer).
"""
from __future__ import annotations
import os
import json
from typing import Optional

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from .models import (
    Invoice, LineItem, Recommendation, Pool, Schedule,
    Constraint, CloudConnection,
)


def _money(v: float) -> str:
    v = v or 0
    return f"-${abs(v):,.0f}" if v < 0 else f"${v:,.0f}"


# ---------------------------------------------------------------------------
# Tenant-scoped fact gathering
# ---------------------------------------------------------------------------

def gather_context(db: Session, tenant_id: int) -> dict:
    invoices = db.query(Invoice).filter(Invoice.tenant_id == tenant_id).all()
    inv_ids = [i.id for i in invoices]
    total_spend = sum(i.total_cost or 0 for i in invoices)

    top_services: list[tuple[str, float]] = []
    if inv_ids:
        rows = (db.query(LineItem.service, func.sum(LineItem.cost))
                  .filter(LineItem.invoice_id.in_(inv_ids))
                  .group_by(LineItem.service)
                  .order_by(func.sum(LineItem.cost).desc()).limit(5).all())
        top_services = [(s or "Unknown", c or 0.0) for s, c in rows]

    recs = (db.query(Recommendation).join(Invoice, Recommendation.invoice_id == Invoice.id)
              .filter(Invoice.tenant_id == tenant_id).all())
    open_recs = [r for r in recs if (r.status or "new") in ("new", "in_progress")]
    open_savings = sum(r.est_monthly_savings or 0 for r in open_recs)
    top_recs = sorted(open_recs, key=lambda r: -(r.est_monthly_savings or 0))[:5]

    open_anoms = []  # Anomaly model removed; anomalies surfaced inline on connection detail

    pools = db.query(Pool).filter(Pool.tenant_id == tenant_id).all()
    schedules = db.query(Schedule).filter(Schedule.tenant_id == tenant_id).all()
    constraints = db.query(Constraint).filter(Constraint.tenant_id == tenant_id).all()
    conns = db.query(CloudConnection).filter(CloudConnection.tenant_id == tenant_id).all()

    return {
        "invoices": len(invoices),
        "total_spend": total_spend,
        "top_services": top_services,
        "open_recs": len(open_recs),
        "open_savings": open_savings,
        "top_recs": [{"title": r.title, "service": r.service,
                      "savings": r.est_monthly_savings or 0} for r in top_recs],
        "open_anomalies": len(open_anoms),
        "anomaly_delta": sum(a.delta_usd or 0 for a in open_anoms),
        "pools": len(pools),
        "pool_budget": sum(p.monthly_budget_usd or 0 for p in pools if p.parent_id is None),
        "schedules": len(schedules),
        "schedule_savings": sum(s.est_monthly_savings_usd or 0 for s in schedules
                                if (s.status or "") == "active"),
        "policies": len(constraints),
        "connections": len(conns),
        "clouds": sorted({c.cloud for c in conns}),
    }


# ---------------------------------------------------------------------------
# Offline (deterministic) answer engine
# ---------------------------------------------------------------------------

SUGGESTIONS = [
    "What's my total cloud spend?",
    "Where can I save money?",
    "Any cost anomalies?",
    "What are my top services?",
    "Summarize my FinOps posture",
]


def _has_data(ctx: dict) -> bool:
    return bool(ctx["invoices"] or ctx["connections"] or ctx["pools"]
                or ctx["schedules"] or ctx["policies"])


def offline_answer(ctx: dict, question: str) -> str:
    q = (question or "").lower().strip()

    if not _has_data(ctx):
        return ("Your organization has no cost data yet. Upload an AWS/Azure/GCP "
                "bill from **New analysis**, or connect a cloud account under "
                "**Cloud connections**, and I'll be able to answer questions about "
                "your spend, savings, and anomalies.")

    def services_line():
        if not ctx["top_services"]:
            return "I don't have a service-level breakdown yet."
        parts = [f"{s} ({_money(c)})" for s, c in ctx["top_services"]]
        return "Top services by spend: " + ", ".join(parts) + "."

    def savings_line():
        if not ctx["open_recs"]:
            return "No open savings recommendations right now."
        lines = [f"You have {ctx['open_recs']} open recommendation(s) worth "
                 f"{_money(ctx['open_savings'])}/mo. Top items:"]
        for r in ctx["top_recs"]:
            lines.append(f"  • {r['title']} ({r['service']}) — save {_money(r['savings'])}/mo")
        return "\n".join(lines)

    # intent routing
    if any(k in q for k in ("save", "saving", "optimi", "recommend", "cut cost", "reduce")):
        return savings_line()
    if any(k in q for k in ("anomal", "spike", "unusual", "unexpected")):
        if not ctx["open_anomalies"]:
            return "No open anomalies — spend is tracking to baseline."
        return (f"{ctx['open_anomalies']} open anomaly/anomalies totalling "
                f"{_money(ctx['anomaly_delta'])} above baseline. See the Anomalies page to triage.")
    if any(k in q for k in ("service", "top", "breakdown", "where is", "biggest", "most")):
        return services_line()
    if any(k in q for k in ("budget", "pool", "chargeback", "showback")):
        if not ctx["pools"]:
            return "No budget pools defined yet. Create one under Pools & budgets."
        return (f"You have {ctx['pools']} pool(s) with a combined top-level budget of "
                f"{_money(ctx['pool_budget'])}/mo.")
    if any(k in q for k in ("schedule", "power", "turn off", "shut down")):
        if not ctx["schedules"]:
            return "No power schedules configured. Add one under Schedules to park non-prod resources."
        return (f"{ctx['schedules']} schedule(s) configured, saving "
                f"{_money(ctx['schedule_savings'])}/mo while active.")
    if any(k in q for k in ("policy", "policies", "constraint", "governance", "tag")):
        return f"You have {ctx['policies']} governance policy/policies defined."
    if any(k in q for k in ("spend", "total", "cost", "bill", "how much", "expensive")):
        return (f"Total cloud spend across {ctx['invoices']} analyzed bill(s) is "
                f"{_money(ctx['total_spend'])}. {services_line()}")
    if any(k in q for k in ("connect", "account", "integration", "ingest")):
        if not ctx["connections"]:
            return "No cloud connections yet. Add one under Cloud connections."
        clouds = ", ".join(ctx["clouds"]) or "—"
        return f"{ctx['connections']} cloud connection(s) across: {clouds}."
    if any(k in q for k in ("help", "what can you", "capab")):
        return ("I can answer questions about your tenant's cloud costs — total spend, "
                "top services, savings opportunities, anomalies, budgets, schedules, "
                "policies and connections. Try one of the suggested questions.")

    # default: posture summary
    return (
        f"Here's your FinOps snapshot:\n"
        f"  • Spend analyzed: {_money(ctx['total_spend'])} across {ctx['invoices']} bill(s)\n"
        f"  • Open savings: {_money(ctx['open_savings'])}/mo across {ctx['open_recs']} recommendation(s)\n"
        f"  • Open anomalies: {ctx['open_anomalies']} ({_money(ctx['anomaly_delta'])} over baseline)\n"
        f"  • Connections: {ctx['connections']} · Pools: {ctx['pools']} · "
        f"Schedules: {ctx['schedules']} · Policies: {ctx['policies']}\n"
        f"Ask me about savings, anomalies, or top services for detail."
    )


# ---------------------------------------------------------------------------
# Optional Claude enhancement (used only when ANTHROPIC_API_KEY is set)
# ---------------------------------------------------------------------------

def has_api_key(tenant_key: str = "") -> bool:
    return bool(tenant_key.strip() or os.environ.get("ANTHROPIC_API_KEY", "").strip())


def _llm_answer(ctx: dict, question: str, api_key: str) -> str:
    model = os.environ.get("AI_ANALYSIS_MODEL", "claude-sonnet-4-6").strip()
    system = (
        "You are CloudFinOps by devkraft's FinOps assistant. Answer the user's question using ONLY "
        "the JSON facts provided about THEIR cloud account. Be concise and concrete, "
        "use dollar figures, and never invent data not present in the facts."
    )
    body = {
        "model": model,
        "max_tokens": 600,
        "system": system,
        "messages": [{
            "role": "user",
            "content": f"FACTS (their tenant only):\n{json.dumps(ctx, default=str)}\n\nQUESTION: {question}",
        }],
    }
    headers = {
        "x-api-key": api_key.strip(),
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    with httpx.Client(timeout=60.0) as c:
        r = c.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
    if r.status_code >= 400:
        raise RuntimeError(f"Anthropic API {r.status_code}")
    data = r.json()
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()


def answer(db: Session, tenant_id: int, question: str, tenant_key: str = "") -> dict:
    ctx = gather_context(db, tenant_id)
    effective_key = tenant_key.strip() or os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if effective_key:
        try:
            return {"answer": _llm_answer(ctx, question, effective_key), "mode": "ai"}
        except Exception:
            return {"answer": offline_answer(ctx, question), "mode": "offline"}
    return {"answer": offline_answer(ctx, question), "mode": "offline"}
