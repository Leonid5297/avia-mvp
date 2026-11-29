"""Сервисный слой `ground` (шаг 4): поезда и автобусы.

Контракт:
    get_option(origin, dest, date) -> {mode, price, minutes} | None

Пока работает имитация (GROUND_MOCK=1): реального ключа Яндекс.Расписаний нет.
Реальный клиент v3.0/search с кэшем в Redis подключается здесь же, снаружи
контракт не меняется.
"""

import zlib

from django.conf import settings

from reference import services as reference

# Имитация: поезд — до 2500 км, автобус — до 900 км.
TRAIN_MAX_KM = 2500
BUS_MAX_KM = 900


def get_option(origin, dest, date):
    """Самый дешёвый наземный вариант между городами (IATA) или None — контракт из плана.

    Дата пока не влияет на результат: по плану (шаг 4.5) берём одну эталонную дату,
    цены показываем как ориентировочные.
    """
    options = get_options(origin, dest, date)
    return min(options, key=lambda o: o["price"]) if options else None


def get_options(origin, dest, date):
    """Все наземные варианты (поезд и автобус) — для routing, которому нужен выбор по счёту."""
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
