"""Visa Agent as an MCP server: visa rules for Indian passports, with sources, for any AI assistant.

Run locally (stdio), for Claude Desktop, Claude Code, Cursor and other MCP clients:

    visa-agent-mcp

or remote (streamable HTTP), mounted by the web app at /mcp:

    https://<your-app>/mcp

What an assistant gets:
  tools      list_destinations, check_visa, get_checklist, plan_dates, explain_rule,
             verify_passport_strip, analyze_bank_statement
  resources  visa://rules (index), visa://rules/{corridor_id} (the rule file itself), visa://principles
  prompt     plan_visa

The same deterministic engine as the product answers every question. The model calling
these tools never decides a rule: it gets the answer, the official sources, and whether
a visa expert has approved the rule yet. Fees that are not confirmed come back as null,
never as a guess. Nothing sent to these tools is stored.
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import ToolAnnotations

from .conversation import parsers as P
from .rules_brain.loader import get_brain

INSTRUCTIONS = """\
Visa rules for travellers holding an Indian passport, worked out by a deterministic rules engine
and linked to official sources.

How to use:
- Call check_visa with the trip (countries with nights, dates, purpose). Countries can be ISO
  codes (FR, AE) or names (France, Dubai is not a country - use UAE).
- Show the user the visa, where to apply, fees, the dates to apply by, and the warnings.
- Always mention the sources returned, and say when a rule is still a draft (rule_status
  "draft"): it has not yet been confirmed by a visa expert against the official page.
- A fee with amount null is not confirmed. Say so; never fill in a number.
- No one can promise a visa; only the consulate decides. Do not say otherwise.
- For destinations listed in "unsupported", say there are no rules yet and suggest the
  official embassy site.
"""

mcp = MCPServer(
    "visa-agent",
    title="Visa Agent (India)",
    description="Visa rules for Indian passport holders: what visa, where to apply, fees, dates, documents, with official sources.",
    instructions=INSTRUCTIONS,
    version=__import__("visa_agent").__version__,
    website_url="https://github.com/vvXranjan/visa-agent",
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

Purpose = Literal["tourism", "business", "family_visit", "conference", "transit"]
Employment = Literal["salaried", "self_employed", "business_owner", "student", "retired", "unemployed", "homemaker"]


# ---------- inputs ----------

class StopIn(BaseModel):
    country: str = Field(description="ISO 3166 alpha-2 code (FR, AE, GB) or country name (France, UAE)")
    nights: int = Field(ge=0, le=365, description="Nights spent in this country")


class HeldVisaIn(BaseModel):
    issuer: str = Field(description="Who issued it: US, GB, SCHENGEN, CA, AU, JP, SG, KR, NZ")
    expires: date = Field(description="Expiry date, YYYY-MM-DD")
    kind: Literal["visa", "residence_permit", "green_card"] = "visa"


class PriorSchengenIn(BaseModel):
    issued: date
    validity_days: int = Field(ge=1, le=3650)


class TripIn(BaseModel):
    stops: list[StopIn] = Field(min_length=1, max_length=12, description="Countries in the order visited")
    depart: date = Field(description="Day the traveller leaves India, YYYY-MM-DD")
    return_date: date = Field(description="Day the traveller is back in India, YYYY-MM-DD")
    purpose: Purpose = "tourism"
    employment: Optional[Employment] = None
    age: Optional[int] = Field(default=None, ge=0, le=120)
    passport_expires: Optional[date] = Field(default=None, description="If unknown, assumed valid for 5+ years")
    passport_issued: Optional[date] = None
    held_visas: list[HeldVisaIn] = Field(default_factory=list, description="Valid visas or residence permits already held")
    schengen_visas_last_3_years: list[PriorSchengenIn] = Field(default_factory=list)
    past_refusal: bool = Field(default=False, description="Has any country ever refused this traveller a visa")


# ---------- outputs ----------

class FeeOut(BaseModel):
    label: str
    amount: Optional[float] = Field(description="null = not confirmed yet; never quote a number for it")
    currency: str
    applies_to: str


class SourceOut(BaseModel):
    title: str
    url: str
    official: bool = Field(description="true = government site or its appointed visa centre")


class VisaOut(BaseModel):
    destination: str
    apply_to: str = Field(description="The country whose consulate decides (for Schengen: main destination)")
    visa: str
    kind: str = Field(description="visa_free | visa_on_arrival | e_visa | embassy_visa | eta")
    channel: str
    fees: list[FeeOut]
    apply_from: Optional[date] = None
    apply_by: Optional[date] = Field(default=None, description="Last safe day to submit")
    decision_expected_by: Optional[date] = None
    documents: list[str]
    notes: list[str]
    rule_status: str = Field(description="approved = confirmed by a visa expert; draft = not yet confirmed")
    rule_version: str
    sources: list[SourceOut]


class WarningOut(BaseModel):
    code: str
    severity: str = Field(description="block | warn | info")
    message: str


class PlanOut(BaseModel):
    verdict: str = Field(description="go | at_risk | no_go | needs_expert")
    verdict_meaning: str
    visas: list[VisaOut]
    warnings: list[WarningOut]
    unsupported: list[str] = Field(description="Destinations with no rules yet")
    draft_rules_used: bool
    disclaimer: str


VERDICT_MEANING = {
    "go": "The trip works as planned if the traveller applies on time.",
    "at_risk": "It can work, but timing or the file needs attention: read the warnings.",
    "no_go": "As planned, the trip won't work. The warnings say what to change.",
    "needs_expert": "A visa expert should review this trip before anything is promised.",
}
DISCLAIMER = ("Guidance from a rules engine, not legal advice or a government service. Only the consulate decides. "
              "Check fees and documents on the official sources before applying.")


def _code(country: str) -> str:
    c = country.strip()
    if len(c) == 2 and c.isalpha():
        return c.upper()
    if c.upper() == "SCHENGEN":
        return "SCHENGEN"
    found = P.find_country(c)
    if not found:
        raise ToolError(f"Unknown country: {country!r}. Use an ISO code like FR or a country name.")
    return found


def _plan(trip: TripIn, today: Optional[date] = None) -> PlanOut:
    from .discovery.engine import DiscoveryEngine
    from .models import TripRequest
    if trip.return_date < trip.depart:
        raise ToolError("return_date is before depart")
    today = today or date.today()
    req = TripRequest.model_validate({
        "passport": {"nationality": "IN", "issued": trip.passport_issued,
                     "expires": trip.passport_expires or today.replace(year=today.year + 6)},
        "stops": [{"country": _code(s.country), "nights": s.nights, "order": i + 1} for i, s in enumerate(trip.stops)],
        "depart": trip.depart, "return": trip.return_date, "purpose": trip.purpose,
        "employment": trip.employment, "age": trip.age,
        "held_documents": [h.model_dump() for h in trip.held_visas],
        "prior_schengen_visas": [p.model_dump() for p in trip.schengen_visas_last_3_years],
        "past_refusal": trip.past_refusal, "today": today,
    })
    res = DiscoveryEngine(get_brain()).run(req)
    visas = [VisaOut(
        destination=a.destination, apply_to=a.apply_to, visa=a.option_name, kind=a.kind, channel=a.channel,
        fees=[FeeOut(label=f.label, amount=f.amount, currency=f.currency, applies_to=f.applies_to) for f in a.fees],
        apply_from=max(a.timeline.earliest_submit, today) if a.timeline.earliest_submit else None,
        apply_by=a.timeline.latest_submit,
        decision_expected_by=a.timeline.est_decision_by,
        documents=[d.label for d in a.checklist], notes=a.notes,
        rule_status=a.rule_status.value, rule_version=a.rule_version,
        sources=[SourceOut(title=s.title, url=s.url, official=s.official) for s in a.sources],
    ) for a in res.authorisations]
    return PlanOut(
        verdict=res.verdict.value, verdict_meaning=VERDICT_MEANING.get(res.verdict.value, ""),
        visas=visas, warnings=[WarningOut(code=f.code, severity=f.severity.value, message=f.message) for f in res.flags],
        unsupported=res.unsupported, draft_rules_used=res.unreviewed_rules, disclaimer=DISCLAIMER,
    )


# ---------- tools ----------

class DestinationOut(BaseModel):
    code: str
    name: str
    visa: str
    kind: str
    rule_status: str
    rule_version: str
    official_sources: int


@mcp.tool(annotations=READ_ONLY)
def list_destinations() -> list[DestinationOut]:
    """List the destinations this server has visa rules for (Indian passport), with the usual visa type
    and whether a visa expert has approved the rule yet."""
    out = []
    for c in get_brain().corridors():
        open_to_all = [o for o in c.options if o.eligible_if == "always"] or c.options
        opt = min(open_to_all, key=lambda o: o.priority)
        out.append(DestinationOut(code=c.destination, name=P.COUNTRY_NAMES.get(c.destination, c.destination).replace("the ", ""),
                                  visa=opt.name, kind=opt.kind, rule_status=c.status.value,
                                  rule_version=f"{c.id}@{c.version}", official_sources=sum(s.official for s in c.sources)))
    return out


@mcp.tool(annotations=READ_ONLY)
def check_visa(trip: TripIn) -> PlanOut:
    """Work out the visas an Indian passport holder needs for a trip: which visa, where to apply
    (for Schengen, the main destination), fees, the dates to apply between, the documents, risks
    such as the 90/180-day rule or a passport expiring too soon, and the official sources.
    Fees with amount null are not confirmed - never state a number for them."""
    return _plan(trip)


class ChecklistOut(BaseModel):
    destination: str
    visa: str
    documents: list[str]
    rule_status: str
    sources: list[SourceOut]


@mcp.tool(annotations=READ_ONLY)
def get_checklist(
    country: Annotated[str, Field(description="ISO code or name, e.g. FR, France, UAE, Japan")],
    purpose: Purpose = "tourism",
    employment: Optional[Employment] = None,
    age: Annotated[Optional[int], Field(ge=0, le=120)] = None,
) -> list[ChecklistOut]:
    """The document checklist for one destination, for this purpose and job (e.g. a salaried
    traveller needs salary slips and a leave letter; a student needs a college letter)."""
    d = date.today() + timedelta(days=60)
    plan = _plan(TripIn(stops=[StopIn(country=country, nights=7)], depart=d, return_date=d + timedelta(days=7),
                        purpose=purpose, employment=employment, age=age))
    return [ChecklistOut(destination=v.destination, visa=v.visa, documents=v.documents, rule_status=v.rule_status,
                         sources=v.sources) for v in plan.visas]


class DatesOut(BaseModel):
    destination: str
    visa: str
    apply_from: Optional[date]
    apply_by: Optional[date]
    decision_expected_by: Optional[date]
    days_until_departure: int
    warnings: list[WarningOut]


@mcp.tool(annotations=READ_ONLY)
def plan_dates(
    country: Annotated[str, Field(description="ISO code or name")],
    depart: Annotated[date, Field(description="Departure from India, YYYY-MM-DD")],
    nights: Annotated[int, Field(ge=1, le=180)] = 7,
) -> list[DatesOut]:
    """When to apply: the earliest and last safe day to submit, and when a decision is expected,
    including typical appointment waits at Indian visa centres."""
    plan = _plan(TripIn(stops=[StopIn(country=country, nights=nights)], depart=depart,
                        return_date=depart + timedelta(days=nights)))
    timing = [w for w in plan.warnings if w.code in ("too_late", "too_early", "no_slot_before_departure", "tight_timeline", "decision_after_departure", "slot_risk")]
    return [DatesOut(destination=v.destination, visa=v.visa, apply_from=v.apply_from, apply_by=v.apply_by,
                     decision_expected_by=v.decision_expected_by, days_until_departure=(depart - date.today()).days,
                     warnings=timing) for v in plan.visas]


class OptionOut(BaseModel):
    id: str
    name: str
    kind: str
    who_can_use_it: str = Field(description="The eligibility condition, in the rule language")
    max_stay_days: Optional[int]
    purposes: list[str]
    channel: str
    fees: list[FeeOut]
    processing_days_typical: Optional[int]
    documents: list[str]
    notes: list[str]


class RuleOut(BaseModel):
    corridor: str
    version: int
    destination: str
    status: str
    approved_by: Optional[str]
    passport_valid_months_after_return: int
    passport_max_age_years: Optional[int]
    options: list[OptionOut]
    notes: list[str]
    sources: list[SourceOut]


@mcp.tool(annotations=READ_ONLY)
def explain_rule(country: Annotated[str, Field(description="ISO code or name; use SCHENGEN or any Schengen country for the Schengen rule")]) -> RuleOut:
    """The full rule for a destination: every visa option and who can use it, fees, processing
    time, passport validity, notes, sources, version, and whether a visa expert approved it."""
    from .rules_brain.loader import SCHENGEN
    code = _code(country)
    brain = get_brain()
    c = brain.get("IN", "SCHENGEN" if code in SCHENGEN else code)
    if c is None:
        raise ToolError(f"No rules for {country} yet. Covered: {', '.join(x.destination for x in brain.corridors())}.")
    return RuleOut(
        corridor=c.id, version=c.version, destination=c.destination, status=c.status.value, approved_by=c.approved_by,
        passport_valid_months_after_return=c.passport.months_after_return, passport_max_age_years=c.passport.max_age_years,
        options=[OptionOut(id=o.id, name=o.name, kind=o.kind, who_can_use_it=o.eligible_if, max_stay_days=o.max_stay_days,
                           purposes=o.purposes, channel=o.channel,
                           fees=[FeeOut(label=f.label, amount=f.amount, currency=f.currency, applies_to=f.applies_to) for f in o.fees],
                           processing_days_typical=o.timing.processing_days_typical,
                           documents=[d.label for d in o.documents], notes=o.notes) for o in c.options],
        notes=c.notes, sources=[SourceOut(title=s.title, url=s.url, official=s.official) for s in c.sources],
    )


class PassportOut(BaseModel):
    valid: bool = Field(description="All five ICAO check digits pass")
    checks: dict[str, bool]
    surname: Optional[str] = None
    given_names: Optional[str] = None
    passport_number: Optional[str] = None
    nationality: Optional[str] = None
    birth_date: Optional[date] = None
    sex: Optional[str] = None
    expiry_date: Optional[date] = None
    expired: Optional[bool] = None
    repaired: bool = Field(default=False, description="An OCR-style slip was corrected; the check digits confirm it")
    problem: Optional[str] = None


@mcp.tool(annotations=READ_ONLY)
def verify_passport_strip(
    line1: Annotated[str, Field(description="First line of the machine-readable zone (starts with P<)")],
    line2: Annotated[str, Field(description="Second line (passport number, dates, check digits)")],
) -> PassportOut:
    """Read and verify the two machine-readable lines at the bottom of a passport photo page
    (ICAO 9303 TD3). Checks all five check digits, fixes common OCR slips only when the check digits
    confirm the fix, and says whether the passport has expired. Nothing is stored or logged."""
    from .collection.mrz import MRZError, clean_line
    from .collection.passport import parse_with_repair
    try:
        m = parse_with_repair(line1, line2)
    except MRZError as e:
        return PassportOut(valid=False, checks={}, problem=str(e))
    repaired = clean_line(line2) != _line2(m)
    return PassportOut(valid=m.valid, checks=m.checks, surname=m.surname, given_names=m.given_names,
                       passport_number=m.passport_number, nationality=m.nationality, birth_date=m.birth_date, sex=m.sex,
                       expiry_date=m.expiry_date, expired=m.expiry_date < date.today(), repaired=repaired and m.valid,
                       problem=None if m.valid else "check digits failed: a character was misread or the strip was altered")


def _line2(m) -> str:
    from .llm.vision import _line2_from
    return _line2_from(m)


class StatementOut(BaseModel):
    read: bool
    transactions: int = 0
    period_days: Optional[int] = None
    average_daily_balance_inr: Optional[int] = None
    minimum_balance_inr: Optional[int] = None
    closing_balance_inr: Optional[int] = None
    salary_credits: int = 0
    large_recent_credits: list[dict] = Field(default_factory=list)
    bounced_or_returned: int = 0
    findings: list[dict] = Field(default_factory=list)
    note: Optional[str] = None


@mcp.tool(annotations=READ_ONLY)
def analyze_bank_statement(
    statement_text: Annotated[str, Field(description="Text of an Indian bank statement (copied from the PDF), "
                                                     "one transaction per line: date, narration, amount, balance")],
    employment: Optional[Employment] = None,
) -> StatementOut:
    """Read a bank statement the way a visa officer does: average daily balance (not just the
    closing balance), salary credits, large deposits just before applying ("parked funds"),
    and bounced payments. Nothing is stored or logged."""
    from .collection.statement_analysis import analyse
    if len(statement_text) > 500_000:
        raise ToolError("Statement text is too long (500,000 characters at most).")
    s = analyse(statement_text).summary(employment=employment)
    if not s.get("read"):
        return StatementOut(read=False, transactions=s.get("transactions", 0), note=s.get("note"))
    return StatementOut(read=True, transactions=s["transactions"], period_days=s["period_days"],
                        average_daily_balance_inr=s["average_daily_balance_inr"], minimum_balance_inr=s["minimum_balance_inr"],
                        closing_balance_inr=s["closing_balance_inr"], salary_credits=len(s["salary_credits"]),
                        large_recent_credits=s["large_recent_credits"], bounced_or_returned=len(s["bounced_or_returned"]),
                        findings=s["findings"])


# ---------- resources ----------

def _rules_dir() -> Path:
    from .rules_brain.loader import default_rules_dir
    return default_rules_dir() / "corridors"


@mcp.resource("visa://rules", name="rules-index", title="Visa rules index", mime_type="application/json",
              description="Every destination rule: id, version, status, sources")
def rules_index() -> str:
    import json
    return json.dumps([{"uri": f"visa://rules/{c.id}", "destination": c.destination, "version": c.version,
                        "status": c.status.value, "approved_by": c.approved_by,
                        "sources": [{"url": s.url, "official": s.official} for s in c.sources]}
                       for c in get_brain().corridors()], indent=2)


@mcp.resource("visa://rules/{corridor_id}", name="rule", title="Visa rule file", mime_type="application/yaml",
              description="The rule file itself (YAML), as a visa expert reviews it")
def rule_file(corridor_id: str) -> str:
    ids = {c.id for c in get_brain().corridors()}
    if corridor_id not in ids:
        raise ResourceError(f"Unknown rule {corridor_id!r}. Known: {', '.join(sorted(ids))}")
    for p in _rules_dir().glob("*.yaml"):
        text = p.read_text(encoding="utf-8")
        if f"id: {corridor_id}" in text:
            return text
    raise ResourceError(f"Rule file for {corridor_id} not found")


@mcp.resource("visa://principles", name="principles", title="How this server decides", mime_type="text/markdown")
def principles() -> str:
    return """# How Visa Agent decides

1. Rules live in versioned YAML files, one per destination, each citing its sources.
2. A deterministic engine applies them. No language model decides a visa rule.
3. Every rule starts as a draft. A named visa expert checks it against the official page and approves it;
   an approved rule must cite at least one government source.
4. Fees that sources disagree on have no amount (null) until confirmed. Nothing is guessed.
5. Model output (e.g. reading a passport photo) is used only after code verifies it (ICAO check digits).
6. Only the consulate decides a visa. Nothing here is a promise of approval.
"""


# ---------- prompt ----------

@mcp.prompt(name="plan_visa", title="Plan the visas for a trip")
def plan_visa(trip: Annotated[str, Field(description="The trip in plain words, e.g. 'Paris 5 nights and Zurich 3 in May, tourism'")]) -> str:
    return (f"Plan the visas for this trip by an Indian passport holder: {trip}\n\n"
            "1. Turn it into stops with nights, dates and a purpose (ask me if something essential is missing).\n"
            "2. Call check_visa.\n"
            "3. Answer with: the visa(s), where to apply, fees (say 'not confirmed' for null amounts), the last day to "
            "apply, the key documents, every warning, and the official sources. Mention if any rule is a draft.")


# ---------- remote (streamable HTTP) ----------

def http_app():
    """Starlette app for /mcp: stateless JSON responses, fit for serverless hosting."""
    from mcp.server.transport_security import TransportSecuritySettings
    from .db import on_serverless
    hosts = [h.strip() for h in os.environ.get("VISA_AGENT_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if hosts:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts)
    elif on_serverless():
        # Public, stateless, no cookies or sessions: DNS rebinding has nothing to reach.
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    else:
        security = None
    return mcp.streamable_http_app(streamable_http_path="/", json_response=True, stateless_http=True,
                                   transport_security=security, max_request_body_size=1_000_000)


def main() -> None:
    """Entry point for `visa-agent-mcp` (stdio)."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
