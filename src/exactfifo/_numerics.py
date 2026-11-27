"""Float helpers with fixed IEEE 754 behavior.

The helpers sum by a plain left-to-right fold that starts from ``-0.0``, round
halves away from zero, and take a minimum or maximum that ignores NaN. These
match the conventions of the reference implementation, so results agree with
its stored traces bit for bit. Python's built-in ``sum`` uses compensated
summation since 3.12 and ``round`` rounds halves to even, so neither gives the
same bits. Every numeric module in this package uses these helpers instead.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import TypeVar

T = TypeVar("T")


def left_fold_sum(xs: Iterable[float]) -> float:
    """Sum floats by a plain left fold that starts from negative zero.

    Domain: any iterable of floats. Codomain: a float, with ``-0.0`` for an
    empty iterable. Infinities and NaN propagate under IEEE 754 addition and
    are not guarded. Time O(n), space O(1).
    """
    acc = -0.0
    for x in xs:
        acc += x
    return acc


def round_half_away(x: float) -> float:
    """Round to the nearest integer with halves rounded away from zero.

    Domain: any float. Codomain: an integral float with the sign of ``x``
    (so ``-0.3`` gives ``-0.0``). Infinities and NaN are returned unchanged.
    The subtraction ``x - trunc(x)`` is exact for doubles, so values just below
    one half such as 0.49999999999999994 round down. Time O(1).
    """
    if not math.isfinite(x):
        return x
    t = float(math.trunc(x))
    if abs(x - t) >= 0.5:
        t += math.copysign(1.0, x)
    return math.copysign(t, x)


def nan_ignoring_min(a: float, b: float) -> float:
    """Return the smaller of two floats, ignoring a NaN operand.

    Domain: any two floats. Codomain: ``b`` when ``a`` is NaN, ``a`` when ``b``
    is NaN, otherwise the minimum. Time O(1).
    """
    if a != a:
        return b
    if b != b:
        return a
    return a if a <= b else b


def nan_ignoring_max(a: float, b: float) -> float:
    """Return the larger of two floats, ignoring a NaN operand.

    Domain: any two floats. Codomain: ``b`` when ``a`` is NaN, ``a`` when ``b``
    is NaN, otherwise the maximum. Time O(1).
    """
    if a != a:
        return b
    if b != b:
        return a
    return a if a >= b else b


def dedup_by(v: list[T], same_bucket: Callable[[T, T], bool]) -> None:
    """Remove consecutive duplicates in place, comparing with the last kept element.

    ``same_bucket(current, last_kept)`` returning true drops ``current``.
    Time O(n), space O(n).
    """
    out: list[T] = []
    for cur in v:
        if out and same_bucket(cur, out[-1]):
            continue
        out.append(cur)
    v[:] = out
