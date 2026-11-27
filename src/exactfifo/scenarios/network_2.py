"""Test network 2: a loop of links with four overlapping routes.

Four routes overlap around a cycle, two receiving bottlenecks restrict it, and
demand is sustained at rates that include irrational values (2 pi and 2 e), so
groups of vehicles split, merge and diverge before they leave the network. The
network has 54 cells with one link per cell. Every junction is a pure merge
(two in, one out) or a pure diverge (one in, two out).

Merge shares are proportional to capacity. At the two source merges the
finite connector priorities give 0.5 and 0.5. At the two merges fed by a
bottleneck the shares are 25 to 5 in variant A. Variant B moves the 5 veh per
tick restriction one cell upstream, which restores 25 to 25.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.network import Link, Network, Node, NodeKind
from exactfifo.routing import Route

# (cell id, successors).
ADJ: list[tuple[int, list[int]]] = [
    (9, [900]),
    (900, [901]),
    (901, [1]),
    (10, [1000]),
    (1000, [1001]),
    (1001, [5]),
    (1, [100]),
    (100, [101]),
    (101, [2]),
    (2, [200]),
    (200, [201]),
    (201, [2003, 4003]),
    (2003, [300]),
    (300, [301]),
    (301, [2004, 4004]),
    (2004, [400]),
    (400, [401]),
    (401, [5]),
    (5, [500]),
    (500, [501]),
    (501, [6]),
    (6, [600]),
    (600, [601]),
    (601, [2007, 4007]),
    (2007, [700]),
    (700, [701]),
    (701, [2]),
    (4003, [306]),
    (306, [307]),
    (307, [6]),
    (4004, [408]),
    (408, [409]),
    (409, [2012, 4012]),
    (4007, [714]),
    (714, [715]),
    (715, [2008, 4008]),
    (2008, [800]),
    (800, [801]),
    (801, [1]),
    (4008, [816]),
    (816, [817]),
    (817, [2011, 4011]),
    (2011, [1100]),
    (1100, [1101]),
    (1101, []),
    (4011, [1133]),
    (1133, [1134]),
    (1134, []),
    (2012, [1200]),
    (1200, [1201]),
    (1201, []),
    (4012, [1236]),
    (1236, [1237]),
    (1237, []),
]

# Cells without a capacity limit, modeled as dummy conduits.
UNLIMITED = [
    9, 900, 901, 10, 1000, 1001, 301, 4004, 408, 409, 4008, 816, 817, 2011, 4011, 2012, 4012, 1100,
    1101, 1133, 1134, 1200, 1201, 1236, 1237,
]
# Receiving bottlenecks with a flow capacity of 5 veh per tick.
BOTTLENECK = [307, 701]

R10 = [
    9, 900, 901, 1, 100, 101, 2, 200, 201, 2003, 300, 301, 2004, 400, 401, 5, 500, 501, 6, 600,
    601, 4007, 714, 715, 4008, 816, 817, 2011, 1100, 1101,
]
R11 = [
    9, 900, 901, 1, 100, 101, 2, 200, 201, 4003, 306, 307, 6, 600, 601, 4007, 714, 715, 4008, 816,
    817, 4011, 1133, 1134,
]
R12 = [
    10, 1000, 1001, 5, 500, 501, 6, 600, 601, 4007, 714, 715, 2008, 800, 801, 1, 100, 101, 2, 200,
    201, 2003, 300, 301, 4004, 408, 409, 2012, 1200, 1201,
]
R13 = [
    10, 1000, 1001, 5, 500, 501, 6, 600, 601, 2007, 700, 701, 2, 200, 201, 2003, 300, 301, 4004,
    408, 409, 4012, 1236, 1237,
]

# Ring-interior conduits that the bounded benchmark gives a finite capacity.
RING_INTERIOR = [301, 4004, 408, 409, 4008, 816, 817]

# Display coordinates (x, y) per node id.
NODE_XY: dict[int, tuple[float, float]] = {
    9: (100.0, -200.0),
    10: (600.0, -200.0),
    300001: (233.0, -233.0),
    300002: (333.0, -300.0),
    300005: (467.0, -167.0),
    300006: (367.0, -100.0),
    300009: (133.0, -200.0),
    300010: (567.0, -200.0),
    300100: (267.0, -267.0),
    300101: (300.0, -300.0),
    300200: (367.0, -300.0),
    300201: (400.0, -300.0),
    300300: (467.0, -300.0),
    300301: (500.0, -300.0),
    300306: (400.0, -167.0),
    300307: (400.0, -100.0),
    300400: (500.0, -233.0),
    300401: (500.0, -200.0),
    300408: (567.0, -300.0),
    300409: (600.0, -300.0),
    300500: (433.0, -133.0),
    300600: (333.0, -100.0),
    300601: (300.0, -100.0),
    300700: (300.0, -233.0),
    300714: (233.0, -100.0),
    300715: (200.0, -100.0),
    300800: (200.0, -167.0),
    300801: (200.0, -200.0),
    300816: (133.0, -100.0),
    300817: (100.0, -100.0),
    300900: (167.0, -200.0),
    301000: (533.0, -200.0),
    301100: (33.0, -100.0),
    301133: (100.0, -33.0),
    301200: (667.0, -300.0),
    301236: (600.0, -367.0),
    302003: (433.0, -300.0),
    302004: (500.0, -267.0),
    302007: (300.0, -167.0),
    302008: (200.0, -133.0),
    302011: (67.0, -100.0),
    302012: (633.0, -300.0),
    304003: (400.0, -233.0),
    304004: (533.0, -300.0),
    304007: (267.0, -100.0),
    304008: (167.0, -100.0),
    304011: (100.0, -67.0),
    304012: (600.0, -333.0),
    401101: (0.0, -100.0),
    401134: (100.0, 0.0),
    401201: (700.0, -300.0),
    401237: (600.0, -400.0),
}


@dataclass(frozen=True)
class Cfg:
    """Configuration of the loop network.

    ``faithful(variant_b)`` gives the reference instance. The other settings make
    a controlled benchmark. ``bounded_ring`` gives the ring-interior conduits a
    finite capacity, so the mass in the network can become stationary.
    ``rational`` replaces the irrational transition rates by nearby dyadic
    rationals, as a control. ``bottleneck_q`` is the flow capacity of the two
    bottlenecks in veh per tick. ``sustained`` gives the rates of routes 10 and
    12 and of routes 11 and 13 from period 8 on.
    """

    variant_b: bool
    bounded_ring: bool
    rational: bool
    bottleneck_q: float
    sustained: tuple[float, float]

    @staticmethod
    def faithful(variant_b: bool) -> "Cfg":
        return Cfg(variant_b, False, False, 5.0, (10.0, 5.0))

    @staticmethod
    def bench(rational: bool) -> "Cfg":
        return Cfg(False, True, rational, 5.0, (6.0, 3.0))


def build(cfg: Cfg) -> tuple[Network, list[Route], DemandProfile]:
    """Network, the four routes and their demand for configuration ``cfg``.

    Node ids follow from the cells. The tail node of cell ``c`` is ``c`` for a
    source cell and ``300000 + min(predecessors)`` otherwise. The head node is the
    tail node of its first successor, or ``400000 + c`` for a sink cell.
    """
    variant_b = cfg.variant_b
    adj: dict[int, list[int]] = {c: list(s) for c, s in ADJ}
    if variant_b:
        adj[30699] = [307]
        adj[70099] = [701]
        adj[306][0] = 30699
        adj[700][0] = 70099
    adj = {k: adj[k] for k in sorted(adj)}
    preds: dict[int, list[int]] = {}
    for c, succs in adj.items():
        preds.setdefault(c, [])
        for s in succs:
            preds.setdefault(s, []).append(c)

    def tail(c: int) -> int:
        p = preds[c]
        return c if not p else 300_000 + min(p)

    def head(c: int) -> int:
        s = adj[c]
        return tail(s[0]) if s else 400_000 + c

    node_ids: set[int] = set()
    for c in adj:
        node_ids.add(tail(c))
        node_ids.add(head(c))
    nodes = []
    for nid in sorted(node_ids):
        x, y = NODE_XY.get(nid, (0.0, 0.0))
        if nid < 300_000:
            kind = NodeKind.ORIGIN
        elif nid >= 400_000:
            kind = NodeKind.DESTINATION
        else:
            kind = NodeKind.REGULAR
        nodes.append(Node(nid, x, y, kind))

    def is_unlimited(c: int) -> bool:
        return c in UNLIMITED and not (cfg.bounded_ring and c in RING_INTERIOR)

    def q5(c: int) -> bool:
        return c in (30699, 70099) if variant_b else c in BOTTLENECK

    # One link per cell: 60 km/h and 500 m with a 30 s tick give one cell per
    # link. Flow capacity 3000 veh/h is 25 veh per tick; jam occupancy is
    # 150 veh/km * 0.5 km = 75 veh.
    links = [
        Link(
            id=c,
            start=tail(c),
            end=head(c),
            fftt_ds=300.0,
            min_headway_ds=20.0,
            is_dummy=is_unlimited(c),
            free_speed_kmh=60.0,
            length_m=500.0,
            jam_density_vpk=150.0,
            capacity_vph=cfg.bottleneck_q * 120.0 if q5(c) else 3000.0,
        )
        for c in adj
    ]
    net = Network(nodes, links)

    def splice(cells: list[int]) -> list[int]:
        if not variant_b:
            return list(cells)
        out = []
        for c in cells:
            if c == 307:
                out.append(30699)
            if c == 701:
                out.append(70099)
            out.append(c)
        return out

    def mk_route(cells0: list[int]) -> Route:
        cells = splice(cells0)
        for a, b in zip(cells, cells[1:]):
            if b not in adj[a]:
                raise AssertionError(f"route step {a} -> {b} not in adjacency")
        nodes_v = [tail(cells[0])]
        for c in cells:
            nodes_v.append(head(c))
        return Route(nodes_v[0], nodes_v[-1], nodes_v, cells)

    routes = [mk_route(R10), mk_route(R11), mk_route(R12), mk_route(R13)]

    def profile(a: float, b: float, c: float, t: int) -> list[float]:
        return [a] * 7 + [b] + [c] * max(t - 8, 0)

    horizon = 400
    hi, lo = cfg.sustained
    t7a, t7b = (6.25, 5.4375) if cfg.rational else (2.0 * math.pi, 2.0 * math.e)
    demand = DemandProfile(
        [
            OdDemand(routes[0].origin, routes[0].dest, profile(1.0, 5.0, hi, horizon)),
            OdDemand(routes[1].origin, routes[1].dest, profile(25.0, t7a, lo, horizon)),
            OdDemand(routes[2].origin, routes[2].dest, profile(1.0, 5.0, hi, horizon)),
            OdDemand(routes[3].origin, routes[3].dest, profile(25.0, t7b, lo, horizon)),
        ]
    )
    return net, routes, demand


class expected:
    """Reference group populations of the exact engine on this network.

    The ``FAITHFUL_POP_*`` values are for variant A with the faithful demand
    over 400 ticks. The ``BENCH_*`` pairs are the populations at ticks 200 and
    399 of the bounded benchmark with irrational and rational rates.
    """

    NUM_STEPS = 400
    CELLS_VARIANT_A = 54
    FAITHFUL_POP_T79 = 980
    FAITHFUL_POP_T200 = 2962
    FAITHFUL_POP_T399 = 6247
    BENCH_IRR = (645, 635)
    BENCH_RAT = (640, 628)
