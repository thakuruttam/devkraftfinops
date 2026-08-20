from __future__ import annotations
import csv
import io
import json
import os
import secrets
import statistics
from collections import defaultdict, Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request, UploadFile, File, Form, Depends, HTTPException, Response
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from .db import init_db, get_db, SessionLocal
from .models import (
    Invoice, LineItem, Finding, Recommendation,
    AIInsight, MetricSeries,
    Pool, Constraint, ConstraintViolation, Schedule,
    User, CloudConnection, Tenant, PasswordReset,
)
import smtplib
from email.mime.text import MIMEText

from . import parser as parser_mod
from . import analyzer as analyzer_mod
from . import ai_analysis
from . import ai_pricing
from . import metrics as metrics_mod
from . import auth as auth_mod
from . import assistant as assistant_mod


BASE_DIR = Path(__file__).parent
app = FastAPI(
    title="CloudFinOps by devkraft · FinOps Autopilot",
    description="Cloud cost analytics across AWS / Azure / GCP.",
    version="0.2.0",
)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@app.on_event("startup")
def _startup():
    init_db()
    # Add new columns to existing tables (SQLite doesn't auto-migrate on create_all)
    from .db import engine
    with engine.connect() as con:
        for stmt in [
            "ALTER TABLE tenants ADD COLUMN anthropic_api_key TEXT",
            "ALTER TABLE cloud_connections ADD COLUMN extra_config TEXT",
        ]:
            try:
                con.execute(__import__("sqlalchemy").text(stmt))
                con.commit()
            except Exception:
                pass  # column already exists


def _send_email(to_addr: str, subject: str, body_html: str) -> bool:
    """Send via SMTP if SMTP_HOST is set, otherwise print to console."""
    host = os.environ.get("SMTP_HOST", "").strip()
    if not host:
        print(f"[email] To:{to_addr} | {subject}\n{body_html}")
        return False
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER", "")
    pwd  = os.environ.get("SMTP_PASS", "")
    from_addr = os.environ.get("SMTP_FROM", user or "noreply@cloudfinops.devkraft.ai")
    msg = MIMEText(body_html, "html")
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_addr
    try:
        with smtplib.SMTP(host, port) as smtp:
            smtp.ehlo()
            if port != 25:
                smtp.starttls()
            if user and pwd:
                smtp.login(user, pwd)
            smtp.sendmail(from_addr, [to_addr], msg.as_string())
        return True
    except Exception as exc:
        print(f"[email-error] {exc}")
        return False


# Routes reachable without a session. Everything else requires authentication.
#   - auth pages + the marketing landing page
#   - static assets, OpenAPI docs
#   - the /v1/* proxy data-plane (authenticates via project API key, not session)
_PUBLIC_PREFIXES = (
    "/login", "/signup", "/forgot-password", "/reset-password", "/logout",
    "/static/", "/docs", "/redoc", "/openapi.json", "/favicon", "/landing",
)


def _is_public(path: str) -> bool:
    return any(path == p or path.startswith(p) for p in _PUBLIC_PREFIXES)


# RBAC: owner > admin > member > viewer. Viewers are read-only; admin+ manage
# members and org settings; owner additionally owns billing / org lifecycle.
ROLE_ORDER = {"viewer": 0, "member": 1, "admin": 2, "owner": 3}


def _role_rank(role: Optional[str]) -> int:
    return ROLE_ORDER.get(role or "viewer", 0)


# Attach current_user to every request and enforce authentication centrally.
# Gated routes can rely on request.state.current_user being present.
@app.middleware("http")
async def _attach_user(request: Request, call_next):
    user = auth_mod.resolve_user(request)
    request.state.current_user = user
    # Sidebar connections grouped by cloud
    if user:
        _db = SessionLocal()
        try:
            _conns = _db.query(CloudConnection).filter(
                CloudConnection.tenant_id == user.tenant_id
            ).order_by(CloudConnection.cloud, CloudConnection.display_name).all()
            request.state.sidebar_connections = _conns
        except Exception:
            request.state.sidebar_connections = []
        finally:
            _db.close()
    else:
        request.state.sidebar_connections = []
    path = request.url.path
    if user is None and not _is_public(path):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Authentication required"}, status_code=401)
        if path == "/":
            return RedirectResponse(url="/landing", status_code=303)
        return RedirectResponse(url=f"/login?next={path}", status_code=303)
    if (user is not None and request.method in ("POST", "PUT", "PATCH", "DELETE")
            and _role_rank(user.role) < ROLE_ORDER["member"]
            and path not in ("/logout", "/assistant/ask", "/ai-costs/calculate")):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Your role is read-only."}, status_code=403)
        return HTMLResponse(
            "<h1>403 — read-only role</h1><p>Your role can't make changes. "
            "Ask an admin for Member access. <a href=\"/\">Back</a></p>",
            status_code=403)
    return await call_next(request)


# ----- helpers ---------------------------------------------------------------

def current_user(request: Request) -> User:
    """Current authenticated user. The auth middleware guarantees a session on
    every gated route, so this is non-None there; raise defensively otherwise."""
    u = getattr(request.state, "current_user", None)
    if u is None:
        raise HTTPException(401, "Authentication required")
    return u


def _owned(db: Session, model, obj_id: int, user: User):
    """Fetch a tenant-owned row by id, scoped to the caller's tenant. Returns 404
    for missing *or* cross-tenant ids — closing IDOR on every by-id route."""
    obj = (db.query(model)
             .filter(model.id == obj_id, model.tenant_id == user.tenant_id)
             .first())
    if obj is None:
        raise HTTPException(404, "Not found")
    return obj


def require_admin(request: Request) -> User:
    """Dependency: caller must be admin or owner. For member/org management."""
    u = current_user(request)
    if _role_rank(u.role) < ROLE_ORDER["admin"]:
        raise HTTPException(403, "Requires admin role")
    return u


def _persist_invoice(db: Session, parsed: parser_mod.ParseResult, filename: str,
                     tenant_id: int) -> Invoice:
    inv = Invoice(
        tenant_id=tenant_id,
        filename=filename,
        source_format=parsed.source_format,
        cloud=parsed.cloud,
        account_id=parsed.account_id,
        currency=parsed.currency,
        period_start=parsed.period_start,
        period_end=parsed.period_end,
        total_cost=parsed.total_cost,
        line_count=len(parsed.lines),
    )
    db.add(inv)
    db.flush()

    for pl in parsed.lines:
        db.add(LineItem(
            invoice_id=inv.id,
            service=pl.service,
            usage_type=pl.usage_type,
            operation=pl.operation,
            resource_id=pl.resource_id,
            instance_type=pl.instance_type,
            region=pl.region,
            line_item_type=pl.line_item_type,
            usage_amount=pl.usage_amount,
            usage_unit=pl.usage_unit,
            cost=pl.cost,
            usage_date=pl.usage_date,
        ))
    db.commit()
    db.refresh(inv)
    analyzer_mod.analyze(db, inv)
    db.refresh(inv)
    return inv


def _months(inv: Invoice) -> float:
    if inv.period_start and inv.period_end:
        days = max(1, (inv.period_end - inv.period_start).days + 1)
        return max(1.0, days / 30.0)
    return 1.0


def _format_money(v: float, currency: str = "USD") -> str:
    sign = "-" if v < 0 else ""
    sym = "$" if currency == "USD" else f"{currency} "
    return f"{sign}{sym}{abs(v):,.0f}"


templates.env.filters["money"] = _format_money


def _has_aws_creds(conn) -> bool:
    """True when an AWS connection has enough credentials to call AWS APIs."""
    if getattr(conn, "cloud", None) != "aws":
        return False
    if conn.sync_method == "iam_access_key" and conn.aws_access_key_id:
        return True
    if conn.sync_method in ("iam_role", "cur_s3") and conn.role_arn:
        return True
    return False


def _aws_credentials(conn) -> tuple:
    """Return (access_key_id, secret_key, session_token|None).
    Assumes the cross-account IAM role via STS for role-based connections."""
    if conn.sync_method in ("iam_role", "cur_s3") and conn.role_arn:
        try:
            import boto3
            sts = boto3.client("sts", region_name="us-east-1")
            assume_kwargs: dict = {
                "RoleArn": conn.role_arn,
                "RoleSessionName": "cloudfinops",
            }
            if conn.external_id:
                assume_kwargs["ExternalId"] = conn.external_id
            assume = sts.assume_role(**assume_kwargs)
            creds = assume["Credentials"]
            return creds["AccessKeyId"], creds["SecretAccessKey"], creds["SessionToken"]
        except Exception as exc:
            raise RuntimeError(f"Could not assume IAM role {conn.role_arn}: {exc}")
    return conn.aws_access_key_id or "", conn.aws_secret_access_key or "", None


import time as _time

# In-process cache for the expensive multi-query live billing fetches (5-6 API
# calls each). Keyed by (cloud, connection_id, kind) so plain navigation between
# pages reuses the last pull instead of re-hitting the cloud API every time —
# Azure Cost Management in particular throttles hard on repeated queries within
# a short window. "Sync now" / "Sync all" bypass this and always invalidate it,
# so an explicit refresh always gets (and then serves) genuinely fresh numbers.
_LIVE_BILLING_CACHE: dict[tuple, tuple[float, object, bool]] = {}
_LIVE_BILLING_TTL_SECONDS = 600        # reuse window for a successful fetch
_LIVE_BILLING_ERROR_TTL_SECONDS = 120  # backoff window for a failed fetch — an API
# that's already rate-limiting us (e.g. Azure 429) must not be hit again on every
# page load; that only extends the throttle. Re-raise the same cached error instead
# until this window passes, then try for real again.


def _cached_billing_fetch(cache_key: tuple, fetch_fn):
    hit = _LIVE_BILLING_CACHE.get(cache_key)
    now = _time.time()
    if hit:
        ts, value, is_error = hit
        ttl = _LIVE_BILLING_ERROR_TTL_SECONDS if is_error else _LIVE_BILLING_TTL_SECONDS
        age = now - ts
        if age < ttl:
            print(f"[azure-debug] cache HIT {cache_key} age={age:.0f}s is_error={is_error} "
                  f"(serving without calling the API)", flush=True)
            if is_error:
                raise value
            return value
    print(f"[azure-debug] cache MISS {cache_key} — calling live API now", flush=True)
    try:
        value = fetch_fn()
    except Exception as exc:
        _LIVE_BILLING_CACHE[cache_key] = (now, exc, True)
        raise
    _LIVE_BILLING_CACHE[cache_key] = (now, value, False)
    return value


def _invalidate_billing_cache(conn_id: int) -> None:
    for k in list(_LIVE_BILLING_CACHE):
        if k[1] == conn_id:
            del _LIVE_BILLING_CACHE[k]


def _fetch_aws_billing_detail(access_key_id: str, secret_key: str,
                               session_token: Optional[str] = None,
                               range_start=None, range_end=None) -> dict:
    """Fetch per-service, per-region, and daily cost breakdown from AWS Cost Explorer.
    range_start/range_end (date objects, inclusive), if given, override the
    default "month to date" window — "prior period" becomes the immediately
    preceding window of the same length, not necessarily the calendar month."""
    try:
        import boto3
        from botocore.exceptions import ClientError, NoCredentialsError
    except ImportError:
        raise RuntimeError("boto3 not installed.")

    _tok = {"aws_session_token": session_token} if session_token else {}
    ce = boto3.client(
        "ce",
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_key,
        region_name="us-east-1",
        **_tok,
    )

    today = datetime.utcnow().date()
    if range_start and range_end:
        start = range_start
        end = range_end + timedelta(days=1)                 # exclusive upper bound
        period_days = (range_end - range_start).days + 1
        prev_end = range_start
        prev_start = range_start - timedelta(days=period_days)
        days_elapsed = period_days
    else:
        start = today.replace(day=1)                        # 1st of current month
        end = today + timedelta(days=1)                     # exclusive end (includes today)
        prev_last = start - timedelta(days=1)               # last day of prev month
        prev_start = prev_last.replace(day=1)               # 1st of prev month
        prev_day = min(today.day, prev_last.day)
        prev_end = prev_start.replace(day=prev_day) + timedelta(days=1)
        days_elapsed = max(1, today.day)

    try:
        resp_svc = ce.get_cost_and_usage(
            TimePeriod={"Start": str(start), "End": str(end)},
            Granularity="MONTHLY",
            Metrics=["UnblendedCost", "UsageQuantity"],
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
        )
        resp_region = ce.get_cost_and_usage(
            TimePeriod={"Start": str(start), "End": str(end)},
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
            GroupBy=[{"Type": "DIMENSION", "Key": "REGION"}],
        )
        resp_daily = ce.get_cost_and_usage(
            TimePeriod={"Start": str(start), "End": str(end)},
            Granularity="DAILY",
            Metrics=["UnblendedCost"],
        )
        resp_prev = ce.get_cost_and_usage(
            TimePeriod={"Start": str(prev_start), "End": str(prev_end)},
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
        )
        resp_prev_svc = ce.get_cost_and_usage(
            TimePeriod={"Start": str(prev_start), "End": str(prev_end)},
            Granularity="MONTHLY", Metrics=["UnblendedCost"],
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
        )
    except (ClientError, NoCredentialsError) as e:
        raise RuntimeError(str(e))

    # By service. Note: AWS reports one UsageQuantity per service group even
    # though a service (e.g. EC2: instance-hours, EBS GB-months, data
    # transfer GB) can span several incompatible usage types underneath —
    # this is the same simplification AWS's own Cost Explorer console makes
    # at the SERVICE grouping level; a fully precise breakdown would need
    # grouping by USAGE_TYPE instead, which explodes into many more rows.
    services = []
    for result in resp_svc.get("ResultsByTime", []):
        for g in result.get("Groups", []):
            cost = float(g["Metrics"]["UnblendedCost"]["Amount"])
            if cost > 0.01:
                uq = g["Metrics"].get("UsageQuantity", {})
                services.append({
                    "name": g["Keys"][0], "cost": round(cost, 2),
                    "usage_amount": round(float(uq.get("Amount", 0)), 2),
                    "usage_unit": uq.get("Unit", ""),
                })
    services.sort(key=lambda x: -x["cost"])

    services_prev = []
    for result in resp_prev_svc.get("ResultsByTime", []):
        for g in result.get("Groups", []):
            cost = float(g["Metrics"]["UnblendedCost"]["Amount"])
            if cost > 0.01:
                services_prev.append({"name": g["Keys"][0], "cost": round(cost, 2)})
    services_prev.sort(key=lambda x: -x["cost"])

    # By region
    regions = []
    for result in resp_region.get("ResultsByTime", []):
        for g in result.get("Groups", []):
            cost = float(g["Metrics"]["UnblendedCost"]["Amount"])
            if cost > 0.01:
                regions.append({"name": g["Keys"][0] or "Global / No region", "cost": round(cost, 2)})
    regions.sort(key=lambda x: -x["cost"])

    # Daily trend
    daily = []
    for r in resp_daily.get("ResultsByTime", []):
        daily.append({
            "date": r["TimePeriod"]["Start"],
            "cost": round(float(r["Total"]["UnblendedCost"]["Amount"]), 2),
        })

    total = sum(s["cost"] for s in services)
    prev_total = sum(
        float(r["Total"]["UnblendedCost"]["Amount"])
        for r in resp_prev.get("ResultsByTime", [])
    )
    change_pct = ((total - prev_total) / prev_total * 100) if prev_total > 0 else 0

    return {
        "total": round(total, 2),
        "prev_total": round(prev_total, 2),
        "change_pct": round(change_pct, 1),
        "daily_avg": round(total / days_elapsed, 2),
        "by_service": services[:15],
        "by_service_prev": services_prev[:15],
        "by_region": regions[:10],
        "daily": daily,
        "currency": "USD",  # AWS Cost Explorer always reports in USD regardless of account settings
    }


def _fetch_aws_spend_via_keys(access_key_id: str, secret_key: str,
                               session_token: Optional[str] = None) -> float:
    """Call AWS Cost Explorer and return MTD unblended spend."""
    try:
        import boto3
        from botocore.exceptions import ClientError, NoCredentialsError
    except ImportError:
        raise RuntimeError("boto3 is not installed. Add it to requirements.txt and restart.")

    _tok = {"aws_session_token": session_token} if session_token else {}
    client = boto3.client(
        "ce",
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_key,
        region_name="us-east-1",
        **_tok,
    )

    today = datetime.utcnow().date()
    start = today.replace(day=1)          # 1st of current month
    end = today + timedelta(days=1)       # exclusive end (includes today)

    try:
        resp = client.get_cost_and_usage(
            TimePeriod={"Start": str(start), "End": str(end)},
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
        )
    except (ClientError, NoCredentialsError) as e:
        raise RuntimeError(str(e))

    total = sum(
        float(r["Total"]["UnblendedCost"]["Amount"])
        for r in resp.get("ResultsByTime", [])
    )
    return total


# ---- Azure helpers ----------------------------------------------------------

def _azlog(msg: str) -> None:
    print(f"[azure-debug] {datetime.utcnow().isoformat(timespec='seconds')}Z {msg}", flush=True)


def _fetch_azure_token(azure_tenant_id: str, client_id: str, client_secret: str) -> str:
    import httpx
    _azlog(f"token request · tenant={azure_tenant_id} client={client_id}")
    resp = httpx.post(
        f"https://login.microsoftonline.com/{azure_tenant_id}/oauth2/v2.0/token",
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "https://management.azure.com/.default",
        },
        timeout=15,
    )
    _azlog(f"token response · status={resp.status_code}")
    if resp.status_code != 200:
        err = resp.json().get("error_description") or resp.text[:300]
        _azlog(f"token FAILED · {err}")
        raise RuntimeError(f"Azure auth failed: {err}")
    return resp.json()["access_token"]


def _azure_retry_after_seconds(resp) -> float:
    """Azure's Cost Management 429s carry the real wait time under a
    per-quota-bucket header (e.g. ...-clienttype-retry-after), not the
    standard Retry-After — check every *-retry-after header it sends and
    take the largest, since multiple quota buckets can be exhausted at once."""
    waits = []
    for k, v in resp.headers.items():
        if k.lower() == "retry-after" or k.lower().endswith("-retry-after"):
            try:
                waits.append(float(v))
            except ValueError:
                pass
    return max(waits) if waits else 10.0


def _azure_cost_query(token: str, subscription_id: str, body: dict, retry: bool = True) -> dict:
    import httpx
    url = (
        f"https://management.azure.com/subscriptions/{subscription_id}"
        "/providers/Microsoft.CostManagement/query?api-version=2023-11-01"
    )
    dims = body.get("dataset", {}).get("grouping")
    gran = body.get("dataset", {}).get("granularity")

    attempts = (1, 2) if retry else (1,)
    for attempt in attempts:
        _azlog(f"cost query → sub={subscription_id} grouping={dims} granularity={gran} "
               f"period={body.get('timePeriod')} attempt={attempt}")
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=body,
            timeout=30,
        )
        _azlog(f"cost query ← status={resp.status_code}")
        if resp.status_code == 429:
            wait = _azure_retry_after_seconds(resp)
            _azlog(f"429 (attempt {attempt}) — Azure says retry after {wait}s · body={resp.text[:300]}")
            if retry and attempt == 1 and wait <= 65:
                # The 5-query billing-detail fetch fires in a tight loop and can
                # easily exhaust Azure's small per-quota-bucket allowance on the
                # very first call — a short, bounded wait-and-retry here clears
                # that instead of failing the whole page on a transient 429.
                _time.sleep(wait)
                continue
            wait_msg = f"try again in {wait:.0f}s" if wait else "try again in a few minutes"
            raise RuntimeError(f"Azure API rate-limited — {wait_msg}.")
        if resp.status_code == 202:
            raise RuntimeError("Azure query queued but not yet ready — try again shortly.")
        if resp.status_code not in (200, 201):
            _azlog(f"error BODY: {resp.text[:500]}")
            raise RuntimeError(f"Azure Cost Management error {resp.status_code}: {resp.text[:300]}")
        return resp.json()


def _azure_parse_rows(data: dict, group_col: str = None) -> list:
    props = data.get("properties", {})
    cols = [c["name"].lower() for c in props.get("columns", [])]
    rows = props.get("rows", [])
    cost_idx = next((i for i, c in enumerate(cols) if c in ("cost", "pretaxcost", "amortizedcost")), 0)
    date_idx = next((i for i, c in enumerate(cols) if c == "usagedate"), -1)
    currency_idx = next((i for i, c in enumerate(cols) if c == "currency"), -1)
    group_idx = -1
    if group_col:
        group_idx = next((i for i, c in enumerate(cols) if group_col.lower() in c.lower()), -1)
    results = []
    for row in rows:
        cost = float(row[cost_idx]) if row[cost_idx] is not None else 0.0
        entry: dict = {"cost": round(cost, 2)}
        if group_idx >= 0:
            entry["name"] = str(row[group_idx]) if row[group_idx] else "Unknown"
        if date_idx >= 0:
            raw = str(int(row[date_idx]))
            entry["date"] = f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}" if len(raw) == 8 else raw[:10]
        if currency_idx >= 0 and row[currency_idx]:
            entry["currency"] = str(row[currency_idx])
        results.append(entry)
    return results


def _azure_rows_currency(rows: list, default: str = "USD") -> str:
    """Azure Cost Management returns the billing currency per row (it's whatever
    the subscription actually bills in — often not USD, e.g. INR) — pull it off
    the first row that has one rather than assuming USD."""
    for r in rows:
        if r.get("currency"):
            return r["currency"]
    return default


def _fetch_azure_billing_detail(azure_tenant_id: str, subscription_id: str,
                                 client_id: str, client_secret: str, retry: bool = True,
                                 range_start=None, range_end=None) -> dict:
    """range_start/range_end (date objects, inclusive), if given, override the
    default "month to date" window — "prior period" becomes the immediately
    preceding window of the same length, not necessarily the calendar month."""
    token = _fetch_azure_token(azure_tenant_id, client_id, client_secret)
    today = datetime.utcnow().date()
    if range_start and range_end:
        start = range_start
        end = range_end                                   # Azure's "to" already includes the full day
        period_days = (range_end - range_start).days + 1
        prev_end = range_start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=period_days - 1)
        days_elapsed = period_days
    else:
        start = today.replace(day=1)
        end = today
        prev_last = start - timedelta(days=1)
        prev_start = prev_last.replace(day=1)
        prev_day = min(today.day, prev_last.day)
        prev_end = prev_start.replace(day=prev_day)
        days_elapsed = max(1, today.day)

    def _body(fr, to, group_dim=None, granularity="None"):
        b = {
            "type": "Usage",
            "timeframe": "Custom",
            "timePeriod": {"from": f"{fr}T00:00:00+00:00", "to": f"{to}T23:59:59+00:00"},
            "dataset": {
                "granularity": granularity,
                "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
            },
        }
        if group_dim:
            b["dataset"]["grouping"] = [{"type": "Dimension", "name": group_dim}]
        return b

    # Cost + UsageQuantity together for the by-service table — Azure's Query
    # API doesn't reliably return a unit-of-measure alongside an aggregate
    # UsageQuantity, so this is a bare number without a unit label (surfaced
    # honestly as such in the UI, rather than guessing a unit that could be
    # wrong).
    resp_svc = _azure_cost_query(token, subscription_id, {
        "type": "Usage", "timeframe": "Custom",
        "timePeriod": {"from": f"{start}T00:00:00+00:00", "to": f"{end}T23:59:59+00:00"},
        "dataset": {
            "granularity": "None",
            "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"},
                             "totalUsage": {"name": "UsageQuantity", "function": "Sum"}},
            "grouping": [{"type": "Dimension", "name": "ServiceName"}],
        },
    }, retry=retry)
    resp_region = _azure_cost_query(token, subscription_id, _body(start, end, "ResourceLocation"), retry=retry)
    resp_daily = _azure_cost_query(token, subscription_id, _body(start, end, granularity="Daily"), retry=retry)
    resp_prev = _azure_cost_query(token, subscription_id, _body(prev_start, prev_end), retry=retry)
    resp_prev_svc = _azure_cost_query(token, subscription_id, _body(prev_start, prev_end, "ServiceName"), retry=retry)

    services = []
    _svc_props = resp_svc.get("properties", {})
    _svc_cols = [c["name"].lower() for c in _svc_props.get("columns", [])]
    _cost_idx = next((i for i, c in enumerate(_svc_cols) if c in ("cost", "pretaxcost", "amortizedcost")), 0)
    _usage_idx = next((i for i, c in enumerate(_svc_cols) if "usagequantity" in c), -1)
    _name_idx = next((i for i, c in enumerate(_svc_cols) if "servicename" in c), -1)
    for row in _svc_props.get("rows", []):
        cost = float(row[_cost_idx]) if row[_cost_idx] is not None else 0.0
        if cost > 0.01:
            services.append({
                "name": str(row[_name_idx]) if _name_idx >= 0 and row[_name_idx] else "Unknown",
                "cost": round(cost, 2),
                "usage_amount": round(float(row[_usage_idx]), 2) if _usage_idx >= 0 and row[_usage_idx] else 0.0,
                "usage_unit": "",  # not reliably available via this API
            })
    services.sort(key=lambda x: -x["cost"])
    services_prev = sorted([r for r in _azure_parse_rows(resp_prev_svc, "ServiceName") if r["cost"] > 0.01], key=lambda x: -x["cost"])
    regions = sorted([r for r in _azure_parse_rows(resp_region, "ResourceLocation") if r["cost"] > 0.01],
                     key=lambda x: -x["cost"])
    daily = sorted([r for r in _azure_parse_rows(resp_daily) if "date" in r], key=lambda x: x["date"])

    total = sum(s["cost"] for s in services)
    prev_total = sum(r["cost"] for r in _azure_parse_rows(resp_prev))
    change_pct = ((total - prev_total) / prev_total * 100) if prev_total > 0 else 0

    return {
        "total": round(total, 2),
        "prev_total": round(prev_total, 2),
        "change_pct": round(change_pct, 1),
        "daily_avg": round(total / days_elapsed, 2),
        "by_service": services[:15],
        "by_service_prev": services_prev[:15],
        "by_region": regions[:10],
        "daily": daily,
        "currency": _azure_rows_currency(services),
    }


def _fetch_azure_spend_via_sp(azure_tenant_id: str, subscription_id: str,
                               client_id: str, client_secret: str, retry: bool = True) -> float:
    token = _fetch_azure_token(azure_tenant_id, client_id, client_secret)
    today = datetime.utcnow().date()
    start = today.replace(day=1)
    end = today
    resp = _azure_cost_query(token, subscription_id, {
        "type": "Usage",
        "timeframe": "Custom",
        "timePeriod": {"from": f"{start}T00:00:00+00:00", "to": f"{end}T23:59:59+00:00"},
        "dataset": {"granularity": "None", "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}}},
    }, retry=retry)
    return round(sum(r["cost"] for r in _azure_parse_rows(resp)), 2)


# ---- GCP helpers ------------------------------------------------------------

def _fetch_gcp_token(sa_json_str: str) -> str:
    import json as _json
    try:
        from google.oauth2 import service_account
        import google.auth.transport.requests as _gatr
    except ImportError:
        raise RuntimeError("google-auth not installed. Add google-auth to requirements.txt.")
    sa_info = _json.loads(sa_json_str)
    creds = service_account.Credentials.from_service_account_info(
        sa_info, scopes=["https://www.googleapis.com/auth/bigquery.readonly"]
    )
    creds.refresh(_gatr.Request())
    return creds.token


def _bq_query(token: str, project_id: str, sql: str) -> list:
    import httpx
    resp = httpx.post(
        f"https://bigquery.googleapis.com/bigquery/v2/projects/{project_id}/queries",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"query": sql, "useLegacySql": False, "timeoutMs": 30000, "maxResults": 500},
        timeout=35,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"BigQuery error {resp.status_code}: {resp.text[:400]}")
    data = resp.json()
    if not data.get("jobComplete", True):
        raise RuntimeError("BigQuery query timed out. Dataset may be large — try again.")
    return data.get("rows", [])


def _bq_val(row: dict, idx: int):
    fields = row.get("f", [])
    return fields[idx].get("v") if idx < len(fields) else None


def _fetch_gcp_billing_detail(sa_json_str: str, project_id: str, bq_dataset: str,
                               service_filter: Optional[str] = None,
                               range_start=None, range_end=None) -> dict:
    """service_filter, if given, is a raw SQL boolean expression ANDed onto every
    query's WHERE clause (e.g. to scope the whole result to AI/Vertex services).
    range_start/range_end (date objects, inclusive), if given, override the
    default "month to date" window — "prior period" becomes the immediately
    preceding window of the same length, not necessarily the calendar month."""
    token = _fetch_gcp_token(sa_json_str)

    if "." in bq_dataset:
        bq_project, dataset_name = bq_dataset.split(".", 1)
    else:
        bq_project, dataset_name = project_id, bq_dataset

    tbl = f"`{bq_project}.{dataset_name}.gcp_billing_export_v1_*`"
    today = datetime.utcnow().date()
    if range_start and range_end:
        start = range_start
        end = range_end + timedelta(days=1)             # exclusive upper bound
        period_days = (range_end - range_start).days + 1
        prev_end = range_start                           # exclusive upper bound for prior window
        prev_start = range_start - timedelta(days=period_days)
        days_elapsed = period_days
    else:
        start = today.replace(day=1)
        end = today + timedelta(days=1)         # exclusive upper bound (includes today)
        prev_last = start - timedelta(days=1)
        prev_start = prev_last.replace(day=1)
        prev_day = min(today.day, prev_last.day)
        prev_end = prev_start.replace(day=prev_day) + timedelta(days=1)
        days_elapsed = max(1, today.day)
    extra = f" AND {service_filter}" if service_filter else ""
    # GCP billing export's `cost` column is pre-credit (list-price) usage cost —
    # promotional credits, CUDs/SUDs, and other discounts live in a separate
    # `credits` repeated field and are NOT netted into `cost` automatically.
    # Summing raw `cost` alone can overstate real spend enormously (seen live:
    # ₹460,813 raw Vertex AI usage vs. ₹528 actually billed after credits, and
    # a full ₹0.00 account total once all credits are applied). Net every query
    # against credits so figures match what GCP Console's "Subtotal" shows.
    net = "(cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0))"

    # Usage amounts are only meaningful within a single unit (GB, vCPU-hour,
    # requests, tokens...) — grouping by (service, unit) instead of just
    # service keeps each row's number honest instead of summing incompatible
    # units together. Ordered by net cost so ranking still reflects what
    # actually matters, even though cost itself isn't the displayed figure.
    rows_svc = _bq_query(token, bq_project, f"""
        SELECT service.description, usage.unit, SUM(usage.amount), SUM({net})
        FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{start}' AND DATE(_PARTITIONTIME) < '{end}' AND cost > 0{extra}
        GROUP BY 1, 2 ORDER BY 4 DESC LIMIT 20
    """)
    rows_region = _bq_query(token, bq_project, f"""
        SELECT COALESCE(location.region, location.location, 'global'), SUM({net})
        FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{start}' AND DATE(_PARTITIONTIME) < '{end}' AND cost > 0{extra}
        GROUP BY 1 ORDER BY 2 DESC LIMIT 15
    """)
    rows_daily = _bq_query(token, bq_project, f"""
        SELECT CAST(DATE(usage_start_time) AS STRING), SUM({net})
        FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{start}' AND DATE(_PARTITIONTIME) < '{end}'{extra}
        GROUP BY 1 ORDER BY 1
    """)
    rows_total = _bq_query(token, bq_project, f"""
        SELECT SUM({net}) FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{start}' AND DATE(_PARTITIONTIME) < '{end}'{extra}
    """)
    rows_prev = _bq_query(token, bq_project, f"""
        SELECT SUM({net}) FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{prev_start}' AND DATE(_PARTITIONTIME) < '{prev_end}'{extra}
    """)
    rows_prev_svc = _bq_query(token, bq_project, f"""
        SELECT service.description, SUM({net})
        FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{prev_start}' AND DATE(_PARTITIONTIME) < '{prev_end}' AND cost > 0{extra}
        GROUP BY 1 ORDER BY 2 DESC LIMIT 15
    """)
    # GCP billing accounts pick their own currency at setup — never assume USD.
    rows_currency = _bq_query(token, bq_project, f"""
        SELECT currency FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{start}' AND DATE(_PARTITIONTIME) < '{end}' AND currency IS NOT NULL{extra}
        LIMIT 1
    """)
    currency = (_bq_val(rows_currency[0], 0) if rows_currency else None) or "USD"

    services = []
    for row in rows_svc:
        name = _bq_val(row, 0) or "Unknown"
        unit = _bq_val(row, 1) or ""
        usage_v = _bq_val(row, 2)
        cost_v = _bq_val(row, 3)
        if cost_v and float(cost_v) > 0.01:
            services.append({
                "name": name, "cost": round(float(cost_v), 2),
                "usage_amount": round(float(usage_v), 2) if usage_v else 0.0,
                "usage_unit": unit,
            })

    regions = []
    for row in rows_region:
        name = _bq_val(row, 0) or "global"
        v = _bq_val(row, 1)
        if v and float(v) > 0.01:
            regions.append({"name": name, "cost": round(float(v), 2)})

    daily = []
    for row in rows_daily:
        date_s = _bq_val(row, 0) or ""
        v = _bq_val(row, 1)
        if date_s:
            daily.append({"date": date_s, "cost": round(float(v), 2) if v else 0.0})

    services_prev = []
    for row in rows_prev_svc:
        name = _bq_val(row, 0) or "Unknown"
        v = _bq_val(row, 1)
        if v and float(v) > 0.01:
            services_prev.append({"name": name, "cost": round(float(v), 2)})

    # True net total from the dedicated, unfiltered query — not a re-sum of the
    # displayed by_service list, since that list drops sub-₹0.01 and negative-net
    # services (credits can push a service's net below zero) that still affect
    # the real total.
    total = 0.0
    if rows_total:
        v = _bq_val(rows_total[0], 0)
        if v:
            total = float(v)
    prev_total = 0.0
    if rows_prev:
        v = _bq_val(rows_prev[0], 0)
        if v:
            prev_total = float(v)

    change_pct = ((total - prev_total) / prev_total * 100) if prev_total > 0 else 0

    return {
        "total": round(total, 2),
        "prev_total": round(prev_total, 2),
        "change_pct": round(change_pct, 1),
        "daily_avg": round(total / days_elapsed, 2),
        "by_service": services[:15],
        "by_service_prev": services_prev[:15],
        "by_region": regions[:10],
        "daily": daily,
        "currency": currency,
    }


def _fetch_gcp_spend_via_sa(sa_json_str: str, project_id: str, bq_dataset: str) -> float:
    """Single lightweight query for connect-time validation / periodic spend
    refresh — just the month-to-date total, not the full 5-query by-service /
    by-region / daily / prior-period breakdown (_fetch_gcp_billing_detail)."""
    token = _fetch_gcp_token(sa_json_str)
    if "." in bq_dataset:
        bq_project, dataset_name = bq_dataset.split(".", 1)
    else:
        bq_project, dataset_name = project_id, bq_dataset
    tbl = f"`{bq_project}.{dataset_name}.gcp_billing_export_v1_*`"
    today = datetime.utcnow().date()
    start = today.replace(day=1)
    end = today + timedelta(days=1)
    rows = _bq_query(token, bq_project, f"""
        SELECT SUM(cost) FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{start}' AND DATE(_PARTITIONTIME) < '{end}' AND cost > 0
    """)
    v = _bq_val(rows[0], 0) if rows else None
    return round(float(v), 2) if v else 0.0


# ---- 6-month trend ----------------------------------------------------------

def _fetch_aws_6month_trend(access_key_id: str, secret_key: str,
                             session_token: Optional[str] = None) -> list:
    import boto3
    from botocore.exceptions import ClientError, NoCredentialsError
    _tok = {"aws_session_token": session_token} if session_token else {}
    ce = boto3.client("ce", aws_access_key_id=access_key_id,
                      aws_secret_access_key=secret_key, region_name="us-east-1", **_tok)
    today = datetime.utcnow().date()
    end = today + timedelta(days=1)
    start = today.replace(day=1)
    for _ in range(5):
        start = (start - timedelta(days=1)).replace(day=1)
    try:
        resp = ce.get_cost_and_usage(
            TimePeriod={"Start": str(start), "End": str(end)},
            Granularity="MONTHLY", Metrics=["UnblendedCost"],
        )
    except (ClientError, NoCredentialsError) as e:
        raise RuntimeError(str(e))
    return [{"month": r["TimePeriod"]["Start"][:7],
             "cost": round(float(r["Total"]["UnblendedCost"]["Amount"]), 2)}
            for r in resp.get("ResultsByTime", [])]


def _fetch_azure_6month_trend(azure_tenant_id: str, subscription_id: str,
                               client_id: str, client_secret: str, retry: bool = True) -> list:
    token = _fetch_azure_token(azure_tenant_id, client_id, client_secret)
    today = datetime.utcnow().date()
    start = today.replace(day=1)
    for _ in range(5):
        start = (start - timedelta(days=1)).replace(day=1)
    resp = _azure_cost_query(token, subscription_id, {
        "type": "Usage", "timeframe": "Custom",
        "timePeriod": {"from": f"{start}T00:00:00+00:00", "to": f"{today}T23:59:59+00:00"},
        "dataset": {"granularity": "Monthly",
                    "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}}},
    }, retry=retry)
    props = resp.get("properties", {})
    cols = [c["name"].lower() for c in props.get("columns", [])]
    rows = props.get("rows", [])
    cost_idx = next((i for i, c in enumerate(cols) if c in ("cost", "pretaxcost")), 0)
    date_idx = next((i for i, c in enumerate(cols) if c in ("billingmonth", "usagedate", "month")), -1)
    result = []
    for row in rows:
        cost = float(row[cost_idx]) if row[cost_idx] else 0.0
        if date_idx >= 0:
            raw = str(int(row[date_idx]))
            month = f"{raw[:4]}-{raw[4:6]}" if len(raw) >= 6 else raw[:7]
        else:
            month = "?"
        result.append({"month": month, "cost": round(cost, 2)})
    return sorted(result, key=lambda x: x["month"])


# ---- Azure AI (OpenAI / Cognitive Services) spend — full breakdown, scoped ----
# Azure's Cost Management Query API has no substring filter on dimension values
# (unlike BigQuery's SQL LIKE for GCP), so these pull the full service — and
# service×day / service×region — breakdown and filter client-side to AI-related
# service names.

_AZURE_AI_SERVICE_KEYWORDS = ("openai", "cognitive services", "azure ai", "machine learning")


def _azure_is_ai_service(name: str) -> bool:
    n = (name or "").lower()
    return any(k in n for k in _AZURE_AI_SERVICE_KEYWORDS)


def _azure_multi_group_rows(data: dict, group_cols: list) -> list:
    """Like _azure_parse_rows but extracts more than one grouping dimension at
    once (e.g. ServiceName + ResourceLocation together), keyed by column name."""
    props = data.get("properties", {})
    cols = [c["name"].lower() for c in props.get("columns", [])]
    rows = props.get("rows", [])
    cost_idx = next((i for i, c in enumerate(cols) if c in ("cost", "pretaxcost", "amortizedcost")), 0)
    date_idx = next((i for i, c in enumerate(cols) if c == "usagedate"), -1)
    group_idxs = [next((i for i, c in enumerate(cols) if gc.lower() in c.lower()), -1) for gc in group_cols]
    out = []
    for row in rows:
        cost = float(row[cost_idx]) if row[cost_idx] is not None else 0.0
        entry: dict = {"cost": round(cost, 2)}
        for gc, idx in zip(group_cols, group_idxs):
            entry[gc] = str(row[idx]) if idx >= 0 and row[idx] else "Unknown"
        if date_idx >= 0:
            raw = str(int(row[date_idx]))
            entry["date"] = f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}" if len(raw) == 8 else raw[:10]
        out.append(entry)
    return out


def _fetch_azure_ai_billing_detail(azure_tenant_id: str, subscription_id: str,
                                    client_id: str, client_secret: str, retry: bool = True) -> dict:
    """Same {total, prev_total, change_pct, daily_avg, by_service, by_region,
    daily} shape as _fetch_azure_billing_detail, scoped to Azure OpenAI /
    Cognitive Services / Azure AI spend."""
    token = _fetch_azure_token(azure_tenant_id, client_id, client_secret)
    today = datetime.utcnow().date()
    start = today.replace(day=1)
    end = today
    prev_last = start - timedelta(days=1)
    prev_start = prev_last.replace(day=1)
    prev_day = min(today.day, prev_last.day)
    prev_end = prev_start.replace(day=prev_day)
    days_elapsed = max(1, today.day)

    def _body(fr, to, grouping=None, granularity="None"):
        b = {
            "type": "Usage",
            "timeframe": "Custom",
            "timePeriod": {"from": f"{fr}T00:00:00+00:00", "to": f"{to}T23:59:59+00:00"},
            "dataset": {
                "granularity": granularity,
                "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
            },
        }
        if grouping:
            b["dataset"]["grouping"] = [{"type": "Dimension", "name": g} for g in grouping]
        return b

    resp_svc = _azure_cost_query(token, subscription_id, _body(start, end, ["ServiceName"]), retry=retry)
    resp_prev_svc = _azure_cost_query(token, subscription_id, _body(prev_start, prev_end, ["ServiceName"]), retry=retry)
    resp_daily_svc = _azure_cost_query(token, subscription_id,
                                        _body(start, end, ["ServiceName"], granularity="Daily"), retry=retry)
    resp_region_svc = _azure_cost_query(token, subscription_id,
                                         _body(start, end, ["ServiceName", "ResourceLocation"]), retry=retry)

    all_svc = [r for r in _azure_parse_rows(resp_svc, "ServiceName") if r["cost"] > 0.01]
    services = sorted([r for r in all_svc if _azure_is_ai_service(r["name"])], key=lambda x: -x["cost"])

    all_prev_svc = [r for r in _azure_parse_rows(resp_prev_svc, "ServiceName") if r["cost"] > 0.01]
    services_prev = sorted([r for r in all_prev_svc if _azure_is_ai_service(r["name"])], key=lambda x: -x["cost"])

    daily_totals: dict = defaultdict(float)
    for r in _azure_multi_group_rows(resp_daily_svc, ["ServiceName"]):
        if "date" in r and _azure_is_ai_service(r.get("ServiceName")):
            daily_totals[r["date"]] += r["cost"]
    daily = sorted(({"date": d, "cost": round(c, 2)} for d, c in daily_totals.items()), key=lambda x: x["date"])

    region_totals: dict = defaultdict(float)
    for r in _azure_multi_group_rows(resp_region_svc, ["ServiceName", "ResourceLocation"]):
        if _azure_is_ai_service(r.get("ServiceName")):
            region_totals[r.get("ResourceLocation") or "global"] += r["cost"]
    regions = sorted(({"name": n, "cost": round(c, 2)} for n, c in region_totals.items() if c > 0.01),
                      key=lambda x: -x["cost"])

    total = sum(s["cost"] for s in services)
    prev_total = sum(s["cost"] for s in services_prev)
    change_pct = ((total - prev_total) / prev_total * 100) if prev_total > 0 else 0

    return {
        "total": round(total, 2),
        "prev_total": round(prev_total, 2),
        "change_pct": round(change_pct, 1),
        "daily_avg": round(total / days_elapsed, 2),
        "by_service": services[:15],
        "by_service_prev": services_prev[:15],
        "by_region": regions[:10],
        "daily": daily,
        "currency": _azure_rows_currency(all_svc),
    }


def _fetch_azure_ai_6month_trend(azure_tenant_id: str, subscription_id: str,
                                  client_id: str, client_secret: str, retry: bool = True) -> list:
    token = _fetch_azure_token(azure_tenant_id, client_id, client_secret)
    today = datetime.utcnow().date()
    start = today.replace(day=1)
    for _ in range(5):
        start = (start - timedelta(days=1)).replace(day=1)
    resp = _azure_cost_query(token, subscription_id, {
        "type": "Usage", "timeframe": "Custom",
        "timePeriod": {"from": f"{start}T00:00:00+00:00", "to": f"{today}T23:59:59+00:00"},
        "dataset": {"granularity": "Monthly",
                    "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
                    "grouping": [{"type": "Dimension", "name": "ServiceName"}]},
    }, retry=retry)
    props = resp.get("properties", {})
    cols = [c["name"].lower() for c in props.get("columns", [])]
    rows = props.get("rows", [])
    cost_idx = next((i for i, c in enumerate(cols) if c in ("cost", "pretaxcost")), 0)
    date_idx = next((i for i, c in enumerate(cols) if c in ("billingmonth", "usagedate", "month")), -1)
    svc_idx = next((i for i, c in enumerate(cols) if "servicename" in c), -1)

    monthly: dict = defaultdict(float)
    for row in rows:
        svc = str(row[svc_idx]) if svc_idx >= 0 and row[svc_idx] else ""
        if not _azure_is_ai_service(svc):
            continue
        cost = float(row[cost_idx]) if row[cost_idx] else 0.0
        if date_idx >= 0:
            raw = str(int(row[date_idx]))
            month = f"{raw[:4]}-{raw[4:6]}" if len(raw) >= 6 else raw[:7]
        else:
            month = "?"
        monthly[month] += cost
    return sorted(({"month": m, "cost": round(c, 2)} for m, c in monthly.items()), key=lambda x: x["month"])


def _fetch_gcp_6month_trend(sa_json_str: str, project_id: str, bq_dataset: str,
                             service_filter: Optional[str] = None) -> list:
    token = _fetch_gcp_token(sa_json_str)
    if "." in bq_dataset:
        bq_project, dataset_name = bq_dataset.split(".", 1)
    else:
        bq_project, dataset_name = project_id, bq_dataset
    tbl = f"`{bq_project}.{dataset_name}.gcp_billing_export_v1_*`"
    today = datetime.utcnow().date()
    end = today + timedelta(days=1)
    start = today.replace(day=1)
    for _ in range(5):
        start = (start - timedelta(days=1)).replace(day=1)
    extra = f" AND {service_filter}" if service_filter else ""
    rows = _bq_query(token, bq_project, f"""
        SELECT FORMAT_DATE('%Y-%m', DATE(usage_start_time)) AS month, SUM(cost) AS total_cost
        FROM {tbl}
        WHERE DATE(_PARTITIONTIME) >= '{start}' AND DATE(_PARTITIONTIME) < '{end}'{extra}
        GROUP BY 1 ORDER BY 1
    """)
    result = []
    for row in rows:
        month = _bq_val(row, 0) or ""
        v = _bq_val(row, 1)
        if month:
            result.append({"month": month, "cost": round(float(v), 2) if v else 0.0})
    return result


# ---- GCP AI (Vertex AI / Gemini) spend — same queries, scoped to AI services ----

_GCP_AI_SERVICE_SQL_FILTER = (
    "(LOWER(service.description) LIKE '%vertex%' "
    "OR LOWER(service.description) LIKE '%generative%' "
    "OR LOWER(service.description) LIKE '%gemini%')"
)


def _fetch_gcp_ai_billing_detail(sa_json_str: str, project_id: str, bq_dataset: str) -> dict:
    return _fetch_gcp_billing_detail(sa_json_str, project_id, bq_dataset,
                                      service_filter=_GCP_AI_SERVICE_SQL_FILTER)


def _fetch_gcp_ai_6month_trend(sa_json_str: str, project_id: str, bq_dataset: str) -> list:
    return _fetch_gcp_6month_trend(sa_json_str, project_id, bq_dataset,
                                    service_filter=_GCP_AI_SERVICE_SQL_FILTER)


# ---- Forecast + Anomalies + Recommendations ---------------------------------

def _compute_forecast(billing: dict) -> dict:
    import calendar as _cal
    today = datetime.utcnow().date()
    days_elapsed = max(1, today.day)
    days_in_month = _cal.monthrange(today.year, today.month)[1]
    days_remaining = days_in_month - today.day
    eom = round(billing["total"] + billing["daily_avg"] * days_remaining, 2)
    return {"eom": eom, "days_elapsed": days_elapsed,
            "days_remaining": days_remaining, "days_in_month": days_in_month,
            "pct_month": round(days_elapsed / days_in_month * 100)}


def _detect_anomalies(billing: dict) -> list:
    prev_map = {s["name"]: s["cost"] for s in billing.get("by_service_prev", [])}
    anomalies = []
    for s in billing.get("by_service", []):
        prev = prev_map.get(s["name"], 0)
        if prev < 1:
            continue
        pct = (s["cost"] - prev) / prev * 100
        if pct > 30:
            anomalies.append({"service": s["name"], "current": s["cost"],
                               "prev": round(prev, 2), "pct": round(pct, 1),
                               "delta": round(s["cost"] - prev, 2)})
    return sorted(anomalies, key=lambda x: -x["pct"])[:5]


def _generate_recommendations(conn, billing: dict) -> list:
    recs = []
    total = billing.get("total") or 0
    if total < 1:
        return recs
    svc = {s["name"]: s["cost"] for s in billing.get("by_service", [])}

    def _find(keywords):
        return sum(v for k, v in svc.items() if any(kw.lower() in k.lower() for kw in keywords))

    if conn.cloud == "aws":
        ec2 = _find(["EC2", "Elastic Compute"])
        if ec2 >= 30:
            recs.append({"title": "Switch EC2 to Compute Savings Plans",
                         "service": "Amazon EC2", "kind": "commitment",
                         "current_monthly": round(ec2, 2), "est_savings": round(ec2 * 0.35, 2),
                         "confidence": "high", "effort": "low",
                         "description": f"EC2 costs ${ec2:.0f}/mo ({ec2/total*100:.0f}% of bill). A 1-year Compute Savings Plan saves 30–40% with no upfront cost.",
                         "action": "AWS Console → Cost Explorer → Savings Plans → Get recommendation"})
        rds = _find(["RDS", "Relational Database"])
        if rds >= 20:
            recs.append({"title": "Use RDS Reserved Instances",
                         "service": "Amazon RDS", "kind": "commitment",
                         "current_monthly": round(rds, 2), "est_savings": round(rds * 0.40, 2),
                         "confidence": "high", "effort": "low",
                         "description": f"RDS costs ${rds:.0f}/mo. 1-year Reserved Instances save 40–45% vs on-demand.",
                         "action": "AWS Console → RDS → Reserved Instances → Purchase"})
        s3 = _find(["S3", "Simple Storage"])
        if s3 >= 15:
            recs.append({"title": "Enable S3 Intelligent-Tiering",
                         "service": "Amazon S3", "kind": "architecture",
                         "current_monthly": round(s3, 2), "est_savings": round(s3 * 0.25, 2),
                         "confidence": "medium", "effort": "low",
                         "description": f"S3 costs ${s3:.0f}/mo. Intelligent-Tiering auto-moves infrequently accessed objects to 40% cheaper tiers.",
                         "action": "S3 Console → Bucket → Management → Create lifecycle rule"})
        dt = _find(["Data Transfer"])
        if dt >= 10:
            recs.append({"title": "Reduce cross-AZ transfer with VPC Endpoints",
                         "service": "Data Transfer", "kind": "architecture",
                         "current_monthly": round(dt, 2), "est_savings": round(dt * 0.40, 2),
                         "confidence": "medium", "effort": "medium",
                         "description": f"Data transfer costs ${dt:.0f}/mo. Free VPC Gateway Endpoints eliminate S3/DynamoDB charges.",
                         "action": "VPC Console → Endpoints → Create Gateway Endpoint for S3"})
        cw = _find(["CloudWatch"])
        if cw >= 10:
            recs.append({"title": "Set CloudWatch Log retention policies",
                         "service": "CloudWatch", "kind": "waste",
                         "current_monthly": round(cw, 2), "est_savings": round(cw * 0.50, 2),
                         "confidence": "high", "effort": "low",
                         "description": f"CloudWatch costs ${cw:.0f}/mo. Log Groups without retention store logs indefinitely. Setting 30–90 day retention cuts costs 30–60%.",
                         "action": "CloudWatch → Log Groups → Set retention for each group"})

    elif conn.cloud == "azure":
        vm = _find(["Virtual Machine", "Compute"])
        if vm >= 30:
            recs.append({"title": "Convert Azure VMs to Reserved Instances",
                         "service": "Virtual Machines", "kind": "commitment",
                         "current_monthly": round(vm, 2), "est_savings": round(vm * 0.40, 2),
                         "confidence": "high", "effort": "low",
                         "description": f"VM compute costs ${vm:.0f}/mo. 1-year Azure Reserved VM Instances save 35–43% vs pay-as-you-go.",
                         "action": "Azure Portal → Reservations → Add → Virtual Machines"})
        storage = _find(["Storage", "Disk"])
        if storage >= 15:
            recs.append({"title": "Add Azure Blob lifecycle policies",
                         "service": "Storage", "kind": "architecture",
                         "current_monthly": round(storage, 2), "est_savings": round(storage * 0.25, 2),
                         "confidence": "medium", "effort": "low",
                         "description": f"Storage costs ${storage:.0f}/mo. Moving infrequently accessed blobs to Cool tier saves 50%; Archive saves 90% vs Hot.",
                         "action": "Storage Account → Lifecycle Management → Add rule"})
        sql = _find(["SQL", "Database", "Cosmos"])
        if sql >= 20:
            recs.append({"title": "Apply Azure Hybrid Benefit to SQL workloads",
                         "service": "Azure SQL", "kind": "commitment",
                         "current_monthly": round(sql, 2), "est_savings": round(sql * 0.30, 2),
                         "confidence": "high", "effort": "low",
                         "description": f"SQL/DB costs ${sql:.0f}/mo. Azure Hybrid Benefit reuses existing SQL Server licences — saves up to 30%. Combined with Reserved Capacity = 80%.",
                         "action": "Azure Portal → SQL Database → Configure → Hybrid Benefit"})
        bw = _find(["Bandwidth", "Networking", "Network"])
        if bw >= 10:
            recs.append({"title": "Cache static assets with Azure CDN",
                         "service": "Bandwidth", "kind": "architecture",
                         "current_monthly": round(bw, 2), "est_savings": round(bw * 0.30, 2),
                         "confidence": "medium", "effort": "medium",
                         "description": f"Bandwidth costs ${bw:.0f}/mo. Azure CDN egress is cheaper than direct VM/Storage egress and reduces origin load.",
                         "action": "Azure Portal → CDN Profiles → Create endpoint"})

    elif conn.cloud == "gcp":
        compute = _find(["Compute Engine"])
        if compute >= 30:
            recs.append({"title": "Purchase Committed Use Discounts for Compute Engine",
                         "service": "Compute Engine", "kind": "commitment",
                         "current_monthly": round(compute, 2), "est_savings": round(compute * 0.37, 2),
                         "confidence": "high", "effort": "low",
                         "description": f"Compute Engine costs ${compute:.0f}/mo. 1-year CUDs save 37%, 3-year save 55% vs on-demand. No upfront payment required.",
                         "action": "GCP Console → Compute Engine → Committed Use Discounts → Purchase"})
        bq = _find(["BigQuery"])
        if bq >= 30:
            recs.append({"title": "Switch BigQuery to flat-rate slot pricing",
                         "service": "BigQuery", "kind": "commitment",
                         "current_monthly": round(bq, 2), "est_savings": round(bq * 0.30, 2),
                         "confidence": "medium", "effort": "low",
                         "description": f"BigQuery costs ${bq:.0f}/mo. Flat-rate slots are more predictable and cheaper for workloads running >8 hours/day.",
                         "action": "GCP Console → BigQuery → Capacity Management → Purchase slots"})
        cs = _find(["Cloud Storage"])
        if cs >= 10:
            recs.append({"title": "Apply GCS object lifecycle management",
                         "service": "Cloud Storage", "kind": "architecture",
                         "current_monthly": round(cs, 2), "est_savings": round(cs * 0.30, 2),
                         "confidence": "medium", "effort": "low",
                         "description": f"Cloud Storage costs ${cs:.0f}/mo. Nearline costs 50% less; Archive costs 96% less than Standard.",
                         "action": "GCS Console → Bucket → Lifecycle → Add rule → Change storage class"})
        sql_gcp = _find(["Cloud SQL"])
        if sql_gcp >= 20:
            recs.append({"title": "Right-size Cloud SQL instances",
                         "service": "Cloud SQL", "kind": "rightsize",
                         "current_monthly": round(sql_gcp, 2), "est_savings": round(sql_gcp * 0.25, 2),
                         "confidence": "medium", "effort": "medium",
                         "description": f"Cloud SQL costs ${sql_gcp:.0f}/mo. Check CPU/memory in Cloud Monitoring — many instances run at <20% utilisation.",
                         "action": "Cloud Monitoring → SQL metrics → Identify low-utilisation instances"})

    change_pct = billing.get("change_pct", 0)
    if change_pct > 20:
        recs.append({"title": f"Investigate {change_pct:.0f}% spend increase vs last period",
                     "service": "All services", "kind": "anomaly",
                     "current_monthly": total, "est_savings": 0,
                     "confidence": "high", "effort": "low",
                     "description": f"Spend is up {change_pct:.0f}% vs the same period last month. Common causes: auto-scaling, new deployments, data growth, or forgotten resources.",
                     "action": "Review 'Top services' table above for services with increased spend"})

    recs.sort(key=lambda x: -x["est_savings"])
    return recs[:6]


# ---- Resource inventory -----------------------------------------------------

def _fetch_aws_inventory(access_key_id: str, secret_key: str,
                          session_token: Optional[str] = None) -> dict:
    import boto3
    from botocore.exceptions import ClientError, NoCredentialsError
    _tok = {"aws_session_token": session_token} if session_token else {}
    ec2_global = boto3.client("ec2", aws_access_key_id=access_key_id,
                              aws_secret_access_key=secret_key, region_name="us-east-1", **_tok)
    try:
        all_regions = [r["RegionName"] for r in ec2_global.describe_regions(
            Filters=[{"Name": "opt-in-status", "Values": ["opt-in-not-required", "opted-in"]}])["Regions"]]
    except Exception:
        all_regions = ["us-east-1", "us-west-2", "eu-west-1", "ap-southeast-1", "ap-south-1"]

    ec2_instances, rds_instances = [], []
    for region in all_regions:
        try:
            ec2 = boto3.client("ec2", aws_access_key_id=access_key_id,
                               aws_secret_access_key=secret_key, region_name=region, **_tok)
            resp = ec2.describe_instances(
                Filters=[{"Name": "instance-state-name", "Values": ["running", "stopped", "stopping"]}])
            for res in resp.get("Reservations", []):
                for inst in res.get("Instances", []):
                    name = next((t["Value"] for t in inst.get("Tags", []) if t["Key"] == "Name"),
                                inst["InstanceId"])
                    itype = inst["InstanceType"]
                    # Rough hourly pricing map (on-demand us-east-1)
                    price_map = {
                        "t3.micro": 0.0104, "t3.small": 0.0208, "t3.medium": 0.0416,
                        "t3.large": 0.0832, "t3.xlarge": 0.1664, "t3.2xlarge": 0.3328,
                        "m5.large": 0.096, "m5.xlarge": 0.192, "m5.2xlarge": 0.384,
                        "c5.large": 0.085, "c5.xlarge": 0.170, "r5.large": 0.126,
                    }
                    hourly = price_map.get(itype, 0.05)
                    ec2_instances.append({
                        "id": inst["InstanceId"], "name": name, "type": itype,
                        "state": inst["State"]["Name"], "region": region,
                        "resource_type": "ec2", "hourly_usd": hourly,
                        "monthly_usd": round(hourly * 730, 2),
                        "schedulable": inst["State"]["Name"] == "running",
                    })
        except Exception:
            pass
        try:
            rds = boto3.client("rds", aws_access_key_id=access_key_id,
                               aws_secret_access_key=secret_key, region_name=region, **_tok)
            for db in rds.describe_db_instances().get("DBInstances", []):
                rds_instances.append({
                    "id": db["DBInstanceIdentifier"], "name": db["DBInstanceIdentifier"],
                    "type": db["DBInstanceClass"], "state": db["DBInstanceStatus"],
                    "region": region, "engine": db["Engine"],
                    "resource_type": "rds", "hourly_usd": 0.05,
                    "monthly_usd": round(0.05 * 730, 2),
                    "schedulable": db["DBInstanceStatus"] == "available",
                })
        except Exception:
            pass
    return {"ec2": ec2_instances, "rds": rds_instances,
            "total_running": sum(1 for i in ec2_instances if i["state"] == "running") + sum(1 for i in rds_instances if i["state"] == "available")}


def _fetch_azure_inventory(azure_tenant_id: str, subscription_id: str,
                            client_id: str, client_secret: str) -> dict:
    import httpx
    token = _fetch_azure_token(azure_tenant_id, client_id, client_secret)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"https://management.azure.com/subscriptions/{subscription_id}"
    vms, sql_dbs, app_services = [], [], []
    # VMs
    try:
        resp = httpx.get(f"{base}/providers/Microsoft.Compute/virtualMachines?api-version=2023-03-01",
                         headers=headers, timeout=20)
        if resp.status_code == 200:
            for vm in resp.json().get("value", []):
                props = vm.get("properties", {})
                hw = props.get("hardwareProfile", {})
                vm_size = hw.get("vmSize", "")
                size_map = {
                    "Standard_B1s": 0.011, "Standard_B2s": 0.046, "Standard_B4ms": 0.092,
                    "Standard_D2s_v3": 0.096, "Standard_D4s_v3": 0.192, "Standard_D8s_v3": 0.384,
                    "Standard_E2s_v3": 0.126, "Standard_F2s_v2": 0.085,
                }
                hourly = size_map.get(vm_size, 0.08)
                state = props.get("provisioningState", "Unknown")
                # Get power state
                try:
                    rg = vm["id"].split("/")[4]
                    iv_resp = httpx.get(
                        f"{base}/resourceGroups/{rg}/providers/Microsoft.Compute/virtualMachines/{vm['name']}/instanceView?api-version=2023-03-01",
                        headers=headers, timeout=10)
                    if iv_resp.status_code == 200:
                        statuses = iv_resp.json().get("statuses", [])
                        power = next((s["displayStatus"] for s in statuses if "PowerState" in s.get("code", "")), state)
                        state = power
                except Exception:
                    pass
                vms.append({
                    "id": vm["name"], "name": vm["name"], "type": vm_size,
                    "state": state, "region": vm.get("location", ""),
                    "resource_type": "vm", "hourly_usd": hourly,
                    "monthly_usd": round(hourly * 730, 2), "schedulable": True,
                })
    except Exception:
        pass
    # SQL Databases
    try:
        resp = httpx.get(f"{base}/providers/Microsoft.Sql/servers?api-version=2022-05-01-preview",
                         headers=headers, timeout=15)
        if resp.status_code == 200:
            for server in resp.json().get("value", []):
                rg = server["id"].split("/")[4]
                db_resp = httpx.get(
                    f"{base}/resourceGroups/{rg}/providers/Microsoft.Sql/servers/{server['name']}/databases?api-version=2022-05-01-preview",
                    headers=headers, timeout=10)
                if db_resp.status_code == 200:
                    for db in db_resp.json().get("value", []):
                        if db["name"] != "master":
                            sql_dbs.append({
                                "id": db["name"], "name": f"{server['name']}/{db['name']}",
                                "type": db.get("sku", {}).get("name", ""), "state": db.get("properties", {}).get("status", ""),
                                "region": db.get("location", ""), "resource_type": "sql",
                                "hourly_usd": 0.12, "monthly_usd": round(0.12 * 730, 2), "schedulable": False,
                            })
    except Exception:
        pass
    # App Services
    try:
        resp = httpx.get(f"{base}/providers/Microsoft.Web/sites?api-version=2022-03-01",
                         headers=headers, timeout=15)
        if resp.status_code == 200:
            for site in resp.json().get("value", []):
                app_services.append({
                    "id": site["name"], "name": site["name"],
                    "type": site.get("properties", {}).get("sku", ""),
                    "state": site.get("properties", {}).get("state", ""),
                    "region": site.get("location", ""), "resource_type": "appservice",
                    "hourly_usd": 0.10, "monthly_usd": round(0.10 * 730, 2), "schedulable": True,
                })
    except Exception:
        pass
    total_running = sum(1 for v in vms if "running" in v["state"].lower()) + \
                    sum(1 for s in app_services if s["state"].lower() == "running")
    return {"vms": vms, "sql": sql_dbs, "appservices": app_services, "total_running": total_running}


def _fetch_gcp_inventory(sa_json_str: str, project_id: str) -> dict:
    import httpx, json as _json
    try:
        from google.oauth2 import service_account
        import google.auth.transport.requests as _gatr
        sa_info = _json.loads(sa_json_str)
        creds = service_account.Credentials.from_service_account_info(
            sa_info, scopes=["https://www.googleapis.com/auth/cloud-platform.read-only"])
        creds.refresh(_gatr.Request())
        token = creds.token
    except Exception as e:
        raise RuntimeError(f"GCP auth failed: {e}")
    headers = {"Authorization": f"Bearer {token}"}
    instances, sql_instances = [], []
    # Compute Engine
    try:
        resp = httpx.get(
            f"https://compute.googleapis.com/compute/v1/projects/{project_id}/aggregated/instances",
            headers=headers, timeout=20)
        if resp.status_code == 200:
            mtype_map = {
                "e2-micro": 0.008, "e2-small": 0.017, "e2-medium": 0.034,
                "n1-standard-1": 0.0475, "n1-standard-2": 0.095, "n1-standard-4": 0.190,
                "n2-standard-2": 0.097, "n2-standard-4": 0.194,
            }
            for zone_key, zone_data in resp.json().get("items", {}).items():
                for inst in zone_data.get("instances", []):
                    mtype = inst.get("machineType", "").split("/")[-1]
                    hourly = mtype_map.get(mtype, 0.05)
                    instances.append({
                        "id": str(inst.get("id", "")), "name": inst.get("name", ""),
                        "type": mtype, "state": inst.get("status", "").lower(),
                        "region": zone_key.replace("zones/", ""), "resource_type": "compute",
                        "hourly_usd": hourly, "monthly_usd": round(hourly * 730, 2),
                        "schedulable": inst.get("status") == "RUNNING",
                    })
    except Exception:
        pass
    # Cloud SQL
    try:
        resp = httpx.get(
            f"https://sqladmin.googleapis.com/v1/projects/{project_id}/instances",
            headers=headers, timeout=15)
        if resp.status_code == 200:
            for db in resp.json().get("items", []):
                sql_instances.append({
                    "id": db.get("name", ""), "name": db.get("name", ""),
                    "type": db.get("settings", {}).get("tier", ""), "state": db.get("state", "").lower(),
                    "region": db.get("region", ""), "resource_type": "cloudsql",
                    "hourly_usd": 0.08, "monthly_usd": round(0.08 * 730, 2), "schedulable": False,
                })
    except Exception:
        pass
    return {"compute": instances, "sql": sql_instances,
            "total_running": sum(1 for i in instances if i["state"] == "running")}


def _fetch_vmware_inventory(vcenter_url: str, username: str, password: str) -> dict:
    import httpx as _hx, base64 as _b64
    _auth = _b64.b64encode(f"{username}:{password}".encode()).decode()
    session_id = None
    try:
        r = _hx.post(f"{vcenter_url}/api/session",
                     headers={"Authorization": f"Basic {_auth}", "Content-Type": "application/json"},
                     timeout=10.0, verify=False)
        if r.status_code != 201:
            raise RuntimeError(f"vCenter auth failed: HTTP {r.status_code}")
        session_id = r.json()
    except Exception as e:
        raise RuntimeError(f"Could not authenticate to vCenter: {e}")

    headers = {"vmware-api-session-id": session_id}
    vms, hosts, datastores = [], [], []

    # Virtual Machines
    try:
        resp = _hx.get(f"{vcenter_url}/api/vcenter/vm", headers=headers, timeout=15.0, verify=False)
        if resp.status_code == 200:
            for vm in resp.json():
                cpu = vm.get("cpu_count", 1)
                mem_mb = vm.get("memory_size_MiB", 1024)
                mem_gb = round(mem_mb / 1024, 1)
                # Rough cost: $0.01/vCPU/hr + $0.005/GB RAM/hr (on-prem equivalent)
                hourly = round(cpu * 0.01 + mem_gb * 0.005, 4)
                power = vm.get("power_state", "UNKNOWN")
                state = {"POWERED_ON": "running", "POWERED_OFF": "stopped", "SUSPENDED": "suspended"}.get(power, power.lower())
                vms.append({
                    "id": vm.get("vm", ""), "name": vm.get("name", vm.get("vm", "")),
                    "type": f"{cpu} vCPU / {mem_gb} GB",
                    "state": state, "region": "",
                    "resource_type": "vsphere_vm",
                    "hourly_usd": hourly, "monthly_usd": round(hourly * 730, 2),
                    "schedulable": state == "running",
                    "cpu_count": cpu, "memory_gb": mem_gb,
                })
    except Exception:
        pass

    # Hosts
    try:
        resp = _hx.get(f"{vcenter_url}/api/vcenter/host", headers=headers, timeout=15.0, verify=False)
        if resp.status_code == 200:
            for h in resp.json():
                hosts.append({
                    "id": h.get("host", ""), "name": h.get("name", h.get("host", "")),
                    "connection_state": h.get("connection_state", ""),
                    "power_state": h.get("power_state", ""),
                })
    except Exception:
        pass

    # Datastores
    try:
        resp = _hx.get(f"{vcenter_url}/api/vcenter/datastore", headers=headers, timeout=15.0, verify=False)
        if resp.status_code == 200:
            for ds in resp.json():
                cap = ds.get("capacity", 0) or 0
                free = ds.get("free_space", 0) or 0
                total_gb = round(cap / (1024 ** 3), 1)
                free_gb = round(free / (1024 ** 3), 1)
                used_pct = round((1 - free / cap) * 100, 1) if cap > 0 else 0
                datastores.append({
                    "id": ds.get("datastore", ""), "name": ds.get("name", ds.get("datastore", "")),
                    "type": ds.get("type", ""),
                    "total_gb": total_gb, "free_gb": free_gb, "used_pct": used_pct,
                })
    except Exception:
        pass

    total_running = sum(1 for v in vms if v["state"] == "running")
    return {"vsphere_vms": vms, "hosts": hosts, "datastores": datastores, "total_running": total_running}


def _fetch_openstack_inventory(auth_url: str, username: str, password: str,
                                project_name: str, domain_name: str = "Default") -> dict:
    import httpx as _hx
    auth_url = auth_url.rstrip("/")

    # Authenticate via Keystone v3
    token_resp = _hx.post(f"{auth_url}/v3/auth/tokens", json={
        "auth": {
            "identity": {"methods": ["password"], "password": {
                "user": {"name": username, "password": password, "domain": {"name": domain_name}}
            }},
            "scope": {"project": {"name": project_name, "domain": {"name": domain_name}}}
        }
    }, timeout=15.0)
    if token_resp.status_code not in (200, 201):
        raise RuntimeError(f"Keystone auth failed: HTTP {token_resp.status_code}")

    token = token_resp.headers.get("X-Subject-Token", "")
    catalog = token_resp.json().get("token", {}).get("catalog", [])
    project_id = token_resp.json().get("token", {}).get("project", {}).get("id", "")
    headers = {"X-Auth-Token": token}

    def _endpoint(svc_type: str, iface: str = "public") -> str:
        for svc in catalog:
            if svc.get("type") == svc_type:
                for ep in svc.get("endpoints", []):
                    if ep.get("interface") == iface:
                        return ep.get("url", "").rstrip("/")
        return ""

    nova_url    = _endpoint("compute")
    cinder_url  = _endpoint("volumev3") or _endpoint("volumev2") or _endpoint("volume")
    neutron_url = _endpoint("network")

    servers, volumes, floating_ips = [], [], []

    # Nova: compute instances
    if nova_url:
        try:
            resp = _hx.get(f"{nova_url}/servers/detail", headers=headers, timeout=20.0)
            if resp.status_code == 200:
                for s in resp.json().get("servers", []):
                    flavor = s.get("flavor", {})
                    vcpus = flavor.get("vcpus", 0)
                    ram_mb = flavor.get("ram", 0)
                    # fall back to original_name for display
                    flavor_name = flavor.get("original_name") or flavor.get("id", "")
                    if not vcpus:
                        vcpus = 1
                    mem_gb = round(ram_mb / 1024, 1) if ram_mb else 0
                    hourly = round(vcpus * 0.01 + mem_gb * 0.005, 4)
                    raw_status = s.get("status", "").lower()
                    state = {"active": "running", "shutoff": "stopped", "suspended": "suspended",
                             "paused": "suspended", "shelved": "stopped"}.get(raw_status, raw_status)
                    az = s.get("OS-EXT-AZ:availability_zone") or ""
                    servers.append({
                        "id": s.get("id", ""), "name": s.get("name", s.get("id", "")),
                        "type": flavor_name or f"{vcpus}vCPU/{mem_gb}GB",
                        "state": state, "region": az,
                        "resource_type": "os_server",
                        "hourly_usd": hourly, "monthly_usd": round(hourly * 730, 2),
                        "schedulable": state == "running",
                        "vcpus": vcpus, "memory_gb": mem_gb,
                    })
        except Exception:
            pass

    # Cinder: block volumes
    if cinder_url:
        try:
            cinder_base = cinder_url if project_id in cinder_url else f"{cinder_url}/{project_id}"
            resp = _hx.get(f"{cinder_base}/volumes/detail", headers=headers, timeout=20.0)
            if resp.status_code == 200:
                for v in resp.json().get("volumes", []):
                    size_gb = v.get("size", 0)
                    attached = bool(v.get("attachments"))
                    volumes.append({
                        "id": v.get("id", ""), "name": v.get("name") or v.get("id", ""),
                        "size_gb": size_gb, "status": v.get("status", ""),
                        "volume_type": v.get("volume_type") or "—",
                        "attached": attached,
                    })
        except Exception:
            pass

    # Neutron: floating IPs
    if neutron_url:
        try:
            resp = _hx.get(f"{neutron_url}/v2.0/floatingips", headers=headers, timeout=15.0)
            if resp.status_code == 200:
                for fip in resp.json().get("floatingips", []):
                    floating_ips.append({
                        "id": fip.get("id", ""),
                        "ip": fip.get("floating_ip_address", ""),
                        "status": fip.get("status", "").lower(),
                        "associated": bool(fip.get("port_id")),
                    })
        except Exception:
            pass

    total_running = sum(1 for s in servers if s["state"] == "running")
    return {
        "os_servers": servers, "os_volumes": volumes, "os_floating_ips": floating_ips,
        "total_running": total_running,
    }


def _schedule_savings(hourly_usd: float, hour_on: int, hour_off: int, days: str) -> float:
    """Estimate monthly savings from a power schedule."""
    hours_per_day = max(0, hour_off - hour_on) if hour_off > hour_on else 0
    off_hours_per_day = 24 - hours_per_day
    days_per_month = 22 if days == "weekdays" else 30
    return round(hourly_usd * off_hours_per_day * days_per_month, 2)


# ---- Security scan ----------------------------------------------------------

def _fetch_aws_security(access_key_id: str, secret_key: str, regions: list = None,
                         session_token: Optional[str] = None) -> list:
    import boto3
    from botocore.exceptions import ClientError
    _tok = {"aws_session_token": session_token} if session_token else {}
    findings = []
    if not regions:
        regions = ["us-east-1", "us-west-2", "eu-west-1", "ap-southeast-1"]

    # Check RDS publicly accessible instances
    for region in regions:
        try:
            rds = boto3.client("rds", aws_access_key_id=access_key_id,
                               aws_secret_access_key=secret_key, region_name=region, **_tok)
            for db in rds.describe_db_instances().get("DBInstances", []):
                if db.get("PubliclyAccessible"):
                    findings.append({
                        "title": f"RDS instance '{db['DBInstanceIdentifier']}' is publicly accessible",
                        "severity": "high", "status": "fail",
                        "resource": db["DBInstanceIdentifier"], "region": region,
                        "description": "This RDS instance has PubliclyAccessible=true, meaning it has a DNS endpoint resolvable from the internet. It should only be accessible from within the VPC.",
                        "remediation": f"AWS Console → RDS → {db['DBInstanceIdentifier']} → Modify → Connectivity → Publicly accessible → No",
                        "category": "exposure"
                    })
        except Exception:
            pass

    # Check EC2 instances with public IPs
    for region in regions:
        try:
            ec2 = boto3.client("ec2", aws_access_key_id=access_key_id,
                               aws_secret_access_key=secret_key, region_name=region, **_tok)
            resp = ec2.describe_instances(Filters=[{"Name": "instance-state-name", "Values": ["running"]}])
            for res in resp.get("Reservations", []):
                for inst in res.get("Instances", []):
                    if inst.get("PublicIpAddress"):
                        name = next((t["Value"] for t in inst.get("Tags", []) if t["Key"] == "Name"), inst["InstanceId"])
                        findings.append({
                            "title": f"EC2 instance '{name}' has a public IP",
                            "severity": "medium", "status": "warn",
                            "resource": inst["InstanceId"], "region": region,
                            "description": f"Instance {inst['InstanceId']} has public IP {inst['PublicIpAddress']}. Ensure security groups restrict inbound access. Use a bastion host or VPN instead of direct public exposure.",
                            "remediation": "Review security group rules. Remove 0.0.0.0/0 inbound rules on ports 22/3389. Use Systems Manager Session Manager instead.",
                            "category": "exposure"
                        })
        except Exception:
            pass

    # Check security groups with wide open rules
    for region in regions:
        try:
            ec2 = boto3.client("ec2", aws_access_key_id=access_key_id,
                               aws_secret_access_key=secret_key, region_name=region, **_tok)
            for sg in ec2.describe_security_groups().get("SecurityGroups", []):
                for rule in sg.get("IpPermissions", []):
                    for cidr in rule.get("IpRanges", []):
                        if cidr.get("CidrIp") == "0.0.0.0/0":
                            from_port = rule.get("FromPort", 0)
                            to_port = rule.get("ToPort", 65535)
                            if from_port in (22, 3389) or (from_port == 0 and to_port == 65535):
                                findings.append({
                                    "title": f"Security group '{sg['GroupName']}' allows inbound from 0.0.0.0/0",
                                    "severity": "critical" if from_port in (22, 3389) else "high",
                                    "status": "fail",
                                    "resource": sg["GroupId"], "region": region,
                                    "description": f"Security group {sg['GroupName']} ({sg['GroupId']}) allows inbound on port {from_port} from anywhere (0.0.0.0/0). This is a critical security risk.",
                                    "remediation": f"EC2 Console → Security Groups → {sg['GroupId']} → Inbound rules → Remove 0.0.0.0/0 rule on port {from_port}. Replace with your specific IP or use a VPN.",
                                    "category": "network"
                                })
        except Exception:
            pass

    # Check S3 buckets for public access
    try:
        s3 = boto3.client("s3", aws_access_key_id=access_key_id,
                          aws_secret_access_key=secret_key, region_name="us-east-1", **_tok)
        for bucket in s3.list_buckets().get("Buckets", []):
            try:
                acl_resp = s3.get_bucket_acl(Bucket=bucket["Name"])
                for grant in acl_resp.get("Grants", []):
                    grantee = grant.get("Grantee", {})
                    if grantee.get("URI") == "http://acs.amazonaws.com/groups/global/AllUsers":
                        findings.append({
                            "title": f"S3 bucket '{bucket['Name']}' has public ACL",
                            "severity": "critical", "status": "fail",
                            "resource": bucket["Name"], "region": "global",
                            "description": f"Bucket {bucket['Name']} grants read/write access to AllUsers. This exposes your data to the internet.",
                            "remediation": f"S3 Console → {bucket['Name']} → Permissions → Block all public access → Enable all blocks",
                            "category": "data"
                        })
            except Exception:
                pass
    except Exception:
        pass

    if not findings:
        findings.append({
            "title": "No critical issues found in scanned resources",
            "severity": "info", "status": "pass",
            "resource": "—", "region": "—",
            "description": "Scanned RDS instances, EC2 instances, security groups, and S3 buckets. No critical issues detected.",
            "remediation": "Continue monitoring. Enable AWS Security Hub for continuous scanning.",
            "category": "info"
        })

    findings.sort(key=lambda x: {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}.get(x["severity"], 5))
    return findings


def _fetch_azure_security(azure_tenant_id: str, subscription_id: str,
                           client_id: str, client_secret: str) -> list:
    import httpx
    findings = []
    try:
        token = _fetch_azure_token(azure_tenant_id, client_id, client_secret)
        headers = {"Authorization": f"Bearer {token}"}
        base = f"https://management.azure.com/subscriptions/{subscription_id}"

        # Check VMs without disk encryption
        vms_resp = httpx.get(f"{base}/providers/Microsoft.Compute/virtualMachines?api-version=2023-03-01",
                             headers=headers, timeout=15)
        if vms_resp.status_code == 200:
            for vm in vms_resp.json().get("value", []):
                name = vm.get("name", "")
                storage = vm.get("properties", {}).get("storageProfile", {})
                os_disk = storage.get("osDisk", {})
                if not os_disk.get("encryptionSettings", {}).get("enabled"):
                    findings.append({
                        "title": f"VM '{name}' OS disk may not be encrypted",
                        "severity": "high", "status": "warn",
                        "resource": name, "region": vm.get("location", ""),
                        "description": f"VM {name} does not have Azure Disk Encryption explicitly configured. Unencrypted disks expose data if physical media is compromised.",
                        "remediation": f"Azure Portal → VM {name} → Disks → Enable encryption at rest using Azure Disk Encryption or platform-managed keys.",
                        "category": "data"
                    })

        # Check NSGs for wide-open rules
        nsg_resp = httpx.get(f"{base}/providers/Microsoft.Network/networkSecurityGroups?api-version=2023-04-01",
                             headers=headers, timeout=15)
        if nsg_resp.status_code == 200:
            for nsg in nsg_resp.json().get("value", []):
                for rule in nsg.get("properties", {}).get("securityRules", []):
                    props = rule.get("properties", {})
                    if (props.get("direction") == "Inbound" and
                            props.get("access") == "Allow" and
                            props.get("sourceAddressPrefix") in ("*", "0.0.0.0/0", "Internet") and
                            props.get("destinationPortRange") in ("*", "22", "3389")):
                        findings.append({
                            "title": f"NSG '{nsg['name']}' allows inbound from Internet on port {props.get('destinationPortRange')}",
                            "severity": "critical" if props.get("destinationPortRange") in ("22", "3389") else "high",
                            "status": "fail",
                            "resource": nsg["name"], "region": nsg.get("location", ""),
                            "description": f"NSG rule '{rule['name']}' allows inbound traffic from the Internet on port {props.get('destinationPortRange')}. This is a critical security risk.",
                            "remediation": f"Azure Portal → NSG {nsg['name']} → Inbound rules → Remove or restrict rule '{rule['name']}'",
                            "category": "network"
                        })

        # Check Storage Accounts for public blob access
        storage_resp = httpx.get(f"{base}/providers/Microsoft.Storage/storageAccounts?api-version=2023-01-01",
                                  headers=headers, timeout=15)
        if storage_resp.status_code == 200:
            for sa in storage_resp.json().get("value", []):
                props = sa.get("properties", {})
                if props.get("allowBlobPublicAccess") is True:
                    findings.append({
                        "title": f"Storage account '{sa['name']}' allows public blob access",
                        "severity": "high", "status": "fail",
                        "resource": sa["name"], "region": sa.get("location", ""),
                        "description": f"Storage account {sa['name']} has allowBlobPublicAccess=true. Any container with anonymous access enabled will be publicly readable.",
                        "remediation": f"Azure Portal → Storage Account {sa['name']} → Configuration → Allow Blob public access → Disabled",
                        "category": "data"
                    })

    except Exception as e:
        findings.append({
            "title": f"Security scan error: {e}",
            "severity": "info", "status": "error",
            "resource": "—", "region": "—",
            "description": str(e), "remediation": "Check service principal permissions (needs Reader role).",
            "category": "error"
        })

    if not findings:
        findings.append({
            "title": "No critical issues found",
            "severity": "info", "status": "pass",
            "resource": "—", "region": "—",
            "description": "Scanned VMs, NSGs, and Storage accounts. No critical issues detected.",
            "remediation": "Enable Microsoft Defender for Cloud for continuous security posture management.",
            "category": "info"
        })

    findings.sort(key=lambda x: {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}.get(x["severity"], 5))
    return findings


def _fetch_gcp_security(sa_json_str: str, project_id: str) -> list:
    import httpx, json as _json
    findings = []
    try:
        from google.oauth2 import service_account
        import google.auth.transport.requests as _gatr
        sa_info = _json.loads(sa_json_str)
        creds = service_account.Credentials.from_service_account_info(
            sa_info, scopes=["https://www.googleapis.com/auth/cloud-platform.read-only"])
        creds.refresh(_gatr.Request())
        token = creds.token
        headers = {"Authorization": f"Bearer {token}"}

        # Check Compute instances with external IPs
        resp = httpx.get(
            f"https://compute.googleapis.com/compute/v1/projects/{project_id}/aggregated/instances",
            headers=headers, timeout=20)
        if resp.status_code == 200:
            for zone_key, zone_data in resp.json().get("items", {}).items():
                for inst in zone_data.get("instances", []):
                    for iface in inst.get("networkInterfaces", []):
                        for access_config in iface.get("accessConfigs", []):
                            if access_config.get("natIP"):
                                findings.append({
                                    "title": f"Compute instance '{inst['name']}' has external IP {access_config['natIP']}",
                                    "severity": "medium", "status": "warn",
                                    "resource": inst["name"], "region": zone_key.replace("zones/", ""),
                                    "description": f"Instance {inst['name']} has a public IP. Ensure firewall rules restrict inbound access. Use Cloud IAP for SSH instead.",
                                    "remediation": "GCP Console → Compute Engine → VM → Edit → Remove external IP. Use Cloud IAP for SSH access.",
                                    "category": "exposure"
                                })

        # Check VPC Firewall rules allowing all ingress
        fw_resp = httpx.get(
            f"https://compute.googleapis.com/compute/v1/projects/{project_id}/global/firewalls",
            headers=headers, timeout=15)
        if fw_resp.status_code == 200:
            for rule in fw_resp.json().get("items", []):
                if (rule.get("direction") == "INGRESS" and
                        "0.0.0.0/0" in rule.get("sourceRanges", []) and
                        not rule.get("disabled")):
                    for allow in rule.get("allowed", []):
                        ports = allow.get("ports", [])
                        proto = allow.get("IPProtocol", "")
                        if "22" in ports or "3389" in ports or proto == "all":
                            findings.append({
                                "title": f"Firewall rule '{rule['name']}' allows all ingress from 0.0.0.0/0",
                                "severity": "critical" if "22" in ports or "3389" in ports else "high",
                                "status": "fail",
                                "resource": rule["name"], "region": "global",
                                "description": f"Firewall rule {rule['name']} allows inbound traffic from 0.0.0.0/0. This exposes instances to the internet.",
                                "remediation": f"GCP Console → VPC → Firewall → {rule['name']} → Edit → Restrict source ranges to specific IPs or remove ports 22/3389.",
                                "category": "network"
                            })

        # Check for service accounts with editor/owner role in IAM policy
        iam_resp = httpx.post(
            f"https://cloudresourcemanager.googleapis.com/v1/projects/{project_id}:getIamPolicy",
            headers=headers, json={}, timeout=15)
        if iam_resp.status_code == 200:
            for binding in iam_resp.json().get("bindings", []):
                if binding.get("role") in ("roles/editor", "roles/owner"):
                    for member in binding.get("members", []):
                        if member.startswith("serviceAccount:"):
                            findings.append({
                                "title": f"Service account '{member}' has {binding['role']} role",
                                "severity": "high", "status": "fail",
                                "resource": member, "region": "global",
                                "description": f"Service account has broad {binding['role']} permissions. This violates least-privilege principle.",
                                "remediation": "Grant only the specific roles needed. Remove editor/owner from service accounts and replace with granular roles.",
                                "category": "iam"
                            })

    except Exception as e:
        findings.append({
            "title": f"Security scan partial: {str(e)[:100]}",
            "severity": "info", "status": "warn",
            "resource": "—", "region": "—",
            "description": str(e),
            "remediation": "Ensure service account has compute.viewer, cloudsql.viewer, and resourcemanager.projects.getIamPolicy permissions.",
            "category": "error"
        })

    if not findings:
        findings.append({
            "title": "No critical issues found",
            "severity": "info", "status": "pass",
            "resource": "—", "region": "—",
            "description": "Scanned Compute instances, firewall rules, and IAM policies. No critical issues detected.",
            "remediation": "Enable Security Command Center for continuous scanning.",
            "category": "info"
        })

    findings.sort(key=lambda x: {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}.get(x["severity"], 5))
    return findings


# ----- routes ----------------------------------------------------------------

@app.get("/landing", response_class=HTMLResponse)
def landing(request: Request):
    return templates.TemplateResponse("landing.html", {"request": request})


@app.get("/", response_class=HTMLResponse)
def home(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    invoices = (db.query(Invoice)
                  .filter(Invoice.tenant_id == user.tenant_id)
                  .order_by(Invoice.uploaded_at.desc()).all())
    connections = (db.query(CloudConnection)
                     .filter(CloudConnection.tenant_id == user.tenant_id)
                     .order_by(CloudConnection.cloud, CloudConnection.id).all())

    aws_spend       = sum(c.monthly_spend_usd or 0 for c in connections if c.cloud == "aws")
    azure_spend     = sum(c.monthly_spend_usd or 0 for c in connections if c.cloud == "azure")
    gcp_spend       = sum(c.monthly_spend_usd or 0 for c in connections if c.cloud == "gcp")
    openstack_spend = sum(c.monthly_spend_usd or 0 for c in connections if c.cloud == "openstack")
    vmware_spend    = sum(c.monthly_spend_usd or 0 for c in connections if c.cloud == "vmware")
    total_spend = aws_spend + azure_spend + gcp_spend + openstack_spend + vmware_spend

    over_budget = [c for c in connections
                   if (c.monthly_budget_usd or 0) > 0
                   and (c.monthly_spend_usd or 0) > c.monthly_budget_usd]
    active_conns  = sum(1 for c in connections if c.status == "active")
    failed_conns  = sum(1 for c in connections if c.status == "failed")

    top_recs = (db.query(Recommendation)
                  .join(Invoice, Recommendation.invoice_id == Invoice.id)
                  .filter(Invoice.tenant_id == user.tenant_id,
                          Recommendation.status == "new")
                  .order_by(Recommendation.est_monthly_savings.desc())
                  .limit(5).all())
    savings_potential = sum(r.est_monthly_savings for r in top_recs)

    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "invoices": invoices,
        "connections": connections,
        "aws_spend": aws_spend,
        "azure_spend": azure_spend,
        "gcp_spend": gcp_spend,
        "total_spend": total_spend,
        "openstack_spend": openstack_spend,
        "vmware_spend": vmware_spend,
        "over_budget": over_budget,
        "active_conns": active_conns,
        "failed_conns": failed_conns,
        "top_recs": top_recs,
        "savings_potential": savings_potential,
        "format_money": _format_money,
    })


@app.get("/upload", response_class=HTMLResponse)
def upload_form(request: Request):
    return templates.TemplateResponse("upload.html", {"request": request, "error": None})


@app.post("/upload")
async def upload_submit(
    request: Request,
    file: Optional[UploadFile] = File(None),
    pasted: Optional[str] = Form(None),
    cloud: Optional[str] = Form(None),  # "auto" | "aws" | "azure" | "gcp"
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    cloud_override = cloud if cloud in ("aws", "azure", "gcp") else None
    try:
        if file and file.filename:
            content = await file.read()
            name = file.filename.lower()
            if name.endswith(".pdf"):
                parsed = parser_mod.parse_pdf(content, file.filename)
            elif name.endswith(".csv") or name.endswith(".tsv") or name.endswith(".txt"):
                parsed = parser_mod.parse_csv(content, cloud_override=cloud_override)
            else:
                try:
                    parsed = parser_mod.parse_csv(content, cloud_override=cloud_override)
                except Exception:
                    parsed = parser_mod.parse_pdf(content, file.filename)
            inv = _persist_invoice(db, parsed, file.filename, user.tenant_id)
        elif pasted and pasted.strip():
            parsed = parser_mod.parse_pasted_summary(pasted, cloud=cloud_override or "aws")
            inv = _persist_invoice(db, parsed, "pasted-summary.txt", user.tenant_id)
        else:
            return templates.TemplateResponse(
                "upload.html",
                {"request": request, "error": "Please attach a file or paste a summary."},
                status_code=400,
            )
    except Exception as e:
        return templates.TemplateResponse(
            "upload.html",
            {"request": request, "error": f"Could not parse: {e}"},
            status_code=400,
        )
    return RedirectResponse(url=f"/invoice/{inv.id}", status_code=303)


@app.post("/invoice/{invoice_id}/delete")
def delete_invoice(invoice_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    inv = _owned(db, Invoice, invoice_id, user)
    db.delete(inv)
    db.commit()
    return RedirectResponse(url="/", status_code=303)


@app.get("/invoice/{invoice_id}", response_class=HTMLResponse)
def invoice_detail(invoice_id: int, request: Request,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    inv = _owned(db, Invoice, invoice_id, user)

    months = _months(inv)
    items = inv.line_items

    # Spend by service
    by_service: dict[str, float] = defaultdict(float)
    for it in items:
        by_service[it.service or "Unknown"] += it.cost or 0.0
    services_sorted = sorted(by_service.items(), key=lambda kv: kv[1], reverse=True)

    # Service share for table
    total = sum(by_service.values()) or 1.0
    service_rows = [{
        "service": s,
        "monthly": cost / months,
        "total": cost,
        "share": (cost / total) * 100,
    } for s, cost in services_sorted]

    # Spend by region
    by_region: dict[str, float] = defaultdict(float)
    for it in items:
        if it.region:
            by_region[it.region] += it.cost or 0.0
    region_rows = sorted(by_region.items(), key=lambda kv: kv[1], reverse=True)[:10]

    # Findings + recommendations
    findings = sorted(
        inv.findings,
        key=lambda f: ({"high": 0, "medium": 1, "low": 2}.get(f.severity, 3), -f.est_monthly_savings),
    )
    recs = sorted(inv.recommendations, key=lambda r: -r.est_monthly_savings)
    monthly_total = (inv.total_cost or 0) / months

    # Cap savings at 55% per service (alternatives often overlap — stacking
    # them naively double-counts the same dollars). This gives the headline
    # KPI a defensible upper bound.
    SERVICE_CAP = 0.55
    service_monthly: dict[str, float] = {s: c / months for s, c in by_service.items()}
    capped_by_service: dict[str, float] = defaultdict(float)
    raw_by_service: dict[str, float] = defaultdict(float)
    for r in recs:
        raw_by_service[r.service or "—"] += r.est_monthly_savings or 0
    for svc, raw in raw_by_service.items():
        cap = service_monthly.get(svc, 0) * SERVICE_CAP
        capped_by_service[svc] = min(raw, cap) if cap > 0 else raw
    total_potential = sum(capped_by_service.values())

    # Chart data
    chart_services = {
        "labels": [s for s, _ in services_sorted[:10]],
        "values": [round(c / months, 2) for _, c in services_sorted[:10]],
    }

    # Daily cost trend (sum costs by day)
    daily: dict[str, float] = defaultdict(float)
    for it in items:
        if it.usage_date:
            daily[it.usage_date.strftime("%Y-%m-%d")] += it.cost or 0.0
    daily_sorted = sorted(daily.items())
    chart_daily = {
        "labels": [d for d, _ in daily_sorted],
        "values": [round(v, 2) for _, v in daily_sorted],
    }

    # AI deep-dive (cached if previously generated)
    ai_insight = db.query(AIInsight).filter(AIInsight.invoice_id == invoice_id).first()
    ai_payload = json.loads(ai_insight.payload) if ai_insight and ai_insight.payload else None

    # Utilization metrics — group by resource for the exhibit
    metric_rows = (db.query(MetricSeries)
                     .filter(MetricSeries.invoice_id == invoice_id)
                     .order_by(MetricSeries.resource_id, MetricSeries.metric)
                     .all())
    util_resources: dict[str, dict] = {}
    for m in metric_rows:
        rec = util_resources.setdefault(m.resource_id, {
            "resource_id": m.resource_id, "resource_type": m.resource_type,
            "instance_type": m.instance_type, "metrics": {}, "verdict": None,
        })
        rec["metrics"][m.metric] = m
    # attach verdicts
    for rid, rec in util_resources.items():
        v = metrics_mod.evaluate_resource(list(rec["metrics"].values()))
        rec["verdict"] = v
    # sort: under-utilised first (most actionable), then hot, then ok
    def _verdict_rank(rec):
        v = rec["verdict"]
        if not v: return 3
        return {"downsize-large": 0, "downsize-1": 1, "upsize": 2}.get(v.verdict, 3)
    util_list = sorted(util_resources.values(), key=_verdict_rank)
    util_count = len(metric_rows)

    # Recs grouped by service for the alternatives section
    recs_by_service: dict[str, list[Recommendation]] = defaultdict(list)
    for r in recs:
        recs_by_service[r.service or "—"].append(r)

    # Right-sizing only (kind=rightsize)
    rightsize_recs = [r for r in recs if r.kind == "rightsize"]
    alternative_recs = [r for r in recs if r.kind == "alternative"]
    commitment_recs = [r for r in recs if r.kind in ("commitment", "architecture")]

    return templates.TemplateResponse("invoice_detail.html", {
        "request": request,
        "invoice": inv,
        "months": months,
        "monthly_total": monthly_total,
        "service_rows": service_rows,
        "region_rows": region_rows,
        "findings": findings,
        "recs": recs,
        "recs_by_service": dict(recs_by_service),
        "rightsize_recs": rightsize_recs,
        "alternative_recs": alternative_recs,
        "commitment_recs": commitment_recs,
        "total_potential": total_potential,
        "savings_pct": (total_potential / monthly_total * 100) if monthly_total > 0 else 0,
        "chart_services_json": json.dumps(chart_services),
        "chart_daily_json": json.dumps(chart_daily),
        "format_money": _format_money,
        "ai_insight": ai_insight,
        "ai_payload": ai_payload,
        "ai_has_key": ai_analysis.has_api_key(),
        "util_resources": util_list,
        "util_count": util_count,
    })


# ----- utilization (CloudWatch / metrics) endpoints -------------------------

@app.post("/invoice/{invoice_id}/metrics/upload", include_in_schema=False)
async def metrics_upload(
    invoice_id: int,
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    inv = _owned(db, Invoice, invoice_id, user)
    content = await file.read()
    try:
        series = metrics_mod.parse_metrics_csv(content)
    except Exception as e:
        return RedirectResponse(
            f"/invoice/{invoice_id}?metrics_error={type(e).__name__}", status_code=303,
        )
    if not series:
        return RedirectResponse(
            f"/invoice/{invoice_id}?metrics_error=NoSeriesParsed", status_code=303,
        )
    n = metrics_mod.persist_metrics(db, invoice_id, series)
    # Append utilization-driven recommendations
    findings, recs = metrics_mod.build_recommendations(db, inv)
    for f in findings:
        f.invoice_id = inv.id; db.add(f)
    for r in recs:
        r.invoice_id = inv.id; db.add(r)
    db.commit()
    return RedirectResponse(f"/invoice/{invoice_id}", status_code=303)


@app.post("/invoice/{invoice_id}/metrics/clear", include_in_schema=False)
def metrics_clear(invoice_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _owned(db, Invoice, invoice_id, user)  # ownership check
    db.query(MetricSeries).filter(MetricSeries.invoice_id == invoice_id).delete()
    db.commit()
    return RedirectResponse(f"/invoice/{invoice_id}", status_code=303)


@app.post("/invoice/{invoice_id}/ai-analyze", include_in_schema=False)
async def invoice_ai_analyze(
    invoice_id: int,
    use_mock: Optional[str] = Form(None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    inv = _owned(db, Invoice, invoice_id, user)
    if use_mock or not ai_analysis.has_api_key():
        ai_analysis.mock_analysis_for_invoice(db, inv)
    else:
        try:
            await ai_analysis.generate_for_invoice(db, inv)
        except Exception as e:
            return RedirectResponse(
                f"/invoice/{invoice_id}?ai_error={type(e).__name__}", status_code=303,
            )
    return RedirectResponse(f"/invoice/{invoice_id}", status_code=303)


@app.post("/invoice/{invoice_id}/ai-analyze/clear", include_in_schema=False)
def invoice_ai_clear(invoice_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _owned(db, Invoice, invoice_id, user)  # ownership check
    row = db.query(AIInsight).filter(AIInsight.invoice_id == invoice_id).first()
    if row:
        db.delete(row); db.commit()
    return RedirectResponse(f"/invoice/{invoice_id}", status_code=303)


# ============================================================================
# OptScale-style FinOps modules — BEGINS BELOW (gateway removed)
# ============================================================================



# ============================================================================
# OptScale-style FinOps modules
# ============================================================================

def _pool_tree(db: Session, tenant_id: int) -> list[dict]:
    """Return a flat list of pools with depth + computed % consumed."""
    roots = (db.query(Pool)
               .filter(Pool.parent_id.is_(None), Pool.tenant_id == tenant_id).all())
    out: list[dict] = []

    def visit(p: Pool, depth: int):
        pct = (p.current_spend_usd / p.monthly_budget_usd * 100) \
            if p.monthly_budget_usd else 0
        forecast_pct = (p.forecast_usd / p.monthly_budget_usd * 100) \
            if p.monthly_budget_usd else 0
        out.append({
            "id": p.id, "name": p.name, "type": p.type, "depth": depth,
            "owner": p.owner, "color": p.color or "05a364",
            "description": p.description,
            "budget": p.monthly_budget_usd, "current": p.current_spend_usd,
            "forecast": p.forecast_usd, "pct": pct, "forecast_pct": forecast_pct,
            "status": "over" if forecast_pct > 100 else ("watch" if forecast_pct > 85 else "ok"),
            "children_count": len(p.children or []),
        })
        for c in sorted(p.children, key=lambda x: -x.monthly_budget_usd):
            visit(c, depth + 1)

    for r in sorted(roots, key=lambda x: -x.monthly_budget_usd):
        visit(r, 0)
    return out


@app.get("/pools", response_class=HTMLResponse, include_in_schema=False)
def pools_page(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = _pool_tree(db, user.tenant_id)
    total_budget = sum(r["budget"] for r in rows if r["depth"] == 0)
    total_current = sum(r["current"] for r in rows if r["depth"] == 0)
    total_forecast = sum(r["forecast"] for r in rows if r["depth"] == 0)
    over_count = sum(1 for r in rows if r["depth"] >= 1 and r["status"] == "over")
    watch_count = sum(1 for r in rows if r["depth"] >= 1 and r["status"] == "watch")
    return templates.TemplateResponse("pools.html", {
        "request": request, "rows": rows,
        "total_budget": total_budget, "total_current": total_current,
        "total_forecast": total_forecast,
        "over_count": over_count, "watch_count": watch_count,
        "format_money": _format_money,
    })


@app.get("/constraints", response_class=HTMLResponse, include_in_schema=False)
def constraints_page(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    policies = (db.query(Constraint).filter(Constraint.tenant_id == user.tenant_id)
                  .order_by(Constraint.created_at.desc()).all())
    # Violations are scoped through their parent policy's tenant.
    v_base = db.query(ConstraintViolation).join(Constraint).filter(
        Constraint.tenant_id == user.tenant_id)
    violations = (v_base.filter(ConstraintViolation.status == "open")
                        .order_by(ConstraintViolation.est_cost_usd.desc()).all())
    # group violations per policy
    by_policy: dict[int, list[ConstraintViolation]] = defaultdict(list)
    for v in violations:
        by_policy[v.constraint_id].append(v)
    # totals
    total_open_waste = sum(v.est_cost_usd or 0 for v in violations)
    in_progress = v_base.filter(ConstraintViolation.status == "in_progress").count()
    fixed_30d = (v_base.filter(ConstraintViolation.status == "fixed",
                               ConstraintViolation.detected_at >= datetime.utcnow() - timedelta(days=30))
                       .count())
    return templates.TemplateResponse("constraints.html", {
        "request": request,
        "policies": policies, "violations": violations,
        "by_policy": dict(by_policy),
        "total_open_waste": total_open_waste,
        "in_progress": in_progress, "fixed_30d": fixed_30d,
        "format_money": _format_money,
    })


@app.get("/schedules", response_class=HTMLResponse, include_in_schema=False)
def schedules_page(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = (db.query(Schedule).filter(Schedule.tenant_id == user.tenant_id)
              .order_by(Schedule.status, Schedule.est_monthly_savings_usd.desc()).all())
    total_savings = sum(r.est_monthly_savings_usd or 0 for r in rows if (r.status or "") == "active")
    target_count = sum(r.target_count or 0 for r in rows if (r.status or "") == "active")
    connections = db.query(CloudConnection).filter(CloudConnection.tenant_id == user.tenant_id).all()
    conn_map = {c.id: c for c in connections}
    return templates.TemplateResponse("schedules.html", {
        "request": request, "rows": rows,
        "total_savings": total_savings, "target_count": target_count,
        "active_count": sum(1 for r in rows if r.status == "active"),
        "paused_count": sum(1 for r in rows if r.status == "paused"),
        "draft_count": sum(1 for r in rows if r.status == "draft"),
        "connections": connections,
        "conn_map": conn_map,
        "format_money": _format_money,
    })


@app.get("/recommendations", response_class=HTMLResponse, include_in_schema=False)
def recommendations_hub(
    request: Request,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    service: Optional[str] = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    # Recommendations inherit tenant via their invoice.
    base = (db.query(Recommendation).join(Invoice, Recommendation.invoice_id == Invoice.id)
              .filter(Invoice.tenant_id == user.tenant_id))
    q = base
    if status: q = q.filter(Recommendation.status == status)
    if kind: q = q.filter(Recommendation.kind == kind)
    if service: q = q.filter(Recommendation.service == service)
    rows = q.order_by(Recommendation.est_monthly_savings.desc()).all()

    all_recs = base.all()
    st_counts = Counter((r.status or "new") for r in all_recs)
    kind_counts = Counter((r.kind or "") for r in all_recs)
    by_service: dict[str, float] = defaultdict(float)
    for r in all_recs:
        by_service[r.service or "—"] += r.est_monthly_savings or 0
    top_services = sorted(by_service.items(), key=lambda kv: -kv[1])[:8]

    total_potential = sum(r.est_monthly_savings or 0 for r in all_recs
                          if (r.status or "new") in ("new", "in_progress"))
    realised = sum(r.est_monthly_savings or 0 for r in all_recs if r.status == "applied")
    invoices_by_id = {i.id: i for i in
                      db.query(Invoice).filter(Invoice.tenant_id == user.tenant_id).all()}
    return templates.TemplateResponse("recommendations.html", {
        "request": request,
        "rows": rows, "st_counts": dict(st_counts), "kind_counts": dict(kind_counts),
        "top_services": top_services,
        "total_potential": total_potential, "realised": realised,
        "filter": {"status": status, "kind": kind, "service": service},
        "invoices_by_id": invoices_by_id,
        "format_money": _format_money,
    })




@app.post("/recommendations/{rec_id}/status", include_in_schema=False)
def update_rec_status(rec_id: int, status: str = Form(...),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = (db.query(Recommendation).join(Invoice, Recommendation.invoice_id == Invoice.id)
           .filter(Recommendation.id == rec_id, Invoice.tenant_id == user.tenant_id).first())
    if r:
        r.status = status
        r.status_updated_at = datetime.utcnow()
        db.commit()
    return RedirectResponse(url="/recommendations", status_code=303)


@app.post("/violations/{vid}/status", include_in_schema=False)
def update_violation_status(vid: int, status: str = Form(...),
                            user: User = Depends(current_user), db: Session = Depends(get_db)):
    v = (db.query(ConstraintViolation).join(Constraint)
           .filter(ConstraintViolation.id == vid, Constraint.tenant_id == user.tenant_id).first())
    if v:
        v.status = status
        db.commit()
    return RedirectResponse(url="/constraints", status_code=303)


@app.post("/schedules/{sid}/toggle", include_in_schema=False)
def toggle_schedule(sid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = _owned(db, Schedule, sid, user)
    s.status = "paused" if (s.status or "") == "active" else "active"
    db.commit()
    return RedirectResponse(url="/schedules", status_code=303)


# ----- create / delete for FinOps modules (pools, policies, schedules) ------

@app.post("/pools/new", include_in_schema=False)
def pools_new(name: str = Form(...), type: str = Form("team"),
              monthly_budget_usd: float = Form(0.0), owner: str = Form(""),
              parent_id: str = Form(""),
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    pid = None
    if parent_id.strip().isdigit():
        parent = (db.query(Pool)
                    .filter(Pool.id == int(parent_id), Pool.tenant_id == user.tenant_id).first())
        pid = parent.id if parent else None
    db.add(Pool(tenant_id=user.tenant_id, name=name.strip(), type=type,
                monthly_budget_usd=monthly_budget_usd, owner=owner.strip() or None,
                parent_id=pid))
    db.commit()
    return RedirectResponse("/pools", status_code=303)


@app.post("/pools/{pool_id}/delete", include_in_schema=False)
def pools_delete(pool_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(_owned(db, Pool, pool_id, user)); db.commit()
    return RedirectResponse("/pools", status_code=303)


@app.post("/constraints/new", include_in_schema=False)
def constraints_new(name: str = Form(...), type: str = Form("required_tag"),
                    description: str = Form(""), enforcement: str = Form("advisory"),
                    enabled: Optional[str] = Form(None),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.add(Constraint(tenant_id=user.tenant_id, name=name.strip(), type=type,
                      description=description.strip() or None,
                      enforcement="hard" if enforcement == "hard" else "advisory",
                      enabled=bool(enabled), scope="{}", params="{}"))
    db.commit()
    return RedirectResponse("/constraints", status_code=303)


@app.post("/constraints/{cid}/delete", include_in_schema=False)
def constraints_delete(cid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(_owned(db, Constraint, cid, user)); db.commit()
    return RedirectResponse("/constraints", status_code=303)


@app.post("/schedules/new", include_in_schema=False)
def schedules_new(name: str = Form(...), description: str = Form(""),
                  pattern: str = Form(""), timezone: str = Form("UTC"),
                  est_monthly_savings_usd: float = Form(0.0),
                  target_count: int = Form(0), status: str = Form("draft"),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.add(Schedule(tenant_id=user.tenant_id, name=name.strip(),
                    description=description.strip() or None, pattern=pattern.strip() or None,
                    timezone=timezone.strip() or "UTC",
                    est_monthly_savings_usd=est_monthly_savings_usd,
                    target_count=target_count,
                    status=status if status in ("active", "paused", "draft") else "draft"))
    db.commit()
    return RedirectResponse("/schedules", status_code=303)


@app.post("/schedules/{sid}/delete", include_in_schema=False)
def schedules_delete(sid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(_owned(db, Schedule, sid, user)); db.commit()
    return RedirectResponse("/schedules", status_code=303)


# ----- CSV exports (tenant-scoped) ------------------------------------------

def _csv_response(filename: str, header: list, rows: list) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return Response(content=buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/pools/export.csv", include_in_schema=False)
def pools_export(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = [[p.name, p.type, p.owner or "", p.monthly_budget_usd, p.current_spend_usd, p.forecast_usd]
            for p in db.query(Pool).filter(Pool.tenant_id == user.tenant_id).all()]
    return _csv_response("pools.csv",
                         ["name", "type", "owner", "monthly_budget_usd", "current_spend_usd", "forecast_usd"], rows)


@app.get("/constraints/export.csv", include_in_schema=False)
def constraints_export(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = [[c.name, c.type, c.enforcement, "enabled" if c.enabled else "disabled", c.description or ""]
            for c in db.query(Constraint).filter(Constraint.tenant_id == user.tenant_id).all()]
    return _csv_response("policies.csv", ["name", "type", "enforcement", "status", "description"], rows)


@app.get("/schedules/export.csv", include_in_schema=False)
def schedules_export(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = [[s.name, s.status, s.pattern or "", s.timezone, s.target_count, s.est_monthly_savings_usd]
            for s in db.query(Schedule).filter(Schedule.tenant_id == user.tenant_id).all()]
    return _csv_response("schedules.csv",
                         ["name", "status", "pattern", "timezone", "target_count", "est_monthly_savings_usd"], rows)


@app.get("/recommendations/export.csv", include_in_schema=False)
def recommendations_export(user: User = Depends(current_user), db: Session = Depends(get_db)):
    recs = (db.query(Recommendation).join(Invoice, Recommendation.invoice_id == Invoice.id)
              .filter(Invoice.tenant_id == user.tenant_id)
              .order_by(Recommendation.est_monthly_savings.desc()).all())
    rows = [[r.service, r.kind, r.title, r.status, r.confidence, r.effort, r.est_monthly_savings] for r in recs]
    return _csv_response("recommendations.csv",
                         ["service", "kind", "title", "status", "confidence", "effort", "est_monthly_savings"], rows)



# ============================================================================
# Auth — /login, /logout
# ============================================================================

@app.get("/connections", response_class=HTMLResponse, include_in_schema=False)
def connections_page(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ws = user.workspace

    rows = (db.query(CloudConnection)
              .filter(CloudConnection.tenant_id == user.tenant_id)
              .order_by(CloudConnection.cloud, CloudConnection.id)
              .all())

    # Auto-refresh spend for connections not synced in the last hour
    now = datetime.utcnow()
    refreshed = False
    for r in rows:
        age_secs = (now - r.last_synced_at).total_seconds() if r.last_synced_at else 99999
        if age_secs < 3600:
            continue
        try:
            if r.cloud == "aws" and _has_aws_creds(r):
                _kid, _sec, _tok = _aws_credentials(r)
                r.monthly_spend_usd = _fetch_aws_spend_via_keys(_kid, _sec, _tok)
                r.status = "active"; r.last_error = None
            elif r.cloud == "azure" and r.azure_tenant_id and r.service_principal_app_id and r.azure_client_secret:
                # retry=False: this runs silently on every visit to the connections
                # list page for any connection stale >1h — it must never block page
                # load waiting through Azure's retry-after, and it must not be able
                # to silently flip a working connection back to "failed" after a
                # slow multi-attempt retry that the user never asked for.
                r.monthly_spend_usd = _fetch_azure_spend_via_sp(
                    r.azure_tenant_id, r.subscription_id, r.service_principal_app_id, r.azure_client_secret,
                    retry=False)
                r.status = "active"; r.last_error = None
            elif r.cloud == "gcp" and r.gcp_service_account_json and r.bq_billing_dataset:
                r.monthly_spend_usd = _fetch_gcp_spend_via_sa(
                    r.gcp_service_account_json, r.project_id, r.bq_billing_dataset)
                r.status = "active"; r.last_error = None
            else:
                continue
            r.last_synced_at = now
            r.next_sync_at = now + timedelta(hours=24)
            r.bills_ingested_30d = (r.bills_ingested_30d or 0) + 1
            refreshed = True
        except Exception as exc:
            r.failed_syncs_30d = (r.failed_syncs_30d or 0) + 1
            r.status = "failed"
            r.last_error = f"Auto-sync error: {exc}"
            refreshed = True
    if refreshed:
        db.commit()

    # Hydrate JSON columns for the template
    items = []
    for r in rows:
        items.append({
            "row": r,
            "permissions": json.loads(r.permissions or "[]"),
        })

    total_spend = sum(r.monthly_spend_usd or 0 for r in rows)
    active_count = sum(1 for r in rows if r.status == "active")
    stale_count = sum(1 for r in rows if r.status == "stale")
    failed_count = sum(1 for r in rows if r.status == "failed")
    bills_30d = sum(r.bills_ingested_30d or 0 for r in rows)
    last_sync_minutes = None
    if rows:
        most_recent = max((r.last_synced_at for r in rows if r.last_synced_at), default=None)
        if most_recent:
            last_sync_minutes = int((datetime.utcnow() - most_recent).total_seconds() // 60)

    return templates.TemplateResponse("connections.html", {
        "request": request,
        "rows": items,
        "workspace": ws,
        "total_spend": total_spend,
        "active_count": active_count,
        "stale_count": stale_count,
        "failed_count": failed_count,
        "bills_30d": bills_30d,
        "last_sync_minutes": last_sync_minutes,
        "format_money": _format_money,
    })


@app.get("/connections/new", response_class=HTMLResponse, include_in_schema=False)
def connections_new_page(request: Request, cloud: str = "aws",
                         user: User = Depends(current_user), db: Session = Depends(get_db)):
    ws = user.workspace or "org"
    if cloud not in ("aws", "azure", "gcp", "openstack", "vmware"):
        cloud = "aws"
    # Generate a fresh External ID + recommended display name for the customer
    workspace_short = ws.split("-")[0]
    external_id = f"{workspace_short.upper()[:2]}-{secrets.token_hex(4)}-cloudfinops"
    return templates.TemplateResponse("connections_new.html", {
        "request": request,
        "cloud": cloud,
        "workspace": ws,
        "external_id": external_id,
        "cloudfinops_account_id": "284711940826",
    })


@app.post("/connections/new", include_in_schema=False)
async def connections_new_submit(
    request: Request,
    cloud: str = Form(...),
    display_name: str = Form(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    import json as _json
    ws = user.workspace or "org"
    form = await request.form()

    if cloud == "aws":
        auth_method = (form.get("aws_auth_method") or "iam_role").strip()

        if auth_method == "iam_access_key":
            access_key_id = (form.get("aws_access_key_id") or "").strip()
            secret_key = (form.get("aws_secret_access_key") or "").strip()
            c = CloudConnection(
                tenant_id=user.tenant_id, workspace=ws, cloud="aws",
                display_name=display_name,
                account_id=(form.get("account_id") or "").strip() or None,
                sync_method="iam_access_key",
                sync_method_label="IAM Access Key · Cost Explorer API",
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_key,
            )
            c.permissions = _json.dumps([
                "ce:GetCostAndUsage", "ce:GetCostForecast",
                "sts:GetCallerIdentity", "ec2:DescribeInstances",
                "rds:DescribeDBInstances",
            ])
            # Attempt live connection immediately so the user sees real spend
            try:
                spend = _fetch_aws_spend_via_keys(access_key_id, secret_key)
                c.monthly_spend_usd = spend
                c.bills_ingested_30d = 1
                c.status = "active"
                c.last_error = None
            except Exception as exc:
                c.monthly_spend_usd = 0.0
                c.bills_ingested_30d = 0
                c.status = "failed"
                c.last_error = f"Could not connect: {exc}"
        else:
            c = CloudConnection(
                tenant_id=user.tenant_id, workspace=ws, cloud="aws",
                display_name=display_name,
                account_id=(form.get("account_id") or "").strip(),
                role_arn=(form.get("role_arn") or "").strip(),
                external_id=(form.get("external_id") or "").strip(),
                s3_cur_bucket=(form.get("cur_bucket") or "").strip() or None,
                s3_cur_prefix=(form.get("cur_prefix") or "").strip() or None,
                sync_method="cur_s3" if form.get("cur_bucket") else "iam_role",
                sync_method_label="Cross-account IAM role + CUR S3 bucket" if form.get("cur_bucket")
                                  else "Cross-account IAM role + Cost Explorer API",
            )
            c.permissions = _json.dumps([
                "sts:AssumeRole", "s3:GetObject", "s3:ListBucket",
                "ce:GetCostAndUsage", "ec2:DescribeInstances",
                "rds:DescribeDBInstances", "cloudwatch:GetMetricStatistics",
            ])
            if c.role_arn:
                try:
                    _kid, _sec, _tok = _aws_credentials(c)
                    spend = _fetch_aws_spend_via_keys(_kid, _sec, _tok)
                    c.monthly_spend_usd = spend
                    c.bills_ingested_30d = 1
                    c.status = "active"
                    c.last_error = None
                except Exception as exc:
                    c.monthly_spend_usd = 0.0
                    c.bills_ingested_30d = 0
                    c.status = "failed"
                    c.last_error = f"Could not assume role: {exc}"
    elif cloud == "azure":
        az_tenant = (form.get("tenant_id") or "").strip()
        az_sub = (form.get("subscription_id") or "").strip()
        az_client_id = (form.get("sp_app_id") or "").strip()
        az_secret = (form.get("sp_secret") or "").strip()
        c = CloudConnection(
            tenant_id=user.tenant_id, workspace=ws, cloud="azure",
            display_name=display_name,
            account_id=az_sub,
            azure_tenant_id=az_tenant,
            subscription_id=az_sub,
            service_principal_app_id=az_client_id,
            azure_client_secret=az_secret,
            sync_method="service_principal",
            sync_method_label="Service Principal · Cost Management Reader",
        )
        c.permissions = _json.dumps([
            "Microsoft.CostManagement/query/action",
            "Microsoft.Consumption/usageDetails/read",
            "Microsoft.Resources/subscriptions/resourceGroups/read",
        ])
        try:
            # retry=False: this call blocks the connection-creation form submit
            # itself. Azure's retry-with-backoff (in _azure_cost_query) can wait
            # up to 65s on a 429, which is fine for a background/explicit sync
            # but turns "Connect" into a 30-60s hang. Fail fast here instead —
            # the connection still gets created (status reflects the failure),
            # and "Sync now" / the detail page's own retry logic will pick up
            # real numbers once Azure's quota clears.
            spend = _fetch_azure_spend_via_sp(az_tenant, az_sub, az_client_id, az_secret, retry=False)
            c.monthly_spend_usd = spend
            c.bills_ingested_30d = 1
            c.status = "active"
            c.last_error = None
        except Exception as exc:
            c.monthly_spend_usd = 0.0
            c.bills_ingested_30d = 0
            c.status = "failed"
            c.last_error = f"Could not connect: {exc}"
    elif cloud == "openstack":
        auth_url     = (form.get("os_auth_url") or "").strip().rstrip("/")
        os_user      = (form.get("os_username") or "").strip()
        os_pass      = (form.get("os_password") or "").strip()
        os_project   = (form.get("os_project_name") or "").strip()
        os_domain    = (form.get("os_domain_name") or "Default").strip() or "Default"
        manual_spend = float(form.get("monthly_spend_usd") or 0)
        c = CloudConnection(
            tenant_id=user.tenant_id, workspace=ws, cloud="openstack",
            display_name=display_name,
            account_id=os_project,
            sync_method="keystone",
            sync_method_label="Keystone auth · manual billing",
            extra_config=_json.dumps({
                "os_auth_url": auth_url, "os_username": os_user,
                "os_password": os_pass, "os_project_name": os_project,
                "os_domain_name": os_domain,
            }),
        )
        c.permissions = _json.dumps(["identity:get_auth_token", "compute:get_all"])
        c.monthly_spend_usd = manual_spend
        try:
            import httpx as _hx
            r = _hx.post(f"{auth_url}/v3/auth/tokens", json={
                "auth": {
                    "identity": {"methods": ["password"], "password": {
                        "user": {"name": os_user, "password": os_pass, "domain": {"name": os_domain}}
                    }},
                    "scope": {"project": {"name": os_project, "domain": {"name": os_domain}}}
                }
            }, timeout=10.0)
            if r.status_code in (200, 201):
                c.status = "active"; c.bills_ingested_30d = 1; c.last_error = None
            else:
                c.status = "stale"; c.last_error = f"Keystone HTTP {r.status_code} — check credentials"
        except Exception as exc:
            c.status = "stale"; c.last_error = f"Could not reach Keystone: {exc}"

    elif cloud == "vmware":
        vcenter_url  = (form.get("vcenter_url") or "").strip().rstrip("/")
        vc_user      = (form.get("vcenter_username") or "").strip()
        vc_pass      = (form.get("vcenter_password") or "").strip()
        manual_spend = float(form.get("monthly_spend_usd") or 0)
        c = CloudConnection(
            tenant_id=user.tenant_id, workspace=ws, cloud="vmware",
            display_name=display_name,
            account_id=vcenter_url,
            sync_method="vcenter_api",
            sync_method_label="vCenter REST API · manual billing",
            extra_config=_json.dumps({
                "vcenter_url": vcenter_url,
                "vcenter_username": vc_user,
                "vcenter_password": vc_pass,
            }),
        )
        c.permissions = _json.dumps(["System.Read", "VirtualMachine.Inventory.View"])
        c.monthly_spend_usd = manual_spend
        try:
            import httpx as _hx, base64 as _b64
            _auth = _b64.b64encode(f"{vc_user}:{vc_pass}".encode()).decode()
            r = _hx.post(f"{vcenter_url}/api/session",
                         headers={"Authorization": f"Basic {_auth}",
                                  "Content-Type": "application/json"},
                         timeout=10.0, verify=False)
            if r.status_code == 201:
                c.status = "active"; c.bills_ingested_30d = 1; c.last_error = None
            else:
                c.status = "stale"; c.last_error = f"vCenter HTTP {r.status_code} — check credentials"
        except Exception as exc:
            c.status = "stale"; c.last_error = f"Could not reach vCenter: {exc}"

    else:  # gcp
        proj_id = (form.get("project_id") or "").strip()
        sa_json = (form.get("sa_key_json") or "").strip()
        bq_dataset = (form.get("bq_dataset") or "").strip() or None
        c = CloudConnection(
            tenant_id=user.tenant_id, workspace=ws, cloud="gcp",
            display_name=display_name,
            account_id=proj_id,
            project_id=proj_id,
            service_account_email=(form.get("sa_email") or "").strip(),
            bq_billing_dataset=bq_dataset,
            gcp_service_account_json=sa_json,
            sync_method="bq_export" if bq_dataset else "service_account",
            sync_method_label="Service Account + BigQuery billing export" if bq_dataset
                              else "Service Account · Billing API",
        )
        c.permissions = _json.dumps([
            "bigquery.jobs.create", "bigquery.tables.getData",
            "billing.accounts.get", "compute.instances.list",
        ])
        if sa_json and bq_dataset:
            try:
                spend = _fetch_gcp_spend_via_sa(sa_json, proj_id, bq_dataset)
                c.monthly_spend_usd = spend
                c.bills_ingested_30d = 1
                c.status = "active"
                c.last_error = None
            except Exception as exc:
                c.monthly_spend_usd = 0.0
                c.bills_ingested_30d = 0
                c.status = "failed"
                c.last_error = f"Could not connect: {exc}"
        else:
            c.status = "active"
            c.bills_ingested_30d = 0
            c.last_error = None

    c.sync_frequency = "daily"
    if c.status not in ("active", "failed", "stale", "disconnected"):
        c.status = "active"
    if c.monthly_spend_usd is None:
        c.monthly_spend_usd = 0.0
    if c.bills_ingested_30d is None:
        c.bills_ingested_30d = 0
    c.last_synced_at = datetime.utcnow()
    c.next_sync_at = datetime.utcnow() + timedelta(hours=24)
    c.created_by_email = user.email if user else "unknown"

    db.add(c); db.commit()
    return RedirectResponse(f"/connections?added={c.id}", status_code=303)


@app.get("/connections/{conn_id}", response_class=HTMLResponse, include_in_schema=False)
def connection_detail(conn_id: int, request: Request,
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _owned(db, CloudConnection, conn_id, user)

    # Optional custom date range via ?start=YYYY-MM-DD&end=YYYY-MM-DD — falls
    # back to the default "month to date" window when absent or invalid.
    range_start = range_end = None
    start_str = request.query_params.get("start")
    end_str = request.query_params.get("end")
    if start_str and end_str:
        try:
            range_start = datetime.strptime(start_str, "%Y-%m-%d").date()
            range_end = datetime.strptime(end_str, "%Y-%m-%d").date()
            if range_start > range_end:
                range_start, range_end = range_end, range_start
        except ValueError:
            range_start = range_end = None
    cache_suffix = f"{range_start}:{range_end}" if range_start else "mtd"

    billing = None
    billing_error = None
    if c.cloud == "aws" and _has_aws_creds(c):
        try:
            _kid, _sec, _tok = _aws_credentials(c)
            billing = _cached_billing_fetch((c.cloud, c.id, "billing", cache_suffix),
                                             lambda: _fetch_aws_billing_detail(
                                                 _kid, _sec, _tok, range_start=range_start, range_end=range_end))
        except Exception as exc:
            billing_error = str(exc)
    elif c.cloud == "azure" and c.azure_tenant_id and c.service_principal_app_id and c.azure_client_secret:
        try:
            # retry=False: this page has been persistently rate-limited today,
            # and the in-request retry (up to ~65s wait) has been failing on
            # both attempts almost every time — it's pure added latency with no
            # benefit right now. Fail fast; the 2-min error cache still avoids
            # hammering Azure on repeated page loads.
            billing = _cached_billing_fetch((c.cloud, c.id, "billing", cache_suffix), lambda: _fetch_azure_billing_detail(
                c.azure_tenant_id, c.subscription_id, c.service_principal_app_id, c.azure_client_secret,
                retry=False, range_start=range_start, range_end=range_end))
        except Exception as exc:
            billing_error = str(exc)
    elif c.cloud == "gcp" and c.gcp_service_account_json and c.bq_billing_dataset:
        try:
            billing = _cached_billing_fetch((c.cloud, c.id, "billing", cache_suffix), lambda: _fetch_gcp_billing_detail(
                c.gcp_service_account_json, c.project_id, c.bq_billing_dataset,
                range_start=range_start, range_end=range_end))
        except Exception as exc:
            billing_error = str(exc)

    # Month-end forecast only makes sense for the default calendar-month window
    forecast = _compute_forecast(billing) if (billing and not range_start) else None
    anomalies = _detect_anomalies(billing) if billing else []
    recommendations = _generate_recommendations(c, billing) if billing else []

    trend = None
    try:
        if c.cloud == "aws" and _has_aws_creds(c):
            _kid, _sec, _tok = _aws_credentials(c)
            trend = _cached_billing_fetch((c.cloud, c.id, "trend"),
                                           lambda: _fetch_aws_6month_trend(_kid, _sec, _tok))
        elif c.cloud == "azure" and c.azure_tenant_id and c.service_principal_app_id and c.azure_client_secret:
            trend = _cached_billing_fetch((c.cloud, c.id, "trend"), lambda: _fetch_azure_6month_trend(
                c.azure_tenant_id, c.subscription_id, c.service_principal_app_id, c.azure_client_secret,
                retry=False))
        elif c.cloud == "gcp" and c.gcp_service_account_json and c.bq_billing_dataset:
            trend = _cached_billing_fetch((c.cloud, c.id, "trend"), lambda: _fetch_gcp_6month_trend(
                c.gcp_service_account_json, c.project_id, c.bq_billing_dataset))
    except Exception:
        trend = None

    return templates.TemplateResponse("connection_detail.html", {
        "request": request, "conn": c,
        "billing": billing, "billing_error": billing_error,
        "forecast": forecast, "trend": trend,
        "anomalies": anomalies, "recommendations": recommendations,
        "range_start": range_start, "range_end": range_end,
        "format_money": _format_money,
    })


@app.post("/connections/{conn_id}/delete", include_in_schema=False)
def delete_connection(conn_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _owned(db, CloudConnection, conn_id, user)
    db.delete(c)
    db.commit()
    return RedirectResponse("/connections", status_code=303)


@app.get("/connections/{conn_id}/resources", response_class=HTMLResponse, include_in_schema=False)
def connection_resources(conn_id: int, request: Request,
                         user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _owned(db, CloudConnection, conn_id, user)
    inventory = None
    inventory_error = None
    try:
        if c.cloud == "aws" and _has_aws_creds(c):
            _kid, _sec, _tok = _aws_credentials(c)
            inventory = _fetch_aws_inventory(_kid, _sec, _tok)
        elif c.cloud == "azure" and c.azure_tenant_id and c.service_principal_app_id and c.azure_client_secret:
            inventory = _fetch_azure_inventory(c.azure_tenant_id, c.subscription_id,
                                               c.service_principal_app_id, c.azure_client_secret)
        elif c.cloud == "gcp" and c.gcp_service_account_json and c.project_id:
            inventory = _fetch_gcp_inventory(c.gcp_service_account_json, c.project_id)
        elif c.cloud == "vmware" and c.extra_config:
            import json as _j
            cfg = _j.loads(c.extra_config)
            inventory = _fetch_vmware_inventory(
                cfg.get("vcenter_url", ""),
                cfg.get("vcenter_username", ""),
                cfg.get("vcenter_password", ""),
            )
        elif c.cloud == "openstack" and c.extra_config:
            import json as _j
            cfg = _j.loads(c.extra_config)
            inventory = _fetch_openstack_inventory(
                cfg.get("os_auth_url", ""),
                cfg.get("os_username", ""),
                cfg.get("os_password", ""),
                cfg.get("os_project_name", ""),
                cfg.get("os_domain_name", "Default"),
            )
        else:
            inventory_error = "No valid credentials found for this connection."
    except Exception as exc:
        inventory_error = str(exc)

    schedules = db.query(Schedule).filter(
        Schedule.tenant_id == user.tenant_id,
        Schedule.connection_id == conn_id
    ).all()

    return templates.TemplateResponse("connection_resources.html", {
        "request": request, "conn": c,
        "inventory": inventory, "inventory_error": inventory_error,
        "schedules": schedules,
        "format_money": _format_money,
        "schedule_savings": _schedule_savings,
    })


@app.post("/connections/{conn_id}/schedules/new", include_in_schema=False)
async def create_schedule(conn_id: int, request: Request,
                          user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _owned(db, CloudConnection, conn_id, user)
    form = await request.form()
    import calendar as _cal
    hour_on = int(form.get("hour_on", 9))
    hour_off = int(form.get("hour_off", 18))
    days = form.get("days_active", "weekdays")
    resource_ids_raw = form.getlist("resource_ids") or []
    avg_hourly = float(form.get("avg_hourly_usd", 0.05))
    savings = _schedule_savings(avg_hourly, hour_on, hour_off, days)
    s = Schedule(
        tenant_id=user.tenant_id,
        connection_id=conn_id,
        cloud=c.cloud,
        name=form.get("name", f"{c.display_name} power schedule"),
        description=form.get("description", ""),
        hour_on=hour_on,
        hour_off=hour_off,
        days_active=days,
        pattern=f"{days} {hour_on:02d}:00–{hour_off:02d}:00 UTC",
        resource_ids=json.dumps(resource_ids_raw),
        avg_hourly_rate_usd=avg_hourly,
        est_monthly_savings_usd=savings,
        status="active",
    )
    db.add(s)
    db.commit()
    return RedirectResponse(f"/connections/{conn_id}/resources", status_code=303)


@app.post("/schedules/{sched_id}/delete", include_in_schema=False)
def delete_schedule(sched_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = db.query(Schedule).filter(Schedule.id == sched_id, Schedule.tenant_id == user.tenant_id).first()
    if s:
        db.delete(s)
        db.commit()
    return RedirectResponse("/schedules", status_code=303)


@app.post("/connections/{conn_id}/budget", include_in_schema=False)
def set_connection_budget(conn_id: int, budget: float = Form(0.0),
                          user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _owned(db, CloudConnection, conn_id, user)
    new_budget = max(0.0, budget)
    c.monthly_budget_usd = new_budget
    db.commit()
    if new_budget > 0 and user.email:
        _send_email(
            user.email,
            f"Budget alert configured · {c.display_name}",
            f"""
<div style="font-family:sans-serif;max-width:520px;margin:0 auto;padding:24px;">
  <h2 style="color:#0d3d20;margin:0 0 8px;">Budget alert set ✓</h2>
  <p style="color:#555;margin:0 0 20px;">Your monthly budget for <strong>{c.display_name}</strong> has been configured.</p>
  <table style="width:100%;border-collapse:collapse;border:1px solid #e2ddd6;border-radius:8px;overflow:hidden;">
    <tr style="background:#f7f5f2;"><td style="padding:10px 14px;font-size:13px;color:#888;width:40%;">Cloud account</td><td style="padding:10px 14px;font-size:13px;font-weight:600;">{c.display_name} ({c.cloud.upper()})</td></tr>
    <tr><td style="padding:10px 14px;font-size:13px;color:#888;border-top:1px solid #e2ddd6;">Monthly budget</td><td style="padding:10px 14px;font-size:13px;font-weight:600;border-top:1px solid #e2ddd6;">${new_budget:,.0f} / month</td></tr>
    <tr style="background:#f7f5f2;"><td style="padding:10px 14px;font-size:13px;color:#888;border-top:1px solid #e2ddd6;">Alert thresholds</td><td style="padding:10px 14px;font-size:13px;font-weight:600;border-top:1px solid #e2ddd6;">70% (${new_budget*0.7:,.0f}) and 90% (${new_budget*0.9:,.0f})</td></tr>
    <tr><td style="padding:10px 14px;font-size:13px;color:#888;border-top:1px solid #e2ddd6;">Alerts sent to</td><td style="padding:10px 14px;font-size:13px;font-weight:600;border-top:1px solid #e2ddd6;">{user.email}</td></tr>
  </table>
  <p style="margin:20px 0 0;font-size:12px;color:#aaa;">CloudFinOps by devkraft · You will receive email alerts when spend reaches 70% and 90% of your budget.</p>
</div>
"""
        )
    return RedirectResponse(f"/connections/{conn_id}", status_code=303)


@app.get("/connections/{conn_id}/security", response_class=HTMLResponse, include_in_schema=False)
def connection_security(conn_id: int, request: Request,
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _owned(db, CloudConnection, conn_id, user)
    findings = []
    scan_error = None
    try:
        if c.cloud == "aws" and _has_aws_creds(c):
            _kid, _sec, _tok = _aws_credentials(c)
            findings = _fetch_aws_security(_kid, _sec, session_token=_tok)
        elif c.cloud == "azure" and c.azure_tenant_id and c.service_principal_app_id and c.azure_client_secret:
            findings = _fetch_azure_security(c.azure_tenant_id, c.subscription_id,
                                              c.service_principal_app_id, c.azure_client_secret)
        elif c.cloud == "gcp" and c.gcp_service_account_json and c.project_id:
            findings = _fetch_gcp_security(c.gcp_service_account_json, c.project_id)
        else:
            scan_error = "No valid credentials for security scan."
    except Exception as exc:
        scan_error = str(exc)

    critical = sum(1 for f in findings if f["severity"] == "critical")
    high = sum(1 for f in findings if f["severity"] == "high")
    medium = sum(1 for f in findings if f["severity"] == "medium")
    passed = sum(1 for f in findings if f["status"] == "pass")

    return templates.TemplateResponse("connection_security.html", {
        "request": request, "conn": c,
        "findings": findings, "scan_error": scan_error,
        "critical": critical, "high": high, "medium": medium, "passed": passed,
    })


@app.post("/connections/{conn_id}/sync", include_in_schema=False)
def sync_connection(conn_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _owned(db, CloudConnection, conn_id, user)
    _invalidate_billing_cache(c.id)  # explicit sync must always be reflected fresh, not served stale
    try:
        if c.cloud == "aws" and _has_aws_creds(c):
            _kid, _sec, _tok = _aws_credentials(c)
            spend = _fetch_aws_spend_via_keys(_kid, _sec, _tok)
            c.monthly_spend_usd = spend
            c.bills_ingested_30d = (c.bills_ingested_30d or 0) + 1
            c.status = "active"
            c.last_error = None
        elif c.cloud == "azure" and c.azure_tenant_id and c.service_principal_app_id and c.azure_client_secret:
            spend = _fetch_azure_spend_via_sp(
                c.azure_tenant_id, c.subscription_id,
                c.service_principal_app_id, c.azure_client_secret,
                retry=False,
            )
            c.monthly_spend_usd = spend
            c.bills_ingested_30d = (c.bills_ingested_30d or 0) + 1
            c.status = "active"
            c.last_error = None
        elif c.cloud == "gcp" and c.gcp_service_account_json and c.bq_billing_dataset:
            spend = _fetch_gcp_spend_via_sa(
                c.gcp_service_account_json, c.project_id, c.bq_billing_dataset,
            )
            c.monthly_spend_usd = spend
            c.bills_ingested_30d = (c.bills_ingested_30d or 0) + 1
            c.status = "active"
            c.last_error = None
        else:
            c.status = "active"
            c.last_error = None
    except Exception as exc:
        c.failed_syncs_30d = (c.failed_syncs_30d or 0) + 1
        c.status = "failed"
        c.last_error = f"Sync error: {exc}"
    c.last_synced_at = datetime.utcnow()
    c.next_sync_at = datetime.utcnow() + timedelta(hours=24)
    db.commit()
    # Send budget threshold email if applicable
    if c.monthly_budget_usd and c.monthly_budget_usd > 0 and c.monthly_spend_usd:
        pct = c.monthly_spend_usd / c.monthly_budget_usd * 100
        threshold = None
        if pct >= 90:
            threshold = 90
        elif pct >= 70:
            threshold = 70
        if threshold and user.email:
            _send_email(
                user.email,
                f"⚠ Budget alert: {threshold}% reached · {c.display_name}",
                f"""
<div style="font-family:sans-serif;max-width:520px;margin:0 auto;padding:24px;">
  <h2 style="color:{'#a02822' if threshold>=90 else '#9a5a00'};margin:0 0 8px;">{'⛔ Critical' if threshold>=90 else '⚠ Warning'}: {threshold}% budget used</h2>
  <p style="color:#555;margin:0 0 20px;"><strong>{c.display_name}</strong> has reached <strong>{pct:.0f}%</strong> of its monthly budget.</p>
  <table style="width:100%;border-collapse:collapse;border:1px solid #e2ddd6;border-radius:8px;overflow:hidden;">
    <tr style="background:#f7f5f2;"><td style="padding:10px 14px;font-size:13px;color:#888;width:40%;">Cloud account</td><td style="padding:10px 14px;font-size:13px;font-weight:600;">{c.display_name}</td></tr>
    <tr><td style="padding:10px 14px;font-size:13px;color:#888;border-top:1px solid #e2ddd6;">Monthly budget</td><td style="padding:10px 14px;font-size:13px;font-weight:600;border-top:1px solid #e2ddd6;">${c.monthly_budget_usd:,.0f}</td></tr>
    <tr style="background:#f7f5f2;"><td style="padding:10px 14px;font-size:13px;color:#888;border-top:1px solid #e2ddd6;">Current spend</td><td style="padding:10px 14px;font-size:13px;font-weight:700;color:{'#a02822' if threshold>=90 else '#9a5a00'};border-top:1px solid #e2ddd6;">${c.monthly_spend_usd:,.0f} ({pct:.0f}%)</td></tr>
    <tr><td style="padding:10px 14px;font-size:13px;color:#888;border-top:1px solid #e2ddd6;">Remaining</td><td style="padding:10px 14px;font-size:13px;font-weight:600;border-top:1px solid #e2ddd6;">${max(0, c.monthly_budget_usd - c.monthly_spend_usd):,.0f}</td></tr>
  </table>
  <p style="margin:16px 0 0;font-size:13px;"><a href="https://cloudfinops.devkraft.ai/connections/{c.id}" style="color:#0d3d20;font-weight:600;">View recommendations →</a></p>
  <p style="margin:20px 0 0;font-size:12px;color:#aaa;">CloudFinOps by devkraft · This alert was triggered by your budget settings.</p>
</div>
"""
            )
    return RedirectResponse("/connections", status_code=303)


@app.post("/connections/sync-all", include_in_schema=False)
def sync_all_connections(user: User = Depends(current_user), db: Session = Depends(get_db)):
    now = datetime.utcnow()
    for c in db.query(CloudConnection).filter(CloudConnection.tenant_id == user.tenant_id).all():
        _invalidate_billing_cache(c.id)  # explicit sync must always be reflected fresh, not served stale
        try:
            if c.cloud == "aws" and _has_aws_creds(c):
                _kid, _sec, _tok = _aws_credentials(c)
                spend = _fetch_aws_spend_via_keys(_kid, _sec, _tok)
                c.monthly_spend_usd = spend
                c.bills_ingested_30d = (c.bills_ingested_30d or 0) + 1
                c.status = "active"
                c.last_error = None
            elif c.cloud == "azure" and c.azure_tenant_id and c.service_principal_app_id and c.azure_client_secret:
                spend = _fetch_azure_spend_via_sp(
                    c.azure_tenant_id, c.subscription_id,
                    c.service_principal_app_id, c.azure_client_secret,
                    retry=False,
                )
                c.monthly_spend_usd = spend
                c.bills_ingested_30d = (c.bills_ingested_30d or 0) + 1
                c.status = "active"
                c.last_error = None
            elif c.cloud == "gcp" and c.gcp_service_account_json and c.bq_billing_dataset:
                spend = _fetch_gcp_spend_via_sa(
                    c.gcp_service_account_json, c.project_id, c.bq_billing_dataset,
                )
                c.monthly_spend_usd = spend
                c.bills_ingested_30d = (c.bills_ingested_30d or 0) + 1
                c.status = "active"
                c.last_error = None
            else:
                c.status = "active"
                c.last_error = None
        except Exception as exc:
            c.failed_syncs_30d = (c.failed_syncs_30d or 0) + 1
            c.status = "failed"
            c.last_error = f"Sync error: {exc}"
        c.last_synced_at = now
        c.next_sync_at = now + timedelta(hours=24)
    db.commit()
    return RedirectResponse("/connections", status_code=303)


@app.get("/login", response_class=HTMLResponse, include_in_schema=False)
def login_page(request: Request, error: Optional[str] = None,
               msg: Optional[str] = None,
               next: Optional[str] = None, db: Session = Depends(get_db)):
    return templates.TemplateResponse("login.html", {
        "request": request,
        "error": error,
        "msg": msg,
        "next_url": next or "/",
    })


@app.post("/login", include_in_schema=False)
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    next: Optional[str] = Form("/"),
    db: Session = Depends(get_db),
):
    email = (email or "").strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user or not auth_mod.verify_password(password, user.password_hash):
        return RedirectResponse(
            url=f"/login?error=Invalid+email+or+password&next={next}",
            status_code=303,
        )
    user.last_login_at = datetime.utcnow()
    db.commit()
    token = auth_mod.issue_session(user.id)
    resp = RedirectResponse(url=next or "/", status_code=303)
    resp.set_cookie(
        key=auth_mod.SESSION_COOKIE, value=token,
        max_age=auth_mod.SESSION_TTL_DAYS * 86400,
        httponly=True, samesite="lax", secure=auth_mod.SECURE_COOKIES,
    )
    return resp


@app.post("/logout", include_in_schema=False)
def logout(request: Request):
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(auth_mod.SESSION_COOKIE)
    return resp


# ---- Settings ---------------------------------------------------------------

@app.get("/settings", response_class=HTMLResponse, include_in_schema=False)
def settings_page(request: Request, user: User = Depends(current_user),
                  msg: Optional[str] = None, error: Optional[str] = None):
    return templates.TemplateResponse("settings.html", {
        "request": request, "user": user, "msg": msg, "error": error,
    })


@app.post("/settings", include_in_schema=False)
async def settings_submit(request: Request, user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    form = await request.form()
    action = (form.get("action") or "profile").strip()

    if action == "profile":
        name = (form.get("name") or "").strip()
        title = (form.get("title") or "").strip()
        initials = (form.get("initials") or "").strip().upper()[:3]
        u = db.query(User).filter(User.id == user.id).first()
        if u:
            if name:
                u.name = name
            u.title_hint = title or u.title_hint
            if initials:
                u.initials = initials
            db.commit()
        return RedirectResponse("/settings?msg=Profile+updated+successfully", status_code=303)

    elif action == "password":
        current_pw = form.get("current_password", "")
        new_pw = form.get("new_password", "")
        confirm_pw = form.get("confirm_password", "")
        if not auth_mod.verify_password(current_pw, user.password_hash):
            return RedirectResponse("/settings?error=Current+password+is+incorrect", status_code=303)
        if len(new_pw) < 8:
            return RedirectResponse("/settings?error=Password+must+be+at+least+8+characters", status_code=303)
        if new_pw != confirm_pw:
            return RedirectResponse("/settings?error=Passwords+do+not+match", status_code=303)
        u = db.query(User).filter(User.id == user.id).first()
        if u:
            u.password_hash = auth_mod.hash_password(new_pw)
            db.commit()
        return RedirectResponse("/settings?msg=Password+changed+successfully", status_code=303)

    return RedirectResponse("/settings", status_code=303)


@app.get("/org-settings", response_class=HTMLResponse, include_in_schema=False)
def org_settings_page(request: Request, user: User = Depends(current_user),
                       db: Session = Depends(get_db),
                       msg: Optional[str] = None, error: Optional[str] = None):
    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
    member_count = db.query(User).filter(User.tenant_id == user.tenant_id).count()
    conn_count = db.query(CloudConnection).filter(CloudConnection.tenant_id == user.tenant_id).count()
    has_key = bool(getattr(tenant, "anthropic_api_key", None) or os.environ.get("ANTHROPIC_API_KEY", ""))
    return templates.TemplateResponse("org_settings.html", {
        "request": request, "user": user, "tenant": tenant,
        "member_count": member_count, "conn_count": conn_count,
        "msg": msg, "error": error, "has_anthropic_key": has_key,
    })


@app.post("/org-settings", include_in_schema=False)
async def org_settings_submit(request: Request, user: User = Depends(current_user),
                               db: Session = Depends(get_db)):
    if user.role not in ("admin", "owner"):
        return RedirectResponse("/org-settings?error=Only+admins+can+change+org+settings", status_code=303)
    form = await request.form()
    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
    if tenant:
        name = (form.get("name") or "").strip()
        if name:
            tenant.name = name
            db.query(User).filter(User.tenant_id == user.tenant_id).update(
                {"workspace_label": f"{name} · team"},
                synchronize_session=False,
            )
        anthropic_key = (form.get("anthropic_api_key") or "").strip()
        if anthropic_key:
            tenant.anthropic_api_key = anthropic_key
        elif form.get("clear_anthropic_key") == "1":
            tenant.anthropic_api_key = None
        db.commit()
    return RedirectResponse("/org-settings?msg=Organization+settings+saved", status_code=303)


# ---------------------------------------------------------------------------
# Self-service onboarding: sign up creates a new tenant + its Owner user.
# ---------------------------------------------------------------------------

@app.get("/signup", response_class=HTMLResponse, include_in_schema=False)
def signup_page(request: Request, error: Optional[str] = None):
    return templates.TemplateResponse("signup.html", {"request": request, "error": error})


@app.post("/signup", include_in_schema=False)
def signup_submit(
    request: Request,
    org_name: str = Form(...),
    name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    confirm: str = Form(...),
    db: Session = Depends(get_db),
):
    org_name = (org_name or "").strip()
    name = (name or "").strip()
    email = (email or "").strip().lower()

    def _back(err: str):
        return templates.TemplateResponse(
            "signup.html",
            {"request": request, "error": err,
             "org_name": org_name, "name": name, "email": email},
            status_code=400,
        )

    if not (org_name and name and email and password):
        return _back("All fields are required.")
    if len(password) < 8:
        return _back("Password must be at least 8 characters.")
    if password != confirm:
        return _back("Passwords do not match.")
    if db.query(User).filter(User.email == email).first():
        return _back("An account with that email already exists.")

    # Unique tenant slug derived from the org name.
    base = auth_mod.make_slug(org_name)
    slug, i = base, 2
    while db.query(Tenant).filter(Tenant.slug == slug).first():
        slug, i = f"{base}-{i}", i + 1

    tenant = Tenant(name=org_name, slug=slug, plan="free", status="active")
    db.add(tenant)
    db.flush()  # assign tenant.id

    initials = ("".join(p[0] for p in name.split()[:2]) or email[:1]).upper()
    user = User(
        tenant_id=tenant.id,
        email=email,
        password_hash=auth_mod.hash_password(password),
        name=name,
        role="owner",
        workspace=slug,
        workspace_label=f"{org_name} · owner",
        initials=initials,
        last_login_at=datetime.utcnow(),
    )
    db.add(user)
    db.commit()

    resp = RedirectResponse(url="/", status_code=303)
    auth_mod.set_session(resp, user.id)
    return resp


# ---------------------------------------------------------------------------
# Password reset (dev mode: link is surfaced on-page + logged, not emailed).
# ---------------------------------------------------------------------------

def _valid_reset(db: Session, token: str) -> Optional[PasswordReset]:
    if not token:
        return None
    pr = (db.query(PasswordReset)
            .filter(PasswordReset.token_hash == auth_mod.hash_token(token))
            .first())
    if not pr or pr.used_at is not None or pr.expires_at < datetime.utcnow():
        return None
    return pr


@app.get("/forgot-password", response_class=HTMLResponse, include_in_schema=False)
def forgot_page(request: Request):
    return templates.TemplateResponse("forgot_password.html", {"request": request})


@app.post("/forgot-password", response_class=HTMLResponse, include_in_schema=False)
def forgot_submit(request: Request, email: str = Form(...), db: Session = Depends(get_db)):
    email = (email or "").strip().lower()
    user = db.query(User).filter(User.email == email).first()
    reset_link = None
    if user:
        raw = secrets.token_urlsafe(32)
        db.add(PasswordReset(
            user_id=user.id,
            token_hash=auth_mod.hash_token(raw),
            expires_at=datetime.utcnow() + timedelta(minutes=auth_mod.RESET_TTL_MINUTES),
        ))
        db.commit()
        reset_link = str(request.base_url).rstrip("/") + f"/reset-password?token={raw}"
        _send_email(
            email, "Reset your CloudFinOps password",
            f"<p>Click the link below to reset your password. It expires in "
            f"{auth_mod.RESET_TTL_MINUTES} minutes.</p>"
            f"<p><a href='{reset_link}'>{reset_link}</a></p>",
        )
    # Same response whether or not the email exists (no account enumeration).
    return templates.TemplateResponse(
        "forgot_password.html",
        {"request": request, "sent": True, "reset_link": reset_link},
    )


@app.get("/reset-password", response_class=HTMLResponse, include_in_schema=False)
def reset_page(request: Request, token: str = "", db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        "reset_password.html",
        {"request": request, "token": token, "valid": _valid_reset(db, token) is not None},
    )


@app.post("/reset-password", include_in_schema=False)
def reset_submit(
    request: Request,
    token: str = Form(...),
    password: str = Form(...),
    confirm: str = Form(...),
    db: Session = Depends(get_db),
):
    pr = _valid_reset(db, token)

    def _back(err: str, valid: bool):
        return templates.TemplateResponse(
            "reset_password.html",
            {"request": request, "token": token, "valid": valid, "error": err},
            status_code=400,
        )

    if not pr:
        return _back("This reset link is invalid or has expired.", False)
    if len(password) < 8:
        return _back("Password must be at least 8 characters.", True)
    if password != confirm:
        return _back("Passwords do not match.", True)

    user = db.get(User, pr.user_id)
    user.password_hash = auth_mod.hash_password(password)
    pr.used_at = datetime.utcnow()
    db.commit()
    return RedirectResponse(
        url="/login?msg=Password+updated.+Please+sign+in.", status_code=303,
    )


# ---------------------------------------------------------------------------
# Members — tenant user management (admin+). Invites use the same dev-link
# token mechanism as password reset (no email provider configured).
# ---------------------------------------------------------------------------

_ASSIGNABLE_ROLES = ("viewer", "member", "admin")


@app.get("/members", response_class=HTMLResponse, include_in_schema=False)
def members_page(request: Request, invite_link: Optional[str] = None,
                 admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    members = (db.query(User).filter(User.tenant_id == admin.tenant_id)
                 .order_by(User.created_at.asc()).all())
    return templates.TemplateResponse("members.html", {
        "request": request,
        "members": members,
        "assignable_roles": _ASSIGNABLE_ROLES,
        "invite_link": invite_link,
        "me": admin,
    })


@app.post("/members/invite", include_in_schema=False)
def members_invite(request: Request, name: str = Form(...), email: str = Form(...),
                   role: str = Form("member"),
                   admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    name = (name or "").strip()
    email = (email or "").strip().lower()
    role = role if role in _ASSIGNABLE_ROLES else "member"
    if not name or not email:
        raise HTTPException(400, "Name and email are required.")
    if db.query(User).filter(User.email == email).first():
        return RedirectResponse("/members?err=exists", status_code=303)

    initials = ("".join(p[0] for p in name.split()[:2]) or email[:1]).upper()
    invitee = User(
        tenant_id=admin.tenant_id, email=email, name=name, role=role,
        password_hash=auth_mod.hash_password(secrets.token_urlsafe(32)),  # unusable until set
        workspace=admin.workspace, workspace_label=admin.workspace_label,
        initials=initials,
    )
    db.add(invitee); db.flush()
    raw = secrets.token_urlsafe(32)
    db.add(PasswordReset(
        user_id=invitee.id, token_hash=auth_mod.hash_token(raw),
        expires_at=datetime.utcnow() + timedelta(days=7),
    ))
    db.commit()
    link = str(request.base_url).rstrip("/") + f"/reset-password?token={raw}"
    _send_email(
        email, f"You've been invited to {admin.workspace_label or 'CloudFinOps by devkraft'}",
        f"<p>{admin.name} invited you as <strong>{role}</strong>. "
        f"Click below to set your password and sign in.</p>"
        f"<p><a href='{link}'>{link}</a></p>"
        f"<p>This link expires in 7 days.</p>",
    )
    return RedirectResponse(f"/members?invite_link={link}", status_code=303)


@app.post("/members/{member_id}/role", include_in_schema=False)
def members_set_role(member_id: int, role: str = Form(...),
                     admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    m = _owned_user(db, member_id, admin)
    if m.role == "owner" or m.id == admin.id:
        raise HTTPException(403, "Can't change this member's role.")
    if role in _ASSIGNABLE_ROLES:
        m.role = role
        db.commit()
    return RedirectResponse("/members", status_code=303)


@app.post("/members/{member_id}/remove", include_in_schema=False)
def members_remove(member_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    m = _owned_user(db, member_id, admin)
    if m.role == "owner" or m.id == admin.id:
        raise HTTPException(403, "Can't remove this member.")
    db.delete(m); db.commit()
    return RedirectResponse("/members", status_code=303)


def _owned_user(db: Session, user_id: int, admin: User) -> User:
    m = (db.query(User)
           .filter(User.id == user_id, User.tenant_id == admin.tenant_id).first())
    if m is None:
        raise HTTPException(404, "Member not found")
    return m


# ---------------------------------------------------------------------------
# FinOps assistant — tenant-scoped Q&A over the caller's own cost data.
# Read-only: available to every role (including viewers). Works offline;
# uses Claude when ANTHROPIC_API_KEY is set.
# ---------------------------------------------------------------------------

@app.get("/assistant", response_class=HTMLResponse, include_in_schema=False)
def assistant_page(request: Request, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
    tenant_key = getattr(tenant, "anthropic_api_key", None) or ""
    return templates.TemplateResponse("assistant.html", {
        "request": request,
        "suggestions": assistant_mod.SUGGESTIONS,
        "ai_enabled": assistant_mod.has_api_key(tenant_key),
        "me": user,
    })


@app.post("/assistant/ask", include_in_schema=False)
def assistant_ask(question: str = Form(...),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = (question or "").strip()
    if not q:
        return JSONResponse({"answer": "Ask me something about your cloud costs.", "mode": "offline"})
    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
    tenant_key = getattr(tenant, "anthropic_api_key", None) or ""
    result = assistant_mod.answer(db, user.tenant_id, q, tenant_key)
    return JSONResponse(result)


# ---------------------------------------------------------------------------
# AI token cost calculator — estimate/compare monthly LLM API spend across
# providers (OpenAI, Anthropic, Google Gemini via AI Studio / GCP Vertex AI,
# Meta, Mistral, DeepSeek, xAI, Cohere). Pure calculator over the static
# ai_pricing catalog — no external calls, no data mutation. Read-only:
# available to every role, including viewers.
# ---------------------------------------------------------------------------

def _ai_costs_payload(model: ai_pricing.Model, scenario: ai_pricing.Scenario) -> dict:
    breakdown = ai_pricing.cost_for(model, scenario)
    alts = ai_pricing.alternatives(model, scenario)
    return {
        "model": {
            "id": model.id, "name": model.name, "provider": model.provider, "tier": model.tier,
            "context_window": model.context_window, "available_via": list(model.available_via),
            "notes": model.notes,
        },
        "scenario": {
            "input_tokens_per_request": scenario.input_tokens_per_request,
            "output_tokens_per_request": scenario.output_tokens_per_request,
            "requests_per_month": scenario.requests_per_month,
            "cached_input_pct": scenario.cached_input_pct,
            "use_batch": scenario.use_batch,
        },
        "breakdown": {
            "input_cost": breakdown.input_cost, "output_cost": breakdown.output_cost,
            "cache_savings": breakdown.cache_savings, "batch_savings": breakdown.batch_savings,
            "monthly_cost": breakdown.monthly_cost, "monthly_cost_naive": breakdown.monthly_cost_naive,
            "notes": breakdown.notes,
        },
        "alternatives": [
            {"model_id": a.model_id, "model_name": a.model_name, "provider": a.provider, "tier": a.tier,
             "monthly_cost": a.monthly_cost, "monthly_cost_naive": a.monthly_cost_naive}
            for a in alts
        ],
    }


def _ai_billing_for_tenant(db: Session, tenant_id: int, cloud: str) -> Optional[dict]:
    """Real AI/LLM spend detail — Vertex AI/Gemini for GCP, Azure OpenAI/Cognitive
    Services for Azure — aggregated live across all of the tenant's connected
    accounts for the given cloud into the same {billing, trend, forecast} shape
    connection_detail.html uses, so the AI costs page can render the identical
    KPI row / spend chart / 6-month trend / by-service / by-region exhibits per
    cloud tab. Best-effort: a connection that fails to query (stale credentials,
    no data yet) is skipped rather than breaking the page. Returns None if no
    connection for that cloud has AI spend data."""
    if cloud == "gcp":
        conns = (db.query(CloudConnection)
                   .filter(CloudConnection.tenant_id == tenant_id,
                           CloudConnection.cloud == "gcp",
                           CloudConnection.gcp_service_account_json.isnot(None),
                           CloudConnection.bq_billing_dataset.isnot(None))
                   .all())
    elif cloud == "azure":
        conns = (db.query(CloudConnection)
                   .filter(CloudConnection.tenant_id == tenant_id,
                           CloudConnection.cloud == "azure",
                           CloudConnection.azure_tenant_id.isnot(None),
                           CloudConnection.service_principal_app_id.isnot(None),
                           CloudConnection.azure_client_secret.isnot(None))
                   .all())
    else:
        return None
    if not conns:
        return None

    daily: dict[str, float] = defaultdict(float)
    by_service: dict[str, float] = defaultdict(float)
    by_service_prev: dict[str, float] = defaultdict(float)
    by_region: dict[str, float] = defaultdict(float)
    by_month: dict[str, float] = defaultdict(float)
    connection_names = []
    currencies_seen = []

    for c in conns:
        try:
            if cloud == "gcp":
                b = _cached_billing_fetch((c.cloud, c.id, "ai_billing"), lambda: _fetch_gcp_ai_billing_detail(
                    c.gcp_service_account_json, c.project_id, c.bq_billing_dataset))
                t = _cached_billing_fetch((c.cloud, c.id, "ai_trend"), lambda: _fetch_gcp_ai_6month_trend(
                    c.gcp_service_account_json, c.project_id, c.bq_billing_dataset))
            else:
                b = _cached_billing_fetch((c.cloud, c.id, "ai_billing"), lambda: _fetch_azure_ai_billing_detail(
                    c.azure_tenant_id, c.subscription_id, c.service_principal_app_id, c.azure_client_secret,
                    retry=False))
                t = _cached_billing_fetch((c.cloud, c.id, "ai_trend"), lambda: _fetch_azure_ai_6month_trend(
                    c.azure_tenant_id, c.subscription_id, c.service_principal_app_id, c.azure_client_secret,
                    retry=False))
        except Exception:
            continue
        connection_names.append(c.display_name)
        if b.get("currency") and b["currency"] not in currencies_seen:
            currencies_seen.append(b["currency"])
        for d in b["daily"]:
            daily[d["date"]] += d["cost"]
        for s in b["by_service"]:
            by_service[s["name"]] += s["cost"]
        for s in b["by_service_prev"]:
            by_service_prev[s["name"]] += s["cost"]
        for r in b["by_region"]:
            by_region[r["name"]] += r["cost"]
        for m in t:
            by_month[m["month"]] += m["cost"]

    if not connection_names:
        return None

    total = sum(by_service.values())
    prev_total = sum(by_service_prev.values())
    change_pct = ((total - prev_total) / prev_total * 100) if prev_total > 0 else 0
    days_elapsed = max(1, datetime.utcnow().day)

    billing = {
        "total": round(total, 2),
        "prev_total": round(prev_total, 2),
        "change_pct": round(change_pct, 1),
        "daily_avg": round(total / days_elapsed, 2),
        "by_service": sorted(({"name": k, "cost": round(v, 2)} for k, v in by_service.items()),
                              key=lambda x: -x["cost"]),
        "by_region": sorted(({"name": k, "cost": round(v, 2)} for k, v in by_region.items()),
                             key=lambda x: -x["cost"]),
        "daily": sorted(({"date": k, "cost": round(v, 2)} for k, v in daily.items()),
                         key=lambda x: x["date"]),
        # Best-effort: the currency of the first connection that reported one.
        # If connections for this cloud bill in *different* currencies, this
        # total is summing mismatched units — currencies_mixed flags that.
        "currency": currencies_seen[0] if currencies_seen else "USD",
    }
    trend = sorted(({"month": k, "cost": round(v, 2)} for k, v in by_month.items()),
                    key=lambda x: x["month"])

    return {
        "billing": billing,
        "trend": trend,
        "forecast": _compute_forecast(billing),
        "connection_names": connection_names,
        "currencies_mixed": len(currencies_seen) > 1,
    }


@app.get("/ai-costs", response_class=HTMLResponse, include_in_schema=False)
def ai_costs_page(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    model_id = request.query_params.get("model_id") or "gemini-2.5-flash"
    model = ai_pricing.by_id(model_id) or ai_pricing.by_id("gemini-2.5-flash")
    gcp_ai = _ai_billing_for_tenant(db, user.tenant_id, "gcp")
    azure_ai = _ai_billing_for_tenant(db, user.tenant_id, "azure")

    def _ctx(ai):
        return {
            "billing": ai["billing"] if ai else None,
            "trend": ai["trend"] if ai else None,
            "forecast": ai["forecast"] if ai else None,
            "connection_names": ai["connection_names"] if ai else [],
            "currencies_mixed": ai["currencies_mixed"] if ai else False,
        }

    return templates.TemplateResponse("ai_costs.html", {
        "request": request,
        "me": user,
        "providers": ai_pricing.models_for_dropdown(),
        "default_model_id": model.id,
        "gcp_ai": _ctx(gcp_ai),
        "azure_ai": _ctx(azure_ai),
    })


@app.post("/ai-costs/calculate", include_in_schema=False)
def ai_costs_calculate(
    model_id: str = Form(...),
    input_tokens: int = Form(0),
    output_tokens: int = Form(0),
    requests_per_month: int = Form(0),
    cached_pct: float = Form(0.0),
    use_batch: bool = Form(False),
    user: User = Depends(current_user),
):
    model = ai_pricing.by_id(model_id)
    if model is None:
        raise HTTPException(404, "Unknown model")
    scenario = ai_pricing.Scenario(
        input_tokens_per_request=max(0, input_tokens),
        output_tokens_per_request=max(0, output_tokens),
        requests_per_month=max(0, requests_per_month),
        cached_input_pct=max(0.0, min(100.0, cached_pct)),
        use_batch=use_batch,
    )
    return JSONResponse(_ai_costs_payload(model, scenario))
