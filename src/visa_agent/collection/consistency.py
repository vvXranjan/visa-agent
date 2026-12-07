"""Cross-document checks: do the documents tell one story?

Each document can look fine on its own and still sink the file when read
together: the bank account is in another name, the passport's date of birth
doesn't match the age given, the expiry typed in the questions isn't the one on
the passport. Officers compare; so do we, before they do.

Runs after every upload. Results go to the customer in plain words and to the
expert with the values compared.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from .checks import names_match


def _fields(s, doc_id: str) -> dict:
    for i in (s.collection or {}).get("items", []):
        if i["id"] == doc_id:
            return i.get("fields") or {}
    return {}


def _age_on(dob: date, day: date) -> int:
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


def check(s, today: Optional[date] = None) -> list[dict]:
    """List of findings: {code, severity, message, compared: {...}}."""
    today = today or date.today()
    out: list[dict] = []
    pp = _fields(s, "passport")
    bank = _fields(s, "bank_statement")
    data = s.data or {}

    pp_name = " ".join(x for x in (pp.get("given_names"), pp.get("surname")) if x).strip()
    holder = (bank.get("holder") or "").strip()
    if pp_name and holder:
        if names_match(holder, pp_name):
            out.append({"code": "name_bank_ok", "severity": "ok", "message": "The bank account name matches the passport.",
                        "compared": {"passport": pp_name, "bank_statement": holder}})
        else:
            out.append({"code": "name_bank_mismatch", "severity": "warn",
                        "message": f"The bank account is in the name {holder}, but the passport says {pp_name}. "
                                   "If someone else pays for the trip, add their letter and their documents.",
                        "compared": {"passport": pp_name, "bank_statement": holder}})

    if pp.get("birth_date") and data.get("age") is not None:
        try:
            dob = date.fromisoformat(pp["birth_date"])
            real = _age_on(dob, today)
            if abs(real - int(data["age"])) >= 2:
                out.append({"code": "age_mismatch", "severity": "warn",
                            "message": f"The passport says the traveller is {real}, but the trip was planned for age "
                                       f"{data['age']}. Fees and documents can change with age; we'll recheck your plan.",
                            "compared": {"passport_age": real, "answered_age": data["age"]}})
        except ValueError:
            pass

    if pp.get("expiry_date") and data.get("passport_expires") and pp["expiry_date"] != data["passport_expires"]:
        out.append({"code": "expiry_mismatch", "severity": "warn",
                    "message": f"The passport expires on {date.fromisoformat(pp['expiry_date']):%d %b %Y}, not the date given "
                               "in the questions. We use the passport's date.",
                    "compared": {"passport": pp["expiry_date"], "answered": data["passport_expires"]}})

    if pp.get("nationality") and pp["nationality"] != "IND":
        out.append({"code": "not_indian_passport", "severity": "warn",
                    "message": "This passport isn't Indian. Our rules are for Indian passports, so a visa expert will "
                               "check your plan again.",
                    "compared": {"nationality": pp["nationality"]}})

    an = bank.get("analysis") or {}
    if an.get("read") and an.get("period_days") and data.get("depart"):
        try:
            gap = (date.fromisoformat(data["depart"]) - today).days
            if gap > 75:
                out.append({"code": "statement_will_be_old", "severity": "info",
                            "message": "You travel more than two months from now. Consulates want a statement from the "
                                       "last month, so we'll ask for a fresh one closer to your appointment.",
                            "compared": {"days_to_departure": gap}})
        except ValueError:
            pass
    return out
