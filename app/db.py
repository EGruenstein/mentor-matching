import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

DB_PATH = os.environ.get("MATCH_DB", os.path.join(os.path.dirname(__file__), "..", "data.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS participants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL CHECK (role IN ('mentor','mentee')),
    email TEXT NOT NULL UNIQUE,
    code TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL,
    response_id TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS matches (
    mentee_id INTEGER PRIMARY KEY REFERENCES participants(id),
    mentor_id INTEGER NOT NULL REFERENCES participants(id),
    score REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS scores (
    mentee_id INTEGER NOT NULL,
    mentor_id INTEGER NOT NULL,
    score REAL NOT NULL,
    method TEXT NOT NULL,
    detail TEXT,
    PRIMARY KEY (mentee_id, mentor_id)
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    to_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_ts(ts):
    """ISO timestamp -> aware datetime. Accepts the trailing 'Z' that browsers and the survey write."""
    if not ts:
        return None
    d = datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    """Create tables, and add columns that older databases don't have yet."""
    with conn() as c:
        c.executescript(SCHEMA)
        if "response_id" not in {r["name"] for r in c.execute("PRAGMA table_info(participants)")}:
            c.execute("ALTER TABLE participants ADD COLUMN response_id TEXT")
        if "detail" not in {r["name"] for r in c.execute("PRAGMA table_info(scores)")}:
            c.execute("ALTER TABLE scores ADD COLUMN detail TEXT")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_participants_rid ON participants(response_id)")


def get_setting(key, default=None):
    with conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    with conn() as c:
        if value is None:
            c.execute("DELETE FROM settings WHERE key=?", (key,))
        else:
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def participants(role=None):
    """Imported survey respondents only (rows from the old in-app surveys have no response_id and are ignored)."""
    q, args = "SELECT * FROM participants WHERE response_id IS NOT NULL", ()
    if role:
        q, args = q + " AND role=?", (role,)
    with conn() as c:
        rows = c.execute(q + " ORDER BY id", args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["data"] = json.loads(d["data"])
        out.append(d)
    return out
