"""Database schema. Every business table carries tenant_id for multi-tenant isolation."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text,
    UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Role(str, enum.Enum):
    admin = "admin"
    manager = "manager"
    employee = "employee"


class LeadStatus(str, enum.Enum):
    new = "new"
    not_contacted = "not_contacted"
    contacted = "contacted"
    email_sent = "email_sent"
    opened = "opened"
    link_clicked = "link_clicked"
    responded = "responded"
    interested = "interested"
    follow_up_required = "follow_up_required"
    not_interested = "not_interested"
    converted = "converted"
    lost = "lost"


LEAD_STATUS_LABELS = {
    "new": "New", "not_contacted": "Not Contacted", "contacted": "Contacted",
    "email_sent": "Email Sent", "opened": "Opened", "link_clicked": "Link Clicked",
    "responded": "Responded", "interested": "Interested",
    "follow_up_required": "Follow-up Required", "not_interested": "Not Interested",
    "converted": "Converted", "lost": "Lost",
}

QUALIFICATIONS = ["B.Tech", "MBA", "BCA", "BBA", "MCA", "Others", "Unknown"]


def _ts(**kw):
    return mapped_column(DateTime(timezone=True), **kw)


class TenantMixin:
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True, nullable=False)


# --------------------------------------------------------------------------- tenancy & users
class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class User(TenantMixin, Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("tenant_id", "email", name="uq_user_tenant_email"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default=Role.employee.value)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"), nullable=True)
    last_login_at: Mapped[datetime | None] = _ts(nullable=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = _ts(nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)

    employee: Mapped["Employee | None"] = relationship(foreign_keys=[employee_id])


class Employee(TenantMixin, Base):
    __tablename__ = "employees"
    __table_args__ = (UniqueConstraint("tenant_id", "company_email", name="uq_employee_tenant_email"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200))
    company_email: Mapped[str] = mapped_column(String(255))
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    department: Mapped[str | None] = mapped_column(String(120), nullable=True)
    designation: Mapped[str | None] = mapped_column(String(120), nullable=True)
    role: Mapped[str] = mapped_column(String(20), default=Role.employee.value)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | inactive
    created_at: Mapped[datetime] = _ts(default=utcnow)

    @property
    def employee_code(self) -> str:
        return f"EMP-{self.id:04d}"


# --------------------------------------------------------------------------- students & courses
class Student(TenantMixin, Base):
    __tablename__ = "students"
    __table_args__ = (
        Index("uq_student_tenant_email", "tenant_id", "email", unique=True,
              postgresql_where=text("email IS NOT NULL"), sqlite_where=text("email IS NOT NULL")),
        Index("ix_student_tenant_mobile", "tenant_id", "mobile"),
        Index("ix_student_tenant_qual_year", "tenant_id", "qualification", "passing_year"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200), index=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)  # normalized lower-case
    mobile: Mapped[str | None] = mapped_column(String(20), nullable=True)  # normalized E.164
    email_valid: Mapped[bool] = mapped_column(Boolean, default=True)
    mobile_valid: Mapped[bool] = mapped_column(Boolean, default=True)
    # Academic qualification (B.Tech, MBA...) - NOT the Azisly.ai course of interest (see CourseLead)
    qualification: Mapped[str] = mapped_column(String(30), default="Unknown")
    qualification_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    college: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    passing_year: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = Unknown
    passing_year_raw: Mapped[str | None] = mapped_column(String(100), nullable=True)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    skills: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_source: Mapped[str | None] = mapped_column(String(200), nullable=True)
    import_job_id: Mapped[int | None] = mapped_column(ForeignKey("import_jobs.id"), nullable=True)
    email_opt_in: Mapped[bool] = mapped_column(Boolean, default=True)
    whatsapp_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)  # WhatsApp requires explicit opt-in
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    erased_at: Mapped[datetime | None] = _ts(nullable=True)  # DPDP erasure: personal data removed
    created_at: Mapped[datetime] = _ts(default=utcnow)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)

    leads: Mapped[list["CourseLead"]] = relationship(back_populates="student")

    @property
    def student_code(self) -> str:
        return f"STU-{self.id:06d}"


class Course(TenantMixin, Base):
    __tablename__ = "courses"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_course_tenant_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration: Mapped[str | None] = mapped_column(String(100), nullable=True)
    price: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    eligibility: Mapped[str | None] = mapped_column(Text, nullable=True)
    application_link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | inactive | archived
    # Sample outreach messages for this course (placeholders like {{student_name}}, {{course_link}})
    email_subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    email_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    whatsapp_template: Mapped[str | None] = mapped_column(String(200), nullable=True)
    whatsapp_language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    whatsapp_params: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    # Course brochure (PDF etc.), attached to the Mergo Gmail draft. Stored under STORAGE_DIR/brochures.
    brochure_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    brochure_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class CourseLead(TenantMixin, Base):
    """One student x one Azisly.ai course. Holds the course-specific status and the current owner."""
    __tablename__ = "course_leads"
    __table_args__ = (
        UniqueConstraint("tenant_id", "student_id", "course_id", name="uq_lead_student_course"),
        Index("ix_lead_tenant_course_status", "tenant_id", "course_id", "status"),
        Index("ix_lead_owner", "tenant_id", "assigned_employee_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id"), index=True)
    status: Mapped[str] = mapped_column(String(30), default=LeadStatus.new.value)
    interest_level: Mapped[str | None] = mapped_column(String(20), nullable=True)  # hot | warm | cold
    source: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Denormalized current owner; the authoritative record is the active LeadAssignment row.
    assigned_employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"), nullable=True)
    assigned_at: Mapped[datetime | None] = _ts(nullable=True)
    last_contacted_at: Mapped[datetime | None] = _ts(nullable=True)
    next_follow_up_at: Mapped[datetime | None] = _ts(nullable=True)
    converted_at: Mapped[datetime | None] = _ts(nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)

    student: Mapped[Student] = relationship(back_populates="leads")
    course: Mapped[Course] = relationship()
    assigned_employee: Mapped[Employee | None] = relationship()

    @property
    def lead_code(self) -> str:
        return f"LEAD-{self.id:07d}"


# --------------------------------------------------------------------------- jobs
class Job(TenantMixin, Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    company_name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    jd_file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    jd_original_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    qualifications: Mapped[list] = mapped_column(JSON, default=list)
    skills: Mapped[str | None] = mapped_column(Text, nullable=True)
    passing_batches: Mapped[list] = mapped_column(JSON, default=list)
    application_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    application_link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class JobApplication(TenantMixin, Base):
    __tablename__ = "job_applications"
    __table_args__ = (UniqueConstraint("job_id", "student_id", name="uq_job_application"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    status: Mapped[str] = mapped_column(String(30), default="shortlisted")  # shortlisted|applied|interview|selected|rejected
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------- imports
class ImportJob(TenantMixin, Base):
    __tablename__ = "import_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    file_type: Mapped[str] = mapped_column(String(10))
    data_source: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sheet_name: Mapped[str | None] = mapped_column(String(200), nullable=True)  # Excel: import only this sheet
    available_sheets: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="uploaded")  # uploaded|previewed|committing|committed|failed
    source_columns: Mapped[list] = mapped_column(JSON, default=list)
    column_mapping: Mapped[dict] = mapped_column(JSON, default=dict)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    log: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    committed_at: Mapped[datetime | None] = _ts(nullable=True)


class ImportRow(Base):
    """Staging row for preview and manual correction before commit."""
    __tablename__ = "import_rows"
    __table_args__ = (Index("ix_import_row_job_row", "import_job_id", "row_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    import_job_id: Mapped[int] = mapped_column(ForeignKey("import_jobs.id", ondelete="CASCADE"), index=True)
    row_number: Mapped[int] = mapped_column(Integer)
    raw: Mapped[dict] = mapped_column(JSON, default=dict)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    issues: Mapped[list] = mapped_column(JSON, default=list)
    duplicate_type: Mapped[str | None] = mapped_column(String(20), nullable=True)  # in_file | existing
    duplicate_student_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(10), default="create")  # create | update | skip
    result: Mapped[str | None] = mapped_column(String(20), nullable=True)


class ImportError(Base):
    __tablename__ = "import_errors"
    id: Mapped[int] = mapped_column(primary_key=True)
    import_job_id: Mapped[int] = mapped_column(ForeignKey("import_jobs.id", ondelete="CASCADE"), index=True)
    row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field: Mapped[str | None] = mapped_column(String(50), nullable=True)
    error: Mapped[str] = mapped_column(Text)
    raw_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


# --------------------------------------------------------------------------- segments & campaigns
class StudentSegment(TenantMixin, Base):
    __tablename__ = "student_segments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    filters: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class Campaign(TenantMixin, Base):
    __tablename__ = "campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    channel: Mapped[str] = mapped_column(String(20))  # email | whatsapp
    campaign_type: Mapped[str] = mapped_column(String(20), default="course")  # course | job
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id"), nullable=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    segment_id: Mapped[int | None] = mapped_column(ForeignKey("student_segments.id"), nullable=True)
    filters: Mapped[dict] = mapped_column(JSON, default=dict)
    subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    whatsapp_template: Mapped[str | None] = mapped_column(String(200), nullable=True)
    whatsapp_language: Mapped[str] = mapped_column(String(10), default="en")
    whatsapp_params: Mapped[list] = mapped_column(JSON, default=list)
    # platform: sent by this system (SMTP / WhatsApp API). mergo: recipients exported for the Mergo mail-merge
    # extension, which sends from Gmail; engagement comes back through Mergo report import / webhook.
    delivery: Mapped[str] = mapped_column(String(20), default="platform", server_default="platform")
    # draft|scheduled|running|paused|completed|cancelled|exported
    status: Mapped[str] = mapped_column(String(20), default="draft")
    scheduled_at: Mapped[datetime | None] = _ts(nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    started_at: Mapped[datetime | None] = _ts(nullable=True)
    completed_at: Mapped[datetime | None] = _ts(nullable=True)


class CampaignRecipient(TenantMixin, Base):
    __tablename__ = "campaign_recipients"
    __table_args__ = (
        UniqueConstraint("campaign_id", "student_id", name="uq_campaign_recipient"),
        Index("ix_recipient_campaign_status", "campaign_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"))
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("course_leads.id"), nullable=True)
    # queued | sending | sent | simulated | failed | skipped
    status: Mapped[str] = mapped_column(String(20), default="queued")
    skip_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    send_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    sent_at: Mapped[datetime | None] = _ts(nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class DailySendCounter(TenantMixin, Base):
    __tablename__ = "daily_send_counters"
    __table_args__ = (UniqueConstraint("tenant_id", "channel", "day", name="uq_daily_counter"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(20))
    day: Mapped[date] = mapped_column(Date)
    count: Mapped[int] = mapped_column(Integer, default=0)


class EmailEvent(TenantMixin, Base):
    __tablename__ = "email_events"
    __table_args__ = (UniqueConstraint("tenant_id", "dedupe_key", name="uq_email_event_dedupe"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int | None] = mapped_column(ForeignKey("students.id"), nullable=True, index=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), nullable=True)
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("campaign_recipients.id"), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # sent|failed|simulated|delivered|opened|clicked|responded|bounced|unsubscribed
    # (opened from a tracking pixel is an ESTIMATE, never a confirmed human open)
    event_type: Mapped[str] = mapped_column(String(20))
    # mergo_import | mergo_sheet | crm (sent from this CRM) | pixel | click | gmail (reply/bounce from the mailbox)
    source: Mapped[str] = mapped_column(String(20))
    external_campaign: Mapped[str | None] = mapped_column(String(255), nullable=True)
    occurred_at: Mapped[datetime] = _ts(default=utcnow)
    dedupe_key: Mapped[str] = mapped_column(String(300))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    # set for events of an email sent from this CRM (tracked email); NULL for Mergo events
    email_message_id: Mapped[int | None] = mapped_column(ForeignKey("email_messages.id"), nullable=True, index=True)


class EmailMessage(TenantMixin, Base):
    """One email sent to a student from this CRM (individual, campaign). Carries a unique tracking id used in the
    Message-ID, the open pixel and the tracked links. Status flags are independent: SENT only means the mail server
    (Gmail) accepted it - delivery stays UNKNOWN unless a bounce comes back."""
    __tablename__ = "email_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    tracking_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("course_leads.id"), nullable=True, index=True)
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id"), nullable=True, index=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"), nullable=True, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), nullable=True, index=True)
    to_email: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    links: Mapped[list] = mapped_column(JSON, default=list)  # original URLs, by tracked-link index
    provider: Mapped[str] = mapped_column(String(20), default="outbox")  # gmail | smtp | outbox (test mode)
    send_status: Mapped[str] = mapped_column(String(20), default="queued")  # sent | simulated | failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    rfc_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    gmail_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    gmail_thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    sent_at: Mapped[datetime | None] = _ts(nullable=True)
    open_count: Mapped[int] = mapped_column(Integer, default=0)
    first_opened_at: Mapped[datetime | None] = _ts(nullable=True)
    last_opened_at: Mapped[datetime | None] = _ts(nullable=True)
    click_count: Mapped[int] = mapped_column(Integer, default=0)
    first_clicked_at: Mapped[datetime | None] = _ts(nullable=True)
    last_clicked_at: Mapped[datetime | None] = _ts(nullable=True)
    reply_count: Mapped[int] = mapped_column(Integer, default=0)
    replied_at: Mapped[datetime | None] = _ts(nullable=True)
    bounced_at: Mapped[datetime | None] = _ts(nullable=True)
    bounce_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class GmailConnection(TenantMixin, Base):
    """The company Gmail account connected with OAuth 2.0. The refresh token is stored encrypted (Fernet)."""
    __tablename__ = "gmail_connections"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255))
    refresh_token_enc: Mapped[str] = mapped_column(Text)
    scopes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="connected")  # connected | error | disconnected
    history_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # Gmail mailbox sync cursor
    watch_expires_at: Mapped[datetime | None] = _ts(nullable=True)
    last_sync_at: Mapped[datetime | None] = _ts(nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    connected_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    connected_at: Mapped[datetime] = _ts(default=utcnow)


class LeadSheet(TenantMixin, Base):
    """An employee's own Google Sheet of assigned leads. The CRM writes their leads into it and reads their edits
    back every few minutes (dropdowns + date pickers), so both dashboards stay current without uploading files."""
    __tablename__ = "lead_sheets"
    __table_args__ = (UniqueConstraint("tenant_id", "employee_id", name="uq_lead_sheet_employee"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(100))
    url: Mapped[str] = mapped_column(String(500))
    sheet_gid: Mapped[int] = mapped_column(Integer, default=0)
    shared_with: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | error
    data_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)  # what the sheet shows now
    row_messages: Mapped[dict] = mapped_column(JSON, default=dict)  # lead code -> problem found in the sheet
    # What the CRM last wrote into the editable cells: {lead code: {column: value}}. Only cells that differ from
    # this were edited by the salesperson; stale cells must never overwrite newer CRM data.
    pushed_values: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Cheap change detection, so an idle sheet costs (almost) nothing every 2 minutes:
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)  # CRM side of the salesperson's leads
    sheet_modified: Mapped[str | None] = mapped_column(String(40), nullable=True)  # Google's modifiedTime after our write
    checked_at: Mapped[datetime | None] = _ts(nullable=True)  # last full read + rewrite check
    last_pushed_at: Mapped[datetime | None] = _ts(nullable=True)
    last_pulled_at: Mapped[datetime | None] = _ts(nullable=True)
    last_changes: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class WhatsAppEvent(TenantMixin, Base):
    __tablename__ = "whatsapp_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int | None] = mapped_column(ForeignKey("students.id"), nullable=True, index=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), nullable=True)
    direction: Mapped[str] = mapped_column(String(10))  # outbound | inbound
    event_type: Mapped[str] = mapped_column(String(20))  # queued|sent|delivered|read|failed|message|simulated
    wa_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    occurred_at: Mapped[datetime] = _ts(default=utcnow)


# --------------------------------------------------------------------------- assignment
class AssignmentBatch(TenantMixin, Base):
    """One confirmed assignment operation (e.g. 1,000 leads split across 4 employees)."""
    __tablename__ = "assignment_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    method: Mapped[str] = mapped_column(String(30))
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id"), nullable=True)
    total_leads: Mapped[int] = mapped_column(Integer, default=0)
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class AssignmentNotification(TenantMixin, Base):
    __tablename__ = "assignment_notifications"
    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key", name="uq_notification_idem"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("assignment_batches.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id"), nullable=True)  # None = combined
    idempotency_key: Mapped[str] = mapped_column(String(200))
    recipient_email: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    lead_count: Mapped[int] = mapped_column(Integer, default=0)
    excel_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    excel_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # pending | sending | sent | simulated | failed
    status: Mapped[str] = mapped_column(String(20), default="pending")
    delivery_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)  # simulation | smtp
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    next_retry_at: Mapped[datetime | None] = _ts(nullable=True)
    history: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    sent_at: Mapped[datetime | None] = _ts(nullable=True)

    employee: Mapped[Employee] = relationship()
    course: Mapped[Course | None] = relationship()


class LeadAssignment(TenantMixin, Base):
    """Assignment records are never deleted; reassignment deactivates the old row and inserts a new one."""
    __tablename__ = "lead_assignments"
    __table_args__ = (
        # THE critical constraint: at most one active owner per course lead.
        Index("uq_one_active_assignment_per_lead", "lead_id", unique=True,
              postgresql_where=text("is_active"), sqlite_where=text("is_active = 1")),
        Index("ix_assignment_employee_active", "tenant_id", "employee_id", "is_active"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("course_leads.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("assignment_batches.id"), nullable=True, index=True)
    notification_id: Mapped[int | None] = mapped_column(ForeignKey("assignment_notifications.id"), nullable=True)
    method: Mapped[str] = mapped_column(String(30))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    assigned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    assigned_at: Mapped[datetime] = _ts(default=utcnow)
    ended_at: Mapped[datetime | None] = _ts(nullable=True)
    end_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    employee: Mapped[Employee] = relationship()


class LeadAssignmentHistory(TenantMixin, Base):
    __tablename__ = "lead_assignment_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("course_leads.id"), index=True)
    action: Mapped[str] = mapped_column(String(20))  # assigned | reassigned | unassigned
    from_employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"), nullable=True)
    to_employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("assignment_batches.id"), nullable=True)
    performed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


# --------------------------------------------------------------------------- CRM
class LeadStatusHistory(TenantMixin, Base):
    __tablename__ = "lead_status_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("course_leads.id"), index=True)
    old_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    new_status: Mapped[str] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(30), default="manual")  # manual | mergo | whatsapp | campaign | system
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    changed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class CommunicationLog(TenantMixin, Base):
    __tablename__ = "communication_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("course_leads.id"), nullable=True, index=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"), nullable=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    channel: Mapped[str] = mapped_column(String(20))  # note | call | email | whatsapp | meeting
    direction: Mapped[str | None] = mapped_column(String(10), nullable=True)  # inbound | outbound
    subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(100), nullable=True)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class FollowUp(TenantMixin, Base):
    __tablename__ = "follow_ups"
    __table_args__ = (Index("ix_followup_owner_status", "tenant_id", "employee_id", "status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("course_leads.id"), index=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"), nullable=True)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("follow_up_rules.id"), nullable=True)
    due_at: Mapped[datetime] = _ts()
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | done | cancelled
    channel: Mapped[str | None] = mapped_column(String(20), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | rule
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)
    completed_at: Mapped[datetime | None] = _ts(nullable=True)


class FollowUpRule(TenantMixin, Base):
    __tablename__ = "follow_up_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    trigger: Mapped[str] = mapped_column(String(40))  # opened_no_response | clicked_no_conversion | responded
    wait_days: Mapped[int] = mapped_column(Integer, default=3)
    max_follow_ups: Mapped[int] = mapped_column(Integer, default=2)
    # create_task | send_email (platform SMTP) | mergo_export (file for Mergo) | whatsapp (template)
    action: Mapped[str] = mapped_column(String(20), default="create_task")
    email_subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    email_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    whatsapp_template: Mapped[str | None] = mapped_column(String(200), nullable=True)
    whatsapp_language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    whatsapp_params: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class Outreach(TenantMixin, Base):
    """One 'Course Outreach' launch: target students -> course leads -> assignment -> email (Mergo) + WhatsApp."""
    __tablename__ = "outreaches"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id"))
    filters: Mapped[dict] = mapped_column(JSON, default=dict)
    excluded_student_ids: Mapped[list] = mapped_column(JSON, default=list)
    student_count: Mapped[int] = mapped_column(Integer, default=0)
    assignment_batch_id: Mapped[int | None] = mapped_column(ForeignKey("assignment_batches.id"), nullable=True)
    email_campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), nullable=True)
    whatsapp_campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), nullable=True)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    # Engagement-based assignment: {"employee_ids": [...], "active": true}. Leads of this course are given out in
    # rotation to these people only once the student opens, clicks or replies to the Mergo email.
    auto_assign: Mapped[dict] = mapped_column(JSON, default=dict)
    # Linked Mergo Google Sheets, synced automatically: [{"url", "synced_at", "error", "counts"}]
    mergo_sheets: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


# --------------------------------------------------------------------------- compliance & platform
class ConsentRecord(TenantMixin, Base):
    __tablename__ = "consent_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    channel: Mapped[str] = mapped_column(String(20))  # email | whatsapp
    status: Mapped[str] = mapped_column(String(20))  # opt_in | opt_out
    source: Mapped[str] = mapped_column(String(50))  # import | admin | unsubscribe | mergo | whatsapp_reply
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow)


class SuppressionEntry(TenantMixin, Base):
    __tablename__ = "suppression_list"
    __table_args__ = (UniqueConstraint("tenant_id", "channel", "value", name="uq_suppression"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(20))
    value: Mapped[str] = mapped_column(String(255))  # email or E.164 phone
    reason: Mapped[str] = mapped_column(String(50))  # unsubscribed | bounced | manual | complaint
    created_at: Mapped[datetime] = _ts(default=utcnow)


class Integration(TenantMixin, Base):
    """Non-secret integration configuration. Secrets live in environment variables / Key Vault only."""
    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("tenant_id", "kind", name="uq_integration_kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))  # email | mergo | whatsapp | llm
    mode: Mapped[str] = mapped_column(String(20), default="simulation")
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = _ts(default=utcnow, onupdate=utcnow)


class AuditLog(TenantMixin, Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    entity_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = _ts(default=utcnow, index=True)
