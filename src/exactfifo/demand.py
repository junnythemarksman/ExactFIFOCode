"""Time-varying origin-destination demand."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from exactfifo._numerics import left_fold_sum


def _check_amounts(origin: int, dest: int, per_period: list[float]) -> None:
    """Raise ``ValueError`` unless every amount is finite and at least 0. Time O(periods)."""
    for k, v in enumerate(per_period):
        if not (math.isfinite(v) and v >= 0.0):
            raise ValueError(
                f"demand {origin}->{dest} period {k} must be finite and at least 0, got {v!r}"
            )


@dataclass
class OdDemand:
    """Demand of one origin-destination pair.

    ``per_period[k]`` is the number of vehicles that leave the origin in clock
    period ``k``. Every entry must be finite and at least 0, or construction
    raises ``ValueError``.
    """

    origin: int
    dest: int
    per_period: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        _check_amounts(self.origin, self.dest, self.per_period)


@dataclass
class DemandProfile:
    """A list of demand entries.

    Construction checks the amounts of every entry again, so an entry whose
    list was changed after it was built is still rejected.
    """

    entries: list[OdDemand] = field(default_factory=list)

    def __post_init__(self) -> None:
        for e in self.entries:
            _check_amounts(e.origin, e.dest, e.per_period)

    def num_periods(self) -> int:
        """Length of the longest per-period profile, or 0 without entries."""
        return max((len(e.per_period) for e in self.entries), default=0)

    def total(self) -> float:
        """Total vehicles over all pairs and periods.

        Domain: per-period values at least 0. Codomain: ``[0, inf)``, with
        ``-0.0`` for an empty profile. The sum runs pair by pair and period by
        period from left to right. Time O(total periods).
        """
        return left_fold_sum(v for e in self.entries for v in e.per_period)
