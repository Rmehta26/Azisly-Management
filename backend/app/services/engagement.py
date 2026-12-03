"""Engagement-based lead assignment.

Course Outreach creates leads but leaves them unassigned. A lead goes to the sales team only once the student
engages with the Mergo email (Merge status OPENED, CLICKED or RESPONDED). It is then given to the next person in
rotation among the team chosen for that outreach, and that person is emailed their new leads.
Leads of students who contact us another way (phone, WhatsApp, walk-in...) are assigned manually.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CourseLead, Employee, Outreach
from . import assignment as engine

ENGAGED_STATUSES = ("opened", "link_clicked", "responded")


def team_for_course(db: Session, tenant_id: int, course_id: int) -> list[int]:
    """Active employees of the most recent outreach for this course that uses engagement-based assignment."""
    for o in db.scalars(select(Outreach).where(Outreach.tenant_id == tenant_id, Outreach.course_id == course_id)
                        .order_by(Outreach.id.desc())):
        cfg = o.auto_assign or {}
        if cfg.get("active") and cfg.get("employee_ids"):
            active = set(db.scalars(select(Employee.id).where(Employee.tenant_id == tenant_id,
                                                              Employee.id.in_(cfg["employee_ids"]),
                                                              Employee.status == "active")).all())
            return [e for e in cfg["employee_ids"] if e in active]
    return []


def pending_engaged(db: Session, tenant_id: int) -> dict[int, list[int]]:
    """Unassigned leads whose student has engaged, grouped by course."""
    rows = db.execute(select(CourseLead.course_id, CourseLead.id).where(
        CourseLead.tenant_id == tenant_id, CourseLead.assigned_employee_id.is_(None),
        CourseLead.status.in_(ENGAGED_STATUSES)).order_by(CourseLead.id)).all()
    out: dict[int, list[int]] = {}
    for cid, lid in rows:
        out.setdefault(cid, []).append(lid)
    return out


def assign_engaged(db: Session, tenant_id: int, user_id: int | None = None) -> dict:
    """Give every engaged, unassigned lead to its course's outreach team (rotation). Returns counts + batch ids."""
    result = {"assigned": 0, "batch_ids": [], "waiting_no_team": 0}
    for course_id, lead_ids in pending_engaged(db, tenant_id).items():
        team = team_for_course(db, tenant_id, course_id)
        if not team:
            result["waiting_no_team"] += len(lead_ids)
            continue
        try:
            batch = engine.confirm(db, tenant_id, user_id, {"course_id": course_id, "lead_ids": lead_ids,
                                                             "employee_ids": team, "method": "round_robin"})
        except engine.AssignmentError:
            db.rollback()  # e.g. taken concurrently; the next sync picks up whatever is still unassigned
            continue
        result["assigned"] += batch.total_leads
        result["batch_ids"].append(batch.id)
    return result


def notify(batch_ids: list[int]) -> None:
    """Email each salesperson their newly assigned leads (background task; simulated/allow-listed in test mode)."""
    from ..worker import process_assignment_batch
    for bid in batch_ids:
        process_assignment_batch.delay(bid)
