# Visa Agent

[![CI](https://github.com/vvXranjan/visa-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/vvXranjan/visa-agent/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB)
![Tests](https://img.shields.io/badge/tests-297%20passing-2ea44f)
![Wrong readings accepted](https://img.shields.io/badge/wrong%20passports%20accepted-0%20in%20benchmark-2ea44f)
![MCP](https://img.shields.io/badge/MCP-server-6f42c1)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**An AI visa agent for Indian travellers.** You tell it your trip. It works out the exact visa, the fee and
the last safe date to apply, checks every document you upload, and hands a checked file to a human visa
expert who signs off. Then it tracks the case to the decision.

**Models read, code decides, a person signs off.** No model output is used unless deterministic code has
verified it (passport check digits, schema, cross-document agreement). No rule is used unless it cites a
source. No file goes in without a named expert's approval.

<p align="center"><img src="docs/img/demo.gif" alt="Demo: plan a France trip, upload sample documents, expert review" width="820"></p>

> **Project handoff:** everything about this project on one page (architecture, results, how to run it,
> honest limits, next steps): [docs/HANDOFF.md](docs/HANDOFF.md)

## Results at a glance

Everything below is measured by code in this repo and re-run in CI.

| What | Result | How it's measured |
| --- | --- | --- |
| Visa answers on golden trips | **31/31** | 20 trips written from the rules before running the engine ([evals](evals/REPORT.md)) |
| Document checks | **51/51** | synthetic statements with parked funds, bounces, wrong names; passports with misreads |
| Passport photos read correctly (OCR) | **23/60 → 88/120** | [vision benchmark](evals/VISION_BENCH.md): blur, tilt, glare, dim, phone JPEG |
| Wrong passports accepted on misreads | **112 → 4** of 3,264 | simulated OCR errors; the 4 left cancel out in the check digits ([why](#reading-passport-photos-ocr)) |
| Rules agent with gemma3:4b | **28/28, 0 wrong edits** | 14 official-page changes incl. a prompt injection, another nationality's fee, a 10x typo |
| UI click-through | **96/96** | desktop + phone, demo trips end to end, expert desk, axe accessibility ([UI check](#ui-check)) |
| Load | **0 errors** at 100 users | `scripts/load_test.py` |

## Screens

| Review your answers, then check | Visa plan |
| --- | --- |
| ![Review page](docs/img/review.png) | ![Visa plan](docs/img/plan.png) |
| **Documents, checked as you upload** | **Expert desk: a person approves every file** |
| ![Documents](docs/img/documents.png) | ![Expert desk](docs/img/expert.png) |
| **Assistant: answers only from the rules** | |
| ![Assistant](docs/img/assistant.png) | |

<p align="center"><img src="docs/img/phone-plan.png" alt="Phone" width="260"><br><sub>Phone, Dubai trip</sub></p>

## How it works

```mermaid
flowchart LR
    C["Customer<br/>web app · WhatsApp<br/>English · Hindi"] --> API[FastAPI]
    AI["Any AI assistant<br/>(Claude, Cursor…)"] -- MCP --> MCP["MCP server<br/>7 read-only tools"]
    MCP --> D
    API --> D["Discovery engine<br/>(deterministic)"]
    R[("Rules Brain<br/>YAML per country<br/>sourced · versioned")] --> D
    API --> COL["Collection agent"]
    COL --> CHK["Checks<br/>MRZ check digits<br/>bank analysis<br/>cross-document"]
    V["Open vision model<br/>gemma3 · Ollama · MLX"] -. reads .-> CHK
    CHK --> X["Expert desk<br/>a named person approves"]
    X --> P["Submission pack<br/>slots · tracking"]
    W["Rules watcher<br/>daily"] --> RA["Rules agent<br/>LLM proposes, verifier checks"]
    RA -- pull request --> R
```

| Layer | Built with |
| --- | --- |
| API and app | FastAPI, Pydantic v2, vanilla JS (no build step), self-hosted fonts, strict CSP |
| Data | Neon Postgres (psycopg pool) or SQLite, Fernet-encrypted documents and sessions |
| AI | Open-source models over an OpenAI-compatible API (Ollama, vLLM, LM Studio, MLX); MCP Python SDK |
| Training | MLX-VLM QLoRA on Apple Silicon, synthetic data with verified labels |
| Quality | pytest (297, random order, 85% coverage gate), Hypothesis fuzzing, eval suites with a CI gate, Playwright + axe UI check, pip-audit |
| Hosting | Vercel (Mumbai region, daily cron) or Docker |

## Where is my visa

After the documents, the Status page answers three questions for the customer, worked out by code from
the case, the plan's dates and the processing times in the rules files
([journey/insight.py](src/visa_agent/journey/insight.py)):

- **Where it is:** documents, expert check, appointment and filing, with the consulate, decision, visa in hand.
- **What's holding it up:** documents missing or to fix, no appointment yet (with days left before the last
  safe day), the last day passed, what the consulate asked for, longer than usual since submission, a
  decision that may come after the trip starts.
- **When:** the expected decision window ("usually 15 days, up to 45, after you submitted on …") and how it
  compares with the travel date.

**Official tracking.** Each visa links to its official status page (VFS Global per country, US CEAC,
GDRFA Dubai and ICP for the UAE, Vietnam's e-visa portal) with the details that page asks for. These links
live in the rules files with their sources; ones that follow a site's usual address pattern are marked for
an expert to confirm. We never sign in or fetch these pages for the customer: they sit behind CAPTCHAs and
the customer's own reference, and their terms don't allow automated access.

**Pasted updates.** The customer can paste a status SMS or email from the visa centre or portal; the wording
is matched to a stage ([journey/updates.py](src/visa_agent/journey/updates.py)) and shown as "reported by
you", and the expert desk shows it so a person confirms it. A report never moves the case by itself.

## Try it in two minutes

```bash
git clone https://github.com/vvXranjan/visa-agent && cd visa-agent
uv venv && source .venv/bin/activate && uv pip install -e ".[dev]"
uvicorn visa_agent.api:app --reload
```

Open http://127.0.0.1:8000/app?demo=1 and click **Fill all with samples**: a made-up traveller, nothing leaves your machine.

Destinations with rules today: Schengen (27 countries), UK, US, UAE, Japan, Vietnam, Nepal, Bhutan. All rules are
**draft** until a visa expert approves them, and the app says so.

<details>
<summary><b>Full feature list</b></summary>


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
| Vercel hosting: Postgres (Neon) for sessions, documents, slots and rules-watch; daily cron; Mumbai region; 4 MB uploads with on-device photo shrinking | Done | `db.py`, `app.py`, `vercel.json`, `DEPLOY.md` |
| Bank statement analysis: every transaction read (credit/debit from running balance), average daily balance, salary credits, parked funds, bounced payments | Done | `collection/statement_analysis.py` |
| Cross-document checks: bank name vs passport, passport DOB vs age given, expiry vs answers, nationality | Done | `collection/consistency.py` |
| Open-source vision model reader (Ollama / vLLM / LM Studio, OpenAI-compatible): passports verified by check digits and printed-vs-strip agreement; wrong document or wrong person flagged | Done | `llm/vision.py` |
| Sources on every visa plan, official vs news/guide; approved rules must cite a government source | Done | `models.py`, `web/app.html` |
| Evaluation suites with a CI gate (`visa-agent eval`): golden trips, synthetic documents, real-world phrasing, vision | Done | `evals.py`, `evals/` |
| Public demo with sample documents (fake traveller, deleted after a day) | Done | `samples.py`, `/app?demo=1` |
| MCP server: 7 read-only tools, rule files as resources, a prompt; stdio and remote HTTP at `/mcp` | Done | `mcp_server.py` |
| Rules agent: changed official page -> verified edit with quotes -> GitHub pull request for the expert; eval with traps | Done | `rules_brain/agent.py`, `evals/rule_changes.yaml` |
| Hardening: property-based fuzzing, load test, accessibility (axe, WCAG AA), CSP, self-hosted fonts, dependency audit | Done | `tests/test_fuzz.py`, `scripts/load_test.py`, `.github/workflows/ci.yml` |

</details>

## Run it

To host it, see [DEPLOY.md](DEPLOY.md) (Vercel + Neon, or Docker).

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"

pytest                                   # 232 tests incl. fuzzing (Postgres ones run when VISA_AGENT_TEST_DATABASE_URL is set)
visa-agent eval                          # accuracy report -> evals/REPORT.md
python scripts/load_test.py --base http://127.0.0.1:8000 --users 50
visa-agent chat                          # try the chat in your terminal
visa-agent rules                         # list loaded rules
visa-agent discover examples/trip-europe.json
uvicorn visa_agent.api:app --reload      # site at http://127.0.0.1:8000 , customer app at /app , API docs at /docs
```

## Evaluation

`visa-agent eval` scores the agent and writes [evals/REPORT.md](evals/REPORT.md). CI fails if a safety suite drops below 100%.

| Suite | Passed | Score | Time |
| --- | --- | --- | --- |
| discovery | 31/31 | 100.0% | 2 ms |
| documents | 51/51 | 100.0% | 743 ms |
| language | 17/17 | 100.0% | 1 ms |
| ocr-repair | 4/10 | 40.0% | 0 ms |
| vision | 0/0 | n/a | 0 ms |
| rules-agent | 24/28 | 85.7% | 154 ms |

- **discovery**: 20 golden trips written from the rules before running the engine (main destination, 90/180, passport validity, cascade, child fees, UAE visa on arrival, US wait times, fees we must not guess).
- **documents**: synthetic statements with parked funds, bounces, wrong names, old or short periods; passports with one misread or missing character. The bar is safety: a wrong value is never accepted.
- **ocr-repair**: how often a missing character is fixed without asking the customer (nice to have; otherwise we ask for a sharper photo).
- **vision**: runs only when a model is configured.
- **rules-agent**: 14 official-page changes (fee rises, new processing times, a new document, and traps: cosmetic edits,
  a prompt injection, another nationality's fee, a 10x typo). Scored per case on "found every real change" and
  "made no wrong edit". Wrong edits fail CI; missed changes don't (an expert still reads every changed page).
  The baseline (no model) is precise but finds 44% of changes; run `visa-agent eval --rules-model` to score a model.

### UI check

[scripts/ui_check.py](scripts/ui_check.py) clicks through the site like a customer and an expert, in a
desktop and a phone-sized browser: two demo trips (Schengen and Dubai) from the wizard to filled
documents, the assistant, the Hindi switch, a reload, and the expert desk. It fails on any browser error,
failed request, page wider than the screen, or serious axe accessibility issue (96 checks).

```bash
uvicorn visa_agent.api:app --port 8000 &
python scripts/ui_check.py http://127.0.0.1:8000 --token "$VISA_AGENT_EXPERT_TOKEN"
```

Its first run found a server crash (switching to Hindi while collecting documents), a data-loss bug
(switching language after the plan restarted the trip and deleted the uploads), and a CSS clash that
blanked every visa card header on phones. All fixed, with a regression test.

## Keeping rules up to date (rules agent)

Official pages change: fees rise, processing times move, a document is added. The watcher checks every source page
daily and keeps its text. When a page changes, the rules agent:

1. finds the sentences that were added and removed;
2. asks an open-source model (any OpenAI-compatible server, e.g. Ollama) for the exact rule edits, each with a quote,
   or uses a rule-based baseline when no model is set up;
3. **verifies every edit in code**: the quote must be on the new official page word for word, the new value must be
   in the quote (currency too), only fees, timings, stay length, documents and notes may change (never the approval
   status or eligibility logic), the value must really change, and jumps over 2x or quotes that read like
   instructions to an AI are flagged for the expert instead of applied;
4. applies the edits to the YAML keeping comments and layout, bumps the version and **resets the rule to draft**;
5. re-runs the golden trips and lists any that now answer differently;
6. opens a **GitHub pull request** with every quote and an expert checklist (or saves the proposal for the expert desk).

```bash
visa-agent rules-agent                       # check all source pages now; propose edits
visa-agent rules-agent --pr                  # ...and open pull requests (GITHUB_TOKEN, GITHUB_REPO)
visa-agent rules-agent --corridor in-gb --old old.txt --new new.txt --url https://www.gov.uk/standard-visitor
```

On Vercel the daily cron runs the same agent and opens pull requests when `GITHUB_TOKEN` and `GITHUB_REPO` are set.
Merging the pull request, and setting `status: approved`, is the expert's decision.

## Use it from any AI assistant (MCP server)

Visa Agent is also a [Model Context Protocol](https://modelcontextprotocol.io) server, so Claude, Cursor and
other MCP clients can answer visa questions for Indian passports from the same rules engine, with sources,
instead of guessing.

| Tool | What it does |
| --- | --- |
| `check_visa` | Trip in, visa plan out: visa, where to apply, fees, dates, documents, warnings, official sources |
| `get_checklist` | Documents for a destination, by purpose and job |
| `plan_dates` | When to apply, including appointment waits at Indian visa centres |
| `explain_rule` | The full rule: every option and who can use it, version, approval status, sources |
| `list_destinations` | What is covered and whether each rule is approved |
| `verify_passport_strip` | Reads the 2 lines at the bottom of a passport; checks the ICAO check digits |
| `analyze_bank_statement` | Average balance, salary credits, parked funds, bounced payments |

Resources: `visa://rules`, `visa://rules/{id}` (the rule file itself), `visa://principles`. Prompt: `plan_visa`.
All tools are read-only; nothing sent to them is stored. Fees that are not confirmed come back as `null`.

**Local (stdio)**

```bash
# Claude Code
claude mcp add visa-agent -- ~/Projects/visa-agent/.venv/bin/visa-agent-mcp
```

```json
// Claude Desktop (claude_desktop_config.json) or Cursor (.cursor/mcp.json)
{ "mcpServers": { "visa-agent": { "command": "/Users/<you>/Projects/visa-agent/.venv/bin/visa-agent-mcp" } } }
```

**Remote (streamable HTTP)**: the web app serves it at `/mcp`, so after deploying:

```bash
claude mcp add --transport http visa-agent https://<your-app>.vercel.app/mcp
```

Try it without an assistant: `python scripts/mcp_demo.py` (stdio) or `python scripts/mcp_demo.py http://127.0.0.1:8000/mcp`.

## Reading documents with an open-source vision model

Point the app at any OpenAI-compatible server. Passports never leave your machines.

```bash
ollama pull gemma3:4b
export VISA_AGENT_VISION_URL=http://localhost:11434/v1
export VISA_AGENT_VISION_MODEL=gemma3:4b
visa-agent eval          # now includes the vision suite
```

The model transcribes; code verifies. A passport reading is used only if all five ICAO check digits pass and
the printed name, number and dates agree with the machine-readable strip. For other documents the model says
what the document is and whose it is; a hotel booking uploaded as a salary slip, or a slip in someone else's
name, is flagged. Text inside a document is treated as data (tested with prompt-injection samples).
Vercel cannot run the model itself: run it on your own GPU box and set the URL.

## Reading passport photos (OCR)

The passport check reads the 2 lines at the bottom of the photo page. To read them from a photo you need an OCR engine:

```bash
uv pip install -e ".[ocr-mac]"          # on a Mac: uses Apple Vision, nothing else to install
# or
brew install tesseract && uv pip install -e ".[ocr-tesseract]"
```

Without OCR, the photo is saved for the expert and the customer can type the 2 lines instead.

How a photo is read, in order:

1. **Straighten** the page (a projection-profile deskew in Pillow, about 0.1 s), then OCR the whole page.
2. If that doesn't verify, OCR the **strip alone**: cut out, contrast-stretched and enlarged.
3. If OCR still can't verify, ask the **vision model** (when one is set up). The model's reading goes through the same checks.
4. **Repair** misreads using the strip's own check digits ([mrz_repair.py](src/visa_agent/collection/mrz_repair.py)):
   a letter where a digit must be (B, O, I in a date), a wide M read as NM, a doubled glyph (11IND).
   A repair is accepted only if **exactly one** reading passes all five check digits.
5. **Second witness** for the one character check digits can't protect: the first letter of the passport
   number. Letters ten apart score the same (M and W, F and P, G and Q), and so do L and 1. So the number
   must have the Indian shape (one letter, seven digits) and must agree with the number printed on the page.
   When the printed number can't be read and the letter has a look-alike twin, the customer confirms it.

What we deliberately do not do: change one digit into another. A check digit says a field is wrong, not
which digit is wrong. Measured on 3,264 simulated misreads, "fixing" 3 to 8 and similar accepted 92 wrong
readings out of 669 such cases.

| Simulated misreads (3,264 strips, 1 to 3 errors each) | Correct | Wrong accepted |
| --- | --- | --- |
| Before (first candidate that passes) | 1,376 | 112 |
| Now (unique candidate, number shape, plausibility) | 1,221 | 4 |

The 4 left need two errors that cancel out in the check digits, which no reader can see. The test
[test_mrz_repair.py](tests/test_mrz_repair.py) keeps this from coming back.

### Vision benchmark: real-world photos

`visa-agent vision-bench` makes synthetic passport pages (fake people, marked SAMPLE) worse the way phones
do, and runs every reader on the same pages. A reading counts only when the code accepts it;
**wrong accepted readings must stay at 0**.

![Clean, blurred, glare / dim, phone photo, tilted](evals/vision_bench_examples.jpg)

| Reader (20 pages per condition) | clean | blur | tilt | glare | dim | phone | Total | Wrong |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| tesseract on the page, before this work | 6/10 | 7/10 | 0/10 | 6/10 | 1/10 | 3/10 | 23/60 | 0 |
| tesseract on the page, straightened | 17 | 9 | 18 | 13 | 0 | 11 | 68/120 | 0 |
| **the product, OCR only** | 18 | 13 | 19 | 14 | 10 | 14 | **88/120** | **0** |

Full report: [evals/VISION_BENCH.md](evals/VISION_BENCH.md). Building the benchmark also found two safety
bugs, both fixed: the old repair accepted the first candidate that passed (3% wrong on misreads), and an
OCR'd W for M in the first letter passed every check digit.

Add vision models to the same table (any OpenAI-compatible server):

```bash
visa-agent vision-bench --models "gemma3:4b@http://localhost:11434/v1"
```

### Fine-tuning the vision model: what happened

The plan was to teach Gemma 3 4B to read passport strips better with a QLoRA adapter, trained on an
M2 MacBook Air (8 GB) with MLX. **It did not beat the base model, and the experiment is written up here
as it happened**, because the way it failed was found by measurement, and the safety design held.

| Model on the vision benchmark (5 pages x 6 conditions) | Correct | Wrong accepted |
| --- | --- | --- |
| Gemma 3 4B, base | 7/30 | 0 |
| Run 1: loss on the whole sequence, LR 1e-4, 170 steps | 0/30 | 0 |
| Run 2: loss on the answer only, LR 5e-5, 28 steps | 0/4 held-out photos | 0 |

What the measurements showed:

1. **Run 1 learned to repeat itself.** Training reported "100% token accuracy" at a loss of 1.1. Those
   two only fit if most scored tokens were trivial, and they were: the loss covered the prompt and the
   image's 256 identical placeholder tokens. The tuned model wrote `"sex": " " " " " ...` until the
   length limit. [scripts/ft_probe.py](scripts/ft_probe.py) prints the raw answers that showed it.
2. **Run 2 fixed the loss (answer tokens only)** and reached 99.8% on the answer, but on photos it had
   *trained on* the tuned model still wrote the base model's style (fenced, indented JSON) and then
   repeated a character. A model that learned the training answers would write them in their compact
   form. So generation does not use the adapter the way training did: a train/inference mismatch in
   the Gemma 3 adapter path of the MLX stack, not a data problem. More steps could not fix that.
3. **Nothing wrong got through.** Every broken output was refused by the code (check digits, cross-checks
   with the printed page), so the product stayed at 0 wrong readings throughout.

The next attempt belongs on a 16 GB+ GPU (Colab or Kaggle) with the same data, scored first with
`scripts/ft_probe.py` before any benchmark. The data pipeline, the answer-only loss, the resumable
sessions and the probe are all reusable:

```bash
bash scripts/finetune_mac.sh setup && bash scripts/finetune_mac.sh data
SESSION_MIN=40 bash scripts/finetune_mac.sh train     # trains for 40 min, saves, stops
SESSION_MIN=40 bash scripts/finetune_mac.sh resume    # later: carries on from the same step
bash scripts/finetune_mac.sh probe                    # does the adapter write complete, verifiable answers?
bash scripts/finetune_mac.sh bench                    # base vs tuned, one model in memory at a time
```

Training data: 800 synthetic photos (whole pages, zoomed strips, some non-passports answered with nulls),
seeds disjoint from the benchmark, every answer pre-checked by the product's own verifier.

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
Once `WHATSAPP_TOKEN` is set (or on Vercel), unsigned webhook calls are refused: set `WHATSAPP_APP_SECRET`.

## Going live

- `DEPLOY.md`: server, settings, Docker, WhatsApp, backups.
- `LAUNCH_CHECKLIST.md`: what a lawyer, a visa expert and the team must do before real customers.
- `SECURITY.md`: who can see what, how sessions and secrets are protected, and how to report a problem.
- `CHANGELOG.md`: what changed in each version, including the bugs the audits found.

## Design rules (do not break)

1. **The LLM never decides visa rules.** Rules live in `rules/corridors/*.yaml`. The engine is deterministic. The LLM only collects inputs and explains results.
2. **Every rule has a source.** A corridor without `sources` fails to load.
3. **Drafts are marked.** Every rule starts as `status: draft`. A visa expert checks it against the official page, then sets `status: approved` and `approved_by`. Set `VISA_AGENT_STRICT_RULES=1` in production so only approved rules are served.
4. **Every case stores the rule versions it used** (`rule_version`, e.g. `in-schengen@1`).
5. **No slot bots.** We watch and alert; the customer books with their own account and OTP.
6. **A human signs off before filing.** The case state machine refuses `ready_to_file` from an agent.
7. **Models read, code decides.** Vision and language model output is used only after deterministic checks pass.
8. **Never guess a fee.** If sources disagree, the rule has no amount and the plan says so (see the Vietnam eval case).
9. **Approved rules cite a government source.** A corridor cannot be approved with only news or blog sources.

## Adding a country

1. Copy a corridor file in `rules/corridors/`. The file name must equal its `id`.
2. Fill options, fees, timing, documents and conditions. Use `amount: null` for any fee you have not confirmed.
3. Add sources. Run `pytest`. Bad conditions fail the tests.
4. Ask a visa expert to review it and approve it.

Condition language (`when:` and `eligible_if:`): `always`, `employment == salaried`, `employment in [a, b]`, `age < 18`, `past_refusal`, `first_schengen`, `holds_any(US, GB, SCHENGEN)`, `not ...`, `... and ...`, `... or ...`.
