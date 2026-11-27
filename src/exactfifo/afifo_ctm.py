"""The A-FIFO cell transmission model: the exact engine plus an end-of-step coalescer.

This is FIFO level 2 of Carey et al. (2014). It is Daganzo's (1995, section 4)
multi-commodity CTM with routes in place of destinations. The only difference
from the exact engine is one step at the end of each time step. All traffic
components that arrived at a cell during that step are merged into one
component with a single route mix. The vehicles that entered a cell in the
same time step therefore have no order among themselves, while components that
entered in different time steps keep their order. Each cell thus gains at most
one new component per time step, and a part released from that component
splits its routes in proportion to the mix.

``Level.L3`` runs the same merge only at the first cell of each link. A
component then keeps the label of the time step in which it entered the link,
which is the labelling Carey et al. (2014) propose to keep more order than
level 2.
"""
from __future__ import annotations

import bisect
from collections import deque
from dataclasses import dataclass, field
from enum import Enum

from exactfifo import _debug
from exactfifo._numerics import nan_ignoring_max
from exactfifo.curves import CommodityCurves, CommodityCurvesBuilder
from exactfifo.demand import DemandProfile
from exactfifo.discretize import CellGraph
from exactfifo.exact.components import TrafficComponent
from exactfifo.exact.engine import CommodityRecorder, ExactFifoCtm, FlowRecorder
from exactfifo.exact.record import SplitCause
from exactfifo.loader import LoadParams, LoadSummary, StepSink
from exactfifo.routing import Route


class Level(Enum):
    """Which entry label defines a component.

    ``L2`` labels by the time step a component entered the cell, as in
    Daganzo (1995). ``L3`` labels by the time step it entered the link.
    """

    L2 = "L2"
    L3 = "L3"


def coalesce_cell(cell: deque[TrafficComponent], arrived: set[int]) -> int:
    """Merge the adjacent components of ``cell`` whose identifiers are in ``arrived``.

    The arrivals of one time step form a contiguous run at the back of the
    queue, so this leaves at most one component per cell with this step's
    label. The merged component keeps the front arrival's identifier, position
    and interval start, its interval end is the largest end, and its route
    amounts are summed with routes kept in ascending order. Mass is conserved
    exactly, since only sums are taken. Components not in ``arrived`` are left
    as they are.

    Domain: components whose cohorts are in ascending route order, and any set
    of identifiers. Codomain: the number of components removed, in
    ``[0, len(cell) - 1]``. A queue with fewer than two components or an empty
    set is returned unchanged with 0. Time O(components * routes).
    """
    if len(cell) < 2 or not arrived:
        return 0
    before = len(cell)
    out: deque[TrafficComponent] = deque()
    for g in cell:
        mergeable = g.id in arrived and bool(out) and out[-1].id in arrived
        if mergeable:
            acc = out[-1]
            if _debug.DEBUG:
                _debug.check(
                    all(a.route < b.route for a, b in zip(acc.cohorts, acc.cohorts[1:])),
                    "calc.verify: coalesce_cell requires the accumulating layer route-sorted",
                )
            acc.entry_end_s = nan_ignoring_max(acc.entry_end_s, g.entry_end_s)
            for c in g.cohorts:
                idx = bisect.bisect_left(acc.cohorts, c.route, key=lambda x: x.route)
                if idx < len(acc.cohorts) and acc.cohorts[idx].route == c.route:
                    acc.cohorts[idx].size += c.size
                else:
                    acc.cohorts.insert(idx, c)
        else:
            out.append(g)
    cell.clear()
    cell.extend(out)
    return before - len(cell)


@dataclass
class Level2StateReport:
    """How many components the cells held, measured at each step end after the merge.

    ``max_layers_per_cell`` is the largest count any one cell held and
    ``max_layers_cell`` the first cell that held it. ``mean_layers_per_cell``
    averages over every (cell, step) sample and
    ``mean_layers_per_occupied_cell`` over the samples with at least one
    component, both 0.0 when there are no such samples. ``max_total_layers``
    is the largest network-wide count at a step end and ``merged_total`` the
    number of components removed by the merge over the run.
    ``per_tick_total`` holds the network-wide count at the end of each step.
    """

    max_layers_per_cell: int = 0
    max_layers_cell: int = 0
    mean_layers_per_cell: float = 0.0
    mean_layers_per_occupied_cell: float = 0.0
    max_total_layers: int = 0
    merged_total: int = 0
    per_tick_total: list[int] = field(default_factory=list)


class _Level2Recorder(FlowRecorder):
    """Records per-route curves and merges each step's arrivals at the step end."""

    def __init__(self, builder: CommodityCurvesBuilder, level: Level, link_head: list[bool]) -> None:
        self.commodity = CommodityRecorder(builder)
        self.level = level
        self.arrived: set[int] = set()
        self.link_head = link_head
        self.merged = 0
        self.max_layers = 0
        self.max_layers_cell = 0
        self.max_total_layers = 0
        self.layer_sum = 0
        self.layer_samples = 0
        self.occupied_samples = 0
        self.per_tick_total: list[int] = []

    def on_outflow(self, cell, route, amount) -> None:
        self.commodity.on_outflow(cell, route, amount)

    def on_inflow(self, cell, route, amount) -> None:
        self.commodity.on_inflow(cell, route, amount)

    def on_arrival(self, id, cell, per_route) -> None:
        self.arrived.add(id)

    def commit(self, t) -> None:
        self.commodity.commit(t)

    def on_split(self, cause: SplitCause, delta: int) -> None:
        pass

    def _coalesces_at(self, cell: int) -> bool:
        return True if self.level is Level.L2 else self.link_head[cell]

    def on_tick_end(self, t: int, tick_s: float, cells: list[deque[TrafficComponent]]) -> None:
        if _debug.DEBUG:
            for i, cell in enumerate(cells):
                seen_arrival = False
                for g in cell:
                    is_arrival = g.id in self.arrived
                    _debug.check(
                        is_arrival or not seen_arrival,
                        f"calc.verify: time step {t} cell {i} has resident component {g.id} behind an arrival, so "
                        "this step's arrivals are not a contiguous suffix",
                    )
                    seen_arrival = seen_arrival or is_arrival
        for i, cell in enumerate(cells):
            if self._coalesces_at(i):
                self.merged += coalesce_cell(cell, self.arrived)
        if _debug.DEBUG:
            for i, cell in enumerate(cells):
                if self._coalesces_at(i):
                    layers = sum(1 for g in cell if g.id in self.arrived)
                    _debug.check(
                        layers <= 1,
                        f"calc.verify: time step {t} cell {i} kept {layers} arrival components after the merge",
                    )
        total = 0
        for i, cell in enumerate(cells):
            layers = len(cell)
            total += layers
            if layers > self.max_layers:
                self.max_layers = layers
                self.max_layers_cell = i
            self.layer_sum += layers
            self.layer_samples += 1
            if layers > 0:
                self.occupied_samples += 1
        self.max_total_layers = max(self.max_total_layers, total)
        self.per_tick_total.append(total)
        self.arrived.clear()


class AFifoCtm:
    """The A-FIFO cell transmission model (FIFO level 2, or level 3 with ``Level.L3``)."""

    def __init__(self, level: Level = Level.L2) -> None:
        self.level = level

    def load_commodity(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        links: list[int],
        sink: StepSink,
    ) -> tuple[LoadSummary, CommodityCurves]:
        """Run the model and return the summary and per-(link, route) curves of ``links``."""
        summary, curves, _ = self.load_commodity_growth(graph, demand, routes, params, links, sink)
        return summary, curves

    def load_commodity_growth(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        links: list[int],
        sink: StepSink,
    ) -> tuple[LoadSummary, CommodityCurves, Level2StateReport]:
        """As ``load_commodity``, plus the count of components the cells held.

        The means divide by the number of samples and are 0.0 when that number
        is 0. Time as the exact engine plus O(cells) per step.
        """
        builder = CommodityCurvesBuilder.new(graph, links, routes, params.num_steps)
        rec = _Level2Recorder(builder, self.level, [c.index_in_link == 0 for c in graph.cells])
        summary = ExactFifoCtm().run(graph, demand, routes, params, sink, rec)

        def mean_over(count: int) -> float:
            return 0.0 if count == 0 else rec.layer_sum / count

        report = Level2StateReport(
            max_layers_per_cell=rec.max_layers,
            max_layers_cell=rec.max_layers_cell,
            mean_layers_per_cell=mean_over(rec.layer_samples),
            mean_layers_per_occupied_cell=mean_over(rec.occupied_samples),
            max_total_layers=rec.max_total_layers,
            merged_total=rec.merged,
            per_tick_total=rec.per_tick_total,
        )
        return summary, builder.finish(), report
