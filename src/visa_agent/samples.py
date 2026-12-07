"""Synthetic documents: realistic shape, fake people.

Used by the tests, the evaluation set (`visa-agent eval`) and the public demo,
so nobody ever has to upload a real passport to try the product. Every sample
says SAMPLE on it.
"""
from __future__ import annotations

import io
import random
from datetime import date, timedelta
from typing import Optional

from .collection.mrz import check_digit


def mrz_lines(surname: str, given: str, number: str, dob: date, expiry: date, sex: str = "M",
              nat: str = "IND") -> tuple[str, str]:
    """A valid ICAO 9303 TD3 strip (passport), check digits included."""
    l1 = f"P<{nat}{surname.upper()}<<{given.upper().replace(' ', '<')}".ljust(44, "<")[:44]
    num = number.ljust(9, "<")
    d, e = dob.strftime("%y%m%d"), expiry.strftime("%y%m%d")
    body = num + check_digit(num) + nat + d + check_digit(d) + sex + e + check_digit(e) + "<" * 14 + "<"
    composite = body[0:10] + body[13:20] + body[21:43]
    return l1, body + check_digit(composite)


def _pdf(lines: list[str], title: str = "") -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(title or "Sample document")
    y = 800
    c.setFont("Helvetica", 9)
    for line in lines:
        if y < 50:
            c.showPage(); c.setFont("Helvetica", 9); y = 800
        c.drawString(36, y, line)
        y -= 13
    c.setFont("Helvetica-Bold", 40); c.setFillGray(0.85)
    c.drawString(180, 420, "SAMPLE")
    c.save()
    return buf.getvalue()


def statement_lines(holder: str = "RAHUL KUMAR SHARMA", end: Optional[date] = None, months: int = 3,
                    salary: float = 85000, opening: float = 160000, parked: Optional[float] = None,
                    bounce: bool = False, seed: int = 7, bank: str = "Sample Bank") -> list[str]:
    """A bank statement in the common Indian layout: date, narration, amount, running balance."""
    rng = random.Random(seed)
    end = end or date.today() - timedelta(days=3)
    start = end - timedelta(days=30 * months)
    lines = [f"{bank} - Account Statement (SAMPLE)", f"Account Holder Name: {holder}",
             "Account No: XXXXXXXX4417   Branch: Connaught Place, New Delhi",
             f"Statement Period: {start:%d/%m/%Y} to {end:%d/%m/%Y}",
             "Date        Narration                              Amount        Balance",
             f"{start:%d/%m/%Y}  Opening Balance                                       {opening:,.2f}"]
    bal = opening
    day = start + timedelta(days=1)
    shops = ["UPI/DR/BIGBASKET", "UPI/DR/SWIGGY", "POS/RELIANCE FRESH", "ATM WDL/CP NEW DELHI", "UPI/DR/IRCTC",
             "NACH/DR/LIC PREMIUM", "UPI/DR/ELECTRICITY BSES", "UPI/DR/AIRTEL"]
    while day <= end:
        if day.day == 1:
            bal += salary
            lines.append(f"{day:%d/%m/%Y}  NEFT/CR/SALARY/ACME TECH PVT LTD        {salary:,.2f}   {bal:,.2f}")
        if parked and day == end - timedelta(days=9):
            bal += parked
            lines.append(f"{day:%d/%m/%Y}  IMPS/CR/TRANSFER FROM R VERMA          {parked:,.2f}   {bal:,.2f}")
        if bounce and day == start + timedelta(days=20):
            lines.append(f"{day:%d/%m/%Y}  ECS RET CHG INSUFFICIENT FUNDS           590.00   {bal - 590:,.2f}")
            bal -= 590
        for _ in range(rng.choice([0, 0, 1, 1, 2])):
            amt = round(rng.uniform(150, 4500), 2)
            bal -= amt
            lines.append(f"{day:%d/%m/%Y}  {rng.choice(shops):38} {amt:,.2f}   {bal:,.2f}")
        day += timedelta(days=1)
    lines.append(f"Closing Balance: INR {bal:,.2f}")
    return lines


def statement_pdf(**kw) -> bytes:
    return _pdf(statement_lines(**kw), "Sample bank statement")


def letter_pdf(title: str, body: list[str]) -> bytes:
    return _pdf([title, ""] + body, title)


def photo_png(w: int = 600, h: int = 771) -> bytes:
    """A 35 x 45 mm shaped portrait on a plain light background (a drawn face, not a person)."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (w, h), (246, 246, 244))
    d = ImageDraw.Draw(img)
    d.ellipse((w * .3, h * .18, w * .7, h * .66), fill=(198, 158, 128))
    d.rectangle((w * .15, h * .74, w * .85, h), fill=(40, 52, 84))
    d.text((10, 10), "SAMPLE", fill=(180, 180, 180))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _font(size: int):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)       # scalable font, Pillow 10.1+
    except TypeError:
        return ImageFont.load_default()


def passport_png(l1: str, l2: str) -> bytes:
    """A passport photo page laid out like the real one: printed fields on the right, the
    machine-readable strip at the bottom in fixed-width characters. Marked SAMPLE, not valid."""
    from PIL import Image, ImageDraw
    from .collection.mrz import parse_td3
    m = parse_td3(l1, l2)
    W, H = 1400, 980
    img = Image.new("RGB", (W, H), (233, 238, 229))
    d = ImageDraw.Draw(img)
    small, mid, big, mrz = _font(22), _font(30), _font(34), _font(40)
    d.text((60, 40), "REPUBLIC OF INDIA", font=big, fill=(25, 40, 80))
    d.text((60, 86), "SAMPLE - NOT A VALID PASSPORT", font=small, fill=(160, 40, 40))
    d.rectangle((60, 150, 400, 590), fill=(205, 200, 190), outline=(150, 150, 150))
    d.text((150, 360), "PHOTO", font=mid, fill=(120, 120, 120))
    rows = [("Type", "P"), ("Country Code", m.issuing_country), ("Passport No.", m.passport_number),
            ("Surname", m.surname), ("Given Name(s)", m.given_names), ("Nationality", "INDIAN"),
            ("Sex", m.sex), ("Date of Birth", m.birth_date.strftime("%d/%m/%Y")),
            ("Date of Expiry", m.expiry_date.strftime("%d/%m/%Y"))]
    y = 150
    for label, value in rows:
        d.text((460, y), label, font=small, fill=(90, 90, 90))
        d.text((460, y + 24), str(value), font=mid, fill=(10, 10, 10))
        y += 66
    # Machine-readable zone: each character in its own fixed-width cell, like OCR-B.
    cell = (W - 120) / 44
    for row, line in enumerate((l1, l2)):
        for i, ch in enumerate(line):
            d.text((60 + i * cell, 790 + row * 70), ch, font=mrz, fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


SAMPLE_PERSON = {"surname": "SHARMA", "given": "RAHUL KUMAR", "number": "Z1234567", "sex": "M"}


def sample_for(doc_id: str, *, today: Optional[date] = None, trip: Optional[dict] = None) -> tuple[str, bytes, str]:
    """(filename, bytes, mime) of a sample for any document id on a checklist."""
    today = today or date.today()
    name = f"{SAMPLE_PERSON['given']} {SAMPLE_PERSON['surname']}"
    if doc_id == "photo":
        return "sample-photo.png", photo_png(), "image/png"
    if doc_id == "passport":
        l1, l2 = mrz_lines(SAMPLE_PERSON["surname"], SAMPLE_PERSON["given"], SAMPLE_PERSON["number"],
                           date(1992, 3, 15), today.replace(year=today.year + 6))
        return "sample-passport.png", passport_png(l1, l2), "image/png"
    if doc_id == "bank_statement":
        return "sample-statement.pdf", statement_pdf(holder=name, end=today - timedelta(days=2)), "application/pdf"
    stops = ", ".join(f"{c} ({n} nights)" for c, n in (trip or {}).get("stops", [])) or "the trip"
    bodies = {
        "salary_slips": ["ACME TECH PVT LTD - Salary slip (SAMPLE)", f"Employee: {name}",
                         "Net pay: Rs 85,000.00 for each of the last 3 months"],
        "employer_leave_letter": ["ACME TECH PVT LTD (SAMPLE)", f"This is to certify that {name} is employed with us",
                                  f"and has been granted leave for {stops}. He will resume duty after the trip."],
        "itr": ["Income Tax Return acknowledgement ITR-V (SAMPLE)", f"Name: {name}", "Assessment years 2024-25, 2025-26"],
        "insurance": ["Travel insurance policy (SAMPLE)", f"Insured: {name}", f"Cover: medical EUR 30,000 for {stops}"],
        "itinerary": ["Day-wise travel plan and flight reservation (SAMPLE)", f"Traveller: {name}", f"Route: {stops}"],
        "accommodation": ["Hotel booking confirmations (SAMPLE)", f"Guest: {name}", f"Nights: {stops}"],
    }
    body = bodies.get(doc_id, [f"Sample document: {doc_id.replace('_', ' ')}", f"For: {name}"])
    return f"sample-{doc_id}.pdf", letter_pdf(body[0], body[1:]), "application/pdf"
