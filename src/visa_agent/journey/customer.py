"""After the expert approves the file: appointment, submission and tracking.

The case state machine is the source of truth. Experts move the case (status
updates); customers tell us their city and the date they booked.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Callable, Optional

from ..appointments.board import SlotBoard, find_city, matches, wants
from ..conversation.parsers import COUNTRY_NAMES, parse_dates
from ..orchestrator.case import Case, State, TransitionError

STATUS_MESSAGES = {
    "submitted": "Your application is submitted{ref}. We'll track it and message you when anything changes.",
    "biometrics_done": "Your biometrics are done. The consulate is now deciding. We'll message you as soon as there's news.",
    "more_info_requested": "The consulate asked for more information:\n- {note}\nReply here or upload the document, and we'll send it on.",
    "approved": "Your visa is approved! We'll tell you when your passport or eVisa is ready.{note_line}",
    "refused": "We're sorry: the visa was refused.{note_line}\nOur expert will message you about your options, such as an appeal or a new application.",
    "delivered": "Your passport and visa are with you. Check the visa dates and name before you fly. Have a great trip!",
}
# What the expert can set from each state (subset of the case state machine).
NEXT_STATUSES = {
    "ready_to_file": ["submitted"],
    "slot_booked": ["submitted"],
    "submitted": ["biometrics_done", "more_info_requested", "approved", "refused"],
    "biometrics_done": ["more_info_requested", "approved", "refused"],
    "more_info_requested": ["submitted", "approved", "refused"],
    "approved": ["delivered"],
    "delivered": ["closed"],
    "refused": ["closed"],
}


def needs_appointment(s) -> bool:
    return any(a["kind"] == "embassy_visa" for a in (s.last_result or {}).get("authorisations", []))


def _country(s) -> str:
    a = next((a for a in (s.last_result or {}).get("authorisations", []) if a["kind"] == "embassy_visa"), {})
    return COUNTRY_NAMES.get(a.get("apply_to", ""), a.get("apply_to", ""))


def after_approval_message(s) -> str:
    if needs_appointment(s):
        return (f"Next: an appointment at the {_country(s)} visa centre to give your fingerprints and submit. "
                "Which city can you go to? For example: Delhi, Mumbai, Bengaluru, Chennai, Kolkata, Hyderabad.")
    return "Next: our team files your e-visa application. We'll message you when it's submitted."


def open_slots_text(s, board: SlotBoard) -> str:
    need = wants(s)
    if not need:
        return ""
    found = [r for r in board.all() if matches(r, need)]
    if not found:
        return (f"No open {COUNTRY_NAMES.get(need['country'], need['country'])} appointments in {need['city']} right now. "
                "Our team checks the official site through the day and will message you the moment one opens.")
    lines = [f"Open appointments in {need['city']}:"]
    for r in found[:5]:
        lines.append(f"- {date.fromisoformat(r['date']):%a %d %b %Y}" + (f" ({r['note']})" if r["note"] else ""))
    lines.append("Book one on the official visa centre website with your own account. Then reply: BOOKED and the date, for example BOOKED 12 Jan 2027.")
    return "\n".join(lines)


def handle_text(chat, s, text: str) -> list[str]:
    c = s.collection
    state = c["case"]["state"]
    low = text.strip().lower()
    board = SlotBoard()

    if state == "ready_to_file" and needs_appointment(s):
        if low.startswith("booked") or low.startswith("book "):
            ds = parse_dates(text, s.now())
            if not ds:
                return ["Please add the date, for example: BOOKED 12 Jan 2027."]
            when = ds[0]
            city = find_city(text) or (c.get("appointment_pref") or {}).get("city")
            case = Case.model_validate(c["case"])
            case.move(State.SLOT_BOOKED, "customer", note=f"{when:%d %b %Y}, {city or 'city not given'}")
            c["case"] = case.model_dump(mode="json")
            c["appointment"] = {"date": when.isoformat(), "city": city,
                                "told_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            return [f"Noted: appointment on {when:%A %d %B %Y}" + (f" in {city}" if city else "") + ".\n"
                    "Bring your original passport, old passports and the printed submission pack."]
        city = find_city(text)
        if city:
            c["appointment_pref"] = {"city": city}
            return [f"Got it: {city}.", open_slots_text(s, board)]
        if not c.get("appointment_pref"):
            return [after_approval_message(s)]
        return [open_slots_text(s, board)]
    return [status_text(s)]


def status_text(s) -> str:
    c = s.collection
    state = c["case"]["state"]
    words = {
        "ready_to_file": "Your file is approved and being prepared for filing.",
        "slot_booked": "Your appointment is booked" + (
            f" for {date.fromisoformat(c['appointment']['date']):%d %b %Y}" if c.get("appointment") else "") + ".",
        "submitted": "Your application is with the consulate.",
        "biometrics_done": "Biometrics done. The consulate is deciding.",
        "more_info_requested": "The consulate asked for more information. Please check the last message.",
        "approved": "Your visa is approved.",
        "refused": "Your visa was refused. Our expert will contact you.",
        "delivered": "Your passport and visa are with you.",
        "closed": "This case is closed.",
    }
    return words.get(state, "We're working on your file.")


# ---------- expert side ----------

class JourneyError(ValueError):
    pass


def set_status(s, status: str, expert: str, note: str = "", reference: str = "",
               notify: Optional[Callable[[str], None]] = None) -> None:
    if not expert.strip():
        raise JourneyError("expert name is required")
    c = s.collection
    state = c["case"]["state"]
    if status not in NEXT_STATUSES.get(state, []):
        raise JourneyError(f"can't go from '{state}' to '{status}'")
    if status in ("more_info_requested",) and not note.strip():
        raise JourneyError("say what the consulate asked for")
    case = Case.model_validate(c["case"])
    try:
        case.move(State(status), f"human:{expert.strip()}", note=" ".join(x for x in [reference.strip(), note.strip()] if x))
    except TransitionError as e:
        raise JourneyError(str(e)) from None
    c["case"] = case.model_dump(mode="json")
    if reference.strip():
        c["reference"] = reference.strip()
    if status == "more_info_requested":
        s.step = "collecting"
    template = STATUS_MESSAGES.get(status)
    if template:
        msg = template.format(ref=f" (reference {reference.strip()})" if reference.strip() else "",
                              note=note.strip(), note_line=f"\n{note.strip()}" if note.strip() else "")
        s.outbox.append(msg)
        if notify:
            notify(msg)


def notify_slot(chat, slot: dict, send: Optional[Callable[[str, str], None]] = None) -> int:
    """Tell every matching customer about a new slot. Returns how many were told."""
    n = 0
    for s in chat.store.all():
        need = wants(s)
        if need and matches(slot, need):
            msg = (f"An appointment just opened: {COUNTRY_NAMES.get(slot['country'], slot['country'])} visa centre, "
                   f"{slot['city']}, {date.fromisoformat(slot['date']):%a %d %b %Y}. Slots go fast. "
                   "Book it now on the official website with your own account, then reply BOOKED and the date.")
            s.outbox.append(msg)
            chat.store.save(s)
            if send and s.user_id.isdigit():
                send(s.user_id, msg)
            n += 1
    return n
