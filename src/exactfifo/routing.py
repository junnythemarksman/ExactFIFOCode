"""Shortest-path routes over the link network.

Identifiers follow one convention across the package: node and link ids are
``int`` values read from the network files, cell ids are 0-based ``int``
indices into ``CellGraph.cells``, and vehicle amounts are ``float`` values
(the model is a fluid model, so fractional vehicles are expected).

Routes come from Dijkstra's algorithm with link free-flow travel time in
seconds as the weight.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

from exactfifo import _debug
from exactfifo.demand import DemandProfile
from exactfifo.network import Network


@dataclass
class Route:
    """One route from an origin node to a destination node.

    ``nodes`` lists the node ids visited in order and ``links`` lists the link
    ids traversed in order, so ``len(nodes) == len(links) + 1``.
    """

    origin: int
    dest: int
    nodes: list[int] = field(default_factory=list)
    links: list[int] = field(default_factory=list)


def link_time_s(free_speed_kmh: float, length_m: float) -> float:
    """Free-flow travel time of a link in seconds.

    Domain: free speed in km/h, length in m. Codomain: ``[0, inf]``. A free
    speed that is not positive or not finite gives ``inf`` instead of a
    division by zero, so routing never picks such a link. Time O(1).
    """
    if free_speed_kmh <= 0.0 or not math.isfinite(free_speed_kmh):
        return math.inf
    return length_m / (free_speed_kmh * 1000.0 / 3600.0)


class _HeapItem:
    """Heap entry ordered by cost alone.

    Entries with equal cost compare equal, so ties pop in the order the binary
    heap's sift operations leave them, which matches a max-heap with the
    reversed cost order.
    """

    __slots__ = ("cost", "node")

    def __init__(self, cost: float, node: int) -> None:
        self.cost = cost
        self.node = node

    def __lt__(self, other: "_HeapItem") -> bool:
        return self.cost < other.cost


def shortest_route(net: Network, origin: int, dest: int) -> Route | None:
    """Shortest route from ``origin`` to ``dest`` by free-flow time.

    Returns ``None`` when ``dest`` cannot be reached. Ties between paths of
    equal cost resolve by the order in which links are relaxed: a later path
    replaces an earlier one only when strictly shorter. Time
    O((nodes + links) log links) heap operations, with each relaxation scanning
    the link list, so O(nodes * links) in the worst case.
    """
    dist: dict[int, float] = {origin: 0.0}
    prev: dict[int, tuple[int, int]] = {}
    heap: list[_HeapItem] = []
    heapq.heappush(heap, _HeapItem(0.0, origin))

    while heap:
        item = heapq.heappop(heap)
        cost, node = item.cost, item.node
        if node == dest:
            break
        if cost > dist.get(node, math.inf):
            continue
        for link in net.links_from(node):
            nxt = link.end
            nd = cost + link_time_s(link.free_speed_kmh, link.length_m)
            if nd < dist.get(nxt, math.inf):
                dist[nxt] = nd
                prev[nxt] = (node, link.id)
                heapq.heappush(heap, _HeapItem(nd, nxt))

    if dest not in dist:
        return None
    nodes = [dest]
    links: list[int] = []
    cur = dest
    while cur != origin:
        p = prev.get(cur)
        if p is None:
            return None
        links.append(p[1])
        nodes.append(p[0])
        cur = p[0]
    nodes.reverse()
    links.reverse()
    return Route(origin, dest, nodes, links)


def routes_for_demand(net: Network, demand: DemandProfile) -> list[Route]:
    """One shortest route per demand entry with any positive period.

    Entries with no positive period are skipped, so the result is a
    subsequence of the entries in entry order. An entry with positive demand
    raises ``ValueError`` when its origin or destination is not a node of the
    network, when the origin equals the destination, or when the destination
    cannot be reached. A link whose free speed is not positive and finite
    costs ``inf`` and is never used, and that holds for a dummy link too.
    The reference implementation skips such entries silently, which drops
    vehicles that ``DemandProfile.total`` still counts. Time O(entries)
    shortest-path searches.
    """
    out: list[Route] = []
    for e in demand.entries:
        if not any(d > 0.0 for d in e.per_period):
            continue
        for role, node in (("origin", e.origin), ("destination", e.dest)):
            if net.node(node) is None:
                raise ValueError(f"demand {e.origin}->{e.dest} has unknown {role} node {node}")
        if e.origin == e.dest:
            raise ValueError(f"demand {e.origin}->{e.dest} has the same origin and destination")
        r = shortest_route(net, e.origin, e.dest)
        if r is None:
            raise ValueError(
                f"demand {e.origin}->{e.dest} is positive but the destination cannot be reached "
                "over links with positive finite free speed"
            )
        out.append(r)
    return out


def align_entries_to_routes(demand: DemandProfile, routes: list[Route]) -> list[int | None]:
    """Map each demand entry to the index of the route that carries its flow.

    Two shapes of ``routes`` are supported, told apart by length.

    1. Index-aligned routes have the same length as the entries and agree with
       them pair by pair on origin and destination. Entry ``i`` maps to route
       ``i``, even when its demand is zero.
    2. Filtered routes are the output of ``routes_for_demand``, a subsequence of
       the entries. Entries are matched in order, and the cursor advances only on
       a positive-demand entry whose pair matches the current route.

    ``None`` means no route serves that entry, which is legitimate only for a
    zero-demand or unroutable entry. Equal lengths with disagreeing pairs fit
    neither shape and raise ``AssertionError`` when debug checks are on.
    Time O(entries + routes), space O(entries).
    """
    index_aligned = len(routes) == len(demand.entries) and all(
        r.origin == e.origin and r.dest == e.dest for e, r in zip(demand.entries, routes)
    )
    if _debug.DEBUG:
        _debug.check(
            index_aligned or len(routes) != len(demand.entries),
            "routes and demand entries have equal length but the ODs disagree pairwise: "
            "neither the index-aligned nor the filtered shape, so flow would be silently dropped",
        )
    if index_aligned:
        return list(range(len(demand.entries)))
    ri = 0
    out: list[int | None] = []
    for e in demand.entries:
        if (
            any(v > 0.0 for v in e.per_period)
            and ri < len(routes)
            and routes[ri].origin == e.origin
            and routes[ri].dest == e.dest
        ):
            out.append(ri)
            ri += 1
        else:
            out.append(None)
    return out
