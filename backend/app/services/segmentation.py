"""Filter engine for students. A filter is a (possibly nested) group:

    {"op": "and" | "or", "conditions": [ {"field": "qualification", "operator": "in", "value": ["B.Tech"]},
                                          {"op": "or", "conditions": [...]} ]}

Supported fields: qualification, passing_year, college, location, course_interest, lead_status,
assigned_employee, has_email, has_phone, engagement, interest_level, data_source, search, needs_review.
Lead-related conditions can be scoped to a course with "course_id" in the condition.
"""
from __future__ import annotations

from sqlalchemy import and_, exists, func, not_, or_, select
from sqlalchemy.sql.elements import ColumnElement

from ..models import CourseLead, EmailEvent, Student


class FilterError(ValueError):
    pass


def _as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _text_cond(col, operator: str, value):
    vals = [str(x).strip() for x in _as_list(value) if str(x).strip()]
    if not vals:
        return None
    if operator in ("in", "eq", "equals"):
        return func.lower(col).in_([v.lower() for v in vals])
    if operator in ("not_in", "neq"):
        return or_(col.is_(None), func.lower(col).not_in([v.lower() for v in vals]))
    if operator == "contains":
        return or_(*[col.ilike(f"%{v}%") for v in vals])
    raise FilterError(f"Unsupported operator {operator}")


def _lead_exists(tenant_id: int, *conds, course_id=None):
    q = select(CourseLead.id).where(CourseLead.student_id == Student.id, CourseLead.tenant_id == tenant_id, *conds)
    if course_id:
        q = q.where(CourseLead.course_id == int(course_id))
    return exists(q)


def build_condition(tenant_id: int, node: dict) -> ColumnElement | None:
    if not node:
        return None
    if "conditions" in node:
        parts = [c for c in (build_condition(tenant_id, n) for n in node.get("conditions", [])) if c is not None]
        if not parts:
            return None
        return or_(*parts) if node.get("op", "and").lower() == "or" else and_(*parts)

    field, op, value = node.get("field"), node.get("operator", "in"), node.get("value")
    course_id = node.get("course_id")

    if field == "student_id":  # used for "select all, then untick a few" (operator not_in)
        vals = [int(v) for v in _as_list(value)]
        if not vals:
            return None
        return Student.id.not_in(vals) if op == "not_in" else Student.id.in_(vals)
    if field == "qualification":
        vals = _as_list(value)
        if not vals:
            return None
        return Student.qualification.in_(vals) if op != "not_in" else Student.qualification.not_in(vals)
    if field == "passing_year":
        if op == "between":
            lo, hi = (value or [None, None]) + [None] * (2 - len(value or []))
            conds = []
            if lo is not None:
                conds.append(Student.passing_year >= int(lo))
            if hi is not None:
                conds.append(Student.passing_year <= int(hi))
            return and_(*conds) if conds else None
        vals = _as_list(value)
        if not vals:
            return None
        years = [int(v) for v in vals if str(v).lower() != "unknown"]
        conds = []
        if years:
            conds.append(Student.passing_year.in_(years))
        if any(str(v).lower() == "unknown" for v in vals):
            conds.append(Student.passing_year.is_(None))
        c = or_(*conds)
        return not_(c) if op == "not_in" else c
    if field == "college":
        return _text_cond(Student.college, op, value)
    if field == "location":
        return _text_cond(Student.location, op, value)
    if field == "data_source":
        return _text_cond(Student.data_source, op, value)
    if field == "search":
        v = str(value or "").strip()
        if not v:
            return None
        digits = "".join(ch for ch in v if ch.isdigit())
        conds = [Student.full_name.ilike(f"%{v}%"), Student.email.ilike(f"%{v.lower()}%")]
        if len(digits) >= 4:
            conds.append(Student.mobile.like(f"%{digits}%"))
        return or_(*conds)
    if field == "has_email":
        c = and_(Student.email.is_not(None), Student.email_valid.is_(True))
        return c if value in (True, "true", "yes", 1) else not_(c)
    if field == "has_phone":
        c = and_(Student.mobile.is_not(None), Student.mobile_valid.is_(True))
        return c if value in (True, "true", "yes", 1) else not_(c)
    if field == "needs_review":
        return Student.needs_review.is_(value in (True, "true", "yes", 1))
    if field == "course_interest":
        vals = [str(v) for v in _as_list(value)]
        conds = []
        for v in vals:
            if v in ("none", "not_assigned"):
                conds.append(not_(_lead_exists(tenant_id)))
            elif v == "multiple":
                cnt = (select(func.count(CourseLead.id))
                       .where(CourseLead.student_id == Student.id, CourseLead.tenant_id == tenant_id)
                       .scalar_subquery())
                conds.append(cnt >= 2)
            else:
                conds.append(_lead_exists(tenant_id, CourseLead.course_id == int(v)))
        if not conds:
            return None
        return or_(*conds) if op != "all" else and_(*conds)
    if field == "lead_status":
        vals = _as_list(value)
        return _lead_exists(tenant_id, CourseLead.status.in_(vals), course_id=course_id) if vals else None
    if field == "interest_level":
        vals = _as_list(value)
        return _lead_exists(tenant_id, CourseLead.interest_level.in_(vals), course_id=course_id) if vals else None
    if field == "assigned_employee":
        vals = _as_list(value)
        conds = []
        ids = [int(v) for v in vals if str(v) not in ("unassigned", "none")]
        if ids:
            conds.append(_lead_exists(tenant_id, CourseLead.assigned_employee_id.in_(ids), course_id=course_id))
        if any(str(v) in ("unassigned", "none") for v in vals):
            conds.append(_lead_exists(tenant_id, CourseLead.assigned_employee_id.is_(None), course_id=course_id))
        return or_(*conds) if conds else None
    if field == "engagement":
        vals = _as_list(value)  # opened | clicked | responded | bounced | unsubscribed | no_engagement
        conds = []
        for v in vals:
            if v == "no_engagement":
                conds.append(not_(exists(select(EmailEvent.id).where(
                    EmailEvent.student_id == Student.id,
                    EmailEvent.event_type.in_(["opened", "clicked", "responded"])))))
            else:
                conds.append(exists(select(EmailEvent.id).where(
                    EmailEvent.student_id == Student.id, EmailEvent.event_type == v)))
        return or_(*conds) if conds else None
    raise FilterError(f"Unknown filter field: {field}")


def student_query(tenant_id: int, filters: dict | None):
    q = select(Student).where(Student.tenant_id == tenant_id)
    cond = build_condition(tenant_id, filters or {})
    if cond is not None:
        q = q.where(cond)
    return q


def simple_filters_to_spec(params: dict) -> dict:
    """Convert flat query params (as used by the Student Database screen) into a filter spec (AND)."""
    conds = []
    mapping = {
        "q": ("search", "eq"), "qualification": ("qualification", "in"),
        "passing_year": ("passing_year", "in"), "college": ("college", "contains"),
        "location": ("location", "contains"), "course_interest": ("course_interest", "in"),
        "lead_status": ("lead_status", "in"), "assigned_employee": ("assigned_employee", "in"),
        "has_email": ("has_email", "eq"), "has_phone": ("has_phone", "eq"),
        "engagement": ("engagement", "in"), "interest_level": ("interest_level", "in"),
        "needs_review": ("needs_review", "eq"),
    }
    for key, (field, op) in mapping.items():
        v = params.get(key)
        if v in (None, "", []):
            continue
        conds.append({"field": field, "operator": op, "value": v})
    if params.get("year_from") or params.get("year_to"):
        conds.append({"field": "passing_year", "operator": "between",
                      "value": [params.get("year_from"), params.get("year_to")]})
    return {"op": "and", "conditions": conds}
