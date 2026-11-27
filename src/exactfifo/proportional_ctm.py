"""The proportional cell transmission model: a multi-commodity CTM.

Each cell holds an occupancy per route. Aggregate flows follow the same
equations as the aggregate CTM, and every flow out of a cell is split among the
routes in proportion to their current share of the cell. Junctions are
resolved from the current composition: at in-cell ``ic`` the fraction bound for
out-cell ``oc`` is the occupancy of the routes in ``ic`` whose next cell is
``oc``, divided by the total occupancy of ``ic``. The realized turn flow is then
split among that same set of routes by occupancy share. Because the turn flow
is ``alpha * S * beta`` and never exceeds the occupancy of that set, no route is
asked to send more than it holds, and per-route occupancy never goes negative.

The model mixes vehicles of different routes inside a cell, so it does not keep
the first-in first-out order of vehicles.

Summation order. The reference implementation keeps per-route values in hash
maps and sums some of them in hash-map order, which changes from run to run.
This port sums every such quantity in ascending route order. The affected sums
are the per-cell ``inflow`` and ``outflow`` totals in each step record, the
occupancy of the routes bound for one out-cell (which sets the junction
fractions), and ``cumulative_exited``. With one or two routes in a cell these
sums are exact in any order. With three or more they can differ from the
reference in the last bit, which stays within 1e-9.
"""
from __future__ import annotations

from exactfifo import _debug
from exactfifo._numerics import left_fold_sum
from exactfifo.aggregate_ctm import intra_link_successor, junction_priorities
from exactfifo.curves import CommodityCurves, CommodityCurvesBuilder
from exactfifo.demand import DemandProfile
from exactfifo.discretize import CellGraph
from exactfifo.flow import flow_1to1, receiving, sending
from exactfifo.loader import CellState, LoadParams, LoadSummary, StepSink, StepState
from exactfifo.network import Network
from exactfifo.node_model import node_flows
from exactfifo.paths import cell_path
from exactfifo.routing import Route, align_entries_to_routes


def _add(d: dict[int, float], r: int, v: float) -> None:
    d[r] = d.get(r, 0.0) + v


class ProportionalCtm:
    """The proportional (multi-commodity) cell transmission model."""

    def load_commodity(
        self,
        graph: CellGraph,
        demand: DemandProfile,
        routes: list[Route],
        params: LoadParams,
        links: list[int],
        sink: StepSink,
    ) -> tuple[LoadSummary, CommodityCurves]:
        """Run the model and return the summary and per-(link, route) curves.

        ``links`` selects the links whose curves are recorded.
        """
        summary, curves, _ = self.run(graph, demand, routes, params, links, sink, True)
        return summary, curves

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
        summary, curves, _ = self.run(graph, demand, routes, params, links, sink, False)
        return summary, curves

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
        links: list[int],
        sink: StepSink,
        curve_detail: bool,
    ) -> tuple[LoadSummary, CommodityCurves, float]:
        """Core step loop.

        Also returns the smallest per-route occupancy seen over every cell,
        route and step after the occupancy update and before entries at or
        below 1e-12 are dropped. It is at least 0 up to rounding by
        construction. Every route must have a non-empty cell path. Time
        O(num_steps * (cells * routes per cell + junction work)), space
        O(cells * routes per cell).
        """
        n_cells = len(graph.cells)
        cells = graph.cells
        _debug.perf_ctm.debug("proportional_ctm_load: num_steps=%d", params.num_steps)
        intra = [intra_link_successor(graph, c) for c in range(n_cells)]
        sinks = [c for c in range(n_cells) if not graph.succ[c] and graph.is_sink(c)]
        junctions = graph.junctions()
        prios = [junction_priorities(graph, j.in_cells, j.out_cells) for j in junctions]

        entry_cell: list[int] = []
        next_on_route: dict[tuple[int, int], int] = {}
        for i, route in enumerate(routes):
            path = cell_path(graph, route)
            if not path:
                raise ValueError("route must have a non-empty cell path")
            entry_cell.append(path[0])
            for a, b in zip(path, path[1:]):
                next_on_route[(a, i)] = b

        if curve_detail:
            builder = CommodityCurvesBuilder.new(graph, links, routes, params.num_steps)
        else:
            builder = CommodityCurvesBuilder.new_totals_only(graph, links, routes, params.num_steps)

        occ: list[dict[int, float]] = [{} for _ in range(n_cells)]
        cumulative_injected = 0.0
        cumulative_exited = 0.0
        min_route_occ = 0.0
        entry_to_route = align_entries_to_routes(demand, routes)

        for t in range(params.num_steps):
            inflow_r: list[dict[int, float]] = [{} for _ in range(n_cells)]
            outflow_r: list[dict[int, float]] = [{} for _ in range(n_cells)]
            total_occ = [left_fold_sum(occ_c[r] for r in sorted(occ_c)) for occ_c in occ]

            # 1. External injection.
            for ei, e in enumerate(demand.entries):
                ri = entry_to_route[ei]
                if ri is None:
                    continue
                inj = e.per_period[t] if t < len(e.per_period) else 0.0
                if inj > 0.0:
                    _add(inflow_r[entry_cell[ri]], ri, inj)
                    cumulative_injected += inj

            # 2a. Flows between cells of one link, split by occupancy share.
            for i in range(n_cells):
                j = intra[i]
                if j is None:
                    continue
                s_i = sending(total_occ[i], cells[i].q_max)
                r_j = receiving(total_occ[j], cells[j].q_max, cells[j].n_max)
                y = flow_1to1(s_i, r_j)
                if y > 0.0 and total_occ[i] > 0.0:
                    tot = total_occ[i]
                    for r, veh in occ[i].items():
                        y_r = y * veh / tot
                        _add(outflow_r[i], r, y_r)
                        _add(inflow_r[j], r, y_r)

            # 2b. Junctions with fractions from the current composition.
            for j_idx, junc in enumerate(junctions):
                sendings = [sending(total_occ[c], cells[c].q_max) for c in junc.in_cells]
                receivings = [receiving(total_occ[c], cells[c].q_max, cells[c].n_max) for c in junc.out_cells]
                betas: list[list[float]] = []
                for ic in junc.in_cells:
                    tot = total_occ[ic]
                    row = []
                    for oc in junc.out_cells:
                        if tot <= 0.0:
                            row.append(0.0)
                        else:
                            subset = left_fold_sum(
                                occ[ic][r] for r in sorted(occ[ic]) if next_on_route.get((ic, r)) == oc
                            )
                            row.append(subset / tot)
                    betas.append(row)
                q = node_flows(sendings, betas, receivings, prios[j_idx])
                for ii, ic in enumerate(junc.in_cells):
                    for jj, oc in enumerate(junc.out_cells):
                        flow = q[ii][jj]
                        if flow <= 0.0:
                            continue
                        members = [r for r in sorted(occ[ic]) if next_on_route.get((ic, r)) == oc]
                        subset_sum = left_fold_sum(occ[ic][r] for r in members)
                        if subset_sum > 0.0:
                            for r in members:
                                flow_r = flow * occ[ic][r] / subset_sum
                                _add(outflow_r[ic], r, flow_r)
                                _add(inflow_r[oc], r, flow_r)

            # 2c. Sink cells absorb their sending flow, split among all routes.
            for i in sinks:
                s_i = sending(total_occ[i], cells[i].q_max)
                if s_i > 0.0 and total_occ[i] > 0.0:
                    tot = total_occ[i]
                    for r in sorted(occ[i]):
                        s_r = s_i * occ[i][r] / tot
                        _add(outflow_r[i], r, s_r)
                        cumulative_exited += s_r

            # 3. Occupancy update, curves and the aggregate record of the step.
            snapshot: list[CellState] = []
            for c in range(n_cells):
                total_in = 0.0
                total_out = 0.0
                occ_c = occ[c]
                for r in sorted(inflow_r[c]):
                    amt = inflow_r[c][r]
                    builder.on_inflow(c, r, amt)
                    total_in += amt
                    occ_c[r] = occ_c.get(r, 0.0) + amt
                for r in sorted(outflow_r[c]):
                    amt = outflow_r[c][r]
                    builder.on_outflow(c, r, amt)
                    total_out += amt
                    occ_c[r] = occ_c.get(r, 0.0) - amt
                for v in occ_c.values():
                    if v < min_route_occ:
                        min_route_occ = v
                if _debug.DEBUG:
                    for r, v in occ_c.items():
                        _debug.check(
                            v >= -1e-9,
                            f"per-route occupancy went negative at cell {c}, route {r}, t={t}: {v}",
                        )
                occ[c] = {r: v for r, v in occ_c.items() if v > 1e-12}
                new_occ = total_occ[c] + total_in - total_out
                snapshot.append(CellState(new_occ, total_in, total_out))
            builder.commit(t)
            step = StepState(t, snapshot)

            if _debug.DEBUG:
                in_network = left_fold_sum(cs.occupancy for cs in snapshot)
                balance = in_network + cumulative_exited - cumulative_injected
                _debug.calc_ctm.debug("t=%d mass balance %r", t, balance)
                _debug.check(abs(balance) < 1e-6, f"proportional CTM mass imbalance at t={t}: {balance}")

            sink.on_step(step)

        summary = LoadSummary(params.num_steps, cumulative_injected, cumulative_exited)
        return summary, builder.finish(), min_route_occ
