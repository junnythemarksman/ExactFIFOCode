"""Behavior of the exact engine on test network 2, a loop with four overlapping routes.

Ported from the reference implementation's tests of this fixture. The growth of
the number of traffic components is checked through the growth recorder, and
the queues behind the two bottlenecks through the cell occupancies.
"""
from __future__ import annotations

import math

from exactfifo._numerics import left_fold_sum
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm, GrowthReport
from exactfifo.exact.record import SplitCause
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.scenarios.network_2 import Cfg, build
from exactfifo.scenarios.network_2 import expected as exp

EPS = 1e-9


def run(cfg: Cfg, num_steps: int) -> tuple[GrowthReport, CollectingSink, object]:
    net, routes, demand = build(cfg)
    g = build_cell_graph(net)
    assert len(g.cells) == exp.CELLS_VARIANT_A + (2 if cfg.variant_b else 0), "one engine cell per link"
    sink = CollectingSink()
    _, report = ExactFifoCtm().load_growth(g, demand, routes, LoadParams(num_steps), sink)
    return report, sink, g


def cell_of(g, link: int) -> int:
    return next(i for i, c in enumerate(g.cells) if c.link == link)


def test_growth_at_80_steps():
    report, _, _ = run(Cfg.faithful(False), 80)
    assert report.accounting_closes()
    ev = lambda c: report.events_by_cause.get(c, 0)  # noqa: E731
    dv = lambda c: report.delta_by_cause.get(c, 0)  # noqa: E731
    assert ev(SplitCause.MERGE) > 0
    assert ev(SplitCause.DIVERGE) > 0
    assert ev(SplitCause.COMBINED) == 0, "no general intersection in this network"
    assert dv(SplitCause.DIVERGE) != 0 or dv(SplitCause.MERGE) != 0
    assert report.per_tick[-1].population > report.per_tick[40].population
    assert report.per_tick[79].population == exp.FAITHFUL_POP_T79


def test_growth_is_robust_to_the_merge_share_reading():
    report, _, _ = run(Cfg.faithful(True), 80)
    assert report.accounting_closes()
    assert report.per_tick[-1].population > report.per_tick[40].population


def test_growth_continues_at_extended_horizon():
    report, _, _ = run(Cfg.faithful(False), 400)
    assert report.accounting_closes()
    p = lambda t: report.per_tick[t].population  # noqa: E731
    assert p(399) > p(240) > p(79)
    assert (p(79), p(200), p(399)) == (exp.FAITHFUL_POP_T79, exp.FAITHFUL_POP_T200, exp.FAITHFUL_POP_T399)


def test_bench_pair_irrational_vs_rational_transition():
    irr, _, _ = run(Cfg.bench(False), 400)
    rat, _, _ = run(Cfg.bench(True), 400)
    assert irr.accounting_closes() and rat.accounting_closes()
    pi = lambda r, t: r.per_tick[t].population  # noqa: E731
    assert pi(irr, 79) > 54 and pi(rat, 79) > 54
    assert (pi(irr, 200), pi(irr, 399)) == exp.BENCH_IRR
    assert (pi(rat, 200), pi(rat, 399)) == exp.BENCH_RAT


def test_bench_saturated_bounded_ring():
    report, _, _ = run(Cfg(False, True, False, 5.0, (10.0, 5.0)), 400)
    assert report.accounting_closes()
    p = lambda t: report.per_tick[t].population  # noqa: E731
    assert (p(79), p(200), p(399)) == (exp.FAITHFUL_POP_T79, exp.FAITHFUL_POP_T200, exp.FAITHFUL_POP_T399)


def test_bottleneck_cells_fill_under_capacity_shares():
    _, sink, g = run(Cfg.faithful(False), 100)
    occ = lambda link, t: sink.steps[t].cells[cell_of(g, link)].occupancy  # noqa: E731
    at_70 = [t for t in range(100) if abs(occ(4003, t) - 70.0) < EPS]
    assert at_70 == list(range(16, 33))
    assert all(occ(4003, t) <= 70.0 + EPS for t in range(100))
    assert occ(4003, 99) < 20.0
    for link in (307, 701):
        assert abs(occ(link, 49) - 25.0) < EPS
        assert abs(occ(link, 99) - 200.0 / 3.0) < EPS
        c = cell_of(g, link)
        for t in range(59, 99):
            assert abs(occ(link, t + 1) - occ(link, t) - 5.0 / 6.0) < EPS
            assert abs(sink.steps[t].cells[c].inflow - 5.0) < EPS
            assert abs(sink.steps[t].cells[c].outflow - 25.0 / 6.0) < EPS


def test_excess_demand_queues_on_the_origin_links():
    _, sink, g = run(Cfg.faithful(False), 400)
    occ = lambda link, t: sink.steps[t].cells[cell_of(g, link)].occupancy  # noqa: E731
    for link in (307, 701, 306, 700):
        assert all(abs(occ(link, t) - (75.0 - 25.0 / 6.0)) < EPS for t in range(150, 400))
    for link in (101, 501):
        c = cell_of(g, link)
        assert all(abs(sink.steps[t].cells[c].outflow - 125.0 / 6.0) < EPS for t in range(150, 400))
    for link in (1, 100, 101, 5, 500, 501):
        assert all(abs(occ(link, t) - (75.0 - 125.0 / 6.0)) < EPS for t in range(150, 400))
    for link in (4003, 2007):
        assert all(occ(link, t) < 50.0 for t in range(60, 400))
    for link in (901, 1001):
        assert math.isinf(g.cells[cell_of(g, link)].n_max)
        assert all(occ(link, t + 1) > occ(link, t) for t in range(199, 399))
        assert occ(link, 399) - occ(link, 199) > 400.0
    _, sink_b, g_b = run(Cfg.bench(False), 400)
    for c in range(len(g_b.cells)):
        assert abs(sink_b.steps[399].cells[c].occupancy - sink_b.steps[199].cells[c].occupancy) < 1e-6


def test_mass_is_conserved_every_step():
    net, routes, demand = build(Cfg.faithful(False))
    g = build_cell_graph(net)
    sink = CollectingSink()
    summ = ExactFifoCtm().load(g, net, demand, routes, LoadParams(100), sink)
    sinks = [c for c in range(len(g.cells)) if g.is_sink(c)]
    exited = sum(left_fold_sum(s.cells[c].outflow for c in sinks) for s in sink.steps)
    assert abs(exited - summ.cumulative_exited) < 1e-6
    inn = left_fold_sum(c.occupancy for c in sink.steps[-1].cells)
    assert abs(inn + summ.cumulative_exited - summ.cumulative_injected) < 1e-6
