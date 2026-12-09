"""Presentation dashboard: engagement funnel (furthest step ever reached), team table and live activity."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Course, CourseLead, Student, Tenant
from app.services.leads import change_status


def test_engagement_dashboard(client, admin, employees):
    yatin = employees["Yatin"]["id"]
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        course = Course(tenant_id=tnt, code="FUN-1", name="Funnel Course", status="active")
        db.add(course)
        db.flush()
        # path of each student through the funnel; the last one opened, then said not interested
        paths = [["email_sent"], ["email_sent", "opened"], ["email_sent", "opened", "link_clicked"],
                 ["email_sent", "opened", "link_clicked", "responded", "interested", "converted"],
                 ["email_sent", "opened", "not_interested"]]
        for i, path in enumerate(paths):
            st = Student(tenant_id=tnt, full_name=f"Funnel Student {i}", email=f"funnel{i}@example.org",
                         email_valid=True, data_source="test")
            db.add(st)
            db.flush()
            lead = CourseLead(tenant_id=tnt, student_id=st.id, course_id=course.id, status="new",
                              assigned_employee_id=yatin if i == 2 else None)
            db.add(lead)
            db.flush()
            for s in path:
                change_status(db, lead, s, None, source="mergo")
        db.commit()
        cid = course.id

    r = client.get("/api/analytics/engagement", headers=admin)
    assert r.status_code == 200, r.text
    d = r.json()
    row = next(c for c in d["funnel"]["courses"] if c["course_id"] == cid)
    assert {k: row[k] for k in d["funnel"]["steps"]} == {
        "reached": 5, "opened": 4, "clicked": 2, "replied": 1, "interested": 1, "converted": 1}
    assert row["engaged_assigned"] == 1 and row["engaged_unassigned"] == 3
    assert d["trend"]["current"]["converted"] >= 1
    assert any(e["employee_name"] == "Yatin" for e in d["team"])
    kinds = {(a["student"], a["kind"]) for a in d["activity"]}
    assert ("Funnel Student 3", "converted") in kinds and ("Funnel Student 1", "opened") in kinds

    from .conftest import EMP_PASS, login
    emp = login(client, "yatin@azisly.ai", EMP_PASS)
    assert client.get("/api/analytics/engagement", headers=emp).status_code == 403
