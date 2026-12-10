from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import serializers as ser
from ..db import get_db
from ..models import AssignmentBatch, AssignmentNotification, User
from ..security import audit, get_current_user, require_manager
from ..services import assignment as engine
from ..services.notifications import mark_for_resend
from ..worker import process_assignment_batch, send_assignment_notification

router = APIRouter(prefix="/api/assignments", tags=["assignments"])


class AssignIn(BaseModel):
    course_id: int | None = None
    lead_ids: list[int] | None = None
    student_filters: dict | None = None
    statuses: list[str] | None = None
    max_leads: int | None = None
    employee_ids: list[int]
    method: str  # manual | round_robin | equal | custom | bulk
    custom_counts: dict[int, int] | None = None
    manual: dict[int, list[int]] | None = None
    create_missing_leads: bool = False
    expected_total: int | None = None  # total shown in preview; confirm fails if the selection changed


def _engaged_only(db: Session, user: User, body: AssignIn) -> None:
    """Company rule (Settings): bulk assignment only hands out students who engaged with the email."""
    from ..services.tenant_settings import ENGAGED_STATUSES, get_tenant_settings
    if not get_tenant_settings(db, user.tenant_id).get("assign_engaged_only"):
        return
    other = [s for s in (body.statuses or []) if s not in ENGAGED_STATUSES]
    if other:
        raise HTTPException(400, "Only candidates who opened, clicked or replied can be assigned "
                                 f"(not: {', '.join(other)}). Moving one specific lead is done under Reassign.")
    body.statuses = list(body.statuses or ENGAGED_STATUSES)
    body.create_missing_leads = False  # brand-new leads haven't engaged yet


@router.post("/preview")
def preview(body: AssignIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    if body.lead_ids is None and body.course_id is None:
        raise HTTPException(400, "Select a course or specific leads")
    _engaged_only(db, user, body)
    try:
        result = engine.preview(db, user.tenant_id, body.model_dump())
    except engine.AssignmentError as e:
        raise HTTPException(400, str(e))
    db.rollback()
    return result


@router.post("/confirm")
def confirm(body: AssignIn, request: Request, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    if body.lead_ids is None and body.course_id is None:
        raise HTTPException(400, "Select a course or specific leads")
    _engaged_only(db, user, body)
    try:
        batch = engine.confirm(db, user.tenant_id, user.id, body.model_dump())
    except engine.AssignmentConflict as e:
        raise HTTPException(409, str(e))
    except engine.AssignmentError as e:
        raise HTTPException(400, str(e))
    audit(db, user, "assignment.confirm", "assignment_batch", batch.id,
          {"method": batch.method, "total": batch.total_leads, "plan": batch.plan}, request)
    db.commit()
    process_assignment_batch.delay(batch.id)  # Excel generation + employee email notifications
    return _batch(db, batch)


class ReassignIn(BaseModel):
    lead_ids: list[int]
    to_employee_id: int | None = None  # None = unassign
    reason: str
    notify: bool = True


@router.post("/reassign")
def reassign(body: ReassignIn, request: Request, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Authorized manual reassignment. Admin/Manager only, reason mandatory, history preserved."""
    try:
        batch = engine.reassign(db, user.tenant_id, user.id, body.lead_ids, body.to_employee_id, body.reason)
    except engine.AssignmentConflict as e:
        raise HTTPException(409, str(e))
    except engine.AssignmentError as e:
        raise HTTPException(400, str(e))
    audit(db, user, "assignment.reassign", "lead", None,
          {"lead_ids": body.lead_ids[:1000], "to": body.to_employee_id, "reason": body.reason}, request)
    db.commit()
    if batch and body.notify:
        process_assignment_batch.delay(batch.id)
    return {"moved": batch.total_leads if batch else (0 if body.to_employee_id else len(body.lead_ids)),
            "batch_id": batch.id if batch else None}


def _batch(db: Session, b: AssignmentBatch, still: int | None = None) -> dict:
    notifs = db.scalars(select(AssignmentNotification).where(AssignmentNotification.batch_id == b.id)
                        .options(selectinload(AssignmentNotification.employee),
                                 selectinload(AssignmentNotification.course))).all()
    if still is None:
        still = engine.still_assigned_by_batch(db, b.tenant_id, [b.id]).get(b.id, 0)
    return {"id": b.id, "method": b.method, "course_id": b.course_id, "total_leads": b.total_leads, "plan": b.plan,
            "created_at": ser.iso(b.created_at), "created_by": b.created_by, "still_assigned": still,
            "undone": (b.plan or {}).get("undone"),
            "notifications": [ser.notification(n) for n in notifs]}


@router.get("/batches")
def batches(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    rows = db.scalars(select(AssignmentBatch).where(AssignmentBatch.tenant_id == user.tenant_id)
                      .order_by(AssignmentBatch.id.desc()).limit(200)).all()
    still = engine.still_assigned_by_batch(db, user.tenant_id, [b.id for b in rows])
    return [_batch(db, b, still.get(b.id, 0)) for b in rows]


class UndoIn(BaseModel):
    reason: str


@router.post("/batches/{batch_id}/undo")
def undo_batch(batch_id: int, body: UndoIn, request: Request, user: User = Depends(require_manager),
               db: Session = Depends(get_db)):
    """Unassign the leads of one assignment that still belong to the person it gave them to."""
    try:
        n = engine.undo_batch(db, user.tenant_id, user.id, batch_id, body.reason)
    except engine.AssignmentError as e:
        raise HTTPException(400, str(e))
    audit(db, user, "assignment.undo", "assignment_batch", batch_id, {"leads": n, "reason": body.reason}, request)
    db.commit()
    return {**_batch(db, db.get(AssignmentBatch, batch_id)), "undone_leads": n}


@router.get("/batches/{batch_id}")
def get_batch(batch_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    b = db.get(AssignmentBatch, batch_id)
    if not b or b.tenant_id != user.tenant_id:
        raise HTTPException(404, "Batch not found")
    return _batch(db, b)


@router.get("/notifications")
def notifications(status: str | None = None, employee_id: int | None = None, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    q = select(AssignmentNotification).where(AssignmentNotification.tenant_id == user.tenant_id)
    if user.role == "employee":
        q = q.where(AssignmentNotification.employee_id == (user.employee_id or -1))
    elif employee_id:
        q = q.where(AssignmentNotification.employee_id == employee_id)
    if status:
        q = q.where(AssignmentNotification.status == status)
    rows = db.scalars(q.options(selectinload(AssignmentNotification.employee),
                                selectinload(AssignmentNotification.course))
                      .order_by(AssignmentNotification.id.desc()).limit(500)).all()
    return [ser.notification(n) for n in rows]


def _notif(db: Session, user: User, nid: int) -> AssignmentNotification:
    n = db.get(AssignmentNotification, nid)
    if not n or n.tenant_id != user.tenant_id:
        raise HTTPException(404, "Notification not found")
    if user.role == "employee" and n.employee_id != user.employee_id:
        raise HTTPException(404, "Notification not found")
    return n


@router.post("/notifications/{nid}/resend")
def resend(nid: int, request: Request, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    n = _notif(db, user, nid)
    try:
        mark_for_resend(db, n, user)
    except ValueError as e:
        raise HTTPException(409, str(e))
    audit(db, user, "notification.resend", "assignment_notification", n.id, request=request)
    db.commit()
    send_assignment_notification.delay(n.id)
    db.refresh(n)
    return ser.notification(n)


@router.get("/notifications/{nid}/excel")
def download_excel(nid: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    n = _notif(db, user, nid)
    if not n.excel_path or not Path(n.excel_path).exists():
        raise HTTPException(404, "Excel file not available")
    return FileResponse(n.excel_path, filename=n.excel_filename,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.get("/integrity")
def integrity(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Should always report 0 leads with multiple active owners."""
    return {"leads_with_multiple_active_owners": engine.active_owner_violations(db, user.tenant_id)}
