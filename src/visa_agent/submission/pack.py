"""Submission agent: turns an approved case into a submission pack.

The pack has four parts:
  1. Checklist in the order the consulate wants it, with each document's status
  2. Cover letter (drafted from the case; the expert edits it; the customer signs it)
  3. Day-wise itinerary
  4. Application form data sheet: every form field with its value and where it came from.
     Fields we don't know are marked TO FILL so nobody guesses.

We do not submit to government portals automatically. The expert (or the customer)
copies the data sheet into the official form. Portal automation comes later, after
legal review of each portal's terms.
"""
from __future__ import annotations

import io
from datetime import date, timedelta
from typing import Optional

from ..conversation.parsers import COUNTRY_NAMES

TO_FILL = "TO FILL"

PURPOSE_WORDS = {"tourism": "Tourism", "business": "Business", "family_visit": "Visiting family or friends",
                 "conference": "Conference / event"}
JOB_WORDS = {"salaried": "Employee", "self_employed": "Self-employed", "business_owner": "Business owner",
             "student": "Student", "retired": "Retired", "homemaker": "Homemaker", "unemployed": "Not employed"}

# Order most consulates in India ask for (verify per consulate before launch).
CONSULATE_ORDER = ["application_form", "photo", "passport", "insurance", "itinerary", "accommodation",
                   "bank_statement", "salary_slips", "itr", "employer_leave_letter", "business_proof",
                   "student_letter", "pension_proof", "sponsor_letter", "minor_consent", "refusal_explanation",
                   "cover_letter"]


def _name(code: Optional[str]) -> str:
    return COUNTRY_NAMES.get(code or "", code or "")


def _fmt(iso: Optional[str]) -> str:
    return date.fromisoformat(iso).strftime("%d/%m/%Y") if iso else TO_FILL


def _passport_fields(s) -> dict:
    for i in (s.collection or {}).get("items", []):
        if i["id"] == "passport":
            return i.get("fields") or {}
    return {}


def _main_auth(s) -> dict:
    auths = [a for a in (s.last_result or {}).get("authorisations", []) if a["kind"] != "visa_free"]
    return auths[0] if auths else {}


def form_fields(s, overrides: Optional[dict] = None) -> list[dict]:
    """Every field with value + source: passport | chat | rules | expert | to_fill."""
    p = _passport_fields(s)
    d = s.data
    a = _main_auth(s)
    stops = d.get("stops", [])
    first_entry = next((c for c, _ in stops if a.get("destination") != "SCHENGEN" or c in _schengen()), None)
    held_prev = d.get("schengen_used")
    rows: list[tuple[str, str, Optional[str], str]] = [
        ("surname", "Surname (family name)", p.get("surname"), "passport"),
        ("given_names", "First name(s)", p.get("given_names"), "passport"),
        ("birth_date", "Date of birth", _fmt(p.get("birth_date")) if p.get("birth_date") else None, "passport"),
        ("birth_place", "Place and country of birth", None, "to_fill"),
        ("nationality", "Current nationality", "Indian" if p.get("nationality", "IND") == "IND" else p.get("nationality"), "passport"),
        ("sex", "Sex", {"M": "Male", "F": "Female"}.get(p.get("sex", ""), None), "passport"),
        ("civil_status", "Civil status", None, "to_fill"),
        ("doc_type", "Type of travel document", "Ordinary passport", "rules"),
        ("passport_number", "Travel document number", p.get("passport_number"), "passport"),
        ("issue_date", "Date of issue", _fmt(d.get("passport_issued")) if d.get("passport_issued") else None, "chat"),
        ("expiry_date", "Valid until", _fmt(p.get("expiry_date") or d.get("passport_expires")), "passport" if p.get("expiry_date") else "chat"),
        ("issued_by", "Issued by (country)", "India", "rules"),
        ("home_address", "Home address", None, "to_fill"),
        ("email", "Email address", None, "to_fill"),
        ("phone", "Telephone", s.user_id if s.user_id.isdigit() else None, "chat"),
        ("occupation", "Current occupation", JOB_WORDS.get(d.get("employment", "")), "chat"),
        ("employer", "Employer / school: name, address, phone", None, "to_fill"),
        ("purpose", "Main purpose of the journey", PURPOSE_WORDS.get(d.get("purpose", "")), "chat"),
        ("main_destination", "Country of main destination", _name(a.get("apply_to")), "rules"),
        ("first_entry", "Country of first entry", _name(first_entry), "chat"),
        ("entries", "Number of entries requested", "Multiple" if (held_prev or 0) >= 2 else "Single", "rules"),
        ("arrival", "Intended date of arrival", _fmt(d.get("depart")), "chat"),
        ("departure", "Intended date of departure", _fmt(d.get("return")), "chat"),
        ("previous_visas", "Schengen visas in the last 3 years", str(held_prev) if held_prev is not None else None, "chat"),
        ("accommodation", "Hotel(s) or host: name, address", None, "to_fill"),
        ("costs", "Cost of travel covered by", "Applicant", "chat"),
    ]
    if a.get("destination") != "SCHENGEN":
        drop = {"main_destination", "first_entry", "entries", "previous_visas"}
        rows = [r for r in rows if r[0] not in drop]
    overrides = overrides or {}
    out = []
    for key, label, value, source in rows:
        if overrides.get(key):
            out.append({"key": key, "label": label, "value": overrides[key], "source": "expert"})
        elif value:
            out.append({"key": key, "label": label, "value": value, "source": source})
        else:
            out.append({"key": key, "label": label, "value": TO_FILL, "source": "to_fill"})
    return out


def _schengen() -> set:
    from ..rules_brain.loader import SCHENGEN
    return SCHENGEN


def itinerary(s) -> list[dict]:
    d = s.data
    if not d.get("depart") or not d.get("stops"):
        return []
    day = date.fromisoformat(d["depart"])
    end = date.fromisoformat(d["return"])
    rows = [{"date": day.isoformat(), "plan": f"Fly from India to {_name(d['stops'][0][0])}"}]
    for i, (country, nights) in enumerate(d["stops"]):
        for n in range(nights):
            if day >= end:
                break
            if n > 0 or i > 0:
                rows.append({"date": day.isoformat(),
                             "plan": (f"Travel to {_name(country)}" if n == 0 else f"Stay in {_name(country)}: sightseeing")})
            day += timedelta(days=1)
    rows.append({"date": end.isoformat(), "plan": "Fly back to India"})
    # one row per date
    seen, uniq = set(), []
    for r in rows:
        if r["date"] not in seen:
            uniq.append(r)
            seen.add(r["date"])
    return uniq


def draft_cover_letter(s, fields: list[dict]) -> str:
    f = {x["key"]: x["value"] for x in fields}
    a = _main_auth(s)
    d = s.data
    name = " ".join(w.title() for w in f"{f.get('given_names', '')} {f.get('surname', '')}".split() if w != TO_FILL) or "[Full name]"
    country = _name(a.get("apply_to")) or "[Country]"
    route = ", ".join(f"{_name(c)} ({n} nights)" for c, n in d.get("stops", []))
    purpose = (f.get("purpose") or "tourism").lower()
    job = f.get("occupation", "")
    employer = f.get("employer") if f.get("employer") != TO_FILL else "[employer name]"
    start, end = f.get("arrival", ""), f.get("departure", "")
    job_line = {
        "Employee": f"I work at {employer}, which has approved my leave for these dates (letter attached).",
        "Self-employed": "I am self-employed; my income tax returns and business documents are attached.",
        "Business owner": "I run my own business; my income tax returns and business registration are attached.",
        "Student": "I am a student; my letter from my institution is attached.",
        "Retired": "I am retired; my pension details are attached.",
    }.get(job, "My financial support and sponsor documents are attached.")
    return f"""To
The Visa Officer
Embassy / Consulate of {country}
[City], India

Date: {date.today():%d %B %Y}

Subject: Application for a short-stay visa ({purpose}) from {start} to {end}

Dear Sir or Madam,

I, {name}, holder of Indian passport number {f.get('passport_number', '[number]')}, am applying for a short-stay visa for {purpose}.

I plan to travel from {start} to {end}, visiting {route}. {country} is my main destination, where I will spend the longest part of my stay. My day-wise itinerary, flight reservation, hotel bookings and travel medical insurance are attached.

{job_line} I will pay for this trip myself; my bank statements are attached.

I have strong ties to India and will return before my visa expires. My return flight is booked for {end}.

I request you to kindly consider my application. Please contact me if you need any more information.

Yours faithfully,

{name}
[Signature]
[Phone] [Email]
"""


def fill_placeholders(letter: str, fields: list[dict]) -> str:
    """Put the expert's answers into the letter's [placeholders] they left untouched."""
    f = {x["key"]: x["value"] for x in fields if x["value"] != TO_FILL}
    swaps = {"[employer name]": f.get("employer", "").split(",")[0].strip(),
             "[Phone]": f.get("phone", ""), "[Email]": f.get("email", "")}
    for placeholder, value in swaps.items():
        if value:
            letter = letter.replace(placeholder, value)
    return letter


def checklist_in_order(s) -> list[dict]:
    items = {i["id"]: i for i in (s.collection or {}).get("items", [])}
    ordered = [items[k] for k in CONSULATE_ORDER if k in items] + [i for k, i in items.items() if k not in CONSULATE_ORDER]
    return [{"label": i["label"], "status": "prepared by us" if i.get("prepared_by_us")
             else ("approved" if (i.get("expert") or {}).get("decision") == "approved" else i["status"])} for i in ordered]


def build_pdf(s, fields: list[dict], letter: str, expert: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    navy = colors.HexColor("#1b2a4a")
    st = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=st["Heading1"], textColor=navy, fontSize=18, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=st["Heading2"], textColor=navy, fontSize=13, spaceBefore=6)
    body = ParagraphStyle("b", parent=st["BodyText"], fontSize=10.5, leading=15)
    small = ParagraphStyle("s", parent=body, fontSize=9, textColor=colors.HexColor("#5d6a7e"))
    a = _main_auth(s)
    case = s.collection["case"]

    def table(rows, widths, header=True):
        t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
        style = [("FONT", (0, 0), (-1, -1), "Helvetica", 9.5), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#d6dde6")),
                 ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 5)]
        if header:
            style += [("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9.5), ("TEXTCOLOR", (0, 0), (-1, 0), navy)]
        t.setStyle(TableStyle(style))
        return t

    story = [Paragraph("Visa submission pack", h1),
             Paragraph(escape(f"{a.get('option_name', '')}. Apply to {_name(a.get('apply_to'))}. "
                              f"Case {case['id']}. Prepared {date.today():%d %b %Y}, reviewed by {expert.rstrip('.')}."), small),
             Spacer(1, 8), Paragraph("1. Documents, in the order to submit them", h2)]
    rows = [["#", "Document", "Status"]] + [[str(k + 1), Paragraph(escape(r["label"]), body), r["status"]]
                                            for k, r in enumerate(checklist_in_order(s))]
    story += [table(rows, [10 * mm, 120 * mm, 40 * mm]), PageBreak(),
              Paragraph("2. Cover letter (check, then sign)", h2)]
    for para in letter.strip().split("\n\n"):
        story.append(Paragraph(escape(para).replace("\n", "<br/>"), body))
        story.append(Spacer(1, 6))
    story += [PageBreak(), Paragraph("3. Day-wise itinerary", h2)]
    it = [["Date", "Plan"]] + [[date.fromisoformat(r["date"]).strftime("%a %d %b %Y"), r["plan"]] for r in itinerary(s)]
    story += [table(it, [40 * mm, 130 * mm]), Spacer(1, 6),
              Paragraph("Add hotel names and cities for each night before printing.", small),
              PageBreak(), Paragraph("4. Application form data", h2),
              Paragraph("Copy these into the official form. Fields marked TO FILL need the customer's answer.", small),
              Spacer(1, 6)]
    fr = [["Field", "Value", "From"]]
    for f in fields:
        val = Paragraph(f"<font color='#c2362f'><b>{TO_FILL}</b></font>" if f["value"] == TO_FILL else escape(str(f["value"])), body)
        fr.append([Paragraph(escape(f["label"]), body), val, f["source"].replace("_", " ")])
    story.append(table(fr, [65 * mm, 80 * mm, 25 * mm]))

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                      bottomMargin=16 * mm, title="Visa submission pack").build(story)
    return buf.getvalue()
