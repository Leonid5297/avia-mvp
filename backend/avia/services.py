"""Сервисный слой `avia`. Единственная точка входа для других приложений.

Контракт:
    get_matrix(cities, dates) -> {(origin, dest, date): price | None}

Единица обновления `unit` — кортеж (origin, destination, month), где month — первое
число месяца: month-matrix отдаёт весь месяц одним запросом.
"""

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from itertools import permutations
import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import client, locks
from .client import TravelpayoutsError
from .models import FetchLog, PriceCache

logger = logging.getLogger(__name__)


def get_matrix(cities, dates):
    """Цены по всем упорядоченным парам `cities` (IATA) на даты `dates`.

    None — данных по участку нет. Свежее отдаём как есть, устаревшее отдаём и обновляем
    в фоне, отсутствующее запрашиваем на лету параллельно, но не дольше таймаута.
    """
    cities = list(dict.fromkeys(c.upper() for c in cities))
    dates = set(dates)
    pairs = list(permutations(cities, 2))

    today = timezone.localdate()
    months = {d.replace(day=1) for d in dates if d >= today}
    missing, stale = _classify([(o, d, m) for o, d in pairs for m in months])
    failed = _fetch_online(missing)
    _enqueue_refresh(stale + failed)

    prices = {
        (origin, destination, day): price
        for origin, destination, day, price in PriceCache.objects.filter(
            origin__in=cities, destination__in=cities, date__in=dates
        ).values_list("origin", "destination", "date", "price")
    }
    return {(o, d, day): prices.get((o, d, day)) for o, d in pairs for day in dates}


def refresh_month(origin, destination, month, force=False):
    """Обновить пару + месяц. Возвращает "updated", "fresh" (не нужно) или "locked" (уже идёт)."""
    unit = (origin.upper(), destination.upper(), month.replace(day=1))
    if not force and not any(_classify([unit])):
        return "fresh"

    key = _lock_key(unit)
    if not locks.acquire(key, settings.AVIA_LOCK_TTL):
        return "locked"
    try:
        _store(unit, client.fetch_month(*unit))
    finally:
        locks.release(key)
    return "updated"


def warm_popular():
    """Поставить в очередь устаревшие и отсутствующие популярные пары. Возвращает их число."""
    first = timezone.localdate().replace(day=1)
    months = [_add_months(first, i) for i in range(settings.AVIA_WARM_MONTHS)]
    pairs = permutations(settings.AVIA_POPULAR_CITIES, 2)
    missing, stale = _classify([(o, d, m) for o, d in pairs for m in months])
    _enqueue_refresh(missing + stale)
    return len(missing) + len(stale)


def delete_past():
    """Удалить цены на прошедшие даты и журнал прошедших месяцев."""
    today = timezone.localdate()
    PriceCache.objects.filter(date__lt=today).delete()
    FetchLog.objects.filter(month__lt=today.replace(day=1)).delete()


def _classify(units):
    """Разделить единицы на (не запрашивали, устарели); свежие не попадают никуда."""
    if not units:
        return [], []
    fetched = {
        (origin, destination, month): fetched_at
        for origin, destination, month, fetched_at in FetchLog.objects.filter(
            origin__in={u[0] for u in units},
            destination__in={u[1] for u in units},
            month__in={u[2] for u in units},
        ).values_list("origin", "destination", "month", "fetched_at")
    }
    threshold = timezone.now() - timedelta(hours=settings.AVIA_STALE_HOURS)
    missing = [u for u in units if u not in fetched]
    stale = [u for u in units if u in fetched and fetched[u] < threshold]
    return missing, stale


def _fetch_online(units):
    """Запросить единицы параллельно. Возвращает те, что не удалось получить."""
    locked = [u for u in units if locks.acquire(_lock_key(u), settings.AVIA_LOCK_TTL)]
    if not locked:
        return []
    if settings.TRAVELPAYOUTS_MOCK:
        from . import mock

        mock.prepare()

    # В потоках только HTTP, в базу пишем здесь: у потоков свои соединения с ней.
    pool = ThreadPoolExecutor(max_workers=settings.AVIA_FETCH_WORKERS)
    futures = {pool.submit(client.fetch_month, *unit): unit for unit in locked}
    done, not_done = wait(futures, timeout=settings.AVIA_ONLINE_TIMEOUT)
    pool.shutdown(wait=False, cancel_futures=True)

    failed = [futures[f] for f in not_done]
    for future in done:
        unit = futures[future]
        try:
            _store(unit, future.result())
        except TravelpayoutsError as exc:
            logger.warning("Цены не получены: %s", exc)
            failed.append(unit)
    for unit in locked:
        locks.release(_lock_key(unit))
    return failed


def _store(unit, prices):
    """Заменить цены месяца целиком: дата, пропавшая из ответа, — больше не продаётся."""
    origin, destination, month = unit
    next_month = _add_months(month, 1)
    with transaction.atomic():
        PriceCache.objects.filter(
            origin=origin, destination=destination, date__gte=month, date__lt=next_month
        ).delete()
        PriceCache.objects.bulk_create(
            PriceCache(origin=origin, destination=destination, date=day, price=price, found_at=found_at)
            for day, (price, found_at) in prices.items()
        )
        FetchLog.objects.update_or_create(
            origin=origin, destination=destination, month=month, defaults={"fetched_at": timezone.now()}
        )


def _enqueue_refresh(units):
    from .tasks import refresh_month_task

    for unit in units:
        key = "avia:queued:" + _unit_key(unit)
        if not locks.acquire(key, settings.AVIA_QUEUE_DEDUP_SECONDS):
            continue
        if locks.is_down():  # Redis он же брокер: ставить задачу некуда
            return
        origin, destination, month = unit
        try:
            refresh_month_task.apply_async((origin, destination, month.isoformat()), retry=False)
        except Exception as exc:  # без брокера расчёт маршрута всё равно должен отработать
            logger.warning("Не удалось поставить обновление в очередь: %s", exc)
            locks.release(key)
            return


def _lock_key(unit):
    return "avia:lock:" + _unit_key(unit)


def _unit_key(unit):
    origin, destination, month = unit
    return f"{origin}:{destination}:{month:%Y-%m}"


def _add_months(month, count):
    index = month.year * 12 + month.month - 1 + count
    return month.replace(year=index // 12, month=index % 12 + 1)
