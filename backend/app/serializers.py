"""Model -> JSON dict helpers."""
from __future__ import annotations

from .models import (
    LEAD_STATUS_LABELS, AssignmentNotification, Campaign, Course, CourseLead, Employee, Job, Student, User,
)


def iso(d):
    return d.isoformat() if d else None


def student(s: Student, leads: bool = False) -> dict:
    d = {
        "id": s.id, "student_code": s.student_code, "full_name": s.full_name, "email": s.email,
        "email_valid": s.email_valid, "mobile": s.mobile, "mobile_valid": s.mobile_valid,
        "qualification": s.qualification, "qualification_raw": s.qualification_raw, "college": s.college,
        "passing_year": s.passing_year, "passing_year_raw": s.passing_year_raw, "location": s.location,
        "skills": s.skills, "data_source": s.data_source, "email_opt_in": s.email_opt_in,
        "whatsapp_opt_in": s.whatsapp_opt_in, "needs_review": s.needs_review, "erased_at": iso(s.erased_at),
        "created_at": iso(s.created_at), "updated_at": iso(s.updated_at),
    }
    if leads:
        d["leads"] = [lead(l, with_student=False) for l in s.leads]
    return d


def course(c: Course) -> dict:
    return {"id": c.id, "code": c.code, "name": c.name, "description": c.description, "duration": c.duration,
            "price": float(c.price) if c.price is not None else None, "eligibility": c.eligibility,
            "application_link": c.application_link, "status": c.status, "created_at": iso(c.created_at),
            "email_subject": c.email_subject, "email_body": c.email_body, "whatsapp_template": c.whatsapp_template,
            "whatsapp_language": c.whatsapp_language or "en", "whatsapp_params": c.whatsapp_params or [],
            "brochure_filename": c.brochure_filename}


def lead(l: CourseLead, with_student: bool = True) -> dict:
    d = {
        "id": l.id, "lead_code": l.lead_code, "student_id": l.student_id, "course_id": l.course_id,
        "course_name": l.course.name if l.course else None, "status": l.status,
        "status_label": LEAD_STATUS_LABELS.get(l.status, l.status), "interest_level": l.interest_level,
        "source": l.source, "assigned_employee_id": l.assigned_employee_id,
        "assigned_employee_name": l.assigned_employee.full_name if l.assigned_employee else None,
        "assigned_at": iso(l.assigned_at), "last_contacted_at": iso(l.last_contacted_at),
        "next_follow_up_at": iso(l.next_follow_up_at), "converted_at": iso(l.converted_at),
        "created_at": iso(l.created_at),
    }
    if with_student and l.student:
        s = l.student
        d.update({"student_name": s.full_name, "email": s.email, "mobile": s.mobile,
                  "qualification": s.qualification, "passing_year": s.passing_year, "college": s.college,
                  "location": s.location})
    return d


def employee(e: Employee, stats: dict | None = None) -> dict:
    d = {"id": e.id, "employee_code": e.employee_code, "full_name": e.full_name, "company_email": e.company_email,
         "email_verified": e.email_verified, "department": e.department, "designation": e.designation,
         "role": e.role, "status": e.status, "created_at": iso(e.created_at)}
    if stats:
        d.update(stats)
    return d


def user(u: User) -> dict:
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active,
            "employee_id": u.employee_id, "tenant_id": u.tenant_id}


def notification(n: AssignmentNotification) -> dict:
    return {"id": n.id, "batch_id": n.batch_id, "employee_id": n.employee_id,
            "employee_name": n.employee.full_name if n.employee else None, "course_id": n.course_id,
            "course_name": n.course.name if n.course else ("Combined" if n.course_id is None else None),
            "recipient_email": n.recipient_email, "subject": n.subject, "body": n.body, "lead_count": n.lead_count,
            "excel_filename": n.excel_filename, "status": n.status, "delivery_mode": n.delivery_mode,
            "is_simulated": n.status == "simulated", "attempts": n.attempts, "last_error": n.last_error,
            "provider_message_id": n.provider_message_id, "next_retry_at": iso(n.next_retry_at),
            "history": n.history, "created_at": iso(n.created_at), "sent_at": iso(n.sent_at)}


def campaign(c: Campaign, stats: dict | None = None) -> dict:
    d = {"id": c.id, "name": c.name, "channel": c.channel, "campaign_type": c.campaign_type,
         "course_id": c.course_id, "job_id": c.job_id, "segment_id": c.segment_id, "filters": c.filters,
         "subject": c.subject, "body": c.body, "whatsapp_template": c.whatsapp_template,
         "whatsapp_language": c.whatsapp_language, "whatsapp_params": c.whatsapp_params, "status": c.status,
         "delivery": c.delivery,
         "scheduled_at": iso(c.scheduled_at), "created_at": iso(c.created_at), "started_at": iso(c.started_at),
         "completed_at": iso(c.completed_at)}
    if stats is not None:
        d["stats"] = stats
    return d


def job(j: Job) -> dict:
    return {"id": j.id, "title": j.title, "company_name": j.company_name, "description": j.description,
            "has_jd_file": bool(j.jd_file_path), "jd_original_name": j.jd_original_name, "location": j.location,
            "qualifications": j.qualifications, "skills": j.skills, "passing_batches": j.passing_batches,
            "application_deadline": iso(j.application_deadline), "application_link": j.application_link,
            "status": j.status, "created_at": iso(j.created_at)}
