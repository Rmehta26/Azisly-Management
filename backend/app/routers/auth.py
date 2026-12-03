import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..config import get_settings
from ..db import get_db
from ..models import Tenant, User
from ..security import audit, create_access_token, get_current_user, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str
    password: str
    tenant: str | None = None  # tenant slug; defaults to the first tenant


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10)


MAX_FAILED = 5                 # per account, then locked
LOCK_MINUTES = 15
IP_MAX_FAILED = 30             # per client IP within the window (covers guessing across many accounts)
_ip_failures: dict[str, deque] = defaultdict(deque)


def _ip_blocked(ip: str, now: float) -> bool:
    q = _ip_failures[ip]
    while q and now - q[0] > LOCK_MINUTES * 60:
        q.popleft()
    return len(q) >= IP_MAX_FAILED


def _as_utc(dt):
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    now = datetime.now(timezone.utc)
    if _ip_blocked(ip, time.monotonic()):
        raise HTTPException(429, "Too many failed login attempts. Try again in 15 minutes.")
    slug = body.tenant or get_settings().seed_tenant_slug
    tenant = db.scalar(select(Tenant).where(Tenant.slug == slug, Tenant.is_active.is_(True)))
    if tenant is None and not body.tenant:
        # Single-company install whose code differs from SEED_TENANT_SLUG: use that one company.
        active = db.scalars(select(Tenant).where(Tenant.is_active.is_(True)).limit(2)).all()
        tenant = active[0] if len(active) == 1 else None
    user = db.scalar(select(User).where(User.tenant_id == tenant.id, User.email == body.email.strip().lower())) if tenant else None
    if user and user.locked_until and _as_utc(user.locked_until) > now:
        raise HTTPException(429, "Account temporarily locked after repeated failed logins. Try again later "
                                 "or ask an Admin to reset the password.")
    if not user or not verify_password(body.password, user.password_hash) or not user.is_active:
        _ip_failures[ip].append(time.monotonic())
        if user:
            user.failed_login_count = (user.failed_login_count or 0) + 1
            if user.failed_login_count >= MAX_FAILED:
                user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                user.failed_login_count = 0
                audit(db, user, "auth.locked", "user", user.id, {"ip": ip}, request)
            db.commit()
        raise HTTPException(401, "Invalid email or password")
    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    audit(db, user, "auth.login", "user", user.id, request=request)
    db.commit()
    return {"access_token": create_access_token(user), "token_type": "bearer", "user": ser.user(user),
            "tenant": {"id": tenant.id, "name": tenant.name, "slug": tenant.slug}}


@router.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    t = db.get(Tenant, user.tenant_id)
    s = get_settings()
    mode = s.effective_email_mode
    return {"user": ser.user(user), "tenant": {"id": t.id, "name": t.name, "slug": t.slug},
            "sending": {"test_mode": not s.allow_real_sending, "email_mode": mode,
                        "whatsapp_mode": s.effective_whatsapp_mode,
                        "allowed_test_recipients": sorted(s.test_allowlist) if mode == "test_allowlist" else []}}


@router.post("/change-password")
def change_password(body: PasswordIn, request: Request, user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    audit(db, user, "auth.change_password", "user", user.id, request=request)
    db.commit()
    return {"ok": True}
