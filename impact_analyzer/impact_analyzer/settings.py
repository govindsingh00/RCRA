"""
Django settings for the Requirement Change Impact & Risk Analyzer.

All optional configuration is read from environment variables (or a local
``.env`` file next to ``manage.py``). See ``.env.example``.
"""
import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent

load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _load_secret_key():
    """Use DJANGO_SECRET_KEY if set, otherwise a key persisted in a local untracked file."""
    key = os.environ.get("DJANGO_SECRET_KEY")
    if key:
        return key
    key_file = BASE_DIR / ".secret_key"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    key = get_random_secret_key()
    try:
        key_file.write_text(key, encoding="utf-8")
    except OSError:
        pass
    return key


SECRET_KEY = _load_secret_key()

# Debug is off by default so users never see raw tracebacks.
DEBUG = env_bool("DJANGO_DEBUG", False)

ALLOWED_HOSTS = [
    h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()
]
if DEBUG:
    ALLOWED_HOSTS += ["testserver"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "analyzer",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "impact_analyzer.urls"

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

WSGI_APPLICATION = "impact_analyzer.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
        # Analyses run in a background thread; allow time for SQLite locks.
        "OPTIONS": {"timeout": 20},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "Asia/Kolkata")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATIC_ROOT.mkdir(exist_ok=True)
# Serve static files from app folders without needing collectstatic (local app).
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = DEBUG

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Security hardening that is safe for a local HTTP app.
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {
        "analyzer": {"handlers": ["console"], "level": os.environ.get("ANALYZER_LOG_LEVEL", "INFO")},
    },
}

# ---------------------------------------------------------------------------
# Analyzer configuration (all optional, sensible defaults)
# ---------------------------------------------------------------------------
ANALYZER = {
    # Repository limits
    "MAX_REPO_SIZE_MB": env_int("ANALYZER_MAX_REPO_SIZE_MB", 100),
    "MAX_FILE_COUNT": env_int("ANALYZER_MAX_FILE_COUNT", 5000),
    "MAX_FILE_SIZE_KB": env_int("ANALYZER_MAX_FILE_SIZE_KB", 512),
    "MAX_TOTAL_TEXT_MB": env_int("ANALYZER_MAX_TOTAL_TEXT_MB", 60),
    "CLONE_TIMEOUT_SECONDS": env_int("ANALYZER_CLONE_TIMEOUT_SECONDS", 120),
    "HTTP_TIMEOUT_SECONDS": env_int("ANALYZER_HTTP_TIMEOUT_SECONDS", 20),
    # Base directory for temporary working copies (default: OS temp dir)
    "TEMP_DIR": os.environ.get("ANALYZER_TEMP_DIR") or None,
    # Bundled demo repositories that can be analysed without GitHub
    "ENABLE_DEMO_REPOSITORIES": env_bool("ANALYZER_ENABLE_DEMO_REPOSITORIES", True),
    "DEMO_REPOSITORIES_DIR": Path(os.environ.get("ANALYZER_DEMO_DIR", PROJECT_ROOT / "demo_repositories")),
    # Run analyses in a background thread (disabled in tests)
    "RUN_IN_BACKGROUND": env_bool("ANALYZER_RUN_IN_BACKGROUND", True),
}

# Optional local AI (Ollama). Defaults can be changed on the Settings page.
OLLAMA = {
    "ENABLED": env_bool("OLLAMA_ENABLED", True),
    "URL": os.environ.get("OLLAMA_URL", "http://localhost:11434"),
    "MODEL": os.environ.get("OLLAMA_MODEL", "llama3.2:3b"),
    "TIMEOUT_SECONDS": env_int("OLLAMA_TIMEOUT_SECONDS", 300),
}
CSRF_FAILURE_VIEW = "analyzer.views.csrf_failure"

LOGIN_URL = "analyzer:login"
LOGIN_REDIRECT_URL = "analyzer:new_analysis"
LOGOUT_REDIRECT_URL = "analyzer:home"
