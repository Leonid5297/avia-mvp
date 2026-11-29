"""Сервисный слой `routing`: оптимальный порядок городов и сравнение «ваш / оптимальный».

Своих данных нет. Цены берёт одним вызовом avia.get_matrix ДО запуска DP, наземные
варианты — из ground; внутри DP только чтение словарей в памяти.

Модель ребра — список вариантов перемещения {mode, price, minutes}; вес ребра — лучший
счёт среди них: счёт = цена + часы × стоимость часа.
"""

from datetime import timedelta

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


class RouteInputError(Exception):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field
        self.message = message


def calculate(origin, destination, stops, start_date, hour_cost=None):
    """Посчитать маршрут.

    origin, destination — IATA; stops — [{"city": IATA, "days": int}] в порядке пользователя;
    start_date — datetime.date вылета с первого участка.
    Возвращает словарь для JSON-ответа (см. README, раздел «Контракт API»).
    """
    origin, destination = origin.upper(), destination.upper()
    stops = [{"city": s["city"].upper(), "days": int(s["days"])} for s in stops]
    hour_cost = settings.ROUTING_HOUR_COST if hour_cost is None else hour_cost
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

    graph = _Graph(origin, destination, stops, start_date, hour_cost, cities)

    yours = graph.route(list(range(n)))
    best = solver.solve(n, graph.weight)
    optimal = graph.route(best[1]) if best else None
    # Не лучше порядка пользователя — оставляем его порядок.
    if yours["complete"] and (optimal is None or optimal["score"] >= yours["score"]):
        optimal = yours

    same = optimal is not None and optimal["order_codes"] == yours["order_codes"]
    saving = None
    if optimal is not None and yours["complete"]:
        saving = {
            "price": yours["total_price"] - optimal["total_price"],
            "minutes": yours["total_minutes"] - optimal["total_minutes"],
            "score": round(yours["score"] - optimal["score"]),
        }
    for route in (yours, optimal):
        if route is not None:
            route.pop("order_codes", None)

    return {
        "your": yours,
        "optimal": optimal,
        "same_order": same,
        "saving": saving,
        "meta": {
            "start_date": start_date.isoformat(),
            "end_date": (start_date + timedelta(days=sum(s["days"] for s in stops))).isoformat(),
            "hour_cost": hour_cost,
            "sources": {
                "plane": "mock" if settings.TRAVELPAYOUTS_MOCK else "travelpayouts",
                "ground": "mock" if settings.GROUND_MOCK else None,
            },
        },
    }


class _Graph:
    """Рёбра графа маршрута. Узлы — IATA; вес ребра считается с учётом даты вылета."""

    def __init__(self, origin, destination, stops, start_date, hour_cost, cities):
        self.origin, self.destination = origin, destination
        self.codes = [s["city"] for s in stops]
        self.days = [s["days"] for s in stops]
        self.start_date, self.hour_cost, self.cities = start_date, hour_cost, cities
        self.n = len(stops)
        self._edges = {}

        # Дата вылета зависит только от того, какие остановки уже пройдены.
        offsets = {0}
        for d in self.days:
            offsets |= {o + d for o in offsets}
        flex = settings.ROUTING_DATE_FLEX_DAYS
        wanted = {start_date + timedelta(days=o + k) for o in offsets for k in range(-flex, flex + 1)}
        today = timezone.localdate()
        nodes = list(dict.fromkeys([origin, *self.codes, destination]))
        self.prices = avia.get_matrix(nodes, {d for d in wanted if d >= today})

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
    def variants(self, a, b, day):
        """Все варианты перемещения a→b (IATA) в день `day`, лучшие по счёту — первыми."""
        key = (a, b, day)
        if key not in self._edges:
            options = []
            plane = self._plane_option(a, b, day)
            if plane:
                options.append(plane)
            options += [{**g, "approx": True} for g in self.ground.get((a, b), [])]
            for o in options:
                o["score"] = o["price"] + o["minutes"] / 60 * self.hour_cost
            self._edges[key] = sorted(options, key=lambda o: o["score"])
        return self._edges[key]

    def _plane_option(self, a, b, day):
        price, approx = self.prices.get((a, b, day)), False
        if price is None:  # на этот день цены нет — берём ближайший день в пределах окна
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

    def weight(self, u, v, mask):
        options = self.variants(self.code(u), self.code(v), self.depart_date(mask))
        return options[0]["score"] if options else None

    # --- маршрут ---
    def route(self, order):
        """Собрать маршрут для порядка остановок `order` (индексы)."""
        nodes = [solver.START, *order, self.n]
        legs, mask, price, minutes, score, missing = [], 0, 0, 0, 0.0, []
        for i in range(len(nodes) - 1):
            u, v = nodes[i], nodes[i + 1]
            a, b, day = self.code(u), self.code(v), self.depart_date(mask)
            options = self.variants(a, b, day)
            best = options[0] if options else None
            legs.append({
                "from": a, "from_name": self.cities[a].name,
                "to": b, "to_name": self.cities[b].name,
                "date": day.isoformat(),
                "km": round(self.km(a, b)),
                "mode": best["mode"] if best else None,
                "price": best["price"] if best else None,
                "minutes": best["minutes"] if best else None,
                "approx": best["approx"] if best else False,
                "alternatives": [{"mode": o["mode"], "price": o["price"], "minutes": o["minutes"]} for o in options[1:]],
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
