"""Static turning fractions derived from routes and demand.

``beta(junction, in_cell, out_cell)`` is the fraction of the in-cell's flow
that turns into the out-cell, weighted by the total demand of each route's
origin-destination pair.
"""
from __future__ import annotations

from dataclasses import dataclass

from exactfifo._numerics import left_fold_sum
from exactfifo.demand import DemandProfile
from exactfifo.discretize import CellGraph
from exactfifo.network import Network
from exactfifo.routing import Route


@dataclass
class TurningFractions:
    _beta: dict[tuple[int, int, int], float]

    def beta(self, junction: int, in_cell: int, out_cell: int) -> float:
        """Fraction in ``[0, 1]``; 0.0 for a turn no route uses."""
        return self._beta.get((junction, in_cell, out_cell), 0.0)


def compute(
    graph: CellGraph, net: Network, routes: list[Route], demand: DemandProfile
) -> TurningFractions:
    """Turning fractions at every junction.

    Each route adds the total demand of its pair (summed over periods, then over
    entries with that pair) to every turn it takes. Turn demands are then
    normalized per ``(junction, in_cell)``, so the fractions of an in-cell sum to
    1. An in-cell with zero total gets no fractions. Pairs with no positive
    demand are skipped. A turn whose links are not both in the cell graph
    raises ``ValueError``, as the reference implementation panics there.

    The normalizing total of an in-cell is summed in ascending out-cell order.
    The reference implementation sums it in hash-map order, which varies from
    run to run, so the fractions agree with it within about 1 ulp (well inside
    1e-9) rather than bit for bit when an in-cell has three or more turns. With
    one or two turns the sum is exact in any order.

    Time O(routes * route length * links), space O(turns).
    """
    od_demand: dict[tuple[int, int], float] = {}
    for e in demand.entries:
        key = (e.origin, e.dest)
        od_demand[key] = od_demand.get(key, 0.0) + left_fold_sum(e.per_period)

    node_to_junction: dict[int, int] = {}
    for idx, j in enumerate(graph.junctions()):
        node_to_junction[j.node] = idx

    link_end = {}
    for l in net.links():
        link_end.setdefault(l.id, l.end)

    turn_demand: dict[tuple[int, int, int], float] = {}
    for route in routes:
        w = od_demand.get((route.origin, route.dest), 0.0)
        if w <= 0.0:
            continue
        for link_a, link_b in zip(route.links, route.links[1:]):
            node = link_end.get(link_a)
            if node is None:
                continue
            j_idx = node_to_junction.get(node)
            if j_idx is None:
                continue
            in_cell = graph.last_cell_of(link_a)
            out_cell = graph.first_cell_of(link_b)
            if in_cell is None or out_cell is None:
                raise ValueError(
                    f"route {route.origin}->{route.dest} turns from link {link_a} to link {link_b}, "
                    "which are not both in the cell graph"
                )
            key3 = (j_idx, in_cell, out_cell)
            turn_demand[key3] = turn_demand.get(key3, 0.0) + w

    totals: dict[tuple[int, int], float] = {}
    for (j, in_cell, _out) in sorted(turn_demand):
        d = turn_demand[(j, in_cell, _out)]
        totals[(j, in_cell)] = totals.get((j, in_cell), 0.0) + d
    beta: dict[tuple[int, int, int], float] = {}
    for (j, in_cell, out_cell), d in turn_demand.items():
        total = totals[(j, in_cell)]
        if total > 0.0:
            beta[(j, in_cell, out_cell)] = d / total
    return TurningFractions(beta)
