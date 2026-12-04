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


# Timed jobs that Celery beat runs when a broker (Redis) is configured. Without one (this laptop, Cloud Run)
# nothing else would run them, so they run from here: (name, every N minutes, worker task).
_last_run: dict[str, datetime] = {}


def run_periodic(now: datetime | None = None) -> list[str]:
    """Campaign batches (5 min), notification retries (1 min), automatic follow-up rules (60 min),
    employees' lead Google Sheets (5 min)."""
    if get_settings().broker_url:
        return []  # Celery beat handles them
    from .. import worker
    now = now or datetime.now(timezone.utc)
    done = []
    for name, minutes, task in (("campaign_queues", 5, worker.process_all_campaign_queues),
                                ("notification_retries", 1, worker.retry_due_notifications),
                                ("follow_up_rules", 60, worker.run_follow_up_rules),
                                ("lead_sheets", 2, worker.sync_lead_sheets)):
        last = _last_run.get(name)
        if last is None or now - last >= timedelta(minutes=minutes) - timedelta(seconds=5):
            _last_run[name] = now
            try:
                task()  # calling a Celery task directly runs it here, synchronously
                done.append(name)
            except Exception:
                log.exception("%s failed", name)
    return done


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
            run_periodic()

    threading.Thread(target=loop, name="email-monitor", daemon=True).start()
    return stop
