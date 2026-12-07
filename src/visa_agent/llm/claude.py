"""Optional Claude layer. Off unless ANTHROPIC_API_KEY is set.

Two jobs, both fenced in:
1. normalize(): rewrite a messy answer into the exact format our parser reads
   ("France 3, Italy 4"). The parser then checks it as usual, so Claude can
   never put a value in the file that the parser would reject.
2. answer(): answer a free question using ONLY the rules for this trip, which
   we paste into the prompt. If the rules don't say, it says an expert will help.
Claude never decides eligibility, fees or dates: the rules engine does.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.request
from typing import Optional

log = logging.getLogger("visa_agent.llm")
API_URL = "https://api.anthropic.com/v1/messages"


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def call(system: str, user: str, max_tokens: int = 300) -> Optional[str]:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    body = {"model": os.environ.get("VISA_AGENT_LLM_MODEL", "claude-haiku-5-5"), "max_tokens": max_tokens,
            "system": system, "messages": [{"role": "user", "content": user}]}
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode(), method="POST", headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read())
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
    except Exception as e:   # network, quota, bad key: the bot keeps working without Claude
        log.error("Claude call failed: %s", e)
        return None


FORMATS = {
    "stops": "Countries and nights, in travel order, like: France 3, Switzerland 5, UAE 2. Use English country names. "
             "If the answer gives cities, use their countries. If nights are missing for any place, reply UNKNOWN.",
    "dates": "Departure and return dates as: YYYY-MM-DD to YYYY-MM-DD. Today is {today}; a date without a year is the next one after today.",
    "purpose": "One number: 1 tourism, 2 business, 3 visiting family or friends, 4 conference. Job or work visa: reply UNKNOWN.",
    "employment": "One number: 1 salaried job, 2 self-employed, 3 business owner, 4 student, 5 retired, 6 homemaker, 7 not working.",
    "age": "The traveller's age as a whole number.",
    "passport": "Passport issue and expiry dates as: DD/MM/YYYY and DD/MM/YYYY (or just the expiry date if only one is given).",
    "held": "Valid visas or residence permits as: COUNTRY till YYYY, comma separated (US, UK, Schengen, Canada, Australia, Japan, Singapore, Korea, New Zealand). If none: NO.",
    "schengen_count": "A whole number: how many Schengen visas they used in the last 3 years.",
    "refusal": "YES or NO: has any country ever refused them a visa.",
}

NORMALIZE_SYSTEM = (
    "You convert a traveller's chat answer into one exact format. Output only the converted answer, nothing else. "
    "Never invent facts that are not in the answer. If the answer does not contain what is needed, output UNKNOWN."
)


def normalize(step: str, text: str, today: str) -> Optional[str]:
    fmt = FORMATS.get(step)
    if not fmt or not available():
        return None
    out = call(NORMALIZE_SYSTEM, f"Format: {fmt.format(today=today)}\n\nTraveller's answer: {text}", max_tokens=80)
    if not out or "UNKNOWN" in out.upper():
        return None
    return out.splitlines()[0].strip()


ANSWER_SYSTEM = (
    "You are a visa assistant for Indian travellers. Answer in at most 4 short, plain sentences{lang}. "
    "Use ONLY the rules and trip facts given below. If they don't answer the question, say our visa expert will help, "
    "and don't guess. Never promise approval. Never suggest bots, agents who 'guarantee' slots, fake bookings, or "
    "applying to a country that isn't the real main destination. For work visas or jobs abroad, say we can't help."
)


def answer(question: str, rules_text: str, trip_text: str, lang: str = "en") -> Optional[str]:
    if not available():
        return None
    system = ANSWER_SYSTEM.format(lang=" in simple Hindi" if lang == "hi" else "")
    return call(system, f"RULES:\n{rules_text}\n\nTRIP:\n{trip_text}\n\nQUESTION: {question}", max_tokens=300)
