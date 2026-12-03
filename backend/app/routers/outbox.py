"""Test Outbox: every email the platform would have sent (simulation) or sent only to the test inbox (test mode).
Admin/Manager only; each company sees only its own messages."""
import re
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import AssignmentNotification, Campaign, User
from ..security import require_manager

router = APIRouter(prefix="/api/outbox", tags=["test outbox"])
_NAME = re.compile(r"^[0-9a-f]{32}\.eml$")

# Messages saved before the spelling fix carry the old header prefix; read both so they still show up.
_PREFIXES = ("X-Azisly-", "X-Azi" + "zly-")


def _h(msg, name: str):
    for prefix in _PREFIXES:
        v = msg[prefix + name]
        if v:
            return v
    return None



def _dir() -> Path:
    return Path(get_settings().storage_dir) / "outbox"


def _parse(path: Path):
    with path.open("rb") as f:
        return BytesParser(policy=policy.default).parse(f)


def _tenant_of(db: Session, msg) -> int | None:
    if _h(msg, "Tenant"):
        return int(_h(msg, "Tenant"))
    if _h(msg, "Notification-Id"):
        n = db.get(AssignmentNotification, int(_h(msg, "Notification-Id")))
        return n.tenant_id if n else None
    if _h(msg, "Campaign-Id"):
        c = db.get(Campaign, int(_h(msg, "Campaign-Id")))
        return c.tenant_id if c else None
    return None


def _kind(msg) -> str:
    if _h(msg, "Notification-Id"):
        return "Lead assignment notification"
    if _h(msg, "Campaign-Id"):
        return "Campaign email"
    if str(msg["Subject"] or "").startswith("[TEST]"):
        return "Test email"
    return "Email"


def _summary(path: Path, msg) -> dict:
    try:
        when = parsedate_to_datetime(msg["Date"]).isoformat() if msg["Date"] else None
    except (TypeError, ValueError):
        when = None
    if when is None:
        from datetime import datetime, timezone
        when = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    return {"id": path.name, "to": str(msg["To"] or ""), "subject": str(msg["Subject"] or ""), "at": when,
            "kind": _kind(msg), "delivered": _h(msg, "Test-Delivered") == "yes",
            "attachments": [a.get_filename() for a in msg.iter_attachments()]}


def _get(db: Session, user: User, mid: str):
    if not _NAME.match(mid):
        raise HTTPException(404, "Message not found")
    path = _dir() / mid
    if not path.is_file():
        raise HTTPException(404, "Message not found")
    msg = _parse(path)
    if _tenant_of(db, msg) != user.tenant_id:
        raise HTTPException(404, "Message not found")
    return path, msg


@router.get("")
def list_outbox(limit: int = 200, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    d = _dir()
    files = sorted(d.glob("*.eml"), key=lambda p: p.stat().st_mtime, reverse=True) if d.exists() else []
    out = []
    for p in files:
        if not _NAME.match(p.name):
            continue
        msg = _parse(p)
        if _tenant_of(db, msg) == user.tenant_id:
            out.append(_summary(p, msg))
        if len(out) >= min(limit, 1000):
            break
    s = get_settings()
    return {"mode": s.effective_email_mode, "allowed_test_recipients": sorted(s.test_allowlist), "items": out}


@router.get("/{mid}")
def get_message(mid: str, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    path, msg = _get(db, user, mid)
    body = msg.get_body(preferencelist=("plain", "html"))
    return {**_summary(path, msg), "from": str(msg["From"] or ""), "body": body.get_content() if body else ""}


@router.get("/{mid}/attachments/{index}")
def get_attachment(mid: str, index: int, user: User = Depends(require_manager), db: Session = Depends(get_db)):
    _, msg = _get(db, user, mid)
    atts = list(msg.iter_attachments())
    if not 0 <= index < len(atts):
        raise HTTPException(404, "Attachment not found")
    a = atts[index]
    return Response(a.get_content(), media_type=a.get_content_type(),
                    headers={"Content-Disposition": f'attachment; filename="{a.get_filename() or "attachment"}"'})
