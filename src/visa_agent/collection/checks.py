"""Shared result types for document checks."""
from __future__ import annotations

import re
import unicodedata
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class DocStatus(str, Enum):
    PENDING = "pending"        # not received yet
    RECEIVED = "received"      # stored; an expert will check it (no automatic check exists)
    OK = "ok"                  # automatic checks passed
    WARN = "warn"              # usable, but something needs attention
    PROBLEM = "problem"        # must be fixed or replaced


class CheckResult(BaseModel):
    status: DocStatus
    messages: list[str] = Field(default_factory=list)
    fields: dict[str, Any] = Field(default_factory=dict)   # what we read from the document

    def worst(self, other: "CheckResult") -> "CheckResult":
        order = [DocStatus.OK, DocStatus.RECEIVED, DocStatus.WARN, DocStatus.PROBLEM]
        status = max(self.status, other.status, key=order.index)
        return CheckResult(status=status, messages=self.messages + other.messages,
                           fields={**self.fields, **other.fields})


def _norm_name(name: str) -> list[str]:
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"\b(mr|mrs|ms|miss|dr|shri|smt|kumari)\b\.?", " ", name.lower())
    return sorted(w for w in re.split(r"[^a-z]+", name) if len(w) > 1)


def names_match(a: str, b: str) -> bool:
    """True when two names have the same words, in any order (MRZ is 'SURNAME GIVEN')."""
    wa, wb = _norm_name(a), _norm_name(b)
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    # allow a missing middle name on one side
    small, big = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    return len(small) >= 2 and all(w in big for w in small)
