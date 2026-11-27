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
