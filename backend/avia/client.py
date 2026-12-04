"""Клиент Travelpayouts Data API. Единица запроса — пара городов + месяц."""

from datetime import datetime, time, timezone as datetime_timezone

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
import requests
from reference import services as reference

ECONOMY = 0


class TravelpayoutsError(Exception):
    """API не ответил или ответил ошибкой. «Рейсов нет» — не ошибка, а пустой результат."""


def fetch_month(origin, destination, month):
    """Цены месяца в формате {date: (price, found_at, direct_price)}.

    Вызывается из рабочих потоков, поэтому к базе здесь не обращаемся.
    """
    if settings.TRAVELPAYOUTS_MOCK:
        from . import mock

        return mock.month_prices(origin, destination, month)
    if not settings.TRAVELPAYOUTS_TOKEN:
        raise TravelpayoutsError("Не задан TRAVELPAYOUTS_TOKEN")

    try:
        response = requests.get(
            settings.TRAVELPAYOUTS_BASE_URL.rstrip("/") + "/v2/prices/month-matrix",
            params={
                "currency": "rub",
                "origin": origin,
                "destination": destination,
                "month": month.isoformat(),
                "limit": 31,
                "show_to_affiliates": "true",
                "one_way": "true",
            },
            headers={"X-Access-Token": settings.TRAVELPAYOUTS_TOKEN},
            timeout=settings.TRAVELPAYOUTS_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise TravelpayoutsError(f"{origin}→{destination} {month:%Y-%m}: {exc}") from exc

    if not payload.get("success"):
        raise TravelpayoutsError(f"{origin}→{destination} {month:%Y-%m}: {payload.get('error') or 'success=false'}")
    return _parse(payload.get("data") or [], month)


def _parse(rows, month):
    prices = {}
    direct_prices = {}
    for row in rows:
        day = parse_date(str(row.get("depart_date") or ""))
        price = row.get("value")
        if day is None or (day.year, day.month) != (month.year, month.month):
            continue
        if row.get("trip_class", ECONOMY) != ECONOMY or not price or price <= 0:
            continue
        # На одну дату приходит несколько строк (по числу пересадок) — берём самую дешёвую.
        if day not in prices or price < prices[day][0]:
            prices[day] = (int(price), _parse_found_at(row.get("found_at")))
        if row.get("number_of_changes") == 0:
            direct_prices[day] = min(int(price), direct_prices.get(day, int(price)))
    return {day: (price, found_at, direct_prices.get(day)) for day, (price, found_at) in prices.items()}


def _parse_found_at(value):
    parsed = parse_datetime(str(value or ""))
    if parsed is None:
        return timezone.now()
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed, datetime_timezone.utc)


def fetch_timed_month(origin, destination, month, direct_only=False):
    """Первое доступное ценовое предложение на каждый день с временем вылета."""
    origin_zone = reference.city_time_zone(origin)
    if settings.TRAVELPAYOUTS_MOCK:
        from . import mock

        coords = reference.coords_by_iata()
        if origin not in coords or destination not in coords:
            return {}
        km = reference.distance_km(coords[origin], coords[destination])
        minutes = round(km / 760 * 60 + 120)
        return {
            day: {"price": price, "departure_at": datetime.combine(day, time(9), origin_zone or datetime_timezone.utc),
                  "minutes": minutes, "transfers": 0}
            for day, (price, _, _) in mock.month_prices(origin, destination, month).items()
        }
    if not settings.TRAVELPAYOUTS_TOKEN:
        raise TravelpayoutsError("Не задан TRAVELPAYOUTS_TOKEN")
    try:
        response = requests.get(
            settings.TRAVELPAYOUTS_BASE_URL.rstrip("/") + "/aviasales/v3/prices_for_dates",
            params={
                "origin": origin, "destination": destination, "departure_at": month.strftime("%Y-%m"),
                "one_way": "true", "direct": str(direct_only).lower(), "currency": "rub", "limit": 31,
            },
            headers={"X-Access-Token": settings.TRAVELPAYOUTS_TOKEN},
            timeout=settings.TRAVELPAYOUTS_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not payload.get("success") or not isinstance(payload.get("data"), list):
            raise TravelpayoutsError("Travelpayouts не вернул предложения с расписанием")
    except (requests.RequestException, ValueError) as exc:
        raise TravelpayoutsError(f"Расписание {origin}→{destination} {month:%Y-%m} недоступно") from exc

    return _parse_timed_prices(payload["data"], month, origin_zone, direct_only)


def _parse_timed_prices(rows, month, origin_zone, direct_only):
    prices = {}
    for row in rows:
        try:
            departure = parse_datetime(row.get("departure_at") or "")
        except ValueError:
            continue
        price, minutes, transfers = row.get("price"), row.get("duration_to"), row.get("transfers")
        if departure is None or timezone.is_naive(departure) or not isinstance(price, int) or price <= 0:
            continue
        if not isinstance(minutes, int) or minutes <= 0 or (direct_only and transfers != 0):
            continue
        if origin_zone is not None:
            departure = departure.astimezone(origin_zone)
        day = departure.date()
        if day.replace(day=1) != month:
            continue
        if day not in prices or price < prices[day]["price"]:
            prices[day] = {"price": price, "departure_at": departure, "minutes": minutes, "transfers": transfers}
    return prices
