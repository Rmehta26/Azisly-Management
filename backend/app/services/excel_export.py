"""Excel generation for employee lead assignments and data exports."""
from __future__ import annotations

import io
import re
from collections import OrderedDict

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import LEAD_STATUS_LABELS, CourseLead

LEAD_COLUMNS = [
    "Lead ID", "Student ID", "Student Name", "Email Address", "Contact Number",
    "Academic Qualification", "Passing Batch", "College", "Location", "Skills",
    "Azisly.ai Course Assigned", "Lead Status", "Interest Level", "Assigned Employee",
    "Assignment Date", "Last Contacted", "Next Follow-up",
]

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_HEADER_FONT = Font(bold=True, color="FFFFFF")


def safe_filename(*parts: str) -> str:
    s = "_".join(re.sub(r"[^A-Za-z0-9]+", "_", p).strip("_") for p in parts if p)
    return s or "export"


def _fmt_dt(d):
    return d.strftime("%Y-%m-%d %H:%M") if d else ""


def lead_row(lead: CourseLead) -> list:
    st = lead.student
    return [
        lead.lead_code, st.student_code, st.full_name, st.email or "", st.mobile or "",
        st.qualification, st.passing_year if st.passing_year else "Unknown", st.college or "",
        st.location or "", st.skills or "", lead.course.name,
        LEAD_STATUS_LABELS.get(lead.status, lead.status), lead.interest_level or "",
        lead.assigned_employee.full_name if lead.assigned_employee else "",
        _fmt_dt(lead.assigned_at), _fmt_dt(lead.last_contacted_at), _fmt_dt(lead.next_follow_up_at),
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
    """One sheet per key (e.g. per course). Returns xlsx bytes."""
    wb = Workbook()
    wb.remove(wb.active)
    for sheet_name, leads in leads_by_sheet.items():
        ws = wb.create_sheet(title=re.sub(r"[\[\]\*\?/\\:]", "", sheet_name)[:31] or "Leads")
        _write_sheet(ws, LEAD_COLUMNS, [lead_row(l) for l in leads])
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
