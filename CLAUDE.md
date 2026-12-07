# Notes for coding agents

Project: AI visa agent for Indian outbound travellers. Read README.md first.

- Python >= 3.10. Pydantic v2. FastAPI. Tests: `pytest` (must stay green).
- Visa facts live ONLY in `rules/corridors/*.yaml`, never in Python code or prompts.
- Never set a corridor to `approved` yourself. Only a named human expert does that.
- Use `amount: null` for unconfirmed fees. Never invent numbers.
- `rules/ops.yaml` holds team estimates (slot waits), not legal rules.
- Never write code that auto-books visa appointments or bypasses OTP/CAPTCHA on VFS, BLS, TLScontact or US scheduling sites.
- Never handle work visas tied to overseas job offers (needs an MEA recruiting licence).
- Personal data (passports, bank statements) must be encrypted at rest and deleted after the case closes (DPDP Act).

Layout:
- `src/visa_agent/rules_brain/` loader + condition language
- `src/visa_agent/discovery/engine.py` Discovery verdicts
- `src/visa_agent/collection/` document reading (MRZ now; bank/photo checks next)
- `src/visa_agent/orchestrator/case.py` case states
- `src/visa_agent/api.py`, `cli.py`
- Claude (llm/claude.py) may only rewrite answers into our formats or answer from the rules pasted into its prompt. Never let it decide eligibility, fees or dates.
- Sessions: `SqliteSessionStore` (data/visa_agent.db), encrypted blobs. Keep the get/save/delete/all interface if you swap databases.
- Reminders must stay idempotent: every reminder has a key stored in `collection["reminders"]`.
