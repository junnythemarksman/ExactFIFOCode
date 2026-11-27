"""Cumulative vehicle-count curves recorded at link boundaries.

A cumulative curve N(t) counts the vehicles that have crossed a point by the
end of time step t. ``up`` curves are recorded where vehicles enter a link
(its first cell) and ``down`` curves where they leave it (its last cell).
Under FIFO the travel time is the horizontal gap between the two curves
(Newell, 1993).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from exactfifo.discretize import CellGraph
from exactfifo.loader import StepState
from exactfifo.routing import Route


@dataclass
class CommodityCurves:
    """Per-route cumulative curves at both ends of each recorded link.

    ``up[(link, r)][t]`` is the number of route-``r`` vehicles that entered
    ``link`` by the end of step ``t``; ``down`` is the same at the exit. Route
    ``r`` is the index into the route list given to the loader. A pair is
    stored for every route that uses a recorded link, even when its flow stays
    zero. ``total_up[link]`` and ``total_down[link]`` sum over routes. Every
    list has one entry per simulated step.
    """

    links: list[int]
    n_routes: int
    up: dict[tuple[int, int], list[float]] = field(default_factory=dict)
    down: dict[tuple[int, int], list[float]] = field(default_factory=dict)
    total_up: dict[int, list[float]] = field(default_factory=dict)
    total_down: dict[int, list[float]] = field(default_factory=dict)


@dataclass
class CumulativeCurves:
    """Aggregate cumulative curves per link.

    ``up[link][t]`` is the cumulative inflow to the link's first cell through
    step ``t``, and ``down[link][t]`` the cumulative outflow from its last cell.
    """

    up: dict[int, list[float]] = field(default_factory=dict)
    down: dict[int, list[float]] = field(default_factory=dict)

    def link_travel_time(self, link: int, clock_tick_s: float) -> list[float]:
        """FIFO travel time in seconds per step.

        For the cumulative level reached downstream at step ``t``, this is the
        gap back to the first step at which the upstream curve reached that
        level (within 1e-9). Domain: ``link`` was passed to ``accumulate``,
        otherwise ``KeyError``. Codomain: each entry in ``[0, inf)``, and 0.0
        while no vehicle has left. When the upstream curve never reaches the
        level, the gap is 0. Time O(T), since both curves are non-decreasing and
        a single pointer advances over the upstream curve.
        """
        up = self.up[link]
        down = self.down[link]
        out: list[float] = []
        s = 0
        for t, level in enumerate(down):
            if level <= 0.0:
                out.append(0.0)
                continue
            while s < len(up) and up[s] < level - 1e-9:
                s += 1
            s_eff = s if s < len(up) else t
            out.append((float(t) - float(s_eff)) * clock_tick_s)
        return out


def accumulate(graph: CellGraph, links: list[int], steps: list[StepState]) -> CumulativeCurves:
    """Cumulative curves per link from a list of steps.

    Both curves are non-decreasing in ``t`` and ``down[t] <= up[t]``. A link
    without cells gets curves of zeros. Time O(links * T).
    """
    up: dict[int, list[float]] = {}
    down: dict[int, list[float]] = {}
    for link in links:
        first = graph.first_cell_of(link)
        last = graph.last_cell_of(link)
        up_cum: list[float] = []
        down_cum: list[float] = []
        u = 0.0
        d = 0.0
        for step in steps:
            if first is not None:
                u += step.cells[first].inflow
            if last is not None:
                d += step.cells[last].outflow
            up_cum.append(u)
            down_cum.append(d)
        up[link] = up_cum
        down[link] = down_cum
    return CumulativeCurves(up, down)


class CommodityCurvesBuilder:
    """Builds ``CommodityCurves`` incrementally during a run.

    Call ``on_inflow`` and ``on_outflow`` for each per-route flow of a step,
    then ``commit(t)`` once per step, then ``finish()`` once.

    In detail mode (``new``) the builder keeps per-(link, route) curves and sums
    the totals in ``finish`` in ascending (link, route) order. In totals-only
    mode (``new_totals_only``) it keeps only running per-link totals, so the
    totals are summed in event order and agree with detail mode to about 1e-9,
    not bit for bit.
    """

    def __init__(
        self,
        graph: CellGraph,
        links: list[int],
        routes: list[Route],
        num_steps: int,
        detail: bool = True,
    ) -> None:
        self._first_of: dict[int, int] = {}
        self._last_of: dict[int, int] = {}
        for l in links:
            fc = graph.first_cell_of(l)
            if fc is not None:
                self._first_of[fc] = l
            lc = graph.last_cell_of(l)
            if lc is not None:
                self._last_of[lc] = l
        self._links = list(links)
        self._n_routes = len(routes)
        self._num_steps = num_steps
        self._detail = detail
        self._up_cum: dict[tuple[int, int], float] = {}
        self._down_cum: dict[tuple[int, int], float] = {}
        self._up: dict[tuple[int, int], list[float]] = {}
        self._down: dict[tuple[int, int], list[float]] = {}
        self._tot_up_cum: dict[int, float] = {}
        self._tot_down_cum: dict[int, float] = {}
        self._tot_up: dict[int, list[float]] = {}
        self._tot_down: dict[int, list[float]] = {}
        if detail:
            tracked = set(links)
            for i, r in enumerate(routes):
                for l in r.links:
                    if l in tracked:
                        if (l, i) not in self._up:
                            self._up[(l, i)] = [0.0] * num_steps
                        if (l, i) not in self._down:
                            self._down[(l, i)] = [0.0] * num_steps
        else:
            for l in links:
                self._tot_up[l] = [0.0] * num_steps
                self._tot_down[l] = [0.0] * num_steps

    @classmethod
    def new(
        cls, graph: CellGraph, links: list[int], routes: list[Route], num_steps: int
    ) -> "CommodityCurvesBuilder":
        return cls(graph, links, routes, num_steps, detail=True)

    @classmethod
    def new_totals_only(
        cls, graph: CellGraph, links: list[int], routes: list[Route], num_steps: int
    ) -> "CommodityCurvesBuilder":
        return cls(graph, links, routes, num_steps, detail=False)

    def on_inflow(self, cell: int, route: int, amount: float) -> None:
        l = self._first_of.get(cell)
        if l is None:
            return
        if self._detail:
            self._up_cum[(l, route)] = self._up_cum.get((l, route), 0.0) + amount
        else:
            self._tot_up_cum[l] = self._tot_up_cum.get(l, 0.0) + amount

    def on_outflow(self, cell: int, route: int, amount: float) -> None:
        l = self._last_of.get(cell)
        if l is None:
            return
        if self._detail:
            self._down_cum[(l, route)] = self._down_cum.get((l, route), 0.0) + amount
        else:
            self._tot_down_cum[l] = self._tot_down_cum.get(l, 0.0) + amount

    def commit(self, t: int) -> None:
        """Store the running totals at index ``t``. Steps beyond ``num_steps`` are ignored."""
        if self._detail:
            for key, v in self._up.items():
                if t < len(v):
                    v[t] = self._up_cum.get(key, 0.0)
            for key, v in self._down.items():
                if t < len(v):
                    v[t] = self._down_cum.get(key, 0.0)
        else:
            for l, v in self._tot_up.items():
                if t < len(v):
                    v[t] = self._tot_up_cum.get(l, 0.0)
            for l, v in self._tot_down.items():
                if t < len(v):
                    v[t] = self._tot_down_cum.get(l, 0.0)

    def finish(self) -> CommodityCurves:
        """Return the curves.

        In detail mode the totals are summed over routes in ascending (link,
        route) key order, step by step. Time O(pairs * T).
        """
        if not self._detail:
            return CommodityCurves(
                links=self._links,
                n_routes=self._n_routes,
                up={},
                down={},
                total_up=self._tot_up,
                total_down=self._tot_down,
            )
        n = self._num_steps
        total_up: dict[int, list[float]] = {l: [0.0] * n for l in self._links}
        total_down: dict[int, list[float]] = {l: [0.0] * n for l in self._links}
        for key in sorted(self._up):
            v = self._up[key]
            acc = total_up[key[0]]
            for t in range(len(v)):
                acc[t] += v[t]
        for key in sorted(self._down):
            v = self._down[key]
            acc = total_down[key[0]]
            for t in range(len(v)):
                acc[t] += v[t]
        return CommodityCurves(
            links=self._links,
            n_routes=self._n_routes,
            up=self._up,
            down=self._down,
            total_up=total_up,
            total_down=total_down,
        )
