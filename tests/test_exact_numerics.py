"""Tests of the exact engine's float tolerances and its dust policy.

Each test reproduces one defect found in review. It failed before the fix and
passes after it.
"""
from __future__ import annotations

import random
from collections import deque

from exactfifo._numerics import DUST, dust_level, left_fold_sum
from exactfifo.exact.components import Cohort, IdMinter, TrafficComponent
from exactfifo.exact.diverge import diverge_emit
from exactfifo.exact.release import remove_for_cell


def grp(id: int, cohorts: list[tuple[int, float]]) -> TrafficComponent:
    return TrafficComponent(id, 0.0, 30.0, [Cohort(r, s) for r, s in cohorts])


def test_dust_level_is_relative_with_a_floor():
    assert dust_level(0.0) == DUST and dust_level(0.5) == DUST
    assert dust_level(5000.0) == 5000.0 * DUST
    assert dust_level(float("inf")) == DUST and dust_level(float("nan")) == DUST


# Finding 6. Releasing a whole large queue must not cut a spurious fragment.


def test_release_of_whole_large_queue_cuts_no_fragment():
    rng = random.Random(2)
    for _ in range(2000):
        n = rng.randint(2, 60)
        occ = 10 ** rng.uniform(3, 4)
        q = deque(grp(i + 1, [(r, rng.random() * occ / n) for r in range(3)]) for i in range(n))
        y = left_fold_sum(g.size() for g in q)
        stage = remove_for_cell(q, y, 30.0, IdMinter(1000))
        assert not q and not stage.edges and stage.tick_boundary_delta == 0
        assert not stage.pruned


# Finding 7. Dropped and pruned components report their mass.


def test_prune_reports_mass_of_popped_dust_front():
    q = deque([grp(1, [(0, 5.0)]), grp(2, [(0, 1e-12), (1, 1e-12)])])
    stage = remove_for_cell(q, 5.0, 30.0, IdMinter(10))
    assert stage.pruned == [(2, 2e-12)] and stage.prune_delta == -1 and not q


def test_dropped_component_records_its_mass():
    from exactfifo.exact.engine import ExactFifoCtm, FlowRecorder
    from exactfifo.exact.record import SplitCause
    from test_exact_units import corridor
    from exactfifo.demand import DemandProfile, OdDemand
    from exactfifo.loader import CollectingSink, LoadParams
    from exactfifo.routing import routes_for_demand

    net, g = corridor()
    d = DemandProfile([OdDemand(100, 105, [1e-13, 5.0, 1e-13])])
    routes = routes_for_demand(net, d)

    class Terminals(FlowRecorder):
        def __init__(self):
            self.seen = []

        def on_terminal(self, id, tick, cause, mass):
            self.seen.append((cause, mass))

    rec = Terminals()
    ExactFifoCtm().run(g, d, routes, LoadParams(20), CollectingSink(), rec)
    dropped = [m for c, m in rec.seen if c in (SplitCause.DROPPED, SplitCause.PRUNE)]
    assert dropped and all(m > 0.0 for m in dropped)
    assert all(m > 0.0 for c, m in rec.seen if c == SplitCause.DEPARTURE)


# Finding 3. A diverge that releases a component whole counts all of it.


def test_diverge_whole_release_counts_whole_component():
    q = deque([grp(1, [(0, 1000.0)])])
    d = diverge_emit(q, {0: 2}, 1000.0 * (1 - 5e-10), {2: 1e9}, 30.0, 0)
    assert not q
    assert d.y_total == 1000.0
    assert left_fold_sum(g.size() for g in d.per_out[2]) == 1000.0


def test_sink_terminal_mass_agrees_with_counted_outflow():
    from exactfifo.exact.engine import ExactFifoCtm, FlowRecorder
    from exactfifo.exact.record import SplitCause
    from test_exact_units import corridor, sink_cells
    from exactfifo.demand import DemandProfile, OdDemand
    from exactfifo.loader import CollectingSink, LoadParams
    from exactfifo.routing import routes_for_demand

    net, g = corridor()
    sinks = set(sink_cells(g))
    d = DemandProfile([OdDemand(100, 105, [5.0])])
    routes = routes_for_demand(net, d)

    class Rec(FlowRecorder):
        def __init__(self):
            self.departed = {}
            self.terminal = {}

        def on_tick_end(self, t, tick_s, cells):
            # Give every component waiting at a sink a dust cohort.
            for c in sinks:
                for comp in cells[c]:
                    if len(comp.cohorts) == 1:
                        comp.cohorts.append(Cohort(1, 1e-13))

        def on_departure(self, id, cell, per_route):
            if cell in sinks:
                self.departed[id] = left_fold_sum(v for _, v in per_route)

        def on_terminal(self, id, tick, cause, mass):
            if cause == SplitCause.DEPARTURE:
                self.terminal[id] = mass

    rec = Rec()
    summ = ExactFifoCtm().run(g, d, routes, LoadParams(40), CollectingSink(), rec)
    assert rec.terminal and rec.terminal == rec.departed
    assert abs(left_fold_sum(rec.terminal.values()) - summ.cumulative_exited) < 1e-12


# Finding 1. Dust bound for a full out-cell does not block a general intersection.


def test_general_intersection_dust_to_full_exit_does_not_block():
    from types import SimpleNamespace
    from exactfifo.exact.general import compute_combined_stage

    inf = float("inf")
    graph = SimpleNamespace(cells=[SimpleNamespace(q_max=q, n_max=n) for q, n in
                                   [(10, 100), (10, 100), (10, inf), (10, 5.0)]])
    i1 = deque([grp(1, [(0, 5.0), (1, 1e-13)])])
    occ = [5.0 + 1e-13, 0.0, 0.0, 5.0]
    st = compute_combined_stage([0, 1], [2, 3], [i1, deque()], occ, graph, {0: {0: 2, 1: 3}, 1: {}}, 30.0,
                                IdMinter(1))
    pushed = [(oc, g.size()) for oc, g, _, _ in st.pushes]
    assert pushed == [(2, 5.0)] and not i1


def test_general_intersection_offer_below_eps_still_moves():
    from types import SimpleNamespace
    from exactfifo.exact.general import compute_combined_stage

    graph = SimpleNamespace(cells=[SimpleNamespace(q_max=10.0, n_max=100.0) for _ in range(4)])
    i1 = deque([grp(1, [(0, 5e-10)])])
    occ = [5e-10, 0.0, 0.0, 0.0]
    st = compute_combined_stage([0, 1], [2, 3], [i1, deque()], occ, graph, {0: {0: 2}, 1: {}}, 30.0, IdMinter(1))
    assert [oc for oc, _, _, _ in st.pushes] == [2] and not i1


# Finding 2. A connector in-cell gets a finite priority at a general intersection.


def test_oriented_partition_finitizes_connector_priority():
    from exactfifo.exact.general import oriented_partition
    from exactfifo.node_model import effective_priorities, node_flows

    inf = float("inf")
    part = oriented_partition([{0: 10.0}, {0: 10.0}], {0: 10.0}, [inf, 10.0], {0: 10.0})
    merge = node_flows([10.0, 10.0], [[1.0], [1.0]], [10.0], effective_priorities([inf, 10.0], 10.0))
    assert [row[0] for row in part] == [merge[0][0], merge[1][0]] == [5.0, 5.0]


# Finding 4. The merge keeps every part and moves dust instead of emitting it.


def test_merge_keeps_part_narrower_than_breakpoint_tolerance():
    from exactfifo.exact.merge import merge_breakpoint_split

    a = [TrafficComponent(1, 0.0, 15.0, [Cohort(0, 5.0)]),
         TrafficComponent(2, 15.0, 15.0 + 5e-10, [Cohort(0, 1.0)]),
         TrafficComponent(3, 15.0 + 5e-10, 30.0, [Cohort(0, 5.0)])]
    out = merge_breakpoint_split([a], 30.0)
    assert abs(left_fold_sum(g.size() for g in out) - 11.0) < 1e-9
    assert [g.size() for g in out][1] == 1.0  # the narrow part keeps its place in time order


def test_merge_moves_dust_cohorts_to_the_parts_main_window():
    from exactfifo.exact.merge import merge_breakpoint_split

    a = [TrafficComponent(1, 0.0, 30.0 - 1e-8, [Cohort(0, 10.0)]),
         TrafficComponent(2, 30.0 - 1e-8, 30.0, [Cohort(0, 1e-9)])]
    b = [TrafficComponent(3, 0.0, 30.0, [Cohort(1, 1e-6)])]
    out = merge_breakpoint_split([a, b], 30.0)
    assert all(c.size > DUST for g in out for c in g.cohorts)
    total = left_fold_sum(g.size() for g in out)
    assert abs(total - (10.0 + 1e-9 + 1e-6)) < 1e-15


# Finding 5. Results do not depend on the length of the clock tick.


def test_network_2_results_do_not_depend_on_clock_tick():
    from exactfifo import _debug
    from exactfifo.discretize import build_cell_graph
    from exactfifo.exact.engine import ExactFifoCtm, FlowRecorder
    from exactfifo.loader import CollectingSink, LoadParams
    from exactfifo.scenarios.network_2 import Cfg, build

    net, routes, demand = build(Cfg.faithful(False))

    def run(tick):
        g = build_cell_graph(net)
        g.clock_tick_s = tick
        sink = CollectingSink()
        summ = ExactFifoCtm().run(g, demand, routes, LoadParams(200), sink, FlowRecorder())
        return sink.steps, summ

    was = _debug.DEBUG
    _debug.set_debug(True)  # turns on the per-step and per-merge mass checks
    try:
        ref, ref_summ = run(30.0)
        for tick in (1e-6, 1e4):
            steps, summ = run(tick)
            assert abs(summ.cumulative_exited - ref_summ.cumulative_exited) < 1e-9
            for sa, sb in zip(ref, steps):
                for a, b in zip(sa.cells, sb.cells):
                    assert abs(a.occupancy - b.occupancy) < 1e-9 and abs(a.outflow - b.outflow) < 1e-9
    finally:
        _debug.set_debug(was)
