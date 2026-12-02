"""Course Outreach: pick course + students -> leads, assignment, Mergo email file, WhatsApp, in one launch."""
import math

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..db import get_db
from ..deps import get_owned
from ..models import Campaign, Course, Outreach, User
from ..security import audit, require_manager
from ..services import assignment as engine
from ..services import campaigns as camp
from ..services import outreach as svc
from ..services.email_provider import send_email
from ..services.segmentation import FilterError
from ..services.tenant_settings import get_tenant_settings

router = APIRouter(prefix="/api", tags=["course outreach"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class AssignIn(BaseModel):
    employee_ids: list[int] = []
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
    if o.whatsapp_campaign_id or (o.email_campaign_id and db.get(Campaign, o.email_campaign_id).delivery == "platform"):
        process_campaign_queue.delay(user.tenant_id)
    return _outreach(db, o)


def _outreach(db: Session, o: Outreach) -> dict:
    course = db.get(Course, o.course_id)
    d = {"id": o.id, "name": o.name, "course_id": o.course_id, "course_name": course.name if course else None,
         "filters": o.filters, "excluded_count": len(o.excluded_student_ids or []), "student_count": o.student_count,
         "assignment_batch_id": o.assignment_batch_id, "email_campaign_id": o.email_campaign_id,
         "whatsapp_campaign_id": o.whatsapp_campaign_id, "summary": o.summary, "created_at": ser.iso(o.created_at)}
    for key, cid in (("email_campaign", o.email_campaign_id), ("whatsapp_campaign", o.whatsapp_campaign_id)):
        if cid:
            c = db.get(Campaign, cid)
            d[key] = {"id": c.id, "status": c.status, "delivery": c.delivery, "stats": camp.campaign_stats(db, c.id)}
            if c.delivery == "mergo":
                n = d[key]["stats"].get("exported", 0) + d[key]["stats"].get("sent", 0)
                size = int(get_tenant_settings(db, o.tenant_id)["mergo_batch_size"])
                d[key]["mergo_files"] = math.ceil(n / size) if n else 0
                d[key]["mergo_batch_size"] = size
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
