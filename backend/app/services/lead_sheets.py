"""Each salesperson's own Google Sheet of assigned leads, kept in step with the CRM both ways.

* Created in the company Google account (the one connected under Settings -> Integrations -> Gmail, with the
  drive.file permission: the CRM can only see files it created) and shared with the employee as an editor.
* Dropdowns for Lead Status, Interest Level, Contacted Via, Follow-up Via (same choices as the CRM); Last Contacted
  and Next Follow-up are date cells, so Google Sheets shows a calendar on double-click. Columns the employee
  shouldn't change are marked (warning on edit).
* Every few minutes (and on "Sync now"): read the sheet -> apply the employee's changes exactly like an Excel
  upload (only their own leads) -> rewrite the sheet from the CRM (new leads appear, reassigned leads disappear,
  problems are explained in the "CRM check" column). Admin and employee dashboards read the CRM database, so
  they show the changes as soon as the sheet is read.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..config import get_settings
from ..models import CourseLead, Employee, GmailConnection, LeadSheet, Tenant, User
from . import gmail
from .excel_export import (
    CHOICES, DATE_COLUMNS, EDITABLE_COLUMNS, HOW_TO, LEAD_COLUMNS, lead_extras, lead_values,
)
from .lead_excel import _norm, process_rows
from .tenant_settings import get_tenant_settings

log = logging.getLogger("azisly.lead_sheets")
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
DRIVE = "https://www.googleapis.com/drive/v3/files"
TAB = "My Leads"
COLUMNS = LEAD_COLUMNS + ["Check"]
_EPOCH = datetime(1899, 12, 30)  # spreadsheet day 0
_ORANGE = {"red": 0.71, "green": 0.33, "blue": 0.04}
_NAVY = {"red": 0.12, "green": 0.31, "blue": 0.47}
_WHITE = {"red": 1, "green": 1, "blue": 1}


class SheetsNotReady(RuntimeError):
    pass


def connection(db: Session, tenant_id: int) -> GmailConnection:
    conn = gmail.connection(db, tenant_id)
    if not conn:
        raise SheetsNotReady("Connect the company Google account first (Settings -> Integrations -> Gmail).")
    if not gmail.has_scope(conn, gmail.DRIVE_SCOPE):
        raise SheetsNotReady("The connected Google account hasn't allowed Google Sheets yet: click 'Connect Gmail' "
                             "again and allow access (Azisly.ai can only see the sheets it creates).")
    return conn


def _call(db, conn, method, url, **kw):
    return gmail.call(db, conn, method, url, "Google Sheets", **kw)


def _serial(d: datetime | None):
    return "" if d is None else round((d - _EPOCH).total_seconds() / 86400, 6)


def _from_serial(v) -> datetime:
    # fractional days lose a little precision (11:00 can come back as 10:59:59.97): round to the nearest second
    return _EPOCH + timedelta(seconds=round(float(v) * 86400))


def _rng(gid, c0, c1, r0=1, r1=None):
    r = {"sheetId": gid, "startRowIndex": r0, "startColumnIndex": c0, "endColumnIndex": c1}
    if r1 is not None:
        r["endRowIndex"] = r1
    return r


# --------------------------------------------------------------------------- create
def create_sheet(db: Session, emp: Employee, conn: GmailConnection) -> LeadSheet:
    existing = db.scalar(select(LeadSheet).where(LeadSheet.tenant_id == emp.tenant_id, LeadSheet.employee_id == emp.id))
    if existing:
        return existing
    res = _call(db, conn, "POST", SHEETS, json={
        "properties": {"title": f"Azisly.ai - {emp.full_name} - My Leads", "locale": "en_GB",  # day-month dates; Google rejects en_IN
                       "timeZone": "Asia/Kolkata"},
        "sheets": [{"properties": {"title": TAB, "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 3}}},
                   {"properties": {"title": "How to update"}}]})
    sid, url = res["spreadsheetId"], res["spreadsheetUrl"]
    gid = res["sheets"][0]["properties"]["sheetId"]
    s = get_settings()
    notify = s.allow_real_sending or emp.company_email.lower() in s.test_allowlist  # test-mode lock
    _call(db, conn, "POST", f"{DRIVE}/{sid}/permissions",
          params={"sendNotificationEmail": "true" if notify else "false"},
          json={"role": "writer", "type": "user", "emailAddress": emp.company_email})
    requests = []
    # columns filled by the CRM: a warning if someone edits them (they're rewritten from the CRM anyway)
    block = None
    for i, col in enumerate(COLUMNS + [None]):
        locked = col is not None and col not in EDITABLE_COLUMNS
        if locked and block is None:
            block = i
        elif not locked and block is not None:
            requests.append({"addProtectedRange": {"protectedRange": {
                "range": _rng(gid, block, i, 0), "warningOnly": True,
                "description": "Filled by Azisly.ai - edit only the orange columns"}}})
            block = None
    requests.append({"addProtectedRange": {"protectedRange": {
        "range": {"sheetId": gid, "startRowIndex": 0, "endRowIndex": 1}, "warningOnly": True,
        "description": "Column titles - Azisly.ai needs them unchanged"}}})
    _call(db, conn, "POST", f"{SHEETS}/{sid}:batchUpdate", json={"requests": requests})
    _call(db, conn, "PUT", f"{SHEETS}/{sid}/values/{quote('How to update')}!A1",
          params={"valueInputOption": "RAW"}, json={"values": HOW_TO})
    sheet = LeadSheet(tenant_id=emp.tenant_id, employee_id=emp.id, spreadsheet_id=sid, url=url, sheet_gid=gid,
                      shared_with=emp.company_email, row_messages={})
    db.add(sheet)
    db.commit()
    return sheet


# --------------------------------------------------------------------------- CRM -> sheet
def _employee_leads(db: Session, emp: Employee) -> list[CourseLead]:
    return db.scalars(select(CourseLead).where(CourseLead.tenant_id == emp.tenant_id,
                                               CourseLead.assigned_employee_id == emp.id)
                      .options(selectinload(CourseLead.student), selectinload(CourseLead.course),
                               selectinload(CourseLead.assigned_employee))
                      .order_by(CourseLead.course_id, CourseLead.id)).all()


def _rows(db: Session, emp: Employee, messages: dict) -> list[list]:
    leads = _employee_leads(db, emp)
    extras = lead_extras(db, [l.id for l in leads])
    out = []
    for l in leads:
        vals = [_serial(v) if isinstance(v, datetime) else ("" if v is None else v)
                for v in lead_values(l, extras.get(l.id))]
        out.append(vals + [messages.get(l.lead_code, "")])
    return out


def push(db: Session, sheet: LeadSheet, emp: Employee, conn: GmailConnection, force: bool = False) -> bool:
    rows = _rows(db, emp, sheet.row_messages or {})
    shown = {r[0] for r in rows}  # forget notes about leads no longer in this sheet (reassigned / not theirs)
    if set(sheet.row_messages or {}) - shown:
        sheet.row_messages = {k: v for k, v in sheet.row_messages.items() if k in shown}
    digest = hashlib.sha256(json.dumps([COLUMNS] + rows, default=str).encode()).hexdigest()
    if digest == sheet.data_hash and not force:
        return False
    sid, gid, n = sheet.spreadsheet_id, sheet.sheet_gid, len(rows)
    edit_idx = [i for i, c in enumerate(COLUMNS) if c in EDITABLE_COLUMNS]
    snapshot = {r[0]: {COLUMNS[i]: r[i] for i in edit_idx} for r in rows}
    tab = quote(TAB)
    # write over the old rows first, then clear only what is left below: the sheet is never empty mid-rewrite
    _call(db, conn, "PUT", f"{SHEETS}/{sid}/values/{tab}!A1", params={"valueInputOption": "RAW"},
          json={"values": [COLUMNS] + rows})
    _call(db, conn, "POST", f"{SHEETS}/{sid}/values/{tab}!A{n + 2}:Z:clear", json={})
    end = max(n + 1, 2)
    req = [{"repeatCell": {"range": _rng(gid, 0, len(COLUMNS), 0, 1), "fields": "userEnteredFormat",
                           "cell": {"userEnteredFormat": {"backgroundColor": _NAVY, "textFormat": {
                               "bold": True, "foregroundColor": _WHITE}}}}}]
    for i, col in enumerate(COLUMNS):
        if col in EDITABLE_COLUMNS:
            req.append({"repeatCell": {"range": _rng(gid, i, i + 1, 0, 1), "fields": "userEnteredFormat.backgroundColor",
                                       "cell": {"userEnteredFormat": {"backgroundColor": _ORANGE}}}})
        if col in DATE_COLUMNS:
            req.append({"repeatCell": {"range": _rng(gid, i, i + 1, 1, end), "fields": "userEnteredFormat.numberFormat",
                                       "cell": {"userEnteredFormat": {"numberFormat": {
                                           "type": "DATE_TIME", "pattern": "dd-mmm-yyyy hh:mm"}}}}})
        if col in CHOICES:
            req.append({"setDataValidation": {"range": _rng(gid, i, i + 1, 1, end), "rule": {
                "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in CHOICES[col]]},
                "strict": True, "showCustomUi": True, "inputMessage": f"Choose the {col}"}}})
        elif col in ("Last Contacted", "Next Follow-up"):
            req.append({"setDataValidation": {"range": _rng(gid, i, i + 1, 1, end), "rule": {
                "condition": {"type": "DATE_IS_VALID"}, "strict": True,
                "inputMessage": "Double-click to pick a date from the calendar"}}})
            req.append({"updateCells": {"range": _rng(gid, i, i + 1, 0, 1), "fields": "note", "rows": [{"values": [{
                "note": "Calendar: DOUBLE-CLICK a cell in this column (on a computer) to pick the date. "
                        "Or type it like 20-12-2026 15:30."}]}]}})
    req.append({"autoResizeDimensions": {"dimensions": {"sheetId": gid, "dimension": "COLUMNS",
                                                        "startIndex": 0, "endIndex": len(COLUMNS)}}})
    _call(db, conn, "POST", f"{SHEETS}/{sid}:batchUpdate", json={"requests": req})
    sheet.data_hash, sheet.last_pushed_at = digest, datetime.now(timezone.utc)
    sheet.pushed_values = snapshot
    return True


def _same(a, b) -> bool:
    """Is a sheet cell still what the CRM wrote? (numbers = dates compared to the second)"""
    blank = (None, "")
    if a in blank or b in blank:
        return a in blank and b in blank
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) * 86400 < 1
    return str(a).strip() == str(b).strip()


# --------------------------------------------------------------------------- sheet -> CRM
def _sheet_rows(values: list[list], pushed: dict | None = None):
    """Rows for process_rows. With `pushed` (what the CRM last wrote), an editable cell that still holds that
    value reads as empty = "no change": only cells the salesperson actually changed are applied, so an old value
    in the sheet never undoes a newer change in the CRM (an email click, a status set on the dashboard...)."""
    if not values:
        return
    header = values[0]
    idx = {_norm(h): i for i, h in enumerate(header) if h not in (None, "")}
    if "lead id" not in idx:
        raise gmail.GmailError("The 'Lead ID' column title was changed in the sheet - put it back.")
    dates = {_norm(c) for c in DATE_COLUMNS}
    editable = {_norm(c): c for c in EDITABLE_COLUMNS}
    for n, r in enumerate(values[1:], start=2):
        code = str(r[idx["lead id"]] if idx["lead id"] < len(r) else "").strip()
        was = (pushed or {}).get(code)

        def get(name, r=r, was=was):
            if name not in idx or idx[name] >= len(r):
                v = None
            else:
                v = r[idx[name]]
            if was is not None and name in editable and _same(v, was.get(editable[name])):
                return None  # unchanged since the CRM wrote it
            if name in dates and isinstance(v, (int, float)) and not isinstance(v, bool):
                return _from_serial(v)  # date cell (India time)
            return v
        if code:
            yield TAB, n, get


def pull(db: Session, sheet: LeadSheet, emp: Employee, conn: GmailConnection) -> dict:
    res = _call(db, conn, "GET", f"{SHEETS}/{sheet.spreadsheet_id}/values/{quote(TAB)}!A1:Z",
                params={"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "SERIAL_NUMBER"})
    user = db.scalar(select(User).where(User.tenant_id == emp.tenant_id, User.employee_id == emp.id))
    out = process_rows(db, _sheet_rows(res.get("values", []), sheet.pushed_values), True,
                       lambda q: q.where(CourseLead.tenant_id == emp.tenant_id, CourseLead.assigned_employee_id == emp.id),
                       user.id if user else None, emp.id, source="sheet")
    stamp = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d-%b %H:%M")
    msgs = dict(sheet.row_messages or {})  # a row's note stays until that row is edited again
    for c in out["changes"]:
        msgs[c["lead"]] = f"Saved {stamp}"
    for e in out["errors"]:
        if e.get("lead"):
            msgs[str(e["lead"])] = f"Not saved: {e['error']}"
    sheet.row_messages = msgs
    sheet.last_pulled_at, sheet.last_changes = datetime.now(timezone.utc), out["updated_leads"]
    return out


# --------------------------------------------------------------------------- sync
FULL_CHECK = timedelta(minutes=30)  # a full read + rewrite check at least this often, whatever the shortcuts say


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _fingerprint(db: Session, emp: Employee, sheet: LeadSheet) -> str:
    """Changes whenever anything shown in the salesperson's sheet changes in the CRM (a few aggregate queries
    instead of loading every lead)."""
    from sqlalchemy import func
    from ..models import CommunicationLog, FollowUp, Student
    mine = select(CourseLead.id).where(CourseLead.tenant_id == emp.tenant_id, CourseLead.assigned_employee_id == emp.id)
    parts = [
        db.execute(select(func.count(), func.max(CourseLead.updated_at), func.max(CourseLead.id),
                          func.sum(CourseLead.id)).where(CourseLead.id.in_(mine))).one(),
        db.execute(select(func.max(Student.updated_at)).join(CourseLead, CourseLead.student_id == Student.id)
                   .where(CourseLead.id.in_(mine))).one(),
        db.execute(select(func.count(), func.max(CommunicationLog.id)).where(CommunicationLog.lead_id.in_(mine))).one(),
        db.execute(select(func.count(), func.sum(FollowUp.id), func.max(FollowUp.due_at), func.max(FollowUp.channel))
                   .where(FollowUp.lead_id.in_(mine), FollowUp.status == "pending")).one(),
        emp.full_name, json.dumps(sheet.row_messages or {}, sort_keys=True),
    ]
    return hashlib.sha256(json.dumps([list(p) if not isinstance(p, str) else p for p in parts], default=str)
                          .encode()).hexdigest()


def _modified(db: Session, conn: GmailConnection, sheet: LeadSheet) -> str | None:
    """Google's last-modified time of the sheet (changes when the salesperson edits it)."""
    try:
        return _call(db, conn, "GET", f"{DRIVE}/{sheet.spreadsheet_id}", params={"fields": "modifiedTime"}).get("modifiedTime")
    except gmail.GmailError:
        return None  # unknown -> do the full check


def sync_employee(db: Session, emp: Employee, create: bool = False) -> LeadSheet | None:
    sheet = db.scalar(select(LeadSheet).where(LeadSheet.tenant_id == emp.tenant_id, LeadSheet.employee_id == emp.id))
    if sheet is None and not create:
        return None
    conn = connection(db, emp.tenant_id)
    try:
        if sheet is None:
            sheet = create_sheet(db, emp, conn)
        now = datetime.now(timezone.utc)
        fp, modified = _fingerprint(db, emp, sheet), _modified(db, conn, sheet)
        recent = sheet.checked_at is not None and now - _aware(sheet.checked_at) < FULL_CHECK
        if (recent and sheet.pushed_values is not None and fp == sheet.fingerprint
                and modified is not None and modified == sheet.sheet_modified):
            # nothing changed on either side: skip loading every lead (big sheets took ~20 s each time)
            sheet.status, sheet.last_error = "active", None
            db.commit()
            return sheet
        if sheet.last_pushed_at is not None and sheet.pushed_values is not None:
            pull(db, sheet, emp, conn)  # the employee's edits first, so the rewrite never loses them
        # sheets written before the snapshot existed: rewrite once to record it (reading them could undo CRM changes)
        push(db, sheet, emp, conn, force=sheet.pushed_values is None)
        db.flush()
        sheet.fingerprint, sheet.sheet_modified = _fingerprint(db, emp, sheet), _modified(db, conn, sheet)
        sheet.checked_at = now
        sheet.status, sheet.last_error = "active", None
    except gmail.GmailError as e:
        db.rollback()
        sheet = db.scalar(select(LeadSheet).where(LeadSheet.tenant_id == emp.tenant_id, LeadSheet.employee_id == emp.id))
        if sheet is None:
            raise
        sheet.status, sheet.last_error = "error", str(e)[:1000]
    db.commit()
    return sheet


def sync_all(db: Session) -> int:
    """Every few minutes: read + refresh every sheet; create sheets for salespeople with leads if switched on."""
    n = 0
    for t in db.scalars(select(Tenant).where(Tenant.is_active.is_(True))).all():
        try:
            connection(db, t.id)
        except SheetsNotReady:
            continue
        auto = get_tenant_settings(db, t.id).get("lead_sheets_enabled")
        have = set(db.scalars(select(LeadSheet.employee_id).where(LeadSheet.tenant_id == t.id)).all())
        for emp in db.scalars(select(Employee).where(Employee.tenant_id == t.id, Employee.status == "active")).all():
            if emp.id not in have:
                if not auto or not db.scalar(select(CourseLead.id).where(
                        CourseLead.tenant_id == t.id, CourseLead.assigned_employee_id == emp.id).limit(1)):
                    continue
            try:
                sync_employee(db, emp, create=True)
                n += 1
            except Exception:  # one sheet failing must not stop the others
                db.rollback()
                log.exception("lead sheet sync failed for employee %s", emp.id)
    return n


def sync_employees(db: Session, tenant_id: int, employee_ids) -> None:
    """Right after leads are assigned: refresh (or create) those salespeople's sheets."""
    try:
        connection(db, tenant_id)
    except SheetsNotReady:
        return
    auto = get_tenant_settings(db, tenant_id).get("lead_sheets_enabled")
    for emp_id in set(employee_ids):
        emp = db.get(Employee, emp_id)
        if emp and emp.status == "active":
            try:
                sync_employee(db, emp, create=bool(auto))
            except Exception:
                db.rollback()
                log.exception("lead sheet refresh failed for employee %s", emp_id)


def sheet_url(db: Session, tenant_id: int, employee_id: int | None) -> str | None:
    if not employee_id:
        return None
    return db.scalar(select(LeadSheet.url).where(LeadSheet.tenant_id == tenant_id, LeadSheet.employee_id == employee_id))
