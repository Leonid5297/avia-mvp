"""Клиент Travelpayouts Data API. Единица запроса — пара городов + месяц."""

from datetime import datetime, time, timedelta, timezone as datetime_timezone
from itertools import groupby
import re
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
import requests
from apps.reference import services as reference

ECONOMY = 0
TICKET_PREFIX = re.compile(r"[A-Z0-9]{2}(\d{10})(\d{10})\d+([A-Z]{6,})")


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


def fetch_timed_month(origin, destination, month, direct_only=False, *, all_offers=False):
    """Опубликованные предложения с данными каждого билета."""
    origin_zone = reference.city_time_zone(origin)
    destination_zone = reference.city_time_zone(destination)
    if settings.TRAVELPAYOUTS_MOCK:
        from . import mock

        coords = reference.coords_by_iata()
        if origin not in coords or destination not in coords:
            return {}
        km = reference.distance_km(coords[origin], coords[destination])
        minutes = round(km / 760 * 60 + 120)
        offers = {}
        for day, (price, _, _) in mock.month_prices(origin, destination, month).items():
            departure = datetime.combine(day, time(9), origin_zone or datetime_timezone.utc)
            arrival = _after_minutes(departure, minutes, destination_zone or datetime_timezone.utc)
            offer = _timed_offer(price, minutes, departure, arrival, 0, [])
            offers[day] = [offer] if all_offers else offer
        return offers
    if not settings.TRAVELPAYOUTS_TOKEN:
        raise TravelpayoutsError("Не задан TRAVELPAYOUTS_TOKEN")
    try:
        response = requests.get(
            settings.TRAVELPAYOUTS_BASE_URL.rstrip("/") + "/aviasales/v3/prices_for_dates",
            params={
                "origin": origin, "destination": destination, "departure_at": month.strftime("%Y-%m"),
                "one_way": "true", "direct": str(direct_only).lower(), "currency": "rub",
                "unique": "false", "limit": 1000 if all_offers else 31,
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

    return _parse_timed_prices(payload["data"], month, origin_zone, destination_zone, direct_only,
                               all_offers=all_offers)


def _parse_timed_prices(rows, month, origin_zone, destination_zone, direct_only, *, all_offers=False):
    prices = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            departure = parse_datetime(str(row.get("departure_at") or ""))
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
        if not all_offers and day in prices and price >= prices[day]["price"]:
            continue
        ticket_path = row.get("link")
        arrival, connections = _ticket_schedule(row, departure, destination_zone)
        if arrival is None and transfers == 0 and destination_zone is not None:
            arrival = _after_minutes(departure, minutes, destination_zone)
        if arrival is not None:
            minutes = round((arrival.timestamp() - departure.timestamp()) / 60)
        offer = _timed_offer(
            price, minutes, departure, arrival, transfers, connections, ticket_path,
            origin_airport=row.get("origin_airport"), destination_airport=row.get("destination_airport"),
        )
        if all_offers:
            prices.setdefault(day, []).append(offer)
        else:
            prices[day] = offer
    return prices


def _after_minutes(departure, minutes, zone):
    return (departure.astimezone(datetime_timezone.utc) + timedelta(minutes=minutes)).astimezone(zone)


def _timed_offer(price, minutes, departure, arrival, transfers, connections, ticket_path=None,
                 *, origin_airport=None, destination_airport=None):
    return {
        "price": price, "minutes": minutes, "ticket_path": ticket_path,
        "flight": {
            "departure_at": departure.isoformat(),
            "arrival_at": arrival.isoformat() if arrival else None,
            "transfers": transfers if type(transfers) is int and transfers >= 0 else None,
            "connections": connections,
            "origin_airport": origin_airport,
            "destination_airport": destination_airport,
        },
    }


def _ticket_schedule(row, departure, destination_zone):
    """Используем данные ссылки только при совпадении с полями предложения."""
    link = row.get("link")
    if destination_zone is None or not isinstance(link, str) or not link.startswith("/search/"):
        return None, []
    token = parse_qs(urlsplit(link).query).get("t", [""])[0].split("_", 1)[0]
    match = TICKET_PREFIX.fullmatch(token)
    if match is None:
        return None, []
    departure_stamp, arrival_stamp = (datetime.fromtimestamp(int(value), datetime_timezone.utc) for value in match.groups()[:2])
    airport_text = match[3]
    if len(airport_text) % 3 or airport_text[:3] != row.get("origin_airport") or airport_text[-3:] != row.get("destination_airport"):
        return None, []

    # Метки в ссылках Aviasales могут кодировать местные часы как UTC.
    if departure_stamp.replace(tzinfo=None) == departure.replace(tzinfo=None):
        arrival = arrival_stamp.replace(tzinfo=destination_zone)
    elif departure_stamp == departure:
        arrival = arrival_stamp.astimezone(destination_zone)
    else:
        return None, []
    minutes = round((arrival.timestamp() - departure.timestamp()) / 60)
    if minutes < row["duration_to"] or (row.get("transfers") == 0 and minutes != row["duration_to"]):
        return None, []

    airports = [airport_text[i:i + 3] for i in range(3, len(airport_text) - 3, 3)]
    connections = [{"city_code": city, "airports": list(dict.fromkeys(codes))}
                   for city, codes in groupby(airports, key=reference.airport_city)]
    if len(connections) != row.get("transfers"):
        connections = []
    return arrival, connections
