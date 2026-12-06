"""Блокировки в Redis (SET NX), чтобы не запрашивать одно и то же дважды."""

import logging
import time

from django.conf import settings
import redis

logger = logging.getLogger(__name__)

# После сбоя не обращаемся к Redis этот срок: иначе таймаут каждого обращения
# накапливается, а обращений на маршрут — сотни.
DOWN_SECONDS = 30

_client = None
_down_until = 0.0


def get_redis():
    global _client
    if _client is None:
        _client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
    return _client


def is_down():
    return time.monotonic() < _down_until


def acquire(key, ttl):
    """True, если ключ занят нами. Без Redis пропускаем: лишний запрос к API
    лучше, чем упавший расчёт маршрута."""
    if is_down():
        return True
    try:
        return bool(get_redis().set(key, "1", nx=True, ex=ttl))
    except redis.RedisError as exc:
        _mark_down(exc)
        return True


def release(key):
    if is_down():
        return
    try:
        get_redis().delete(key)
    except redis.RedisError as exc:
        _mark_down(exc)


def _mark_down(exc):
    global _down_until
    _down_until = time.monotonic() + DOWN_SECONDS
    logger.warning("Redis недоступен, блокировки отключены на %s с: %s", DOWN_SECONDS, exc)
