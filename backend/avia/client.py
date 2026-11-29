"""Клиент Travelpayouts Data API. Единица запроса — пара городов + месяц."""

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
import requests

ECONOMY = 0


class TravelpayoutsError(Exception):
    """API не ответил или ответил ошибкой. «Рейсов нет» — не ошибка, а пустой результат."""


def fetch_month(origin, destination, month):
    """Цены на каждый день месяца: {date: (price, found_at)}.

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
    return prices


def _parse_found_at(value):
    parsed = parse_datetime(str(value or ""))
    if parsed is None:
        return timezone.now()
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed, timezone.utc)
