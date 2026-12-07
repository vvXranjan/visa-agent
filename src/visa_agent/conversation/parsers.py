"""Turn short chat answers into structured data. No LLM needed for these.

Customers type things like "France 3, Switzerland 5", "10 May to 24 May 2027",
"2" (menu choice), "no", "US visa till 2029". These parsers handle the common
forms and return None when unsure, so the flow can ask again.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

# Country names, common short forms and big tourist cities -> ISO alpha-2.
COUNTRY_WORDS: dict[str, str] = {
    # Schengen
    "austria": "AT", "vienna": "AT", "belgium": "BE", "brussels": "BE", "bulgaria": "BG",
    "croatia": "HR", "czech": "CZ", "czechia": "CZ", "czech republic": "CZ", "prague": "CZ",
    "denmark": "DK", "copenhagen": "DK", "estonia": "EE", "finland": "FI", "helsinki": "FI",
    "france": "FR", "paris": "FR", "germany": "DE", "berlin": "DE", "munich": "DE",
    "frankfurt": "DE", "greece": "GR", "athens": "GR", "santorini": "GR", "hungary": "HU",
    "budapest": "HU", "iceland": "IS", "italy": "IT", "rome": "IT", "milan": "IT", "venice": "IT",
    "florence": "IT", "latvia": "LV", "liechtenstein": "LI", "lithuania": "LT", "luxembourg": "LU",
    "malta": "MT", "netherlands": "NL", "holland": "NL", "amsterdam": "NL", "norway": "NO",
    "oslo": "NO", "poland": "PL", "portugal": "PT", "lisbon": "PT", "romania": "RO",
    "slovakia": "SK", "slovenia": "SI", "spain": "ES", "madrid": "ES", "barcelona": "ES",
    "sweden": "SE", "stockholm": "SE", "switzerland": "CH", "swiss": "CH", "zurich": "CH",
    "geneva": "CH", "interlaken": "CH", "lucerne": "CH",
    # Others
    "uk": "GB", "united kingdom": "GB", "england": "GB", "britain": "GB", "great britain": "GB",
    "london": "GB", "scotland": "GB", "edinburgh": "GB",
    "uae": "AE", "dubai": "AE", "abu dhabi": "AE", "emirates": "AE", "united arab emirates": "AE",
    "japan": "JP", "tokyo": "JP", "osaka": "JP", "kyoto": "JP",
    "vietnam": "VN", "hanoi": "VN", "ho chi minh": "VN", "da nang": "VN",
    "usa": "US", "us": "US", "america": "US", "united states": "US", "new york": "US",
    "thailand": "TH", "bangkok": "TH", "phuket": "TH", "singapore": "SG", "malaysia": "MY",
    "bali": "ID", "indonesia": "ID", "sri lanka": "LK", "australia": "AU", "canada": "CA",
    "new zealand": "NZ", "south korea": "KR", "korea": "KR", "seoul": "KR",
    "nepal": "NP", "kathmandu": "NP", "pokhara": "NP", "bhutan": "BT", "thimphu": "BT", "paro": "BT",
    "maldives": "MV", "mauritius": "MU", "seychelles": "SC", "turkey": "TR",
    "turkiye": "TR", "istanbul": "TR", "egypt": "EG", "cairo": "EG", "russia": "RU", "moscow": "RU",
    "china": "CN", "beijing": "CN", "shanghai": "CN", "hong kong": "HK", "macau": "MO",
    "philippines": "PH", "manila": "PH", "cambodia": "KH", "laos": "LA", "myanmar": "MM",
    "saudi": "SA", "saudi arabia": "SA", "makkah": "SA", "mecca": "SA", "madinah": "SA",
    "qatar": "QA", "doha": "QA", "oman": "OM", "muscat": "OM", "bahrain": "BH", "kuwait": "KW",
    "kenya": "KE", "south africa": "ZA", "cape town": "ZA", "georgia": "GE", "tbilisi": "GE",
    "azerbaijan": "AZ", "baku": "AZ", "kazakhstan": "KZ", "almaty": "KZ", "uzbekistan": "UZ",
    "armenia": "AM", "ireland": "IE", "dublin": "IE", "cyprus": "CY", "israel": "IL",
    "jordan": "JO", "mexico": "MX", "brazil": "BR", "argentina": "AR", "peru": "PE",
    "kuala lumpur": "MY", "langkawi": "MY", "jakarta": "ID", "colombo": "LK", "taiwan": "TW",
    "sydney": "AU", "melbourne": "AU", "toronto": "CA", "vancouver": "CA", "auckland": "NZ",
    "los angeles": "US", "san francisco": "US", "las vegas": "US", "chicago": "US",
    "europe": "SCHENGEN", "schengen": "SCHENGEN",
}

COUNTRY_NAMES = {
    "AT": "Austria", "BE": "Belgium", "BG": "Bulgaria", "HR": "Croatia", "CZ": "Czechia",
    "DK": "Denmark", "EE": "Estonia", "FI": "Finland", "FR": "France", "DE": "Germany",
    "GR": "Greece", "HU": "Hungary", "IS": "Iceland", "IT": "Italy", "LV": "Latvia",
    "LI": "Liechtenstein", "LT": "Lithuania", "LU": "Luxembourg", "MT": "Malta",
    "NL": "Netherlands", "NO": "Norway", "PL": "Poland", "PT": "Portugal", "RO": "Romania",
    "SK": "Slovakia", "SI": "Slovenia", "ES": "Spain", "SE": "Sweden", "CH": "Switzerland",
    "GB": "UK", "AE": "UAE", "JP": "Japan", "VN": "Vietnam", "US": "USA",
    "TH": "Thailand", "SG": "Singapore", "MY": "Malaysia", "ID": "Indonesia", "LK": "Sri Lanka",
    "AU": "Australia", "CA": "Canada", "NZ": "New Zealand", "KR": "South Korea",
    "NP": "Nepal", "BT": "Bhutan", "MV": "Maldives", "MU": "Mauritius", "SC": "Seychelles",
    "TR": "Turkey", "EG": "Egypt", "RU": "Russia", "CN": "China", "HK": "Hong Kong", "MO": "Macau",
    "PH": "Philippines", "KH": "Cambodia", "LA": "Laos", "MM": "Myanmar", "SA": "Saudi Arabia",
    "QA": "Qatar", "OM": "Oman", "BH": "Bahrain", "KW": "Kuwait", "KE": "Kenya", "ZA": "South Africa",
    "GE": "Georgia", "AZ": "Azerbaijan", "KZ": "Kazakhstan", "UZ": "Uzbekistan", "AM": "Armenia",
    "IE": "Ireland", "CY": "Cyprus", "IL": "Israel", "JO": "Jordan", "MX": "Mexico", "BR": "Brazil",
    "AR": "Argentina", "PE": "Peru", "TW": "Taiwan",
    "SCHENGEN": "Schengen (Europe)",
}

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def find_country(text: str) -> Optional[str]:
    t = " " + re.sub(r"[^a-z ]", " ", text.lower()) + " "
    t = re.sub(r"\s+", " ", t)
    for word in sorted(COUNTRY_WORDS, key=len, reverse=True):   # longest match first
        if f" {word} " in t:
            return COUNTRY_WORDS[word]
    return None


def parse_stops(text: str) -> Optional[list[tuple[str, int]]]:
    """'France 3, Switzerland 5 nights, Dubai 2' -> [('FR',3),('CH',5),('AE',2)] in order.

    Returns None if any part has no country or no night count.
    """
    parts = [p for p in re.split(r"[,;\n]|\band\b|\bthen\b|\+", text, flags=re.I) if p.strip()]
    out: list[tuple[str, int]] = []
    for p in parts:
        country = find_country(p)
        num = re.search(r"\d+", p)
        if not country or not num or country == "SCHENGEN":
            return None
        nights = int(num.group())
        if "week" in p.lower():
            nights *= 7
        out.append((country, nights))
    # merge repeated countries that are next to each other (Paris 2, Nice 3 -> FR 5)
    merged: list[tuple[str, int]] = []
    for c, n in out:
        if merged and merged[-1][0] == c:
            merged[-1] = (c, merged[-1][1] + n)
        else:
            merged.append((c, n))
    return merged or None


def parse_stop_items(text: str) -> list[tuple[Optional[str], Optional[int], str]]:
    """Split an answer into (country or None, nights or None, raw text) items."""
    parts = [p.strip() for p in re.split(r"[,;\n]|\band\b|\bthen\b|\+|&", text, flags=re.I) if p.strip()]
    items: list[tuple[Optional[str], Optional[int], str]] = []
    for p in parts:
        num = re.search(r"\d+", p)
        nights = int(num.group()) if num else None
        if nights is not None and "week" in p.lower():
            nights *= 7
        items.append((find_country(p), nights, p))
    return items


_DATE_PATTERNS = [
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})"),
    re.compile(r"(?P<d>\d{1,2})[/.-](?P<m>\d{1,2})[/.-](?P<y>\d{2,4})"),        # Indian DD/MM/YYYY
    re.compile(r"(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+(?P<mon>[a-z]{3,9})\.?,?\s*(?P<y>\d{4})?", re.I),
    re.compile(r"(?P<mon>[a-z]{3,9})\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s*(?P<y>\d{4})?", re.I),
]


def parse_dates(text: str, today: date) -> list[date]:
    """Find dates in order of appearance. Missing year = next occurrence after today.

    A year written only once ('10 May to 24 May 2027') applies to both dates.
    """
    found: list[tuple[int, int, Optional[int], int]] = []   # (day, month, year|None, position)
    taken: list[tuple[int, int]] = []
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(text):
            if any(s <= m.start() < e for s, e in taken):
                continue
            g = m.groupdict()
            if g.get("mon"):
                key = g["mon"][:3].lower()
                if key not in MONTHS:
                    continue
                month = MONTHS[key]
            else:
                month = int(g["m"])
            day = int(g["d"])
            year = int(g["y"]) if g.get("y") else None
            if year is not None and year < 100:
                year += 2000
            if not (1 <= month <= 12 and 1 <= day <= 31):
                continue
            found.append((day, month, year, m.start()))
            taken.append((m.start(), m.end()))
    found.sort(key=lambda x: x[3])
    known_years = [y for _, _, y, _ in found if y]
    out: list[date] = []
    for day, month, year, _ in found:
        if year is None and known_years:
            year = known_years[-1]
        if year is None:
            year = today.year
            try:
                if date(year, month, day) < today:
                    year += 1
            except ValueError:
                continue
        try:
            out.append(date(year, month, day))
        except ValueError:
            continue
    # '20 Dec to 5 Jan' with one year: second date rolls into next year
    for i in range(1, len(out)):
        if out[i] < out[i - 1] and out[i].replace(year=out[i].year + 1) > out[i - 1]:
            try:
                out[i] = out[i].replace(year=out[i].year + 1)
            except ValueError:
                pass
    return out


YES = {"yes", "y", "haan", "han", "ha", "ji", "yes i have", "yep", "yeah", "हाँ", "हां", "1"}
NO = {"no", "n", "nahi", "nahin", "na", "nope", "none", "never", "नहीं", "nil", "0", "2"}


def parse_yes_no(text: str) -> Optional[bool]:
    t = text.strip().lower().rstrip(".!")
    if t in YES or t.startswith("yes"):
        return True
    if t in NO or t.startswith("no"):
        return False
    return None


def parse_choice(text: str, options: list[tuple[str, list[str]]]) -> Optional[str]:
    """options = [(value, [keywords...]), ...]. Accepts '2', '2.', '2)', 'option 2' or a keyword."""
    t = text.strip().lower().rstrip(".)!:- ")
    m = re.fullmatch(r"(?:option|no\.?|number)?\s*(\d+)", t)
    if m:
        t = m.group(1)
    if t.isdigit() and 1 <= int(t) <= len(options):
        return options[int(t) - 1][0]
    for value, words in options:
        if any(w in t for w in words):
            return value
    return None


def parse_int(text: str) -> Optional[int]:
    m = re.search(r"\d+", text)
    if m:
        return int(m.group())
    words = {"zero": 0, "none": 0, "no": 0, "one": 1, "once": 1, "two": 2, "twice": 2,
             "three": 3, "four": 4, "five": 5}
    for w, n in words.items():
        if re.search(rf"\b{w}\b", text.lower()):
            return n
    return None


def detect_hindi(text: str) -> bool:
    return bool(re.search(r"[ऀ-ॿ]", text)) or text.strip().lower() in {"hindi", "हिंदी"}
