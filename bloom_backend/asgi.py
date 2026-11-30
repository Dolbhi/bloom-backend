"""ASGI config for the Bloom backend."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "bloom_backend.settings")

application = get_asgi_application()
