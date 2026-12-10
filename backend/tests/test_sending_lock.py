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


def test_whatsapp_test_numbers_only(monkeypatch):
    """Test-mode lock + TEST_ALLOWED_WHATSAPP: only the listed numbers get a real WhatsApp message."""
    import httpx
    s = get_settings()
    for k, v in {"whatsapp_mode": "production", "whatsapp_access_token": "x", "whatsapp_phone_number_id": "1",
                 "allow_real_sending": False, "test_allowed_whatsapp": "98765 43210, bad"}.items():
        monkeypatch.setattr(s, k, v)
    sent = []

    def post(url, json=None, headers=None, timeout=None):
        sent.append(json["to"])
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})
    monkeypatch.setattr(whatsapp.httpx, "post", post)
    assert s.effective_whatsapp_mode == "test_allowlist" and s.test_whatsapp_allowlist == {"+919876543210"}
    for number in ("+91 98765-43210", "09876543210", "919876543210"):  # the same test number, written differently
        r = whatsapp.send_template(number, "hello_world", "en_US")
        assert r.status == "sent" and r.mode == "test_allowlist"
    assert sent == ["919876543210"] * 3
    r = whatsapp.send_template("+919811111111", "hello_world", "en_US")  # a real student: never contacted
    assert r.status == "simulated" and len(sent) == 3
    # without a test number, or without credentials -> everything simulated
    monkeypatch.setattr(s, "test_allowed_whatsapp", "")
    assert s.effective_whatsapp_mode == "simulation"
    monkeypatch.setattr(s, "test_allowed_whatsapp", "9876543210")
    monkeypatch.setattr(s, "whatsapp_access_token", "")
    assert s.effective_whatsapp_mode == "simulation"
    assert whatsapp.send_template("9876543210", "hello_world").status == "simulated" and len(sent) == 3


def test_whatsapp_from_lead_uses_approved_templates(client, admin, monkeypatch):
    """Student profile: add the number + WhatsApp consent, then send an approved template to only the test phone."""
    import httpx
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import CommunicationLog, Course, CourseLead, Student, Tenant
    s = get_settings()
    for k, v in {"whatsapp_mode": "production", "whatsapp_access_token": "x", "whatsapp_phone_number_id": "1",
                 "allow_real_sending": False, "test_allowed_whatsapp": "9876500001"}.items():
        monkeypatch.setattr(s, k, v)
    sent = []
    monkeypatch.setattr(whatsapp.httpx, "post", lambda url, json=None, **k: sent.append(json) or httpx.Response(
        200, json={"messages": [{"id": f"wamid.{len(sent)}"}]}))
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        course = db.scalar(select(Course.id).where(Course.tenant_id == tnt).limit(1))
        ids = []
        for i in range(2):
            st = Student(tenant_id=tnt, full_name=f"WA Student {i}", email=f"wa{i}@example.org", email_valid=True,
                         qualification="MBA", data_source="test")
            db.add(st)
            db.flush()
            lead = CourseLead(tenant_id=tnt, student_id=st.id, course_id=course, status="new")
            db.add(lead)
            db.flush()
            ids.append((st.id, lead.id))
        db.commit()
    (s0, l0), (s1, l1) = ids
    send = {"channel": "whatsapp", "whatsapp_template": "hello_world", "whatsapp_language": "en_US"}
    assert client.post(f"/api/leads/{l0}/send", headers=admin, json=send).status_code == 400  # no number / consent yet
    for sid, phone in ((s0, "98765 00001"), (s1, "9876500002")):
        r = client.patch(f"/api/students/{sid}", headers=admin, json={"mobile": phone, "whatsapp_opt_in": True})
        assert r.status_code == 200 and r.json()["whatsapp_opt_in"] is True
    try:
        r = client.patch("/api/settings", headers=admin, json={"whatsapp_templates": [
            {"name": "hello_world", "language": "en_US", "params": 0, "description": "Meta test"}]})
        assert r.status_code == 200, r.text
        assert client.get("/api/whatsapp/templates", headers=admin).json()[0]["name"] == "hello_world"
        bad = client.post(f"/api/leads/{l0}/send", headers=admin, json={**send, "whatsapp_language": "en"})
        assert bad.status_code == 400 and "approved" in bad.json()["detail"] and not sent
        r = client.post(f"/api/leads/{l0}/send", headers=admin, json=send)  # the allowed test phone
        assert r.json() == {"status": "sent", "error": None, "simulated": False}
        assert sent[0]["to"] == "919876500001" and sent[0]["template"]["language"]["code"] == "en_US"
        r = client.post(f"/api/leads/{l1}/send", headers=admin, json=send)  # any other number: never contacted
        assert r.json()["simulated"] is True and len(sent) == 1
        with SessionLocal() as db:
            logs = {lg.lead_id: lg for lg in db.scalars(select(CommunicationLog).where(
                CommunicationLog.lead_id.in_([l0, l1]), CommunicationLog.channel == "whatsapp"))}
            assert logs[l0].outcome == "sent" and logs[l1].simulated is True
            assert db.get(CourseLead, l0).status == "contacted"
    finally:
        client.patch("/api/settings", headers=admin, json={"whatsapp_templates": []})


def test_test_inbox_goes_first_in_campaigns(client, monkeypatch):
    """Test mode: in a big course campaign the allowed test inbox is sent in the first batch, not after
    every real student (who are only simulated) and days of daily limits."""
    from datetime import date

    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Campaign, CampaignRecipient, Student, Tenant
    from app.services import campaigns as camp
    s = get_settings()
    monkeypatch.setattr(s, "allow_real_sending", False)
    monkeypatch.setattr(s, "test_allowed_recipients", "Tester@Example.org")
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        monkeypatch.setattr(camp, "get_tenant_settings", lambda db, t: {"daily_email_limit": 1,
                                                                         "whatsapp_daily_limit": 1})
        c = Campaign(tenant_id=tnt, name="order test", channel="email", subject="Hi", body="Hello",
                     delivery="platform", status="running")
        db.add(c)
        db.flush()
        rids = {}
        for mail in ("first-real@example.org", "second-real@example.org", "tester@example.org"):  # tester is last
            st = Student(tenant_id=tnt, full_name=mail, email=mail, email_valid=True, qualification="MBA",
                         data_source="test")
            db.add(st)
            db.flush()
            r = CampaignRecipient(tenant_id=tnt, campaign_id=c.id, student_id=st.id, status="queued")
            db.add(r)
            db.flush()
            rids[mail] = r.id
        db.commit()
        cid = c.id
        # daily limit 1: the test inbox goes first and doesn't wait for the limit; then one real student
        camp.process_queue(db, tnt, today=date(2031, 1, 15))
        got = {m: db.get(CampaignRecipient, i).status for m, i in rids.items()}
        assert got == {"first-real@example.org": "simulated", "second-real@example.org": "queued",
                       "tester@example.org": "simulated"}  # simulated here only because no SMTP in tests
        db.get(Campaign, cid).status = "cancelled"
        db.commit()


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
