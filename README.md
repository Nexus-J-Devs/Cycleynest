# Cycleynest

A multi-profile cycle and wellness tracker with a Telegram Mini App and standalone guest web experience.

## Privacy model
- Authenticated records are stored under a Cycleynest-specific Redis key derived only from the verified Telegram user ID.
- The API never accepts an account owner ID from the client. Each profile lookup and mutation is limited to the authenticated user's own record.
- Guest profiles use IndexedDB in the current browser only. Guest mode is not an account, does not sync across devices, and can be lost if browser data is cleared or the device is lost. Export a backup regularly.
- No credentials, tokens, health records, or production data belong in this repository.

## Separate deployment
Configure Cycleynest-only environment variables: CYCLEY_NEST_BOT_TOKEN, CYCLEY_NEST_WEBHOOK_SECRET, CYCLEY_NEST_CRON_SECRET, CYCLEY_NEST_APP_URL, CYCLEY_NEST_REDIS_URL, CYCLEY_NEST_REDIS_TOKEN.
Use a new Telegram bot and a new Redis database/namespace. Do not reuse OvuTracker credentials, database, Vercel project, or cron settings. Set CYCLEY_NEST_APP_URL to this deployment's HTTPS origin.

## Local tests
Install requirements and pytest, then run: python -m pytest -q

Cycle predictions are estimates only and are not diagnosis or contraception guidance.
