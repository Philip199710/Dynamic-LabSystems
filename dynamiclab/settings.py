"""
Django settings for Dynamic LabSystems.
"""

import os
import sys
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
# Set DJANGO_SECRET_KEY in the environment for production deployments.
SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-dev-key-change-me-before-deploying",
)

DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"

ALLOWED_HOSTS = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",") if h.strip()]

# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    # Dynamic LabSystems apps
    "accounts",
    "catalog",
    "samples",
    "labtests",
    "dashboard",
    "reports",
    "quality",
    "chat",
    "labs",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "accounts.middleware.PortalSessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "accounts.middleware.ClientPortalAccessMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "labs.middleware.LabMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "quality.middleware.DailyJobsMiddleware",
]

# Once-a-day reminder emails (calibration / maintenance due). Off in tests.
DAILY_JOBS_ENABLED = os.environ.get("DAILY_JOBS_ENABLED", "1") == "1" and "test" not in sys.argv[1:2]

# Django's admin app checks for the literal dotted path of the stock
# SessionMiddleware in MIDDLEWARE (admin.E410). accounts.middleware.
# PortalSessionMiddleware is a drop-in replacement that provides
# request.session the same way (see its docstring) — the admin app works
# fine with it, so this check is a false positive here.
SILENCED_SYSTEM_CHECKS = ["admin.E410"]

ROOT_URLCONF = "dynamiclab.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "dashboard.context_processors.branding",
                "chat.context_processors.chat_unread",
            ],
        },
    },
]

WSGI_APPLICATION = "dynamiclab.wsgi.application"


# Database
# Defaults to local SQLite for zero-setup dev/demo use. Set DATABASE_URL
# (e.g. postgres://user:pass@host:5432/dbname) for production/Postgres.
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
        conn_health_checks=True,
    )
}

# Never fall back to the local SQLite file on a hosted server: on Render
# (and similar hosts) the service's own disk is wiped on every deploy or
# restart, so lab records stored there would be lost. Refuse to start
# instead, so a missing DATABASE_URL is caught at deploy time.
if os.environ.get("RENDER") == "true" and not os.environ.get("DATABASE_URL"):
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured(
        "DATABASE_URL is not set. Connect a (paid) Postgres database before "
        "running Dynamic LabSystems on a hosted server, or lab data will be lost."
    )


AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


LANGUAGE_CODE = "en-us"

# Default deployment timezone. Override with DJANGO_TIME_ZONE if the lab is
# elsewhere; individual users' displayed times follow this setting.
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "Asia/Bangkok")

USE_I18N = True

# Day-first dates everywhere (see dynamiclab/formats/en/formats.py).
FORMAT_MODULE_PATH = ["dynamiclab.formats"]
USE_TZ = True


STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard:home"
LOGOUT_REDIRECT_URL = "login"
CSRF_FAILURE_VIEW = "accounts.login_views.csrf_failure"
# Where the visitor's real IP address comes from (used by the sign-in log and
# the licensed-location check). CLIENT_IP_HEADER: a header the hosting proxy
# sets and visitors can't fake, e.g. HTTP_TRUE_CLIENT_IP or HTTP_CF_CONNECTING_IP.
# Otherwise X-Forwarded-For is read at position XFF_INDEX (0 = first entry,
# -1 = the entry added by the proxy itself).
CLIENT_IP_HEADER = os.environ.get("CLIENT_IP_HEADER", "")
XFF_INDEX = int(os.environ.get("XFF_INDEX", "0"))

# City/country lookup for the sign-in log (ipinfo.io). Off in tests.
GEOIP_LOOKUP = os.environ.get("GEOIP_LOOKUP", "1") == "1" and "test" not in sys.argv[1:2]

# Branding
SITE_NAME = "Dynamic LabSystems"

# The company that makes and operates Dynamic LabSystems (shown in the site footer).
COMPANY = {
    "name": os.environ.get("COMPANY_NAME", "Dynamic APAC Company Limited"),
    "address": os.environ.get(
        "COMPANY_ADDRESS",
        "No. 1106 Summer Hill Building, 3rd Floor, Office 3076 Sukhumvit Road, Prakhanong, Klongtoey, Bangkok 10110, Thailand"),
    "country": "Thailand",
    "phone": os.environ.get("COMPANY_PHONE", "+66 98 587 1107"),
    "email": os.environ.get("COMPANY_EMAIL", "info@dynamicapac.com"),
    "website": os.environ.get("COMPANY_WEBSITE", "www.dynamicapac.com"),
    "vat": os.environ.get("COMPANY_VAT", "0105568182425"),
}
# Render sets RENDER_GIT_COMMIT on each deploy: shown as the version in the footer.
RELEASE = (os.environ.get("RENDER_GIT_COMMIT") or "")[:7]

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    # HTTPS only. Cookies are never sent over plain http, http:// links are
    # forwarded to https://, and browsers are told to use https for this site
    # (HSTS) for 30 days. Subdomains are deliberately NOT included, so other
    # dynamicapac.com sites are unaffected. /healthz stays reachable over
    # plain http for Render's internal health check.
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SSL_REDIRECT", "1") == "1"
    SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
    SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", str(60 * 60 * 24 * 30)))
    # Subdomains and the browser preload list are left off on purpose (see above).
    SILENCED_SYSTEM_CHECKS += ["security.W005", "security.W021"]

# Email
# Sends a notification whenever a new sample is registered (see samples.emails).
# Set EMAIL_HOST/EMAIL_HOST_USER/EMAIL_HOST_PASSWORD to enable real delivery via
# SMTP; until those are set, mail is only written to the app logs (safe default —
# nothing is silently lost, but nothing is actually emailed either).
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
if EMAIL_HOST:
    # Forces the SMTP connection over IPv4 — this host's network can't route
    # IPv6, and some mail providers (Gmail included) hand back an IPv6
    # address first, which otherwise fails the connection outright before
    # IPv4 is ever tried. See dynamiclab/mail_backend.py.
    EMAIL_BACKEND = "dynamiclab.mail_backend.EmailBackend"
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1") == "1"
    EMAIL_USE_SSL = os.environ.get("EMAIL_USE_SSL", "0") == "1"
    # Cap how long Django will wait to connect/talk to the SMTP server. Without
    # this, a wrong host/port can hang the connection attempt indefinitely,
    # which eventually gets the whole request worker killed by the app server
    # (a hard kill Python can't catch) instead of raising an error that
    # samples.emails can catch and swallow. Keeping this well under the app
    # server's request timeout is what makes a bad mail config fail safely.
    EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "10"))
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Dynamic LabSystems <no-reply@dynamiclabsystems.local>")

# Every newly registered sample is emailed here. Override with SAMPLE_NOTIFICATION_EMAIL
# if this should go somewhere else, or set it to an empty string to turn the
# notification off entirely.
SAMPLE_NOTIFICATION_EMAIL = os.environ.get("SAMPLE_NOTIFICATION_EMAIL", "dms@dynamicapac.com")

# Dynamic DMS feed: every sample registered, every sample whose testing is
# complete, and every issued Certificate of Analysis is emailed here, each
# with a machine-readable event.json attached so the DMS can ingest it.
DMS_NOTIFICATION_EMAIL = os.environ.get("DMS_NOTIFICATION_EMAIL", "dms@dynamicapac.com")
# Send those emails on a background thread so a slow mail server never slows
# down the lab screens. Tests switch this off to check what was sent.
DMS_EMAIL_ASYNC = os.environ.get("DMS_EMAIL_ASYNC", "1") == "1" and "test" not in sys.argv[1:2]
# Public address of this deployment, used for links in emails. Render sets
# RENDER_EXTERNAL_URL automatically.
SITE_URL = os.environ.get("SITE_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")
