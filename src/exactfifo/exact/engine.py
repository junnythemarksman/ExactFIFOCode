"""The exact FIFO cell transmission model (Bar-Gera and Carey, 2017).

Each cell holds a queue of traffic components (see
``exactfifo.exact.components``). Within a time step the engine works in
phases, all of which read the occupancies frozen at the start of the step.

1. Snapshot every cell's occupancy.
2. Compute the outflow ``y`` of every one-to-one cell and every sink cell from
   the sending and receiving functions, and of every in-cell of a pure merge
   from the node model.
3. Release: take ``y`` vehicles from the front of each such cell's queue
   (``exactfifo.exact.release``). Pure diverges and general intersections
   release later, after the deliveries of phase 4. Traffic that arrives in a
   step still cannot leave in it, because sending flows come from the
   start-of-step occupancy and releases take from the front while arrivals
   join the back.
4. Deliver: push the released parts of a one-to-one cell to the back of its
   successor's queue, and remove the released parts of a sink cell from the
   network.
5. Pure merges re-cut their in-cells' released parts at the breakpoints and
   push the result into the merge cell (``exactfifo.exact.merge``).
6. Pure diverges serve their queue front by front against the receiving of
   their out-cells (``exactfifo.exact.diverge``).
7. General intersections share capacity in rounds (``exactfifo.exact.general``).
8. Inject the demand of the step as new components at the back of each route's
   entry cell, after delivery, so that injected traffic cannot leave in its
   first step.
9. Record the end-of-step state.

New traffic always joins the back of a queue and leaves only from the front, so
the vehicles of every cell leave in the order in which they entered it.

The engine reports its events to a recorder, which builds per-route curves,
FIFO chunks, the solution record or the count of components. Only the serial
path of the reference implementation is reproduced here.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from exactfifo import _debug
from exactfifo._numerics import DUST, left_fold_sum
from exactfifo.chunks import ChunkCurves, ChunkCurvesBuilder
from exactfifo.curves import CommodityCurves, CommodityCurvesBuilder
from exactfifo.demand import DemandProfile
from exactfifo.discretize import CellGraph
from exactfifo.exact.components import (
    Cohort,
    IdMinter,
    JunctionStage,
    TrafficComponent,
    per_route_of,
    trace,
    tracing,
)
from exactfifo.exact.diverge import compute_diverge_stage
from exactfifo.exact.general import compute_combined_stage
from exactfifo.exact.merge import compute_merge_stage
from exactfifo.exact.record import SolutionRecord, SolutionRecordBuilder, SplitCause
from exactfifo.exact.release import RemoveStage, remove_for_cell
from exactfifo.flow import flow_1to1, receiving, sending
from exactfifo.loader import CellState, LoadParams, LoadSummary, StepSink, StepState
from exactfifo.network import Network
from exactfifo.node_model import effective_priorities, node_flows
from exactfifo.paths import cell_path
from exactfifo.routing import Route, align_entries_to_routes


class FlowRecorder:
    """Receiver of the engine's events. Every hook does nothing unless overridden.

    ``on_outflow`` and ``on_inflow`` report per-route flow across a cell
    boundary. ``on_departure`` and ``on_arrival`` report one part of a
    component leaving or entering a cell, with its identifier and per-route
    amounts. ``commit`` closes time step ``t``. ``on_split`` reports a change
    in the number of components with its cause, and ``on_population`` the
    number of components at the end of a step. ``on_group_created``,
    ``on_split_edge`` and ``on_terminal`` feed the solution record.
    ``on_tick_end`` runs after injection with the cell queues, and may change
    them.
    """

    def on_outflow(self, cell: int, route: int, amount: float) -> None:
        pass

    def on_inflow(self, cell: int, route: int, amount: float) -> None:
        pass

    def on_departure(self, id: int, cell: int, per_route: list[tuple[int, float]]) -> None:
        pass

    def on_arrival(self, id: int, cell: int, per_route: list[tuple[int, float]]) -> None:
        pass

    def commit(self, t: int) -> None:
        pass

    def on_split(self, cause: SplitCause, delta: int) -> None:
        pass

    def on_population(self, tick: int, live: int) -> None:
        pass

    def on_group_created(
        self, id: int, tick: int, cell: int, cause: SplitCause, per_route: list[tuple[int, float]]
    ) -> None:
        pass

    def on_split_edge(
        self,
        parent: int,
        child: int,
        phi: float,
        parent_mass: float,
        moved_mass: float,
        cause: SplitCause,
        tick: int,
        cell: int | None,
        g: int | None,
    ) -> None:
        pass

    def on_tick_end(self, t: int, tick_s: float, cells: list[deque[TrafficComponent]]) -> None:
        pass

    def on_terminal(self, id: int, tick: int, cause: SplitCause, mass: float) -> None:
        pass


class CommodityRecorder(FlowRecorder):
    """Feeds per-route flows into a ``CommodityCurvesBuilder``."""

    def __init__(self, builder: CommodityCurvesBuilder) -> None:
        self.builder = builder

    def on_outflow(self, cell: int, route: int, amount: float) -> None:
        self.builder.on_outflow(cell, route, amount)

    def on_inflow(self, cell: int, route: int, amount: float) -> None:
        self.builder.on_inflow(cell, route, amount)

    def commit(self, t: int) -> None:
        self.builder.commit(t)


class ChunkRecorder(FlowRecorder):
    """Feeds each departing and arriving part into a ``ChunkCurvesBuilder``."""

    def __init__(self, builder: ChunkCurvesBuilder) -> None:
        self.builder = builder

    def on_departure(self, id: int, cell: int, per_route: list[tuple[int, float]]) -> None:
        self.builder.on_departure(cell, per_route)

    def on_arrival(self, id: int, cell: int, per_route: list[tuple[int, float]]) -> None:
        self.builder.on_arrival(cell, per_route)


class LineageRecorder(FlowRecorder):
    """Feeds the solution-record events into a ``SolutionRecordBuilder``.

    A crossing is recorded with the total of its per-route amounts. The moved
    mass of an edge is not part of the record and is dropped here.
    """

    def __init__(self, builder: SolutionRecordBuilder) -> None:
        self.builder = builder

    def on_departure(self, id: int, cell: int, per_route: list[tuple[int, float]]) -> None:
        self.builder.on_departure(id, cell, left_fold_sum(v for _, v in per_route))

    def on_arrival(self, id: int, cell: int, per_route: list[tuple[int, float]]) -> None:
        self.builder.on_arrival(id, cell, left_fold_sum(v for _, v in per_route))

    def on_group_created(self, id, tick, cell, cause, per_route) -> None:
        self.builder.on_group_created(id, tick, cell, cause, per_route)

    def on_split_edge(self, parent, child, phi, parent_mass, moved_mass, cause, tick, cell, g) -> None:
        self.builder.on_split_edge(parent, child, phi, parent_mass, cause, tick, cell, g)

    def on_terminal(self, id: int, tick: int, cause: SplitCause, mass: float) -> None:
        self.builder.on_terminal(id, tick, cause, mass)


@dataclass(frozen=True)
class TickGrowth:
    """One end-of-step sample: the number of live components and the attributed total."""

    tick: int
    population: int
    running_delta: int


@dataclass
class GrowthReport:
    """Changes in the number of live components, attributed to their causes.

    ``delta_by_cause`` holds the net change per cause and ``events_by_cause``
    how many times each cause was reported.
    """

    per_tick: list[TickGrowth] = field(default_factory=list)
    delta_by_cause: dict[SplitCause, int] = field(default_factory=dict)
    events_by_cause: dict[SplitCause, int] = field(default_factory=dict)

    def accounting_closes(self) -> bool:
        """Whether the attributed total equals the population at every step. Time O(steps)."""
        return all(tg.running_delta == tg.population for tg in self.per_tick)

    def tick_vs_node(self) -> tuple[int, int]:
        """Growth from splits at release boundaries against growth from merges, diverges and general intersections."""
        get = lambda c: self.delta_by_cause.get(c, 0)  # noqa: E731
        return (
            get(SplitCause.TICK_BOUNDARY),
            get(SplitCause.MERGE) + get(SplitCause.DIVERGE) + get(SplitCause.COMBINED),
        )


class GrowthRecorder(FlowRecorder):
    """Accumulates a ``GrowthReport``."""

    def __init__(self) -> None:
        self.report = GrowthReport()
        self.running = 0

    def on_split(self, cause: SplitCause, delta: int) -> None:
        self.running += delta
        self.report.delta_by_cause[cause] = self.report.delta_by_cause.get(cause, 0) + delta
        self.report.events_by_cause[cause] = self.report.events_by_cause.get(cause, 0) + 1

    def on_population(self, tick: int, live: int) -> None:
        self.report.per_tick.append(TickGrowth(tick, live, self.running))


@dataclass
class JunctionClassification:
    """The junctions of a cell graph by type.

    ``merges`` lists (merge cell, in-cells) for every cell with more than one
    predecessor whose predecessors all have it as their only successor.
    ``combined`` lists (node, in-cells, out-cells) for every junction with more
    than one in-cell and more than one out-cell. ``diverges`` lists every cell
    with more than one successor that is not an in-cell of such a junction.
    """

    merges: list[tuple[int, list[int]]]
    combined: list[tuple[int, list[int], list[int]]]
    diverges: list[int]


def classify_junctions(graph: CellGraph) -> JunctionClassification:
    """Classify the junctions of ``graph``. Time O(cells + edges)."""
    n_cells = len(graph.cells)
    merges = []
    for c in range(n_cells):
        preds = graph.pred[c]
        if len(preds) > 1 and all(graph.succ[p] == [c] for p in preds):
            merges.append((c, list(preds)))
    combined = [
        (j.node, list(j.in_cells), list(j.out_cells))
        for j in graph.junctions()
        if len(j.in_cells) > 1 and len(j.out_cells) > 1
    ]
    combined_in = {i for _, ins, _ in combined for i in ins}
    # A one-cell link between a merge and a diverge is both a merge cell and a
    # diverge cell, so the predecessor count is deliberately not constrained.
    diverges = [c for c in range(n_cells) if len(graph.succ[c]) > 1 and c not in combined_in]
    return JunctionClassification(merges, combined, diverges)


def assert_junction_disjointness(graph: CellGraph) -> None:
    """Raise ``AssertionError`` if two junctions claim the same cell.

    A junction claims its in-cells and out-cells. Distinct junctions claim
    disjoint cells exactly when every link between two junctions has at least
    two cells. The serial engine does not need this, but a run that processes
    junctions independently does. Time O(cells).
    """
    jc = classify_junctions(graph)
    junctions: list[tuple[str, list[int]]] = []
    for c, in_cells in jc.merges:
        junctions.append((f"merge junction (cell {c})", list(in_cells) + [c]))
    for c in jc.diverges:
        junctions.append((f"diverge junction (cell {c})", list(graph.succ[c]) + [c]))
    for node, in_cells, out_cells in jc.combined:
        junctions.append((f"combined junction (node {node})", list(in_cells) + list(out_cells)))
    claimed_by: dict[int, str] = {}
    for label, cells in junctions:
        for cell in cells:
            prior = claimed_by.get(cell)
            if prior is not None:
                raise AssertionError(
                    f"calc.verify: junction cell-ownership violated, {prior} and {label} both claim cell {cell}"
                )
            claimed_by[cell] = label


# Kinds of cells by their downstream connection.
_NONE = 0
_ONE_TO_ONE = 1
_SINK = 2
_MERGE_IN = 3
_DIVERGE_IN = 4
_COMBINED_IN = 5


def _forward_remove_stage(recorder: FlowRecorder, stage: RemoveStage, i: int, t: int) -> None:
    """Report one cell's release to the recorder in the order of the reference implementation."""
    recorder.on_split(SplitCause.TICK_BOUNDARY, stage.tick_boundary_delta)
    for e in stage.edges:
        frag = next((g for g in stage.exiting if g.id == e.child), None)
        if frag is not None:
            recorder.on_group_created(e.child, t, i, SplitCause.TICK_BOUNDARY, per_route_of(frag))
        recorder.on_split_edge(
            e.parent, e.child, e.phi, e.parent_mass, e.moved_mass, SplitCause.TICK_BOUNDARY, t, i, e.g
        )
    recorder.on_split(SplitCause.PRUNE, stage.prune_delta)
    for id_, mass in stage.pruned:
        recorder.on_terminal(id_, t, SplitCause.PRUNE, mass)


def forward_junction_stage(
    recorder: FlowRecorder,
    cells: list[deque[TrafficComponent]],
    outflow: list[float],
    inflow: list[float],
    stage: JunctionStage,
    cause: SplitCause,
    t: int,
) -> None:
    """Apply one junction's stage to the cells and report it to the recorder.

    The order is new components, split edges, departures (per-route outflow,
    the cell's outflow total, then the departure), arrivals (per-route inflow,
    the cell's inflow, the arrival, then the push to the back of the
    out-cell's queue), the in-cell queues put back, and finally the change in
    the number of components. Time O(size of the stage).
    """
    for id_, cell, per_route in stage.created:
        recorder.on_group_created(id_, t, cell, cause, per_route)
    for e in stage.edges:
        recorder.on_split_edge(e.parent, e.child, e.phi, e.parent_mass, e.moved_mass, cause, t, e.cell, e.g)
    for id_, cell, per_route in stage.head_departures:
        for route, size in per_route:
            recorder.on_outflow(cell, route, size)
        outflow[cell] += left_fold_sum(s for _, s in per_route)
        recorder.on_departure(id_, cell, per_route)
    for cell, group, per_route, inflow_delta in stage.pushes:
        for route, size in per_route:
            recorder.on_inflow(cell, route, size)
        inflow[cell] += inflow_delta
        recorder.on_arrival(group.id, cell, per_route)
        cells[cell].append(group)
    for cell, queue in stage.in_deques:
        cells[cell] = queue
    recorder.on_split(cause, stage.split_delta)


class ExactFifoCtm:
    """The exact FIFO cell transmission model."""

    def load_commodity(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        links: list[int],
        sink: StepSink,
    ) -> tuple[LoadSummary, CommodityCurves]:
        """Run the engine and return the summary and per-(link, route) curves of ``links``."""
        builder = CommodityCurvesBuilder.new(graph, links, routes, params.num_steps)
        summary = self.run(graph, demand, routes, params, sink, CommodityRecorder(builder))
        return summary, builder.finish()

    def load_commodity_totals(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        links: list[int],
        sink: StepSink,
    ) -> tuple[LoadSummary, CommodityCurves]:
        """As ``load_commodity`` but with per-link totals only (same physics)."""
        builder = CommodityCurvesBuilder.new_totals_only(graph, links, routes, params.num_steps)
        summary = self.run(graph, demand, routes, params, sink, CommodityRecorder(builder))
        return summary, builder.finish()

    def load_chunks(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        links: list[int],
        sink: StepSink,
    ) -> tuple[LoadSummary, ChunkCurves]:
        """Run the engine and return the FIFO chunk sequences of ``links``."""
        builder = ChunkCurvesBuilder(graph, links, len(routes))
        summary = self.run(graph, demand, routes, params, sink, ChunkRecorder(builder))
        return summary, builder.finish()

    def load_lineage(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        links: list[int],
        sink: StepSink,
    ) -> tuple[LoadSummary, SolutionRecord]:
        """Run the engine and return the solution record, with crossings of ``links``."""
        builder = SolutionRecordBuilder(graph, links)
        summary = self.run(graph, demand, routes, params, sink, LineageRecorder(builder))
        return summary, builder.finish()

    def load_growth(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        sink: StepSink,
    ) -> tuple[LoadSummary, GrowthReport]:
        """Run the engine and return the number of components by step and cause."""
        recorder = GrowthRecorder()
        summary = self.run(graph, demand, routes, params, sink, recorder)
        return summary, recorder.report

    def load(
        self,
        graph: CellGraph,
        network: Network,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        sink: StepSink,
    ) -> LoadSummary:
        """Network-loader entry point; records curves on every real link."""
        links = [l.id for l in network.links() if not l.is_dummy]
        summary, _ = self.load_commodity(graph, demand, routes, params, links, sink)
        return summary

    def run(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        sink: StepSink,
        recorder: FlowRecorder,
    ) -> LoadSummary:
        """The step loop shared by every ``load_*`` method.

        Every route must have a non-empty cell path. The within-step stamps are
        all proportional to ``graph.clock_tick_s``, and the merge compares them
        with tolerances that are fractions of it, so the results do not depend
        on its value beyond float rounding. Time per step O(components moved * routes) plus the
        junction work. Space O(live components * routes).
        """
        n_cells = len(graph.cells)
        cells_g = graph.cells
        tick_s = graph.clock_tick_s
        _debug.perf_ctm.debug("exact_fifo_ctm_load: num_steps=%d", params.num_steps)
        jc = classify_junctions(graph)
        merges, combined, diverges = jc.merges, jc.combined, jc.diverges
        combined_in = {i for _, ins, _ in combined for i in ins}
        merge_cells = {c for c, _ in merges}
        diverge_cells = set(diverges)

        next_on_route: dict[tuple[int, int], int] = {}
        paths = [cell_path(graph, r) for r in routes]
        for ri, path in enumerate(paths):
            for a, b in zip(path, path[1:]):
                next_on_route[(a, ri)] = b
        out_cell_of: dict[int, dict[int, int]] = {}
        for i in list(diverges) + sorted(combined_in):
            m: dict[int, int] = {}
            for ri in range(len(routes)):
                oc = next_on_route.get((i, ri))
                if oc is not None:
                    m[ri] = oc
            out_cell_of[i] = m

        kind = [_NONE] * n_cells
        target = [-1] * n_cells
        for i in range(n_cells):
            s = graph.succ[i]
            if len(s) == 1 and s[0] in merge_cells:
                kind[i] = _MERGE_IN
                target[i] = s[0]
            elif len(s) == 1 and len(graph.pred[s[0]]) == 1:
                kind[i] = _ONE_TO_ONE
                target[i] = s[0]
            elif not s and graph.is_sink(i):
                kind[i] = _SINK
            elif i in combined_in:
                kind[i] = _COMBINED_IN
            elif i in diverge_cells:
                kind[i] = _DIVERGE_IN

        entry_cell = []
        for path in paths:
            if not path:
                raise ValueError("route must have a non-empty cell path")
            entry_cell.append(path[0])
        entry_to_route = align_entries_to_routes(demand, routes)

        merge_prios = []
        for c, in_cells in merges:
            in_q_max = [cells_g[i].q_max for i in in_cells]
            merge_prios.append(effective_priorities(in_q_max, cells_g[c].q_max))

        cells: list[deque[TrafficComponent]] = [deque() for _ in range(n_cells)]
        cumulative_injected = 0.0
        cumulative_exited = 0.0
        ids = IdMinter(1)
        out: list[list[TrafficComponent]] = [[] for _ in range(n_cells)]
        trace_on = tracing()

        for t in range(params.num_steps):
            # 1. Start-of-step occupancy.
            occ = [left_fold_sum(g.size() for g in q) for q in cells]

            # 2. Outflow of one-to-one and sink cells, then of pure-merge in-cells.
            y = [0.0] * n_cells
            for i in range(n_cells):
                k = kind[i]
                if k == _ONE_TO_ONE:
                    j = target[i]
                    s_i = sending(occ[i], cells_g[i].q_max)
                    r_j = receiving(occ[j], cells_g[j].q_max, cells_g[j].n_max)
                    y[i] = flow_1to1(s_i, r_j)
                elif k == _SINK:
                    y[i] = sending(occ[i], cells_g[i].q_max)
            for m_idx, (c, in_cells) in enumerate(merges):
                sendings = [sending(occ[i], cells_g[i].q_max) for i in in_cells]
                recv = receiving(occ[c], cells_g[c].q_max, cells_g[c].n_max)
                betas = [[1.0] for _ in in_cells]
                q = node_flows(sendings, betas, [recv], merge_prios[m_idx])
                for k_idx, i in enumerate(in_cells):
                    if _debug.DEBUG:
                        _debug.check(
                            kind[i] == _MERGE_IN and target[i] == c,
                            f"merge in-cell {i} classified inconsistently with merges list (expected merge cell {c})",
                        )
                    y[i] = q[k_idx][0]

            inflow = [0.0] * n_cells
            outflow = [0.0] * n_cells

            # 3. Release from the front of every source cell, before any delivery.
            if _debug.DEBUG:
                _debug.check(all(not v for v in out), f"calc.verify: staging not drained at step start (t={t})")
            for i in range(n_cells):
                if y[i] > 0.0:
                    stage = remove_for_cell(cells[i], y[i], tick_s, ids)
                    _forward_remove_stage(recorder, stage, i, t)
                    out[i] = stage.exiting

            # 4. Delivery to the back of the successor's queue, or out of the network.
            for i in range(n_cells):
                if not out[i]:
                    continue
                k = kind[i]
                if k == _ONE_TO_ONE:
                    j = target[i]
                    for g in out[i]:
                        mass = g.size()
                        g.cohorts = [c for c in g.cohorts if c.size > DUST]
                        if not g.cohorts:
                            recorder.on_split(SplitCause.DROPPED, -1)
                            recorder.on_terminal(g.id, t, SplitCause.DROPPED, mass)
                            continue
                        for c in g.cohorts:
                            recorder.on_outflow(i, c.route, c.size)
                            recorder.on_inflow(j, c.route, c.size)
                        per_route = [(c.route, c.size) for c in g.cohorts]
                        recorder.on_departure(g.id, i, per_route)
                        recorder.on_arrival(g.id, j, per_route)
                        gsize = g.size()
                        outflow[i] += gsize
                        inflow[j] += gsize
                        # A move, not growth: it cancels the pop in the release.
                        cells[j].append(g)
                    out[i] = []
                elif k == _SINK:
                    recorder.on_split(SplitCause.DEPARTURE, -len(out[i]))
                    for g in out[i]:
                        # Dust cohorts leave uncounted, so the terminal mass,
                        # the outflow and the exited total all leave them out.
                        per_route = []
                        for c in g.cohorts:
                            if c.size <= DUST:
                                continue
                            recorder.on_outflow(i, c.route, c.size)
                            outflow[i] += c.size
                            cumulative_exited += c.size
                            per_route.append((c.route, c.size))
                        if per_route:
                            recorder.on_departure(g.id, i, per_route)
                        recorder.on_terminal(g.id, t, SplitCause.DEPARTURE, left_fold_sum(v for _, v in per_route))
                    out[i] = []
                elif k == _NONE:
                    raise AssertionError("cells with y > 0 are always one-to-one, sink, or merge in-cells")

            # 5. Pure merges.
            for c, in_cells in merges:
                per_incell = []
                for i in in_cells:
                    per_incell.append(out[i])
                    out[i] = []
                stage = compute_merge_stage(c, in_cells, per_incell, tick_s, ids)
                forward_junction_stage(recorder, cells, outflow, inflow, stage, SplitCause.MERGE, t)

            # 6. Pure diverges.
            for i in diverges:
                queue = cells[i]
                cells[i] = deque()
                stage = compute_diverge_stage(i, queue, occ, graph, out_cell_of[i], tick_s, ids)
                forward_junction_stage(recorder, cells, outflow, inflow, stage, SplitCause.DIVERGE, t)

            # 7. General intersections.
            for _node, in_cells, out_cells in combined:
                bundle = []
                for i in in_cells:
                    bundle.append(cells[i])
                    cells[i] = deque()
                stage = compute_combined_stage(in_cells, out_cells, bundle, occ, graph, out_cell_of, tick_s, ids)
                forward_junction_stage(recorder, cells, outflow, inflow, stage, SplitCause.COMBINED, t)

            # 8. Injection, after delivery.
            for ei, e in enumerate(demand.entries):
                ri = entry_to_route[ei]
                if ri is None:
                    continue
                amt = e.per_period[t] if t < len(e.per_period) else 0.0
                if amt > 0.0:
                    ec = entry_cell[ri]
                    id_ = ids.mint()
                    cells[ec].append(TrafficComponent(id_, 0.0, tick_s, [Cohort(ri, amt)]))
                    recorder.on_group_created(id_, t, ec, SplitCause.INJECTION, [(ri, amt)])
                    recorder.on_split(SplitCause.INJECTION, 1)
                    recorder.on_inflow(ec, ri, amt)
                    recorder.on_arrival(id_, ec, [(ri, amt)])
                    inflow[ec] += amt
                    cumulative_injected += amt

            recorder.on_tick_end(t, tick_s, cells)

            # 9. End-of-step record.
            snapshot = [
                CellState(left_fold_sum(g.size() for g in cells[c]), inflow[c], outflow[c]) for c in range(n_cells)
            ]
            recorder.on_population(t, sum(len(q) for q in cells))
            recorder.commit(t)
            step = StepState(t, snapshot)

            if trace_on or _debug.DEBUG:
                in_network = left_fold_sum(cs.occupancy for cs in snapshot)
                balance = in_network + cumulative_exited - cumulative_injected
                if trace_on:
                    trace("mass balance", t=t, balance=balance)
                if _debug.DEBUG:
                    _debug.check(abs(balance) < 1e-6, f"ExactFifoCtm mass imbalance at t={t}: {balance}")
                    for q in cells:
                        for g in q:
                            for c in g.cohorts:
                                _debug.check(
                                    c.size >= -1e-9,
                                    f"cohort size went negative at t={t}, route {c.route}: {c.size}",
                                )
            sink.on_step(step)

        return LoadSummary(params.num_steps, cumulative_injected, cumulative_exited)
