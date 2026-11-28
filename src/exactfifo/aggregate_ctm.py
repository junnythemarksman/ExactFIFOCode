"""The aggregate cell transmission model (Daganzo, 1994, 1995).

Each cell holds one scalar occupancy with no route information. Merges and
diverges are resolved by the first-order node model in ``node_model`` with
static turning fractions from ``turning``. This is the baseline that does not
track the order of vehicles.
"""
from __future__ import annotations

from exactfifo import _debug
from exactfifo._numerics import nan_ignoring_max, left_fold_sum
from exactfifo.demand import DemandProfile
from exactfifo.discretize import CellGraph
from exactfifo.flow import flow_1to1, receiving, sending
from exactfifo.loader import CellState, LoadParams, LoadSummary, StepSink, StepState
from exactfifo.network import Network
from exactfifo.node_model import effective_priorities, node_flows
from exactfifo.paths import cell_path
from exactfifo.routing import Route, align_entries_to_routes
from exactfifo import turning

import math


def intra_link_successor(graph: CellGraph, c: int) -> int | None:
    """The successor of ``c`` when it lies on the same link, otherwise ``None``.

    A cell has an intra-link successor exactly when it is not the last cell of
    its link, which means it has one successor that shares its link. Time O(1).
    """
    s = graph.succ[c]
    if len(s) == 1 and graph.cells[c].link == graph.cells[s[0]].link:
        return s[0]
    return None


def junction_priorities(graph: CellGraph, in_cells: list[int], out_cells: list[int]) -> list[float]:
    """Finite in-cell priorities of a junction for ``node_flows``.

    The feed capacity is the largest finite ``q_max`` among the out-cells, or 0
    when none is finite. Infinite in-cell capacities are replaced by it (see
    ``effective_priorities``). Time O(in + out).
    """
    feed_cap = 0.0
    for c in out_cells:
        q = graph.cells[c].q_max
        if math.isfinite(q):
            feed_cap = nan_ignoring_max(feed_cap, q)
    in_q_max = [graph.cells[c].q_max for c in in_cells]
    return effective_priorities(in_q_max, feed_cap)


def build_injection(
    graph: CellGraph, demand: DemandProfile, routes: list[Route], num_steps: int
) -> list[list[float]]:
    """``injected[cell][t]``: the demand entering the first cell of its route at step ``t``.

    Each entry is mapped to its route by ``align_entries_to_routes`` and enters
    the first cell of that route, as in the proportional CTM. Entries that
    share a first cell add up in entry order. Cells where no route starts get
    an empty list. Periods past ``num_steps`` are ignored and missing periods
    count as 0. An entry with positive demand and no route raises
    ``ValueError``, since its vehicles would otherwise be dropped. Every route
    is expanded by ``cell_path``, which rejects a route that does not end at a
    sink cell.

    Injection does not look at the ``n_max`` of the first cell. The demand
    always enters in full, which can push the cell above its jam occupancy.
    This matters only when an origin attaches straight to a real link, since
    a dummy connector cell has infinite ``n_max``. All variants inject this
    way, so the behavior is kept. Time O(entries * num_steps + route cells).
    """
    first_cell = [cell_path(graph, r)[0] for r in routes]
    entry_to_route = align_entries_to_routes(demand, routes)
    injected: list[list[float]] = [[] for _ in graph.cells]
    for entry, ri in zip(demand.entries, entry_to_route):
        if ri is None:
            if any(v > 0.0 for v in entry.per_period):
                raise ValueError(
                    f"demand {entry.origin}->{entry.dest} is positive but no route carries it"
                )
            continue
        row = injected[first_cell[ri]]
        if not row:
            row.extend([0.0] * num_steps)
        pp = entry.per_period
        for t in range(len(row)):
            row[t] += pp[t] if t < len(pp) else 0.0
    return injected


class AggregateCtm:
    """The aggregate cell transmission model as a network loader."""

    def load(
        self,
        graph: CellGraph,
        network: Network,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        sink: StepSink,
    ) -> LoadSummary:
        """Run the model for ``params.num_steps`` steps and stream each step to ``sink``.

        Each step injects demand, moves flow between cells of the same link,
        resolves every junction with ``node_flows``, lets sink cells absorb
        their sending flow, and updates occupancies. With debug checks on, the
        mass balance is checked to 1e-6 after every step. Time
        O(num_steps * (cells + junction work)), space O(cells).
        """
        n_cells = len(graph.cells)
        _debug.perf_ctm.debug("aggregate_ctm_load: num_steps=%d", params.num_steps)
        tf = turning.compute(graph, network, routes, demand)
        injected = build_injection(graph, demand, routes, params.num_steps)
        intra = [intra_link_successor(graph, c) for c in range(n_cells)]
        sinks = [c for c in range(n_cells) if not graph.succ[c] and graph.is_sink(c)]
        cells = graph.cells
        junctions = graph.junctions()
        prios = [junction_priorities(graph, j.in_cells, j.out_cells) for j in junctions]

        occ = [0.0] * n_cells
        cumulative_injected = 0.0
        cumulative_exited = 0.0

        for t in range(params.num_steps):
            inflow = [0.0] * n_cells
            outflow = [0.0] * n_cells

            for c in range(n_cells):
                row = injected[c]
                inj = row[t] if t < len(row) else 0.0
                inflow[c] += inj
                cumulative_injected += inj

            for i in range(n_cells):
                j = intra[i]
                if j is not None:
                    s_i = sending(occ[i], cells[i].q_max)
                    r_j = receiving(occ[j], cells[j].q_max, cells[j].n_max)
                    y = flow_1to1(s_i, r_j)
                    outflow[i] += y
                    inflow[j] += y

            for j_idx, junc in enumerate(junctions):
                sendings = [sending(occ[c], cells[c].q_max) for c in junc.in_cells]
                receivings = [receiving(occ[c], cells[c].q_max, cells[c].n_max) for c in junc.out_cells]
                if len(junc.out_cells) == 1:
                    betas = [[1.0] for _ in junc.in_cells]
                else:
                    betas = [[tf.beta(j_idx, ic, oc) for oc in junc.out_cells] for ic in junc.in_cells]
                if _debug.DEBUG:
                    for ii, ic in enumerate(junc.in_cells):
                        if sendings[ii] > 1e-9 and left_fold_sum(betas[ii]) < 1e-9:
                            _debug.calc_ctm.warning(
                                "junction %d in-cell %d has demand %r but no turning coverage; flow held",
                                junc.node, ic, sendings[ii],
                            )
                q = node_flows(sendings, betas, receivings, prios[j_idx])
                for ii, ic in enumerate(junc.in_cells):
                    for jj, oc in enumerate(junc.out_cells):
                        outflow[ic] += q[ii][jj]
                        inflow[oc] += q[ii][jj]

            for i in sinks:
                s_i = sending(occ[i], cells[i].q_max)
                outflow[i] += s_i
                cumulative_exited += s_i

            snapshot = []
            for c in range(n_cells):
                new_occ = occ[c] + inflow[c] - outflow[c]
                snapshot.append(CellState(new_occ, inflow[c], outflow[c]))
            for c in range(n_cells):
                occ[c] = snapshot[c].occupancy
            step = StepState(t, snapshot)

            if _debug.DEBUG:
                in_network = left_fold_sum(cs.occupancy for cs in snapshot)
                balance = in_network + cumulative_exited - cumulative_injected
                _debug.calc_ctm.debug("t=%d mass balance %r", t, balance)
                _debug.check(abs(balance) < 1e-6, f"CTM mass imbalance at t={t}: {balance}")

            sink.on_step(step)

        return LoadSummary(params.num_steps, cumulative_injected, cumulative_exited)
