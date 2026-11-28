"""Result types shared by every loading model and the step-sink protocol.

A loader maps a cell graph, demand and routes to a stream of per-step cell
states. It hands each step to a sink as soon as it is computed, so the loader
itself never holds the whole history.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class CellState:
    """State of one cell at the end of a step, in vehicles.

    ``inflow`` and ``outflow`` are the flows during the step, and ``occupancy``
    is the content after the step.
    """

    occupancy: float = 0.0
    inflow: float = 0.0
    outflow: float = 0.0


@dataclass
class StepState:
    """``cells`` is indexed by cell id."""

    time: int
    cells: list[CellState]


@dataclass
class LoadSummary:
    num_steps: int
    cumulative_injected: float
    cumulative_exited: float


class StepSink(Protocol):
    def on_step(self, step: StepState) -> None: ...


@dataclass
class CollectingSink:
    """A sink that keeps every step, for tests and small runs."""

    steps: list[StepState] = field(default_factory=list)

    def on_step(self, step: StepState) -> None:
        self.steps.append(step)


@dataclass(frozen=True)
class LoadParams:
    """``num_steps`` must be an ``int`` of at least 0. A ``bool`` is rejected."""

    num_steps: int

    def __post_init__(self) -> None:
        ok = isinstance(self.num_steps, int) and not isinstance(self.num_steps, bool)
        if not ok or self.num_steps < 0:
            raise ValueError(f"num_steps must be an int of at least 0, got {self.num_steps!r}")
