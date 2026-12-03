"""Upload an edited leads Excel (the one employees receive / export) and apply status, interest, follow-up and note
changes. Preview first (dry run), then apply. Sales employees can only change leads assigned to them."""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import scope_leads
from ..models import LEAD_STATUS_LABELS, CommunicationLog, CourseLead, FollowUp, User
from .excel_export import IST, INTEREST_LEVELS, _fmt_dt
from .leads import change_status

_LABEL_TO_STATUS = {v.lower(): k for k, v in LEAD_STATUS_LABELS.items()} | {k.lower(): k for k in LEAD_STATUS_LABELS}
_LEAD_ID = re.compile(r"(\d+)")


def _norm(h) -> str:
    return re.sub(r"\s+", " ", str(h or "")).strip().lower()


def _parse_dt(v) -> datetime | None:
    """Excel date/datetime or text like 2026-12-20, 20/12/2026, 2026-12-20 15:30 - interpreted as India time."""
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, date):
        dt = datetime(v.year, v.month, v.day, 10, 0)  # date only -> 10:00 IST
    else:
        s = str(v).strip()
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y",
                    "%d-%m-%Y %H:%M"):
            try:
                dt = datetime.strptime(s, fmt)
                if fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
                    dt = dt.replace(hour=10)
                break
            except ValueError:
                continue
        else:
            raise ValueError(f"'{s}' is not a date (use 2026-12-20 or 2026-12-20 15:30)")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(timezone.utc)


def _rows(path: Path):
    wb = load_workbook(path, data_only=True)
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header:
            continue
        idx = {_norm(h): i for i, h in enumerate(header) if h is not None}
        if "lead id" not in idx:
            continue  # e.g. the "How to update" sheet
        for n, r in enumerate(rows, start=2):
            if not r or all(v in (None, "") for v in r):
                continue
            get = lambda name: r[idx[name]] if name in idx and idx[name] < len(r) else None  # noqa: E731
            yield ws.title, n, get


def process(db: Session, user: User, path: Path, apply: bool) -> dict:
    changes, errors, seen = [], [], set()
    rows = updated_leads = 0
    for sheet, n, get in _rows(path):
        rows += 1
        raw_id = get("lead id")
        m = _LEAD_ID.search(str(raw_id or ""))
        if not m:
            errors.append({"sheet": sheet, "row": n, "lead": raw_id, "error": "Missing or invalid Lead ID"})
            continue
        lead_id = int(m.group(1))
        lead = db.scalar(scope_leads(select(CourseLead).where(CourseLead.id == lead_id), user))
        if not lead:
            errors.append({"sheet": sheet, "row": n, "lead": raw_id,
                           "error": "Lead not found or not assigned to you - row ignored"})
            continue
        if lead_id in seen:
            errors.append({"sheet": sheet, "row": n, "lead": lead.lead_code, "error": "Lead appears twice - row ignored"})
            continue
        seen.add(lead_id)
        who = lead.student.full_name
        row_changes = []

        status_cell = str(get("lead status") or "").strip()
        new_status = None
        if status_cell:
            new_status = _LABEL_TO_STATUS.get(status_cell.lower())
            if not new_status:
                errors.append({"sheet": sheet, "row": n, "lead": lead.lead_code,
                               "error": f"Unknown Lead Status '{status_cell}' (pick from the dropdown)"})
            elif new_status != lead.status:
                row_changes.append(("Lead Status", LEAD_STATUS_LABELS[lead.status], LEAD_STATUS_LABELS[new_status]))

        interest = str(get("interest level") or "").strip().lower()
        if interest:
            if interest not in INTEREST_LEVELS:
                errors.append({"sheet": sheet, "row": n, "lead": lead.lead_code,
                               "error": f"Interest Level must be one of {', '.join(INTEREST_LEVELS)}"})
                interest = ""
            elif interest != (lead.interest_level or ""):
                row_changes.append(("Interest Level", lead.interest_level or "—", interest))
            else:
                interest = ""

        new_fu = None
        try:
            new_fu = _parse_dt(get("next follow-up"))
        except ValueError as e:
            errors.append({"sheet": sheet, "row": n, "lead": lead.lead_code, "error": f"Next Follow-up: {e}"})
        if new_fu and _fmt_dt(new_fu) != _fmt_dt(lead.next_follow_up_at):
            row_changes.append(("Next Follow-up", _fmt_dt(lead.next_follow_up_at) or "—", _fmt_dt(new_fu)))
        else:
            new_fu = None

        note = str(get("notes") or "").strip()
        if note:
            dup = db.scalar(select(CommunicationLog.id).where(CommunicationLog.lead_id == lead.id,
                                                              CommunicationLog.channel == "note",
                                                              CommunicationLog.content == note).limit(1))
            if dup:
                note = ""
            else:
                row_changes.append(("Note added", "", note[:200]))

        for field, old, new in row_changes:
            changes.append({"sheet": sheet, "row": n, "lead": lead.lead_code, "student": who, "course": lead.course.name,
                            "field": field, "old": old, "new": new})
        if not row_changes or not apply:
            continue
        updated_leads += 1
        if new_status and new_status != lead.status:
            change_status(db, lead, new_status, user.id, note="Updated via Excel upload", source="excel")
        if interest:
            lead.interest_level = interest
        if new_fu:
            lead.next_follow_up_at = new_fu
            db.add(FollowUp(tenant_id=lead.tenant_id, lead_id=lead.id, employee_id=lead.assigned_employee_id,
                            due_at=new_fu, notes="Scheduled via Excel upload", created_by=user.id))
        if note:
            db.add(CommunicationLog(tenant_id=lead.tenant_id, student_id=lead.student_id, lead_id=lead.id,
                                    employee_id=user.employee_id, user_id=user.id, channel="note", content=note,
                                    outcome="Excel upload"))
    if apply:
        db.commit()
    return {"applied": apply, "rows": rows, "changes": changes, "leads_changed": len({c["lead"] for c in changes}),
            "updated_leads": updated_leads if apply else 0, "errors": errors}
