"""HTTP API. Run: uvicorn visa_agent.api:app --reload"""
from __future__ import annotations

import json
import logging

from pathlib import Path

from fastapi import Cookie, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .channels import whatsapp
from .conversation.flow import DiscoveryChat

from .collection.mrz import MRZError, MRZResult, parse_td3
from .discovery.engine import DiscoveryEngine
from .models import DiscoveryResult, TripRequest
from .rules_brain.loader import get_brain

log = logging.getLogger("visa_agent.api")

# Web sessions are named by a random id the browser makes ("web-" or "demo-" plus 16+ random characters);
# that id is what keeps one customer's file away from another. WhatsApp sessions are named by phone
# number, which anyone could guess, so the web endpoints never accept them: those customers are only
# reachable through the signed WhatsApp webhook and the expert desk.
import re as _re  # noqa: E402

_WEB_ID = _re.compile(r"(web|demo)-[A-Za-z0-9_-]{16,64}")


def _web_user(user_id: str | None) -> str:
    if not user_id or not _WEB_ID.fullmatch(user_id):
        raise HTTPException(status_code=404, detail="Not found")
    return user_id


def _same(a: str | None, b: str | None) -> bool:
    """Constant-time compare that never raises (hmac refuses non-ASCII str)."""
    import hmac
    return bool(a) and bool(b) and hmac.compare_digest(str(a).encode(), str(b).encode())

from contextlib import asynccontextmanager  # noqa: E402

from .mcp_server import http_app as _mcp_http_app, mcp as _mcp  # noqa: E402

_mcp_app = _mcp_http_app()


@asynccontextmanager
async def _lifespan(_app):
    # The MCP app is mounted as a sub-app, whose own lifespan never runs: start its session manager here.
    async with _mcp.session_manager.run():
        yield


app = FastAPI(title="Visa Agent", version=__import__("visa_agent").__version__, lifespan=_lifespan)


class _MCPEndpoint:
    """Serve the MCP app at exactly /mcp (clients POST there; a redirect to /mcp/ would break some)."""

    async def __call__(self, scope, receive, send):
        await _mcp_app({**scope, "path": "/", "raw_path": b"/"}, receive, send)


# Remote MCP endpoint (streamable HTTP, stateless JSON): https://<host>/mcp
from starlette.routing import Route as _Route  # noqa: E402

app.router.routes.append(_Route("/mcp", endpoint=_MCPEndpoint(), methods=["GET", "POST", "DELETE"]))
app.mount("/mcp/", _mcp_app)

# ---------- security: headers + simple rate limits ----------

import time as _time  # noqa: E402
from collections import defaultdict, deque  # noqa: E402

_LIMITS = {"/chat": 60, "/upload": 20, "/my/track": 20, "/expert/login": 10, "/webhook/whatsapp": 300, "/mcp": 120, "/mcp/": 120}   # requests per minute per IP
# Load tests and demos from one machine can raise them: VISA_AGENT_RATE_LIMIT_SCALE=20
_LIMITS = {k: int(v * float(__import__("os").environ.get("VISA_AGENT_RATE_LIMIT_SCALE", "1"))) for k, v in _LIMITS.items()}
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self'; "
        "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'; object-src 'none'")


def _client_ip(request) -> str:
    """The visitor's IP for rate limits. Vercel sets x-real-ip itself. Behind another proxy the
    *last* x-forwarded-for entry is the one our proxy added; the first one is whatever the client sent."""
    from .db import on_serverless
    real = request.headers.get("x-real-ip")
    if real and on_serverless():                     # only Vercel's own header is trusted
        return real.strip()
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "?"


@app.middleware("http")
async def security(request, call_next):
    limit = _LIMITS.get(request.url.path)
    if limit:
        ip = _client_ip(request)
        if len(_hits) > 20000:                       # forget idle visitors so memory stays flat
            for k in [k for k, v in _hits.items() if not v or _time.monotonic() - v[-1] > 60]:
                del _hits[k]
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
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers.setdefault("Content-Security-Policy", _CSP)
    return response


@app.get("/health")
def health() -> dict:
    brain = get_brain()
    from .db import backend_name
    return {"ok": True, "corridors": len(brain.corridors()), "strict": brain.strict, "storage": backend_name()}


def max_upload_bytes() -> int:
    """Vercel refuses request bodies over 4.5 MB before they reach us, so stay under it there."""
    from .db import on_serverless
    return 4 * 1024 * 1024 if on_serverless() else 10 * 1024 * 1024


@app.get("/config")
def client_config() -> dict:
    """Limits the web app needs before it sends anything."""
    return {"max_upload_bytes": max_upload_bytes()}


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
        raise HTTPException(status_code=422, detail=str(e)) from None


# ---------- chat ----------

_chat: DiscoveryChat | None = None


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
    _web_user(body.user_id)
    bot = get_chat()
    replies = bot.handle(body.user_id, body.text)
    return _state(bot, body.user_id, replies)


def _money_view(s) -> dict | None:
    """What the bank statement shows, in the customer's terms (no transaction lines)."""
    item = next((i for i in s.collection["items"] if i["id"] == "bank_statement"), None)
    an = ((item or {}).get("fields") or {}).get("analysis") or {}
    if not an.get("read"):
        return None
    keep = ("average_daily_balance_inr", "closing_balance_inr", "minimum_balance_inr", "period_days")
    return {**{k: an[k] for k in keep}, "salary_credits": len(an["salary_credits"]),
            "large_recent_credits": len(an["large_recent_credits"]),
            "suggested_minimum_inr": (item.get("fields") or {}).get("suggested_minimum_inr")}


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
        from .journey.insight import insight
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
            "consistency": [{k: f[k] for k in ("code", "severity", "message")} for f in s.collection.get("consistency", [])],
            "money": _money_view(s),
            "insight": insight(s, today=s.now()),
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
    s = get_chat().store.get(_web_user(user_id))
    if not _same(key, s.access_key) or not s.collection or not s.collection.get("pack"):
        raise HTTPException(status_code=404, detail="Not found")
    data = get_chat().collector.store.get(s.collection["pack"]["file"]["path"])
    return Response(content=data, media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "Content-Disposition": 'inline; filename="visa-pack.pdf"'})


class TrackIn(BaseModel):
    user_id: str
    key: str
    text: str = Field(max_length=2000)


@app.post("/my/track")
def my_track(body: TrackIn) -> dict:
    """The customer pastes a status SMS or email from the visa centre or portal. We read the stage
    from its wording and record it as "reported by you"; only our expert moves the case itself."""
    from datetime import datetime, timezone
    from .journey.updates import read_update
    bot = get_chat()
    s = bot.store.get(_web_user(body.user_id))
    if not _same(body.key, s.access_key) or not s.collection:
        raise HTTPException(status_code=404, detail="Not found")
    found = read_update(body.text)
    if not found:
        return {**_state(bot, body.user_id, []), "read": None}
    report = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "stage": found["stage"],
              "label": found["label"], "meaning": found["meaning"], "text": " ".join(body.text.split())[:280]}
    s.collection.setdefault("tracking_reports", []).append(report)
    s.collection["tracking_reports"] = s.collection["tracking_reports"][-20:]
    if found.get("reference") and not s.collection.get("reference"):
        s.collection["reference"] = found["reference"]
    bot.store.save(s)
    return {**_state(bot, body.user_id, []), "read": report}


@app.get("/updates")
def updates(user_id: str) -> dict:
    """The web page polls this while the expert reviews the file."""
    return _state(get_chat(), _web_user(user_id), [])


@app.post("/upload")
async def upload(user_id: str = Form(...), file: UploadFile = File(...), doc_id: str | None = Form(None)) -> dict:
    _web_user(user_id)
    limit = max_upload_bytes()
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"That file is over {limit // (1024 * 1024)} MB. Send a smaller photo or a PDF.")
    bot = get_chat()
    replies = bot.handle_file(user_id, file.filename or "upload", data, doc_id)
    return _state(bot, user_id, replies)


_WEB_DIR = Path(__file__).parent / "web"

from fastapi.staticfiles import StaticFiles  # noqa: E402

app.mount("/static", StaticFiles(directory=_WEB_DIR / "static"), name="static")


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


_PUBLIC_CACHE = {"Cache-Control": "public, max-age=300, s-maxage=3600"}


@app.get("/countries")
def countries(response: Response) -> list[dict]:
    """Every country the planner can search, and whether we have rules for it."""
    response.headers.update(_PUBLIC_CACHE)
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
def destinations(response: Response) -> list[dict]:
    """Summary cards for the landing page, straight from the rules."""
    response.headers.update(_PUBLIC_CACHE)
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
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="not JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="not a WhatsApp event")
    sent = 0
    for msg in whatsapp.parse_webhook(payload):
        from .db import first_time
        if not first_time("wa:" + msg.message_id):   # WhatsApp may resend a message; reply once
            continue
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


@app.get("/expert/session")
def expert_session(va_expert: str | None = Cookie(None)) -> dict:
    """Whether this browser is signed in to the expert desk. Says nothing else."""
    return {"signed_in": review.check_cookie(va_expert)}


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
        raise HTTPException(status_code=400, detail=str(e)) from None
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
        raise HTTPException(status_code=400, detail=str(e)) from None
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
        raise HTTPException(status_code=400, detail=str(e)) from None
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
        raise HTTPException(status_code=400, detail=str(e)) from None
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


@app.get("/expert/rule-proposals", dependencies=[Depends(require_expert)])
def expert_rule_proposals() -> list[dict]:
    """What the rules agent proposed after official pages changed (newest first)."""
    from .rules_brain.agent import saved_proposals
    return [{k: v for k, v in p.items() if k != "new_yaml"} | {"has_file": bool(p.get("new_yaml"))} for p in saved_proposals()]


@app.post("/expert/rules/check", dependencies=[Depends(require_expert)])
def expert_rules_check() -> dict:
    from .rules_brain import watcher
    watcher.run(get_brain())
    return expert_rules()


@app.get("/expert/overview", dependencies=[Depends(require_expert)])
def expert_overview() -> dict:
    from .analytics import overview
    return overview(get_chat().store.all(), get_brain())


# ---------- scheduled jobs (Vercel Cron, or any scheduler) ----------

def _cron_allowed(authorization: str | None) -> None:
    import hmac
    import os
    secret = os.environ.get("CRON_SECRET", "")
    if not secret or not authorization or not hmac.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "not allowed")


def _job(name: str) -> dict:
    if name == "tick":
        from .journey import reminders
        return {"reminders_sent": reminders.run(get_chat(), send=whatsapp.send_text)}
    if name == "watch-rules":
        from .llm.openai_compat import TextModel
        from .rules_brain import agent, watcher
        from .rules_brain.loader import default_rules_dir
        model = TextModel.from_env()
        report = watcher.run(get_brain(), on_change=lambda url, old, new, cs: agent.handle_change(
            url, old, new, cs, rules_dir=default_rules_dir(), model=model, open_pull_request=True))
        return {"pages": len(report), "changed": sum(r["status"] == "changed" for r in report),
                "errors": sum(r["status"] == "error" for r in report)}
    if name == "purge":
        import os
        from .journey.retention import purge
        return {"cases_deleted": purge(days=int(os.environ.get("VISA_AGENT_RETENTION_DAYS", "30")), chat=get_chat())}
    raise HTTPException(404, "unknown job")


@app.get("/cron/{name}")
def cron(name: str, authorization: str | None = Header(None)) -> dict:
    """Vercel Cron calls these with `Authorization: Bearer $CRON_SECRET`.
    `daily` runs all three, for plans that allow one cron job a day."""
    _cron_allowed(authorization)
    if name != "daily":
        return {name: _job(name)}
    out = {}
    for job in ("tick", "purge", "watch-rules"):
        try:
            out[job] = _job(job)
        except Exception as e:   # one failing job must not stop the others
            log.exception("cron job %s failed", job)
            out[job] = {"error": str(e)[:200]}
    return out


# ---------- public demo: sample documents, no real passport needed ----------

def _demo_on() -> bool:
    import os
    return os.environ.get("VISA_AGENT_DEMO", "1") != "0"


@app.get("/demo/sample/{doc_id}")
def demo_sample(doc_id: str, user_id: str = "") -> Response:
    """A clearly marked sample file for one checklist item. Only for demo sessions."""
    import re
    if not _demo_on():
        raise HTTPException(404, "Demo is off")
    if not user_id.startswith("demo-") or not _WEB_ID.fullmatch(user_id) or not re.fullmatch(r"[a-z_0-9]{2,40}", doc_id):
        raise HTTPException(400, "Samples are only for demo trips")
    from . import samples
    s = get_chat().store.get(user_id)
    name, data, mime = samples.sample_for(doc_id, trip=s.data)
    return Response(content=data, media_type=mime,
                    headers={"Cache-Control": "no-store", "Content-Disposition": f'inline; filename="{name}"'})


@app.get("/demo/passport-lines")
def demo_passport_lines() -> dict:
    """The machine-readable lines of the sample passport (what a customer would type)."""
    from datetime import date as _d
    from . import samples
    if not _demo_on():
        raise HTTPException(404, "Demo is off")
    t = _d.today()
    p = samples.SAMPLE_PERSON
    l1, l2 = samples.mrz_lines(p["surname"], p["given"], p["number"], _d(1992, 3, 15), t.replace(year=t.year + 6))
    return {"line1": l1, "line2": l2, "expires": t.replace(year=t.year + 6).isoformat()}


@app.get("/demo/config")
def demo_config() -> dict:
    return {"enabled": _demo_on()}
