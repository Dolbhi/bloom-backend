# Project guide for agents

# THIS GUIDE IS NOT FINISHED

## Stack
- Backend: Python-Django hosted on Render
- Database: Postgres SQL hosted on Supabase

## Commands
- Install: `pip install -r requirements-dev.txt`
- Test: `python manage.py test`
- Lint/typecheck: `ruff check . && ruff format --check . && python manage.py check`
- DB migrate (dev only): `python manage.py migrate`

## Rules
- Work on a branch named `trello/<shortlink>-<slug>`. Never push to main.
- Every change needs tests. Run the test and lint commands before opening a PR.
- Never read or write .env files or production credentials.
- Database migrations must be additive unless the issue explicitly says otherwise.
- PR descriptions must include: linked issue, summary, test results, and screenshots for UI changes.
