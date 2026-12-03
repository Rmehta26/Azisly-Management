"""Background email monitoring while the server runs (checked once a minute):

* Pub/Sub pull: if Gmail reported mailbox changes, read the mailbox history right away (replies / bounces).
* Reconcile: read the mailbox history every GMAIL_SYNC_MINUTES anyway, catching anything a notification missed.
* Renew the Gmail watch daily (Gmail expires it after 7 days).
* Daily email activity report at DAILY_REPORT_HOUR (India time) to admins and managers.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..config import get_settings
from ..models import GmailConnection, Tenant
from . import email_activity, gmail
from .email_tracking import sync_mailbox

log = logging.getLogger("azisly.email_jobs")


def tick(db, now: datetime | None = None) -> dict:
    s = get_settings()
    now = now or datetime.now(timezone.utc)
    out = {"synced": 0, "reports": 0}
    for conn in db.scalars(select(GmailConnection).where(GmailConnection.status != "disconnected")).all():
        try:
            if gmail.watch_due(conn):
                gmail.watch(db, conn)
            changed = gmail.pull_notifications(db, conn) if s.gmail_pubsub_subscription else 0
            last = conn.last_sync_at
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if changed or last is None or now - last >= timedelta(minutes=max(1, s.gmail_sync_minutes)):
                sync_mailbox(db, conn)
                out["synced"] += 1
        except gmail.GmailError as e:
            db.rollback()
            c = db.get(GmailConnection, conn.id)
            c.last_error = str(e)[:1000]
            db.commit()
    for t in db.scalars(select(Tenant).where(Tenant.is_active.is_(True))).all():
        if email_activity.daily_report_due(db, t, now, s.daily_report_hour):
            email_activity.send_daily_report(db, t.id)
            email_activity.mark_report_sent(db, t, now)
            out["reports"] += 1
    return out


def start() -> threading.Event:
    from ..db import SessionLocal
    stop = threading.Event()

    def loop():
        while not stop.wait(60):
            try:
                with SessionLocal() as db:
                    tick(db)
            except Exception:  # never let the monitor die
                log.exception("email monitoring tick failed")

    threading.Thread(target=loop, name="email-monitor", daemon=True).start()
    return stop
