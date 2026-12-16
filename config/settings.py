"""
Django settings for the Bloom API.

Everything that differs between local dev and Render comes from environment variables,
so the same code (and the same Docker image) runs in both places.
"""
import os
from datetime import timedelta
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env_list(name, default=""):
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


def env_int(name, default):
    return int(os.environ.get(name, default))


def env_float(name, default):
    return float(os.environ.get(name, default))


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def validate_photo_storage(storage, debug):
    from django.core.exceptions import ImproperlyConfigured

    if storage not in {"local", "s3"}:
        raise ImproperlyConfigured("PHOTO_STORAGE must be 'local' or 's3'.")
    if not debug and storage != "s3":
        raise ImproperlyConfigured("PHOTO_STORAGE must be 's3' when DJANGO_DEBUG is off.")


def validate_email_config(backend, host, use_tls, use_ssl, debug):
    from django.core.exceptions import ImproperlyConfigured

    if use_tls and use_ssl:
        raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be enabled.")
    if backend != "django.core.mail.backends.smtp.EmailBackend":
        return
    if not host and not debug:
        raise ImproperlyConfigured(
            "EMAIL_HOST must be set when EMAIL_BACKEND is the SMTP backend in production."
        )


# --- Core -------------------------------------------------------------------

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]          # crash early if missing
DEBUG = os.environ.get("DJANGO_DEBUG", "False") == "True"

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# Render sets this automatically to e.g. bloom-api.onrender.com
RENDER_EXTERNAL_HOSTNAME = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_EXTERNAL_HOSTNAME}")   # lets Django admin log in over HTTPS

# --- Apps -------------------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.gis",          # GeoDjango: PointField for submissions.location
    "django.contrib.postgres",     # trigram search + indexes
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",   # lets /auth/logout invalidate refresh tokens
    "drf_spectacular",
    "corsheaders",
    "core",
    "users",                       # custom user model (must exist before the first migrate)
    "plants",
    "submissions",
    "specimens",                   # physical plants on the map + imported (external) sightings
    "moderation",
    "notifications",
    "feedback",                    # app feedback (anonymous only while FEEDBACK_ALLOW_ANONYMOUS is on)
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",   # serves admin CSS/JS on Render
    "corsheaders.middleware.CorsMiddleware",
    "core.middleware.ApiTrailingSlashMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# --- Database ---------------------------------------------------------------
# DATABASE_URL:
#   local  -> postgres://bloom:bloom@db:5432/bloom          (set in docker-compose.yml)
#   Render -> Supabase Session pooler string, port 5432      (set in Render env vars)
#
# DATABASE_TARGET=supabase (one-off commands from a laptop only) uses SUPABASE_DATABASE_URL instead,
# always with SSL. docker-compose.yml pins DATABASE_TARGET=local, so only an explicit
# `docker compose run -e DATABASE_TARGET=supabase ...` reaches Supabase. See 06-local-dev.md.
# engine= forces the PostGIS backend whatever the URL's scheme says.

DATABASE_TARGET = os.environ.get("DATABASE_TARGET", "local")
if DATABASE_TARGET == "supabase":
    if not os.environ.get("SUPABASE_DATABASE_URL"):
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured("DATABASE_TARGET=supabase needs SUPABASE_DATABASE_URL in your .env")
    _db_url_env, _db_ssl = "SUPABASE_DATABASE_URL", True
elif DATABASE_TARGET == "local":
    _db_url_env, _db_ssl = "DATABASE_URL", os.environ.get("DATABASE_SSL", str(not DEBUG)) == "True"
else:
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured("DATABASE_TARGET must be 'local' or 'supabase'")

DATABASES = {
    "default": dj_database_url.config(
        env=_db_url_env,
        engine="django.contrib.gis.db.backends.postgis",
        conn_max_age=600,           # reuse connections for 10 min instead of reconnecting per request
        conn_health_checks=True,    # drop a reused connection if the pooler closed it
        ssl_require=_db_ssl,
    )
}

# Supabase exposes every table in "public" through its own Data API. The app doesn't use that API,
# so after each migrate core/db.py turns on Row Level Security (no policies = API sees nothing).
# Django's table-owner connection bypasses RLS; non-owner API roles see no rows.
DATABASE_ENABLE_RLS = os.environ.get("DATABASE_ENABLE_RLS", "True") == "True"

# Only needed when running outside Docker and GeoDjango can't find GDAL/GEOS on its own
if os.environ.get("GDAL_LIBRARY_PATH"):
    GDAL_LIBRARY_PATH = os.environ["GDAL_LIBRARY_PATH"]
if os.environ.get("GEOS_LIBRARY_PATH"):
    GEOS_LIBRARY_PATH = os.environ["GEOS_LIBRARY_PATH"]

# --- Auth -------------------------------------------------------------------

AUTH_USER_MODEL = "users.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Verification/reset links stay valid for 24 hours by default.
PASSWORD_RESET_TIMEOUT = env_int("PASSWORD_RESET_TIMEOUT", 60 * 60 * 24)

# --- Email ------------------------------------------------------------------
# Local dev defaults to printing emails to the console. Set EMAIL_BACKEND=smtp
# (plus the EMAIL_* variables) in production to send real mail.
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend"
    if DEBUG else "django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = env_int("EMAIL_PORT", 587)
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
# Hard timeout (seconds) for opening/talking to the SMTP server. Without this a
# stalled server could block a request that is trying to send a verification or
# password-reset email.
EMAIL_TIMEOUT = env_int("SMTP_TIMEOUT", 10)
# A mail outage should not fail signup/reset, so log and continue by default.
SMTP_FAIL_SILENTLY = env_bool("SMTP_FAIL_SILENTLY", True)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Bloom <no-reply@bloom.app>")
validate_email_config(EMAIL_BACKEND, EMAIL_HOST, EMAIL_USE_TLS, EMAIL_USE_SSL, DEBUG)

# Base URL used to build links inside transactional emails. The mobile app (or
# a future web client) can be configured independently from the API host.
BLOOM_FRONTEND_URL = os.environ.get("BLOOM_FRONTEND_URL", "http://localhost:8081")
EMAIL_VERIFICATION_PATH = os.environ.get("EMAIL_VERIFICATION_PATH", "/verify-email")
PASSWORD_RESET_PATH = os.environ.get("PASSWORD_RESET_PATH", "/reset-password")
BLOOM_APP_SCHEME = os.environ.get("BLOOM_APP_SCHEME", "mobile")

# --- Locale -----------------------------------------------------------------

LANGUAGE_CODE = "en-au"
TIME_ZONE = "Australia/Melbourne"
USE_I18N = True
USE_TZ = True   # store timestamps in UTC, convert for display

# --- Static + media files ---------------------------------------------------

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"       # only used by the "local" photo storage (dev)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Production-only --------------------------------------------------------

if not DEBUG:
    # Render terminates HTTPS and forwards plain HTTP; this header tells Django the original was HTTPS
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# --- CORS -------------------------------------------------------------------
# Native mobile apps don't need CORS. Only set this if a *browser* client (e.g. Expo web)
# calls the API: comma-separated origins like http://localhost:8081

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS")

# --- Django REST Framework --------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",   # lets you click around /api/docs after admin login
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticatedOrReadOnly"],
    "DEFAULT_PAGINATION_CLASS": "core.pagination.CursorPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_RATES": {
        "auth": os.environ.get("AUTH_THROTTLE_RATE", "20/min"),
        "submission_reports": os.environ.get("SUBMISSION_REPORT_THROTTLE_RATE", "20/hour"),
        # Per user, or per device_id when not logged in (see feedback/throttling.py).
        "feedback": os.environ.get("FEEDBACK_THROTTLE_RATE", "10/hour"),
        # Per IP for everyone. High because a presentation audience shares the venue Wi-Fi IP.
        "feedback_ip": os.environ.get("FEEDBACK_IP_THROTTLE_RATE", "300/hour"),
    },
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env_int("JWT_ACCESS_MINUTES", 15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env_int("JWT_REFRESH_DAYS", 30)),
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    # Each refresh returns a new refresh token and blacklists the old one, so a stolen
    # refresh token stops working as soon as the real client refreshes.
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Bloom API",
    "DESCRIPTION": "Backend for the Bloom plant-sighting app. Auth: `Authorization: Bearer <access>`.",
    "VERSION": "0.10.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "ModerationStatusEnum": "core.choices.ModerationStatus",
        "PlantStatusEnum": "core.choices.PlantStatus",
        "SubmissionStatusEnum": "core.choices.SubmissionStatus",
        "SubmissionReportStatusEnum": "submissions.models.SubmissionReport.Status",
        "NotificationKindEnum": "notifications.models.Notification.Kind",
        # Feedback enums get their own names; "kind" and "platform" also exist in notifications.
        "FeedbackKindEnum": "feedback.models.Feedback.Kind",
        "FeedbackAreaEnum": "feedback.models.Feedback.Area",
        "FeedbackPlatformEnum": "feedback.models.Feedback.Platform",
        # Push devices: pinned so it stays "PlatformEnum" now that feedback also has a platform field.
        "PlatformEnum": "notifications.models.Device.Platform",
    },
}

# --- Bloom app rules --------------------------------------------------------
# ⚠️ Reputation numbers are placeholders (see bloom-project-agent/bloom-backend/01-features.md F8).
# Change them here or with env vars, no code changes needed.

BLOOM = {
    "REP_SUBMISSION_APPROVED": env_int("REP_SUBMISSION_APPROVED", 10),
    "REP_SUBMISSION_REJECTED": env_int("REP_SUBMISSION_REJECTED", -15),
    "REP_EDIT_APPROVED": env_int("REP_EDIT_APPROVED", 5),
    "REP_EDIT_REJECTED": env_int("REP_EDIT_REJECTED", -5),
    "REP_REVIEW_COMPLETED": env_int("REP_REVIEW_COMPLETED", 2),
    # Reputation AND a good submission history are needed to unlock the Review tab automatically.
    # Set MODERATOR_REPUTATION to 0 or below to turn off metric-based review access
    # entirely (only admin-promoted moderators/admins keep it).
    "MODERATOR_REPUTATION": env_int("MODERATOR_REPUTATION", 100),
    # Reviewers need this many decided submissions and fewer than
    # REVIEWER_MAX_DECLINED_PERCENT rejected or removed (rounded down).
    # Set REVIEWER_MAX_DECLINED_PERCENT to 0 or below to skip the decline-ratio check.
    "REVIEWER_MIN_SUBMISSIONS": env_int("REVIEWER_MIN_SUBMISSIONS", 20),
    "REVIEWER_MAX_DECLINED_PERCENT": env_int("REVIEWER_MAX_DECLINED_PERCENT", 15),
    # Contributors below this are flagged "low_reputation" in the queue (stricter review).
    "LOW_REPUTATION": env_int("LOW_REPUTATION", 0),
    # Number of open user reports needed to hide a submission from public reads.
    "REPORT_HIDE_THRESHOLD": env_int("REPORT_HIDE_THRESHOLD", 3),
    "PREDICTION_RADIUS_KM": env_int("PREDICTION_RADIUS_KM", 50),
    "BLOOMING_SOON_DAYS": env_int("BLOOMING_SOON_DAYS", 30),
    # Thermal-time bloom prediction (GDD + Utah chill units). Weather comes from Open-Meteo.
    "WEATHER_ENABLED": env_bool("BLOOM_WEATHER_ENABLED", True),
    "WEATHER_TIMEOUT_SECONDS": env_int("BLOOM_WEATHER_TIMEOUT_SECONDS", 10),
    "WEATHER_CACHE_SECONDS": env_int("BLOOM_WEATHER_CACHE_SECONDS", 6 * 60 * 60),
    "CLIMATOLOGY_CACHE_SECONDS": env_int("BLOOM_CLIMATOLOGY_CACHE_SECONDS", 30 * 24 * 60 * 60),
    "CLIMATOLOGY_YEARS": env_int("BLOOM_CLIMATOLOGY_YEARS", 5),
    "FORECAST_DAYS": env_int("BLOOM_FORECAST_DAYS", 16),
    "ARCHIVE_LAG_DAYS": env_int("BLOOM_ARCHIVE_LAG_DAYS", 5),
    # Predictions further away than this use the historical-sighting fallback instead.
    "MAX_PREDICTION_DAYS": env_int("BLOOM_MAX_PREDICTION_DAYS", 120),
    "PREDICTION_CACHE_SECONDS": env_int("BLOOM_PREDICTION_CACHE_SECONDS", 6 * 60 * 60),
    "DEFAULT_BLOOM_DURATION_DAYS": env_int("BLOOM_DEFAULT_DURATION_DAYS", 14),
    "MAP_PIN_LIMIT": env_int("MAP_PIN_LIMIT", 500),
    "DUPLICATE_RADIUS_M": env_int("DUPLICATE_RADIUS_M", 100),
    # A submission or external sighting joins the nearest specimen (physical plant) of the same
    # species whose anchor point is within this many metres; otherwise it starts a new specimen.
    # After changing it, run `manage.py regroup_specimens` to rebuild existing groups.
    "SPECIMEN_RADIUS_M": env_float("SPECIMEN_RADIUS_M", 20),
    # Require a confirmed email address before login. Set to False to let unverified users in.
    "REQUIRE_EMAIL_VERIFICATION": env_bool("REQUIRE_EMAIL_VERIFICATION", True),
    # App feedback (POST /feedback). FEEDBACK_ENABLED=False closes it.
    "FEEDBACK_ENABLED": env_bool("FEEDBACK_ENABLED", True),
    # LAUNCH FLAG: True lets people send feedback without logging in. For the presentation only;
    # keep it False for a public launch so the endpoint cannot be spammed anonymously.
    "FEEDBACK_ALLOW_ANONYMOUS": env_bool("FEEDBACK_ALLOW_ANONYMOUS", False),
    # Stored on each new entry (e.g. "demo-2026-12") to tell presentation feedback apart.
    "FEEDBACK_EVENT_TAG": os.environ.get("FEEDBACK_EVENT_TAG", "").strip()[:50],
    # Do not send another alert for the same plant/kind until this many days have passed.
    "ALERT_COOLDOWN_DAYS": env_int("BLOOM_ALERT_COOLDOWN_DAYS", 7),
}

# --- Notifications ----------------------------------------------------------
# Notifications are deliberately short-lived. `manage.py purge_notifications`
# removes expired and dismissed rows so the table does not grow forever.
NOTIFICATION_TTL_DAYS = env_int("NOTIFICATION_TTL_DAYS", 7)

# --- Photo storage ----------------------------------------------------------
# PHOTO_STORAGE=local -> files saved under MEDIA_ROOT and served by Django (local dev only;
#                        Render's disk is wiped on restart).
# PHOTO_STORAGE=s3    -> any S3-compatible bucket (Cloudflare R2, Supabase Storage, AWS S3).

PHOTO_STORAGE = os.environ.get("PHOTO_STORAGE", "local")
validate_photo_storage(PHOTO_STORAGE, DEBUG)
PHOTO_MAX_BYTES = env_int("PHOTO_MAX_BYTES", 10 * 1024 * 1024)
PHOTO_MAX_DIMENSION = env_int("PHOTO_MAX_DIMENSION", 6000)      # longest side, in pixels
PHOTO_MAX_PIXELS = env_int("PHOTO_MAX_PIXELS", 24_000_000)      # width * height
PHOTO_UPLOAD_EXPIRES = env_int("PHOTO_UPLOAD_EXPIRES", 300)
PHOTO_ALLOWED_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/heic": "heic"}
# Longest edge in pixels for each size served to the app. Thumbnails are for scrolling lists;
# normal is for a full-screen photo on a phone (no need to download the original 12 MP file).
PHOTO_SIZES = {
    "thumbnail": env_int("PHOTO_THUMBNAIL_PX", 400),
    "normal": env_int("PHOTO_NORMAL_PX", 1200),
}
PHOTO_JPEG_QUALITY = env_int("PHOTO_JPEG_QUALITY", 82)

S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL")          # e.g. https://<account>.r2.cloudflarestorage.com
S3_REGION = os.environ.get("S3_REGION", "auto")
S3_BUCKET = os.environ.get("S3_BUCKET", "")
S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID", "")
S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY", "")
# If the bucket is public, photo URLs are <base>/<key>. Otherwise signed GET URLs are generated.
PHOTO_PUBLIC_BASE_URL = os.environ.get("PHOTO_PUBLIC_BASE_URL", "").rstrip("/")
PHOTO_URL_EXPIRES = env_int("PHOTO_URL_EXPIRES", 3600)

# --- Logging ----------------------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
