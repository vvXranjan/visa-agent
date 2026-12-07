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
    return Path(env) if env else Path(__file__).resolve().parents[3] / "data"


class DocumentStore:
    def __init__(self, root: Optional[Path] = None, key: Optional[bytes] = None):
        self.root = root or default_data_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        key = key or os.environ.get("VISA_AGENT_DATA_KEY", "").encode() or self._dev_key()
        self.fernet = Fernet(key)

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
