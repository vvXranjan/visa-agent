"""Expert review: the human step between collection and filing.

An expert approves or rejects each document, then approves the whole file.
Only an approved file can move to READY_TO_FILE, and only a human can move it
there (enforced by the case state machine). Every decision is logged on the case.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timezone
from typing import Callable, Optional

from ..collection.checks import DocStatus
from ..collection.store import default_data_dir
from ..orchestrator.case import Case, State

log = logging.getLogger("visa_agent.expert")


class ReviewError(ValueError):
    pass


# ---------- auth ----------

def expert_token() -> str:
    """VISA_AGENT_EXPERT_TOKEN, or a development token saved in data/expert.token."""
    from ..db import require_secret
    env = require_secret("VISA_AGENT_EXPERT_TOKEN", "It is the access code for the expert desk.")
    if env:
        return env
    path = default_data_dir() / "expert.token"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_urlsafe(24))
        try:
            path.chmod(0o600)
        except OSError:
            pass
        log.warning("VISA_AGENT_EXPERT_TOKEN not set: development token written to %s", path)
    return path.read_text().strip()


def session_cookie_value(token: str) -> str:
    """Cookie holds a hash of the token, not the token itself."""
    return hashlib.sha256(("va-expert:" + token).encode()).hexdigest()


def check_cookie(value: Optional[str]) -> bool:
    return bool(value) and hmac.compare_digest(value.encode(), session_cookie_value(expert_token()).encode())


def check_token(token: str) -> bool:
    return hmac.compare_digest(token.strip().encode(), expert_token().encode())


# ---------- views ----------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def case_summary(s) -> dict:
    c = s.collection
    items = [i for i in c["items"] if not i.get("prepared_by_us")]
    return {
        "user_id": s.user_id,
        "case_id": c["case"]["id"],
        "state": c["case"]["state"],
        "destinations": [a["destination"] for a in (s.last_result or {}).get("authorisations", [])],
        "verdict": (s.last_result or {}).get("verdict"),
        "depart": s.data.get("depart"),
        "docs_total": len(items),
        "docs_in": sum(1 for i in items if i["status"] != DocStatus.PENDING.value),
        "docs_approved": sum(1 for i in items if (i.get("expert") or {}).get("decision") == "approved"),
        "issues": sum(1 for i in items if i["status"] in (DocStatus.WARN.value, DocStatus.PROBLEM.value)),
        "updated_at": s.updated_at,
        "demo": s.user_id.startswith("demo-"),
    }


def case_detail(s) -> dict:
    from ..journey.customer import NEXT_STATUSES, needs_appointment
    out = case_summary(s)
    out.update({
        "trip": s.data,
        "result": s.last_result,
        "items": [{k: v for k, v in i.items() if k != "file"} | {"has_file": bool(i.get("file")),
                                                                 "filename": (i.get("file") or {}).get("filename")}
                  for i in s.collection["items"]],
        "history": s.collection["case"]["history"],
        "rule_versions": s.collection["case"]["rule_versions"],
        "pack": {k: v for k, v in (s.collection.get("pack") or {}).items() if k != "file"} or None,
        "appointment_pref": s.collection.get("appointment_pref"),
        "appointment": s.collection.get("appointment"),
        "reference": s.collection.get("reference"),
        "next_statuses": NEXT_STATUSES.get(s.collection["case"]["state"], []),
        "needs_appointment": needs_appointment(s),
        "consistency": s.collection.get("consistency", []),
        "tracking_reports": s.collection.get("tracking_reports", [])[-10:],
    })
    return out


# ---------- actions ----------

def _item(s, doc_id: str) -> dict:
    for i in s.collection["items"]:
        if i["id"] == doc_id:
            return i
    raise ReviewError(f"no document '{doc_id}' on this case")


def _case(s) -> Case:
    return Case.model_validate(s.collection["case"])


def _save_case(s, case: Case) -> None:
    s.collection["case"] = case.model_dump(mode="json")


def decide_document(s, doc_id: str, decision: str, expert: str, note: str = "",
                    notify: Optional[Callable[[str], None]] = None) -> None:
    if not s.collection:
        raise ReviewError("this customer has no documents yet")
    if decision not in ("approved", "rejected"):
        raise ReviewError("decision must be 'approved' or 'rejected'")
    if not expert.strip():
        raise ReviewError("expert name is required")
    item = _item(s, doc_id)
    if item.get("prepared_by_us"):
        raise ReviewError("this document is prepared by us; review it in the forms step")
    if item["status"] == DocStatus.PENDING.value:
        raise ReviewError("the customer has not sent this document yet")
    if decision == "rejected" and not note.strip():
        raise ReviewError("tell the customer what to fix: a note is required when rejecting")

    item["expert"] = {"decision": decision, "by": expert.strip(), "note": note.strip(), "at": _now()}
    case = _case(s)
    if decision == "rejected":
        item["status"] = DocStatus.PROBLEM.value
        item["messages"] = [f"Our expert: {note.strip()}"]
        if case.state == State.IN_REVIEW:
            case.move(State.COLLECTING, f"human:{expert.strip()}", note=f"Sent back: {item['label']}")
            _save_case(s, case)
        s.collection["current"] = doc_id
        s.step = "collecting"
        msg = f"Our visa expert checked your *{item['label']}*. Please send it again.\n- {note.strip()}"
        s.outbox.append(msg)
        if notify:
            notify(msg)
    else:
        if item["status"] in (DocStatus.WARN.value, DocStatus.RECEIVED.value) and note.strip():
            item["messages"] = item.get("messages", []) + [f"Expert note: {note.strip()}"]


def approve_file(s, expert: str, note: str = "", notify: Optional[Callable[[str], None]] = None) -> None:
    if not s.collection:
        raise ReviewError("this customer has no documents yet")
    if not expert.strip():
        raise ReviewError("expert name is required")
    case = _case(s)
    if case.state != State.IN_REVIEW:
        raise ReviewError(f"the file is '{case.state.value}', not in review")
    missing = [i["label"] for i in s.collection["items"]
               if not i.get("prepared_by_us") and (i.get("expert") or {}).get("decision") != "approved"]
    if missing:
        raise ReviewError("approve every document first. Still open: " + "; ".join(missing))
    case.move(State.READY_TO_FILE, f"human:{expert.strip()}", note=note.strip() or "File approved")
    _save_case(s, case)
    from ..journey.customer import after_approval_message
    msg = (f"Good news: our visa expert {expert.strip()} approved your full file.\n\n" + after_approval_message(s))
    s.outbox.append(msg)
    if notify:
        notify(msg)


def pop_outbox(s) -> list[str]:
    out, s.outbox = list(s.outbox), []
    return out
