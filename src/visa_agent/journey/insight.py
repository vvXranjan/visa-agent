"""Where is my visa, what is holding it up, and when will I get it.

One pure function over the case: the state machine (case history), the documents, the appointment,
the customer's pasted status messages, and the visa plan (dates and processing times come from the
rules files, never from here). Deterministic and testable; no model and no network.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

STAGES = [
    ("documents", "Documents", ["collecting"]),
    ("expert", "Expert check", ["docs_complete", "in_review"]),
    ("filing", "Appointment and filing", ["ready_to_file", "slot_booked"]),
    ("consulate", "With the consulate", ["submitted", "biometrics_done", "more_info_requested"]),
    ("decision", "Decision", ["approved", "refused"]),
    ("passport", "Visa in hand", ["delivered", "closed"]),
]
DECIDED = {"approved", "refused", "delivered", "closed"}
WAITING_FOR_VISA = ("embassy_visa", "e_visa", "eta")


def _d(x) -> Optional[date]:
    if not x:
        return None
    if isinstance(x, date) and not isinstance(x, datetime):
        return x
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(str(x)[:10])
        except ValueError:
            return None


def _dt(x) -> Optional[datetime]:
    """A timestamp as an aware UTC datetime, or None."""
    from datetime import timezone
    try:
        v = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def _fmt(d: Optional[date]) -> str:
    return f"{d:%d %b %Y}" if d else ""


def _main_visa(result: dict) -> Optional[dict]:
    """The visa the customer waits for: the embassy visa if there is one, else an e-visa."""
    auths = [a for a in (result or {}).get("authorisations", []) if a.get("kind") in WAITING_FOR_VISA]
    auths.sort(key=lambda a: 0 if a["kind"] == "embassy_visa" else 1)
    return auths[0] if auths else None


def _last_event(history: list, state: str) -> Optional[dict]:
    return next((e for e in reversed(history) if e.get("to_state") == state), None)


def insight(s, today: Optional[date] = None) -> dict:
    today = today or date.today()
    col = s.collection or {}
    case = col.get("case") or {}
    state = case.get("state", "collecting")
    history = case.get("history", [])
    trip = s.data or {}
    depart = _d(trip.get("depart"))
    visa = _main_visa(s.last_result or {})
    timeline = (visa or {}).get("timeline") or {}
    latest = _d(timeline.get("latest_submit"))
    reports = col.get("tracking_reports", [])
    last_report = reports[-1] if reports else None

    # ---- where it is
    at = next((i for i, (_, _, states) in enumerate(STAGES) if state in states), 0)
    was_refused = state == "refused" or any(e.get("to_state") == "refused" for e in history)

    def stage_state(i: int, key: str) -> str:
        if key == "passport" and was_refused:
            return "skipped"                       # a refused visa never reaches "visa in hand"
        if i < at or state in ("delivered", "closed"):
            return "done"
        return "now" if i == at else "next"
    stages = [{"key": k, "title": t, "state": stage_state(i, k)} for i, (k, t, _) in enumerate(STAGES)]
    submitted = _last_event(history, "submitted")
    submitted_on = _d(submitted["at"]) if submitted else None
    appointment = _d((col.get("appointment") or {}).get("date"))

    # ---- when
    eta = None
    typical = (visa or {}).get("processing_days_typical") or 0
    worst = max((visa or {}).get("processing_days_max") or 0, typical)
    if visa and state not in DECIDED and worst:    # no processing time on file: say nothing rather than guess
        if submitted_on:
            base, basis = submitted_on, f"after you submitted on {_fmt(submitted_on)}"
        elif appointment:
            base, basis = appointment, f"after your appointment on {_fmt(appointment)}"
        else:
            planned = _d(timeline.get("planned_submit")) or today
            base, basis = max(planned, today), f"if you submit by {_fmt(max(planned, today))}"
        frm, to = base + timedelta(days=typical), base + timedelta(days=worst)
        status = "unknown"
        if depart:
            status = "on_time" if to < depart else "tight" if frm < depart else "late"
        eta = {"from": frm.isoformat(), "to": to.isoformat(), "basis": basis, "depart": depart.isoformat() if depart else None,
               "status": status, "typical_days": typical, "max_days": worst}

    # ---- what is holding it up
    obstacles: list[dict] = []

    def add(severity, code, title, detail="", action=None):
        obstacles.append({"severity": severity, "code": code, "title": title, "detail": detail, "action": action})

    items = [i for i in col.get("items", []) if not i.get("prepared_by_us") and not i.get("later")]
    if state == "collecting":
        missing = [i["label"] for i in items if i.get("status") == "pending"]
        fix = [i["label"] for i in items if i.get("status") == "problem"]
        if fix:
            add("block", "docs_to_fix", f"{len(fix)} document{'s' if len(fix) > 1 else ''} to fix", ", ".join(fix), "docs")
        if missing:
            add("block", "docs_missing", f"{len(missing)} document{'s' if len(missing) > 1 else ''} still missing",
                ", ".join(missing[:4]) + (f" and {len(missing) - 4} more" if len(missing) > 4 else ""), "docs")
    for f in col.get("consistency", []):
        if f.get("severity") in ("block", "warn"):
            add("warn" if f["severity"] == "warn" else "block", "consistency", f.get("message", ""), "", "docs")

    needs_appt = bool(visa and visa.get("kind") == "embassy_visa")
    if state in ("ready_to_file", "collecting", "docs_complete", "in_review") and latest and visa:
        left = (latest - today).days
        if left < 0:
            add("block", "too_late", f"The last day to submit was {_fmt(latest)}",
                "This trip can't get the visa in time. Move the trip dates, then check again.", "trip")
        elif state == "ready_to_file" and needs_appt and not appointment:
            add("block" if left <= 7 else "warn", "no_appointment", "Appointment not booked yet",
                f"Book one on or before {_fmt(latest)} ({left} day{'s' if left != 1 else ''} left).", "appt")
    if state == "slot_booked" and appointment and latest and appointment > latest:
        add("warn", "late_appointment", f"Your appointment ({_fmt(appointment)}) is after the last safe day ({_fmt(latest)})",
            "Look for an earlier appointment, or move the trip.", "appt")
    if state == "more_info_requested":
        ev = _last_event(history, "more_info_requested")
        add("block", "more_info", "The consulate asked for more information",
            (ev or {}).get("note") or "See the message from our expert.", "docs")
    if state in ("submitted", "biometrics_done") and submitted_on and visa:
        waited = (today - submitted_on).days
        worst = visa.get("processing_days_max") or visa.get("processing_days_typical") or 0
        typical = visa.get("processing_days_typical") or 0
        if worst and waited > worst:
            add("warn", "overdue", f"Taking longer than usual: {waited} days since you submitted",
                f"It usually takes up to {worst} days. Check the official tracking page; if nothing has changed, "
                "our expert will contact the visa centre.", "track")
        elif typical and waited > typical:
            add("info", "slower", f"{waited} days since you submitted",
                f"Longer than the typical {typical} days, still within the usual {worst}.", "track")
    if eta and eta["status"] == "late":
        add("warn", "after_departure", f"The decision may come after your trip starts ({_fmt(depart)})",
            "Keep flights and hotels refundable, or move the trip.", "trip")
    if state == "refused":
        ev = _last_event(history, "refused")
        add("block", "refused", "The visa was refused", (ev or {}).get("note") or "Our expert will contact you about the options.", None)
    # A report counts only until our expert next moves the case: by then they have acted on it.
    last_move = _dt(history[-1].get("at")) if history else None
    reported_at = _dt((last_report or {}).get("at"))
    report_is_news = bool(last_report) and (not last_move or not reported_at or reported_at > last_move)
    if (report_is_news and last_report.get("stage") in ("more_info", "admin_processing")
            and state not in {"more_info_requested"} | DECIDED):
        add("warn", "reported_" + last_report["stage"], f"You reported: {last_report['label']}",
            "Our expert will confirm it and tell you what to send, if anything.", None)
    order = {"block": 0, "warn": 1, "info": 2}
    obstacles.sort(key=lambda o: order[o["severity"]])

    # ---- in one sentence
    NEXT = {
        "collecting": "Send the missing documents. Each one is checked as you upload it.",
        "docs_complete": "All documents are in. A visa expert checks the whole file next.",
        "in_review": "A visa expert is checking your whole file.",
        "ready_to_file": "Your file is approved. " + ("Book your visa centre appointment." if needs_appt else "We file your application next."),
        "slot_booked": f"Go to your appointment{' on ' + _fmt(appointment) if appointment else ''} with the printed pack and your passport.",
        "submitted": "The consulate has your application. Nothing to do unless they ask.",
        "biometrics_done": "Biometrics done. The consulate is deciding.",
        "more_info_requested": "Send what the consulate asked for. The decision waits until they have it.",
        "approved": "Approved. Collect your passport or download the e-visa, then check every detail.",
        "refused": "Our expert will call you about an appeal or a new application.",
        "delivered": "Your visa is in hand. Check the name, dates and number of entries before you fly.",
        "closed": "This case is closed.",
    }
    headline = {
        "collecting": "Collecting your documents", "docs_complete": "Documents complete", "in_review": "With our visa expert",
        "ready_to_file": "Ready to file", "slot_booked": "Appointment booked", "submitted": "With the consulate",
        "biometrics_done": "With the consulate", "more_info_requested": "Consulate needs more from you",
        "approved": "Visa approved", "refused": "Visa refused", "delivered": "Visa in hand", "closed": "Case closed",
    }.get(state, "In progress")

    tracking = []
    if visa:
        for t in visa.get("tracking", []):
            tracking.append({**t, "visa": visa.get("option_name", "")})
    return {
        "state": state, "headline": headline, "next": NEXT.get(state, ""), "stages": stages,
        "eta": eta, "obstacles": obstacles, "tracking": tracking, "reports": reports[-10:],
        "reference": col.get("reference"), "submitted_on": submitted_on.isoformat() if submitted_on else None,
        "visa": (visa or {}).get("option_name"), "needs_tracking": state in ("submitted", "biometrics_done", "more_info_requested", "slot_booked", "approved"),
    }
