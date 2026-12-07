# Deploying Visa Agent for a pilot

One small server is enough for a pilot (hundreds of customers). Everything runs
in one Docker image; customer data lives in one volume, encrypted.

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

- Sessions: swap `SqliteSessionStore` for Postgres (same four methods: get, save, delete, all).
- Files: move `DocumentStore` to S3-compatible storage in an Indian region (keep Fernet encryption on top).
- Rate limits are per process; put limits in the proxy too.
