"""Expansion of a route into the sequence of cells a vehicle traverses."""
from __future__ import annotations

from exactfifo.discretize import CellGraph
from exactfifo.routing import Route


def cell_path(graph: CellGraph, route: Route) -> list[int]:
    """Cells of each route link in order, concatenated. Time O(links * cells)."""
    out: list[int] = []
    for l in route.links:
        out.extend(graph.cells_of_link(l))
    return out
