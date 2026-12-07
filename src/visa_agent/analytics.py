"""Numbers for the expert desk Overview: funnel, workload, outcomes, speed.

Our approval rate is shown next to the public refusal rate for India from the
rules, so the team can see whether our files beat the average (the core promise).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from statistics import median
from typing import Optional

FUNNEL = [
    ("Planned a trip", lambda s, st: s.last_result is not None),
    ("Started documents", lambda s, st: s.collection is not None),
    ("Sent to expert", lambda s, st: _reached(s, "in_review")),
    ("File approved", lambda s, st: _reached(s, "ready_to_file")),
    ("Submitted", lambda s, st: _reached(s, "submitted")),
    ("Decision", lambda s, st: _reached(s, "approved") or _reached(s, "refused")),
]


def _states(s) -> list[str]:
    return [e["to_state"] for e in s.collection["case"]["history"]] if s.collection else []


def _reached(s, state: str) -> bool:
    return state in _states(s)


def _at(s, state: str) -> Optional[datetime]:
    for e in s.collection["case"]["history"] if s.collection else []:
        if e["to_state"] == state:
            return datetime.fromisoformat(e["at"].replace("Z", "+00:00"))
    return None


def overview(sessions, brain) -> dict:
    funnel = [{"stage": name, "count": sum(1 for s in sessions if test(s, None))} for name, test in FUNNEL]

    by_state = Counter(s.collection["case"]["state"] for s in sessions if s.collection)
    by_dest = Counter()
    for s in sessions:
        for a in (s.last_result or {}).get("authorisations", []):
            by_dest[a["apply_to"] if a["destination"] == "SCHENGEN" else a["destination"]] += 1

    # review speed: in_review -> ready_to_file, hours
    hours = []
    for s in sessions:
        a, b = _at(s, "in_review"), _at(s, "ready_to_file")
        if a and b:
            hours.append((b - a).total_seconds() / 3600)

    # outcomes per country vs public refusal rate
    outcome = defaultdict(lambda: {"approved": 0, "refused": 0})
    for s in sessions:
        if not s.collection:
            continue
        auths = [a for a in (s.last_result or {}).get("authorisations", []) if a["kind"] != "visa_free"]
        if not auths:
            continue
        country = auths[0]["apply_to"]
        if _reached(s, "approved"):
            outcome[country]["approved"] += 1
        elif _reached(s, "refused"):
            outcome[country]["refused"] += 1
    rows = []
    for country, o in sorted(outcome.items()):
        total = o["approved"] + o["refused"]
        corridor = brain.get("IN", country) if brain else None
        public = None
        if corridor and corridor.refusal_rate_pct:
            public = corridor.refusal_rate_pct.get(country, corridor.refusal_rate_pct.get("_all"))
        rows.append({"country": country, **o, "our_refusal_pct": round(100 * o["refused"] / total, 1) if total else None,
                     "public_refusal_pct": public})

    sent_back = sum(1 for s in sessions if s.collection for i in s.collection["items"]
                    if (i.get("expert") or {}).get("decision") == "rejected")
    return {
        "funnel": funnel,
        "by_state": dict(by_state),
        "destinations": [{"code": k, "count": v} for k, v in by_dest.most_common(8)],
        "review_hours_median": round(median(hours), 1) if hours else None,
        "reviews_done": len(hours),
        "documents_sent_back": sent_back,
        "outcomes": rows,
        "open_review": by_state.get("in_review", 0),
    }
