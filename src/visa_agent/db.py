"""Where data lives.

Two backends with the same behaviour:

- **Local** (laptop, Docker): files and SQLite under the data folder.
- **Postgres** (Vercel, any host with several machines): set DATABASE_URL
  (Neon's Vercel integration sets it for you). Sessions, encrypted documents,
  the slot board and the rules-watch snapshot all go in one database, because a
  serverless function has no disk that survives between requests.

Everything personal is encrypted with Fernet *before* it reaches either backend,
so the database only ever holds ciphertext for sessions and documents.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("visa_agent.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    user_id    TEXT PRIMARY KEY,
    blob       BYTEA NOT NULL,
    state      TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS sessions_state ON sessions(state);
CREATE TABLE IF NOT EXISTS documents (
    path       TEXT PRIMARY KEY,
    case_id    TEXT NOT NULL,
    blob       BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS documents_case ON documents(case_id);
CREATE TABLE IF NOT EXISTS kv (
    key        TEXT PRIMARY KEY,
    value      JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS seen_once (
    key        TEXT PRIMARY KEY,
    at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def database_url() -> str:
    """DATABASE_URL, or the names Vercel's Postgres integrations use."""
    for name in ("DATABASE_URL", "POSTGRES_URL", "NEON_DATABASE_URL"):
        v = os.environ.get(name, "").strip()
        if v:
            return v
    return ""


def use_postgres() -> bool:
    return bool(database_url())


def on_serverless() -> bool:
    """True on Vercel (or when forced), where the disk is temporary."""
    return bool(os.environ.get("VERCEL") or os.environ.get("VISA_AGENT_SERVERLESS"))


def require_secret(name: str, why: str) -> Optional[str]:
    """On a serverless host a missing secret cannot fall back to a file on disk:
    each instance would invent its own key and nobody could read anyone's data."""
    value = os.environ.get(name, "").strip()
    if not value and on_serverless():
        raise RuntimeError(f"{name} is not set. {why} Add it in the Vercel project settings (Environment Variables).")
    return value or None


class Postgres:
    """A small connection pool per process (Vercel runs several requests at once
    in one instance). Works with Neon's pooled URL (PgBouncer, transaction mode):
    server-side prepared statements are turned off.
    """

    _lock = threading.Lock()
    _pool = None
    _ready_for: Optional[str] = None

    @classmethod
    def pool(cls):
        url = database_url()
        with cls._lock:
            if cls._pool is None or cls._ready_for != url:
                from psycopg_pool import ConnectionPool
                if cls._pool is not None:
                    cls._pool.close()
                pool = ConnectionPool(url, min_size=1, max_size=int(os.environ.get("VISA_AGENT_DB_POOL", "5")),
                                      kwargs={"autocommit": True, "prepare_threshold": None, "connect_timeout": 10},
                                      check=ConnectionPool.check_connection, open=True, timeout=15)
                with pool.connection() as c:
                    c.execute(SCHEMA)
                cls._pool, cls._ready_for = pool, url
            return cls._pool

    @classmethod
    def execute(cls, sql: str, params: tuple = ()):
        """Run one statement. Returns a finished result: .fetchone(), .fetchall(), .rowcount."""
        with cls.pool().connection() as c:
            cur = c.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            return _Result(rows, cur.rowcount)

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            if cls._pool is not None:
                try:
                    cls._pool.close()
                except Exception:
                    log.debug("pool close failed", exc_info=True)
            cls._pool = None


class _Result:
    def __init__(self, rows, rowcount):
        self._rows, self.rowcount = rows, rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


# ---------- small JSON documents (slot board, rules-watch snapshot) ----------

class JsonDoc:
    """A named JSON value: a row in `kv` on Postgres, a file locally."""

    def __init__(self, name: str, path: Optional[Path] = None):
        self.name = name
        self.path = path
        if path is None and not use_postgres():
            from .collection.store import default_data_dir
            self.path = default_data_dir() / f"{name}.json"

    def load(self, default: Any = None) -> Any:
        if self.path is not None:
            return json.loads(self.path.read_text()) if self.path.exists() else default
        row = Postgres.execute("SELECT value FROM kv WHERE key = %s", (self.name,)).fetchone()
        return row[0] if row else default

    def save(self, value: Any) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(value, indent=2))
            return
        from psycopg.types.json import Jsonb
        Postgres.execute("INSERT INTO kv(key, value, updated_at) VALUES (%s, %s, now()) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = now()",
                         (self.name, Jsonb(value)))


_seen_local: set[str] = set()


def first_time(key: str) -> bool:
    """True the first time a key is seen (e.g. a WhatsApp message id), across all instances."""
    if not use_postgres():
        if key in _seen_local:
            return False
        _seen_local.add(key)
        return True
    cur = Postgres.execute("INSERT INTO seen_once(key) VALUES (%s) ON CONFLICT DO NOTHING", (key,))
    return cur.rowcount == 1


def backend_name() -> str:
    return "postgres" if use_postgres() else "local"
