"""Input validation and route sanity checks at the preparation layer."""
from __future__ import annotations

import math

import pytest

from exactfifo import turning
from exactfifo.aggregate_ctm import AggregateCtm
from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.discretize import DiscretizeParams, build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.network import Link, Network, Node, NodeKind, SelfLoopLink
from exactfifo.paths import cell_path
from exactfifo.proportional_ctm import ProportionalCtm
from exactfifo.routing import Route, routes_for_demand, shortest_route


def n(id: int, kind: NodeKind = NodeKind.REGULAR) -> Node:
    return Node(id, 0.0, 0.0, kind)


def lk(id, s, e, dummy=False, spd=40.0, length=1000.0, cap=1800.0) -> Link:
    return Link(id, s, e, 400.0, 20.0, dummy, spd, length, 135.0, cap)


# Network.


def test_network_rejects_self_loop_link():
    with pytest.raises(SelfLoopLink, match="link 7 starts and ends at node 1"):
        Network([n(1), n(2)], [lk(1, 1, 2), lk(7, 1, 1)])


# Discretization.


@pytest.mark.parametrize("tick", [0.0, -30.0, math.inf, math.nan])
def test_discretize_params_reject_bad_clock_tick(tick):
    with pytest.raises(ValueError, match="clock_tick_s must be finite and above 0"):
        DiscretizeParams(clock_tick_s=tick)


# Demand and load parameters.


@pytest.mark.parametrize("bad", [-1.0, math.nan, math.inf, -math.inf])
def test_od_demand_rejects_bad_amounts(bad):
    with pytest.raises(ValueError, match="demand 100->105 period 1 must be finite and at least 0"):
        OdDemand(100, 105, [1.0, bad])


def test_demand_profile_rejects_entry_changed_after_construction():
    e = OdDemand(100, 105, [1.0])
    e.per_period.append(-2.0)
    with pytest.raises(ValueError, match="period 1"):
        DemandProfile([e])


def test_od_demand_accepts_zero_and_negative_zero():
    assert OdDemand(100, 105, [0.0, -0.0, 3]).per_period == [0.0, -0.0, 3]


@pytest.mark.parametrize("bad", [-1, 2.0, True, "3", None])
def test_load_params_reject_bad_num_steps(bad):
    with pytest.raises(ValueError, match="num_steps must be an int of at least 0"):
        LoadParams(bad)


def test_load_params_accept_zero():
    assert LoadParams(0).num_steps == 0


# Routing.


def corridor(dest_kind: NodeKind = NodeKind.DESTINATION, connector_spd: float = 40.0) -> Network:
    """Origin 100, regular nodes 1 and 2, destination 105, plus a spur 2 to 3."""
    return Network(
        [n(100, NodeKind.ORIGIN), n(1), n(2, dest_kind), n(3), n(105, NodeKind.DESTINATION)],
        [
            lk(11, 100, 1, True, spd=connector_spd),
            lk(1, 1, 2),
            lk(12, 2, 105, True),
            lk(2, 2, 3),
        ],
    )


def test_routes_for_demand_rejects_unreachable_pair():
    net = corridor()
    with pytest.raises(ValueError, match="demand 105->100 is positive but the destination cannot be reached"):
        routes_for_demand(net, DemandProfile([OdDemand(105, 100, [1.0])]))


def test_routes_for_demand_rejects_pair_behind_zero_speed_dummy():
    net = corridor(connector_spd=0.0)
    with pytest.raises(ValueError, match="demand 100->105 is positive"):
        routes_for_demand(net, DemandProfile([OdDemand(100, 105, [1.0])]))


def test_routes_for_demand_still_skips_zero_demand_unreachable_pair():
    net = corridor()
    demand = DemandProfile([OdDemand(105, 100, [0.0]), OdDemand(100, 105, [1.0])])
    assert [r.links for r in routes_for_demand(net, demand)] == [[11, 1, 12]]


@pytest.mark.parametrize("o, d, role", [(999, 105, "origin"), (100, 999, "destination")])
def test_routes_for_demand_rejects_unknown_node(o, d, role):
    with pytest.raises(ValueError, match=f"unknown {role} node 999"):
        routes_for_demand(corridor(), DemandProfile([OdDemand(o, d, [1.0])]))


def test_routes_for_demand_rejects_origin_equal_to_destination():
    with pytest.raises(ValueError, match="same origin and destination"):
        routes_for_demand(corridor(), DemandProfile([OdDemand(100, 100, [1.0])]))


# Route sanity in the cell path, which every model variant uses.


def test_cell_path_rejects_route_without_links():
    g = build_cell_graph(corridor())
    with pytest.raises(ValueError, match="route 100->100 has no links"):
        cell_path(g, Route(100, 100, [100], []))


def test_cell_path_rejects_route_ending_at_node_with_out_links():
    # Node 2 is a destination but has out-links, so its in-cell is not a sink without successors.
    net = corridor(dest_kind=NodeKind.DESTINATION)
    g = build_cell_graph(net)
    route = shortest_route(net, 100, 2)
    with pytest.raises(ValueError, match="not a sink cell without successors"):
        cell_path(g, route)


def test_cell_path_rejects_route_ending_at_regular_dead_end():
    net = corridor()
    g = build_cell_graph(net)
    with pytest.raises(ValueError, match="not a sink cell"):
        cell_path(g, shortest_route(net, 100, 3))


def test_cell_path_rejects_unknown_link():
    g = build_cell_graph(corridor())
    with pytest.raises(ValueError, match="uses link 77"):
        cell_path(g, Route(100, 105, [100, 1, 105], [11, 77]))


@pytest.mark.parametrize("model", [AggregateCtm, ProportionalCtm, ExactFifoCtm])
def test_every_variant_rejects_route_that_overshoots(model):
    net = corridor(dest_kind=NodeKind.DESTINATION)
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 2, [1.0])])
    routes = [shortest_route(net, 100, 2)]
    with pytest.raises(ValueError, match="not a sink cell"):
        model().load(g, net, demand, routes, LoadParams(5), CollectingSink())


@pytest.mark.parametrize("model", [AggregateCtm, ProportionalCtm, ExactFifoCtm])
def test_every_variant_rejects_empty_route(model):
    net = corridor()
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 100, [1.0])])
    with pytest.raises(ValueError, match="has no links"):
        model().load(g, net, demand, [Route(100, 100, [100], [])], LoadParams(5), CollectingSink())


# Aggregate CTM injection.


def two_entry_net() -> Network:
    """Origin 100 has two connectors, to node 1 (listed first) and to node 2."""
    return Network(
        [n(100, NodeKind.ORIGIN), n(1), n(2), n(105, NodeKind.DESTINATION), n(106, NodeKind.DESTINATION)],
        [
            lk(11, 100, 1, True),
            lk(13, 100, 2, True),
            lk(1, 1, 105),
            lk(2, 2, 106),
        ],
    )


def test_aggregate_injects_at_first_cell_of_route():
    net = two_entry_net()
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 106, [4.0])])
    routes = routes_for_demand(net, demand)
    assert routes[0].links == [13, 2]
    sink = CollectingSink()
    AggregateCtm().load(g, net, demand, routes, LoadParams(1), sink)
    assert sink.steps[0].cells[g.first_cell_of(13)].inflow == 4.0
    assert sink.steps[0].cells[g.first_cell_of(11)].inflow == 0.0


def test_aggregate_rejects_positive_demand_without_route():
    net = two_entry_net()
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 106, [4.0])])
    with pytest.raises(ValueError, match="demand 100->106 is positive but no route carries it"):
        AggregateCtm().load(g, net, demand, [], LoadParams(1), CollectingSink())


def test_aggregate_ignores_zero_demand_without_route():
    net = two_entry_net()
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 106, [0.0])])
    s = AggregateCtm().load(g, net, demand, [], LoadParams(2), CollectingSink())
    assert s.cumulative_injected == 0.0


# Turning fractions.


def test_turning_rejects_link_missing_from_cell_graph():
    net = two_entry_net()
    g = build_cell_graph(net)
    wider = Network(
        list(net.nodes()) + [n(107, NodeKind.DESTINATION)],
        net.links() + [lk(3, 1, 107)],
    )
    route = Route(100, 107, [100, 1, 107], [11, 3])
    demand = DemandProfile([OdDemand(100, 107, [1.0])])
    with pytest.raises(ValueError, match="turns from link 11 to link 3"):
        turning.compute(g, wider, [route], demand)
