"""The FIFO merge: several in-cells send traffic into one cell.

During one time step each in-cell releases its traffic components in order,
and each released part carries the sub-interval of the time step during which
it left. Traffic from different in-cells that leaves at the same moment enters
the merge cell at the same moment, so it cannot be ordered and is mixed. The
engine cuts the time step at every interval end of every in-cell (the union of
breakpoints of Bar-Gera and Carey, 2017, section 4.1). Inside each window
between two consecutive breakpoints, exactly one part of each in-cell is
active, and the window takes the share of that part proportional to the
window's length. The shares of all in-cells in a window form one new traffic
component. The merge thus re-cuts the arriving traffic at the breakpoints,
and the new components enter the merge cell in time order, which keeps FIFO
order across the merge.

How much each in-cell may send is decided before this step by the node model
(``exactfifo.node_model.node_flows``), which shares the merge cell's receiving
capacity in proportion to in-cell capacity (Tampere et al., 2011, in the form
of Wright et al., 2017).
"""
from __future__ import annotations

import math

from exactfifo import _debug
from exactfifo._numerics import dedup_by, left_fold_sum
from exactfifo.exact.components import (
    Cohort,
    IdMinter,
    JunctionStage,
    RawEdge,
    TrafficComponent,
    filtered_per_route,
)


def merge_breakpoint_split(per_incell: list[list[TrafficComponent]], tick_s: float) -> list[TrafficComponent]:
    """Merge the released parts of several in-cells with a throwaway identifier counter.

    See ``merge_breakpoint_split_lineage`` for the rules, domain and guards.
    """
    return merge_breakpoint_split_lineage(per_incell, tick_s, IdMinter(1), [])


def merge_breakpoint_split_lineage(
    per_incell: list[list[TrafficComponent]],
    tick_s: float,
    ids: IdMinter,
    edges: list[RawEdge],
) -> list[TrafficComponent]:
    """Re-cut the released parts of several in-cells at the union of their breakpoints.

    ``per_incell[k]`` lists in-cell ``k``'s released parts, each with its exit
    interval inside ``[0, tick_s]``. The breakpoints are 0, ``tick_s`` and every
    interval end, sorted, with breakpoints closer than 1e-9 to the previous one
    kept once. For each window ``[lo, hi]`` wider than 1e-9, the first part of
    each in-cell whose interval covers the window (within 1e-9) contributes the
    fraction ``(hi - lo) / width`` of each of its routes. A window whose total
    exceeds 1e-12 becomes a new component with routes in ascending order, and
    each contributor adds one edge (contributor, window, fraction). The window
    edges carry no cell and no queue position, since a merge cuts no queue.

    Domain: interval ends in ``[0, tick_s]`` and ``tick_s > 0``. Parts that
    cover only part of the time step are allowed, and an in-cell with no active
    part in a window contributes nothing to it. Codomain: components in time
    order whose total equals the total input up to rounding. Guards: a part of
    width at most 1e-12 contributes nothing, so the fraction never divides by
    zero. A NaN interval end raises ``ValueError``, as the reference
    implementation stops on it. Time O(B * P * routes) for B breakpoints and P
    parts.
    """
    bps = [0.0, tick_s]
    for groups in per_incell:
        for g in groups:
            bps.append(g.entry_start_s)
            bps.append(g.entry_end_s)
    if any(math.isnan(b) for b in bps):
        raise ValueError("merge breakpoint is NaN")
    bps.sort()
    dedup_by(bps, lambda a, b: abs(a - b) < 1e-9)

    out: list[TrafficComponent] = []
    for lo, hi in zip(bps, bps[1:]):
        if hi - lo <= 1e-9:
            continue
        per_route: dict[int, float] = {}
        contributors: list[tuple[int, float, float]] = []
        for groups in per_incell:
            for g in groups:
                if g.entry_start_s <= lo + 1e-9 and g.entry_end_s >= hi - 1e-9:
                    width = g.entry_end_s - g.entry_start_s
                    if width > 1e-12:
                        frac = (hi - lo) / width
                        for c in g.cohorts:
                            v = c.size * frac
                            if c.route in per_route:
                                per_route[c.route] += v
                            else:
                                per_route[c.route] = v
                        contributors.append((g.id, frac, g.size()))
                    break
        routes = sorted(per_route)
        total = left_fold_sum(per_route[r] for r in routes)
        if total > 1e-12:
            cohorts = [Cohort(r, per_route[r]) for r in routes]
            child_id = ids.mint()
            for parent_id, frac, parent_mass in contributors:
                edges.append(RawEdge(parent_id, child_id, frac, parent_mass, frac * parent_mass, None, None))
            out.append(TrafficComponent(child_id, lo, hi, cohorts))
    if _debug.DEBUG:
        in_mass = left_fold_sum(g.size() for groups in per_incell for g in groups)
        out_mass = left_fold_sum(g.size() for g in out)
        _debug.check(
            abs(in_mass - out_mass) < 1e-6,
            f"calc.verify: merge_breakpoint_split in {in_mass} != out {out_mass}",
        )
    return out


def compute_merge_stage(
    c: int,
    in_cells: list[int],
    per_incell: list[list[TrafficComponent]],
    tick_s: float,
    ids: IdMinter,
) -> JunctionStage:
    """One pure merge in one time step, as a stage to be applied by the engine.

    ``per_incell[k]`` is in-cell ``in_cells[k]``'s release of this time step.
    Every released part with a cohort above 1e-12 is a departure from its
    in-cell, and every merged component is a new component and an arrival at
    merge cell ``c`` that credits its whole size as inflow. ``split_delta`` is
    the number of merged components minus the number of released parts. Time
    as ``merge_breakpoint_split_lineage``.
    """
    stage = JunctionStage()
    taken = sum(len(v) for v in per_incell)
    for k, i in enumerate(in_cells):
        for g in per_incell[k]:
            per_route = filtered_per_route(g)
            if not per_route:
                continue
            stage.head_departures.append((g.id, i, per_route))
    if _debug.DEBUG:
        # A pure merge receives each in-cell's full release, which tiles the time step.
        for k, groups in enumerate(per_incell):
            if not groups:
                continue
            ivs = sorted(((g.entry_start_s, g.entry_end_s) for g in groups), key=lambda iv: iv[0])
            for a, b in zip(ivs, ivs[1:]):
                _debug.check(
                    abs(a[1] - b[0]) < 1e-6,
                    f"calc.verify: pure-merge in-cell {k} interval gap/overlap: {a} then {b}",
                )
    raw_edges: list[RawEdge] = []
    merge_groups = merge_breakpoint_split_lineage(per_incell, tick_s, ids, raw_edges)
    stage.split_delta = len(merge_groups) - taken
    stage.edges.extend(raw_edges)
    for mg in merge_groups:
        per_route = [(co.route, co.size) for co in mg.cohorts]
        stage.created.append((mg.id, c, list(per_route)))
        inflow_delta = mg.size()
        stage.pushes.append((c, mg, per_route, inflow_delta))
    return stage
