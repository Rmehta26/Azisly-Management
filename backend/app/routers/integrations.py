import hmac
import json
from datetime import datetime, timezone

import jwt
from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import serializers as ser
from ..config import get_settings
from ..db import get_db
from ..models import (
    AuditLog, CampaignRecipient, CommunicationLog, ConsentRecord, CourseLead, Integration, Student,
    SuppressionEntry, Tenant, User, WhatsAppEvent,
)
from ..security import audit, get_current_user, require_admin, require_manager
from ..services import engagement, mergo, whatsapp
from ..services.importer import store_upload
from ..services.leads import auto_advance
from ..services.tenant_settings import get_tenant_settings, update_tenant_settings

router = APIRouter(prefix="/api", tags=["integrations & settings"])


# --------------------------------------------------------------------------- status & settings
@router.get("/integrations")
def integrations(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    s = get_settings()
    rows = {i.kind: i for i in db.scalars(select(Integration).where(Integration.tenant_id == user.tenant_id))}
    return {
        "test_mode": not s.allow_real_sending,
        "email": {"mode": s.effective_email_mode, "configured_mode": s.email_mode,
                  "configured": s.email_mode == "simulation" or bool(s.smtp_host),
                  "from_address": s.email_from_address, "smtp_host": s.smtp_host or None,
                  "note": "Simulation writes messages to the Test Outbox and never reports them as delivered."},
        "whatsapp": {"mode": s.effective_whatsapp_mode, "configured_mode": s.whatsapp_mode,
                     "configured": s.whatsapp_ready, "test_numbers": len(s.test_whatsapp_allowlist),
                     "webhook_url": "/api/webhooks/whatsapp", "verify_token_set": bool(s.whatsapp_verify_token)},
        "mergo": {"mode": "google_sheet",
                  "note": "Mergo (mergo.app) sends from a Google Sheet and has no API. Export recipients from a "
                          "Course Outreach or Mergo campaign, open the file as a Google Sheet, send with Mergo, then "
                          "download the sheet (with its 'Merge status' column) and import it here."},
        "stored": {k: {"mode": v.mode, "enabled": v.is_enabled, "config": v.config} for k, v in rows.items()},
    }


@router.get("/whatsapp/templates")
def whatsapp_templates(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Approved WhatsApp templates, for the send form (salespeople too)."""
    return get_tenant_settings(db, user.tenant_id)["whatsapp_templates"]


@router.get("/settings")
def get_app_settings(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    return get_tenant_settings(db, user.tenant_id)


@router.patch("/settings")
def patch_settings(body: dict, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        s = update_tenant_settings(db, user.tenant_id, body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    audit(db, user, "settings.update", details=body, request=request)
    db.commit()
    return s


@router.get("/audit-logs")
def audit_logs(action: str | None = None, limit: int = 200, user: User = Depends(require_admin),
               db: Session = Depends(get_db)):
    q = select(AuditLog).where(AuditLog.tenant_id == user.tenant_id)
    if action:
        q = q.where(AuditLog.action.like(f"{action}%"))
    rows = db.scalars(q.order_by(AuditLog.id.desc()).limit(min(limit, 1000))).all()
    return [{"id": a.id, "user_id": a.user_id, "action": a.action, "entity_type": a.entity_type,
             "entity_id": a.entity_id, "details": a.details, "ip": a.ip_address, "at": ser.iso(a.created_at)} for a in rows]


@router.get("/suppression")
def suppression(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    rows = db.scalars(select(SuppressionEntry).where(SuppressionEntry.tenant_id == user.tenant_id)
                      .order_by(SuppressionEntry.id.desc()).limit(1000)).all()
    return [{"channel": r.channel, "value": r.value, "reason": r.reason, "at": ser.iso(r.created_at)} for r in rows]


class SuppressIn(BaseModel):
    channel: str
    value: str
    reason: str = "manual"


@router.post("/suppression")
def add_suppression(body: SuppressIn, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    mergo._suppress(db, user.tenant_id, body.channel, body.value.strip().lower(), body.reason)
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------- Mergo
@router.post("/mergo/import")
def mergo_import(file: UploadFile = File(...), user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Import a Mergo campaign sheet (downloaded from Google Sheets) or a generic engagement report."""
    path = store_upload(user.tenant_id, file.filename or "mergo.csv", file.file)
    try:
        events, info = mergo.parse_report_detailed(path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    stats = mergo.apply_events(db, user.tenant_id, events, source="mergo_import")
    stats.update(info)
    # students who opened / clicked / replied now go to the sales team
    res = engagement.assign_engaged(db, user.tenant_id, user.id)
    stats["auto_assigned"] = res["assigned"]
    stats["engaged_waiting_for_team"] = res["waiting_no_team"]
    audit(db, user, "mergo.import", details={"file": file.filename, **stats})
    db.commit()
    engagement.notify(res["batch_ids"])
    return stats


# --------------------------------------------------------------------------- WhatsApp Cloud API webhook
@router.get("/webhooks/whatsapp")
def whatsapp_verify(hub_mode: str = Query(None, alias="hub.mode"), hub_token: str = Query(None, alias="hub.verify_token"),
                    hub_challenge: str = Query(None, alias="hub.challenge")):
    token = get_settings().whatsapp_verify_token
    if hub_mode == "subscribe" and token and hub_token == token:
        return PlainTextResponse(hub_challenge or "")
    raise HTTPException(403, "Verification failed")


@router.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request, x_hub_signature_256: str | None = Header(None),
                           db: Session = Depends(get_db)):
    raw = await request.body()
    if not whatsapp.verify_signature(raw, x_hub_signature_256):
        raise HTTPException(401, "Invalid signature")
    statuses, messages = whatsapp.parse_webhook(json.loads(raw or b"{}"))
    tenant_id = db.scalar(select(Tenant.id).where(Tenant.slug == get_settings().seed_tenant_slug))
    for st in statuses:
        prev = db.scalar(select(WhatsAppEvent).where(WhatsAppEvent.wa_message_id == st["id"]).limit(1))
        db.add(WhatsAppEvent(tenant_id=prev.tenant_id if prev else tenant_id, student_id=prev.student_id if prev else None,
                             campaign_id=prev.campaign_id if prev else None, direction="outbound",
                             event_type=st["status"] or "unknown", wa_message_id=st["id"],
                             phone=f"+{st['recipient']}" if st.get("recipient") else None, payload=st["raw"]))
        if st["status"] == "failed":
            db.execute(update(CampaignRecipient).where(CampaignRecipient.provider_message_id == st["id"])
                       .values(status="failed", error=json.dumps(st["raw"].get("errors"))[:1000])
                       .execution_options(synchronize_session=False))
    for m in messages:
        phone = f"+{m['from']}" if m.get("from") else None
        student = db.scalar(select(Student).where(Student.mobile == phone).limit(1)) if phone else None
        tid = student.tenant_id if student else tenant_id
        db.add(WhatsAppEvent(tenant_id=tid, student_id=student.id if student else None, direction="inbound",
                             event_type="message", wa_message_id=m["id"], phone=phone, text=m.get("text"),
                             payload=m["raw"]))
        if student:
            text = (m.get("text") or "").strip().upper()
            db.add(CommunicationLog(tenant_id=tid, student_id=student.id, channel="whatsapp", direction="inbound",
                                    content=m.get("text")))
            if text in ("STOP", "UNSUBSCRIBE"):
                student.whatsapp_opt_in = False
                db.add(ConsentRecord(tenant_id=tid, student_id=student.id, channel="whatsapp", status="opt_out",
                                     source="whatsapp_reply", notes=text))
                mergo._suppress(db, tid, "whatsapp", student.mobile, "unsubscribed")
            else:
                for lead in db.scalars(select(CourseLead).where(CourseLead.student_id == student.id)).all():
                    auto_advance(db, lead, "responded", source="whatsapp")
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------- public unsubscribe
@router.get("/public/brochure/{token}")
def public_brochure(token: str, db: Session = Depends(get_db)):
    """Course brochure for students (link inside CRM-sent course emails; signed, so only real links work)."""
    from pathlib import Path
    from fastapi.responses import FileResponse
    from ..models import Course
    try:
        data = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
        assert data.get("p") == "brochure"
    except Exception:
        raise HTTPException(404, "Brochure not found")
    c = db.get(Course, data["c"])
    if not c or c.tenant_id != data["t"] or not c.brochure_path or not Path(c.brochure_path).exists():
        raise HTTPException(404, "This brochure is no longer available")
    return FileResponse(c.brochure_path, filename=c.brochure_filename or Path(c.brochure_path).name,
                        content_disposition_type="inline")


@router.get("/public/unsubscribe", response_class=HTMLResponse)
def unsubscribe(token: str, db: Session = Depends(get_db)):
    try:
        data = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
        assert data.get("p") == "unsub"
    except Exception:
        raise HTTPException(400, "Invalid unsubscribe link")
    st = db.get(Student, data["s"])
    if st and st.tenant_id == data["t"]:
        if st.email_opt_in:
            st.email_opt_in = False
            db.add(ConsentRecord(tenant_id=st.tenant_id, student_id=st.id, channel="email", status="opt_out",
                                 source="unsubscribe", notes=f"Unsubscribe link {datetime.now(timezone.utc).isoformat()}"))
        if st.email:
            mergo._suppress(db, st.tenant_id, "email", st.email, "unsubscribed")
        db.execute(update(CampaignRecipient).where(CampaignRecipient.student_id == st.id,
                                                   CampaignRecipient.status == "queued")
                   .values(status="skipped", skip_reason="unsubscribed").execution_options(synchronize_session=False))
        db.commit()
    return "<html><body style='font-family:sans-serif'><h3>You have been unsubscribed.</h3>" \
           "<p>You will no longer receive marketing emails from Azisly.ai.</p></body></html>"
