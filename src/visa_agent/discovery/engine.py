"""Discovery agent core: turns a trip request into a verdict.

Deterministic on purpose. The LLM layer (later) only collects inputs and
explains this output in plain words; it never decides visa rules.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import yaml

from ..models import (
    Authorisation, Corridor, DiscoveryResult, Flag, ReviewStatus, Severity,
    SourceRef, Timeline, TripRequest, Verdict, VisaOption,
)
from ..rules_brain import conditions
from ..rules_brain.loader import SCHENGEN, RulesBrain, default_rules_dir


# ---------- helpers ----------

def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


@dataclass
class Ops:
    slot_wait: dict[str, int]
    high_refusal_rate_pct: float
    funds_per_day_inr: Optional[dict] = None

    def funds_per_day(self, destination: str) -> Optional[float]:
        table = self.funds_per_day_inr or {}
        v = table.get(destination, table.get("default"))
        return float(v) if v else None

    @classmethod
    def load(cls, rules_dir: Optional[Path] = None) -> "Ops":
        path = (rules_dir or default_rules_dir()) / "ops.yaml"
        raw = yaml.safe_load(path.read_text()) if path.exists() else {}
        return cls(
            slot_wait=raw.get("assumed_slot_wait_days", {"default": 0}),
            high_refusal_rate_pct=float(raw.get("high_refusal_rate_pct", 25)),
            funds_per_day_inr=raw.get("suggested_funds_per_day_inr"),
        )

    def wait_for(self, destination: str) -> int:
        return int(self.slot_wait.get(destination, self.slot_wait.get("default", 0)))


def build_facts(req: TripRequest) -> conditions.Facts:
    holdings: set[str] = set()
    for h in req.held_documents:
        if h.expires >= req.depart:
            issuer = h.issuer.upper()
            holdings.add(issuer)
            if issuer in SCHENGEN:
                holdings.add("SCHENGEN")
            if h.kind == "green_card":
                holdings.add("US")
    return conditions.Facts(
        employment=req.employment,
        age=req.age,
        purpose=req.purpose,
        past_refusal=req.past_refusal,
        first_schengen=not req.prior_schengen_visas,
        valid_holdings=holdings,
        on_date=req.depart,
    )


def schengen_main_destination(req: TripRequest) -> Optional[str]:
    """Longest stay wins; on a tie, the country entered first."""
    stops = [s for s in req.stops if s.country.upper() in SCHENGEN]
    if not stops:
        return None
    nights: dict[str, int] = {}
    first_order: dict[str, int] = {}
    for s in stops:
        c = s.country.upper()
        nights[c] = nights.get(c, 0) + s.nights
        first_order[c] = min(first_order.get(c, s.order), s.order)
    best = max(nights.values())
    tied = [c for c, n in nights.items() if n == best]
    return min(tied, key=lambda c: first_order[c])


# ---------- engine ----------

class DiscoveryEngine:
    def __init__(self, brain: RulesBrain, ops: Optional[Ops] = None):
        self.brain = brain
        self.ops = ops or Ops.load()

    def run(self, req: TripRequest) -> DiscoveryResult:
        today = req.today or date.today()
        facts = build_facts(req)
        flags: list[Flag] = []
        auths: list[Authorisation] = []
        unsupported: list[str] = []
        used_draft = False
        nationality = req.passport.nationality.upper()

        # Group stops: one Schengen application covers all Schengen stops.
        targets: list[tuple[str, str, int]] = []   # (destination key, apply_to, nights)
        main = schengen_main_destination(req)
        if main:
            sch_nights = sum(s.nights for s in req.stops if s.country.upper() in SCHENGEN)
            targets.append(("SCHENGEN", main, sch_nights))
        seen: set[str] = set()
        for s in sorted(req.stops, key=lambda s: s.order):
            c = s.country.upper()
            if c in SCHENGEN or c in seen:
                continue
            seen.add(c)
            if c == nationality:
                continue
            nights = sum(x.nights for x in req.stops if x.country.upper() == c)
            targets.append((c, c, nights))

        for dest_key, apply_to, nights in targets:
            corridor = self.brain.get(nationality, apply_to)
            if corridor is None:
                unsupported.append(dest_key)
                flags.append(Flag(code="no_rules", severity=Severity.WARN, params={"dest": dest_key},
                                  message=f"No approved rules for {nationality} -> {dest_key} yet. A visa expert will handle this destination."))
                continue
            if corridor.status != ReviewStatus.APPROVED:
                used_draft = True

            option = self._pick_option(corridor, req, facts, nights)
            if option is None:
                # A gap in our rules is not a refusal: hand it to an expert.
                flags.append(Flag(code="no_option", severity=Severity.WARN, params={"dest": dest_key},
                                  message=f"Our rules for {dest_key} don't cover a {nights}-night '{req.purpose.replace('_', ' ')}' trip yet. A visa expert will check the right visa."))
                unsupported.append(dest_key)
                continue

            if option.kind in ("visa_free",):
                flags.append(Flag(code="visa_free", severity=Severity.INFO,
                                  message=f"{dest_key}: no visa needed ({option.name})."))

            flags += self._passport_checks(corridor, req, today, dest_key)
            timeline, tflags = self._timeline(option, dest_key, req, today)
            flags += tflags
            flags += self._risk_flags(corridor, dest_key, apply_to, req, today)

            checklist = [d for d in option.documents if conditions.evaluate(d.when, facts)]
            notes = list(option.notes)
            if dest_key == "SCHENGEN":
                notes.insert(0, f"Apply to {apply_to}: it is the main destination (longest stay, or first entry on a tie).")
            auths.append(Authorisation(
                destination=dest_key, apply_to=apply_to, option_id=option.id,
                option_name=option.name, kind=option.kind, channel=option.channel,
                fees=self._fees_for(option, req), timeline=timeline, checklist=checklist,
                rule_version=f"{corridor.id}@{corridor.version}", rule_status=corridor.status,
                notes=notes,
                sources=sorted((SourceRef(url=x.url, title=x.title, official=x.official, checked_on=x.checked_on)
                                for x in corridor.sources), key=lambda r: not r.official),
                tracking=[t for t in option.tracking if "all" in t.applies_to or apply_to.upper() in t.applies_to],
                processing_days_typical=option.timing.processing_days_typical,
                processing_days_max=option.timing.processing_days_max or option.timing.processing_days_typical,
            ))

        if main:
            sch_days = sum(s.nights for s in req.stops if s.country.upper() in SCHENGEN)
            if sch_days > 90:
                flags.append(Flag(code="schengen_90", severity=Severity.BLOCK, params={"nights": str(sch_days)},
                                  message=f"{sch_days} nights in Schengen is over the 90-day short-stay limit."))

        if used_draft:
            flags.append(Flag(code="unreviewed_rules", severity=Severity.INFO,
                              message="Some rules used here are drafts not yet approved by a visa expert."))

        return DiscoveryResult(
            verdict=self._verdict(flags, req, unsupported),
            authorisations=auths, flags=flags, unsupported=unsupported,
            unreviewed_rules=used_draft,
        )

    # ----- pieces -----

    def _pick_option(self, corridor: Corridor, req: TripRequest,
                     facts: conditions.Facts, nights: int) -> Optional[VisaOption]:
        fits = []
        for o in corridor.options:
            if req.purpose not in o.purposes:
                continue
            if o.max_stay_days is not None and nights > o.max_stay_days:
                continue
            if not conditions.evaluate(o.eligible_if, facts):
                continue
            fits.append(o)
        return min(fits, key=lambda o: o.priority) if fits else None

    def _fees_for(self, option: VisaOption, req: TripRequest):
        if req.age is None:
            return [f for f in option.fees if f.applies_to in ("adult", "all")] or option.fees
        if req.age < 6:
            group = "child_under_6"
        elif req.age <= 12:
            group = "child_6_12"
        else:
            group = "adult"
        return [f for f in option.fees if f.applies_to in (group, "all")]

    def _passport_checks(self, corridor: Corridor, req: TripRequest, today: date, dest: str) -> list[Flag]:
        out: list[Flag] = []
        rule = corridor.passport
        p = req.passport
        needed = add_months(req.return_, rule.months_after_return)
        if p.expires < needed:
            out.append(Flag(code="passport_validity", severity=Severity.BLOCK, params={"dest": dest, "needed": needed.strftime("%d %b %Y"), "expires": p.expires.strftime("%d %b %Y")},
                            message=f"{dest}: passport must be valid until at least {needed:%d %b %Y} "
                                    f"({rule.months_after_return} months after return). It expires {p.expires.isoformat()}. Renew first."))
        if rule.max_age_years and p.issued:
            limit = add_months(p.issued, 12 * rule.max_age_years)
            if limit < today:
                out.append(Flag(code="passport_too_old", severity=Severity.BLOCK, params={"dest": dest, "years": str(rule.max_age_years)},
                                message=f"{dest}: passport must be issued within the last {rule.max_age_years} years."))
        if p.blank_pages is not None and p.blank_pages < rule.min_blank_pages:
            out.append(Flag(code="blank_pages", severity=Severity.BLOCK, params={"dest": dest, "need": str(rule.min_blank_pages)},
                            message=f"{dest}: needs at least {rule.min_blank_pages} blank pages; passport has {p.blank_pages}."))
        return out

    def _timeline(self, option: VisaOption, dest: str, req: TripRequest, today: date) -> tuple[Timeline, list[Flag]]:
        t = option.timing
        flags: list[Flag] = []
        earliest = req.depart - timedelta(days=t.earliest_submit_days_before) if t.earliest_submit_days_before else None
        latest = req.depart - timedelta(days=t.latest_submit_days_before) if t.latest_submit_days_before else None
        wait = self.ops.wait_for(dest) if option.kind == "embassy_visa" else 0

        submit = today + timedelta(days=wait)
        if t.recommended_submit_days_before:
            submit = max(submit, req.depart - timedelta(days=t.recommended_submit_days_before))
        if earliest and submit < earliest:
            submit = earliest
            if today < earliest:
                flags.append(Flag(code="too_early", severity=Severity.INFO, params={"dest": dest, "date": earliest.strftime("%d %b %Y")},
                                  message=f"{dest}: you can submit from {earliest:%d %b %Y} at the earliest. We will start collecting documents now."))
        typical = t.processing_days_typical or 0
        worst = t.processing_days_max or typical
        decision = submit + timedelta(days=typical)
        decision_worst = submit + timedelta(days=worst)

        if latest and today > latest:
            flags.append(Flag(code="too_late", severity=Severity.BLOCK, params={"dest": dest, "date": latest.strftime("%d %b %Y") if latest else ""},
                              message=f"{dest}: the last day to submit was {latest:%d %b %Y}. Move the trip or pick another destination."))
        elif wait and today + timedelta(days=wait) >= req.depart:
            flags.append(Flag(code="no_slot_before_departure", severity=Severity.WARN,
                              params={"dest": dest, "wait": str(wait), "date": req.depart.strftime("%d %b %Y")},
                              message=f"{dest}: appointments currently take about {wait} days, so one before your trip on "
                                      f"{req.depart:%d %b %Y} is unlikely. Choose later dates, or check the official wait times first."))
        elif latest and submit > latest:
            flags.append(Flag(code="slot_risk", severity=Severity.WARN, params={"dest": dest, "wait": str(wait), "date": latest.strftime("%d %b %Y") if latest else ""},
                              message=f"{dest}: with about {wait} days to get an appointment, you may miss the last submit date ({latest:%d %b %Y})."))
        if wait and today + timedelta(days=wait) >= req.depart:
            pass   # already explained above; a "decision after departure" line would repeat it
        elif decision > req.depart:
            flags.append(Flag(code="decision_after_departure", severity=Severity.WARN, params={"dest": dest, "date": decision.strftime("%d %b %Y")},
                              message=f"{dest}: the decision is likely only by {decision:%d %b %Y}, after your departure. Consider later dates."))
        elif decision_worst > req.depart:
            flags.append(Flag(code="tight_timeline", severity=Severity.WARN, params={"dest": dest, "date": decision_worst.strftime("%d %b %Y")},
                              message=f"{dest}: at busy times the decision can take until {decision_worst:%d %b %Y}. Book only refundable flights."))

        return Timeline(earliest_submit=earliest, latest_submit=latest, planned_submit=submit,
                        est_decision_by=decision,
                        est_decision_worst=decision_worst, assumed_slot_wait_days=wait or None), flags

    def _risk_flags(self, corridor: Corridor, dest: str, apply_to: str, req: TripRequest, today: date) -> list[Flag]:
        out: list[Flag] = []
        if req.past_refusal:
            out.append(Flag(code="past_refusal", severity=Severity.WARN,
                            message="A past visa refusal needs an expert review and a clear note on what changed."))
        if req.employment in ("unemployed",):
            out.append(Flag(code="weak_ties", severity=Severity.WARN,
                            message="Without a job, the file needs a sponsor and strong home ties. Expert review needed."))
        rates = corridor.refusal_rate_pct or {}
        rate = rates.get(apply_to)
        if rate is not None and rate >= self.ops.high_refusal_rate_pct:
            out.append(Flag(code="high_refusal_rate", severity=Severity.WARN, params={"country": apply_to, "rate": str(rate)},
                            message=f"{apply_to} refused {rate}% of applications from India last year. The file must be very strong."))
        if dest == "SCHENGEN":
            if not req.prior_schengen_visas:
                out.append(Flag(code="first_schengen", severity=Severity.INFO,
                                message="First Schengen visa: expect a visa only for the trip dates."))
            else:
                three_years_ago = add_months(today, -36)
                used = [v for v in req.prior_schengen_visas if v.lawfully_used and v.issued >= three_years_ago]
                if len(used) >= 2:
                    out.append(Flag(code="cascade_eligible", severity=Severity.INFO, params={"n": str(len(used))},
                                    message=f"You used {len(used)} Schengen visas in the last 3 years, so you may get a 2-year multiple-entry visa under the cascade rule. Keep copies of those visas ready."))
        return out

    def _verdict(self, flags: list[Flag], req: TripRequest, unsupported: list[str]) -> Verdict:
        if any(f.severity == Severity.BLOCK for f in flags):
            return Verdict.NO_GO
        expert_codes = {"past_refusal", "weak_ties", "no_rules", "no_option"}
        if unsupported or any(f.code in expert_codes for f in flags):
            return Verdict.NEEDS_EXPERT
        if any(f.severity == Severity.WARN for f in flags):
            return Verdict.AT_RISK
        return Verdict.GO
