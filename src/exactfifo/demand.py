"""Time-varying origin-destination demand."""
from __future__ import annotations

from dataclasses import dataclass, field

from exactfifo._numerics import left_fold_sum


@dataclass
class OdDemand:
    """Demand of one origin-destination pair.

    ``per_period[k]`` is the number of vehicles that leave the origin in clock
    period ``k``. Every entry is at least 0.
    """

    origin: int
    dest: int
    per_period: list[float] = field(default_factory=list)


@dataclass
class DemandProfile:
    entries: list[OdDemand] = field(default_factory=list)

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
