"""Сервисный слой `routing`: оптимальный порядок городов и сравнение «ваш / оптимальный».

Своих данных нет. Цены берёт одним вызовом avia.get_matrix ДО запуска DP, наземные
варианты — из ground; внутри DP только чтение словарей в памяти.

Модель ребра — список вариантов перемещения {mode, price, minutes}; вес ребра — лучший
счёт среди них: счёт = цена + часы × стоимость часа.
"""

from datetime import timedelta
from itertools import combinations

from django.conf import settings
from django.utils import timezone

from avia import services as avia
from ground import services as ground
from reference import services as reference

from . import solver

# Оценка времени перелёта: Travelpayouts month-matrix отдаёт только цену.
# Скорость самолёта и накладные расходы (дорога до аэропорта, регистрация, посадка).
PLANE_KMH = 760
PLANE_OVERHEAD_MIN = 120
TRANSPORT_MODES = ("plane", "train", "bus")


class RouteInputError(Exception):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field
        self.message = message


def calculate(origin, destination, stops, start_date, hour_cost=None, *, transport_modes=None, direct_only=False):
    """Посчитать маршрут.

    origin, destination — IATA; stops — [{"city": IATA, "days": int}] в порядке пользователя;
    start_date — datetime.date вылета с первого участка.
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

    cities = reference.get_cities([origin, destination, *codes])
    unknown = sorted({origin, destination, *codes} - set(cities))
    if unknown:
        raise RouteInputError("cities", "Неизвестные города: " + ", ".join(unknown))

    graph = _Graph(origin, destination, stops, start_date, hour_cost, cities, direct_only)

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
    for route in (yours, optimal, *(item["route"] for item in alternatives)):
        if route is not None:
            route.pop("order_codes", None)

    return {
        "your": yours,
        "optimal": optimal,
        "same_order": same,
        "saving": saving,
        "alternatives": alternatives,
        "meta": {
            "start_date": start_date.isoformat(),
            "end_date": (start_date + timedelta(days=sum(s["days"] for s in stops))).isoformat(),
            "hour_cost": hour_cost,
            "transport_modes": [mode for mode in TRANSPORT_MODES if mode in modes],
            "direct_only": direct_only,
            "overall_kind": overall_kind,
            "sources": {
                "plane": "mock" if settings.TRAVELPAYOUTS_MOCK else "travelpayouts",
                "ground": "mock" if settings.GROUND_MOCK else None,
            },
        },
    }


def _route_signature(route):
    return tuple((leg["from"], leg["to"], leg["date"], leg["mode"]) for leg in route["legs"])


def _optimal_route(graph, entered_order, entered_route, modes=None):
    best = solver.solve(graph.n, lambda u, v, mask: graph.weight(u, v, mask, modes=modes))
    if best is None:
        return None, entered_order
    order = best[1]
    route = graph.route(order, modes=modes)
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
        best = solver.solve(graph.n, lambda u, v, mask: graph.weight(u, v, mask, metric))
        if best is not None and (kind != "cheap" or best[0] < lowest_shown):
            add_variant(kind, graph.route(best[1], metric))

    if not alternatives:
        candidates = []
        for i, j in combinations(range(graph.n), 2):
            order = overall_order.copy()
            order[i], order[j] = order[j], order[i]
            candidates.append(graph.route(order))
        for i, leg in enumerate(overall["legs"]):
            for option in leg["alternatives"]:
                candidates.append(graph.route(overall_order, override=(i, option["mode"])))
        other = min(
            (r for r in candidates if r["complete"] and _route_signature(r) not in seen),
            key=lambda r: r["score"],
            default=None,
        )
        if other is not None:
            add_variant("other", other)
    return alternatives, overall_kind


class _Graph:
    """Рёбра графа маршрута. Узлы — IATA; вес ребра считается с учётом даты вылета."""

    def __init__(self, origin, destination, stops, start_date, hour_cost, cities, direct_only):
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
        nodes = list(dict.fromkeys([origin, *self.codes, destination]))
        # Дата вылета зависит только от того, какие остановки уже пройдены.
        offsets = {0}
        for d in self.days:
            offsets |= {o + d for o in offsets}
        flex = 0 if direct_only else settings.ROUTING_DATE_FLEX_DAYS
        wanted = {start_date + timedelta(days=o + k) for o in offsets for k in range(-flex, flex + 1)}
        today = timezone.localdate()
        direct_filter = {"direct_only": True} if direct_only else {}
        self.prices = avia.get_matrix(nodes, {d for d in wanted if d >= today}, **direct_filter)

        # Наземный транспорт — одна эталонная дата (начало поездки), цены ориентировочные.
        self.ground = {(a, b): ground.get_options(a, b, start_date) for a in nodes for b in nodes if a != b}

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
            plane = self._plane_option(a, b, day) if self.prices else None
            if plane:
                options.append(plane)
            options += [{**g, "approx": True} for g in self.ground.get((a, b), [])]
            for o in options:
                o["score"] = o["price"] + o["minutes"] / 60 * self.hour_cost
            self._edges[key] = sorted(options, key=lambda o: o["score"])
        options = self._edges[key]
        return options if modes is None else [option for option in options if option["mode"] in modes]

    def _plane_option(self, a, b, day):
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
        return min((option[metric] for option in options), default=None)

    # --- маршрут ---
    def route(self, order, metric="score", override=None, *, modes=None):
        """Собрать маршрут для порядка остановок `order` (индексы)."""
        nodes = [solver.START, *order, self.n]
        legs, mask, price, minutes, score, missing = [], 0, 0, 0, 0.0, []
        for i in range(len(nodes) - 1):
            u, v = nodes[i], nodes[i + 1]
            a, b, day = self.code(u), self.code(v), self.depart_date(mask)
            options = self.variants(a, b, day, modes)
            if override is not None and override[0] == i:
                best = next((option for option in options if option["mode"] == override[1]), None)
            else:
                best = min(options, key=lambda option: (option[metric], option["score"]), default=None)
            legs.append({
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
                "deeplink": reference.build_deeplink(best["mode"], a, b, day) if best else None,
            })
            if best:
                price += best["price"]
                minutes += best["minutes"]
                score += best["score"]
            else:
                missing.append(i)
            if v != self.n:
                mask |= 1 << v
        codes = [self.origin, *(self.codes[i] for i in order), self.destination]
        days = {self.codes[i]: self.days[i] for i in range(self.n)}
        return {
            "order": [{"iata": c, "name": self.cities[c].name, "days": days.get(c, 0)} for c in codes],
            "order_codes": codes,
            "legs": legs,
            "total_price": price,
            "total_minutes": minutes,
            "score": round(score, 2),
            "complete": not missing,
            "missing_legs": missing,
        }
