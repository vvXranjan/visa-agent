"""Passport MRZ (ICAO 9303, TD3 format) parser with check-digit validation.

The MRZ is the 2 lines x 44 characters at the bottom of the passport photo page.
Reading it is exact, so we prefer it over OCR of the printed fields. OCR text
often confuses 0/O and 1/I; `clean_line` fixes the safe cases.
"""
from __future__ import annotations

import re

from datetime import date
from typing import Optional

from pydantic import BaseModel

_WEIGHTS = (7, 3, 1)


def _char_value(c: str) -> int:
    if c.isdigit():
        return int(c)
    if c == "<":
        return 0
    if "A" <= c <= "Z":
        return ord(c) - ord("A") + 10
    raise MRZError(f"invalid MRZ character {c!r}")


def check_digit(field: str) -> str:
    total = sum(_char_value(c) * _WEIGHTS[i % 3] for i, c in enumerate(field))
    return str(total % 10)


def clean_line(line: str) -> str:
    return line.strip().upper().replace(" ", "").replace("«", "<").replace("‹", "<")


def _parse_date(yymmdd: str, *, future: bool, today: Optional[date] = None) -> date:
    """MRZ dates have 2-digit years. Expiry is in the future-ish; birth in the past."""
    today = today or date.today()
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
    century = 2000
    if future:
        if 2000 + yy < today.year - 15:   # expiries are never decades in the past
            century = 2100
    else:
        if 2000 + yy > today.year:
            century = 1900
    return date(century + yy, mm, dd)


class MRZResult(BaseModel):
    document_type: str
    issuing_country: str
    surname: str
    given_names: str
    passport_number: str
    nationality: str
    birth_date: date
    sex: str
    expiry_date: date
    personal_number: str
    checks: dict[str, bool]

    @property
    def valid(self) -> bool:
        return all(self.checks.values())


class MRZError(ValueError):
    pass


def parse_td3(line1: str, line2: str, today: Optional[date] = None) -> MRZResult:
    l1, l2 = clean_line(line1), clean_line(line2)
    if len(l1) != 44 or len(l2) != 44:
        raise MRZError(f"TD3 lines must be 44 characters (got {len(l1)} and {len(l2)})")
    if l1[0] != "P":
        raise MRZError("not a passport MRZ (line 1 must start with 'P')")
    bad = sorted({c for c in l1 + l2 if not (c.isdigit() or c == "<" or "A" <= c <= "Z")})
    if bad:
        raise MRZError(f"characters that can't be on a passport strip: {''.join(bad)!r}")

    names = l1[5:].split("<<", 1)
    surname = names[0].replace("<", " ").strip()
    given = names[1].replace("<", " ").strip() if len(names) > 1 else ""

    number, number_cd = l2[0:9], l2[9]
    nationality = l2[10:13].replace("<", "")
    birth, birth_cd = l2[13:19], l2[19]
    sex = l2[20]
    expiry, expiry_cd = l2[21:27], l2[27]
    personal, personal_cd = l2[28:42], l2[42]
    composite_cd = l2[43]
    composite = l2[0:10] + l2[13:20] + l2[21:43]

    checks = {
        "passport_number": check_digit(number) == number_cd,
        "birth_date": check_digit(birth) == birth_cd,
        "expiry_date": check_digit(expiry) == expiry_cd,
        # personal number check may be '<' when the field is empty
        "personal_number": (personal_cd == "<" and set(personal) == {"<"}) or check_digit(personal) == personal_cd
                           or (personal_cd == "0" and set(personal) == {"<"}),
        "composite": check_digit(composite) == composite_cd,
    }
    try:
        return MRZResult(
            document_type=l1[0:2].replace("<", ""),
            issuing_country=l1[2:5].replace("<", ""),
            surname=surname,
            given_names=given,
            passport_number=number.replace("<", ""),
            nationality=nationality,
            birth_date=_parse_date(birth, future=False, today=today),
            sex={"M": "M", "F": "F"}.get(sex, "X"),
            expiry_date=_parse_date(expiry, future=True, today=today),
            personal_number=personal.replace("<", ""),
            checks=checks,
        )
    except ValueError as e:
        raise MRZError(f"bad date in MRZ: {e}") from e


# ---------- position-aware clean-up (what passport scanners do) ----------
# Letters and digits that OCR (and vision models) confuse. In a field that can only hold digits a
# letter is mapped to its look-alike digit, and the other way round. Check digits still decide.
_TO_DIGIT = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "B": "8", "G": "6", "T": "7"})
_TO_LETTER = str.maketrans({"0": "O", "1": "I", "2": "Z", "5": "S", "8": "B", "6": "G", "7": "T"})
_LINE2_SHAPE = re.compile(r"^(.{9})(.)(.{3})(.{6})(.)(.)(.{6})(.)(.*)(.)$")


def normalize_line1(line: str) -> str:
    """Line 1 holds only letters and <: digits become their look-alike letters; length padded to 44."""
    s = re.sub(r"[^A-Z0-9<]", "", clean_line(line))
    if not s.startswith("P"):
        return line
    s = s[:2] + s[2:].translate(_TO_LETTER)
    # Line 1 has no check digits, so a lost or misread letter in the country code shifts the whole
    # name ("P<NDSHARMA" would read as surname HARMA). No country code starts with ND, and IND
    # misread as LND/1ND/IN0 is still IND.
    if s[2:4] == "ND" and s[4:5].isalpha():
        s = s[:2] + "I" + s[2:]
    elif re.fullmatch(r"[IL1J]N[D0O]", s[2:5]) and s[2:5] != "IND":
        s = s[:2] + "IND" + s[5:]
    return (s + "<" * 44)[:44]


def normalize_line2(line: str) -> str:
    """Rebuild line 2 field by field: digits-only fields get digits, the nationality gets letters,
    and an empty optional-data field gets exactly its 14 fillers and filler check digit, however
    many < were written. Returns the input unchanged when it doesn't have line 2's shape."""
    s = re.sub(r"[^A-Z0-9<]", "", clean_line(line))
    m = _LINE2_SHAPE.match(s)
    if not m or len(s) < 30:
        return line
    num, cd1, nat, dob, cd2, sex, exp, cd3, opt, final = m.groups()
    digits = lambda x: x.translate(_TO_DIGIT)      # noqa: E731
    if opt.strip("<") == "":
        opt = "<" * 15                               # 14 fillers + filler check digit
    elif len(opt) != 15:
        return line                                  # personal data of the wrong length: don't guess
    out = (num + digits(cd1) + nat.translate(_TO_LETTER) + digits(dob) + digits(cd2) + sex
           + digits(exp) + digits(cd3) + opt + digits(final))
    return out if len(out) == 44 else line
