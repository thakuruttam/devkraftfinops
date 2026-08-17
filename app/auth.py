"""
Auth — pbkdf2 password hashing + signed session cookie.

Session cookie:  dk_session = <signed token of {"uid": <user_id>}>
Storage:         User table in main DB (no separate sessions table — stateless).
Cookie lifetime: 7 days.

Intentionally simple — no rotating refresh tokens, no MFA. Suitable for a demo /
internal-deploy scenario. For production hardening: add bcrypt or Argon2 via
passlib, rotating session ids stored server-side, CSRF tokens on forms.
"""
from __future__ import annotations
import hashlib
import os
import re
from datetime import datetime
from typing import Optional

from fastapi import Request
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import User


# ----- secret + signer -------------------------------------------------------

SECRET = os.environ.get(
    "CLOUDFINOPS_SESSION_SECRET",
    os.environ.get("CLOUDRAY_SESSION_SECRET",  # backwards-compat for existing deployments
    "cloudfinops-demo-key-rotate-for-prod-please-92f81"),
)
SESSION_COOKIE = "dk_session"
SESSION_TTL_DAYS = 7
RESET_TTL_MINUTES = 30
SECURE_COOKIES = os.environ.get("SECURE_COOKIES", "").lower() in ("1", "true", "yes")

_signer = URLSafeTimedSerializer(SECRET, salt="dk-session-v1")


# ----- helpers: slug, token hashing, session cookie --------------------------

def make_slug(name: str) -> str:
    """URL-safe tenant slug from a free-text org name."""
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s or "org"


def hash_token(raw: str) -> str:
    """sha256 of a raw reset token — only the hash is stored."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def set_session(resp, user_id: int) -> None:
    """Attach the signed session cookie for user_id to a Response."""
    resp.set_cookie(
        key=SESSION_COOKIE, value=issue_session(user_id),
        max_age=SESSION_TTL_DAYS * 86400, httponly=True, samesite="lax",
        secure=SECURE_COOKIES,
    )


# ----- password hashing (pbkdf2-sha256, stdlib) ------------------------------

_PBKDF2_ITERS = 120_000

def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, _PBKDF2_ITERS)
    return f"pbkdf2-sha256${_PBKDF2_ITERS}${salt.hex()}${h.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        scheme, iters_s, salt_hex, hash_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "pbkdf2-sha256":
        return False
    iters = int(iters_s)
    salt = bytes.fromhex(salt_hex)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, iters)
    return _constant_time_eq(h.hex(), hash_hex)


def _constant_time_eq(a: str, b: str) -> bool:
    if len(a) != len(b):
        return False
    r = 0
    for x, y in zip(a, b):
        r |= ord(x) ^ ord(y)
    return r == 0


# ----- session tokens --------------------------------------------------------

def issue_session(user_id: int) -> str:
    return _signer.dumps({"uid": user_id, "ts": int(datetime.utcnow().timestamp())})


def read_session(token: str) -> Optional[dict]:
    try:
        return _signer.loads(token, max_age=SESSION_TTL_DAYS * 86400)
    except (BadSignature, SignatureExpired):
        return None
    except Exception:
        return None


# ----- request helpers -------------------------------------------------------

def resolve_user(request: Request) -> Optional[User]:
    """Look up the user for the current request from the session cookie.
    Uses its own DB session — does not depend on FastAPI Depends."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    payload = read_session(token)
    if not payload:
        return None
    uid = payload.get("uid")
    if not uid:
        return None
    db: Session = SessionLocal()
    try:
        return db.get(User, uid)
    finally:
        db.close()
