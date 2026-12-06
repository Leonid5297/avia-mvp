"""Сервисный слой `routing`: оптимальный порядок городов и сравнение «ваш / оптимальный».

Предложения с расписанием и резервные цены загружает до запуска DP. Наземные
варианты берутся из ground. Внутри DP используются загруженные данные.

Модель ребра — список вариантов перемещения {mode, price, minutes}; вес ребра — лучший
счёт среди них: счёт = цена + часы × стоимость часа.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
from itertools import combinations
from time import monotonic

from django.conf import settings
from django.utils import timezone

from apps.avia import services as avia
from apps.ground import services as ground
from apps.reference import services as reference

from . import solver

# Оценка времени перелёта: Travelpayouts month-matrix отдаёт только цену.
# Скорость самолёта и накладные расходы (дорога до аэропорта, регистрация, посадка).
PLANE_KMH = 760
PLANE_OVERHEAD_MIN = 120
TRANSPORT_MODES = ("plane", "train", "bus")
SUGGESTION_MAX_DAYS = 3


class RouteInputError(Exception):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field
        self.message = message


def calculate(origin, destination, stops, start_date, hour_cost=None, *, end_date=None,
              transport_modes=None, direct_only=False):
    """Посчитать маршрут.

    origin, destination — IATA; stops — [{"city": IATA, "days": int}] в порядке пользователя;
    start_date — дата отправления. end_date — крайняя местная дата прибытия.
    Возвращает словарь для JSON-ответа (см. README, раздел «Контракт API»).
    """
    origin, destination = origin.upper(), destination.upper()
    stops = [{"city": s["city"].upper(), "days": int(s["days"])} for s in stops]
    hour_cost = settings.ROUTING_HOUR_COST if hour_cost is None else hour_cost
    modes = frozenset(TRANSPORT_MODES if transport_modes is None else transport_modes)
    if not modes or not modes.issubset(TRANSPORT_MODES):
        raise RouteInputError("transport_modes", "Выберите хотя бы один вид транспорта из списка.")
    n = len(stops)

    if n > settings.ROUTING_MAX_STOPS:
        raise RouteInputError("stops", f"Не больше {settings.ROUTING_MAX_STOPS} городов между стартом и финишем.")
    codes = [s["city"] for s in stops]
    if len(set(codes)) != n:
        raise RouteInputError("stops", "Города в маршруте повторяются.")
    if origin in codes or destination in codes:
        raise RouteInputError("stops", "Старт и финиш не должны повторяться среди промежуточных городов.")
    if n == 0 and origin == destination:
        raise RouteInputError("destination", "Старт и финиш совпадают, а промежуточных городов нет.")
    if start_date < timezone.localdate():
        raise RouteInputError("start_date", "Дата начала поездки уже прошла.")
    if end_date is not None and end_date < start_date:
        raise RouteInputError("end_date", "Дата финиша должна быть не раньше даты старта.")

    cities = reference.get_cities([origin, destination, *codes])
    unknown = sorted({origin, destination, *codes} - set(cities))
    if unknown:
        raise RouteInputError("cities", "Неизвестные города: " + ", ".join(unknown))

    graph = _Graph(origin, destination, stops, start_date, hour_cost, cities, direct_only, end_date=end_date)

    entered_order = list(range(n))
    preferred_modes = modes if len(modes) < len(TRANSPORT_MODES) else None
    yours = graph.route(entered_order, modes=preferred_modes)
    optimal, preferred_order = _optimal_route(graph, entered_order, yours, preferred_modes)
    if preferred_modes is None:
        overall, overall_order = optimal, preferred_order
    else:
        overall, overall_order = _optimal_route(graph, entered_order, graph.route(entered_order))

    same = optimal is not None and optimal["order_codes"] == yours["order_codes"]
    saving = None
    if optimal is not None and yours["complete"]:
        saving = {
            "price": yours["total_price"] - optimal["total_price"],
            "minutes": yours["total_minutes"] - optimal["total_minutes"],
            "score": round(yours["score"] - optimal["score"]),
        }
    alternatives, overall_kind = _route_alternatives(graph, yours, optimal, overall, overall_order)
    if end_date is not None and graph.ground_schedules:
        _add_ground_alternatives(graph, yours, optimal, alternatives, overall, overall_order)
    suggestions = []
    if overall is None and not alternatives and yours.get("schedule_status") == "unavailable":
        suggestions = graph.schedule_suggestions(entered_order, preferred_modes)
    routes = [route for route in (yours, optimal, *(item["route"] for item in alternatives)) if route is not None]
    connections = [connection for route in routes for leg in route["legs"]
                   for connection in leg.get("flight", {}).get("connections", [])]
    if connections:
        transfer_cities = reference.get_cities(connection["city_code"] for connection in connections)
        for connection in connections:
            city = transfer_cities.get(connection["city_code"])
            connection["city"] = city.name if city else connection["city_code"]
    for route in routes:
        route.pop("order_codes", None)

    return {
        "your": yours,
        "optimal": optimal,
        "same_order": same,
        "saving": saving,
        "alternatives": alternatives,
        "meta": {
            "start_date": start_date.isoformat(),
            "end_date": (end_date or graph.depart_date((1 << n) - 1)).isoformat(),
            "hour_cost": hour_cost,
            "transport_modes": [mode for mode in TRANSPORT_MODES if mode in modes],
            "direct_only": direct_only,
            "overall_kind": overall_kind,
            "schedule_suggestions": suggestions,
            "sources": {
                "plane": "mock" if settings.TRAVELPAYOUTS_MOCK else "travelpayouts",
                "ground": "mock" if settings.GROUND_MOCK else "yandex" if graph.ground_schedules else None,
            },
        },
    }


def _route_signature(route):
    return tuple((leg["from"], leg["to"], leg["date"], leg["mode"],
                  (leg.get("flight") or leg.get("schedule") or {}).get("departure_at"),
                  (leg.get("flight") or leg.get("schedule") or {}).get("arrival_at")) for leg in route["legs"])


def _optimal_route(graph, entered_order, entered_route, modes=None):
    best = graph.best_route(modes=modes)
    if best is None:
        return None, entered_order
    route, order = best
    if entered_route["complete"] and entered_route["score"] <= route["score"]:
        return entered_route, entered_order
    return route, order


def _route_alternatives(graph, yours, optimal, overall, overall_order):
    if overall is None:
        return [], None
    seen = {_route_signature(yours): "yours"}
    if optimal is not None:
        seen.setdefault(_route_signature(optimal), "opt")
    alternatives = []

    def add_variant(kind, route):
        signature = _route_signature(route)
        if signature not in seen:
            seen[signature] = kind
            alternatives.append({"kind": kind, "route": route})
        return seen[signature]

    overall_kind = add_variant("overall", overall)
    lowest_shown = min(route["total_price"] for route in (yours, optimal, overall) if route and route["complete"])
    for kind, metric in (("cheap", "price"), ("fast", "minutes")):
        best = graph.best_route(metric)
        if best is not None and (kind != "cheap" or best[0]["total_price"] < lowest_shown):
            add_variant(kind, best[0])

    if not alternatives:
        candidates = []
        for i, j in combinations(range(graph.n), 2):
            order = overall_order.copy()
            order[i], order[j] = order[j], order[i]
            candidates.append(graph.route(order))
        for i, leg in enumerate(overall["legs"]):
            for mode in dict.fromkeys(option["mode"] for option in leg["alternatives"]
                                      if option["mode"] != leg["mode"]):
                candidates.append(graph.route(overall_order, override=(i, mode)))
        other = min(
            (r for r in candidates if r["complete"] and _route_signature(r) not in seen),
            key=lambda r: r["score"],
            default=None,
        )
        if other is not None:
            add_variant("other", other)
    return alternatives, overall_kind


def _add_ground_alternatives(graph, yours, optimal, alternatives, overall, overall_order):
    shown = [route for route in (yours, optimal, *(item["route"] for item in alternatives)) if route is not None]
    seen = {_route_signature(route) for route in shown}
    shown_modes = {leg["mode"] for route in shown for leg in route["legs"]}
    anchor, order = overall, overall_order
    if anchor is None and yours.get("schedule_status") == "scheduled":
        anchor, order = yours, list(range(graph.n))
    if anchor is None:
        best = graph.best_route(allow_unpriced=True)
        if best is not None:
            alternatives.append({"kind": "schedule", "route": best[0]})
        return

    for mode in ("train", "bus"):
        if mode in shown_modes:
            continue
        candidates = []
        for i, leg in enumerate(anchor["legs"]):
            key = (leg["from"], leg["to"], date.fromisoformat(leg["date"]))
            if any(offer["mode"] == mode for offer in graph.ground_schedules.get(key, ())):
                route = graph.route(order, override=(i, mode))
                if route["schedule_status"] == "scheduled" and _route_signature(route) not in seen:
                    candidates.append(route)
        best = min(candidates, key=lambda route: (
            not route["complete"], route["score"] if route["complete"] else route["total_minutes"],
        ), default=None)
        if best is not None:
            alternatives.append({"kind": mode, "route": best})
            seen.add(_route_signature(best))
            shown_modes.update(leg["mode"] for leg in best["legs"])


class _Graph:
    """Рёбра графа маршрута. Узлы — IATA; вес ребра считается с учётом даты вылета."""

    def __init__(self, origin, destination, stops, start_date, hour_cost, cities, direct_only, *, end_date=None):
        """
        {
            "origin": "MOW",
            "destination": "LED",
            "start_date": "2026-12-14",
            "stops": [{"city": "KZN", "days": 2}],
            "hour_cost": 150
        }
        """

        self.origin, self.destination = origin, destination
        self.codes = [s["city"] for s in stops]
        self.days = [s["days"] for s in stops]
        self.start_date, self.hour_cost, self.cities = start_date, hour_cost, cities
        self.n = len(stops)
        self._edges = {}
        self.direct_only = direct_only
        self.end_date = end_date
        self.ground_schedules = {}
        self.ground = {}
        self.timetables = {}
        self._zones = {code: reference.city_time_zone(code) for code in cities}
        if end_date is not None:
            self._loaded_air = set()
            self._flight_deadline = monotonic() + settings.AVIA_ONLINE_TIMEOUT
            self._ground_budget = ground.QueryBudget()
            return

        nodes = list(dict.fromkeys([origin, *self.codes, destination]))
        # Дата вылета зависит только от того, какие остановки уже пройдены.
        offsets = {0}
        for d in self.days:
            offsets |= {o + d for o in offsets}
        flex = 0 if direct_only else settings.ROUTING_DATE_FLEX_DAYS
        travel_days = {start_date + timedelta(days=offset) for offset in offsets}
        wanted = {day + timedelta(days=k) for day in travel_days for k in range(-flex, flex + 1)}
        today = timezone.localdate()
        pairs = [
            (a, b) for a in dict.fromkeys([origin, *self.codes])
            for b in dict.fromkeys([*self.codes, destination])
            if a != b and (not self.codes or (a, b) != (origin, destination))
        ]
        months = sorted({day.replace(day=1) for day in travel_days})
        units = [(a, b, month) for a, b in pairs if self._zones[a] and self._zones[b] for month in months]
        deadline = monotonic() + settings.AVIA_ONLINE_TIMEOUT
        self.timetables = avia.get_timetables(units, direct_only=direct_only, deadline=deadline) if units else {}
        self.prices = {}
        if any(self._timed_offer(a, b, day) is None for a, b in pairs for day in travel_days):
            filters = {"direct_only": True} if direct_only else {}
            if units:
                filters["deadline"] = deadline
            self.prices = avia.get_matrix(nodes, {day for day in wanted if day >= today}, **filters)

        if ground.live_enabled():
            self.ground_schedules = ground.get_timetables(self._ground_legs(), cities)
        else:
            self.ground = {(a, b): ground.get_options(a, b, start_date) for a, b in pairs}

    def _ground_legs(self):
        # Сначала участки в порядке пользователя, затем рёбра с возможными датами выезда.
        mask, a = 0, self.origin
        legs = {}
        for i, b in enumerate([*self.codes, self.destination]):
            legs[a, b, self.depart_date(mask)] = None
            mask |= 1 << i
            a = b
        full = (1 << self.n) - 1
        for a in self.codes:
            legs[self.origin, a, self.start_date] = None
            legs[a, self.destination, self.depart_date(full)] = None
        for mask in range(1, full):
            day = self.depart_date(mask)
            visited = [a for i, a in enumerate(self.codes) if mask & (1 << i)]
            pending = [b for i, b in enumerate(self.codes) if not mask & (1 << i)]
            for a in visited:
                for b in pending:
                    legs[a, b, day] = None
        return legs

    # --- узлы ---
    def code(self, node):
        if node == solver.START:
            return self.origin
        return self.destination if node == self.n else self.codes[node]

    def depart_date(self, mask):
        return self.start_date + timedelta(days=sum(d for i, d in enumerate(self.days) if mask >> i & 1))

    # --- рёбра ---
    def variants(self, a, b, day, modes=None):
        """Все варианты перемещения a→b (IATA) в день `day`, лучшие по счёту — первыми."""
        key = (a, b, day)
        if key not in self._edges:
            options = []
            plane = self._plane_option(a, b, day)
            if plane:
                options.append(plane)
            options += [{**offer, "approx": False} for offer in self.ground_schedules.get(key, [])]
            options += [{**g, "approx": True} for g in self.ground.get((a, b), [])]
            for o in options:
                o["score"] = None if o["price"] is None else o["price"] + o["minutes"] / 60 * self.hour_cost
            self._edges[key] = sorted(options, key=lambda o: (o["score"] is None, o["score"] or 0))
        options = self._edges[key]
        return options if modes is None else [option for option in options if option["mode"] in modes]

    def _timed_offer(self, a, b, day):
        return self.timetables.get((a, b, day.replace(day=1)), {}).get(day)

    def _plane_option(self, a, b, day):
        offer = self._timed_offer(a, b, day)
        if offer is not None:
            return {**offer, "mode": "plane", "approx": False}
        price, approx = self.prices.get((a, b, day)), False
        if price is None and not self.direct_only:  # при строгом поиске важна точная дата
            for k in range(1, settings.ROUTING_DATE_FLEX_DAYS + 1):
                near = [self.prices.get((a, b, day + timedelta(days=s * k))) for s in (-1, 1)]
                near = [p for p in near if p is not None]
                if near:
                    price, approx = min(near), True
                    break
        if price is None:
            return None
        minutes = round(self.km(a, b) / PLANE_KMH * 60 + PLANE_OVERHEAD_MIN)
        return {"mode": "plane", "price": price, "minutes": minutes, "approx": approx}

    def km(self, a, b):
        ca, cb = self.cities[a], self.cities[b]
        return reference.distance_km((ca.lat, ca.lon), (cb.lat, cb.lon))

    def weight(self, u, v, mask, metric="score", modes=None):
        options = self.variants(self.code(u), self.code(v), self.depart_date(mask), modes)
        return min((option[metric] for option in options if option["price"] is not None), default=None)

    def _timed_options(self, edges, modes):
        codes = {edge: (self.code(edge[0]), self.code(edge[1]), edge[2]) for edge in edges}
        missing = dict.fromkeys(key for key in codes.values() if key not in self._edges)
        if missing:
            units = dict.fromkeys(
                (a, b, day.replace(day=1)) for a, b, day in missing if self._zones[a] and self._zones[b]
            )
            new_units = [unit for unit in units if unit not in self._loaded_air]
            self._load_timetables(new_units, missing)

            for a, b, day in missing:
                key = (a, b, day)
                planes = self.timetables.get((a, b, day.replace(day=1)), {}).get(day, ())
                options = [dict(offer, mode="plane") for offer in planes]
                options.extend(self.ground_schedules.get(key, ()))
                if settings.GROUND_MOCK:
                    departure = datetime.combine(day, time(9), self._zones[a] or datetime_timezone.utc)
                    for offer in ground.get_options(a, b, day):
                        arrival = departure.astimezone(datetime_timezone.utc) + timedelta(minutes=offer["minutes"])
                        arrival = arrival.astimezone(self._zones[b] or datetime_timezone.utc)
                        schedule = {"departure_at": departure.isoformat(), "arrival_at": arrival.isoformat()}
                        options.append(dict(offer, schedule=schedule, approx=True))
                self._edges[key] = self._prepare_timed_options(day, options)
        return {
            edge: [offer for offer in self._edges[key] if modes is None or offer["mode"] in modes]
            for edge, key in codes.items()
        }

    def _load_timetables(self, air_units, ground_legs):
        def load_air():
            if air_units:
                self._loaded_air.update(air_units)
                self.timetables.update(avia.get_timetables(
                    air_units, direct_only=self.direct_only, deadline=self._flight_deadline, all_offers=True,
                ))

        if not ground.live_enabled():
            load_air()
            return

        deadline = min(monotonic() + 6, self._flight_deadline + 6)
        with ThreadPoolExecutor(max_workers=1) as pool:
            upcoming = pool.submit(
                ground.get_timetables, ground_legs, self.cities, all_offers=True,
                deadline=deadline, budget=self._ground_budget,
            )
            load_air()
            self.ground_schedules.update(upcoming.result())

    def _prepare_timed_options(self, day, options):
        unique = {}
        for offer in options:
            timetable = offer.get("flight") or offer.get("schedule")
            if not timetable or not timetable.get("arrival_at"):
                continue
            arrival = datetime.fromisoformat(timetable["arrival_at"])
            departure = datetime.fromisoformat(timetable["departure_at"])
            if departure.date() != day or not departure.tzinfo or not arrival.tzinfo or arrival <= departure:
                continue
            price, minutes = offer["price"], offer["minutes"]
            signature = (offer["mode"], departure, arrival)
            current = unique.get(signature)
            if current is None or (price is not None and (current["price"] is None or price < current["price"])):
                unique[signature] = dict(
                    offer, arrival_day=arrival.date(),
                    approx=offer.get("approx", False),
                    score=None if price is None else price + minutes / 60 * self.hour_cost,
                )
        return list(unique.values())

    def _find_timed(self, metric, modes, *, order=None, override=None, allow_unpriced=False,
                    stays=None, end_date=None, earliest_arrival=False):
        return solver.solve_timed(
            self.days if stays is None else stays, self.start_date, end_date or self.end_date,
            lambda edges: self._timed_options(edges, modes),
            metric, order=order, override=override, allow_unpriced=allow_unpriced,
            earliest_arrival=earliest_arrival,
        )

    def schedule_suggestions(self, order, modes):
        suggestions = []
        extra_days = min(SUGGESTION_MAX_DAYS, (date.max - self.end_date).days)
        if extra_days:
            path = self._find_timed(
                "score", modes, order=order, allow_unpriced=True, earliest_arrival=True,
                end_date=self.end_date + timedelta(days=extra_days),
            )
            if path and path[-1][3]["arrival_day"] > self.end_date:
                suggestions.append(self._suggestion("extend_finish", path, path[-1][3]["arrival_day"]))

        for reduction in range(1, SUGGESTION_MAX_DAYS + 1):
            for i in reversed(order):
                if self.days[i] <= reduction:
                    continue
                stays = self.days.copy()
                stays[i] -= reduction
                path = self._find_timed("score", modes, order=order, allow_unpriced=True, stays=stays)
                if path:
                    city = self.cities[self.codes[i]]
                    suggestion = self._suggestion("shorten_stay", path, self.end_date)
                    suggestion["stop"] = {"city": city.iata, "name": city.name,
                                          "days": stays[i], "previous_days": self.days[i]}
                    suggestions.append(suggestion)
                    return suggestions
        return suggestions

    @staticmethod
    def _suggestion(kind, path, end_date):
        prices = [offer["price"] for _, _, _, offer in path]
        return {
            "kind": kind,
            "end_date": end_date.isoformat(),
            "arrival_date": path[-1][3]["arrival_day"].isoformat(),
            "total_price": None if None in prices else sum(prices),
        }

    def best_route(self, metric="score", *, modes=None, allow_unpriced=False):
        if self.end_date is not None:
            path = self._find_timed(metric, modes, allow_unpriced=allow_unpriced)
            if path is None:
                return None
            order = [v for _, v, _, _ in path[:-1]]
            return self._format_timed_route(order, path, modes), order
        best = solver.solve(self.n, lambda u, v, mask: self.weight(u, v, mask, metric, modes))
        if best is None:
            return None
        return self.route(best[1], metric, modes=modes), best[1]

    # --- маршрут ---
    def route(self, order, metric="score", override=None, *, modes=None):
        """Собрать маршрут для порядка остановок `order` (индексы)."""
        if self.end_date is not None:
            path = self._find_timed(metric, modes, order=order, override=override, allow_unpriced=True)
            if path is None:
                return self._format_route(order, (), unavailable=True)
            return self._format_timed_route(order, path, modes)

        nodes = [solver.START, *order, self.n]
        steps, mask = [], 0
        for i in range(len(nodes) - 1):
            u, v = nodes[i], nodes[i + 1]
            a, b, day = self.code(u), self.code(v), self.depart_date(mask)
            options = self.variants(a, b, day, modes)
            if override is not None and override[0] == i:
                best = next((option for option in options if option["mode"] == override[1]), None)
            else:
                best = min(
                    options,
                    key=lambda option: (
                        option["price"] is None,
                        option["minutes"] if option["price"] is None else option[metric],
                        option["score"] or 0,
                    ),
                    default=None,
                )
            steps.append((u, v, day, best, options))
            if v != self.n:
                mask |= 1 << v
        return self._format_route(order, steps)

    def _format_timed_route(self, order, path, modes):
        steps = []
        for u, v, day, best in path:
            options = [
                offer for offer in self._edges[self.code(u), self.code(v), day]
                if (modes is None or offer["mode"] in modes)
                and (offer["arrival_day"] == best["arrival_day"]
                     or (v == self.n and offer["arrival_day"] <= self.end_date))
            ]
            steps.append((u, v, day, best, options))
        return self._format_route(order, steps)

    def _format_route(self, order, steps, *, unavailable=False):
        legs, price, minutes, score, missing = [], 0, 0, 0.0, []
        if unavailable:
            missing = list(range(self.n + 1))
        arrival = None
        for i, (u, v, day, best, options) in enumerate(steps):
            a, b = self.code(u), self.code(v)
            leg = {
                "from": a, "from_name": self.cities[a].name,
                "to": b, "to_name": self.cities[b].name,
                "date": day.isoformat(),
                "km": round(self.km(a, b)),
                "mode": best["mode"] if best else None,
                "price": best["price"] if best else None,
                "minutes": best["minutes"] if best else None,
                "approx": best["approx"] if best else False,
                "alternatives": [
                    {"mode": o["mode"], "price": o["price"], "minutes": o["minutes"]} for o in options if o is not best
                ],
                "deeplink": reference.build_deeplink(
                    best["mode"], a, b, day, ticket_path=best.get("ticket_path"),
                    settlement_codes=best.get("settlement_codes"),
                ) if best else None,
            }
            if best and "flight" in best:
                leg["flight"] = best["flight"]
            if best and "schedule" in best:
                leg["schedule"] = best["schedule"]
            if best and "arrival_day" in best and v == self.n:
                arrival = best["arrival_day"].isoformat()
            legs.append(leg)
            if best:
                minutes += best["minutes"]
            if best and best["price"] is not None:
                price += best["price"]
                score += best["score"]
            else:
                missing.append(i)
        codes = [self.origin, *(self.codes[i] for i in order), self.destination]
        days = {self.codes[i]: self.days[i] for i in range(self.n)}
        result = {
            "order": [{"iata": c, "name": self.cities[c].name, "days": days.get(c, 0)} for c in codes],
            "order_codes": codes,
            "legs": legs,
            "total_price": price,
            "total_minutes": minutes,
            "score": round(score, 2),
            "complete": not missing,
            "missing_legs": missing,
        }
        if self.end_date is not None:
            result.update(schedule_status="unavailable" if unavailable else "scheduled", arrival_date=arrival)
        return result
