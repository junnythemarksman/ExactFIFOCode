"""Expansion of a route into the sequence of cells a vehicle traverses."""
from __future__ import annotations

from exactfifo.discretize import CellGraph
from exactfifo.routing import Route


def cell_path(graph: CellGraph, route: Route) -> list[int]:
    """Cells of each route link in order, concatenated. Time O(links * cells).

    Every model variant expands its routes here, so this is where a route is
    checked. A route must have at least one link, every link must be in the
    graph, and the last cell must be a sink cell with no successor. Otherwise
    ``ValueError`` is raised, because the vehicles of such a route would
    overshoot their destination, stop at a diverge with no next cell or stay
    in the network forever. The reference implementation does not check this.
    """
    if not route.links:
        raise ValueError(f"route {route.origin}->{route.dest} has no links")
    out: list[int] = []
    for l in route.links:
        cells = graph.cells_of_link(l)
        if not cells:
            raise ValueError(f"route {route.origin}->{route.dest} uses link {l}, which is not in the cell graph")
        out.extend(cells)
    last = out[-1]
    if graph.succ[last] or not graph.is_sink(last):
        raise ValueError(
            f"route {route.origin}->{route.dest} ends at cell {last} of link {route.links[-1]}, "
            "which is not a sink cell without successors"
        )
    return out
