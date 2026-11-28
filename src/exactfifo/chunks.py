"""Ordered slices of a link's flow, each with a fixed route mix.

The exact engine knows the order in which traffic leaves and enters each
link. A chunk is one contiguous slice of that order whose share of each route
does not change inside the slice.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from exactfifo._numerics import DUST, left_fold_sum

# Chunks whose total flow is at or below this value are float noise and skipped.
MIN_CHUNK_TOTAL = DUST


@dataclass
class Chunk:
    """A slice of flow with its total and its amount per route.

    For the chunks an engine records, ``total`` is the sum of the ``per_route``
    amounts. ``commodity_to_chunks`` instead sets ``total`` to the increase of
    the link's total curve over the step and does not recompute it, so there it
    may differ from the per-route sum by float rounding.
    """

    total: float
    per_route: list[tuple[int, float]]


@dataclass
class RouteChunks:
    """Chunk sequences of one link in FIFO order.

    ``tail`` holds the chunks entering the link at its first cell and
    ``head`` the chunks leaving it at its last cell.
    """

    tail: list[Chunk] = field(default_factory=list)
    head: list[Chunk] = field(default_factory=list)


@dataclass
class ChunkCurves:
    """Chunk sequences of the recorded links, keyed by link id."""

    links: list[int]
    n_routes: int
    per_link: dict[int, RouteChunks] = field(default_factory=dict)


def _route_total(per_route: list[tuple[int, float]]) -> float:
    """Sum the route amounts of one chunk by a left fold from negative zero."""
    return left_fold_sum(v for _, v in per_route)


class ChunkCurvesBuilder:
    """Collect a link's chunks in FIFO order while an engine runs.

    An engine that resolves traffic below the time step calls ``on_arrival``
    each time a slice of traffic enters a cell and ``on_departure`` each time a
    slice leaves one. Only arrivals at a recorded link's first cell and
    departures from its last cell are kept, in the order of the calls.
    """

    def __init__(self, graph, links: list[int], n_routes: int) -> None:
        """Index the first and last cell of every recorded link.

        Domain: ``graph`` exposes ``cells``, each with ``id``, ``link`` and
        ``index_in_link``. The first cell of a link is the one at index 0 and
        the last is the one with the largest index. A link with one cell has
        the same first and last cell. A link with no cells is recorded with
        empty sequences and never receives a chunk. Time O(cells + links).
        """
        first_cell: dict[int, int] = {}
        last_cell: dict[int, tuple[int, int]] = {}
        for cell in graph.cells:
            if cell.index_in_link == 0:
                first_cell[cell.link] = cell.id
            prev = last_cell.get(cell.link)
            if prev is None or cell.index_in_link > prev[0]:
                last_cell[cell.link] = (cell.index_in_link, cell.id)
        self._first_of: dict[int, int] = {}
        self._last_of: dict[int, int] = {}
        self._per_link: dict[int, RouteChunks] = {}
        for link in links:
            if link in first_cell:
                self._first_of[first_cell[link]] = link
            if link in last_cell:
                self._last_of[last_cell[link][1]] = link
            self._per_link[link] = RouteChunks(tail=[], head=[])
        self._links = list(links)
        self._n_routes = n_routes

    def on_arrival(self, cell: int, per_route: list[tuple[int, float]]) -> None:
        """Record a slice entering ``cell`` if it is a recorded link's first cell.

        Domain: ``per_route`` lists (route index, amount in vehicles) pairs.
        The slice is kept only when its total exceeds ``MIN_CHUNK_TOTAL``.
        Time O(len(per_route)).
        """
        link = self._first_of.get(cell)
        if link is not None:
            total = _route_total(per_route)
            if total > MIN_CHUNK_TOTAL:
                self._per_link[link].tail.append(Chunk(total=total, per_route=list(per_route)))

    def on_departure(self, cell: int, per_route: list[tuple[int, float]]) -> None:
        """Record a slice leaving ``cell`` if it is a recorded link's last cell.

        The rules are those of ``on_arrival``, applied to the head sequence.
        """
        link = self._last_of.get(cell)
        if link is not None:
            total = _route_total(per_route)
            if total > MIN_CHUNK_TOTAL:
                self._per_link[link].head.append(Chunk(total=total, per_route=list(per_route)))

    def finish(self) -> ChunkCurves:
        """Return the collected chunk sequences. Time O(1)."""
        return ChunkCurves(links=self._links, n_routes=self._n_routes, per_link=self._per_link)


def _deltas_to_chunks(totals: list[float], per_route_curves: list[tuple[int, list[float]]]) -> list[Chunk]:
    """Turn one end's cumulative curves into one chunk per step with flow.

    ``totals[t]`` is the cumulative total over routes at the end of step ``t``
    and ``per_route_curves`` lists (route index, cumulative curve) for the
    routes that have a curve, in ascending route order. The chunk of step
    ``t`` holds the increase of each curve since step ``t - 1``, where step
    ``-1`` counts as zero. A step is kept only when the total increase exceeds
    ``MIN_CHUNK_TOTAL``. A smaller increase is not dropped. The baseline stays
    where it was, so the increase is carried into the chunk of the next step
    that passes the threshold. Every route with a curve appears in the chunk,
    also with a zero increase. Time O(T * routes).
    """
    chunks: list[Chunk] = []
    prev_total = 0.0
    prev_route: dict[int, float] = {}
    for t in range(len(totals)):
        cur_total = totals[t]
        delta_total = cur_total - prev_total
        if delta_total > MIN_CHUNK_TOTAL:
            per_route = []
            for i, curve in per_route_curves:
                per_route.append((i, curve[t] - prev_route.get(i, 0.0)))
            chunks.append(Chunk(total=delta_total, per_route=per_route))
            prev_total = cur_total
            for i, curve in per_route_curves:
                prev_route[i] = curve[t]
    return chunks


def commodity_to_chunks(cc) -> ChunkCurves:
    """Read per-step cumulative curves as one chunk per step with flow.

    Domain: ``cc`` is a ``CommodityCurves``. For each recorded link, the tail
    chunk of step ``t`` is the per-route increase of the entry curves over the
    step and the head chunk is the same for the exit curves. The chunk total
    is the increase of the total curve, so it is not recomputed from the route
    amounts. This is coarser than the chunks of an engine that resolves order
    below the time step, because a step in which the route mix changes becomes
    one mixed chunk rather than two pure ones. The entry and exit ends are read
    over their own lengths, so an exit series shorter than the entry series is
    accepted. Codomain: a ``ChunkCurves`` with every recorded link present.
    Time O(links * T * n_routes).
    """
    per_link: dict[int, RouteChunks] = {}
    for link in cc.links:
        ups = [(i, cc.up[(link, i)]) for i in range(cc.n_routes) if (link, i) in cc.up]
        downs = [(i, cc.down[(link, i)]) for i in range(cc.n_routes) if (link, i) in cc.down]
        total_up = cc.total_up.get(link)
        total_down = cc.total_down.get(link)
        tail = _deltas_to_chunks(total_up, ups) if total_up is not None else []
        head = _deltas_to_chunks(total_down, downs) if total_down is not None else []
        per_link[link] = RouteChunks(tail=tail, head=head)
    return ChunkCurves(links=list(cc.links), n_routes=cc.n_routes, per_link=per_link)
