"""Mergo (mergo.app) engagement synchronization.

Mergo is a Gmail / Google Sheets mail-merge add-on with no public API or webhooks. It sends from a Google Sheet and
writes each recipient's latest state into the sheet's reserved "Merge status" column (and the send time into
"Merge date"). Status values per Mergo's help centre (article 59): OPENED (includes CLICKED, RESPONDED and
UNSUBSCRIBED), CLICKED, RESPONDED, UNSUBSCRIBED, BOUNCED, ALREADY_UNSUBSCRIBED, ALREADY_BOUNCED, INVALID_RECIPIENT,
NO RECIPIENT, ERROR, RETRY_NEEDED, NOT_SENT, SCHEDULED.

Supported imports (File > Download as .xlsx/.csv from Google Sheets):
1. A Mergo campaign sheet (detected by its "Merge status" column). The status is a cumulative snapshot, so it is
   expanded into events (e.g. CLICKED -> sent + opened + clicked) and re-importing after Mergo's hourly refresh
   only adds what is new.
2. Generic reports: an event column (Email, Event, Timestamp, Campaign) or per-event columns (Opened, Clicked...).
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
EVENT_TO_STATUS = {"sent": "email_sent", "delivered": "email_sent", "opened": "opened", "clicked": "link_clicked",
                   "responded": "responded"}
EMAIL_COLS = {"email", "email address", "recipient", "recipient email", "to", "email id", "contact email"}
EVENT_COLS = {"event", "event type", "status", "activity", "action"}
TIME_COLS = {"timestamp", "time", "date", "event time", "event date", "occurred at", "datetime"}
CAMPAIGN_COLS = {"campaign", "campaign name", "campaign id", "subject"}
TRUTHY = {"yes", "y", "true", "1", "x"}

# Mergo "Merge status" value -> events it implies (statuses are cumulative: OPENED includes later stages)
MERGE_STATUS_EVENTS = {
    "OPENED": ["sent", "opened"],
    "CLICKED": ["sent", "opened", "clicked"],
    "RESPONDED": ["sent", "opened", "responded"],
    "UNSUBSCRIBED": ["sent", "opened", "unsubscribed"],
    "ALREADY_UNSUBSCRIBED": ["unsubscribed"],
    "BOUNCED": ["bounced"],
    "ALREADY_BOUNCED": ["bounced"],
    "INVALID_RECIPIENT": ["bounced"],
    "SENT": ["sent"], "EMAIL_SENT": ["sent"], "DELIVERED": ["sent"],
}
MERGE_STATUS_NOT_SENT = {"SCHEDULED", "NOT_SENT", "NO_RECIPIENT", "ERROR", "RETRY_NEEDED", ""}


def _status_key(v) -> str:
    return "_".join((clean_str(v) or "").upper().replace("-", " ").split())


def parse_mergo_sheet(df: pd.DataFrame, cols: dict, email_col: str) -> tuple[list[dict], dict]:
    status_col = cols["merge status"]
    date_col = cols.get("merge date")
    course_col = cols.get("course")
    events, counts = [], {}
    for rec in df.to_dict(orient="records"):
        email, _ = normalize_email(rec.get(email_col))
        key = _status_key(rec.get(status_col))
        counts[key or "BLANK"] = counts.get(key or "BLANK", 0) + 1
        if not email or key in MERGE_STATUS_NOT_SENT:
            continue
        evs = MERGE_STATUS_EVENTS.get(key)
        if evs is None:
            evs = ["sent"] if "SENT" in key else []  # unknown future status containing SENT
        ts = _parse_ts(rec.get(date_col)) if date_col else None
        camp = clean_str(rec.get(course_col)) if course_col else None
        for ev in evs:
            events.append({"email": email, "event": ev, "timestamp": ts, "campaign": camp})
    return events, counts


def parse_report(path: Path) -> list[dict]:
    return parse_report_detailed(path)[0]


def parse_report_detailed(path: Path) -> tuple[list[dict], dict]:
    df = read_file(path).dropna(how="all")
    cols = {_norm_header(c): c for c in df.columns}
    email_col = next((cols[c] for c in cols if c in EMAIL_COLS), None)
    if not email_col:
        email_col = next((cols[c] for c in cols if "email" in c), None)
    if not email_col:
        raise ValueError("The file must contain an email column")
    if "merge status" in cols:
        events, counts = parse_mergo_sheet(df, cols, email_col)
        return events, {"format": "mergo_sheet", "merge_status_counts": counts}
    return _parse_generic(df, cols, email_col), {"format": "generic"}


def _parse_generic(df: pd.DataFrame, cols: dict, email_col: str) -> list[dict]:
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
                                     source="mergo", notes=f"Unsubscribed via Mergo ({ev.get('campaign') or ''})"))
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
        # Mergo actually sent it: exported recipients of Mergo campaigns become "sent"
        db.execute(update(CampaignRecipient).where(CampaignRecipient.student_id == st.id,
                                                   CampaignRecipient.status == "exported")
                   .values(status="sent", sent_at=ts).execution_options(synchronize_session=False))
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
                               .values(status="cancelled", notes="Cancelled: candidate responded")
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
