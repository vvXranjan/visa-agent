"""Core data models shared by every agent."""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


# ---------- Rules Brain ----------

class ReviewStatus(str, Enum):
    DRAFT = "draft"          # written from research, not yet checked by a visa expert
    APPROVED = "approved"    # checked against the official source by a named expert


# Government and treaty bodies whose pages count as the official word on a rule.
OFFICIAL_DOMAINS = (
    ".gov", ".gov.in", ".nic.in", ".gov.uk", ".europa.eu", ".go.jp", ".gov.vn", ".gov.ae", ".ae.gov",
    ".gov.np", ".gov.bt", ".gov.sg", ".go.th", ".gov.au", ".gc.ca", ".canada.ca", ".gov.my", ".go.id", ".gov.lk",
    ".u.ae", ".state.gov", ".vfsglobal.com", ".tlscontact.com", ".bls.gov.in",
)


def is_official(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    return any(host == d.lstrip(".") or host.endswith(d) for d in OFFICIAL_DOMAINS)


class Source(BaseModel):
    url: str
    title: str = ""
    checked_on: Optional[date] = None

    @property
    def official(self) -> bool:
        """Government (or its appointed visa centre). Everything else is a secondary source:
        useful to notice a change, never enough on its own to approve a rule."""
        return is_official(self.url)


class SourceRef(BaseModel):
    url: str
    title: str
    official: bool
    checked_on: Optional[date] = None


class Fee(BaseModel):
    label: str
    amount: Optional[float] = None    # None = not confirmed yet; never quote it
    currency: str
    applies_to: str = "adult"   # adult | child_6_12 | child_under_6 | all
    note: str = ""


class DocumentRequirement(BaseModel):
    id: str
    label: str
    # Simple condition language: "employment == salaried", "age < 18", "always"
    when: str = "always"
    detail: str = ""


class ValidityRule(BaseModel):
    months_after_return: int = 6
    max_age_years: Optional[int] = None      # passport issued within N years
    min_blank_pages: int = 2


class TimingRule(BaseModel):
    earliest_submit_days_before: Optional[int] = None
    latest_submit_days_before: Optional[int] = None
    # When to file if there is no legal earliest date (e-visas often expire if issued too early)
    recommended_submit_days_before: Optional[int] = None
    processing_days_typical: Optional[int] = None
    processing_days_max: Optional[int] = None


class TrackingPage(BaseModel):
    """Where a customer checks this visa's progress on an official (or officially appointed) site.

    We link to these pages; we never fetch them for the customer. Most sit behind a CAPTCHA or the
    customer's own reference, and their terms don't allow automated access."""
    name: str                          # e.g. "VFS Global: track your application"
    url: str
    needs: list[str] = Field(default_factory=list)      # what the page asks for, in plain words
    applies_to: list[str] = Field(default_factory=lambda: ["all"])   # apply_to country codes, or all
    confirmed: bool = True             # False = follows the site's usual address pattern; an expert confirms
    note: str = ""


class VisaOption(BaseModel):
    """One way to enter a destination: e-visa, visa-on-arrival, sticker visa..."""
    id: str
    kind: Literal["visa_free", "visa_on_arrival", "e_visa", "embassy_visa", "eta"]
    name: str
    max_stay_days: Optional[int] = None
    purposes: list[str] = Field(default_factory=lambda: ["tourism"])
    # Eligibility condition, e.g. "holds_any(US,GB,SCHENGEN,JP,KR,AU,CA,SG,NZ)"
    eligible_if: str = "always"
    channel: str = ""                  # e.g. "VFS Global", "Government e-visa portal"
    fees: list[Fee] = Field(default_factory=list)
    timing: TimingRule = Field(default_factory=TimingRule)
    documents: list[DocumentRequirement] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    tracking: list[TrackingPage] = Field(default_factory=list)
    priority: int = 100                # lower = preferred when several options fit


class Corridor(BaseModel):
    """All rules for one nationality -> destination pair."""
    id: str
    version: int
    nationality: str                   # ISO-3166 alpha-2, e.g. "IN"
    destination: str                   # ISO alpha-2, or "SCHENGEN"
    status: ReviewStatus
    approved_by: Optional[str] = None
    passport: ValidityRule = Field(default_factory=ValidityRule)
    options: list[VisaOption]
    refusal_rate_pct: Optional[dict[str, float]] = None   # per country, for India applicants
    sources: list[Source]
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "Corridor":
        if not self.sources:
            raise ValueError(f"corridor {self.id}: every corridor needs at least one source")
        if self.status == ReviewStatus.APPROVED and not self.approved_by:
            raise ValueError(f"corridor {self.id}: approved corridors need approved_by")
        if self.status == ReviewStatus.APPROVED and not any(s.official for s in self.sources):
            raise ValueError(f"corridor {self.id}: approved corridors need at least one official (government) source")
        ids = [o.id for o in self.options]
        if len(ids) != len(set(ids)):
            raise ValueError(f"corridor {self.id}: duplicate option ids")
        return self


# ---------- Customer input ----------

Employment = Literal["salaried", "self_employed", "business_owner", "student", "retired", "unemployed", "homemaker"]


class Stop(BaseModel):
    country: str          # ISO alpha-2
    nights: int = Field(ge=0)
    order: int = Field(ge=1, description="1 = first country entered")


class HeldDocument(BaseModel):
    """A visa or residence permit the traveller already holds."""
    issuer: str           # ISO alpha-2 or "SCHENGEN"
    kind: Literal["visa", "residence_permit", "green_card"] = "visa"
    expires: date
    used: bool = True


class PriorSchengenVisa(BaseModel):
    issued: date
    validity_days: int
    lawfully_used: bool = True


class Passport(BaseModel):
    nationality: str = "IN"
    number: Optional[str] = None
    issued: Optional[date] = None
    expires: date
    blank_pages: Optional[int] = None


class TripRequest(BaseModel):
    passport: Passport
    residence_country: str = "IN"
    residence_city: Optional[str] = None
    stops: list[Stop]
    depart: date
    return_: date = Field(alias="return")
    purpose: str = "tourism"
    employment: Optional[Employment] = None
    age: Optional[int] = None
    held_documents: list[HeldDocument] = Field(default_factory=list)
    prior_schengen_visas: list[PriorSchengenVisa] = Field(default_factory=list)
    past_refusal: bool = False
    today: Optional[date] = None   # for testing and replay; defaults to date.today()

    model_config = {"populate_by_name": True}

    @field_validator("stops")
    @classmethod
    def _stops_not_empty(cls, v: list[Stop]) -> list[Stop]:
        if not v:
            raise ValueError("at least one stop is required")
        return v

    @model_validator(mode="after")
    def _dates(self) -> "TripRequest":
        if self.return_ < self.depart:
            raise ValueError("return date is before departure")
        return self


# ---------- Discovery output ----------

class Severity(str, Enum):
    INFO = "info"
    WARN = "warn"
    BLOCK = "block"


class Flag(BaseModel):
    code: str
    severity: Severity
    message: str
    params: dict[str, str] = Field(default_factory=dict)   # values for translated messages


class Timeline(BaseModel):
    earliest_submit: Optional[date] = None
    latest_submit: Optional[date] = None
    planned_submit: Optional[date] = None
    est_decision_by: Optional[date] = None
    est_decision_worst: Optional[date] = None
    assumed_slot_wait_days: Optional[int] = None


class Authorisation(BaseModel):
    """One visa (or e-visa/VoA) the traveller needs for this trip."""
    destination: str
    apply_to: str                    # the country whose consulate decides
    option_id: str
    option_name: str
    kind: str
    channel: str
    fees: list[Fee]
    timeline: Timeline
    checklist: list[DocumentRequirement]
    rule_version: str                # corridor id@version, stored on the case
    rule_status: ReviewStatus
    notes: list[str] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)   # official first
    tracking: list[TrackingPage] = Field(default_factory=list)   # official status pages for this visa
    processing_days_typical: Optional[int] = None
    processing_days_max: Optional[int] = None


class Verdict(str, Enum):
    GO = "go"
    AT_RISK = "at_risk"
    NO_GO = "no_go"
    NEEDS_EXPERT = "needs_expert"


class DiscoveryResult(BaseModel):
    verdict: Verdict
    authorisations: list[Authorisation]
    flags: list[Flag]
    unsupported: list[str] = Field(default_factory=list)   # destinations with no rules yet
    unreviewed_rules: bool = False
