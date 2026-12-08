# Visa Agent: project handoff

> One document with everything about this project: what it is, how it works, what was measured, how to
> run it, what is honest to say about it, and what comes next. Written for three readers: a recruiter or
> engineer reading my GitHub, my portfolio, and an AI assistant (like Claude) picking the project up.

| | |
| --- | --- |
| **Author** | Vaibhav Vikas Ranjan ([@vvXranjan](https://github.com/vvXranjan)) |
| **Repository** | https://github.com/vvXranjan/visa-agent (public, MIT) |
| **Version** | v1.1.0 (audit and hardening), 8 December 2026 |
| **Status** | Complete and tested; deployment to Vercel + Neon in progress |
| **Size** | about 8,300 lines of Python, 3,000 lines of HTML/JS, 297 tests |
| **Stack** | Python 3.12, FastAPI, Pydantic v2, Postgres (Neon), open-source models (Gemma 3), MCP, MLX, Playwright |

---

## 1. In one paragraph

Visa Agent is an AI visa agent for Indian travellers. A traveller describes a trip (countries, nights,
dates, purpose, job, passport). The system works out the exact visa for each country, the fee, and the
last safe date to apply; collects and checks every document as it is uploaded (passport, bank statement,
photo, letters); and hands a checked file to a human visa expert, who signs off before anything is filed.
It then tracks the case to the decision. The core idea is **"models read, code decides, a person signs
off"**: no model output is trusted until deterministic code has verified it, no visa rule is used unless
it cites a source, and no file goes in without a named expert's approval.

## 2. Why this problem

- Indian travellers face many visa systems (Schengen, UK, US, UAE, Japan, Vietnam…), each with its own
  fees, documents, lead times and appointment centres (VFS, BLS, TLScontact).
- Most refusals and delays come from document mistakes: a bank statement that shows "parked funds", a
  name that doesn't match the passport, a passport that expires too soon, the wrong visa type.
- Agents charge for checklists that go stale; official pages change quietly.
- A useful product has to be **right**, not just fluent. That is why the design puts verification and a
  human expert in the loop instead of letting a model answer visa questions freely.

## 3. What a customer experiences

1. **Trip questions, page by page, in four stages**: *Your trip* (countries and nights, dates, reason),
   *About you* (work, age, passport), *Travel history* (visas held for UAE, past Schengen visas, refusals),
   then *Review*. Each page has its own address (`#trip/when`), so browser Back/Forward and refresh work;
   pages can't be skipped; every answer is saved on the device as it changes.
2. **Review page**: every answer grouped by stage, each with **Edit** (which returns to the review page),
   plus warnings (nights that don't match the dates, a passport too close to expiry). Nothing is sent
   until **Check my visa** here.
3. **Visa plan**: one card per visa with the visa type, where to apply, fees (never invented: unknown
   fees show as "to confirm"), the submit window and the last safe day, a timeline, and sources marked
   *Official* or *News or guide*.
4. **Documents**: a checklist made for this trip; every upload is checked at once:
   - passport: reads the machine-readable strip and checks all five check digits;
   - bank statement: average balance, salary credits, large recent deposits ("parked funds"), bounces;
   - consistency across documents: same name, age matches date of birth, passport valid long enough.
5. **Expert review**: a visa expert sees the case, each document with its checks, and approves it.
6. **Appointment**: guidance only; customers book themselves (no bots).
7. **Where is my visa**: the current stage, what is holding it up (missing documents, no appointment,
   deadline passed, consulate asked for more, longer than usual, decision after departure), the expected
   decision window against the travel date, links to the official tracking page for that visa (from the
   rules files), and a box to paste a status SMS/email that is read by pattern and confirmed by the expert.
8. **Assistant**: answers questions from the rules only; English and Hindi.
9. **Demo mode** (`/app?demo=1`): a made-up traveller and sample documents; demo data is deleted after a day.

## 4. Architecture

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

| Part | What it does | Where |
| --- | --- | --- |
| Rules Brain | One YAML file per corridor (India → country): visas, fees, documents, timings, sources. A small condition language. Corridors stay `draft` until a named expert approves. | `rules/corridors/*.yaml`, `src/visa_agent/rules_brain/loader.py`, `conditions.py` |
| Discovery engine | Turns a trip into verdicts per visa (go / care / no-go), dates and fees. Pure code, no model. | `src/visa_agent/discovery/engine.py` |
| Conversation | The wizard/chat state machine, parsers for free text (dates, nights, Hindi). | `src/visa_agent/conversation/` |
| Collection agent | Document checklist, uploads, checks, encryption at rest. | `src/visa_agent/collection/` |
| Passport reading | OCR (Apple Vision or tesseract), deskew, strip-only fallback, ICAO 9303 check digits, safe repair, vision-model fallback. | `collection/passport.py`, `mrz.py`, `mrz_repair.py`, `llm/vision.py` |
| Bank analysis | Credits vs debits from running balances; average daily balance, salary, parked funds, bounces. | `collection/statement_analysis.py`, `bank.py` |
| Expert desk | Sign-in, case list, document review, approve, slots, rule proposals. | `src/visa_agent/expert/review.py`, `web/expert.html` |
| Submission | Form fields and document order for the consulate pack. | `src/visa_agent/submission/pack.py` |
| Where is my visa | Stage, obstacles and expected decision from the case and the rules' processing times; official tracking pages; pasted SMS/email updates read by pattern. | `src/visa_agent/journey/insight.py`, `updates.py` |
| MCP server (R1) | 7 read-only tools, 3 resources, 1 prompt over stdio or HTTP (`/mcp`). | `src/visa_agent/mcp_server.py` |
| Rules agent (R2) | Watches official pages; an LLM proposes edits; a verifier checks each; opens a GitHub PR. | `rules_brain/watcher.py`, `agent.py`, `github_pr.py` |
| Evals | Golden trips, document cases, language, OCR repair, vision, rules agent; CI gate. | `src/visa_agent/evals.py`, `evals/` |
| Vision benchmark (R3) | Synthetic passports degraded like phone photos; every reader scored. | `src/visa_agent/vision_bench.py` |
| Storage | Neon Postgres (pooled) or SQLite locally; Fernet-encrypted sessions and documents. | `src/visa_agent/db.py`, `collection/store.py` |
| Web | Landing page, customer app, expert desk; no build step; self-hosted fonts; strict CSP. | `src/visa_agent/web/` |

## 5. Design principles (the rules the code keeps)

1. **Models read, code decides.** A model may read a document or rewrite text. Eligibility, fees and dates
   come from the rules and deterministic code only.
2. **Never invent a number.** Unconfirmed fees are `amount: null` and shown as "to confirm".
3. **A person signs off.** Only a named human expert can approve a corridor or a case. Code never sets
   `approved`.
4. **Refuse rather than guess.** When a reading can't be verified, the customer is asked for a better
   photo or to type it; a wrong passport number is worse than a question.
5. **Every rule cites a source**, and an approved corridor needs an official one (government or embassy).
6. **Privacy by design** (India's DPDP Act): personal data encrypted at rest, deleted 30 days after the
   case closes, demo data after a day.
7. **Out of scope on purpose**: no appointment bots, no OTP/CAPTCHA bypass, no work visas tied to
   overseas job offers (needs a recruiting licence).

## 6. The three AI engineering pieces (R1, R2, R3)

### R1: MCP server

Any MCP client (Claude Desktop, Claude Code, Cursor) can use the visa engine.

- Tools (all read-only): `list_destinations`, `check_visa`, `get_checklist`, `plan_dates`,
  `explain_rule`, `verify_passport_strip`, `analyze_bank_statement`.
- Resources: `visa://rules`, `visa://rules/{corridor_id}`, `visa://principles`. Prompt: `plan_visa`.
- Transports: stdio (`visa-agent-mcp`) and streamable HTTP at `/mcp` (stateless, JSON responses,
  DNS-rebinding protection configurable with `VISA_AGENT_MCP_ALLOWED_HOSTS`).
- Typed inputs and outputs (Pydantic), so assistants get structured answers, not prose.

### R2: Rules agent

Official visa pages change. The rules agent keeps the YAML current without letting a model write rules
unchecked.

1. The watcher fetches official pages daily (https only) and diffs the text.
2. An LLM (any OpenAI-compatible model; tested with gemma3:4b) proposes edits as structured operations:
   `set_fee`, `set_timing`, `set_max_stay`, `add_document`, `remove_document`, `add_note`, `flag_for_expert`.
3. A **verifier** checks every proposed edit: the quoted sentence must appear word for word on the new
   page (and not on the old one); no instruction-like text (prompt injection); the fee must belong to the
   right traveller group; the value and currency must be in the quote; plausibility limits (a fee can't
   jump 10x); a new document needs a sentence that actually requires it.
4. Accepted edits are applied with round-trip YAML editing, the corridor goes back to `draft`, the version
   is bumped, and a **pull request** is opened for a human expert.

Result on 14 test page changes (including a prompt injection, another nationality's fee, a 10x typo,
cookie banners): **28/28 checks, 100% precision and 100% recall with gemma3:4b**; 44% recall without a
model (pattern baseline), still 0 wrong edits.

### R3: Vision benchmark and safer passport reading

Customers send phone photos, not scans. `visa-agent vision-bench` makes synthetic passports (fake people,
marked SAMPLE) worse the way phones do (blur, tilt, glare, dim light, JPEG compression) and scores every
reader as **correct / refused / wrong accepted**. Wrong accepted must stay at 0.

What measuring found and fixed:

- **OCR improved from 23/60 to 88/120 correct** with deskewing (projection profile, Pillow only) and a
  strip-only OCR fallback; 0 wrong.
- **The old repair code accepted wrong passports**: on 3,264 simulated misreads, 112 wrong acceptances.
  It took the first candidate that passed the check digits. Now every repair needs a **unique** surviving
  reading, digits are never "corrected" into other digits (that accepted 92 wrong in 669 cases), and the
  Indian number shape, 10-year validity and IND nationality are enforced. **Result: 4 wrong in 3,264**,
  and those 4 need two errors that cancel out in the check digits, which no reader can see.
- **A known weakness of passport check digits**: letters ten apart (M/W, F/P, G/Q, and L/1) score the
  same, so the first letter of the passport number is unprotected. The product now requires a second
  witness (the number printed on the page) or asks the customer to confirm.

**Fine-tuning (honest result).** A QLoRA adapter for Gemma 3 4B was trained with MLX on an 8 GB M2
MacBook Air (800 synthetic examples, answers pre-checked by the verifier, seeds disjoint from the
benchmark). It did **not** beat the base model (base 7/30; tuned 0/30). Two causes were found by
measurement: run 1 scored the loss over the prompt and 256 image placeholder tokens, so it learned to
repeat a token; run 2 fixed that (answer-only loss) but generation still didn't use the adapter as
training did, a train/inference mismatch in the Gemma 3 adapter path of the MLX stack. The verifier kept
wrong readings at 0 throughout. The pipeline (data, answer-only loss, resumable sessions, a probe that
catches collapse in minutes) is reusable on a 16 GB+ GPU.

## 7. Results (all reproducible, most re-run in CI)

| What | Result | How it's measured |
| --- | --- | --- |
| Visa answers on golden trips | **31/31** | 20 trips written from the rules before running the engine |
| Document checks | **51/51** | synthetic statements (parked funds, bounces, wrong names), passports with misreads |
| Language (English/Hindi parsing) | **17/17** | eval suite |
| Passport photos read correctly (OCR) | **23/60 → 88/120** | vision benchmark, 6 conditions |
| Wrong passports accepted on misreads | **112 → 4** of 3,264 | simulated OCR errors |
| Rules agent (gemma3:4b) | **28/28, 0 wrong edits** | 14 page changes incl. prompt injection |
| UI click-through | **96/96** | desktop + phone, demo trips end to end, expert desk, axe accessibility |
| Load | **0 errors at 100 users** | `scripts/load_test.py` |
| Fuzzing | **3,000 examples, clean** | Hypothesis property tests |
| Tests | **254 passing** (2 skipped without OCR) | `pytest`, including Postgres |

## 8. Quality engineering

- **CI** (GitHub Actions, two jobs on every push):
  - `test`: ruff lint, 297 tests with a real Postgres service, the eval gate (`visa-agent eval
    --min-score 100`: safety suites must stay at 100%), and `pip-audit` for known vulnerabilities;
  - `ui`: starts the app and runs `scripts/ui_check.py` in Playwright (Chromium), desktop and phone, with
    axe accessibility checks; screenshots uploaded as an artifact.
- **Regression tests for every bug found**, for example: language switch that restarted a trip and
  deleted documents; a crash switching to Hindi while collecting documents; a CSS clash that blanked visa
  card headers on phones; the strip repair's wrong acceptances; a typed-nights double redraw.
- **Security**: strict CSP, no third-party scripts, rate limits (client IP not spoofable via
  X-Forwarded-For), expert sign-in with an HttpOnly cookie, cron endpoints behind a bearer secret, Fernet
  encryption, Dependabot for pip and Actions.

## 9. Repository map

```
visa-agent/
├── app.py                     Vercel entry point
├── vercel.json                region bom1 (Mumbai), daily cron
├── rules/corridors/*.yaml     visa rules: schengen, gb, us, ae, jp, vn, np, bt
├── rules/ops.yaml             team estimates (slot waits), not legal rules
├── src/visa_agent/
│   ├── api.py                 FastAPI app, routes, CSP, rate limits, cron, /mcp mount
│   ├── cli.py                 visa-agent eval | rules-agent | vision-bench | finetune-data | …
│   ├── mcp_server.py          R1
│   ├── rules_brain/           loader, conditions, watcher, rules agent (R2), GitHub PRs
│   ├── discovery/engine.py    verdicts, dates, fees
│   ├── conversation/          wizard/chat flow, parsers, messages (en/hi)
│   ├── collection/            documents, passport/MRZ, repair, bank, consistency, storage
│   ├── llm/                   OpenAI-compatible client, vision reader + verifier, Claude wrapper
│   ├── expert/review.py       expert desk logic
│   ├── submission/pack.py     consulate pack
│   ├── journey/               reminders, retention, customer view
│   ├── evals.py, vision_bench.py, finetune_data.py, samples.py
│   └── web/                   landing.html, app.html, expert.html, static fonts
├── tests/                     297 tests (pytest, Hypothesis, Postgres)
├── evals/                     golden cases, rule changes, REPORT.md, VISION_BENCH.md
├── scripts/                   ui_check, capture_screens, load_test, mcp_demo, finetune_mac, ft_probe
├── docs/img/                  screenshots and demo GIF
├── DEPLOY.md                  Vercel + Neon, Docker
└── LAUNCH_CHECKLIST.md        what people (lawyer, visa expert) must do before real customers
```

## 10. Run it on localhost

```bash
git clone https://github.com/vvXranjan/visa-agent && cd visa-agent
uv venv && source .venv/bin/activate          # or: python3.12 -m venv .venv
uv pip install -e ".[dev]"                     # add ".[ocr-mac]" on a Mac to read passport photos
export VISA_AGENT_EXPERT_TOKEN=pick-a-long-code-for-the-expert-desk
uvicorn visa_agent.api:app --reload --port 8000
```

| Page | Address |
| --- | --- |
| Home | http://127.0.0.1:8000/ |
| Customer app, demo trip | http://127.0.0.1:8000/app?demo=1 (click **Fill all with samples**) |
| Expert desk | http://127.0.0.1:8000/expert (access code: the `VISA_AGENT_EXPERT_TOKEN` you set) |
| Health | http://127.0.0.1:8000/health |
| MCP over HTTP | `http://127.0.0.1:8000/mcp` (for MCP clients; a browser just waits) |

Locally, data goes to `data/` (SQLite and encrypted files, ignored by git); a development encryption key
is created on first use. Without `VISA_AGENT_EXPERT_TOKEN`, an expert code is generated into
`data/expert.token` the first time someone signs in. Useful commands:

```bash
pytest -q                                   # tests
visa-agent eval --min-score 100             # eval suites and gate
python scripts/ui_check.py http://127.0.0.1:8000 --token "$VISA_AGENT_EXPERT_TOKEN"
claude mcp add visa-agent -- visa-agent-mcp # use the MCP server from Claude Code
visa-agent vision-bench --models "gemma3:4b@http://localhost:11434/v1"   # with Ollama running
```

## 11. Deploy (Vercel + Neon)

Full steps in [DEPLOY.md](../DEPLOY.md). Environment variables:

| Name | Value |
| --- | --- |
| `DATABASE_URL` | Neon **pooled** connection string (host contains `-pooler`), Singapore region |
| `VISA_AGENT_DATA_KEY` | Fernet key; keep a copy in a password manager (losing it makes documents unreadable) |
| `VISA_AGENT_EXPERT_TOKEN` | long random string: expert desk access code |
| `CRON_SECRET` | long random string for `/cron/daily` |
| `VISA_AGENT_STRICT_RULES` | `0` until a visa expert approves the rules, then `1` |
| `VISA_AGENT_DEMO` | `1` keeps the public demo |
| optional | `GITHUB_TOKEN`/`GITHUB_REPO` (rules agent PRs), `VISA_AGENT_VISION_URL`/`_MODEL`, `WHATSAPP_*`, `ANTHROPIC_API_KEY` |

Check after deploy: `/health` says `"storage": "postgres"`, then run the UI check against the live URL.

## 12. Honest limits

- **Rules are drafts.** No visa expert has approved them yet; the site says so. Before real customers,
  see `LAUNCH_CHECKLIST.md` (lawyer review, expert approval, WhatsApp templates).
- **No real users yet.** All numbers come from synthetic and golden data.
- **The fine-tune did not work on an 8 GB Mac** (section 6). The vision model is optional; OCR plus code
  checks carry the product.
- **Rate limits are per serverless instance**; add Vercel firewall limits before launch.
- **Documents live in Postgres**: fine for a pilot; move to object storage in India past a few hundred MB.

## 13. Next steps

1. Finish the Vercel deploy and put the live link at the top of the README.
2. Pilot with 10–20 real travellers (friends planning trips); record real numbers (time to checklist,
   documents flagged, what confused people). The first friend's feedback already led to typeable nights.
3. Retry the fine-tune on a 16 GB+ GPU (Colab or Kaggle) with the same data; gate it with `ft_probe.py`.
4. A visa expert reviews and approves the Schengen and UK corridors first.
5. WhatsApp channel with approved templates; object storage for documents.

## 14. Portfolio kit

**Resume bullets**

- Built an AI visa agent for Indian travellers (FastAPI, Postgres, open-source vision models, MCP) where
  models read documents but deterministic code verifies every value and a human expert signs off;
  297 tests and an eval gate in CI.
- Designed a verifier-gated LLM rules agent that turns changes on official visa pages into GitHub pull
  requests; 100% precision and recall on 14 adversarial page changes (incl. prompt injection) with gemma3:4b.
- Built a vision benchmark for passport photos; raised OCR accuracy from 38% to 73% and cut wrong
  accepted passports on 3,264 simulated misreads from 112 to 4 by redesigning check-digit repair.
- Shipped an MCP server (7 typed tools) so Claude and other assistants can plan visas with the same
  verified engine.

**LinkedIn summary**

> I built Visa Agent, an AI visa assistant for Indian travellers. The rule I designed it around: models
> read, code decides, a person signs off. It plans the right visa and dates, checks documents as they're
> uploaded, and hands a verified file to a human expert. Measuring it mattered most: a benchmark of
> phone-quality passport photos showed my first repair logic accepted 112 wrong passports out of 3,264
> misreads; the redesign brought it to 4. It also has an MCP server, an LLM rules agent that opens pull
> requests, and evals in CI. Code: github.com/vvXranjan/visa-agent

**Interview stories (what I'd tell, with the numbers)**

1. *Measuring found the bug.* "First candidate that passes the check digits" sounds safe; the benchmark
   showed 3% wrong acceptances. Uniqueness, no digit-to-digit fixes, and domain constraints fixed it.
2. *Check digits have a blind spot.* Letters ten apart score the same, so the first letter of a passport
   number needs a second witness.
3. *A verifier beats a bigger model.* The rules agent with a 4B model reaches 100% precision because
   every edit must quote the page word for word and pass plausibility checks.
4. *A failed fine-tune, diagnosed.* "100% token accuracy" at loss 1.1 meant the loss counted image
   placeholder tokens. Then a train/inference mismatch. Writing it up honestly beat hiding it.
5. *Real users find what tests don't.* A friend couldn't plan a month in Germany (nights defaulted to 7,
   no way to type). Fixed in an hour with 5 new UI checks.

## 15. For an AI assistant picking this up (e.g. Claude)

Read `README.md` and `CLAUDE.md` first. Then:

- **Never put visa facts in code or prompts.** They live only in `rules/corridors/*.yaml`.
- **Never set `status: approved`** on a corridor, and never invent fees (`amount: null` instead).
- **No appointment bots, no OTP/CAPTCHA bypass, no work visas** tied to overseas job offers.
- A model may read and rewrite; it must never decide eligibility, fees or dates.
- Keep the eval gate at 100% (`visa-agent eval --min-score 100`) and `pytest` green; add a regression
  test for every bug.
- Wrong accepted readings must stay at 0 in the vision benchmark; prefer refusing over guessing.
- Personal data stays encrypted; keep retention (30 days after closing, 1 day for demo).
- After UI changes, run `scripts/ui_check.py` (and `scripts/capture_screens.py` if screens changed).
- The author works on an **M2 MacBook Air with 8 GB RAM**: keep local model work small (gemma3:4b via
  Ollama); heavy training belongs on a cloud GPU.
- The author prefers concise, plain communication.

**State on 8 December 2026:** v1.1.0 ready (audit: 8 bugs fixed, see CHANGELOG.md), v1.0.0 released, CI green (test + ui), Dependabot updates merged, Neon
project created, Vercel deploy next. Latest changes: a "Where is my visa" status page (stage, obstacles, expected decision,
official tracking links, pasted updates); the trip questions run page by page in four stages
with their own addresses, saved answers and a review page before the check; typeable nights per country,
a one-click "spread nights over stops", and a note for Schengen stays over 90 days.
