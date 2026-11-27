"""Test network 3: a combined merge and diverge node.

Node 3 has two in-links (1 and 2) and two out-links (3 open, 4 blocked at
120 veh/h). In-link 1 carries vehicles bound for the blocked exit first
(periods 0 to 4) and vehicles bound for the open exit second (periods 5 to 9).
In-link 2 feeds a steady side stream into the open exit. Under FIFO the
vehicles at the front of in-link 1 hold back those behind them.
"""
from __future__ import annotations

from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.network import Link, Network, Node, NodeKind

LINKS = [1, 2, 3, 4]
NUM_STEPS = 300


def _link(id: int, s: int, e: int, dummy: bool, cap: float) -> Link:
    return Link(id, s, e, 400.0, 20.0, dummy, 40.0, 1000.0, 135.0, cap)


def build() -> tuple[Network, DemandProfile]:
    """Network and demand. Route order: 0 open exit, 1 blocked exit, 2 side stream."""
    node = lambda id, kind: Node(id, 0.0, 0.0, kind)  # noqa: E731
    net = Network(
        [
            node(100, NodeKind.ORIGIN),
            node(102, NodeKind.ORIGIN),
            node(1, NodeKind.REGULAR),
            node(2, NodeKind.REGULAR),
            node(3, NodeKind.REGULAR),
            node(105, NodeKind.DESTINATION),
            node(107, NodeKind.DESTINATION),
        ],
        [
            _link(11, 100, 1, True, 1800.0),
            _link(1, 1, 3, False, 1800.0),
            _link(12, 102, 2, True, 1800.0),
            _link(2, 2, 3, False, 1800.0),
            _link(3, 3, 105, False, 1800.0),
            _link(4, 3, 107, False, 120.0),
        ],
    )
    blocked = [8.0 if t < 5 else 0.0 for t in range(10)]
    open_ = [8.0 if t >= 5 else 0.0 for t in range(10)]
    side = [4.0] * 10
    demand = DemandProfile(
        [OdDemand(100, 105, open_), OdDemand(100, 107, blocked), OdDemand(102, 105, side)]
    )
    return net, demand


class expected:
    """Reference values on this network.

    ``EXACT_TV_LINK1_MAX`` bounds the exact engine's composition total variation
    on link 1. The first-exit ticks index route 0.
    """

    EXACT_TV_LINK1_MAX = 1e-9
    COMMODITY_TV_LINK1 = 0.3831
    FIRST_OPEN_EXIT_TICK_EXACT = 43
    FIRST_OPEN_EXIT_TICK_COMMODITY = 9
    TOL_4DP = 5e-5
