# Changelog

## 1.1.0 (8 December 2026): audit and hardening

A full audit of the code, with a regression test for every bug found (`tests/test_regressions.py`).

### Security
- **Fixed: another customer's file could be read by phone number.** WhatsApp sessions are named by phone
  number, and `GET /updates?user_id=<number>` returned that customer's trip, bank summary and access key
  (which opens their pack PDF). `/chat` and `/upload` let anyone act as them. Web endpoints now accept only
  random browser ids.
- **Fixed: unsigned WhatsApp webhooks were accepted in production** when `WHATSAPP_APP_SECRET` was missing.
- **Fixed: weak session ids.** The classic page used 8 characters from `Math.random`; both pages now use
  96 bits from `crypto.getRandomValues`, and replace ids from older versions.
- **Fixed: server errors on odd secrets.** Non-ASCII keys, cookies or tokens raised a TypeError (500).
- **Fixed: the webhook crashed on bodies that were not a JSON object**, and on malformed events.

### Privacy
- **Fixed: abandoned trips were kept forever.** Trips that never became a case are now deleted 30 days
  after the last visit.
- **Fixed: memory grew with every unknown id asked for** (local file store).

### Where is my visa
- **Fixed: a guessed decision date.** With no processing time on file, the page promised a decision on
  the day of submission. Now it shows no date.
- **Fixed: a refused visa showed "Visa in hand" as the next step**, and as done once the case was closed.
- **Fixed: an old "more information" report kept warning** after the expert had moved the case on.
- **Fixed: "Once a decision has been made, you will be informed" read as a decision**, and a US 221(g)
  notice read as a final refusal (it means more documents are needed).

### Command line
- **Fixed: `visa-agent discover` showed a traceback** for a missing or malformed trip file.
- **Fixed: the terminal chat crashed** on `/upload` with an unclosed quote.

### Testing
- 297 tests (was 254), run in random order on every CI run, with an 85% coverage gate (now 87%).
- Property tests for the status logic and the status-message reader (700 generated cases per run).
- The browser check has 96 checks (was 93), including session-id upgrades.

## 1.0.0 (8 December 2026)

First release: trip questions page by page, the plan, document collection and checks, expert desk,
appointments, submission pack, "Where is my visa", MCP server, rules agent, evals, vision benchmark.
