"""Employee assignment notifications: one Excel file per employee (per course, or combined with one sheet
per course - configurable), emailed to the employee's company address with full delivery tracking."""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, selectinload

from ..config import get_settings
from ..models import (
    AssignmentBatch, AssignmentNotification, Course, CourseLead, Employee, LeadAssignment, User,
)
from .email_provider import Attachment, send_email
from .excel_export import lead_extras, leads_workbook, safe_filename
from .lead_sheets import sheet_url
from .tenant_settings import get_tenant_settings

SUBJECT_TPL = "New Leads Assigned to You – {course_name} – Azisly.ai"
BODY_TPL = """Hello {employee_name},

New leads have been assigned to you by the Azisly.ai Admin.

Assignment Details:

- Employee: {employee_name}
- Course: {course_name}
- Total Leads Assigned: {total_leads}
- Assignment Date: {assignment_date}
- Assigned By: {admin_name}
{course_breakdown}
The attached Excel file contains the complete details of your assigned candidates.
{sheet_line}
Please log in to the Azisly.ai dashboard to view your leads, update their statuses, contact candidates, and manage follow-ups.
{dashboard_url}

Regards,
Azisly.ai Team
"""

RETRY_BACKOFF_MIN = [1, 5, 15]


def _notif_dir(tenant_id: int) -> Path:
    d = Path(get_settings().storage_dir) / "notifications" / str(tenant_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def create_batch_notifications(db: Session, batch_id: int) -> list[int]:
    """Create (idempotently) notification records + Excel files for every employee in a batch."""
    batch = db.get(AssignmentBatch, batch_id)
    settings = get_tenant_settings(db, batch.tenant_id)
    if not settings.get("assignment_notifications_enabled", True):
        return []
    grouping = settings.get("notification_grouping", "per_course")
    assignments = db.scalars(
        select(LeadAssignment).where(LeadAssignment.batch_id == batch_id, LeadAssignment.is_active.is_(True))
    ).all()
    lead_ids = [a.lead_id for a in assignments]
    leads = {}
    for i in range(0, len(lead_ids), 900):
        for l in db.scalars(select(CourseLead).where(CourseLead.id.in_(lead_ids[i:i + 900]))
                            .options(selectinload(CourseLead.student), selectinload(CourseLead.course),
                                     selectinload(CourseLead.assigned_employee))).all():
            leads[l.id] = l
    groups: dict[tuple[int, int | None], list[LeadAssignment]] = defaultdict(list)
    for a in assignments:
        key_course = leads[a.lead_id].course_id if grouping == "per_course" else None
        groups[(a.employee_id, key_course)].append(a)

    admin = db.get(User, batch.created_by) if batch.created_by else None
    admin_name = admin.full_name if admin else "Azisly.ai Admin"
    created_ids: list[int] = []
    for (emp_id, course_id), group in groups.items():
        key = f"batch:{batch_id}:emp:{emp_id}:course:{course_id or 'all'}"
        existing = db.scalar(select(AssignmentNotification).where(
            AssignmentNotification.tenant_id == batch.tenant_id, AssignmentNotification.idempotency_key == key))
        if existing:
            created_ids.append(existing.id)
            continue
        emp = db.get(Employee, emp_id)
        group_leads = sorted((leads[a.lead_id] for a in group), key=lambda l: (l.course.name, l.id))
        by_course: OrderedDict[str, list[CourseLead]] = OrderedDict()
        for l in group_leads:
            by_course.setdefault(l.course.name, []).append(l)
        course_names = list(by_course.keys())
        course_label = course_names[0] if len(course_names) == 1 else "Multiple Courses"
        filename = safe_filename(emp.full_name, course_label.replace("Multiple Courses", "All_Courses"), "Leads") + ".xlsx"
        if batch.method == "reassignment":
            filename = filename.replace("_Leads.xlsx", f"_Reassigned_{batch_id}_Leads.xlsx")
        breakdown = ""
        if len(course_names) > 1:
            breakdown = "\nCourse-wise breakdown:\n" + "".join(
                f"- {c}: {len(v)} leads\n" for c, v in by_course.items())
        body = BODY_TPL.format(
            employee_name=emp.full_name, course_name=course_label if len(course_names) == 1 else ", ".join(course_names),
            total_leads=len(group_leads),
            assignment_date=as_utc(batch.created_at).astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y, %I:%M %p IST"),
            admin_name=admin_name, course_breakdown=breakdown,
            sheet_line=(f"\nYour Google Sheet (always up to date; changes you make there are saved to Azisly.ai "
                        f"automatically):\n{url}\n" if (url := sheet_url(db, batch.tenant_id, emp_id)) else ""),
            dashboard_url=get_settings().public_app_url,
        )
        notif = AssignmentNotification(
            tenant_id=batch.tenant_id, batch_id=batch_id, employee_id=emp_id, course_id=course_id,
            idempotency_key=key, recipient_email=emp.company_email,
            subject=SUBJECT_TPL.format(course_name=course_label), body=body, lead_count=len(group_leads),
            excel_filename=filename, status="pending",
            history=[{"at": _iso(), "event": "created"}],
        )
        db.add(notif)
        db.flush()
        path = _notif_dir(batch.tenant_id) / f"{notif.id}_{filename}"
        path.write_bytes(leads_workbook(by_course, lead_extras(db, [l.id for l in group_leads])))
        notif.excel_path = str(path)
        db.execute(update(LeadAssignment).where(LeadAssignment.id.in_([a.id for a in group]))
                   .values(notification_id=notif.id).execution_options(synchronize_session=False))
        created_ids.append(notif.id)
    db.commit()
    return created_ids


def send_notification(db: Session, notification_id: int) -> AssignmentNotification:
    """Claim and send one notification. Safe to call repeatedly: only pending/retryable rows are claimed."""
    notif = db.get(AssignmentNotification, notification_id)
    if notif is None:
        raise ValueError("Notification not found")
    settings = get_tenant_settings(db, notif.tenant_id)
    max_attempts = int(settings.get("notification_max_attempts", 3))
    claimed = db.execute(
        update(AssignmentNotification)
        .where(AssignmentNotification.id == notification_id,
               or_(AssignmentNotification.status == "pending",
                   (AssignmentNotification.status == "failed") & (AssignmentNotification.next_retry_at.is_not(None))))
        .values(status="sending").execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    db.refresh(notif)
    if not claimed:
        return notif  # already sent / sending / permanently failed -> no duplicate send

    attachments = []
    if notif.excel_path and Path(notif.excel_path).exists():
        attachments.append(Attachment(filename=notif.excel_filename, content=Path(notif.excel_path).read_bytes()))
    result = send_email(notif.recipient_email, notif.subject, notif.body, attachments, tenant_id=notif.tenant_id,
                        headers={"X-Azisly-Notification-Id": str(notif.id)})
    notif.attempts += 1
    notif.delivery_mode = result.mode
    entry = {"at": _iso(), "event": result.status, "mode": result.mode, "attempt": notif.attempts}
    if result.status in ("sent", "simulated"):
        notif.status = result.status
        notif.provider_message_id = result.message_id
        notif.sent_at = datetime.now(timezone.utc)
        notif.last_error = None
        notif.next_retry_at = None
    else:
        notif.status = "failed"
        notif.last_error = result.error
        entry["error"] = result.error
        if result.transient and notif.attempts < max_attempts:
            delay = RETRY_BACKOFF_MIN[min(notif.attempts - 1, len(RETRY_BACKOFF_MIN) - 1)]
            notif.next_retry_at = datetime.now(timezone.utc) + timedelta(minutes=delay)
            entry["retry_at"] = notif.next_retry_at.isoformat()
        else:
            notif.next_retry_at = None
    notif.history = (notif.history or []) + [entry]
    db.commit()
    return notif


def due_retries(db: Session) -> list[int]:
    now = datetime.now(timezone.utc)
    return list(db.scalars(select(AssignmentNotification.id).where(
        AssignmentNotification.status == "failed", AssignmentNotification.next_retry_at.is_not(None),
        AssignmentNotification.next_retry_at <= now)).all())


def mark_for_resend(db: Session, notif: AssignmentNotification, user: User) -> None:
    if notif.status == "sending":
        raise ValueError("Notification is currently being sent")
    notif.status = "pending"
    notif.next_retry_at = None
    notif.history = (notif.history or []) + [{"at": _iso(), "event": "manual_resend", "by": user.full_name}]
    db.commit()


def as_utc(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; all stored values are UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat()
