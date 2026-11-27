"""The A-FIFO model (FIFO level 2): the end-of-step merge and its effect on test network 2.

Ported from the reference implementation. On test network 2 over 100 steps the
largest difference in a cell's exiting volume between A-FIFO and the exact
engine is 4.1234 vehicles, first reached at step 17 on cell 201 and carried
downstream one cell per step to cell 300. The A-FIFO model also exits less
traffic, because a merged component blocks as one unit at a diverge. The
values are pins of the reference run.
"""
from __future__ import annotations

from collections import deque

import pytest

from exactfifo._numerics import rust_sum
from exactfifo.afifo_ctm import AFifoCtm, Level, coalesce_cell
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.components import Cohort, TrafficComponent
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import test_network_1
from exactfifo.scenarios.test_network_2 import Cfg, build


def grp(id: int, parts: list[tuple[int, float]]) -> TrafficComponent:
    return TrafficComponent(id, 0.0, 1.0, [Cohort(r, s) for r, s in parts])


def by_route(g: TrafficComponent) -> list[tuple[int, float]]:
    return sorted((c.route, c.size) for c in g.cohorts)


def test_coalesce_merges_this_ticks_arrivals_into_one_layer():
    cell = deque([grp(1, [(0, 5.0)]), grp(2, [(0, 30.0)]), grp(3, [(1, 10.0)])])
    assert coalesce_cell(cell, {2, 3}) == 1
    assert len(cell) == 2
    assert cell[0].id == 1 and abs(cell[0].size() - 5.0) < 1e-9
    g = cell[1]
    assert g.id == 2 and abs(g.size() - 40.0) < 1e-9
    r = by_route(g)
    assert len(r) == 2 and abs(r[0][1] - 30.0) < 1e-9 and abs(r[1][1] - 10.0) < 1e-9


def test_coalesce_leaves_earlier_tick_layers_separate():
    cell = deque([grp(1, [(0, 30.0)]), grp(2, [(1, 10.0)])])
    assert coalesce_cell(cell, set()) == 0
    assert len(cell) == 2


def test_coalesce_merges_several_arrivals_including_same_route():
    cell = deque([grp(1, [(0, 1.0)]), grp(2, [(1, 2.0)]), grp(3, [(0, 3.0)]), grp(4, [(2, 4.0)]), grp(5, [(1, 5.0)])])
    assert coalesce_cell(cell, {1, 2, 3, 4, 5}) == 4
    assert len(cell) == 1 and abs(cell[0].size() - 15.0) < 1e-9
    r = by_route(cell[0])
    assert len(r) == 3
    assert abs(r[0][1] - 4.0) < 1e-9 and abs(r[1][1] - 7.0) < 1e-9 and abs(r[2][1] - 4.0) < 1e-9
    assert [c.route for c in cell[0].cohorts] == [0, 1, 2], "routes stay in ascending order"


def test_level2_moves_the_same_totals_as_the_exact_engine_on_network_1():
    net, demand = test_network_1.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    params = LoadParams(40)
    ex, _ = ExactFifoCtm().load_commodity(g, demand, routes, params, test_network_1.LINKS, CollectingSink())
    l2, _ = AFifoCtm(Level.L2).load_commodity(g, demand, routes, params, test_network_1.LINKS, CollectingSink())
    assert abs(ex.cumulative_exited - l2.cumulative_exited) < 1e-9
    assert abs(ex.cumulative_injected - l2.cumulative_injected) < 1e-9


def test_level3_runs_and_conserves_mass():
    net, demand = test_network_1.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    sink = CollectingSink()
    summ, _, rep = AFifoCtm(Level.L3).load_commodity_growth(
        g, demand, routes, LoadParams(test_network_1.NUM_STEPS), test_network_1.LINKS, sink
    )
    inn = rust_sum(c.occupancy for c in sink.steps[-1].cells)
    assert abs(inn + summ.cumulative_exited - summ.cumulative_injected) < 1e-9
    assert rep.max_layers_per_cell >= 1 and rep.mean_layers_per_cell <= rep.mean_layers_per_occupied_cell


# Comparison with the exact engine on test network 2 over 100 steps.

CELL_300 = 300
GATE_STEPS = 100
WAVE = [(201, 17), (2003, 18), (300, 19), (301, 20)]

A_MAX = 4.123_368_619_026_911
A_TICK, A_CELL = 17, 201
A_MAX_AT_300, A_TICK_AT_300 = 4.123_368_619_026_902, 19
B_MAX, B_TICK, B_CELL = 3.789_284_252_930_524_4, 18, 2003
A_TOTAL_GAP = 64.167_019_259_963_13
A_EXITED_GAP = 2.721_467_319_105_159
E_PEAK_AT_300 = 23.574_729_288_592_657
A_PEAK_AT_300 = 21.031_746_031_746_03
E_TV_AT_300 = 105.415_147_800_442_91
A_TV_AT_300 = 26.183_999_122_607_54
PIN_EPS = 1e-9
TOTAL_GAP_REL = 1e-9


def compare(cfg: Cfg, waypoints):
    net, routes, demand = build(cfg)
    g = build_cell_graph(net)
    links = [l.id for l in net.links() if not l.is_dummy]
    params = LoadParams(GATE_STEPS)
    se, sa = CollectingSink(), CollectingSink()
    sum_e, _ = ExactFifoCtm().load_commodity(g, demand, routes, params, links, se)
    sum_a, _ = AFifoCtm(Level.L2).load_commodity(g, demand, routes, params, links, sa)

    def cell_of(link):
        found = [i for i, c in enumerate(g.cells) if c.link == link]
        return found[0] if len(found) == 1 else None

    r = dict(max=0.0, tick=0, cell=0, max300=0.0, tick300=0, total_e=0.0, total_a=0.0)
    for t, (a, b) in enumerate(zip(se.steps, sa.steps)):
        for c, (ca, cb) in enumerate(zip(a.cells, b.cells)):
            r["total_e"] += ca.outflow
            r["total_a"] += cb.outflow
            diff = abs(ca.outflow - cb.outflow)
            if diff > r["max"]:
                r["max"], r["tick"], r["cell"] = diff, t, g.cells[c].link
            if g.cells[c].link == CELL_300 and diff > r["max300"]:
                r["max300"], r["tick300"] = diff, t
    r["occ_e"] = rust_sum(c.occupancy for c in se.steps[-1].cells)
    r["occ_a"] = rust_sum(c.occupancy for c in sa.steps[-1].cells)
    r["sum_e"] = (sum_e.cumulative_injected, sum_e.cumulative_exited)
    r["sum_a"] = (sum_a.cumulative_injected, sum_a.cumulative_exited)
    r["wave"] = [
        abs(se.steps[t].cells[cell_of(l)].outflow - sa.steps[t].cells[cell_of(l)].outflow) for l, t in waypoints
    ]
    r["chain"] = bool(waypoints) and all(
        cell_of(w0[0]) is not None
        and cell_of(w1[0]) is not None
        and w1[1] == w0[1] + 1
        and cell_of(w1[0]) in g.succ[cell_of(w0[0])]
        for w0, w1 in zip(waypoints, waypoints[1:])
    )
    r["series"] = ([s.cells[cell_of(CELL_300)].outflow for s in se.steps],
                   [s.cells[cell_of(CELL_300)].outflow for s in sa.steps])
    return r


@pytest.fixture(scope="module")
def variant_a():
    return compare(Cfg.faithful(False), WAVE)


def test_level2_vs_exact_max_cell_divergence(variant_a):
    a = variant_a
    b = compare(Cfg.faithful(True), [])
    assert 0.5 < a["max"] < 50.0 and b["max"] > 0.5
    assert a["tick"] < 80 and b["tick"] < 80
    assert a["chain"]
    for d in a["wave"]:
        assert abs(d - a["max"]) < 1e-13
    assert a["sum_e"][0] == a["sum_a"][0]
    assert abs(a["max"] - A_MAX) < PIN_EPS
    assert (a["tick"], a["cell"]) == (A_TICK, A_CELL)
    assert abs(a["max300"] - A_MAX_AT_300) < PIN_EPS and a["tick300"] == A_TICK_AT_300
    assert abs(a["max300"] - a["max"]) < 1e-13
    assert abs(b["max"] - B_MAX) < PIN_EPS and (b["tick"], b["cell"]) == (B_TICK, B_CELL)
    gap = a["total_e"] - a["total_a"]
    assert abs(gap - A_TOTAL_GAP) < TOTAL_GAP_REL * abs(A_TOTAL_GAP)
    assert abs((a["sum_e"][1] - a["sum_a"][1]) - A_EXITED_GAP) < PIN_EPS


def test_totals_differ_because_diverge_blocking_is_per_group(variant_a):
    a = variant_a
    held_back = a["sum_e"][1] - a["sum_a"][1]
    extra = a["occ_a"] - a["occ_e"]
    assert a["sum_e"][0] == a["sum_a"][0]
    assert held_back > 0.0
    assert abs(extra - held_back) < 1e-9


def test_cell_300_exit_flows(variant_a):
    e, a = variant_a["series"]
    tv = lambda v: rust_sum(abs(y - x) for x, y in zip(v, v[1:]))  # noqa: E731
    assert abs(max(e) - E_PEAK_AT_300) < PIN_EPS
    assert abs(max(a) - A_PEAK_AT_300) < PIN_EPS
    assert abs(tv(e) - E_TV_AT_300) < PIN_EPS
    assert abs(tv(a) - A_TV_AT_300) < PIN_EPS
    assert tv(e) > tv(a)
