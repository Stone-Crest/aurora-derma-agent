"""SQLite storage: appointments, chat sessions and OTP codes. Every write that must be atomic uses transaction()."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from . import config


def get_conn(db_path=None):
    path = str(db_path or config.DB_PATH)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None -> we control transactions ourselves with BEGIN IMMEDIATE
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def transaction(db_path=None):
    """BEGIN IMMEDIATE takes the write lock up front, so 'check the slot is free' and
    'insert the booking' happen as one atomic step even when two chats book at once."""
    if isinstance(db_path, sqlite3.Connection):
        yield db_path
        return
    conn = get_conn(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_db(db_path=None):
    with closing(get_conn(db_path)) as conn:
        conn.executescript("""
            PRAGMA journal_mode=WAL;

            CREATE TABLE IF NOT EXISTS appointments (
                id           TEXT PRIMARY KEY,
                doctor_id    TEXT NOT NULL,
                date         TEXT NOT NULL,
                start_time   TEXT NOT NULL,
                end_time     TEXT NOT NULL,
                patient_name TEXT NOT NULL,
                phone        TEXT NOT NULL,
                visit_type   TEXT NOT NULL,
                reason_brief TEXT NOT NULL,
                status       TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled')),
                created_at   TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_booking_per_slot
                ON appointments (doctor_id, date, start_time) WHERE status = 'booked';

            CREATE TABLE IF NOT EXISTS sessions (
                id             TEXT PRIMARY KEY,
                verified_phone TEXT,
                verified_until INTEGER NOT NULL DEFAULT 0,
                pending_phone  TEXT,
                history_json   TEXT NOT NULL DEFAULT '[]',
                created_at     INTEGER NOT NULL,
                last_seen      INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sessions_last_seen ON sessions (last_seen);

            CREATE TABLE IF NOT EXISTS otp_codes (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                phone      TEXT NOT NULL,
                code_hash  TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                attempts   INTEGER NOT NULL DEFAULT 0,
                used       INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                ip         TEXT,
                session_id TEXT
            );
            CREATE INDEX IF NOT EXISTS otp_phone_time ON otp_codes (phone, created_at);
        """)
        if "flow" not in {r["name"] for r in conn.execute("PRAGMA table_info(sessions)")}:
            conn.execute("ALTER TABLE sessions ADD COLUMN flow TEXT NOT NULL DEFAULT '{}'")
