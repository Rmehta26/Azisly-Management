"""Import report for a checker: one Excel file per import with a Summary sheet and every row of the file — what
the CRM did with it (created / updated / skipped / failed) and why, the values as saved next to the values in the
file (so corrections such as @gnail.com -> @gmail.com are visible), and two columns for the checker to fill in."""
from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ImportError, ImportJob, ImportRow, Student, User  # noqa: F401
from .excel_export import _HEADER_FILL, _HEADER_FONT, _fmt_dt

ISSUE_LABELS = {
    "invalid_email": "Invalid email", "invalid_mobile": "Invalid number", "missing_qualification": "Missing qualification",
    "missing_batch": "Missing batch", "ambiguous_batch": "Unclear batch", "missing_name": "Missing name",
    "no_contact": "No email or number", "email_corrected": "Email corrected to @gmail.com",
    "course_from_stream": "Course set from stream", "batch_from_file": "Batch taken from file name / title",
}
RESULT_LABELS = {"created": "Created", "updated": "Updated", "skipped": "Skipped", "failed": "Failed", None: "Not imported yet"}
_RESULT_FILL = {"created": "DCFCE7", "updated": "DBEAFE", "skipped": "F1F5F9", "failed": "FEE2E2", None: "FEF3C7"}
_CHECK_FILL = PatternFill("solid", fgColor="B45309")  # amber header = for the checker to fill in

COLUMNS = ["Row in file", "Result", "Reason", "Candidate ID", "Name", "Email (saved)", "Email in file",
           "Mobile (saved)", "Mobile in file", "Qualification (saved)", "Qualification in file", "Batch (saved)",
           "Batch in file", "College", "Location", "Issues", "Checked (Yes/No)", "Checker remarks"]
WIDTHS = [10, 16, 46, 14, 26, 32, 32, 16, 16, 16, 24, 12, 22, 24, 18, 34, 16, 34]


def _s(v) -> str:
    return "" if v is None else str(v)


def report_workbook(db: Session, job: ImportJob) -> bytes:
    rows = db.scalars(select(ImportRow).where(ImportRow.import_job_id == job.id).order_by(ImportRow.row_number)).all()
    errors = {e.row_number: e.error for e in db.scalars(select(ImportError).where(ImportError.import_job_id == job.id))}
    # which column of the file held each field (to show "in file" next to "saved")
    col_of = {}
    for col, field in (job.column_mapping or {}).items():
        if field and field not in col_of:
            col_of[field] = col
    # student IDs: rows matched to an existing student, and students this import created
    def code(sid):
        return f"STU-{sid:06d}" if sid else None  # same as Student.student_code
    codes = {r.duplicate_student_id: code(r.duplicate_student_id) for r in rows if r.duplicate_student_id}
    made = db.execute(select(Student.email, Student.mobile, Student.full_name, Student.id)
                      .where(Student.import_job_id == job.id)).all()
    by_email = {e: code(i) for e, _, _, i in made if e}
    by_mobile_name = {(m, n): code(i) for e, m, n, i in made if not e}
    # first row of each person inside the file (for "repeated in this file")
    first_row: dict[str, int] = {}
    for r in rows:
        key = (r.data or {}).get("email") or (r.data or {}).get("mobile")
        if key and key not in first_row:
            first_row[key] = r.row_number

    wb = Workbook()
    ws = wb.active
    ws.title = "Rows"
    ws.append(COLUMNS)
    for i, c in enumerate(ws[1]):
        c.fill = _CHECK_FILL if COLUMNS[i] in ("Checked (Yes/No)", "Checker remarks") else _HEADER_FILL
        c.font = _HEADER_FONT
        c.alignment = Alignment(wrap_text=True, vertical="center")
    counts = {k: 0 for k in RESULT_LABELS}
    corrected = review = 0
    for r in rows:
        d, raw, iss = r.data or {}, r.raw or {}, r.issues or []
        counts[r.result if r.result in RESULT_LABELS else None] += 1
        corrected += "email_corrected" in iss
        review += bool(set(iss) & {"invalid_email", "invalid_mobile", "no_contact", "ambiguous_batch"})
        dup_code = codes.get(r.duplicate_student_id) if r.duplicate_student_id else None
        if r.result == "created":
            sid = by_email.get(d.get("email")) if d.get("email") else by_mobile_name.get((d.get("mobile"), d.get("full_name")))
            reason = "New candidate added"
        elif r.result == "updated":
            sid, reason = dup_code, f"Already in Azisly.ai ({dup_code}): only its empty fields were filled from the file"
        elif r.result == "failed":
            sid, reason = None, f"Could not be saved: {errors.get(r.row_number, 'unknown error')}"
        else:  # skipped, or not imported yet
            sid = dup_code
            if not d.get("full_name"):
                reason = "No name in the file"
            elif r.duplicate_type == "existing":
                reason = f"Already in Azisly.ai ({dup_code}): not changed"
            elif r.duplicate_type == "in_file":
                key = d.get("email") or d.get("mobile")
                reason = f"Repeated in this file (same person as row {first_row.get(key, '?')})"
            else:
                reason = "Set to Skip before importing"
            if r.result is None:
                reason = ("Will be added" if r.action == "create" else "Will fill empty fields" if r.action == "update"
                          else "Will be skipped: " + reason)
        ws.append([
            r.row_number, RESULT_LABELS.get(r.result, r.result), reason, _s(sid), _s(d.get("full_name")),
            _s(d.get("email")), _s(raw.get(col_of.get("email"))), _s(d.get("mobile")), _s(raw.get(col_of.get("mobile"))),
            _s(d.get("qualification")), _s(raw.get(col_of.get("qualification"))), _s(d.get("passing_year")),
            _s(raw.get(col_of.get("passing_year"))), _s(d.get("college")), _s(d.get("location")),
            ", ".join(ISSUE_LABELS.get(i, i) for i in iss), "", "",
        ])
        ws.cell(ws.max_row, 2).fill = PatternFill("solid", fgColor=_RESULT_FILL.get(r.result, "FFFFFF"))
        if "email_corrected" in iss:
            ws.cell(ws.max_row, 6).font = Font(color="0369A1", bold=True)
    for i, w in enumerate(WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{max(ws.max_row, 2)}"
    if rows:
        dv = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"Q2:Q{ws.max_row}")

    s = wb.create_sheet("Summary", 0)
    who = db.get(User, job.created_by) if job.created_by else None
    lines = [
        ("Import report", ""),
        ("File", job.original_filename), ("Sheet", job.sheet_name or (job.available_sheets or ["(first)"])[0]),
        ("Data source label", _s(job.data_source)), ("Uploaded by", _s(getattr(who, "full_name", None) or getattr(who, "email", None))),
        ("Uploaded on (India time)", _fmt_dt(job.created_at)), ("Imported on (India time)", _fmt_dt(job.committed_at) or "Not imported yet"),
        ("", ""), ("Rows in the file", len(rows)), ("Created (new candidates)", counts["created"]),
        ("Updated (existing candidates, empty fields filled)", counts["updated"]), ("Skipped", counts["skipped"]),
        ("Failed", counts["failed"]), ("Not imported yet", counts[None]), ("Emails corrected to @gmail.com", corrected),
        ("Flagged 'needs review'", review), ("", ""),
        ("How to check", "Open the Rows sheet. Filter the Result column; for each row fill in 'Checked (Yes/No)' and, "
                         "if something is wrong, 'Checker remarks'. 'Saved' columns show what Azisly.ai stored, "
                         "'in file' columns what the file had."),
    ]
    for k, v in lines:
        s.append([k, v])
    s["A1"].font = Font(bold=True, size=14)
    for row in s.iter_rows(min_row=2):
        row[0].font = Font(bold=True)
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
    s.column_dimensions["A"].width = 46
    s.column_dimensions["B"].width = 80
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
