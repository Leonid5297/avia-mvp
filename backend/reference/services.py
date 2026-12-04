"""Сервисный слой `reference`. Другие приложения ходят в справочник только отсюда."""

from datetime import date
from functools import lru_cache
import json
import math
from pathlib import Path
from urllib.parse import urlencode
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


def build_deeplink(mode, origin, destination, day):
    """Ссылка на покупку билета. `origin`/`destination` — IATA-коды, `day` — datetime.date."""
    if mode not in SUPPORTED_DEEPLINK_MODES:
        raise ValueError(f"mode={mode!r} не поддерживается")
    if mode == "plane":
        return _aviasales_url(origin, destination, day)
    return _rasp_url(mode, origin, destination, day)


def _aviasales_url(origin, destination, day: date):
    # Формат поиска Aviasales: {ОТКУДА}{ДДММ}{КУДА}{пассажиры}, например MOW1206LED1
    path = f"/search/{origin.upper()}{day:%d%m}{destination.upper()}1"
    url = settings.AVIASALES_BASE_URL.rstrip("/") + path
    if settings.AVIASALES_MARKER:
        url += f"?marker={settings.AVIASALES_MARKER}"
    return url


def _rasp_url(mode, origin, destination, day: date):
    # Поиск на Яндекс.Расписаниях по названиям городов.
    # TODO(шаг 4.7): формат URL проверить по живому сайту, когда появится yandex_code.
    cities = get_cities([origin, destination])
    names = [cities[c.upper()].name if c.upper() in cities else c.upper() for c in (origin, destination)]
    transport = {"train": "train", "bus": "bus"}[mode]
    query = urlencode({"fromName": names[0], "toName": names[1], "when": day.isoformat(), "transportType": transport})
    return "https://rasp.yandex.ru/search/?" + query
