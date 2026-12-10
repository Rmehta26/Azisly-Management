"""Lead Assignment Engine.

Guarantees (enforced at three levels):
1. Application: only leads with no current owner are eligible for automatic assignment.
2. Atomic compare-and-set: UPDATE ... WHERE assigned_employee_id IS NULL; if fewer rows change than
   planned, another operation got there first and the whole batch is rolled back.
3. Database: partial unique index uq_one_active_assignment_per_lead (one active assignment per lead).
Assignment rows are never deleted; reassignment deactivates the old row and inserts a new one.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from ..models import (
    AssignmentBatch, Course, CourseLead, Employee, LeadAssignment, LeadAssignmentHistory, Student, Tenant,
)
from .leads import create_leads_for_students
from .segmentation import build_condition

METHODS = ("manual", "round_robin", "equal", "custom", "bulk")


class AssignmentError(ValueError):
    pass


class AssignmentConflict(AssignmentError):
    pass


def _chunks(seq, n=500):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


# --------------------------------------------------------------------------- selection
def select_candidate_leads(db: Session, tenant_id: int, *, course_id: int | None, lead_ids: list[int] | None,
                           student_filters: dict | None, statuses: list[str] | None = None,
                           max_leads: int | None = None, create_missing: bool = False) -> dict:
    """Resolve the selection to (eligible unassigned lead ids, already-assigned ids)."""
    if create_missing:
        if not course_id:
            raise AssignmentError("Select a course to create missing leads")
        q = select(Student.id).where(Student.tenant_id == tenant_id)
        cond = build_condition(tenant_id, student_filters or {})  # no filters = every student
        if cond is not None:
            q = q.where(cond)
        create_leads_for_students(db, tenant_id, course_id, list(db.scalars(q).all()), source="assignment")

    q = select(CourseLead.id, CourseLead.assigned_employee_id).where(CourseLead.tenant_id == tenant_id)
    if course_id:
        q = q.where(CourseLead.course_id == course_id)
    if lead_ids is not None:
        if not lead_ids:
            return {"eligible": [], "already_assigned": [], "not_found": []}
        q = q.where(CourseLead.id.in_(lead_ids))
    if student_filters:
        cond = build_condition(tenant_id, student_filters)
        if cond is not None:
            q = q.join(Student, Student.id == CourseLead.student_id).where(cond)
    if statuses:
        q = q.where(CourseLead.status.in_(statuses))
    rows = db.execute(q.order_by(CourseLead.id)).all()
    eligible = [r[0] for r in rows if r[1] is None]
    assigned = [r[0] for r in rows if r[1] is not None]
    not_found = sorted(set(lead_ids) - {r[0] for r in rows}) if lead_ids is not None else []
    if max_leads is not None:
        eligible = eligible[: int(max_leads)]
    return {"eligible": eligible, "already_assigned": assigned, "not_found": not_found}


# --------------------------------------------------------------------------- planning
def plan_distribution(lead_ids: list[int], employee_ids: list[int], method: str,
                      custom_counts: dict[int, int] | None = None,
                      manual: dict[int, list[int]] | None = None, rr_start: int = 0) -> "OrderedDict[int, list[int]]":
    if method not in METHODS:
        raise AssignmentError(f"Unknown assignment method '{method}'")
    if not employee_ids:
        raise AssignmentError("Select at least one employee")
    if len(set(employee_ids)) != len(employee_ids):
        raise AssignmentError("Duplicate employee in selection")
    plan: OrderedDict[int, list[int]] = OrderedDict((e, []) for e in employee_ids)
    n, k = len(lead_ids), len(employee_ids)

    if method == "bulk":
        if k != 1:
            raise AssignmentError("Bulk assignment assigns all selected leads to exactly one employee")
        plan[employee_ids[0]] = list(lead_ids)
    elif method == "equal":
        base, extra = divmod(n, k)
        pos = 0
        for i, e in enumerate(employee_ids):
            size = base + (1 if i < extra else 0)
            plan[e] = lead_ids[pos:pos + size]
            pos += size
    elif method == "round_robin":
        order = employee_ids[rr_start % k:] + employee_ids[: rr_start % k]
        for i, lid in enumerate(lead_ids):
            plan[order[i % k]].append(lid)
    elif method == "custom":
        counts = {int(e): int(c) for e, c in (custom_counts or {}).items()}
        if set(counts) - set(employee_ids):
            raise AssignmentError("Custom counts reference employees not in the selection")
        if any(c < 0 for c in counts.values()):
            raise AssignmentError("Counts cannot be negative")
        total = sum(counts.get(e, 0) for e in employee_ids)
        if total > n:
            raise AssignmentError(f"Requested {total} leads but only {n} unassigned leads are available")
        pos = 0
        for e in employee_ids:
            c = counts.get(e, 0)
            plan[e] = lead_ids[pos:pos + c]
            pos += c
    elif method == "manual":
        manual = {int(e): [int(x) for x in ids] for e, ids in (manual or {}).items()}
        if set(manual) - set(employee_ids):
            raise AssignmentError("Manual mapping references employees not in the selection")
        allowed = set(lead_ids)
        seen: set[int] = set()
        for e in employee_ids:
            ids = manual.get(e, [])
            bad = [i for i in ids if i not in allowed]
            if bad:
                raise AssignmentError(f"Leads {bad[:10]} are not eligible (already assigned or not in selection)")
            dup = seen & set(ids)
            if dup:
                raise AssignmentError(f"Leads {sorted(dup)[:10]} appear under more than one employee")
            seen |= set(ids)
            plan[e] = ids
    return plan


# --------------------------------------------------------------------------- one salesperson per student
# A student can be a lead for several courses. All of a student's leads go to ONE salesperson, so two employees
# never call the same student: a new lead of a student who already has an owner goes to that owner.
def _lead_students(db: Session, lead_ids: list[int]) -> dict[int, int]:
    out: dict[int, int] = {}
    for part in _chunks(list(lead_ids), 900):
        out.update(db.execute(select(CourseLead.id, CourseLead.student_id).where(CourseLead.id.in_(part))).all())
    return out


def student_owners(db: Session, tenant_id: int, student_ids) -> dict[int, int]:
    """student id -> the active employee who already handles that student (most recent assignment)."""
    owner: dict[int, int] = {}
    for part in _chunks(list(set(student_ids)), 900):
        for sid, emp in db.execute(select(CourseLead.student_id, CourseLead.assigned_employee_id).where(
                CourseLead.tenant_id == tenant_id, CourseLead.student_id.in_(part),
                CourseLead.assigned_employee_id.is_not(None)).order_by(CourseLead.assigned_at.desc())).all():
            owner.setdefault(sid, emp)
    if not owner:
        return {}
    active = set(db.scalars(select(Employee.id).where(Employee.tenant_id == tenant_id, Employee.status == "active",
                                                      Employee.id.in_(set(owner.values())))).all())
    return {s: e for s, e in owner.items() if e in active}


def build_plan(db: Session, tenant_id: int, eligible: list[int], req: dict, rr_start: int):
    """plan_distribution, keeping every student with a single salesperson. Returns (plan, kept_with_owner)."""
    lead_student = _lead_students(db, eligible)
    owner = student_owners(db, tenant_id, lead_student.values())
    if req["method"] == "manual":  # the admin chose explicitly: refuse a choice that splits a student
        chosen: dict[int, int] = {}
        for e, ids in (req.get("manual") or {}).items():
            for lid in ids:
                chosen[int(lid)] = int(e)
        per_student: dict[int, set] = {}
        for lid, e in chosen.items():
            if lid in lead_student:
                per_student.setdefault(lead_student[lid], set()).add(e)
        for sid, emps in per_student.items():
            if len(emps) > 1 or (sid in owner and owner[sid] not in emps):
                raise AssignmentError("A candidate can be handled by only one salesperson. Candidate "
                                      f"{sid} already belongs to another employee or is split between two.")
        return plan_distribution(eligible, req["employee_ids"], "manual", manual=req.get("manual")), 0
    sticky = [l for l in eligible if lead_student.get(l) in owner]
    first: dict[int, int] = {}
    reps: list[int] = []
    followers: dict[int, list[int]] = {}
    for l in eligible:
        sid = lead_student.get(l)
        if sid in owner:
            continue
        if sid in first:
            followers.setdefault(first[sid], []).append(l)  # same student, another course: same person
        else:
            first[sid] = l
            reps.append(l)
    plan = plan_distribution(reps, req["employee_ids"], req["method"], req.get("custom_counts"), None,
                             rr_start=rr_start)
    for e in list(plan):
        plan[e] = [x for l in plan[e] for x in [l, *followers.get(l, [])]]
    for l in sticky:
        plan.setdefault(owner[lead_student[l]], []).append(l)
    return plan, len(sticky)


def _active_employees(db: Session, tenant_id: int, employee_ids: list[int]) -> dict[int, Employee]:
    emps = {e.id: e for e in db.scalars(select(Employee).where(
        Employee.tenant_id == tenant_id, Employee.id.in_(employee_ids))).all()}
    missing = set(employee_ids) - set(emps)
    if missing:
        raise AssignmentError(f"Employees not found: {sorted(missing)}")
    inactive = [e.full_name for e in emps.values() if e.status != "active"]
    if inactive:
        raise AssignmentError(f"Inactive employees cannot receive leads: {', '.join(inactive)}")
    return emps


def preview(db: Session, tenant_id: int, req: dict) -> dict:
    sel = select_candidate_leads(db, tenant_id, course_id=req.get("course_id"), lead_ids=req.get("lead_ids"),
                                 student_filters=req.get("student_filters"), statuses=req.get("statuses"),
                                 max_leads=req.get("max_leads"),
                                 # leads created here are rolled back by the caller after preview
                                 create_missing=bool(req.get("create_missing_leads")))
    emps = _active_employees(db, tenant_id, req["employee_ids"])
    tenant = db.get(Tenant, tenant_id)
    plan, kept = build_plan(db, tenant_id, sel["eligible"], req, (tenant.settings or {}).get("rr_pointer", 0))
    extra = [e for e in plan if e not in emps]
    if extra:
        emps.update(_active_employees(db, tenant_id, extra))
    assigned_total = sum(len(v) for v in plan.values())
    return {
        "method": req["method"],
        "eligible_unassigned": len(sel["eligible"]),
        "already_assigned_excluded": len(sel["already_assigned"]),
        "kept_with_current_owner": kept,
        "not_found": sel["not_found"],
        "total_to_assign": assigned_total,
        "left_unassigned": len(sel["eligible"]) - assigned_total,
        "distribution": [{"employee_id": e, "employee_name": emps[e].full_name,
                          "company_email": emps[e].company_email, "count": len(ids),
                          "sample_lead_ids": ids[:5]} for e, ids in plan.items()],
    }


def confirm(db: Session, tenant_id: int, user_id: int, req: dict) -> AssignmentBatch:
    """Execute an assignment atomically. Raises AssignmentConflict if any lead was taken concurrently."""
    try:
        sel = select_candidate_leads(db, tenant_id, course_id=req.get("course_id"), lead_ids=req.get("lead_ids"),
                                     student_filters=req.get("student_filters"), statuses=req.get("statuses"),
                                     max_leads=req.get("max_leads"),
                                     create_missing=bool(req.get("create_missing_leads")))
        emps = _active_employees(db, tenant_id, req["employee_ids"])
        tenant = db.get(Tenant, tenant_id)
        rr_start = (tenant.settings or {}).get("rr_pointer", 0)
        plan, _kept = build_plan(db, tenant_id, sel["eligible"], req, rr_start)
        total = sum(len(v) for v in plan.values())
        if total == 0:
            raise AssignmentError("No unassigned leads matched the selection")
        expected = req.get("expected_total")
        if expected is not None and int(expected) != total:
            raise AssignmentConflict(f"Selection changed since preview (preview {expected}, now {total}). "
                                     "Please preview again.")
        now = datetime.now(timezone.utc)
        batch = AssignmentBatch(tenant_id=tenant_id, method=req["method"], course_id=req.get("course_id"),
                                total_leads=total, created_by=user_id,
                                plan={str(e): len(ids) for e, ids in plan.items()})
        db.add(batch)
        db.flush()
        for emp_id, ids in plan.items():
            for part in _chunks(ids):
                # Atomic compare-and-set: only claims leads that are still unowned.
                res = db.execute(update(CourseLead)
                                 .where(CourseLead.tenant_id == tenant_id, CourseLead.id.in_(part),
                                        CourseLead.assigned_employee_id.is_(None))
                                 .values(assigned_employee_id=emp_id, assigned_at=now, updated_at=now)
                                 .execution_options(synchronize_session=False))
                if res.rowcount != len(part):
                    raise AssignmentConflict("Some leads were assigned by another operation in the meantime. "
                                             "Nothing was assigned; please preview again.")
                db.add_all([LeadAssignment(tenant_id=tenant_id, lead_id=lid, employee_id=emp_id,
                                           batch_id=batch.id, method=req["method"], assigned_by=user_id,
                                           assigned_at=now) for lid in part])
                db.add_all([LeadAssignmentHistory(tenant_id=tenant_id, lead_id=lid, action="assigned",
                                                  to_employee_id=emp_id, batch_id=batch.id,
                                                  performed_by=user_id, created_at=now) for lid in part])
            db.flush()
        if req["method"] == "round_robin":
            tenant.settings = {**(tenant.settings or {}),
                               "rr_pointer": (rr_start + total) % len(req["employee_ids"])}
        db.commit()
        return batch
    except IntegrityError as exc:
        db.rollback()
        raise AssignmentConflict("A lead already has an active owner (database constraint). "
                                 "Nothing was assigned.") from exc
    except OperationalError as exc:  # lock/serialization failure from a concurrent assignment
        db.rollback()
        raise AssignmentConflict("Another assignment was running at the same time. Nothing was assigned; "
                                 "please preview again.") from exc
    except Exception:
        db.rollback()
        raise


def still_assigned_by_batch(db: Session, tenant_id: int, batch_ids: list[int]) -> dict[int, int]:
    """How many leads each batch still owns (not reassigned / unassigned since)."""
    from sqlalchemy import func
    if not batch_ids:
        return {}
    return dict(db.execute(select(LeadAssignment.batch_id, func.count()).where(
        LeadAssignment.tenant_id == tenant_id, LeadAssignment.batch_id.in_(batch_ids),
        LeadAssignment.is_active.is_(True)).group_by(LeadAssignment.batch_id)).all())


def undo_batch(db: Session, tenant_id: int, user_id: int, batch_id: int, reason: str) -> int:
    """Unassign every lead this batch gave out that still belongs to the same person (leads reassigned since are
    left alone). Students' statuses, notes and follow-ups stay; assignment history records the undo.
    Done in bulk so a 37k-lead batch takes seconds."""
    if not reason or not reason.strip():
        raise AssignmentError("A reason is required to undo an assignment")
    batch = db.get(AssignmentBatch, batch_id)
    if not batch or batch.tenant_id != tenant_id:
        raise AssignmentError("Assignment not found")
    rows = db.execute(select(LeadAssignment.id, LeadAssignment.lead_id, LeadAssignment.employee_id).where(
        LeadAssignment.tenant_id == tenant_id, LeadAssignment.batch_id == batch_id,
        LeadAssignment.is_active.is_(True))).all()
    now = datetime.now(timezone.utc)
    undone = 0
    try:
        for part in _chunks(rows, 900):
            by_emp: dict[int, list[tuple[int, int]]] = {}
            for aid, lid, emp in part:
                by_emp.setdefault(emp, []).append((aid, lid))
            for emp, items in by_emp.items():
                lids = [lid for _, lid in items]
                # only leads still owned by that person (a later reassignment wins)
                owned = set(db.scalars(select(CourseLead.id).where(
                    CourseLead.id.in_(lids), CourseLead.assigned_employee_id == emp)).all())
                if not owned:
                    continue
                aids = [aid for aid, lid in items if lid in owned]
                db.execute(update(LeadAssignment).where(LeadAssignment.id.in_(aids))
                           .values(is_active=False, ended_at=now, end_reason=f"Undo: {reason}")
                           .execution_options(synchronize_session=False))
                db.execute(update(CourseLead).where(CourseLead.id.in_(owned), CourseLead.assigned_employee_id == emp)
                           .values(assigned_employee_id=None, assigned_at=None, updated_at=now)
                           .execution_options(synchronize_session=False))
                db.add_all(LeadAssignmentHistory(tenant_id=tenant_id, lead_id=lid, action="unassigned",
                                                 from_employee_id=emp, to_employee_id=None,
                                                 reason=f"Undo of assignment #{batch_id}: {reason}",
                                                 batch_id=batch_id, performed_by=user_id, created_at=now)
                           for lid in owned)
                undone += len(owned)
            db.flush()
        batch.plan = {**(batch.plan or {}), "undone": {"at": now.isoformat(), "by": user_id, "leads": undone,
                                                       "reason": reason}}
        db.commit()
    except Exception:
        db.rollback()
        raise
    return undone


def reassign(db: Session, tenant_id: int, user_id: int, lead_ids: list[int], to_employee_id: int | None,
             reason: str) -> AssignmentBatch | None:
    """Authorized manual reassignment (or unassignment when to_employee_id is None). Reason is mandatory."""
    if not reason or not reason.strip():
        raise AssignmentError("A reason is required for manual reassignment")
    if to_employee_id is not None:
        _active_employees(db, tenant_id, [to_employee_id])
    found = db.scalars(select(CourseLead.id).where(CourseLead.tenant_id == tenant_id, CourseLead.id.in_(lead_ids))).all()
    if len(found) != len(set(lead_ids)):
        raise AssignmentError("Some leads were not found")
    ids = set(lead_ids)
    if to_employee_id is not None:
        # one salesperson per student: the student's other owned course leads move along
        sids = set(_lead_students(db, list(ids)).values())
        for part in _chunks(list(sids), 900):
            ids |= set(db.scalars(select(CourseLead.id).where(
                CourseLead.tenant_id == tenant_id, CourseLead.student_id.in_(part),
                CourseLead.assigned_employee_id.is_not(None))).all())
    leads = db.scalars(select(CourseLead).where(CourseLead.tenant_id == tenant_id, CourseLead.id.in_(ids))
                       .with_for_update().order_by(CourseLead.id)).all()
    now = datetime.now(timezone.utc)
    try:
        batch = None
        if to_employee_id is not None:
            batch = AssignmentBatch(tenant_id=tenant_id, method="reassignment", total_leads=0,
                                    created_by=user_id, plan={"reason": reason})
            db.add(batch)
            db.flush()
        moved = 0
        for lead in leads:
            old = lead.assigned_employee_id
            if old == to_employee_id:
                continue
            db.execute(update(LeadAssignment)
                       .where(LeadAssignment.lead_id == lead.id, LeadAssignment.is_active.is_(True))
                       .values(is_active=False, ended_at=now, end_reason=reason)
                       .execution_options(synchronize_session=False))
            res = db.execute(update(CourseLead)
                             .where(CourseLead.id == lead.id,
                                    CourseLead.assigned_employee_id.is_(None) if old is None
                                    else CourseLead.assigned_employee_id == old)
                             .values(assigned_employee_id=to_employee_id,
                                     assigned_at=now if to_employee_id else None, updated_at=now)
                             .execution_options(synchronize_session=False))
            if res.rowcount != 1:
                raise AssignmentConflict(f"Lead {lead.id} changed owner concurrently; nothing was changed")
            if to_employee_id is not None:
                db.add(LeadAssignment(tenant_id=tenant_id, lead_id=lead.id, employee_id=to_employee_id,
                                      batch_id=batch.id, method="reassignment", assigned_by=user_id,
                                      assigned_at=now))
            db.add(LeadAssignmentHistory(tenant_id=tenant_id, lead_id=lead.id,
                                         action="reassigned" if (old and to_employee_id) else
                                         ("assigned" if to_employee_id else "unassigned"),
                                         from_employee_id=old, to_employee_id=to_employee_id, reason=reason,
                                         batch_id=batch.id if batch else None, performed_by=user_id))
            db.flush()
            moved += 1
        if batch:
            batch.total_leads = moved
            if moved == 0:
                db.delete(batch)
                batch = None
        db.commit()
        return batch
    except IntegrityError as exc:
        db.rollback()
        raise AssignmentConflict("Constraint violation during reassignment; nothing was changed") from exc
    except Exception:
        db.rollback()
        raise


def lead_history(db: Session, tenant_id: int, lead_id: int) -> list[LeadAssignment]:
    return db.scalars(select(LeadAssignment).where(LeadAssignment.tenant_id == tenant_id,
                                                   LeadAssignment.lead_id == lead_id)
                      .order_by(LeadAssignment.assigned_at)).all()


def active_owner_violations(db: Session, tenant_id: int) -> int:
    """Integrity check: leads with more than one active assignment (should always be 0)."""
    sub = (select(LeadAssignment.lead_id).where(LeadAssignment.tenant_id == tenant_id,
                                                LeadAssignment.is_active.is_(True))
           .group_by(LeadAssignment.lead_id).having(func.count() > 1).subquery())
    return db.scalar(select(func.count()).select_from(sub)) or 0
