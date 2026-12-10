"""Shared query helpers that enforce tenant isolation and employee-level data access."""
from fastapi import HTTPException
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from .models import CourseLead, Role, Student, User


def scope_leads(q, user: User):
    """Restrict a CourseLead query to the user's tenant, and to their own leads for sales employees."""
    q = q.where(CourseLead.tenant_id == user.tenant_id)
    if user.role == Role.employee.value:
        q = q.where(CourseLead.assigned_employee_id == (user.employee_id or -1))
    return q


def get_lead_or_404(db: Session, user: User, lead_id: int) -> CourseLead:
    lead = db.scalar(scope_leads(select(CourseLead).where(CourseLead.id == lead_id), user))
    if not lead:
        raise HTTPException(404, "Lead not found")
    return lead


def get_student_or_404(db: Session, user: User, student_id: int) -> Student:
    q = select(Student).where(Student.id == student_id, Student.tenant_id == user.tenant_id)
    if user.role == Role.employee.value:
        q = q.where(exists(select(CourseLead.id).where(CourseLead.student_id == Student.id,
                                                       CourseLead.assigned_employee_id == (user.employee_id or -1))))
    st = db.scalar(q)
    if not st:
        raise HTTPException(404, "Candidate not found")
    return st


def get_owned(db: Session, model, obj_id: int, user: User):
    obj = db.get(model, obj_id)
    if not obj or getattr(obj, "tenant_id", None) != user.tenant_id:
        raise HTTPException(404, f"{model.__name__} not found")
    return obj


def paginate(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, page)
    page_size = min(max(1, page_size), 500)
    return (page - 1) * page_size, page_size
