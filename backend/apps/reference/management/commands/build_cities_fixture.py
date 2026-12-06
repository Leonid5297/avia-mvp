import json
import urllib.request
from pathlib import Path

from django.core.management.base import BaseCommand

from apps.reference.models import normalize_name

SOURCE_URL = "https://api.travelpayouts.com/data/ru/cities.json"
AIRPORTS_URL = "https://api.travelpayouts.com/data/ru/airports.json"
FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "cities.json"
TIME_ZONES_PATH = FIXTURE_PATH.with_name("city_time_zones.json")
AIRPORT_CITIES_PATH = FIXTURE_PATH.with_name("airport_cities.json")

# В справочник попадают только российские города.
# У Travelpayouts Крым идёт под нестандартным кодом страны KX.
RUSSIAN_COUNTRY_CODES = {"RU", "KX"}

# Города из фронтенда (flights.js) — показываются в подсказках первыми.
POPULAR = {
    "Москва", "Санкт-Петербург", "Казань", "Екатеринбург", "Новосибирск", "Сочи",
    "Калининград", "Красноярск", "Иркутск", "Владивосток", "Мурманск", "Уфа",
    "Самара", "Нижний Новгород", "Пермь", "Челябинск", "Ростов-на-Дону", "Краснодар",
    "Тюмень", "Омск", "Архангельск", "Якутск", "Хабаровск", "Улан-Удэ",
    "Петропавловск-Камчатский", "Махачкала", "Волгоград", "Воронеж", "Саратов",
    "Барнаул", "Кемерово", "Симферополь", "Псков", "Сыктывкар",
}


class Command(BaseCommand):
    help = "Скачивает справочник городов Travelpayouts и собирает apps/reference/fixtures/cities.json"

    def handle(self, *args, **options):
        with urllib.request.urlopen(SOURCE_URL, timeout=60) as resp:
            cities = json.load(resp)
        with urllib.request.urlopen(AIRPORTS_URL, timeout=60) as resp:
            airports = json.load(resp)

        rows, seen = [], set()
        for c in cities:
            code, name, coords = c.get("code"), c.get("name"), c.get("coordinates") or {}
            if not (code and name and c.get("has_flightable_airport")):
                continue
            if code in seen or coords.get("lat") is None or coords.get("lon") is None:
                continue
            seen.add(code)

            country = c.get("country_code") or ""
            if country not in RUSSIAN_COUNTRY_CODES:
                continue
            weight = 2 if name in POPULAR else 1
            rows.append({
                "model": "reference.city",
                "fields": {
                    "name": name,
                    "name_en": (c.get("name_translations") or {}).get("en", ""),
                    "name_search": normalize_name(name),
                    "iata": code,
                    "country_code": country,
                    "lat": coords["lat"],
                    "lon": coords["lon"],
                    "weight": weight,
                },
            })

        rows.sort(key=lambda r: r["fields"]["iata"])
        for pk, row in enumerate(rows, start=1):
            row["pk"] = pk  # стабильные id 1..N независимо от состояния базы
        FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE_PATH.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        time_zones = {c["code"]: c["time_zone"] for c in cities if c.get("code") and c.get("time_zone")}
        fixture_zones = {
            row["fields"]["iata"]: time_zones[row["fields"]["iata"]]
            for row in rows if row["fields"]["iata"] in time_zones
        }
        TIME_ZONES_PATH.write_text(
            json.dumps(fixture_zones, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
        )
        city_codes = {row["fields"]["iata"] for row in rows}
        airport_cities = {
            airport["code"]: airport["city_code"] for airport in airports
            if airport.get("iata_type") == "airport" and airport.get("code")
            and airport.get("city_code") in city_codes and airport["code"] != airport["city_code"]
        }
        AIRPORT_CITIES_PATH.write_text(
            json.dumps(airport_cities, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
        )

        missing = POPULAR - {r["fields"]["name"] for r in rows if r["fields"]["weight"] == 2}
        self.stdout.write(self.style.SUCCESS(f"Записано городов: {len(rows)} -> {FIXTURE_PATH}"))
        if missing:
            self.stdout.write(self.style.WARNING(f"Не найдены популярные города: {sorted(missing)}"))
