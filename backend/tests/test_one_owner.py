"""One salesperson per student: a student who is a lead for several courses is never given to two employees."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Course, CourseLead, Employee, Student, Tenant
from app.services import assignment as engine


def _setup(db, prefix="Owner"):
    t = db.scalar(select(Tenant))
    emps = []
    for n in (f"{prefix} Test A", f"{prefix} Test B", f"{prefix} Test C"):
        e = Employee(tenant_id=t.id, full_name=n, company_email=f"{n.lower().replace(' ', '.')}@example.org")
        db.add(e)
        emps.append(e)
    courses = [Course(tenant_id=t.id, code=f"{prefix[:3].upper()}-{i}", name=f"{prefix} course {i}") for i in (1, 2, 3)]
    db.add_all(courses)
    students = [Student(tenant_id=t.id, full_name=f"{prefix} student {i}", email=f"{prefix.lower()}.student{i}@example.org")
                for i in range(6)]
    db.add_all(students)
    db.flush()
    leads = {(s.id, c.id): CourseLead(tenant_id=t.id, student_id=s.id, course_id=c.id)
             for s in students for c in courses}
    db.add_all(leads.values())
    db.commit()
    return t, [e.id for e in emps], [c.id for c in courses], [s.id for s in students], leads


def _owners(db, student_ids):
    out = {}
    for sid, emp in db.execute(select(CourseLead.student_id, CourseLead.assigned_employee_id)
                               .where(CourseLead.student_id.in_(student_ids))).all():
        out.setdefault(sid, set()).add(emp)
    return out


def test_student_stays_with_one_salesperson(client):
    with SessionLocal() as db:
        t, (a, b, c), (c1, c2, c3), sids, leads = _setup(db)
        # Course 1 round-robin over A and B
        engine.confirm(db, t.id, None, {"course_id": c1, "employee_ids": [a, b], "method": "round_robin"})
        db.expire_all()
        first = {sid: db.get(CourseLead, leads[(sid, c1)].id).assigned_employee_id for sid in sids}
        assert set(first.values()) == {a, b}

        # Course 2, different team (B and C): every student goes back to the person who already has them
        p = engine.preview(db, t.id, {"course_id": c2, "employee_ids": [b, c], "method": "round_robin"})
        assert p["kept_with_current_owner"] == len(sids) and p["total_to_assign"] == len(sids)
        db.rollback()
        engine.confirm(db, t.id, None, {"course_id": c2, "employee_ids": [b, c], "method": "round_robin"})
        db.expire_all()
        owners = _owners(db, sids)
        assert all(len(v - {None}) == 1 for v in owners.values())
        assert {sid: next(iter(v - {None})) for sid, v in owners.items()} == first

        # Manual choice that would split a student is refused
        sid0 = sids[0]
        other = b if first[sid0] == a else a
        try:
            engine.confirm(db, t.id, None, {"lead_ids": [leads[(sid0, c3)].id], "employee_ids": [other],
                                            "method": "manual", "manual": {other: [leads[(sid0, c3)].id]}})
            raise AssertionError("split was allowed")
        except engine.AssignmentError as e:
            assert "only one salesperson" in str(e)
        db.rollback()

        # Reassigning one lead moves the student's other leads too
        engine.reassign(db, t.id, None, [leads[(sid0, c1)].id], c, "moved to C")
        db.expire_all()
        assert _owners(db, [sid0])[sid0] - {None} == {c}


def test_new_students_with_two_course_leads_in_one_batch_go_to_one_person(client):
    with SessionLocal() as db:
        t, (a, b, c), (c1, c2, c3), sids, leads = _setup(db, "Batch")
        ids = [leads[(s, cid)].id for s in sids for cid in (c1, c2)]
        engine.confirm(db, t.id, None, {"lead_ids": ids, "employee_ids": [a, b, c], "method": "equal"})
        db.expire_all()
        owners = _owners(db, sids)
        assert all(len(v - {None}) == 1 for v in owners.values())
        assert len({next(iter(v - {None})) for v in owners.values()}) == 3  # still spread across the team
