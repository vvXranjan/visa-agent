# Before real customers: what people (not code) must do

The software is built for these steps; none of them can be done in code.

## Legal (lawyer, India)
- [ ] Review the consent notice, the agent authorisation, refund terms and terms of service.
- [ ] Confirm the slot board process (people check official sites by hand, customers book themselves) is fine under each centre's terms.
- [ ] DPDP: confirm retention (30 days after closing), breach process, grievance officer contact. Consent-manager rules started 13 Nov 2026; most duties bind from 13 May 2027.
- [ ] Confirm we stay out of overseas recruitment (no work visas tied to job offers).

## Rules (visa expert)
- [ ] Read every file in `rules/corridors/`, check each line against the official source, fill every `amount: null`, then set `status: approved` and `approved_by`.
- [ ] Replace the team estimates in `rules/ops.yaml` (slot waits, suggested funds per night) with real figures.
- [ ] Confirm the consulate document order in `submission/pack.py` for each country you launch.
- [ ] Keep `VISA_AGENT_STRICT_RULES=1` in production: unapproved rules are never shown to customers.

## Accounts and keys
- [ ] WhatsApp Business account, phone number, approved message templates.
- [ ] Hosting in India, domain, HTTPS.
- [ ] Optional: Anthropic API key for messy answers and questions.
- [ ] VFS Global travel agent referral programme application.

## Team
- [ ] At least one senior visa expert on the expert desk.
- [ ] One ops person checking official appointment pages and adding slots.
- [ ] Pilot plan: 20 friendly customers on e-visas and UK first, then one Schengen country.
