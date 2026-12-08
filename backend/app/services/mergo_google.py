"""One-click Mergo: the CRM prepares everything Mergo needs in the company Google account.

When an outreach is launched with "Send with Mergo", the CRM (using the Google account connected under
Settings -> Integrations -> Gmail):
1. creates a Google Sheet with every recipient (tabs "Day 1", "Day 2"... of `mergo_batch_size` rows, Gmail's daily
   limit), column titles = Mergo merge tags ({{First Name}}, {{Course}}...);
2. creates a Gmail draft with the course mail (subject + message, placeholders turned into Mergo tags) and the
   course brochure attached;
3. links the sheet to the outreach, so Mergo's "Merge status" column (opens, clicks, replies) is read back every
   few minutes.
The person then only opens the sheet -> Extensions -> Mergo -> picks the draft -> Send. Mergo has no API, so the
final click stays in Gmail/Sheets.

Test-mode lock: while ALLOW_REAL_SENDING is false the sheet holds only the allowed test inboxes.
"""
from __future__ import annotations

import html
import mimetypes
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Campaign, Course, Outreach
from . import gmail
from .campaigns import MERGO_COLUMNS, mergo_rows, test_lock_rows, to_mergo_template
from .tenant_settings import get_tenant_settings

SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
DRAFTS_UPLOAD = "https://gmail.googleapis.com/upload/gmail/v1/users/me/drafts?uploadType=media"
COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
CHUNK = 5000  # rows per values write
OPEN_COLUMN = "Open Image"  # extra sheet column: the student's CRM open-tracking image
LINK_TAG, OPEN_TAG = "{{Course Link}}", "{{" + OPEN_COLUMN + "}}"
LINK_TEXT = "View the course &amp; apply"


class NotReady(RuntimeError):
    pass


def problem(db: Session, tenant_id: int) -> str | None:
    """Why the CRM can't prepare Mergo by itself (None = ready)."""
    conn = gmail.connection(db, tenant_id)
    if not conn:
        return "Connect the company Google account first (Settings -> Integrations -> Gmail)."
    missing = [n for n, sc in (("Google Sheets", gmail.DRIVE_SCOPE), ("Gmail drafts", COMPOSE_SCOPE))
               if not gmail.has_scope(conn, sc)]
    if missing:
        return (f"The connected Google account hasn't allowed {' and '.join(missing)} yet: click 'Reconnect Gmail' "
                "under Settings -> Integrations and tick every box.")
    return None


def _message(conn_email: str, subject: str, body: str, course: Course | None) -> bytes:
    msg = EmailMessage()
    msg["From"] = conn_email
    msg["Subject"] = subject
    msg.set_content(body)
    # {{Course Link}} holds each student's own CRM-tracked link (clicks reach the CRM at once) and {{Open Image}}
    # each student's open-tracking image; Mergo fills both in per recipient from the sheet.
    text = html.escape(body).replace("\n", "<br>")
    text = text.replace(LINK_TAG, f'<a href="{LINK_TAG}">{LINK_TEXT}</a>')
    msg.add_alternative("<div style=\"font-family:Arial,sans-serif;font-size:14px\">" + text
                        + f'<img src="{OPEN_TAG}" width="1" height="1" alt="" style="display:none"></div>',
                        subtype="html")
    if course and course.brochure_path and Path(course.brochure_path).exists():
        ctype = mimetypes.guess_type(course.brochure_filename or course.brochure_path)[0] or "application/octet-stream"
        main, sub = ctype.split("/", 1)
        msg.add_attachment(Path(course.brochure_path).read_bytes(), maintype=main, subtype=sub,
                           filename=course.brochure_filename or Path(course.brochure_path).name)
    return msg.as_bytes()


def _tracked(db: Session, c: Campaign, rows: list[list], course: Course | None) -> list[list]:
    """Give each recipient row the CRM's own tracking (like emails the CRM sends itself): a tracked course link
    and an open image. Opens and clicks then reach the CRM the moment they happen, and replies are matched from
    the Gmail mailbox - no waiting for Mergo's hourly Merge status. One tracking record per recipient."""
    import uuid
    from sqlalchemy import select
    from ..models import CampaignRecipient, Student
    from ..models import EmailMessage as Tracked
    base = get_settings().tracking_base_url.rstrip("/")
    who = {(st.email or "").strip().lower(): (st.id, r.lead_id) for r, st in db.execute(
        select(CampaignRecipient, Student).join(Student, Student.id == CampaignRecipient.student_id)
        .where(CampaignRecipient.campaign_id == c.id)).all()}
    link_col = MERGO_COLUMNS.index("Course Link")
    out = []
    for r in rows:
        email = str(r[0] or "").strip().lower()
        sid, lid = who.get(email, (None, None))
        r = list(r)
        if sid is None:
            out.append(r + [""])
            continue
        tid = uuid.uuid4().hex
        link = r[link_col] or (course.application_link if course else "") or ""
        db.add(Tracked(tenant_id=c.tenant_id, tracking_id=tid, student_id=sid, lead_id=lid,
                       course_id=c.course_id, campaign_id=c.id, to_email=email, subject=(c.subject or "")[:300],
                       body=c.body or "", links=[link] if link else [], provider="mergo", send_status="mergo"))
        if link:
            r[link_col] = f"{base}/api/t/c/{tid}/0"
        out.append(r + [f"{base}/api/t/o/{tid}.gif"])
    db.flush()
    return out


def prepare(db: Session, o: Outreach, c: Campaign) -> dict:
    """Create the Mergo sheet + Gmail draft for an outreach's email campaign. Returns the summary entry."""
    why = problem(db, o.tenant_id)
    if why:
        raise NotReady(why)
    conn = gmail.connection(db, o.tenant_id)
    course = db.get(Course, c.course_id) if c.course_id else None
    s = get_settings()
    rows = _tracked(db, c, test_lock_rows(mergo_rows(db, c)), course)
    size = int(get_tenant_settings(db, o.tenant_id)["mergo_batch_size"])
    parts = [rows[i:i + size] for i in range(0, len(rows), size)] or [[]]
    tabs = [f"Day {i + 1}" for i in range(len(parts))]
    title = f"Azisly.ai Mergo - {course.name if course else c.name} - {datetime.now(timezone.utc):%d %b %Y %H%M}"
    if not s.allow_real_sending:
        title += " (TEST inboxes only)"

    def call(method, url, what, **kw):
        return gmail.call(db, conn, method, url, what, **kw)

    res = call("POST", SHEETS, "Google Sheets", json={
        "properties": {"title": title, "locale": "en_GB", "timeZone": "Asia/Kolkata"},
        "sheets": [{"properties": {"title": t, "gridProperties": {"frozenRowCount": 1}}} for t in tabs]})
    sid, url = res["spreadsheetId"], res["spreadsheetUrl"]
    gids = [sh["properties"]["sheetId"] for sh in res["sheets"]]
    for tab, part in zip(tabs, parts):
        values = [MERGO_COLUMNS + [OPEN_COLUMN]] + [["" if v is None else v for v in r] for r in part]
        for i in range(0, len(values), CHUNK):
            call("PUT", f"{SHEETS}/{sid}/values/{quote(tab)}!A{i + 1}", "Google Sheets",
                 params={"valueInputOption": "RAW"}, json={"values": values[i:i + CHUNK]})

    subject = to_mergo_template(c.subject) or (course.name if course else c.name)
    draft = call("POST", DRAFTS_UPLOAD, "Gmail draft", headers={"Content-Type": "message/rfc822"},
                 content=_message(conn.email, subject, to_mergo_template(c.body), course))

    # a re-prepare adds the new sheet; earlier ones stay linked (Mergo may have been sent from any of them)
    new_ids = {sid}
    o.mergo_sheets = [*({**x, "previous": True} if x.get("managed") else x
                        for x in (o.mergo_sheets or []) if x.get("spreadsheet_id") not in new_ids),
                      *({"url": f"{url}#gid={gid}", "synced_at": None, "error": None, "managed": True,
                         "spreadsheet_id": sid, "tab": tab, "rows": len(part)}
                        for tab, gid, part in zip(tabs, gids, parts))]
    info = {"sheet_url": url, "tabs": [{"tab": t, "url": f"{url}#gid={g}", "rows": len(p)}
                                       for t, g, p in zip(tabs, gids, parts)],
            "draft_id": draft.get("id"), "draft_subject": subject, "recipients": len(rows),
            "brochure": course.brochure_filename if course and course.brochure_path else None,
            "test_only": not s.allow_real_sending, "account": conn.email,
            "created_at": datetime.now(timezone.utc).isoformat(), "error": None}
    o.summary = {**(o.summary or {}), "mergo_google": info}
    db.commit()
    return info


def prepare_safely(db: Session, o: Outreach, c: Campaign) -> dict:
    """prepare(), but a Google problem is recorded on the outreach instead of failing the launch."""
    try:
        return prepare(db, o, c)
    except (NotReady, gmail.GmailError) as e:
        db.rollback()
        o = db.get(Outreach, o.id)
        info = {"error": str(e), "created_at": datetime.now(timezone.utc).isoformat()}
        o.summary = {**(o.summary or {}), "mergo_google": info}
        db.commit()
        return info


def read_url(db: Session, tenant_id: int, url: str) -> bytes | None:
    """A hand-linked sheet read with the connected account (works for sheets the CRM made, private ones included).
    None when that account can't open it, so the caller falls back to the public link / service account."""
    from .mergo_sheets import parse_sheet_url
    conn = gmail.connection(db, tenant_id)
    if not conn or not gmail.has_scope(conn, gmail.DRIVE_SCOPE):
        return None
    sid, gid = parse_sheet_url(url)
    try:
        meta = gmail.call(db, conn, "GET", f"{SHEETS}/{sid}", "Google Sheets",
                          params={"fields": "sheets.properties(sheetId,title)"})
        tabs = [s["properties"] for s in meta.get("sheets", [])]
        tab = next((t["title"] for t in tabs if gid is not None and str(t["sheetId"]) == str(gid)),
                   tabs[0]["title"] if tabs else None)
        if tab is None:
            return None
        return read_csv(db, tenant_id, {"spreadsheet_id": sid, "tab": tab})
    except gmail.GmailError:
        return None


def read_csv(db: Session, tenant_id: int, entry: dict) -> bytes:
    """A CRM-made Mergo sheet tab as CSV, read with the connected account (the sheet stays private)."""
    import csv
    import io
    conn = gmail.connection(db, tenant_id)
    if not conn:
        raise gmail.GmailError("The company Google account is no longer connected (Settings -> Integrations).")
    res = gmail.call(db, conn, "GET", f"{SHEETS}/{entry['spreadsheet_id']}/values/{quote(entry['tab'])}!A1:Z",
                     "Google Sheets")
    buf = io.StringIO()
    csv.writer(buf).writerows(res.get("values", []))
    return buf.getvalue().encode("utf-8")
