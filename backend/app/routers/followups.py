from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..db import get_db
from ..deps import get_lead_or_404, get_owned
from ..models import CourseLead, FollowUp, FollowUpRule, Student, User
from ..security import get_current_user, require_manager
from ..services import followups as svc

router = APIRouter(prefix="/api/follow-ups", tags=["follow-ups"])


@router.get("")
def list_follow_ups(status: str = "pending", due: str | None = None, employee_id: int | None = None,
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = (select(FollowUp, CourseLead, Student).join(CourseLead, CourseLead.id == FollowUp.lead_id)
         .join(Student, Student.id == CourseLead.student_id).where(FollowUp.tenant_id == user.tenant_id))
    if user.role == "employee":
        q = q.where(CourseLead.assigned_employee_id == (user.employee_id or -1))
    elif employee_id:
        q = q.where(FollowUp.employee_id == employee_id)
    if status != "all":
        q = q.where(FollowUp.status == status)
    now = datetime.now(timezone.utc)
    if due == "overdue":
        q = q.where(FollowUp.due_at < now)
    rows = db.execute(q.order_by(FollowUp.due_at).limit(1000)).all()
    return [{"id": f.id, "lead_id": l.id, "student_id": s.id, "student_name": s.full_name, "email": s.email,
             "mobile": s.mobile, "course_id": l.course_id, "lead_status": l.status, "due_at": ser.iso(f.due_at),
             "status": f.status, "notes": f.notes, "source": f.source, "channel": f.channel,
             "employee_id": f.employee_id} for f, l, s in rows]


class FollowUpIn(BaseModel):
    lead_id: int
    due_at: datetime
    notes: str | None = None
    channel: str | None = None


@router.post("")
def create_follow_up(body: FollowUpIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead = get_lead_or_404(db, user, body.lead_id)
    f = FollowUp(tenant_id=user.tenant_id, lead_id=lead.id, employee_id=lead.assigned_employee_id,
                 due_at=body.due_at, notes=body.notes, channel=body.channel, created_by=user.id)
    lead.next_follow_up_at = body.due_at
    db.add(f)
    db.commit()
    return {"id": f.id}


class FollowUpUpdate(BaseModel):
    status: str | None = None  # done | cancelled | pending
    due_at: datetime | None = None
    notes: str | None = None


@router.patch("/{fid}")
def update_follow_up(fid: int, body: FollowUpUpdate, user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    f = get_owned(db, FollowUp, fid, user)
    get_lead_or_404(db, user, f.lead_id)  # ownership check for employees
    if body.status:
        if body.status not in ("done", "cancelled", "pending"):
            raise HTTPException(400, "Invalid status")
        f.status = body.status
        f.completed_at = datetime.now(timezone.utc) if body.status == "done" else None
    if body.due_at:
        f.due_at = body.due_at
    if body.notes is not None:
        f.notes = body.notes
    db.commit()
    return {"id": f.id, "status": f.status}


# --------------------------------------------------------------------------- rules
class RuleIn(BaseModel):
    name: str
    trigger: str
    wait_days: int = 3
    max_follow_ups: int = 2
    action: str = "create_task"
    email_subject: str | None = None
    email_body: str | None = None
    course_id: int | None = None
    is_active: bool = True
    whatsapp_template: str | None = None
    whatsapp_language: str | None = "en"
    whatsapp_params: list[str] = []


def _rule(r: FollowUpRule) -> dict:
    return {"id": r.id, "name": r.name, "trigger": r.trigger, "wait_days": r.wait_days,
            "max_follow_ups": r.max_follow_ups, "action": r.action, "email_subject": r.email_subject,
            "email_body": r.email_body, "course_id": r.course_id, "is_active": r.is_active,
            "whatsapp_template": r.whatsapp_template, "whatsapp_language": r.whatsapp_language,
            "whatsapp_params": r.whatsapp_params or []}


def _check(body: RuleIn, db: Session, user: User):
    if body.trigger not in svc.TRIGGER_RULES:
        raise HTTPException(400, f"trigger must be one of {list(svc.TRIGGER_RULES)}")
    if body.action not in svc.ACTIONS:
        raise HTTPException(400, f"action must be one of {list(svc.ACTIONS)}")
    if body.action == "send_email" and not (body.email_subject and body.email_body):
        raise HTTPException(400, "send_email rules need a subject and body")
    if body.action == "whatsapp":
        from ..services.campaigns import validate_whatsapp_template
        try:
            validate_whatsapp_template(db, user.tenant_id, body.whatsapp_template, body.whatsapp_language or "en",
                                       body.whatsapp_params)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if body.wait_days < 0 or body.max_follow_ups < 1:
        raise HTTPException(400, "wait_days >= 0 and max_follow_ups >= 1")


@router.get("/rules")
def list_rules(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return [_rule(r) for r in db.scalars(select(FollowUpRule).where(FollowUpRule.tenant_id == user.tenant_id))]


@router.post("/rules")
def create_rule(body: RuleIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    _check(body, db, user)
    r = FollowUpRule(tenant_id=user.tenant_id, **body.model_dump())
    db.add(r)
    db.commit()
    return _rule(r)


@router.put("/rules/{rid}")
def update_rule(rid: int, body: RuleIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    _check(body, db, user)
    r = get_owned(db, FollowUpRule, rid, user)
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    db.commit()
    return _rule(r)


@router.get("/rules/{rid}/eligible")
def eligible(rid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Preview which leads currently qualify for this follow-up rule."""
    r = get_owned(db, FollowUpRule, rid, user)
    items = svc.eligible_leads(db, r)
    return {"rule": _rule(r), "count": len(items), "items": items[:500]}


@router.post("/rules/{rid}/run")
def run(rid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    r = get_owned(db, FollowUpRule, rid, user)
    if r.action == "mergo_export":
        raise HTTPException(400, "This rule exports a Mergo file: use 'Download Mergo file' instead")
    res = svc.run_rule(db, r)
    res.pop("export_rows", None)
    return res


@router.post("/rules/{rid}/mergo-export")
def mergo_export(rid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Mergo-ready file of the students who currently qualify. Records the follow-up so they aren't exported twice
    within the wait period (and never more than the rule's maximum)."""
    r = get_owned(db, FollowUpRule, rid, user)
    try:
        content, name, count = svc.mergo_export_file(db, r)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Row-Count": str(count),
                             "Access-Control-Expose-Headers": "X-Row-Count, Content-Disposition"})
