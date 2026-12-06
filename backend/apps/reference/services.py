"""Сервисный слой `reference`. Другие приложения ходят в справочник только отсюда."""

from datetime import date
from functools import lru_cache
import json
import math
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlencode, urlsplit
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q

from .models import City, normalize_name

SUPPORTED_DEEPLINK_MODES = ("plane", "train", "bus")
CITY_CODE_PATTERN = r"\A(?:[A-Za-z]{3}|[А-Яа-яЁё]{3})\Z"
CITY_CODE_ERROR = "Ожидается код города из 3 букв."


def search_cities(query, limit=None):
    """Автодополнение: города, у которых название (или слово в названии) начинается
    с `query`, либо совпадает IATA-код, либо английское название начинается с `query`."""
    limit = limit or settings.CITY_SEARCH_LIMIT
    q = normalize_name(query or "")
    if not q:
        return []

    condition = (
        Q(name_search__startswith=q)
        | Q(name_search__contains=" " + q)
        | Q(name_search__contains="-" + q)
        | Q(name_en__istartswith=q)
    )
    code = (query or "").strip().upper()
    if len(code) == 3:
        condition |= Q(iata=code)

    return list(City.objects.filter(condition).order_by("-weight", "name")[:limit])


def distance_km(a, b):
    """Расстояние по дуге большого круга между точками (lat, lon), км."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    x = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(x))


def get_city(iata):
    return City.objects.filter(iata=iata.upper()).first()


def get_cities(iatas):
    """{IATA: City} для переданных кодов; неизвестные коды в результат не попадают."""
    codes = {c.upper() for c in iatas}
    return {c.iata: c for c in City.objects.filter(iata__in=codes)}


@lru_cache(maxsize=1)
def coords_by_iata():
    """{IATA: (lat, lon)} по всему справочнику. Кэшируется на процесс: справочник
    меняется только загрузкой фикстуры. Нужен имитации цен, которая считается в потоках."""
    return {iata: (lat, lon) for iata, lat, lon in City.objects.values_list("iata", "lat", "lon")}


@lru_cache(maxsize=1)
def _city_time_zones():
    path = Path(__file__).with_name("fixtures") / "city_time_zones.json"
    return json.loads(path.read_text(encoding="utf-8"))


def city_time_zone(iata):
    name = _city_time_zones().get(iata.upper())
    return ZoneInfo(name) if name else None


@lru_cache(maxsize=1)
def _airport_cities():
    path = Path(__file__).with_name("fixtures") / "airport_cities.json"
    return json.loads(path.read_text(encoding="utf-8"))


def airport_city(iata):
    return _airport_cities().get(iata, iata)


def build_deeplink(mode, origin, destination, day, *, ticket_path=None, settlement_codes=None):
    """Ссылка на покупку билета. `origin`/`destination` — IATA-коды, `day` — datetime.date."""
    if mode not in SUPPORTED_DEEPLINK_MODES:
        raise ValueError(f"mode={mode!r} не поддерживается")
    if mode == "plane":
        return _aviasales_url(origin, destination, day, ticket_path)
    return _rasp_url(mode, origin, destination, day, settlement_codes)


def _aviasales_url(origin, destination, day: date, ticket_path=None):
    # Формат поиска Aviasales: {ОТКУДА}{ДДММ}{КУДА}{пассажиры}, например MOW1206LED1
    path = f"/search/{origin.upper()}{day:%d%m}{destination.upper()}1"
    params = []
    if isinstance(ticket_path, str) and ticket_path.startswith("/search/"):
        ticket = urlsplit(ticket_path)
        if re.fullmatch(r"/search/[A-Z0-9]+", ticket.path):
            path = ticket.path
            params = parse_qsl(ticket.query, keep_blank_values=True)
    if settings.AVIASALES_MARKER:
        params = [(name, value) for name, value in params if name != "marker"]
        params.append(("marker", settings.AVIASALES_MARKER))
    query = "?" + urlencode(params) if params else ""
    return settings.AVIASALES_BASE_URL.rstrip("/") + path + query


def _rasp_url(mode, origin, destination, day: date, settlement_codes=None):
    cities = get_cities([origin, destination])
    names = [cities[c.upper()].name if c.upper() in cities else c.upper() for c in (origin, destination)]
    transport = {"train": "train", "bus": "bus"}[mode]
    params = {"fromName": names[0], "toName": names[1], "when": day.isoformat(), "transportType": transport}
    if settlement_codes:
        params["fromId"], params["toId"] = settlement_codes
    query = urlencode(params)
    return "https://rasp.yandex.ru/search/?" + query
