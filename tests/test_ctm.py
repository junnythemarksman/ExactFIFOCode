"""Unit tests for the curves, the aggregate CTM and the proportional CTM."""
from __future__ import annotations

from exactfifo._numerics import left_fold_sum
from exactfifo.aggregate_ctm import AggregateCtm
from exactfifo.curves import CommodityCurvesBuilder, accumulate
from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.discretize import build_cell_graph
from exactfifo.io_csv import read_network_from
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.network import Link, Network, Node, NodeKind
from exactfifo.proportional_ctm import ProportionalCtm
from exactfifo.routing import routes_for_demand

# A two-origin, two-destination test network ("2Y"): two feeders merge at node 3,
# link 3 runs to node 4, and two tails diverge there.
NODES_2Y = """NodeID,X,Y,Type
1,100,150,SndNode
2,100,50,SndNode
3,200,100,SndNode
4,400,100,SndNode
5,500,150,SndNode
6,500,50,SndNode
100,0,200,o-centroid
101,0,200,d-centroid
102,0,0,o-centroid
103,0,0,d-centroid
104,600,200,o-centroid
105,600,200,d-centroid
106,600,0,o-centroid
107,600,0,d-centroid
"""
LINKS_2Y = "LinkID,StNode,EnNode,FFTT,MinHW(0.1s/veh),dummy,FreeSpd(km/hour),Length(m),Jamdens(veh/km),Capacity,FIXTOLL(yen),VARTOLL(yen/km),dumNO,dumNUM\n" + "".join(
    f"{i},{s},{e},400,20,{d},40,1000,135,1800,0,0,0,0\n"
    for i, s, e, d in [
        (1, 1, 3, 0), (2, 2, 3, 0), (3, 3, 4, 0), (4, 4, 5, 0), (5, 4, 6, 0), (6, 6, 4, 0),
        (7, 5, 4, 0), (8, 4, 3, 0), (9, 3, 2, 0), (10, 3, 1, 0), (11, 1, 101, 1), (12, 100, 1, 1),
        (13, 2, 103, 1), (14, 102, 2, 1), (15, 5, 105, 1), (16, 104, 5, 1), (17, 6, 107, 1),
        (18, 106, 6, 1),
    ]
)


def node(id, kind=NodeKind.REGULAR):
    return Node(id, 0.0, 0.0, kind)


def mk(id, s, e, dummy, cap=1800.0):
    return Link(id, s, e, 400.0, 20.0, dummy, 40.0, 1000.0, 135.0, cap)


def corridor(mid_dest: bool = False) -> Network:
    return Network(
        [
            node(100, NodeKind.ORIGIN),
            node(1),
            node(2, NodeKind.DESTINATION if mid_dest else NodeKind.REGULAR),
            node(105, NodeKind.DESTINATION),
        ],
        [mk(11, 100, 1, True), mk(1, 1, 2, False), mk(12, 2, 105, True)],
    )


def congested_2y_demand() -> DemandProfile:
    return DemandProfile([OdDemand(100, 105, [12.0] * 8), OdDemand(102, 107, [12.0] * 8)])


def route_sum_matches_total(cc, links):
    for l in links:
        last = len(cc.total_down[l]) - 1
        s = left_fold_sum(cc.down[(l, i)][last] for i in range(cc.n_routes) if (l, i) in cc.down)
        assert abs(s - cc.total_down[l][last]) < 1e-6


def test_curves_are_monotone_and_conserve_mass():
    net = corridor(mid_dest=True)
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 105, [5.0, 5.0, 5.0])])
    sink = CollectingSink()
    AggregateCtm().load(g, net, demand, routes_for_demand(net, demand), LoadParams(20), sink)
    c = accumulate(g, [1], sink.steps)
    up, down = c.up[1], c.down[1]
    assert all(b >= a - 1e-12 for a, b in zip(up, up[1:]))
    assert all(b >= a - 1e-12 for a, b in zip(down, down[1:]))
    assert all(d <= u + 1e-9 for u, d in zip(up, down))
    assert abs(down[-1] - 15.0) < 1e-6


def test_builder_accumulates_per_route_and_totals():
    net = corridor()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, DemandProfile([OdDemand(100, 105, [1.0])]))
    b = CommodityCurvesBuilder.new(g, [1], routes, 3)
    b.on_inflow(g.first_cell_of(1), 0, 2.0)
    b.commit(0)
    b.commit(1)
    b.on_outflow(g.last_cell_of(1), 0, 2.0)
    b.commit(2)
    c = b.finish()
    assert c.up[(1, 0)] == [2.0, 2.0, 2.0]
    assert c.down[(1, 0)] == [0.0, 0.0, 2.0]
    assert c.total_up[1] == [2.0, 2.0, 2.0]
    assert c.total_down[1] == [0.0, 0.0, 2.0]


def test_builder_totals_zero_vector_for_unused_tracked_link():
    net = corridor()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, DemandProfile([OdDemand(100, 105, [1.0])]))
    b = CommodityCurvesBuilder.new(g, [1, 999], routes, 3)
    for t in range(3):
        b.commit(t)
    c = b.finish()
    assert len(c.total_up[1]) == 3
    assert c.total_up[999] == [0.0, 0.0, 0.0]
    assert c.total_down[999] == [0.0, 0.0, 0.0]


def test_link_travel_time_reads_horizontal_gap():
    net = corridor(mid_dest=True)
    g = build_cell_graph(net)
    sink = CollectingSink()
    demand = DemandProfile([OdDemand(100, 105, [5.0])])
    AggregateCtm().load(g, net, demand, routes_for_demand(net, demand), LoadParams(10), sink)
    tt = accumulate(g, [1], sink.steps).link_travel_time(1, 30.0)
    assert all(v >= 0.0 for v in tt)
    assert max(tt) > 0.0


def test_commodity_totals_match_aggregate_ctm_on_2y():
    net = read_network_from(NODES_2Y, LINKS_2Y)
    g = build_cell_graph(net)
    demand = congested_2y_demand()
    routes = routes_for_demand(net, demand)
    links = [1, 2, 3, 4, 5]
    s1 = CollectingSink()
    AggregateCtm().load(g, net, demand, routes, LoadParams(200), s1)
    s2 = CollectingSink()
    _, cc = ProportionalCtm().load_commodity(g, demand, routes, LoadParams(200), links, s2)
    a = accumulate(g, links, s1.steps)
    b = accumulate(g, links, s2.steps)
    for l in links:
        for t in range(len(a.down[l])):
            assert abs(a.down[l][t] - b.down[l][t]) < 1e-9
    route_sum_matches_total(cc, links)


def test_commodity_totals_only_mode_matches_detail_totals():
    net = read_network_from(NODES_2Y, LINKS_2Y)
    g = build_cell_graph(net)
    demand = congested_2y_demand()
    routes = routes_for_demand(net, demand)
    links = [1, 2, 3, 4, 5]
    _, full = ProportionalCtm().load_commodity(g, demand, routes, LoadParams(100), links, CollectingSink())
    _, light = ProportionalCtm().load_commodity_totals(g, demand, routes, LoadParams(100), links, CollectingSink())
    assert light.up == {} and light.down == {}
    for l in links:
        for x, y in zip(full.total_down[l], light.total_down[l]):
            assert abs(x - y) < 1e-9


def check_mass_and_drain(g, sink, summary, injected_per_step, expected):
    exited = 0.0
    injected = 0.0
    for t, step in enumerate(sink.steps):
        injected += injected_per_step(t)
        for c, cell in enumerate(step.cells):
            if not g.succ[c] and g.is_sink(c):
                exited += cell.outflow
        in_network = left_fold_sum(c.occupancy for c in step.cells)
        assert abs(in_network + exited - injected) < 1e-9, f"mass imbalance at t={t}"
    assert abs(summary.cumulative_injected - expected) < 1e-9
    assert abs(summary.cumulative_exited - expected) < 1e-6
    assert abs(left_fold_sum(c.occupancy for c in sink.steps[-1].cells)) < 1e-6


def test_commodity_conserves_mass_and_no_negative_occ_on_congested_2y():
    net = read_network_from(NODES_2Y, LINKS_2Y)
    g = build_cell_graph(net)
    demand = congested_2y_demand()
    routes = routes_for_demand(net, demand)
    links = [1, 2, 3, 4, 5]
    sink = CollectingSink()
    summary, cc, min_occ = ProportionalCtm().run(g, demand, routes, LoadParams(200), links, sink, True)
    check_mass_and_drain(g, sink, summary, lambda t: 24.0 if t < 8 else 0.0, 192.0)
    assert min_occ >= -1e-9
    route_sum_matches_total(cc, links)


def test_commodity_handles_skewed_composition_at_diverge():
    net = Network(
        [
            node(100, NodeKind.ORIGIN),
            node(102, NodeKind.ORIGIN),
            node(1),
            node(2),
            node(3),
            node(4),
            node(5),
            node(6),
            node(105, NodeKind.DESTINATION),
            node(107, NodeKind.DESTINATION),
        ],
        [
            mk(11, 100, 1, True),
            mk(1, 1, 3, False),
            mk(12, 102, 2, True),
            mk(2, 2, 3, False),
            mk(3, 3, 4, False, 360.0),
            mk(4, 4, 5, False),
            mk(15, 5, 105, True),
            mk(5, 4, 6, False),
            mk(17, 6, 107, True),
        ],
    )
    g = build_cell_graph(net)
    demand = DemandProfile(
        [OdDemand(100, 105, [10.0] * 5), OdDemand(102, 107, [0.0] * 5 + [10.0] * 5)]
    )
    routes = routes_for_demand(net, demand)
    assert len(routes) == 2
    links = [1, 2, 3, 4, 5]
    sink = CollectingSink()
    summary, cc, min_occ = ProportionalCtm().run(g, demand, routes, LoadParams(200), links, sink, True)

    def inj(t):
        return left_fold_sum(e.per_period[t] if t < len(e.per_period) else 0.0 for e in demand.entries)

    check_mass_and_drain(g, sink, summary, inj, 100.0)
    assert min_occ >= -1e-9
    route_sum_matches_total(cc, links)

    std_sink = CollectingSink()
    AggregateCtm().load(g, net, demand, routes, LoadParams(200), std_sink)
    sd4 = accumulate(g, links, std_sink.steps).down[4]
    cc4 = cc.total_down[4]
    max_gap = max(abs(x - y) for x, y in zip(cc4, sd4))
    assert max_gap > 1.0
