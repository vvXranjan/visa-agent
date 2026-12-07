"""Bank statement PDF -> holder name, closing balance, statement period.

Indian bank statements have no common format, so this is best-effort and
says so. Every number it reads is shown to the expert with the page text.
"""
from __future__ import annotations

import io
import re
from datetime import date
from typing import Optional

from ..conversation.parsers import parse_dates
from .checks import CheckResult, DocStatus, names_match

# An overdrawn account shows "-12,000.00" or "12,000.00 Dr": both are negative.
_AMOUNT = r"(?:INR|Rs\.?|₹)?\s*(-?\s?[\d,]+(?:\.\d{1,2})?)\s*(Cr|CR|Dr|DR)?\b"
_BALANCE_PATTERNS = [
    re.compile(r"closing\s+balance[^\d₹\-]{0,40}" + _AMOUNT, re.I),
    re.compile(r"available\s+balance[^\d₹\-]{0,40}" + _AMOUNT, re.I),
    re.compile(r"balance\s+as\s+(?:on|of)[^\d₹\-]{0,40}\d[\d/\-. a-z]*?\s+" + _AMOUNT, re.I),
]
_NAME_PATTERNS = [
    re.compile(r"(?:account\s+holder(?:'s)?\s+name|account\s+name|customer\s+name|name)\s*[:\-]\s*([A-Za-z .]{3,60})", re.I),
]
_PERIOD = re.compile(r"(?:statement\s+(?:period|from)|period|from)\s*[:\-]?\s*(.{6,40}?)\s+(?:to|till|-)\s+(.{6,25})", re.I)


def pdf_text(data: bytes) -> Optional[str]:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return None
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    except Exception:
        return None


def _money(s: str) -> float:
    return float(s.replace(",", ""))


def parse_statement(text: str, today: date) -> dict:
    out: dict = {}
    for pat in _NAME_PATTERNS:
        m = pat.search(text)
        if m:
            out["holder"] = re.sub(r"\s{2,}.*$", "", m.group(1)).strip()
            break
    for pat in _BALANCE_PATTERNS:
        m = pat.search(text)
        if m:
            value = _money(m.group(1).replace(" ", ""))
            out["closing_balance_inr"] = -abs(value) if (m.group(2) or "").lower() == "dr" else value
            break
    m = _PERIOD.search(text)
    if m:
        ds = parse_dates(m.group(1) + " to " + m.group(2), date(1900, 1, 1))
        if len(ds) >= 2:
            out["period_from"], out["period_to"] = ds[0].isoformat(), ds[1].isoformat()
    return out


def check_bank_statement(data: bytes, *, today: date, passport_name: Optional[str] = None,
                         trip_nights: int = 0, per_day_inr: Optional[float] = None,
                         months_required: int = 3, max_age_days: int = 30,
                         employment: Optional[str] = None) -> CheckResult:
    if not data[:5] == b"%PDF-":
        return CheckResult(status=DocStatus.RECEIVED, messages=[
            "Saved. For a faster check, send the bank statement as the PDF you download from net banking."])
    text = pdf_text(data)
    if text is None:
        return CheckResult(status=DocStatus.WARN, messages=[
            "This PDF is password-protected. Please download it again without a password, or send the password to our expert."])
    if len(text.strip()) < 50:
        return CheckResult(status=DocStatus.RECEIVED, messages=[
            "This looks like a scanned statement. Saved; our expert will read it."])

    info = parse_statement(text, today)
    msgs: list[str] = []
    status = DocStatus.OK

    if "period_from" in info:
        start, end = date.fromisoformat(info["period_from"]), date.fromisoformat(info["period_to"])
        if (today - end).days > max_age_days:
            status = DocStatus.WARN
            msgs.append(f"The statement ends on {end:%d %b %Y}. Consulates want a recent one. Download a new statement up to this week.")
        if (end - start).days < months_required * 30 - 5:
            status = DocStatus.WARN
            msgs.append(f"The statement covers less than {months_required} months. Please send at least {months_required} months.")
    else:
        msgs.append("We couldn't find the statement dates. Our expert will check them.")

    holder = info.get("holder")
    if holder and passport_name and not names_match(holder, passport_name):
        status = DocStatus.WARN
        msgs.append(f"The account name ({holder}) does not match the passport name. If this is a sponsor's account, add a sponsor letter.")

    from .statement_analysis import analyse
    analysis = analyse(text).summary(closing=info.get("closing_balance_inr"), employment=employment)
    info["analysis"] = analysis
    if info.get("closing_balance_inr") is None and analysis.get("read"):
        info["closing_balance_inr"] = analysis["closing_balance_inr"]
    for finding in analysis.get("findings", []):
        if finding["severity"] == "warn":
            status = DocStatus.WARN
        msgs.append(finding["message"])

    bal = info.get("closing_balance_inr")
    if bal is None:
        msgs.append("We couldn't find the closing balance. Our expert will check it.")
    elif per_day_inr and trip_nights:
        need = per_day_inr * trip_nights
        info["suggested_minimum_inr"] = need
        if bal < need:
            status = DocStatus.WARN
            msgs.append(f"Closing balance is Rs {bal:,.0f}. For {trip_nights} nights we suggest at least Rs {need:,.0f}. "
                        "Add a sponsor letter or show other savings (FD, salary credits).")

    if status == DocStatus.OK:
        bits = []
        if holder:
            bits.append(f"name {holder}")
        if bal is not None:
            bits.append(f"closing balance Rs {bal:,.0f}")
        msgs.insert(0, "Bank statement read" + (": " + ", ".join(bits) if bits else "") + ".")
    return CheckResult(status=status, messages=msgs, fields=info)
