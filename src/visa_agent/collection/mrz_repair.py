"""Repair an OCR'd passport strip (line 2) using its own check digits.

OCR and small vision models make a few kinds of mistake on the strip, again and again:
  - a letter where a digit must be (B for 8 or 3, O for 0, I for 1, S for 5, Z for 2)
  - a wide character read as two (M as NM), so the line is one or two characters too long

Every field on line 2 has its own check digit, and a composite digit covers them all. So we replace
characters that cannot be right where they stand (a letter in a date) with their look-alikes, drop
extra characters, keep only spellings whose field check digit passes, and require the composite too.

What we never do: change a digit into another digit. A check digit tells you a field is wrong, not
which digit is wrong; "fixing" 3 to 8 passes the checks by chance far too often (measured: 92 wrong
acceptances in 669 such cases). Those photos are refused instead.

The rule that keeps this safe: accept only when exactly ONE reading survives. If two different
readings pass every check digit, we do not guess; the customer is asked for a better photo.
tests/test_mrz_repair.py measures how often this would accept a wrong reading on thousands of
simulated misreads.
"""
from __future__ import annotations

from datetime import date, timedelta
from itertools import combinations, product
from typing import Optional

from .mrz import MRZError, MRZResult, check_digit, parse_td3

# A wrongly read character -> what it may really be, in that kind of position.
TO_DIGIT = {"O": "0", "D": "0", "Q": "0", "U": "0", "C": "0", "I": "1", "L": "1", "J": "1", "T": "7",
            "Z": "2", "S": "5", "G": "6", "B": "83", "A": "4", "E": "8", "H": "4"}
TO_LETTER = {"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z", "6": "G", "4": "A"}
SEX = {"M": "M", "F": "F", "<": "<", "X": "X", "N": "M", "H": "M", "W": "M", "P": "F", "E": "F", "K": "<"}

# (start, end) of each field and the position of its check digit on line 2.
FIELDS = [("number", 0, 9, 9), ("birth", 13, 19, 19), ("expiry", 21, 27, 27), ("optional", 28, 42, 42)]
DIGIT_POS = set(range(13, 20)) | set(range(21, 28)) | {9, 43}
LETTER_POS = {10, 11, 12}
SEX_POS = 20
MAX_EXTRA = 2          # at most two characters too many
MAX_RESULTS = 2        # stop as soon as the answer is ambiguous


def _options(i: int, c: str, indian: bool = False) -> Optional[list[str]]:
    """Possible true characters at position i, the read one first. None = impossible here.
    Indian passport numbers are one letter and seven digits (Z1234567<), which pins positions 0-8."""
    if indian and i == 0:
        return [c] if c.isalpha() else (list(TO_LETTER.get(c, "")) or None)
    if indian and 1 <= i <= 7:
        return [c] if c.isdigit() else (list(TO_DIGIT.get(c, "")) or None)
    if indian and i == 8:
        return ["<"] if c in "<KXC(" else None
    if i in DIGIT_POS or i == 42:
        if c.isdigit():
            return [c]
        if c == "<" and i in (42, 9):           # empty optional data / short passport numbers
            return ["<"]
        return list(TO_DIGIT.get(c, "")) or None
    if i in LETTER_POS:
        if c.isalpha():
            return [c]
        return list(TO_LETTER.get(c, "")) or None
    if i == SEX_POS:
        return [SEX[c]] if c in SEX else None
    # passport number and optional data: letters, digits and filler are all possible, so keep what was read
    return [c]


def _field_spellings(line: str, start: int, end: int, cd: int, indian: bool = False) -> list[str]:
    """Spellings of line[start:cd+1] (field + its check digit) whose check digit passes.
    Only characters that cannot be right where they stand (a letter in a date) are replaced.
    A digit is never swapped for another digit: the check digit would often accept the wrong one."""
    opts = []
    for i in range(start, cd + 1):
        o = _options(i, line[i], indian)
        if o is None:
            return []
        opts.append(o)
    out = []
    for cand in product(*opts):
        s = "".join(cand)
        body, digit = s[:-1], s[-1]
        if digit == "<" and cd == 42 and set(body) == {"<"}:
            out.append(s)
        elif digit.isdigit() and check_digit(body) == digit:
            out.append(s)
    return list(dict.fromkeys(out))


def _plausible(r: MRZResult, today: Optional[date]) -> bool:
    """A passport is valid for at most 10 years, and its holder was born before today."""
    t = today or date.today()
    try:
        latest = t.replace(year=t.year + 10)
    except ValueError:                      # 29 February
        latest = t.replace(year=t.year + 10, day=28)
    return r.birth_date <= t and r.birth_date < r.expiry_date <= latest + timedelta(days=31)


def _solve(line: str, l1: str, today: Optional[date]) -> list[MRZResult]:
    nat = []
    for i in (10, 11, 12):
        o = _options(i, line[i])
        if o is None:
            return []
        nat.append(o[0])
    sex = _options(SEX_POS, line[SEX_POS])
    comp_opts = _options(43, line[43])
    if sex is None or comp_opts is None:
        return []
    indian = l1[2:5] == "IND"
    per_field = [_field_spellings(line, s, e, cd, indian) for _, s, e, cd in FIELDS]
    if any(not f for f in per_field):
        return []
    found = []
    for number, birth, expiry, optional in product(*per_field):
        for comp in comp_opts:
            cand = number + "".join(nat) + birth + sex[0] + expiry + optional + comp
            try:
                r = parse_td3(l1, cand, today=today)
            except MRZError:
                continue
            # Nationality has no check digit; an Indian passport is only issued to Indian nationals.
            if r.valid and _plausible(r, today) and (not indian or r.nationality == "IND"):
                found.append(r)
                if len({(x.passport_number, x.birth_date, x.expiry_date, x.sex) for x in found}) >= MAX_RESULTS:
                    return found
    return found


def repair_line2(l1: str, raw: str, today: Optional[date] = None) -> Optional[MRZResult]:
    """The one reading of line 2 that passes every check digit, or None (none, or more than one)."""
    raw = "".join(ch for ch in raw.upper() if ch.isalnum() or ch == "<")
    extra = len(raw) - 44
    if extra < 0 or extra > MAX_EXTRA:
        return None
    # Only a letter, filler or symbol may be dropped (the N of a misread M, a stray mark), never a digit.
    # Dropping digits lets a misread digit "pass" by shifting the others (measured: most of the wrong
    # repairs). Nor the first two characters: they decide the number's first letter, and check digits
    # can't tell letters ten apart (D and N, A and K score the same), so that letter must be as read.
    # One exception: a digit right beside its letter look-alike ("11IND": the I seen twice, once as 1).
    twin = {"1": "IL", "0": "OD", "5": "S", "8": "B", "2": "Z", "6": "G"}

    def looks_extra(k: int) -> bool:
        c = raw[k]
        if not c.isdigit():
            return True
        near = raw[k - 1:k] + raw[k + 1:k + 2]
        return any(x in twin.get(c, "") for x in near)
    droppable = [k for k in range(2, len(raw)) if looks_extra(k)]
    results: dict[tuple, MRZResult] = {}
    for drop in combinations(droppable, extra):
        line = "".join(ch for k, ch in enumerate(raw) if k not in drop)
        for r in _solve(line, l1, today):
            results[(r.passport_number, r.birth_date, r.expiry_date, r.sex, r.nationality)] = r
            if len(results) > 1:
                return None
    return next(iter(results.values())) if len(results) == 1 else None
