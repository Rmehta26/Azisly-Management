"""Excel generation for employee lead assignments and data exports.

The lead columns, dropdown choices and editable fields defined here are shared with the employees' Google Sheets
(services/lead_sheets.py), so the Excel file, the Google Sheet and the CRM screens always offer the same options.
"""
from __future__ import annotations

import io
import re
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select

from ..models import LEAD_STATUS_LABELS, CommunicationLog, CourseLead, FollowUp

LEAD_COLUMNS = [
    "Lead ID", "Candidate ID", "Candidate Name", "Email Address", "Contact Number",
    "Academic Qualification", "Passing Batch", "College", "Location", "Skills",
    "Azisly.ai Course Assigned", "Lead Status", "Interest Level", "Assigned Employee",
    "Assignment Date", "Last Contacted", "Contacted Via", "Next Follow-up", "Follow-up Via", "Notes",
]
# Columns a salesperson may edit (Excel upload, or their Google Sheet which the CRM reads automatically)
EDITABLE_COLUMNS = {"Lead Status", "Interest Level", "Last Contacted", "Contacted Via", "Next Follow-up",
                    "Follow-up Via", "Notes"}
DATE_COLUMNS = ("Assignment Date", "Last Contacted", "Next Follow-up")
INTEREST_LEVELS = ["hot", "warm", "cold"]
INTEREST_LABELS = {"hot": "Hot", "warm": "Warm", "cold": "Cold"}
# How the student was / will be contacted (same choices as the CRM's follow-up form)
CONTACT_METHODS = {"Call": "call", "WhatsApp": "whatsapp", "Email": "email", "Meeting": "meeting"}
CONTACT_LABELS = {v: k for k, v in CONTACT_METHODS.items()}
# Dropdown choices per column
CHOICES = {
    "Lead Status": list(LEAD_STATUS_LABELS.values()),
    "Interest Level": list(INTEREST_LABELS.values()),
    "Contacted Via": list(CONTACT_METHODS),
    "Follow-up Via": list(CONTACT_METHODS),
}

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_EDIT_FILL = PatternFill("solid", fgColor="B45309")  # amber header = you can edit this column
_HEADER_FONT = Font(bold=True, color="FFFFFF")

HOW_TO = [
    ["How to update your leads"],
    [""],
    ["1. Edit only the columns with ORANGE headers. Every other column is information only."],
    ["2. Dropdown lists (click the cell, then the arrow): Lead Status, Interest Level, Contacted Via, Follow-up Via."],
    ["   They offer the same choices as Azisly.ai."],
    ["3. Dates (Last Contacted, Next Follow-up): in Google Sheets double-click the cell to pick from a calendar."],
    ["   In Excel type a date like 20-12-2026 or 20-12-2026 15:30 (Ctrl+; puts today's date)."],
    ["   A date without a time is saved as 10:00 AM. Last Contacted can't be in the future."],
    ["4. Last Contacted + Contacted Via: when and how you reached the candidate. A New lead becomes Contacted."],
    ["5. Next Follow-up + Follow-up Via: when and how you'll contact them next. It appears in Follow-ups."],
    ["6. Notes: what happened (call outcome etc.). Each new note is saved to the candidate's history."],
    ["7. Never change the Lead ID column - it tells Azisly.ai which lead the row belongs to."],
    ["8. Google Sheet: nothing else to do - Azisly.ai reads your changes every few minutes (or press 'Sync now'"],
    ["   on your dashboard). Excel: save, then Dashboard -> 'Upload updated Excel'."],
    ["   Your dashboard and the admin dashboard show the changes as soon as they are read."],
    ["You can only update leads that are assigned to you."],
]


def safe_filename(*parts: str) -> str:
    s = "_".join(re.sub(r"[^A-Za-z0-9]+", "_", p).strip("_") for p in parts if p)
    return s or "export"


IST = timezone(timedelta(hours=5, minutes=30))  # times in Excel files / sheets are India time


def _fmt_dt(d):
    if not d:
        return ""
    d = d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d  # stored as UTC
    return d.astimezone(IST).strftime("%Y-%m-%d %H:%M")


def ist_naive(d) -> datetime | None:
    """UTC datetime -> India time without tz (how spreadsheets store dates)."""
    if not d:
        return None
    d = d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d
    return d.astimezone(IST).replace(tzinfo=None, second=0, microsecond=0)


def lead_extras(db, lead_ids: list[int]) -> dict[int, dict]:
    """Latest note, how the student was last contacted and how the next follow-up is planned, per lead."""
    out: dict[int, dict] = {i: {} for i in lead_ids}
    for i in range(0, len(lead_ids), 900):
        part = lead_ids[i:i + 900]
        for lid, ch, content in db.execute(select(CommunicationLog.lead_id, CommunicationLog.channel,
                                                  CommunicationLog.content)
                                           .where(CommunicationLog.lead_id.in_(part))
                                           .order_by(CommunicationLog.created_at, CommunicationLog.id)).all():
            if ch == "note" or (ch in CONTACT_LABELS and ch != "email" and content):
                out[lid]["note"] = content  # the salesperson's notes, not the text of emails sent
            if ch in CONTACT_LABELS:
                out[lid]["contacted_via"] = CONTACT_LABELS[ch]
        for lid, ch in db.execute(select(FollowUp.lead_id, FollowUp.channel).where(
                FollowUp.lead_id.in_(part), FollowUp.status == "pending").order_by(FollowUp.due_at)).all():
            if ch in CONTACT_LABELS:
                out[lid].setdefault("follow_up_via", CONTACT_LABELS[ch])
    return out


def lead_values(lead: CourseLead, extra: dict | None = None) -> list:
    """One row: dates as datetimes (India time), everything else as text."""
    st, extra = lead.student, extra or {}
    return [
        lead.lead_code, st.student_code, st.full_name, st.email or "", st.mobile or "",
        st.qualification, st.passing_year if st.passing_year else "Unknown", st.college or "",
        st.location or "", st.skills or "", lead.course.name,
        LEAD_STATUS_LABELS.get(lead.status, lead.status), INTEREST_LABELS.get(lead.interest_level or "", ""),
        lead.assigned_employee.full_name if lead.assigned_employee else "",
        ist_naive(lead.assigned_at), ist_naive(lead.last_contacted_at), extra.get("contacted_via", ""),
        ist_naive(lead.next_follow_up_at), extra.get("follow_up_via", ""), extra.get("note", ""),
    ]


def _write_sheet(ws, columns: list[str], rows: list[list]) -> None:
    ws.append(columns)
    for c in ws[1]:
        c.fill, c.font = _HEADER_FILL, _HEADER_FONT
        c.alignment = Alignment(vertical="center")
    for r in rows:
        ws.append(r)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"
    for i, col in enumerate(columns, start=1):
        width = max([len(str(col))] + [len(str(r[i - 1] or "")) for r in rows[:500]])
        ws.column_dimensions[get_column_letter(i)].width = min(max(12, width + 2), 50)


def leads_workbook(leads_by_sheet: "OrderedDict[str, list[CourseLead]]", extras: dict[int, dict] | None = None) -> bytes:
    """One sheet per key (e.g. per course): editable columns marked orange, dropdown lists for every choice field,
    real date cells with a date check, plus a 'How to update' sheet."""
    from openpyxl.worksheet.datavalidation import DataValidation
    extras = extras or {}
    wb = Workbook()
    wb.remove(wb.active)
    # Dropdown choices live on a hidden sheet (no 255-character limit, same lists in every course sheet)
    lists = wb.create_sheet("Lists")
    ranges = {}
    for ci, (col, opts) in enumerate(CHOICES.items(), start=1):
        letter = get_column_letter(ci)
        lists.cell(row=1, column=ci, value=col)
        for ri, o in enumerate(opts, start=2):
            lists.cell(row=ri, column=ci, value=o)
        ranges[col] = f"Lists!${letter}$2:${letter}${len(opts) + 1}"
    lists.sheet_state = "hidden"
    for sheet_name, leads in leads_by_sheet.items():
        ws = wb.create_sheet(title=re.sub(r"[\[\]\*\?/\\:]", "", sheet_name)[:31] or "Leads", index=len(wb.sheetnames) - 1)
        _write_sheet(ws, LEAD_COLUMNS, [lead_values(l, extras.get(l.id)) for l in leads])
        last = max(len(leads) + 1, 2)
        for i, col in enumerate(LEAD_COLUMNS, start=1):
            letter = get_column_letter(i)
            if col in EDITABLE_COLUMNS:
                ws.cell(row=1, column=i).fill = _EDIT_FILL
            if col in DATE_COLUMNS:
                ws.column_dimensions[letter].width = 18
                for r in range(2, last + 1):
                    ws.cell(row=r, column=i).number_format = "dd-mmm-yyyy hh:mm"
            if col in CHOICES:
                dv = DataValidation(type="list", formula1=ranges[col], allow_blank=True, showDropDown=False)
                dv.error, dv.errorTitle = "Pick a value from the list", "Invalid value"
                dv.prompt, dv.promptTitle, dv.showInputMessage = "Choose from the list", col, True
            elif col in ("Last Contacted", "Next Follow-up"):
                dv = DataValidation(type="date", operator="greaterThan", formula1="DATE(2020,1,1)", allow_blank=True)
                dv.error, dv.errorTitle = "Type a date like 20-12-2026 or 20-12-2026 15:30", "Not a date"
                dv.prompt, dv.promptTitle, dv.showInputMessage = "Date like 20-12-2026 15:30 (Ctrl+; = today)", col, True
            else:
                continue
            ws.add_data_validation(dv)
            dv.add(f"{letter}2:{letter}{last}")
        ws.column_dimensions[get_column_letter(LEAD_COLUMNS.index("Notes") + 1)].width = 45
    how = wb.create_sheet("How to update", index=len(wb.sheetnames) - 1)
    for r in HOW_TO:
        how.append(r)
    how["A1"].font = Font(bold=True, size=13)
    how.column_dimensions["A"].width = 110
    wb.active = 0
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def table_workbook(sheet_name: str, columns: list[str], rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]
    _write_sheet(ws, columns, rows)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
