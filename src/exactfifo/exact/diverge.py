"""The FIFO diverge: one in-cell sends traffic to several out-cells.

At a diverge each traffic component in the in-cell holds vehicles bound for
different out-cells. Under FIFO a vehicle may not pass the vehicles ahead of
it, so a component whose vehicles for one exit cannot all leave also holds back
its vehicles for the other exits, and every component behind it. The engine
therefore serves the queue one component at a time from the front (Bar-Gera
and Carey, 2017, section 5.3). For the front component it computes, over the
out-cells it feeds, the smallest ratio of receiving capacity left to the
component's demand for that out-cell. That ratio, capped at 1, is the fraction
of the whole component that leaves, applied to every route alike. If the whole
component leaves, the next one is served. If only part of it leaves, the
release stops there and the rest of the queue waits, which is diverge blocking.
The diverge thus cuts the front of the queue at the point where the tightest
exit is full.

Each part that leaves is split by out-cell into new components, and the parts
are stamped with consecutive exit intervals in the order in which they left.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from exactfifo import _debug
from exactfifo._numerics import nan_ignoring_min, left_fold_sum
from exactfifo.discretize import CellGraph
from exactfifo.exact.components import (
    Cohort,
    IdMinter,
    JunctionStage,
    RawEdge,
    TrafficComponent,
    filtered_per_route,
    per_route_of,
    trace,
    tracing,
)
from exactfifo.flow import receiving, sending


@dataclass
class DivergeOut:
    """What a diverge released in one call.

    ``per_out[oc]`` lists the new components bound for out-cell ``oc`` in
    release order. ``in_departures`` lists, in the same order, one view per
    released part with all out-cells together, for the record of the in-link's
    downstream end. These views have identifier 0 because they are the same
    vehicles as the ``per_out`` components and not components of their own.
    ``y_total`` is the total released, in vehicles.
    """

    per_out: dict[int, list[TrafficComponent]] = field(default_factory=dict)
    in_departures: list[TrafficComponent] = field(default_factory=list)
    y_total: float = 0.0


def diverge_emit(
    in_cell_groups: deque[TrafficComponent],
    out_cell_of: dict[int, int],
    sending: float,
    recv: dict[int, float],
    tick_s: float,
    in_cell: int,
) -> DivergeOut:
    """Release traffic from a diverge in-cell with a throwaway identifier counter.

    See ``diverge_emit_lineage_rows`` for the rules, domain and guards.
    """
    return diverge_emit_lineage(in_cell_groups, out_cell_of, sending, recv, tick_s, IdMinter(1), [], in_cell)


def diverge_emit_lineage(
    in_cell_groups: deque[TrafficComponent],
    out_cell_of: dict[int, int],
    sending: float,
    recv: dict[int, float],
    tick_s: float,
    ids: IdMinter,
    edges: list[RawEdge],
    in_cell: int,
) -> DivergeOut:
    """Release traffic from a diverge in-cell and report each split as an edge.

    The receiving capacities are given as a map from out-cell to vehicles, and
    the queue position count starts at the front of the queue. See
    ``diverge_emit_lineage_rows`` for the rules. Time as there.
    """
    rank_base = [0]
    return diverge_emit_lineage_rows(
        in_cell_groups, out_cell_of, sending, recv, tick_s, ids, edges, in_cell, rank_base
    )


def diverge_emit_lineage_rows(
    in_cell_groups: deque[TrafficComponent],
    out_cell_of: dict[int, int],
    sending: float,
    recv: dict[int, float],
    tick_s: float,
    ids: IdMinter,
    edges: list[RawEdge],
    in_cell: int,
    rank_base: list[int],
) -> DivergeOut:
    """Serve the in-cell's queue from the front, one traffic component at a time.

    For the front component of size ``x_g`` the sending limit allows
    ``x_g* = min(x_g, remaining sending)``, so ``send_frac = x_g* / x_g``. For
    each out-cell ``oc`` it feeds, with demand ``d_oc``, the potential flow is
    ``d_oc * send_frac``, and the factor ``f`` is the minimum over out-cells of
    ``min(remaining receiving / potential, 1)``. The component releases the
    fraction ``exit_frac = f * send_frac`` of every route. If ``exit_frac`` is
    within 1e-9 of 1 it is set to 1 before any route is scaled, so the
    component leaves whole, all of it is counted, and the next one is served.
    Otherwise the release stops after this component.

    Inputs. ``out_cell_of`` maps every route in the queue to its out-cell.
    ``sending`` is in vehicles and at least 0. ``recv`` maps out-cells to their
    receiving capacity in ``[0, inf]``, and a missing out-cell counts as 0.
    ``rank_base[0]`` counts the start-of-step queue members that already left
    in this time step and is advanced in place, so that repeated calls in one
    time step (the rounds of a general intersection) give each cut the
    parent's start-of-step queue position ``g``.

    Each released part makes one new component per out-cell, with an edge from
    the front component carrying ``phi = exit_frac`` and the parent's mass.
    Released parts are stamped with exit intervals that cover ``[0, tick_s]``
    in release order, in proportion to their sizes.

    Guards: components of size at most 1e-12 are dropped as dust, the loop
    stops when less than 1e-12 of sending is left or ``exit_frac`` is at most
    1e-12, out-cells with potential at most 1e-12 do not bind, and a cohort
    whose released amount is at most 1e-12 is neither moved nor scaled, so its
    mass stays in the cell. No division by a size or potential at or below
    1e-12 is attempted. When nothing leaves, the interval stamps fall back to
    ``[0, tick_s]``.

    Time O(released components * routes log routes).
    """
    remaining_send = sending
    remaining_recv: dict[int, float] = dict(recv)
    slices: list[tuple[dict[int, list[Cohort]], float, int, float, float, int]] = []
    y_total = 0.0
    trace_on = tracing()

    while in_cell_groups:
        front = in_cell_groups[0]
        x_g = front.size()
        if x_g <= 1e-12:
            in_cell_groups.popleft()
            rank_base[0] += 1
            continue
        if remaining_send <= 1e-12:
            break
        x_g_star = nan_ignoring_min(x_g, remaining_send)
        send_frac = x_g_star / x_g
        # Demand of this component for each out-cell, accumulated in cohort order.
        sub: dict[int, float] = {}
        for c in front.cohorts:
            oc = out_cell_of[c.route]
            if oc in sub:
                sub[oc] += c.size
            else:
                sub[oc] = c.size
        sub_sorted = sorted(sub.items())
        f = 1.0
        for oc, sub_size in sub_sorted:
            potential = sub_size * send_frac
            if potential > 1e-12:
                rr = remaining_recv.get(oc, 0.0)
                f = nan_ignoring_min(f, nan_ignoring_min(rr / potential, 1.0))
        exit_frac = f * send_frac
        if trace_on:
            trace(
                "diverge group blocking decision",
                x_g=x_g, x_g_star=x_g_star, send_frac=send_frac, f=f, exit_frac=exit_frac,
            )
        if exit_frac <= 1e-12:
            break
        # A component within 1e-9 of leaving whole leaves whole. Snapping before
        # the scaling releases and counts all of it, so none of it is lost.
        whole = abs(exit_frac - 1.0) < 1e-9
        if whole:
            exit_frac = 1.0
        parent_id = front.id
        slice_out: dict[int, list[Cohort]] = {}
        # A cohort too small to release keeps its mass in the cell and is not
        # counted as released, so the release, the scaling and the count agree.
        skipped = 0.0
        for c in front.cohorts:
            amt = c.size * exit_frac
            if amt > 1e-12:
                oc = out_cell_of[c.route]
                if oc in slice_out:
                    slice_out[oc].append(Cohort(c.route, amt))
                else:
                    slice_out[oc] = [Cohort(c.route, amt)]
                c.size *= 1.0 - exit_frac
            else:
                skipped += amt
        exited = (x_g if whole else f * x_g_star) - skipped
        y_total += exited
        remaining_send -= exited
        for oc, sub_size in sub_sorted:
            if oc in remaining_recv:
                remaining_recv[oc] -= sub_size * exit_frac
        slices.append((slice_out, exited, parent_id, exit_frac, x_g, rank_base[0] + 1))
        if whole:
            in_cell_groups.popleft()
            rank_base[0] += 1
        else:
            front.cohorts = [c for c in front.cohorts if c.size > 1e-12]
            break

    per_out: dict[int, list[TrafficComponent]] = {}
    in_departures: list[TrafficComponent] = []
    acc = 0.0
    for slice_out, exited, parent_id, exit_frac, parent_mass, rank in slices:
        lo = acc / y_total * tick_s if y_total > 0.0 else 0.0
        acc += exited
        hi = acc / y_total * tick_s if y_total > 0.0 else tick_s
        combined: list[Cohort] = []
        for oc in sorted(slice_out):
            cohorts = slice_out[oc]
            cohorts.sort(key=lambda c: c.route)
            for c in cohorts:
                combined.append(Cohort(c.route, c.size))
            child_id = ids.mint()
            moved_mass = left_fold_sum(c.size for c in cohorts)
            edges.append(RawEdge(parent_id, child_id, exit_frac, parent_mass, moved_mass, in_cell, rank))
            per_out.setdefault(oc, []).append(TrafficComponent(child_id, lo, hi, cohorts))
        combined.sort(key=lambda c: c.route)
        in_departures.append(TrafficComponent(0, lo, hi, combined))

    result = DivergeOut(per_out, in_departures, y_total)
    if _debug.DEBUG:
        per_out_mass = left_fold_sum(g.size() for oc in per_out for g in per_out[oc])
        dep_mass = left_fold_sum(g.size() for g in in_departures)
        _debug.check(
            abs(per_out_mass - y_total) < 1e-6,
            f"calc.verify: diverge_emit per_out {per_out_mass} != y_total {y_total}",
        )
        _debug.check(
            abs(dep_mass - y_total) < 1e-6,
            f"calc.verify: diverge_emit in_departures {dep_mass} != y_total {y_total}",
        )
    return result


def compute_diverge_stage(
    i: int,
    queue: deque[TrafficComponent],
    occ: list[float],
    graph: CellGraph,
    out_cell_of_i: dict[int, int],
    tick_s: float,
    ids: IdMinter,
) -> JunctionStage:
    """One pure diverge in one time step, as a stage to be applied by the engine.

    The in-cell's sending and its out-cells' receiving come from the
    start-of-step occupancies ``occ``. New components are recorded in ascending
    out-cell order. Only parts with at least one cohort above 1e-12 become
    departures and arrivals, and an arrival credits the sum of those cohorts as
    inflow. ``split_delta`` is the change in the in-cell's queue length plus the
    number of arrivals. Time as ``diverge_emit_lineage_rows``.
    """
    stage = JunctionStage()
    sending_i = sending(occ[i], graph.cells[i].q_max)
    recv: dict[int, float] = {}
    for oc in graph.succ[i]:
        recv[oc] = receiving(occ[oc], graph.cells[oc].q_max, graph.cells[oc].n_max)
    len_before = len(queue)
    raw_edges: list[RawEdge] = []
    d = diverge_emit_lineage(queue, out_cell_of_i, sending_i, recv, tick_s, ids, raw_edges, i)
    diverge_delta = len(queue) - len_before

    ocs = sorted(d.per_out)
    for oc in ocs:
        for g in d.per_out[oc]:
            stage.created.append((g.id, oc, per_route_of(g)))
    stage.edges.extend(raw_edges)
    for g in d.in_departures:
        per_route = filtered_per_route(g)
        if not per_route:
            continue
        stage.head_departures.append((g.id, i, per_route))
    diverge_pushes = 0
    for oc in ocs:
        for g in d.per_out[oc]:
            per_route = filtered_per_route(g)
            if not per_route:
                continue
            inflow_delta = left_fold_sum(s for _, s in per_route)
            stage.pushes.append((oc, g, per_route, inflow_delta))
            diverge_pushes += 1
    stage.split_delta = diverge_delta + diverge_pushes
    stage.in_deques.append((i, queue))
    return stage
