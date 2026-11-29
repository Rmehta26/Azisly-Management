"""Celery background processing. With REDIS_URL unset, tasks execute eagerly in-process (development)."""
from celery import Celery

from .config import get_settings
from .db import SessionLocal

settings = get_settings()

celery_app = Celery("azizly", broker=settings.broker_url or "memory://", backend=None)
celery_app.conf.update(
    task_always_eager=not settings.broker_url,
    task_eager_propagates=False,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    timezone="Asia/Kolkata",
    beat_schedule={
        "campaign-queues": {"task": "azizly.process_all_campaign_queues", "schedule": 300.0},
        "notification-retries": {"task": "azizly.retry_due_notifications", "schedule": 60.0},
        "follow-up-rules": {"task": "azizly.run_follow_up_rules", "schedule": 3600.0},
    },
)


@celery_app.task(name="azizly.process_assignment_batch")
def process_assignment_batch(batch_id: int) -> list[int]:
    from .services.notifications import create_batch_notifications, send_notification
    with SessionLocal() as db:
        ids = create_batch_notifications(db, batch_id)
        for nid in ids:
            send_notification(db, nid)
        return ids


@celery_app.task(name="azizly.send_assignment_notification")
def send_assignment_notification(notification_id: int) -> str:
    from .services.notifications import send_notification
    with SessionLocal() as db:
        return send_notification(db, notification_id).status


@celery_app.task(name="azizly.retry_due_notifications")
def retry_due_notifications() -> int:
    from .services.notifications import due_retries, send_notification
    with SessionLocal() as db:
        ids = due_retries(db)
        for nid in ids:
            send_notification(db, nid)
        return len(ids)


@celery_app.task(name="azizly.process_campaign_queue")
def process_campaign_queue(tenant_id: int) -> dict:
    from .services.campaigns import process_queue
    with SessionLocal() as db:
        return process_queue(db, tenant_id)


@celery_app.task(name="azizly.process_all_campaign_queues")
def process_all_campaign_queues() -> int:
    from sqlalchemy import select
    from .models import Tenant
    from .services.campaigns import process_queue
    with SessionLocal() as db:
        tids = db.scalars(select(Tenant.id).where(Tenant.is_active.is_(True))).all()
        for tid in tids:
            process_queue(db, tid)
        return len(tids)


@celery_app.task(name="azizly.run_follow_up_rules")
def run_follow_up_rules() -> int:
    from sqlalchemy import select
    from .models import Tenant
    from .services.followups import run_all
    with SessionLocal() as db:
        tids = db.scalars(select(Tenant.id).where(Tenant.is_active.is_(True))).all()
        for tid in tids:
            run_all(db, tid)
        return len(tids)


@celery_app.task(name="azizly.stage_import")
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


@celery_app.task(name="azizly.commit_import")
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
