"""Unit tests for the network, demand, discretization, routing, paths and CSV readers."""
from __future__ import annotations

import math

import pytest

from exactfifo import _debug
from exactfifo._numerics import dedup_by, round_half_away, left_fold_sum
from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.discretize import (
    CellKind,
    DiscretizeParams,
    build_cell_graph,
    cells_for_link,
    courant_number,
    max_courant,
    num_cells,
)
from exactfifo.io_csv import IoError, parse_float, read_demand_from, read_network_from
from exactfifo.network import (
    DanglingLink,
    DuplicateNode,
    InvalidLinkAttribute,
    Link,
    Network,
    Node,
    NodeKind,
    ParseNodeKindError,
)
from exactfifo.paths import cell_path
from exactfifo.routing import align_entries_to_routes, routes_for_demand, shortest_route


def n(id: int, kind: NodeKind = NodeKind.REGULAR) -> Node:
    return Node(id, 0.0, 0.0, kind)


def lk(id, s, e, dummy=False, spd=40.0, length=1000.0, cap=1800.0) -> Link:
    return Link(id, s, e, 400.0, 20.0, dummy, spd, length, 135.0, cap)


# Numerics helpers.


def test_round_half_away_ties_away_from_zero_and_near_half():
    assert round_half_away(0.5) == 1.0
    assert round_half_away(2.5) == 3.0
    assert round_half_away(-2.5) == -3.0
    assert round_half_away(0.49999999999999994) == 0.0
    assert math.copysign(1.0, round_half_away(-0.3)) == -1.0
    assert math.isinf(round_half_away(math.inf))


def test_left_fold_sum_is_left_fold_from_negative_zero():
    assert math.copysign(1.0, left_fold_sum([])) == -1.0
    assert left_fold_sum([1e16, 1.0, -1e16]) == 0.0


def test_dedup_by_compares_with_last_kept():
    v = [1, 2, 3, 10, 11]
    dedup_by(v, lambda cur, last: cur - last <= 1)
    assert v == [1, 3, 10]


# Node kinds and network validation.


def test_parses_known_node_kinds():
    assert NodeKind.from_csv("SndNode") is NodeKind.REGULAR
    assert NodeKind.from_csv("o-centroid") is NodeKind.ORIGIN
    assert NodeKind.from_csv("d-centroid") is NodeKind.DESTINATION


def test_rejects_unknown_node_kind():
    with pytest.raises(ParseNodeKindError) as e:
        NodeKind.from_csv("bogus")
    assert e.value == ParseNodeKindError("bogus")


def test_builds_and_indexes_incidence():
    net = Network([n(1), n(2), n(3)], [lk(1, 1, 3), lk(2, 2, 3)])
    assert len(list(net.links_into(3))) == 2
    assert len(list(net.links_from(1))) == 1
    assert net.node(2).kind is NodeKind.REGULAR


def test_rejects_dangling_link():
    with pytest.raises(DanglingLink) as e:
        Network([n(1)], [lk(1, 1, 99)])
    assert e.value == DanglingLink(1, 99)


def test_rejects_duplicate_node():
    with pytest.raises(DuplicateNode) as e:
        Network([n(1), n(1, NodeKind.ORIGIN)], [])
    assert e.value == DuplicateNode(1)


def test_rejects_zero_free_speed_on_real_link():
    with pytest.raises(InvalidLinkAttribute) as e:
        Network([n(1), n(3)], [lk(1, 1, 3, spd=0.0)])
    assert e.value == InvalidLinkAttribute(1, "free_speed_kmh", 0.0)


def test_accepts_dummy_link_with_nominal_attributes():
    Network([n(1), n(3)], [lk(1, 1, 3, dummy=True, spd=0.0)])


# Demand.


def test_periods_and_total():
    p = DemandProfile([OdDemand(100, 105, [6.0, 6.0]), OdDemand(102, 107, [6.0, 6.0, 0.0])])
    assert p.num_periods() == 3
    assert p.total() == 24.0


def test_injection_arithmetic_total():
    p = DemandProfile([OdDemand(100, 105, [4.0, 4.0]), OdDemand(100, 107, [1.0, 1.0])])
    assert p.total() == 10.0


# Discretization.


def real_link() -> Link:
    return lk(3, 3, 4)


def test_cell_graph_records_the_discretization_tick():
    net = Network([n(3), n(4)], [real_link()])
    for tick in (30.0, 15.0, 60.0):
        assert build_cell_graph(net, DiscretizeParams(tick)).clock_tick_s == tick


def test_default_tick_is_30_s():
    assert DiscretizeParams().clock_tick_s == 30.0


def test_real_link_yields_three_cells_with_correct_capacities():
    p = DiscretizeParams()
    assert num_cells(real_link(), p) == 3
    cells, nxt = cells_for_link(real_link(), 0, p)
    assert len(cells) == 3 and nxt == 3
    assert [c.kind for c in cells] == [CellKind.OUT, CellKind.MIDDLE, CellKind.IN]
    assert abs(cells[0].n_max - 45.0) < 1e-9
    assert abs(cells[0].q_max - 15.0) < 1e-9
    assert cells[0].id == 0 and cells[2].id == 2


def test_dummy_link_is_single_infinite_cell():
    dummy = Link(11, 1, 101, 400.0, 20.0, True, 40.0, 1000.0, 135.0, 1800.0)
    cells, nxt = cells_for_link(dummy, 7, DiscretizeParams())
    assert len(cells) == 1
    assert cells[0].kind is CellKind.IN
    assert math.isinf(cells[0].n_max) and math.isinf(cells[0].q_max)
    assert cells[0].id == 7 and nxt == 8


def test_builds_2y_cell_graph_with_merges_and_diverges():
    net = Network(
        [n(1), n(2), n(3), n(4), n(5)],
        [lk(1, 1, 3), lk(2, 2, 3), lk(3, 3, 4), lk(8, 4, 3), lk(9, 4, 5)],
    )
    g = build_cell_graph(net)
    assert len(g.cells) == 15
    l3_first = g.first_cell_of(3)
    assert len(g.pred[l3_first]) == 3 and g.is_merge(l3_first)
    assert len(g.succ[g.last_cell_of(1)]) == 1
    assert len(g.succ[l3_first]) == 1
    l3_last = g.last_cell_of(3)
    assert len(g.succ[l3_last]) == 2 and g.is_diverge(l3_last)


def test_identifies_origin_entry_and_sink_cells():
    net = Network(
        [n(100, NodeKind.ORIGIN), n(1), n(2), n(105, NodeKind.DESTINATION)],
        [lk(11, 100, 1, True), lk(1, 1, 2), lk(12, 2, 105, True)],
    )
    g = build_cell_graph(net)
    assert g.entry_cell_of(100) == g.first_cell_of(11)
    assert g.is_sink(g.last_cell_of(12))
    assert not g.is_sink(g.first_cell_of(1))


def test_builds_junctions_at_hub_nodes():
    net = Network(
        [n(1), n(2), n(3), n(4), n(5)],
        [lk(1, 1, 3), lk(2, 2, 3), lk(3, 3, 4), lk(9, 3, 5)],
    )
    g = build_cell_graph(net)
    j3 = next(j for j in g.junctions() if j.node == 3)
    assert len(j3.in_cells) == 2 and len(j3.out_cells) == 2
    assert all(j.node != 1 for j in g.junctions())
    assert all(j.node != 4 for j in g.junctions())


def test_satisfies_cfl_courant_at_most_one():
    p = DiscretizeParams()
    link = lk(1, 1, 2)
    assert courant_number(link, p) <= 1.0 + 1e-12
    assert abs(courant_number(link, p) - 1.0) < 1e-12


def test_cells_of_link_are_in_upstream_order():
    g = build_cell_graph(Network([n(1), n(2)], [lk(1, 1, 2)]))
    cells = g.cells_of_link(1)
    assert len(cells) == 3
    assert cells[0] == g.first_cell_of(1) and cells[2] == g.last_cell_of(1)
    for a, b in zip(cells, cells[1:]):
        assert g.cells[b].index_in_link == g.cells[a].index_in_link + 1


def test_network_cfl_holds():
    net = Network(
        [n(1), n(2), n(3)],
        [lk(1, 1, 2, spd=40.0, length=1000.0), lk(2, 2, 3, spd=60.0, length=500.0)],
    )
    mc = max_courant(net, DiscretizeParams())
    assert mc <= 1.0 + 1e-12 and abs(mc - 1.0) < 1e-12


# Routing.


def route_net() -> Network:
    return Network(
        [
            n(100, NodeKind.ORIGIN),
            n(1),
            n(3),
            n(4),
            n(5),
            n(105, NodeKind.DESTINATION),
        ],
        [
            lk(12, 100, 1, True),
            lk(1, 1, 3),
            lk(3, 3, 4),
            lk(4, 4, 5),
            lk(15, 5, 105, True),
            lk(99, 1, 5, length=9000.0),
        ],
    )


def test_finds_shortest_route():
    r = shortest_route(route_net(), 100, 105)
    assert r.nodes == [100, 1, 3, 4, 5, 105]
    assert r.links == [12, 1, 3, 4, 15]


def test_unreachable_returns_none():
    assert shortest_route(route_net(), 105, 100) is None


def test_align_index_aligned_is_identity_even_with_zero_demand():
    net = route_net()
    demand = DemandProfile([OdDemand(100, 105, [0.0] * 4), OdDemand(1, 5, [5.0] * 4)])
    routes = [shortest_route(net, 100, 105), shortest_route(net, 1, 5)]
    assert align_entries_to_routes(demand, routes) == [0, 1]


def test_align_filtered_shape_skips_dropped_entries():
    net = route_net()
    demand = DemandProfile([OdDemand(100, 105, [0.0] * 4), OdDemand(1, 5, [5.0] * 4)])
    routes = routes_for_demand(net, demand)
    assert len(routes) == 1
    assert align_entries_to_routes(demand, routes) == [None, 0]


def test_align_filtered_shape_handles_duplicate_od():
    net = route_net()
    demand = DemandProfile([OdDemand(100, 105, [0.0] * 4), OdDemand(100, 105, [7.0] * 4)])
    routes = routes_for_demand(net, demand)
    assert len(routes) == 1
    assert align_entries_to_routes(demand, routes) == [None, 0]


def test_align_maps_unroutable_entry_to_none():
    net = route_net()
    demand = DemandProfile([OdDemand(105, 100, [3.0] * 4), OdDemand(100, 105, [5.0] * 4)])
    # routes_for_demand now rejects the unroutable pair, so build the filtered list by hand.
    routes = [shortest_route(net, 100, 105)]
    assert align_entries_to_routes(demand, routes) == [None, 0]


def test_align_rejects_equal_length_with_mismatched_ods(monkeypatch):
    monkeypatch.setattr(_debug, "DEBUG", True)
    net = route_net()
    demand = DemandProfile([OdDemand(100, 105, [5.0] * 4), OdDemand(1, 5, [5.0] * 4)])
    routes = [shortest_route(net, 1, 5), shortest_route(net, 100, 105)]
    with pytest.raises(AssertionError, match="ODs disagree pairwise"):
        align_entries_to_routes(demand, routes)


# Paths.


def test_cell_path_spans_origin_to_destination():
    net = Network(
        [n(100, NodeKind.ORIGIN), n(1), n(2), n(105, NodeKind.DESTINATION)],
        [lk(11, 100, 1, True), lk(1, 1, 2), lk(12, 2, 105, True)],
    )
    g = build_cell_graph(net)
    path = cell_path(g, shortest_route(net, 100, 105))
    assert len(path) == 5
    assert path[0] == g.entry_cell_of(100)
    assert g.is_sink(path[-1])


# CSV readers.

NODES = "NodeID,X,Y,Type\n100,0.0,0.0,o-centroid\n1,1.0,0.0,SndNode\n105,2.0,0.0,d-centroid\n"
LINKS = (
    "LinkID,StNode,EnNode,FFTT,MinHW(0.1s/veh),dummy,FreeSpd(km/hour),Length(m),Jamdens(veh/km),Capacity\n"
    "11,100,1,400.0,20.0,1,40.0,1000.0,135.0,1800.0\n"
    "1,1,105,400.0,20.0,0,40.0,1000.0,135.0,1800.0\n"
)


def test_read_network_from_strings_matches_schema():
    net = read_network_from(NODES, LINKS)
    assert len(list(net.nodes())) == 3
    assert len(net.links()) == 2
    assert any(l.id == 11 and l.is_dummy for l in net.links())


def test_read_demand_from_string_parses_per_period_tail():
    d = read_demand_from("Orig,Dest,VehType,Duration,Number,T0,T1\n100,105,1,60,20,12.5,7.5\n")
    assert len(d.entries) == 1
    assert d.entries[0].origin == 100
    assert d.entries[0].per_period == [12.5, 7.5]


def test_strict_float_parsing_rejects_whitespace_and_underscores():
    with pytest.raises(IoError):
        parse_float(" 1.0")
    with pytest.raises(IoError):
        parse_float("1_0")
    assert parse_float("inf") == math.inf
    assert parse_float("1e3") == 1000.0


def test_link_file_with_short_row_is_rejected():
    with pytest.raises(IoError):
        read_network_from(NODES, LINKS + "2,1,105\n")


@pytest.mark.parametrize("bad", ["-1.0", "nan", "inf", "-inf"])
def test_demand_period_value_must_be_finite_and_non_negative(bad):
    with pytest.raises(IoError, match="period value"):
        read_demand_from(f"Orig,Dest,VehType,Duration,Number,T0,T1\n100,105,1,60,20,1.0,{bad}\n")


def test_readers_skip_a_byte_order_mark(tmp_path):
    from exactfifo.io_csv import read_demand, read_network

    vehs = tmp_path / "vehs.csv"
    vehs.write_text("Orig,Dest,VehType,Duration,Number,T0\n100,105,1,60,2,2.0\n", encoding="utf-8-sig")
    assert read_demand(vehs).entries[0].per_period == [2.0]
    nodes, links = tmp_path / "nodes.csv", tmp_path / "links.csv"
    nodes.write_text(NODES, encoding="utf-8-sig")
    links.write_text(LINKS, encoding="utf-8-sig")
    assert len(read_network(nodes, links).links()) == len(read_network_from(NODES, LINKS).links())
