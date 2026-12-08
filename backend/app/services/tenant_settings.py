import re

from sqlalchemy.orm import Session

from ..models import Tenant

DEFAULTS = {
    "daily_email_limit": 2000,          # platform limit per tenant per day
    "provider_daily_quota": None,       # set to the connected provider's quota if lower
    "whatsapp_daily_limit": 1000,
    "notification_grouping": "per_course",  # per_course | combined
    "assignment_notifications_enabled": True,
    "notification_max_attempts": 3,
    "employees_can_export": True,
    "timezone": "Asia/Kolkata",
    # Meta-approved WhatsApp templates: [{"name", "language", "params", "description"}]
    "whatsapp_templates": [],
    # Rows per Mergo export file: keep at or below the Gmail account's daily sending limit
    # (about 2,000/day for Google Workspace, 500/day for personal Gmail).
    "mergo_batch_size": 2000,
    # Each salesperson gets their own Google Sheet of assigned leads (synced both ways every few minutes).
    # Turned on by an admin in Settings -> Integrations once Google is connected.
    "lead_sheets_enabled": False,
    # Leads go to salespeople only once the student engaged with the email (opened, clicked or replied).
    # Bulk assignment then only picks engaged leads; moving one specific lead by hand is still possible.
    "assign_engaged_only": True,
}

ENGAGED_STATUSES = ("opened", "link_clicked", "responded")

_TEMPLATE_NAME = re.compile(r"^[a-z0-9_]{1,512}$")


def _validate_templates(items) -> list[dict]:
    if not isinstance(items, list):
        raise ValueError("whatsapp_templates must be a list")
    out, seen = [], set()
    for t in items:
        name = str(t.get("name", "")).strip()
        lang = str(t.get("language", "en")).strip() or "en"
        if not _TEMPLATE_NAME.match(name):
            raise ValueError(f"Invalid template name '{name}': use lowercase letters, digits and underscores, "
                             "exactly as approved in WhatsApp Manager")
        if (name, lang) in seen:
            raise ValueError(f"Template '{name}' ({lang}) is listed twice")
        seen.add((name, lang))
        params = int(t.get("params", 0))
        if not 0 <= params <= 20:
            raise ValueError("params must be between 0 and 20")
        out.append({"name": name, "language": lang, "params": params,
                    "description": str(t.get("description", "")).strip()[:300]})
    return out


def get_tenant_settings(db: Session, tenant_id: int) -> dict:
    t = db.get(Tenant, tenant_id)
    return {**DEFAULTS, **((t.settings or {}) if t else {})}


def update_tenant_settings(db: Session, tenant_id: int, updates: dict) -> dict:
    t = db.get(Tenant, tenant_id)
    allowed = {k: v for k, v in updates.items() if k in DEFAULTS}
    if "notification_grouping" in allowed and allowed["notification_grouping"] not in ("per_course", "combined"):
        raise ValueError("notification_grouping must be per_course or combined")
    if "daily_email_limit" in allowed and int(allowed["daily_email_limit"]) < 0:
        raise ValueError("daily_email_limit must be >= 0")
    if "mergo_batch_size" in allowed and not 1 <= int(allowed["mergo_batch_size"]) <= 100000:
        raise ValueError("mergo_batch_size must be between 1 and 100000")
    if "whatsapp_templates" in allowed:
        allowed["whatsapp_templates"] = _validate_templates(allowed["whatsapp_templates"])
    t.settings = {**(t.settings or {}), **allowed}
    return get_tenant_settings(db, tenant_id)


def effective_daily_email_limit(settings: dict) -> int:
    limits = [int(settings["daily_email_limit"])]
    if settings.get("provider_daily_quota"):
        limits.append(int(settings["provider_daily_quota"]))
    return min(limits)
