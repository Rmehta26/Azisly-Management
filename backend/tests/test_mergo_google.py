"""One-click Mergo: course brochure upload; on launch the CRM creates the Mergo Google Sheet (all recipients, test
inboxes only in test mode) + a Gmail draft with the message and brochure, and reads Mergo's results back from
that sheet. Google is simulated - nothing leaves this machine."""
import re
from urllib.parse import unquote

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import CourseLead, GmailConnection, Student, Tenant
from app.services import gmail, mergo_google

TESTER = "mergo-tester@example.org"
TESTER2 = "mergo-tester2@example.org"
ALL_SCOPES = " ".join(["https://www.googleapis.com/auth/gmail.send", "openid", "email", gmail.DRIVE_SCOPE,
                       mergo_google.COMPOSE_SCOPE])


class FakeGoogle:
    def __init__(self):
        self.files, self.drafts = {}, []

    def __call__(self, method, url, token=None, **kw):
        if url == gmail.TOKEN_URL:
            return httpx.Response(200, json={"access_token": "at-mergo", "expires_in": 3600})
        assert token, f"unauthenticated Google call {url}"
        if method == "POST" and url == mergo_google.SHEETS:
            body = kw["json"]
            assert body["properties"]["locale"] == "en_GB"
            sid = f"mergo{len(self.files) + 1}" + "x" * 30  # real sheet ids are long
            tabs = [s["properties"]["title"] for s in body["sheets"]]
            self.files[sid] = {"title": body["properties"]["title"], "tabs": {t: [] for t in tabs}}
            return httpx.Response(200, json={
                "spreadsheetId": sid, "spreadsheetUrl": f"https://docs.google.com/spreadsheets/d/{sid}/edit",
                "sheets": [{"properties": {"sheetId": 100 + i, "title": t}} for i, t in enumerate(tabs)]})
        if method == "GET" and (m := re.fullmatch(re.escape(mergo_google.SHEETS) + r"/(\w+)", url)):
            tabs = list(self.files[m[1]]["tabs"])
            return httpx.Response(200, json={"sheets": [{"properties": {"sheetId": 100 + i, "title": t}}
                                                        for i, t in enumerate(tabs)]})
        if m := re.fullmatch(re.escape(mergo_google.SHEETS) + r"/(\w+)/values/(.+)", url):
            sid, rng = m[1], unquote(m[2])
            tab, start = rng.split("!")
            rows = self.files[sid]["tabs"][tab]
            if method == "PUT":
                first = int(re.sub(r"\D", "", start)) - 1
                rows[first:first + len(kw["json"]["values"])] = kw["json"]["values"]
                return httpx.Response(200, json={})
            return httpx.Response(200, json={"values": rows})
        if method == "POST" and url == mergo_google.DRAFTS_UPLOAD:
            assert kw["headers"]["Content-Type"] == "message/rfc822"
            self.drafts.append(kw["content"])
            return httpx.Response(200, json={"id": f"r-draft{len(self.drafts)}", "message": {"id": "m1"}})
        raise AssertionError(f"unexpected Google call {method} {url}")


@pytest.fixture
def google(client, monkeypatch, tmp_path):
    s = get_settings()
    for k, v in {"allow_real_sending": False, "test_allowed_recipients": f"{TESTER},{TESTER2}",
                 "storage_dir": str(tmp_path),
                 "gmail_client_id": "cid.apps.googleusercontent.com", "gmail_client_secret": "csecret"}.items():
        monkeypatch.setattr(s, k, v)
    fake = FakeGoogle()
    monkeypatch.setattr(gmail, "_google", fake)
    gmail._tokens.clear()
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        conn = db.scalar(select(GmailConnection).where(GmailConnection.tenant_id == tnt))
        saved = None if conn is None else {k: getattr(conn, k) for k in ("status", "scopes", "refresh_token_enc")}
        if conn is None:
            conn = GmailConnection(tenant_id=tnt, email="crm-mailbox@example.org", refresh_token_enc="")
            db.add(conn)
        conn.status, conn.refresh_token_enc = "connected", gmail.encrypt("rt-mergo")
        conn.scopes = f"openid email {gmail.DRIVE_SCOPE}"  # drafts not allowed yet
        db.commit()
        conn_id = conn.id
    yield fake, tnt, conn_id
    with SessionLocal() as db:
        conn = db.get(GmailConnection, conn_id)
        if saved is None:
            db.delete(conn)
        else:
            for k, v in saved.items():
                setattr(conn, k, v)
        db.commit()
    gmail._tokens.clear()


def test_one_click_mergo(client, admin, employees, google):
    fake, tnt, conn_id = google
    yatin = employees["Yatin"]["id"]
    course = client.post("/api/courses", headers=admin, json={
        "code": "MRG-1", "name": "Mergo Test Course", "application_link": "https://azisly.example/mergo"}).json()
    cid = course["id"]

    # ---- brochure: only document/image files, stored, downloadable, replaceable
    assert client.post(f"/api/courses/{cid}/brochure", headers=admin,
                       files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 400
    r = client.post(f"/api/courses/{cid}/brochure", headers=admin,
                    files={"file": ("Mergo Course Brochure.pdf", b"%PDF-1.4 brochure", "application/pdf")})
    assert r.status_code == 200, r.text
    assert r.json()["brochure_filename"] == "Mergo Course Brochure.pdf"
    assert client.get(f"/api/courses/{cid}/brochure", headers=admin).content == b"%PDF-1.4 brochure"

    with SessionLocal() as db:
        for i, email in enumerate((TESTER, TESTER2, "real.student1@example.org", "real.student2@example.org")):
            db.add(Student(tenant_id=tnt, full_name=f"Mergo Student{i}", email=email, email_valid=True,
                           qualification="MBA", passing_year=2031, data_source="test"))
        db.commit()
    req = {"name": "Mergo one-click", "course_id": cid,
           "filters": {"op": "and", "conditions": [{"field": "qualification", "value": ["MBA"]},
                                                   {"field": "passing_year", "value": [2031]}]},
           "assign": {"employee_ids": [yatin], "when": "engaged"},
           "email": {"delivery": "mergo", "subject": "{{student_name}}, meet {{course_name}}",
                     "body": "Hi {{first_name}},\nApply: {{course_link}}"}}

    # ---- launch while Gmail drafts aren't allowed: launch works, the reason is shown, file download remains
    r = client.post("/api/outreach/launch", headers=admin, json=req)
    assert r.status_code == 200, r.text
    o = r.json()
    assert "Gmail drafts" in o["summary"]["mergo_google"]["error"]
    assert "Gmail drafts" in o["email_campaign"]["google_problem"]
    assert o["email_campaign"]["brochure"] == "Mergo Course Brochure.pdf" and not fake.files

    # ---- after Reconnect Gmail (all permissions): prepare in Google
    with SessionLocal() as db:
        db.get(GmailConnection, conn_id).scopes = ALL_SCOPES
        db.commit()
    r = client.post(f"/api/outreach/{o['id']}/mergo-google", headers=admin)
    assert r.status_code == 200, r.text
    o = r.json()
    g = o["summary"]["mergo_google"]
    assert g["error"] is None and g["test_only"] is True and g["recipients"] == 2
    assert g["brochure"] == "Mergo Course Brochure.pdf" and g["draft_id"] == "r-draft1"
    assert g["draft_subject"] == "{{Full Name}}, meet {{Course}}"
    (sid, f), = fake.files.items()
    assert "TEST inboxes only" in f["title"]
    rows = f["tabs"]["Day 1"]
    assert rows[0][:4] == ["Email Address", "First Name", "Full Name", "Course"]
    assert sorted(r[0] for r in rows[1:]) == sorted([TESTER, TESTER2])
    rows[1:] = sorted(rows[1:], key=lambda r: r[0] != TESTER)  # TESTER first
    # each recipient carries the CRM's own tracked link + open image (statuses reach the CRM at once)
    head = rows[0]
    assert head[-1] == "Open Image"
    link2, img2 = rows[2][head.index("Course Link")], rows[2][-1]
    assert "/api/t/c/" in link2 and img2.endswith(".gif") and "/api/t/o/" in img2
    raw = fake.drafts[0]
    assert b"{{First Name}}" in raw and b"{{Course Link}}" in raw and b"Mergo Course Brochure.pdf" in raw
    assert b"{{Open Image}}" in raw
    assert b"Subject: {{Full Name}}, meet {{Course}}" in raw
    managed = [s for s in o["mergo_sheets"] if s.get("managed")]
    assert len(managed) == 1 and managed[0]["url"].endswith("#gid=100")

    # ---- not sent by Mergo yet: waiting, not an error
    o = client.post(f"/api/outreach/{o['id']}/mergo-sync", headers=admin).json()
    s = next(x for x in o["mergo_sheets"] if x.get("managed"))
    assert s["error"] is None and s["waiting"] is True

    # ---- Mergo sent it and wrote its Merge status column: the CRM reads it with the connected account
    rows[0] += ["Merge status", "Merge date"]
    rows[1] += ["OPENED", "2026-12-04 10:00"]
    o = client.post(f"/api/outreach/{o['id']}/mergo-sync", headers=admin).json()
    s = next(x for x in o["mergo_sheets"] if x.get("managed"))
    assert s["error"] is None and s["waiting"] is False and s["counts"].get("OPENED") == 1
    with SessionLocal() as db:
        st = db.scalar(select(Student).where(Student.email == TESTER))
        lead = db.scalar(select(CourseLead).where(CourseLead.student_id == st.id, CourseLead.course_id == cid))
        assert lead.status == "opened" and lead.assigned_employee_id == yatin  # engaged -> the outreach team

    # ---- the second tester opens the email: the CRM's open image -> opened + given to the team immediately
    from urllib.parse import urlparse
    from app.services import email_tracking as et

    def lead2():
        with SessionLocal() as db:
            st2 = db.scalar(select(Student).where(Student.email == TESTER2))
            return db.scalar(select(CourseLead).where(CourseLead.student_id == st2.id, CourseLead.course_id == cid))
    assert lead2().assigned_employee_id is None and lead2().status != "opened"
    assert client.get(urlparse(img2).path).status_code == 200
    assert lead2().status == "opened" and lead2().assigned_employee_id == yatin
    r = client.get(urlparse(link2).path, follow_redirects=False)  # tracked click -> the real course page
    assert r.status_code in (302, 307) and r.headers["location"] == "https://azisly.example/mergo"
    assert lead2().status == "link_clicked"
    # ... and a reply from the student's address arrives in the Gmail mailbox -> responded
    with SessionLocal() as db:
        conn = db.get(GmailConnection, conn_id)
        kind = et.process_gmail_message(db, conn, {"id": "reply-mergo-1", "labelIds": ["INBOX"],
                                                   "payload": {"headers": [{"name": "From", "value": TESTER2},
                                                                           {"name": "Subject", "value": "Re: course"}]}})
        db.commit()
    assert kind == "reply" and lead2().status == "responded"

    # ---- a fresh sheet + draft: the earlier sheet stays linked (Mergo may have been sent from it)
    o = client.post(f"/api/outreach/{o['id']}/mergo-google", headers=admin).json()
    managed = [s for s in o["mergo_sheets"] if s.get("managed")]
    assert len(managed) == 2 and len(fake.files) == 2 and [bool(s.get("previous")) for s in managed] == [True, False]

    # ---- a CRM-made sheet linked by hand (private, not shared) is read with the connected account
    fake.files[sid]["tabs"]["Day 1"][1][-2] = "CLICKED"
    r = client.post(f"/api/outreach/{o['id']}/mergo-sheets", headers=admin,
                    json={"url": f"https://docs.google.com/spreadsheets/d/{sid}/edit?gid=100#gid=100"})
    assert r.status_code == 200, r.text
    linked = next(s for s in r.json()["mergo_sheets"] if not s.get("managed"))
    assert linked["error"] is None and linked["counts"].get("CLICKED") == 1

    assert client.delete(f"/api/courses/{cid}/brochure", headers=admin).json()["brochure_filename"] is None
