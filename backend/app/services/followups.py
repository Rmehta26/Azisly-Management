"""Automated follow-up rules driven by engagement events (Mergo sheet imports / provider).

Triggers (who qualifies):
* opened_no_response   - opened the mail, has not responded or unsubscribed
* clicked_no_conversion - clicked a link, has not responded / converted
* responded            - replied to the mail (next-step follow-up), not converted / lost / not interested
Unsubscribed students never qualify.

Actions (what happens):
* create_task  - a follow-up task for the lead owner
* send_email   - email sent by the platform (SMTP)
* mergo_export - a Mergo-ready file of the qualifying students (Mergo sends from Gmail); needs a person to download it
* whatsapp     - approved WhatsApp template (students with WhatsApp opt-in only)
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    CommunicationLog, Course, CourseLead, EmailEvent, Employee, FollowUp, FollowUpRule, Student, WhatsAppEvent,
)
from . import whatsapp
from .campaigns import MERGO_COLUMNS, render, reserve_slot, unsubscribe_url
from .email_provider import send_email
from .tenant_settings import effective_daily_email_limit, get_tenant_settings

_ENGAGED_CLOSED = {"responded", "interested", "not_interested", "converted", "lost"}
# trigger -> (required event, events that disqualify, lead statuses that disqualify)
TRIGGER_RULES = {
    "opened_no_response": ("opened", {"responded", "unsubscribed"}, _ENGAGED_CLOSED),
    "clicked_no_conversion": ("clicked", {"responded", "unsubscribed"}, _ENGAGED_CLOSED),
    "responded": ("responded", {"unsubscribed"}, {"not_interested", "converted", "lost"}),
}
TRIGGERS = {k: v[0] for k, v in TRIGGER_RULES.items()}
ACTIONS = ("create_task", "send_email", "mergo_export", "whatsapp")


def _utc(dt):
    return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt


def eligible_leads(db: Session, rule: FollowUpRule, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=rule.wait_days)
    trigger_event, blocking_events, closed = TRIGGER_RULES[rule.trigger]
    ev_rows = db.execute(select(EmailEvent.student_id, EmailEvent.event_type, func.max(EmailEvent.occurred_at))
                         .where(EmailEvent.tenant_id == rule.tenant_id, EmailEvent.student_id.is_not(None))
                         .group_by(EmailEvent.student_id, EmailEvent.event_type)).all()
    events: dict[int, dict[str, datetime]] = defaultdict(dict)
    for sid, et, ts in ev_rows:
        events[sid][et] = _utc(ts)
    candidates = [sid for sid, e in events.items()
                  if trigger_event in e and e[trigger_event] <= cutoff and not (blocking_events & e.keys())]
    if not candidates:
        return []
    out = []
    for i in range(0, len(candidates), 900):
        q = (select(CourseLead, Student).join(Student, Student.id == CourseLead.student_id)
             .where(CourseLead.tenant_id == rule.tenant_id, CourseLead.student_id.in_(candidates[i:i + 900]),
                    CourseLead.status.not_in(closed), Student.erased_at.is_(None)))
        if rule.action in ("send_email", "mergo_export"):
            q = q.where(Student.email_opt_in.is_(True), Student.email.is_not(None), Student.email_valid.is_(True))
        elif rule.action == "whatsapp":
            q = q.where(Student.whatsapp_opt_in.is_(True), Student.mobile.is_not(None), Student.mobile_valid.is_(True))
        if rule.course_id:
            q = q.where(CourseLead.course_id == rule.course_id)
        for lead, st in db.execute(q).all():
            prior = db.execute(select(func.count(FollowUp.id), func.max(FollowUp.created_at)).where(
                FollowUp.lead_id == lead.id, FollowUp.rule_id == rule.id, FollowUp.status != "cancelled")).one()
            count, last = prior[0] or 0, _utc(prior[1])
            if count >= rule.max_follow_ups or (last and last > cutoff):
                continue
            out.append({"lead_id": lead.id, "student_id": st.id, "student_name": st.full_name,
                        "email": st.email, "mobile": st.mobile, "course_id": lead.course_id, "status": lead.status,
                        "assigned_employee_id": lead.assigned_employee_id,
                        "trigger_event_at": events[st.id][trigger_event].isoformat(),
                        "follow_ups_so_far": count})
    return out


def _ctx(db: Session, rule: FollowUpRule, st: Student, course: Course) -> dict:
    return {"student_name": st.full_name, "candidate_name": st.full_name, "first_name": (st.full_name or "").split(" ")[0],
            "course_name": course.name, "passing_year": st.passing_year or "", "college_name": st.college or "",
            "course_link": course.application_link or "", "unsubscribe_link": unsubscribe_url(rule.tenant_id, st.id)}


def run_rule(db: Session, rule: FollowUpRule, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    items = eligible_leads(db, rule, now)
    settings = get_tenant_settings(db, rule.tenant_id)
    created = sent = limit_hit = 0
    export_rows: list[list] = []
    owners: dict[int, Employee] = {}
    for it in items:
        lead = db.get(CourseLead, it["lead_id"])
        st = db.get(Student, lead.student_id)
        course = db.get(Course, lead.course_id)
        fu = FollowUp(tenant_id=rule.tenant_id, lead_id=lead.id, employee_id=lead.assigned_employee_id,
                      rule_id=rule.id, due_at=now, source="rule", notes=f"Rule: {rule.name}")
        if rule.action == "send_email" and rule.email_subject and rule.email_body:
            if not reserve_slot(db, rule.tenant_id, "email", now.date(), effective_daily_email_limit(settings)):
                limit_hit += 1
                continue
            ctx = _ctx(db, rule, st, course)
            body = render(rule.email_body, ctx)
            if "unsubscribe" not in body.lower():
                body += f"\n\n---\nUnsubscribe: {ctx['unsubscribe_link']}"
            res = send_email(st.email, render(rule.email_subject, ctx), body, tenant_id=rule.tenant_id,
                             headers={"List-Unsubscribe": f"<{ctx['unsubscribe_link']}>"})
            fu.channel = "email"
            fu.status = "done" if res.status in ("sent", "simulated") else "pending"
            fu.notes += f" | email {res.status}" + (f": {res.error}" if res.error else "")
            db.add(CommunicationLog(tenant_id=rule.tenant_id, student_id=st.id, lead_id=lead.id, channel="email",
                                    direction="outbound", subject=render(rule.email_subject, ctx), content=body[:5000],
                                    outcome=res.status, simulated=res.status == "simulated"))
            sent += res.status in ("sent", "simulated")
        elif rule.action == "whatsapp" and rule.whatsapp_template:
            if not reserve_slot(db, rule.tenant_id, "whatsapp", now.date(), int(settings["whatsapp_daily_limit"])):
                limit_hit += 1
                continue
            ctx = _ctx(db, rule, st, course)
            params = [render(p, ctx) for p in (rule.whatsapp_params or [])]
            res = whatsapp.send_template(st.mobile, rule.whatsapp_template, rule.whatsapp_language or "en", params)
            fu.channel = "whatsapp"
            fu.status = "done" if res.status in ("sent", "simulated") else "pending"
            fu.notes += f" | WhatsApp {res.status}" + (f": {res.error}" if res.error else "")
            db.add(WhatsAppEvent(tenant_id=rule.tenant_id, student_id=st.id, direction="outbound", event_type=res.status,
                                 wa_message_id=res.message_id, phone=st.mobile, simulated=res.status == "simulated",
                                 payload={"rule_id": rule.id, "params": params, "error": res.error}))
            db.add(CommunicationLog(tenant_id=rule.tenant_id, student_id=st.id, lead_id=lead.id, channel="whatsapp",
                                    direction="outbound", content=f"Follow-up template {rule.whatsapp_template} {params}",
                                    outcome=res.status, simulated=res.status == "simulated"))
            sent += res.status in ("sent", "simulated")
        elif rule.action == "mergo_export":
            owner = None
            if lead.assigned_employee_id:
                owner = owners.get(lead.assigned_employee_id) or db.get(Employee, lead.assigned_employee_id)
                owners[owner.id] = owner
            export_rows.append([st.email, (st.full_name or "").split(" ")[0], st.full_name, course.name,
                                course.application_link or "", st.college or "", st.passing_year or "",
                                st.qualification, owner.full_name if owner else "", owner.company_email if owner else "",
                                lead.lead_code, unsubscribe_url(rule.tenant_id, st.id)])
            fu.channel = "email"
            fu.status = "done"
            fu.notes += " | exported for Mergo"
        else:  # create_task
            lead.next_follow_up_at = now
        if fu.status == "done":
            fu.completed_at = now
        db.add(fu)
        created += 1
    db.commit()
    return {"rule_id": rule.id, "action": rule.action, "eligible": len(items), "follow_ups_created": created,
            "messages_sent": sent, "emails_sent": sent if rule.action == "send_email" else 0,
            "skipped_daily_limit": limit_hit, "export_rows": export_rows}


def mergo_export_file(db: Session, rule: FollowUpRule) -> tuple[bytes, str, int]:
    from .excel_export import safe_filename, table_workbook
    if rule.action != "mergo_export":
        raise ValueError("This rule's action is not 'export for Mergo'")
    from .campaigns import test_lock_rows
    res = run_rule(db, rule)
    rows = test_lock_rows(res["export_rows"])  # test mode: only the allowed test inboxes
    name = safe_filename("Mergo_followup", rule.name, datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")) + ".xlsx"
    return table_workbook("Follow-up", MERGO_COLUMNS, rows), name, len(rows)


def run_all(db: Session, tenant_id: int) -> list[dict]:
    """Scheduled run. Mergo-export rules are skipped: they need someone to download the file and send it in Gmail."""
    rules = db.scalars(select(FollowUpRule).where(FollowUpRule.tenant_id == tenant_id, FollowUpRule.is_active.is_(True),
                                                  FollowUpRule.action != "mergo_export")).all()
    return [{k: v for k, v in run_rule(db, r).items() if k != "export_rows"} for r in rules]
