"""SQLite operational database: seeded from the dataset, plus application tables
(approval requests, write log) that make writes durable and idempotent."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from . import config

APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_requests (
  approval_request_id TEXT PRIMARY KEY,
  idempotency_key     TEXT NOT NULL UNIQUE,
  employee_id         TEXT NOT NULL,
  system_id           TEXT NOT NULL,
  access_request_id   TEXT,
  ticket_id           TEXT,
  justification       TEXT NOT NULL,
  requested_by        TEXT NOT NULL,
  thread_id           TEXT,
  required_approver_id TEXT NOT NULL,
  status              TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','executed')),
  decided_by          TEXT,
  decided_at          TEXT,
  created_at          TEXT NOT NULL,
  executed_at         TEXT
);
CREATE TABLE IF NOT EXISTS write_log (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  idempotency_key TEXT NOT NULL UNIQUE,
  tool            TEXT NOT NULL,
  request_id      TEXT,
  result_json     TEXT NOT NULL,
  created_at      TEXT NOT NULL
);
"""


def now_iso() -> str:
    """Pinned clock (see config.AS_OF) so replays are deterministic."""
    return f"{config.AS_OF}T12:00:00Z"


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or config.DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def reseed(path: Path | str | None = None, data_dir: Path | None = None) -> Path:
    """Drop and rebuild the database from schema.sql + seed.sql (+ app tables)."""
    p = Path(path or config.DB_PATH)
    for suffix in ("", "-wal", "-shm"):
        Path(str(p) + suffix).unlink(missing_ok=True)
    p.parent.mkdir(parents=True, exist_ok=True)
    d = Path(data_dir or config.DATA_DIR) / "database"
    conn = connect(p)
    conn.executescript((d / "schema.sql").read_text())
    conn.executescript((d / "seed.sql").read_text())
    conn.executescript(APP_SCHEMA)
    conn.commit()
    conn.close()
    return p


def ensure_app_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(APP_SCHEMA)
    conn.commit()


def next_id(conn: sqlite3.Connection, table: str, column: str, prefix: str) -> str:
    rows = conn.execute(f"SELECT {column} FROM {table} WHERE {column} LIKE ?", (prefix + "%",)).fetchall()
    nums = [int(r[0][len(prefix):]) for r in rows if r[0][len(prefix):].isdigit()]
    return f"{prefix}{(max(nums) + 1 if nums else 1):03d}"


def row_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None
