"""Имитация Travelpayouts для демо и разработки без токена (TRAVELPAYOUTS_MOCK=1).

Цены детерминированные: зависят от расстояния между городами, дня недели и
хэша пары + даты, поэтому повторные запросы дают одно и то же. Формат результата
тот же, что у client.fetch_month: {date: (price, found_at, direct_price)}.
"""

import calendar
from datetime import date
import zlib

from django.utils import timezone

from apps.reference import services as reference


def prepare():
    """Прогреть справочник координат в основном потоке: в рабочих потоках к базе не ходим."""
    reference.coords_by_iata()


def _h(*parts):
    return zlib.crc32("|".join(map(str, parts)).encode())


def month_prices(origin, destination, month):
    coords = reference.coords_by_iata()
    if origin not in coords or destination not in coords:
        return {}
    km = reference.distance_km(coords[origin], coords[destination])
    # Коэффициент пары фиксирован (авиакомпания/направление), день вносит ±15%.
    pair_factor = 0.82 + (_h(*sorted((origin, destination))) % 36) / 100
    found_at = timezone.now()
    prices = {}
    for day_no in range(1, calendar.monthrange(month.year, month.month)[1] + 1):
        day = date(month.year, month.month, day_no)
        day_factor = 0.88 + (_h(origin, destination, day) % 30) / 100
        if day.weekday() in (4, 6):  # пятница и воскресенье дороже
            day_factor *= 1.08
        price = round((1450 + km * 3.05) * pair_factor * day_factor / 50) * 50
        prices[day] = (int(price), found_at, int(price))
    return prices
