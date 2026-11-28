"""The pair score D, the share of a route pair's vehicle pairs whose order inverts.

Two vehicles on different routes that share a road segment should leave it in
the order in which they entered it (Bar-Gera and Carey, 2017, Definitions 2
and 3). The pair score samples each route's traffic at every ``dv`` vehicles,
reads the time at which each sample enters and leaves the segment from the
cumulative curves, and counts the pairs of samples whose entry order and exit
order disagree. Dividing the counted area by the product of the two route
volumes gives a share in [0, 1]. A route pair takes the largest share over
its shared segments, and the network value is the largest share over route
pairs. The measure reads only ``CommodityCurves``.

This module ports ``fifo_order_deviation`` of the reference implementation
line by line, and the run command reports its network maximum as
``network_pair_score_d``. The pair count Q of ``pair_count.py`` measures the
same violations without sampling or interpolation.
"""
from __future__ import annotations

import bisect
import logging
from dataclasses import dataclass, field

from exactfifo._numerics import left_fold_sum, nan_ignoring_max, nan_ignoring_min
from exactfifo.metrics.pair_count import shared_segments

_perf = logging.getLogger("perf.fifo")

# Volume below which an arrival time is read as 0, and slack of the search for
# the first tick that reaches a volume, both as in the reference implementation.
_V_EPS = 1e-9
# Two arrival times closer than this are tied, so the pair is not inverted.
_T_EPS = 1e-9


def arrival_time(cum: list[float], v: float, tick_s: float) -> float:
    """Return the time in seconds at which the cumulative curve ``cum`` first reaches ``v``.

    The curve is sampled once per tick and read by linear interpolation
    between samples (the arrival-time function T of Eq. 2 of the paper).
    Domain: ``cum`` non-empty and non-decreasing, ``v`` in [0, cum[-1]],
    ``tick_s > 0``. Codomain: [0, (len(cum) - 1) * tick_s]. A ``v`` at or
    below 1e-9 gives 0, and a ``v`` above the curve gives the last tick time.
    The fraction is clamped to 1, because the 1e-9 search slack can leave ``v``
    just above ``cum[t]``, and on a near-flat step the raw ratio would reach
    far past the step. Time O(log T) by binary search, which finds the same
    index as a linear scan on a non-decreasing curve.
    """
    if v <= _V_EPS:
        return 0.0
    t = bisect.bisect_left(cum, v - _V_EPS)
    if t >= len(cum):
        return max(len(cum) - 1, 0) * tick_s
    if t == 0:
        return 0.0
    lo, hi = cum[t - 1], cum[t]
    frac = min((v - lo) / (hi - lo), 1.0) if hi > lo + 1e-12 else 0.0
    return (t - 1.0 + frac) * tick_s


def _sgn(a: float, b: float) -> int:
    """Order of two times: 0 when within 1e-9, -1 when ``a`` is earlier, 1 when later."""
    if abs(a - b) < _T_EPS:
        return 0
    return -1 if a < b else 1


def _samples(cin: list[float], cout: list[float], g: float, dv: float, tick_s: float) -> list[tuple[float, float]]:
    """Entry and exit times of the samples at dv, 2 dv, ... up to ``g`` plus 1e-9."""
    out = []
    k = 1
    while True:
        v = dv * float(k)
        if v > g + _V_EPS:
            break
        out.append((arrival_time(cin, v, tick_s), arrival_time(cout, v, tick_s)))
        k += 1
    return out


def _inverted_pairs_naive(r1: list[tuple[float, float]], r2: list[tuple[float, float]]) -> int:
    """Count the inverted sample pairs by the double loop of the reference implementation.

    Time O(|r1| * |r2|).
    """
    n = 0
    for t1_in, t1_out in r1:
        for t2_in, t2_out in r2:
            if _sgn(t1_in, t2_in) * _sgn(t1_out, t2_out) < 0:
                n += 1
    return n


def _is_sorted(xs: list[float]) -> bool:
    return all(xs[k] <= xs[k + 1] for k in range(len(xs) - 1))


def _inverted_pairs(r1: list[tuple[float, float]], r2: list[tuple[float, float]]) -> int:
    """Count the sample pairs that ``_inverted_pairs_naive`` counts, in O(|r1| + |r2|).

    With ``x = a - b`` as the code computes it, ``_sgn(a, b)`` is 1 when
    ``x >= 1e-9``, -1 when ``x <= -1e-9`` and 0 otherwise. A route's samples
    are at increasing volumes, so on a non-decreasing curve their entry times
    and exit times never decrease. Float subtraction is monotone, so for one
    sample of route 1 the samples of route 2 with sign 1 form a prefix of the
    list and those with sign -1 form a suffix, at entry and at exit alike.
    The pairs that are later at entry and earlier at exit are then a prefix
    length minus a suffix start, and the same holds for the opposite case.
    Each bound moves only forward as the sample of route 1 moves forward, so
    four pointers sweep both lists once. Every bound is decided by the same
    expression as in ``_sgn``, so the count equals the double loop's. When
    the times of either route decrease, which a curve that is not
    non-decreasing can cause, the double loop runs instead.
    """
    a_in = [t for t, _ in r1]
    a_out = [t for _, t in r1]
    b_in = [t for t, _ in r2]
    b_out = [t for _, t in r2]
    if not all(_is_sorted(xs) for xs in (a_in, a_out, b_in, b_out)):
        return _inverted_pairs_naive(r1, r2)
    n2 = len(r2)
    # enter_before: route 2 enters earlier (sign 1), a prefix.
    # leave_after_from: first sample of route 2 that leaves later (sign -1).
    # enter_after_from: first sample of route 2 that enters later (sign -1).
    # leave_before: route 2 leaves earlier (sign 1), a prefix.
    enter_before = leave_after_from = enter_after_from = leave_before = 0
    total = 0
    for t_in, t_out in r1:
        while enter_before < n2 and t_in - b_in[enter_before] >= _T_EPS:
            enter_before += 1
        while leave_after_from < n2 and not (t_out - b_out[leave_after_from] <= -_T_EPS):
            leave_after_from += 1
        while enter_after_from < n2 and not (t_in - b_in[enter_after_from] <= -_T_EPS):
            enter_after_from += 1
        while leave_before < n2 and t_out - b_out[leave_before] >= _T_EPS:
            leave_before += 1
        total += max(enter_before - leave_after_from, 0) + max(leave_before - enter_after_from, 0)
    return total


def _repeated_sum(step: float, count: int) -> float:
    """The sum 0.0 + step + step + ... with ``count`` terms, rounded after each term as a loop would.

    When every partial sum ``k * step`` is exactly representable, which holds
    when ``count`` times the odd numerator of ``step`` is below 2**53, the
    product ``count * step`` is exact and equals the loop's sum. Otherwise the
    loop runs. Time O(1) in the first case and O(count) in the second.
    """
    numerator, _ = step.as_integer_ratio()
    if count * abs(numerator) < 2**53:
        return count * step
    acc = 0.0
    for _ in range(count):
        acc += step
    return acc


def overtaking_fraction(
    cum_r1_in: list[float],
    cum_r1_out: list[float],
    cum_r2_in: list[float],
    cum_r2_out: list[float],
    dv: float,
    tick_s: float,
) -> float:
    """Share of the sample pairs of two routes whose order inverts over one segment.

    Each route's volume is sampled at dv, 2 dv, ..., g. A pair of samples is
    inverted when its entry order and its exit order are both strict and
    disagree. Ties within 1e-9 s are not inversions. Every inverted pair adds
    dv * dv, and the sum is divided by g_1 * g_2. Domain: curves as in
    ``arrival_time``, ``dv > 0``, ``tick_s > 0``. Codomain: [0, 1] up to the
    sampling, and 0 when either route has no volume. The reference
    implementation counts the pairs by a double loop in O((g_1 / dv) *
    (g_2 / dv)). ``_inverted_pairs`` gives the same count in
    O(g_1 / dv + g_2 / dv), and ``_repeated_sum`` gives the same bits
    as the loop's running sum.
    """
    g1 = cum_r1_in[-1] if cum_r1_in else 0.0
    g2 = cum_r2_in[-1] if cum_r2_in else 0.0
    if g1 <= 0.0 or g2 <= 0.0:
        return 0.0
    r1 = _samples(cum_r1_in, cum_r1_out, g1, dv, tick_s)
    r2 = _samples(cum_r2_in, cum_r2_out, g2, dv, tick_s)
    inv_area = _repeated_sum(dv * dv, _inverted_pairs(r1, r2))
    return inv_area / (g1 * g2)


@dataclass
class PairDeviation:
    """One route pair's largest overtaking fraction and its shared volume (the weight)."""

    ovt: float
    shared_volume: float


@dataclass
class OrderDeviation:
    """Network values of the pair score D.

    ``network_max`` and ``network_mean`` lie in [0, 1], the mean weighted by
    shared volume. ``fifo_ok`` is ``network_max <= tolerance``.
    """

    per_pair: dict[tuple[int, int], PairDeviation] = field(default_factory=dict)
    network_max: float = 0.0
    network_mean: float = 0.0
    fifo_ok: bool = True


def fifo_order_deviation(curves, routes, dv: float, tick_s: float, tolerance: float) -> OrderDeviation:
    """Compute the pair score D over ``curves`` for ``routes``.

    For each unordered pair of routes that share a link, the overtaking
    fraction is evaluated on each maximal shared segment, with the entry
    curves read at the segment's first link and the exit curves at its last
    link. Segments whose curves are not all recorded are skipped. The pair
    takes the largest fraction and the sum over its segments of the smaller
    route volume as its weight, and a pair with no weight is left out.
    Domain: ``dv > 0``, ``tick_s > 0``, ``tolerance >= 0``. Codomain:
    ``network_max`` and ``network_mean`` in [0, 1]. Guards: curves that carry
    only link totals raise ``ValueError``, since a zero from them would read as
    a clean run. Sums run over route pairs in ascending order, so the result
    does not depend on set order. Time O(pairs * segments * (g / dv)^2).
    """
    if not curves.up and curves.total_up:
        raise ValueError(
            "CommodityCurves carries per-link totals but no per-route curves, so no "
            "route order can be read; this is the totals-only light mode, which these "
            "measures cannot be computed from"
        )
    link_routes: dict[int, list[int]] = {}
    for ri, r in enumerate(routes):
        for a in r.links:
            here = link_routes.setdefault(a, [])
            # Once per route, so a route that visits a link twice is not paired with itself.
            if not here or here[-1] != ri:
                here.append(ri)
    pairs: set[tuple[int, int]] = set()
    for here in link_routes.values():
        for x in range(len(here)):
            for y in range(x + 1, len(here)):
                a, b = here[x], here[y]
                pairs.add((min(a, b), max(a, b)))

    per_pair: dict[tuple[int, int], PairDeviation] = {}
    for r1, r2 in sorted(pairs):
        pair_ovt = 0.0
        pair_vol = 0.0
        for a_in, a_out in shared_segments(routes[r1], routes[r2]):
            u1 = curves.up.get((a_in, r1))
            d1 = curves.down.get((a_out, r1))
            u2 = curves.up.get((a_in, r2))
            d2 = curves.down.get((a_out, r2))
            if u1 is None or d1 is None or u2 is None or d2 is None:
                continue
            pair_ovt = nan_ignoring_max(pair_ovt, overtaking_fraction(u1, d1, u2, d2, dv, tick_s))
            pair_vol += nan_ignoring_min(u1[-1] if u1 else 0.0, u2[-1] if u2 else 0.0)
        if pair_vol > 0.0:
            per_pair[(r1, r2)] = PairDeviation(pair_ovt, pair_vol)

    ids = sorted(per_pair)
    network_max = 0.0
    for k in ids:
        network_max = nan_ignoring_max(network_max, per_pair[k].ovt)
    wtot = left_fold_sum(per_pair[k].shared_volume for k in ids)
    network_mean = (
        left_fold_sum(per_pair[k].ovt * per_pair[k].shared_volume for k in ids) / wtot if wtot > 0.0 else 0.0
    )
    _perf.debug("fifo_order_deviation pair count pairs=%d", len(pairs))
    return OrderDeviation(per_pair, network_max, network_mean, network_max <= tolerance)
