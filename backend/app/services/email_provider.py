"""Configurable email delivery.

* simulation: writes the complete MIME message (.eml, attachments included) to storage/outbox and
  returns status "simulated". It NEVER reports "sent" - nothing left the server.
* smtp: delivers via SMTP (Azure Communication Services SMTP, Office 365, Amazon SES, etc.).
  "sent" is reported only when the SMTP server accepts the message for every recipient.
"""
from __future__ import annotations

import smtplib
import socket
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from ..config import get_settings


@dataclass
class Attachment:
    filename: str
    content: bytes
    mime: str = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass
class SendResult:
    status: str  # sent | simulated | failed
    message_id: str | None = None
    error: str | None = None
    transient: bool = False  # True -> worth retrying
    mode: str = "simulation"


def build_message(to: str, subject: str, body: str, attachments: list[Attachment] | None = None,
                  html: str | None = None, headers: dict | None = None) -> EmailMessage:
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = formataddr((s.email_from_name, s.email_from_address))
    msg["To"] = to
    msg["Subject"] = subject
    domain = s.email_from_address.split("@")[-1] or "azizly.local"
    msg["Message-ID"] = make_msgid(domain=domain)
    for k, v in (headers or {}).items():
        msg[k] = v
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    for a in attachments or []:
        maintype, subtype = a.mime.split("/", 1)
        msg.add_attachment(a.content, maintype=maintype, subtype=subtype, filename=a.filename)
    return msg


def send_email(to: str, subject: str, body: str, attachments: list[Attachment] | None = None,
               html: str | None = None, headers: dict | None = None) -> SendResult:
    s = get_settings()
    msg = build_message(to, subject, body, attachments, html, headers)
    mode = (s.email_mode or "simulation").lower()
    if mode == "simulation":
        outbox = Path(s.storage_dir) / "outbox"
        outbox.mkdir(parents=True, exist_ok=True)
        path = outbox / f"{uuid.uuid4().hex}.eml"
        path.write_bytes(bytes(msg))
        return SendResult(status="simulated", message_id=f"sim:{path.name}", mode="simulation")
    if mode == "smtp":
        if not s.smtp_host:
            return SendResult(status="failed", error="SMTP is not configured (SMTP_HOST missing)", mode="smtp")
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
                return SendResult(status="failed", error=f"Recipients refused: {refused}", mode="smtp")
            return SendResult(status="sent", message_id=msg["Message-ID"], mode="smtp")
        except smtplib.SMTPResponseException as exc:
            transient = 400 <= exc.smtp_code < 500
            return SendResult(status="failed", error=f"SMTP {exc.smtp_code}: {exc.smtp_error!r}",
                              transient=transient, mode="smtp")
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, socket.timeout,
                ConnectionError, OSError) as exc:
            return SendResult(status="failed", error=f"Connection error: {exc}", transient=True, mode="smtp")
        except smtplib.SMTPException as exc:
            return SendResult(status="failed", error=str(exc), mode="smtp")
    return SendResult(status="failed", error=f"Unknown EMAIL_MODE '{mode}'", mode=mode)
