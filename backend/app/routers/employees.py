from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..db import get_db
from ..models import Employee, LeadAssignment, LeadAssignmentHistory, Role, User
from ..security import audit, get_current_user, hash_password, require_admin, require_manager
from ..services.analytics import employee_performance

router = APIRouter(prefix="/api/employees", tags=["employees"])


def _get(db: Session, user: User, emp_id: int) -> Employee:
    e = db.get(Employee, emp_id)
    if not e or e.tenant_id != user.tenant_id:
        raise HTTPException(404, "Employee not found")
    return e


def _stats_map(db: Session, tenant_id: int) -> dict[int, dict]:
    return {p["employee_id"]: {
        "assigned_leads_count": p["assigned_leads"], "active_leads_count": p["active_leads"],
        "converted_leads_count": p["converted"], "pending_follow_ups": p["pending_follow_ups"],
        "conversion_rate": p["conversion_rate"]} for p in employee_performance(db, tenant_id)}


@router.get("")
def list_employees(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    stats = _stats_map(db, user.tenant_id)
    emps = db.scalars(select(Employee).where(Employee.tenant_id == user.tenant_id).order_by(Employee.id)).all()
    logins = {u.employee_id: u for u in db.scalars(select(User).where(User.tenant_id == user.tenant_id,
                                                                     User.employee_id.is_not(None)))}
    return [{**ser.employee(e, stats.get(e.id)), "has_login": e.id in logins,
             "login_active": logins[e.id].is_active if e.id in logins else False} for e in emps]


class EmployeeIn(BaseModel):
    full_name: str
    company_email: str
    department: str | None = "Sales"
    designation: str | None = None
    role: str = "employee"
    password: str | None = Field(None, min_length=10, description="Creates a login when provided")


class EmployeeUpdate(BaseModel):
    full_name: str | None = None
    company_email: str | None = None
    department: str | None = None
    designation: str | None = None
    role: str | None = None
    status: str | None = None
    email_verified: bool | None = None


@router.post("")
def create_employee(body: EmployeeIn, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    if body.role not in (Role.employee.value, Role.manager.value, Role.admin.value):
        raise HTTPException(400, "Invalid role")
    email = body.company_email.strip().lower()
    e = Employee(tenant_id=user.tenant_id, full_name=body.full_name.strip(), company_email=email,
                 department=body.department, designation=body.designation, role=body.role)
    db.add(e)
    try:
        db.flush()
        if body.password:
            db.add(User(tenant_id=user.tenant_id, email=email, full_name=e.full_name, role=body.role,
                        employee_id=e.id, password_hash=hash_password(body.password)))
            db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An employee or user with this email already exists")
    audit(db, user, "employee.create", "employee", e.id, {"email": email, "role": body.role}, request)
    db.commit()
    return ser.employee(e)


@router.get("/me")
def my_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.employee_id:
        raise HTTPException(404, "Your account is not linked to an employee profile")
    e = db.get(Employee, user.employee_id)
    return ser.employee(e, _stats_map(db, user.tenant_id).get(e.id))


@router.get("/{emp_id}")
def get_employee(emp_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    e = _get(db, user, emp_id)
    return ser.employee(e, _stats_map(db, user.tenant_id).get(e.id))


@router.patch("/{emp_id}")
def update_employee(emp_id: int, body: EmployeeUpdate, request: Request, user: User = Depends(require_admin),
                    db: Session = Depends(get_db)):
    e = _get(db, user, emp_id)
    data = body.model_dump(exclude_unset=True)
    if "status" in data and data["status"] not in ("active", "inactive"):
        raise HTTPException(400, "status must be active or inactive")
    if "role" in data and data["role"] not in ("employee", "manager", "admin"):
        raise HTTPException(400, "Invalid role")
    if "company_email" in data:
        data["company_email"] = data["company_email"].strip().lower()
        if data["company_email"] != e.company_email:
            data.setdefault("email_verified", False)
    for k, v in data.items():
        setattr(e, k, v)
    login = db.scalar(select(User).where(User.employee_id == e.id))
    if login:
        if "status" in data:
            login.is_active = data["status"] == "active"
        if "role" in data:
            login.role = data["role"]
        if "company_email" in data:
            login.email = data["company_email"]
        if "full_name" in data:
            login.full_name = data["full_name"]
    try:
        audit(db, user, "employee.update", "employee", e.id, data, request)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Email already in use")
    return ser.employee(e)


class LoginIn(BaseModel):
    password: str = Field(min_length=10)


@router.post("/{emp_id}/login")
def set_login(emp_id: int, body: LoginIn, request: Request, user: User = Depends(require_admin),
              db: Session = Depends(get_db)):
    """Create or reset the employee's dashboard login."""
    e = _get(db, user, emp_id)
    login = db.scalar(select(User).where(User.employee_id == e.id))
    if login:
        login.password_hash = hash_password(body.password)
        login.failed_login_count, login.locked_until = 0, None  # admin reset also unlocks
        login.is_active = e.status == "active"
    else:
        db.add(User(tenant_id=user.tenant_id, email=e.company_email, full_name=e.full_name, role=e.role,
                    employee_id=e.id, password_hash=hash_password(body.password)))
    audit(db, user, "employee.set_login", "employee", e.id, request=request)
    db.commit()
    return {"ok": True}


@router.get("/{emp_id}/assignment-history")
def assignment_history(emp_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    e = _get(db, user, emp_id)
    rows = db.scalars(select(LeadAssignmentHistory).where(
        LeadAssignmentHistory.tenant_id == user.tenant_id,
        (LeadAssignmentHistory.to_employee_id == e.id) | (LeadAssignmentHistory.from_employee_id == e.id))
        .order_by(LeadAssignmentHistory.created_at.desc()).limit(1000)).all()
    active = db.scalar(select(LeadAssignment.id).where(LeadAssignment.employee_id == e.id).limit(1))
    return {"employee_id": e.id, "has_assignments": bool(active), "items": [
        {"lead_id": h.lead_id, "action": h.action, "from_employee_id": h.from_employee_id,
         "to_employee_id": h.to_employee_id, "reason": h.reason, "batch_id": h.batch_id,
         "at": ser.iso(h.created_at)} for h in rows]}
