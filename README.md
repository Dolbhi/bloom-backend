# bloom-backend

Backend of the Bloom tracker app by the first cohort of the Holberton school AI accelerator.

Django + Django REST Framework API with email verification and password reset flows.

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

By default the project uses SQLite and prints emails to the console. Set the following
environment variables in production:

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Secret key used for signing |
| `DJANGO_DEBUG` | `false` in production |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated allowed hosts |
| `DATABASE_URL` | Postgres connection string (Supabase) |
| `FRONTEND_URL` | Base URL used in emailed links |
| `EMAIL_BACKEND` | Django email backend |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` | SMTP settings |
| `DEFAULT_FROM_EMAIL` | Sender address |
| `EMAIL_VERIFICATION_TIMEOUT` | Verification token lifetime in seconds (default 3 days) |
| `PASSWORD_RESET_TIMEOUT` | Reset token lifetime in seconds (default 1 hour) |

## API

All endpoints are under `/api/auth/`.

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `register/` | Public | Create an account and send a verification email |
| POST | `verify-email/` | Public | Verify an email with `uid` and `token`; returns an auth token |
| POST | `resend-verification/` | Public | Resend the verification email |
| POST | `login/` | Public | Log in with email and password; returns an auth token |
| POST | `logout/` | Token | Delete the user's auth tokens |
| POST | `password-reset/` | Public | Send a password reset email |
| POST | `password-reset/confirm/` | Public | Set a new password with `uid`, `token`, `new_password` |
| GET | `me/` | Token | Return the authenticated user |

Authenticated requests use the header `Authorization: Token <token>`.

## Tests

```bash
python manage.py test
```
