from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .. import serializers as ser
from ..db import get_db
from ..deps import get_student_or_404, paginate
from ..models import (
    CommunicationLog, ConsentRecord, CourseLead, EmailEvent, Student, User, WhatsAppEvent,
)
from ..security import audit, get_current_user, require_admin, require_manager
from ..services.erasure import erase_student
from ..services.excel_export import table_workbook
from ..services.normalize import extract_passing_year, normalize_email, normalize_phone, normalize_qualification
from ..services.segmentation import FilterError, simple_filters_to_spec, student_query

router = APIRouter(prefix="/api/students", tags=["students"])

EDITABLE = {"full_name", "email", "mobile", "qualification", "college", "passing_year", "location", "skills",
            "data_source", "email_opt_in", "whatsapp_opt_in", "needs_review"}


def _flat_params(q, qualification, passing_year, college, location, course_interest, lead_status,
                 assigned_employee, has_email, has_phone, year_from, year_to, needs_review, engagement):
    return simple_filters_to_spec({
        "q": q, "qualification": qualification, "passing_year": passing_year, "college": college,
        "location": location, "course_interest": course_interest, "lead_status": lead_status,
        "assigned_employee": assigned_employee, "has_email": has_email, "has_phone": has_phone,
        "year_from": year_from, "year_to": year_to, "needs_review": needs_review, "engagement": engagement,
    })


def _filter_dep(q: str | None = None, qualification: list[str] | None = Query(None),
                passing_year: list[str] | None = Query(None), college: str | None = None,
                location: str | None = None, course_interest: list[str] | None = Query(None),
                lead_status: list[str] | None = Query(None), assigned_employee: list[str] | None = Query(None),
                has_email: bool | None = None, has_phone: bool | None = None, year_from: int | None = None,
                year_to: int | None = None, needs_review: bool | None = None,
                engagement: list[str] | None = Query(None)) -> dict:
    return _flat_params(q, qualification, passing_year, college, location, course_interest, lead_status,
                        assigned_employee, has_email, has_phone, year_from, year_to, needs_review, engagement)


def _list(db: Session, user: User, spec: dict, page: int, page_size: int):
    try:
        base = student_query(user.tenant_id, spec)
    except FilterError as e:
        raise HTTPException(400, str(e))
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    off, lim = paginate(page, page_size)
    rows = db.scalars(base.options(selectinload(Student.leads).selectinload(CourseLead.course),
                                   selectinload(Student.leads).selectinload(CourseLead.assigned_employee))
                      .order_by(Student.id.desc()).offset(off).limit(lim)).all()
    return {"total": total, "page": page, "page_size": lim, "items": [ser.student(s, leads=True) for s in rows]}


@router.get("")
def list_students(spec: dict = Depends(_filter_dep), page: int = 1, page_size: int = 50,
                  user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return _list(db, user, spec, page, page_size)


class SearchIn(BaseModel):
    filters: dict = {}
    page: int = 1
    page_size: int = 50


@router.post("/search")
def search_students(body: SearchIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Advanced AND/OR filter search (see services/segmentation.py for the filter format)."""
    return _list(db, user, body.filters, body.page, body.page_size)


@router.post("/search/ids")
def search_ids(body: SearchIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    q = student_query(user.tenant_id, body.filters).with_only_columns(Student.id).order_by(Student.id)
    ids = list(db.scalars(q).all())
    return {"total": len(ids), "ids": ids}


def _export(db: Session, user: User, spec: dict) -> Response:
    rows = db.scalars(student_query(user.tenant_id, spec).options(
        selectinload(Student.leads).selectinload(CourseLead.course),
        selectinload(Student.leads).selectinload(CourseLead.assigned_employee)).order_by(Student.id)).all()
    cols = ["Candidate ID", "Full Name", "Email", "Mobile", "Academic Qualification", "Qualification (raw)",
            "Passing Batch", "College", "Location", "Skills", "Data Source", "Azisly.ai Course Interests",
            "Lead Statuses", "Assigned Employees", "Email Opt-in", "WhatsApp Opt-in", "Date Added"]
    data = [[s.student_code, s.full_name, s.email or "", s.mobile or "", s.qualification, s.qualification_raw or "",
             s.passing_year or "Unknown", s.college or "", s.location or "", s.skills or "", s.data_source or "",
             ", ".join(l.course.name for l in s.leads), ", ".join(f"{l.course.name}: {l.status}" for l in s.leads),
             ", ".join(sorted({l.assigned_employee.full_name for l in s.leads if l.assigned_employee})),
             "Yes" if s.email_opt_in else "No", "Yes" if s.whatsapp_opt_in else "No",
             s.created_at.strftime("%Y-%m-%d") if s.created_at else ""] for s in rows]
    audit(db, user, "students.export", details={"count": len(rows), "filters": spec})
    db.commit()
    return Response(table_workbook("Candidates", cols, data),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="Azisly_Candidates.xlsx"'})


@router.get("/export")
def export_students(spec: dict = Depends(_filter_dep), user: User = Depends(require_manager),
                    db: Session = Depends(get_db)):
    return _export(db, user, spec)


@router.post("/export")
def export_students_advanced(body: SearchIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return _export(db, user, body.filters)


@router.get("/duplicates")
def duplicates(user: User = Depends(require_manager), db: Session = Depends(get_db), limit: int = 200):
    """Groups of students sharing the same mobile number (emails are unique per tenant by constraint)."""
    dup_mobiles = db.execute(select(Student.mobile, func.count()).where(
        Student.tenant_id == user.tenant_id, Student.mobile.is_not(None)).group_by(Student.mobile)
        .having(func.count() > 1).limit(limit)).all()
    groups = []
    for mobile, n in dup_mobiles:
        sts = db.scalars(select(Student).where(Student.tenant_id == user.tenant_id, Student.mobile == mobile)).all()
        groups.append({"key": mobile, "type": "mobile", "count": n, "students": [ser.student(s) for s in sts]})
    return {"groups": groups}


@router.get("/facets")
def facets(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    t = user.tenant_id
    return {
        "qualifications": dict(db.execute(select(Student.qualification, func.count()).where(Student.tenant_id == t)
                                          .group_by(Student.qualification)).all()),
        "passing_years": {str(k or "Unknown"): v for k, v in db.execute(
            select(Student.passing_year, func.count()).where(Student.tenant_id == t)
            .group_by(Student.passing_year).order_by(Student.passing_year)).all()},
        "top_colleges": [c for c, _ in db.execute(select(Student.college, func.count()).where(
            Student.tenant_id == t, Student.college.is_not(None)).group_by(Student.college)
            .order_by(func.count().desc()).limit(100)).all()],
        "top_locations": [c for c, _ in db.execute(select(Student.location, func.count()).where(
            Student.tenant_id == t, Student.location.is_not(None)).group_by(Student.location)
            .order_by(func.count().desc()).limit(100)).all()],
    }


@router.get("/{student_id}")
def get_student(student_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    st = get_student_or_404(db, user, student_id)
    leads = st.leads
    if user.role == "employee":
        leads = [l for l in leads if l.assigned_employee_id == user.employee_id]
    lead_ids = [l.id for l in leads]
    comms_q = select(CommunicationLog).where(CommunicationLog.student_id == st.id).order_by(CommunicationLog.created_at.desc())
    if user.role == "employee":
        comms_q = comms_q.where((CommunicationLog.lead_id.in_(lead_ids)) | (CommunicationLog.lead_id.is_(None)))
    comms = db.scalars(comms_q.limit(200)).all()
    d = ser.student(st)
    d["leads"] = [ser.lead(l, with_student=False) for l in leads]
    d["communications"] = [{"id": c.id, "lead_id": c.lead_id, "channel": c.channel, "direction": c.direction,
                            "subject": c.subject, "content": c.content, "outcome": c.outcome,
                            "simulated": c.simulated, "created_at": ser.iso(c.created_at)} for c in comms]
    d["email_events"] = [{"event": e.event_type, "source": e.source, "campaign": e.external_campaign,
                          "at": ser.iso(e.occurred_at)} for e in db.scalars(
        select(EmailEvent).where(EmailEvent.student_id == st.id).order_by(EmailEvent.occurred_at.desc()).limit(100))]
    d["whatsapp_events"] = [{"event": e.event_type, "direction": e.direction, "text": e.text, "simulated": e.simulated,
                             "at": ser.iso(e.occurred_at)} for e in db.scalars(
        select(WhatsAppEvent).where(WhatsAppEvent.student_id == st.id).order_by(WhatsAppEvent.occurred_at.desc()).limit(100))]
    d["consents"] = [{"channel": c.channel, "status": c.status, "source": c.source, "at": ser.iso(c.created_at)}
                     for c in db.scalars(select(ConsentRecord).where(ConsentRecord.student_id == st.id)
                                         .order_by(ConsentRecord.created_at.desc()))]
    return d


def _apply(st: Student, data: dict) -> None:
    for k, v in data.items():
        if k not in EDITABLE:
            continue
        if k == "email":
            st.email, st.email_valid = normalize_email(v)
        elif k == "mobile":
            st.mobile, st.mobile_valid = normalize_phone(v)
        elif k == "qualification":
            st.qualification_raw = v
            st.qualification = normalize_qualification(v)
        elif k == "passing_year":
            st.passing_year_raw = str(v) if v is not None else None
            st.passing_year = extract_passing_year(v)
        else:
            setattr(st, k, v)


class StudentIn(BaseModel):
    full_name: str
    email: str | None = None
    mobile: str | None = None
    qualification: str | None = None
    college: str | None = None
    passing_year: str | int | None = None
    location: str | None = None
    skills: str | None = None
    data_source: str | None = "manual"
    email_opt_in: bool = True
    whatsapp_opt_in: bool = False


@router.post("")
def create_student(body: StudentIn, request: Request, user: User = Depends(require_manager),
                   db: Session = Depends(get_db)):
    st = Student(tenant_id=user.tenant_id, full_name=body.full_name.strip())
    _apply(st, body.model_dump(exclude={"full_name"}))
    db.add(st)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A candidate with this email already exists")
    for ch in ("email", "whatsapp"):
        db.add(ConsentRecord(tenant_id=user.tenant_id, student_id=st.id, channel=ch,
                             status="opt_in" if getattr(st, f"{ch}_opt_in") else "opt_out", source="admin",
                             recorded_by=user.id))
    audit(db, user, "student.create", "student", st.id, request=request)
    db.commit()
    return ser.student(st)


@router.patch("/{student_id}")
def update_student(student_id: int, body: dict, request: Request, user: User = Depends(require_manager),
                   db: Session = Depends(get_db)):
    st = get_student_or_404(db, user, student_id)
    before = {k: getattr(st, k) for k in ("email_opt_in", "whatsapp_opt_in")}
    _apply(st, body)
    for ch in ("email", "whatsapp"):
        if getattr(st, f"{ch}_opt_in") != before[f"{ch}_opt_in"]:
            db.add(ConsentRecord(tenant_id=user.tenant_id, student_id=st.id, channel=ch,
                                 status="opt_in" if getattr(st, f"{ch}_opt_in") else "opt_out",
                                 source="admin", recorded_by=user.id))
    try:
        audit(db, user, "student.update", "student", st.id, details={"fields": list(body)}, request=request)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Another candidate already uses this email")
    return ser.student(st)


class EraseIn(BaseModel):
    reason: str
    confirm_name: str  # must match the student's current full name, to prevent accidental erasure


@router.post("/{student_id}/erase")
def erase(student_id: int, body: EraseIn, request: Request, user: User = Depends(require_admin),
          db: Session = Depends(get_db)):
    """DPDP right to erasure. Irreversible: removes the student's personal data everywhere, keeps anonymous stats."""
    st = get_student_or_404(db, user, student_id)
    if not body.reason.strip():
        raise HTTPException(400, "A reason is required")
    if body.confirm_name.strip() != st.full_name.strip():
        raise HTTPException(400, "Confirmation name does not match the candidate's name")
    try:
        report = erase_student(db, st, body.reason.strip(), user.id)
    except ValueError as e:
        raise HTTPException(409, str(e))
    audit(db, user, "student.erase", "student", st.id, {"reason": body.reason.strip(), **{k: v for k, v in report.items() if k != "note"}}, request)
    db.commit()
    return report


class BulkUpdateIn(BaseModel):
    student_ids: list[int] | None = None
    filters: dict | None = None
    updates: dict


@router.post("/bulk-update")
def bulk_update(body: BulkUpdateIn, request: Request, user: User = Depends(require_manager),
                db: Session = Depends(get_db)):
    allowed = {"qualification", "college", "passing_year", "location", "data_source", "email_opt_in",
               "whatsapp_opt_in", "needs_review", "skills"}
    bad = set(body.updates) - allowed
    if bad:
        raise HTTPException(400, f"Fields not allowed in bulk update: {sorted(bad)}")
    if body.student_ids is None and body.filters is None:
        raise HTTPException(400, "Provide student_ids or filters")
    q = student_query(user.tenant_id, body.filters or {})
    if body.student_ids is not None:
        q = q.where(Student.id.in_(body.student_ids))
    sts = db.scalars(q).all()
    for st in sts:
        before = {k: getattr(st, k) for k in ("email_opt_in", "whatsapp_opt_in")}
        _apply(st, body.updates)
        for ch in ("email", "whatsapp"):
            if f"{ch}_opt_in" in body.updates and getattr(st, f"{ch}_opt_in") != before[f"{ch}_opt_in"]:
                db.add(ConsentRecord(tenant_id=user.tenant_id, student_id=st.id, channel=ch,
                                     status="opt_in" if getattr(st, f"{ch}_opt_in") else "opt_out",
                                     source="admin_bulk", recorded_by=user.id))
    audit(db, user, "students.bulk_update", details={"count": len(sts), "updates": body.updates}, request=request)
    db.commit()
    return {"updated": len(sts)}
