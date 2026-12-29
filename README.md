# Cycleynest

A multi-profile cycle and wellness tracker with a Telegram Mini App and standalone guest web experience.

## MVP features
- Telegram-authenticated tracking and private browser-only guest mode.
- Multiple profiles with isolated period dates, settings, check-ins and journals.
- Period calendar, editable period-start history, cycle estimates and optional reminders per profile.
- Daily mood/symptom/flow/pain check-ins, private journal, pattern summaries and monthly reports.
- CSV/PDF reports, JSON backups (all authenticated profiles or the current guest browser account), and confirmed deletion of authenticated account data.
- Short menstrual-health education with clear limits: estimates are not diagnosis, contraception guidance or confirmation of ovulation.


## Privacy model
- Authenticated records are stored under a Cycleynest-specific Redis key derived only from the verified Telegram user ID.
- The API never accepts an account owner ID from the client. Each profile lookup and mutation is limited to the authenticated user's own record.
- Guest profiles use IndexedDB in the current browser only. Guest mode is not an account, does not sync across devices, and can be lost if browser data is cleared or the device is lost. Export a backup regularly.
- No credentials, tokens, health records, or production data belong in this repository.

## Separate deployment
Configure Cycleynest-only environment variables: CYCLEY_NEST_BOT_TOKEN, CYCLEY_NEST_WEBHOOK_SECRET, CRON_SECRET, CYCLEY_NEST_APP_URL, CYCLEY_NEST_REDIS_URL, CYCLEY_NEST_REDIS_TOKEN.
Use a new Telegram bot and a new Redis database/namespace. Do not reuse OvuTracker credentials, database, Vercel project, or cron settings. Set CYCLEY_NEST_APP_URL to this deployment's HTTPS origin.

## Local tests
Install requirements and pytest, then run: python -m pytest -q

Cycle predictions are estimates only and are not diagnosis or contraception guidance.
