"""Data retention (DPDP storage limitation). Run daily:  visa-agent purge --days 30

- Closed cases (closed, cancelled, delivered, refused): deleted N days after the last change.
- Trips that never became a case (the customer answered the trip questions and left): deleted N days
  after the last visit. They hold the trip and passport dates, which we have no reason to keep.
- Demo trips: deleted after a day, whatever their state (sample files only).
Open cases are kept: the customer is still waiting for a visa.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

CLOSED = {"closed", "cancelled", "delivered", "refused"}


def _when(stamp: Optional[str]) -> Optional[datetime]:
    if not stamp:
        return None
    try:
        v = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def purge(days: int = 30, chat=None, now: Optional[datetime] = None) -> int:
    if chat is None:
        from ..conversation.flow import DiscoveryChat
        from ..rules_brain.loader import RulesBrain
        chat = DiscoveryChat(RulesBrain.load())
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    n = 0
    demo_cutoff = now - timedelta(days=1)
    for s in chat.store.all():
        if s.user_id.startswith("demo-"):
            # Public demo trips hold only sample files; keep them a day, whatever their state.
            seen = datetime.fromisoformat((s.updated_at or now.isoformat()).replace("Z", "+00:00"))
            if seen.tzinfo is None:
                seen = seen.replace(tzinfo=timezone.utc)
            if seen < demo_cutoff:
                chat.erase(s)
                n += 1
            continue
        if not s.collection:
            seen = _when(s.updated_at)
            if seen and seen < cutoff:
                chat.erase(s)
                n += 1
            continue
        if s.collection["case"]["state"] not in CLOSED:
            continue
        history = s.collection["case"]["history"]
        last = datetime.fromisoformat(history[-1]["at"].replace("Z", "+00:00")) if history else None
        if last and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last and last < cutoff:
            chat.erase(s)
            n += 1
    return n
