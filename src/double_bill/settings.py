import os
from urllib.parse import unquote, urlparse

from dotenv import load_dotenv

from double_bill.config import PROJECT_ROOT

load_dotenv(PROJECT_ROOT / ".env")


def database_from_url(url: str) -> dict:
    """Build a Django database entry from a URL such as postgresql://user:pw@host:5432/db."""
    parsed = urlparse(url)
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(parsed.path.lstrip("/")),
        "USER": unquote(parsed.username or ""),
        "PASSWORD": unquote(parsed.password or ""),
        "HOST": parsed.hostname or "localhost",
        "PORT": str(parsed.port or 5432),
    }


# Local development only. Set DJANGO_SECRET_KEY and DEBUG=False before deploying.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "local-development-only")
DEBUG = os.environ.get("DEBUG", "True") == "True"
ALLOWED_HOSTS: list[str] = []

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "double_bill.catalogue",
]

# The stylesheet is built from the SCSS in the catalogue app with `npm run css`.
STATIC_URL = "static/"

MIDDLEWARE = ["django.middleware.common.CommonMiddleware"]

ROOT_URLCONF = "double_bill.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": ["django.template.context_processors.request"]
        },
    }
]

DATABASES = {"default": database_from_url(os.environ["DATABASE_URL"])}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "UTC"
USE_TZ = True
