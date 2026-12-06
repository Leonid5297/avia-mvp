"""Подбор прямых поездов и автобусов из Яндекс Расписаний."""

import logging
import re
from datetime import datetime
from time import monotonic

import requests
from django.conf import settings


BASE_URL = "https://api.rasp.yandex-net.ru/v3.0"
MODES = ("train", "bus")
logger = logging.getLogger(__name__)


def _get(endpoint, deadline, **params):
    remaining = deadline - monotonic()
    if remaining <= 0:
        return None
    try:
        response = requests.get(
            f"{BASE_URL}/{endpoint}/", params=params,
            headers={"Authorization": settings.YANDEX_RASP_API_KEY},
            timeout=min(4, remaining),
        )
        response.raise_for_status()
        data = response.json()
    except requests.HTTPError as error:
        logger.warning("Яндекс Расписания: %s вернул HTTP %s", endpoint, error.response.status_code)
        return None
    except (requests.RequestException, ValueError) as error:
        logger.warning("Яндекс Расписания: %s недоступен (%s)", endpoint, type(error).__name__)
        return None
    return data if isinstance(data, dict) else None


def settlement(city, deadline):
    data = _get("nearest_settlement", deadline, lat=city.lat, lng=city.lon, distance=15)
    if data is None:
        return None
    code = data.get("code") or ""
    names = {data.get(field, "").lower().replace("ё", "е")
             for field in ("title", "short_title", "popular_title") if data.get(field)}
    return code if re.fullmatch(r"c[0-9]+", code) and city.name_search in names else ""


def _offer(segment, day):
    thread = segment.get("thread") or {}
    mode = thread.get("transport_type")
    if mode not in MODES or segment.get("has_transfers"):
        return None
    try:
        departure = datetime.fromisoformat(segment["departure"])
        arrival = datetime.fromisoformat(segment["arrival"])
        minutes = round((arrival - departure).total_seconds() / 60)
    except (KeyError, TypeError, ValueError):
        return None
    if departure.date() != day or not departure.tzinfo or not arrival.tzinfo or minutes <= 0:
        return None

    prices = []
    for seat in (segment.get("tickets_info") or {}).get("places") or []:
        if seat.get("currency") != "RUB":
            continue
        tariff = seat.get("price") or {}
        whole, cents = tariff.get("whole"), tariff.get("cents", 0)
        if isinstance(whole, int) and isinstance(cents, int) and whole >= 0 and 0 <= cents < 100:
            prices.append(whole + cents / 100 if cents else whole)
    return {
        "mode": mode, "price": min(prices, default=None), "minutes": minutes,
        "schedule": {
            "departure_at": departure.isoformat(),
            "arrival_at": arrival.isoformat(),
            "number": thread.get("number"),
            "departure_station": (segment.get("from") or {}).get("title"),
            "arrival_station": (segment.get("to") or {}).get("title"),
        },
    }


def search(origin, destination, day, deadline):
    offers = []
    offset = 0
    while True:
        data = _get(
            "search", deadline, **{"from": origin, "to": destination}, date=day.isoformat(),
            transport_types=",".join(MODES), limit=100, offset=offset,
        )
        if data is None:
            return None
        segments = data.get("segments")
        if not isinstance(segments, list):
            return None
        for segment in segments:
            offer = _offer(segment, day)
            if offer:
                offers.append(offer)
        offset += len(segments)
        if not segments or offset >= (data.get("pagination") or {}).get("total", offset):
            return offers
