"""Apply a salesperson's edits from their leads Excel (uploaded) or Google Sheet (read automatically).

Editable: Lead Status, Interest Level, Last Contacted + Contacted Via, Next Follow-up + Follow-up Via, Notes.
Preview first (dry run), then apply. A salesperson can only change leads assigned to them.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import scope_leads
from ..models import LEAD_STATUS_LABELS, CommunicationLog, CourseLead, FollowUp, User
from .excel_export import CONTACT_LABELS, CONTACT_METHODS, INTEREST_LEVELS, IST, _fmt_dt, lead_extras
from .leads import change_status

_LABEL_TO_STATUS = {v.lower(): k for k, v in LEAD_STATUS_LABELS.items()} | {k.lower(): k for k in LEAD_STATUS_LABELS}
_METHOD = {k.lower(): v for k, v in CONTACT_METHODS.items()} | {v: v for v in CONTACT_METHODS.values()}
_LEAD_ID = re.compile(r"(\d+)")
_DATE_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%d-%b-%Y %H:%M", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M",
                 "%d/%m/%Y %H:%M:%S", "%Y-%m-%d", "%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y")


def _norm(h) -> str:
    return re.sub(r"\s+", " ", str(h or "")).strip().lower()


def _parse_dt(v) -> datetime | None:
    """Spreadsheet date/datetime or text like 20-12-2026, 2026-12-20 15:30 - interpreted as India time."""
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, date):
        dt = datetime(v.year, v.month, v.day, 10, 0)  # date only -> 10:00 IST
    else:
        s = str(v).strip()
        for fmt in _DATE_FORMATS:
            try:
                dt = datetime.strptime(s, fmt)
                if "%H" not in fmt:
                    dt = dt.replace(hour=10)
                break
            except ValueError:
                continue
        else:
            raise ValueError(f"'{s}' is not a date (pick one from the calendar, or type 20-12-2026 15:30)")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(timezone.utc)


def _excel_rows(path: Path):
    wb = load_workbook(path, data_only=True)
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header:
            continue
        idx = {_norm(h): i for i, h in enumerate(header) if h is not None}
        if "lead id" not in idx:
            continue  # e.g. the "How to update" / hidden "Lists" sheets
        for n, r in enumerate(rows, start=2):
            if not r or all(v in (None, "") for v in r):
                continue
            yield ws.title, n, (lambda name, r=r: r[idx[name]] if name in idx and idx[name] < len(r) else None)


def process(db: Session, user: User, path: Path, apply: bool) -> dict:
    """Excel upload by a logged-in user (employees: only their own leads)."""
    return process_rows(db, _excel_rows(path), apply, lambda q: scope_leads(q, user), user.id, user.employee_id,
                        source="excel")


def process_rows(db: Session, rows: Iterable, apply: bool, scope: Callable, user_id: int | None,
                 employee_id: int | None, source: str = "excel") -> dict:
    """rows: (sheet name, row number, get(column name lower-case) -> value)."""
    label = "Excel upload" if source == "excel" else "Google Sheet"
    now = datetime.now(timezone.utc)
    changes, errors, seen = [], [], set()
    n_rows = updated_leads = 0
    for sheet, n, get in rows:
        n_rows += 1
        raw_id = get("lead id")
        m = _LEAD_ID.search(str(raw_id or ""))
        if not m:
            errors.append({"sheet": sheet, "row": n, "lead": raw_id, "error": "Missing or invalid Lead ID"})
            continue
        lead_id = int(m.group(1))
        lead = db.scalar(scope(select(CourseLead).where(CourseLead.id == lead_id)))
        if not lead:
            errors.append({"sheet": sheet, "row": n, "lead": raw_id,
                           "error": "Lead not found or not assigned to you - row ignored"})
            continue
        if lead_id in seen:
            errors.append({"sheet": sheet, "row": n, "lead": lead.lead_code, "error": "Lead appears twice - row ignored"})
            continue
        seen.add(lead_id)
        extra = lead_extras(db, [lead.id])[lead.id]
        row_changes = []

        def err(msg):
            errors.append({"sheet": sheet, "row": n, "lead": lead.lead_code, "error": msg})

        status_cell = str(get("lead status") or "").strip()
        new_status = None
        if status_cell:
            new_status = _LABEL_TO_STATUS.get(status_cell.lower())
            if not new_status:
                err(f"Unknown Lead Status '{status_cell}' (pick from the dropdown)")
            elif new_status != lead.status:
                row_changes.append(("Lead Status", LEAD_STATUS_LABELS[lead.status], LEAD_STATUS_LABELS[new_status]))
            else:
                new_status = None

        interest = str(get("interest level") or "").strip().lower()
        if interest:
            if interest not in INTEREST_LEVELS:
                err("Interest Level must be Hot, Warm or Cold")
                interest = ""
            elif interest != (lead.interest_level or ""):
                row_changes.append(("Interest Level", lead.interest_level or "—", interest))
            else:
                interest = ""

        def method(col):
            v = str(get(col) or "").strip()
            if not v:
                return None
            if v.lower() not in _METHOD:
                err(f"{col.title()} must be one of {', '.join(CONTACT_METHODS)}")
                return None
            return _METHOD[v.lower()]

        new_lc = None
        try:
            new_lc = _parse_dt(get("last contacted"))
        except ValueError as e:
            err(f"Last Contacted: {e}")
        lc_via = method("contacted via")
        if new_lc and _fmt_dt(new_lc) == _fmt_dt(lead.last_contacted_at):
            new_lc = None
        if new_lc and new_lc > now + timedelta(minutes=5):
            err("Last Contacted can't be in the future")
            new_lc = None
        if new_lc:
            via = CONTACT_LABELS.get(lc_via or "call")
            row_changes.append(("Last Contacted", _fmt_dt(lead.last_contacted_at) or "—", f"{_fmt_dt(new_lc)} ({via})"))

        new_fu = None
        try:
            new_fu = _parse_dt(get("next follow-up"))
        except ValueError as e:
            err(f"Next Follow-up: {e}")
        fu_via = method("follow-up via")
        fu_changed = bool(new_fu) and _fmt_dt(new_fu) != _fmt_dt(lead.next_follow_up_at)
        via_changed = bool(fu_via) and lead.next_follow_up_at is not None and \
            CONTACT_LABELS.get(fu_via) != extra.get("follow_up_via")
        if fu_changed or via_changed:
            when = new_fu if fu_changed else lead.next_follow_up_at
            row_changes.append(("Next Follow-up", (_fmt_dt(lead.next_follow_up_at) or "—")
                                + (f" ({extra['follow_up_via']})" if extra.get("follow_up_via") else ""),
                                _fmt_dt(when) + (f" ({CONTACT_LABELS[fu_via]})" if fu_via else "")))
        else:
            new_fu = None

        note = str(get("notes") or "").strip()
        if note:
            dup = db.scalar(select(CommunicationLog.id).where(CommunicationLog.lead_id == lead.id,
                                                              CommunicationLog.content == note).limit(1))
            if dup:
                note = ""
            else:
                row_changes.append(("Note added", "", note[:200]))

        auto_contacted = bool(new_lc) and not new_status and lead.status in ("new", "not_contacted")
        if auto_contacted:
            row_changes.append(("Lead Status", LEAD_STATUS_LABELS[lead.status], LEAD_STATUS_LABELS["contacted"]))

        for field, old, new in row_changes:
            changes.append({"sheet": sheet, "row": n, "lead": lead.lead_code, "student": lead.student.full_name,
                            "course": lead.course.name, "field": field, "old": old, "new": new})
        if not row_changes or not apply:
            continue
        updated_leads += 1
        if new_status:
            change_status(db, lead, new_status, user_id, note=f"Updated via {label}", source=source)
        elif auto_contacted:
            change_status(db, lead, "contacted", user_id, note=f"Contacted (from {label})", source=source)
        if interest:
            lead.interest_level = interest
        if new_lc:
            lead.last_contacted_at = new_lc
            db.add(CommunicationLog(tenant_id=lead.tenant_id, student_id=lead.student_id, lead_id=lead.id,
                                    employee_id=employee_id, user_id=user_id, channel=lc_via or "call",
                                    direction="outbound", content=note or None, outcome=label, created_at=new_lc))
            note = ""  # saved with the contact
        if fu_changed or via_changed:
            when = new_fu if fu_changed else lead.next_follow_up_at
            lead.next_follow_up_at = when
            pending = db.scalar(select(FollowUp).where(FollowUp.lead_id == lead.id, FollowUp.status == "pending")
                                .order_by(FollowUp.due_at).limit(1))
            if pending:  # reschedule instead of piling up tasks
                pending.due_at, pending.channel = when, fu_via or pending.channel
            else:
                db.add(FollowUp(tenant_id=lead.tenant_id, lead_id=lead.id, employee_id=lead.assigned_employee_id,
                                due_at=when, channel=fu_via, notes=f"Scheduled via {label}", created_by=user_id))
        if note:
            db.add(CommunicationLog(tenant_id=lead.tenant_id, student_id=lead.student_id, lead_id=lead.id,
                                    employee_id=employee_id, user_id=user_id, channel="note", content=note,
                                    outcome=label))
        db.flush()
    if apply:
        db.commit()
    return {"applied": apply, "rows": n_rows, "changes": changes, "leads_changed": len({c["lead"] for c in changes}),
            "updated_leads": updated_leads if apply else 0, "errors": errors}
