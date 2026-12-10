"""Email activity reporting: date-range figures, the Daily Follow-up Queue and the 9 AM daily report.

Figures are counted from stored events by their own timestamps (India-time days), each event exactly once
(events are de-duplicated when recorded). Opens are always labelled as estimates.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.orm import Session

from ..models import (
    Course, CourseLead, EmailEvent, EmailMessage, Employee, FollowUp, Student, Tenant, User,
)
from .email_provider import send_email
from .email_tracking import IST, ist_day_range, today_ist

# category -> (label, suggested action), in priority order for the queue
CATEGORIES = {
    "replied": ("Replied", "Contact the candidate"),
    "clicked": ("Clicked, no reply", "Prioritise follow-up"),
    "opened": ("Opened (estimated), no reply", "Consider a follow-up"),
    "no_engagement": ("No detected engagement", "Follow up as per the sales cadence"),
    "bounced": ("Bounced", "Verify the email address"),
    "failed": ("Sending failed", "Check the address and resend"),
}


def category(m: EmailMessage) -> str:
    if m.send_status == "failed":
        return "failed"
    if m.bounced_at:
        return "bounced"
    if m.reply_count:
        return "replied"
    if m.click_count:
        return "clicked"
    if m.open_count:
        return "opened"
    return "no_engagement"


def _scoped(q, tenant_id: int, f: dict, viewer: User | None):
    q = q.where(EmailMessage.tenant_id == tenant_id)
    if viewer is not None and viewer.role == "employee":
        emp = viewer.employee_id or -1  # own emails, or emails to students whose lead they own
        q = q.outerjoin(CourseLead, CourseLead.id == EmailMessage.lead_id).where(
            or_(EmailMessage.employee_id == emp, CourseLead.assigned_employee_id == emp))
    elif f.get("employee_id"):
        q = q.outerjoin(CourseLead, CourseLead.id == EmailMessage.lead_id).where(
            or_(EmailMessage.employee_id == f["employee_id"], CourseLead.assigned_employee_id == f["employee_id"]))
    if f.get("course_id"):
        q = q.where(EmailMessage.course_id == f["course_id"])
    if f.get("student_id"):
        q = q.where(EmailMessage.student_id == f["student_id"])
    if f.get("student_q"):
        like = f"%{f['student_q'].strip().lower()}%"
        q = q.join(Student, Student.id == EmailMessage.student_id).where(
            or_(func.lower(Student.full_name).like(like), func.lower(Student.email).like(like)))
    return q


def summary(db: Session, tenant_id: int, d_from: date, d_to: date, f: dict | None = None,
            viewer: User | None = None) -> dict:
    f = f or {}
    start, end = ist_day_range(d_from, d_to)
    base = _scoped(select(EmailEvent.event_type, func.count(), func.count(distinct(EmailEvent.email_message_id)))
                   .join(EmailMessage, EmailMessage.id == EmailEvent.email_message_id), tenant_id, f, viewer)
    rows = db.execute(base.where(EmailEvent.occurred_at >= start, EmailEvent.occurred_at < end)
                      .group_by(EmailEvent.event_type)).all()
    ev = {t: (n, d) for t, n, d in rows}
    out = {"from": d_from.isoformat(), "to": d_to.isoformat(),
           "sent": ev.get("sent", (0, 0))[0],
           "simulated": ev.get("simulated", (0, 0))[0],
           "failed": ev.get("failed", (0, 0))[0],
           "opened_emails": ev.get("opened", (0, 0))[1],  # emails with at least one estimated open
           "open_events": ev.get("opened", (0, 0))[0],
           "clicks": ev.get("clicked", (0, 0))[0],
           "clicked_emails": ev.get("clicked", (0, 0))[1],
           "replies": ev.get("responded", (0, 0))[0],
           "bounced": ev.get("bounced", (0, 0))[0]}
    q = queue(db, tenant_id, d_from, d_to, f, viewer)
    out["queue_counts"] = {k: sum(1 for r in q if r["category"] == k) for k in CATEGORIES}
    out["needs_follow_up"] = sum(1 for r in q if not r["follow_up_scheduled"])
    return out


def queue(db: Session, tenant_id: int, d_from: date, d_to: date, f: dict | None = None,
          viewer: User | None = None, cat: str | None = None) -> list[dict]:
    """One row per student: their latest tracked email with activity in the period, its category and action."""
    f = f or {}
    start, end = ist_day_range(d_from, d_to)
    active = _scoped(select(distinct(EmailMessage.id)).join(EmailEvent, EmailEvent.email_message_id == EmailMessage.id),
                     tenant_id, f, viewer).where(EmailEvent.occurred_at >= start, EmailEvent.occurred_at < end,
                                                 EmailEvent.event_type != "simulated")
    msgs = db.scalars(select(EmailMessage).where(EmailMessage.id.in_(active)).order_by(EmailMessage.id.desc())).all()
    latest: dict[int, EmailMessage] = {}
    for m in msgs:
        latest.setdefault(m.student_id, m)
    if not latest:
        return []
    students = {s.id: s for s in db.scalars(select(Student).where(Student.id.in_(latest)))}
    lead_ids = [m.lead_id for m in latest.values() if m.lead_id]
    leads = {l.id: l for l in db.scalars(select(CourseLead).where(CourseLead.id.in_(lead_ids)))} if lead_ids else {}
    courses = dict(db.execute(select(Course.id, Course.name).where(Course.tenant_id == tenant_id)).all())
    emps = dict(db.execute(select(Employee.id, Employee.full_name).where(Employee.tenant_id == tenant_id)).all())
    pending = set(db.scalars(select(FollowUp.lead_id).where(FollowUp.lead_id.in_(lead_ids),
                                                             FollowUp.status == "pending"))) if lead_ids else set()
    rows = []
    for sid, m in latest.items():
        c = category(m)
        if cat and c != cat:
            continue
        st, lead = students.get(sid), leads.get(m.lead_id)
        rows.append({
            "student_id": sid, "student_name": st.full_name if st else None, "email": m.to_email,
            "lead_id": m.lead_id, "lead_status": lead.status if lead else None,
            "course_name": courses.get(m.course_id), "owner": emps.get(lead.assigned_employee_id) if lead else None,
            "sent_by": emps.get(m.employee_id), "subject": m.subject, "sent_at": _iso(m.sent_at),
            "open_count": m.open_count, "click_count": m.click_count, "reply_count": m.reply_count,
            "replied_at": _iso(m.replied_at), "bounced_at": _iso(m.bounced_at), "send_status": m.send_status,
            "category": c, "category_label": CATEGORIES[c][0], "action": CATEGORIES[c][1],
            "follow_up_scheduled": bool(m.lead_id and m.lead_id in pending),
        })
    order = list(CATEGORIES)
    rows.sort(key=lambda r: (order.index(r["category"]), r["follow_up_scheduled"], r["student_name"] or ""))
    return rows


def _iso(d: datetime | None) -> str | None:
    if d is None:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()


# --------------------------------------------------------------------------- 9 AM daily report
def report_text(db: Session, tenant_id: int, day: date) -> tuple[str, str]:
    s = summary(db, tenant_id, day, day)
    q = queue(db, tenant_id, day, day)
    lines = [f"Email activity for {day:%d %b %Y} (India time)", "",
             f"Emails sent: {s['sent']}" + (f"  (+{s['simulated']} kept in Test Outbox)" if s["simulated"] else ""),
             f"Estimated opens: {s['opened_emails']} email(s)  (an estimate - image loading is not proof of reading)",
             f"Link clicks: {s['clicks']}", f"Replies received: {s['replies']}", f"Bounced: {s['bounced']}",
             f"Sending failures: {s['failed']}", "", "Follow-up queue:"]
    for k, (label, action) in CATEGORIES.items():
        n = s["queue_counts"][k]
        if n:
            lines.append(f"  {n} - {label} -> {action}")
    if q:
        lines += ["", "Candidates:"]
        for r in q[:50]:
            lines.append(f"  [{r['category_label']}] {r['student_name']} <{r['email']}> - {r['course_name'] or '-'}"
                         f" - owner {r['owner'] or 'unassigned'}{' (follow-up scheduled)' if r['follow_up_scheduled'] else ''}")
        if len(q) > 50:
            lines.append(f"  ... and {len(q) - 50} more in Azisly.ai (Dashboard -> Email Tracking)")
    return f"Azisly.ai daily email activity - {day:%d %b %Y}", "\n".join(lines)


def send_daily_report(db: Session, tenant_id: int, day: date | None = None) -> list[str]:
    day = day or (today_ist() - timedelta(days=1))
    subject, body = report_text(db, tenant_id, day)
    sent_to = []
    for u in db.scalars(select(User).where(User.tenant_id == tenant_id, User.is_active.is_(True),
                                           User.role.in_(("admin", "manager")))):
        if u.email.endswith(".local"):
            continue
        send_email(u.email, subject, body, tenant_id=tenant_id)  # test mode lock still applies
        sent_to.append(u.email)
    return sent_to


def daily_report_due(db: Session, tenant: Tenant, now: datetime, hour: int) -> bool:
    local = now.astimezone(IST)
    last = (tenant.settings or {}).get("daily_email_report_last")
    return local.hour >= hour and last != local.date().isoformat()


def mark_report_sent(db: Session, tenant: Tenant, now: datetime) -> None:
    tenant.settings = {**(tenant.settings or {}), "daily_email_report_last": now.astimezone(IST).date().isoformat()}
    db.commit()
