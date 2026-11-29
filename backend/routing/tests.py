from datetime import timedelta
import random
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from reference.models import City

from . import services, solver


class SolverTests(SimpleTestCase):
    def random_weight(self, seed, with_gaps=False):
        rng = random.Random(seed)
        table = {}

        def weight(u, v, mask):
            key = (u, v, mask)
            if key not in table:
                table[key] = None if with_gaps and rng.random() < 0.25 else rng.randint(100, 9000)
            return table[key]

        return weight

    def test_matches_brute_force(self):
        for n in range(0, 7):
            for seed in range(8):
                weight = self.random_weight(seed * 31 + n)
                self.assertEqual(solver.solve(n, weight)[0], solver.brute_force(n, weight)[0], (n, seed))

    def test_matches_brute_force_with_missing_edges(self):
        for n in range(1, 7):
            for seed in range(12):
                weight = self.random_weight(seed * 17 + n, with_gaps=True)
                expected, got = solver.brute_force(n, weight), solver.solve(n, weight)
                self.assertEqual(None if got is None else got[0], None if expected is None else expected[0], (n, seed))

    def test_returned_order_has_returned_weight(self):
        weight = self.random_weight(3)
        total, order = solver.solve(5, weight)
        self.assertEqual(sorted(order), [0, 1, 2, 3, 4])
        self.assertEqual(solver.path_weight(order, 5, weight), total)

    def test_no_stops_is_single_leg(self):
        self.assertEqual(solver.solve(0, lambda u, v, mask: 500), (500, []))
        self.assertIsNone(solver.solve(0, lambda u, v, mask: None))

    def test_mask_is_set_of_visited_stops_including_departure_stop(self):
        seen = []

        def weight(u, v, mask):
            seen.append((u, v, mask))
            return 1

        solver.solve(2, weight)
        self.assertIn((solver.START, 0, 0), seen)
        self.assertIn((0, 1, 0b01), seen)
        self.assertIn((1, 2, 0b11), seen)


# Цена полёта — расстояние между «позициями» городов на оси.
POSITIONS = {"AAA": 0, "BBB": 1, "CCC": 5, "DDD": 2, "EEE": 9}


def fake_matrix(cities, dates):
    return {
        (a, b, d): 1000 + abs(POSITIONS[a] - POSITIONS[b]) * 1000
        for a in cities for b in cities if a != b for d in dates
    }


def create_cities():
    for i, code in enumerate(POSITIONS):
        City.objects.create(name=f"Город {code}", iata=code, country_code="RU", lat=50 + i, lon=30 + i * 3)


@override_settings(GROUND_MOCK=False, ROUTING_DATE_FLEX_DAYS=1)
class CalculateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_cities()

    def setUp(self):
        self.start = timezone.localdate() + timedelta(days=10)

    def calc(self, stops, matrix=fake_matrix, **kwargs):
        origin = kwargs.pop("origin", "AAA")
        destination = kwargs.pop("destination", "EEE")
        with patch("routing.services.avia.get_matrix", side_effect=matrix) as get_matrix:
            self.get_matrix = get_matrix
            return services.calculate(origin, destination, [{"city": c, "days": 2} for c in stops], self.start, **kwargs)

    def test_optimal_is_cheaper_than_yours(self):
        result = self.calc(["CCC", "BBB", "DDD"], hour_cost=0)
        self.assertEqual([c["iata"] for c in result["optimal"]["order"]], ["AAA", "BBB", "DDD", "CCC", "EEE"])
        self.assertLess(result["optimal"]["total_price"], result["your"]["total_price"])
        self.assertEqual(result["saving"]["price"], result["your"]["total_price"] - result["optimal"]["total_price"])
        self.assertFalse(result["same_order"])

    def test_already_optimal_order_is_kept(self):
        result = self.calc(["BBB", "DDD", "CCC"], hour_cost=0)
        self.assertTrue(result["same_order"])
        self.assertEqual(result["saving"]["price"], 0)

    def test_prices_requested_once_for_all_dates(self):
        self.calc(["BBB", "CCC"])
        self.assertEqual(self.get_matrix.call_count, 1)
        cities, dates = self.get_matrix.call_args.args
        self.assertEqual(set(cities), {"AAA", "BBB", "CCC", "EEE"})
        # дни пребывания накапливаются: вылет с 1-го участка в start, с последнего — через 4 дня
        self.assertIn(self.start, dates)
        self.assertIn(self.start + timedelta(days=4), dates)

    def test_leg_dates_accumulate_stays(self):
        result = self.calc(["BBB", "CCC"], hour_cost=0)
        self.assertEqual(
            [leg["date"] for leg in result["your"]["legs"]],
            [(self.start + timedelta(days=d)).isoformat() for d in (0, 2, 4)],
        )

    def test_leg_shape(self):
        leg = self.calc(["BBB"])["your"]["legs"][0]
        self.assertEqual(
            set(leg),
            {"from", "from_name", "to", "to_name", "date", "km", "mode", "price", "minutes", "approx", "alternatives", "deeplink"},
        )
        self.assertEqual(leg["mode"], "plane")
        self.assertTrue(leg["deeplink"].startswith("https://www.aviasales.ru/search/AAA"))

    def test_missing_leg_makes_your_route_incomplete(self):
        def matrix(cities, dates):
            data = fake_matrix(cities, dates)
            return {k: (None if k[:2] == ("BBB", "CCC") else v) for k, v in data.items()}

        result = self.calc(["BBB", "CCC"], matrix=matrix)
        self.assertFalse(result["your"]["complete"])
        self.assertEqual(result["your"]["missing_legs"], [1])
        self.assertIsNone(result["your"]["legs"][1]["price"])
        # оптимальный порядок обходит дыру: CCC → BBB
        self.assertTrue(result["optimal"]["complete"])
        self.assertIsNone(result["saving"])

    def test_no_route_at_all(self):
        result = self.calc(["BBB"], matrix=lambda cities, dates: {})
        self.assertIsNone(result["optimal"])
        self.assertFalse(result["your"]["complete"])

    def test_nearby_date_used_when_exact_day_has_no_price(self):
        def matrix(cities, dates):
            data = fake_matrix(cities, dates)
            return {k: (None if k[2] == self.start else v) for k, v in data.items()}

        leg = self.calc(["BBB"], matrix=matrix)["your"]["legs"][0]
        self.assertIsNotNone(leg["price"])
        self.assertTrue(leg["approx"])

    @override_settings(GROUND_MOCK=True)
    def test_ground_option_wins_when_better_by_score(self):
        options = [{"mode": "train", "price": 500, "minutes": 300}]
        with patch("routing.services.ground.get_options", return_value=options):
            result = self.calc(["BBB"])
        leg = result["your"]["legs"][0]
        self.assertEqual(leg["mode"], "train")
        self.assertEqual(leg["alternatives"][0]["mode"], "plane")
        self.assertTrue(leg["deeplink"].startswith("https://rasp.yandex.ru/"))

    def test_hour_cost_shifts_choice_to_faster_variant(self):
        options = [{"mode": "bus", "price": 100, "minutes": 1200}]
        with patch("routing.services.ground.get_options", return_value=options):
            cheap = self.calc(["BBB"], hour_cost=0)["your"]["legs"][0]["mode"]
            fast = self.calc(["BBB"], hour_cost=1000)["your"]["legs"][0]["mode"]
        self.assertEqual((cheap, fast), ("bus", "plane"))

    def test_validation(self):
        cases = [(["BBB", "BBB"], {}), (["AAA"], {}), (["ZZZ"], {}), ([], {"destination": "AAA"})]
        for stops, kwargs in cases:
            with self.assertRaises(services.RouteInputError, msg=(stops, kwargs)):
                self.calc(stops, **kwargs)

    @override_settings(ROUTING_MAX_STOPS=2)
    def test_too_many_stops(self):
        with self.assertRaises(services.RouteInputError):
            self.calc(["BBB", "CCC", "DDD"])

    def test_past_start_date(self):
        self.start = timezone.localdate() - timedelta(days=1)
        with self.assertRaises(services.RouteInputError):
            self.calc(["BBB"])

    def test_round_trip(self):
        result = self.calc(["BBB", "CCC"], destination="AAA", hour_cost=0)
        order = result["optimal"]["order"]
        self.assertEqual(order[0]["iata"], order[-1]["iata"])


@override_settings(GROUND_MOCK=False)
class CalculateApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_cities()

    def post(self, body):
        return self.client.post("/api/calculate-route/", body, content_type="application/json")

    def body(self, **extra):
        start = (timezone.localdate() + timedelta(days=10)).isoformat()
        return {
            "origin": "AAA", "destination": "EEE", "start_date": start,
            "stops": [{"city": "CCC", "days": 2}, {"city": "BBB", "days": 3}], **extra,
        }

    def test_ok(self):
        with patch("routing.services.avia.get_matrix", side_effect=fake_matrix):
            resp = self.post(self.body())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(set(data), {"your", "optimal", "same_order", "saving", "meta"})
        self.assertEqual(len(data["your"]["legs"]), 3)
        self.assertNotIn("order_codes", data["your"])

    def test_validation_errors_have_uniform_shape(self):
        bad = {"origin": "x", "destination": "EEE", "stops": [{"city": "BBB", "days": 0}], "start_date": "12.06.2026"}
        resp = self.post(bad)
        self.assertEqual(resp.status_code, 400)
        data = resp.json()
        self.assertIn("error", data)
        self.assertEqual(set(data["fields"]), {"origin", "stops", "start_date"})

    def test_business_rule_error(self):
        resp = self.post(self.body(stops=[{"city": "BBB", "days": 2}, {"city": "BBB", "days": 2}]))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("stops", resp.json()["fields"])

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get("/api/calculate-route/").status_code, 405)
