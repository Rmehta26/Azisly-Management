"""Course Outreach: one action that takes a student segment for a course and
1. creates the course leads,
2. distributes unowned leads to the sales team (employees are notified with an Excel of their leads),
3. prepares the email - exported for Mergo (Gmail mail-merge) or sent by the platform,
4. queues WhatsApp for students with a valid number and recorded opt-in.
Engagement then comes back from Mergo and drives the follow-up rules."""
from __future__ import annotations

import math

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Campaign, Course, CourseLead, Employee, Outreach, Student, Tenant
from . import assignment as engine
from .campaigns import (
    _suppressed_values, context_for, launch as launch_campaign, placeholder_warnings, render, skip_reason,
    validate_whatsapp_template,
)
from .leads import create_leads_for_students
from .segmentation import student_query
from .tenant_settings import effective_daily_email_limit, get_tenant_settings


class OutreachError(ValueError):
    pass


def effective_filters(filters: dict | None, excluded: list[int] | None) -> dict:
    spec = {"op": "and", "conditions": []}
    if filters and (filters.get("conditions") or filters.get("field")):
        spec["conditions"].append(filters)
    if excluded:
        spec["conditions"].append({"field": "student_id", "operator": "not_in", "value": list(excluded)})
    return spec


def _course(db: Session, tenant_id: int, course_id: int) -> Course:
    c = db.get(Course, course_id)
    if not c or c.tenant_id != tenant_id:
        raise OutreachError("Course not found")
    if c.status != "active":
        raise OutreachError("Course is not active")
    return c


def _engaged_rule(db: Session, tenant_id: int, a: dict | None) -> dict | None:
    """With the company rule "assign engaged students only" on, an outreach never hands out leads at launch:
    each lead goes to the team when the student opens, clicks or replies."""
    if a and get_tenant_settings(db, tenant_id).get("assign_engaged_only"):
        return {**a, "when": "engaged"}
    return a


def preview(db: Session, tenant_id: int, req: dict) -> dict:
    course = _course(db, tenant_id, req["course_id"])
    spec = effective_filters(req.get("filters"), req.get("excluded_student_ids"))
    students = db.scalars(student_query(tenant_id, spec)).all()
    ids = {s.id for s in students}
    leads = {}
    if ids:
        for sid, lid, owner in db.execute(select(CourseLead.student_id, CourseLead.id, CourseLead.assigned_employee_id)
                                          .where(CourseLead.tenant_id == tenant_id, CourseLead.course_id == course.id)):
            if sid in ids:
                leads[sid] = owner
    owned = {sid: o for sid, o in leads.items() if o}
    assignable = len(ids) - len(owned)
    out = {
        "course": {"id": course.id, "name": course.name, "has_link": bool(course.application_link)},
        "students": len(ids), "leads_existing": len(leads), "leads_new": len(ids) - len(leads),
        "already_owned": len(owned), "assignable": assignable, "warnings": [],
    }
    emp_names = {e.id: e.full_name for e in db.scalars(select(Employee).where(Employee.tenant_id == tenant_id))}
    owned_by: dict[str, int] = {}
    for o in owned.values():
        owned_by[emp_names.get(o, f"#{o}")] = owned_by.get(emp_names.get(o, f"#{o}"), 0) + 1
    out["already_owned_by"] = owned_by

    a = _engaged_rule(db, tenant_id, req.get("assign"))
    if a and a.get("employee_ids") and a.get("when", "engaged") == "engaged":
        emps = engine._active_employees(db, tenant_id, a["employee_ids"])
        out["assign_when"] = "engaged"
        out["engaged_team"] = [{"employee_id": e, "employee_name": emps[e].full_name,
                                "company_email": emps[e].company_email} for e in a["employee_ids"]]
    elif a and a.get("employee_ids"):
        emps = engine._active_employees(db, tenant_id, a["employee_ids"])
        rr = (db.get(Tenant, tenant_id).settings or {}).get("rr_pointer", 0)
        # One salesperson per student: students someone already handles (another course) stay with that person
        other_owner = engine.student_owners(db, tenant_id, [s for s in ids if s not in owned])
        plan = engine.plan_distribution(list(range(assignable - len(other_owner))), a["employee_ids"],
                                        a.get("method", "equal"), a.get("custom_counts"), None, rr_start=rr)
        counts = {e: len(v) for e, v in plan.items()}
        for e in other_owner.values():
            counts[e] = counts.get(e, 0) + 1
        missing = [e for e in counts if e not in emps]
        if missing:
            emps.update(engine._active_employees(db, tenant_id, missing))
        out["kept_with_current_owner"] = len(other_owner)
        out["distribution"] = [{"employee_id": e, "employee_name": emps[e].full_name,
                                "company_email": emps[e].company_email, "count": c} for e, c in counts.items()]
        out["left_unassigned"] = assignable - sum(counts.values())

    settings = get_tenant_settings(db, tenant_id)
    em = req.get("email") or {}
    if em.get("delivery") in ("mergo", "platform"):
        sup = _suppressed_values(db, tenant_id, "email")
        reasons: dict[str, int] = {}
        ok = 0
        for s in students:
            r = skip_reason(s, "email", sup)
            if r:
                reasons[r] = reasons.get(r, 0) + 1
            else:
                ok += 1
        out["email"] = {"delivery": em["delivery"], "eligible": ok, "excluded": reasons}
        if em["delivery"] == "mergo":
            size = int(settings["mergo_batch_size"])
            out["email"]["mergo_batch_size"] = size
            out["email"]["mergo_files"] = max(1, math.ceil(ok / size)) if ok else 0
        else:
            limit = effective_daily_email_limit(settings)
            out["email"]["daily_limit"] = limit
            out["email"]["days"] = math.ceil(ok / limit) if limit and ok else 0
        tmp = Campaign(tenant_id=tenant_id, name="preview", channel="email", course_id=course.id,
                       subject=em.get("subject"), body=em.get("body"))
        out["warnings"] += placeholder_warnings(db, tmp, [s for s in students if not skip_reason(s, "email", sup)])
    wa = req.get("whatsapp") or {}
    if wa.get("enabled"):
        sup = _suppressed_values(db, tenant_id, "whatsapp")
        reasons = {}
        ok = 0
        for s in students:
            r = skip_reason(s, "whatsapp", sup)
            if r:
                reasons[r] = reasons.get(r, 0) + 1
            else:
                ok += 1
        out["whatsapp"] = {"eligible": ok, "excluded": reasons, "daily_limit": int(settings["whatsapp_daily_limit"])}
        if reasons.get("no_whatsapp_opt_in"):
            out["warnings"].append(f"{reasons['no_whatsapp_opt_in']} candidates have a phone number but no recorded "
                                   "WhatsApp opt-in, so they will not get WhatsApp (Meta policy). Record consent in "
                                   "the Candidates page (bulk update) if it was collected.")
    if not course.application_link:
        out["warnings"].append(f"{course.name} has no application link yet (Course Management).")
    return out


def launch(db: Session, tenant_id: int, user_id: int, req: dict) -> Outreach:
    course = _course(db, tenant_id, req["course_id"])
    spec = effective_filters(req.get("filters"), req.get("excluded_student_ids"))
    em, wa, a = req.get("email") or {}, req.get("whatsapp") or {}, _engaged_rule(db, tenant_id, req.get("assign")) or {}
    if wa.get("enabled"):
        validate_whatsapp_template(db, tenant_id, wa.get("template"), wa.get("language") or "en", wa.get("params") or [])
    if em.get("delivery") == "platform" and not (em.get("subject") and em.get("body")):
        raise OutreachError("Platform email needs a subject and body")
    student_ids = list(db.scalars(student_query(tenant_id, spec).with_only_columns(Student.id)).all())
    if not student_ids:
        raise OutreachError("No candidates match the selection")

    created = create_leads_for_students(db, tenant_id, course.id, student_ids, source="outreach")
    o = Outreach(tenant_id=tenant_id, name=req.get("name") or f"{course.name} outreach", course_id=course.id,
                 filters=req.get("filters") or {}, excluded_student_ids=req.get("excluded_student_ids") or [],
                 student_count=len(student_ids), created_by=user_id)
    db.add(o)
    db.flush()
    summary: dict = {"leads_created": created["created"], "leads_existing": created["already_existing"]}

    if a.get("employee_ids") and a.get("when", "engaged") == "engaged":
        # Engagement-based: nothing is assigned now. Leads go to this team (in rotation) as students open,
        # click or reply to the Mergo email; see services/engagement.py.
        engine._active_employees(db, tenant_id, a["employee_ids"])
        o.auto_assign = {"employee_ids": list(a["employee_ids"]), "active": True}
        summary["assign_when"] = "engaged"
        summary["assigned"] = 0
    elif a.get("employee_ids"):
        unowned = engine.select_candidate_leads(db, tenant_id, course_id=course.id, lead_ids=None,
                                                student_filters=spec)["eligible"]
        if unowned:
            # confirm() commits the leads + outreach record together with the assignment (or rolls all back)
            batch = engine.confirm(db, tenant_id, user_id, {
                "course_id": course.id, "student_filters": spec, "employee_ids": a["employee_ids"],
                "method": a.get("method", "equal"), "custom_counts": a.get("custom_counts")})
            o = db.get(Outreach, o.id)
            o.assignment_batch_id = batch.id
            summary["assigned"] = batch.total_leads
            summary["assignment_plan"] = batch.plan
        else:
            summary["assigned"] = 0
            summary["assignment_note"] = "All selected leads already had an owner; owners were kept."

    if em.get("delivery") in ("mergo", "platform"):
        c = Campaign(tenant_id=tenant_id, name=f"{o.name} – email", channel="email", campaign_type="course",
                     course_id=course.id, filters=spec, subject=em.get("subject"), body=em.get("body"),
                     delivery=em["delivery"], created_by=user_id)
        db.add(c)
        db.flush()
        summary["email"] = launch_campaign(db, c)
        o = db.get(Outreach, o.id)
        o.email_campaign_id = c.id
    if wa.get("enabled"):
        c = Campaign(tenant_id=tenant_id, name=f"{o.name} – WhatsApp", channel="whatsapp", campaign_type="course",
                     course_id=course.id, filters=spec, whatsapp_template=wa.get("template"),
                     whatsapp_language=wa.get("language") or "en", whatsapp_params=wa.get("params") or [],
                     created_by=user_id)
        db.add(c)
        db.flush()
        summary["whatsapp"] = launch_campaign(db, c)
        o = db.get(Outreach, o.id)
        o.whatsapp_campaign_id = c.id
    o.summary = summary
    db.commit()
    return o


def test_email_preview(db: Session, tenant_id: int, course_id: int, subject: str, body: str,
                       filters: dict | None) -> dict:
    """Render the sample mail for the first matching student (or placeholder values)."""
    course = _course(db, tenant_id, course_id)
    st = db.scalars(student_query(tenant_id, filters or {}).limit(1)).first()
    if st is None:
        st = Student(id=0, tenant_id=tenant_id, full_name="Sample Candidate", college="Sample College", passing_year=2024)
    c = Campaign(tenant_id=tenant_id, name="test", channel="email", course_id=course.id)
    ctx = context_for(c, st, course, None)
    return {"to_student": st.full_name, "subject": render(subject, ctx), "body": render(body, ctx)}
