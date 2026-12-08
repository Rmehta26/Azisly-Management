"""Undo an assignment: its leads that are still with the person it gave them to become unassigned again; leads
reassigned since are left alone; statuses and history stay."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Course, CourseLead, LeadAssignment, LeadAssignmentHistory, Student, Tenant


def test_undo_assignment(client, admin, employees):
    yatin, eshna = employees["Yatin"]["id"], employees["Eshna"]["id"]
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        course = db.scalar(select(Course).where(Course.tenant_id == tnt).limit(1))
        ids = []
        for i in range(4):
            st = Student(tenant_id=tnt, full_name=f"Undo Student {i}", email=f"undo{i}@example.org", email_valid=True,
                         qualification="MBA", data_source="test")
            db.add(st)
            db.flush()
            lead = CourseLead(tenant_id=tnt, student_id=st.id, course_id=course.id, status="new")
            db.add(lead)
            db.flush()
            ids.append(lead.id)
        db.commit()

    r = client.post("/api/assignments/confirm", headers=admin, json={
        "course_id": course.id, "lead_ids": ids, "employee_ids": [yatin], "method": "bulk"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    with SessionLocal() as db:
        db.get(CourseLead, ids[0]).status = "interested"  # work done on a lead stays after the undo
        db.commit()
    # one lead was moved to Eshna afterwards: the undo must not touch it
    assert client.post("/api/assignments/reassign", headers=admin, json={
        "lead_ids": [ids[3]], "to_employee_id": eshna, "reason": "Eshna knows this student", "notify": False}
    ).status_code == 200

    b = next(x for x in client.get("/api/assignments/batches", headers=admin).json() if x["id"] == bid)
    assert b["total_leads"] == 4 and b["still_assigned"] == 3 and b["undone"] is None

    assert client.post(f"/api/assignments/batches/{bid}/undo", headers=admin, json={"reason": " "}).status_code == 400
    r = client.post(f"/api/assignments/batches/{bid}/undo", headers=admin, json={"reason": "Wrong person"})
    assert r.status_code == 200, r.text
    assert r.json()["undone_leads"] == 3 and r.json()["still_assigned"] == 0 and r.json()["undone"]["leads"] == 3

    with SessionLocal() as db:
        leads = {i: db.get(CourseLead, i) for i in ids}
        assert [leads[i].assigned_employee_id for i in ids[:3]] == [None, None, None]
        assert leads[ids[3]].assigned_employee_id == eshna
        assert leads[ids[0]].status == "interested"
        assert not db.scalar(select(LeadAssignment.id).where(LeadAssignment.lead_id.in_(ids[:3]),
                                                             LeadAssignment.is_active.is_(True)))
        hist = db.scalars(select(LeadAssignmentHistory).where(LeadAssignmentHistory.lead_id == ids[1])
                          .order_by(LeadAssignmentHistory.id)).all()
        assert hist[-1].action == "unassigned" and "Wrong person" in hist[-1].reason

    # ---- company rule "assign engaged students only": bulk assignment picks only opened / clicked / replied
    from app.services.tenant_settings import update_tenant_settings
    with SessionLocal() as db:
        update_tenant_settings(db, tnt, {"assign_engaged_only": True})
        db.get(CourseLead, ids[1]).status = "opened"  # ids[0] is "interested", ids[2] still "email sent"-ish
        db.get(CourseLead, ids[2]).status = "email_sent"
        db.commit()
    try:
        assert client.post("/api/assignments/preview", headers=admin, json={
            "course_id": course.id, "lead_ids": ids[:3], "employee_ids": [yatin], "method": "bulk",
            "statuses": ["new"]}).status_code == 400  # non-engaged statuses refused
        p = client.post("/api/assignments/preview", headers=admin, json={
            "course_id": course.id, "lead_ids": ids[:3], "employee_ids": [yatin], "method": "bulk"}).json()
        assert p["total_to_assign"] == 1  # only the student who opened
        r = client.post("/api/assignments/confirm", headers=admin, json={
            "course_id": course.id, "lead_ids": ids[:3], "employee_ids": [yatin], "method": "bulk",
            "create_missing_leads": True})
        assert r.status_code == 200, r.text
        with SessionLocal() as db:
            assert [db.get(CourseLead, i).assigned_employee_id for i in ids[:3]] == [None, yatin, None]
    finally:
        with SessionLocal() as db:
            update_tenant_settings(db, tnt, {"assign_engaged_only": False})
            db.commit()

    # undoing again changes nothing; employees can't undo
    assert client.post(f"/api/assignments/batches/{bid}/undo", headers=admin, json={"reason": "again"}).json()["undone_leads"] == 0
    assert tnt
    from .conftest import EMP_PASS, login
    emp = login(client, "yatin@azisly.ai", EMP_PASS)
    assert client.post(f"/api/assignments/batches/{bid}/undo", headers=emp, json={"reason": "x"}).status_code == 403
