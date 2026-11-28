"""Unit tests for the flow functions, the node model and the turning fractions."""
from __future__ import annotations

import math

import pytest

from exactfifo._numerics import left_fold_sum
from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.discretize import build_cell_graph
from exactfifo.flow import flow_1to1, receiving, sending
from exactfifo.network import Link, Network, Node, NodeKind
from exactfifo.node_model import assert_node_flows_valid, effective_priorities, node_flows
from exactfifo.routing import routes_for_demand
from exactfifo import turning

INF = math.inf


def approx(a: float, b: float) -> bool:
    return abs(a - b) < 1e-9


# Flow functions.


def test_sending_is_capped_by_capacity_and_occupancy():
    assert sending(3.0, 15.0) == 3.0
    assert sending(40.0, 15.0) == 15.0


def test_receiving_is_capped_by_capacity_and_free_space():
    assert receiving(0.0, 15.0, 45.0) == 15.0
    assert receiving(43.0, 15.0, 45.0) == 2.0
    assert receiving(45.0, 15.0, 45.0) == 0.0


def test_flow_is_the_min_of_send_and_receive():
    assert flow_1to1(3.0, 15.0) == 3.0
    assert flow_1to1(15.0, 2.0) == 2.0


def test_infinite_capacity_dummy_cell_never_limits():
    assert sending(5.0, INF) == 5.0
    assert receiving(1e9, INF, INF) == INF


# Node model.


def test_simple_merge_is_capacity_proportional():
    q = node_flows([10.0, 30.0], [[1.0], [1.0]], [20.0], [1.0, 1.0])
    assert approx(q[0][0], 10.0) and approx(q[1][0], 10.0)


def test_invariance_principle_holds():
    q = node_flows([0.5, 2.0], [[1.0], [1.0]], [2.0], [2.0, 3.0])
    assert approx(q[0][0], 0.5) and approx(q[1][0], 1.5)
    q2 = node_flows([0.5, 3.0], [[1.0], [1.0]], [2.0], [2.0, 3.0])
    assert approx(q2[0][0], 0.5) and approx(q2[1][0], 1.5)


def test_priority_proportional_split_when_both_supply_constrained():
    q = node_flows([2.0, 2.0], [[1.0], [1.0]], [2.0], [2.0, 3.0])
    assert approx(q[0][0], 0.8) and approx(q[1][0], 1.2)


@pytest.mark.parametrize(
    "s1,s2,r,p1,p2",
    [(3.0, 7.0, 8.0, 1.0, 4.0), (10.0, 2.0, 5.0, 3.0, 1.0), (1.0, 1.0, 5.0, 2.0, 9.0)],
)
def test_miso_two_input_closed_form_oracle(s1, s2, r, p1, p2):
    # Closed form for a two-in one-out merge (Wright et al., 2017, appendix B).
    f1o = max(min(s1, max(p1 / (p1 + p2) * r, r - s2)), 0.0)
    f2o = max(min(s2, max(p2 / (p1 + p2) * r, r - s1)), 0.0)
    q = node_flows([s1, s2], [[1.0], [1.0]], [r], [p1, p2])
    assert approx(q[0][0], f1o) and approx(q[1][0], f2o)


def test_infinite_receiving_sink_drains_full_demand():
    q = node_flows([7.0], [[1.0]], [INF], [15.0])
    assert approx(q[0][0], 7.0)
    q2 = node_flows([10.0], [[0.5, 0.5]], [3.0, INF], [15.0])
    assert approx(q2[0][0], 3.0) and approx(q2[0][1], 3.0)


def test_infinite_priority_conduit_takes_merge_priority_no_nan():
    q = node_flows([5.0, 5.0], [[1.0], [1.0]], [6.0], [INF, 15.0])
    assert approx(q[0][0], 5.0) and approx(q[1][0], 1.0)
    assert all(math.isfinite(v) for row in q for v in row)
    assert approx(node_flows([4.0], [[1.0]], [10.0], [INF])[0][0], 4.0)
    assert approx(node_flows([10.0], [[1.0]], [6.0], [INF])[0][0], 6.0)


def test_infinite_priority_diverge_preserves_single_alpha_holdback():
    q = node_flows([12.0], [[0.5, 0.5]], [15.0, 1.0], [INF])
    assert approx(q[0][0], 1.0) and approx(q[0][1], 1.0)


def test_strict_fifo_diverge_holds_back_whole_inlink():
    q = node_flows([15.0], [[0.5, 0.5]], [3.0, 100.0], [1.0])
    assert approx(q[0][0], 3.0) and approx(q[0][1], 3.0)


def test_unconstrained_passes_full_demand():
    q = node_flows([4.0, 6.0], [[1.0, 0.0], [0.0, 1.0]], [100.0, 100.0], [1.0, 1.0])
    assert approx(q[0][0], 4.0) and approx(q[1][1], 6.0)


def test_supply_feasible_at_convergence():
    q = node_flows([10.0, 10.0], [[0.5, 0.5], [0.5, 0.5]], [5.0, 100.0], [1.0, 1.0])
    assert q[0][0] + q[1][0] <= 5.0 + 1e-9


def test_flow_maximal_on_multi_conflict_junction():
    q = node_flows(
        [20.0, 20.0, 20.0],
        [[0.5, 0.5], [1.0, 0.0], [0.0, 1.0]],
        [5.0, 5.0],
        [1.0, 1.0, 1.0],
    )
    into0 = q[0][0] + q[1][0] + q[2][0]
    into1 = q[0][1] + q[1][1] + q[2][1]
    assert approx(into0, 5.0) and approx(into1, 5.0)
    assert approx(left_fold_sum(v for row in q for v in row), 10.0)


def test_effective_priorities_finitizes_infinite_conduit():
    p = effective_priorities([INF, 15.0], 20.0)
    assert approx(p[0], 20.0) and approx(p[1], 15.0)
    assert math.isfinite(effective_priorities([INF], INF)[0])


def test_assert_node_flows_valid_accepts_valid_and_rejects_invalid():
    s, b, r, p = [2.0, 2.0], [[1.0], [1.0]], [2.0], [2.0, 3.0]
    assert_node_flows_valid(s, b, r, p, node_flows(s, b, r, p))
    with pytest.raises(AssertionError):
        assert_node_flows_valid(s, b, r, p, [[2.0], [2.0]])


def test_beta_row_sum_contract_is_checked_in_debug(monkeypatch):
    from exactfifo import _debug

    monkeypatch.setattr(_debug, "DEBUG", True)
    with pytest.raises(AssertionError, match="beta row sums"):
        node_flows([10.0], [[0.5, 0.2]], [100.0, 100.0], [1.0])


# Turning fractions.


def test_splits_demand_at_diverge():
    node = lambda id, k: Node(id, 0.0, 0.0, k)  # noqa: E731
    mk = lambda id, s, e, d: Link(id, s, e, 400.0, 20.0, d, 40.0, 1000.0, 135.0, 1800.0)  # noqa: E731
    net = Network(
        [
            node(100, NodeKind.ORIGIN),
            node(1, NodeKind.REGULAR),
            node(3, NodeKind.REGULAR),
            node(40, NodeKind.DESTINATION),
            node(50, NodeKind.DESTINATION),
        ],
        [mk(12, 100, 1, True), mk(1, 1, 3, False), mk(3, 3, 40, False), mk(9, 3, 50, False)],
    )
    g = build_cell_graph(net)
    demand = DemandProfile([OdDemand(100, 40, [10.0]), OdDemand(100, 50, [10.0])])
    tf = turning.compute(g, net, routes_for_demand(net, demand), demand)
    j3 = next(i for i, j in enumerate(g.junctions()) if j.node == 3)
    ic = g.last_cell_of(1)
    assert approx(tf.beta(j3, ic, g.first_cell_of(3)), 0.5)
    assert approx(tf.beta(j3, ic, g.first_cell_of(9)), 0.5)


def test_debug_checks_reject_nan_receiving():
    from exactfifo import _debug

    was = _debug.DEBUG
    _debug.set_debug(True)
    try:
        with pytest.raises(AssertionError, match="NaN"):
            node_flows([5.0], [[1.0]], [float("nan")], [1.0])
    finally:
        _debug.set_debug(was)
