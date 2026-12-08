"""Read a status message the customer got from a visa centre or a government portal.

Customers get SMS and emails from VFS Global, BLS, the US CEAC tracker and e-visa portals. They can
paste one in, and this turns it into a stage we understand. It is pattern matching on the standard
wording, not a model, and it never decides anything by itself: the stage is shown as "reported by
you" until our visa expert confirms it on the case.

What we never do: log in to those sites or fetch the tracking pages for the customer. They sit behind
CAPTCHAs and the customer's own reference, and their terms don't allow automated access.
"""
from __future__ import annotations

import re
from typing import Optional

# Most specific first: "decision made, ready for collection" must not read as "submitted".
PATTERNS: list[tuple[str, str, str, str]] = [
    ("refused", "Refused",
     r"\b(refus(ed|al)|reject(ed|ion)|denied|not (been )?(granted|approved)|has been declined|ineligib)",
     "The message says the visa was refused. Our expert will talk you through the options."),
    ("approved", "Approved or issued",
     r"(\bapproved\b|has been issued|\bvisa (is |was )?issued|\bissued\b.*\bvisa|\bgranted\b|e-?visa\b.*\b(ready|attached|download))",
     "The message says the visa was approved or issued."),
    ("decision_made", "Decision made, passport coming back",
     r"(decision (has been )?(made|taken)|ready for (collection|pick ?up)|out for delivery|dispatched (to|from|by)|"
     r"handed over to (the )?courier|returned to the (visa )?(application )?(centre|center)|processed passport|"
     r"passport (is )?(ready|dispatched|delivered|received back))",
     "The consulate has finished. Visa centres don't say the outcome here: you see it when the passport is back."),
    ("more_info", "More information requested",
     r"((additional|further|more) (documents?|information|info)|request for (information|documents)|"
     r"\b221 ?\(g\)|please (submit|provide|send) (the )?(following|additional))",
     "The consulate wants more from you. Send it quickly: the decision waits until they have it."),
    ("admin_processing", "Administrative processing",
     r"administrative processing",
     "The US consulate is doing extra checks. This usually takes weeks, sometimes longer, and can't be hurried."),
    ("with_consulate", "With the consulate",
     r"(under (process|processing|review)|being processed|in process\b|forwarded to the (embassy|consulate|high commission)|"
     r"received (at|by) the (embassy|consulate|high commission)|sent to the (embassy|consulate)|\bprocessing\b)",
     "The consulate is deciding. Nothing for you to do unless they ask."),
    ("biometrics", "Biometrics done",
     r"biometric",
     "Fingerprints and photo are done."),
    ("submitted", "Submitted",
     r"((has been|was|successfully) (received|submitted|lodged)|application (received|submitted|lodged)|"
     r"received at the (visa )?(application )?(centre|center)|\blodged\b)",
     "The visa centre has your application."),
]
_COMPILED = [(k, label, re.compile(rx, re.I), meaning) for k, label, rx, meaning in PATTERNS]

# Order of stages, to tell whether a report is ahead of the case.
ORDER = ["submitted", "biometrics", "with_consulate", "admin_processing", "more_info", "decision_made", "approved", "refused"]

_REF = re.compile(r"(?:reference|ref\.?|application|case|registration)\s*(?:no\.?|number|id|code)?\s*(?:is|:|#|-)?\s*"
                  r"([A-Z0-9][A-Z0-9/\-]{5,30}[A-Z0-9])", re.I)


# Words that make what follows a condition or a promise, not news: "once a decision has been made,
# you will be informed", "if your visa is refused, the fee is not refunded". Within the same sentence,
# shortly before the match, they cancel it.
_CONDITIONAL = re.compile(r"\b(once|when|whenever|if|after|until|unless|in case|as soon as|will be|would be|may be|can be)\b"
                          r"[^.!?]{0,50}$", re.I)
# A US "refusal under section 221(g)" means the case is open and waiting for more documents.
_221G = re.compile(r"\b221 ?\(?g\)?", re.I)


def _matches(rx: re.Pattern, t: str) -> bool:
    for m in rx.finditer(t):
        if not _CONDITIONAL.search(t[max(0, m.start() - 60):m.start()]):
            return True
    return False


def read_update(text: str) -> Optional[dict]:
    """The stage a pasted status message describes, or None when it isn't one we recognise."""
    t = " ".join((text or "").split())
    if len(t) < 8:
        return None
    for key, label, rx, meaning in _COMPILED:
        if key == "refused" and _221G.search(t):
            continue                                   # read as "more information requested" below
        if _matches(rx, t):
            out = {"stage": key, "label": label, "meaning": meaning}
            m = _REF.search(t)
            if m and any(ch.isdigit() for ch in m.group(1)):
                out["reference"] = m.group(1).upper()
            return out
    return None
