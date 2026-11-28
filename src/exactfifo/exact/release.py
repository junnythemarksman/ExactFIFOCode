"""Release of vehicles from the front of a cell's queue.

A cell sends ``y`` vehicles in a time step, and in a FIFO model they must be
the ``y`` vehicles that have waited longest. They are therefore taken from the
front of the cell's queue of traffic components. Whole components leave until
less than one component's worth of ``y`` remains. The next component, the
boundary component, then leaves only in part. Its release fraction
``f = remaining / size`` scales every route of it by the same factor, so the
part that leaves and the part that stays both keep the component's route mix.
This is the release of the front described by Bar-Gera and Carey (2017,
section 3). No vehicle behind the boundary component leaves before it, and no
route inside it overtakes another.

The leaving parts are stamped with consecutive exit intervals that divide the
time step in proportion to their sizes, so that a merge downstream can line up
traffic from several cells in the order in which it left them.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from exactfifo import _debug
from exactfifo._numerics import DUST, dust_level, left_fold_sum, nan_ignoring_min
from exactfifo.exact.components import Cohort, IdMinter, RawEdge, TrafficComponent


def disaggregate_outflow(groups: deque[TrafficComponent], y: float, tick_s: float) -> list[TrafficComponent]:
    """Remove ``y`` vehicles from the front of ``groups`` and return the leaving parts.

    This is ``disaggregate_outflow_lineage`` with a throwaway identifier counter
    and edge list. See that function for the domain and the guards.
    """
    return disaggregate_outflow_lineage(groups, y, tick_s, IdMinter(1), [])


def disaggregate_outflow_lineage(
    groups: deque[TrafficComponent],
    y: float,
    tick_s: float,
    ids: IdMinter,
    edges: list[RawEdge],
) -> list[TrafficComponent]:
    """Remove ``y`` vehicles from the front of ``groups`` in FIFO order.

    Whole components are popped and keep their identifier, since they move and
    do not split. If ``y`` ends inside a component, a fragment with the
    fraction ``f = remaining / size`` of each of its routes leaves, takes a new
    identifier, and one edge (parent, fragment, ``f``) is appended to ``edges``.
    The remainder keeps the parent identifier and stays at the front with every
    route scaled by ``1 - f``. The edge carries ``g``, the parent's 1-based
    position in the queue at the start of the time step.

    The leaving parts get exit intervals that cover ``[0, tick_s]`` in order,
    each as wide as its share of the total that left.

    Domain: ``y >= 0`` and ``tick_s > 0``. Codomain: a list whose total size is
    ``min(y, occupancy)`` up to ``dust_level(y)``. Guards: the loop stops when
    no more than ``dust_level(y) = 1e-12 * max(1, y)`` remains or the queue is
    empty, and a component counts as whole when its size is within
    ``dust_level(y)`` of what remains, so ``f`` is never computed with a zero
    size. The tolerance is relative because ``remaining -= size`` leaves a
    rounding residue that grows with ``y``, and an absolute one would cut a
    spurious fragment with ``f`` just below 1. The intervals are stamped only
    when the total is positive. Time O(components released + routes).
    """
    exiting: list[TrafficComponent] = []
    remaining = y
    rank = 0
    tol = dust_level(y)
    while remaining > tol:
        if not groups:
            break
        front = groups[0]
        gsize = front.size()
        if gsize <= remaining + tol:
            g = groups.popleft()
            remaining -= gsize
            rank += 1
            exiting.append(g)
        else:
            f = remaining / gsize
            parent_id = front.id
            exited = [Cohort(c.route, c.size * f) for c in front.cohorts]
            for c in front.cohorts:
                c.size *= 1.0 - f
            fragment_id = ids.mint()
            moved_mass = left_fold_sum(c.size for c in exited)
            edges.append(RawEdge(parent_id, fragment_id, f, gsize, moved_mass, None, rank + 1))
            exiting.append(TrafficComponent(fragment_id, 0.0, 0.0, exited))
            remaining = 0.0
    total = left_fold_sum(g.size() for g in exiting)
    if total > 0.0:
        acc = 0.0
        for g in exiting:
            s = g.size()
            g.entry_start_s = acc / total * tick_s
            acc += s
            g.entry_end_s = acc / total * tick_s
    if _debug.DEBUG:
        exited_mass = left_fold_sum(g.size() for g in exiting)
        left = left_fold_sum(g.size() for g in groups)
        _debug.check(
            abs(exited_mass - nan_ignoring_min(y, exited_mass + left)) < 1e-6,
            f"calc.verify: disaggregate_outflow exited {exited_mass} != requested min(y={y}, avail)",
        )
    return exiting


def prune_front(groups: deque[TrafficComponent], y: float) -> list[tuple[int, float]]:
    """Remove dust from the front component after a release of ``y`` and pop it if it is dust.

    Only the front component is changed in place by a release, so only it can
    hold such dust. The front is popped whole when its size is at most
    ``dust_level(y)``, the tolerance of the release. Otherwise its cohorts at
    or below ``DUST`` are dropped, and it is popped if none is left. Returns
    ``[(id, mass)]`` for a popped component, where the mass is its size before
    any cohort was dropped, and an empty list otherwise. Time O(routes).
    """
    if groups:
        front = groups[0]
        mass = front.size()
        if mass > dust_level(y):
            front.cohorts = [c for c in front.cohorts if c.size > DUST]
        if mass <= dust_level(y) or not front.cohorts:
            g = groups.popleft()
            return [(g.id, mass)]
    return []


@dataclass
class RemoveStage:
    """What one cell's release produced in one time step.

    ``exiting`` holds the leaving parts in order and ``edges`` the split of the
    boundary component, if any. ``tick_boundary_delta`` is the change in the
    number of components caused by that split, which is 0 or 1, and
    ``prune_delta`` and ``pruned`` describe the dust component removed after it.
    """

    exiting: list[TrafficComponent] = field(default_factory=list)
    edges: list[RawEdge] = field(default_factory=list)
    tick_boundary_delta: int = 0
    prune_delta: int = 0
    pruned: list[tuple[int, float]] = field(default_factory=list)


def remove_for_cell(cell: deque[TrafficComponent], y: float, tick_s: float, ids: IdMinter) -> RemoveStage:
    """Release ``y`` vehicles from the front of one cell, then prune its front.

    The whole components that leave are counted as moves and not as growth, so
    only the fragment, when there is one, adds to ``tick_boundary_delta``. The
    prune runs after the release and can remove at most one component. Time
    O(components released + routes).
    """
    len_pre = len(cell)
    edges: list[RawEdge] = []
    exiting = disaggregate_outflow_lineage(cell, y, tick_s, ids, edges)
    len_mid = len(cell)
    tick_boundary_delta = len(exiting) - (len_pre - len_mid)
    pruned = prune_front(cell, y)
    prune_delta = len(cell) - len_mid
    return RemoveStage(exiting, edges, tick_boundary_delta, prune_delta, pruned)
