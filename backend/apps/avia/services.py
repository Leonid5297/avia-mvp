"""Сервисный слой `avia`. Единственная точка входа для других приложений.

Контракт:
    get_matrix(cities, dates, direct_only=False) -> {(origin, dest, date): price | None}

Единица обновления `unit` — кортеж (origin, destination, month), где month — первое
число месяца: month-matrix отдаёт весь месяц одним запросом.
"""

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from itertools import permutations
import logging
from time import monotonic

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from . import client, locks
from .client import TravelpayoutsError
from .models import FetchLog, PriceCache

logger = logging.getLogger(__name__)


def get_matrix(cities, dates, *, direct_only=False, deadline=None):
    """Цены по всем упорядоченным парам `cities` (IATA) на даты `dates`.

    None — данных по участку нет. Свежее отдаём как есть, устаревшее отдаём и обновляем
    в фоне, отсутствующее запрашиваем на лету параллельно, но не дольше таймаута.
    """
    cities = list(dict.fromkeys(c.upper() for c in cities))
    dates = set(dates) # 
    pairs = list(permutations(cities, 2))

    today = timezone.localdate()
    months = {d.replace(day=1) for d in dates if d >= today} # {date(2026, 12, 1), date(2027, 1, 1)}
    # Не запрашивали / давно запрашивали больше суток назад
    missing, stale = _classify([(o, d, m) for o, d in pairs for m in months], direct_only=direct_only)
    failed = _fetch_online(missing, deadline=deadline)
    _enqueue_refresh(stale + failed) # ставим в очередь stale + failed

    prices = {
        (origin, destination, day): price
        for origin, destination, day, price in PriceCache.objects.filter(
            origin__in=cities, destination__in=cities, date__in=dates
        ).values_list("origin", "destination", "date", "direct_price" if direct_only else "price")
    }
    return {(o, d, day): prices.get((o, d, day)) for o, d in pairs for day in dates}


def get_timetables(units, *, direct_only, deadline, all_offers=False):
    """Расписания для набора пар и месяцев, с общим сроком ожидания для расчёта."""
    direct_filters = (False, True) if all_offers and not direct_only and not settings.TRAVELPAYOUTS_MOCK else (direct_only,)
    keys = {
        (unit, direct): f"avia:timed:v4:{int(settings.TRAVELPAYOUTS_MOCK)}:{int(direct)}:{int(all_offers)}:{_unit_key(unit)}"
        for unit in units for direct in direct_filters
    }
    cached = cache.get_many(list(keys.values()))
    results = {unit: cached[key] for unit, key in keys.items() if key in cached}
    missing = [unit for unit in keys if unit not in results]
    if not missing or monotonic() >= deadline:
        return _combine_timetables(results, all_offers)

    if settings.TRAVELPAYOUTS_MOCK:
        from . import mock

        mock.prepare()

    def fetch(job):
        unit, direct = job
        try:
            offers = client.fetch_timed_month(*unit, direct_only=direct, all_offers=all_offers)
        except TravelpayoutsError as exc:
            logger.warning("Цены с расписанием не получены: %s", exc)
            return None
        cache.set(keys[job], offers, timeout=settings.AVIA_STALE_HOURS * 3600)
        return offers

    pool = ThreadPoolExecutor(max_workers=settings.AVIA_FETCH_WORKERS)
    futures = {pool.submit(fetch, unit): unit for unit in missing}
    try:
        done, _ = wait(futures, timeout=max(0, deadline - monotonic()))
        for future in done:
            offers = future.result()
            if offers is not None:
                results[futures[future]] = offers
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return _combine_timetables(results, all_offers)


def _combine_timetables(results, all_offers):
    if not all_offers:
        return {unit: offers for (unit, _), offers in results.items()}
    timetables = {}
    for (unit, _), days in results.items():
        target = timetables.setdefault(unit, {})
        for day, offers in days.items():
            target.setdefault(day, []).extend(offers)
    return timetables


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


def _classify(units, *, direct_only=False):
    """Разделить единицы на (не запрашивали, устарели); свежие не попадают никуда."""
    if not units:
        return [], []
    # PriceCache хранит суммы, а FetchLog отмечает месяц как уже загруженный.
    fetched = { # ОПТИМИЗИРОВАТЬ - лишний перебор троек 
        (origin, destination, month): (fetched_at, includes_direct_data)
        for origin, destination, month, fetched_at, includes_direct_data in FetchLog.objects.filter(
            origin__in={u[0] for u in units},
            destination__in={u[1] for u in units},
            month__in={u[2] for u in units},
        ).values_list("origin", "destination", "month", "fetched_at", "includes_direct_data")
    }
    threshold = timezone.now() - timedelta(hours=settings.AVIA_STALE_HOURS)
    missing, stale = [], []
    for unit in units:
        entry = fetched.get(unit)
        if entry is None or (direct_only and not entry[1]):
            missing.append(unit)
        elif entry[0] < threshold or not entry[1]:
            stale.append(unit)
    return missing, stale


def _fetch_online(units, *, deadline=None):
    """
    units = [
        ("MOW", "KZN", date(2026, 12, 1)),  # Москва → Казань за декабрь
        ("KZN", "MOW", date(2026, 12, 1)),  # Казань → Москва за декабрь
    ]
    """
    
    """Запросить единицы параллельно. Возвращает те, что не удалось получить."""
    if deadline is not None and monotonic() >= deadline:
        return units
    #  закидываем в очередь новые запросы. 
    locked = [u for u in units if locks.acquire(_lock_key(u), settings.AVIA_LOCK_TTL)]
    if not locked: # уже все новое добавлено в очередь
        return []
    if settings.TRAVELPAYOUTS_MOCK:
        from . import mock

        mock.prepare()

    # В потоках только HTTP, в базу пишем здесь: у потоков свои соединения с ней.
    pool = ThreadPoolExecutor(max_workers=settings.AVIA_FETCH_WORKERS) # кол во воркеров
    futures = {pool.submit(client.fetch_month, *unit): unit for unit in locked} # кол во ассинх задач
    timeout = settings.AVIA_ONLINE_TIMEOUT if deadline is None else max(0, deadline - monotonic())
    done, not_done = wait(futures, timeout=timeout)
    pool.shutdown(wait=False, cancel_futures=True)

    failed = [futures[f] for f in not_done]
    for future in done:
        unit = futures[future]
        try:
            _store(unit, future.result()) #  заменяем результаты месяца для пары
        except TravelpayoutsError as exc:
            logger.warning("Цены не получены: %s", exc)
            failed.append(unit)
    for unit in locked:
        locks.release(_lock_key(unit)) # удаляем ключи из redis 
    return failed


def _store(unit, prices):
    """Заменить цены месяца данными из последнего ответа API."""
    origin, destination, month = unit
    next_month = _add_months(month, 1)
    with transaction.atomic():
        PriceCache.objects.filter(
            origin=origin, destination=destination, date__gte=month, date__lt=next_month
        ).delete()
        PriceCache.objects.bulk_create(
            PriceCache(
                origin=origin, destination=destination, date=day,
                price=price, found_at=found_at, direct_price=direct_price,
            )
            for day, (price, found_at, direct_price) in prices.items()
        )
        FetchLog.objects.update_or_create(
            origin=origin, destination=destination, month=month,
            defaults={"fetched_at": timezone.now(), "includes_direct_data": True},
        )


def _enqueue_refresh(units):
    from .tasks import refresh_month_task

    for unit in units:
        key = "avia:queued:" + _unit_key(unit)
        # Создаем ключ в redis очереди, или выдаст false если есть уже
        if not locks.acquire(key, settings.AVIA_QUEUE_DEDUP_SECONDS):
            continue
        if locks.is_down():  # Redis он же брокер сбой: ставить задачу некуда
            return
        origin, destination, month = unit
        try:
            # Добавлям??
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
