"""Excel generation for employee lead assignments and data exports."""
from __future__ import annotations

import io
import re
from collections import OrderedDict
from datetime import timedelta, timezone

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import LEAD_STATUS_LABELS, CourseLead

LEAD_COLUMNS = [
    "Lead ID", "Student ID", "Student Name", "Email Address", "Contact Number",
    "Academic Qualification", "Passing Batch", "College", "Location", "Skills",
    "Azisly.ai Course Assigned", "Lead Status", "Interest Level", "Assigned Employee",
    "Assignment Date", "Last Contacted", "Next Follow-up", "Notes",
]
# Columns a salesperson may edit and upload back (Leads page -> "Upload updated Excel")
EDITABLE_COLUMNS = {"Lead Status", "Interest Level", "Next Follow-up", "Notes"}
INTEREST_LEVELS = ["hot", "warm", "cold"]

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_EDIT_FILL = PatternFill("solid", fgColor="B45309")  # amber header = you can edit this column
_HEADER_FONT = Font(bold=True, color="FFFFFF")

HOW_TO = [
    ["How to update your leads with this file"],
    [""],
    ["1. Edit only the columns with ORANGE headers: Lead Status, Interest Level, Next Follow-up, Notes."],
    ["2. Lead Status and Interest Level have dropdown lists - pick a value from the list."],
    ["3. Next Follow-up: a date like 2026-12-20 or 2026-12-20 15:30."],
    ["4. Notes: write what happened (call outcome etc.). Each new note is saved to the student's history."],
    ["5. Do not change the Lead ID column - it tells the CRM which lead the row belongs to."],
    ["6. Save the file, then in the CRM open My Leads -> 'Upload updated Excel'. You will see a preview of the"],
    ["   changes before anything is saved. Your dashboard updates immediately after you apply them."],
    ["You can only update leads that are assigned to you."],
]


def safe_filename(*parts: str) -> str:
    s = "_".join(re.sub(r"[^A-Za-z0-9]+", "_", p).strip("_") for p in parts if p)
    return s or "export"


IST = timezone(timedelta(hours=5, minutes=30))  # times in Excel files are India time


def _fmt_dt(d):
    if not d:
        return ""
    d = d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d  # stored as UTC
    return d.astimezone(IST).strftime("%Y-%m-%d %H:%M")


def lead_row(lead: CourseLead) -> list:
    st = lead.student
    return [
        lead.lead_code, st.student_code, st.full_name, st.email or "", st.mobile or "",
        st.qualification, st.passing_year if st.passing_year else "Unknown", st.college or "",
        st.location or "", st.skills or "", lead.course.name,
        LEAD_STATUS_LABELS.get(lead.status, lead.status), lead.interest_level or "",
        lead.assigned_employee.full_name if lead.assigned_employee else "",
        _fmt_dt(lead.assigned_at), _fmt_dt(lead.last_contacted_at), _fmt_dt(lead.next_follow_up_at), "",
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
        width = max([len(str(col))] + [len(str(r[i - 1])) for r in rows[:500]])
        ws.column_dimensions[get_column_letter(i)].width = min(max(12, width + 2), 50)


def leads_workbook(leads_by_sheet: "OrderedDict[str, list[CourseLead]]") -> bytes:
    """One sheet per key (e.g. per course), editable columns marked, dropdowns, plus a 'How to update' sheet."""
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    wb.remove(wb.active)
    status_list = ",".join(LEAD_STATUS_LABELS.values())
    for sheet_name, leads in leads_by_sheet.items():
        ws = wb.create_sheet(title=re.sub(r"[\[\]\*\?/\\:]", "", sheet_name)[:31] or "Leads")
        _write_sheet(ws, LEAD_COLUMNS, [lead_row(l) for l in leads])
        for i, col in enumerate(LEAD_COLUMNS, start=1):
            if col in EDITABLE_COLUMNS:
                ws.cell(row=1, column=i).fill = _EDIT_FILL
        last = max(len(leads) + 1, 2)
        for col, options in (("Lead Status", status_list), ("Interest Level", ",".join(INTEREST_LEVELS))):
            letter = get_column_letter(LEAD_COLUMNS.index(col) + 1)
            dv = DataValidation(type="list", formula1=f'"{options}"', allow_blank=True, showDropDown=False)
            dv.error, dv.errorTitle = "Pick a value from the list", "Invalid value"
            ws.add_data_validation(dv)
            dv.add(f"{letter}2:{letter}{last}")
        ws.column_dimensions[get_column_letter(LEAD_COLUMNS.index("Notes") + 1)].width = 45
    how = wb.create_sheet("How to update")
    for r in HOW_TO:
        how.append(r)
    how["A1"].font = Font(bold=True, size=13)
    how.column_dimensions["A"].width = 110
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
