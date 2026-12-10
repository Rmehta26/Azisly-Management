"""Celery background processing. With REDIS_URL unset there is no separate worker: `.delay()` then runs the task
in a background thread of the server, so the click that started it (Launch, Import, Assign) returns at once instead
of waiting for every email to be sent. Tests run tasks inline so they can check the result."""
import logging
import threading

from celery import Celery, Task

from .config import get_settings
from .db import SessionLocal

settings = get_settings()
log = logging.getLogger(__name__)


class _Background(Task):
    def delay(self, *args, **kwargs):
        if settings.broker_url:
            return super().delay(*args, **kwargs)
        if settings.environment == "test":
            return self.apply(args=args, kwargs=kwargs)

        def run():
            try:
                self.run(*args, **kwargs)
            except Exception:  # noqa: BLE001 - a background job must never take the server down
                log.exception("background task %s failed", self.name)
        threading.Thread(target=run, name=f"bg-{self.name}", daemon=True).start()
        return None


celery_app = Celery("azisly", broker=settings.broker_url or "memory://", backend=None, task_cls=_Background)
celery_app.conf.update(
    task_always_eager=not settings.broker_url,
    task_eager_propagates=False,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    timezone="Asia/Kolkata",
    beat_schedule={
        "campaign-queues": {"task": "azisly.process_all_campaign_queues", "schedule": 300.0},
        "notification-retries": {"task": "azisly.retry_due_notifications", "schedule": 60.0},
        "follow-up-rules": {"task": "azisly.run_follow_up_rules", "schedule": 3600.0},
        "lead-sheets": {"task": "azisly.sync_lead_sheets", "schedule": 120.0},
    },
)


@celery_app.task(name="azisly.process_assignment_batch")
def process_assignment_batch(batch_id: int) -> list[int]:
    from sqlalchemy import select
    from .models import AssignmentBatch, LeadAssignment
    from .services.lead_sheets import sync_employees
    from .services.notifications import create_batch_notifications, send_notification
    with SessionLocal() as db:
        batch = db.get(AssignmentBatch, batch_id)
        if batch:  # new leads appear in each salesperson's Google Sheet (created if switched on) before the email
            sync_employees(db, batch.tenant_id, db.scalars(select(LeadAssignment.employee_id).where(
                LeadAssignment.batch_id == batch_id)).all())
        ids = create_batch_notifications(db, batch_id)
        for nid in ids:
            send_notification(db, nid)
        return ids


@celery_app.task(name="azisly.send_assignment_notification")
def send_assignment_notification(notification_id: int) -> str:
    from .services.notifications import send_notification
    with SessionLocal() as db:
        return send_notification(db, notification_id).status


@celery_app.task(name="azisly.retry_due_notifications")
def retry_due_notifications() -> int:
    from .services.notifications import due_retries, send_notification
    with SessionLocal() as db:
        ids = due_retries(db)
        for nid in ids:
            send_notification(db, nid)
        return len(ids)


@celery_app.task(name="azisly.process_campaign_queue")
def process_campaign_queue(tenant_id: int) -> dict:
    from .services.campaigns import process_queue
    with SessionLocal() as db:
        return process_queue(db, tenant_id)


@celery_app.task(name="azisly.process_all_campaign_queues")
def process_all_campaign_queues() -> int:
    from sqlalchemy import select
    from .models import Tenant
    from .services.campaigns import process_queue
    with SessionLocal() as db:
        tids = db.scalars(select(Tenant.id).where(Tenant.is_active.is_(True))).all()
        for tid in tids:
            process_queue(db, tid)
        return len(tids)


@celery_app.task(name="azisly.run_follow_up_rules")
def run_follow_up_rules() -> int:
    from sqlalchemy import select
    from .models import Tenant
    from .services.followups import run_all
    with SessionLocal() as db:
        tids = db.scalars(select(Tenant.id).where(Tenant.is_active.is_(True))).all()
        for tid in tids:
            run_all(db, tid)
        return len(tids)


@celery_app.task(name="azisly.sync_lead_sheets")
def sync_lead_sheets() -> int:
    from .services.lead_sheets import sync_all
    with SessionLocal() as db:
        return sync_all(db)


@celery_app.task(name="azisly.stage_import")
def stage_import_task(job_id: int) -> str:
    from .models import ImportJob
    from .services.importer import stage_import
    with SessionLocal() as db:
        job = db.get(ImportJob, job_id)
        try:
            stage_import(db, job, job.column_mapping or None)
        except Exception as exc:
            db.rollback()
            job = db.get(ImportJob, job_id)
            job.status, job.error = "failed", str(exc)[:1000]
            db.commit()
        return job.status


@celery_app.task(name="azisly.commit_import")
def commit_import_task(job_id: int, user_id: int | None) -> dict:
    from .models import ImportJob
    from .services.importer import commit_import
    with SessionLocal() as db:
        job = db.get(ImportJob, job_id)
        try:
            return commit_import(db, job, user_id)
        except Exception as exc:
            db.rollback()
            job = db.get(ImportJob, job_id)
            job.status, job.error = "failed", str(exc)[:1000]
            db.commit()
            return {"error": str(exc)}
