"""The worked examples of the paper, recomputed from its equations.

Tables 1 and 2 apply the match matrices to the old traffic components,
``[V Z] = [Y U] M`` (equation 14), and every row of ``M`` sums to one. Section
3.3 is the merge example: the tentative exiting flow components of each
in-cell (equation 16), the tentative breakpoints (21) and (22), their union
(23), the final flow components (24) and the match matrices (25). Section 3.4
continues it with ``k'`` and ``f'`` (26) and (28) and the matrices ``M_YZ``
(29). These checks do not run an engine. Time O(1).
"""
from __future__ import annotations

import pytest

from exactfifo._numerics import dedup_by, left_fold_sum

EPS = 1e-12


def close(a: float, b: float) -> bool:
    return abs(a - b) < EPS


def apply(rows: list[float], m: list[list[float]]) -> list[float]:
    """``[V Z] = [Y U] M`` for a dense match matrix given row by row."""
    return [left_fold_sum(r * row[j] for r, row in zip(rows, m)) for j in range(len(m[0]))]


def test_table_1_a_fifo_match_matrix():
    rows = [3.0, 4.0, 2.0, 5.0]
    m = [[1.0, 0.0, 0.0, 0.0], [0.5, 0.5, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
    for got, want in zip(apply(rows, m), [5.0, 2.0, 2.0, 5.0]):
        assert close(got, want)
    assert all(close(left_fold_sum(r), 1.0) for r in m)


def test_table_2_e_fifo_match_matrix():
    rows = [3.0, 4.0, 2.0, 5.0, 1.0, 6.0]
    m = [[0.0] * 7 for _ in range(6)]
    m[0][0] = 1.0
    m[1][1], m[1][2] = 0.25, 0.75
    m[2][3] = m[3][4] = m[4][5] = m[5][6] = 1.0
    for got, want in zip(apply(rows, m), [3.0, 1.0, 3.0, 2.0, 5.0, 1.0, 6.0]):
        assert close(got, want)
    assert all(close(left_fold_sum(r), 1.0) for r in m)
    for j in range(7):
        assert sum(1 for r in m if r[j] != 0.0) == 1, "E-FIFO: one non-zero entry per column"


def k_and_f(x: list[float], v: float) -> tuple[int, float]:
    """``k`` and ``f`` of equation (16): ``v = f * x_k + sum_{g<k} x_g`` with ``0 < f <= 1``."""
    acc = 0.0
    for g, xg in enumerate(x):
        if acc + xg >= v - EPS:
            return g + 1, (v - acc) / xg
        acc += xg
    raise AssertionError("exiting flow exceeds occupancy")


def tentative(x: list[float], k: int, f: float) -> list[float]:
    v = list(x[:k])
    v[k - 1] *= f
    return v


def breakpoints(v_hat: list[float], v: float) -> list[float]:
    out = [0.0]
    acc = 0.0
    for x in v_hat:
        acc += x
        out.append(acc / v)
    return out


def test_section_3_3_merge_example():
    v1, v2 = 12.0, 24.0
    x1 = [1.0, 4.0, 3.0, 4.0, 1.0, 6.0]
    x2 = [6.0, 4.0, 20.0, 5.0]
    k1, f1 = k_and_f(x1, v1)
    k2, f2 = k_and_f(x2, v2)
    assert (k1, k2) == (4, 3) and close(f1, 1.0) and close(f2, 0.7)
    vh1, vh2 = tentative(x1, k1, f1), tentative(x2, k2, f2)
    assert vh1 == [1.0, 4.0, 3.0, 4.0]
    assert all(close(a, b) for a, b in zip(vh2, [6.0, 4.0, 14.0]))
    t1, t2 = breakpoints(vh1, v1), breakpoints(vh2, v2)
    assert all(close(a, b) for a, b in zip(t1, [0.0, 1 / 12, 5 / 12, 8 / 12, 1.0]))
    assert all(close(a, b) for a, b in zip(t2, [0.0, 6 / 24, 10 / 24, 1.0]))

    theta = sorted(t1 + t2)
    dedup_by(theta, close)
    want = [0.0, 1 / 12, 3 / 12, 5 / 12, 8 / 12, 1.0]
    assert len(theta) == len(want) and all(close(a, b) for a, b in zip(theta, want))
    h = len(theta) - 1
    assert h == 5

    def fc(v):
        return [(b - a) * v for a, b in zip(theta, theta[1:])]

    fc1, fc2 = fc(v1), fc(v2)
    assert all(close(a, b) for a, b in zip(fc1, [1.0, 2.0, 2.0, 3.0, 4.0]))
    assert all(close(a, b) for a, b in zip(fc2, [2.0, 4.0, 4.0, 6.0, 8.0]))

    def idx(t):
        return next(i for i, s in enumerate(theta) if close(s, t))

    def m_yv(x, tb, v):
        return [
            [v[col - 1] / xg if g + 1 < len(tb) and idx(tb[g]) < col <= idx(tb[g + 1]) else 0.0 for col in range(1, h + 1)]
            for g, xg in enumerate(x)
        ]

    want1 = [[1, 0, 0, 0, 0], [0, 0.5, 0.5, 0, 0], [0, 0, 0, 1, 0], [0, 0, 0, 0, 1], [0] * 5, [0] * 5]
    want2 = [[1 / 3, 2 / 3, 0, 0, 0], [0, 0, 1, 0, 0], [0, 0, 0, 0.3, 0.4], [0] * 5]
    for row, w in zip(m_yv(x1, t1, fc1), want1):
        assert all(close(a, b) for a, b in zip(row, w)), row
    for row, w in zip(m_yv(x2, t2, fc2), want2):
        assert all(close(a, b) for a, b in zip(row, w)), row


@pytest.mark.parametrize("g_count,kprime,fprime,want", [
    (6, 4, 0.0, [[0, 0], [0, 0], [0, 0], [0, 0], [1, 0], [0, 1]]),
    (4, 2, 0.7, [[0, 0], [0, 0], [0.3, 0], [0, 1]]),
])
def test_section_3_4_continuation(g_count, kprime, fprime, want):
    kp = lambda k, f: k - 1 if f < 1.0 - EPS else k  # noqa: E731
    fp = lambda f: f if f < 1.0 - EPS else 0.0  # noqa: E731
    assert (kp(4, 1.0), kp(3, 0.7)) == (4, 2)
    assert close(fp(1.0), 0.0) and close(fp(0.7), 0.7)
    rows = []
    for g in range(1, g_count + 1):
        row = [0.0, 0.0]
        for j in range(2):
            gp = j + 1
            if g == kprime + 1 and gp == 1:
                row[j] = 1.0 - fprime
            elif gp > 1 and gp + kprime == g:
                row[j] = 1.0
        rows.append(row)
    assert all(close(a, b) for r, w in zip(rows, want) for a, b in zip(r, w))
