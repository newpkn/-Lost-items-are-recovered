"""Local development settings for the Docker Compose project."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
# The site's name on the internet, such as lostfound.example.ts.net. Empty means this computer only.
PUBLIC_HOST = os.environ.get("PUBLIC_HOST", "").strip().removeprefix("https://").strip("/")
# Off unless asked for: DEBUG pages show code and settings to whoever hits an error.
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1" and not PUBLIC_HOST
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
if PUBLIC_HOST:
    ALLOWED_HOSTS.append(PUBLIC_HOST)
    # NFR-1.2: Tailscale ends HTTPS on this computer and says so in this header.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    # File-backed sessions avoid an extra database table during local development.
    "django.contrib.messages",
    "lost_found",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Django itself serves static files only while DEBUG is on.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # Before anything reads the body; after the session, which the error page needs.
    "config.public.limit_body",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
                "lost_found.access.navigation",
            ],
            "builtins": ["lost_found.templatetags.ui"],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "HOST": os.environ["MYSQL_HOST"],
        "PORT": "3306",
        "NAME": os.environ["MYSQL_DATABASE"],
        "USER": os.environ["MYSQL_USER"],
        "PASSWORD": os.environ["MYSQL_PASSWORD"],
        "OPTIONS": {"charset": "utf8mb4", "connect_timeout": 3},
    },
}

LANGUAGE_CODE = "th"
TIME_ZONE = "Asia/Bangkok"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
WHITENOISE_USE_FINDERS = True  # straight from the app folders, no collectstatic step
MEDIA_ROOT = BASE_DIR / "media"
SESSION_ENGINE = "django.contrib.sessions.backends.file"
# Ends after 30 idle minutes: every request renews the expiry (NFR-1.9).
SESSION_COOKIE_AGE = 30 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
# Local development only: a channel without a provider below is shown on the page instead.
LOCAL_VERIFICATION = os.environ.get("LOCAL_VERIFICATION", "0") == "1" and not PUBLIC_HOST
# Verification email (FR-1.3). Gmail needs an app password, shown with spaces.
EMAIL_HOST = os.environ.get("EMAIL_HOST") or "smtp.gmail.com"
EMAIL_PORT = 587
EMAIL_USE_TLS = True
EMAIL_TIMEOUT = 10
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "").replace(" ", "")
DEFAULT_FROM_EMAIL = EMAIL_HOST_USER
EMAIL_LIVE = bool(EMAIL_HOST_USER and EMAIL_HOST_PASSWORD)
# OTP by SMS (FR-1.4) through ThaiBulkSMS.
SMS_API_KEY = os.environ.get("SMS_API_KEY", "")
SMS_API_SECRET = os.environ.get("SMS_API_SECRET", "")
SMS_SENDER = os.environ.get("SMS_SENDER") or "SMS."
SMS_LIVE = bool(SMS_API_KEY and SMS_API_SECRET)
# With DEBUG off Django would only email errors to ADMINS, so crashes would leave no trace.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"django": {"handlers": ["console"], "level": "ERROR"}},
}
DEFAULT_EXCEPTION_REPORTER_FILTER = "config.errors.ErrorFilter"
DATA_UPLOAD_MAX_MEMORY_SIZE = 7 * 1024 * 1024
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
