"""Files and sheets made before the rename ("Student ID", "Student Name", "CRM check") are still read: rows are
found by the Lead ID column and edits by the editable column titles, which did not change."""
from openpyxl import Workbook

from app.services.excel_export import LEAD_COLUMNS
from app.services.lead_excel import _excel_rows
from app.services.lead_sheets import COLUMNS, _sheet_rows

OLD = ["Student ID" if c == "Candidate ID" else "Student Name" if c == "Candidate Name" else c for c in LEAD_COLUMNS]


def test_new_titles_are_written():
    assert "Candidate ID" in LEAD_COLUMNS and "Candidate Name" in LEAD_COLUMNS and COLUMNS[-1] == "Check"
    assert "Student ID" in OLD and "Student Name" in OLD


def test_old_excel_headers_still_read(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(OLD)
    row = [None] * len(OLD)
    row[OLD.index("Lead ID")], row[OLD.index("Lead Status")], row[OLD.index("Student Name")] = "LD-000007", "Interested", "Old Name"
    ws.append(row)
    p = tmp_path / "old.xlsx"
    wb.save(p)
    (sheet, n, get), = list(_excel_rows(p))
    assert n == 2 and get("lead id") == "LD-000007" and get("lead status") == "Interested"


def test_old_google_sheet_headers_still_read():
    header = OLD + ["CRM check"]
    r = [""] * len(header)
    r[header.index("Lead ID")], r[header.index("Notes")], r[-1] = "LD-000008", "called today", "Saved 01-Dec 10:00"
    (_, n, get), = list(_sheet_rows([header, r]))
    assert n == 2 and get("lead id") == "LD-000008" and get("notes") == "called today"
