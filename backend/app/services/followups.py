"""Automated follow-up rules driven by engagement events (Margo / provider)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import CommunicationLog, Course, CourseLead, EmailEvent, FollowUp, FollowUpRule, Student
from .campaigns import render, reserve_slot, unsubscribe_url
from .email_provider import send_email
from .tenant_settings import effective_daily_email_limit, get_tenant_settings

CLOSED_STATUSES = {"responded", "interested", "not_interested", "converted", "lost"}
TRIGGERS = {"opened_no_response": "opened", "clicked_no_conversion": "clicked"}


def _utc(dt):
    return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt


def eligible_leads(db: Session, rule: FollowUpRule, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=rule.wait_days)
    trigger_event = TRIGGERS[rule.trigger]
    ev_rows = db.execute(select(EmailEvent.student_id, EmailEvent.event_type, func.max(EmailEvent.occurred_at))
                         .where(EmailEvent.tenant_id == rule.tenant_id, EmailEvent.student_id.is_not(None))
                         .group_by(EmailEvent.student_id, EmailEvent.event_type)).all()
    events: dict[int, dict[str, datetime]] = defaultdict(dict)
    for sid, et, ts in ev_rows:
        events[sid][et] = _utc(ts)
    candidates = [sid for sid, e in events.items()
                  if trigger_event in e and e[trigger_event] <= cutoff
                  and "responded" not in e and "unsubscribed" not in e]
    if not candidates:
        return []
    out = []
    for i in range(0, len(candidates), 900):
        q = (select(CourseLead, Student).join(Student, Student.id == CourseLead.student_id)
             .where(CourseLead.tenant_id == rule.tenant_id, CourseLead.student_id.in_(candidates[i:i + 900]),
                    CourseLead.status.not_in(CLOSED_STATUSES), Student.email_opt_in.is_(True)))
        if rule.course_id:
            q = q.where(CourseLead.course_id == rule.course_id)
        for lead, st in db.execute(q).all():
            prior = db.execute(select(func.count(FollowUp.id), func.max(FollowUp.created_at)).where(
                FollowUp.lead_id == lead.id, FollowUp.rule_id == rule.id, FollowUp.status != "cancelled")).one()
            count, last = prior[0] or 0, _utc(prior[1])
            if count >= rule.max_follow_ups:
                continue
            if last and last > cutoff:
                continue
            out.append({"lead_id": lead.id, "student_id": st.id, "student_name": st.full_name,
                        "email": st.email, "course_id": lead.course_id, "status": lead.status,
                        "assigned_employee_id": lead.assigned_employee_id,
                        "trigger_event_at": events[st.id][trigger_event].isoformat(),
                        "follow_ups_so_far": count})
    return out


def run_rule(db: Session, rule: FollowUpRule, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    items = eligible_leads(db, rule, now)
    settings = get_tenant_settings(db, rule.tenant_id)
    created = emailed = limit_hit = 0
    for it in items:
        lead = db.get(CourseLead, it["lead_id"])
        fu = FollowUp(tenant_id=rule.tenant_id, lead_id=lead.id, employee_id=lead.assigned_employee_id,
                      rule_id=rule.id, due_at=now, channel="email" if rule.action == "send_email" else None,
                      source="rule", notes=f"Rule: {rule.name}")
        if rule.action == "send_email" and rule.email_subject and rule.email_body:
            if not reserve_slot(db, rule.tenant_id, "email", now.date(), effective_daily_email_limit(settings)):
                limit_hit += 1
                continue
            st = db.get(Student, lead.student_id)
            course = db.get(Course, lead.course_id)
            ctx = {"student_name": st.full_name, "course_name": course.name, "passing_year": st.passing_year or "",
                   "college_name": st.college or "", "course_link": course.application_link or "",
                   "unsubscribe_link": unsubscribe_url(rule.tenant_id, st.id)}
            body = render(rule.email_body, ctx)
            if "unsubscribe" not in body.lower():
                body += f"\n\n---\nUnsubscribe: {ctx['unsubscribe_link']}"
            res = send_email(st.email, render(rule.email_subject, ctx), body,
                             headers={"List-Unsubscribe": f"<{ctx['unsubscribe_link']}>"})
            fu.status = "done" if res.status in ("sent", "simulated") else "pending"
            fu.completed_at = now if fu.status == "done" else None
            fu.notes += f" | email {res.status}" + (f": {res.error}" if res.error else "")
            db.add(CommunicationLog(tenant_id=rule.tenant_id, student_id=st.id, lead_id=lead.id, channel="email",
                                    direction="outbound", subject=render(rule.email_subject, ctx), content=body[:5000],
                                    outcome=res.status, simulated=res.status == "simulated"))
            emailed += res.status in ("sent", "simulated")
        else:
            lead.next_follow_up_at = now
        db.add(fu)
        created += 1
    db.commit()
    return {"rule_id": rule.id, "eligible": len(items), "follow_ups_created": created, "emails_sent": emailed,
            "skipped_daily_limit": limit_hit}


def run_all(db: Session, tenant_id: int) -> list[dict]:
    rules = db.scalars(select(FollowUpRule).where(FollowUpRule.tenant_id == tenant_id,
                                                  FollowUpRule.is_active.is_(True))).all()
    return [run_rule(db, r) for r in rules]
