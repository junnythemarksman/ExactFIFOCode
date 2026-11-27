"""Test network 1: two routes merge onto a shared link and then diverge.

Route A (100 to 105) and route B (102 to 107) merge at node 3, share link 3,
and diverge at node 4. Both tail links (4 and 5) are bottlenecks, so link 3
keeps a mixed queue. Route A departs in periods 0 to 3 and route B in periods
4 to 7, 10 vehicles per period each.
"""
from __future__ import annotations

from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.network import Link, Network, Node, NodeKind

NUM_STEPS = 200
DV = 0.5
TICK_S = 30.0
# Links tracked by the metrics: the two feeders, the shared link and the two tails.
LINKS = [1, 2, 3, 4, 5]


def _link(id: int, s: int, e: int, dummy: bool, cap: float) -> Link:
    return Link(id, s, e, 400.0, 20.0, dummy, 40.0, 1000.0, 135.0, cap)


def build() -> tuple[Network, DemandProfile]:
    node = lambda id, kind: Node(id, 0.0, 0.0, kind)  # noqa: E731
    net = Network(
        [
            node(100, NodeKind.ORIGIN),
            node(102, NodeKind.ORIGIN),
            node(1, NodeKind.REGULAR),
            node(2, NodeKind.REGULAR),
            node(3, NodeKind.REGULAR),
            node(4, NodeKind.REGULAR),
            node(5, NodeKind.REGULAR),
            node(6, NodeKind.REGULAR),
            node(105, NodeKind.DESTINATION),
            node(107, NodeKind.DESTINATION),
        ],
        [
            _link(11, 100, 1, True, 1800.0),
            _link(1, 1, 3, False, 1800.0),
            _link(12, 102, 2, True, 1800.0),
            _link(2, 2, 3, False, 1800.0),
            _link(3, 3, 4, False, 900.0),
            _link(4, 4, 5, False, 120.0),
            _link(15, 5, 105, True, 1800.0),
            _link(5, 4, 6, False, 120.0),
            _link(17, 6, 107, True, 1800.0),
        ],
    )
    a = [10.0 if t < 4 else 0.0 for t in range(8)]
    b = [10.0 if t >= 4 else 0.0 for t in range(8)]
    demand = DemandProfile([OdDemand(100, 105, a), OdDemand(102, 107, b)])
    return net, demand


class expected:
    """Reference values of the metrics on this network, at 4-decimal precision."""

    # Composition total variation on link 3, sampled per tick.
    EXACT_TV_LINK3 = 0.0178
    COMMODITY_TV_LINK3 = 0.1525
    LEVEL2_TV_LINK3 = 0.0178
    TOL_4DP = 5e-5

    # Network-wide order measures and the share of cross-route pair mass they settle.
    EXACT_ORDER_D = 0.0
    EXACT_ORDER_PAIRS = 0.0
    EXACT_ORDER_COVERAGE = 0.974063
    EXACT_ORDER_UPPER = 41.5
    COMMODITY_ORDER_D = 0.30375
    COMMODITY_ORDER_PAIRS = 452.8516
    COMMODITY_ORDER_COVERAGE = 0.956405
    COMMODITY_ORDER_UPPER = 522.6038
    LEVEL2_ORDER_D = 0.0
    LEVEL2_ORDER_PAIRS = 0.0
    LEVEL2_ORDER_COVERAGE = 0.974063
    LEVEL2_ORDER_UPPER = 41.5
    # Pair mass is in veh^2 and runs to hundreds, so it gets a looser absolute tolerance.
    TOL_PAIRS = 1e-3
