# TechFlow v2 service

A long-running service replacing short-lived Actions polling with:
- PostgreSQL persistence (SQLite is only a local development default).
- APScheduler using `Asia/Tehran`: 07:00 robotics, 09:00 aerospace, 11:00 industrial AI.
- A continuous Telegram long-polling thread.
- Durable article states: pending, publishing, publish_uncertain, published, rejected.
- Legacy queue importer that preserves pending drafts and converts interrupted publishing claims to publish_uncertain.

## Run locally or in a container

Install with `pip install -r service_v2/requirements.txt`, configure environment variables, then run `python -m service_v2`.

Set `DATABASE_URL` to a dedicated PostgreSQL database for production. Do not reuse the Planner application's database or credentials.

## Import the legacy approval queue

Back up `state.json`, configure the new database, then run:

```bash
python -c "from service_v2.database import init_db, import_legacy_state; init_db(); print(import_legacy_state())"
```

This imports legacy drafts idempotently. Existing published/uncertain states are not automatically republished.

## Deployment

Deploy as a single always-on container with persistent PostgreSQL. Do not scale to multiple replicas until a database-backed singleton/lease is added. GitHub Actions remains for CI only.

## Safety notes

- The old main branch and workflows are not changed.
- No production credentials are included.
- A Telegram send that times out remains inherently ambiguous; the service records `publish_uncertain` and never retries it automatically.
- Verify imported previews in the admin chat before enabling production publishing.
