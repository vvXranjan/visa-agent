"""Passport photo page -> MRZ -> checked passport data.

OCR backends, tried in order (all optional):
  1. ocrmac   - Apple Vision on macOS (pip install ocrmac)
  2. tesseract - pytesseract + the tesseract binary
If none is available, the customer can type the two MRZ lines instead.
"""
from __future__ import annotations

import io
import re
from datetime import date
from typing import Optional

from .checks import CheckResult, DocStatus, names_match
from .mrz import MRZError, parse_td3

# OCR often reads '<' as these
_FILLER_LOOKALIKES = str.maketrans({"«": "<", "‹": "<", "(": "<", "{": "<", "[": "<"})


def ocr_image(data: bytes) -> Optional[str]:
    """Return OCR text, or None when no OCR engine is installed."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:
        return None
    try:
        from ocrmac import ocrmac  # type: ignore
        rows = ocrmac.OCR(img, recognition_level="accurate").recognize()
        return "\n".join(r[0] for r in rows)
    except Exception:
        pass
    try:
        import pytesseract  # type: ignore
        # MRZ font is OCR-B: restrict characters so '<' is not lost
        cfg = "--psm 6 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789<"
        return pytesseract.image_to_string(img, config=cfg)
    except Exception:
        return None


def find_mrz_lines(text: str) -> Optional[tuple[str, str]]:
    """Find the two 44-character TD3 lines in OCR text or typed text."""
    lines = []
    raw_lines = text.splitlines()
    # Both lines pasted into a one-line box: 'P<IND...<<<< Z1234567<...'
    if len(raw_lines) == 1:
        joined = raw_lines[0].strip().upper().translate(_FILLER_LOOKALIKES).replace(" ", "")
        if joined.startswith("P") and len(joined) >= 80:
            raw_lines = [joined[:44], joined[44:]]
    for raw in raw_lines:
        line = raw.strip().upper().translate(_FILLER_LOOKALIKES).replace(" ", "")
        if len(line) >= 30 and line.count("<") >= 2 and re.fullmatch(r"[A-Z0-9<]+", line):
            lines.append(line)
    for i, line in enumerate(lines):
        if line.startswith("P") and i + 1 < len(lines):
            l1 = (line + "<" * 44)[:44]
            return l1, lines[i + 1]      # line 2 is repaired later, in parse_with_repair
    return None


def _variants(line: str):
    """The line as read, then one-character fixes (OCR often adds or drops one character)."""
    yield (line + "<" * 44)[:44]
    for i in range(min(len(line), 44)):
        yield ((line[:i] + line[i + 1:]) + "<" * 44)[:44]          # drop one extra character
    for i in range(min(len(line), 44)):
        yield ((line[:i] + "<" + line[i:]) + "<" * 44)[:44]        # put back a lost filler


def _well_formed(l2: str) -> bool:
    """Field layout of TD3 line 2: fillers only at the end of text fields."""
    return bool(re.fullmatch(
        r"[A-Z0-9]+<*[0-9][A-Z]{3}[0-9]{6}[0-9][MFX<][0-9]{6}[0-9][A-Z0-9]*<*[0-9<][0-9]", l2))


def parse_with_repair(l1: str, l2_raw: str, today: Optional[date] = None):
    """Return the first parse whose check digits all pass; else the plain parse (or raise)."""
    from .mrz import normalize_line1, normalize_line2
    first_error: Optional[Exception] = None
    plain = None
    # Try the position-aware clean-up first (I->1 in dates, 1->I in IND, filler count), then the raw text.
    fixed1, fixed2 = normalize_line1(l1), normalize_line2(l2_raw)
    if (fixed1, fixed2) != (l1, l2_raw):
        try:
            r = parse_td3(fixed1, fixed2, today=today)
            if r.valid and _well_formed(fixed2):
                return r
        except MRZError:
            pass
    for cand in _variants(l2_raw):
        try:
            r = parse_td3(l1, cand, today=today)
        except MRZError as e:
            first_error = first_error or e
            continue
        if plain is None:
            plain = r
        if r.valid and _well_formed(cand):
            return r
    # OCR dropped a real character (not a filler): try every character at every place, and accept
    # only if exactly one result passes all five check digits. Two different valid answers = don't guess.
    if len(l2_raw) == 43:
        found = {}
        for i in range(44):
            for ch in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ<":
                cand = l2_raw[:i] + ch + l2_raw[i:]
                try:
                    r = parse_td3(l1, cand, today=today)
                except MRZError:
                    continue
                if r.valid and _well_formed(cand):
                    found[cand] = r
        if len(found) == 1:
            return next(iter(found.values()))
    if plain is not None:
        return plain
    raise first_error or MRZError("unreadable")


def check_passport(*, text: Optional[str] = None, image: Optional[bytes] = None,
                   expected_name: Optional[str] = None, expected_expiry: Optional[str] = None,
                   needed_until: Optional[date] = None, today: Optional[date] = None) -> CheckResult:
    read_by = "typed" if text is not None else "ocr"
    vision_note: Optional[dict] = None
    if text is None and image is not None:
        text = ocr_image(image)
        if text is None or not find_mrz_lines(text):
            # No OCR here (e.g. on Vercel) or OCR missed the strip: ask the vision model, then verify it.
            from ..llm import vision
            if vision.available():
                _, vision_note = vision.read_passport(image, today=today)
                if vision_note["mrz"] and vision_note["verified"]:
                    text, read_by = "\n".join(vision_note["mrz"]), "vision:" + vision.model_name()
                elif vision_note["mrz"]:
                    return CheckResult(status=DocStatus.WARN, fields={"vision_problems": vision_note["problems"]}, messages=[
                        "We read your passport but some details didn't agree with each other ("
                        + "; ".join(vision_note["problems"]) + "). Send a sharper photo, or type the 2 lines at the bottom."])
        if text is None:
            return CheckResult(status=DocStatus.RECEIVED, messages=[
                "Saved your passport. Our expert will read it. To speed things up, type the 2 lines of letters at the bottom of the photo page."])
    found = find_mrz_lines(text or "")
    if not found:
        return CheckResult(status=DocStatus.WARN, messages=[
            "We couldn't read the 2 lines at the bottom of the photo page. Send a sharper photo, flat, with no glare, or type those 2 lines."])
    try:
        mrz = parse_with_repair(*found, today=today)
    except MRZError as e:
        return CheckResult(status=DocStatus.WARN, messages=[f"We couldn't read the passport lines clearly ({e}). Please send a sharper photo."])

    fields = {
        "surname": mrz.surname, "given_names": mrz.given_names, "passport_number": mrz.passport_number,
        "nationality": mrz.nationality, "birth_date": mrz.birth_date.isoformat(),
        "expiry_date": mrz.expiry_date.isoformat(), "sex": mrz.sex, "read_by": read_by,
    }
    if vision_note and vision_note.get("issue_date"):
        fields["issue_date"] = vision_note["issue_date"]
    msgs: list[str] = []
    status = DocStatus.OK
    if not mrz.valid:
        bad = ", ".join(k.replace("_", " ") for k, ok in mrz.checks.items() if not ok)
        return CheckResult(status=DocStatus.WARN, fields=fields, messages=[
            f"Some passport details failed the security check digits ({bad}). This is usually a blurry photo. Please send a sharper one."])
    if mrz.nationality != "IND":
        status = DocStatus.WARN
        msgs.append(f"This passport is from {mrz.nationality}. Our rules are for Indian passports, so an expert will check.")
    if needed_until and mrz.expiry_date < needed_until:
        status = DocStatus.PROBLEM
        msgs.append(f"Your passport expires on {mrz.expiry_date:%d %b %Y}. It must be valid until at least {needed_until:%d %b %Y}. Renew it first.")
    if expected_expiry and expected_expiry != mrz.expiry_date.isoformat():
        status = DocStatus.WARN if status == DocStatus.OK else status
        msgs.append(f"The expiry date on the passport ({mrz.expiry_date:%d %b %Y}) is different from what you typed. We'll use the passport date.")
    full = f"{mrz.given_names} {mrz.surname}"
    if expected_name and not names_match(full, expected_name):
        status = DocStatus.WARN if status == DocStatus.OK else status
        msgs.append(f"The passport name ({full.title()}) does not match '{expected_name}'. All documents must use the passport name.")
    if status == DocStatus.OK:
        msgs.append(f"Passport read: {full.title()}, number {mrz.passport_number}, valid until {mrz.expiry_date:%d %b %Y}.")
    return CheckResult(status=status, messages=msgs, fields=fields)
