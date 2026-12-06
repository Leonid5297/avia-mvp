"""
Настройки проекта «Авиамаршруты».

Все значения, зависящие от окружения, берутся из переменных окружения
(см. .env.example). Значения по умолчанию рассчитаны на локальную разработку.
"""

import os
from pathlib import Path

from celery.schedules import crontab
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "django-insecure-dev-only-change-me")

DEBUG = env_bool("DJANGO_DEBUG", True)

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")


DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

THIRD_PARTY_APPS = [
    "rest_framework",
]

LOCAL_APPS = [
    "apps.reference",
    "apps.avia",
    "apps.routing",
    "apps.ground",
    "apps.accounts",
    "apps.chat",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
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
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


# База данных: Postgres, если задан POSTGRES_DB; иначе sqlite для быстрой локальной разработки.
if os.environ.get("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["POSTGRES_DB"],
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        }
    }
else:
    sqlite_path = BASE_DIR / "databases" / "db.sqlite3"
    legacy_sqlite_path = BASE_DIR / "db.sqlite3"
    if not sqlite_path.exists() and legacy_sqlite_path.is_file():
        sqlite_path = legacy_sqlite_path

    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": sqlite_path,
        }
    }


AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


LANGUAGE_CODE = "ru-ru"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# nginx хоста передаёт X-Forwarded-Proto (см. шаг 5 плана)
if env_bool("DJANGO_BEHIND_PROXY", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")


REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    # API публичный и без сессий — CSRF не нужен
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
    "EXCEPTION_HANDLER": "apps.accounts.exceptions.api_exception_handler",
    # Ограничение частоты для входа/регистрации (кэш по умолчанию — в памяти процесса)
    "DEFAULT_THROTTLE_RATES": {
        "auth": os.environ.get("AUTH_THROTTLE_RATE", "30/min"),
        "chat_session": "20/min",
    },
}


# --- reference ---
# Партнёрский маркер Travelpayouts для диплинков на Aviasales (пусто — ссылка без маркера)
AVIASALES_MARKER = os.environ.get("AVIASALES_MARKER", "")
AVIASALES_BASE_URL = os.environ.get("AVIASALES_BASE_URL", "https://www.aviasales.ru")
CITY_SEARCH_LIMIT = int(os.environ.get("CITY_SEARCH_LIMIT", "10"))


# --- Redis и Celery ---
REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
AI_REDIS_URL = os.environ.get("AI_REDIS_URL") or REDIS_URL
CHANNEL_LAYERS = {
    "default": {"BACKEND": "channels_redis.core.RedisChannelLayer", "CONFIG": {"hosts": [AI_REDIS_URL]}},
}
AI_RABBITMQ_URL = os.environ.get("AI_RABBITMQ_URL", "")
AI_INTERNAL_TOKEN = os.environ.get("AI_INTERNAL_TOKEN", "")
AI_CHAT_TIMEOUT = 60
CELERY_BROKER_URL = REDIS_URL
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "socket_connect_timeout": 1,  # Таймаут подключения к Redis
    "socket_timeout": 1,          # Таймаут сетевых операций
    "visibility_timeout": 3600,  # Таймаут подтверждения задачи
}
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True # Повторное подключение при запуске воркера
CELERY_TASK_IGNORE_RESULT = True # Не сохранять возвращаемые результаты выполненных задач
# Подтверждать задачу после выполнения (по умолчанию перед)
CELERY_TASK_ACKS_LATE = True
# Возвращать задачу при падении дочернего процесса -  при падении выполнения конкретной задачи 
CELERY_TASK_REJECT_ON_WORKER_LOST = True

CELERY_BEAT_SCHEDULE = {
    # каждые 6 часов 
    "avia-warm-popular": {"task": "avia.warm_popular", "schedule": crontab(minute=0, hour="*/6")},
    "avia-delete-past": {"task": "avia.delete_past", "schedule": crontab(minute=30, hour=3)},
}


# --- avia ---
TRAVELPAYOUTS_TOKEN = os.environ.get("TRAVELPAYOUTS_TOKEN", "")
TRAVELPAYOUTS_BASE_URL = os.environ.get("TRAVELPAYOUTS_BASE_URL", "https://api.travelpayouts.com")
# Имитация API (демо без токена): цены считаются по расстоянию, см. apps/avia/mock.py
TRAVELPAYOUTS_MOCK = env_bool("TRAVELPAYOUTS_MOCK", False)
TRAVELPAYOUTS_TIMEOUT = float(os.environ.get("TRAVELPAYOUTS_TIMEOUT", "5"))
# Порог устаревания цен, часы
AVIA_STALE_HOURS = int(os.environ.get("AVIA_STALE_HOURS", "24"))
# Запрос на лету: сколько потоков и сколько секунд всего ждём
AVIA_FETCH_WORKERS = int(os.environ.get("AVIA_FETCH_WORKERS", "8"))
AVIA_ONLINE_TIMEOUT = float(os.environ.get("AVIA_ONLINE_TIMEOUT", "8"))
# TTL блокировки должен быть больше TRAVELPAYOUTS_TIMEOUT
AVIA_LOCK_TTL = int(os.environ.get("AVIA_LOCK_TTL", "60"))
# Сколько секунд не ставить в очередь ту же пару + месяц повторно
AVIA_QUEUE_DEDUP_SECONDS = int(os.environ.get("AVIA_QUEUE_DEDUP_SECONDS", "300"))
AVIA_TASK_RATE_LIMIT = os.environ.get("AVIA_TASK_RATE_LIMIT", "60/m")
# Прогрев: все пары этих городов на AVIA_WARM_MONTHS месяцев вперёд
AVIA_POPULAR_CITIES = env_list("AVIA_POPULAR_CITIES", "MOW,LED,AER,KZN,SVX,OVB")
AVIA_WARM_MONTHS = int(os.environ.get("AVIA_WARM_MONTHS", "3"))


# --- ground ---
# Имитация поездов и автобусов (пока нет ключа Яндекс.Расписаний)
GROUND_MOCK = env_bool("GROUND_MOCK", False)
YANDEX_RASP_API_KEY = os.environ.get("YANDEX_RASP_API_KEY", "").strip()


# --- routing ---
# Стоимость часа в пути для счёта варианта: цена + часы × стоимость часа
ROUTING_HOUR_COST = int(os.environ.get("ROUTING_HOUR_COST", "150"))
# Максимум городов между стартом и финишем (от этого зависит число запросов к Travelpayouts)
ROUTING_MAX_STOPS = int(os.environ.get("ROUTING_MAX_STOPS", "8"))
# Если на нужную дату нет цены — берём ближайшую в пределах ±N дней (помечается approx)
ROUTING_DATE_FLEX_DAYS = int(os.environ.get("ROUTING_DATE_FLEX_DAYS", "2"))


# --- локальный запуск ---
# Раздавать фронтенд самим Django (демо без nginx): при DEBUG по умолчанию ../frontend.
_default_frontend = BASE_DIR.parent / "frontend"
FRONTEND_DIR = os.environ.get("FRONTEND_DIR", str(_default_frontend) if DEBUG and _default_frontend.is_dir() else "")


# --- accounts ---
# JWT: подпись HS256; ключ по умолчанию — SECRET_KEY (в проде задать отдельный JWT_SIGNING_KEY)
JWT_SIGNING_KEY = os.environ.get("JWT_SIGNING_KEY", "")
JWT_ACCESS_TTL = int(os.environ.get("JWT_ACCESS_TTL", "900"))  # 15 минут
JWT_REFRESH_TTL = int(os.environ.get("JWT_REFRESH_TTL", str(7 * 24 * 3600)))  # 7 дней
ACCOUNTS_HISTORY_LIMIT = int(os.environ.get("ACCOUNTS_HISTORY_LIMIT", "50"))
