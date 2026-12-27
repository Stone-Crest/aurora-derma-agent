"""Server-side chat sessions. The server, not the browser, remembers the conversation and who is verified."""

import json
import re
import secrets
import sqlite3
from contextlib import closing, nullcontext
from dataclasses import dataclass, field

from . import config
from .clinic import now_ist
from .db import get_conn

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")


@dataclass
class Session:
    id: str
    verified_phone: str | None = None
    verified_until: int = 0
    pending_phone: str | None = None  # a code was sent to this number and is waiting to be typed
    flow: dict = field(default_factory=dict)
    history: list = field(default_factory=list)  # [{"role": "user"|"assistant", "content": str}]
    created_at: int = 0
    last_seen: int = 0
    ip: str | None = None  # for this request only, not saved

    def is_verified(self, now=None):
        ts = int((now or now_ist()).timestamp())
        return bool(self.verified_phone) and ts < self.verified_until


def cleanup_old(now=None, db_path=None):
    ts = int((now or now_ist()).timestamp())
    cutoff = ts - config.SESSION_TTL_HOURS * 3600
    with closing(get_conn(db_path)) as conn:
        conn.execute("DELETE FROM sessions WHERE last_seen <= ?", (cutoff,))
        conn.execute("DELETE FROM otp_codes WHERE created_at < ?", (cutoff,))


def create_session(now=None, db_path=None):
    ts = int((now or now_ist()).timestamp())
    session = Session(id=secrets.token_urlsafe(24), created_at=ts, last_seen=ts)
    with closing(get_conn(db_path)) as conn:
        conn.execute(
            "INSERT INTO sessions (id, created_at, last_seen) VALUES (?, ?, ?)", (session.id, ts, ts)
        )
    cleanup_old(now, db_path)
    return session


def load_session(session_id, db_path=None, now=None):
    if not session_id or not SESSION_ID_RE.match(str(session_id)):
        return None
    with closing(get_conn(db_path)) as conn:
        cutoff = int((now or now_ist()).timestamp()) - config.SESSION_TTL_HOURS * 3600
        conn.execute("DELETE FROM sessions WHERE id=? AND last_seen<=?", (session_id, cutoff))
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        return None
    try:
        history = json.loads(row["history_json"])
    except json.JSONDecodeError:
        history = []
    return Session(
        flow=json.loads(row["flow"]),
        id=row["id"],
        verified_phone=row["verified_phone"],
        verified_until=row["verified_until"],
        pending_phone=row["pending_phone"],
        history=history,
        created_at=row["created_at"],
        last_seen=row["last_seen"],
    )


def save_session(session, now=None, db_path=None):
    ts = int((now or now_ist()).timestamp())
    session.history = session.history[-config.STORED_HISTORY_MESSAGES :]
    session.last_seen = ts
    with (
        nullcontext(db_path) if isinstance(db_path, sqlite3.Connection) else closing(get_conn(db_path))
    ) as conn:
        conn.execute(
            "UPDATE sessions SET flow = ?,  verified_phone = ?, verified_until = ?, pending_phone = ?, "
            "history_json = ?, last_seen = ? WHERE id = ?",
            (
                json.dumps(session.flow),
                session.verified_phone,
                session.verified_until,
                session.pending_phone,
                json.dumps(session.history, ensure_ascii=False),
                ts,
                session.id,
            ),
        )


def delete_session(session_id, db_path=None):
    with closing(get_conn(db_path)) as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
