"""Course Outreach: pick course + students -> leads, assignment, Mergo email file, WhatsApp, in one launch."""
import math

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..db import get_db
from ..deps import get_owned
from ..models import Campaign, Course, CourseLead, Employee, Outreach, User
from ..security import audit, require_manager
from ..services import assignment as engine
from ..services import campaigns as camp
from ..services import engagement, gmail, mergo_google
from ..services import mergo_sheets as sheets
from ..services import outreach as svc
from ..services.email_provider import send_email
from ..services.segmentation import FilterError
from ..services.tenant_settings import get_tenant_settings

router = APIRouter(prefix="/api", tags=["course outreach"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class AssignIn(BaseModel):
    employee_ids: list[int] = []
    # "engaged" (default): assign only when the student opens / clicks / replies to the Mergo email.
    # "now": split immediately (method/custom_counts apply).
    when: str = "engaged"
    method: str = "equal"
    custom_counts: dict[int, int] | None = None


class EmailIn(BaseModel):
    delivery: str = "mergo"  # mergo | platform | none
    subject: str | None = None
    body: str | None = None


class WhatsAppIn(BaseModel):
    enabled: bool = False
    template: str | None = None
    language: str = "en"
    params: list[str] = []


class OutreachIn(BaseModel):
    name: str | None = None
    course_id: int
    filters: dict = {}
    excluded_student_ids: list[int] = []
    assign: AssignIn | None = None
    email: EmailIn | None = None
    whatsapp: WhatsAppIn | None = None


def _run(fn):
    try:
        return fn()
    except engine.AssignmentConflict as e:
        raise HTTPException(409, str(e))
    except (svc.OutreachError, engine.AssignmentError, FilterError, ValueError) as e:
        raise HTTPException(400, str(e))


@router.post("/outreach/preview")
def preview(body: OutreachIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    res = _run(lambda: svc.preview(db, user.tenant_id, body.model_dump()))
    db.rollback()
    return res


@router.post("/outreach/launch")
def launch(body: OutreachIn, request: Request, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    o = _run(lambda: svc.launch(db, user.tenant_id, user.id, body.model_dump()))
    audit(db, user, "outreach.launch", "outreach", o.id, {"course_id": o.course_id, "students": o.student_count,
                                                          **{k: v for k, v in o.summary.items() if k != "assignment_plan"}},
          request)
    db.commit()
    from ..worker import process_assignment_batch, process_campaign_queue
    if o.assignment_batch_id:
        process_assignment_batch.delay(o.assignment_batch_id)  # employee emails + Excel
    if (o.auto_assign or {}).get("active"):
        # students in this outreach who had already engaged earlier go to the team straight away
        res = engagement.assign_engaged(db, user.tenant_id, user.id)
        engagement.notify(res["batch_ids"])
    if o.whatsapp_campaign_id or (o.email_campaign_id and db.get(Campaign, o.email_campaign_id).delivery == "platform"):
        process_campaign_queue.delay(user.tenant_id)
    if o.email_campaign_id and db.get(Campaign, o.email_campaign_id).delivery == "mergo":
        # one-click Mergo: Google Sheet of recipients + Gmail draft with the brochure, ready in the Google account
        mergo_google.prepare_safely(db, o, db.get(Campaign, o.email_campaign_id))
        o = db.get(Outreach, o.id)
    return _outreach(db, o)


@router.post("/outreach/{oid}/mergo-google")
def mergo_google_prepare(oid: int, request: Request, user: User = Depends(require_manager),
                         db: Session = Depends(get_db)):
    """(Re)create the Mergo Google Sheet + Gmail draft, e.g. after reconnecting Gmail or adding a brochure."""
    o = get_owned(db, Outreach, oid, user)
    c = db.get(Campaign, o.email_campaign_id) if o.email_campaign_id else None
    if not c or c.delivery != "mergo":
        raise HTTPException(400, "This outreach has no Mergo email")
    try:
        info = mergo_google.prepare(db, o, c)
    except mergo_google.NotReady as e:
        raise HTTPException(400, str(e))
    except gmail.GmailError as e:
        raise HTTPException(502, str(e))
    audit(db, user, "mergo.google_prepare", "outreach", o.id,
          {"recipients": info["recipients"], "tabs": len(info["tabs"])}, request)
    db.commit()
    return _outreach(db, db.get(Outreach, oid))


def _outreach(db: Session, o: Outreach) -> dict:
    course = db.get(Course, o.course_id)
    d = {"id": o.id, "name": o.name, "course_id": o.course_id, "course_name": course.name if course else None,
         "filters": o.filters, "excluded_count": len(o.excluded_student_ids or []), "student_count": o.student_count,
         "assignment_batch_id": o.assignment_batch_id, "email_campaign_id": o.email_campaign_id,
         "whatsapp_campaign_id": o.whatsapp_campaign_id, "summary": o.summary, "created_at": ser.iso(o.created_at),
         "auto_assign": o.auto_assign or {}, "mergo_sheets": o.mergo_sheets or []}
    if (o.auto_assign or {}).get("employee_ids"):
        names = dict(db.execute(select(Employee.id, Employee.full_name)
                                .where(Employee.id.in_(o.auto_assign["employee_ids"]))).all())
        d["auto_assign_team"] = [names.get(e, f"#{e}") for e in o.auto_assign["employee_ids"]]
        # leads of this course handed out so far (engagement) vs still waiting for the student to engage
        base = select(func.count()).select_from(CourseLead).where(CourseLead.tenant_id == o.tenant_id,
                                                                  CourseLead.course_id == o.course_id)
        d["engagement"] = {
            "assigned": db.scalar(base.where(CourseLead.assigned_employee_id.is_not(None))) or 0,
            "waiting": db.scalar(base.where(CourseLead.assigned_employee_id.is_(None))) or 0}
    for key, cid in (("email_campaign", o.email_campaign_id), ("whatsapp_campaign", o.whatsapp_campaign_id)):
        if cid:
            c = db.get(Campaign, cid)
            d[key] = {"id": c.id, "status": c.status, "delivery": c.delivery, "stats": camp.campaign_stats(db, c.id)}
            if c.delivery == "mergo":
                n = d[key]["stats"].get("exported", 0) + d[key]["stats"].get("sent", 0)
                size = int(get_tenant_settings(db, o.tenant_id)["mergo_batch_size"])
                d[key]["mergo_files"] = math.ceil(n / size) if n else 0
                d[key]["mergo_batch_size"] = size
                from ..config import get_settings
                if not get_settings().allow_real_sending:  # test mode: one file with only the test inboxes
                    d[key]["mergo_files"] = 1 if n else 0
                    d[key]["mergo_test_only"] = True
                d[key]["google_problem"] = mergo_google.problem(db, o.tenant_id)
                d[key]["brochure"] = course.brochure_filename if course and course.brochure_path else None
    return d


@router.get("/outreach")
def list_outreach(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    rows = db.scalars(select(Outreach).where(Outreach.tenant_id == user.tenant_id).order_by(Outreach.id.desc()).limit(100))
    return [_outreach(db, o) for o in rows]


@router.get("/outreach/{oid}")
def get_outreach(oid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return _outreach(db, get_owned(db, Outreach, oid, user))


@router.get("/campaigns/{cid}/mergo-export")
def mergo_export(cid: int, part: int | None = None, user: User = Depends(require_manager),
                 db: Session = Depends(get_db)):
    """Mergo-ready recipient file. Upload to Google Drive, open as a Google Sheet, then send with Mergo."""
    c = get_owned(db, Campaign, cid, user)
    if c.delivery != "mergo":
        raise HTTPException(400, "This campaign is not a Mergo campaign")
    try:
        content, name, parts = camp.mergo_export(db, c, part)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit(db, user, "mergo.export", "campaign", c.id, {"part": part, "parts": parts})
    db.commit()
    return Response(content, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


class SheetIn(BaseModel):
    url: str


@router.post("/outreach/{oid}/mergo-sheets")
def add_sheet(oid: int, body: SheetIn, request: Request, user: User = Depends(require_manager),
              db: Session = Depends(get_db)):
    """Link the Google Sheet Mergo sends from; it is then read automatically every few minutes."""
    o = get_owned(db, Outreach, oid, user)
    try:
        sheets.parse_sheet_url(body.url)
    except sheets.SheetError as e:
        raise HTTPException(400, str(e))
    if any(s["url"] == body.url.strip() for s in o.mergo_sheets or []):
        raise HTTPException(400, "This sheet is already linked")
    o.mergo_sheets = [*(o.mergo_sheets or []), {"url": body.url.strip(), "synced_at": None, "error": None}]
    audit(db, user, "mergo.sheet_link", "outreach", o.id, {"url": body.url.strip()}, request)
    db.commit()
    res = sheets.sync_outreach(db, db.get(Outreach, oid))  # first read right away
    return {**_outreach(db, db.get(Outreach, oid)), "sync": res}


@router.delete("/outreach/{oid}/mergo-sheets")
def remove_sheet(oid: int, url: str, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    o = get_owned(db, Outreach, oid, user)
    o.mergo_sheets = [s for s in o.mergo_sheets or [] if s["url"] != url]
    audit(db, user, "mergo.sheet_unlink", "outreach", o.id, {"url": url})
    db.commit()
    return _outreach(db, o)


@router.post("/outreach/{oid}/mergo-sync")
def sync_now(oid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    o = get_owned(db, Outreach, oid, user)
    res = sheets.sync_outreach(db, o)
    return {**_outreach(db, db.get(Outreach, oid)), "sync": res}


class AutoAssignIn(BaseModel):
    employee_ids: list[int]
    active: bool = True


@router.put("/outreach/{oid}/auto-assign")
def set_auto_assign(oid: int, body: AutoAssignIn, request: Request, user: User = Depends(require_manager),
                    db: Session = Depends(get_db)):
    """Change who receives this course's engaged leads (or pause it)."""
    o = get_owned(db, Outreach, oid, user)
    if body.active and not body.employee_ids:
        raise HTTPException(400, "Choose at least one person")
    _run(lambda: engine._active_employees(db, user.tenant_id, body.employee_ids) if body.employee_ids else None)
    o.auto_assign = {"employee_ids": body.employee_ids, "active": body.active}
    audit(db, user, "outreach.auto_assign", "outreach", o.id, o.auto_assign, request)
    db.commit()
    if body.active:
        res = engagement.assign_engaged(db, user.tenant_id, user.id)
        engagement.notify(res["batch_ids"])
    return _outreach(db, db.get(Outreach, oid))


@router.get("/mergo/sync-info")
def sync_info(user: User = Depends(require_manager)):
    from ..config import get_settings
    return {"minutes": get_settings().mergo_sync_minutes, "service_account": sheets.service_account_email()}


class TestMailIn(BaseModel):
    course_id: int
    subject: str
    body: str
    filters: dict = {}
    send: bool = False


@router.post("/outreach/test-email")
def test_email(body: TestMailIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Render the sample mail for a real matching student; optionally email it to yourself."""
    res = _run(lambda: svc.test_email_preview(db, user.tenant_id, body.course_id, body.subject, body.body, body.filters))
    res["mergo_subject"] = camp.to_mergo_template(body.subject)
    res["mergo_body"] = camp.to_mergo_template(body.body)
    if body.send:
        r = send_email(user.email, "[TEST] " + res["subject"], res["body"], tenant_id=user.tenant_id)
        res["sent_to"], res["status"] = user.email, r.status
    return res
