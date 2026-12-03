"""Idempotent initial configuration for the first tenant (Azisly.ai). Run: python -m app.seed"""
import logging
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import Base, SessionLocal, engine
from .models import Course, Employee, FollowUpRule, Integration, Role, Tenant, User

log = logging.getLogger("azisly.seed")
from .security import hash_password

# Course details (description, duration, price, eligibility, link) are intentionally left empty:
# they must be entered by Admin - nothing is invented.
INITIAL_COURSES = [("BDM", "BDM"), ("AICA", "AI Corporate Analyst"), ("CATF", "CATF")]

# Initial sales team - configuration data, subject to Admin verification (email_verified=False).
INITIAL_EMPLOYEES = [
    ("Rashmi", "rashmi@azisly.ai"),
    ("Yatin", "yatin@azisly.ai"),
    ("Eshna", "eshna@azisly.ai"),
    ("Shrijan", "shrijan@azisly.ai"),
]


def init_db() -> None:
    """Create/upgrade the schema through Alembic migrations (never create_all, so changes are versioned)."""
    from .migrate import run_migrations
    run_migrations()


def seed(db: Session) -> Tenant | None:
    s = get_settings()
    tenant = db.scalar(select(Tenant).where(Tenant.slug == s.seed_tenant_slug))
    if not tenant:
        if db.scalar(select(Tenant.id).limit(1)):
            # A company already exists under another code: never create a second (empty) company just because
            # SEED_TENANT_SLUG was edited. Rename the existing company's slug deliberately instead.
            log.warning("SEED_TENANT_SLUG=%r matches no company; existing companies left untouched, nothing seeded. "
                        "Set it to the existing company's code.", s.seed_tenant_slug)
            return None
        tenant = Tenant(name=s.seed_tenant_name, slug=s.seed_tenant_slug, settings={})
        db.add(tenant)
        db.flush()
    admin = db.scalar(select(User).where(User.tenant_id == tenant.id, User.email == s.seed_admin_email))
    if not admin:
        db.add(User(tenant_id=tenant.id, email=s.seed_admin_email, full_name="Azisly.ai Admin", role=Role.admin.value,
                    password_hash=hash_password(s.seed_admin_password or secrets.token_urlsafe(16))))
    # Initial courses / sales team are created only for a brand-new company. Once any exist, Admin owns them:
    # renamed emails or deleted courses must never be re-created on restart.
    if not db.scalar(select(Course.id).where(Course.tenant_id == tenant.id).limit(1)):
        for code, name in INITIAL_COURSES:
            db.add(Course(tenant_id=tenant.id, code=code, name=name, status="active"))
    if not db.scalar(select(Employee.id).where(Employee.tenant_id == tenant.id).limit(1)):
        for name, email in INITIAL_EMPLOYEES:
            emp = Employee(tenant_id=tenant.id, full_name=name, company_email=email, department="Sales",
                           designation="Sales Executive", role=Role.employee.value, status="active",
                           email_verified=False)
            db.add(emp)
            db.flush()
            if not db.scalar(select(User).where(User.tenant_id == tenant.id, User.email == email)):
                db.add(User(tenant_id=tenant.id, email=email, full_name=name, role=Role.employee.value,
                            employee_id=emp.id,
                            password_hash=hash_password(s.seed_employee_password or secrets.token_urlsafe(16))))
    for kind in ("email", "mergo", "whatsapp", "llm"):
        if not db.scalar(select(Integration).where(Integration.tenant_id == tenant.id, Integration.kind == kind)):
            db.add(Integration(tenant_id=tenant.id, kind=kind, mode="simulation", is_enabled=kind != "llm", config={}))
    if not db.scalar(select(FollowUpRule).where(FollowUpRule.tenant_id == tenant.id)):
        db.add_all([
            FollowUpRule(tenant_id=tenant.id, name="Opened but not responded", trigger="opened_no_response",
                         wait_days=3, max_follow_ups=2, action="create_task"),
            FollowUpRule(tenant_id=tenant.id, name="Clicked link but not converted", trigger="clicked_no_conversion",
                         wait_days=2, max_follow_ups=2, action="create_task"),
        ])
    db.commit()
    return tenant


if __name__ == "__main__":
    init_db()
    with SessionLocal() as db:
        t = seed(db)
        print(f"Seeded tenant '{t.name}' (id={t.id})" if t else "No tenant matches SEED_TENANT_SLUG; nothing seeded")
