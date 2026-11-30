# bloom-backend

Backend of the Bloom tracker app by the first cohort of the Holberton school AI
accelerator.

## Stack

- Django + Django REST Framework
- PostgreSQL (Supabase) in production, SQLite for local development/tests

## Local development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python manage.py migrate
python manage.py runserver
```

Environment variables (all optional locally):

| Variable | Purpose | Default |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | Signing key | insecure dev key |
| `DJANGO_DEBUG` | Debug mode | `true` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hosts | `localhost,127.0.0.1` |
| `POSTGRES_DB` | Enables PostgreSQL when set | unset (SQLite) |
| `POSTGRES_USER` | Database user | `postgres` |
| `POSTGRES_PASSWORD` | Database password | empty |
| `POSTGRES_HOST` | Database host | `localhost` |
| `POSTGRES_PORT` | Database port | `5432` |
| `POSTGRES_SSLMODE` | PostgreSQL SSL mode | `require` |

## API

Base path: `/api/`

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/api/health/` | Public | Service health check |
| `POST` | `/api/auth/register/` | Public | Register with email + password |
| `POST` | `/api/auth/login/` | Public | Exchange credentials for a token |
| `POST` | `/api/auth/logout/` | Token | Invalidate the caller's token |
| `GET` | `/api/auth/me/` | Token | Return the current user |

Authenticated requests use the header `Authorization: Token <token>`.

### Register

```http
POST /api/auth/register/
Content-Type: application/json

{
  "email": "jane@example.com",
  "password": "Str0ng-Passw0rd!",
  "password_confirm": "Str0ng-Passw0rd!",
  "first_name": "Jane",
  "last_name": "Doe"
}
```

`201 Created`

```json
{
  "user": {
    "id": 1,
    "email": "jane@example.com",
    "first_name": "Jane",
    "last_name": "Doe",
    "full_name": "Jane Doe",
    "date_joined": "2026-11-30T04:32:00Z"
  },
  "token": "9944b09199c62bcf9418ad846dd0e4bbdfc6ee4b"
}
```

Validation rules:

- `email` must be a valid, unused address (case-insensitive, stored lowercase).
- `password` must satisfy Django's configured password validators.
- `password_confirm` must match `password`.
- Passwords are stored only as salted hashes (`set_password`); the plaintext is
  never persisted or returned.

## Tests and lint

```bash
python manage.py test
ruff check .
ruff format --check .
```
