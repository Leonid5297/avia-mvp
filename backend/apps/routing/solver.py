"""Хелд-Карп (bitmask DP) с фиксированными стартом и финишем.

Чистая функция без Django: вес ребра приходит снаружи. Узлы-остановки нумеруются
0..n-1; START = -1 и FINISH = n обозначают старт и финиш.

Вес ребра зависит от множества уже посещённых остановок (от него зависит дата
вылета: дни пребывания накапливаются), поэтому weight принимает маску:

    weight(u, v, mask) -> число | None

`mask` — битовая маска остановок, посещённых к моменту вылета из `u` (включая `u`;
для START — 0). None означает «ребра нет» (нет билетов).
"""

from datetime import timedelta
from itertools import permutations

START = -1


def solve(n, weight):
    """Лучший порядок остановок: (суммарный вес, [индексы остановок]) или None, если
    пройти все остановки невозможно."""
    finish = n
    if n == 0:
        w = weight(START, finish, 0)
        return (w, []) if w is not None else None

    full = (1 << n) - 1
    inf = float("inf")
    dp = [[inf] * n for _ in range(full + 1)]
    parent = [[-2] * n for _ in range(full + 1)]

    for j in range(n):
        w = weight(START, j, 0)
        if w is not None:
            dp[1 << j][j] = w
            parent[1 << j][j] = START

    for mask in range(1, full + 1):
        for j in range(n):
            cur = dp[mask][j]
            if cur == inf:
                continue
            for k in range(n):
                if mask & (1 << k):
                    continue
                w = weight(j, k, mask)
                if w is None:
                    continue
                new_mask = mask | (1 << k)
                if cur + w < dp[new_mask][k]:
                    dp[new_mask][k] = cur + w
                    parent[new_mask][k] = j

    best, best_j = inf, None
    for j in range(n):
        if dp[full][j] == inf:
            continue
        w = weight(j, finish, full)
        if w is not None and dp[full][j] + w < best:
            best, best_j = dp[full][j] + w, j
    if best_j is None:
        return None

    order, mask, j = [], full, best_j
    while j != START:
        order.append(j)
        prev = parent[mask][j]
        mask ^= 1 << j
        j = prev
    return best, order[::-1]


def path_weight(order, n, weight):
    """Вес заданного порядка остановок (или None, если на пути есть ребро без веса)."""
    total, prev, mask = 0, START, 0
    for node in [*order, n]:
        w = weight(prev, node, mask)
        if w is None:
            return None
        total += w
        if node != n:
            mask |= 1 << node
        prev = node
    return total


def brute_force(n, weight):
    """Полный перебор — эталон для тестов."""
    best = None
    for order in permutations(range(n)):
        w = path_weight(order, n, weight)
        if w is not None and (best is None or w < best[0]):
            best = (w, list(order))
    return best


def solve_timed(stays, start, end, load, metric, *, order=None, override=None,
                allow_unpriced=False, earliest_arrival=False):
    """Минимальный вес по маске, последней остановке и дате следующего выезда."""
    n = len(stays)
    full = (1 << n) - 1
    states = {(0, START, start): ((0, 0), ())}

    for step in range(n + 1):
        edges = {}
        for mask, u, day in states:
            if mask == full:
                targets = (n,)
            elif order is not None:
                targets = (order[step],)
            else:
                targets = (v for v in range(n) if not mask & (1 << v))
            edges[mask, u, day] = [(u, v, day) for v in targets]
        offers = load(dict.fromkeys(edge for targets in edges.values() for edge in targets))
        next_states = {}
        for state, targets in edges.items():
            mask = state[0]
            cost, path = states[state]
            for u, v, day in targets:
                new_mask = full if v == n else mask | (1 << v)
                stay = 0 if v == n else stays[v]
                for offer in offers.get((u, v, day), ()):
                    if override is not None and step == override[0] and offer["mode"] != override[1]:
                        continue
                    unpriced = offer["price"] is None
                    if unpriced and not allow_unpriced:
                        continue
                    arrival = offer["arrival_day"]
                    if (end - arrival).days < stay:
                        continue
                    key = (new_mask, v, arrival + timedelta(days=stay))
                    new_cost = (cost[0] + unpriced, cost[1] + (offer[metric] or 0))
                    if key not in next_states or new_cost < next_states[key][0]:
                        next_states[key] = (new_cost, (*path, (u, v, day, offer)))
        if not next_states:
            return None
        states = next_states

    if earliest_arrival:
        winner = min(states, key=lambda key: (key[2], states[key][0]))
    else:
        winner = min(states, key=lambda key: (states[key][0], key[2]))
    return states[winner][1]
