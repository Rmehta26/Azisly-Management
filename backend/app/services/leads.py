"""Course lead lifecycle: creation from students, status changes with history, engagement auto-advance."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CourseLead, LeadStatus, LeadStatusHistory, Student

# Engagement statuses that can be advanced automatically by email/WhatsApp events. Statuses set by a
# salesperson (interested, follow_up_required, not_interested, converted, lost) are never overwritten.
ENGAGEMENT_ORDER = ["new", "not_contacted", "email_sent", "contacted", "opened", "link_clicked", "responded"]
VALID_STATUSES = {s.value for s in LeadStatus}


def create_leads_for_students(db: Session, tenant_id: int, course_id: int, student_ids: list[int],
                              source: str | None = None) -> dict:
    existing = set()
    for i in range(0, len(student_ids), 900):
        part = student_ids[i:i + 900]
        existing |= set(db.scalars(select(CourseLead.student_id).where(
            CourseLead.tenant_id == tenant_id, CourseLead.course_id == course_id,
            CourseLead.student_id.in_(part))).all())
    valid = set()
    for i in range(0, len(student_ids), 900):
        part = student_ids[i:i + 900]
        valid |= set(db.scalars(select(Student.id).where(Student.tenant_id == tenant_id,
                                                         Student.id.in_(part))).all())
    to_create = [sid for sid in dict.fromkeys(student_ids) if sid in valid and sid not in existing]
    db.add_all([CourseLead(tenant_id=tenant_id, student_id=sid, course_id=course_id, source=source,
                           status=LeadStatus.new.value) for sid in to_create])
    db.flush()
    return {"created": len(to_create), "already_existing": len(existing),
            "invalid_students": len(set(student_ids) - valid)}


def change_status(db: Session, lead: CourseLead, new_status: str, user_id: int | None,
                  note: str | None = None, source: str = "manual") -> bool:
    if new_status not in VALID_STATUSES:
        raise ValueError(f"Invalid lead status: {new_status}")
    if lead.status == new_status:
        return False
    db.add(LeadStatusHistory(tenant_id=lead.tenant_id, lead_id=lead.id, old_status=lead.status,
                             new_status=new_status, source=source, note=note, changed_by=user_id))
    lead.status = new_status
    now = datetime.now(timezone.utc)
    if new_status == LeadStatus.converted.value:
        lead.converted_at = now
    if new_status in ("contacted", "responded", "interested"):
        lead.last_contacted_at = lead.last_contacted_at or now
    return True


def auto_advance(db: Session, lead: CourseLead, engagement_status: str, source: str) -> bool:
    """Move a lead forward in the engagement funnel only (never downgrade, never override sales outcome)."""
    if lead.status not in ENGAGEMENT_ORDER or engagement_status not in ENGAGEMENT_ORDER:
        return False
    if ENGAGEMENT_ORDER.index(engagement_status) <= ENGAGEMENT_ORDER.index(lead.status):
        return False
    return change_status(db, lead, engagement_status, None, source=source, note=f"auto: {source}")
