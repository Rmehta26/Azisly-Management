"""Import duplicates: the EMAIL identifies a student. A different email is a new student even when the mobile number
is the same; the mobile only identifies a row that has no email."""
import io
import time

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Student, Tenant


def wait_import(client, admin, job_id, status):
    for _ in range(100):
        j = client.get(f"/api/imports/{job_id}", headers=admin).json()
        if j["status"] in (status, "failed"):
            return j
        time.sleep(0.05)
    return j


def test_email_decides_duplicates(client, admin):
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        db.add(Student(tenant_id=tnt, full_name="Same Phone Original", email="phone.original@example.org",
                       email_valid=True, mobile="+919811100001", mobile_valid=True, data_source="test"))
        db.commit()
    csv = ("Name,Email,Mobile\n"
           "Same Phone Sibling,phone.sibling@example.org,9811100001\n"   # new email, same mobile -> NEW
           "Same Phone Original,Phone.Original@example.org,9811100099\n"  # same email, other mobile -> DUPLICATE
           "No Email Person,,9811100001\n"                                 # no email, known mobile -> DUPLICATE
           "In File One,in.file@example.org,9811100555\n"
           "In File Two,other.in.file@example.org,9811100555\n")         # same mobile in file, new email -> NEW
    r = client.post("/api/imports", headers=admin, files={"file": ("email_rule.csv", io.BytesIO(csv.encode()), "text/csv")})
    assert r.status_code == 200, r.text
    job = wait_import(client, admin, r.json()["id"], "previewed")
    rows = {x["data"]["full_name"]: x for x in client.get(f"/api/imports/{job['id']}/rows", headers=admin).json()["items"]}
    assert rows["Same Phone Sibling"]["duplicate_type"] is None and rows["Same Phone Sibling"]["action"] == "create"
    assert rows["Same Phone Original"]["duplicate_type"] == "existing"
    assert rows["No Email Person"]["duplicate_type"] == "existing"
    assert rows["In File Two"]["duplicate_type"] is None and rows["In File Two"]["action"] == "create"
    # the "Preview rows" duplicate filter
    names = lambda dup: sorted(x["data"]["full_name"] for x in client.get(  # noqa: E731
        f"/api/imports/{job['id']}/rows", headers=admin, params={"duplicate": dup}).json()["items"])
    assert names("existing") == ["No Email Person", "Same Phone Original"]
    assert names("none") == ["In File One", "In File Two", "Same Phone Sibling"]
    assert names("any") == ["No Email Person", "Same Phone Original"]

    client.post(f"/api/imports/{job['id']}/commit", headers=admin)
    job = wait_import(client, admin, job["id"], "committed")
    assert job["stats"]["committed_created"] == 3 and job["stats"]["committed_failed"] == 0
    with SessionLocal() as db:
        assert len(db.scalars(select(Student).where(Student.mobile == "+919811100001")).all()) == 2


def test_import_report_for_checker(client, admin):
    from openpyxl import load_workbook
    csv = ("Name,Email,Mobile,Course,Batch\n"
           "Report New,report.new@gnail.com,9811200001,B.Tech,2025\n"   # created, email corrected
           "Report Twice,report.twice@example.org,9811200002,MBA,2024\n"
           "Report Twice Again,report.twice@example.org,9811200003,MBA,2024\n"  # repeated in the file -> skipped
           ",no.name@example.org,9811200004,BBA,2025\n")                    # no name -> skipped
    r = client.post("/api/imports", headers=admin, files={"file": ("report.csv", io.BytesIO(csv.encode()), "text/csv")})
    job = wait_import(client, admin, r.json()["id"], "previewed")
    assert client.get(f"/api/imports/{job['id']}/report", headers=admin).status_code == 200  # preview report
    client.post(f"/api/imports/{job['id']}/commit", headers=admin)
    wait_import(client, admin, job["id"], "committed")
    res = client.get(f"/api/imports/{job['id']}/report", headers=admin)
    assert res.status_code == 200 and "Import_report_report.xlsx" in res.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(res.content))
    assert wb.sheetnames == ["Summary", "Rows"]
    summary = {row[0].value: row[1].value for row in wb["Summary"].iter_rows()}
    assert summary["Created (new candidates)"] == 2 and summary["Skipped"] == 2
    assert summary["Emails corrected to @gmail.com"] == 1
    ws = wb["Rows"]
    head = [c.value for c in ws[1]]
    rows = {r[0]: dict(zip(head, r)) for r in ws.iter_rows(min_row=2, values_only=True)}
    new = rows[2]
    assert new["Result"] == "Created" and new["Candidate ID"].startswith("STU-")
    assert new["Email (saved)"] == "report.new@gmail.com" and new["Email in file"] == "report.new@gnail.com"
    assert "Email corrected" in new["Issues"]
    assert rows[4]["Result"] == "Skipped" and "same person as row 3" in rows[4]["Reason"]
    assert rows[5]["Result"] == "Skipped" and "No name" in rows[5]["Reason"]
    assert head[-2:] == ["Checked (Yes/No)", "Checker remarks"]
