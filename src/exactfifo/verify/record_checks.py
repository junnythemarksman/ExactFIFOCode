"""Checks that the exact engine's solution record satisfies FIFO by traffic component order.

Bar-Gera and Carey (2017) define FIFO through the order of traffic
components. Every component that enters a link must leave it in the same
order, and a component split by a cell boundary or a node keeps the route mix
of the component it came from. The exact engine claims these properties. The
checks below read its solution record after the run and test them instead of
assuming them. They run no simulation.

``verify_record`` runs six checks. The first is that the record forms a
forest in which every route of a component comes from exactly one parent. The
second is that each split takes the same fraction of every route (eq. 13b).
The third is that each ended component's mass is accounted for. The fourth is
that no component overtakes another on a link (eq. 13a). The fifth is the
release rule of the priority matching, under which only the last component
released from a cell in a time step may stay partly behind. The sixth, run
only when chunk curves are given, compares the record against an independent
recording of the same run.

The report has the same shape as the solution checks. ``Failure.cell``
carries a component id for the first three checks, the position in the
link's exit sequence for the order check, the cell id for the priority check
and the link id for the cross-check.

The reference implementation keeps several lookups in hash maps. Wherever
their iteration order reaches a result, this port iterates in first-insertion
order. That order changes only the order of failure messages, never whether a
check passes, because no floating-point sum is taken over a hash-map order.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from exactfifo import _debug
from exactfifo._numerics import nan_ignoring_max, left_fold_sum
from exactfifo.chunks import ChunkCurves
from exactfifo.exact.record import GroupRecord, SolutionRecord, SplitCause, SplitEdge
from exactfifo.verify.solution_checks import CheckResult, fmt

# Default numeric slack of the proportionality, tiling and priority checks.
TOL_DEFAULT = 1e-9

# Floor on the slack of the chunk cross-check.
CROSSCHECK_TOL_FLOOR = 1e-9


@dataclass
class RecordReport:
    """All record check results of one run. ``overall`` is true when every check passed."""

    overall: bool
    checks: list[CheckResult]

    def check(self, name: str) -> CheckResult:
        """The result of the check called ``name``. Raises ``KeyError`` when absent."""
        for c in self.checks:
            if c.name == name:
                return c
        raise KeyError(name)


def verify_record(
    run: SolutionRecord, curves: ChunkCurves | None = None, tol: float = TOL_DEFAULT
) -> RecordReport:
    """Run every record check on one solution record.

    The checks are ``forest_wellformed``, ``split_proportional``,
    ``tiling_conserved``, ``order_preserved``, ``phi_priority`` and, when
    ``curves`` is given, ``chunk_crosscheck``. Pass ``curves=None`` when no
    independent chunk recording of the run exists. ``tol`` is the numeric
    slack. ``overall`` is the logical AND of the checks run.
    """
    checks = [
        forest_wellformed(run),
        split_proportional(run, tol),
        tiling_conserved(run, tol),
        order_preserved(run),
        phi_priority(run, tol),
    ]
    if curves is not None:
        checks.append(chunk_crosscheck(run, curves, tol))
    overall = all(c.passed for c in checks)
    if _debug.DEBUG:
        _debug.calc_verify.debug(
            "verify_record overall=%s failed=%s",
            overall,
            [c.name for c in checks if not c.passed],
        )
    return RecordReport(overall, checks)


def _cause_name(cause: SplitCause) -> str:
    """The cause as the reference implementation prints it, for example ``TickBoundary``."""
    return "".join(w.capitalize() for w in cause.name.split("_"))


def _creation_mass(g: GroupRecord) -> float:
    """Total mass of a component at creation, the sum of its route amounts. Domain ``[0, inf)``."""
    return left_fold_sum(m for _, m in g.per_route)


def forest_wellformed(run: SolutionRecord) -> CheckResult:
    """Check that the record forms a forest in which every route has one source.

    Every traffic component either enters from demand or is cut from earlier
    components, and each of its routes must come from exactly one parent.
    Otherwise the ancestor of a vehicle, and with it the order the vehicle
    inherits, is not defined. The check fails when an edge names an unknown
    component, when a child is created before its parent, when a component not
    injected from demand has no parent, when one of a child's routes is
    carried by no parent or by two or more parents, or when the parent edges
    form a cycle, so that a component is its own ancestor. Without a cycle
    every component reaches a root by climbing parent edges. Each component on
    a cycle, or on a path between two cycles, is reported once. It is exact and needs no tolerance.
    Time O(components + edges x routes per component).
    """
    r = CheckResult("forest_wellformed")
    groups = {g.id: g for g in run.groups}

    for e in run.edges:
        parent = groups.get(e.parent)
        child = groups.get(e.child)
        if parent is None:
            r.fail(e.parent, e.tick, f"edge references unknown parent group {e.parent}")
        if child is None:
            r.fail(e.child, e.tick, f"edge references unknown child group {e.child}")
        if parent is not None and child is not None and child.tick < parent.tick:
            r.fail(
                child.id,
                e.tick,
                f"child {child.id} tick {child.tick} < parent {parent.id} tick {parent.tick}",
            )

    incoming_by_child: dict[int, list[int]] = {}
    for e in run.edges:
        incoming_by_child.setdefault(e.child, []).append(e.parent)

    for g in run.groups:
        if g.cause == SplitCause.INJECTION:
            continue
        if g.id not in incoming_by_child:
            r.fail(
                g.id,
                g.tick,
                f"non-Injection group {g.id} (cause {_cause_name(g.cause)}) has no incoming edge",
            )
    for child_id, parent_ids in incoming_by_child.items():
        child = groups.get(child_id)
        if child is None:
            continue  # already reported above
        for route, _mass in child.per_route:
            carriers = 0
            for pid in parent_ids:
                p = groups.get(pid)
                if p is not None and any(pr == route for pr, _ in p.per_route):
                    carriers += 1
            if carriers == 0:
                r.fail(
                    child_id,
                    child.tick,
                    f"child {child_id} route {route} receivable from no parent",
                )
            elif carriers >= 2:
                r.fail(
                    child_id,
                    child.tick,
                    f"child {child_id} route {route} receivable from {carriers} parents"
                    " (ambiguous ancestor)",
                )
    for gid in _components_on_cycles(run, groups):
        r.fail(gid, groups[gid].tick, f"group {gid} is its own ancestor (cycle in the parent edges)")
    return r


def _components_on_cycles(run: SolutionRecord, groups: dict[int, GroupRecord]) -> list[int]:
    """Ids of the components that lie on a cycle of parent edges, or between two cycles, ascending.

    Kahn's algorithm removes every component whose parents are all removed,
    starting from the components with no parent, and then the same from the
    other end, removing every component whose children are all removed. What
    survives both passes reaches a cycle both upward and downward. An empty
    result means the edges between known components are acyclic, so every
    component reaches a root by climbing parent edges. Edges that name an
    unknown component are ignored here, because the caller reports them.
    Time O(components + edges).
    """
    parents: dict[int, list[int]] = {gid: [] for gid in groups}
    children: dict[int, list[int]] = {gid: [] for gid in groups}
    for e in run.edges:
        if e.parent in groups and e.child in groups:
            parents[e.child].append(e.parent)
            children[e.parent].append(e.child)
    alive = set(groups)
    for up, down in ((parents, children), (children, parents)):
        pending = {gid: sum(1 for p in up[gid] if p in alive) for gid in alive}
        ready = [gid for gid, n in pending.items() if n == 0]
        while ready:
            u = ready.pop()
            alive.discard(u)
            for v in down[u]:
                if v in pending:
                    pending[v] -= 1
                    if pending[v] == 0:
                        ready.append(v)
    return sorted(alive)


def split_proportional(run: SolutionRecord, tol: float) -> CheckResult:
    """Check that every split takes the same fraction of each route (eq. 13b).

    Under FIFO a cut through a traffic component takes the same fraction
    ``phi`` of every route in it, so the component's route mix never changes.
    For each edge and each route the child shares with the parent, the child's
    amount must equal ``phi * parent_mass * share``. Here ``parent_mass`` is the
    parent's mass at the split as recorded on the edge, and ``share`` is the
    route's share of the parent's mass at creation. All children cut by one
    event share that base. A route the parent does not carry belongs to another
    parent and is not checked against this edge. A parent of zero mass is
    skipped. The tolerance is relative with a floor,
    ``tol * max(parent_mass * share, 1)``.

    The cut must also keep every route of the parent. A diverge sends each
    route to its own exit cell, so one cut can give several children that
    each carry only some routes. These children share the parent, the time
    step, the cause, the cell, the priority, ``phi`` and ``parent_mass``, and
    together they form one cut event. Each route of the parent that no child
    of the event carries counts as a child amount of 0, which fails unless
    ``phi * parent_mass * share`` is itself within the tolerance, as a route
    pruned to dust is.

    The check relies on ``forest_wellformed`` for the single source of each
    route and on ``tiling_conserved`` to audit the recorded ``parent_mass``.
    Time O(edges x routes per component).
    """
    r = CheckResult("split_proportional")
    groups = {g.id: g for g in run.groups}
    shares: dict[int, tuple[float, dict[int, float]]] = {}
    # Routes carried by the children of each cut event, keyed as described above.
    carried: dict[tuple, set[int]] = {}
    for e in run.edges:
        child = groups.get(e.child)
        if child is not None:
            carried.setdefault(_cut_event(e), set()).update(rt for rt, _ in child.per_route)

    for e in run.edges:
        child = groups.get(e.child)
        if child is None:
            continue  # reported by forest_wellformed
        parent = groups.get(e.parent)
        if parent is None:
            continue  # reported by forest_wellformed
        entry = shares.get(e.parent)
        if entry is None:
            total = left_fold_sum(m for _, m in parent.per_route)
            s = {rt: m / total for rt, m in parent.per_route} if total > 0.0 else {}
            entry = (total, s)
            shares[e.parent] = entry
        p_total, p_shares = entry
        if not math.isfinite(p_total):
            r.fail(e.child, e.tick, f"parent {e.parent} creation mass {fmt(p_total)} is not finite")
            continue
        if p_total <= 0.0:
            continue  # a parent of zero mass has nothing to split

        for route, d_child in child.per_route:
            share = p_shares.get(route)
            if share is None:
                continue  # carried by another parent
            route_base = e.parent_mass * share
            expected = e.phi * route_base
            allowed = tol * nan_ignoring_max(route_base, 1.0)
            if not (abs(d_child - expected) <= allowed):
                r.fail(
                    e.child,
                    e.tick,
                    f"child {e.child} route {route} mass {fmt(d_child)} != phi {fmt(e.phi)}"
                    f" * base {fmt(route_base)} (parent {e.parent} mass-at-split"
                    f" {fmt(e.parent_mass)} share {fmt(share)}; expected {fmt(expected)})",
                )
        in_event = carried[_cut_event(e)]
        for route, share in p_shares.items():
            if route in in_event:
                continue
            route_base = e.parent_mass * share
            expected = e.phi * route_base
            if not (abs(expected) <= tol * nan_ignoring_max(route_base, 1.0)):
                r.fail(
                    e.child,
                    e.tick,
                    f"cut of parent {e.parent} drops route {route}: no child carries it, expected"
                    f" {fmt(expected)} (phi {fmt(e.phi)} * base {fmt(route_base)})",
                )
    return r


def _cut_event(e: SplitEdge) -> tuple:
    """The key that groups the edges of one cut of one parent, for ``split_proportional``."""
    return (e.parent, e.tick, e.cause, e.cell, e.g, e.phi, e.parent_mass)


def _consumed_by_children(
    run: SolutionRecord, groups: dict[int, GroupRecord]
) -> dict[int, float]:
    """Mass each parent passed to its children, keyed by parent id.

    For each edge it adds the child's amounts on the routes the parent also
    carries, in edge order. Time O(edges x routes per component).
    """
    consumed: dict[int, float] = {}
    for e in run.edges:
        child = groups.get(e.child)
        parent = groups.get(e.parent)
        if child is None or parent is None:
            continue
        attributed = left_fold_sum(
            m for route, m in child.per_route if any(pr == route for pr, _ in parent.per_route)
        )
        consumed[e.parent] = consumed.get(e.parent, 0.0) + attributed
    return consumed


def tiling_conserved(run: SolutionRecord, tol: float) -> CheckResult:
    """Check that every ended component's mass is fully accounted for.

    A traffic component's mass at creation must equal the mass it passed to
    its children plus the mass it had when it ended (left the network, or was
    pruned or dropped). Any remainder is mass the record lost or invented.
    Components with no end record are still in the network when the run stops
    and may hold mass, so they are not checked here (see
    ``live_residual_mass``). The tolerance is relative with a floor,
    ``tol * max(mass, 1)``. The check relies on ``forest_wellformed`` for the
    single source of each route. Time O(components + edges).
    """
    r = CheckResult("tiling_conserved")
    groups = {g.id: g for g in run.groups}
    consumed = _consumed_by_children(run, groups)
    terminal_by_id = {t.id: (t.mass, t.tick) for t in run.terminals}

    for g in run.groups:
        term = terminal_by_id.get(g.id)
        if term is None:
            continue  # still in the network at the end
        t_mass, t_tick = term
        mass = _creation_mass(g)
        cons = consumed.get(g.id, 0.0)
        residual = mass - cons - t_mass
        allowed = tol * nan_ignoring_max(mass, 1.0)
        if not (abs(residual) <= allowed):
            r.fail(
                g.id,
                t_tick,
                f"group {g.id} creation mass {fmt(mass)} != consumed {fmt(cons)} + terminal"
                f" {fmt(t_mass)} (residual {fmt(residual)})",
            )
    return r


def live_residual_mass(run: SolutionRecord) -> float:
    """Mass still held by traffic components that have no end record.

    This is the mass ``tiling_conserved`` leaves unchecked because it is still
    in the network when the run stops. A component that passed more mass to its
    children than it had contributes zero. Integration tests compare the result
    with the injected minus the exited mass. Domain ``[0, total injected]``.
    Time O(components + edges).
    """
    groups = {g.id: g for g in run.groups}
    consumed = _consumed_by_children(run, groups)
    terminal_ids = {t.id for t in run.terminals}
    return left_fold_sum(
        nan_ignoring_max(_creation_mass(g) - consumed.get(g.id, 0.0), 0.0)
        for g in run.groups
        if g.id not in terminal_ids
    )


def _resolve_min_tail_pos(
    start: int,
    tail_pos: dict[int, int],
    parents_of: dict[int, list[int]],
    cache: dict[int, int | None],
) -> int | None:
    """Earliest entry position on one link of ``start`` or of its nearest recorded ancestors.

    If ``start`` itself entered the link, the result is its first entry
    position. Otherwise it is the smallest result over its parents, found by
    climbing parent edges until reaching components that entered the link.
    ``None`` means no ancestor entered the link, for example a component
    injected partway along it.

    The walk uses an explicit stack of enter and exit frames with three
    colors, so a long chain of parents cannot exhaust the call stack. A
    resolved node is in ``cache``. A node on the current path is in ``gray``,
    and reaching it again is a cycle that contributes nothing. A node reached
    twice through two branches of a parent graph without a cycle resolves once
    on its own frames. Each node's exit frame is pushed before its parents'
    enter frames, so it pops only after all of them have resolved.
    Time O(nodes + edges) of the link's ancestor graph.
    """
    if start in cache:
        return cache[start]
    stack: list[tuple[bool, int]] = [(True, start)]  # (is_enter, node)
    gray: set[int] = set()
    while stack:
        is_enter, u = stack.pop()
        if is_enter:
            if u in cache or u in gray:
                continue  # resolved, or a cycle back to a node on the current path
            pos = tail_pos.get(u)
            if pos is not None:
                cache[u] = pos
                continue
            gray.add(u)
            stack.append((False, u))
            for p in parents_of.get(u, ()):
                if p not in cache:
                    stack.append((True, p))
        else:
            gray.discard(u)
            best: int | None = None
            for p in parents_of.get(u, ()):
                v = cache.get(p)
                if v is not None and (best is None or v < best):
                    best = v
            cache[u] = best
    return cache.get(start)


def order_preserved(run: SolutionRecord) -> CheckResult:
    """Check that no traffic component overtakes another on a link (eq. 13a).

    Under FIFO the components leave a link in the order they entered it. For
    each recorded link the check walks the exit sequence and maps each
    component to the earliest entry position of it or of its nearest ancestors
    that entered the link. These positions must not decrease along the exit
    sequence. Equal positions are allowed, since one entering component can
    leave as several children. Components with no ancestor on the link are
    skipped. The failure's ``cell`` is the position in the exit sequence where
    the order first breaks, and its ``tick`` is 0. The check is exact and needs
    no tolerance. Time O(links x (exits + entries + edges)).
    """
    r = CheckResult("order_preserved")
    parents_of: dict[int, list[int]] = {}
    for e in run.edges:
        parents_of.setdefault(e.child, []).append(e.parent)

    for link in run.links:
        seq = run.per_link.get(link)
        if seq is None or len(seq.head) < 2:
            continue
        tail_pos: dict[int, int] = {}
        for i, (cid, _) in enumerate(seq.tail):
            tail_pos.setdefault(cid, i)  # the first entry wins
        cache: dict[int, int | None] = {}
        last: tuple[int, int] | None = None  # (id, entry position) of the last head kept

        for hi, (hid, _) in enumerate(seq.head):
            pos = _resolve_min_tail_pos(hid, tail_pos, parents_of, cache)
            if pos is None:
                continue  # no ancestor entered this link
            if last is not None:
                prev_id, prev_pos = last
                if pos < prev_pos:
                    r.fail(
                        hi,
                        0,
                        f"link {link} head position {hi}: id {hid} (tail pos {pos}) departs"
                        f" before id {prev_id} (tail pos {prev_pos}), which departed earlier"
                        " in head order",
                    )
            last = (hid, pos)
    return r


def chunk_crosscheck(run: SolutionRecord, curves: ChunkCurves, tol: float) -> CheckResult:
    """Check that the solution record and the chunk curves describe the same crossings.

    The engine records each link crossing twice, once in the solution record
    and once as chunk curves, through separate code. Both drop crossings of
    1e-12 vehicles or less. For every link in both recordings the number of
    entries and of exits must agree, and the mass at each position must agree
    within ``max(tol, 1e-9)``. This guards the recording, not the algorithm.
    The failure's ``cell`` is the link id and its ``tick`` is 0.
    Time O(links x crossings per link).
    """
    r = CheckResult("chunk_crosscheck")
    curve_links = set(curves.links)
    allowed = nan_ignoring_max(tol, CROSSCHECK_TOL_FLOOR)

    for link in run.links:
        if link not in curve_links:
            continue
        seq = run.per_link.get(link)
        rc = curves.per_link.get(link)
        if seq is None or rc is None:
            continue
        for end, ids, chunks in (("tail", seq.tail, rc.tail), ("head", seq.head, rc.head)):
            if len(ids) != len(chunks):
                r.fail(
                    link,
                    0,
                    f"link {link} {end} record entry count {len(ids)} != chunk count"
                    f" {len(chunks)}",
                )
                continue
            for i, ((cid, mass), chunk) in enumerate(zip(ids, chunks)):
                diff = abs(mass - chunk.total)
                if not (diff <= allowed):
                    r.fail(
                        link,
                        0,
                        f"link {link} {end} position {i} id {cid} record mass {fmt(mass)} !="
                        f" chunk total {fmt(chunk.total)} (diff {fmt(diff)})",
                    )
    return r


def _show_optional(v: int | None) -> str:
    """The value as text, or ``none`` when it is absent."""
    return "none" if v is None else str(v)


def phi_priority(run: SolutionRecord, tol: float) -> CheckResult:
    """Check the release rule of the priority matching in each cell and time step.

    In one time step a cell releases its traffic components in priority
    order. Priorities 1 to k - 1 leave whole and only priority k may leave in
    part, so at most one released component stays partly behind. Every edge
    that records a cut at a cell carries its cell and its priority ``g``. Edges
    that carry neither come from re-cutting at a node and are skipped. For each
    (cell, time step) the check requires the following. The cell and ``g`` are
    both present or both absent, and ``g >= 1``. All cuts of one parent carry
    one ``g``. Distinct parents carry distinct ``g``. Every parent except the
    one with the highest ``g`` is fully released, meaning the mass left after
    its last cut, ``parent_mass * (1 - phi)``, is at most
    ``tol * max(parent_mass, 1)``. The condition is on the remaining mass and
    not on ``phi``, because the engine retires dust-sized remainders through its
    1e-12 floors. ``tol`` must be at least 1e-9, the engine's own test for a
    whole exit.

    The record cannot show whether the priorities start at 1 without gaps,
    because components that leave whole are not cut and leave no edge. Their
    order is covered by ``order_preserved``. Failures are reported in
    ascending (cell, time step) order, and the failure's ``cell`` is the cut
    cell. Time O(edges log edges).
    """
    r = CheckResult("phi_priority")
    # (cell, tick) -> parent -> [g, last phi, last parent_mass], in edge order
    buckets: dict[tuple[int, int], dict[int, list]] = {}

    for e in run.edges:
        if e.cell is None and e.g is None:
            continue  # a re-cut at a node, not a cut at a cell
        if e.cell is not None and e.g is not None:
            cell, g = e.cell, e.g
            if g < 1:
                r.fail(cell, e.tick, f"edge {e.parent}->{e.child} carries priority g={g} (ranks are 1-based)")
                continue
            bucket = buckets.setdefault((cell, e.tick), {})
            entry = bucket.get(e.parent)
            if entry is None:
                bucket[e.parent] = [g, e.phi, e.parent_mass]
            else:
                if entry[0] != g:
                    r.fail(
                        cell,
                        e.tick,
                        f"parent {e.parent} cut with two priorities g={entry[0]} and g={g}"
                        " at one cell/tick",
                    )
                entry[1] = e.phi
                entry[2] = e.parent_mass
        else:
            locus = e.cell if e.cell is not None else e.parent
            r.fail(
                locus,
                e.tick,
                f"edge {e.parent}->{e.child} has cell {_show_optional(e.cell)} but g {_show_optional(e.g)}"
                " (must be paired)",
            )

    for cell, tick in sorted(buckets):
        parents = buckets[(cell, tick)]
        by_g: dict[int, int] = {}
        for pid in sorted(parents):
            g = parents[pid][0]
            other = by_g.get(g)
            if other is not None:
                r.fail(cell, tick, f"parents {other} and {pid} both cut at priority g={g} in one cell/tick")
            else:
                by_g[g] = pid
        if not by_g:
            continue
        max_g = max(by_g)
        for g in sorted(by_g):
            if g == max_g:
                continue
            pid = by_g[g]
            _, last_phi, last_pm = parents[pid]
            remaining = last_pm * (1.0 - last_phi)
            if not (remaining <= tol * nan_ignoring_max(last_pm, 1.0)):
                r.fail(
                    cell,
                    tick,
                    f"non-final priority g={g} (parent {pid}) left {fmt(remaining)} veh behind"
                    f" (last phi {fmt(last_phi)}) while g={max_g} was also cut",
                )
    return r
