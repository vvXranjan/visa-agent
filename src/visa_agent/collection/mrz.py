"""Passport MRZ (ICAO 9303, TD3 format) parser with check-digit validation.

The MRZ is the 2 lines x 44 characters at the bottom of the passport photo page.
Reading it is exact, so we prefer it over OCR of the printed fields. OCR text
often confuses 0/O and 1/I; `clean_line` fixes the safe cases.
"""
from __future__ import annotations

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
