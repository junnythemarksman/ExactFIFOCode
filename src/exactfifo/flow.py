"""Sending, receiving and flow functions of the cell transmission model.

These are the aggregate per-cell equations of Daganzo (1994, 1995). All
quantities are vehicle counts per tick, at least 0.
"""
from __future__ import annotations

from exactfifo._numerics import nan_ignoring_max, nan_ignoring_min


def sending(occupancy: float, q: float) -> float:
    """Sending flow of a cell, ``min(occupancy, q)``.

    Domain: ``occupancy >= 0`` and ``q > 0`` or ``inf``. Codomain:
    ``[0, occupancy]``. A NaN operand is ignored. Time O(1).
    """
    return nan_ignoring_min(occupancy, q)


def receiving(occupancy: float, q: float, n_max: float) -> float:
    """Receiving flow of a cell, ``min(q, max(n_max - occupancy, 0))``.

    Free space is clamped at 0, so a cell that is over full by rounding error
    reports no space instead of negative space. Domain:
    ``0 <= occupancy <= n_max`` with ``n_max`` possibly ``inf``. Codomain:
    ``[0, inf]``. With ``occupancy`` and ``n_max`` both ``inf`` the free space is
    NaN, the clamp returns 0, and the result is 0. Time O(1).
    """
    return nan_ignoring_min(q, nan_ignoring_max(n_max - occupancy, 0.0))


def flow_1to1(send_up: float, recv_down: float) -> float:
    """Flow across a one-to-one connection, ``min(send_up, recv_down)``. Time O(1)."""
    return nan_ignoring_min(send_up, recv_down)
