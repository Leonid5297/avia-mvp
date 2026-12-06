from datetime import date, datetime, timedelta, timezone as datetime_timezone
import json
from pathlib import Path
import threading
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
import redis
import requests

from . import client, locks, services
from .client import TravelpayoutsError
from .models import FetchLog, PriceCache
from .tasks import refresh_month_task

# Собрано вручную по документации: токена ещё нет. Заменить реальным ответом (шаг 2.1).
SAMPLE = json.loads((Path(__file__).parent / "testdata" / "month_matrix_mow_led.json").read_text(encoding="utf-8"))

DEC = date(2026, 12, 1)
FOUND = timezone.now()


class FakeRedis:
    def __init__(self):
        self.keys = set()

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys.add(key)
        return True

    def delete(self, key):
        self.keys.discard(key)


@override_settings(TRAVELPAYOUTS_TOKEN="test-token", TRAVELPAYOUTS_MOCK=False)
class ClientTests(SimpleTestCase):
    def fetch(self, payload=None, status=200, json_error=False):
        response = Mock(status_code=status)
        response.json.side_effect = ValueError("not json") if json_error else None
        response.json.return_value = payload
        if status >= 400:
            response.raise_for_status.side_effect = requests.HTTPError(str(status))
        with patch("apps.avia.client.requests.get", return_value=response) as get:
            self.get = get
            return client.fetch_month("MOW", "LED", DEC)

    def test_takes_cheapest_economy_price_of_the_month(self):
        prices = self.fetch(SAMPLE)
        self.assertEqual({d: p for d, (p, _, _) in prices.items()}, {date(2026, 12, 5): 3100, date(2026, 12, 6): 4200})

    def test_direct_price_requires_zero_connections(self):
        prices = self.fetch(SAMPLE)
        self.assertEqual(prices[date(2026, 12, 5)][2], 3900)
        self.assertIsNone(self.fetch({"success": True, "data": [
            {"depart_date": "2026-12-31", "value": 5000, "number_of_changes": 1},
        ]})[date(2026, 12, 31)][2])

    def test_token_goes_in_header_not_in_url(self):
        self.fetch(SAMPLE)
        kwargs = self.get.call_args.kwargs
        self.assertEqual(kwargs["headers"], {"X-Access-Token": "test-token"})
        self.assertNotIn("token", kwargs["params"])

    def test_request_includes_day_31(self):
        self.fetch(SAMPLE)
        self.assertEqual(self.get.call_args.kwargs["params"]["limit"], 31)

    def test_timed_ticket_uses_endpoint_times_and_combines_airports_in_one_city(self):
        dep = int(datetime(2026, 12, 21, 21, 25, tzinfo=datetime_timezone.utc).timestamp())
        arr = int(datetime(2026, 12, 23, 11, 45, tzinfo=datetime_timezone.utc).timestamp())
        row = {
            "departure_at": "2026-12-21T21:25:00+03:00", "duration_to": 415,
            "price": 14293, "transfers": 2, "origin_airport": "KZN", "destination_airport": "TOF",
            "link": f"/search/KZN2112TOF1?t=SU{dep}{arr}0000000KZNSVODMEOVBTOF_test",
        }
        offers = client._parse_timed_prices([row], DEC, ZoneInfo("Europe/Moscow"), ZoneInfo("Asia/Tomsk"), False)
        offer = offers[date(2026, 12, 21)]
        self.assertEqual(offer["price"], 14293)
        self.assertEqual(offer["minutes"], 2060)
        self.assertEqual(offer["flight"]["arrival_at"], "2026-12-23T11:45:00+07:00")
        self.assertEqual(offer["flight"]["origin_airport"], "KZN")
        self.assertEqual(offer["flight"]["destination_airport"], "TOF")
        self.assertEqual(offer["flight"]["connections"], [
            {"city_code": "MOW", "airports": ["SVO", "DME"]},
            {"city_code": "OVB", "airports": ["OVB"]},
        ])

    def test_segment_duration_alone_is_sufficient_only_for_a_direct_flight(self):
        row = {"departure_at": "2026-12-21T22:45:00+03:00", "duration_to": 260, "price": 5000}
        zones = (ZoneInfo("Europe/Moscow"), ZoneInfo("Asia/Tomsk"))
        for transfers, expected in ((0, "2026-12-22T07:05:00+07:00"), (1, None)):
            with self.subTest(transfers=transfers):
                result = client._parse_timed_prices([{**row, "transfers": transfers}], DEC, *zones, False)
                self.assertEqual(result[date(2026, 12, 21)]["flight"]["arrival_at"], expected)

    def test_found_at_without_offset_is_utc(self):
        prices = self.fetch({"success": True, "data": [
            {"depart_date": "2026-12-31", "value": 5000, "found_at": "2026-11-30T12:30:00"}
        ]})
        self.assertEqual(prices[date(2026, 12, 31)][1], datetime(2026, 11, 30, 12, 30, tzinfo=datetime_timezone.utc))

    def test_no_flights_is_empty_result(self):
        self.assertEqual(self.fetch({"success": True, "data": []}), {})

    def test_errors(self):
        for kwargs in ({"status": 500}, {"status": 429}, {"json_error": True}, {"payload": {"success": False}}):
            with self.subTest(kwargs), self.assertRaises(TravelpayoutsError):
                self.fetch(**kwargs)

    @override_settings(TRAVELPAYOUTS_TOKEN="", TRAVELPAYOUTS_MOCK=False)
    def test_missing_token(self):
        with self.assertRaisesMessage(TravelpayoutsError, "TRAVELPAYOUTS_TOKEN"):
            client.fetch_month("MOW", "LED", DEC)


class AviaTestCase(TestCase):
    def setUp(self):
        for target, value in (
            ("apps.avia.locks.get_redis", Mock(return_value=FakeRedis())),
            ("apps.avia.services.timezone.localdate", Mock(return_value=date(2026, 10, 31))),
            ("apps.avia.tasks.refresh_month_task.apply_async", Mock()),
            ("apps.avia.client.fetch_month", Mock(return_value={date(2026, 12, 5): (3100, FOUND, 3900)})),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fetch = client.fetch_month
        self.enqueue = refresh_month_task.apply_async

    def log(self, origin="MOW", destination="LED", month=DEC, age_hours=1, includes_direct_data=True):
        fetched_at = timezone.now() - timedelta(hours=age_hours)
        FetchLog.objects.create(
            origin=origin, destination=destination, month=month, fetched_at=fetched_at,
            includes_direct_data=includes_direct_data,
        )

    def price(self, origin="MOW", destination="LED", day=date(2026, 12, 5), value=5000):
        PriceCache.objects.create(origin=origin, destination=destination, date=day, price=value, found_at=FOUND)

    def matrix(self, day=date(2026, 12, 5), **filters):
        return services.get_matrix(["MOW", "LED"], [day], **filters)


class GetMatrixTests(AviaTestCase):
    def fresh_both_ways(self):
        self.log()
        self.log("LED", "MOW")

    def test_fresh_data_does_not_touch_api(self):
        self.fresh_both_ways()
        self.price()
        result = self.matrix()
        self.assertEqual(result, {("MOW", "LED", date(2026, 12, 5)): 5000, ("LED", "MOW", date(2026, 12, 5)): None})
        self.fetch.assert_not_called()
        self.enqueue.assert_not_called()

    def test_requested_with_no_flights_is_not_requested_again(self):
        self.fresh_both_ways()
        self.assertIsNone(self.matrix()[("MOW", "LED", date(2026, 12, 5))])
        self.fetch.assert_not_called()

    def test_direct_query_fetches_legacy_month_and_reads_direct_price(self):
        self.log(includes_direct_data=False)
        self.log("LED", "MOW")
        self.price(value=3100)
        key = ("MOW", "LED", date(2026, 12, 5))
        self.assertEqual(self.matrix(direct_only=True)[key], 3900)
        self.assertEqual(self.matrix()[key], 3100)
        self.assertIsNone(self.matrix(direct_only=True, day=date(2026, 12, 6))[(*key[:2], date(2026, 12, 6))])
        self.fetch.assert_called_once_with("MOW", "LED", DEC)

    def test_stale_is_returned_and_refreshed_in_background(self):
        self.log(age_hours=25)
        self.log("LED", "MOW")
        self.price()
        self.assertEqual(self.matrix()[("MOW", "LED", date(2026, 12, 5))], 5000)
        self.fetch.assert_not_called()
        self.enqueue.assert_called_once()
        self.assertEqual(self.enqueue.call_args.args[0], ("MOW", "LED", "2026-12-01"))

    def test_stale_is_enqueued_once(self):
        self.log(age_hours=25)
        self.log("LED", "MOW")
        self.matrix()
        self.matrix()
        self.enqueue.assert_called_once()

    def test_missing_is_fetched_online_and_cached(self):
        result = self.matrix()
        self.assertEqual(result[("MOW", "LED", date(2026, 12, 5))], 3100)
        self.assertEqual(self.fetch.call_count, 2)
        self.fetch.reset_mock()
        self.matrix()
        self.fetch.assert_not_called()

    def test_failed_online_gives_none_retries_in_background_and_logs_nothing(self):
        self.fetch.side_effect = TravelpayoutsError("boom")
        self.assertEqual(set(self.matrix().values()), {None})
        self.assertEqual(self.enqueue.call_count, 2)
        self.assertFalse(FetchLog.objects.exists())

    @override_settings(AVIA_ONLINE_TIMEOUT=0.05)
    def test_online_timeout_does_not_block_request(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.fetch.side_effect = lambda *args: release.wait(5) and {}
        self.assertEqual(set(self.matrix().values()), {None})
        self.assertEqual(self.enqueue.call_count, 2)

    def test_pair_locked_by_someone_else_is_not_fetched(self):
        locks.acquire("avia:lock:MOW:LED:2026-12", 60)
        self.matrix()
        self.assertEqual([c.args[:2] for c in self.fetch.call_args_list], [("LED", "MOW")])

    def test_broker_failure_does_not_break_result(self):
        self.log(age_hours=25)
        self.log("LED", "MOW")
        self.price()
        self.enqueue.side_effect = ConnectionError("no broker")
        self.assertEqual(self.matrix()[("MOW", "LED", date(2026, 12, 5))], 5000)

    def test_redis_outage_is_tried_once_and_result_still_returned(self):
        self.addCleanup(setattr, locks, "_down_until", 0.0)
        broken = Mock()
        broken.set.side_effect = redis.ConnectionError("down")
        locks.get_redis.return_value = broken
        result = services.get_matrix(["MOW", "LED", "AER"], [date(2026, 12, 5)])
        self.assertEqual(result[("MOW", "LED", date(2026, 12, 5))], 3100)
        self.assertEqual(broken.set.call_count, 1)
        self.assertEqual(self.fetch.call_count, 6)

    def test_past_date_is_none_without_requests(self):
        self.assertEqual(set(self.matrix(date(2026, 10, 1)).values()), {None})
        self.fetch.assert_not_called()

    def test_every_pair_and_date_is_in_result(self):
        days = [date(2026, 12, 5), date(2027, 1, 2)]
        self.fetch.side_effect = lambda origin, destination, month: {month: (3100, FOUND, 3900)}
        result = services.get_matrix(["mow", "LED", "AER"], days)
        self.assertEqual(len(result), 6 * 2)
        self.assertEqual(self.fetch.call_count, 6 * 2)  # пара + месяц

    def test_single_city_returns_empty_matrix(self):
        self.assertEqual(services.get_matrix(["MOW"], [date(2026, 12, 5)]), {})


class RefreshTests(AviaTestCase):
    def test_refresh_replaces_month_and_keeps_other_months(self):
        self.price(day=date(2026, 12, 20))
        self.price(day=date(2027, 1, 1))
        self.assertEqual(services.refresh_month("mow", "led", DEC), "updated")
        days = set(PriceCache.objects.values_list("date", flat=True))
        self.assertEqual(days, {date(2026, 12, 5), date(2027, 1, 1)})
        self.assertTrue(FetchLog.objects.filter(origin="MOW", destination="LED", month=DEC).exists())

    def test_refresh_failure_keeps_old_prices_and_releases_lock(self):
        self.price()
        self.fetch.side_effect = TravelpayoutsError("boom")
        with self.assertRaises(TravelpayoutsError):
            services.refresh_month("MOW", "LED", DEC)
        self.assertEqual(PriceCache.objects.count(), 1)
        self.assertTrue(locks.acquire("avia:lock:MOW:LED:2026-12", 60))

    def test_refresh_skips_fresh_unless_forced(self):
        self.log()
        self.assertEqual(services.refresh_month("MOW", "LED", DEC), "fresh")
        self.fetch.assert_not_called()
        self.assertEqual(services.refresh_month("MOW", "LED", DEC, force=True), "updated")

    def test_refresh_skips_locked(self):
        locks.acquire("avia:lock:MOW:LED:2026-12", 60)
        self.assertEqual(services.refresh_month("MOW", "LED", DEC), "locked")
        self.fetch.assert_not_called()

    @override_settings(AVIA_POPULAR_CITIES=["MOW", "LED"], AVIA_WARM_MONTHS=2)
    def test_warm_enqueues_only_missing_and_stale(self):
        self.log(month=date(2026, 10, 1), age_hours=25)
        self.log(month=date(2026, 11, 1))
        self.assertEqual(services.warm_popular(), 3)  # всего 4, одна свежая
        self.fetch.assert_not_called()

    @override_settings(AVIA_POPULAR_CITIES=["MOW", "LED"], AVIA_WARM_MONTHS=4)
    def test_warm_crosses_year_boundary(self):
        services.warm_popular()
        months = {c.args[0][2] for c in self.enqueue.call_args_list}
        self.assertEqual(months, {"2026-10-01", "2026-11-01", "2026-12-01", "2027-01-01"})

    def test_delete_past(self):
        self.price(day=date(2026, 10, 30))
        self.price(day=date(2026, 10, 31))
        self.log(month=date(2026, 9, 1))
        self.log(month=date(2026, 10, 1))
        services.delete_past()
        self.assertEqual(list(PriceCache.objects.values_list("date", flat=True)), [date(2026, 10, 31)])
        self.assertEqual(list(FetchLog.objects.values_list("month", flat=True)), [date(2026, 10, 1)])

    def test_fetch_avia_command(self):
        call_command("fetch_avia", "MOW", "LED", "2026-12", verbosity=0, stdout=Mock())
        call_command("fetch_avia", "MOW", "LED", "2026-12", verbosity=0, stdout=Mock())
        self.fetch.assert_called_once_with("MOW", "LED", DEC)

    def test_fetch_avia_command_reports_api_error(self):
        self.fetch.side_effect = TravelpayoutsError("boom")
        with self.assertRaisesMessage(CommandError, "boom"):
            call_command("fetch_avia", "MOW", "LED", "2026-12", stdout=Mock())
