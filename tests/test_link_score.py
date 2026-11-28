"""Tests for the link score."""
import logging
import math

import pytest

from exactfifo.curves import CommodityCurves
from exactfifo.metrics.link_score import LinkDeviation, _network_summary, fifo_deviation
from metric_fixtures import from_vehicles, single_link


def synth(up, down):
    """One link (id 7), two routes, four steps."""
    u, d = {}, {}
    tu, td = [0.0] * 4, [0.0] * 4
    for i, v in up:
        for t in range(4):
            tu[t] += v[t]
        u[(7, i)] = list(v)
    for i, v in down:
        for t in range(4):
            td[t] += v[t]
        d[(7, i)] = list(v)
    return CommodityCurves(links=[7], n_routes=2, up=u, down=d, total_up={7: tu}, total_down={7: td})


def synth_link(routes, n_routes):
    cc, _ = single_link([(a, b) for _, a, b in routes], link=7, n_routes=n_routes)
    return cc


def test_perfect_fifo_reads_zero():
    up = [(0, [1.0, 2.0, 2.0, 2.0]), (1, [1.0, 2.0, 2.0, 2.0])]
    down = [(0, [0.0, 1.0, 2.0, 2.0]), (1, [0.0, 1.0, 2.0, 2.0])]
    dev = fifo_deviation(synth(up, down), 0.5, 30.0)
    assert dev.network_max < 1e-9
    assert dev.network_max <= 1.0 + 1e-9


def test_reordered_exit_reads_positive():
    # Route 0 enters first and leaves last.
    up = [(0, [2.0, 2.0, 2.0, 2.0]), (1, [0.0, 2.0, 2.0, 2.0])]
    down = [(0, [0.0, 0.0, 0.0, 2.0]), (1, [0.0, 0.0, 2.0, 2.0])]
    dev = fifo_deviation(synth(up, down), 0.5, 30.0)
    assert dev.network_max > 0.2
    assert dev.network_max <= 1.0 + 1e-9


def test_tt_spread_reflects_route_travel_time_difference():
    cc = synth_link(
        [
            (0, [1.0] * 6, [0.0, 0.0, 1.0, 1.0, 1.0, 1.0]),
            (1, [0.0, 1.0, 1.0, 1.0, 1.0, 1.0], [0.0, 0.0, 0.0, 0.0, 0.0, 1.0]),
        ],
        2,
    )
    link = fifo_deviation(cc, 0.5, 30.0).per_link[7]
    assert abs(link.max_tt_spread_s - 60.0) < 1e-9


def test_single_route_link_has_zero_tt_spread():
    cc = synth_link([(0, [1.0] * 4, [0.0, 0.0, 1.0, 1.0])], 1)
    assert abs(fifo_deviation(cc, 0.5, 30.0).per_link[7].max_tt_spread_s) < 1e-9


def test_totals_only_curves_are_refused():
    cc = synth([(0, [1.0] * 4)], [(0, [0.0, 1.0, 1.0, 1.0])])
    cc.up.clear()
    cc.down.clear()
    with pytest.raises(ValueError, match="no route order can be read"):
        fifo_deviation(cc, 0.5, 30.0)


# Worked example with six vehicles and one crossing under two route mixes.
HORIZON = 10


def _score(rs):
    cc, _ = single_link([from_vehicles(a, HORIZON) for a in rs])
    return fifo_deviation(cc, 0.5, 30.0).network_max


def test_the_same_crossing_under_two_mixtures():
    a = _score([[(1, 3), (1, 3), (1, 4), (1, 4), (1, 6)], [(2, 5)]])
    b = _score([[(1, 4)], [(2, 3), (2, 5), (2, 6), (2, 7), (2, 8)]])
    assert abs(a - 0.033_333_333_333) < 1e-9
    assert abs(b - 0.269_444_444_444) < 1e-9
    assert b / a > 8.0


def test_traffic_that_meets_nobody_lowers_the_link_score():
    want = {0: 0.033_333_333_333, 5: 0.009_090_909_091, 15: 0.002_380_952_381}
    for k, w in want.items():
        a = [(1, 1)] * k + [(1, 3), (1, 3), (1, 4), (1, 4), (1, 6)]
        assert abs(_score([a, [(2, 5)]]) - w) < 1e-9


@pytest.mark.parametrize("dv", [0.0, -0.5, float("nan"), float("inf")])
def test_spacing_must_be_positive_and_finite(dv):
    cc = synth([(0, [1.0, 2.0, 2.0, 2.0])], [(0, [0.0, 1.0, 2.0, 2.0])])
    with pytest.raises(ValueError, match="dv"):
        fifo_deviation(cc, dv, 30.0)


@pytest.mark.parametrize("tick", [0.0, -30.0, float("nan"), float("inf")])
def test_clock_tick_must_be_positive_and_finite(tick):
    cc = synth([(0, [1.0, 2.0, 2.0, 2.0])], [(0, [0.0, 1.0, 2.0, 2.0])])
    with pytest.raises(ValueError, match="clock_tick_s"):
        fifo_deviation(cc, 0.5, tick)


def test_link_totals_that_disagree_with_the_routes_are_refused():
    cc = synth([(0, [1.0, 2.0, 2.0, 2.0])], [(0, [0.0, 1.0, 2.0, 2.0])])
    cc.total_up[7][1] += 1.0
    with pytest.raises(ValueError, match="total"):
        fifo_deviation(cc, 0.5, 30.0)


@pytest.mark.parametrize("where", ["up", "down"])
def test_a_route_curve_that_is_not_finite_is_refused(where):
    cc = synth([(0, [1.0, 2.0, 2.0, 2.0])], [(0, [0.0, 1.0, 2.0, 2.0])])
    getattr(cc, where)[(7, 0)][2] = float("nan")
    with pytest.raises(ValueError, match="not finite"):
        fifo_deviation(cc, 0.5, 30.0)


def test_a_decreasing_route_curve_is_refused():
    cc = synth([(0, [1.0, 2.0, 1.0, 2.0])], [(0, [0.0, 1.0, 1.0, 1.0])])
    with pytest.raises(ValueError, match="decreases"):
        fifo_deviation(cc, 0.5, 30.0)


@pytest.mark.parametrize("dv", [1e-9, 1e-10])
def test_a_spacing_at_or_below_the_crossing_tolerance_is_refused(dv):
    # The entry total is 0 in step 0, so a count of 1e-9 or less would be read
    # in step 0 and divide by an entry count of 0.
    cc = synth([(0, [0.0, 2.0, 2.0, 2.0])], [(0, [0.0, 0.0, 2.0, 2.0])])
    with pytest.raises(ValueError, match="dv"):
        fifo_deviation(cc, dv, 30.0)


def test_a_spacing_above_the_link_volume_warns(caplog):
    cc = synth([(0, [1.0, 2.0, 2.0, 2.0])], [(0, [0.0, 1.0, 2.0, 2.0])])
    with caplog.at_level(logging.WARNING, logger="calc.verify"):
        dev = fifo_deviation(cc, 5.0, 30.0)
    assert dev.per_link[7].composition_tv == 0.0
    assert any("exceeds" in rec.getMessage() and rec.levelno == logging.WARNING for rec in caplog.records)


def test_network_max_propagates_nan_like_network_mean():
    per_link = {
        1: LinkDeviation(composition_tv=0.2, max_tt_spread_s=0.0, volume=1.0),
        2: LinkDeviation(composition_tv=float("nan"), max_tt_spread_s=0.0, volume=1.0),
    }
    network_max, network_mean = _network_summary(per_link)
    assert math.isnan(network_max) and math.isnan(network_mean)
