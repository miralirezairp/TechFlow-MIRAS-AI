# TechFlow v2 service

A long-running Railway worker that owns news generation, Telegram approvals, and publication:
- PostgreSQL persistence for drafts, decisions, offsets, and daily generation-slot guards.
- Groq Chat Completions API for Persian editorial generation (configured with `GROQ_API_KEY`; optional `GROQ_MODEL`, default `openai/gpt-oss-120b`).
- APScheduler in `Asia/Tehran`: 07:00 robotics, 09:00 aerospace, 11:00 industrial AI.
- Continuous Telegram long-polling for administrator approval/rejection.
- Durable article states: pending, publishing, publish_uncertain, published, rejected.
- Legacy GitHub queue importer preserves pending drafts and old Telegram offset during cutover.

## Run locally or in a container

Install with `pip install -r service_v2/requirements.txt`, configure environment variables, then run `python -m service_v2`.

Required production variables: `DATABASE_URL`, `TELEGRAM_BOT_TOKEN`, `ADMIN_USER_ID`, and `GROQ_API_KEY`. Optional: `GROQ_MODEL`, `TECHFLOW_MAX_PENDING_ARTICLES`, `TECHFLOW_MAX_TOTAL_ATTEMPTS`, and `TECHFLOW_MAX_ATTEMPTS_PER_CATEGORY`.

Set `DATABASE_URL` to a dedicated PostgreSQL database for production. Do not reuse the Planner application's database or credentials.

## Cutover and safety

- Scheduled GitHub Actions generation is disabled; the Railway worker owns the three daily generation slots.
- Legacy GitHub pending drafts are imported idempotently at startup.
- A Telegram send that times out remains inherently ambiguous; the service records `publish_uncertain` and never retries it automatically.
- Run a single worker replica. Do not scale horizontally until a database-backed singleton/lease is added.
- The generator stores each daily slot outcome in PostgreSQL so restarts cannot create duplicate scheduled drafts.
