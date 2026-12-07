"""Reminders: run once an hour or once a day (visa-agent tick).

Every reminder has a key and is sent once (or once per window), so running the
job twice never spams anyone. Messages go to the customer's outbox (web page)
and to WhatsApp for WhatsApp customers.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Callable, Optional

from ..appointments.board import wants
from .customer import needs_appointment

IDLE_DAYS = 2           # customer silent this long while we wait on them
NUDGE_EVERY_DAYS = 3    # repeat a nudge at most this often
DEADLINE_WARN_DAYS = 7  # warn when the last day to submit is this close


def _days_since(iso: Optional[str], today: date) -> Optional[int]:
    if not iso:
        return None
    return (today - datetime.fromisoformat(iso.replace("Z", "+00:00")).date()).days


def _latest_submit(s) -> Optional[date]:
    days = [a["timeline"].get("latest_submit") for a in (s.last_result or {}).get("authorisations", [])
            if a["kind"] != "visa_free" and a["timeline"].get("latest_submit")]
    return min(date.fromisoformat(d) for d in days) if days else None


def due(s, today: date) -> list[tuple[str, str]]:
    """(key, message) pairs that should go out now."""
    c = s.collection
    if not c:
        return []
    state = c["case"]["state"]
    sent = set(c.get("reminders", []))
    idle = _days_since(c.get("last_customer_at") or c["case"]["history"][-1]["at"], today)
    window = today.toordinal() // NUDGE_EVERY_DAYS
    out: list[tuple[str, str]] = []

    def add(key: str, msg: str) -> None:
        if key not in sent:
            out.append((key, msg))

    if state == "collecting" and idle is not None and idle >= IDLE_DAYS:
        left = [i for i in c["items"] if i["status"] == "pending" and not i.get("prepared_by_us")]
        fix = [i for i in c["items"] if i["status"] == "problem"]
        if left or fix:
            names = ", ".join(i["label"] for i in (fix + left)[:3])
            more = f" and {len(fix + left) - 3} more" if len(fix + left) > 3 else ""
            add(f"docs:{window}", f"A quick reminder: we still need {names}{more} to finish your file. "
                                  "Send them here when you can, or type LIST to see what's left.")

    if state == "ready_to_file" and needs_appointment(s) and not c.get("appointment_pref") and idle is not None and idle >= IDLE_DAYS:
        add(f"city:{window}", "Which city can you go to for your visa appointment? Reply with the city, for example Mumbai, "
                              "and we'll alert you as soon as a slot opens there.")

    last = _latest_submit(s)
    if last and state in ("collecting", "docs_complete", "in_review", "ready_to_file"):
        left_days = (last - today).days
        if 0 <= left_days <= DEADLINE_WARN_DAYS:
            add(f"deadline:{last.isoformat()}", f"Important: the last day to submit your visa application is {last:%d %b %Y}, "
                                                f"{left_days} day{'s' if left_days != 1 else ''} from now. "
                                                "Please finish the remaining steps today so you don't miss it.")
        elif left_days < 0:
            add(f"missed:{last.isoformat()}", f"The last day to submit for your travel dates was {last:%d %b %Y}. "
                                              "Our expert will contact you about new dates. Type NEW to plan again.")

    appt = c.get("appointment")
    if appt and state == "slot_booked":
        d = date.fromisoformat(appt["date"])
        if (d - today).days == 1:
            add(f"appt:{appt['date']}", f"Your visa appointment is tomorrow, {d:%A %d %b}" + (f", in {appt['city']}" if appt.get("city") else "")
                + ". Bring: original passport, old passports, the printed and signed submission pack, and your appointment letter. "
                  "Arrive 15 minutes early.")

    if c.get("pack") and state in ("ready_to_file", "slot_booked") and _days_since(c["pack"].get("at"), today) == IDLE_DAYS:
        add("sign-pack", "Have you checked your submission pack? Open it from your visa file, check every detail, "
                         "and sign the cover letter before your appointment.")
    return out


def run(chat, today: Optional[date] = None, send: Optional[Callable[[str, str], None]] = None) -> int:
    today = today or date.today()
    n = 0
    for s in chat.store.all():
        todo = due(s, today)
        for key, msg in todo:
            s.outbox.append(msg)
            s.collection.setdefault("reminders", []).append(key)
            if send and s.user_id.isdigit():
                send(s.user_id, msg)
        if todo:
            chat.store.save(s)
            n += len(todo)
    return n
