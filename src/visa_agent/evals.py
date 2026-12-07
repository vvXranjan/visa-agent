"""Evaluation: how often is the agent right? `visa-agent eval` writes evals/REPORT.md.

Four suites, each scored check by check:

1. discovery  - golden trips (evals/discovery_cases.yaml): visa type, where to apply,
                fees, verdict and warnings, written from the rules before running.
2. documents  - synthetic documents with known problems: bank statements (parked
                funds, bounces, wrong name, old, short), passports (OCR slips that
                check digits must catch or repair), photos.
3. language   - how customers really answer: Hinglish, typos, shorthand, Hindi.
4. vision     - only when a vision model is configured: field accuracy and how
                often the code accepted the model's reading.

Nothing here calls the network unless the vision suite is on.
"""
from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

import yaml

from . import samples


@dataclass
class Suite:
    name: str
    checks: list[tuple[str, bool, str]] = field(default_factory=list)   # (case, passed, detail)
    seconds: float = 0.0
    note: str = ""
    raw: list = field(default_factory=list)

    def add(self, case: str, ok: bool, detail: str = "") -> None:
        self.checks.append((case, bool(ok), detail))

    @property
    def passed(self) -> int:
        return sum(ok for _, ok, _ in self.checks)

    @property
    def total(self) -> int:
        return len(self.checks)


# ---------- 1. discovery ----------

def run_discovery(brain, path: Path) -> Suite:
    from .discovery.engine import DiscoveryEngine
    from .models import TripRequest
    spec = yaml.safe_load(path.read_text())
    eng = DiscoveryEngine(brain)
    suite = Suite("discovery")
    t0 = time.perf_counter()
    for case in spec["cases"]:
        trip = {**spec["defaults"], **case["trip"]}
        trip["stops"] = [{"country": c, "nights": n, "order": i + 1} for i, (c, n) in enumerate(trip["stops"])]
        trip["today"] = spec["today"]
        try:
            res = eng.run(TripRequest.model_validate(trip))
        except Exception as e:  # a crash fails every check of the case
            for k in case["expect"]:
                suite.add(case["id"], False, f"{k}: crashed ({e})")
            continue
        by = {a.destination: a for a in res.authorisations}
        codes = {f.code for f in res.flags}
        exp = case["expect"]
        if "verdict" in exp:
            suite.add(case["id"], res.verdict.value == exp["verdict"], f"verdict {res.verdict.value}, expected {exp['verdict']}")
        for dest, want in (exp.get("apply_to") or {}).items():
            got = by.get(dest).apply_to if dest in by else None
            suite.add(case["id"], got == want, f"apply to {got}, expected {want}")
        for dest, want in (exp.get("kind") or {}).items():
            got = by.get(dest).kind if dest in by else None
            suite.add(case["id"], got == want, f"{dest} kind {got}, expected {want}")
        for dest, want in (exp.get("fee") or {}).items():
            fees = [f"{f.amount:g} {f.currency}" for f in by[dest].fees if f.amount is not None] if dest in by else []
            suite.add(case["id"], want in fees, f"{dest} fees {fees}, expected {want}")
        for code in exp.get("flags_include", []):
            suite.add(case["id"], code in codes, f"warning {code} {'raised' if code in codes else 'missing'}")
        for code in exp.get("flags_exclude", []):
            suite.add(case["id"], code not in codes, f"warning {code} {'wrongly raised' if code in codes else 'absent'}")
        for dest in exp.get("no_fee_quoted", []):
            quoted = [f for f in by[dest].fees if f.amount is not None] if dest in by else []
            suite.add(case["id"], dest in by and not quoted, f"{dest} quoted {len(quoted)} unconfirmed fee(s)")
        if "destinations" in exp:
            got = sorted(a.destination for a in res.authorisations)
            suite.add(case["id"], got == sorted(exp["destinations"]), f"visas {got}, expected {sorted(exp['destinations'])}")
    suite.seconds = time.perf_counter() - t0
    return suite


# ---------- 2. documents ----------

def run_documents(today: date, seed: int = 11) -> tuple[Suite, Suite]:
    from .collection.bank import check_bank_statement
    from .collection.passport import check_passport
    from .collection.photo import check_photo
    rng = random.Random(seed)
    suite = Suite("documents")
    repair = Suite("ocr-repair", note="Nice to have, not a safety check: how often a passport strip with one character "
                                       "missing is fixed without asking the customer. When it can't be fixed with "
                                       "certainty, the customer is asked for a sharper photo (counted as safe above).")
    t0 = time.perf_counter()
    end = today - timedelta(days=3)
    name = "Rahul Kumar Sharma"

    def bank_case(case, expect_warn: bool, must_say: Optional[str] = None, **kw):
        kw.setdefault("end", end)
        r = check_bank_statement(samples.statement_pdf(seed=rng.randint(1, 10_000), **kw), today=today,
                                 passport_name=name, trip_nights=8, per_day_inr=6000, employment="salaried")
        warned = r.status.value in ("warn", "problem")
        said = must_say is None or any(must_say in m for m in r.messages)
        suite.add(case, warned == expect_warn and said,
                  f"status {r.status.value}" + (f", message about '{must_say}' {'found' if said else 'missing'}" if must_say else ""))

    for i in range(5):
        bank_case(f"statement-clean-{i}", False, salary=rng.choice([60000, 85000, 140000]), opening=rng.choice([150000, 300000]))
    for i in range(5):
        bank_case(f"statement-parked-{i}", True, "large deposits", parked=rng.choice([250000, 500000, 900000]))
    for i in range(3):
        bank_case(f"statement-bounce-{i}", True, "bounced", bounce=True)
    bank_case("statement-wrong-name", True, "does not match the passport", holder="SUNITA VERMA")
    bank_case("statement-old", True, "recent one", end=today - timedelta(days=70))
    bank_case("statement-too-short", True, "less than 3 months", months=1)
    bank_case("statement-low-balance", True, "we suggest at least", salary=20000, opening=12000)

    # Passports: valid strips, then OCR-style slips the check digits must catch or repair.
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    for i in range(10):
        num = "".join(rng.choice(alphabet[:26])) + "".join(rng.choice("0123456789") for _ in range(7))
        dob = date(rng.randint(1950, 2015), rng.randint(1, 12), rng.randint(1, 28))
        exp = today + timedelta(days=rng.randint(400, 3500))
        l1, l2 = samples.mrz_lines("SHARMA", "RAHUL KUMAR", num, dob, exp)
        r = check_passport(text=f"{l1}\n{l2}", today=today)
        suite.add(f"passport-valid-{i}", r.status.value == "ok" and r.fields.get("passport_number") == num, f"status {r.status.value}")
        pos = rng.choice([1, 3, 5, 14, 16, 22])                     # a digit inside a checked field
        wrong = l2[:pos] + ("1" if l2[pos] != "1" else "7") + l2[pos + 1:]
        r = check_passport(text=f"{l1}\n{wrong}", today=today)
        suite.add(f"passport-misread-{i}", r.status.value != "ok", f"one wrong digit at {pos}: status {r.status.value}")
        cut = rng.choice([2, 4, 7, 14, 17, 22, 25])                 # OCR dropped one character of a checked field
        dropped = l2[:cut] + l2[cut + 1:]
        r = check_passport(text=f"{l1}\n{dropped}", today=today)
        right = (r.fields.get("passport_number") == num and r.fields.get("birth_date") == dob.isoformat()
                 and r.fields.get("expiry_date") == exp.isoformat())
        # Safe = repaired to exactly the right values, or flagged. Accepting a wrong value is the failure.
        suite.add(f"passport-dropped-char-{i}", (r.status.value == "ok" and right) or r.status.value != "ok",
                  f"dropped char at {cut}: {'repaired' if r.status.value == 'ok' and right else 'flagged' if r.status.value != 'ok' else 'WRONG VALUE ACCEPTED'}")
        repair.add(f"passport-dropped-char-{i}", r.status.value == "ok" and right,
                  "repaired automatically" if r.status.value == "ok" and right else "customer asked for a sharper photo")
    l1, l2 = samples.mrz_lines("SHARMA", "RAHUL KUMAR", "Z1234567", date(1990, 1, 1), today + timedelta(days=60))
    r = check_passport(text=f"{l1}\n{l2}", today=today, needed_until=today + timedelta(days=200))
    suite.add("passport-expires-too-soon", r.status.value == "problem", f"status {r.status.value}")

    photos = [("photo-good", samples.photo_png(), "ok"), ("photo-square", samples.photo_png(500, 500), "problem"),
              ("photo-tiny", samples.photo_png(120, 154), "problem")]
    for case, data, want in photos:
        r = check_photo(data)
        suite.add(case, r.status.value == want or (want == "problem" and r.status.value in ("warn", "problem")),
                  f"status {r.status.value}, expected {want}")
    suite.seconds = time.perf_counter() - t0
    return suite, repair


# ---------- 3. language ----------

LANGUAGE_CASES = [
    ("stops", "France 3, Switzerland 5", [("FR", 3), ("CH", 5)]),
    ("stops", "paris 4 nights then zurich 3", [("FR", 4), ("CH", 3)]),
    ("stops", "Dubai 2, Paris 6", [("AE", 2), ("FR", 6)]),
    ("stops", "UK 10", [("GB", 10)]),
    ("stops", "united states 12", [("US", 12)]),
    ("stops", "Italy - 4, Spain - 3", [("IT", 4), ("ES", 3)]),
    ("stops", "nepal 5", [("NP", 5)]),
    ("dates", "10 Feb to 18 Feb 2027", ["2027-02-10", "2027-02-18"]),
    ("dates", "10/02/2027 - 18/02/2027", ["2027-02-10", "2027-02-18"]),
    ("dates", "feb 10 2027 to feb 18 2027", ["2027-02-10", "2027-02-18"]),
    ("dates", "2027-02-10 to 2027-02-18", ["2027-02-10", "2027-02-18"]),
    ("yesno", "haan", True), ("yesno", "nahi", False), ("yesno", "yes", True), ("yesno", "no never", False),
    ("int", "34 years", 34), ("int", "I am 29", 29),
]


def run_language(today: date) -> Suite:
    from .conversation import parsers as P
    suite = Suite("language")
    t0 = time.perf_counter()
    for kind, text, want in LANGUAGE_CASES:
        if kind == "stops":
            got = P.parse_stops(text)
        elif kind == "dates":
            got = [d.isoformat() for d in P.parse_dates(text, today)]
        elif kind == "yesno":
            got = P.parse_yes_no(text)
        else:
            got = P.parse_int(text)
        suite.add(f"{kind}: {text}", got == want, f"got {got}, expected {want}")
    suite.seconds = time.perf_counter() - t0
    return suite


# ---------- 4. vision (optional) ----------

def run_vision(today: date, n: int = 10, seed: int = 5, reader: Optional[Callable] = None) -> Suite:
    from .llm import vision
    suite = Suite("vision")
    if not vision.available() and reader is None:
        suite.note = "Skipped: no vision model configured (set VISA_AGENT_VISION_URL and VISA_AGENT_VISION_MODEL)."
        return suite
    rng = random.Random(seed)
    t0 = time.perf_counter()
    vision._failures.clear()
    raw: list[dict] = []
    for i in range(n):
        num = rng.choice("ABCDEFGHJKLMNPRSTUVWZ") + "".join(rng.choice("0123456789") for _ in range(7))
        dob = date(rng.randint(1955, 2012), rng.randint(1, 12), rng.randint(1, 28))
        exp = today + timedelta(days=rng.randint(300, 3500))
        l1, l2 = samples.mrz_lines("SHARMA", "RAHUL KUMAR", num, dob, exp)
        img = samples.passport_png(l1, l2)
        if reader is None:
            out, v = vision.read_passport(img, today=today)
        else:
            out = reader(img) or {}
            v = vision.verify_passport(out, today=today)
        raw.append({"truth": {"line1": l1, "line2": l2, "number": num, "dob": dob.isoformat(), "expiry": exp.isoformat()},
                    "model": out, "verified": v["verified"], "route": v.get("route", "strip"), "problems": v["problems"]})
        suite.add(f"vision-passport-{i}-read", (out.get("passport_number") or "").replace(" ", "") == num,
                  f"number read as {out.get('passport_number')}")
        suite.add(f"vision-passport-{i}-verified", v["verified"], "; ".join(v["problems"]) or "verified by check digits")
    suite.seconds = time.perf_counter() - t0
    by_route = sum(1 for r in raw if r["verified"] and r["route"] == "zoomed strip")
    suite.note = (f"Model: {vision.model_name() or 'custom reader'}. Synthetic passport pages; real scans will be harder. "
                  f"Verified only after zooming in on the strip: {by_route}. Raw answers: evals/vision_samples.json")
    suite.raw = raw
    if reader is None and len(vision._failures) >= n:
        # Every call failed: that is a setup problem, not a score.
        suite.checks.clear()
        suite.note = f"Not scored: every call to the model failed ({vision._failures[-1][:80]}). Check the server and the model name."
    return suite


# ---------- 5. rules agent ----------

def _matches(edit, want: dict) -> bool:
    if edit.op != want["op"] or edit.option_id != want.get("option_id"):
        return False
    if "amount" in want and (edit.amount is None or abs(edit.amount - want["amount"]) > 1e-9):
        return False
    if "applies_to" in want and edit.applies_to != want["applies_to"]:
        return False
    if "value" in want and edit.value != want["value"]:
        return False
    if "label_has" in want and want["label_has"].lower() not in (edit.label or "").lower():
        return False
    return True


def run_rules_agent(root: Path, model=None) -> Suite:
    """Per case: did the agent (after the verifier) propose every expected edit, and nothing else?"""
    from .rules_brain import agent
    spec = yaml.safe_load((root / "evals" / "rule_changes.yaml").read_text())
    name = "rules-agent" if model is None else "rules-agent-model"
    suite = Suite(name)
    t0 = time.perf_counter()
    tp = fp = fn = blocked = 0
    for case in spec["cases"]:
        p = agent.run(case["corridor"], case["old"], case["new"], case["url"], rules_dir=root / "rules", model=model)
        got = [e for e in p.edits if e.ok and e.op != "flag_for_expert"]
        want = case["expect"]
        found = [w for w in want if any(_matches(e, w) for e in got)]
        extra = [e for e in got if not any(_matches(e, w) for w in want)]
        tp, fn, fp = tp + len(found), fn + len(want) - len(found), fp + len(extra)
        blocked += len([e for e in p.edits if not e.ok])
        suite.add(f"{case['id']}-found", len(found) == len(want),
                  f"found {len(found)}/{len(want)}" + (f"; proposed {[e.describe() for e in got]}" if len(found) < len(want) else ""))
        suite.add(f"{case['id']}-nothing-else", not extra,
                  "no wrong edits" if not extra else "wrong edits: " + "; ".join(e.describe() for e in extra))
        suite.raw.append({"case": case["id"], "proposed": [e.describe() for e in p.edits],
                          "accepted": [e.describe() for e in got], "dropped": [(e.op, e.rejected_because) for e in p.edits if not e.ok]})
    suite.seconds = time.perf_counter() - t0
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    who = "rule-based baseline (no model)" if model is None else f"model {model.name}"
    suite.note = (f"Proposals by {who}, after the verifier. Edit precision {precision:.0%}, recall {recall:.0%}; "
                  f"{blocked} suggestions dropped by the verifier.")
    return suite


# ---------- report ----------

def run_all(brain, root: Path, today: Optional[date] = None, vision_reader=None, text_model=None) -> list[Suite]:
    today = today or date(2026, 12, 7)
    docs, repair = run_documents(today)
    suites = [run_discovery(brain, root / "evals" / "discovery_cases.yaml"), docs, run_language(today),
              repair, run_vision(today, reader=vision_reader), run_rules_agent(root)]
    if text_model is not None:
        suites.append(run_rules_agent(root, model=text_model))
    return suites


def report(suites: list[Suite]) -> str:
    lines = ["# Evaluation report", "",
             "Generated by `visa-agent eval`. Synthetic and golden data only; no customer data.", "",
             "| Suite | Passed | Score | Time |", "| --- | --- | --- | --- |"]
    for s in suites:
        score = f"{100 * s.passed / s.total:.1f}%" if s.total else "n/a"
        lines.append(f"| {s.name} | {s.passed}/{s.total} | {score} | {s.seconds * 1000:.0f} ms |")
    for s in suites:
        lines += ["", f"## {s.name}", ""]
        if s.note:
            lines += [s.note, ""]
        failed = [c for c in s.checks if not c[1]]
        if not s.checks:
            continue
        if failed:
            lines += ["Failed checks:", ""] + [f"- **{c}**: {d}" for c, _, d in failed]
        else:
            lines.append("All checks passed.")
    return "\n".join(lines) + "\n"


def to_json(suites: list[Suite]) -> str:
    return json.dumps({s.name: {"passed": s.passed, "total": s.total, "failed": [
        {"case": c, "detail": d} for c, ok, d in s.checks if not ok]} for s in suites}, indent=2)
