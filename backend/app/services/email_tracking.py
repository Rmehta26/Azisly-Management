"""Email Status Tracking for emails sent from this CRM.

Each email gets a unique tracking id (also inside its Message-ID: <azisly.{tracking_id}@domain>), and every
event is stored in email_events (linked through email_message_id) with its real timestamp and a dedupe key, so
history is kept for months and daily figures never count the same event twice.

Statuses are independent events, never inferred from each other:
  SENT          Gmail/SMTP accepted the message (NOT proof of delivery -> delivery stays UNKNOWN)
  OPENED        the tracking image was requested - an ESTIMATE (image proxies, privacy features, blocked images)
  CLICKED       a tracked link was followed
  REPLIED       a reply arrived in the connected Gmail mailbox (event_type "responded")
  BOUNCED       a delivery-failure notice arrived in the mailbox
  FAILED        sending itself failed
  SIMULATED     test mode: kept in the Test Outbox, nobody was contacted
"""
from __future__ import annotations

import base64
import html
import logging
import re
import threading
import uuid
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parseaddr

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (
    CommunicationLog, CourseLead, EmailEvent, EmailMessage, FollowUp, GmailConnection, Student,
)
from .campaigns import _suppressed_values, skip_reason, unsubscribe_token
from .email_provider import send_email
from .leads import auto_advance

IST = timezone(timedelta(hours=5, minutes=30))
URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
TID_RE = re.compile(r"azisly\.([0-9a-f]{32})@", re.I)
BOUNCE_SENDERS = ("mailer-daemon@", "postmaster@")
PIXEL_GIF = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")


class EmailError(ValueError):
    pass


# --------------------------------------------------------------------------- dates (India time)
def ist_day_range(d_from: date, d_to: date) -> tuple[datetime, datetime]:
    """[start, end) in UTC covering the India-time calendar days d_from..d_to."""
    start = datetime.combine(d_from, time.min, tzinfo=IST).astimezone(timezone.utc)
    end = datetime.combine(d_to + timedelta(days=1), time.min, tzinfo=IST).astimezone(timezone.utc)
    return start, end


def today_ist() -> date:
    return datetime.now(IST).date()


# --------------------------------------------------------------------------- events
def add_event(db: Session, m: EmailMessage, etype: str, source: str, when: datetime, key: str,
              payload: dict | None = None) -> bool:
    """Insert one event once (dedupe key). Returns False if it was already recorded."""
    try:
        with db.begin_nested():
            db.add(EmailEvent(tenant_id=m.tenant_id, student_id=m.student_id, campaign_id=m.campaign_id,
                              email=m.to_email, event_type=etype, source=source, occurred_at=when,
                              dedupe_key=key[:300], payload=payload or {}, email_message_id=m.id))
            db.flush()
        return True
    except IntegrityError:
        return False


def _advance(db: Session, m: EmailMessage, status: str, source: str) -> None:
    if m.lead_id:
        lead = db.get(CourseLead, m.lead_id)
        if lead:
            auto_advance(db, lead, status, source=source)


# --------------------------------------------------------------------------- sending
def _html_body(body: str, tid: str, links: list[str], unsub: str) -> str:
    base = get_settings().tracking_base_url.rstrip("/")
    out, pos = [], 0
    for m in URL_RE.finditer(body):
        out.append(html.escape(body[pos:m.start()]))
        url = m.group(0)
        href = f"{base}/api/t/c/{tid}/{links.index(url)}" if url in links else html.escape(url)  # untracked
        out.append(f'<a href="{href}">{html.escape(url)}</a>')
        pos = m.end()
    out.append(html.escape(body[pos:]))
    text = "".join(out).replace("\n", "<br>\n")
    return (f'<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5">{text}'
            f'<p style="font-size:11px;color:#888;margin-top:24px">Don\'t want these emails? '
            f'<a href="{unsub}" style="color:#888">Unsubscribe</a></p>'
            f'<img src="{base}/api/t/o/{tid}.gif" width="1" height="1" alt="" style="display:none"></div>')


def tracked_send(db: Session, *, student: Student, subject: str, body: str, user_id: int | None = None,
                 employee_id: int | None = None, lead: CourseLead | None = None, course_id: int | None = None,
                 campaign_id: int | None = None, log: bool = True) -> EmailMessage:
    """Send one email to a student with tracking, record SENT / FAILED / SIMULATED. Consent is enforced."""
    reason = skip_reason(student, "email", _suppressed_values(db, student.tenant_id, "email"))
    if reason:
        raise EmailError({"no_email": "Candidate has no email address", "invalid_email": "The email address is "
                          "marked invalid (bounced?) - verify it first", "opted_out": "Candidate unsubscribed / opted "
                          "out of email", "suppressed": "Address is on the do-not-email list"}.get(reason, reason))
    if not (subject or "").strip() or not (body or "").strip():
        raise EmailError("Subject and message are required")
    s = get_settings()
    tid = uuid.uuid4().hex
    # an unsubscribe link must never count as a click (that would mark the student engaged and assign them)
    links = [u for u in dict.fromkeys(URL_RE.findall(body)) if "/api/public/unsubscribe" not in u]
    unsub = f"{s.tracking_base_url.rstrip('/')}/api/public/unsubscribe?token={unsubscribe_token(student.tenant_id, student.id)}"
    domain = (s.email_from_address.split("@")[-1] or "azisly.local").strip()
    m = EmailMessage(tenant_id=student.tenant_id, tracking_id=tid, student_id=student.id,
                     lead_id=lead.id if lead else None, course_id=course_id or (lead.course_id if lead else None),
                     employee_id=employee_id, user_id=user_id, campaign_id=campaign_id, to_email=student.email,
                     subject=subject.strip()[:300], body=body, links=links, rfc_message_id=f"<azisly.{tid}@{domain}>")
    db.add(m)
    db.flush()
    text = body if "unsubscribe" in body.lower() else f"{body}\n\n--\nUnsubscribe: {unsub}"
    res = send_email(student.email, m.subject, text, html=_html_body(body, tid, links, unsub),
                     headers={"Message-ID": m.rfc_message_id, "X-Azisly-Tracking-Id": tid,
                              "List-Unsubscribe": f"<{unsub}>"}, tenant_id=student.tenant_id)
    now = datetime.now(timezone.utc)
    m.send_status, m.error, m.provider = res.status, res.error, res.provider
    m.gmail_message_id, m.gmail_thread_id = res.gmail_message_id, res.gmail_thread_id
    if res.status in ("sent", "simulated"):
        m.sent_at = now
    add_event(db, m, {"sent": "sent", "simulated": "simulated"}.get(res.status, "failed"), "crm", now,
              f"crm:{tid}:{res.status}", {"provider": res.provider, "error": res.error})
    if log:
        db.add(CommunicationLog(tenant_id=m.tenant_id, student_id=student.id, lead_id=m.lead_id,
                                employee_id=employee_id, user_id=user_id, channel="email", direction="outbound",
                                subject=m.subject, content=body, outcome=res.status,
                                simulated=res.status == "simulated"))
    return m


# --------------------------------------------------------------------------- opens and clicks (public endpoints)
def _by_tid(db: Session, tid: str) -> EmailMessage | None:
    return db.scalar(select(EmailMessage).where(EmailMessage.tracking_id == tid)) if re.fullmatch(r"[0-9a-f]{32}", tid or "") else None


TRACKED = ("sent", "mergo")  # mergo: sent by Mergo from Gmail, tracked by the CRM's own link + image


def _mergo_sent(m: EmailMessage, now: datetime) -> None:
    """A Mergo email shows activity: it was sent, even if Mergo's own status hasn't arrived yet."""
    if m.send_status == "mergo":
        m.send_status, m.sent_at = "sent", m.sent_at or now


def record_open(db: Session, tid: str, user_agent: str = "") -> None:
    m = _by_tid(db, tid)
    if not m or m.send_status not in TRACKED:
        return
    now = datetime.now(timezone.utc)
    _mergo_sent(m, now)
    # one estimated open per minute per email (image reloads / several proxies fetching at once)
    if add_event(db, m, "opened", "pixel", now, f"open:{tid}:{now:%Y%m%d%H%M}",
                 {"user_agent": user_agent[:300], "estimated": True,
                  "image_proxy": "GoogleImageProxy" in user_agent or "YahooMailProxy" in user_agent}):
        m.open_count += 1
        m.first_opened_at = m.first_opened_at or now
        m.last_opened_at = now
        _advance(db, m, "opened", "pixel")
    db.commit()
    assign_soon(m.tenant_id)


def record_click(db: Session, tid: str, idx: int, user_agent: str = "") -> str | None:
    """Returns the original URL to redirect to (only URLs stored for this email - never an open redirect)."""
    m = _by_tid(db, tid)
    if not m or idx < 0 or idx >= len(m.links or []):
        return None
    url = m.links[idx]
    if m.send_status not in TRACKED:
        return url
    now = datetime.now(timezone.utc)
    _mergo_sent(m, now)
    if add_event(db, m, "clicked", "click", now, f"click:{tid}:{idx}:{now:%Y%m%d%H%M}",
                 {"url": url, "user_agent": user_agent[:300]}):
        m.click_count += 1
        m.first_clicked_at = m.first_clicked_at or now
        m.last_clicked_at = now
        _advance(db, m, "link_clicked", "click")
    db.commit()
    assign_soon(m.tenant_id)
    return url


# --------------------------------------------------------------------------- engaged -> sales team, right away
_assign_lock = threading.Lock()
_assign_again: set[int] = set()


def assign_soon(tenant_id: int) -> None:
    """A student just opened, clicked or replied: hand engaged, unassigned leads to their outreach team now (in
    the background, so the student's click/open isn't slowed down). Runs one at a time; a request arriving
    meanwhile makes it run once more."""
    def run():
        from ..db import SessionLocal
        from . import engagement
        while True:
            with _assign_lock:
                if tenant_id not in _assign_again:
                    _running.discard(tenant_id)
                    return
                _assign_again.discard(tenant_id)
            try:
                with SessionLocal() as db:
                    res = engagement.assign_engaged(db, tenant_id)
                engagement.notify(res["batch_ids"])
            except Exception:  # never break tracking
                logging.getLogger("azisly.engagement").exception("assigning engaged leads failed")

    with _assign_lock:
        _assign_again.add(tenant_id)
        if tenant_id in _running:
            return
        _running.add(tenant_id)
    if get_settings().environment == "test":
        run()
    else:
        threading.Thread(target=run, name="assign-engaged", daemon=True).start()


_running: set[int] = set()


# --------------------------------------------------------------------------- replies and bounces (Gmail)
def _headers(msg: dict) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in (msg.get("payload") or {}).get("headers", [])}


def _all_text(part: dict) -> str:
    """Decoded text of every part (bounce reports quote the original headers in a text/rfc822-headers part)."""
    out = []
    data = (part.get("body") or {}).get("data")
    if data:
        try:
            out.append(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace"))
        except ValueError:
            pass
    for h in part.get("headers", []):
        out.append(f"{h.get('name')}: {h.get('value')}")
    for p in part.get("parts", []) or []:
        out.append(_all_text(p))
    return "\n".join(out)


def _not_before_send(m: EmailMessage, when: datetime) -> datetime:
    """A reply or bounce can't happen before the email was sent (Gmail times are rounded to milliseconds)."""
    sent = m.sent_at
    if sent is None:
        return when
    sent = sent.replace(tzinfo=timezone.utc) if sent.tzinfo is None else sent
    return max(when, sent)


def process_gmail_message(db: Session, conn: GmailConnection, msg: dict) -> str | None:
    """Classify one mailbox message as a reply or bounce of a tracked email. Returns 'reply'/'bounce'/None."""
    if "SENT" in (msg.get("labelIds") or []):
        return None  # our own outgoing mail
    hdr = _headers(msg)
    sender = parseaddr(hdr.get("from", ""))[1].lower()
    if sender == conn.email.lower():
        return None
    when = datetime.fromtimestamp(int(msg.get("internalDate", "0")) / 1000, tz=timezone.utc) \
        if msg.get("internalDate") else datetime.now(timezone.utc)
    ctype = hdr.get("content-type", "").lower()
    q = select(EmailMessage).where(EmailMessage.tenant_id == conn.tenant_id)

    is_bounce = sender.startswith(BOUNCE_SENDERS) or "report-type=delivery-status" in ctype \
        or "x-failed-recipients" in hdr
    if is_bounce:
        text = _all_text(msg.get("payload") or {})
        if re.search(r"^\s*Status:\s*4\.", text, re.M | re.I) and not re.search(r"^\s*Status:\s*5\.", text, re.M | re.I):
            return None  # only a delay notice ("will keep trying"), not a bounce
        m = None
        found = TID_RE.search(text) or TID_RE.search(hdr.get("references", "") + hdr.get("in-reply-to", ""))
        if found:
            m = db.scalar(q.where(EmailMessage.tracking_id == found.group(1).lower()))
        if m is None and hdr.get("x-failed-recipients"):
            failed = hdr["x-failed-recipients"].split(",")[0].strip().lower()
            m = db.scalar(q.where(EmailMessage.to_email == failed).order_by(EmailMessage.id.desc()))
        if m is None:
            return None
        diag = re.search(r"Diagnostic-Code:\s*(.+)", text, re.I)
        if add_event(db, m, "bounced", "gmail", _not_before_send(m, when), f"bounce:{m.tracking_id}",
                     {"gmail_id": msg.get("id"), "reason": (diag.group(1) if diag else msg.get("snippet", ""))[:500]}):
            m.bounced_at = when
            m.bounce_reason = (diag.group(1) if diag else msg.get("snippet", ""))[:1000]
            st = db.get(Student, m.student_id)
            if st:
                st.email_valid = False  # stop further sends until someone verifies the address
            from .mergo import _suppress
            _suppress(db, m.tenant_id, "email", m.to_email, "bounced")
        return "bounce"

    # Reply: references our Message-ID, or is in the same Gmail thread, or comes from a student we emailed
    m = None
    found = TID_RE.search(hdr.get("in-reply-to", "") + " " + hdr.get("references", ""))
    if found:
        m = db.scalar(q.where(EmailMessage.tracking_id == found.group(1).lower()))
    if m is None and msg.get("threadId"):
        m = db.scalar(q.where(EmailMessage.gmail_thread_id == msg["threadId"]).order_by(EmailMessage.id.desc()))
    if m is None and sender:
        # includes Mergo emails (sent from this Gmail by Mergo; the CRM knows each recipient)
        m = db.scalar(q.where(EmailMessage.to_email == sender, EmailMessage.send_status.in_(TRACKED))
                      .order_by(EmailMessage.id.desc()))
    if m is None:
        return None
    _mergo_sent(m, when)
    if add_event(db, m, "responded", "gmail", _not_before_send(m, when), f"reply:{msg.get('id')}",
                 {"gmail_id": msg.get("id"), "from": sender, "snippet": (msg.get("snippet") or "")[:300]}):
        m.reply_count += 1
        m.replied_at = when
        _advance(db, m, "responded", "gmail")
        db.add(CommunicationLog(tenant_id=m.tenant_id, student_id=m.student_id, lead_id=m.lead_id,
                                channel="email", direction="inbound", subject=hdr.get("subject", "")[:300],
                                content=msg.get("snippet") or "", outcome="received", created_at=when))
        if m.lead_id:  # the student answered: generic rule-based reminders are no longer right
            db.execute(update(FollowUp).where(FollowUp.lead_id == m.lead_id, FollowUp.status == "pending",
                                              FollowUp.source == "rule")
                       .values(status="cancelled", notes="Cancelled: candidate replied")
                       .execution_options(synchronize_session=False))
    return "reply"


def sync_mailbox(db: Session, conn: GmailConnection) -> dict:
    """Read new mailbox messages since the stored history id and match replies / bounces (idempotent)."""
    from . import gmail
    stats = {"messages": 0, "replies": 0, "bounces": 0}
    try:
        if not conn.history_id:
            conn.history_id = str(gmail.profile(db, conn).get("historyId"))
            db.commit()
            return stats
        try:
            ids, latest = gmail.history(db, conn, conn.history_id)
        except gmail.GmailError as e:
            if "404" not in str(e):
                raise
            ids, latest = gmail.recent_message_ids(db, conn), gmail.profile(db, conn).get("historyId")
        for mid in ids:
            try:
                msg = gmail.get_message(db, conn, mid)
            except gmail.GmailError as e:
                if "404" in str(e):  # deleted (or a draft that was sent) between listing and reading: skip it
                    continue
                raise
            kind = process_gmail_message(db, conn, msg)
            stats["messages"] += 1
            if kind == "reply":
                stats["replies"] += 1
            elif kind == "bounce":
                stats["bounces"] += 1
        if latest:
            conn.history_id = str(latest)
        conn.last_sync_at, conn.last_error = datetime.now(timezone.utc), None
        if conn.status == "error":
            conn.status = "connected"
        db.commit()
        if stats["replies"]:
            assign_soon(conn.tenant_id)  # students who replied go to the sales team now
    except gmail.GmailError as e:
        db.rollback()
        conn = db.get(GmailConnection, conn.id)
        conn.last_error, conn.last_sync_at = str(e)[:1000], datetime.now(timezone.utc)
        db.commit()
        stats["error"] = str(e)
    return stats
