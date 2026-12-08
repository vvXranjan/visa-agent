# Security

Visa files hold passports, bank statements and travel plans. This page says who can see what, and how.

## Reporting a problem

Please open a private security advisory on GitHub (Security tab, "Report a vulnerability"), not a public issue.

## Who can see a customer's file

| Who | How they prove it | What they can do |
| --- | --- | --- |
| Web customer | The session id in their browser: `web-` plus 24 random hex characters (96 bits, `crypto.getRandomValues`) | Their own trip, documents and status |
| Web customer, for the pack PDF and status reports | The session id **and** a separate access key | Download their pack, paste status messages |
| WhatsApp customer | Meta's signature on the webhook (`WHATSAPP_APP_SECRET`) | Chat and send documents from their own number |
| Visa expert | The expert access code, then a cookie holding a hash of it | Every case: review, approve, set status |
| Scheduler | `CRON_SECRET` as a bearer token | Reminders, rules watcher, data purge |

Rules that keep this true (tests in `tests/test_regressions.py`):

- **A phone number is not a password.** WhatsApp sessions are named by phone number, so the web endpoints
  (`/chat`, `/updates`, `/upload`, `/my/*`, `/demo/sample`) accept only `web-`/`demo-` ids of 16 to 64
  characters. Phone-number sessions are reachable only through the signed webhook and the expert desk.
- **Unsigned WhatsApp messages are refused** once WhatsApp is live (`WHATSAPP_TOKEN` set) or on Vercel.
- **Secrets are compared in constant time, as bytes**, so odd input is refused, never a server error.
- **Unknown ids are not stored.** Asking for a random session id creates nothing.

## Data

- Sessions and documents are encrypted at rest (Fernet, `VISA_AGENT_DATA_KEY`).
- Closed cases are deleted 30 days after the last change; trips that never became a case, 30 days after the
  last visit; demo trips after a day (`visa-agent purge`, run daily by the cron job).
- A customer can delete everything at any time ("Delete my data").
- We never log in to visa centre or government sites for a customer, and never store their passwords or OTPs.

## Web page

- Content Security Policy, `X-Frame-Options`, `nosniff`, same-origin referrer on every response.
- Everything shown from a customer or a document is escaped before it reaches the page.
- Rate limits per IP on chat, uploads, status reports, expert sign-in, the webhook and MCP.
- `pip-audit` runs in CI; Dependabot opens updates weekly.
