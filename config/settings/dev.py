from .base import *  # noqa: F401,F403
import os

DEBUG = True
ALLOWED_HOSTS = ["*"]

# SQLite fallback until Supabase env vars are set
if not os.getenv("POSTGRES_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
# config/settings/dev.py — add this at the bottom
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "fuel-router-dev",
    }
}
# Kafka off by default in dev
EVENT_BUS_CLASS = os.getenv("EVENT_BUS_CLASS", "apps.events.bus.NoopEventBus")
