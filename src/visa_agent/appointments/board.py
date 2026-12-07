"""Appointment slot board, kept by our ops team.

No bots: people on our team watch official appointment pages the normal way
and enter open slots here. We match slots to customers who are ready and
alert them; the customer books with their own account and OTP, then tells us
the date. This keeps us inside every portal's rules (see docs: hard lines).
"""
from __future__ import annotations

import json
import secrets
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from ..collection.store import default_data_dir

CITIES = {
    "delhi": "Delhi", "new delhi": "Delhi", "mumbai": "Mumbai", "bombay": "Mumbai", "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru", "chennai": "Chennai", "madras": "Chennai", "kolkata": "Kolkata", "calcutta": "Kolkata",
    "hyderabad": "Hyderabad", "pune": "Pune", "ahmedabad": "Ahmedabad", "chandigarh": "Chandigarh",
    "jaipur": "Jaipur", "kochi": "Kochi", "cochin": "Kochi", "goa": "Goa", "panaji": "Goa", "lucknow": "Lucknow",
    "jalandhar": "Jalandhar", "gurugram": "Gurugram", "gurgaon": "Gurugram", "noida": "Noida", "indore": "Indore",
    "nagpur": "Nagpur", "guwahati": "Guwahati", "thiruvananthapuram": "Thiruvananthapuram", "trivandrum": "Thiruvananthapuram",
    "puducherry": "Puducherry", "pondicherry": "Puducherry", "bhubaneswar": "Bhubaneswar", "raipur": "Raipur",
}


def find_city(text: str) -> Optional[str]:
    t = " " + " ".join(text.lower().replace(",", " ").split()) + " "
    for word in sorted(CITIES, key=len, reverse=True):
        if f" {word} " in t:
            return CITIES[word]
    return None


class SlotBoard:
    def __init__(self, path: Optional[Path] = None):
        self.path = path or (default_data_dir() / "slots.json")
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        return json.loads(self.path.read_text()) if self.path.exists() else []

    def _save(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(rows, indent=2))

    def all(self, include_closed: bool = False, today: Optional[date] = None) -> list[dict]:
        today = today or date.today()
        rows = self._load()
        if not include_closed:
            rows = [r for r in rows if r["open"] and date.fromisoformat(r["date"]) >= today]
        return sorted(rows, key=lambda r: r["date"])

    def add(self, country: str, city: str, day: str, added_by: str, note: str = "") -> dict:
        if not added_by.strip():
            raise ValueError("your name is required")
        date.fromisoformat(day)  # validates
        row = {"id": secrets.token_hex(4), "country": country.upper(), "city": city.strip().title(), "date": day,
               "note": note.strip(), "added_by": added_by.strip(), "open": True,
               "added_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with self._lock:
            rows = self._load()
            rows.append(row)
            self._save(rows)
        return row

    def close(self, slot_id: str) -> None:
        with self._lock:
            rows = self._load()
            for r in rows:
                if r["id"] == slot_id:
                    r["open"] = False
            self._save(rows)


def wants(s) -> Optional[dict]:
    """What a case needs: country, city, date window. None if it isn't waiting for a slot."""
    c = s.collection
    if not c or c["case"]["state"] != "ready_to_file":
        return None
    auths = [a for a in (s.last_result or {}).get("authorisations", []) if a["kind"] == "embassy_visa"]
    pref = c.get("appointment_pref")
    if not auths or not pref:
        return None
    a = auths[0]
    return {"country": a["apply_to"], "city": pref["city"], "latest": a["timeline"].get("latest_submit")}


def matches(slot: dict, need: dict, today: Optional[date] = None) -> bool:
    today = today or date.today()
    d = date.fromisoformat(slot["date"])
    if slot["country"] != need["country"] or slot["city"] != need["city"] or d < today:
        return False
    return not need.get("latest") or d <= date.fromisoformat(need["latest"])
