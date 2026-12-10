"""DPDP right to erasure: permanently remove one student's personal data while keeping anonymous statistics
(lead counts, statuses, conversions) and the audit trail. Irreversible."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from ..models import (
    CommunicationLog, ConsentRecord, EmailEvent, ImportJob, ImportRow, Student, SuppressionEntry, WhatsAppEvent,
)


def _hash(v: str) -> str:
    return "sha256:" + hashlib.sha256(v.encode()).hexdigest()


def erase_student(db: Session, st: Student, reason: str, user_id: int | None) -> dict:
    if st.erased_at:
        raise ValueError("This candidate's data was already erased")
    email, mobile = st.email, st.mobile
    report: dict = {"student_id": st.id}

    # 1. Staging rows from imports hold a full copy of the original spreadsheet row.
    staged = 0
    job_ids = select(ImportJob.id).where(ImportJob.tenant_id == st.tenant_id)
    for row in db.scalars(select(ImportRow).where(ImportRow.import_job_id.in_(job_ids))).all():
        d = row.data or {}
        if (email and d.get("email") == email) or (mobile and d.get("mobile") == mobile):
            row.raw, row.data = {"erased": True}, {"erased": True}
            staged += 1
    report["import_rows_cleared"] = staged

    # 2. Message contents and contact identifiers in histories.
    report["communications_cleared"] = db.execute(
        update(CommunicationLog).where(CommunicationLog.student_id == st.id)
        .values(subject=None, content="[erased]").execution_options(synchronize_session=False)).rowcount
    report["email_events_cleared"] = db.execute(
        update(EmailEvent).where(or_(EmailEvent.student_id == st.id, EmailEvent.email == email) if email
                                 else EmailEvent.student_id == st.id)
        .values(email=None, payload={}).execution_options(synchronize_session=False)).rowcount
    report["whatsapp_events_cleared"] = db.execute(
        update(WhatsAppEvent).where(WhatsAppEvent.student_id == st.id)
        .values(phone=None, text=None, payload={}).execution_options(synchronize_session=False)).rowcount

    # 3. Keep honouring opt-outs without keeping the address: store only a one-way hash.
    for ch, value in (("email", email), ("whatsapp", mobile)):
        if not value:
            continue
        for s in db.scalars(select(SuppressionEntry).where(SuppressionEntry.tenant_id == st.tenant_id,
                                                           SuppressionEntry.channel == ch,
                                                           SuppressionEntry.value == value)).all():
            s.value = _hash(value)

    # 4. The student record itself.
    for f in ("email", "mobile", "qualification_raw", "college", "passing_year_raw", "location", "skills"):
        setattr(st, f, None)
    st.full_name = f"Erased candidate #{st.id}"
    st.email_opt_in = False
    st.whatsapp_opt_in = False
    st.needs_review = False
    st.erased_at = datetime.now(timezone.utc)
    db.add(ConsentRecord(tenant_id=st.tenant_id, student_id=st.id, channel="email", status="opt_out",
                         source="erasure", notes=f"Personal data erased: {reason}"[:500], recorded_by=user_id))
    report["note"] = ("Original uploaded files under storage/imports may still contain this person's row; "
                      "delete or re-export them if they must be purged too.")
    return report


def is_suppressed_hash(value: str, suppressed: set[str]) -> bool:
    return bool(value) and _hash(value) in suppressed
