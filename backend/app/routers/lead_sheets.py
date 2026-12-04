"""Salespeople's Google Sheets of assigned leads (see services/lead_sheets.py)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..db import get_db
from ..models import CourseLead, Employee, LeadSheet, User
from ..security import audit, get_current_user, require_admin, require_manager
from ..services import gmail
from ..services import lead_sheets as svc
from ..services.tenant_settings import get_tenant_settings, update_tenant_settings

router = APIRouter(prefix="/api/lead-sheets", tags=["lead sheets"])


def _ready(db: Session, tenant_id: int) -> str | None:
    try:
        svc.connection(db, tenant_id)
        return None
    except svc.SheetsNotReady as e:
        return str(e)


def _sheet(s: LeadSheet | None) -> dict | None:
    if not s:
        return None
    return {"url": s.url, "status": s.status, "last_error": s.last_error, "shared_with": s.shared_with,
            "last_synced_at": ser.iso(s.last_pulled_at or s.last_pushed_at), "last_changes": s.last_changes,
            "problems": len([m for m in (s.row_messages or {}).values() if m.startswith("Not saved")])}


@router.get("")
def overview(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    sheets = {s.employee_id: s for s in db.scalars(select(LeadSheet).where(LeadSheet.tenant_id == user.tenant_id))}
    counts = dict(db.execute(select(CourseLead.assigned_employee_id, func.count()).where(
        CourseLead.tenant_id == user.tenant_id, CourseLead.assigned_employee_id.is_not(None))
        .group_by(CourseLead.assigned_employee_id)).all())
    emps = db.scalars(select(Employee).where(Employee.tenant_id == user.tenant_id, Employee.status == "active")
                      .order_by(Employee.full_name)).all()
    return {"problem": _ready(db, user.tenant_id),
            "enabled": bool(get_tenant_settings(db, user.tenant_id).get("lead_sheets_enabled")),
            "employees": [{"employee_id": e.id, "employee_name": e.full_name, "email": e.company_email,
                           "leads": counts.get(e.id, 0), "sheet": _sheet(sheets.get(e.id))} for e in emps]}


@router.post("/enable")
def enable(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Switch on: every salesperson with leads gets their sheet now; new ones automatically when they get leads."""
    problem = _ready(db, user.tenant_id)
    if problem:
        raise HTTPException(400, problem)
    update_tenant_settings(db, user.tenant_id, {"lead_sheets_enabled": True})
    audit(db, user, "lead_sheets.enable", request=request)
    db.commit()
    return {"synced": svc.sync_all(db)}


@router.post("/disable")
def disable(request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Stop creating new sheets (existing sheets keep syncing; delete them in Google Drive to remove them)."""
    update_tenant_settings(db, user.tenant_id, {"lead_sheets_enabled": False})
    audit(db, user, "lead_sheets.disable", request=request)
    db.commit()
    return {"enabled": False}


@router.post("/employee/{employee_id}/sync")
def sync_one(employee_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    emp = db.get(Employee, employee_id)
    if not emp or emp.tenant_id != user.tenant_id:
        raise HTTPException(404, "Employee not found")
    try:
        return _sheet(svc.sync_employee(db, emp, create=True))
    except (svc.SheetsNotReady, gmail.GmailError) as e:
        raise HTTPException(400, str(e))


@router.get("/mine")
def mine(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = db.scalar(select(LeadSheet).where(LeadSheet.tenant_id == user.tenant_id,
                                          LeadSheet.employee_id == user.employee_id)) if user.employee_id else None
    return {"sheet": _sheet(s), "available": user.employee_id is not None and _ready(db, user.tenant_id) is None,
            "enabled": bool(get_tenant_settings(db, user.tenant_id).get("lead_sheets_enabled"))}


@router.post("/mine/sync")
def sync_mine(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """'Sync now': save my sheet edits to the CRM and refresh the sheet."""
    if not user.employee_id:
        raise HTTPException(400, "Your login isn't linked to a sales employee")
    emp = db.get(Employee, user.employee_id)
    try:
        s = svc.sync_employee(db, emp, create=bool(get_tenant_settings(db, user.tenant_id).get("lead_sheets_enabled")))
    except (svc.SheetsNotReady, gmail.GmailError) as e:
        raise HTTPException(400, str(e))
    if s is None:
        raise HTTPException(400, "You don't have a Google Sheet yet - ask an admin to switch on Google Sheets")
    return _sheet(s)
