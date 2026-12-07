# Deploying Visa Agent for a pilot

Two ways to host it:

- **Vercel + Neon Postgres** (recommended, section 0). No server to look after.
- **Docker on any server** (sections 1 to 5). One small server is enough for a pilot.

## 0. Vercel + Neon (Mumbai)

The repo is ready for Vercel: `app.py` is the entrypoint, `vercel.json` pins the
function to Mumbai (`bom1`) and adds a daily cron job, `.vercelignore` keeps `data/`
and secrets out of the upload.

**What changes on Vercel, and why**

| Local | On Vercel | Why |
| --- | --- | --- |
| SQLite + files in `data/` | Postgres (`DATABASE_URL`): sessions, documents, slots, rules-watch | A function's disk is wiped between requests |
| Development key in `data/dev.key` | `VISA_AGENT_DATA_KEY` required; the app refuses to start without it | Each instance would make its own key and lose everyone's data |
| 10 MB uploads | 4 MB; the app shrinks big phone photos on the device first | Vercel refuses request bodies over 4.5 MB |
| `visa-agent tick / purge / watch-rules` | `GET /cron/daily` at 07:00 IST, with `Authorization: Bearer $CRON_SECRET` | No long-running process |
| WhatsApp duplicate check in memory | `seen_once` table | Many instances |

Everything personal is still encrypted with Fernet before it reaches Postgres.

**Steps**

1. Push the repo to GitHub.
2. In Vercel: **Add New → Project**, import `visa-agent`. Framework preset: FastAPI (detected). No build command needed.
3. In the project: **Storage → Create Database → Neon**. Pick the Asia region closest to Mumbai.
   This sets `DATABASE_URL`. If you add Neon yourself, use the **pooled** connection string (host has `-pooler`).
4. **Settings → Environment Variables** (Production and Preview):

   | Name | Value |
   | --- | --- |
   | `VISA_AGENT_DATA_KEY` | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` . Store a copy in a password manager: lose it and every document is unreadable. |
   | `VISA_AGENT_EXPERT_TOKEN` | a long random string (expert desk access code) |
   | `CRON_SECRET` | a long random string |
   | `VISA_AGENT_STRICT_RULES` | `0` until a visa expert approves the rules, then `1` |
   | `GITHUB_TOKEN`, `GITHUB_REPO` | optional: the daily rules agent opens pull requests with proposed rule edits (fine-grained token, this repo only, Contents + Pull requests read/write) |
   | `VISA_AGENT_DEMO` | `1` to keep the public demo (sample documents), `0` to turn it off |
   | `VISA_AGENT_VISION_URL`, `VISA_AGENT_VISION_MODEL` | optional: your own open-source vision model server |
   | `WHATSAPP_*`, `ANTHROPIC_API_KEY` | optional |

5. **Deploy**. Then check `https://<your-app>.vercel.app/health`: it should say `"storage": "postgres"`.
6. Open `/expert`, sign in with the access code, and try a full case on your phone.

Or from your Mac: `npm i -g vercel && vercel login && vercel link && vercel --prod`.

**Limits to know**

- Rate limits are per instance. Add Vercel's firewall rate limiting on `/chat`, `/upload`, `/expert/login` before launch.
- Documents live in Postgres (fine for a pilot: a few hundred MB). Past that, move them to object storage behind the same three methods in `collection/store.py`.
- The Hobby plan runs cron jobs once a day; that is why one `daily` job runs reminders, purge and the rules watcher together.

## 1. Server

Any host that runs Docker and gives you HTTPS works (Render, Railway, Fly.io,
a small VPS with Caddy or nginx in front). Choose a region in India (Mumbai)
so customer data stays in India.

## 2. Settings

```bash
cp .env.example .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # -> VISA_AGENT_DATA_KEY
python -c "import secrets; print(secrets.token_urlsafe(32))"                                 # -> VISA_AGENT_EXPERT_TOKEN
```

Keep `VISA_AGENT_DATA_KEY` in your host's secret store **and** a password manager.
If it is lost, every stored document is unreadable.

## 3. Run

```bash
docker compose up -d --build
curl https://<your-domain>/health
```

`app` serves the website, the expert desk and the WhatsApp webhook. `jobs` runs
reminders, the rules watcher and the data purge every hour.

## 4. WhatsApp

1. Meta for Developers → create an app → add WhatsApp → note the phone number ID and a permanent token.
2. Webhook URL: `https://<your-domain>/webhook/whatsapp`, verify token = `WHATSAPP_VERIFY_TOKEN`, subscribe to `messages`.
3. Set `WHATSAPP_APP_SECRET` so every webhook call is signature-checked.
4. Message templates: messages sent more than 24 hours after the customer's last message (reminders, expert updates)
   need approved WhatsApp templates. Create templates for: document reminder, slot alert, status update.

## 5. Backups

Back up the `visa-data` volume daily (it holds `visa_agent.db`, encrypted files, slots, watcher snapshots).
Test a restore once before launch.

## 6. Scaling past the pilot

- Set `DATABASE_URL` and the same image uses Postgres for everything (see section 0).
- Files: move `PostgresDocumentStore` to S3-compatible storage in an Indian region (keep Fernet encryption on top).
- Rate limits are per process; put limits in the proxy too.
