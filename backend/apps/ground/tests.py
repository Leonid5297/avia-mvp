from datetime import date
from time import monotonic
from unittest.mock import patch

from django.test import SimpleTestCase

from . import client


class ScheduleTests(SimpleTestCase):
    def test_schedule_keeps_stations_times_and_optional_yandex_price(self):
        day = date(2026, 12, 13)
        route = {
            "departure": "2026-12-13T23:45:00+05:00",
            "arrival": "2026-12-14T06:15:00+03:00",
            "from": {"title": "Вокзал отправления"},
            "to": {"title": "Вокзал прибытия"},
        }
        train = {**route, "thread": {"transport_type": "train", "number": "001А"}, "tickets_info": None}
        bus = {**route, "thread": {"transport_type": "bus"}, "tickets_info": {"places": [
            {"currency": "RUB", "price": {"whole": 1700, "cents": 0}},
            {"currency": "RUB", "price": {"whole": 1400, "cents": 50}},
        ]}}
        with patch.object(client, "_get", return_value={"segments": [train, bus]}):
            offers = client.search("c213", "c2", day, monotonic() + 1)

        self.assertEqual([offer["price"] for offer in offers], [None, 1400.5])
        self.assertEqual(offers[0]["minutes"], 510)
        self.assertEqual(offers[0]["schedule"]["number"], "001А")
        self.assertEqual(offers[0]["schedule"]["arrival_station"], "Вокзал прибытия")
        self.assertEqual(offers[0]["schedule"]["arrival_at"], route["arrival"])

    def test_provider_error_payload_is_not_an_empty_scheduled_day(self):
        with patch.object(client, "_get", return_value={"error": {"code": "forbidden"}}):
            self.assertIsNone(client.search("c213", "c2", date(2026, 12, 13), monotonic() + 1))
