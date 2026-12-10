"""Email Status Tracking end to end against a fake Google (OAuth, Gmail API, Pub/Sub): connect Gmail, send from
a student's profile, estimated open, click, reply via push + history sync, bounce via Pub/Sub pull, failure,
daily figures, follow-up queue, employee permissions and the 9 AM report."""
import base64
import email
import json
import time
from datetime import datetime, timedelta, timezone
from email import policy
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import CourseLead, EmailMessage, GmailConnection, Student, Tenant
from app.services import email_jobs, gmail
from app.services.email_tracking import IST

from .conftest import EMP_PASS, login

MAILBOX = "crm-mailbox@example.org"  # the connected company Gmail account (fake)


class FakeGoogle:
    def __init__(self):
        self.sent, self.inbox, self.pending, self.pubsub = [], {}, [], []
        self.fail_send = False

    def add_inbound(self, mid, thread, headers, parts=None, snippet="", notify=True):
        self.inbox[mid] = {"id": mid, "threadId": thread, "labelIds": ["INBOX"], "snippet": snippet,
                           "internalDate": str(int(time.time() * 1000)),
                           "payload": {"headers": [{"name": k, "value": v} for k, v in headers.items()],
                                       "parts": parts or []}}
        self.pending.append(mid)
        if notify:
            self.pubsub.append({"ackId": f"a-{mid}", "message": {"data": base64.b64encode(json.dumps(
                {"emailAddress": MAILBOX, "historyId": "300"}).encode()).decode()}})

    def __call__(self, method, url, token=None, **kw):
        if url == gmail.TOKEN_URL:
            if kw["data"]["grant_type"] == "authorization_code":
                return httpx.Response(200, json={"access_token": "at-1", "refresh_token": "rt-secret-value",
                                                 "expires_in": 3600, "scope": " ".join(gmail.SCOPES)})
            assert kw["data"]["refresh_token"] == "rt-secret-value"  # decrypted correctly
            return httpx.Response(200, json={"access_token": "at-2", "expires_in": 3600})
        if "revoke" in url:
            return httpx.Response(200, json={})
        assert token, f"unauthenticated Google call {url}"
        if url.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": MAILBOX, "historyId": "100"})
        if url.endswith("/messages/send"):
            if self.fail_send:
                return httpx.Response(400, json={"error": {"message": "Invalid To header"}})
            self.sent.append(email.message_from_bytes(base64.urlsafe_b64decode(kw["json"]["raw"]),
                                                      policy=policy.default))
            n = len(self.sent)
            return httpx.Response(200, json={"id": f"gmsg{n}", "threadId": f"thr{n}"})
        if url.endswith("/watch"):
            return httpx.Response(200, json={"historyId": "100", "expiration": str(int((time.time() + 7 * 86400) * 1000))})
        if url.endswith("/history"):
            ids, self.pending = self.pending, []
            return httpx.Response(200, json={"historyId": "300", "history": [
                {"messagesAdded": [{"message": {"id": i}}]} for i in ids]})
        if "/messages/" in url:
            return httpx.Response(200, json=self.inbox[url.rsplit("/", 1)[1]])
        if url.endswith(":pull"):
            msgs, self.pubsub = self.pubsub, []
            return httpx.Response(200, json={"receivedMessages": msgs})
        if url.endswith(":acknowledge"):
            return httpx.Response(200, json={})
        raise AssertionError(f"unexpected Google call {method} {url}")


@pytest.fixture
def google(monkeypatch):
    s = get_settings()
    for k, v in {"email_mode": "gmail", "allow_real_sending": False, "gmail_client_id": "cid.apps.googleusercontent.com",
                 "gmail_client_secret": "csecret", "gmail_pubsub_topic": "projects/p/topics/gmail",
                 "gmail_pubsub_subscription": "projects/p/subscriptions/gmail-crm", "gmail_push_token": "push-secret",
                 "test_allowed_recipients": "track1@example.org,track2@example.org,track3@example.org",
                 "tracking_base_url": "https://crm.example.org"}.items():
        monkeypatch.setattr(s, k, v)
    g = FakeGoogle()
    monkeypatch.setattr(gmail, "_google", g)
    gmail._tokens.clear()
    return g


def _student(db, tenant_id, name, mail, opt_in=True):
    st = Student(tenant_id=tenant_id, full_name=name, email=mail, email_valid=True, email_opt_in=opt_in,
                 qualification="MBA", data_source="test")
    db.add(st)
    db.flush()
    return st


def test_email_status_tracking(client, admin, employees, google):
    bdm = next(c["id"] for c in client.get("/api/courses", headers=admin).json() if c["name"] == "BDM")
    with SessionLocal() as db:
        tnt = db.scalar(select(Tenant.id).limit(1))
        studs = {"s1": _student(db, tnt, "Track One", "track1@example.org"),
                 "s2": _student(db, tnt, "Track Two", "track2@example.org"),
                 "s3": _student(db, tnt, "Track Three", "track3@example.org"),
                 "s4": _student(db, tnt, "Outside Student", "outsider@example.org"),
                 "s5": _student(db, tnt, "Opted Out", "optout@example.org", opt_in=False)}
        lead1 = CourseLead(tenant_id=tnt, student_id=studs["s1"].id, course_id=bdm, status="new",
                           assigned_employee_id=employees["Yatin"]["id"])
        db.add(lead1)
        db.commit()
        ids = {k: v.id for k, v in studs.items()}
        lead1_id = lead1.id

    # ---- 1. connect Gmail with OAuth 2.0; refresh token stored encrypted
    assert client.get("/api/gmail/status", headers=admin).json()["connected"] is False
    url = client.get("/api/gmail/connect", headers=admin).json()["url"]
    q = parse_qs(urlparse(url).query)
    assert q["client_id"] == ["cid.apps.googleusercontent.com"] and q["access_type"] == ["offline"]
    assert "https://www.googleapis.com/auth/gmail.send" in q["scope"][0] and "pubsub" in q["scope"][0]
    yatin = login(client, "yatin@azisly.ai", EMP_PASS)
    assert client.get("/api/gmail/connect", headers=yatin).status_code == 403  # admins only
    assert client.get("/api/gmail/oauth/callback", params={"code": "c", "state": "forged"}).status_code == 400
    r = client.get("/api/gmail/oauth/callback", params={"code": "auth-code", "state": q["state"][0]})
    assert r.status_code == 200 and "Gmail connected" in r.text
    with SessionLocal() as db:
        conn = db.scalar(select(GmailConnection))
        assert conn.email == MAILBOX and "rt-secret-value" not in conn.refresh_token_enc
        assert gmail.decrypt(conn.refresh_token_enc) == "rt-secret-value" and conn.watch_expires_at is not None
    st = client.get("/api/gmail/status", headers=admin).json()
    assert st["connected"] and st["email"] == MAILBOX and "rt-secret" not in json.dumps(st)

    # ---- 2. send from the student profile -> SENT through Gmail, delivery unknown, ids stored
    body = "Hi Track One,\n\nBrochure: https://azisly.ai/bdm-brochure\nApply: https://azisly.ai/apply?c=bdm\n\nAzisly.ai"
    r = client.post(f"/api/students/{ids['s1']}/emails", headers=admin,
                    json={"subject": "BDM programme", "body": body, "lead_id": lead1_id})
    assert r.status_code == 200, r.text
    m1 = r.json()
    assert m1["send_status"] == "sent" and m1["provider"] == "gmail" and m1["delivery"] == "unknown"
    assert m1["gmail_message_id"] == "gmsg1" and m1["gmail_thread_id"] == "thr1"
    assert [e["type"] for e in m1["events"]] == ["sent"]
    tid = m1["tracking_id"]
    out = google.sent[-1]
    assert out["Message-ID"].startswith(f"<azisly.{tid}@") and out["To"] == "track1@example.org"
    assert MAILBOX in out["From"] and out["List-Unsubscribe"]
    html = out.get_body(("html",)).get_content()
    assert f"https://crm.example.org/api/t/o/{tid}.gif" in html
    assert f"https://crm.example.org/api/t/c/{tid}/0" in html and f"https://crm.example.org/api/t/c/{tid}/1" in html
    with SessionLocal() as db:
        assert db.get(CourseLead, lead1_id).status == "contacted"

    # test-mode lock: a student who isn't on the test list is never contacted
    r = client.post(f"/api/students/{ids['s4']}/emails", headers=admin, json={"subject": "Hi", "body": "Hello"})
    assert r.json()["send_status"] == "simulated" and len(google.sent) == 1
    # consent respected
    r = client.post(f"/api/students/{ids['s5']}/emails", headers=admin, json={"subject": "Hi", "body": "Hello"})
    assert r.status_code == 400 and "opted out" in r.text.lower()

    # ---- 3. estimated open (pixel): several fetches in the same minute count once
    if datetime.now(timezone.utc).second >= 58:  # don't let the 3 fetches straddle a minute boundary
        time.sleep(3)
    for _ in range(3):
        px = client.get(f"/api/t/o/{tid}.gif", headers={"User-Agent": "Mozilla/5.0 (via ggpht.com GoogleImageProxy)"})
        assert px.status_code == 200 and px.headers["content-type"] == "image/gif"
    assert client.get("/api/t/o/not-a-real-id.gif").status_code == 200  # never errors for mail clients

    # ---- 4. click -> redirect to the stored URL only (no open redirect)
    c = client.get(f"/api/t/c/{tid}/0", follow_redirects=False)
    assert c.status_code == 302 and c.headers["location"] == "https://azisly.ai/bdm-brochure"
    assert client.get(f"/api/t/c/{tid}/9", follow_redirects=False).status_code == 404
    assert client.get("/api/t/c/0123/0", follow_redirects=False).status_code == 404

    # ---- 5. reply detected via Pub/Sub push + mailbox history (counted once even if seen again)
    google.add_inbound("in1", "thr1", {"From": "Track One <track1@example.org>", "To": MAILBOX,
                                       "Subject": "Re: BDM programme", "In-Reply-To": out["Message-ID"]},
                       snippet="Yes please call me tomorrow", notify=False)
    push = {"message": {"data": base64.b64encode(json.dumps({"emailAddress": MAILBOX,
                                                             "historyId": "300"}).encode()).decode()}}
    assert client.post("/api/gmail/push", params={"token": "wrong"}, json=push).status_code == 403
    assert client.post("/api/gmail/push", params={"token": "push-secret"}, json=push).status_code == 204
    google.pending.append("in1")  # Gmail reports the same message again later
    client.post("/api/gmail/sync", headers=admin)

    hist = client.get(f"/api/students/{ids['s1']}/emails", headers=admin).json()
    e1 = next(x for x in hist if x["tracking_id"] == tid)
    assert e1["open_count"] == 1 and e1["click_count"] == 1 and e1["reply_count"] == 1
    assert [e["type"] for e in e1["events"]] == ["sent", "opened", "clicked", "responded"]
    assert e1["category"] == "replied" and e1["action"] == "Contact the candidate"
    with SessionLocal() as db:
        assert db.get(CourseLead, lead1_id).status == "responded"  # engagement only - never "interested"

    # ---- 6. bounce detected via Pub/Sub pull (background job); a delay notice is ignored
    m2 = client.post(f"/api/students/{ids['s2']}/emails", headers=admin, json={"subject": "MBA", "body": "Hello"}).json()

    def dsn(status):
        return [{"mimeType": "message/delivery-status", "headers": [], "body": {"data": base64.urlsafe_b64encode(
                    f"Status: {status}\nDiagnostic-Code: smtp; 550 5.1.1 user unknown".encode()).decode()}},
                {"mimeType": "text/rfc822-headers", "headers": [], "body": {"data": base64.urlsafe_b64encode(
                    f"Message-ID: <azisly.{m2['tracking_id']}@x>".encode()).decode()}}]
    hdr = {"From": "Mail Delivery Subsystem <mailer-daemon@googlemail.com>",
           "Content-Type": "multipart/report; report-type=delivery-status"}
    google.add_inbound("dly", "t9", hdr, dsn("4.4.7"))
    google.add_inbound("bnc", "t9", hdr, dsn("5.1.1"))
    with SessionLocal() as db:
        assert email_jobs.tick(db)["synced"] == 1
    h2 = client.get(f"/api/students/{ids['s2']}/emails", headers=admin).json()[0]
    assert h2["bounced_at"] and "user unknown" in h2["bounce_reason"] and h2["category"] == "bounced"
    assert h2["delivery"] == "bounced" and [e["type"] for e in h2["events"]] == ["sent", "bounced"]
    with SessionLocal() as db:
        assert db.get(Student, ids["s2"]).email_valid is False  # verify the address before resending
    assert client.post(f"/api/students/{ids['s2']}/emails", headers=admin,
                       json={"subject": "again", "body": "x"}).status_code == 400

    # ---- 7. sending failure recorded as FAILED
    google.fail_send = True
    m3 = client.post(f"/api/students/{ids['s3']}/emails", headers=admin, json={"subject": "CATF", "body": "x"}).json()
    google.fail_send = False
    assert m3["send_status"] == "failed" and "Invalid To" in m3["error"] and m3["events"][0]["type"] == "failed"

    # ---- 8. dashboard figures by date (event timestamps, India time)
    s = client.get("/api/email-activity/summary", headers=admin).json()
    assert (s["sent"], s["failed"], s["opened_emails"], s["clicks"], s["replies"], s["bounced"]) == (2, 1, 1, 1, 1, 1)
    assert s["simulated"] >= 1  # test-mode copies (campaign emails of earlier tests are tracked too)
    assert client.get("/api/email-activity/summary", headers=admin, params={"preset": "yesterday"}).json()["sent"] == 0
    today = datetime.now(IST).date()
    wk = client.get("/api/email-activity/summary", headers=admin, params={
        "preset": "custom", "date_from": str(today - timedelta(days=6)), "date_to": str(today)}).json()
    assert wk["sent"] == 2
    assert client.get("/api/email-activity/summary", headers=admin, params={"course_id": bdm}).json()["sent"] == 1
    assert client.get("/api/email-activity/summary", headers=admin,
                      params={"employee_id": employees["Yatin"]["id"]}).json()["replies"] == 1
    assert client.get("/api/email-activity/summary", headers=admin, params={"student_q": "track two"}).json()["bounced"] == 1

    # ---- 9. Daily Follow-up Queue + follow-up task through the existing follow-up system
    qd = client.get("/api/email-activity/queue", headers=admin).json()
    cats = {r["email"]: r["category"] for r in qd["items"]}
    assert cats == {"track1@example.org": "replied", "track2@example.org": "bounced", "track3@example.org": "failed"}
    assert qd["items"][0]["category"] == "replied"  # most urgent first
    assert [r["email"] for r in client.get("/api/email-activity/queue", headers=admin,
                                           params={"category": "bounced"}).json()["items"]] == ["track2@example.org"]
    assert s["needs_follow_up"] == 3
    due = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert client.post("/api/follow-ups", headers=admin, json={"lead_id": lead1_id, "due_at": due,
                                                               "notes": "Replied - call", "channel": "call"}).status_code == 200
    row = next(r for r in client.get("/api/email-activity/queue", headers=admin).json()["items"]
               if r["email"] == "track1@example.org")
    assert row["follow_up_scheduled"] is True

    # ---- 10. permissions: employees see only their own students
    assert [r["email"] for r in client.get("/api/email-activity/queue", headers=yatin).json()["items"]] == \
        ["track1@example.org"]
    eshna = login(client, "eshna@azisly.ai", EMP_PASS)
    assert client.get("/api/email-activity/queue", headers=eshna).json()["items"] == []
    assert client.get(f"/api/students/{ids['s1']}/emails", headers=eshna).status_code == 404
    assert client.post(f"/api/students/{ids['s1']}/emails", headers=eshna,
                       json={"subject": "x", "body": "y"}).status_code == 404
    assert client.get("/api/gmail/status", headers=eshna).status_code == 403

    # ---- 11. daily report at 9 AM India time, once per day
    rep = client.get("/api/email-activity/daily-report", headers=admin, params={"day": str(today)}).json()
    assert "Replies received: 1" in rep["body"] and "Estimated opens: 1" in rep["body"]
    nine_thirty = datetime.combine(today, datetime.min.time(), tzinfo=IST).replace(hour=9, minute=30)
    with SessionLocal() as db:
        for t in db.query(Tenant).all():
            t.settings = {k: v for k, v in (t.settings or {}).items() if k != "daily_email_report_last"}
        db.commit()
        assert email_jobs.tick(db, nine_thirty.replace(hour=8))["reports"] == 0  # not before 9
        assert email_jobs.tick(db, nine_thirty)["reports"] >= 1
        assert email_jobs.tick(db, nine_thirty + timedelta(hours=2))["reports"] == 0  # once a day

    # ---- 12. history kept; disconnecting stops Gmail sending
    with SessionLocal() as db:
        assert db.query(EmailMessage).filter(EmailMessage.student_id == ids["s1"]).count() == 1
    assert client.post("/api/gmail/disconnect", headers=admin).json()["connected"] is False
    r = client.post(f"/api/students/{ids['s1']}/emails", headers=admin, json={"subject": "x", "body": "y"}).json()
    assert r["send_status"] == "failed" and "not connected" in r["error"]
