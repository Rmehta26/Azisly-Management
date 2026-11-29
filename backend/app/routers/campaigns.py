from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..db import get_db
from ..deps import get_owned, paginate
from ..models import Campaign, CampaignRecipient, Course, Job, Student, StudentSegment, User
from ..security import audit, require_manager
from ..services import campaigns as svc
from ..services.segmentation import FilterError, build_condition

router = APIRouter(prefix="/api", tags=["campaigns & segments"])


# --------------------------------------------------------------------------- segments
class SegmentIn(BaseModel):
    name: str
    description: str | None = None
    filters: dict


@router.get("/segments")
def list_segments(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    segs = db.scalars(select(StudentSegment).where(StudentSegment.tenant_id == user.tenant_id)
                      .order_by(StudentSegment.id.desc())).all()
    return [{"id": s.id, "name": s.name, "description": s.description, "filters": s.filters,
             "created_at": ser.iso(s.created_at)} for s in segs]


@router.post("/segments")
def create_segment(body: SegmentIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    try:
        build_condition(user.tenant_id, body.filters)
    except (FilterError, ValueError) as e:
        raise HTTPException(400, str(e))
    s = StudentSegment(tenant_id=user.tenant_id, name=body.name, description=body.description,
                       filters=body.filters, created_by=user.id)
    db.add(s)
    db.commit()
    return {"id": s.id, "name": s.name, "filters": s.filters}


@router.put("/segments/{sid}")
def update_segment(sid: int, body: SegmentIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    s = get_owned(db, StudentSegment, sid, user)
    try:
        build_condition(user.tenant_id, body.filters)
    except (FilterError, ValueError) as e:
        raise HTTPException(400, str(e))
    s.name, s.description, s.filters = body.name, body.description, body.filters
    db.commit()
    return {"id": s.id, "name": s.name, "filters": s.filters}


@router.delete("/segments/{sid}")
def delete_segment(sid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    s = get_owned(db, StudentSegment, sid, user)
    if db.scalar(select(Campaign.id).where(Campaign.segment_id == s.id).limit(1)):
        raise HTTPException(400, "Segment is used by a campaign")
    db.delete(s)
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------- campaigns
class CampaignIn(BaseModel):
    name: str
    channel: str  # email | whatsapp
    campaign_type: str = "course"  # course | job
    course_id: int | None = None
    job_id: int | None = None
    segment_id: int | None = None
    filters: dict = {}
    subject: str | None = None
    body: str | None = None
    whatsapp_template: str | None = None
    whatsapp_language: str = "en"
    whatsapp_params: list[str] = []
    scheduled_at: datetime | None = None


def _validate(db: Session, user: User, body: CampaignIn) -> None:
    if body.channel not in ("email", "whatsapp"):
        raise HTTPException(400, "channel must be email or whatsapp")
    if body.campaign_type not in ("course", "job"):
        raise HTTPException(400, "campaign_type must be course or job")
    if body.campaign_type == "course" and not body.course_id:
        raise HTTPException(400, "Course campaigns require course_id")
    if body.campaign_type == "job" and not body.job_id:
        raise HTTPException(400, "Job campaigns require job_id")
    if body.course_id:
        get_owned(db, Course, body.course_id, user)
    if body.job_id:
        get_owned(db, Job, body.job_id, user)
    if body.segment_id:
        get_owned(db, StudentSegment, body.segment_id, user)
    if body.channel == "whatsapp":
        from ..services.tenant_settings import get_tenant_settings
        templates = get_tenant_settings(db, user.tenant_id)["whatsapp_templates"]
        if templates:  # once templates are registered, only approved ones may be used
            match = next((t for t in templates if t["name"] == body.whatsapp_template
                          and t["language"] == body.whatsapp_language), None)
            if not match:
                raise HTTPException(400, f"'{body.whatsapp_template}' ({body.whatsapp_language}) is not in the approved "
                                         "WhatsApp template list (Settings).")
            if len(body.whatsapp_params) != match["params"]:
                raise HTTPException(400, f"Template '{match['name']}' needs exactly {match['params']} parameters, "
                                         f"got {len(body.whatsapp_params)}.")
    try:
        build_condition(user.tenant_id, body.filters)
    except (FilterError, ValueError) as e:
        raise HTTPException(400, str(e))


@router.get("/campaigns")
def list_campaigns(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    rows = db.scalars(select(Campaign).where(Campaign.tenant_id == user.tenant_id).order_by(Campaign.id.desc())).all()
    return [ser.campaign(c, svc.campaign_stats(db, c.id)) for c in rows]


@router.post("/campaigns")
def create_campaign(body: CampaignIn, request: Request, user: User = Depends(require_manager),
                    db: Session = Depends(get_db)):
    _validate(db, user, body)
    c = Campaign(tenant_id=user.tenant_id, created_by=user.id, **body.model_dump())
    db.add(c)
    audit(db, user, "campaign.create", "campaign", None, {"name": body.name}, request)
    db.commit()
    return ser.campaign(c, {})


@router.get("/campaigns/placeholders")
def placeholders():
    return svc.SUPPORTED_PLACEHOLDERS


@router.get("/campaigns/{cid}")
def get_campaign(cid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    c = get_owned(db, Campaign, cid, user)
    return ser.campaign(c, svc.campaign_stats(db, c.id))


@router.put("/campaigns/{cid}")
def update_campaign(cid: int, body: CampaignIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    c = get_owned(db, Campaign, cid, user)
    if c.status != "draft":
        raise HTTPException(400, "Only draft campaigns can be edited")
    _validate(db, user, body)
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    db.commit()
    return ser.campaign(c, {})


@router.post("/campaigns/{cid}/preview")
def preview_campaign(cid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    c = get_owned(db, Campaign, cid, user)
    result = svc.preview(db, c)
    if result["sample"]:
        st = db.get(Student, result["sample"][0]["id"])
        ctx = svc.context_for(c, st, db.get(Course, c.course_id) if c.course_id else None,
                              db.get(Job, c.job_id) if c.job_id else None)
        result["rendered_example"] = {"subject": svc.render(c.subject, ctx), "body": svc.render(c.body, ctx)}
    return result


class LaunchIn(BaseModel):
    student_ids: list[int] | None = None  # optional explicit recipient selection from the preview


@router.post("/campaigns/{cid}/launch")
def launch(cid: int, body: LaunchIn, request: Request, user: User = Depends(require_manager),
           db: Session = Depends(get_db)):
    c = get_owned(db, Campaign, cid, user)
    try:
        res = svc.launch(db, c, body.student_ids)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit(db, user, "campaign.launch", "campaign", c.id, res, request)
    db.commit()
    from ..worker import process_campaign_queue
    process_campaign_queue.delay(user.tenant_id)
    db.refresh(c)
    return {**ser.campaign(c, svc.campaign_stats(db, c.id)), "launch": res}


@router.post("/campaigns/{cid}/pause")
def pause(cid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    c = get_owned(db, Campaign, cid, user)
    if c.status not in ("running", "scheduled"):
        raise HTTPException(400, "Only running or scheduled campaigns can be paused")
    c.status = "paused"
    db.commit()
    return ser.campaign(c)


@router.post("/campaigns/{cid}/resume")
def resume(cid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    c = get_owned(db, Campaign, cid, user)
    if c.status != "paused":
        raise HTTPException(400, "Campaign is not paused")
    c.status = "running"
    db.commit()
    return ser.campaign(c)


@router.post("/campaigns/{cid}/cancel")
def cancel(cid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    c = get_owned(db, Campaign, cid, user)
    if c.status in ("completed", "cancelled"):
        raise HTTPException(400, "Campaign already finished")
    c.status = "cancelled"
    db.query(CampaignRecipient).filter(CampaignRecipient.campaign_id == c.id, CampaignRecipient.status == "queued") \
        .update({"status": "skipped", "skip_reason": "campaign_cancelled"})
    db.commit()
    return ser.campaign(c)


@router.post("/campaigns/process-queue")
def process_queue_now(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Run the sending queue immediately (normally run every 5 minutes by Celery beat)."""
    return svc.process_queue(db, user.tenant_id)


@router.get("/campaigns/{cid}/recipients")
def recipients(cid: int, status: str | None = None, page: int = 1, page_size: int = 50,
               user: User = Depends(require_manager), db: Session = Depends(get_db)):
    c = get_owned(db, Campaign, cid, user)
    q = select(CampaignRecipient, Student).join(Student, Student.id == CampaignRecipient.student_id) \
        .where(CampaignRecipient.campaign_id == c.id)
    if status:
        q = q.where(CampaignRecipient.status == status)
    off, lim = paginate(page, page_size)
    rows = db.execute(q.order_by(CampaignRecipient.id).offset(off).limit(lim)).all()
    return [{"id": r.id, "student_id": s.id, "student_name": s.full_name, "email": s.email, "mobile": s.mobile,
             "status": r.status, "skip_reason": r.skip_reason, "send_date": ser.iso(r.send_date),
             "sent_at": ser.iso(r.sent_at), "error": r.error} for r, s in rows]


@router.get("/campaigns/quota/today")
def quota(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    from ..services.tenant_settings import effective_daily_email_limit, get_tenant_settings
    s = get_tenant_settings(db, user.tenant_id)
    today = date.today()
    return {"email": {"limit": effective_daily_email_limit(s), "used": svc.sent_today(db, user.tenant_id, "email", today)},
            "whatsapp": {"limit": int(s["whatsapp_daily_limit"]),
                         "used": svc.sent_today(db, user.tenant_id, "whatsapp", today)}}
