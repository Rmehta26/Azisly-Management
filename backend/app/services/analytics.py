"""Database-driven statistics. Nothing here is hardcoded."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from ..models import (
    AssignmentNotification, Campaign, CampaignRecipient, Course, CourseLead, Employee, FollowUp,
    LeadAssignment, LeadAssignmentHistory, Student, WhatsAppEvent,
)

INTERESTED = ("interested",)
CONTACTED = ("contacted", "email_sent", "opened", "link_clicked", "responded", "interested",
             "follow_up_required", "not_interested", "converted", "lost")


def _count(db, q):
    return db.scalar(q) or 0


def overview(db: Session, tenant_id: int, employee_id: int | None = None) -> dict:
    lead_scope = [CourseLead.tenant_id == tenant_id]
    if employee_id:
        lead_scope.append(CourseLead.assigned_employee_id == employee_id)
    now = datetime.now(timezone.utc)
    data = {
        "total_course_leads": _count(db, select(func.count(CourseLead.id)).where(*lead_scope)),
        "total_interested": _count(db, select(func.count(CourseLead.id)).where(*lead_scope, CourseLead.status == "interested")),
        "total_conversions": _count(db, select(func.count(CourseLead.id)).where(*lead_scope, CourseLead.status == "converted")),
        "pending_follow_ups": _count(db, select(func.count(FollowUp.id)).where(
            FollowUp.tenant_id == tenant_id, FollowUp.status == "pending",
            *( [FollowUp.employee_id == employee_id] if employee_id else []))),
        "overdue_follow_ups": _count(db, select(func.count(FollowUp.id)).where(
            FollowUp.tenant_id == tenant_id, FollowUp.status == "pending", FollowUp.due_at < now,
            *( [FollowUp.employee_id == employee_id] if employee_id else []))),
    }
    if not employee_id:
        data.update({
            "total_students": _count(db, select(func.count(Student.id)).where(Student.tenant_id == tenant_id)),
            "unassigned_leads": _count(db, select(func.count(CourseLead.id)).where(
                CourseLead.tenant_id == tenant_id, CourseLead.assigned_employee_id.is_(None))),
            "active_campaigns": _count(db, select(func.count(Campaign.id)).where(
                Campaign.tenant_id == tenant_id, Campaign.status.in_(["running", "scheduled"]))),
            "emails_sent": _count(db, select(func.count(CampaignRecipient.id)).join(Campaign).where(
                Campaign.tenant_id == tenant_id, Campaign.channel == "email", CampaignRecipient.status == "sent")),
            "emails_simulated": _count(db, select(func.count(CampaignRecipient.id)).join(Campaign).where(
                Campaign.tenant_id == tenant_id, Campaign.channel == "email", CampaignRecipient.status == "simulated")),
            "whatsapp_sent": _count(db, select(func.count(WhatsAppEvent.id)).where(
                WhatsAppEvent.tenant_id == tenant_id, WhatsAppEvent.direction == "outbound",
                WhatsAppEvent.event_type == "sent")),
            "whatsapp_simulated": _count(db, select(func.count(WhatsAppEvent.id)).where(
                WhatsAppEvent.tenant_id == tenant_id, WhatsAppEvent.direction == "outbound",
                WhatsAppEvent.event_type == "simulated")),
        })
    data["status_breakdown"] = dict(db.execute(select(CourseLead.status, func.count()).where(*lead_scope)
                                               .group_by(CourseLead.status)).all())
    return data


def course_breakdown(db: Session, tenant_id: int, employee_id: int | None = None) -> list[dict]:
    scope = [CourseLead.tenant_id == tenant_id]
    if employee_id:
        scope.append(CourseLead.assigned_employee_id == employee_id)
    rows = db.execute(
        select(Course.id, Course.name, Course.status,
               func.count(CourseLead.id),
               func.sum(case((CourseLead.status == "new", 1), else_=0)),
               func.sum(case((CourseLead.status.in_(CONTACTED), 1), else_=0)),
               func.sum(case((CourseLead.status == "interested", 1), else_=0)),
               func.sum(case((CourseLead.status == "follow_up_required", 1), else_=0)),
               func.sum(case((CourseLead.status == "converted", 1), else_=0)),
               func.sum(case((CourseLead.status == "lost", 1), else_=0)),
               # CourseLead.id IS NOT NULL: a course with no leads joins one empty row, which must not count
               func.sum(case((and_(CourseLead.id.is_not(None), CourseLead.assigned_employee_id.is_(None)), 1), else_=0)))
        .select_from(Course).outerjoin(CourseLead, and_(CourseLead.course_id == Course.id, *scope))
        .where(Course.tenant_id == tenant_id).group_by(Course.id, Course.name, Course.status).order_by(Course.id)
    ).all()
    out = []
    for cid, name, status, total, new, contacted, interested, fu, conv, lost, unassigned in rows:
        total = total or 0
        out.append({"course_id": cid, "course_name": name, "course_status": status, "total_leads": total,
                    "new": new or 0, "contacted": contacted or 0, "interested": interested or 0,
                    "follow_up_required": fu or 0, "converted": conv or 0, "lost": lost or 0,
                    "unassigned": unassigned or 0,
                    "conversion_rate": round(100 * (conv or 0) / total, 2) if total else 0.0})
    return out


def employee_performance(db: Session, tenant_id: int, employee_id: int | None = None) -> list[dict]:
    q = (select(Employee.id, Employee.full_name, Employee.company_email, Employee.status,
                func.count(CourseLead.id),
                func.sum(case((CourseLead.status.in_(CONTACTED), 1), else_=0)),
                func.sum(case((CourseLead.status == "interested", 1), else_=0)),
                func.sum(case((CourseLead.status == "converted", 1), else_=0)),
                func.sum(case((CourseLead.status.not_in(["converted", "lost", "not_interested"]), 1), else_=0)))
         .select_from(Employee)
         .outerjoin(CourseLead, and_(CourseLead.assigned_employee_id == Employee.id, CourseLead.tenant_id == tenant_id))
         .where(Employee.tenant_id == tenant_id).group_by(Employee.id).order_by(Employee.id))
    if employee_id:
        q = q.where(Employee.id == employee_id)
    pending = dict(db.execute(select(FollowUp.employee_id, func.count()).where(
        FollowUp.tenant_id == tenant_id, FollowUp.status == "pending").group_by(FollowUp.employee_id)).all())
    total_assigned = dict(db.execute(select(LeadAssignment.employee_id, func.count()).where(
        LeadAssignment.tenant_id == tenant_id).group_by(LeadAssignment.employee_id)).all())
    out = []
    for eid, name, email, status, current, contacted, interested, conv, active in db.execute(q).all():
        current = current or 0
        out.append({"employee_id": eid, "employee_name": name, "company_email": email, "status": status,
                    "assigned_leads": current, "assigned_all_time": total_assigned.get(eid, 0),
                    "active_leads": active or 0, "contacted": contacted or 0, "interested": interested or 0,
                    "converted": conv or 0, "pending_follow_ups": pending.get(eid, 0),
                    "conversion_rate": round(100 * (conv or 0) / current, 2) if current else 0.0})
    return out


def employee_course_matrix(db: Session, tenant_id: int) -> list[dict]:
    rows = db.execute(
        select(Employee.full_name, Course.name, func.count(CourseLead.id),
               func.sum(case((CourseLead.status == "converted", 1), else_=0)))
        .join(CourseLead, CourseLead.assigned_employee_id == Employee.id)
        .join(Course, Course.id == CourseLead.course_id)
        .where(Employee.tenant_id == tenant_id).group_by(Employee.full_name, Course.name)
    ).all()
    return [{"employee": e, "course": c, "leads": n, "converted": conv or 0} for e, c, n, conv in rows]


def assignment_analytics(db: Session, tenant_id: int) -> dict:
    by_emp = db.execute(select(Employee.full_name, func.count(LeadAssignment.id))
                        .join(Employee, Employee.id == LeadAssignment.employee_id)
                        .where(LeadAssignment.tenant_id == tenant_id).group_by(Employee.full_name)).all()
    by_course = db.execute(select(Course.name, func.count(LeadAssignment.id))
                           .join(CourseLead, CourseLead.id == LeadAssignment.lead_id)
                           .join(Course, Course.id == CourseLead.course_id)
                           .where(LeadAssignment.tenant_id == tenant_id).group_by(Course.name)).all()
    notif = db.execute(select(AssignmentNotification.status, func.count()).where(
        AssignmentNotification.tenant_id == tenant_id).group_by(AssignmentNotification.status)).all()
    return {
        "total_assignments": _count(db, select(func.count(LeadAssignment.id)).where(LeadAssignment.tenant_id == tenant_id)),
        "active_assignments": _count(db, select(func.count(LeadAssignment.id)).where(
            LeadAssignment.tenant_id == tenant_id, LeadAssignment.is_active.is_(True))),
        "reassigned_leads": _count(db, select(func.count(func.distinct(LeadAssignmentHistory.lead_id))).where(
            LeadAssignmentHistory.tenant_id == tenant_id, LeadAssignmentHistory.action == "reassigned")),
        "unassigned_leads": _count(db, select(func.count(CourseLead.id)).where(
            CourseLead.tenant_id == tenant_id, CourseLead.assigned_employee_id.is_(None))),
        "by_employee": [{"employee": e, "count": n} for e, n in by_emp],
        "by_course": [{"course": c, "count": n} for c, n in by_course],
        "notification_status": dict(notif),
    }


def campaign_analytics(db: Session, tenant_id: int) -> list[dict]:
    from ..models import EmailEvent
    out = []
    for c in db.scalars(select(Campaign).where(Campaign.tenant_id == tenant_id).order_by(Campaign.id.desc())).all():
        st = dict(db.execute(select(CampaignRecipient.status, func.count()).where(
            CampaignRecipient.campaign_id == c.id).group_by(CampaignRecipient.status)).all())
        out.append({"campaign_id": c.id, "name": c.name, "channel": c.channel, "status": c.status,
                    "recipients": sum(st.values()), "by_status": st})
    return out
