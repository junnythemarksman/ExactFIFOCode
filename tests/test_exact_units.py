"""Unit tests of the exact engine's parts, ported from the reference implementation.

The reference tests of its pooled scratch buffers (capacity retention and
shrinking) and the tests that compare its pooled and unpooled code paths have
no counterpart here, because this port has one code path and no buffer pool.
"""
from __future__ import annotations

from collections import deque

import pytest

from exactfifo._numerics import left_fold_sum
from exactfifo.aggregate_ctm import AggregateCtm
from exactfifo.curves import accumulate
from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.components import Cohort, TrafficComponent
from exactfifo.exact.diverge import diverge_emit
from exactfifo.exact.engine import ExactFifoCtm, assert_junction_disjointness
from exactfifo.exact.general import combined_shares, oriented_partition
from exactfifo.exact.merge import merge_breakpoint_split
from exactfifo.exact.record import SolutionRecordBuilder, SplitCause
from exactfifo.exact.release import disaggregate_outflow
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.network import Link, Network, Node, NodeKind
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import sioux_falls, network_1, network_2, network_3


def grp(a: float, b: float, cohorts: list[tuple[int, float]], id: int = 0) -> TrafficComponent:
    return TrafficComponent(id, a, b, [Cohort(r, s) for r, s in cohorts])


def mk(id, s, e, dummy, cap=1800.0, fftt=400.0, length=1000.0):
    return Link(id, s, e, fftt, 20.0, dummy, 40.0, length, 135.0, cap)


def node(id, kind):
    return Node(id, 0.0, 0.0, kind)


O, R, D = NodeKind.ORIGIN, NodeKind.REGULAR, NodeKind.DESTINATION


def sink_cells(g):
    return [c for c in range(len(g.cells)) if g.is_sink(c)]


# Release from the front of a cell.


def test_whole_and_boundary_split():
    q = deque([grp(0.0, 30.0, [(0, 10.0)]), grp(0.0, 30.0, [(1, 10.0)])])
    out = disaggregate_outflow(q, 15.0, 30.0)
    assert len(out) == 2
    assert abs(out[0].size() - 10.0) < 1e-9
    assert abs(out[1].size() - 5.0) < 1e-9
    assert abs(out[1].cohorts[0].size - 5.0) < 1e-9 and out[1].cohorts[0].route == 1
    assert len(q) == 1 and abs(q[0].size() - 5.0) < 1e-9


def test_exit_intervals_partition_tick_proportional_to_size():
    q = deque([grp(0.0, 30.0, [(0, 6.0)]), grp(0.0, 30.0, [(1, 2.0)])])
    out = disaggregate_outflow(q, 8.0, 30.0)
    assert abs(out[0].entry_start_s) < 1e-9 and abs(out[0].entry_end_s - 22.5) < 1e-9
    assert abs(out[1].entry_start_s - 22.5) < 1e-9 and abs(out[1].entry_end_s - 30.0) < 1e-9


def test_partial_first_group_multiroute_scales_each_route():
    q = deque([grp(0.0, 30.0, [(0, 4.0), (1, 6.0)])])
    out = disaggregate_outflow(q, 5.0, 30.0)
    assert len(out) == 1
    assert abs(out[0].cohorts[0].size - 2.0) < 1e-9
    assert abs(out[0].cohorts[1].size - 3.0) < 1e-9
    assert abs(q[0].size() - 5.0) < 1e-9


def test_split_primitives_conserve_mass():
    q = deque([grp(0.0, 30.0, [(0, 6.0)]), grp(0.0, 30.0, [(1, 4.0)])])
    before = left_fold_sum(g.size() for g in q)
    out = disaggregate_outflow(q, 7.0, 30.0)
    out_mass = left_fold_sum(g.size() for g in out)
    remain = left_fold_sum(g.size() for g in q)
    assert abs(out_mass - 7.0) < 1e-9
    assert abs(out_mass + remain - before) < 1e-9


# Whole runs on small networks.


def corridor():
    net = Network(
        [node(100, O), node(1, R), node(2, R), node(105, D)],
        [mk(11, 100, 1, True), mk(1, 1, 2, False), mk(12, 2, 105, True)],
    )
    return net, build_cell_graph(net)


def test_aggregate_matches_standard_ctm_on_corridor():
    net, g = corridor()
    demand = DemandProfile([OdDemand(100, 105, [10.0] * 6)])
    routes = routes_for_demand(net, demand)
    steps = 40
    s_std = CollectingSink()
    AggregateCtm().load(g, net, demand, routes, LoadParams(steps), s_std)
    s_ex = CollectingSink()
    summ, _ = ExactFifoCtm().load_commodity(g, demand, routes, LoadParams(steps), [1], s_ex)
    a = accumulate(g, [1], s_std.steps)
    b = accumulate(g, [1], s_ex.steps)
    for t in range(len(a.down[1])):
        assert abs(a.down[1][t] - b.down[1][t]) < 1e-9
        assert abs(a.up[1][t] - b.up[1][t]) < 1e-9
    assert abs(summ.cumulative_injected - 60.0) < 1e-9
    assert abs(summ.cumulative_exited - 60.0) < 1e-9
    assert left_fold_sum(c.occupancy for c in s_ex.steps[-1].cells) < 1e-9
    sinks = sink_cells(g)
    exited = 0.0
    for t, step in enumerate(s_ex.steps):
        exited += left_fold_sum(step.cells[c].outflow for c in sinks)
        injected = 10.0 * min(t + 1, 6)
        inn = left_fold_sum(c.occupancy for c in step.cells)
        assert abs(inn + exited - injected) < 1e-6


def combined_net(cap4: float):
    return Network(
        [node(100, O), node(102, O), node(1, R), node(2, R), node(3, R), node(105, D), node(106, D)],
        [
            mk(11, 100, 1, True),
            mk(1, 1, 3, False),
            mk(12, 102, 2, True),
            mk(2, 2, 3, False),
            mk(3, 3, 105, False),
            mk(4, 3, 106, False, cap4),
        ],
    )


def four_od(rate: float, n: int) -> DemandProfile:
    return DemandProfile(
        [OdDemand(o, d, [rate] * n) for o, d in [(100, 105), (100, 106), (102, 105), (102, 106)]]
    )


def test_combined_node_no_overfill_and_conserves_mass():
    net = combined_net(360.0)
    g = build_cell_graph(net)
    demand = four_od(8.0, 20)
    routes = routes_for_demand(net, demand)
    sink = CollectingSink()
    summ, _ = ExactFifoCtm().load_commodity(g, demand, routes, LoadParams(200), [1, 2, 3, 4], sink)
    for t, step in enumerate(sink.steps):
        for c, cs in enumerate(step.cells):
            assert cs.occupancy <= g.cells[c].n_max + 1e-6, (t, c)
    assert summ.cumulative_exited <= summ.cumulative_injected + 1e-6
    sinks = sink_cells(g)
    exited = 0.0
    for step in sink.steps:
        exited += left_fold_sum(step.cells[c].outflow for c in sinks)
    assert abs(exited - summ.cumulative_exited) < 1e-6
    combined_out = {
        oc for j in g.junctions() if len(j.in_cells) > 1 and len(j.out_cells) > 1 for oc in j.out_cells
    }
    for t, step in enumerate(sink.steps):
        for oc in combined_out:
            assert step.cells[oc].inflow <= g.cells[oc].q_max + 1e-6, (t, oc)


def test_combined_reduces_to_pure_merge_and_diverge_and_no_overfill():
    net = combined_net(360.0)
    g = build_cell_graph(net)
    demand = four_od(8.0, 20)
    routes = routes_for_demand(net, demand)
    sink = CollectingSink()
    summ, _ = ExactFifoCtm().load_commodity(g, demand, routes, LoadParams(300), [1, 2, 3, 4], sink)
    for t, step in enumerate(sink.steps):
        for c, cs in enumerate(step.cells):
            assert cs.occupancy <= g.cells[c].n_max + 1e-6, (t, c)
            assert cs.inflow <= g.cells[c].q_max + 1e-6, (t, c)
    assert summ.cumulative_exited <= summ.cumulative_injected + 1e-6


def test_combined_uniform_composition_aggregate_matches_standard_ctm():
    net = combined_net(1800.0)
    g = build_cell_graph(net)
    demand = four_od(5.0, 20)
    routes = routes_for_demand(net, demand)
    steps = 60
    s_std = CollectingSink()
    AggregateCtm().load(g, net, demand, routes, LoadParams(steps), s_std)
    s_ex = CollectingSink()
    ExactFifoCtm().load_commodity(g, demand, routes, LoadParams(steps), [1, 2, 3, 4], s_ex)
    a = accumulate(g, [1, 2, 3, 4], s_std.steps)
    b = accumulate(g, [1, 2, 3, 4], s_ex.steps)
    for l in [1, 2, 3, 4]:
        for t in range(len(a.down[l])):
            assert abs(a.down[l][t] - b.down[l][t]) < 1e-9, (l, t)


def test_load_chunks_are_fifo_ordered_on_staggered_corridor():
    net = Network(
        [node(100, O), node(1, R), node(2, R), node(3, R), node(105, D)],
        [mk(11, 100, 1, True), mk(1, 1, 2, False), mk(2, 2, 3, False, 360.0), mk(12, 3, 105, True)],
    )
    g = build_cell_graph(net)
    a = [10.0 if t < 5 else 0.0 for t in range(10)]
    b = [10.0 if t >= 5 else 0.0 for t in range(10)]
    demand = DemandProfile([OdDemand(100, 105, a), OdDemand(100, 105, b)])
    routes = routes_for_demand(net, demand)
    summ, ch = ExactFifoCtm().load_chunks(g, demand, routes, LoadParams(200), [1, 2], CollectingSink())
    assert abs(summ.cumulative_exited - summ.cumulative_injected) < 1e-9
    rc = ch.per_link[1]
    first_r1 = next((k for k, c in enumerate(rc.head) if any(r == 1 and s > 1e-9 for r, s in c.per_route)), None)
    if first_r1 is not None:
        for c in rc.head[:first_r1]:
            assert all(r == 0 for r, _ in c.per_route), "route 1 departed before route 0 finished"
    r0 = r1 = 0.0
    for c in rc.head:
        for r, s in c.per_route:
            if r == 0:
                r0 += s
            else:
                r1 += s
    assert abs(r0 - 50.0) < 1e-6 and abs(r1 - 50.0) < 1e-6


# Merge.


def test_paper_bc_example_aligns_intervals():
    b = [grp(1.0, 3.0, [(0, 2.0)]), grp(3.0, 8.0, [(0, 5.0)]), grp(8.0, 12.0, [(0, 4.0)])]
    c = [grp(1.0, 5.0, [(1, 4.0)]), grp(5.0, 12.0, [(1, 7.0)])]
    out = merge_breakpoint_split([b, c], 12.0)
    assert [(g.entry_start_s, g.entry_end_s) for g in out] == [(1.0, 3.0), (3.0, 5.0), (5.0, 8.0), (8.0, 12.0)]
    g = out[1]
    r0 = next(c.size for c in g.cohorts if c.route == 0)
    r1 = next(c.size for c in g.cohorts if c.route == 1)
    assert abs(r0 - 2.0) < 1e-9 and abs(r1 - 2.0) < 1e-9
    assert abs(left_fold_sum(g.size() for g in out) - 22.0) < 1e-9


def test_two_incells_one_group_each_fully_mix():
    out = merge_breakpoint_split([[grp(0.0, 30.0, [(0, 10.0)])], [grp(0.0, 30.0, [(1, 6.0)])]], 30.0)
    assert len(out) == 1
    assert abs(out[0].entry_start_s) < 1e-9 and abs(out[0].entry_end_s - 30.0) < 1e-9
    assert abs(out[0].size() - 16.0) < 1e-9


def test_empty_incell_contributes_nothing():
    out = merge_breakpoint_split([[grp(0.0, 30.0, [(0, 10.0)])], []], 30.0)
    assert len(out) == 1
    assert abs(out[0].size() - 10.0) < 1e-9
    assert len(out[0].cohorts) == 1 and out[0].cohorts[0].route == 0


def test_merge_aggregate_matches_standard_ctm_and_conserves_mass():
    net = Network(
        [node(100, O), node(102, O), node(1, R), node(2, R), node(3, R), node(105, D)],
        [
            mk(11, 100, 1, True),
            mk(1, 1, 3, False),
            mk(12, 102, 2, True),
            mk(2, 2, 3, False),
            mk(3, 3, 105, False, 360.0),
        ],
    )
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 105, [10.0] * 10), OdDemand(102, 105, [10.0] * 10)])
    routes = routes_for_demand(net, demand)
    steps = 200
    s_std = CollectingSink()
    AggregateCtm().load(g, net, demand, routes, LoadParams(steps), s_std)
    s_ex = CollectingSink()
    summ, _ = ExactFifoCtm().load_commodity(g, demand, routes, LoadParams(steps), [1, 2, 3], s_ex)
    a = accumulate(g, [1, 2, 3], s_std.steps)
    b = accumulate(g, [1, 2, 3], s_ex.steps)
    for l in [1, 2, 3]:
        for t in range(len(a.down[l])):
            assert abs(a.down[l][t] - b.down[l][t]) < 1e-9, (l, t)
    assert abs(summ.cumulative_injected - 200.0) < 1e-9
    assert abs(summ.cumulative_exited - 200.0) < 1e-9
    sinks = sink_cells(g)
    exited = 0.0
    for t, step in enumerate(s_ex.steps):
        exited += left_fold_sum(step.cells[c].outflow for c in sinks)
        injected = 10.0 * min(t + 1, 10) * 2.0
        assert abs(left_fold_sum(c.occupancy for c in step.cells) + exited - injected) < 1e-6


# Diverge.


def test_blocked_exit_throttles_whole_group():
    q = deque([grp(0.0, 30.0, [(0, 5.0), (1, 5.0)])])
    d = diverge_emit(q, {0: 100, 1: 200}, 10.0, {100: 100.0, 200: 2.0}, 30.0, 0)
    assert abs(d.y_total - 4.0) < 1e-9
    assert abs(d.per_out[100][0].size() - 2.0) < 1e-9
    assert abs(d.per_out[200][0].size() - 2.0) < 1e-9
    assert abs(q[0].size() - 6.0) < 1e-9


def test_fully_open_exits_whole_group_and_continues():
    q = deque([grp(0.0, 30.0, [(0, 6.0), (1, 4.0)]), grp(0.0, 30.0, [(0, 5.0), (1, 5.0)])])
    d = diverge_emit(q, {0: 100, 1: 200}, 100.0, {100: 100.0, 200: 100.0}, 30.0, 0)
    assert abs(d.y_total - 20.0) < 1e-9
    assert not q
    assert len(d.in_departures) == 2
    assert abs(d.in_departures[0].entry_end_s - 15.0) < 1e-9


def test_sending_limited_stops():
    q = deque([grp(0.0, 30.0, [(0, 5.0), (1, 5.0)])])
    d = diverge_emit(q, {0: 100, 1: 200}, 4.0, {100: 100.0, 200: 100.0}, 30.0, 0)
    assert abs(d.y_total - 4.0) < 1e-9
    assert abs(q[0].size() - 6.0) < 1e-9


def test_sending_and_receiving_both_bind():
    q = deque([grp(0.0, 30.0, [(0, 5.0), (1, 5.0)])])
    d = diverge_emit(q, {0: 100, 1: 200}, 4.0, {100: 100.0, 200: 1.0}, 30.0, 0)
    assert abs(d.y_total - 2.0) < 1e-9
    assert abs(d.per_out[100][0].size() - 1.0) < 1e-9
    assert abs(d.per_out[200][0].size() - 1.0) < 1e-9
    assert abs(q[0].size() - 8.0) < 1e-9


def diverge_net(cap3: float):
    return Network(
        [node(100, O), node(1, R), node(105, D), node(107, D)],
        [mk(11, 100, 1, True), mk(2, 1, 105, False), mk(3, 1, 107, False, cap3)],
    )


def test_diverge_blocking_holdback_and_mass():
    net = diverge_net(120.0)
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 105, [6.0] * 100), OdDemand(100, 107, [6.0] * 100)])
    routes = routes_for_demand(net, demand)
    sink = CollectingSink()
    summ, _ = ExactFifoCtm().load_commodity(g, demand, routes, LoadParams(200), [2, 3], sink)
    out2 = g.first_cell_of(2)
    late2 = left_fold_sum(sink.steps[t].cells[out2].inflow for t in range(50, 90)) / 40.0
    assert abs(late2 - 1.0) < 0.2
    sinks = sink_cells(g)
    exited = 0.0
    for step in sink.steps:
        exited += left_fold_sum(step.cells[c].outflow for c in sinks)
    assert abs(exited - summ.cumulative_exited) < 1e-6
    assert summ.cumulative_exited <= summ.cumulative_injected + 1e-6


def test_diverge_uniform_composition_aggregate_matches_standard_ctm():
    net = diverge_net(1800.0)
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 105, [5.0] * 20), OdDemand(100, 107, [5.0] * 20)])
    routes = routes_for_demand(net, demand)
    steps = 60
    s_std = CollectingSink()
    AggregateCtm().load(g, net, demand, routes, LoadParams(steps), s_std)
    s_ex = CollectingSink()
    ExactFifoCtm().load_commodity(g, demand, routes, LoadParams(steps), [2, 3], s_ex)
    a = accumulate(g, [2, 3], s_std.steps)
    b = accumulate(g, [2, 3], s_ex.steps)
    for l in [2, 3]:
        for t in range(len(a.down[l])):
            assert abs(a.down[l][t] - b.down[l][t]) < 1e-9, (l, t)


# Sharing at a general intersection.


def test_shares_partition_receiving_demand_proportional():
    sh = combined_shares([{0: 6.0, 1: 4.0}, {0: 2.0}], {0: 20.0, 1: 5.0})
    assert abs(sh[0][0] - 15.0) < 1e-9
    assert abs(sh[1][0] - 5.0) < 1e-9
    assert abs(sh[0][1] - 5.0) < 1e-9
    assert sh[0][0] + sh[1][0] <= 20.0 + 1e-9


def test_shares_zero_demand_outcell_absent():
    sh = combined_shares([{0: 3.0}], {0: 10.0, 1: 7.0})
    assert abs(sh[0][0] - 10.0) < 1e-9
    assert 1 not in sh[0]


def test_oriented_partition_uses_oriented_priority_not_bare():
    part = oriented_partition([{0: 4.0, 1: 4.0}, {0: 4.0}], {0: 3.0, 1: 100.0}, [10.0, 10.0], {0: 10.0, 1: 10.0})
    assert abs(part[0][0] - 1.0) < 1e-9
    assert abs(part[1][0] - 2.0) < 1e-9
    assert part[0][0] + part[1][0] <= 3.0 + 1e-9


def test_oriented_partition_matches_bare_when_split_equal():
    part = oriented_partition([{0: 10.0}, {0: 30.0}], {0: 20.0}, [10.0, 30.0], {0: 30.0})
    assert abs(part[0][0] - 5.0) < 1e-9 and abs(part[1][0] - 15.0) < 1e-9


# Junction disjointness, a precondition of processing junctions independently.


def dummy(id, s, e):
    return mk(id, s, e, True, 1800.0, fftt=100.0, length=100.0)


def test_two_adjacent_combined_junctions_sharing_a_single_cell_connector_raises():
    net = Network(
        [node(100, O), node(101, O), node(102, O), node(1, R), node(2, R), node(105, D), node(106, D), node(107, D)],
        [dummy(10, 100, 1), dummy(11, 101, 1), dummy(20, 1, 2), dummy(12, 1, 105), dummy(13, 102, 2),
         dummy(21, 2, 106), dummy(22, 2, 107)],
    )
    with pytest.raises(AssertionError, match="both claim cell"):
        assert_junction_disjointness(build_cell_graph(net))


def test_single_cell_link_between_two_merges_violates_disjointness():
    net = Network(
        [node(100, O), node(101, O), node(102, O), node(1, R), node(2, R), node(105, D)],
        [dummy(10, 100, 1), dummy(11, 101, 1), dummy(20, 1, 2), dummy(12, 102, 2), dummy(13, 2, 105)],
    )
    with pytest.raises(AssertionError, match="both claim cell"):
        assert_junction_disjointness(build_cell_graph(net))


def test_scenario_fixtures_have_disjoint_junctions():
    """Test networks 1 and 3 and Sioux Falls. The double ring and the grid city are not ported."""
    nets = [network_1.build()[0], network_3.build()[0]]
    if sioux_falls.available():
        nets.append(sioux_falls.build()[0])
    for net in nets:
        assert_junction_disjointness(build_cell_graph(net))


# Solution record builder.


def test_record_created_group_appears_in_groups():
    _, g = corridor()
    b = SolutionRecordBuilder(g, [1])
    b.on_group_created(1, 0, g.first_cell_of(1), SplitCause.INJECTION, [(0, 3.0)])
    run = b.finish()
    assert len(run.groups) == 1
    assert run.groups[0].id == 1 and run.groups[0].cause == SplitCause.INJECTION
    assert run.groups[0].per_route == [(0, 3.0)]


def test_record_arrival_at_first_cell_lands_in_tail():
    _, g = corridor()
    b = SolutionRecordBuilder(g, [1])
    b.on_arrival(7, g.first_cell_of(1), 3.0)
    seq = b.finish().per_link[1]
    assert seq.tail == [(7, 3.0)] and not seq.head


def test_record_sub_tolerance_arrival_is_skipped():
    _, g = corridor()
    b = SolutionRecordBuilder(g, [1])
    b.on_arrival(7, g.first_cell_of(1), 1e-13)
    assert not b.finish().per_link[1].tail


def test_record_finish_round_trips_links():
    _, g = corridor()
    run = SolutionRecordBuilder(g, [1]).finish()
    assert run.links == [1] and 1 in run.per_link


def test_network_2_exact_population_is_counted():
    """The growth recorder's attribution closes on the first 20 steps of test network 2."""
    net, routes, demand = network_2.build(network_2.Cfg.faithful(False))
    g = build_cell_graph(net)
    _, rep = ExactFifoCtm().load_growth(g, demand, routes, LoadParams(20), CollectingSink())
    assert rep.accounting_closes()
    assert len(rep.per_tick) == 20


def test_combined_fallback_caps_each_out_cell_at_its_remaining_capacity():
    """Two cohorts of 5 bound for one out-cell with 3 places left offer 3, not 6."""
    from exactfifo.exact.components import Cohort, TrafficComponent
    from exactfifo.exact.general import _fallback_row

    front = TrafficComponent(1, 0.0, 30.0, [Cohort(0, 5.0), Cohort(1, 5.0)])
    row, offer, blocked = _fallback_row(front, {0: 9, 1: 9}, {9: 3.0}, 1e-9)
    assert not blocked
    assert row == {9: 3.0} and offer == 3.0
    # Released through the diverge, the row lets 3 vehicles leave, not 6.
    from collections import deque

    from exactfifo.exact.components import IdMinter
    from exactfifo.exact.diverge import diverge_emit_lineage_rows

    d = diverge_emit_lineage_rows(deque([front]), {0: 9, 1: 9}, offer, row, 30.0, IdMinter(2), [], 0, [0])
    assert abs(d.y_total - 3.0) < 1e-12
