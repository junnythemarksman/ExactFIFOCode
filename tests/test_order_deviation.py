"""Tests of the pair score D, ported from the reference implementation's unit tests.

The pins of test network 1 are reproduced from fresh runs, and the fast pair
count is checked against the reference double loop on random curves.
"""
from __future__ import annotations

import random

import pytest

from exactfifo import cli
from exactfifo.curves import CommodityCurves
from exactfifo.discretize import build_cell_graph
from exactfifo.metrics import order_deviation as od
from exactfifo.routing import Route, routes_for_demand
from exactfifo.scenarios import network_1


def approx(a: float, b: float) -> bool:
    return abs(a - b) < 1e-9


def route(links: list[int]) -> Route:
    return Route(origin=0, dest=0, nodes=[], links=links)


def test_arrival_time_inverts_and_interpolates():
    cum = [0.0, 10.0, 20.0]
    assert approx(od.arrival_time(cum, 0.0, 30.0), 0.0)
    assert approx(od.arrival_time(cum, 10.0, 30.0), 30.0)
    assert approx(od.arrival_time(cum, 5.0, 30.0), 15.0)
    assert approx(od.arrival_time(cum, 20.0, 30.0), 60.0)


def test_arrival_time_bounded_on_fp_noise_flat_segments():
    hi = 2.0 - 1e-9
    lo = hi - 2e-12
    cum = [0.0, lo, hi, 10.0]
    t = od.arrival_time(cum, 2.0, 1.0)
    assert t <= (len(cum) - 1) * 1.0 + 1e-12
    assert abs(t - 2.0) < 1e-9


def test_overtaking_fraction_full_swap_and_none():
    fast = [10.0, 10.0, 10.0]
    slow = [0.0, 0.0, 10.0]
    assert approx(od.overtaking_fraction(fast, slow, slow, fast, 1.0, 30.0), 1.0)
    assert approx(od.overtaking_fraction(fast, fast, slow, slow, 1.0, 30.0), 0.0)


def _swap_curves() -> CommodityCurves:
    fast = [10.0, 10.0, 10.0]
    slow = [0.0, 0.0, 10.0]
    return CommodityCurves(
        links=[1],
        n_routes=2,
        up={(1, 0): fast, (1, 1): slow},
        down={(1, 0): slow, (1, 1): fast},
        total_up={1: [10.0, 10.0, 20.0]},
        total_down={1: [0.0, 0.0, 20.0]},
    )


def test_fifo_order_deviation_flags_swap_and_is_symmetric():
    d = od.fifo_order_deviation(_swap_curves(), [route([1]), route([1])], 1.0, 30.0, 0.01)
    assert approx(d.network_max, 1.0)
    assert not d.fifo_ok
    assert list(d.per_pair) == [(0, 1)]


def test_totals_only_curves_are_refused():
    c = _swap_curves()
    c.up.clear()
    c.down.clear()
    with pytest.raises(ValueError, match="totals-only"):
        od.fifo_order_deviation(c, [route([1]), route([1])], 1.0, 30.0, 0.01)


def _random_curve(rng: random.Random, steps: int, total: float) -> list[float]:
    cuts = sorted(rng.uniform(0.0, total) for _ in range(steps - 2))
    return [0.0] + cuts + [total]


@pytest.mark.parametrize("seed", range(20))
def test_fast_count_equals_the_double_loop(seed):
    rng = random.Random(seed)
    steps = rng.randint(3, 12)
    r1_in, r2_in = _random_curve(rng, steps, rng.uniform(1, 8)), _random_curve(rng, steps, rng.uniform(1, 8))
    r1_out = [min(x, y) for x, y in zip(_random_curve(rng, steps, r1_in[-1]), r1_in)]
    r2_out = [min(x, y) for x, y in zip(_random_curve(rng, steps, r2_in[-1]), r2_in)]
    # Whole-tick values make ties at both ends common, which the tolerance must treat alike.
    if seed % 2:
        r1_in, r1_out, r2_in, r2_out = ([float(round(v)) for v in c] for c in (r1_in, r1_out, r2_in, r2_out))
    dv = rng.choice([0.5, 0.25, 0.1])
    a = od._samples(r1_in, r1_out, r1_in[-1], dv, 30.0)
    b = od._samples(r2_in, r2_out, r2_in[-1], dv, 30.0)
    assert od._inverted_pairs(a, b) == od._inverted_pairs_naive(a, b)


def test_fast_count_falls_back_on_unsorted_times():
    a = [(0.0, 60.0), (30.0, 30.0)]
    b = [(30.0, 0.0), (0.0, 90.0)]
    assert od._inverted_pairs(a, b) == od._inverted_pairs_naive(a, b) == 2


@pytest.mark.parametrize("step, count", [(0.25, 10), (0.0025000000000000005, 1000), (0.01, 37)])
def test_repeated_sum_matches_a_running_sum(step, count):
    acc = 0.0
    for _ in range(count):
        acc += step
    assert od._repeated_sum(step, count) == acc


@pytest.mark.parametrize(
    "variant, pin",
    [
        ("exact", network_1.expected.EXACT_ORDER_D),
        ("proportional", network_1.expected.COMMODITY_ORDER_D),
        ("afifo", network_1.expected.LEVEL2_ORDER_D),
    ],
)
def test_network_1_pins(variant, pin):
    net, demand = network_1.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    cc = cli._commodity(variant, g, demand, routes, network_1.NUM_STEPS, network_1.LINKS)
    d = od.fifo_order_deviation(cc, routes, network_1.DV, network_1.TICK_S, cli.ORDER_TOL)
    assert abs(d.network_max - pin) <= network_1.expected.TOL_4DP
