"""Configurable email delivery.

* simulation: writes the complete MIME message (.eml, attachments included) to storage/outbox and
  returns status "simulated". It NEVER reports "sent" - nothing left the server.
* smtp: delivers via SMTP (Azure Communication Services SMTP, Office 365, Amazon SES, etc.).
  "sent" is reported only when the SMTP server accepts the message for every recipient.
"""
from __future__ import annotations

import email.policy
import smtplib
import socket
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from ..config import get_settings


@dataclass
class Attachment:
    filename: str
    content: bytes
    mime: str = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass
class SendResult:
    status: str  # sent | simulated | failed   ("sent" = accepted by the mail server, NOT proof of delivery)
    message_id: str | None = None
    error: str | None = None
    transient: bool = False  # True -> worth retrying
    mode: str = "simulation"
    provider: str = "outbox"  # gmail | smtp | outbox
    gmail_message_id: str | None = None
    gmail_thread_id: str | None = None


def build_message(to: str, subject: str, body: str, attachments: list[Attachment] | None = None,
                  html: str | None = None, headers: dict | None = None) -> EmailMessage:
    s = get_settings()
    # Long header lines (List-Unsubscribe URL) must stay plain text: the default 78-char folding would encode the
    # URL as =?utf-8?q?...?= which mail providers can't read, and that looks like spam.
    msg = EmailMessage(policy=email.policy.default.clone(max_line_length=998))
    msg["From"] = formataddr((s.email_from_name, s.email_from_address))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)  # required by the email standard; missing Date raises spam scores
    domain = s.email_from_address.split("@")[-1] or "azisly.local"
    headers = dict(headers or {})
    msg["Message-ID"] = headers.pop("Message-ID", None) or make_msgid(domain=domain)
    for k, v in headers.items():
        msg[k] = v
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    for a in attachments or []:
        maintype, subtype = a.mime.split("/", 1)
        msg.add_attachment(a.content, maintype=maintype, subtype=subtype, filename=a.filename)
    return msg


def send_email(to: str, subject: str, body: str, attachments: list[Attachment] | None = None,
               html: str | None = None, headers: dict | None = None, tenant_id: int | None = None) -> SendResult:
    s = get_settings()
    msg = build_message(to, subject, body, attachments, html, headers)
    mode = (s.effective_email_mode or "simulation").lower()  # never "smtp" while the test-mode lock is on
    if mode == "simulation":
        path = _write_outbox(msg, tenant_id)
        return SendResult(status="simulated", message_id=f"sim:{path.name}", mode="simulation")
    if mode == "test_allowlist":
        # Test lock: really deliver only to allowed test inboxes; everyone else is never contacted.
        if (to or "").strip().lower() in s.test_allowlist:
            _write_outbox(msg, tenant_id, extra={"X-Azisly-Test-Delivered": "yes"})
            del msg["X-Azisly-Tenant"], msg["X-Azisly-Test-Delivered"]  # internal markers stay internal
            res = _deliver(msg, tenant_id)
            res.mode = "test_allowlist"
            return res
        path = _write_outbox(msg, tenant_id)
        return SendResult(status="simulated", message_id=f"sim:{path.name}", mode="test_allowlist")
    if mode == "smtp":
        if not s.smtp_host:
            return SendResult(status="failed", error="SMTP is not configured (SMTP_HOST missing)", mode="smtp")
        return _smtp_send(msg)
    if mode == "gmail":
        return _gmail_send(msg, tenant_id)
    return SendResult(status="failed", error=f"Unknown EMAIL_MODE '{mode}'", mode=mode)


def _deliver(msg: EmailMessage, tenant_id: int | None) -> SendResult:
    return _gmail_send(msg, tenant_id) if get_settings().email_mode == "gmail" else _smtp_send(msg)


def _gmail_send(msg: EmailMessage, tenant_id: int | None) -> SendResult:
    """Send through the connected company Gmail account (Gmail API). Keeps Gmail's message + thread ids."""
    from ..db import SessionLocal
    from . import gmail
    with SessionLocal() as db:
        conn = gmail.connection(db, tenant_id) if tenant_id is not None else None
        if conn is None:
            return SendResult(status="failed", error="Gmail is not connected (Settings → Integrations)",
                              mode="gmail", provider="gmail")
        if (msg.get("From") or "").lower().find(conn.email) < 0:  # Gmail sends as the connected account
            del msg["From"]
            msg["From"] = formataddr((get_settings().email_from_name, conn.email))
        try:
            res = gmail.send_raw(db, conn, bytes(msg))
        except gmail.GmailError as e:
            text = str(e)
            return SendResult(status="failed", error=text, mode="gmail", provider="gmail",
                              transient=any(c in text for c in ("429", " 500", " 502", " 503")))
        except Exception as e:  # network problems
            return SendResult(status="failed", error=f"Connection error: {e}", transient=True, mode="gmail",
                              provider="gmail")
    return SendResult(status="sent", message_id=msg["Message-ID"], mode="gmail", provider="gmail",
                      gmail_message_id=res.get("id"), gmail_thread_id=res.get("threadId"))


def _write_outbox(msg: EmailMessage, tenant_id: int | None, extra: dict | None = None) -> Path:
    s = get_settings()
    if tenant_id is not None:  # internal marker so the Test Outbox only shows a company its own messages
        msg["X-Azisly-Tenant"] = str(tenant_id)
    for k, v in (extra or {}).items():
        msg[k] = v
    outbox = Path(s.storage_dir) / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    path = outbox / f"{uuid.uuid4().hex}.eml"
    path.write_bytes(bytes(msg))
    return path


def _smtp_send(msg: EmailMessage) -> SendResult:
    s = get_settings()
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
            smtp.ehlo()
            if s.smtp_use_tls:
                smtp.starttls()
                smtp.ehlo()
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password)
            refused = smtp.send_message(msg)
        if refused:
            return SendResult(status="failed", error=f"Recipients refused: {refused}", mode="smtp", provider="smtp")
        return SendResult(status="sent", message_id=msg["Message-ID"], mode="smtp", provider="smtp")
    except smtplib.SMTPResponseException as exc:
        transient = 400 <= exc.smtp_code < 500
        return SendResult(status="failed", error=f"SMTP {exc.smtp_code}: {exc.smtp_error!r}",
                          transient=transient, mode="smtp")
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, socket.timeout,
            ConnectionError, OSError) as exc:
        return SendResult(status="failed", error=f"Connection error: {exc}", transient=True, mode="smtp")
    except smtplib.SMTPException as exc:
        return SendResult(status="failed", error=str(exc), mode="smtp")
