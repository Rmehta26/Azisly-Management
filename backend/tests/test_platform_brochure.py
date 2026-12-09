"""CRM-sent course emails (the automatic alternative to Mergo): each email carries the course brochure as a
tracked download link; the unsubscribe link is public and never counts as a click."""
from urllib.parse import urlparse

from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import EmailMessage, Student, Tenant


def test_platform_email_has_brochure_link(client, admin, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "tracking_base_url", "https://crm.example.org")
    cid = client.post("/api/courses", headers=admin, json={
        "code": "PLT-1", "name": "Platform Course", "application_link": "https://azisly.example/plt"}).json()["id"]
    assert client.post(f"/api/courses/{cid}/brochure", headers=admin,
                       files={"file": ("Platform Brochure.pdf", b"%PDF-1.4 plt", "application/pdf")}).status_code == 200
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        db.add(Student(tenant_id=tnt, full_name="Platform Student", email="platform.student@example.org",
                       email_valid=True, qualification="PLTQ", data_source="test"))
        db.commit()
    r = client.post("/api/outreach/launch", headers=admin, json={
        "name": "Platform send", "course_id": cid,
        "filters": {"op": "and", "conditions": [{"field": "qualification", "value": ["PLTQ"]}]},
        "email": {"delivery": "platform", "subject": "{{course_name}}", "body": "Hi {{student_name}}, apply: {{course_link}}"}})
    assert r.status_code == 200, r.text

    with SessionLocal() as db:
        m = db.scalar(select(EmailMessage).where(EmailMessage.course_id == cid).order_by(EmailMessage.id.desc()))
        assert m is not None, "the CRM sent (or simulated) the course email"
        brochure = next(u for u in m.links if "/api/public/brochure/" in u)
        assert brochure.startswith("https://crm.example.org/") and "Platform Brochure.pdf" in m.body
        assert not any("unsubscribe" in u for u in m.links)
    got = client.get(urlparse(brochure).path)
    assert got.status_code == 200 and got.content == b"%PDF-1.4 plt"
    assert client.get("/api/public/brochure/not-a-real-token").status_code == 404
