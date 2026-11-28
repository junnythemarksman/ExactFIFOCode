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
from exactfifo._numerics import DUST, STAMP_TOL_FRAC, STAMP_WIDTH_FRAC, dedup_by, left_fold_sum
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
    interval inside ``[0, tick_s]``. The time tolerances are fractions of the
    tick, ``tol = STAMP_TOL_FRAC * tick_s`` (1e-9 s at 30 s) and ``min_width =
    STAMP_WIDTH_FRAC * tick_s`` (1e-12 s at 30 s), so the result does not depend
    on the length of the tick. The breakpoints are 0, ``tick_s`` and every
    interval end, sorted, with breakpoints closer than ``tol`` to the previous
    one kept once. For each window ``[lo, hi]`` wider than ``tol``, the first
    part of each in-cell that is wider than ``min_width`` and covers the window
    (within ``tol``) contributes the fraction ``(hi - lo) / width`` of each of
    its routes. Each contributor adds one edge (contributor, window, fraction).
    The window edges carry no cell and no queue position, since a merge cuts no
    queue.

    Two rules keep every vehicle. A part with more than ``DUST`` vehicles that
    contributes to no window, because it is narrower than ``tol`` or than
    ``min_width``, becomes a window of its own with fraction 1, placed in time
    order by its midpoint. A route amount of at most ``DUST`` in a window moves
    to the window that takes the largest fraction of the part carrying it, so a
    window holds no dust cohort unless the whole route of its part is dust. A
    window left with a positive total becomes a new component with routes in
    ascending order.

    Domain: interval ends in ``[0, tick_s]`` and ``tick_s > 0``. Parts that
    cover only part of the time step are allowed, and an in-cell with no active
    part in a window contributes nothing to it. Codomain: components in time
    order whose total equals the total input up to rounding, apart from parts
    of at most ``DUST`` vehicles that contribute to no window. Guards: no
    fraction divides by a width at or below ``min_width``. A NaN interval end
    raises ``ValueError``, as the reference implementation stops on it. Time
    O(B * P * routes) for B breakpoints and P parts.
    """
    tol = STAMP_TOL_FRAC * tick_s
    min_width = STAMP_WIDTH_FRAC * tick_s
    bps = [0.0, tick_s]
    for groups in per_incell:
        for g in groups:
            bps.append(g.entry_start_s)
            bps.append(g.entry_end_s)
    if any(math.isnan(b) for b in bps):
        raise ValueError("merge breakpoint is NaN")
    bps.sort()
    dedup_by(bps, lambda a, b: abs(a - b) < tol)

    # Each window is (lo, hi, per-route amounts, contributors, carrier of each route).
    windows: list[tuple[float, float, dict[int, float], list[tuple[int, float, float]], dict[int, tuple[int, int]]]] = []
    best: dict[tuple[int, int], tuple[float, int]] = {}  # part -> (largest fraction, its window)
    for lo, hi in zip(bps, bps[1:]):
        if hi - lo <= tol:
            continue
        per_route: dict[int, float] = {}
        contributors: list[tuple[int, float, float]] = []
        carrier: dict[int, tuple[int, int]] = {}
        for k, groups in enumerate(per_incell):
            for j, g in enumerate(groups):
                width = g.entry_end_s - g.entry_start_s
                if width > min_width and g.entry_start_s <= lo + tol and g.entry_end_s >= hi - tol:
                    frac = (hi - lo) / width
                    for c in g.cohorts:
                        v = c.size * frac
                        if c.route in per_route:
                            per_route[c.route] += v
                        else:
                            per_route[c.route] = v
                        carrier[c.route] = (k, j)
                    contributors.append((g.id, frac, g.size()))
                    if (k, j) not in best or frac > best[(k, j)][0]:
                        best[(k, j)] = (frac, len(windows))
                    break
        windows.append((lo, hi, per_route, contributors, carrier))

    # A part that reached no window becomes a window of its own.
    for k, groups in enumerate(per_incell):
        for j, g in enumerate(groups):
            if (k, j) in best or g.size() <= DUST:
                continue
            mid = 0.5 * (g.entry_start_s + g.entry_end_s)
            pos = len(windows)
            for w, win in enumerate(windows):
                if 0.5 * (win[0] + win[1]) > mid:
                    pos = w
                    break
            for key, (f, w) in best.items():
                if w >= pos:
                    best[key] = (f, w + 1)
            per_route = {}
            for c in g.cohorts:
                per_route[c.route] = per_route.get(c.route, 0.0) + c.size
            windows.insert(pos, (g.entry_start_s, g.entry_end_s, per_route, [(g.id, 1.0, g.size())],
                                 {r: (k, j) for r in per_route}))
            best[(k, j)] = (1.0, pos)

    # Dust moves to the window that takes the largest share of the part carrying it.
    for w, (_, _, per_route, _, carrier) in enumerate(windows):
        for r in sorted(per_route):
            v = per_route[r]
            if v > DUST or v <= 0.0:
                continue
            target = best[carrier[r]][1]
            if target != w:
                windows[target][2][r] += v
                del per_route[r]

    out: list[TrafficComponent] = []
    for lo, hi, per_route, contributors, _ in windows:
        routes = sorted(per_route)
        total = left_fold_sum(per_route[r] for r in routes)
        if total > 0.0:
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
