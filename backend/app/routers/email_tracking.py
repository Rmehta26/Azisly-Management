"""Email Status Tracking endpoints: tracking pixel / links (public), Gmail connection (OAuth 2.0), Pub/Sub push,
student-wise email history, dashboard figures and the Daily Follow-up Queue."""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..config import get_settings
from ..db import get_db
from ..deps import get_lead_or_404, get_student_or_404
from ..models import CourseLead, EmailEvent, EmailMessage, Employee, User
from ..security import audit, get_current_user, require_admin, require_manager
from ..services import email_activity as activity
from ..services import gmail
from ..services import email_tracking as tracking
from ..services.leads import change_status

router = APIRouter(prefix="/api", tags=["email tracking"])
NO_STORE = {"Cache-Control": "no-store, no-cache, must-revalidate, private", "Pragma": "no-cache"}


# --------------------------------------------------------------------------- public: pixel + tracked links
@router.get("/t/o/{tid}.gif", include_in_schema=False)
def open_pixel(tid: str, request: Request, db: Session = Depends(get_db)):
    try:
        tracking.record_open(db, tid, request.headers.get("user-agent", ""))
    except Exception:  # noqa: BLE001 - an image request must never fail visibly
        db.rollback()
    return Response(tracking.PIXEL_GIF, media_type="image/gif", headers=NO_STORE)


@router.get("/t/c/{tid}/{idx}", include_in_schema=False)
def tracked_link(tid: str, idx: int, request: Request, db: Session = Depends(get_db)):
    url = tracking.record_click(db, tid, idx, request.headers.get("user-agent", ""))
    if not url:
        raise HTTPException(404, "Link not found")
    return RedirectResponse(url, status_code=302, headers=NO_STORE)


# --------------------------------------------------------------------------- Gmail connection
def _conn_out(db: Session, tenant_id: int) -> dict:
    s = get_settings()
    c = gmail.connection(db, tenant_id)
    return {
        "configured": s.gmail_configured, "email_mode": s.email_mode, "effective_email_mode": s.effective_email_mode,
        "sending_through_gmail": s.email_mode == "gmail", "pubsub_topic": bool(s.gmail_pubsub_topic),
        "pubsub_pull": bool(s.gmail_pubsub_subscription), "sync_minutes": s.gmail_sync_minutes,
        "tracking_base_url": s.tracking_base_url,
        "tracking_public": not any(h in s.tracking_base_url for h in ("localhost", "127.0.0.1")),
        "connected": bool(c), "email": c.email if c else None, "status": c.status if c else None,
        "last_sync_at": ser.iso(c.last_sync_at) if c else None, "last_error": c.last_error if c else None,
        "watch_expires_at": ser.iso(c.watch_expires_at) if c else None,
        "connected_at": ser.iso(c.connected_at) if c else None,
        # permissions added by newer features that this connection hasn't granted yet -> "Reconnect Gmail"
        "missing_permissions": [label for label, sc in (
            ("Google Sheets (salespeople's sheets, Mergo sheet)", gmail.DRIVE_SCOPE),
            ("Gmail drafts (one-click Mergo)", "https://www.googleapis.com/auth/gmail.compose"))
            if c and not gmail.has_scope(c, sc)],
    }


@router.get("/gmail/status")
def gmail_status(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return _conn_out(db, user.tenant_id)


@router.get("/gmail/connect")
def gmail_connect(user: User = Depends(require_admin)):
    try:
        return {"url": gmail.auth_url(user.tenant_id, user.id)}
    except gmail.GmailError as e:
        raise HTTPException(400, str(e))


def _page(title: str, text: str, ok: bool) -> HTMLResponse:
    color = "#047857" if ok else "#b91c1c"
    return HTMLResponse(f"""<!doctype html><meta charset="utf-8"><title>{title}</title>
<body style="font-family:Arial;padding:40px;max-width:640px"><h2 style="color:{color}">{title}</h2><p>{text}</p>
<p><a href="/settings?tab=integrations">Back to Settings</a></p></body>""", status_code=200 if ok else 400)


@router.get("/gmail/oauth/callback", include_in_schema=False)
def gmail_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None,
                   db: Session = Depends(get_db)):
    if error or not code or not state:
        return _page("Gmail not connected", f"Google sign-in was cancelled or failed ({error or 'no code'}).", False)
    try:
        st = gmail.read_state(state)
        conn = gmail.exchange_code(db, st["t"], st["u"], code)
        try:
            gmail.watch(db, conn)
        except gmail.GmailError as e:  # connected, but push notifications need the Pub/Sub topic set up
            conn.last_error = f"Connected, but Gmail watch failed: {e}"
            db.commit()
        user = db.get(User, st["u"])
        audit(db, user, "gmail.connect", "gmail", conn.id, {"email": conn.email}, request)
        db.commit()
    except gmail.GmailError as e:
        return _page("Gmail not connected", str(e), False)
    return _page("Gmail connected", f"{conn.email} is connected. Replies and bounces will now be tracked.", True)


@router.post("/gmail/disconnect")
def gmail_disconnect(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    c = gmail.connection(db, user.tenant_id)
    if not c:
        raise HTTPException(400, "Gmail is not connected")
    gmail.disconnect(db, c)
    audit(db, user, "gmail.disconnect", "gmail", c.id, {"email": c.email}, request)
    db.commit()
    return _conn_out(db, user.tenant_id)


@router.post("/gmail/sync")
def gmail_sync(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    c = gmail.connection(db, user.tenant_id)
    if not c:
        raise HTTPException(400, "Gmail is not connected")
    try:
        if gmail.watch_due(c):
            gmail.watch(db, c)
    except gmail.GmailError as e:
        c.last_error = str(e)
        db.commit()
    res = tracking.sync_mailbox(db, c)
    return {**_conn_out(db, user.tenant_id), "sync": res}


@router.post("/gmail/push", include_in_schema=False)
async def gmail_push(request: Request, token: str = "", db: Session = Depends(get_db)):
    """Google Pub/Sub push endpoint (needs a public HTTPS address). Always 204 so Pub/Sub doesn't retry forever."""
    s = get_settings()
    if not s.gmail_push_token or token != s.gmail_push_token:
        raise HTTPException(403, "Invalid push token")
    data = gmail.decode_push(await request.json())
    email = (data.get("emailAddress") or "").lower()
    from ..models import GmailConnection
    for c in db.scalars(select(GmailConnection).where(GmailConnection.email == email,
                                                      GmailConnection.status != "disconnected")).all():
        tracking.sync_mailbox(db, c)
    return Response(status_code=204)


# --------------------------------------------------------------------------- sending + student history
class SendIn(BaseModel):
    subject: str
    body: str
    lead_id: int | None = None


@router.post("/students/{student_id}/emails")
def send_to_student(student_id: int, body: SendIn, user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """Send a tracked email to a student from their profile (employees: only students whose lead they own)."""
    st = get_student_or_404(db, user, student_id)
    lead = get_lead_or_404(db, user, body.lead_id) if body.lead_id else None
    if lead and lead.student_id != st.id:
        raise HTTPException(400, "That lead belongs to another candidate")
    if lead is None and user.role == "employee":
        lead = db.scalar(select(CourseLead).where(CourseLead.student_id == st.id,
                                                  CourseLead.assigned_employee_id == user.employee_id))
    try:
        m = tracking.tracked_send(db, student=st, subject=body.subject, body=body.body, user_id=user.id,
                                  employee_id=user.employee_id, lead=lead)
    except tracking.EmailError as e:
        raise HTTPException(400, str(e))
    if lead and m.send_status in ("sent", "simulated"):
        lead.last_contacted_at = datetime.now(timezone.utc)
        if lead.status in ("new", "not_contacted"):
            change_status(db, lead, "contacted", user.id, note="email sent")
    db.commit()
    return _message(db, m, with_events=True)


def _message(db: Session, m: EmailMessage, with_events: bool = False, names: dict | None = None) -> dict:
    names = names if names is not None else dict(db.execute(select(Employee.id, Employee.full_name)
                                                            .where(Employee.tenant_id == m.tenant_id)).all())
    d = {"id": m.id, "tracking_id": m.tracking_id, "subject": m.subject, "to": m.to_email, "body": m.body,
         "lead_id": m.lead_id, "course_id": m.course_id, "sent_by": names.get(m.employee_id),
         "provider": m.provider, "send_status": m.send_status, "error": m.error,
         "delivery": "unknown" if m.send_status == "sent" and not m.bounced_at else
         ("bounced" if m.bounced_at else None),
         "sent_at": ser.iso(m.sent_at), "created_at": ser.iso(m.created_at),
         "gmail_message_id": m.gmail_message_id, "gmail_thread_id": m.gmail_thread_id,
         "open_count": m.open_count, "first_opened_at": ser.iso(m.first_opened_at),
         "last_opened_at": ser.iso(m.last_opened_at), "click_count": m.click_count,
         "last_clicked_at": ser.iso(m.last_clicked_at), "reply_count": m.reply_count,
         "replied_at": ser.iso(m.replied_at), "bounced_at": ser.iso(m.bounced_at), "bounce_reason": m.bounce_reason,
         "category": activity.category(m), "category_label": activity.CATEGORIES[activity.category(m)][0],
         "action": activity.CATEGORIES[activity.category(m)][1]}
    if with_events:
        d["events"] = [{"type": e.event_type, "source": e.source, "at": ser.iso(e.occurred_at),
                        "detail": e.payload.get("url") or e.payload.get("snippet") or e.payload.get("reason")
                        or e.payload.get("error")}
                       for e in db.scalars(select(EmailEvent).where(EmailEvent.email_message_id == m.id)
                                           .order_by(EmailEvent.occurred_at, EmailEvent.id))]
    return d


@router.get("/students/{student_id}/emails")
def student_emails(student_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    st = get_student_or_404(db, user, student_id)
    q = select(EmailMessage).where(EmailMessage.student_id == st.id, EmailMessage.tenant_id == user.tenant_id)
    if user.role == "employee":  # their own emails + emails about leads they own
        own = select(CourseLead.id).where(CourseLead.student_id == st.id,
                                          CourseLead.assigned_employee_id == (user.employee_id or -1))
        q = q.where((EmailMessage.employee_id == user.employee_id) | EmailMessage.lead_id.in_(own))
    names = dict(db.execute(select(Employee.id, Employee.full_name).where(Employee.tenant_id == user.tenant_id)).all())
    return [_message(db, m, with_events=True, names=names)
            for m in db.scalars(q.order_by(EmailMessage.id.desc()).limit(200))]


# --------------------------------------------------------------------------- dashboard + follow-up queue
def _range(preset: str | None, date_from: date | None, date_to: date | None) -> tuple[date, date]:
    today = tracking.today_ist()
    if preset == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    if preset == "7d":
        return today - timedelta(days=6), today
    if preset == "30d":
        return today - timedelta(days=29), today
    if preset == "custom" and date_from:
        return date_from, date_to or date_from
    return today, today


def _filters(course_id, employee_id, student_id, student_q) -> dict:
    return {"course_id": course_id, "employee_id": employee_id, "student_id": student_id, "student_q": student_q}


@router.get("/email-activity/summary")
def email_summary(preset: str = "today", date_from: date | None = None, date_to: date | None = None,
                  course_id: int | None = None, employee_id: int | None = None, student_id: int | None = None,
                  student_q: str | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d1, d2 = _range(preset, date_from, date_to)
    return activity.summary(db, user.tenant_id, d1, d2, _filters(course_id, employee_id, student_id, student_q), user)


@router.get("/email-activity/queue")
def email_queue(preset: str = "today", date_from: date | None = None, date_to: date | None = None,
                category: str | None = Query(None), course_id: int | None = None, employee_id: int | None = None,
                student_id: int | None = None, student_q: str | None = None,
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if category and category not in activity.CATEGORIES:
        raise HTTPException(400, "Unknown category")
    d1, d2 = _range(preset, date_from, date_to)
    rows = activity.queue(db, user.tenant_id, d1, d2, _filters(course_id, employee_id, student_id, student_q),
                          user, category)
    return {"from": d1.isoformat(), "to": d2.isoformat(), "items": rows,
            "categories": {k: {"label": v[0], "action": v[1]} for k, v in activity.CATEGORIES.items()}}


@router.get("/email-activity/daily-report")
def daily_report_preview(day: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    subject, body = activity.report_text(db, user.tenant_id, day or (tracking.today_ist() - timedelta(days=1)))
    return {"subject": subject, "body": body, "hour": get_settings().daily_report_hour}


@router.post("/email-activity/daily-report/send")
def daily_report_send(day: date | None = None, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return {"sent_to": activity.send_daily_report(db, user.tenant_id, day)}
