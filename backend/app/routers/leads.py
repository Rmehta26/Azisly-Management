from collections import OrderedDict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .. import serializers as ser
from ..db import get_db
from ..deps import get_lead_or_404, get_owned, paginate, scope_leads
from ..models import (
    LEAD_STATUS_LABELS, CommunicationLog, Course, CourseLead, FollowUp, LeadAssignment, LeadAssignmentHistory,
    LeadStatusHistory, Student, User,
)
from ..security import audit, get_current_user, require_manager
from ..services import email_tracking, whatsapp
from ..services.campaigns import validate_whatsapp_template
from ..services.excel_export import lead_extras, leads_workbook, safe_filename
from ..services.leads import change_status, create_leads_for_students
from ..services.segmentation import build_condition, student_query
from ..services.tenant_settings import get_tenant_settings

router = APIRouter(prefix="/api/leads", tags=["leads"])


class CreateLeadsIn(BaseModel):
    course_id: int
    student_ids: list[int] | None = None
    filters: dict | None = None
    source: str | None = None


@router.post("/from-students")
def create_from_students(body: CreateLeadsIn, request: Request, user: User = Depends(require_manager),
                         db: Session = Depends(get_db)):
    """Create course-specific leads for selected students (or every student matching a filter)."""
    course = get_owned(db, Course, body.course_id, user)
    if course.status != "active":
        raise HTTPException(400, "Course is not active")
    if body.student_ids is None and body.filters is None:
        raise HTTPException(400, "Provide student_ids or filters")
    ids = body.student_ids
    if ids is None:
        ids = list(db.scalars(student_query(user.tenant_id, body.filters).with_only_columns(Student.id)).all())
    res = create_leads_for_students(db, user.tenant_id, course.id, ids, source=body.source or "course selection")
    audit(db, user, "leads.create", "course", course.id, {**res, "requested": len(ids)}, request)
    db.commit()
    return {**res, "course": course.name}


def _lead_query(user: User, course_id, status, assigned_employee_id, unassigned, q, qualification,
                passing_year, follow_up_due):
    query = scope_leads(select(CourseLead).join(Student, Student.id == CourseLead.student_id), user)
    if course_id:
        query = query.where(CourseLead.course_id.in_(course_id))
    if status:
        query = query.where(CourseLead.status.in_(status))
    if assigned_employee_id:
        query = query.where(CourseLead.assigned_employee_id.in_(assigned_employee_id))
    if unassigned:
        query = query.where(CourseLead.assigned_employee_id.is_(None))
    if follow_up_due:
        query = query.where(CourseLead.next_follow_up_at <= datetime.now(timezone.utc))
    conds = []
    if q:
        conds.append({"field": "search", "value": q})
    if qualification:
        conds.append({"field": "qualification", "value": qualification})
    if passing_year:
        conds.append({"field": "passing_year", "value": passing_year})
    if conds:
        query = query.where(build_condition(user.tenant_id, {"op": "and", "conditions": conds}))
    return query


@router.get("")
def list_leads(course_id: list[int] | None = Query(None), status: list[str] | None = Query(None),
               assigned_employee_id: list[int] | None = Query(None), unassigned: bool = False,
               q: str | None = None, qualification: list[str] | None = Query(None),
               passing_year: list[str] | None = Query(None), follow_up_due: bool = False,
               page: int = 1, page_size: int = 50, user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    """Employees automatically see only their own leads."""
    query = _lead_query(user, course_id, status, assigned_employee_id, unassigned, q, qualification,
                        passing_year, follow_up_due)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    off, lim = paginate(page, page_size)
    rows = db.scalars(query.options(selectinload(CourseLead.student), selectinload(CourseLead.course),
                                    selectinload(CourseLead.assigned_employee))
                      .order_by(CourseLead.id.desc()).offset(off).limit(lim)).all()
    return {"total": total, "page": page, "page_size": lim, "items": [ser.lead(l) for l in rows]}


@router.get("/ids")
def lead_ids(course_id: list[int] | None = Query(None), status: list[str] | None = Query(None),
             unassigned: bool = False, q: str | None = None, qualification: list[str] | None = Query(None),
             passing_year: list[str] | None = Query(None), user: User = Depends(require_manager),
             db: Session = Depends(get_db)):
    query = _lead_query(user, course_id, status, None, unassigned, q, qualification, passing_year, False)
    ids = list(db.scalars(query.with_only_columns(CourseLead.id).order_by(CourseLead.id)).all())
    return {"total": len(ids), "ids": ids}


@router.get("/export")
def export_leads(course_id: list[int] | None = Query(None), status: list[str] | None = Query(None),
                 assigned_employee_id: list[int] | None = Query(None),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Export leads to Excel. Employees can export only their own leads, and only if permitted."""
    if user.role == "employee" and not get_tenant_settings(db, user.tenant_id).get("employees_can_export"):
        raise HTTPException(403, "Export is disabled for employees")
    query = _lead_query(user, course_id, status, assigned_employee_id, False, None, None, None, False)
    leads = db.scalars(query.options(selectinload(CourseLead.student), selectinload(CourseLead.course),
                                     selectinload(CourseLead.assigned_employee)).order_by(CourseLead.id)).all()
    sheets: OrderedDict = OrderedDict()
    for l in leads:
        sheets.setdefault(l.course.name, []).append(l)
    if not sheets:
        sheets["Leads"] = []
    audit(db, user, "leads.export", details={"count": len(leads)})
    db.commit()
    name = safe_filename(user.full_name, "Leads") + ".xlsx"
    return Response(leads_workbook(sheets, lead_extras(db, [l.id for l in leads])),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/excel-update")
def excel_update(request: Request, file: UploadFile = File(...), apply: bool = False,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Upload an edited leads Excel. apply=false -> preview of changes only; apply=true -> save them.
    Sales employees can only change leads assigned to them."""
    from ..services.importer import store_upload
    from ..services.lead_excel import process
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "Upload the Excel file (.xlsx) you received or exported")
    path = store_upload(user.tenant_id, file.filename, file.file)  # kept as a record of what was uploaded
    try:
        res = process(db, user, path, apply)
    except Exception as e:  # corrupt / not an Excel file
        db.rollback()
        raise HTTPException(400, f"Could not read this Excel file: {e}")
    if apply:
        audit(db, user, "leads.excel_update", details={"file": file.filename, "leads_changed": res["updated_leads"],
                                                       "changes": len(res["changes"]), "errors": len(res["errors"])},
              request=request)
        db.commit()
    return res


@router.get("/statuses")
def statuses():
    return [{"value": k, "label": v} for k, v in LEAD_STATUS_LABELS.items()]


@router.get("/{lead_id}")
def get_lead(lead_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead = get_lead_or_404(db, user, lead_id)
    d = ser.lead(lead)
    d["status_history"] = [{"old": h.old_status, "new": h.new_status, "source": h.source, "note": h.note,
                            "changed_by": h.changed_by, "at": ser.iso(h.created_at)} for h in db.scalars(
        select(LeadStatusHistory).where(LeadStatusHistory.lead_id == lead.id).order_by(LeadStatusHistory.created_at))]
    d["communications"] = [{"id": c.id, "channel": c.channel, "direction": c.direction, "subject": c.subject,
                            "content": c.content, "outcome": c.outcome, "simulated": c.simulated,
                            "at": ser.iso(c.created_at)} for c in db.scalars(
        select(CommunicationLog).where(CommunicationLog.lead_id == lead.id).order_by(CommunicationLog.created_at.desc()))]
    d["follow_ups"] = [{"id": f.id, "due_at": ser.iso(f.due_at), "status": f.status, "notes": f.notes,
                        "source": f.source, "channel": f.channel} for f in db.scalars(
        select(FollowUp).where(FollowUp.lead_id == lead.id).order_by(FollowUp.due_at.desc()))]
    if user.role != "employee":
        d["assignment_history"] = [
            {"action": h.action, "from_employee_id": h.from_employee_id, "to_employee_id": h.to_employee_id,
             "reason": h.reason, "at": ser.iso(h.created_at), "by": h.performed_by}
            for h in db.scalars(select(LeadAssignmentHistory).where(LeadAssignmentHistory.lead_id == lead.id)
                                .order_by(LeadAssignmentHistory.created_at))]
        d["assignments"] = [{"employee_id": a.employee_id, "employee_name": a.employee.full_name,
                             "is_active": a.is_active, "assigned_at": ser.iso(a.assigned_at),
                             "ended_at": ser.iso(a.ended_at), "end_reason": a.end_reason, "method": a.method}
                            for a in db.scalars(select(LeadAssignment).where(LeadAssignment.lead_id == lead.id)
                                                .order_by(LeadAssignment.assigned_at))]
    return d


class LeadUpdateIn(BaseModel):
    status: str | None = None
    interest_level: str | None = None
    note: str | None = None
    next_follow_up_at: datetime | None = None


@router.patch("/{lead_id}")
def update_lead(lead_id: int, body: LeadUpdateIn, request: Request, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    """Status/interest updates. Ownership can NOT be changed here (see /api/assignments/reassign)."""
    lead = get_lead_or_404(db, user, lead_id)
    if body.status:
        try:
            change_status(db, lead, body.status, user.id, note=body.note)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if body.interest_level is not None:
        if body.interest_level not in ("hot", "warm", "cold", ""):
            raise HTTPException(400, "interest_level must be hot, warm or cold")
        lead.interest_level = body.interest_level or None
    if body.next_follow_up_at:
        lead.next_follow_up_at = body.next_follow_up_at
        db.add(FollowUp(tenant_id=lead.tenant_id, lead_id=lead.id, employee_id=lead.assigned_employee_id,
                        due_at=body.next_follow_up_at, notes=body.note, created_by=user.id))
    if body.note and not body.status:
        db.add(CommunicationLog(tenant_id=lead.tenant_id, student_id=lead.student_id, lead_id=lead.id,
                                employee_id=user.employee_id, user_id=user.id, channel="note", content=body.note))
    audit(db, user, "lead.update", "lead", lead.id, body.model_dump(mode="json", exclude_none=True), request)
    db.commit()
    db.refresh(lead)
    return ser.lead(lead)


class ActivityIn(BaseModel):
    channel: str  # note | call | meeting | email | whatsapp
    content: str | None = None
    subject: str | None = None
    outcome: str | None = None
    direction: str | None = "outbound"


@router.post("/{lead_id}/activities")
def add_activity(lead_id: int, body: ActivityIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Record a note, call or conversation."""
    lead = get_lead_or_404(db, user, lead_id)
    if body.channel not in ("note", "call", "meeting", "email", "whatsapp"):
        raise HTTPException(400, "Invalid channel")
    log = CommunicationLog(tenant_id=lead.tenant_id, student_id=lead.student_id, lead_id=lead.id,
                           employee_id=user.employee_id, user_id=user.id, channel=body.channel,
                           direction=body.direction, subject=body.subject, content=body.content, outcome=body.outcome)
    db.add(log)
    if body.channel in ("call", "meeting", "email", "whatsapp"):
        lead.last_contacted_at = datetime.now(timezone.utc)
        if lead.status in ("new", "not_contacted"):
            change_status(db, lead, "contacted", user.id, note=f"{body.channel} logged")
    db.commit()
    return {"id": log.id}


class MessageIn(BaseModel):
    channel: str  # email | whatsapp
    subject: str | None = None
    body: str | None = None
    whatsapp_template: str | None = None
    whatsapp_params: list[str] = []
    whatsapp_language: str = "en"


@router.post("/{lead_id}/send")
def send_message(lead_id: int, body: MessageIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Send an individual email / WhatsApp template to a lead the user is authorized for (consent enforced)."""
    lead = get_lead_or_404(db, user, lead_id)
    st = lead.student
    if body.channel == "email":
        if not (st.email and st.email_valid and st.email_opt_in):
            raise HTTPException(400, "Candidate has no valid email or has opted out")
        if not (body.subject and body.body):
            raise HTTPException(400, "Subject and body are required")
        # tracked email: unique tracking id, Gmail ids, open/click/reply/bounce history on the student
        try:
            m = email_tracking.tracked_send(db, student=st, subject=body.subject, body=body.body, user_id=user.id,
                                            employee_id=user.employee_id, lead=lead)
        except email_tracking.EmailError as e:
            raise HTTPException(400, str(e))
        status, err = m.send_status, m.error
        if status in ("sent", "simulated"):
            lead.last_contacted_at = datetime.now(timezone.utc)
            if lead.status in ("new", "not_contacted"):
                change_status(db, lead, "contacted", user.id, note="email sent")
        db.commit()
        return {"status": status, "error": err, "simulated": status == "simulated", "email_id": m.id}
    elif body.channel == "whatsapp":
        if not (st.mobile and st.mobile_valid and st.whatsapp_opt_in):
            raise HTTPException(400, "Candidate has no WhatsApp opt-in or valid number")
        if not body.whatsapp_template:
            raise HTTPException(400, "An approved template name is required")
        try:
            validate_whatsapp_template(db, lead.tenant_id, body.whatsapp_template, body.whatsapp_language,
                                       body.whatsapp_params)
        except ValueError as e:
            raise HTTPException(400, str(e))
        res = whatsapp.send_template(st.mobile, body.whatsapp_template, body.whatsapp_language, body.whatsapp_params)
        status, err = res.status, res.error
        content = f"Template {body.whatsapp_template} {body.whatsapp_params}"
    else:
        raise HTTPException(400, "channel must be email or whatsapp")
    db.add(CommunicationLog(tenant_id=lead.tenant_id, student_id=st.id, lead_id=lead.id, employee_id=user.employee_id,
                            user_id=user.id, channel=body.channel, direction="outbound", subject=body.subject,
                            content=content, outcome=status, simulated=status == "simulated"))
    if status in ("sent", "simulated"):
        lead.last_contacted_at = datetime.now(timezone.utc)
        if lead.status in ("new", "not_contacted"):
            change_status(db, lead, "contacted", user.id, note=f"{body.channel} sent")
    db.commit()
    return {"status": status, "error": err, "simulated": status == "simulated"}
