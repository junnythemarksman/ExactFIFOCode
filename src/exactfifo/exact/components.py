"""Traffic components, the unit of vehicle order in the exact engine.

A traffic component is a slice of vehicles that entered a cell together. It
records the routes of its vehicles (one amount per route) and the interval of
the time step during which it crossed the last cell boundary. The vehicles of a
component are treated as fully mixed, so the component has one route mix that
holds for every part of it. Bar-Gera and Carey (2017) use single-route
cohorts and cohort-bundles. A component mixes routes, so it is only analogous
to their bundles. The engine keeps the components of each cell in a queue
ordered by entry, front first. Vehicles leave a cell only from the front of
its queue, which is what keeps first-in first-out (FIFO) order.

Every new component gets an identifier from an ``IdMinter`` so that the
solution record can follow each one from its creation to its end. A component
that only moves to another cell keeps its identifier. Only a component created
by a split, a merge or an injection takes a new one.
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field

from exactfifo._numerics import DUST

# Numeric traces of the exact engine. Each event carries its numeric fields in
# the record attribute ``fields``. The events are built only when this logger is
# enabled for DEBUG, so they cost one level check when it is off and never
# change a value.
calc_exactfifo = logging.getLogger("calc.exactfifo")


def tracing() -> bool:
    """Whether ``calc.exactfifo`` trace events are wanted. Time O(1)."""
    return calc_exactfifo.isEnabledFor(logging.DEBUG)


def trace(msg: str, **fields: float) -> None:
    """Emit one ``calc.exactfifo`` debug event with numeric ``fields``.

    Callers check ``tracing()`` first so the field values are not computed
    when the logger is off.
    """
    calc_exactfifo.debug(msg, extra={"fields": fields})


class Cohort:
    """The vehicles of one route inside a traffic component.

    ``size`` is in vehicles and is at least 0 up to rounding error.
    """

    __slots__ = ("route", "size")

    def __init__(self, route: int, size: float) -> None:
        self.route = route
        self.size = size

    def __repr__(self) -> str:
        return f"Cohort(route={self.route}, size={self.size!r})"


class TrafficComponent:
    """A traffic component: vehicles that entered a cell together.

    ``id`` is the identifier in the solution record. The value 0 marks a view
    that is not a component of its own (the combined departures of a diverge)
    or a component built outside a run. ``entry_start_s`` and ``entry_end_s``
    bound the part of the time step, in seconds within ``[0, tick_s]``, during
    which the component crossed into the cell, with start at most end.
    ``cohorts`` holds at most one entry per route. Every component the engine
    creates lists its routes in ascending order.
    """

    __slots__ = ("id", "entry_start_s", "entry_end_s", "cohorts")

    def __init__(self, id: int, entry_start_s: float, entry_end_s: float, cohorts: list[Cohort]) -> None:
        self.id = id
        self.entry_start_s = entry_start_s
        self.entry_end_s = entry_end_s
        self.cohorts = cohorts

    def size(self) -> float:
        """Total vehicles of the component.

        The sum is a left fold over the cohorts in list order that starts from
        negative zero, so an empty component has size ``-0.0``. Domain: cohort
        sizes in ``[0, inf)``. Codomain: ``[0, inf)``. Time O(routes).
        """
        acc = -0.0
        for c in self.cohorts:
            acc += c.size
        return acc

    def __repr__(self) -> str:
        return (
            f"TrafficComponent(id={self.id}, entry=({self.entry_start_s!r}, {self.entry_end_s!r}), "
            f"cohorts={self.cohorts!r})"
        )


@dataclass(slots=True)
class RawEdge:
    """One split reported by a split helper before the run attaches a time step and a cause.

    ``child`` took the fraction ``phi`` of ``parent``, whose mass at the split
    event was ``parent_mass``. All children that one event makes from one parent
    share that same base mass (Bar-Gera and Carey, 2017, equation 13b).
    ``moved_mass`` is the mass that actually moved along this edge. It is kept
    for the engine's own checks and is not written to the solution record.
    ``cell`` and ``g`` are set together for a cut of a cell's queue, where ``g``
    is the parent's 1-based position in that queue at the start of the time
    step. Both are ``None`` for a merge window, which cuts no queue.
    """

    parent: int
    child: int
    phi: float
    parent_mass: float
    moved_mass: float
    cell: int | None
    g: int | None


class IdMinter:
    """Hands out component identifiers in increasing order, starting at ``start``.

    A run starts at 1, so 0 is never a real identifier. Time O(1) per call.
    """

    __slots__ = ("next",)

    def __init__(self, start: int = 1) -> None:
        self.next = start

    def mint(self) -> int:
        """Return the next identifier and advance the counter by one."""
        i = self.next
        self.next = i + 1
        return i


@dataclass
class JunctionStage:
    """Everything one junction produced in one time step, held until it is applied.

    The junction is computed first and its effects are applied afterwards in a
    fixed order (records of new components, then split edges, then departures
    from in-cells, then arrivals at out-cells, then the shortened in-cell
    queues), which is the order the solution record lists them in.

    ``created`` holds (id, cell, per-route amounts) of each new component.
    ``head_departures`` holds (id, cell, per-route amounts) of each part that
    left an in-cell. ``pushes`` holds (out-cell, component, per-route amounts,
    inflow credited) of each arrival. ``split_delta`` is the junction's change
    in the number of components and ``in_deques`` the in-cell queues to put
    back.
    """

    created: list[tuple[int, int, list[tuple[int, float]]]] = field(default_factory=list)
    edges: list[RawEdge] = field(default_factory=list)
    head_departures: list[tuple[int, int, list[tuple[int, float]]]] = field(default_factory=list)
    pushes: list[tuple[int, TrafficComponent, list[tuple[int, float]], float]] = field(default_factory=list)
    split_delta: int = 0
    in_deques: list[tuple[int, deque[TrafficComponent]]] = field(default_factory=list)


def per_route_of(g: TrafficComponent) -> list[tuple[int, float]]:
    """The component's vehicles summed by route, in ascending route order.

    Each route's amount is accumulated from 0.0 in cohort order. A component
    holds at most one cohort per route, so this is a sorted copy of its cohorts.
    Time O(routes log routes).
    """
    m: dict[int, float] = {}
    for c in g.cohorts:
        m[c.route] = m.get(c.route, 0.0) + c.size
    return [(r, m[r]) for r in sorted(m)]


def filtered_per_route(g: TrafficComponent) -> list[tuple[int, float]]:
    """The (route, amount) pairs of the cohorts larger than 1e-12, in cohort order.

    Amounts at or below 1e-12 are float noise and are not reported as flow.
    Time O(routes).
    """
    return [(c.route, c.size) for c in g.cohorts if c.size > DUST]
