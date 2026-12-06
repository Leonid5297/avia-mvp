"""Поезда и автобусы. Расписания на конкретный день хранятся временно в Redis."""

import json
import zlib
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from time import monotonic

import redis
from django.conf import settings

from apps.reference import services as reference

from . import client

# Имитация: поезд — до 2500 км, автобус — до 900 км.
TRAIN_MAX_KM = 2500
BUS_MAX_KM = 900
ONLINE_LIMIT = 32


@dataclass
class QueryBudget:
    remaining: int = ONLINE_LIMIT


def _load(cache, jobs, fetch, deadline, *, budget):
    """Вернуть кэш и результаты запросов, завершившихся до общего срока."""
    if not jobs:
        return {}
    try:
        cached = cache.mget(list(jobs))
    except redis.RedisError:
        cached = [None] * len(jobs)
    result = {key: json.loads(value) for key, value in zip(jobs, cached) if value is not None}
    missing = [key for key in jobs if key not in result][:budget.remaining]
    if not missing or monotonic() >= deadline:
        return result
    pool = ThreadPoolExecutor(max_workers=6)
    try:
        budget.remaining -= len(missing)
        futures = {pool.submit(fetch, *jobs[key], deadline): key for key in missing}
        done, _ = wait(futures, timeout=max(0, deadline - monotonic()))
        found = {futures[future]: value for future in done if (value := future.result()) is not None}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if found:
        try:
            with cache.pipeline(transaction=False) as pipeline:
                for key, value in found.items():
                    pipeline.setex(key, 86400 if value else 3600, json.dumps(value))
                pipeline.execute()
        except redis.RedisError:
            pass
        result.update(found)
    return result


def live_enabled():
    return bool(settings.YANDEX_RASP_API_KEY) and not settings.GROUND_MOCK


def _best_per_mode(offers):
    result = {}
    for offer in sorted(offers, key=lambda offer: (offer["price"] is None, offer["price"] or 0, offer["minutes"])):
        result.setdefault(offer["mode"], offer)
    return result.values()


def get_timetables(legs, cities, *, all_offers=False, deadline=None, budget=None):
    """Доступные варианты по ключу (город отправления, город прибытия, дата)."""
    deadline = monotonic() + 6 if deadline is None else deadline
    budget = QueryBudget() if budget is None else budget
    settlements = {
        iata: f"ground:rasp:v1:settlement:{iata}:{city.lat}:{city.lon}"
        for iata, city in cities.items() if city.country_code == "RU"
    }
    with redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=0.3, socket_timeout=0.3) as cache:
        codes = _load(
            cache, {key: (cities[iata],) for iata, key in settlements.items()},
            client.settlement, deadline, budget=QueryBudget(len(settlements)),
        )
        codes = {iata: codes[key] for iata, key in settlements.items() if codes.get(key)}
        keys, jobs = {}, {}
        for a, b, day in legs:
            if a in codes and b in codes and codes[a] != codes[b]:
                key = f"ground:rasp:v3:schedule:{codes[a]}:{codes[b]}:{day}"
                keys[a, b, day] = key
                jobs[key] = (codes[a], codes[b], day)
        schedules = _load(cache, jobs, client.search, deadline, budget=budget)
    return {
        leg: [dict(offer, settlement_codes=(codes[leg[0]], codes[leg[1]]))
              for offer in (schedules[key] if all_offers else _best_per_mode(schedules[key]))]
        for leg, key in keys.items() if schedules.get(key)
    }


def get_option(origin, dest, date):
    """Самый дешёвый наземный вариант или самый быстрый рейс без известной цены."""
    options = get_options(origin, dest, date)
    return min(options, key=lambda o: (o["price"] is None, o["price"] or 0, o["minutes"]), default=None)


def get_options(origin, dest, date):
    """Варианты поездки между двумя городами на указанную дату."""
    if live_enabled():
        leg = (origin, dest, date)
        return get_timetables((leg,), reference.get_cities((origin, dest))).get(leg, [])
    if not settings.GROUND_MOCK:
        return []
    coords = reference.coords_by_iata()
    if origin not in coords or dest not in coords:
        return []
    km = reference.distance_km(coords[origin], coords[dest])
    seed = zlib.crc32("|".join(sorted((origin, dest))).encode())
    options = []
    if km <= TRAIN_MAX_KM:
        factor = 0.85 + (seed % 30) / 100
        options.append({"mode": "train", "price": _round50((500 + km * 2.1) * factor), "minutes": round(km / 65 * 60 + 40)})
    if km <= BUS_MAX_KM:
        factor = 0.85 + ((seed >> 5) % 30) / 100
        options.append({"mode": "bus", "price": _round50((350 + km * 1.7) * factor), "minutes": round(km / 50 * 60 + 30)})
    return options


def _round50(value):
    return int(round(value / 50) * 50)
