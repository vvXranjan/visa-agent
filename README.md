# Visa Agent

An AI visa agent for Indian travellers. The customer gives 5 things. The agents work out the right visa and collect a checked file. A human expert signs off before filing. The agents then track the case to the end.

Research and roadmap: [Visa Agent — Research and Roadmap](https://claude.ai/artifact/Qn43EHTtbMUq69gxPRFpbo)

## What is built (v0.8: Phases 1 and 2 complete, pilot-ready)

| Part | Status | Where |
| --- | --- | --- |
| Rules Brain: versioned YAML rules, each with sources and a review status | Done | `rules/`, `src/visa_agent/rules_brain/` |
| Seed rules: Schengen, UK, UAE, Japan, Vietnam (all **draft**) | Done | `rules/corridors/` |
| Discovery engine: visa type, where to apply, fees, timeline, passport checks, risk flags, checklist | Done | `src/visa_agent/discovery/engine.py` |
| Passport MRZ reader with check digits | Done | `src/visa_agent/collection/mrz.py` |
| Case state machine (expert sign-off enforced) | Done | `src/visa_agent/orchestrator/case.py` |
| HTTP API + CLI | Done | `src/visa_agent/api.py`, `cli.py` |
| Discovery chat: one question at a time, English + Hindi, understands short answers | Done | `src/visa_agent/conversation/` |
| Landing page at `/`: trip search, how it works, destination cards from the rules (`/destinations`), data promises, FAQ | Done | `web/landing.html` |
| Customer app at `/app` (desktop + phone): visual trip planner, visa plan with stamp and timeline, document cards with drag-and-drop, appointment city and slots, status timeline, assistant drawer, pop-up updates | Done | `web/app.html` |
| Chat-only page (the first UI), kept at `/classic` | Done | `web/index.html` |
| WhatsApp Cloud API webhook (verify, signature check, receive, send) | Done | `src/visa_agent/channels/whatsapp.py` |
| Warnings in Hindi (all engine flags) | Done | `conversation/messages.py` |
| Optional Claude layer: rewrites messy answers (then checked by the normal parser), answers questions using only our rules | Done | `llm/claude.py` |
| Reminders: missing documents, appointment city, submit deadline, appointment tomorrow, sign the pack (each sent once) | Done | `journey/reminders.py`, `visa-agent tick` |
| US B1/B2 rules (draft), documents that only exist after booking are not requested early | Done | `rules/corridors/in-us.yaml` |
| SQLite storage (encrypted rows), Docker, security headers, rate limits | Done | `conversation/flow.py`, `Dockerfile`, `DEPLOY.md` |
| Expert Overview: funnel, review time, documents sent back, outcomes vs public refusal rate | Done | `analytics.py`, `web/expert.html` |
| Collection agent: asks for each document, checks it, asks again if needed; SKIP / LIST | Done | `src/visa_agent/collection/agent.py` |
| Passport: reads the MRZ (photo via OCR, or typed), check digits, repairs OCR slips, expiry vs trip | Done | `collection/passport.py` |
| Photo: 35 x 45 mm shape, resolution, plain light background | Done | `collection/photo.py` |
| Bank statement PDF: holder name vs passport, closing balance vs trip, statement dates | Done | `collection/bank.py` |
| Encrypted document storage (Fernet), per-case delete | Done | `collection/store.py` |
| Uploads in the web page, on WhatsApp (photos/PDFs) and in the terminal (`/upload`) | Done | |
| Rules Watcher: daily check of every source page, flags changes for expert review | Done | `rules_brain/watcher.py`, `visa-agent watch-rules` |
| Expert desk at `/expert`: case list, document previews, what the agent read, approve / send back with a note, approve file | Done | `src/visa_agent/expert/`, `web/expert.html` |
| Customer journey tracker (documents, expert review, appointment, submitted, decision) with live updates | Done | `web/app.html` |
| DPDP: consent before upload, DELETE MY DATA, new trip removes old files, `visa-agent purge --days 30` | Done | `conversation/flow.py`, `journey/retention.py` |
| Submission pack: form data (with source of every value, TO FILL for unknowns), cover letter, itinerary, checklist in consulate order, PDF | Done | `submission/pack.py` |
| Appointment slot board (team-entered, no bots), matching by country + city + deadline, alerts, customer reports booking | Done | `appointments/board.py`, `journey/customer.py` |
| Status tracking: submitted, biometrics, more info requested (extra uploads), approved, refused, delivered, closed | Done | `journey/customer.py` |
| Expert desk tabs: Cases (with pack editor + status), Slots, Rules | Done | `web/expert.html` |
| Encrypted session storage (cases survive a restart) | Done | `conversation/flow.py` |

## Run it

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"

pytest                                   # 140 tests
visa-agent chat                          # try the chat in your terminal
visa-agent rules                         # list loaded rules
visa-agent discover examples/trip-europe.json
uvicorn visa_agent.api:app --reload      # site at http://127.0.0.1:8000 , customer app at /app , API docs at /docs
```

## Reading passport photos (OCR)

The passport check reads the 2 lines at the bottom of the photo page. To read them from a photo you need an OCR engine:

```bash
uv pip install -e ".[ocr-mac]"          # on a Mac: uses Apple Vision, nothing else to install
# or
brew install tesseract && uv pip install -e ".[ocr-tesseract]"
```

Without OCR, the photo is saved for the expert and the customer can type the 2 lines instead.

## Document storage

Files are encrypted before they are saved, in `data/` (ignored by git). Set `VISA_AGENT_DATA_KEY` to a key from `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Without it, a development key is created in `data/dev.key`. Fine on your laptop, never on a server.

## Expert desk

Open http://127.0.0.1:8000/expert. Sign in with the access code:

- Set `VISA_AGENT_EXPERT_TOKEN` to a long secret, or
- on your laptop, read the development code: `cat data/expert.token`

Rules the desk enforces: a note is required to send a document back; the file can be approved only when every customer document is approved; the approval is logged with the expert's name, and only a human can move a case to "ready to file".

## Daily jobs

```bash
visa-agent tick              # send due reminders
visa-agent watch-rules        # exit code 1 if any official source page changed
visa-agent purge --days 30    # delete closed cases older than 30 days
```

Run them every day with cron (or a scheduled task).

## Connect WhatsApp

1. In Meta for Developers, create an app with the WhatsApp product. Note the phone number ID and access token.
2. Set env vars: `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN` (any secret you choose), `WHATSAPP_APP_SECRET`.
3. Run the API on a public HTTPS URL (for testing: `ngrok http 8000`).
4. Set the webhook URL to `https://<host>/webhook/whatsapp` with your verify token, and subscribe to `messages`.

Without `WHATSAPP_TOKEN`, replies are only logged. Use `POST /chat` or `visa-agent chat` to test without WhatsApp.

## Going live

- `DEPLOY.md`: server, settings, Docker, WhatsApp, backups.
- `LAUNCH_CHECKLIST.md`: what a lawyer, a visa expert and the team must do before real customers.

## Design rules (do not break)

1. **The LLM never decides visa rules.** Rules live in `rules/corridors/*.yaml`. The engine is deterministic. The LLM only collects inputs and explains results.
2. **Every rule has a source.** A corridor without `sources` fails to load.
3. **Drafts are marked.** Every rule starts as `status: draft`. A visa expert checks it against the official page, then sets `status: approved` and `approved_by`. Set `VISA_AGENT_STRICT_RULES=1` in production so only approved rules are served.
4. **Every case stores the rule versions it used** (`rule_version`, e.g. `in-schengen@1`).
5. **No slot bots.** We watch and alert; the customer books with their own account and OTP.
6. **A human signs off before filing.** The case state machine refuses `ready_to_file` from an agent.

## Adding a country

1. Copy a corridor file in `rules/corridors/`. The file name must equal its `id`.
2. Fill options, fees, timing, documents and conditions. Use `amount: null` for any fee you have not confirmed.
3. Add sources. Run `pytest`. Bad conditions fail the tests.
4. Ask a visa expert to review it and approve it.

Condition language (`when:` and `eligible_if:`): `always`, `employment == salaried`, `employment in [a, b]`, `age < 18`, `past_refusal`, `first_schengen`, `holds_any(US, GB, SCHENGEN)`, `not ...`, `... and ...`, `... or ...`.
