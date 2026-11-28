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
