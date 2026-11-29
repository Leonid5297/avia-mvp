from django.test import TestCase, override_settings

from .models import City


class ReferenceApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        City.objects.create(name="Москва", name_en="Moscow", iata="MOW", country_code="RU", lat=55.75, lon=37.61, weight=2)
        City.objects.create(name="Мохаммедия", name_en="Mohammedia", iata="MHM", country_code="MA", lat=33.7, lon=-7.4)
        City.objects.create(name="Нижний Новгород", name_en="Nizhniy Novgorod", iata="GOJ", country_code="RU", lat=56.3, lon=44.0, weight=2)
        City.objects.create(name="Санкт-Петербург", name_en="Saint Petersburg", iata="LED", country_code="RU", lat=59.9, lon=30.3, weight=2)

    def search(self, q):
        resp = self.client.get("/api/cities/search", {"q": q})
        self.assertEqual(resp.status_code, 200)
        return [c["iata"] for c in resp.json()["results"]]

    def test_health(self):
        self.assertEqual(self.client.get("/api/health/").json(), {"status": "ok"})

    def test_search_is_case_insensitive_for_cyrillic(self):
        self.assertEqual(self.search("МОС"), ["MOW"])
        self.assertEqual(self.search("мос"), ["MOW"])

    def test_popular_cities_first(self):
        self.assertEqual(self.search("мо"), ["MOW", "MHM"])

    def test_search_by_second_word_and_after_hyphen(self):
        self.assertEqual(self.search("новг"), ["GOJ"])
        self.assertEqual(self.search("петерб"), ["LED"])

    def test_yo_matches_ye(self):
        City.objects.create(name="Орёл", iata="OEL", country_code="RU", lat=52.9, lon=36.0)
        self.assertEqual(self.search("орел"), ["OEL"])

    def test_search_by_iata_and_english_name(self):
        self.assertEqual(self.search("led"), ["LED"])
        self.assertEqual(self.search("moscow"), ["MOW"])

    def test_empty_query_returns_empty_list(self):
        self.assertEqual(self.search(""), [])

    def test_response_shape(self):
        city = self.client.get("/api/cities/search", {"q": "москва"}).json()["results"][0]
        self.assertEqual(set(city), {"name", "iata", "country_code", "lat", "lon"})

    @override_settings(AVIASALES_MARKER="")
    def test_deeplink_plane(self):
        resp = self.client.get("/api/deeplink", {"mode": "plane", "origin": "mow", "destination": "LED", "date": "2026-06-12"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"url": "https://www.aviasales.ru/search/MOW1206LED1"})

    @override_settings(AVIASALES_MARKER="12345")
    def test_deeplink_with_marker(self):
        resp = self.client.get("/api/deeplink", {"mode": "plane", "origin": "MOW", "destination": "LED", "date": "2026-06-12"})
        self.assertEqual(resp.json()["url"], "https://www.aviasales.ru/search/MOW1206LED1?marker=12345")

    def test_deeplink_train_goes_to_yandex_rasp(self):
        resp = self.client.get("/api/deeplink", {"mode": "train", "origin": "MOW", "destination": "LED", "date": "2026-06-12"})
        self.assertEqual(resp.status_code, 200)
        url = resp.json()["url"]
        self.assertTrue(url.startswith("https://rasp.yandex.ru/search/?"))
        self.assertIn("when=2026-06-12", url)
        self.assertIn("transportType=train", url)

    def test_deeplink_unknown_mode(self):
        resp = self.client.get("/api/deeplink", {"mode": "boat", "origin": "MOW", "destination": "LED", "date": "2026-06-12"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("mode", resp.json())

    def test_deeplink_validation(self):
        resp = self.client.get("/api/deeplink", {"mode": "plane", "origin": "MOW", "destination": "MOW", "date": "12.06.2026"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("date", resp.json())
