"""Data retention: delete closed cases after N days (DPDP storage limitation).

Run daily:  visa-agent purge --days 30
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

CLOSED = {"closed", "cancelled", "delivered", "refused"}


def purge(days: int = 30, chat=None, now: Optional[datetime] = None) -> int:
    if chat is None:
        from ..conversation.flow import DiscoveryChat
        from ..rules_brain.loader import RulesBrain
        chat = DiscoveryChat(RulesBrain.load())
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    n = 0
    for s in chat.store.all():
        if not s.collection or s.collection["case"]["state"] not in CLOSED:
            continue
        history = s.collection["case"]["history"]
        last = datetime.fromisoformat(history[-1]["at"].replace("Z", "+00:00")) if history else None
        if last and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last and last < cutoff:
            chat.erase(s)
            n += 1
    return n
