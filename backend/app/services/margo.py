"""Margo engagement synchronization.

Margo's official API has not been verified for this project, so two supported paths exist:
1. Import of Margo Excel/CSV engagement reports (long format with an event column, or wide format with
   per-event columns such as Opened / Clicked / Bounced).
2. A generic webhook endpoint accepting JSON events {email, event, timestamp, campaign}, protected by
   a shared secret. Map Margo's real webhook fields here once their API documentation is available.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import (
    CampaignRecipient, ConsentRecord, Course, CourseLead, EmailEvent, FollowUp, Student, SuppressionEntry,
)
from .importer import _norm_header, read_file
from .leads import auto_advance
from .normalize import clean_str, is_empty, normalize_email

EVENT_ALIASES = {
    "sent": "sent", "send": "sent", "delivered": "delivered", "delivery": "delivered",
    "open": "opened", "opened": "opened", "opens": "opened", "click": "clicked", "clicked": "clicked",
    "link clicked": "clicked", "clicks": "clicked", "responded": "responded", "replied": "responded",
    "reply": "responded", "response": "responded", "bounce": "bounced", "bounced": "bounced",
    "hard bounce": "bounced", "soft bounce": "bounced", "unsubscribe": "unsubscribed",
    "unsubscribed": "unsubscribed", "opt out": "unsubscribed",
}
EVENT_TO_STATUS = {"opened": "opened", "clicked": "link_clicked", "responded": "responded"}
EMAIL_COLS = {"email", "email address", "recipient", "recipient email", "to", "email id", "contact email"}
EVENT_COLS = {"event", "event type", "status", "activity", "action"}
TIME_COLS = {"timestamp", "time", "date", "event time", "event date", "occurred at", "datetime"}
CAMPAIGN_COLS = {"campaign", "campaign name", "campaign id", "subject"}
TRUTHY = {"yes", "y", "true", "1", "x"}


def parse_report(path: Path) -> list[dict]:
    df = read_file(path).dropna(how="all")
    cols = {_norm_header(c): c for c in df.columns}
    email_col = next((cols[c] for c in cols if c in EMAIL_COLS), None)
    if not email_col:
        raise ValueError("Margo report must contain an email column")
    event_col = next((cols[c] for c in cols if c in EVENT_COLS), None)
    time_col = next((cols[c] for c in cols if c in TIME_COLS), None)
    camp_col = next((cols[c] for c in cols if c in CAMPAIGN_COLS), None)
    wide_cols = {cols[c]: EVENT_ALIASES[c] for c in cols if c in EVENT_ALIASES and cols[c] != event_col}
    events: list[dict] = []
    for rec in df.to_dict(orient="records"):
        email, ok = normalize_email(rec.get(email_col))
        if not email:
            continue
        ts = _parse_ts(rec.get(time_col)) if time_col else None
        camp = clean_str(rec.get(camp_col)) if camp_col else None
        if event_col:
            ev = EVENT_ALIASES.get((clean_str(rec.get(event_col)) or "").lower())
            if ev:
                events.append({"email": email, "event": ev, "timestamp": ts, "campaign": camp})
        else:
            for col, ev in wide_cols.items():
                v = rec.get(col)
                if is_empty(v):
                    continue
                if str(v).strip().lower() in TRUTHY or _is_positive_number(v):
                    events.append({"email": email, "event": ev, "timestamp": ts, "campaign": camp})
    return events


def _is_positive_number(v) -> bool:
    try:
        return float(v) > 0
    except (TypeError, ValueError):
        return False


def _parse_ts(v) -> datetime | None:
    if is_empty(v):
        return None
    try:
        ts = pd.to_datetime(v, dayfirst=True)
        if pd.isna(ts):
            return None
        ts = ts.to_pydatetime()
        return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts
    except (ValueError, TypeError):
        return None


def _course_for_campaign(db: Session, tenant_id: int, campaign: str | None) -> int | None:
    if not campaign:
        return None
    for c in db.scalars(select(Course).where(Course.tenant_id == tenant_id)).all():
        if c.name.lower() in campaign.lower() or c.code.lower() in campaign.lower().split():
            return c.id
    return None


def apply_events(db: Session, tenant_id: int, events: list[dict], source: str) -> dict:
    stats = {"received": len(events), "applied": 0, "duplicates": 0, "unknown_email": 0,
             "status_updates": 0, "unsubscribed": 0, "bounced": 0, "follow_ups_cancelled": 0}
    for ev in events:
        email, etype = ev["email"], ev["event"]
        ts = ev.get("timestamp") or datetime.now(timezone.utc)
        key = f"{email}|{etype}|{ev.get('timestamp').isoformat() if ev.get('timestamp') else ''}|{ev.get('campaign') or ''}"
        st = db.scalar(select(Student).where(Student.tenant_id == tenant_id, Student.email == email))
        try:
            with db.begin_nested():
                db.add(EmailEvent(tenant_id=tenant_id, student_id=st.id if st else None, email=email,
                                  event_type=etype, source=source, external_campaign=ev.get("campaign"),
                                  occurred_at=ts, dedupe_key=key[:300], payload={k: str(v) for k, v in ev.items()}))
                db.flush()
        except IntegrityError:
            stats["duplicates"] += 1
            continue
        stats["applied"] += 1
        if not st:
            stats["unknown_email"] += 1
            continue
        if etype == "unsubscribed":
            stats["unsubscribed"] += 1
            if st.email_opt_in:
                st.email_opt_in = False
                db.add(ConsentRecord(tenant_id=tenant_id, student_id=st.id, channel="email", status="opt_out",
                                     source="margo", notes=f"Unsubscribed via Margo ({ev.get('campaign') or ''})"))
            _suppress(db, tenant_id, "email", email, "unsubscribed")
            db.execute(update(CampaignRecipient).where(CampaignRecipient.student_id == st.id,
                                                       CampaignRecipient.status == "queued")
                       .values(status="skipped", skip_reason="unsubscribed")
                       .execution_options(synchronize_session=False))
            continue
        if etype == "bounced":
            stats["bounced"] += 1
            st.email_valid = False
            _suppress(db, tenant_id, "email", email, "bounced")
            continue
        new_status = EVENT_TO_STATUS.get(etype)
        if not new_status:
            continue
        course_id = _course_for_campaign(db, tenant_id, ev.get("campaign"))
        q = select(CourseLead).where(CourseLead.tenant_id == tenant_id, CourseLead.student_id == st.id)
        if course_id:
            q = q.where(CourseLead.course_id == course_id)
        for lead in db.scalars(q).all():
            if auto_advance(db, lead, new_status, source=source):
                stats["status_updates"] += 1
            if etype == "responded":
                # Responded -> stop generic (rule-based) follow-ups
                n = db.execute(update(FollowUp).where(FollowUp.lead_id == lead.id, FollowUp.status == "pending",
                                                      FollowUp.source == "rule")
                               .values(status="cancelled", notes="Cancelled: student responded")
                               .execution_options(synchronize_session=False)).rowcount
                stats["follow_ups_cancelled"] += n
    db.commit()
    return stats


def _suppress(db: Session, tenant_id: int, channel: str, value: str, reason: str) -> None:
    exists = db.scalar(select(SuppressionEntry.id).where(SuppressionEntry.tenant_id == tenant_id,
                                                         SuppressionEntry.channel == channel,
                                                         SuppressionEntry.value == value))
    if not exists:
        db.add(SuppressionEntry(tenant_id=tenant_id, channel=channel, value=value, reason=reason))
        db.flush()
