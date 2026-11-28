"""The general intersection: several in-cells and several out-cells at one node.

At such a node an out-cell can be fed by several in-cells, and each in-cell
feeds several out-cells. The engine resolves it in rounds within one time
step.

1. Each in-cell offers the front of its queue, component by component, up to
   its remaining sending capacity. It stops before a component that sends more
   than ``DUST`` (1e-12) vehicles to an out-cell with no receiving capacity
   left, because under FIFO that component blocks everything behind it. Dust
   bound for a full out-cell does not block, as at a pure diverge.
2. For each out-cell separately, its remaining receiving capacity is shared
   among the in-cells that offer traffic to it. The sharing uses the node model
   ``node_flows`` with the oriented priority ``q_max_i * beta_ij`` of Wright et
   al. (2017), with an infinite ``q_max_i`` made finite by
   ``effective_priorities`` as at a pure merge, where ``beta_ij`` is the share of in-cell ``i``'s offer bound
   for out-cell ``j``. This is the capacity-proportional rule of Tampere et al.
   (2011) applied to one out-cell at a time, so no out-cell's capacity is
   promised twice.
3. Each in-cell then releases from the front of its queue as at a diverge (see
   ``exactfifo.exact.diverge``), with its shares as receiving capacities.
4. The remaining capacities are reduced by what was actually released, not by
   the shares. Capacity that was shared out but not used, because a component
   blocked, returns to the pool, and the next round shares it again.

The rounds end when no in-cell offers anything or every out-cell is full. A
round cap guards termination. Past a first cap a fallback serves each
in-cell's front component directly against the remaining capacity, so that
dust left at a queue front cannot stall the loop. The fallback caps each
out-cell at its remaining receiving capacity. Past a second cap the loop stops
with an error log.

After the rounds, the parts each in-cell released in successive rounds are
placed on one timeline of the time step, round after round, and each out-cell
merges the parts it received from all in-cells at their breakpoints (see
``exactfifo.exact.merge``).
"""
from __future__ import annotations

import math
from collections import deque

from exactfifo import _debug
from exactfifo._numerics import DUST, left_fold_sum, nan_ignoring_max, nan_ignoring_min
from exactfifo.discretize import CellGraph
from exactfifo.exact.components import (
    IdMinter,
    JunctionStage,
    RawEdge,
    TrafficComponent,
    calc_exactfifo,
    filtered_per_route,
    per_route_of,
    trace,
    tracing,
)
from exactfifo.exact.diverge import diverge_emit_lineage_rows
from exactfifo.exact.merge import merge_breakpoint_split_lineage
from exactfifo.flow import receiving, sending
from exactfifo.node_model import effective_priorities, node_flows


def _row_add(row: dict[int, float], key: int, delta: float) -> None:
    """Add ``delta`` to ``row[key]``, inserting ``delta`` itself when the key is new."""
    if key in row:
        row[key] += delta
    else:
        row[key] = delta


def combined_shares(demand: list[dict[int, float]], recv: dict[int, float]) -> list[dict[int, float]]:
    """Share each out-cell's receiving capacity among in-cells in proportion to demand.

    This demand-proportional rule is kept for comparison only. The engine uses
    ``oriented_partition``, which is capacity-proportional. ``demand[i][oc]`` is
    in-cell ``i``'s demand for out-cell ``oc``. The result ``share[i][oc]`` sums
    over ``i`` to ``recv[oc]`` whenever some in-cell demands ``oc``, and an
    out-cell whose total demand is at most 1e-12 gets no entry, never NaN.
    Totals are summed in ascending in-cell order. Domain: demands and
    capacities in ``[0, inf)``. Time O(n_in * n_out).
    """
    total: dict[int, float] = {}
    for dm in demand:
        for oc in sorted(dm):
            total[oc] = total.get(oc, 0.0) + dm[oc]
    out: list[dict[int, float]] = []
    for dm in demand:
        sh: dict[int, float] = {}
        for oc, d in dm.items():
            tot = total.get(oc, 0.0)
            if tot > 1e-12:
                r = recv.get(oc, 0.0)
                sh[oc] = r * d / tot
        out.append(sh)
    return out


def oriented_partition(
    demand: list[dict[int, float]], recv: dict[int, float], in_qmax: list[float], out_qmax: dict[int, float]
) -> list[dict[int, float]]:
    """Share each out-cell's receiving capacity among the in-cells that offer traffic to it.

    For each out-cell ``oc`` that some in-cell demands, its capacity
    ``recv[oc]`` (0 when missing) is shared by ``node_flows`` as a merge with one
    out-cell, among the in-cells whose demand for ``oc`` exceeds 1e-12, with
    priority ``p_i * beta_i``. Here ``beta_i`` is in-cell ``i``'s demand for
    ``oc`` divided by its total demand, summed over out-cells in ascending
    order, and ``p_i`` is ``in_qmax[i]`` made finite by ``effective_priorities``
    with the capacity ``out_qmax[oc]`` of the out-cell (infinite when missing),
    as at a pure merge. A connector in-cell thus competes with road in-cells
    instead of taking the whole out-cell. Shares at most 1e-12 are left out. Each out-cell is shared on its
    own, so one in-cell's shares are not tied to one release fraction across
    out-cells. That coupling comes from the per-component release afterwards.

    Domain: demands in ``[0, inf)``, capacities in ``[0, inf]``, ``in_qmax`` in
    ``(0, inf]``. Codomain: ``partition[i][oc]`` in ``[0, demand[i][oc]]`` with
    the sum over ``i`` at most ``recv[oc]``. Guards: an in-cell with total
    demand at most 1e-12 gets priority 0, never NaN, though such an in-cell
    never offers to any out-cell. Each row of the result lists out-cells in
    ascending order. Time O(n_out * n_in^2) from ``node_flows``.
    """
    n_in = len(demand)
    totals = [left_fold_sum(row[k] for k in sorted(row)) for row in demand]
    partition: list[dict[int, float]] = [{} for _ in range(n_in)]
    out_cells = sorted({k for row in demand for k in row})
    for oc in out_cells:
        feeders = [i for i in range(n_in) if demand[i].get(oc, 0.0) > 1e-12]
        if not feeders:
            continue
        sendings = [demand[i].get(oc, 0.0) for i in feeders]
        betas = [[1.0] for _ in feeders]
        r = recv.get(oc, 0.0)
        eff = effective_priorities([in_qmax[i] for i in feeders], out_qmax.get(oc, math.inf))
        priorities = []
        for k, i in enumerate(feeders):
            beta = demand[i].get(oc, 0.0) / totals[i] if totals[i] > 1e-12 else 0.0
            priorities.append(eff[k] * beta)
        q = node_flows(sendings, betas, [r], priorities)
        for k, i in enumerate(feeders):
            share = q[k][0]
            if share > 1e-12:
                partition[i][oc] = share
    if _debug.DEBUG:
        for oc, r in recv.items():
            if math.isfinite(r):
                claimed = left_fold_sum(row.get(oc, 0.0) for row in partition)
                _debug.check(
                    claimed <= r + 1e-6,
                    f"calc.verify: oriented_partition double-commit on out-cell {oc}: {claimed} > recv {r}",
                )
    return partition


def _fallback_row(
    front: TrafficComponent, oc_of: dict[int, int], remaining_recv: dict[int, float], eps: float
) -> tuple[dict[int, float], float, bool]:
    """The fallback's offer of one front component: per-out-cell amounts, their total, and a block flag.

    The component is blocked when one of its cohorts above ``DUST`` needs an
    out-cell whose remaining receiving capacity is at most ``eps``. Otherwise
    each cohort takes at most its size and at most what its out-cell can still
    receive after the cohorts before it, so cohorts that share an out-cell
    never together exceed its remaining receiving capacity. Time O(routes).
    """
    row: dict[int, float] = {}
    left: dict[int, float] = {}
    offer = 0.0
    for c in front.cohorts:
        oc = oc_of[c.route]
        recv = remaining_recv.get(oc, 0.0)
        if recv <= eps and c.size > DUST:
            return row, offer, True
        room = left.get(oc, nan_ignoring_max(recv, 0.0))
        take = nan_ignoring_min(c.size, room)
        left[oc] = room - take
        _row_add(row, oc, take)
        offer += take
    return row, offer, False


def compute_combined_stage(
    in_cells: list[int],
    out_cells: list[int],
    in_deques: list[deque[TrafficComponent]],
    occ: list[float],
    graph: CellGraph,
    out_cell_of: dict[int, dict[int, int]],
    tick_s: float,
    ids: IdMinter,
) -> JunctionStage:
    """One general intersection in one time step, as a stage to be applied by the engine.

    ``in_deques[k]`` is the queue of in-cell ``in_cells[k]`` and is changed in
    place. Sending and receiving come from the start-of-step occupancies
    ``occ``. The rounds follow the module description, with tolerance 1e-9 on
    receiving capacities. A sending capacity or an offer counts when it
    exceeds ``DUST``. Identifiers are taken in the order round children,
    then merged children. Released parts become departures, and merged
    components with a cohort above 1e-12 become arrivals that credit their
    whole size as inflow.

    Termination. With ``legacy_cap = components + out-cells + 2`` the fallback
    runs in every round after ``legacy_cap``, and the loop stops when a
    fallback round releases nothing. The fallback serves each in-cell's front
    component directly and caps each out-cell at its remaining receiving
    capacity, so cohorts bound for one out-cell never together exceed it. The
    hard cap is ``2 * legacy_cap + components + in-cells + out-cells + 4``
    rounds. When it is hit, the loop stops, logs one message at ERROR level on
    ``calc.exactfifo`` and keeps what it released so far. Vehicles not
    released stay in their in-cell queues for the next time step, so mass is
    conserved, but that step may leave receiving capacity unused.

    The release timeline of in-cell ``k`` maps a round's local stamp ``s`` to
    ``(base + s / tick_s * y_round) / y_k * tick_s``, where ``y_k`` is the
    in-cell's total release in the time step (nonzero there) and ``base`` the
    release of its earlier rounds. Time O(rounds * (components * routes +
    n_out * n_in^2)) plus the merges.
    """
    stage = JunctionStage()
    raw_edges: list[RawEdge] = []
    eps = 1e-9
    trace_on = tracing()
    remaining_recv: dict[int, float] = {}
    for oc in out_cells:
        remaining_recv[oc] = receiving(occ[oc], graph.cells[oc].q_max, graph.cells[oc].n_max)
    n_in = len(in_cells)
    remaining_send = [sending(occ[i], graph.cells[i].q_max) for i in in_cells]
    in_qmax = [graph.cells[i].q_max for i in in_cells]
    out_qmax = {oc: graph.cells[oc].q_max for oc in out_cells}

    in_rounds: list[list[tuple[dict[int, list[TrafficComponent]], list[TrafficComponent], float]]] = [
        [] for _ in range(n_in)
    ]
    emitted_total = [0.0] * n_in
    rank_base = [[0] for _ in range(n_in)]

    sum_groups = sum(len(d) for d in in_deques)
    legacy_cap = sum_groups + len(out_cells) + 2
    round_cap = 2 * legacy_cap + sum_groups + n_in + len(out_cells) + 4
    rounds = 0
    combined_delta = 0

    def record_round(k: int, d) -> None:
        nonlocal combined_delta
        remaining_send[k] -= d.y_total
        for oc, groups in d.per_out.items():
            emitted = left_fold_sum(g.size() for g in groups)
            if oc in remaining_recv:
                remaining_recv[oc] -= emitted
        emitted_total[k] += d.y_total
        for oc in sorted(d.per_out):
            for g in d.per_out[oc]:
                stage.created.append((g.id, oc, per_route_of(g)))
        stage.edges.extend(raw_edges)
        raw_edges.clear()
        in_rounds[k].append((d.per_out, d.in_departures, d.y_total))

    while True:
        rounds += 1
        # Step 1: offers from the front of each queue, without changing the queues.
        offer_mass = [0.0] * n_in
        demand: list[dict[int, float]] = [{} for _ in range(n_in)]
        for k, i in enumerate(in_cells):
            cap = remaining_send[k]
            if cap <= DUST:
                continue
            oc_of = out_cell_of[i]
            acc = 0.0
            for g in in_deques[k]:
                if acc >= cap - DUST:
                    break
                gsize = g.size()
                room = cap - acc
                frac = 1.0 if gsize <= room else room / gsize
                # As at a pure diverge, an out-cell blocks the component only
                # when the component's potential flow into it exceeds DUST.
                sub: dict[int, float] = {}
                for c in g.cohorts:
                    _row_add(sub, oc_of[c.route], c.size)
                blocked = any(
                    remaining_recv.get(oc, 0.0) <= eps for oc, sub_size in sub.items() if sub_size * frac > DUST
                )
                if blocked:
                    break
                for c in g.cohorts:
                    _row_add(demand[k], oc_of[c.route], c.size * frac)
                acc += gsize * frac
                if frac < 1.0:
                    break
            offer_mass[k] = acc
        if all(m <= DUST for m in offer_mass):
            break

        # Step 2: share each out-cell's remaining capacity by oriented priority.
        shares = oriented_partition(demand, remaining_recv, in_qmax, out_qmax)

        if trace_on:
            for k, i in enumerate(in_cells):
                if offer_mass[k] > eps:
                    share_sum = left_fold_sum(shares[k][oc] for oc in sorted(shares[k]))
                    trace(
                        "combined round offer/partition",
                        round=rounds, in_cell=i, offer=offer_mass[k], share_sum=share_sum,
                    )
            for oc in out_cells:
                n_demanding = 0
                n_road_demanding = 0
                demand_sum = 0.0
                for k, row in enumerate(demand):
                    if oc in row and row[oc] > eps:
                        n_demanding += 1
                        if math.isfinite(in_qmax[k]):
                            n_road_demanding += 1
                        demand_sum += row[oc]
                recv = remaining_recv.get(oc, 0.0)
                trace(
                    "combined round out-cell demand",
                    round=rounds, out_cell=oc, n_demanding=n_demanding,
                    n_road_demanding=n_road_demanding, demand_sum=demand_sum, recv=recv,
                )

        # Step 3: each in-cell releases against its shares; capacities drop by what left.
        for k, i in enumerate(in_cells):
            if offer_mass[k] <= DUST:
                continue
            len_before = len(in_deques[k])
            d = diverge_emit_lineage_rows(
                in_deques[k], out_cell_of[i], offer_mass[k], shares[k], tick_s, ids, raw_edges, i, rank_base[k]
            )
            combined_delta += len(in_deques[k]) - len_before
            record_round(k, d)
            if trace_on:
                trace("combined round emit", round=rounds, in_cell=i, emitted=d.y_total)

        # Step 4: stop when every out-cell is full.
        if all(r <= eps for r in remaining_recv.values()):
            break
        # Fallback past the first cap: serve each front component directly
        # against the remaining capacity, so dust at a queue front cannot stall.
        if rounds > legacy_cap:
            rescued = False
            for k, i in enumerate(in_cells):
                if not in_deques[k]:
                    continue
                oc_of = out_cell_of[i]
                row, offer, blocked = _fallback_row(in_deques[k][0], oc_of, remaining_recv, eps)
                if blocked or offer <= 0.0:
                    continue
                len_before = len(in_deques[k])
                d = diverge_emit_lineage_rows(
                    in_deques[k], oc_of, offer, row, tick_s, ids, raw_edges, i, rank_base[k]
                )
                combined_delta += len(in_deques[k]) - len_before
                if d.y_total <= 0.0 and len(in_deques[k]) == len_before:
                    continue
                rescued = True
                record_round(k, d)
            if not rescued:
                if trace_on:
                    trace("combined-node: no rescuable front, legitimate FIFO block, partial emission",
                          rounds=rounds)
                break
        if _debug.DEBUG:
            _debug.check(
                rounds <= round_cap,
                f"combined-node outer loop exceeded round cap {round_cap} (non-termination)",
            )
        if rounds > round_cap:
            calc_exactfifo.error("combined-node round cap hit, partial emission (node %s, rounds %d)",
                                 in_cells[0], rounds)
            break

    if trace_on:
        trace("combined-node rounds", rounds=rounds)

    # After the rounds: one timeline per in-cell, departures, and arrivals per out-cell.
    per_out_compose: dict[int, list[list[TrafficComponent]]] = {}
    for k, i in enumerate(in_cells):
        y_k = emitted_total[k]
        if y_k == 0.0:
            continue
        if _debug.DEBUG:
            _debug.check(y_k >= 0.0, f"calc.verify: combined-node y_k must be non-negative, got {y_k}")
        base = 0.0
        for per_out, in_departures, y_round in in_rounds[k]:
            for g in in_departures:
                g.entry_start_s = (base + g.entry_start_s / tick_s * y_round) / y_k * tick_s
                g.entry_end_s = (base + g.entry_end_s / tick_s * y_round) / y_k * tick_s
                per_route = filtered_per_route(g)
                if not per_route:
                    continue
                stage.head_departures.append((g.id, i, per_route))
            for oc, groups in per_out.items():
                for g in groups:
                    g.entry_start_s = (base + g.entry_start_s / tick_s * y_round) / y_k * tick_s
                    g.entry_end_s = (base + g.entry_end_s / tick_s * y_round) / y_k * tick_s
                per_out_compose.setdefault(oc, []).append(groups)
            base += y_round
        in_rounds[k] = []

    for oc in sorted(per_out_compose):
        merged = merge_breakpoint_split_lineage(per_out_compose[oc], tick_s, ids, raw_edges)
        stage.edges.extend(raw_edges)
        raw_edges.clear()
        for mg in merged:
            stage.created.append((mg.id, oc, per_route_of(mg)))
            per_route = filtered_per_route(mg)
            if not per_route:
                continue
            inflow_delta = mg.size()
            stage.pushes.append((oc, mg, per_route, inflow_delta))
            combined_delta += 1

    stage.split_delta = combined_delta
    stage.in_deques.extend(zip(in_cells, in_deques))
    return stage
