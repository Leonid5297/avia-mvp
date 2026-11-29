"""Хелд-Карп (bitmask DP) с фиксированными стартом и финишем.

Чистая функция без Django: вес ребра приходит снаружи. Узлы-остановки нумеруются
0..n-1; START = -1 и FINISH = n обозначают старт и финиш.

Вес ребра зависит от множества уже посещённых остановок (от него зависит дата
вылета: дни пребывания накапливаются), поэтому weight принимает маску:

    weight(u, v, mask) -> число | None

`mask` — битовая маска остановок, посещённых к моменту вылета из `u` (включая `u`;
для START — 0). None означает «ребра нет» (нет билетов).
"""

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
