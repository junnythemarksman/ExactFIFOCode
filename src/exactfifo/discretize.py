"""Cell discretization: each link becomes a chain of cells (Daganzo, 1994).

A cell is as long as the distance a vehicle covers at free-flow speed in one
clock tick, so the Courant number of every real cell is exactly 1. Dummy links
(centroid connectors) become a single cell with infinite jam occupancy and
infinite flow capacity.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum

from exactfifo import _debug
from exactfifo._numerics import nan_ignoring_max, round_half_away
from exactfifo.network import Link, Network, NodeKind


@dataclass(frozen=True)
class DiscretizeParams:
    """``clock_tick_s`` is the clock tick length in seconds (default 30 s).

    It must be finite and above 0, since the cell length, ``n_max`` and
    ``q_max`` are all proportional to it. Any other value raises ``ValueError``.
    """

    clock_tick_s: float = 30.0

    def __post_init__(self) -> None:
        if not (math.isfinite(self.clock_tick_s) and self.clock_tick_s > 0.0):
            raise ValueError(f"clock_tick_s must be finite and above 0, got {self.clock_tick_s!r}")


class CellKind(Enum):
    OUT = "Out"
    MIDDLE = "Middle"
    IN = "In"


@dataclass(frozen=True)
class Cell:
    """One cell.

    ``n_max`` is the jam occupancy and ``q_max`` the largest flow per tick, both
    in vehicles. Each lies in ``(0, inf]`` and is ``inf`` for a dummy cell.
    """

    id: int
    link: int
    index_in_link: int
    kind: CellKind
    n_max: float
    q_max: float
    is_dummy: bool


def _cell_len_m(link: Link, params: DiscretizeParams) -> float:
    """Distance in m covered at free-flow speed in one tick.

    Domain: free speed in km/h and tick in s, both finite. Codomain: the
    product, which is positive for a real link. Time O(1).
    """
    return link.free_speed_kmh * (params.clock_tick_s / 3600.0) * 1000.0


def courant_number(link: Link, params: DiscretizeParams) -> float:
    """Courant number of a real link: distance per tick over cell length.

    Domain: any link. Codomain: exactly 1.0 for a real link with positive free
    speed, 0.0 for a dummy link, and ``inf`` when the cell length is not
    positive (the zero-division guard). Time O(1).
    """
    if link.is_dummy:
        return 0.0
    cell = _cell_len_m(link, params)
    if cell <= 0.0:
        return math.inf
    return (link.free_speed_kmh * (params.clock_tick_s / 3600.0) * 1000.0) / cell


def num_cells(link: Link, params: DiscretizeParams) -> int:
    """Number of cells of a link: its length over the cell length, rounded.

    Halves round away from zero. Domain: a validated link (finite length, free
    speed above 0). Codomain: an integer of at least 1, and exactly 1 for a
    dummy link. A NaN ratio counts as 0 cells before the floor of 1 applies.
    Time O(1).
    """
    if link.is_dummy:
        return 1
    ratio = round_half_away(link.length_m / _cell_len_m(link, params))
    n = 0 if math.isnan(ratio) else int(ratio)
    return max(n, 1)


def cells_for_link(link: Link, next_id: int, params: DiscretizeParams) -> tuple[list[Cell], int]:
    """Cells of one link with ids starting at ``next_id``.

    Returns the cells and the next free id. The last cell is ``IN``, the first
    ``OUT`` (unless it is also the last) and the rest ``MIDDLE``. Time O(cells).
    """
    count = num_cells(link, params)
    if link.is_dummy:
        n_max, q_max = math.inf, math.inf
    else:
        len_km = _cell_len_m(link, params) / 1000.0
        n_max = link.jam_density_vpk * len_km
        q_max = link.capacity_vph * (params.clock_tick_s / 3600.0)
    cells = []
    for index_in_link in range(count):
        if index_in_link == count - 1:
            kind = CellKind.IN
        elif index_in_link == 0:
            kind = CellKind.OUT
        else:
            kind = CellKind.MIDDLE
        cells.append(Cell(next_id, link.id, index_in_link, kind, n_max, q_max, link.is_dummy))
        next_id += 1
    return cells, next_id


@dataclass
class Junction:
    """A node with at least one in-link and one out-link.

    ``in_cells`` are the last cells of the in-links and ``out_cells`` the first
    cells of the out-links, both in link order.
    """

    node: int
    in_cells: list[int]
    out_cells: list[int]


@dataclass
class CellGraph:
    """The cell graph of a network.

    ``succ[c]`` and ``pred[c]`` list the downstream and upstream cells of cell
    ``c``. ``clock_tick_s`` is the tick the graph was built with, since cell
    length, ``q_max`` and ``n_max`` all depend on it.
    """

    clock_tick_s: float
    cells: list[Cell]
    succ: list[list[int]]
    pred: list[list[int]]
    first_of_link: dict[int, int] = field(repr=False)
    last_of_link: dict[int, int] = field(repr=False)
    entry_cells: list[tuple[int, int]] = field(repr=False)
    sink_cells: list[int] = field(repr=False)
    _junctions: list[Junction] = field(repr=False)
    _sink_set: set[int] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._sink_set = set(self.sink_cells)

    def is_merge(self, c: int) -> bool:
        return len(self.pred[c]) > 1

    def is_diverge(self, c: int) -> bool:
        return len(self.succ[c]) > 1

    def first_cell_of(self, link: int) -> int | None:
        return self.first_of_link.get(link)

    def last_cell_of(self, link: int) -> int | None:
        return self.last_of_link.get(link)

    def entry_cell_of(self, origin: int) -> int | None:
        """Entry cell of the first link listed that starts at ``origin``."""
        for n, c in self.entry_cells:
            if n == origin:
                return c
        return None

    def is_sink(self, c: int) -> bool:
        return c in self._sink_set

    def junctions(self) -> list[Junction]:
        return self._junctions

    def cells_of_link(self, link: int) -> list[int]:
        """Cells of a link in upstream to downstream order. Time O(cells)."""
        v = [c.id for c in self.cells if c.link == link]
        v.sort(key=lambda c: self.cells[c].index_in_link)
        return v


def build_cell_graph(net: Network, params: DiscretizeParams | None = None) -> CellGraph:
    """Discretize a network into its cell graph.

    Cells are numbered link by link in link order. Edges between links run from
    the last cell of every in-link to the first cell of every out-link at each
    node, with nodes visited in ascending id order. Time O(nodes * links +
    cells), space O(cells + edges).
    """
    if params is None:
        params = DiscretizeParams()
    cells: list[Cell] = []
    first_of_link: dict[int, int] = {}
    last_of_link: dict[int, int] = {}
    next_id = 0

    intra_edges: list[tuple[int, int]] = []
    for link in net.links():
        link_cells, next_id = cells_for_link(link, next_id, params)
        first_of_link[link.id] = link_cells[0].id
        last_of_link[link.id] = link_cells[-1].id
        for a, b in zip(link_cells, link_cells[1:]):
            intra_edges.append((a.id, b.id))
        cells.extend(link_cells)

    succ: list[list[int]] = [[] for _ in cells]
    pred: list[list[int]] = [[] for _ in cells]
    for a, b in intra_edges:
        succ[a].append(b)
        pred[b].append(a)

    for node in net.nodes():
        in_links = [l.id for l in net.links_into(node.id)]
        out_links = [l.id for l in net.links_from(node.id)]
        for il in in_links:
            frm = last_of_link[il]
            for ol in out_links:
                to = first_of_link[ol]
                succ[frm].append(to)
                pred[to].append(frm)

    entry_cells: list[tuple[int, int]] = []
    sink_cells: list[int] = []
    for link in net.links():
        start = net.node(link.start)
        if start is not None and start.kind is NodeKind.ORIGIN:
            entry_cells.append((link.start, first_of_link[link.id]))
        end = net.node(link.end)
        if end is not None and end.kind is NodeKind.DESTINATION:
            sink_cells.append(last_of_link[link.id])

    junctions: list[Junction] = []
    for node in net.nodes():
        in_cells = [last_of_link[l.id] for l in net.links_into(node.id)]
        out_cells = [first_of_link[l.id] for l in net.links_from(node.id)]
        if in_cells and out_cells:
            junctions.append(Junction(node.id, in_cells, out_cells))

    _debug.perf_discretize.debug("cell graph built: cells=%d", len(cells))
    return CellGraph(
        clock_tick_s=params.clock_tick_s,
        cells=cells,
        succ=succ,
        pred=pred,
        first_of_link=first_of_link,
        last_of_link=last_of_link,
        entry_cells=entry_cells,
        sink_cells=sink_cells,
        _junctions=junctions,
    )


def max_courant(net: Network, params: DiscretizeParams) -> float:
    """Largest Courant number over all links, with dummy links counting 0.

    Codomain: ``[0, inf]``. A NaN Courant number is ignored, as in a maximum
    that skips NaN. Time O(links).
    """
    acc = 0.0
    for l in net.links():
        acc = nan_ignoring_max(acc, courant_number(l, params))
    return acc
