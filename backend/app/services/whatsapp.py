"""WhatsApp Business Cloud API (Meta Graph API).

simulation mode: nothing is sent; returns status "simulated" with a sim: message id.
production mode: POST https://graph.facebook.com/{version}/{phone_number_id}/messages with an approved
template. "sent" means the Cloud API accepted the message (returned a message id); delivery/read
status arrives later via the webhook.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass

import httpx

from ..config import get_settings
from .normalize import normalize_phone


@dataclass
class WAResult:
    status: str  # sent | simulated | failed
    message_id: str | None = None
    error: str | None = None
    mode: str = "simulation"


def template_payload(to: str, template: str, language: str, params: list[str]) -> dict:
    payload = {
        "messaging_product": "whatsapp",
        "to": re.sub(r"\D", "", normalize_phone(to)[0] or to),  # digits with country code, e.g. 919876543210
        "type": "template",
        "template": {"name": template, "language": {"code": language}},
    }
    if params:
        payload["template"]["components"] = [
            {"type": "body", "parameters": [{"type": "text", "text": str(p)} for p in params]}
        ]
    return payload


def send_template(to: str, template: str, language: str = "en", params: list[str] | None = None) -> WAResult:
    s = get_settings()
    mode = s.effective_whatsapp_mode
    if mode == "test_allowlist":  # test-mode lock: only the allowed test numbers get a real message
        phone, _ = normalize_phone(to)
        if phone not in s.test_whatsapp_allowlist:
            return WAResult(status="simulated", message_id=f"sim:wamid.{uuid.uuid4().hex}", mode=mode)
    elif mode != "production":  # simulation: nothing leaves this server
        return WAResult(status="simulated", message_id=f"sim:wamid.{uuid.uuid4().hex}", mode="simulation")
    if not s.whatsapp_ready:
        return WAResult(status="failed", error="WhatsApp Cloud API credentials are not configured", mode=mode)
    url = f"https://graph.facebook.com/{s.whatsapp_api_version}/{s.whatsapp_phone_number_id}/messages"
    try:
        r = httpx.post(url, json=template_payload(to, template, language, params or []),
                       headers={"Authorization": f"Bearer {s.whatsapp_access_token}"}, timeout=30)
        data = r.json() if r.content else {}
        if r.status_code == 200 and data.get("messages"):
            return WAResult(status="sent", message_id=data["messages"][0].get("id"), mode=mode)
        err = (data.get("error") or {}).get("message") or f"HTTP {r.status_code}"
        return WAResult(status="failed", error=err, mode=mode)
    except httpx.HTTPError as exc:
        return WAResult(status="failed", error=str(exc), mode=mode)


def verify_signature(raw_body: bytes, signature_header: str | None) -> bool:
    """Validate X-Hub-Signature-256 from Meta. In simulation mode without an app secret, allow."""
    s = get_settings()
    if not s.whatsapp_app_secret:
        return s.whatsapp_mode != "production"
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(s.whatsapp_app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.split("=", 1)[1])


def parse_webhook(payload: dict) -> tuple[list[dict], list[dict]]:
    """Return (statuses, inbound_messages) from a Cloud API webhook payload."""
    statuses, messages = [], []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for st in value.get("statuses", []) or []:
                statuses.append({"id": st.get("id"), "status": st.get("status"),
                                 "recipient": st.get("recipient_id"), "raw": st})
            for m in value.get("messages", []) or []:
                text = (m.get("text") or {}).get("body") or (m.get("button") or {}).get("text")
                messages.append({"id": m.get("id"), "from": m.get("from"), "text": text, "raw": m})
    return statuses, messages
