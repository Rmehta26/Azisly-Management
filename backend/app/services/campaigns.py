"""Email & WhatsApp campaigns: recipient building, suppression, personalization, daily-limit queue."""
from __future__ import annotations

import math
import re
import threading
from datetime import date, datetime, timedelta, timezone

import jwt
from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (
    Campaign, CampaignRecipient, CommunicationLog, Course, CourseLead, DailySendCounter, Job, Student,
    StudentSegment, SuppressionEntry, WhatsAppEvent,
)
from . import whatsapp
from .email_provider import send_email
from .erasure import is_suppressed_hash
from .leads import auto_advance, create_leads_for_students
from .segmentation import student_query
from .tenant_settings import effective_daily_email_limit, get_tenant_settings

PLACEHOLDER_RE = re.compile(r"\{\{\s*(\w+)\s*\}\}")
SUPPORTED_PLACEHOLDERS = ["student_name", "candidate_name", "course_name", "passing_year", "college_name", "course_link",
                          "job_title", "company_name", "application_link", "unsubscribe_link"]


def campaign_filters(db: Session, c: Campaign) -> dict:
    if c.segment_id:
        seg = db.get(StudentSegment, c.segment_id)
        if seg and seg.tenant_id == c.tenant_id:
            return seg.filters or {}
    return c.filters or {}


def unsubscribe_token(tenant_id: int, student_id: int, channel: str = "email") -> str:
    return jwt.encode({"t": tenant_id, "s": student_id, "c": channel, "p": "unsub"},
                      get_settings().secret_key, algorithm="HS256")


def unsubscribe_url(tenant_id: int, student_id: int) -> str:
    # the public (tracking) address: students open it from their own phone / laptop, not this computer
    base = get_settings().tracking_base_url.rstrip("/")
    return f"{base}/api/public/unsubscribe?token={unsubscribe_token(tenant_id, student_id)}"


def brochure_url(course: Course | None) -> str:
    """Public download link of the course brochure ('' when the course has none). Placed in CRM-sent emails as a
    tracked link, so a student downloading it counts as a click."""
    if not course or not course.brochure_path:
        return ""
    token = jwt.encode({"t": course.tenant_id, "c": course.id, "p": "brochure"}, get_settings().secret_key,
                       algorithm="HS256")
    return f"{get_settings().tracking_base_url.rstrip('/')}/api/public/brochure/{token}"


def render(template: str | None, ctx: dict) -> str:
    return PLACEHOLDER_RE.sub(lambda m: str(ctx.get(m.group(1), "") or ""), template or "")


def context_for(c: Campaign, st: Student, course: Course | None, job: Job | None) -> dict:
    return {
        "student_name": st.full_name, "candidate_name": st.full_name, "passing_year": st.passing_year or "", "college_name": st.college or "",
        "course_name": course.name if course else "", "course_link": (course.application_link or "") if course else "",
        "job_title": job.title if job else "", "company_name": job.company_name if job else "",
        "application_link": (job.application_link or "") if job else "",
        "unsubscribe_link": unsubscribe_url(c.tenant_id, st.id), "brochure_link": brochure_url(course),
    }


def _suppressed_values(db: Session, tenant_id: int, channel: str) -> set[str]:
    return set(db.scalars(select(SuppressionEntry.value).where(
        SuppressionEntry.tenant_id == tenant_id, SuppressionEntry.channel == channel)).all())


def skip_reason(st: Student, channel: str, suppressed: set[str]) -> str | None:
    if channel == "email":
        if not st.email:
            return "no_email"
        if not st.email_valid:
            return "invalid_email"
        if not st.email_opt_in:
            return "opted_out"
        if st.email in suppressed or is_suppressed_hash(st.email, suppressed):
            return "suppressed"
    else:
        if not st.mobile:
            return "no_mobile"
        if not st.mobile_valid:
            return "invalid_mobile"
        if not st.whatsapp_opt_in:
            return "no_whatsapp_opt_in"
        if st.mobile in suppressed or is_suppressed_hash(st.mobile, suppressed):
            return "suppressed"
    return None


def preview(db: Session, c: Campaign, sample: int = 20) -> dict:
    students = db.scalars(student_query(c.tenant_id, campaign_filters(db, c))).all()
    suppressed = _suppressed_values(db, c.tenant_id, c.channel)
    reasons: dict[str, int] = {}
    eligible = []
    for st in students:
        r = skip_reason(st, c.channel, suppressed)
        if r:
            reasons[r] = reasons.get(r, 0) + 1
        else:
            eligible.append(st)
    settings = get_tenant_settings(db, c.tenant_id)
    limit = effective_daily_email_limit(settings) if c.channel == "email" else int(settings["whatsapp_daily_limit"])
    return {
        "warnings": placeholder_warnings(db, c, eligible),
        "matching_students": len(students), "eligible": len(eligible), "excluded": reasons,
        "daily_limit": limit, "schedule": daily_schedule(len(eligible), limit),
        "sample": [{"id": s.id, "full_name": s.full_name, "email": s.email, "mobile": s.mobile,
                    "qualification": s.qualification, "passing_year": s.passing_year} for s in eligible[:sample]],
    }


def validate_whatsapp_template(db: Session, tenant_id: int, template: str | None, language: str,
                               params: list) -> None:
    """Once approved templates are registered (Settings), only those may be used, with the right parameter count."""
    if not template:
        raise ValueError("A WhatsApp template is required")
    templates = get_tenant_settings(db, tenant_id)["whatsapp_templates"]
    if not templates:
        return
    match = next((t for t in templates if t["name"] == template and t["language"] == language), None)
    if not match:
        raise ValueError(f"'{template}' ({language}) is not in the approved WhatsApp template list (Settings).")
    if len(params) != match["params"]:
        raise ValueError(f"Template '{match['name']}' needs exactly {match['params']} parameters, got {len(params)}.")


def placeholder_warnings(db: Session, c: Campaign, eligible: list[Student]) -> list[str]:
    """Flag placeholders that would render empty, so messages don't go out with blanks."""
    text = " ".join([c.subject or "", c.body or ""] + list(c.whatsapp_params or []))
    used = set(PLACEHOLDER_RE.findall(text))
    out = []
    course = db.get(Course, c.course_id) if c.course_id else None
    job = db.get(Job, c.job_id) if c.job_id else None
    if "course_link" in used and not (course and course.application_link):
        out.append("{{course_link}} is empty: set the course's Application Link in Course Management.")
    if "application_link" in used and not (job and job.application_link):
        out.append("{{application_link}} is empty: set the job's application link.")
    for ph, attr, label in (("passing_year", "passing_year", "passing batch"), ("college_name", "college", "college")):
        if ph in used:
            missing = sum(1 for s in eligible if not getattr(s, attr))
            if missing:
                out.append(f"{{{{{ph}}}}} will be blank for {missing} of {len(eligible)} recipients (no {label} on record).")
    return out


def daily_schedule(total: int, limit: int) -> list[dict]:
    if limit <= 0:
        return []
    days = math.ceil(total / limit)
    return [{"day": i + 1, "count": min(limit, total - i * limit)} for i in range(days)]


def build_recipients(db: Session, c: Campaign, student_ids: list[int] | None = None) -> dict:
    """Create campaign_recipients (unique per campaign) and mark ineligible ones as skipped."""
    q = student_query(c.tenant_id, campaign_filters(db, c))
    if student_ids is not None:
        q = q.where(Student.id.in_(student_ids))
    students = db.scalars(q).all()
    if c.campaign_type == "course" and c.course_id:
        create_leads_for_students(db, c.tenant_id, c.course_id, [s.id for s in students], source=f"campaign:{c.id}")
    leads = {}
    if c.course_id:
        leads = dict(db.execute(select(CourseLead.student_id, CourseLead.id).where(
            CourseLead.tenant_id == c.tenant_id, CourseLead.course_id == c.course_id)).all())
    existing = set(db.scalars(select(CampaignRecipient.student_id).where(CampaignRecipient.campaign_id == c.id)).all())
    suppressed = _suppressed_values(db, c.tenant_id, c.channel)
    added = skipped = 0
    ready_status = "exported" if c.delivery == "mergo" else "queued"
    for st in students:
        if st.id in existing:
            continue
        reason = skip_reason(st, c.channel, suppressed)
        db.add(CampaignRecipient(tenant_id=c.tenant_id, campaign_id=c.id, student_id=st.id,
                                 lead_id=leads.get(st.id), status="skipped" if reason else ready_status,
                                 skip_reason=reason))
        added += 0 if reason else 1
        skipped += 1 if reason else 0
    db.flush()
    return {"queued": added, "skipped": skipped, "already_present": len(existing)}


def launch(db: Session, c: Campaign, student_ids: list[int] | None = None) -> dict:
    if c.status not in ("draft", "paused", "scheduled"):
        raise ValueError(f"Campaign in status '{c.status}' cannot be launched")
    if c.delivery == "mergo":
        if c.channel != "email":
            raise ValueError("Mergo delivery is for email campaigns only")
        res = build_recipients(db, c, student_ids)
        c.status = "exported"  # nothing is sent by the platform; download the Mergo file(s)
        c.started_at = c.started_at or datetime.now(timezone.utc)
        db.commit()
        return res
    if c.channel == "email" and not (c.subject and c.body):
        raise ValueError("Email campaigns need a subject and body")
    if c.channel == "whatsapp" and not c.whatsapp_template:
        raise ValueError("WhatsApp campaigns need an approved template name")
    res = build_recipients(db, c, student_ids)
    now = datetime.now(timezone.utc)
    sched = c.scheduled_at.replace(tzinfo=timezone.utc) if c.scheduled_at and c.scheduled_at.tzinfo is None else c.scheduled_at
    c.status = "scheduled" if sched and sched > now else "running"
    c.started_at = c.started_at or now
    db.commit()
    return res


def reserve_slot(db: Session, tenant_id: int, channel: str, day: date, limit: int) -> bool:
    """Atomically reserve one send from today's quota. Returns False when the daily limit is reached."""
    if limit <= 0:
        return False
    try:
        with db.begin_nested():
            db.add(DailySendCounter(tenant_id=tenant_id, channel=channel, day=day, count=0))
            db.flush()
    except IntegrityError:
        pass  # row already exists
    res = db.execute(update(DailySendCounter)
                     .where(DailySendCounter.tenant_id == tenant_id, DailySendCounter.channel == channel,
                            DailySendCounter.day == day, DailySendCounter.count < limit)
                     .values(count=DailySendCounter.count + 1).execution_options(synchronize_session=False))
    return res.rowcount == 1


def release_slot(db: Session, tenant_id: int, channel: str, day: date) -> None:
    db.execute(update(DailySendCounter)
               .where(DailySendCounter.tenant_id == tenant_id, DailySendCounter.channel == channel,
                      DailySendCounter.day == day, DailySendCounter.count > 0)
               .values(count=DailySendCounter.count - 1).execution_options(synchronize_session=False))


def sent_today(db: Session, tenant_id: int, channel: str, day: date) -> int:
    return db.scalar(select(DailySendCounter.count).where(
        DailySendCounter.tenant_id == tenant_id, DailySendCounter.channel == channel,
        DailySendCounter.day == day)) or 0


_QUEUE_LOCK = threading.Lock()  # one sender at a time: two launches / the timer never send the same email twice


def process_queue(db: Session, tenant_id: int, today: date | None = None, max_batch: int = 500) -> dict:
    """Send queued recipients for running campaigns up to the remaining daily quota.
    Called periodically by Celery beat (and on demand). `today` is injectable for testing."""
    with _QUEUE_LOCK:
        return _process_queue(db, tenant_id, today, max_batch)


def _process_queue(db: Session, tenant_id: int, today: date | None, max_batch: int) -> dict:
    now = datetime.now(timezone.utc)
    today = today or now.date()
    settings = get_tenant_settings(db, tenant_id)
    limits = {"email": effective_daily_email_limit(settings), "whatsapp": int(settings["whatsapp_daily_limit"])}
    for c in db.scalars(select(Campaign).where(Campaign.tenant_id == tenant_id, Campaign.status == "scheduled")).all():
        sched = c.scheduled_at.replace(tzinfo=timezone.utc) if c.scheduled_at and c.scheduled_at.tzinfo is None else c.scheduled_at
        if sched and sched <= now:
            c.status = "running"
    db.commit()
    summary = {"sent": 0, "simulated": 0, "failed": 0, "limit_reached": False}
    campaigns = db.scalars(select(Campaign).where(Campaign.tenant_id == tenant_id, Campaign.status == "running")
                           .order_by(Campaign.id)).all()
    s = get_settings()

    def allowed_for(c):
        return (func.lower(Student.email).in_(sorted(s.test_allowlist) or [""]) if c.channel == "email"
                else Student.mobile.in_(sorted(s.test_whatsapp_allowlist) or [""]))

    # test mode: first the test inboxes / numbers of EVERY running campaign, so a new launch reaches the tester at
    # once even when older campaigns still have a long (simulated) backlog that uses up the daily limit
    passes = [True, False] if not s.allow_real_sending else [False]
    for only_test in passes:
        for c in campaigns:  # after the email limit is reached, WhatsApp campaigns may still have quota
            if c.status == "running":
                _send_campaign(db, c, tenant_id, today, now, limits, summary, max_batch,
                               only=allowed_for(c) if only_test else None,
                               first=allowed_for(c) if not s.allow_real_sending else None)
    return summary


def _send_campaign(db: Session, c: Campaign, tenant_id: int, today: date, now: datetime, limits: dict,
                   summary: dict, max_batch: int, only=None, first=None) -> None:
    """Send one campaign's queued recipients within the daily limit. `only`: just the recipients matching it (the
    test inboxes, which don't wait for the limit); `first`: recipients matching it go first."""
    course = db.get(Course, c.course_id) if c.course_id else None
    job = db.get(Job, c.job_id) if c.job_id else None
    order = [case((first, 0), else_=1), CampaignRecipient.id] if first is not None else [CampaignRecipient.id]
    quota = only is None
    while True:
        q = (select(CampaignRecipient.id).join(Student, Student.id == CampaignRecipient.student_id)
             .where(CampaignRecipient.campaign_id == c.id, CampaignRecipient.status == "queued"))
        if only is not None:
            q = q.where(only)
        ids = db.scalars(q.order_by(*order).limit(max_batch)).all()
        if not ids:
            break
        for rid in ids:
            if quota and not reserve_slot(db, tenant_id, c.channel, today, limits[c.channel]):
                db.commit()
                summary["limit_reached"] = True
                return
            claimed = db.execute(update(CampaignRecipient)
                                 .where(CampaignRecipient.id == rid, CampaignRecipient.status == "queued")
                                 .values(status="sending").execution_options(synchronize_session=False)).rowcount
            if not claimed:
                if quota:
                    release_slot(db, tenant_id, c.channel, today)
                db.commit()
                continue
            db.commit()
            outcome = _send_one(db, c, db.get(CampaignRecipient, rid), course, job, today)
            summary[outcome] += 1
    remaining = db.scalar(select(func.count()).select_from(CampaignRecipient).where(
        CampaignRecipient.campaign_id == c.id, CampaignRecipient.status.in_(["queued", "sending"])))
    if not remaining:
        c.status = "completed"
        c.completed_at = now
        db.commit()


def _send_one(db: Session, c: Campaign, r: CampaignRecipient, course, job, today: date) -> str:
    st = db.get(Student, r.student_id)
    ctx = context_for(c, st, course, job)
    r.attempts += 1
    r.send_date = today
    if c.channel == "email":
        subject, body = render(c.subject, ctx), render(c.body, ctx)
        if ctx["brochure_link"] and ctx["brochure_link"] not in body:  # what Mergo attached, as a tracked link
            body += f"\n\nCourse brochure ({course.brochure_filename or 'PDF'}): {ctx['brochure_link']}"
        # the unsubscribe footer + List-Unsubscribe header are added by tracked_send (never a tracked link)
        # tracked email (unique tracking id; opens/clicks/replies/bounces recorded against the student)
        from .email_tracking import EmailError, tracked_send
        lead = db.get(CourseLead, r.lead_id) if r.lead_id else None
        try:
            m = tracked_send(db, student=st, subject=subject, body=body, lead=lead, course_id=c.course_id,
                             campaign_id=c.id, user_id=c.created_by, log=False)
            status, msg_id, error = m.send_status, m.rfc_message_id, m.error
        except EmailError as e:
            status, msg_id, error = "failed", None, str(e)
        log_content = f"{subject}\n\n{body}"
    else:
        params = [render(p, ctx) for p in (c.whatsapp_params or [])]
        res = whatsapp.send_template(st.mobile, c.whatsapp_template, c.whatsapp_language, params)
        status, msg_id, error = res.status, res.message_id, res.error
        log_content = f"Template {c.whatsapp_template} params={params}"
        db.add(WhatsAppEvent(tenant_id=c.tenant_id, student_id=st.id, campaign_id=c.id, direction="outbound",
                             event_type=status, wa_message_id=msg_id, phone=st.mobile,
                             simulated=status == "simulated", payload={"params": params, "error": error}))
    r.status = status
    r.provider_message_id = msg_id
    r.error = error
    if status in ("sent", "simulated"):
        r.sent_at = datetime.now(timezone.utc)
        db.add(CommunicationLog(tenant_id=c.tenant_id, student_id=st.id, lead_id=r.lead_id, channel=c.channel,
                                direction="outbound", subject=f"Campaign: {c.name}", content=log_content[:5000],
                                outcome=status, simulated=status == "simulated"))
        if r.lead_id and c.channel == "email":
            lead = db.get(CourseLead, r.lead_id)
            auto_advance(db, lead, "email_sent", source="campaign")
    db.commit()
    return status if status in ("sent", "simulated") else "failed"


# --------------------------------------------------------------------------- Mergo mail-merge export
# Column headers double as Mergo merge tags, e.g. "Hi {{First Name}}" in the Gmail draft.
# Must not use Mergo's reserved headers ("Merge status", "Merge date") - Mergo adds those itself.
MERGO_COLUMNS = ["Email Address", "First Name", "Full Name", "Course", "Course Link", "College", "Batch",
                 "Qualification", "Assigned To", "Assigned To Email", "Lead ID", "Unsubscribe Link"]
# Platform placeholder -> Mergo merge tag (used to convert the course's sample mail for pasting into Gmail)
MERGO_TAGS = {"student_name": "{{Full Name}}", "candidate_name": "{{Full Name}}", "first_name": "{{First Name}}", "course_name": "{{Course}}",
              "course_link": "{{Course Link}}", "college_name": "{{College}}", "passing_year": "{{Batch}}",
              "unsubscribe_link": "{{Unsubscribe Link}}"}


def to_mergo_template(text: str | None) -> str:
    return PLACEHOLDER_RE.sub(lambda m: MERGO_TAGS.get(m.group(1), m.group(0)), text or "")


def mergo_rows(db: Session, c: Campaign) -> list[list]:
    from ..models import Employee
    course = db.get(Course, c.course_id) if c.course_id else None
    q = (select(CampaignRecipient, Student).join(Student, Student.id == CampaignRecipient.student_id)
         .where(CampaignRecipient.campaign_id == c.id, CampaignRecipient.status.in_(["exported", "sent"]))
         .order_by(CampaignRecipient.id))
    rows = []
    owners: dict[int, tuple[str, str]] = {}
    for r, st in db.execute(q).all():
        owner = ("", "")
        lead = db.get(CourseLead, r.lead_id) if r.lead_id else None
        if lead and lead.assigned_employee_id:
            if lead.assigned_employee_id not in owners:
                e = db.get(Employee, lead.assigned_employee_id)
                owners[e.id] = (e.full_name, e.company_email)
            owner = owners[lead.assigned_employee_id]
        rows.append([st.email, (st.full_name or "").split(" ")[0], st.full_name, course.name if course else "",
                     (course.application_link or "") if course else "", st.college or "",
                     st.passing_year or "", st.qualification, owner[0], owner[1],
                     lead.lead_code if lead else "", unsubscribe_url(c.tenant_id, st.id)])
    return rows


def test_lock_rows(rows: list[list]) -> list[list]:
    """Test-mode lock for Mergo files (Mergo sends from Gmail, outside this server): while ALLOW_REAL_SENDING is
    false, the file only contains the allowed test inboxes (TEST_ALLOWED_RECIPIENTS), never real students."""
    s = get_settings()
    if s.allow_real_sending:
        return rows
    allowed = s.test_allowlist
    return [r for r in rows if str(r[0] or "").strip().lower() in allowed]


def mergo_export(db: Session, c: Campaign, part: int | None) -> tuple[bytes, str, int]:
    """Excel file for Mergo. Large lists are split into parts of `mergo_batch_size` (Gmail daily limit)."""
    from .excel_export import safe_filename, table_workbook
    size = int(get_tenant_settings(db, c.tenant_id)["mergo_batch_size"])
    rows = test_lock_rows(mergo_rows(db, c))
    parts = max(1, math.ceil(len(rows) / size))
    if part is not None:
        if not 1 <= part <= parts:
            raise ValueError(f"part must be between 1 and {parts}")
        rows = rows[(part - 1) * size: part * size]
    name = safe_filename("Mergo", c.name, f"part{part}of{parts}" if part else "all") + ".xlsx"
    return table_workbook("Recipients", MERGO_COLUMNS, rows), name, parts


def campaign_stats(db: Session, campaign_id: int) -> dict:
    rows = db.execute(select(CampaignRecipient.status, func.count()).where(
        CampaignRecipient.campaign_id == campaign_id).group_by(CampaignRecipient.status)).all()
    return {s: n for s, n in rows}
