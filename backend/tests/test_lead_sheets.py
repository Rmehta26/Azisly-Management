"""Salespeople's Google Sheets: created + shared, dropdowns/date pickers, edits in the sheet saved to the CRM
(only the salesperson's own leads), problems explained in the sheet, reassigned leads removed.
Google is simulated - nothing leaves this machine."""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import httpx
import pytest
from sqlalchemy import delete, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import (
    CommunicationLog, Course, CourseLead, Employee, FollowUp, GmailConnection, LeadSheet, Student, Tenant,
)
from app.services import gmail
from app.services import lead_sheets as svc
from app.services.tenant_settings import update_tenant_settings

from .conftest import EMP_PASS, login

IST = timezone(timedelta(hours=5, minutes=30))


class FakeSheets:
    def __init__(self):
        self.files, self.perms, self.batches, self.puts, self.modified_calls = {}, [], [], 0, 0

    def __call__(self, method, url, token=None, **kw):
        if url == gmail.TOKEN_URL:
            return httpx.Response(200, json={"access_token": "at-sheets", "expires_in": 3600})
        assert token, f"unauthenticated Google call {url}"
        if method == "POST" and url == svc.SHEETS:
            props = kw["json"]["properties"]
            if props.get("locale") not in ("en_US", "en_GB"):  # what real Google accepts (it rejects en_IN)
                return httpx.Response(400, json={"error": {"message": f"Unsupported locale: {props.get('locale')}"}})
            sid = f"sheet{len(self.files) + 1}"
            self.files[sid] = {"title": kw["json"]["properties"]["title"], "tabs": {}}
            return httpx.Response(200, json={"spreadsheetId": sid,
                                             "spreadsheetUrl": f"https://docs.google.com/spreadsheets/d/{sid}/edit",
                                             "sheets": [{"properties": {"sheetId": 0}}, {"properties": {"sheetId": 1}}]})
        if method == "GET" and (m := re.fullmatch(re.escape(svc.DRIVE) + r"/(\w+)", url)):
            self.modified_calls += 1  # Google's modifiedTime changes whenever the content does
            digest = hashlib.sha256(json.dumps(self.files[m[1]]["tabs"], default=str).encode()).hexdigest()
            return httpx.Response(200, json={"modifiedTime": digest[:20]})
        if m := re.fullmatch(re.escape(svc.DRIVE) + r"/(\w+)/permissions", url):
            self.perms.append({"sid": m[1], "notify": kw["params"]["sendNotificationEmail"], **kw["json"]})
            return httpx.Response(200, json={"id": "perm1"})
        if m := re.fullmatch(re.escape(svc.SHEETS) + r"/(\w+):batchUpdate", url):
            self.batches.append((m[1], kw["json"]["requests"]))
            return httpx.Response(200, json={})
        if m := re.fullmatch(re.escape(svc.SHEETS) + r"/(\w+)/values/(.+)", url):
            sid, rng = m[1], unquote(m[2])
            tab = rng.split("!")[0]
            tabs = self.files[sid]["tabs"]
            if method == "POST" and rng.endswith(":clear"):
                start = re.match(r"A(\d+)", rng.split("!")[1])
                del tabs.setdefault(tab, [])[(int(start[1]) - 1) if start else 0:]
            elif method == "PUT":
                self.puts += 1
                new = [list(r) for r in kw["json"]["values"]]
                old = tabs.get(tab, [])
                tabs[tab] = new + old[len(new):]  # written over the old rows; anything below stays until cleared
            elif method == "GET":
                assert kw["params"]["valueRenderOption"] == "UNFORMATTED_VALUE"
                return httpx.Response(200, json={"values": tabs.get(tab, [])})
            return httpx.Response(200, json={})
        raise AssertionError(f"unexpected Google call {method} {url}")

    def rows(self, sid):
        return self.files[sid]["tabs"][svc.TAB]


@pytest.fixture
def sheets(client, monkeypatch):
    s = get_settings()
    for k, v in {"allow_real_sending": False, "test_allowed_recipients": "",
                 "gmail_client_id": "cid.apps.googleusercontent.com", "gmail_client_secret": "csecret"}.items():
        monkeypatch.setattr(s, k, v)
    fake = FakeSheets()
    monkeypatch.setattr(gmail, "_google", fake)
    gmail._tokens.clear()
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        conn = db.scalar(select(GmailConnection).where(GmailConnection.tenant_id == tnt))
        saved = None if conn is None else {k: getattr(conn, k) for k in ("status", "scopes", "refresh_token_enc")}
        if conn is None:
            conn = GmailConnection(tenant_id=tnt, email="crm-mailbox@example.org", refresh_token_enc="")
            db.add(conn)
        conn.status, conn.refresh_token_enc = "connected", gmail.encrypt("rt-sheets")
        conn.scopes = "https://www.googleapis.com/auth/gmail.send openid email"  # Sheets not allowed yet
        db.commit()
        conn_id = conn.id
    yield fake, tnt, conn_id
    with SessionLocal() as db:  # leave nothing behind for later tests (they must never reach real Google)
        db.execute(delete(LeadSheet))
        update_tenant_settings(db, tnt, {"lead_sheets_enabled": False})
        conn = db.get(GmailConnection, conn_id)
        if saved is None:
            db.delete(conn)
        else:
            for k, v in saved.items():
                setattr(conn, k, v)
        db.commit()
    gmail._tokens.clear()


def _serial(d: datetime) -> float:
    return svc._serial(d.astimezone(IST).replace(tzinfo=None))


def test_google_sheet_two_way_sync(client, admin, employees, sheets):
    fake, tnt, conn_id = sheets
    yatin, eshna = employees["Yatin"]["id"], employees["Eshna"]["id"]
    with SessionLocal() as db:
        course = db.scalar(select(Course).where(Course.tenant_id == tnt).limit(1))
        leads = []
        for i, owner in enumerate((yatin, yatin, eshna)):
            st = Student(tenant_id=tnt, full_name=f"Sheet Student {i}", email=f"sheet{i}@example.org",
                         email_valid=True, qualification="MBA", data_source="test")
            db.add(st)
            db.flush()
            lead = CourseLead(tenant_id=tnt, student_id=st.id, course_id=course.id, status="new",
                              assigned_employee_id=owner)
            if i == 1:  # an existing follow-up: unchanged in the sheet -> must NOT count as a change
                lead.next_follow_up_at = (datetime.now(IST) + timedelta(days=10)).replace(
                    hour=11, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
            db.add(lead)
            db.flush()
            leads.append((lead.id, lead.lead_code))
        db.commit()
    (l1, c1), (l2, c2), (l3, c3) = leads

    # ---- Sheets not allowed by the connected account yet -> clear message, can't switch on
    ov = client.get("/api/lead-sheets", headers=admin).json()
    assert "allowed Google Sheets" in ov["problem"] and ov["enabled"] is False
    assert client.post("/api/lead-sheets/enable", headers=admin).status_code == 400
    with SessionLocal() as db:
        db.get(GmailConnection, conn_id).scopes += " " + gmail.DRIVE_SCOPE
        db.commit()
    emp_login = login(client, "yatin@azisly.ai", EMP_PASS)
    assert client.post("/api/lead-sheets/enable", headers=emp_login).status_code == 403  # admins only

    # ---- switch on: every salesperson with leads gets a sheet, shared with them (no Google email in test mode)
    r = client.post("/api/lead-sheets/enable", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["synced"] >= 2
    ov = client.get("/api/lead-sheets", headers=admin).json()
    assert ov["problem"] is None and ov["enabled"] is True
    mine = client.get("/api/lead-sheets/mine", headers=emp_login).json()
    assert mine["available"] and mine["sheet"]["status"] == "active"
    sid = mine["sheet"]["url"].split("/d/")[1].split("/")[0]
    perm = next(p for p in fake.perms if p["sid"] == sid)
    assert perm["emailAddress"] == employees["Yatin"]["company_email"] and perm["role"] == "writer"
    assert perm["notify"] == "false"  # test-mode lock: Google doesn't email the employee
    assert "Yatin" in fake.files[sid]["title"]

    rows = fake.rows(sid)
    assert rows[0] == svc.COLUMNS
    codes = [r[0] for r in rows[1:]]
    assert c1 in codes and c2 in codes and c3 not in codes  # only Yatin's own leads
    reqs = [q for s, batch in fake.batches if s == sid for q in batch]
    kinds = {q["setDataValidation"]["rule"]["condition"]["type"] for q in reqs if "setDataValidation" in q}
    assert kinds == {"ONE_OF_LIST", "DATE_IS_VALID"}  # dropdowns + calendar date cells
    status_list = next(q["setDataValidation"]["rule"]["condition"]["values"] for q in reqs
                       if "setDataValidation" in q
                       and q["setDataValidation"]["range"]["startColumnIndex"] == svc.COLUMNS.index("Lead Status"))
    assert {"userEnteredValue": "Interested"} in status_list
    assert any(q.get("addProtectedRange", {}).get("protectedRange", {}).get("warningOnly") for q in reqs)

    # ---- Yatin edits the sheet (dropdown values, dates as date cells) + tries to touch Eshna's lead
    col = {c: i for i, c in enumerate(svc.COLUMNS)}
    now = datetime.now(IST).replace(second=0, microsecond=0)
    r1 = next(r for r in rows if r[0] == c1)
    r1[col["Lead Status"]], r1[col["Interest Level"]] = "Interested", "Hot"
    r1[col["Last Contacted"]], r1[col["Contacted Via"]] = _serial(now - timedelta(hours=2)), "Call"
    r1[col["Next Follow-up"]], r1[col["Follow-up Via"]] = _serial(now + timedelta(days=3)), "WhatsApp"
    r1[col["Notes"]] = "Spoke on the phone, wants fee details"
    r2 = next(r for r in rows if r[0] == c2)
    r2[col["Last Contacted"]] = _serial(now + timedelta(days=5))  # future -> refused, explained in the sheet
    other = [c3] + [""] * (len(svc.COLUMNS) - 1)
    other[col["Lead Status"]] = "Not Interested"
    rows.append(other)
    puts_before = fake.puts

    r = client.post("/api/lead-sheets/mine/sync", headers=emp_login)
    assert r.status_code == 200, r.text
    assert r.json()["last_changes"] == 1 and r.json()["problems"] == 1  # the future date (Eshna's row just dropped)

    with SessionLocal() as db:  # saved in the CRM -> both dashboards read it from here
        lead = db.get(CourseLead, l1)
        assert lead.status == "interested" and lead.interest_level == "hot"
        fu = db.scalar(select(FollowUp).where(FollowUp.lead_id == l1, FollowUp.status == "pending"))
        assert fu.channel == "whatsapp" and fu.employee_id == yatin
        log = db.scalar(select(CommunicationLog).where(CommunicationLog.lead_id == l1, CommunicationLog.channel == "call"))
        assert log and "fee details" in log.content
        assert db.get(CourseLead, l2).status == "new"
        assert db.get(CourseLead, l3).status == "new"  # Eshna's lead untouched

    rows = fake.rows(sid)  # sheet rewritten from the CRM, with the outcome per row
    by = {r[0]: r for r in rows[1:]}
    assert by[c1][col["Lead Status"]] == "Interested" and by[c1][col["CRM check"]].startswith("Saved")
    assert by[c2][col["CRM check"]].startswith("Not saved")
    assert c3 not in by and fake.puts > puts_before

    # ---- nothing changed -> the sheet isn't read or rewritten (cheap check only), and never emptied mid-rewrite
    puts_before = fake.puts
    reads = []
    real = gmail._google

    def spy(method, url, token=None, **kw):
        if method == "GET" and "/values/" in url:
            reads.append(url)
        return real(method, url, token, **kw)
    gmail._google = spy
    assert client.post("/api/lead-sheets/mine/sync", headers=emp_login).status_code == 200
    assert fake.puts == puts_before and not reads
    gmail._google = real
    assert len(fake.rows(sid)) == len(codes) + 1 - 0  # header + Yatin's 2 leads, no leftovers below

    # ---- the CRM changes a lead (e.g. a student clicked an email): the old value still in the sheet must NOT
    #      undo it on the next sync (regression: a sync turned "Link Clicked" back into "Email Sent")
    with SessionLocal() as db:
        db.get(CourseLead, l1).status = "converted"
        db.commit()
    assert client.post("/api/lead-sheets/mine/sync", headers=emp_login).json()["last_changes"] == 0
    with SessionLocal() as db:
        assert db.get(CourseLead, l1).status == "converted"
    assert {r[0]: r for r in fake.rows(sid)[1:]}[c1][col["Lead Status"]] == "Converted"  # sheet refreshed
    # ... while a real edit in the sheet is still saved
    rows = fake.rows(sid)
    next(r for r in rows if r[0] == c1)[col["Interest Level"]] = "Warm"
    assert client.post("/api/lead-sheets/mine/sync", headers=emp_login).json()["last_changes"] == 1
    with SessionLocal() as db:
        assert db.get(CourseLead, l1).interest_level == "warm" and db.get(CourseLead, l1).status == "converted"

    # ---- lead moved to Eshna -> leaves Yatin's sheet, appears in hers on the next sync
    with SessionLocal() as db:
        db.get(CourseLead, l2).assigned_employee_id = eshna
        db.commit()
    assert client.post(f"/api/lead-sheets/employee/{yatin}/sync", headers=admin).status_code == 200
    assert c2 not in [r[0] for r in fake.rows(sid)[1:]]
    with SessionLocal() as db:
        assert svc.sync_all(db) >= 2
        esid = db.scalar(select(LeadSheet.spreadsheet_id).where(LeadSheet.employee_id == eshna))
        assert db.scalar(select(Employee.company_email).where(Employee.id == eshna)) in \
            [p["emailAddress"] for p in fake.perms if p["sid"] == esid]
    assert c2 in [r[0] for r in fake.rows(esid)[1:]]

    # ---- Google refuses -> sheet marked with the error, nothing crashes
    def broken(method, url, token=None, **kw):
        if url == gmail.TOKEN_URL:
            return httpx.Response(200, json={"access_token": "x", "expires_in": 3600})
        return httpx.Response(403, json={"error": {"message": "The caller does not have permission"}})
    gmail._google = broken  # the fixture's monkeypatch puts the original back
    with SessionLocal() as db:  # force a rewrite attempt
        db.get(LeadSheet, db.scalar(select(LeadSheet.id).where(LeadSheet.employee_id == yatin))).data_hash = None
        db.commit()
    s = client.post(f"/api/lead-sheets/employee/{yatin}/sync", headers=admin).json()
    assert s["status"] == "error" and "403" in s["last_error"]
