"""Collection agent: gets every document on the checklist, checks it, asks for fixes.

Order: passport first (it is the source of truth for name and dates), then
photo, then bank statement, then everything else. The customer can type SKIP
to come back to a document later, or LIST to see what is left.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from ..discovery.engine import Ops, add_months
from ..orchestrator.case import Case, State
from ..rules_brain.loader import RulesBrain
from . import bank, passport, photo
from .checks import CheckResult, DocStatus
from .store import DocumentStore

FIRST = ["passport", "photo", "bank_statement"]
# We write these from the customer's answers; they only sign them later.
PREPARED_BY_US = {"application_form": "visa application form", "cover_letter": "cover letter", "ds160": "DS-160 form"}
# These only exist after the appointment is booked, so we don't ask for them now.
AFTER_BOOKING = {"appointment_letter", "fee_receipt"}
MAX_BYTES = 10 * 1024 * 1024
ALLOWED = {".jpg", ".jpeg", ".png", ".webp", ".pdf", ".heic"}

TIPS = {
    "passport": "Send a clear photo of your passport's photo page. Lay it flat, no glare, all 4 corners in the frame.",
    "photo": "Send your visa photo: plain white or light wall behind you, face straight at the camera, no glasses. A phone photo is fine; we check it.",
    "bank_statement": "Send your bank statement as the PDF you download from net banking, covering at least the last 3 months.",
}
STATUS_WORD = {
    DocStatus.OK: "Looks good", DocStatus.RECEIVED: "Saved", DocStatus.WARN: "Needs attention",
    DocStatus.PROBLEM: "Please send it again", DocStatus.PENDING: "Waiting",
}


class CollectionAgent:
    def __init__(self, brain: RulesBrain, store: Optional[DocumentStore] = None, ops: Optional[Ops] = None):
        self.brain = brain
        self.store = store or DocumentStore()
        self.ops = ops or Ops.load()

    # ----- setup -----

    def start(self, s) -> list[str]:
        result = s.last_result or {}
        auths = result.get("authorisations", [])
        if not auths:
            return ["There is no visa plan yet. Type NEW to plan your trip first."]
        if all(a["kind"] == "visa_free" for a in auths):
            carry = "; ".join(d["label"] for a in auths for d in a["checklist"])
            return [f"No visa needed for this trip, so there are no documents to prepare. Just carry: {carry}."]

        items: dict[str, dict] = {}
        for a in auths:
            if a["kind"] == "visa_free":
                continue
            for d in a["checklist"]:
                if d["id"] not in items:
                    items[d["id"]] = {"id": d["id"], "label": d["label"], "status": DocStatus.PENDING.value,
                                      "messages": [], "fields": {}, "file": None, "skipped": False}
        for doc_id in PREPARED_BY_US.keys() & items.keys():
            items[doc_id].update(status=DocStatus.RECEIVED.value, prepared_by_us=True,
                                 messages=["We prepare this for you from your answers. You'll only need to sign it."])
        for doc_id in AFTER_BOOKING & items.keys():
            items[doc_id].update(status=DocStatus.RECEIVED.value, prepared_by_us=True, later=True,
                                 messages=["You get this when you book your appointment. We'll ask for it then."])
        order = [i for i in FIRST if i in items] + [i for i in items if i not in FIRST]
        case = Case(customer_id=s.user_id, destination="+".join(a["destination"] for a in auths),
                    rule_versions=[a["rule_version"] for a in auths])
        case.move(State.DISCOVERED, "agent:discovery").move(State.COLLECTING, "agent:collection")
        todo = [i for i in order if items[i]["status"] == DocStatus.PENDING.value]
        s.collection = {"case": case.model_dump(mode="json"), "items": [items[i] for i in order],
                        "current": todo[0]}
        s.step = "collecting"
        ours = [PREPARED_BY_US[i] for i in order if i in PREPARED_BY_US]
        made = f" We'll prepare the {' and '.join(ours)} for you." if ours else ""
        return [f"Let's build your file. You need to send {len(todo)} documents.{made} I'll ask for them one at a time. "
                "Type SKIP to do one later, or LIST to see what's left.", self._ask(s)]

    # ----- incoming -----

    def handle_text(self, s, text: str) -> list[str]:
        low = text.strip().lower()
        cur = self._item(s, s.collection["current"]) if s.collection.get("current") else None
        if low in ("list", "status", "left"):
            return [self.summary(s)]
        if low in ("skip", "later") and cur:
            cur["skipped"] = True
            return self._next(s, prefix="OK, we'll come back to it.")
        pp = self._item(s, "passport")
        if pp and (pp.get("expert") or {}).get("decision") != "approved" and passport.find_mrz_lines(text):
            # Typed (or pasted) passport lines are accepted whenever the passport is still open, not only when it's next.
            res = passport.check_passport(text=text, **self._passport_args(s))
            if not pp.get("file") and res.status != DocStatus.PROBLEM:
                # The typed lines give us the data; the consulate still needs a copy of the page.
                res.messages.append("We still need a photo or scan of the photo page for the consulate. Send it any time.")
                if res.status == DocStatus.OK:
                    res.status = DocStatus.WARN
            return self._apply(s, pp, res)
        if cur:
            return [f"Please upload: {cur['label']}. Use the upload button, or type SKIP to do it later."]
        return [self.summary(s)]

    def handle_file(self, s, filename: str, data: bytes, doc_id: Optional[str] = None) -> list[str]:
        if not s.collection:
            return ["Finish the trip questions first, then type START to upload documents."]
        doc_id = doc_id or s.collection.get("current")
        item = self._item(s, doc_id) if doc_id else None
        if item is None and s.collection["case"]["state"] == "more_info_requested":
            # The consulate asked for something extra: keep it as a new document for the expert.
            n = sum(1 for i in s.collection["items"] if i["id"].startswith("extra_")) + 1
            item = {"id": f"extra_{n}", "label": f"Extra document {n} (for the consulate)", "status": "pending",
                    "messages": [], "fields": {}, "file": None, "skipped": False}
            s.collection["items"].append(item)
            item["file"] = self.store.put(s.collection["case"]["id"], item["id"], filename, data)
            item["status"] = DocStatus.RECEIVED.value
            item["messages"] = ["Saved. Our expert will send it to the consulate."]
            return [f"*{item['label']}*: Saved. Our expert will send it to the consulate."]
        if item is None:
            return ["All documents are already in. Type LIST to see them."]
        ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in ALLOWED:
            return [f"Please send a JPG, PNG or PDF file. '{filename}' can't be used."]
        if len(data) > MAX_BYTES:
            return ["This file is over 10 MB. Please send a smaller photo or PDF."]

        item["file"] = self.store.put(s.collection["case"]["id"], item["id"], filename, data)
        res = self._check(s, item["id"], data, ext)
        if item["id"] == "passport" and not res.fields and item.get("fields"):
            # Photo unreadable, but the customer typed the lines earlier: keep that data.
            res = CheckResult(status=DocStatus.RECEIVED, fields=item["fields"],
                              messages=["Copy of the passport saved. We already have the details you typed."])
        return self._apply(s, item, res)

    # ----- checks -----

    def _passport_args(self, s) -> dict:
        today = s.now()
        needed = None
        try:
            ret = date.fromisoformat(s.data["return"])
            months = 0
            for a in (s.last_result or {}).get("authorisations", []):
                cid = a["rule_version"].split("@")[0]
                for c in self.brain.corridors():
                    if c.id == cid:
                        months = max(months, c.passport.months_after_return)
            needed = add_months(ret, months)
        except (KeyError, ValueError):
            pass
        return {"expected_expiry": s.data.get("passport_expires"), "needed_until": needed, "today": today}

    def _check(self, s, doc_id: str, data: bytes, ext: str) -> CheckResult:
        if doc_id == "passport":
            if ext == ".pdf":
                return CheckResult(status=DocStatus.RECEIVED, messages=["Saved. A photo (JPG/PNG) of the photo page lets us read it automatically."])
            return passport.check_passport(image=data, **self._passport_args(s))
        if doc_id == "photo":
            dest = next((a["destination"] for a in (s.last_result or {}).get("authorisations", [])
                         if a["kind"] != "visa_free"), "default")
            return photo.check_photo(data, dest)
        if doc_id == "bank_statement":
            pp = self._item(s, "passport") or {}
            f = pp.get("fields", {})
            name = f"{f.get('given_names', '')} {f.get('surname', '')}".strip() or None
            nights = sum(n for _, n in s.data.get("stops", []))
            dest = next((a["destination"] for a in (s.last_result or {}).get("authorisations", [])
                         if a["kind"] != "visa_free"), "default")
            return bank.check_bank_statement(data, today=s.now(), passport_name=name, trip_nights=nights,
                                             per_day_inr=self.ops.funds_per_day(dest), employment=s.data.get("employment"))
        return self._read_with_model(s, doc_id, data)

    def _read_with_model(self, s, doc_id: str, data: bytes) -> CheckResult:
        """Other documents: if a vision model is configured, check it is the right document for the right person."""
        from ..llm import vision
        saved = CheckResult(status=DocStatus.RECEIVED, messages=["Saved. Our expert will check it."])
        if not vision.available():
            return saved
        pp = (self._item(s, "passport") or {}).get("fields", {})
        name = f"{pp.get('given_names', '')} {pp.get('surname', '')}".strip() or None
        res = vision.verify_document(vision.read("document", data), doc_id, name)
        if not res.get("read"):
            return saved
        fields = {"model_read": {k: res[k] for k in ("document_type", "person_name", "issuer", "summary")},
                  "read_by": "vision:" + vision.model_name()}
        if res["problems"]:
            return CheckResult(status=DocStatus.WARN, fields=fields, messages=[
                "Please check this file: it " + "; it ".join(res["problems"]) + ". If it's right, keep it and our expert will look."])
        return CheckResult(status=DocStatus.RECEIVED, fields=fields, messages=[
            f"Saved: {res['summary'] or 'looks like the right document'}. Our expert will check it."])

    def _apply(self, s, item: dict, res: CheckResult) -> list[str]:
        item["status"] = res.status.value
        item["messages"] = res.messages
        item["fields"] = res.fields
        item["skipped"] = False
        item["expert"] = None          # a new file needs a new expert decision
        from . import consistency
        s.collection["consistency"] = consistency.check(s, s.now())
        head = f"*{item['label']}*: {STATUS_WORD[res.status]}"
        body = "\n".join(f"- {m}" for m in res.messages)
        reply = head + ("\n" + body if body else "")
        if res.status == DocStatus.PROBLEM:
            return [reply + "\n\nPlease send it again."]
        return [reply] + self._next(s)

    # ----- navigation -----

    def _item(self, s, doc_id: str) -> Optional[dict]:
        return next((i for i in s.collection["items"] if i["id"] == doc_id), None)

    def _next(self, s, prefix: str = "") -> list[str]:
        items = s.collection["items"]
        pending = [i for i in items if i["status"] == DocStatus.PENDING.value and not i["skipped"]]
        if not pending:
            pending = [i for i in items if i["status"] == DocStatus.PENDING.value]   # come back to skipped ones
            for i in pending:
                i["skipped"] = False
        out = [prefix] if prefix else []
        if pending:
            s.collection["current"] = pending[0]["id"]
            return out + [self._ask(s)]
        s.collection["current"] = None
        return out + self._finish(s)

    def _ask(self, s) -> str:
        item = self._item(s, s.collection["current"])
        mine = [i for i in s.collection["items"] if not i.get("prepared_by_us")]
        done = sum(1 for i in mine if i["status"] != DocStatus.PENDING.value)
        total = len(mine)
        tip = TIPS.get(item["id"], f"Send {item['label'][0].lower() + item['label'][1:]} as a PDF or photo.")
        return f"Document {done + 1} of {total}: *{item['label']}*\n{tip}"

    def _finish(self, s) -> list[str]:
        items = s.collection["items"]
        problems = [i for i in items if i["status"] == DocStatus.PROBLEM.value]
        if problems:
            s.collection["current"] = problems[0]["id"]
            return [f"Almost done. Please send *{problems[0]['label']}* again."]
        case = Case.model_validate(s.collection["case"])
        if case.state == State.COLLECTING:
            case.move(State.DOCS_COMPLETE, "agent:collection").move(State.IN_REVIEW, "agent:orchestrator")
            s.collection["case"] = case.model_dump(mode="json")
        warns = [i for i in items if i["status"] == DocStatus.WARN.value]
        msg = "All documents are in. A visa expert will now review your full file and message you here with any fixes."
        if warns:
            msg += "\n\nThe expert will look closely at: " + ", ".join(i["label"] for i in warns) + "."
        return [msg]

    def summary(self, s) -> str:
        lines = ["*Your documents*"]
        for i in s.collection["items"]:
            word = ("After booking" if i.get("later") else "We prepare this") if i.get("prepared_by_us") else STATUS_WORD[DocStatus(i["status"])]
            lines.append(f"- {i['label']}: {word}")
        return "\n".join(lines)
