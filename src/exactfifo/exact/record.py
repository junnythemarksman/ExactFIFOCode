"""The solution record of the exact engine.

The engine records every traffic component it creates, with its route mix at
creation, and every split of one component into another, with the fraction
taken. For each recorded link it also records the order in which components
enter the link (tail) and leave it (head). The second-stage checks in
``exactfifo.verify.record_checks`` read this record after the run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

from exactfifo._numerics import DUST


class SplitCause(IntEnum):
    """Why a component was created, split or removed.

    The integer values give the same order as the reference implementation.
    """

    INJECTION = 0
    """A new component entered from demand."""
    TICK_BOUNDARY = 1
    """A component was split into the part that left during the step and the rest."""
    PRUNE = 2
    """A front component whose route amounts all fell below tolerance was removed."""
    DROPPED = 3
    """A component below tolerance was dropped after it left its source cell."""
    DEPARTURE = 4
    """Components left the network at a sink."""
    MERGE = 5
    """Components from several entering cells were re-cut at a merge."""
    DIVERGE = 6
    """A component was divided among the exit cells of a diverge."""
    COMBINED = 7
    """Components were shared across rounds at a general intersection."""


@dataclass
class GroupRecord:
    """A component at creation. ``per_route`` is sorted by route, amounts > 0, ``id >= 1``."""

    id: int
    tick: int
    cell: int
    cause: SplitCause
    per_route: list[tuple[int, float]]


@dataclass
class SplitEdge:
    """``child`` took the fraction ``phi`` of ``parent``'s mass ``parent_mass``."""

    parent: int
    child: int
    phi: float
    parent_mass: float
    cause: SplitCause
    tick: int
    cell: int | None
    g: int | None


@dataclass
class Terminal:
    """A component that ended (left the network or was removed) with ``mass``."""

    id: int
    tick: int
    cause: SplitCause
    mass: float


@dataclass
class LinkIdSeq:
    """Component ids with amounts, in the order they entered (tail) and left (head) a link."""

    tail: list[tuple[int, float]] = field(default_factory=list)
    head: list[tuple[int, float]] = field(default_factory=list)


@dataclass
class SolutionRecord:
    """The full record of one run (``LineageRun`` in the reference implementation)."""

    groups: list[GroupRecord] = field(default_factory=list)
    edges: list[SplitEdge] = field(default_factory=list)
    terminals: list[Terminal] = field(default_factory=list)
    links: list[int] = field(default_factory=list)
    per_link: dict[int, LinkIdSeq] = field(default_factory=dict)


# Crossings at or below this mass are float noise and are not recorded.
MIN_CROSSING_TOTAL = DUST


class SolutionRecordBuilder:
    """Collects a ``SolutionRecord`` while the exact engine runs.

    A link's tail sequence records arrivals at its first cell and its head
    sequence records departures from its last cell, in the order of the calls.
    Every other event is appended to its list in call order. Time O(1) per
    event, space O(components + edges).
    """

    def __init__(self, graph, links: list[int]) -> None:
        """Index the first and last cell of every recorded link.

        Domain: ``graph`` provides ``first_cell_of`` and ``last_cell_of``, which
        return ``None`` for an unknown link. Such a link is recorded with empty
        sequences. Time O(links).
        """
        self._first_of: dict[int, int] = {}
        self._last_of: dict[int, int] = {}
        per_link: dict[int, LinkIdSeq] = {}
        for l in links:
            fc = graph.first_cell_of(l)
            if fc is not None:
                self._first_of[fc] = l
            lc = graph.last_cell_of(l)
            if lc is not None:
                self._last_of[lc] = l
            per_link[l] = LinkIdSeq()
        self._run = SolutionRecord(links=list(links), per_link=per_link)

    def on_group_created(
        self, id: int, tick: int, cell: int, cause: SplitCause, per_route: list[tuple[int, float]]
    ) -> None:
        self._run.groups.append(GroupRecord(id, tick, cell, cause, list(per_route)))

    def on_split_edge(
        self,
        parent: int,
        child: int,
        phi: float,
        parent_mass: float,
        cause: SplitCause,
        tick: int,
        cell: int | None,
        g: int | None,
    ) -> None:
        self._run.edges.append(SplitEdge(parent, child, phi, parent_mass, cause, tick, cell, g))

    def on_terminal(self, id: int, tick: int, cause: SplitCause, mass: float) -> None:
        self._run.terminals.append(Terminal(id, tick, cause, mass))

    def on_arrival(self, id: int, cell: int, total: float) -> None:
        """Record an arrival of ``total`` vehicles if ``cell`` starts a recorded link."""
        if total <= MIN_CROSSING_TOTAL:
            return
        l = self._first_of.get(cell)
        if l is not None:
            self._run.per_link[l].tail.append((id, total))

    def on_departure(self, id: int, cell: int, total: float) -> None:
        """Record a departure of ``total`` vehicles if ``cell`` ends a recorded link."""
        if total <= MIN_CROSSING_TOTAL:
            return
        l = self._last_of.get(cell)
        if l is not None:
            self._run.per_link[l].head.append((id, total))

    def finish(self) -> SolutionRecord:
        """Return the record collected so far. Time O(1)."""
        return self._run
