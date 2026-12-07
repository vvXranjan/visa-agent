"""Encrypted document storage.

Every file is encrypted with Fernet (AES-128-CBC + HMAC) before it touches disk.
Set VISA_AGENT_DATA_KEY to a key from `Fernet.generate_key()` in production and
keep it in a secrets manager, never next to the data.

Without the env var, a development key is created in the data folder and a
warning is logged. That is fine on a laptop, not on a server.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet

log = logging.getLogger("visa_agent.store")


def default_data_dir() -> Path:
    env = os.environ.get("VISA_AGENT_DATA_DIR")
    if env:
        return Path(env)
    from ..db import on_serverless
    if on_serverless():                      # the only writable place on Vercel; never used for real data
        return Path("/tmp/visa-agent")
    return Path(__file__).resolve().parents[3] / "data"


def make_document_store(root: Optional[Path] = None, key: Optional[bytes] = None) -> "DocumentStore":
    """Postgres when DATABASE_URL is set (Vercel), else encrypted files on disk."""
    from ..db import use_postgres
    if root is None and use_postgres():
        return PostgresDocumentStore(key=key)
    return DocumentStore(root, key)


class DocumentStore:
    def __init__(self, root: Optional[Path] = None, key: Optional[bytes] = None):
        self.root = root or default_data_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self.fernet = Fernet(key or self._key())

    def _key(self) -> bytes:
        from ..db import require_secret
        env = require_secret("VISA_AGENT_DATA_KEY", "It encrypts every document and session.")
        return env.encode() if env else self._dev_key()

    def _dev_key(self) -> bytes:
        path = self.root / "dev.key"
        if not path.exists():
            path.write_bytes(Fernet.generate_key())
            try:
                path.chmod(0o600)
            except OSError:
                pass
            log.warning("VISA_AGENT_DATA_KEY not set: created a development key at %s. Do not use this in production.", path)
        return path.read_bytes().strip()

    @staticmethod
    def _safe(part: str) -> str:
        return re.sub(r"[^A-Za-z0-9_-]", "_", part)[:64]

    def put(self, case_id: str, doc_id: str, filename: str, data: bytes) -> dict:
        folder = self.root / "cases" / self._safe(case_id)
        folder.mkdir(parents=True, exist_ok=True)
        ext = Path(filename).suffix.lower()[:6]
        path = folder / f"{self._safe(doc_id)}{self._safe(ext) and ext}.enc"
        path.write_bytes(self.fernet.encrypt(data))
        return {"path": str(path.relative_to(self.root)), "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data), "filename": Path(filename).name}

    def get(self, relative_path: str) -> bytes:
        return self.fernet.decrypt((self.root / relative_path).read_bytes())

    def delete_case(self, case_id: str) -> int:
        """Remove all files of a case (DPDP: delete after the case closes)."""
        folder = self.root / "cases" / self._safe(case_id)
        n = 0
        if folder.exists():
            for f in folder.iterdir():
                f.unlink()
                n += 1
            folder.rmdir()
        return n


class PostgresDocumentStore(DocumentStore):
    """Same interface, files kept (encrypted) in the `documents` table.

    A pilot keeps a few hundred MB at most, which suits Postgres. For more, swap
    in object storage behind the same three methods.
    """

    def __init__(self, key: Optional[bytes] = None):
        self.root = default_data_dir()
        self.fernet = Fernet(key or self._key())

    def put(self, case_id: str, doc_id: str, filename: str, data: bytes) -> dict:
        from ..db import Postgres
        ext = Path(filename).suffix.lower()[:6]
        rel = f"cases/{self._safe(case_id)}/{self._safe(doc_id)}{self._safe(ext) and ext}.enc"
        Postgres.execute("INSERT INTO documents(path, case_id, blob) VALUES (%s, %s, %s) "
                         "ON CONFLICT(path) DO UPDATE SET blob = excluded.blob, created_at = now()",
                         (rel, self._safe(case_id), self.fernet.encrypt(data)))
        return {"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "filename": Path(filename).name}

    def get(self, relative_path: str) -> bytes:
        from ..db import Postgres
        row = Postgres.execute("SELECT blob FROM documents WHERE path = %s", (relative_path,)).fetchone()
        if not row:
            raise FileNotFoundError(relative_path)
        return self.fernet.decrypt(bytes(row[0]))

    def delete_case(self, case_id: str) -> int:
        from ..db import Postgres
        return Postgres.execute("DELETE FROM documents WHERE case_id = %s", (self._safe(case_id),)).rowcount
