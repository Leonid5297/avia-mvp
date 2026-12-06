from datetime import timedelta
import random
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.reference.models import City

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


@override_settings(GROUND_MOCK=False, YANDEX_RASP_API_KEY="", ROUTING_DATE_FLEX_DAYS=1)
class CalculateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_cities()

    def setUp(self):
        self.start = timezone.localdate() + timedelta(days=10)

    def calc(self, stops, matrix=fake_matrix, **kwargs):
        origin = kwargs.pop("origin", "AAA")
        destination = kwargs.pop("destination", "EEE")
        with patch("apps.routing.services.avia.get_matrix", side_effect=matrix) as get_matrix:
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
        with patch("apps.routing.services.ground.get_options", return_value=options):
            result = self.calc(["BBB"])
        leg = result["your"]["legs"][0]
        self.assertEqual(leg["mode"], "train")
        self.assertEqual(leg["alternatives"][0]["mode"], "plane")
        self.assertTrue(leg["deeplink"].startswith("https://rasp.yandex.ru/"))

    def test_hour_cost_shifts_choice_to_faster_variant(self):
        options = [{"mode": "bus", "price": 100, "minutes": 1200}]
        with patch("apps.routing.services.ground.get_options", return_value=options):
            cheap = self.calc(["BBB"], hour_cost=0)["your"]["legs"][0]["mode"]
            fast = self.calc(["BBB"], hour_cost=1000)["your"]["legs"][0]["mode"]
        self.assertEqual((cheap, fast), ("bus", "plane"))

    def test_alternatives_compare_real_prices_and_travel_times(self):
        modes = [{"mode": "train", "price": 500, "minutes": 300},
                 {"mode": "bus", "price": 100, "minutes": 1200}]
        with patch("apps.routing.services.ground.get_options", return_value=modes):
            result = self.calc(["BBB"], hour_cost=150)
        extra = {item["kind"]: item["route"] for item in result["alternatives"]}
        self.assertEqual(set(extra), {"cheap", "fast"})
        self.assertLess(extra["cheap"]["total_price"], result["optimal"]["total_price"])
        self.assertLess(extra["fast"]["total_minutes"], result["optimal"]["total_minutes"])
        self.assertEqual({leg["mode"] for leg in extra["cheap"]["legs"]}, {"bus"})
        self.assertTrue(extra["fast"]["legs"][0]["deeplink"].startswith("https://www.aviasales.ru/"))

    def test_equal_objectives_show_a_distinct_transport_if_available(self):
        with patch("apps.routing.services.ground.get_options", return_value=[{"mode": "train", "price": 200, "minutes": 50}]):
            result = self.calc([])
        self.assertTrue(result["same_order"])
        self.assertEqual([item["kind"] for item in result["alternatives"]], ["other"])
        self.assertEqual(result["alternatives"][0]["route"]["legs"][0]["mode"], "plane")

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


@override_settings(GROUND_MOCK=False, YANDEX_RASP_API_KEY="")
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
        with patch("apps.routing.services.avia.get_matrix", side_effect=fake_matrix):
            resp = self.post(self.body())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(set(data), {"your", "optimal", "same_order", "saving", "meta", "alternatives"})
        self.assertEqual(len(data["your"]["legs"]), 3)
        self.assertNotIn("order_codes", data["your"])

    def test_validation_errors_have_uniform_shape(self):
        bad = {"origin": "x", "destination": "EEE", "stops": [{"city": "BBB", "days": 0}], "start_date": "12.06.2026"}
        resp = self.post(bad)
        self.assertEqual(resp.status_code, 400)
        data = resp.json()
        self.assertIn("error", data)
        self.assertEqual(set(data["fields"]), {"origin", "stops", "start_date"})

    def test_train_preference_keeps_cheaper_bus_in_overall_variant(self):
        options = [{"mode": "bus", "price": 100, "minutes": 300},
                   {"mode": "train", "price": 500, "minutes": 300}]
        with patch("apps.routing.services.avia.get_matrix", return_value={}) as avia, patch("apps.routing.services.ground.get_options", return_value=options):
            resp = self.post(self.body(transport_modes=["train"], direct_only=True))
        self.assertEqual(resp.status_code, 200)
        avia.assert_called_once()
        result = resp.json()
        self.assertEqual(result["meta"]["transport_modes"], ["train"])
        self.assertTrue(all(leg["mode"] == "train" and not leg["alternatives"] for leg in result["your"]["legs"]))
        overall = result["alternatives"][0]
        self.assertEqual(overall["kind"], "overall")
        self.assertTrue(all(leg["mode"] == "bus" for leg in overall["route"]["legs"]))
        self.assertLess(overall["route"]["total_price"], result["optimal"]["total_price"])

    def test_preferred_plane_order_and_all_transport_order_are_separate(self):
        options = [{"mode": "bus", "price": 100, "minutes": 300}]
        with patch("apps.routing.services.avia.get_matrix", side_effect=fake_matrix), patch("apps.routing.services.ground.get_options", return_value=options):
            resp = self.post(self.body(transport_modes=["plane"], hour_cost=0))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(all(leg["mode"] == "plane" for leg in data["your"]["legs"]))
        self.assertTrue(all(leg["mode"] == "plane" for leg in data["optimal"]["legs"]))
        self.assertFalse(data["same_order"])
        self.assertEqual(data["meta"]["overall_kind"], "overall")
        self.assertEqual(data["alternatives"][0]["kind"], "overall")

    def test_user_order_can_also_be_best_overall(self):
        with patch("apps.routing.services.avia.get_matrix", side_effect=fake_matrix):
            resp = self.post(self.body(stops=[], transport_modes=["plane"]))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["meta"]["overall_kind"], "yours")
        self.assertEqual(data["alternatives"], [])

    def test_direct_plane_search_only_requests_route_dates(self):
        with patch("apps.routing.services.avia.get_matrix", return_value={}) as avia, patch("apps.routing.services.ground.get_options") as ground:
            resp = self.post(self.body(stops=[], transport_modes=["plane"], direct_only=True))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["your"]["complete"])
        avia.assert_called_once_with(
            ["AAA", "EEE"], {timezone.localdate() + timedelta(days=10)}, direct_only=True,
        )
        self.assertTrue(ground.called)

    def test_all_transport_variant_is_available_if_preferred_transport_is_missing(self):
        bus = {"mode": "bus", "price": 100, "minutes": 300}
        with patch("apps.routing.services.avia.get_matrix", return_value={}), patch("apps.routing.services.ground.get_options", return_value=[bus]):
            resp = self.post(self.body(stops=[], transport_modes=["plane"]))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["your"]["complete"])
        self.assertIsNone(data["optimal"])
        self.assertEqual(data["alternatives"][0]["route"]["legs"][0]["mode"], "bus")

    def test_calculate_accepts_cyrillic_city_code_from_directory(self):
        City.objects.create(name="Залив Лаврентия", iata="ЗЛА", country_code="RU", lat=65.58, lon=-171.01)
        resp = self.client.get("/api/cities/search", {"q": "зла"})
        self.assertEqual(resp.json()["results"][0]["iata"], "ЗЛА")

        with patch.dict(POSITIONS, {"ЗЛА": 7}), patch("apps.routing.services.avia.get_matrix", side_effect=fake_matrix):
            resp = self.post(self.body(stops=[{"city": "зла", "days": 2}]))

        self.assertEqual(resp.status_code, 200, resp.json())
        self.assertTrue(resp.json()["your"]["complete"])
        self.assertEqual([city["iata"] for city in resp.json()["your"]["order"]], ["AAA", "ЗЛА", "EEE"])

    def test_business_rule_error(self):
        resp = self.post(self.body(stops=[{"city": "BBB", "days": 2}, {"city": "BBB", "days": 2}]))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("stops", resp.json()["fields"])

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get("/api/calculate-route/").status_code, 405)

    def test_results_carry_times_and_price_of_the_same_offer(self):
        for code, name in (("KZN", "Казань"), ("TOF", "Томск"), ("MOW", "Москва")):
            City.objects.create(name=name, iata=code, country_code="RU", lat=55, lon=50)
        start = timezone.localdate() + timedelta(days=10)
        end = start + timedelta(days=2)
        offer = {
            "price": 14293, "minutes": 2060, "ticket_path": f"/search/KZN{start:%d%m}TOF1?t=test",
            "flight": {
                "departure_at": f"{start}T21:25:00+03:00",
                "arrival_at": f"{end}T11:45:00+07:00",
                "transfers": 1,
                "connections": [{"city_code": "MOW", "airports": ["SVO", "DME"]}],
            },
        }
        with patch("apps.routing.services.avia.get_timetables", return_value={
            ("KZN", "TOF", start.replace(day=1)): {start: offer},
        }), patch("apps.routing.services.avia.get_matrix") as matrix:
            resp = self.post(self.body(origin="KZN", destination="TOF", stops=[]))
        matrix.assert_not_called()
        self.assertEqual(resp.status_code, 200)
        leg = resp.json()["your"]["legs"][0]
        self.assertEqual(leg["price"], 14293)
        self.assertEqual(leg["minutes"], 2060)
        self.assertEqual(leg["flight"]["connections"][0]["city"], "Москва")
        self.assertIn("t=test", leg["deeplink"])

    @override_settings(YANDEX_RASP_API_KEY="test-key")
    def test_next_departure_uses_arrival_date_and_overnight_train_can_fit(self):
        self.add_timetable_cities()
        start = timezone.localdate() + timedelta(days=10)
        next_departure = start + timedelta(days=3)
        finish = next_departure + timedelta(days=1)
        train = {"mode": "train", "price": 1200, "minutes": 1800, "schedule": {
            "departure_at": f"{start}T09:00:00+03:00",
            "arrival_at": f"{start + timedelta(days=1)}T15:00:00+03:00",
        }}
        bus = {"mode": "bus", "price": 500, "minutes": 540, "schedule": {
            "departure_at": f"{next_departure}T22:00:00+03:00",
            "arrival_at": f"{finish}T11:00:00+07:00",
        }}
        timetable = {("MOW", "KZN", start): [train], ("KZN", "TOF", next_departure): [bus]}
        with patch("apps.routing.services.avia.get_timetables", return_value={}), patch(
                "apps.routing.services.ground.get_timetables",
                side_effect=lambda keys, *args, **kwargs: {key: timetable[key] for key in keys if key in timetable}):
            response = self.post(self.body(origin="MOW", destination="TOF", stops=[{"city": "KZN", "days": 2}],
                                           end_date=finish.isoformat()))
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["meta"]["end_date"], finish.isoformat())
        self.assertTrue(result["your"]["complete"])
        self.assertEqual(result["your"]["arrival_date"], finish.isoformat())
        self.assertEqual([leg["date"] for leg in result["your"]["legs"]],
                         [start.isoformat(), next_departure.isoformat()])

    def test_more_expensive_flight_wins_when_cheaper_one_breaks_finish(self):
        self.add_timetable_cities()
        start = timezone.localdate() + timedelta(days=10)
        finish = start + timedelta(days=2)

        def offer(day, arrival, price, transfers=0):
            return {"price": price, "minutes": 120 + 1440 * (arrival - day).days, "flight": {
                "departure_at": f"{day}T08:00:00+03:00", "arrival_at": f"{arrival}T10:00:00+03:00",
                "transfers": transfers, "connections": [],
            }}

        flights = {
            ("MOW", "KZN", start.replace(day=1)): {start: [
                offer(start, start + timedelta(days=1), 1000, transfers=1), offer(start, start, 1900),
            ]},
            ("KZN", "TOF", finish.replace(day=1)): {finish: [offer(finish, finish, 2000)]},
        }
        with patch("apps.routing.services.avia.get_timetables", return_value=flights), patch(
                "apps.routing.services.avia.get_matrix") as matrix:
            response = self.post(self.body(origin="MOW", destination="TOF", stops=[{"city": "KZN", "days": 2}],
                                           end_date=finish.isoformat()))
        matrix.assert_not_called()
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result["your"]["complete"])
        self.assertEqual(result["your"]["legs"][0]["price"], 1900)
        self.assertEqual(result["optimal"]["arrival_date"], finish.isoformat())
        self.assertEqual(result["meta"]["schedule_suggestions"], [])

    @override_settings(YANDEX_RASP_API_KEY="test-key")
    def test_train_without_price_is_shown_alongside_priced_routes(self):
        self.add_timetable_cities()
        start = timezone.localdate() + timedelta(days=10)
        plane = {"price": 1800, "minutes": 60, "flight": {
            "departure_at": f"{start}T09:00:00+03:00", "arrival_at": f"{start}T10:00:00+03:00",
            "transfers": 0, "connections": [],
        }}
        train = {"mode": "train", "price": None, "minutes": 180, "schedule": {
            "departure_at": f"{start}T10:00:00+03:00", "arrival_at": f"{start}T13:00:00+03:00",
            "number": "077Ы",
        }}
        bus = {"mode": "bus", "price": 900, "minutes": 720, "schedule": {
            "departure_at": f"{start}T07:00:00+03:00", "arrival_at": f"{start}T19:00:00+03:00",
        }}
        with patch("apps.routing.services.avia.get_timetables", return_value={
            ("MOW", "TOF", start.replace(day=1)): {start: [plane]},
        }), patch("apps.routing.services.ground.get_timetables", return_value={
            ("MOW", "TOF", start): [train, bus],
        }):
            response = self.post(self.body(origin="MOW", destination="TOF", stops=[],
                                           end_date=start.isoformat(), hour_cost=150))
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["your"]["legs"][0]["mode"], "plane")
        self.assertEqual(result["meta"]["sources"]["ground"], "yandex")
        alternatives = {item["kind"]: item["route"] for item in result["alternatives"]}
        self.assertEqual(alternatives["cheap"]["legs"][0]["mode"], "bus")
        self.assertEqual(alternatives["train"]["schedule_status"], "scheduled")
        self.assertFalse(alternatives["train"]["complete"])
        self.assertIsNone(alternatives["train"]["legs"][0]["price"])
        self.assertEqual(alternatives["train"]["legs"][0]["schedule"]["number"], "077Ы")

    def test_no_arrival_before_finish_returns_no_payable_route(self):
        self.add_timetable_cities()
        start = timezone.localdate() + timedelta(days=10)
        late = start + timedelta(days=1)
        offer = {
            "price": 2000, "minutes": 1000, "flight": {
                "departure_at": f"{start}T22:30:00+03:00", "arrival_at": f"{late}T19:10:00+07:00",
                "transfers": 1, "connections": [],
            },
        }
        with patch("apps.routing.services.avia.get_timetables", return_value={
            ("MOW", "TOF", start.replace(day=1)): {start: [offer]},
        }):
            response = self.post(self.body(origin="MOW", destination="TOF", stops=[], end_date=start.isoformat()))
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["your"]["schedule_status"], "unavailable")
        self.assertFalse(result["your"]["complete"])
        self.assertIsNone(result["optimal"])
        self.assertEqual(result["meta"]["schedule_suggestions"], [{
            "kind": "extend_finish", "end_date": late.isoformat(), "arrival_date": late.isoformat(),
            "total_price": 2000,
        }])

    def test_suggests_earliest_finish_and_one_shorter_stay_without_changing_request(self):
        self.add_timetable_cities()
        start = timezone.localdate() + timedelta(days=10)
        finish = start + timedelta(days=5)

        def offer(day, arrival, price):
            return {"price": price, "minutes": 180 + 1440 * (arrival - day).days, "flight": {
                "departure_at": f"{day}T08:00:00+03:00", "arrival_at": f"{arrival}T15:00:00+07:00",
                "transfers": 0, "connections": [],
            }}

        previous_day = finish - timedelta(days=1)
        next_day = finish + timedelta(days=1)
        flights = {("MOW", "KZN", start.replace(day=1)): {start: [offer(start, start, 1000)]}}
        for day, offers in {
            previous_day: [offer(previous_day, finish, 2500)],
            finish: [offer(finish, next_day, 2000), offer(finish, next_day + timedelta(days=1), 1500)],
        }.items():
            flights.setdefault(("KZN", "TOF", day.replace(day=1)), {})[day] = offers
        with patch("apps.routing.services.avia.get_timetables", return_value=flights):
            response = self.post(self.body(origin="MOW", destination="TOF", stops=[{"city": "KZN", "days": 5}],
                                           end_date=finish.isoformat()))
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["meta"]["end_date"], finish.isoformat())
        self.assertEqual(result["your"]["order"][1]["days"], 5)
        self.assertFalse(result["your"]["complete"])
        self.assertEqual(result["meta"]["schedule_suggestions"], [
            {"kind": "extend_finish", "end_date": next_day.isoformat(), "arrival_date": next_day.isoformat(),
             "total_price": 3000},
            {"kind": "shorten_stay", "end_date": finish.isoformat(), "arrival_date": finish.isoformat(),
             "total_price": 3500, "stop": {"city": "KZN", "name": "Казань", "days": 4, "previous_days": 5}},
        ])

    def test_finish_before_start_is_rejected(self):
        start = timezone.localdate() + timedelta(days=10)
        response = self.post(self.body(end_date=(start - timedelta(days=1)).isoformat()))
        self.assertEqual(response.status_code, 400)
        self.assertIn("end_date", response.json()["fields"])

    def add_timetable_cities(self):
        for code, name in (("MOW", "Москва"), ("KZN", "Казань"), ("TOF", "Томск")):
            City.objects.create(name=name, iata=code, country_code="RU", lat=55, lon=50)
