"""HTTP API. Run: uvicorn visa_agent.api:app --reload"""
from __future__ import annotations

import json
import logging

from pathlib import Path

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .channels import whatsapp
from .conversation.flow import DiscoveryChat

from .collection.mrz import MRZError, MRZResult, parse_td3
from .discovery.engine import DiscoveryEngine
from .models import DiscoveryResult, TripRequest
from .rules_brain.loader import get_brain

app = FastAPI(title="Visa Agent", version="0.7.0")

# ---------- security: headers + simple rate limits ----------

import time as _time  # noqa: E402
from collections import defaultdict, deque  # noqa: E402

_LIMITS = {"/chat": 60, "/upload": 20, "/expert/login": 10, "/webhook/whatsapp": 300}   # requests per minute per IP
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline'; frame-src 'self'; frame-ancestors 'none'")


@app.middleware("http")
async def security(request, call_next):
    limit = _LIMITS.get(request.url.path)
    if limit:
        ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0].strip()
        q = _hits[(ip, request.url.path)]
        now = _time.monotonic()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= limit:
            return Response("Too many requests. Please wait a minute.", status_code=429, headers={"Retry-After": "60"})
        q.append(now)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers.setdefault("Content-Security-Policy", _CSP)
    return response


@app.get("/health")
def health() -> dict:
    brain = get_brain()
    return {"ok": True, "corridors": len(brain.corridors()), "strict": brain.strict}


@app.get("/rules")
def rules() -> list[dict]:
    return [
        {"id": c.id, "version": c.version, "destination": c.destination,
         "status": c.status.value, "options": [o.id for o in c.options]}
        for c in get_brain().corridors()
    ]


@app.post("/discover", response_model=DiscoveryResult)
def discover(req: TripRequest) -> DiscoveryResult:
    return DiscoveryEngine(get_brain()).run(req)


class MRZIn(BaseModel):
    line1: str
    line2: str


@app.post("/mrz/parse", response_model=MRZResult)
def mrz(body: MRZIn) -> MRZResult:
    try:
        return parse_td3(body.line1, body.line2)
    except MRZError as e:
        raise HTTPException(status_code=422, detail=str(e))


# ---------- chat ----------

_chat: DiscoveryChat | None = None
_seen_messages: set[str] = set()   # WhatsApp may resend a message; reply once


def get_chat() -> DiscoveryChat:
    global _chat
    if _chat is None:
        _chat = DiscoveryChat(get_brain())
    return _chat


class ChatIn(BaseModel):
    user_id: str
    text: str


@app.post("/chat")
def chat(body: ChatIn) -> dict:
    from .conversation.flow import STEP_INDEX, STEPS
    bot = get_chat()
    replies = bot.handle(body.user_id, body.text)
    return _state(bot, body.user_id, replies)


def _state(bot, user_id: str, replies: list[str]) -> dict:
    from .conversation.flow import STEP_INDEX, STEPS
    s = bot.store.get(user_id)
    if s.step in ("done", "collecting"):
        progress = 1.0
    elif s.step in STEP_INDEX:
        progress = STEP_INDEX[s.step] / len(STEPS)
    else:
        progress = 0.0
    collection = None
    if s.collection:
        from .appointments.board import SlotBoard, matches, wants
        from .journey.customer import needs_appointment
        need = wants(s)
        collection = {
            "history": [{"state": e["to_state"], "at": e["at"]} for e in s.collection["case"]["history"]],
            "needs_appointment": needs_appointment(s),
            "appointment_pref": s.collection.get("appointment_pref"),
            "appointment": s.collection.get("appointment"),
            "reference": s.collection.get("reference"),
            "pack_ready": bool(s.collection.get("pack")),
            "open_slots": [r for r in SlotBoard().all() if need and matches(r, need)][:5],
            "current": s.collection.get("current"),
            "case_state": s.collection["case"]["state"],
            "items": [{**{k: i[k] for k in ("id", "label", "status", "messages")},
                       "prepared_by_us": bool(i.get("prepared_by_us")), "later": bool(i.get("later")),
                       "expert": (i.get("expert") or {}).get("decision")} for i in s.collection["items"]],
        }
    from .expert.review import pop_outbox
    updates = pop_outbox(s) if s.outbox else []
    if updates:
        bot.store.save(s)
    from .llm import claude as _llm
    return {"replies": updates + replies, "step": s.step, "lang": s.lang, "progress": round(progress, 2),
            "trip": s.data, "result": s.last_result, "collection": collection, "key": s.access_key,
            "llm": _llm.available()}


@app.get("/my/pack")
def my_pack(user_id: str, key: str) -> Response:
    """The customer's own submission pack (cover letter to sign, itinerary, form data)."""
    import hmac
    s = get_chat().store.get(user_id)
    if not hmac.compare_digest(key, s.access_key) or not s.collection or not s.collection.get("pack"):
        raise HTTPException(status_code=404, detail="Not found")
    data = get_chat().collector.store.get(s.collection["pack"]["file"]["path"])
    return Response(content=data, media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "Content-Disposition": 'inline; filename="visa-pack.pdf"'})


@app.get("/updates")
def updates(user_id: str) -> dict:
    """The web page polls this while the expert reviews the file."""
    return _state(get_chat(), user_id, [])


@app.post("/upload")
async def upload(user_id: str = Form(...), file: UploadFile = File(...), doc_id: str | None = Form(None)) -> dict:
    data = await file.read(10 * 1024 * 1024 + 1)
    bot = get_chat()
    replies = bot.handle_file(user_id, file.filename or "upload", data, doc_id)
    return _state(bot, user_id, replies)


_WEB_DIR = Path(__file__).parent / "web"


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return (_WEB_DIR / "landing.html").read_text(encoding="utf-8")


@app.get("/app", response_class=HTMLResponse)
def customer_app() -> str:
    return (_WEB_DIR / "app.html").read_text(encoding="utf-8")


@app.get("/classic", response_class=HTMLResponse)
def classic_chat() -> str:
    """The original chat-only page, kept for people who prefer typing."""
    return (_WEB_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/countries")
def countries() -> list[dict]:
    """Every country the planner can search, and whether we have rules for it."""
    from .conversation.parsers import COUNTRY_NAMES
    from .rules_brain.loader import SCHENGEN as SCHENGEN_SET
    brain = get_brain()
    out = []
    for code, name in COUNTRY_NAMES.items():
        if code == "SCHENGEN":
            continue
        out.append({"code": code, "name": name.replace("the ", ""), "covered": brain.get("IN", code) is not None,
                    "schengen": code in SCHENGEN_SET})
    return sorted(out, key=lambda c: c["name"])


@app.get("/destinations")
def destinations() -> list[dict]:
    """Summary cards for the landing page, straight from the rules."""
    from .conversation.parsers import COUNTRY_NAMES
    cards = []
    for c in get_brain().corridors():
        open_to_all = [o for o in c.options if o.eligible_if == "always"] or c.options
        opt = min(open_to_all, key=lambda o: o.priority)
        fee = next((f for f in opt.fees if f.amount and f.applies_to in ("adult", "all")), None)
        cards.append({
            "code": c.destination, "name": COUNTRY_NAMES.get(c.destination, c.destination).replace("the ", ""),
            "kind": opt.kind, "visa": opt.name, "max_stay_days": opt.max_stay_days,
            "fee": f"{fee.amount:g} {fee.currency}" if fee else None,
            "processing_days": opt.timing.processing_days_typical,
            "status": c.status.value,
        })
    order = {"SCHENGEN": 0, "AE": 1, "GB": 2, "US": 3, "JP": 4, "VN": 5, "NP": 6, "BT": 7}
    return sorted(cards, key=lambda x: order.get(x["code"], 9))


@app.get("/webhook/whatsapp")
def whatsapp_verify(
    mode: str | None = Query(None, alias="hub.mode"),
    token: str | None = Query(None, alias="hub.verify_token"),
    challenge: str | None = Query(None, alias="hub.challenge"),
) -> Response:
    answer = whatsapp.verify_subscription(mode, token, challenge)
    if answer is None:
        raise HTTPException(status_code=403, detail="verification failed")
    return Response(content=answer, media_type="text/plain")


@app.post("/webhook/whatsapp")
async def whatsapp_receive(request: Request) -> dict:
    raw = await request.body()
    if not whatsapp.signature_ok(raw, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(status_code=401, detail="bad signature")
    payload = json.loads(raw or b"{}")
    sent = 0
    for msg in whatsapp.parse_webhook(payload):
        if msg.message_id in _seen_messages:
            continue
        _seen_messages.add(msg.message_id)
        if msg.kind in ("image", "document"):
            data = whatsapp.download_media(msg.media_id)
            if data is None:
                replies = ["Sorry, we couldn't download that file. Please send it again."]
            else:
                replies = get_chat().handle_file(msg.from_number, msg.filename, data)
        elif msg.kind in ("text", "interactive", "button"):
            replies = get_chat().handle(msg.from_number, msg.text)
        else:
            replies = ["Please send text, a photo or a PDF."]
        for reply in replies:
            whatsapp.send_text(msg.from_number, reply)
            sent += 1
    return {"ok": True, "sent": sent}


# ---------- expert review ----------

from .expert import review  # noqa: E402

_EXPERT_HTML = Path(__file__).parent / "web" / "expert.html"
_MEDIA = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
          ".webp": "image/webp", ".heic": "image/heic"}


def require_expert(va_expert: str | None = Cookie(None)) -> None:
    if not review.check_cookie(va_expert):
        raise HTTPException(status_code=401, detail="Sign in as an expert first")


def _notify(user_id: str):
    # WhatsApp customers (phone numbers) get expert messages straight away; web users see them on the page.
    if user_id.isdigit():
        return lambda text: whatsapp.send_text(user_id, text)
    return None


def _case_session(user_id: str):
    s = get_chat().store.get(user_id)
    if not s.collection:
        raise HTTPException(status_code=404, detail="No case for this customer")
    return s


@app.get("/expert", response_class=HTMLResponse)
def expert_page() -> str:
    return _EXPERT_HTML.read_text(encoding="utf-8")


class LoginIn(BaseModel):
    token: str


@app.post("/expert/login")
def expert_login(body: LoginIn, response: Response) -> dict:
    if not review.check_token(body.token):
        raise HTTPException(status_code=401, detail="Wrong access code")
    response.set_cookie("va_expert", review.session_cookie_value(review.expert_token()),
                        httponly=True, samesite="strict", max_age=12 * 3600)
    return {"ok": True}


@app.post("/expert/logout")
def expert_logout(response: Response) -> dict:
    response.delete_cookie("va_expert")
    return {"ok": True}


@app.get("/expert/cases", dependencies=[Depends(require_expert)])
def expert_cases() -> list[dict]:
    rows = [review.case_summary(s) for s in get_chat().store.all() if s.collection]
    order = {"in_review": 0, "collecting": 1, "ready_to_file": 2}
    return sorted(rows, key=lambda r: (order.get(r["state"], 3), r["updated_at"] or ""), reverse=False)


@app.get("/expert/cases/{user_id}", dependencies=[Depends(require_expert)])
def expert_case(user_id: str) -> dict:
    return review.case_detail(_case_session(user_id))


@app.get("/expert/cases/{user_id}/docs/{doc_id}/file", dependencies=[Depends(require_expert)])
def expert_doc_file(user_id: str, doc_id: str) -> Response:
    s = _case_session(user_id)
    item = next((i for i in s.collection["items"] if i["id"] == doc_id), None)
    if not item or not item.get("file"):
        raise HTTPException(status_code=404, detail="No file")
    data = get_chat().collector.store.get(item["file"]["path"])
    ext = Path(item["file"]["filename"]).suffix.lower()
    return Response(content=data, media_type=_MEDIA.get(ext, "application/octet-stream"),
                    headers={"Cache-Control": "no-store", "Content-Disposition": "inline",
                             "X-Content-Type-Options": "nosniff"})


class DocDecision(BaseModel):
    decision: str
    expert: str
    note: str = ""


@app.post("/expert/cases/{user_id}/docs/{doc_id}", dependencies=[Depends(require_expert)])
def expert_doc_decision(user_id: str, doc_id: str, body: DocDecision) -> dict:
    bot = get_chat()
    s = _case_session(user_id)
    try:
        review.decide_document(s, doc_id, body.decision, body.expert, body.note, notify=_notify(user_id))
    except review.ReviewError as e:
        raise HTTPException(status_code=400, detail=str(e))
    bot.store.save(s)
    return review.case_detail(s)


class FileDecision(BaseModel):
    expert: str
    note: str = ""


@app.post("/expert/cases/{user_id}/approve", dependencies=[Depends(require_expert)])
def expert_approve(user_id: str, body: FileDecision) -> dict:
    bot = get_chat()
    s = _case_session(user_id)
    try:
        review.approve_file(s, body.expert, body.note, notify=_notify(user_id))
    except review.ReviewError as e:
        raise HTTPException(status_code=400, detail=str(e))
    bot.store.save(s)
    return review.case_detail(s)


# ---------- submission pack, status, slots, rules (expert) ----------

from .journey import customer as journey  # noqa: E402
from .submission import pack as packmod  # noqa: E402


def _need_approved(s) -> None:
    if s.collection["case"]["state"] in ("collecting", "docs_complete", "in_review"):
        raise HTTPException(status_code=400, detail="Approve the file first")


@app.get("/expert/cases/{user_id}/pack", dependencies=[Depends(require_expert)])
def expert_pack(user_id: str) -> dict:
    s = _case_session(user_id)
    saved = s.collection.get("pack") or {}
    fields = packmod.form_fields(s, saved.get("overrides"))
    return {"fields": fields, "letter": saved.get("letter") or packmod.draft_cover_letter(s, fields),
            "itinerary": packmod.itinerary(s), "checklist": packmod.checklist_in_order(s),
            "pack": {k: v for k, v in saved.items() if k != "file"} or None}


class PackIn(BaseModel):
    expert: str
    letter: str
    overrides: dict[str, str] = {}


@app.post("/expert/cases/{user_id}/pack", dependencies=[Depends(require_expert)])
def expert_make_pack(user_id: str, body: PackIn) -> dict:
    from datetime import datetime, timezone
    bot = get_chat()
    s = _case_session(user_id)
    _need_approved(s)
    if not body.expert.strip():
        raise HTTPException(status_code=400, detail="expert name is required")
    overrides = {k: v.strip() for k, v in body.overrides.items() if v and v.strip()}
    fields = packmod.form_fields(s, overrides)
    letter = packmod.fill_placeholders(body.letter, fields)
    pdf = packmod.build_pdf(s, fields, letter, body.expert.strip())
    meta = bot.collector.store.put(s.collection["case"]["id"], "submission_pack", "pack.pdf", pdf)
    first = not s.collection.get("pack")
    s.collection["pack"] = {"file": meta, "letter": letter, "overrides": overrides, "by": body.expert.strip(),
                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "to_fill": sum(f["value"] == packmod.TO_FILL for f in fields)}
    if first:
        msg = ("Your submission pack is ready: cover letter, day-wise itinerary and form details. "
               "Open it from your visa file, check every detail, and sign the cover letter.")
        s.outbox.append(msg)
        if user_id.isdigit():
            whatsapp.send_text(user_id, msg)
    bot.store.save(s)
    return expert_pack(user_id)


@app.get("/expert/cases/{user_id}/pack/file", dependencies=[Depends(require_expert)])
def expert_pack_file(user_id: str) -> Response:
    s = _case_session(user_id)
    if not s.collection.get("pack"):
        raise HTTPException(status_code=404, detail="No pack yet")
    data = get_chat().collector.store.get(s.collection["pack"]["file"]["path"])
    return Response(content=data, media_type="application/pdf", headers={"Cache-Control": "no-store"})


class StatusIn(BaseModel):
    status: str
    expert: str
    note: str = ""
    reference: str = ""


@app.post("/expert/cases/{user_id}/status", dependencies=[Depends(require_expert)])
def expert_status(user_id: str, body: StatusIn) -> dict:
    bot = get_chat()
    s = _case_session(user_id)
    try:
        journey.set_status(s, body.status, body.expert, body.note, body.reference, notify=_notify(user_id))
    except journey.JourneyError as e:
        raise HTTPException(status_code=400, detail=str(e))
    bot.store.save(s)
    return review.case_detail(s)


class SlotIn(BaseModel):
    country: str
    city: str
    date: str
    expert: str
    note: str = ""


@app.get("/expert/slots", dependencies=[Depends(require_expert)])
def expert_slots() -> dict:
    from .appointments.board import SlotBoard, matches, wants
    board = SlotBoard()
    waiting = [{"user_id": s.user_id, **w} for s in get_chat().store.all() if (w := wants(s))]
    slots = [{**r, "matches": sum(matches(r, w) for w in waiting)} for r in board.all()]
    return {"slots": slots, "waiting": waiting}


@app.post("/expert/slots", dependencies=[Depends(require_expert)])
def expert_add_slot(body: SlotIn) -> dict:
    from .appointments.board import SlotBoard
    try:
        row = SlotBoard().add(body.country, body.city, body.date, body.expert, body.note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    told = journey.notify_slot(get_chat(), row, send=whatsapp.send_text)
    return {"slot": row, "customers_told": told}


@app.post("/expert/slots/{slot_id}/close", dependencies=[Depends(require_expert)])
def expert_close_slot(slot_id: str) -> dict:
    from .appointments.board import SlotBoard
    SlotBoard().close(slot_id)
    return {"ok": True}


@app.get("/expert/rules", dependencies=[Depends(require_expert)])
def expert_rules() -> dict:
    from .rules_brain import watcher
    corridors = [{"id": c.id, "version": c.version, "destination": c.destination, "status": c.status.value,
                  "approved_by": c.approved_by, "options": [o.name for o in c.options],
                  "sources": [s.url for s in c.sources]} for c in get_brain().corridors()]
    return {"corridors": sorted(corridors, key=lambda c: c["id"]), "watch": watcher.last_report()}


@app.post("/expert/rules/check", dependencies=[Depends(require_expert)])
def expert_rules_check() -> dict:
    from .rules_brain import watcher
    watcher.run(get_brain())
    return expert_rules()


@app.get("/expert/overview", dependencies=[Depends(require_expert)])
def expert_overview() -> dict:
    from .analytics import overview
    return overview(get_chat().store.all(), get_brain())
