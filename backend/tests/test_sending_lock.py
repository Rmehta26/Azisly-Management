"""The test-mode lock: nothing reaches real recipients unless ALLOW_REAL_SENDING=true. While locked, only the
allow-listed test inboxes ever receive mail."""
import smtplib

import pytest

from app.config import get_settings
from app.services import whatsapp
from app.services.email_provider import Attachment, send_email


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout=30):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self):
        pass

    def starttls(self):
        pass

    def login(self, u, p):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)
        return {}


@pytest.fixture
def smtp_configured(monkeypatch):
    s = get_settings()
    FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(s, "email_mode", "smtp")
    monkeypatch.setattr(s, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(s, "smtp_username", "admin@example.org")
    monkeypatch.setattr(s, "smtp_password", "app-password")
    monkeypatch.setattr(s, "allow_real_sending", False)
    monkeypatch.setattr(s, "test_allowed_recipients", "")
    return s


def test_lock_blocks_smtp_without_allowlist(smtp_configured):
    r = send_email("student@example.com", "Hello", "Body")
    assert r.status == "simulated" and r.mode == "simulation"
    assert FakeSMTP.sent == []  # nothing left the server


def test_allowlist_only_reaches_test_inboxes(smtp_configured, monkeypatch):
    monkeypatch.setattr(smtp_configured, "test_allowed_recipients", "Owner@Example.org, tester.student@example.net")
    # real student / other staff: never contacted
    r1 = send_email("realstudent@gmail.com", "BDM", "Hi", tenant_id=1)
    r2 = send_email("yatin@azisly.ai", "New Leads Assigned", "Hi", tenant_id=1)
    assert r1.status == r2.status == "simulated" and FakeSMTP.sent == []
    # allow-listed test inboxes: really delivered (case-insensitive), attachments intact, no internal headers
    r3 = send_email("owner@example.org", "New Leads Assigned to You – BDM – Azisly.ai", "Hello",
                    attachments=[Attachment("Rashmi_BDM_Leads.xlsx", b"xlsx")], tenant_id=1)
    r4 = send_email("tester.student@example.net", "BDM", "Hi student", tenant_id=1)
    assert r3.status == r4.status == "sent" and r3.mode == "test_allowlist"
    assert [m["To"] for m in FakeSMTP.sent] == ["owner@example.org", "tester.student@example.net"]
    assert [a.get_filename() for a in FakeSMTP.sent[0].iter_attachments()] == ["Rashmi_BDM_Leads.xlsx"]
    assert all(m["X-Azisly-Tenant"] is None and m["X-Azisly-Test-Delivered"] is None for m in FakeSMTP.sent)


def test_allowlist_needs_password(smtp_configured, monkeypatch):
    monkeypatch.setattr(smtp_configured, "test_allowed_recipients", "owner@example.org")
    monkeypatch.setattr(smtp_configured, "smtp_password", "")
    assert smtp_configured.effective_email_mode == "simulation"
    assert send_email("owner@example.org", "x", "y").status == "simulated" and FakeSMTP.sent == []


def test_live_only_when_lock_released(smtp_configured, monkeypatch):
    monkeypatch.setattr(smtp_configured, "allow_real_sending", True)
    r = send_email("student@example.com", "Hello", "Body")
    assert r.status == "sent" and FakeSMTP.sent[0]["To"] == "student@example.com"


def test_whatsapp_locked(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "whatsapp_mode", "production")
    monkeypatch.setattr(s, "whatsapp_access_token", "x")
    monkeypatch.setattr(s, "whatsapp_phone_number_id", "1")
    monkeypatch.setattr(s, "allow_real_sending", False)
    called = []
    monkeypatch.setattr(whatsapp.httpx, "post", lambda *a, **k: called.append(1))
    r = whatsapp.send_template("+919876543210", "course_intro", "en", ["A", "B"])
    assert r.status == "simulated" and not called


def test_startup_never_recreates_renamed_employees_or_courses(client):
    """Regression: renaming an employee's email used to make startup re-create the 'missing' original."""
    from app.db import SessionLocal
    from app.models import Course, Employee
    from app.seed import seed
    with SessionLocal() as db:
        emps, courses = db.query(Employee).count(), db.query(Course).count()
        e = db.query(Employee).filter(Employee.full_name == "Shrijan").one()
        old = e.company_email
        e.company_email = "shrijan.renamed@example.org"
        db.commit()
        seed(db)
        seed(db)
        assert db.query(Employee).count() == emps and db.query(Course).count() == courses
        e = db.query(Employee).filter(Employee.full_name == "Shrijan").one()
        e.company_email = old
        db.commit()


def test_changed_tenant_code_never_creates_second_company(client, monkeypatch):
    """Regression: editing SEED_TENANT_SLUG used to create a second, empty company on restart."""
    from app.config import get_settings
    from app.db import SessionLocal
    from app.models import Tenant
    from app.seed import seed
    from .conftest import ADMIN
    monkeypatch.setattr(get_settings(), "seed_tenant_slug", "renamed-code")
    with SessionLocal() as db:
        n = db.query(Tenant).count()
        assert seed(db) is None and db.query(Tenant).count() == n
    r = client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})  # still logs in
    assert r.status_code == 200 and r.json()["tenant"]["id"] == 1


def test_selling_admin_sees_my_leads_on_dashboard(client, admin, employees):
    from .conftest import EMP_PASS, login
    yid = employees["Yatin"]["id"]
    as_emp = client.get("/api/analytics/dashboard", headers=login(client, "yatin@azisly.ai", EMP_PASS)).json()
    assert as_emp["scope"] == "employee" and "mine" not in as_emp
    assert "mine" not in client.get("/api/analytics/dashboard", headers=admin).json()  # admin not on sales team
    client.patch(f"/api/employees/{yid}", headers=admin, json={"role": "admin"})
    try:
        d = client.get("/api/analytics/dashboard", headers=login(client, "yatin@azisly.ai", EMP_PASS)).json()
        assert d["scope"] == "tenant" and d["mine"]["employee_id"] == yid
        assert d["mine"]["overview"]["total_course_leads"] == as_emp["overview"]["total_course_leads"] > 0
        assert d["mine"]["overview"]["status_breakdown"] == as_emp["overview"]["status_breakdown"]
        assert d["mine"]["courses"] == as_emp["courses"]
        assert d["overview"]["total_course_leads"] > d["mine"]["overview"]["total_course_leads"]  # company-wide is bigger
    finally:
        client.patch(f"/api/employees/{yid}", headers=admin, json={"role": "employee"})


def test_outdated_app_copies_are_told_to_clear_cache(client, admin):
    old = client.get("/api/auth/me", headers=admin)
    assert old.headers.get("clear-site-data") == '"cache"'
    new = client.get("/api/auth/me", headers={**admin, "X-App-Client": "2"})
    assert "clear-site-data" not in new.headers


def test_outbox_api(client, admin, employees):
    from .conftest import EMP_PASS, login
    items = client.get("/api/outbox", headers=admin).json()["items"]
    notif = next(i for i in items if i["kind"] == "Lead assignment notification")
    assert notif["attachments"] and notif["attachments"][0].endswith("_Leads.xlsx") and notif["delivered"] is False
    full = client.get(f"/api/outbox/{notif['id']}", headers=admin).json()
    assert "New leads have been assigned to you" in full["body"]
    att = client.get(f"/api/outbox/{notif['id']}/attachments/0", headers=admin)
    assert att.status_code == 200 and att.content[:2] == b"PK"  # xlsx (zip)
    assert client.get("/api/outbox/..%2F..%2Fapp.db", headers=admin).status_code == 404
    # The web-page fallback must never serve files outside the frontend build (e.g. backend/.env)
    for p in ("/..%2Fbackend%2F.env", "/%2E%2E/backend/.env", "/..%5Cbackend%5C.env", "/%2E%2E%2F%2E%2E%2Fbackend/.env"):
        r = client.get(p)
        assert "SECRET_KEY" not in r.text and "DATABASE_URL" not in r.text, p
    assert client.get("/api/outbox/" + "0" * 32 + ".eml", headers=admin).status_code == 404
    emp = login(client, "yatin@azisly.ai", EMP_PASS)  # sales staff can't read everyone's lead lists
    assert client.get("/api/outbox", headers=emp).status_code == 403
    me = client.get("/api/auth/me", headers=admin).json()
    assert me["sending"]["test_mode"] is True and me["sending"]["email_mode"] == "simulation"
