"""Discovery chat: asks one question at a time, then runs the Discovery engine.

The flow is a fixed list of steps. Each step has a question, a parser and a
rule for when it is skipped. This is deterministic and testable; an LLM can
later sit in front of it to handle messy free text, but it never decides rules.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field

from ..discovery.engine import DiscoveryEngine, add_months
from ..models import Severity, TripRequest
from ..rules_brain.loader import SCHENGEN, RulesBrain
from . import parsers as P
from ..llm import claude as llm
from .messages import flag_text, t

QUESTION_START = ("what", "how", "do ", "does", "can ", "is ", "are ", "should", "why", "when", "which", "will",
                  "kya", "kaise", "kab", "kitna", "क्या", "कैसे", "कब", "कितना")


def is_question(text: str) -> bool:
    t_ = text.strip().lower()
    return len(t_) > 8 and (t_.endswith("?") or t_.startswith(QUESTION_START))

# ---------- session ----------


class Session(BaseModel):
    user_id: str
    lang: str = "en"
    step: str = "new"
    data: dict[str, Any] = Field(default_factory=dict)
    today: Optional[date] = None        # fixed date for tests; None = real today
    last_result: Optional[dict] = None
    collection: Optional[dict] = None   # documents and case, once the customer types START
    outbox: list[str] = Field(default_factory=list)   # messages from the expert, not yet shown
    consent_at: Optional[str] = None     # when the customer agreed to the data notice (DPDP)
    access_key: str = Field(default_factory=lambda: secrets.token_urlsafe(18))  # for the customer's own downloads
    pending_delete: bool = False
    updated_at: Optional[str] = None

    def now(self) -> date:
        return self.today or date.today()


class SessionStore:
    """Sessions in memory, and on disk when a directory is given.

    Sessions hold personal data, so files are encrypted when a Fernet cipher is
    passed (the app always passes one). In production, move this to a database.
    """

    def __init__(self, directory: Optional[Path] = None, fernet=None):
        env = os.environ.get("VISA_AGENT_SESSION_DIR")
        self.dir = directory or (Path(env) if env else None)
        self.fernet = fernet
        self._mem: dict[str, Session] = {}
        self._lock = threading.Lock()
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, user_id: str) -> Path:
        safe = "".join(c for c in user_id if c.isalnum() or c in "-_")
        return self.dir / f"{safe}.json"  # type: ignore[operator]

    def get(self, user_id: str) -> Session:
        with self._lock:
            if user_id in self._mem:
                return self._mem[user_id]
            if self.dir and self._path(user_id).exists():
                s = Session.model_validate_json(self._read(self._path(user_id)))
                self._mem[user_id] = s
                return s
            # A new visitor: not kept until something is saved, so probing random ids can't grow memory.
            return Session(user_id=user_id)

    def save(self, s: Session) -> None:
        from datetime import datetime, timezone
        s.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._mem[s.user_id] = s
            if self.dir:
                raw = s.model_dump_json().encode()
                self._path(s.user_id).write_bytes(self.fernet.encrypt(raw) if self.fernet else raw)

    def _read(self, path: Path) -> str:
        raw = path.read_bytes()
        if self.fernet and not raw.lstrip().startswith(b"{"):
            raw = self.fernet.decrypt(raw)
        return raw.decode()

    def delete(self, user_id: str) -> None:
        with self._lock:
            self._mem.pop(user_id, None)
            if self.dir and self._path(user_id).exists():
                self._path(user_id).unlink()

    def all(self) -> list[Session]:
        """Every session we know of (memory + disk)."""
        with self._lock:
            found = dict(self._mem)
        if self.dir:
            for p in self.dir.glob("*.json"):
                uid = p.stem
                if uid not in found:
                    try:
                        found[uid] = Session.model_validate_json(self._read(p))
                    except Exception:
                        continue
        return list(found.values())


class SqliteSessionStore:
    """Sessions in SQLite: one encrypted JSON blob per customer, plus plain columns
    (state, updated_at) for listing. Safe for several server workers on one machine.
    For more than one machine, swap this for Postgres with the same interface.
    """

    def __init__(self, path: Path, fernet=None):
        import sqlite3
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fernet = fernet
        self._sqlite3 = sqlite3
        with self._conn() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS sessions (
                user_id TEXT PRIMARY KEY, blob BLOB NOT NULL, state TEXT, updated_at TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS sessions_state ON sessions(state)")
        self._import_legacy_files()

    def _conn(self):
        db = self._sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def _enc(self, s: Session) -> bytes:
        raw = s.model_dump_json().encode()
        return self.fernet.encrypt(raw) if self.fernet else raw

    def _dec(self, blob: bytes) -> Session:
        if self.fernet and not bytes(blob).lstrip().startswith(b"{"):
            blob = self.fernet.decrypt(bytes(blob))
        return Session.model_validate_json(bytes(blob).decode())

    def get(self, user_id: str) -> Session:
        with self._conn() as db:
            row = db.execute("SELECT blob FROM sessions WHERE user_id = ?", (user_id,)).fetchone()
        return self._dec(row[0]) if row else Session(user_id=user_id)

    def save(self, s: Session) -> None:
        from datetime import datetime, timezone
        s.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        state = s.collection["case"]["state"] if s.collection else s.step
        with self._conn() as db:
            db.execute("INSERT INTO sessions(user_id, blob, state, updated_at) VALUES (?,?,?,?) "
                       "ON CONFLICT(user_id) DO UPDATE SET blob=excluded.blob, state=excluded.state, updated_at=excluded.updated_at",
                       (s.user_id, self._enc(s), state, s.updated_at))

    def delete(self, user_id: str) -> None:
        with self._conn() as db:
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def all(self) -> list[Session]:
        with self._conn() as db:
            rows = db.execute("SELECT blob FROM sessions ORDER BY updated_at DESC").fetchall()
        out = []
        for (blob,) in rows:
            try:
                out.append(self._dec(blob))
            except Exception:
                continue
        return out

    def _import_legacy_files(self) -> None:
        """Move sessions saved as files by v0.5 into the database, once."""
        legacy = self.path.parent / "sessions"
        if not legacy.is_dir():
            return
        old = SessionStore(legacy, fernet=self.fernet)
        with self._conn() as db:
            have = {r[0] for r in db.execute("SELECT user_id FROM sessions")}
        for sess in old.all():
            if sess.user_id not in have:
                self.save(sess)


class PostgresSessionStore(SqliteSessionStore):
    """Sessions in Postgres (Vercel + Neon). Same encrypted blob per customer."""

    def __init__(self, fernet=None):
        self.fernet = fernet

    def get(self, user_id: str) -> Session:
        from ..db import Postgres
        row = Postgres.execute("SELECT blob FROM sessions WHERE user_id = %s", (user_id,)).fetchone()
        return self._dec(row[0]) if row else Session(user_id=user_id)

    def save(self, s: Session) -> None:
        from datetime import datetime, timezone
        from ..db import Postgres
        s.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        state = s.collection["case"]["state"] if s.collection else s.step
        Postgres.execute("INSERT INTO sessions(user_id, blob, state, updated_at) VALUES (%s, %s, %s, %s) "
                         "ON CONFLICT(user_id) DO UPDATE SET blob = excluded.blob, state = excluded.state, updated_at = excluded.updated_at",
                         (s.user_id, self._enc(s), state, s.updated_at))

    def delete(self, user_id: str) -> None:
        from ..db import Postgres
        Postgres.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))

    def all(self) -> list[Session]:
        from ..db import Postgres
        out = []
        for (blob,) in Postgres.execute("SELECT blob FROM sessions ORDER BY updated_at DESC").fetchall():
            try:
                out.append(self._dec(blob))
            except Exception:
                continue
        return out


# ---------- steps ----------

PURPOSES = [
    ("tourism", ["tour", "holiday", "vacation", "trip", "ghum", "घूम", "honeymoon", "leisure"]),
    ("business", ["business", "meeting", "work trip", "बिज़नेस", "office"]),
    ("family_visit", ["family", "friend", "relative", "परिवार", "दोस्त", "son", "daughter"]),
    ("conference", ["conference", "event", "summit", "कॉन्फ़्रेंस"]),
]
EMPLOYMENT = [
    ("salaried", ["salaried", "salary", "job", "employee", "naukri", "नौकरी", "service"]),
    ("self_employed", ["self", "freelanc", "consultant", "स्वरोज़गार", "doctor", "lawyer", "ca "]),
    ("business_owner", ["business", "owner", "shop", "company", "बिज़नेस"]),
    ("student", ["student", "study", "college", "छात्र"]),
    ("retired", ["retired", "pension", "रिटायर"]),
    ("homemaker", ["homemaker", "housewife", "home maker", "गृहिणी", "गृहस्थ"]),
    ("unemployed", ["not working", "unemployed", "no job", "काम नहीं", "between jobs"]),
]
EMPLOYMENT_LABELS = {"salaried": "salaried", "self_employed": "self-employed",
                     "business_owner": "a business owner", "retired": "retired", "homemaker": "a homemaker"}
WORK_WORDS = ["work visa", "work permit", "job abroad", "job offer", "naukri", "employment visa"]


def _has_schengen(s: Session) -> bool:
    return any(c in SCHENGEN for c, _ in s.data.get("stops", []))


def _has_uae(s: Session) -> bool:
    return any(c == "AE" for c, _ in s.data.get("stops", []))


class Step:
    def __init__(self, key: str, question: str, parse: Callable[[str, Session], Optional[str]],
                 skip: Callable[[Session], bool] = lambda s: False):
        self.key, self.question, self.parse, self.skip = key, question, parse, skip


def _p_stops(text: str, s: Session):
    """Accepts 'France 3, Switzerland 5'. Asks a follow-up when nights are missing."""
    pending = s.data.get("pending_stops")
    if pending and re.fullmatch(r"[\d\s,;and&]+", text.lower()):
        nums = [int(n) for n in re.findall(r"\d+", text)]
        missing = [i for i, (_, n) in enumerate(pending) if n is None]
        if len(nums) != len(missing):
            return ("need_nights", {"places": _names([pending[i][0] for i in missing]),
                                    "example": _example([pending[i][0] for i in missing])})
        for i, n in zip(missing, nums):
            pending[i] = (pending[i][0], n)
        return _set_stops(s, pending)

    items = P.parse_stop_items(text)
    unknown = [raw for c, _, raw in items if c is None]
    if unknown or not items:
        return ("unknown_place", {"place": unknown[0] if unknown else text})
    if any(c == "SCHENGEN" for c, _, _ in items):
        return "which_countries"
    stops = [(c, n) for c, n, _ in items]
    missing = [c for c, n in stops if n is None]
    if missing:
        s.data["pending_stops"] = stops
        return ("need_nights", {"places": _names(missing), "example": _example(missing)})
    return _set_stops(s, stops)


def _set_stops(s: Session, stops: list) -> None:
    merged: list = []
    for c, n in stops:          # Paris 2, Nice 3 -> France 5
        if merged and merged[-1][0] == c:
            merged[-1] = (c, merged[-1][1] + n)
        else:
            merged.append((c, n))
    s.data["stops"] = merged
    s.data.pop("pending_stops", None)
    return None


def _names(codes: list[str]) -> str:
    names = [P.COUNTRY_NAMES.get(c, c) for c in codes]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _example(codes: list[str]) -> str:
    return ", ".join(str(4 + i) for i in range(len(codes)))


def _p_dates(text: str, s: Session) -> Optional[str]:
    ds = P.parse_dates(text, s.now())
    if len(ds) < 2 or ds[1] < ds[0] or ds[0] < s.now():
        return "bad_dates"
    s.data["depart"], s.data["return"] = ds[0].isoformat(), ds[1].isoformat()
    return None


def _p_purpose(text: str, s: Session) -> Optional[str]:
    if any(w in text.lower() for w in WORK_WORDS):
        return "work_visa"
    v = P.parse_choice(text, PURPOSES)
    if not v:
        return "not_understood"
    s.data["purpose"] = v
    return None


def _p_employment(text: str, s: Session) -> Optional[str]:
    v = P.parse_choice(text, EMPLOYMENT)
    if not v:
        return "not_understood"
    s.data["employment"] = v
    return None


ADULT_ONLY = {"salaried", "self_employed", "business_owner", "retired", "homemaker"}


def _p_age(text: str, s: Session):
    n = P.parse_int(text)
    if n is None or not (0 <= n <= 110):
        return "not_understood"
    emp = s.data.get("employment")
    if n < 16 and emp in ADULT_ONLY and s.data.get("age_checked") != n:
        # Ask once. If they repeat the same age, accept it.
        s.data["age_checked"] = n
        job = EMPLOYMENT_LABELS.get(emp, emp)
        return ("age_mismatch", {"age": str(n), "job": job})
    s.data["age"] = n
    s.data.pop("age_checked", None)
    return None


def _p_passport(text: str, s: Session) -> Optional[str]:
    # Passport dates can be in the past (issue) or far future (expiry); parse with no "next year" rolling
    ds = P.parse_dates(text, date(1900, 1, 1))
    if not ds:
        return "not_understood"
    if len(ds) == 1:
        s.data["passport_expires"] = ds[0].isoformat()
    else:
        issued, expires = sorted(ds[:2])
        s.data["passport_issued"], s.data["passport_expires"] = issued.isoformat(), expires.isoformat()
    return None


def _p_held(text: str, s: Session) -> Optional[str]:
    yn = P.parse_yes_no(text)
    if yn is False:
        s.data["held"] = []
        return None
    held = []
    for part in text.replace(" and ", ",").split(","):
        c = P.find_country(part)
        if not c:
            continue
        ds = P.parse_dates(part, s.now())
        if ds:
            exp = ds[-1]
        else:
            y = re.search(r"\b(20\d{2})\b", part)
            # only a year given: assume valid until the start of that year (safe side)
            exp = date(int(y.group()), 1, 1) if y else None
        if exp is None:
            return "not_understood"
        held.append((c, exp.isoformat()))
    if not held:
        return "not_understood"
    s.data["held"] = held
    return None


def _p_schengen_count(text: str, s: Session) -> Optional[str]:
    n = P.parse_int(text)
    if n is None or n > 50:
        return "not_understood"
    s.data["schengen_used"] = n
    return None


def _p_refusal(text: str, s: Session) -> Optional[str]:
    yn = P.parse_yes_no(text)
    if yn is None:
        return "not_understood"
    s.data["past_refusal"] = yn
    return None


STEPS: list[Step] = [
    Step("stops", "ask_stops", _p_stops),
    Step("dates", "ask_dates", _p_dates),
    Step("purpose", "ask_purpose", _p_purpose),
    Step("employment", "ask_employment", _p_employment),
    Step("age", "ask_age", _p_age),
    Step("passport", "ask_passport", _p_passport),
    Step("held", "ask_held", _p_held, skip=lambda s: not _has_uae(s)),
    Step("schengen_count", "ask_schengen_count", _p_schengen_count, skip=lambda s: not _has_schengen(s)),
    Step("refusal", "ask_refusal", _p_refusal),
]
STEP_INDEX = {st.key: i for i, st in enumerate(STEPS)}
# Error replies that already ask the next thing, so the step question is not repeated.
SELF_CONTAINED = {"need_nights", "which_countries", "age_mismatch"}


# ---------- chat ----------

class DiscoveryChat:
    def __init__(self, brain: RulesBrain, store: Optional[SessionStore] = None, doc_store=None):
        from ..collection.agent import CollectionAgent
        from ..collection.store import make_document_store
        from ..db import use_postgres
        self.engine = DiscoveryEngine(brain)
        doc_store = doc_store or make_document_store()
        if store is None:
            if use_postgres() and not os.environ.get("VISA_AGENT_SESSION_DIR"):
                store = PostgresSessionStore(fernet=doc_store.fernet)
            elif os.environ.get("VISA_AGENT_SESSION_DIR"):
                store = SessionStore(fernet=doc_store.fernet)       # legacy: one file per customer
            else:
                store = SqliteSessionStore(doc_store.root / "visa_agent.db", fernet=doc_store.fernet)
        self.store = store
        self.collector = CollectionAgent(brain, store=doc_store)

    @staticmethod
    def _touch(s) -> None:
        """Remember when the customer last did something (for reminders)."""
        if s.collection:
            from datetime import datetime, timezone
            s.collection["last_customer_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def handle_file(self, user_id: str, filename: str, data: bytes, doc_id: Optional[str] = None,
                    today: Optional[date] = None) -> list[str]:
        s = self.store.get(user_id)
        if today:
            s.today = today
        self._touch(s)
        if s.collection is None and s.step in ("done", "consent"):
            if not s.consent_at:
                s.step = "consent"
                self.store.save(s)
                return [t("consent", s.lang)]
            replies = self.collector.start(s)
            replies = replies[:1] + self.collector.handle_file(s, filename, data, doc_id)
        else:
            replies = self.collector.handle_file(s, filename, data, doc_id)
        self.store.save(s)
        return replies

    def handle(self, user_id: str, text: str, today: Optional[date] = None) -> list[str]:
        s = self.store.get(user_id)
        if today:
            s.today = today
        self._erased = None
        self._touch(s)
        replies = self._handle(s, text.strip())
        if self._erased != user_id:
            self.store.save(s)
        return replies

    def _handle(self, s: Session, text: str) -> list[str]:
        low = text.lower()
        # language switch
        if low in ("hindi", "हिंदी", "english"):
            s.lang = "en" if low == "english" else "hi"
            if s.step in STEP_INDEX:       # mid-questions: ask the same question again
                return [self._question(s)]
            if s.step == "new":
                return self._start(s)
            # A plan or documents exist: only the language changes. Never restart the trip here.
            return [t("lang_now", s.lang)]
        if P.detect_hindi(text):
            s.lang = "hi"
        # Data deletion works at any point (DPDP right to erasure).
        if low in ("delete my data", "delete my account", "erase my data", "मेरा डेटा हटाओ"):
            s.pending_delete = True
            return [t("confirm_delete", s.lang)]
        if s.pending_delete:
            s.pending_delete = False
            if low == "delete":
                self.erase(s)
                return [t("deleted", s.lang)]
            return [t("delete_cancelled", s.lang)]
        if low in ("new", "restart", "reset", "start over") or s.step == "new":
            return self._start(s)
        if s.step == "consent":
            if low in ("agree", "i agree", "yes", "ok", "haan", "हाँ", "sahmat", "सहमत"):
                from datetime import datetime, timezone
                s.consent_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                return self.collector.start(s)
            return [t("consent", s.lang)]
        if s.step in ("done", "collecting") and is_question(text) and llm.available():
            ans = self.answer(s, text)
            if ans:
                return [ans]
        if s.step == "collecting" and s.collection and s.collection["case"]["state"] not in ("collecting", "docs_complete", "in_review"):
            from ..journey.customer import handle_text as journey_text
            return journey_text(self, s, text)
        if s.step == "collecting":
            if low in ("hi", "hello", "hey", "namaste"):
                return [self.collector.summary(s)]
            return self.collector.handle_text(s, text)
        if s.step == "done":
            if low == "start":
                auths = (s.last_result or {}).get("authorisations", [])
                nothing_to_send = bool(auths) and all(a["kind"] == "visa_free" for a in auths)
                if not s.consent_at and not nothing_to_send:
                    s.step = "consent"
                    return [t("consent", s.lang)]
                return self.collector.start(s)
            if low in ("hi", "hello", "hey", "namaste"):
                return self._start(s)
            return [t("next", s.lang)]

        step = STEPS[STEP_INDEX[s.step]]
        err = step.parse(text, s)
        if err and llm.available():
            # Messy answer: let Claude rewrite it into our format, then check it with the same parser.
            canonical = llm.normalize(step.key, text, s.now().isoformat())
            if canonical:
                s.data.pop("pending_stops", None) if step.key == "stops" else None
                if not step.parse(canonical, s):
                    return self._advance(s)
            if is_question(text):
                ans = self.answer(s, text)
                if ans:
                    return [ans + "\n\n" + t(step.question, s.lang)]
        if err:
            key, kw = err if isinstance(err, tuple) else (err, {})
            if key in SELF_CONTAINED:
                return [t(key, s.lang, **kw)]
            return [t(key, s.lang, **kw) + "\n\n" + t(step.question, s.lang)]
        return self._advance(s)

    def answer(self, s: Session, question: str) -> Optional[str]:
        """Grounded answer from Claude: only the rules for this trip go into the prompt."""
        from ..rules_brain.loader import default_rules_dir
        countries = [c for c, _ in s.data.get("stops", [])]
        ids = []
        for c in countries:
            corridor = self.engine.brain.get("IN", c)
            if corridor and corridor.id not in ids:
                ids.append(corridor.id)
        rules_text = "\n\n".join((default_rules_dir() / "corridors" / f"{i}.yaml").read_text()[:6000] for i in ids)
        if not rules_text:
            rules_text = "(No rules for this trip yet. Destinations not chosen or not covered.)"
        trip = {k: s.data.get(k) for k in ("stops", "depart", "return", "purpose", "employment", "age")}
        if s.last_result:
            trip["verdict"] = s.last_result.get("verdict")
        reply = llm.answer(question, rules_text, json.dumps(trip, default=str), s.lang)
        if reply:
            note = "(Guidance from our rules. Our visa expert checks every file.)" if s.lang != "hi" else "(यह हमारे नियमों से है। हर फ़ाइल हमारे एक्सपर्ट जाँचते हैं।)"
            return reply.strip() + "\n" + note
        return None

    def erase(self, s: Session) -> None:
        """Delete every file and the session itself."""
        if s.collection:
            self.collector.store.delete_case(s.collection["case"]["id"])
        uid = s.user_id
        s.data, s.collection, s.last_result, s.outbox, s.consent_at = {}, None, None, [], None
        s.step = "new"
        self.store.delete(uid)
        self._erased = uid

    def _start(self, s: Session) -> list[str]:
        if s.collection:   # a new trip: the old trip's documents are not kept
            self.collector.store.delete_case(s.collection["case"]["id"])
        s.data = {}
        s.last_result = None
        s.collection = None
        s.step = STEPS[0].key
        return [t("greet", s.lang), t(STEPS[0].question, s.lang)]

    def _question(self, s: Session) -> str:
        return t(STEPS[STEP_INDEX[s.step]].question, s.lang)

    def _advance(self, s: Session) -> list[str]:
        i = STEP_INDEX[s.step] + 1
        while i < len(STEPS) and STEPS[i].skip(s):
            i += 1
        if i < len(STEPS):
            s.step = STEPS[i].key
            return [t(STEPS[i].question, s.lang)]
        s.step = "done"
        return [t("checking", s.lang)] + self._run(s)

    # ----- run the engine -----

    def to_request(self, s: Session) -> TripRequest:
        d, today = s.data, s.now()
        stops = [{"country": c, "nights": n, "order": i + 1} for i, (c, n) in enumerate(d["stops"])]
        passport = {"nationality": "IN", "expires": d["passport_expires"]}
        if d.get("passport_issued"):
            passport["issued"] = d["passport_issued"]
        # The engine needs dated visas for the cascade rule; the chat only asks for a count,
        # so we spread them over the last 3 years. The expert checks the real stickers later.
        prior = [{"issued": (add_months(today, -6 * (k + 1))).isoformat(), "validity_days": 15}
                 for k in range(d.get("schengen_used", 0))]
        held = [{"issuer": c, "kind": "visa", "expires": e} for c, e in d.get("held", [])]
        return TripRequest.model_validate({
            "passport": passport, "stops": stops, "depart": d["depart"], "return": d["return"],
            "purpose": d.get("purpose", "tourism"), "employment": d.get("employment"),
            "age": d.get("age"), "held_documents": held, "prior_schengen_visas": prior,
            "past_refusal": d.get("past_refusal", False), "today": today.isoformat(),
        })

    def _run(self, s: Session) -> list[str]:
        result = self.engine.run(self.to_request(s))
        s.last_result = json.loads(result.model_dump_json())
        return [render(result, s.lang), t("next", s.lang)]


# ---------- rendering ----------

def _fmt(d: Optional[date]) -> str:
    return d.strftime("%-d %b %Y") if d else "-"


def render(result, lang: str = "en") -> str:
    lines = [t(f"verdict_{result.verdict.value}", lang), ""]
    for a in result.authorisations:
        dest = P.COUNTRY_NAMES.get(a.destination, a.destination)
        if a.kind == "visa_free":
            lines.append(f"*{dest}*: {t('no_visa_needed', lang)}")
            for d in a.checklist:
                lines.append(f"- {d.label}")
            for n in a.notes[1:] if len(a.notes) > 1 else []:
                lines.append(n)
            lines.append("")
            continue
        lines.append(f"*{dest}*: {a.option_name}")
        if a.destination == "SCHENGEN":
            lines.append(f"{t('apply_to', lang)}: {P.COUNTRY_NAMES.get(a.apply_to, a.apply_to)} ({t('longest_stay', lang)})")
        fees = []
        for f in a.fees:
            if f.amount is None:
                amount = t("to_confirm", lang)
            elif f.amount == 0:
                amount = t("free", lang)
            else:
                amount = f"{f.amount:g} {f.currency}"
            fees.append(f"{f.label} {amount}")
        if fees:
            lines.append(f"{t('fee', lang)}: " + "; ".join(fees))
        tl = a.timeline
        if tl.planned_submit:
            lines.append(f"{t('submit_around', lang)}: {_fmt(tl.planned_submit)}")
        if tl.est_decision_by:
            worst = f" ({t('latest', lang)} {_fmt(tl.est_decision_worst)})" if tl.est_decision_worst and tl.est_decision_worst != tl.est_decision_by else ""
            lines.append(f"{t('decision_by', lang)}: {_fmt(tl.est_decision_by)}{worst}")
        lines.append(f"{len(a.checklist)} {t('docs_needed', lang)}")
        lines.append("")
    important = [f for f in result.flags if f.severity in (Severity.WARN, Severity.BLOCK)
                 and f.code != "no_rules"]
    helpful = [f for f in result.flags if f.code in ("cascade_eligible", "too_early")]
    if important:
        lines.append(f"*{t('watch_out', lang)}:*")
        for f in important:
            lines.append(f"- {flag_text(f, lang)}")
        lines.append("")
    if helpful:
        lines.append(f"*{t('good_to_know', lang)}:*")
        for f in helpful:
            lines.append(f"- {flag_text(f, lang)}")
        lines.append("")
    if result.unsupported:
        places = ", ".join(P.COUNTRY_NAMES.get(u, u) for u in result.unsupported)
        lines.append(t("unsupported", lang, places=places))
        lines.append("")
    if result.unreviewed_rules:
        lines.append(t("draft_rules", lang))
    return "\n".join(lines).strip()
