"""Automatic Mergo sync from Google Sheets.

Mergo has no API, but it keeps each recipient's latest state in the sending sheet's "Merge status" column.
The CRM reads that sheet every few minutes (MERGO_SYNC_MINUTES) and applies new opens, clicks and replies, which
also assigns engaged leads to the sales team (see services/engagement.py).

Access to the sheet, in order of preference:
1. Service account (GOOGLE_SERVICE_ACCOUNT_FILE): the sheet stays private; share it with the service account's
   email as Viewer.
2. Otherwise the sheet must be shared as "Anyone with the link: Viewer".
"""
from __future__ import annotations

import io
import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Outreach, Tenant
from . import engagement, mergo
from .importer import store_upload

log = logging.getLogger("azisly.mergo_sync")
SHEET_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]{20,})")
GID_RE = re.compile(r"[#?&]gid=(\d+)")
_token_cache: dict = {}


class SheetError(ValueError):
    pass


def parse_sheet_url(url: str) -> tuple[str, str | None]:
    m = SHEET_RE.search(url or "")
    if not m:
        raise SheetError("That is not a Google Sheets link (it should contain /spreadsheets/d/…)")
    g = GID_RE.search(url)
    return m.group(1), g.group(1) if g else None


def export_url(url: str) -> str:
    sid, gid = parse_sheet_url(url)
    return f"https://docs.google.com/spreadsheets/d/{sid}/export?format=csv" + (f"&gid={gid}" if gid else "")


def service_account_email() -> str | None:
    path = get_settings().google_service_account_file
    if not path or not Path(path).exists():
        return None
    try:
        return json.loads(Path(path).read_text())["client_email"]
    except (ValueError, KeyError, OSError):
        return None


def _access_token() -> str | None:
    path = get_settings().google_service_account_file
    if not path or not Path(path).exists():
        return None
    if _token_cache.get("exp", 0) > time.time() + 60:
        return _token_cache["token"]
    info = json.loads(Path(path).read_text())
    now = int(time.time())
    assertion = jwt.encode({"iss": info["client_email"], "scope": "https://www.googleapis.com/auth/drive.readonly",
                            "aud": info.get("token_uri", "https://oauth2.googleapis.com/token"),
                            "iat": now, "exp": now + 3600}, info["private_key"], algorithm="RS256")
    r = httpx.post(info.get("token_uri", "https://oauth2.googleapis.com/token"), timeout=30,
                   data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
    if r.status_code != 200:
        raise SheetError(f"Google service account sign-in failed ({r.status_code})")
    _token_cache.update(token=r.json()["access_token"], exp=now + int(r.json().get("expires_in", 3600)))
    return _token_cache["token"]


def fetch_csv(url: str) -> bytes:
    """Download the sheet tab as CSV. Raises SheetError with a plain-language reason."""
    token = _access_token()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        r = httpx.get(export_url(url), headers=headers, follow_redirects=True, timeout=60)
    except httpx.HTTPError as e:
        raise SheetError(f"Could not reach Google Sheets: {e.__class__.__name__}") from e
    if r.status_code in (401, 403, 404) or "text/html" in r.headers.get("content-type", ""):
        who = service_account_email()
        raise SheetError(f"Google would not share the sheet. Share it with {who} as Viewer." if who else
                         "Google would not share the sheet. In the sheet click Share → General access → "
                         "\"Anyone with the link\" (Viewer), or set up a service account (see Settings).")
    if r.status_code != 200:
        raise SheetError(f"Google Sheets returned {r.status_code}")
    return r.content


def sync_outreach(db: Session, o: Outreach, fetch=None) -> dict:
    """Read every linked sheet of an outreach, apply new engagement, assign engaged leads."""
    fetch = fetch or fetch_csv
    total = {"sheets": 0, "applied": 0, "status_updates": 0, "assigned": 0, "errors": 0}
    sheets = []
    for s in list(o.mergo_sheets or []):
        s = dict(s)
        s["synced_at"] = datetime.now(timezone.utc).isoformat()
        try:
            if s.get("managed"):  # made by the CRM in the connected Google account: read it with that account
                from . import gmail, mergo_google
                try:
                    data = mergo_google.read_csv(db, o.tenant_id, s)
                except gmail.GmailError as e:
                    raise SheetError(str(e)) from e
            else:
                from . import mergo_google
                data = (mergo_google.read_url(db, o.tenant_id, s["url"]) if fetch is fetch_csv else None) \
                    or fetch(s["url"])
            path = store_upload(o.tenant_id, "mergo_sheet.csv", io.BytesIO(data))
            try:
                events, info = mergo.parse_report_detailed(path)
            except ValueError:
                if not s.get("managed"):
                    raise
                events, info = [], {}
            finally:
                path.unlink(missing_ok=True)
            if info.get("format") != "mergo_sheet":
                if s.get("managed"):  # not sent yet: nothing to read, not a problem
                    s.update(error=None, waiting=True)
                    sheets.append(s)
                    continue
                raise SheetError("No \"Merge status\" column yet. Send the campaign with Mergo first; "
                                 "Mergo adds that column to the sheet.")
            s["waiting"] = False
            stats = mergo.apply_events(db, o.tenant_id, events, source="mergo_sheet")
            s.update(error=None, counts=info.get("merge_status_counts", {}))
            total["sheets"] += 1
            total["applied"] += stats["applied"]  # new events only (already-seen ones are de-duplicated)
            total["status_updates"] += stats["status_updates"]
        except (SheetError, ValueError) as e:
            db.rollback()
            s["error"] = str(e)
            total["errors"] += 1
        sheets.append(s)
    o = db.get(Outreach, o.id)
    o.mergo_sheets = sheets
    db.commit()
    res = engagement.assign_engaged(db, o.tenant_id)
    engagement.notify(res["batch_ids"])
    total["assigned"] = res["assigned"]
    return total


def sync_all(db: Session) -> int:
    n = 0
    for tid in db.scalars(select(Tenant.id).where(Tenant.is_active.is_(True))).all():
        for o in db.scalars(select(Outreach).where(Outreach.tenant_id == tid)).all():
            if o.mergo_sheets:
                sync_outreach(db, o)
                n += 1
    return n


def start_background_sync() -> threading.Event | None:
    """Poll linked Mergo sheets every MERGO_SYNC_MINUTES while the server runs."""
    minutes = get_settings().mergo_sync_minutes
    if minutes <= 0:
        return None
    from ..db import SessionLocal
    stop = threading.Event()

    def loop():
        while not stop.wait(60 if not _started.is_set() else minutes * 60):
            _started.set()
            try:
                with SessionLocal() as db:
                    sync_all(db)
            except Exception:  # never let the poller die
                log.exception("Mergo sheet sync failed")

    _started = threading.Event()
    threading.Thread(target=loop, name="mergo-sheet-sync", daemon=True).start()
    return stop
