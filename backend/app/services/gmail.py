"""Gmail API integration (OAuth 2.0) for the company mailbox.

* Connect: admin signs in with Google (scopes: send + read-only). The refresh token is stored encrypted.
* Send: users.messages.send -> Gmail message id + thread id are kept on the tracked email.
* Watch: users.watch publishes mailbox changes to a Google Pub/Sub topic; the CRM reacts to a push
  (public address) or pulls the subscription (works on localhost) and then reads the mailbox history.
* Sync: users.history.list from the stored historyId (every GMAIL_SYNC_MINUTES as a safety net, and right after
  a Pub/Sub notification) -> replies and bounces are matched to tracked emails (services/email_tracking.py).

All Google calls go through _google() so tests can replace it; nothing here is mocked in production.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import GmailConnection

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
PUBSUB = "https://pubsub.googleapis.com/v1"
SCOPES = ["https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/gmail.readonly",
          "openid", "email",
          # Employees' lead Google Sheets: access ONLY to the files this CRM creates (not the rest of Drive)
          "https://www.googleapis.com/auth/drive.file",
          # One-click Mergo: the CRM creates the Gmail draft (message + brochure) that Mergo sends
          "https://www.googleapis.com/auth/gmail.compose"]
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
PUBSUB_SCOPE = "https://www.googleapis.com/auth/pubsub"
_tokens: dict[int, tuple[str, float]] = {}  # tenant -> (access token, expiry) in memory only


class GmailError(RuntimeError):
    pass


# --------------------------------------------------------------------------- token encryption
def _fernet() -> Fernet:
    s = get_settings()
    key = s.token_encryption_key.strip()
    if not key:
        key = base64.urlsafe_b64encode(hashlib.sha256(("gmail-token:" + s.secret_key).encode()).digest()).decode()
    return Fernet(key.encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as e:
        raise GmailError("Stored Gmail token cannot be decrypted (encryption key changed?). Reconnect Gmail.") from e


# --------------------------------------------------------------------------- HTTP (single seam for tests)
def _google(method: str, url: str, token: str | None = None, **kw) -> httpx.Response:
    headers = kw.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.request(method, url, headers=headers, timeout=60, **kw)


# --------------------------------------------------------------------------- OAuth
def scopes() -> list[str]:
    return SCOPES + ([PUBSUB_SCOPE] if get_settings().gmail_pubsub_subscription else [])


def auth_url(tenant_id: int, user_id: int) -> str:
    s = get_settings()
    if not s.gmail_configured:
        raise GmailError("GMAIL_CLIENT_ID / GMAIL_CLIENT_SECRET are not set (see docs/GMAIL_SETUP.md)")
    state = jwt.encode({"t": tenant_id, "u": user_id, "p": "gmail", "exp": int(time.time()) + 900},
                       s.secret_key, algorithm="HS256")
    return AUTH_URL + "?" + urlencode({
        "client_id": s.gmail_client_id, "redirect_uri": s.gmail_redirect_uri, "response_type": "code",
        "scope": " ".join(scopes()), "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
        "state": state})


def read_state(state: str) -> dict:
    try:
        d = jwt.decode(state, get_settings().secret_key, algorithms=["HS256"])
    except jwt.PyJWTError as e:
        raise GmailError("The Google sign-in link expired or is invalid. Start again from Settings.") from e
    if d.get("p") != "gmail":
        raise GmailError("Invalid sign-in state")
    return d


def exchange_code(db: Session, tenant_id: int, user_id: int, code: str) -> GmailConnection:
    s = get_settings()
    r = _google("POST", TOKEN_URL, data={"code": code, "client_id": s.gmail_client_id,
                                         "client_secret": s.gmail_client_secret,
                                         "redirect_uri": s.gmail_redirect_uri, "grant_type": "authorization_code"})
    if r.status_code != 200:
        raise GmailError(f"Google refused the sign-in ({r.status_code}): {r.text[:200]}")
    tok = r.json()
    if not tok.get("refresh_token"):
        raise GmailError("Google did not return a refresh token. Remove the app's access at "
                         "myaccount.google.com/permissions and connect again.")
    access = tok["access_token"]
    prof = _google("GET", f"{API}/profile", access)
    if prof.status_code != 200:
        raise GmailError(f"Could not read the Gmail profile ({prof.status_code})")
    email = prof.json()["emailAddress"].lower()
    conn = db.scalar(select(GmailConnection).where(GmailConnection.tenant_id == tenant_id))
    if conn is None:
        conn = GmailConnection(tenant_id=tenant_id, email=email, refresh_token_enc="")
        db.add(conn)
    conn.email, conn.refresh_token_enc = email, encrypt(tok["refresh_token"])
    conn.scopes, conn.status, conn.last_error = tok.get("scope", ""), "connected", None
    conn.history_id = str(prof.json().get("historyId") or "") or None  # start reading the mailbox from now
    conn.connected_by, conn.connected_at = user_id, datetime.now(timezone.utc)
    db.commit()
    _tokens[tenant_id] = (access, time.time() + int(tok.get("expires_in", 3600)))
    return conn


def connection(db: Session, tenant_id: int) -> GmailConnection | None:
    c = db.scalar(select(GmailConnection).where(GmailConnection.tenant_id == tenant_id))
    return c if c and c.status != "disconnected" else None


def access_token(db: Session, conn: GmailConnection) -> str:
    cached = _tokens.get(conn.tenant_id)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    s = get_settings()
    r = _google("POST", TOKEN_URL, data={"client_id": s.gmail_client_id, "client_secret": s.gmail_client_secret,
                                         "refresh_token": decrypt(conn.refresh_token_enc),
                                         "grant_type": "refresh_token"})
    if r.status_code != 200:
        conn.status, conn.last_error = "error", f"Google token refresh failed ({r.status_code}). Reconnect Gmail."
        db.commit()
        raise GmailError(conn.last_error)
    tok = r.json()
    _tokens[conn.tenant_id] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)))
    return tok["access_token"]


def disconnect(db: Session, conn: GmailConnection) -> None:
    try:  # revoke at Google too (best effort)
        _google("POST", "https://oauth2.googleapis.com/revoke", data={"token": decrypt(conn.refresh_token_enc)})
    except Exception:  # noqa: BLE001
        pass
    conn.status, conn.refresh_token_enc, conn.watch_expires_at = "disconnected", "", None
    _tokens.pop(conn.tenant_id, None)
    db.commit()


# --------------------------------------------------------------------------- Gmail API calls
def call(db: Session, conn: GmailConnection, method: str, url: str, what: str = "Google API", **kw) -> dict:
    """Authorised call to any Google API with the connected account (Gmail, Sheets, Drive)."""
    r = _google(method, url, access_token(db, conn), **kw)
    if r.status_code == 401:  # token revoked / expired early -> refresh once
        _tokens.pop(conn.tenant_id, None)
        r = _google(method, url, access_token(db, conn), **kw)
    if r.status_code >= 400:
        raise GmailError(f"{what} {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


def has_scope(conn: GmailConnection | None, scope: str) -> bool:
    return bool(conn) and scope in (conn.scopes or "").split()


def _api(db: Session, conn: GmailConnection, method: str, path: str, **kw) -> dict:
    return call(db, conn, method, f"{API}{path}", "Gmail API", **kw)


def send_raw(db: Session, conn: GmailConnection, raw: bytes) -> dict:
    """Returns {"id": gmail message id, "threadId": ...}. Acceptance by Gmail is NOT proof of delivery."""
    return _api(db, conn, "POST", "/messages/send", json={"raw": base64.urlsafe_b64encode(raw).decode()})


def watch(db: Session, conn: GmailConnection) -> dict | None:
    topic = get_settings().gmail_pubsub_topic
    if not topic:
        return None
    res = _api(db, conn, "POST", "/watch", json={"topicName": topic, "labelIds": ["INBOX"],
                                                 "labelFilterBehavior": "include"})
    conn.watch_expires_at = datetime.fromtimestamp(int(res["expiration"]) / 1000, tz=timezone.utc)
    if not conn.history_id:
        conn.history_id = str(res.get("historyId"))
    db.commit()
    return res


def watch_due(conn: GmailConnection) -> bool:
    """Gmail watches expire after 7 days; renew once a day."""
    exp = conn.watch_expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return bool(get_settings().gmail_pubsub_topic) and (exp is None or exp - datetime.now(timezone.utc) < timedelta(days=6))


def history(db: Session, conn: GmailConnection, start: str) -> tuple[list[str], str | None]:
    """New message ids added to the mailbox since history id `start` (all pages) and the latest history id."""
    ids, page, latest = [], None, None
    while True:
        params = {"startHistoryId": start, "historyTypes": "messageAdded"}
        if page:
            params["pageToken"] = page
        res = _api(db, conn, "GET", "/history", params=params)
        latest = res.get("historyId") or latest
        for h in res.get("history", []):
            for m in h.get("messagesAdded", []):
                ids.append(m["message"]["id"])
        page = res.get("nextPageToken")
        if not page:
            return list(dict.fromkeys(ids)), latest


def recent_message_ids(db: Session, conn: GmailConnection, days: int = 3) -> list[str]:
    """Fallback when the history cursor is too old (Gmail keeps about a week of history)."""
    ids, page = [], None
    while True:
        params = {"q": f"newer_than:{days}d -in:sent", "maxResults": 500}
        if page:
            params["pageToken"] = page
        res = _api(db, conn, "GET", "/messages", params=params)
        ids += [m["id"] for m in res.get("messages", [])]
        page = res.get("nextPageToken")
        if not page:
            return ids


def get_message(db: Session, conn: GmailConnection, mid: str) -> dict:
    return _api(db, conn, "GET", f"/messages/{mid}", params={"format": "full"})


def profile(db: Session, conn: GmailConnection) -> dict:
    return _api(db, conn, "GET", "/profile")


def pull_notifications(db: Session, conn: GmailConnection) -> int:
    """Pull (and acknowledge) Pub/Sub notifications. Returns how many arrived (each means 'mailbox changed')."""
    sub = get_settings().gmail_pubsub_subscription
    if not sub:
        return 0
    tok = access_token(db, conn)
    r = _google("POST", f"{PUBSUB}/{sub}:pull", tok, json={"maxMessages": 100})
    if r.status_code >= 400:
        raise GmailError(f"Pub/Sub pull {r.status_code}: {r.text[:200]}")
    msgs = r.json().get("receivedMessages", [])
    if msgs:
        _google("POST", f"{PUBSUB}/{sub}:acknowledge", tok, json={"ackIds": [m["ackId"] for m in msgs]})
    return len(msgs)


def decode_push(body: dict) -> dict:
    """Pub/Sub push body -> {"emailAddress", "historyId"}."""
    data = (body.get("message") or {}).get("data") or ""
    try:
        return json.loads(base64.b64decode(data + "=" * (-len(data) % 4)).decode())
    except (ValueError, UnicodeDecodeError):
        return {}
