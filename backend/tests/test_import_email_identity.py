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

    client.post(f"/api/imports/{job['id']}/commit", headers=admin)
    job = wait_import(client, admin, job["id"], "committed")
    assert job["stats"]["committed_created"] == 3 and job["stats"]["committed_failed"] == 0
    with SessionLocal() as db:
        assert len(db.scalars(select(Student).where(Student.mobile == "+919811100001")).all()) == 2
