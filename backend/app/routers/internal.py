"""Scheduled jobs called by Cloud Scheduler (or any cron) when RUN_BACKGROUND_JOBS=false.

    POST /api/internal/cron/email   every minute     Gmail replies / bounces, watch renewal, 9 AM daily report,
                                                     campaign batches, notification retries, follow-up rules
    POST /api/internal/cron/mergo   every 10 minutes linked Mergo sheets -> engagement-based lead assignment

Both need the header X-Cron-Token: <CRON_TOKEN>. Without CRON_TOKEN set the endpoints do not exist (404).
"""
import hmac
import logging
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db

router = APIRouter(prefix="/api/internal", tags=["internal"], include_in_schema=False)
log = logging.getLogger("azisly.cron")


@router.post("/cron/{job}")
def cron(job: Literal["email", "mergo"], x_cron_token: str = Header(""), db: Session = Depends(get_db)):
    expected = get_settings().cron_token
    if not expected:
        raise HTTPException(404, "Not found")
    if not hmac.compare_digest(x_cron_token.encode(), expected.encode()):
        raise HTTPException(403, "Forbidden")
    if job == "email":
        from ..services import email_jobs
        return {"job": job, **email_jobs.tick(db), "periodic": email_jobs.run_periodic()}
    from ..services.mergo_sheets import sync_all
    return {"job": job, "outreaches_synced": sync_all(db)}
