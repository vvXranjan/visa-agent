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
        return pytesseract.image_to_string(deskew(img), config=cfg)
    except Exception:
        return None


def deskew(img):
    """Straighten a page photographed at an angle (up to 12 degrees either way).

    Text lines are dark rows: when the page is straight, the average darkness of each pixel row swings
    hard between text and gaps; when tilted, it smears out. Try angles on a small copy, keep the one
    with the biggest swing, then rotate the full image. Pillow only, about 0.1 s."""
    from PIL import Image, ImageOps
    g = ImageOps.autocontrast(img.convert("L"), cutoff=2)
    small = g.resize((500, max(1, int(500 * g.height / g.width))))
    # Score the middle only: the desk showing at the corners of a turned photo is dark but not text.
    w, h = small.size
    small = small.crop((int(w * 0.15), int(h * 0.15), int(w * 0.85), int(h * 0.85)))
    ink = small.point(lambda v: 255 if v < 90 else 0)      # dark pixels as ink

    def swing(angle: float) -> float:
        rows = ink.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=0).resize((1, ink.height), Image.Resampling.BOX)
        vals = rows.tobytes()
        mean = sum(vals) / len(vals)
        return sum((v - mean) ** 2 for v in vals)

    coarse = max((a / 2 for a in range(-24, 25)), key=swing)
    best = max((coarse + a / 10 for a in range(-5, 6)), key=swing)
    if abs(best) < 0.3:
        return img
    return img.rotate(best, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(255, 255, 255) if img.mode == "RGB" else 255)


def ocr_strip(data: bytes) -> Optional[str]:
    """OCR only the bottom of the page, cleaned up and enlarged. Whole-page OCR often loses the strip
    in a photo (glare, grain, the printed fields around it); alone and bigger it reads far better."""
    try:
        import pytesseract  # type: ignore
        from PIL import Image, ImageOps
        img = deskew(Image.open(io.BytesIO(data)).convert("L"))
        w, h = img.size
        crop = ImageOps.autocontrast(img.crop((0, int(h * 0.62), w, h)), cutoff=2)
        scale = max(1.0, 2400 / crop.width)
        crop = crop.resize((int(crop.width * scale), int(crop.height * scale)))
        cfg = "--psm 6 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789<"
        return pytesseract.image_to_string(crop, config=cfg)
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


def _well_formed(l2: str) -> bool:
    """Field layout of TD3 line 2: fillers only at the end of text fields."""
    return bool(re.fullmatch(
        r"[A-Z0-9]+<*[0-9][A-Z]{3}[0-9]{6}[0-9][MFX<][0-9]{6}[0-9][A-Z0-9]*<*[0-9<][0-9]", l2))


def _shape_ok(r) -> bool:
    """An Indian passport number is one letter and seven digits. Check digits can't catch L read as 1
    (they score the same), so a number of the wrong shape is never accepted."""
    if r.issuing_country != "IND":
        return True
    return bool(re.fullmatch(r"[A-Z][0-9]{7}", r.passport_number))


def parse_with_repair(l1: str, l2_raw: str, today: Optional[date] = None):
    """The strip as read if its check digits pass; else the one repaired reading that passes them all.

    Every repair that adds, drops or changes a character must leave exactly one reading that passes
    all five check digits; two candidates means we don't guess. (An older version took the first
    candidate that passed: on simulated misreads that accepted 96 wrong readings in about 3,000.)
    When nothing passes, the plain parse is returned (not valid) so callers can say what failed."""
    from .mrz import normalize_line1, normalize_line2
    from .mrz_repair import repair_line2
    l1n = normalize_line1(l1)
    plain = None
    try:
        plain = parse_td3(l1n, (l2_raw + "<" * 44)[:44] if len(l2_raw) < 44 else l2_raw, today=today)
        if plain.valid and len(l2_raw) == 44 and _well_formed(l2_raw) and _shape_ok(plain):
            return plain                     # as read: nothing changed
    except MRZError as e:
        first_error: Optional[Exception] = e
    else:
        first_error = None
    # Look-alikes in places where they can't be right (I for 1 in a date), and the filler count.
    fixed1, fixed2 = l1n, normalize_line2(l2_raw)
    candidates: dict[tuple, object] = {}
    if len(fixed2) == 44 and _well_formed(fixed2):
        try:
            r = parse_td3(fixed1, fixed2, today=today)
            if r.valid and _shape_ok(r):
                candidates[(r.passport_number, r.birth_date, r.expiry_date, r.sex)] = r
        except MRZError:
            pass
    # Extra characters and look-alikes, field by field (mrz_repair accepts only a single survivor).
    r = repair_line2(l1n, l2_raw, today=today)
    if r is not None:
        candidates[(r.passport_number, r.birth_date, r.expiry_date, r.sex)] = r
    # A dropped character: try every character at every place.
    if len(l2_raw) == 43:
        for i in range(44):
            for ch in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ<":
                cand = l2_raw[:i] + ch + l2_raw[i:]
                try:
                    r = parse_td3(l1n, cand, today=today)
                except MRZError:
                    continue
                if r.valid and _well_formed(cand) and _shape_ok(r):
                    candidates[(r.passport_number, r.birth_date, r.expiry_date, r.sex)] = r
    if len(candidates) == 1:
        return next(iter(candidates.values()))
    if plain is not None:
        return plain
    raise first_error or MRZError("unreadable")


# Letters that look alike AND score the same in check digits (values ten apart): a misread between
# them passes every check, so without the printed number as a witness the customer must confirm.
LOOKALIKE_TEN = set("MWFPGQHR")


def printed_number_check(number: str, page_text: Optional[str]) -> str:
    """The strip's check digits cannot protect the number's first letter: letters ten apart score the
    same (M and W, F and P, G and Q). So it needs a second witness: the number printed on the page.
    Returns "agrees", "differs" (same digits, another letter: refuse) or "unknown" (not found)."""
    if not page_text or not number:
        return "unknown"
    digits = number[1:]
    seen = set()
    for line in page_text.splitlines():
        if line.count("<") >= 5:            # the strip itself is not a witness
            continue
        for tok in re.findall(r"[A-Z0-9]?" + re.escape(digits), line.replace(" ", "").upper()):
            if len(tok) == len(number):
                seen.add(tok[0])
    if number[0] in seen:
        return "agrees"
    return "differs" if seen else "unknown"


def _verifies(text: str, today: Optional[date]) -> bool:
    found = find_mrz_lines(text or "")
    if not found:
        return False
    try:
        return parse_with_repair(found[0], found[1], today=today).valid
    except MRZError:
        return False


def check_passport(*, text: Optional[str] = None, image: Optional[bytes] = None,
                   expected_name: Optional[str] = None, expected_expiry: Optional[str] = None,
                   needed_until: Optional[date] = None, today: Optional[date] = None) -> CheckResult:
    read_by = "typed" if text is not None else "ocr"
    vision_note: Optional[dict] = None
    page_text: Optional[str] = None
    if text is None and image is not None:
        text = page_text = ocr_image(image)
        if text is not None and not _verifies(text, today):
            # Whole-page OCR missed or garbled the strip: read the strip alone, straightened and enlarged.
            strip = ocr_strip(image)
            if strip and _verifies(strip, today):
                text = strip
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
        "check_digits_ok": mrz.valid,
    }
    if read_by == "ocr" and mrz.valid:
        witness = printed_number_check(mrz.passport_number, page_text)
        fields["number_witness"] = witness
        if witness == "differs":
            return CheckResult(status=DocStatus.WARN, fields={}, messages=[
                "The passport number printed on the page and the one in the 2 bottom lines don't agree. "
                "Send a sharper photo, or type the 2 lines at the bottom."])
        if witness == "unknown" and mrz.passport_number[:1] in LOOKALIKE_TEN:
            fields["confirm_number"] = True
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
    if fields.get("confirm_number"):
        status = DocStatus.WARN if status == DocStatus.OK else status
        msgs.append(f"We read your passport number as {mrz.passport_number}. Its first letter is easy to misread, "
                    "so please check it. If it's different, type the 2 lines at the bottom of the photo page.")
    if status == DocStatus.OK:
        msgs.append(f"Passport read: {full.title()}, number {mrz.passport_number}, valid until {mrz.expiry_date:%d %b %Y}.")
    return CheckResult(status=status, messages=msgs, fields=fields)
