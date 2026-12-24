# ledgerly

## Overview
Ledgerly is a small Flask web app that tracks shared household expenses and settles balances.
It serves a server-rendered UI plus a JSON API used by the mobile companion app.
Data lives in PostgreSQL; background jobs run on RQ with Redis.

## Commands
- Install: `pip install -e . -r requirements-dev.txt`
- Run the dev server: `flask --app ledgerly run --debug`
- Run the worker: `rq worker ledgerly`
- Test: `pytest -q`
- Lint: `ruff check ledgerly tests`
- Format: `black ledgerly tests`
- Migrate: `flask --app ledgerly db upgrade`
- New migration: `flask --app ledgerly db migrate -m "<message>"`

## Layout
- `ledgerly/app.py`: the app factory and blueprint registration.
- `ledgerly/models/`: SQLAlchemy models, one file per aggregate.
- `ledgerly/views/`: HTML views; templates in `ledgerly/templates/`.
- `ledgerly/api/`: the JSON API, versioned under `/api/v1`.
- `ledgerly/settle.py`: the balance settlement algorithm.
- `ledgerly/jobs/`: RQ jobs (reminders, monthly statements).
- `migrations/`: Alembic migrations; never edit an applied one.
- `tests/`: mirrors `ledgerly/`; fixtures in `tests/conftest.py`.

## Conventions
- Money is stored as integer cents, never floats.
- Every currency amount carries its ISO 4217 code alongside it.
- Views stay thin: business logic lives in services under `ledgerly/services/`.
- API responses use snake_case keys.
- Dates are stored in UTC and shown in the household's time zone.
- One Alembic migration per pull request.
- New endpoints get a test in `tests/api/` before they merge.
- Use `structlog` for logging; no bare `print`.
- Type hints on every public function.
- Template names match the view function names.
- Feature flags live in `ledgerly/flags.py`, read once at startup.
- Translations go through `flask_babel.gettext`.
- Keep functions under 50 lines where practical.
- Commit messages start with a verb in the imperative.

## Gotchas
- The settlement algorithm assumes balances sum to zero; a rounding drift of one cent breaks it.
- `db.session.commit()` inside a job must be followed by `db.session.remove()`.
- The test database is recreated per session, not per test; tests must clean up their rows.
- Redis must be running for the job tests even when they mock the queue.
- Flask debug reloader starts the scheduler twice; guard it with `WERKZEUG_RUN_MAIN`.
- `Decimal` values from the API must be converted to cents before saving.
- The mobile app caches `/api/v1/me` for an hour; profile changes appear late there.
- Alembic autogenerate misses enum value changes; write them by hand.
- Postgres `citext` is required for email lookups; the extension is created in the first migration.
- The CSV import treats an empty amount cell as zero, not as missing.
- Time zones: `pytz` is gone; use `zoneinfo` everywhere.
- Jinja autoescape is off for `.txt` templates used in email bodies.
- The monthly statement job runs at 02:00 UTC; it must finish before 06:00 UTC.
- The `households` table has a soft delete; filter on `deleted_at IS NULL`.
- Sorting by amount must sort by cents, not by the formatted string.
- The rate limiter keys on the household id, not the user id.
- Uploading a receipt over 10 MB fails silently in the old mobile app.
- `pytest -n auto` breaks the shared database fixture; run tests serially.
- `flask shell` does not load the worker config; import it by hand.
- The currency converter caches rates for a day; tests must freeze the clock.
- A user can belong to two households; never assume `user.household` is unique.
- Splits with zero participants are allowed in the API but crash the settle view.
- The docker-compose Postgres port is 5433, not 5432.
- Migrations that add a non-null column need a server default.
- The `amount_cents` column is BIGINT; Python ints are fine, JS numbers lose precision above 2^53.

## Active context
- 2026-09-01: started the multi-currency settlement work.
- 2026-09-02: added the currency column to splits.
- 2026-09-03: backfilled currency for existing splits as the household default.
- 2026-09-05: settle view shows per-currency balances.
- 2026-09-08: API returns balances grouped by currency.
- 2026-09-09: mobile team asked for a flat balance field; kept it for v1.
- 2026-09-10: added the exchange rate service wrapper.
- 2026-09-12: rate cache expires daily at midnight UTC.
- 2026-09-14: statement job now converts to the household currency.
- 2026-09-15: fixed rounding when converting yen.
- 2026-09-16: added tests for three-currency households.
- 2026-09-18: review feedback: move conversion into the settle service.
- 2026-09-19: moved conversion; views no longer call the rate service.
- 2026-09-21: started the receipts storage migration to object storage.
- 2026-09-22: receipts upload to the bucket behind a feature flag.
- 2026-09-23: old receipts copied by a one-off job.
- 2026-09-24: signed URLs expire after 15 minutes.
- 2026-09-25: mobile app shows a placeholder when a signed URL expired.
- 2026-09-27: turned the receipts flag on for staff households.
- 2026-09-29: turned the receipts flag on for everyone.
- 2026-09-30: removed the local receipts directory code path.
- 2026-10-02: started the CSV export rewrite.
- 2026-10-04: export streams rows instead of building a list.
- 2026-10-06: export includes the currency column.
- 2026-10-08: next: paginate the activity feed on the API.

## Notes
- 2026-06-02: decided against SQLite for tests; Postgres features are used.
- 2026-06-10: chose RQ over Celery for the small job count.
- 2026-06-15: the settle algorithm is greedy; good enough below 50 members.
- 2026-06-20: mobile app pins API v1; breaking changes go to v2.
- 2026-06-28: dropped Python 3.10 support.
- 2026-07-03: moved CI to GitHub Actions.
- 2026-07-08: adopted ruff in place of flake8 and isort.
- 2026-07-12: households capped at 50 members.
- 2026-07-19: statements are PDFs rendered by WeasyPrint.
- 2026-07-24: WeasyPrint needs Pango on the server image.
- 2026-07-30: added the audit log table for balance changes.
- 2026-08-04: audit log rows are never deleted.
- 2026-08-09: switched email provider; templates unchanged.
- 2026-08-14: added the dark theme to the web UI.
- 2026-08-18: categories became per household, not global.
- 2026-08-21: the recurring expense feature was dropped for now.
- 2026-08-25: bumped Flask to 3.1.
- 2026-08-29: bumped SQLAlchemy to 2.0 style queries everywhere.
- 2026-09-04: staging database is refreshed weekly from anonymized production.
- 2026-09-11: support asked for an export of a single month; added a date filter.
- 2026-09-20: object storage bucket is private; access only by signed URL.
- 2026-10-01: the team agreed to freeze API v1 at the end of the year.
