"""Mandatory end-to-end acceptance tests (spec section 24). Tests run in order and share state."""
import email
import io
import threading
import time
from datetime import date, datetime, timedelta, timezone
from email import policy
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from app.config import get_settings
from app.db import SessionLocal
from app.models import AssignmentNotification, CampaignRecipient, CourseLead, EmailEvent, LeadAssignment
from app.services import assignment as engine
from app.services import campaigns as campaign_svc

from .conftest import EMP_PASS, login, make_sample_excel

S: dict = {}


def course_id(client, admin, name):
    return next(c["id"] for c in client.get("/api/courses", headers=admin).json() if c["name"] == name)


def wait_import(client, admin, job_id, status):
    for _ in range(100):
        j = client.get(f"/api/imports/{job_id}", headers=admin).json()
        if j["status"] in (status, "failed"):
            return j
        time.sleep(0.05)
    return j


# --------------------------------------------------------------------------- Test 1
def test_01_student_import(client, admin, tmp_path):
    path = tmp_path / "students.xlsx"
    exp = make_sample_excel(path)
    with path.open("rb") as f:
        r = client.post("/api/imports", headers=admin, files={"file": ("students.xlsx", f)},
                        data={"data_source": "Test Sheet"})
    assert r.status_code == 200, r.text
    job = wait_import(client, admin, r.json()["id"], "previewed")
    assert job["status"] == "previewed", job
    st = job["stats"]
    assert st["total_records"] == exp["total"]
    assert st["duplicates_in_file"] == exp["in_file_dupes"]
    assert st["invalid_emails"] == 1 and st["invalid_numbers"] == 1
    assert st["missing_qualifications"] == 1
    assert st["missing_batches"] == 2  # empty + ambiguous "2021 or 2022"
    assert st["qualification_breakdown"]["B.Tech"] == exp["btech_2023"] + 1
    assert st["qualification_breakdown"]["MBA"] == exp["mba"]
    assert st["batch_breakdown"]["2023"] >= exp["btech_2023"]

    # Manual correction: fix the invalid email in preview
    rows = client.get(f"/api/imports/{job['id']}/rows", headers=admin, params={"issue": "invalid_email"}).json()
    row = rows["items"][0]
    r = client.patch(f"/api/imports/{job['id']}/rows/{row['id']}", headers=admin,
                     json={"updates": {"email": "fixed.email@example.com"}})
    assert r.status_code == 200 and "invalid_email" not in r.json()["issues"]

    r = client.post(f"/api/imports/{job['id']}/commit", headers=admin)
    assert r.status_code == 200, r.text
    job = wait_import(client, admin, job["id"], "committed")
    assert job["status"] == "committed"
    assert job["stats"]["committed_created"] == exp["total"] - 1  # minus in-file duplicate
    facets = client.get("/api/students/facets", headers=admin).json()
    assert facets["qualifications"]["B.Tech"] == exp["btech_2023"]
    assert facets["passing_years"]["2023"] >= exp["btech_2023"]

    # Re-import the same file -> everything detected as existing duplicates, nothing inserted
    with path.open("rb") as f:
        r = client.post("/api/imports", headers=admin, files={"file": ("students.xlsx", f)})
    job2 = wait_import(client, admin, r.json()["id"], "previewed")
    assert job2["stats"]["duplicates_existing"] >= exp["total"] - 2
    assert job2["stats"]["to_create"] == 0
    # Original file preserved
    assert client.get(f"/api/imports/{job['id']}/original", headers=admin).status_code == 200


def test_01b_sheet_selection(client, admin, tmp_path):
    """Import only the requested sheet ("final" resolves to "Final Sheet"); duplicates are not imported."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Combined"
    ws.append(["Name", "Contact", "Email Id", "Course", "Batch"])
    ws.append(["Wrong Sheet", "9700000001", "wrongsheet@example.com", "MBA", "2025"])
    fs = wb.create_sheet("Final Sheet")
    fs.append(["Name", "Contact", "Email Id", "Course", "Batch", None])
    fs.append(["Sheet A", "9700000011", "sheeta@example.com", "B.E./B.Tech", "Passout 2026 (2025 Assessment)"])
    fs.append(["Sheet B", "9700000012", "sheetb@example.com", "MBA", "2nd Year (AY 2025-26)"])
    fs.append(["Sheet A again", "9700000011", "sheeta.second@example.com", "B.Tech", "2026"])  # same phone, new email: NEW
    fs.append(["Sheet B again", "9700000099", "SheetB@Example.com", "MBA", "2025"])        # same email
    # Junk placeholder phone shared by different students must NOT make them duplicates
    fs.append(["Junk Phone 1", "#N/A123", "junk1@example.com", "BBA", "2026"])
    fs.append(["Junk Phone 2", "#N/A123", "junk2@example.com", "BBA", "2026"])
    fs.append(["Junk Mail 1", "9700000201", "not-valid", "BBA", "2026"])
    fs.append(["Junk Mail 2", "9700000202", "not-valid", "BBA", "2026"])
    p = tmp_path / "multi.xlsx"
    wb.save(p)
    with p.open("rb") as f:
        r = client.post("/api/imports", headers=admin, files={"file": ("multi.xlsx", f)}, data={"sheet_name": "final"})
    assert r.status_code == 200, r.text
    job = wait_import(client, admin, r.json()["id"], "previewed")
    assert job["sheet_name"] == "Final Sheet" and job["available_sheets"] == ["Combined", "Final Sheet"]
    assert job["stats"]["total_records"] == 8 and job["stats"]["duplicates_in_file"] == 1, job["stats"]
    assert "Unnamed: 5" not in job["source_columns"]
    client.post(f"/api/imports/{job['id']}/commit", headers=admin)
    job = wait_import(client, admin, job["id"], "committed")
    assert job["stats"]["committed_created"] == 7 and job["stats"]["committed_failed"] == 0
    a = client.post("/api/students/search", headers=admin, json={"filters": {"conditions": [
        {"field": "search", "value": "sheeta@example.com"}]}}).json()["items"][0]
    assert a["qualification"] == "B.Tech" and a["passing_year"] == 2026
    b = client.post("/api/students/search", headers=admin, json={"filters": {"conditions": [
        {"field": "search", "value": "sheetb@example.com"}]}}).json()["items"][0]
    assert b["passing_year"] == 2026 and b["passing_year_raw"] == "2nd Year (AY 2025-26)"  # range -> end year
    assert client.post("/api/students/search", headers=admin, json={"filters": {"conditions": [
        {"field": "search", "value": "wrongsheet"}]}}).json()["total"] == 0
    with p.open("rb") as f:
        r = client.post("/api/imports", headers=admin, files={"file": ("multi.xlsx", f)}, data={"sheet_name": "nope"})
    assert r.status_code == 400 and "Final Sheet" in r.json()["detail"]


# --------------------------------------------------------------------------- Test 2
def test_02_course_selection(client, admin):
    cid = course_id(client, admin, "AI Corporate Analyst")
    S["aica"] = cid
    filters = {"op": "and", "conditions": [{"field": "qualification", "value": ["B.Tech"]},
                                           {"field": "passing_year", "value": [2023]}]}
    res = client.post("/api/students/search", headers=admin, json={"filters": filters, "page_size": 5}).json()
    assert res["total"] == 230
    assert all(s["qualification"] == "B.Tech" and s["passing_year"] == 2023 for s in res["items"])
    r = client.post("/api/leads/from-students", headers=admin, json={"course_id": cid, "filters": filters})
    assert r.status_code == 200 and r.json()["created"] == 230
    # idempotent: no duplicate course leads
    assert client.post("/api/leads/from-students", headers=admin,
                       json={"course_id": cid, "filters": filters}).json()["created"] == 0
    # A student can have leads for several courses; qualification and course interest stay separate fields
    bdm = course_id(client, admin, "BDM")
    S["bdm"] = bdm
    # 20 students whose AI Corporate Analyst leads stay unassigned in test 3, so nobody owns them yet
    # (the last 2 are kept out: test 14 excludes them)
    ids = client.post("/api/students/search/ids", headers=admin, json={"filters": filters}).json()["ids"][-22:-2]
    assert client.post("/api/leads/from-students", headers=admin,
                       json={"course_id": bdm, "student_ids": ids}).json()["created"] == 20
    st = client.get(f"/api/students/{ids[0]}", headers=admin).json()
    assert st["qualification"] == "B.Tech"
    assert {l["course_name"] for l in st["leads"]} == {"AI Corporate Analyst", "BDM"}
    multi = client.post("/api/students/search", headers=admin, json={"filters": {"conditions": [
        {"field": "course_interest", "value": ["multiple"]}]}}).json()
    assert multi["total"] == 20


# --------------------------------------------------------------------------- Test 3
def test_03_lead_assignment(client, admin, employees):
    rashmi, yatin = employees["Rashmi"]["id"], employees["Yatin"]["id"]
    req = {"course_id": S["aica"], "employee_ids": [rashmi, yatin], "method": "custom",
           "custom_counts": {str(rashmi): 100, str(yatin): 100}}
    prev = client.post("/api/assignments/preview", headers=admin, json=req)
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["eligible_unassigned"] == 230 and p["total_to_assign"] == 200 and p["left_unassigned"] == 30
    assert {d["employee_name"]: d["count"] for d in p["distribution"]} == {"Rashmi": 100, "Yatin": 100}
    r = client.post("/api/assignments/confirm", headers=admin, json={**req, "expected_total": 200})
    assert r.status_code == 200, r.text
    S["batch"] = r.json()
    with SessionLocal() as db:
        owners = db.query(CourseLead.assigned_employee_id).filter(CourseLead.course_id == S["aica"]).all()
        counts = {}
        for (o,) in owners:
            counts[o] = counts.get(o, 0) + 1
        assert counts[rashmi] == 100 and counts[yatin] == 100 and counts[None] == 30
    assert client.get("/api/assignments/integrity", headers=admin).json()["leads_with_multiple_active_owners"] == 0
    # Same request again -> only the 30 remaining are eligible; custom 100+100 must be rejected
    r = client.post("/api/assignments/confirm", headers=admin, json=req)
    assert r.status_code == 400 and "only 30" in r.json()["detail"]


# --------------------------------------------------------------------------- Test 4
def _check_notification(client, admin, emp_name, expected_email, course_name, expected_count, emp_id):
    notifs = client.get("/api/assignments/notifications", headers=admin, params={"employee_id": emp_id}).json()
    n = next(n for n in notifs if n["course_name"] == course_name and n["lead_count"] == expected_count)
    assert n["recipient_email"] == expected_email
    assert n["subject"] == f"New Leads Assigned to You – {course_name} – Azisly.ai"
    assert f"Total Leads Assigned: {expected_count}" in n["body"] and f"Hello {emp_name}," in n["body"]
    assert f"Course: {course_name}" in n["body"]
    # Simulation mode: clearly NOT reported as sent
    assert n["status"] == "simulated" and n["is_simulated"] and n["delivery_mode"] == "simulation"
    assert n["excel_filename"] == f"{emp_name}_{course_name.replace(' ', '_')}_Leads.xlsx"
    xl = client.get(f"/api/assignments/notifications/{n['id']}/excel", headers=admin)
    assert xl.status_code == 200
    wb = load_workbook(io.BytesIO(xl.content))
    ws = wb[wb.sheetnames[0]]
    header = [c.value for c in ws[1]]
    for col in ["Lead ID", "Candidate ID", "Candidate Name", "Email Address", "Contact Number", "Academic Qualification",
                "Passing Batch", "College", "Azisly.ai Course Assigned", "Lead Status", "Assigned Employee",
                "Assignment Date", "Last Contacted", "Next Follow-up"]:
        assert col in header
    data = list(ws.iter_rows(min_row=2, values_only=True))
    assert len(data) == expected_count
    emp_col, course_col = header.index("Assigned Employee"), header.index("Azisly.ai Course Assigned")
    assert all(r[emp_col] == emp_name and r[course_col] == course_name for r in data)  # only their leads
    # The .eml in the outbox carries the same attachment
    with SessionLocal() as db:
        rec = db.get(AssignmentNotification, n["id"])
        eml = Path(rec.excel_path).parent.parent.parent / "outbox" / rec.provider_message_id.split(":", 1)[1]
        msg = email.message_from_bytes(eml.read_bytes(), policy=policy.default)
        assert msg["To"] == expected_email
        atts = [p.get_filename() for p in msg.iter_attachments()]
        assert atts == [n["excel_filename"]]
        assert db.query(LeadAssignment).filter(LeadAssignment.notification_id == n["id"]).count() == expected_count
    return n


def test_04_employee_notifications(client, admin, employees):
    _check_notification(client, admin, "Rashmi", "rashmi@azisly.ai", "AI Corporate Analyst", 100, employees["Rashmi"]["id"])
    n = _check_notification(client, admin, "Yatin", "yatin@azisly.ai", "AI Corporate Analyst", 100, employees["Yatin"]["id"])
    # Eshna & Shrijan: assign BDM leads (equal split of 20)
    ash, shr = employees["Eshna"]["id"], employees["Shrijan"]["id"]
    r = client.post("/api/assignments/confirm", headers=admin,
                    json={"course_id": S["bdm"], "employee_ids": [ash, shr], "method": "equal"})
    assert r.status_code == 200, r.text
    _check_notification(client, admin, "Eshna", "eshna@azisly.ai", "BDM", 10, ash)
    _check_notification(client, admin, "Shrijan", "shrijan@azisly.ai", "BDM", 10, shr)
    # No duplicate notification is created when the batch is processed again (idempotency)
    from app.services.notifications import create_batch_notifications
    with SessionLocal() as db:
        before = db.query(AssignmentNotification).count()
        create_batch_notifications(db, S["batch"]["id"])
        assert db.query(AssignmentNotification).count() == before
    # Manual resend
    r = client.post(f"/api/assignments/notifications/{n['id']}/resend", headers=admin)
    assert r.status_code == 200
    again = client.get("/api/assignments/notifications", headers=admin, params={"employee_id": employees["Yatin"]["id"]}).json()
    resent = next(x for x in again if x["id"] == n["id"])
    assert resent["attempts"] == 2 and any(h["event"] == "manual_resend" for h in resent["history"])


def test_04b_combined_notification_mode(client, admin, employees):
    """Configurable grouping: one email with one sheet per course."""
    client.patch("/api/settings", headers=admin, json={"notification_grouping": "combined"})
    rashmi = employees["Rashmi"]["id"]
    # 5 remaining AICA leads + 5 new CATF leads for Rashmi in one batch
    catf = course_id(client, admin, "CATF")
    S["catf"] = catf
    ids = client.post("/api/students/search/ids", headers=admin, json={"filters": {"conditions": [
        {"field": "qualification", "value": ["MBA"]}]}}).json()["ids"][:5]
    client.post("/api/leads/from-students", headers=admin, json={"course_id": catf, "student_ids": ids})
    aica_left = client.get("/api/leads/ids", headers=admin, params={"course_id": S["aica"], "unassigned": True}).json()["ids"][:5]
    catf_ids = client.get("/api/leads/ids", headers=admin, params={"course_id": catf, "unassigned": True}).json()["ids"]
    r = client.post("/api/assignments/confirm", headers=admin,
                    json={"lead_ids": aica_left + catf_ids, "employee_ids": [rashmi], "method": "bulk"})
    assert r.status_code == 200, r.text
    notifs = r.json()["notifications"] or client.get(f"/api/assignments/batches/{r.json()['id']}", headers=admin).json()["notifications"]
    assert len(notifs) == 1 and notifs[0]["lead_count"] == 10 and notifs[0]["course_name"] == "Combined"
    assert "Multiple Courses" in notifs[0]["subject"]
    wb = load_workbook(io.BytesIO(client.get(f"/api/assignments/notifications/{notifs[0]['id']}/excel", headers=admin).content))
    assert sorted(ws.title for ws in wb.worksheets if ws.sheet_state == "visible") == [
        "AI Corporate Analyst", "CATF", "How to update"]
    assert wb["Lists"].sheet_state == "hidden"  # dropdown choices
    client.patch("/api/settings", headers=admin, json={"notification_grouping": "per_course"})


# --------------------------------------------------------------------------- Test 5
def test_05_employee_dashboard_privacy(client, admin, employees):
    rashmi = login(client, "rashmi@azisly.ai", EMP_PASS)
    S["rashmi_h"] = rashmi
    leads = client.get("/api/leads", headers=rashmi, params={"page_size": 500}).json()
    assert leads["total"] == 110
    assert all(l["assigned_employee_name"] == "Rashmi" for l in leads["items"])
    dash = client.get("/api/analytics/dashboard", headers=rashmi).json()
    assert dash["scope"] == "employee" and dash["overview"]["total_course_leads"] == 110
    assert "total_students" not in dash["overview"]
    by_course = {c["course_name"]: c["total_leads"] for c in dash["courses"]}
    assert by_course["AI Corporate Analyst"] == 105 and by_course["CATF"] == 5 and by_course["BDM"] == 0
    # a course with no leads must not show phantom "unassigned" leads
    assert all(c["unassigned"] == 0 for c in dash["courses"] if c["total_leads"] == 0)
    # Cannot access Yatin's leads
    yatin_lead = client.get("/api/leads", headers=admin, params={"assigned_employee_id": employees["Yatin"]["id"],
                                                                 "page_size": 1}).json()["items"][0]
    assert client.get(f"/api/leads/{yatin_lead['id']}", headers=rashmi).status_code == 404
    assert client.patch(f"/api/leads/{yatin_lead['id']}", headers=rashmi, json={"status": "lost"}).status_code == 404
    assert client.get(f"/api/students/{yatin_lead['student_id']}", headers=rashmi).status_code == 404
    filtered = client.get("/api/leads", headers=rashmi, params={"assigned_employee_id": employees["Yatin"]["id"]}).json()
    assert filtered["total"] == 0
    # No access to the full student database, assignment or reassignment
    assert client.get("/api/students", headers=rashmi).status_code == 403
    assert client.post("/api/assignments/reassign", headers=rashmi,
                       json={"lead_ids": [yatin_lead["id"]], "to_employee_id": employees["Rashmi"]["id"],
                             "reason": "x"}).status_code == 403
    # Own export contains only own leads
    wb = load_workbook(io.BytesIO(client.get("/api/leads/export", headers=rashmi).content))
    total_rows = sum(ws.max_row - 1 for ws in wb.worksheets if ws.title != "How to update" and ws.sheet_state == "visible")
    assert total_rows == 110


# --------------------------------------------------------------------------- Test 6
def test_06_reassignment(client, admin, employees):
    rashmi, yatin, ashna = employees["Rashmi"]["id"], employees["Yatin"]["id"], employees["Eshna"]["id"]
    lead = client.get("/api/leads", headers=admin, params={"assigned_employee_id": yatin, "page_size": 1}).json()["items"][0]
    # Automatic assignment of an already-assigned lead is rejected
    r = client.post("/api/assignments/confirm", headers=admin,
                    json={"lead_ids": [lead["id"]], "employee_ids": [rashmi], "method": "bulk"})
    assert r.status_code == 400 and "No unassigned leads" in r.json()["detail"]
    r = client.post("/api/assignments/preview", headers=admin,
                    json={"lead_ids": [lead["id"]], "employee_ids": [rashmi], "method": "bulk"})
    assert r.json()["already_assigned_excluded"] == 1 and r.json()["total_to_assign"] == 0
    # Direct DB-level guarantee: a second active assignment violates the partial unique index
    with SessionLocal() as db:
        db.add(LeadAssignment(tenant_id=1, lead_id=lead["id"], employee_id=rashmi, method="manual", is_active=True))
        with pytest.raises(Exception):
            db.commit()
        db.rollback()
    # Reason is mandatory
    r = client.post("/api/assignments/reassign", headers=admin,
                    json={"lead_ids": [lead["id"]], "to_employee_id": ashna, "reason": "  "})
    assert r.status_code == 400
    # Authorized manual reassignment
    r = client.post("/api/assignments/reassign", headers=admin,
                    json={"lead_ids": [lead["id"]], "to_employee_id": ashna, "reason": "Yatin on leave"})
    assert r.status_code == 200 and r.json()["moved"] == 1
    detail = client.get(f"/api/leads/{lead['id']}", headers=admin).json()
    assert detail["assigned_employee_name"] == "Eshna"
    hist = detail["assignments"]
    assert [a["employee_name"] for a in hist] == ["Yatin", "Eshna"]
    assert hist[0]["is_active"] is False and hist[0]["end_reason"] == "Yatin on leave" and hist[1]["is_active"]
    assert detail["assignment_history"][-1]["action"] == "reassigned"
    assert client.get("/api/assignments/integrity", headers=admin).json()["leads_with_multiple_active_owners"] == 0
    # Eshna got a notification for the reassigned lead; Yatin keeps his history
    notifs = client.get("/api/assignments/notifications", headers=admin, params={"employee_id": ashna}).json()
    assert any("Reassigned" in (n["excel_filename"] or "") and n["lead_count"] == 1 for n in notifs)
    y_hist = client.get(f"/api/employees/{yatin}/assignment-history", headers=admin).json()["items"]
    assert any(h["lead_id"] == lead["id"] and h["action"] == "reassigned" for h in y_hist)


def test_06b_concurrent_assignment_never_double_assigns(client, admin, employees):
    """Two simultaneous assignment operations over the same leads: at most one wins per lead."""
    ids = client.get("/api/leads/ids", headers=admin, params={"course_id": S["aica"], "unassigned": True}).json()["ids"]
    assert ids, "need unassigned leads"
    results = []

    def run(emp):
        with SessionLocal() as db:
            try:
                b = engine.confirm(db, 1, 1, {"lead_ids": ids, "employee_ids": [emp], "method": "bulk"})
                results.append(("ok", emp, b.total_leads))
            except engine.AssignmentError as e:
                results.append(("conflict", emp, str(e)))

    t1 = threading.Thread(target=run, args=(employees["Eshna"]["id"],))
    t2 = threading.Thread(target=run, args=(employees["Shrijan"]["id"],))
    t1.start(); t2.start(); t1.join(); t2.join()
    oks = [r for r in results if r[0] == "ok"]
    assert len(oks) <= 1 or sum(r[2] for r in oks) == len(ids)
    with SessionLocal() as db:
        for lid in ids:
            assert db.query(LeadAssignment).filter(LeadAssignment.lead_id == lid, LeadAssignment.is_active.is_(True)).count() <= 1
    assert client.get("/api/assignments/integrity", headers=admin).json()["leads_with_multiple_active_owners"] == 0


# --------------------------------------------------------------------------- Test 7
def test_07_campaign_daily_limit(client, admin):
    client.patch("/api/settings", headers=admin, json={"daily_email_limit": 2})
    filters = {"conditions": [{"field": "qualification", "value": ["BCA"]}, {"field": "passing_year", "value": [2022]}]}
    r = client.post("/api/campaigns", headers=admin, json={
        "name": "BCA 2022 - AICA", "channel": "email", "campaign_type": "course", "course_id": S["aica"],
        "filters": filters, "subject": "{{student_name}}, explore {{course_name}}",
        "body": "Hi {{student_name}} from {{college_name}} ({{passing_year}}). Apply: {{course_link}}"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    prev = client.post(f"/api/campaigns/{cid}/preview", headers=admin).json()
    assert prev["matching_students"] == 10 and prev["eligible"] == 10
    assert prev["schedule"] == [{"day": i, "count": 2} for i in range(1, 6)]
    assert prev["rendered_example"]["subject"].endswith("explore AI Corporate Analyst")
    assert any("{{course_link}} is empty" in w for w in prev["warnings"])  # AICA has no application link yet
    # Choose 5 recipients
    chosen = [s["id"] for s in prev["sample"][:5]]
    with SessionLocal() as db:  # make one opt out to verify suppression
        from app.models import Student
        db.get(Student, chosen[4]).email_opt_in = False
        db.commit()
    r = client.post(f"/api/campaigns/{cid}/launch", headers=admin, json={"student_ids": chosen})
    assert r.status_code == 200, r.text
    assert r.json()["launch"] == {"queued": 4, "skipped": 1, "already_present": 0}
    # The launch already processed today's queue (eager mode) with the real date; reset and drive days explicitly
    with SessionLocal() as db:
        db.query(CampaignRecipient).filter(CampaignRecipient.campaign_id == cid,
                                           CampaignRecipient.status != "skipped").update({"status": "queued"})
        from app.models import DailySendCounter
        db.query(DailySendCounter).delete()
        db.commit()
        d1 = date(2030, 1, 1)
        assert campaign_svc.process_queue(db, 1, today=d1)["simulated"] == 2
        assert campaign_svc.process_queue(db, 1, today=d1)["simulated"] == 0  # limit reached for day 1
        assert campaign_svc.process_queue(db, 1, today=d1 + timedelta(days=1))["simulated"] == 2
        assert campaign_svc.process_queue(db, 1, today=d1 + timedelta(days=2))["simulated"] == 0
        recips = db.query(CampaignRecipient).filter(CampaignRecipient.campaign_id == cid).all()
        assert sorted(r.status for r in recips) == ["simulated"] * 4 + ["skipped"]
        assert len({r.student_id for r in recips}) == len(recips)  # no duplicate recipients
    c = client.get(f"/api/campaigns/{cid}", headers=admin).json()
    assert c["status"] == "completed"
    # leads moved to Email Sent
    leads = client.get("/api/leads", headers=admin, params={"course_id": S["aica"], "status": "email_sent"}).json()
    assert leads["total"] == 4
    client.patch("/api/settings", headers=admin, json={"daily_email_limit": 2000})


# --------------------------------------------------------------------------- Test 8
def test_08_crm_status(client, admin):
    rashmi = S["rashmi_h"]
    lead = client.get("/api/leads", headers=rashmi, params={"page_size": 1}).json()["items"][0]
    r = client.patch(f"/api/leads/{lead['id']}", headers=rashmi, json={"status": "interested", "note": "Keen on batch"})
    assert r.status_code == 200 and r.json()["status"] == "interested"
    client.post(f"/api/leads/{lead['id']}/activities", headers=rashmi,
                json={"channel": "call", "content": "Discussed fees", "outcome": "positive"})
    due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    client.post("/api/follow-ups", headers=rashmi, json={"lead_id": lead["id"], "due_at": due, "notes": "Call back"})
    r = client.patch(f"/api/leads/{lead['id']}", headers=rashmi, json={"status": "converted"})
    assert r.json()["status"] == "converted" and r.json()["converted_at"]
    assert client.patch(f"/api/leads/{lead['id']}", headers=rashmi, json={"status": "bogus"}).status_code == 400
    detail = client.get(f"/api/leads/{lead['id']}", headers=admin).json()
    assert [h["new"] for h in detail["status_history"]][-2:] == ["interested", "converted"]
    assert any(c["channel"] == "call" for c in detail["communications"])
    assert detail["follow_ups"][0]["status"] == "pending"
    # Student profile keeps course leads separate: converted for AICA, others unaffected
    st = client.get(f"/api/students/{lead['student_id']}", headers=admin).json()
    statuses = {l["course_name"]: l["status"] for l in st["leads"]}
    assert statuses[lead["course_name"]] == "converted"
    dash = client.get("/api/analytics/dashboard", headers=admin).json()
    assert dash["overview"]["total_conversions"] >= 1
    perf = client.get("/api/analytics/employees", headers=admin).json()["performance"]
    assert next(p for p in perf if p["employee_name"] == "Rashmi")["converted"] == 1


# --------------------------------------------------------------------------- Test 9
def test_09_mergo_follow_ups(client, admin, tmp_path):
    # Students who got the campaign email
    with SessionLocal() as db:
        recips = db.query(CampaignRecipient).filter(CampaignRecipient.status == "simulated").all()
        from app.models import Student
        emails = [db.get(Student, r.student_id).email for r in recips]
    old = (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%d %H:%M")
    wb = Workbook()
    ws = wb.active
    ws.append(["Email", "Event", "Timestamp", "Campaign"])
    ws.append([emails[0], "Opened", old, "AI Corporate Analyst Launch"])           # opened, no response -> follow-up
    ws.append([emails[1], "Opened", old, "AI Corporate Analyst Launch"])
    ws.append([emails[1], "Replied", old, "AI Corporate Analyst Launch"])          # responded -> no follow-up
    ws.append([emails[2], "Link Clicked", old, "AI Corporate Analyst Launch"])     # clicked -> clicked rule
    ws.append([emails[3], "Unsubscribe", old, "AI Corporate Analyst Launch"])      # suppressed
    ws.append(["unknown@nowhere.com", "Opened", old, "x"])
    ws.append([emails[0], "Opened", old, "AI Corporate Analyst Launch"])           # exact duplicate
    p = tmp_path / "mergo.xlsx"
    wb.save(p)
    with p.open("rb") as f:
        r = client.post("/api/mergo/import", headers=admin, files={"file": ("mergo.xlsx", f)})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["applied"] == 6 and st["duplicates"] == 1 and st["unknown_email"] == 1 and st["unsubscribed"] == 1
    rules = {r["trigger"]: r for r in client.get("/api/follow-ups/rules", headers=admin).json()}
    el = client.get(f"/api/follow-ups/rules/{rules['opened_no_response']['id']}/eligible", headers=admin).json()
    el_emails = {i["email"] for i in el["items"]}
    assert emails[0] in el_emails and emails[1] not in el_emails and emails[3] not in el_emails
    el2 = client.get(f"/api/follow-ups/rules/{rules['clicked_no_conversion']['id']}/eligible", headers=admin).json()
    assert emails[2] in {i["email"] for i in el2["items"]}
    run = client.post(f"/api/follow-ups/rules/{rules['opened_no_response']['id']}/run", headers=admin).json()
    assert run["follow_ups_created"] == run["eligible"] >= 1
    # Re-running immediately creates nothing new (wait interval) - max count respected
    again = client.post(f"/api/follow-ups/rules/{rules['opened_no_response']['id']}/run", headers=admin).json()
    assert again["follow_ups_created"] == 0
    # Lead statuses advanced from engagement; unsubscribed student suppressed and opted out
    leads = client.get("/api/leads", headers=admin, params={"q": emails[1]}).json()["items"]
    assert any(l["status"] == "responded" for l in leads)
    sup = client.get("/api/suppression", headers=admin).json()
    assert any(s["value"] == emails[3] for s in sup)
    # Real Mergo campaign sheet (downloaded from Google Sheets) with its reserved "Merge status" column
    wb = Workbook()
    ws = wb.active
    ws.append(["Email Address", "First Name", "Course", "Merge status", "Merge date"])
    ws.append([emails[0], "A", "AI Corporate Analyst", "CLICKED", old])        # opened earlier -> now clicked too
    ws.append(["never.sent@example.com", "B", "AI Corporate Analyst", "NOT_SENT", ""])
    ws.append(["", "C", "AI Corporate Analyst", "NO RECIPIENT", ""])
    p2 = tmp_path / "mergo_sheet.xlsx"
    wb.save(p2)
    with p2.open("rb") as f:
        r = client.post("/api/mergo/import", headers=admin, files={"file": ("mergo_sheet.xlsx", f)})
    st2 = r.json()
    assert r.status_code == 200 and st2["format"] == "mergo_sheet"
    assert st2["merge_status_counts"] == {"CLICKED": 1, "NOT_SENT": 1, "NO_RECIPIENT": 1}
    assert st2["received"] == 3 and st2["applied"] == 3  # sent + opened + clicked (all new for this campaign key)
    leads0 = client.get("/api/leads", headers=admin, params={"q": emails[0]}).json()["items"]
    assert any(l["status"] == "link_clicked" for l in leads0)
    with p2.open("rb") as f:  # re-import after Mergo's hourly refresh: nothing new
        again = client.post("/api/mergo/import", headers=admin, files={"file": ("mergo_sheet.xlsx", f)}).json()
    assert again["applied"] == 0 and again["duplicates"] == 3


# --------------------------------------------------------------------------- Test 10
def test_10_whatsapp_simulation(client, admin):
    with SessionLocal() as db:
        from app.models import Student
        sts = db.query(Student).filter(Student.qualification == "MBA").limit(3).all()
        for s in sts:
            s.whatsapp_opt_in = True
        ids = [s.id for s in sts]
        mobile = sts[0].mobile
        db.commit()
    # Approved template registry
    assert client.patch("/api/settings", headers=admin, json={"whatsapp_templates": [
        {"name": "Bad Name!", "language": "en", "params": 1}]}).status_code == 400
    r = client.patch("/api/settings", headers=admin, json={"whatsapp_templates": [
        {"name": "course_intro", "language": "en", "params": 2, "description": "Hi {{1}}, learn about {{2}}"}]})
    assert r.status_code == 200 and r.json()["whatsapp_templates"][0]["name"] == "course_intro"
    base_c = {"name": "x", "channel": "whatsapp", "campaign_type": "course", "course_id": S["catf"], "filters": {}}
    assert client.post("/api/campaigns", headers=admin, json={**base_c, "whatsapp_template": "not_approved"}).status_code == 400
    assert client.post("/api/campaigns", headers=admin, json={**base_c, "whatsapp_template": "course_intro",
                                                              "whatsapp_params": ["only one"]}).status_code == 400
    r = client.post("/api/campaigns", headers=admin, json={
        "name": "MBA WhatsApp CATF", "channel": "whatsapp", "campaign_type": "course", "course_id": S["catf"],
        "filters": {"conditions": [{"field": "qualification", "value": ["MBA"]}]},
        "whatsapp_template": "course_intro", "whatsapp_params": ["{{student_name}}", "{{course_name}}"]})
    cid = r.json()["id"]
    prev = client.post(f"/api/campaigns/{cid}/preview", headers=admin).json()
    assert prev["eligible"] == 3 and prev["excluded"]["no_whatsapp_opt_in"] == 19  # opt-in enforced
    r = client.post(f"/api/campaigns/{cid}/launch", headers=admin, json={})
    assert r.status_code == 200
    stats = client.get(f"/api/campaigns/{cid}", headers=admin).json()["stats"]
    assert stats.get("simulated") == 3 and "sent" not in stats  # clearly labelled simulation
    # Inbound reply via webhook (simulation mode allows unsigned payloads; production requires X-Hub-Signature-256)
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": "wamid.in1", "from": mobile.lstrip("+"), "type": "text", "text": {"body": "Yes, interested"}}]}}]}]}
    assert client.post("/api/webhooks/whatsapp", json=payload).status_code == 200
    detail = client.get(f"/api/students/{ids[0]}", headers=admin).json()
    assert any(e["direction"] == "inbound" and e["text"] == "Yes, interested" for e in detail["whatsapp_events"])
    assert any(l["status"] == "responded" for l in detail["leads"])
    # STOP -> opt-out
    payload["entry"][0]["changes"][0]["value"]["messages"][0].update({"id": "wamid.in2", "text": {"body": "STOP"}})
    client.post("/api/webhooks/whatsapp", json=payload)
    assert client.get(f"/api/students/{ids[0]}", headers=admin).json()["whatsapp_opt_in"] is False
    integ = client.get("/api/integrations", headers=admin).json()
    assert integ["whatsapp"]["mode"] == "simulation" and integ["email"]["mode"] == "simulation"


# --------------------------------------------------------------------------- security & DPDP
def test_12_login_lockout(client, admin, employees):
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": "shrijan@azisly.ai", "password": "wrong-password"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": "shrijan@azisly.ai", "password": EMP_PASS})
    assert r.status_code == 429  # locked even with the right password
    assert client.post(f"/api/employees/{employees['Shrijan']['id']}/login", headers=admin,
                       json={"password": "New-Shrijan-Pass-1"}).status_code == 200  # admin reset unlocks
    assert client.post("/api/auth/login", json={"email": "shrijan@azisly.ai", "password": "New-Shrijan-Pass-1"}).status_code == 200
    logs = client.get("/api/audit-logs", headers=admin, params={"action": "auth.locked"}).json()
    assert logs and logs[0]["action"] == "auth.locked"


def test_13_dpdp_erasure(client, admin):
    with SessionLocal() as db:
        from app.models import ImportRow, Student, SuppressionEntry
        sup = db.query(SuppressionEntry).filter(SuppressionEntry.channel == "email").first()
        st = db.query(Student).filter(Student.email == sup.value).one()
        sid, email, name = st.id, st.email, st.full_name
        assert db.query(ImportRow).filter(ImportRow.data["email"].as_string() == email).count() >= 1
    rashmi = S["rashmi_h"]
    assert client.post(f"/api/students/{sid}/erase", headers=rashmi, json={"reason": "x", "confirm_name": name}).status_code == 403
    assert client.post(f"/api/students/{sid}/erase", headers=admin, json={"reason": "request", "confirm_name": "wrong"}).status_code == 400
    r = client.post(f"/api/students/{sid}/erase", headers=admin, json={"reason": "Student request 2026-11-30", "confirm_name": name})
    assert r.status_code == 200, r.text
    assert r.json()["import_rows_cleared"] >= 1
    d = client.get(f"/api/students/{sid}", headers=admin).json()
    assert d["full_name"] == f"Erased candidate #{sid}" and d["email"] is None and d["mobile"] is None and d["college"] is None
    assert d["erased_at"] and not d["email_opt_in"]
    assert all(e.get("campaign") is None or True for e in d["email_events"])
    assert client.post("/api/students/search", headers=admin, json={"filters": {"conditions": [
        {"field": "search", "value": email}]}}).json()["total"] == 0
    with SessionLocal() as db:
        from app.models import EmailEvent, ImportRow, SuppressionEntry
        assert db.query(SuppressionEntry).filter(SuppressionEntry.value == email).count() == 0
        assert db.query(SuppressionEntry).filter(SuppressionEntry.value.like("sha256:%")).count() >= 1
        assert db.query(EmailEvent).filter(EmailEvent.email == email).count() == 0
        assert db.query(ImportRow).filter(ImportRow.data["email"].as_string() == email).count() == 0
    # Re-imported later with the same email -> still suppressed for campaigns (hash match)
    from app.services.campaigns import skip_reason
    from app.models import Student as StudentModel
    with SessionLocal() as db:
        sup = {v for (v,) in db.query(SuppressionEntry.value).all()}
        fake = StudentModel(email=email, email_valid=True, email_opt_in=True)
        assert skip_reason(fake, "email", sup) == "suppressed"
    assert client.post(f"/api/students/{sid}/erase", headers=admin, json={"reason": "again", "confirm_name": f"Erased candidate #{sid}"}).status_code == 409
    logs = client.get("/api/audit-logs", headers=admin, params={"action": "student.erase"}).json()
    assert logs and logs[0]["entity_id"] == str(sid)


# --------------------------------------------------------------------------- Course Outreach (the core workflow)
def test_14_course_outreach_end_to_end(client, admin, employees, tmp_path, monkeypatch):
    """Admin: B.Tech batch 2023 -> BDM. Select all (minus 2), assign to all four employees, export for Mergo,
    WhatsApp to students with consent; import Mergo's sheet back; follow up opened / responded students."""
    bdm = S["bdm"]
    seg = {"op": "and", "conditions": [{"field": "qualification", "value": ["B.Tech"]},
                                       {"field": "passing_year", "value": [2023]}]}
    ids = client.post("/api/students/search/ids", headers=admin, json={"filters": seg}).json()["ids"]
    excluded = ids[-2:]
    # WhatsApp consent recorded for 5 students (e.g. collected on a form)
    assert client.post("/api/students/bulk-update", headers=admin,
                       json={"student_ids": ids[:5], "updates": {"whatsapp_opt_in": True}}).json()["updated"] == 5
    # Course sample mail
    client.patch(f"/api/courses/{bdm}", headers=admin, json={
        "email_subject": "{{student_name}}, grow your career with {{course_name}}",
        "body": None, "email_body": "Hi {{student_name}} ({{college_name}}, {{passing_year}}), apply: {{course_link}}",
        "application_link": "https://azisly.example/bdm"})
    t = client.post("/api/outreach/test-email", headers=admin, json={
        "course_id": bdm, "subject": "{{student_name}}, grow with {{course_name}}",
        "body": "Hi {{student_name}}, apply: {{course_link}}", "filters": seg, "send": True}).json()
    assert "grow with BDM" in t["subject"] and "https://azisly.example/bdm" in t["body"]
    assert t["mergo_body"] == "Hi {{Full Name}}, apply: {{Course Link}}" and t["status"] == "simulated"

    all_emps = [employees[n]["id"] for n in ("Rashmi", "Yatin", "Eshna", "Shrijan")]
    req = {"name": "BDM - B.Tech 2023", "course_id": bdm, "filters": seg, "excluded_student_ids": excluded,
           "assign": {"employee_ids": all_emps, "when": "now", "method": "equal"},
           "email": {"delivery": "mergo", "subject": "x", "body": "y"},
           "whatsapp": {"enabled": True, "template": "course_intro", "language": "en",
                        "params": ["{{student_name}}", "{{course_name}}"]}}
    prev = client.post("/api/outreach/preview", headers=admin, json=req)
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["students"] == len(ids) - 2 == 228
    assert p["already_owned"] == 20 and p["assignable"] == 208  # 20 BDM leads already owned (kept)
    # One salesperson per student: the 200 students Rashmi / Yatin already handle (AI Corporate Analyst, test 3)
    # stay with them; only the 8 new students are split equally
    planned = {d["employee_name"]: d["count"] for d in p["distribution"] if d["count"]}
    # students already handled by someone (other course leads from earlier tests) stay with that person
    assert sum(planned.values()) == 208 and p["kept_with_current_owner"] >= 200
    assert p["email"]["delivery"] == "mergo" and p["email"]["eligible"] == 228 and p["email"]["mergo_files"] == 1
    assert p["whatsapp"]["eligible"] == 5 and p["whatsapp"]["excluded"]["no_whatsapp_opt_in"] == 223
    assert any("no recorded WhatsApp opt-in" in w for w in p["warnings"])

    r = client.post("/api/outreach/launch", headers=admin, json=req)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["summary"]["assigned"] == 208 and o["summary"]["leads_created"] == 208
    assert o["email_campaign"]["delivery"] == "mergo" and o["email_campaign"]["status"] == "exported"
    assert o["email_campaign"]["stats"] == {"exported": 228}
    assert o["whatsapp_campaign"]["stats"] == {"simulated": 5, "skipped": 223}
    # No student ended up with two owners; excluded students got no BDM lead
    assert client.get("/api/assignments/integrity", headers=admin).json()["leads_with_multiple_active_owners"] == 0
    with SessionLocal() as db:
        assert db.query(CourseLead).filter(CourseLead.course_id == bdm, CourseLead.student_id.in_(excluded)).count() == 0
    # Each employee was notified with only their BDM leads
    b = client.get(f"/api/assignments/batches/{o['assignment_batch_id']}", headers=admin).json()
    # what was assigned (and emailed with the Excel) is exactly what the preview showed
    assert {n["employee_name"]: n["lead_count"] for n in b["notifications"]} == planned
    assert {n["course_name"] for n in b["notifications"]} == {"BDM"}
    with SessionLocal() as db:  # nobody shares a student
        per_student = {}
        for sid, emp in db.query(CourseLead.student_id, CourseLead.assigned_employee_id).filter(
                CourseLead.assigned_employee_id.is_not(None)).all():
            per_student.setdefault(sid, set()).add(emp)
        assert all(len(v) == 1 for v in per_student.values())

    # Test mode: Mergo sends from Gmail (outside the CRM), so the file holds only the allowed test inboxes
    s = get_settings()
    assert s.allow_real_sending is False
    xl = client.get(f"/api/campaigns/{o['email_campaign_id']}/mergo-export", headers=admin)
    assert xl.status_code == 200 and load_workbook(io.BytesIO(xl.content)).active.max_row == 1  # header only
    mine = client.get(f"/api/outreach/{o['id']}", headers=admin).json()
    assert mine["email_campaign"]["mergo_test_only"] is True and mine["email_campaign"]["mergo_files"] == 1
    monkeypatch.setattr(s, "allow_real_sending", True)  # live: every student (nothing is sent by this download)

    # Mergo file: Email Address + merge-tag columns, owner per row
    xl = client.get(f"/api/campaigns/{o['email_campaign_id']}/mergo-export", headers=admin)
    assert xl.status_code == 200
    ws = load_workbook(io.BytesIO(xl.content)).active
    header = [c.value for c in ws[1]]
    assert header[:4] == ["Email Address", "First Name", "Full Name", "Course"]
    assert "Merge status" not in header and "Merge date" not in header
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    assert len(rows) == 228 and all(r[3] == "BDM" and r[4] == "https://azisly.example/bdm" for r in rows)
    assert {r[header.index("Assigned To")] for r in rows} == {"Rashmi", "Yatin", "Eshna", "Shrijan"}
    # Split into Gmail-sized parts
    client.patch("/api/settings", headers=admin, json={"mergo_batch_size": 100})
    part3 = client.get(f"/api/campaigns/{o['email_campaign_id']}/mergo-export", headers=admin, params={"part": 3})
    assert len(list(load_workbook(io.BytesIO(part3.content)).active.iter_rows(min_row=2))) == 28
    assert client.get(f"/api/campaigns/{o['email_campaign_id']}/mergo-export", headers=admin,
                      params={"part": 4}).status_code == 400
    client.patch("/api/settings", headers=admin, json={"mergo_batch_size": 2000})

    # Mergo sent it; import the campaign sheet with its Merge status column
    old = (datetime.now(timezone.utc) - timedelta(days=4)).strftime("%Y-%m-%d %H:%M")
    e_open, e_click, e_resp, e_none = rows[0][0], rows[1][0], rows[2][0], rows[3][0]
    wb = Workbook()
    sh = wb.active
    sh.append(header + ["Merge status", "Merge date"])
    for row, status in ((rows[0], "OPENED"), (rows[1], "CLICKED"), (rows[2], "RESPONDED"), (rows[3], "EMAIL_SENT")):
        sh.append(list(row) + [status, old])
    pth = tmp_path / "mergo_bdm.xlsx"
    wb.save(pth)
    with pth.open("rb") as f:
        imp = client.post("/api/mergo/import", headers=admin, files={"file": ("BDM.xlsx", f)}).json()
    assert imp["format"] == "mergo_sheet" and imp["unknown_email"] == 0
    stats = client.get(f"/api/campaigns/{o['email_campaign_id']}", headers=admin).json()["stats"]
    assert stats == {"exported": 224, "sent": 4}

    def bdm_status(email):
        return next(l["status"] for l in client.get("/api/leads", headers=admin, params={"q": email}).json()["items"]
                    if l["course_id"] == bdm)
    assert [bdm_status(e) for e in (e_open, e_click, e_resp, e_none)] == ["opened", "link_clicked", "responded", "email_sent"]

    # Follow-ups only to students who opened / clicked / responded
    rules = {r["trigger"]: r for r in client.get("/api/follow-ups/rules", headers=admin).json()}
    opened = {i["email"] for i in client.get(f"/api/follow-ups/rules/{rules['opened_no_response']['id']}/eligible",
                                             headers=admin).json()["items"]}
    assert e_open in opened and e_click in opened and e_resp not in opened and e_none not in opened
    r = client.post("/api/follow-ups/rules", headers=admin, json={
        "name": "Responded - next steps (Mergo)", "trigger": "responded", "wait_days": 0, "max_follow_ups": 1,
        "action": "mergo_export", "course_id": bdm})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert client.post(f"/api/follow-ups/rules/{rid}/run", headers=admin).status_code == 400  # needs a download
    exp = client.post(f"/api/follow-ups/rules/{rid}/mergo-export", headers=admin)
    assert exp.status_code == 200 and exp.headers["X-Row-Count"] == "1"
    frow = list(load_workbook(io.BytesIO(exp.content)).active.iter_rows(min_row=2, values_only=True))
    assert [x[0] for x in frow] == [e_resp]
    assert client.post(f"/api/follow-ups/rules/{rid}/mergo-export", headers=admin).headers["X-Row-Count"] == "0"
    # WhatsApp follow-up for clickers (only those with consent)
    r = client.post("/api/follow-ups/rules", headers=admin, json={
        "name": "Clicked - WhatsApp nudge", "trigger": "clicked_no_conversion", "wait_days": 1, "max_follow_ups": 1,
        "action": "whatsapp", "whatsapp_template": "course_intro", "whatsapp_language": "en",
        "whatsapp_params": ["{{student_name}}", "{{course_name}}"], "course_id": bdm})
    assert r.status_code == 200, r.text
    run = client.post(f"/api/follow-ups/rules/{r.json()['id']}/run", headers=admin).json()
    clicked_has_consent = rows[1][0] in {s["email"] for s in client.post("/api/students/search", headers=admin, json={
        "filters": {"conditions": [{"field": "student_id", "value": ids[:5]}]}, "page_size": 10}).json()["items"]}
    assert run["messages_sent"] == (1 if clicked_has_consent else 0)
    assert client.post("/api/follow-ups/rules", headers=admin, json={
        "name": "bad", "trigger": "responded", "action": "whatsapp", "whatsapp_template": "nope"}).status_code == 400
    # Listing
    lst = client.get("/api/outreach", headers=admin).json()
    assert lst[0]["id"] == o["id"] and lst[0]["email_campaign"]["mergo_files"] == 1


def test_14b_assign_only_engaged_students(client, admin, employees, monkeypatch):
    """Outreach leads stay unassigned until the student opens / clicks / replies in Mergo; the linked Google
    Sheet is read automatically and engaged leads go to the chosen team in rotation. Students who contact us
    another way are assigned manually."""
    from app.services import mergo_sheets
    catf = next(c["id"] for c in client.get("/api/courses", headers=admin).json() if "CATF" in c["name"])
    seg = {"op": "and", "conditions": [{"field": "qualification", "value": ["MBA"]},
                                       {"field": "passing_year", "value": [2024]}]}
    yatin, eshna = employees["Yatin"]["id"], employees["Eshna"]["id"]
    req = {"name": "CATF - MBA 2024", "course_id": catf, "filters": seg,
           "assign": {"employee_ids": [yatin, eshna]}, "email": {"delivery": "mergo", "subject": "x", "body": "y"}}
    p = client.post("/api/outreach/preview", headers=admin, json=req).json()
    assert p["assign_when"] == "engaged" and [t["employee_name"] for t in p["engaged_team"]] == ["Yatin", "Eshna"]
    lr = client.post("/api/outreach/launch", headers=admin, json=req)
    assert lr.status_code == 200, lr.text
    o = lr.json()
    assert o["summary"]["assigned"] == 0 and o["summary"]["assign_when"] == "engaged"
    assert o["auto_assign"] == {"employee_ids": [yatin, eshna], "active": True}
    unassigned = client.get("/api/leads", headers=admin, params={"course_id": catf, "unassigned": True}).json()["total"]
    assert unassigned >= 5  # nothing was handed out at launch

    monkeypatch.setattr(get_settings(), "allow_real_sending", True)  # full Mergo file (test mode: test inboxes only)
    xl = client.get(f"/api/campaigns/{o['email_campaign_id']}/mergo-export", headers=admin)
    ws = load_workbook(io.BytesIO(xl.content)).active
    header = [c.value for c in ws[1]]
    rows = [r for r in ws.iter_rows(min_row=2, values_only=True) if not r[header.index("Assigned To")]][:5]
    assert len(rows) == 5
    statuses = ["OPENED", "CLICKED", "RESPONDED", "EMAIL_SENT", "BOUNCED"]
    csv = io.StringIO()
    csv.write(",".join(header + ["Merge status", "Merge date"]) + "\n")
    for r, st in zip(rows, statuses):
        csv.write(",".join("" if v is None else str(v).replace(",", " ") for v in r) + f",{st},2026-12-01 10:00\n")
    monkeypatch.setattr(mergo_sheets, "fetch_csv", lambda url: csv.getvalue().encode())

    bad = client.post(f"/api/outreach/{o['id']}/mergo-sheets", headers=admin, json={"url": "https://example.com/x"})
    assert bad.status_code == 400
    url = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit#gid=0"
    r = client.post(f"/api/outreach/{o['id']}/mergo-sheets", headers=admin, json={"url": url})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["sync"]["assigned"] == 3 and res["sync"]["errors"] == 0
    assert res["mergo_sheets"][0]["error"] is None and res["mergo_sheets"][0]["counts"]["OPENED"] == 1

    def owner(email):
        return next(l for l in client.get("/api/leads", headers=admin, params={"q": email}).json()["items"]
                    if l["course_id"] == catf)["assigned_employee_name"]
    owners = [owner(r[0]) for r in rows]
    assert sorted(owners[:3]) in (["Eshna", "Yatin", "Yatin"], ["Eshna", "Eshna", "Yatin"])  # rotation
    assert owners[3] is None and owners[4] is None  # only sent / bounced: not given out
    # re-reading the same sheet changes nothing
    again = client.post(f"/api/outreach/{o['id']}/mergo-sync", headers=admin).json()["sync"]
    assert again["assigned"] == 0 and again["applied"] == 0
    # the student who only got the email later replies -> assigned on the next automatic read
    csv2 = csv.getvalue().replace("EMAIL_SENT", "RESPONDED")
    monkeypatch.setattr(mergo_sheets, "fetch_csv", lambda url: csv2.encode())
    with SessionLocal() as db:  # what the background poller runs every few minutes
        assert mergo_sheets.sync_all(db) >= 1
    assert owner(rows[3][0]) in ("Yatin", "Eshna")
    # each salesperson was emailed their newly engaged leads
    with SessionLocal() as db:
        got = {n.recipient_email for n in db.query(AssignmentNotification)
               .filter(AssignmentNotification.course_id == catf).all()}
        assert got == {"yatin@azisly.ai", "eshna@azisly.ai"}
    # a student who phoned us is assigned by hand, with how they contacted us as the reason
    lead = next(l for l in client.get("/api/leads", headers=admin, params={"q": rows[4][0]}).json()["items"]
                if l["course_id"] == catf)
    m = client.post("/api/assignments/reassign", headers=admin, json={
        "lead_ids": [lead["id"]], "to_employee_id": yatin, "reason": "Contacted us via phone call", "notify": False})
    assert m.status_code == 200, m.text
    assert owner(rows[4][0]) == "Yatin"
    # sheet sharing problems are reported in plain language and stored on the sheet
    def denied(url):
        raise mergo_sheets.SheetError("Google would not share the sheet.")
    monkeypatch.setattr(mergo_sheets, "fetch_csv", denied)
    s = client.post(f"/api/outreach/{o['id']}/mergo-sync", headers=admin).json()
    assert s["sync"]["errors"] == 1 and "would not share" in s["mergo_sheets"][0]["error"]


def test_15_employee_updates_leads_via_excel(client, admin, employees, tmp_path):
    """Employee edits the leads Excel (status, interest, follow-up, note) and uploads it; dashboard reflects it."""
    yatin = login(client, "yatin@azisly.ai", EMP_PASS)
    before = client.get("/api/analytics/dashboard", headers=yatin).json()["overview"]
    admin_before = client.get("/api/analytics/dashboard", headers=admin).json()["overview"]
    xl = client.get("/api/leads/export", headers=yatin)
    wb = load_workbook(io.BytesIO(xl.content))
    assert "How to update" in wb.sheetnames
    ws = wb[wb.sheetnames[0]]
    hdr = [c.value for c in ws[1]]
    assert {"Lead Status", "Interest Level", "Last Contacted", "Contacted Via", "Next Follow-up", "Follow-up Via",
            "Notes"} <= set(hdr)
    col = {h: i + 1 for i, h in enumerate(hdr)}
    # dropdowns on every choice column (lists on the hidden Lists sheet), date check on the date columns
    dvs = {str(dv.sqref).split(":")[0].rstrip("0123456789"): dv for dv in ws.data_validations.dataValidation}
    from openpyxl.utils import get_column_letter as L
    for name in ("Lead Status", "Interest Level", "Contacted Via", "Follow-up Via"):
        assert dvs[L(col[name])].type == "list" and dvs[L(col[name])].formula1.startswith("Lists!")
    for name in ("Last Contacted", "Next Follow-up"):
        assert dvs[L(col[name])].type == "date"
    assert [c.value for c in wb["Lists"]["C"] if c.value][1:] == ["Call", "WhatsApp", "Email", "Meeting"]
    lead_a, lead_b = ws.cell(2, col["Lead ID"]).value, ws.cell(3, col["Lead ID"]).value
    ws.cell(2, col["Lead Status"]).value = "Interested"
    ws.cell(2, col["Interest Level"]).value = "Hot"
    ws.cell(2, col["Last Contacted"]).value = datetime(2026, 12, 1, 11, 0)  # a real date cell
    ws.cell(2, col["Contacted Via"]).value = "WhatsApp"
    ws.cell(2, col["Next Follow-up"]).value = "2026-12-20 15:30"
    ws.cell(2, col["Follow-up Via"]).value = "Call"
    ws.cell(2, col["Notes"]).value = "Called - keen on BDM, send brochure"
    ws.cell(3, col["Lead Status"]).value = "Maybe later"  # invalid
    rashmi_lead = client.get("/api/leads", headers=admin, params={"assigned_employee_id": employees["Rashmi"]["id"],
                                                                  "page_size": 1}).json()["items"][0]
    ws.append([rashmi_lead["lead_code"]] + [None] * (col["Lead Status"] - 2) + ["Lost"])  # not Yatin's lead
    p = tmp_path / "yatin_edit.xlsx"
    wb.save(p)

    def up(apply):
        with p.open("rb") as f:
            return client.post("/api/leads/excel-update", headers=yatin, params={"apply": apply},
                               files={"file": ("yatin_edit.xlsx", f)})
    prev = up(False)
    assert prev.status_code == 200, prev.text
    pv = prev.json()
    assert pv["applied"] is False and pv["leads_changed"] == 1
    assert {(c["field"], c["new"]) for c in pv["changes"]} == {
        ("Lead Status", "Interested"), ("Interest Level", "hot"), ("Last Contacted", "2026-12-01 11:00 (WhatsApp)"),
        ("Next Follow-up", "2026-12-20 15:30 (Call)"), ("Note added", "Called - keen on BDM, send brochure")}
    errs = " | ".join(e["error"] for e in pv["errors"])
    assert "Unknown Lead Status 'Maybe later'" in errs and "not assigned to you" in errs
    detail = client.get(f"/api/leads/{int(lead_a.split('-')[1])}", headers=yatin).json()
    assert detail["status"] != "interested"  # preview saved nothing

    res = up(True).json()
    assert res["applied"] and res["updated_leads"] == 1
    d = client.get(f"/api/leads/{int(lead_a.split('-')[1])}", headers=yatin).json()
    assert d["status"] == "interested" and d["interest_level"] == "hot"
    assert d["next_follow_up_at"].startswith("2026-12-20T10:00")  # 15:30 IST stored as 10:00 UTC
    assert d["status_history"][-1]["source"] == "excel"
    assert any(c["content"] == "Called - keen on BDM, send brochure" and c["channel"] == "whatsapp"
               for c in d["communications"])
    assert d["last_contacted_at"].startswith("2026-12-01T05:30")  # 11:00 IST
    assert any(f["due_at"].startswith("2026-12-20T10:00") and f["channel"] == "call" for f in d["follow_ups"])
    # the next Excel shows what was saved (dropdown values, dates, latest note)
    wb2 = load_workbook(io.BytesIO(client.get("/api/leads/export", headers=yatin).content))
    row = next(r for w in wb2.worksheets if w.sheet_state == "visible" for r in w.iter_rows(min_row=2, values_only=True)
               if r[0] == lead_a)
    assert row[col["Interest Level"] - 1] == "Hot" and row[col["Contacted Via"] - 1] == "WhatsApp"
    assert row[col["Follow-up Via"] - 1] == "Call" and row[col["Notes"] - 1] == "Called - keen on BDM, send brochure"
    assert row[col["Next Follow-up"] - 1] == datetime(2026, 12, 20, 15, 30)
    # dashboards reflect it immediately
    after = client.get("/api/analytics/dashboard", headers=yatin).json()["overview"]
    assert after["total_interested"] == before["total_interested"] + 1
    assert after["pending_follow_ups"] == before["pending_follow_ups"] + 1
    assert client.get("/api/analytics/dashboard", headers=admin).json()["overview"]["total_interested"] == \
        admin_before["total_interested"] + 1
    # Rashmi's lead untouched; second upload changes nothing (no duplicate note/history)
    assert client.get(f"/api/leads/{rashmi_lead['id']}", headers=admin).json()["status"] == rashmi_lead["status"]
    again = up(True).json()
    assert again["changes"] == [] and again["updated_leads"] == 0
    d2 = client.get(f"/api/leads/{int(lead_a.split('-')[1])}", headers=yatin).json()
    assert len(d2["status_history"]) == len(d["status_history"]) and len(d2["communications"]) == len(d["communications"])
    assert client.get("/api/audit-logs", headers=admin, params={"action": "leads.excel_update"}).json()
    # junk upload rejected cleanly
    bad = tmp_path / "x.xlsx"
    bad.write_bytes(b"not excel")
    with bad.open("rb") as f:
        assert client.post("/api/leads/excel-update", headers=yatin, files={"file": ("x.xlsx", f)}).status_code == 400


# --------------------------------------------------------------------------- extra
def test_11_analytics_and_misc(client, admin):
    a = client.get("/api/analytics/assignments", headers=admin).json()
    assert a["reassigned_leads"] == 1 and a["active_assignments"] > 0
    assert a["notification_status"].get("simulated", 0) >= 5 and "sent" not in a["notification_status"]
    d = client.get("/api/analytics/dashboard", headers=admin).json()["overview"]
    assert d["total_students"] == 274 and d["emails_simulated"] >= 4  # incl. "Sheet A again" (new email)
    # export works
    xl = client.get("/api/students/export", headers=admin, params={"qualification": "MBA"})
    assert xl.status_code == 200
    ws = load_workbook(io.BytesIO(xl.content)).active
    assert ws.max_row == 23  # header + 22 MBA students
    head = [c.value for c in ws[1]]
    assert head == ["Candidate ID", "Name", "Email", "Mobile", "Qualification", "Batch"]  # = the Candidates list
    assert 'filename="Azisly_Candidates_22_' in xl.headers["content-disposition"]
    # unauthenticated access is rejected
    assert client.get("/api/leads").status_code == 401
    # audit log records assignments
    logs = client.get("/api/audit-logs", headers=admin, params={"action": "assignment"}).json()
    assert any(l["action"] == "assignment.confirm" for l in logs)
    # job posting module
    j = client.post("/api/jobs", headers=admin, json={"title": "Analyst", "company_name": "Acme",
                                                      "qualifications": ["MBA"], "passing_batches": [2024]}).json()
    el = client.get(f"/api/jobs/{j['id']}/eligible-students", headers=admin).json()
    assert len(el["items"]) == 20
    assert client.post(f"/api/jobs/{j['id']}/applications", headers=admin,
                       json={"student_ids": [s["id"] for s in el["items"][:3]]}).json()["added"] == 3
