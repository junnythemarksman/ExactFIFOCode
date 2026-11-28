"""The link score: how far a link's route mix at its exit differs from its entry.

Under FIFO on a link, the traffic at cumulative count v of the link's exit is
the traffic that was at count v of its entry, so the route mix at count v must
be the same at both ends (Bar-Gera and Carey, 2017, Definition 4). The link
score samples the counts v = dv, 2 dv, ..., up to the link's volume, reads the
route shares at each end at that count, and averages their total variation
distance, half the sum of absolute share differences, weighted by dv. A score
of 0 means the mixes agree at every sampled count.

The counts are per time step, so a step in which two routes pass the same end
mixes their shares. A link that keeps FIFO can therefore score above 0.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

from exactfifo import _debug
from exactfifo._numerics import nan_ignoring_max, nan_ignoring_min, left_fold_sum
from exactfifo.metrics.pair_count import SHAPE_TOL, _validate

_log = logging.getLogger("calc.verify")

# Slack of ``_cross``. A sampled count at or below it can be read in a step
# whose entry count is 0, so ``dv`` must exceed it.
CROSS_TOL = 1e-9


@dataclass
class LinkDeviation:
    """Link score of one link.

    ``composition_tv`` is the score, in [0, 1]. ``max_tt_spread_s`` is the
    spread (largest minus smallest) of the routes' flow-weighted mean travel
    times on the link, in seconds, and is 0 when fewer than two routes have
    traffic leaving the link. ``volume`` is the link's total traffic in
    vehicles.
    """

    composition_tv: float
    max_tt_spread_s: float
    volume: float


@dataclass
class FifoDeviation:
    """Link scores of every link with traffic, and two network summaries.

    ``network_max`` is the largest link score, 0 when no link has traffic.
    ``network_mean`` is the volume-weighted mean of the link scores, 0 when
    the total volume is 0. Both are NaN when any link score is NaN.
    """

    per_link: dict[int, LinkDeviation] = field(default_factory=dict)
    network_max: float = 0.0
    network_mean: float = 0.0


def _cross(cum: list[float], v: float) -> int:
    """Return the first step whose cumulative count is at least ``v - CROSS_TOL``.

    Domain: ``cum`` non-empty and non-decreasing. Codomain: a step index, or
    the last index when the count never reaches ``v``. Time O(T).
    """
    for t, level in enumerate(cum):
        if level >= v - CROSS_TOL:
            return t
    return len(cum) - 1


def _flow_weighted_mean_tt(up: list[float], down: list[float], clock_tick_s: float) -> float | None:
    """Return one route's mean travel time on a link, weighted by its exit flow.

    For each step with exit flow, the travel time is the gap in steps between
    the exit step and the first entry step whose count reaches the exit
    count, clamped at 0 and converted to seconds. Domain: non-decreasing
    curves and ``clock_tick_s > 0``. Codomain: [0, inf) seconds, or None when
    the route has no exit flow. Time O(T), since the entry pointer never moves
    back.
    """
    s = 0
    weighted_sum = 0.0
    weight_total = 0.0
    prev = 0.0
    for t, level in enumerate(down):
        inc = level - prev
        prev = level
        if inc <= 0.0:
            continue
        while s < len(up) and up[s] < level - 1e-9:
            s += 1
        s_eff = s if s < len(up) else t
        tt = nan_ignoring_max(float(t) - float(s_eff), 0.0) * clock_tick_s
        weighted_sum += tt * inc
        weight_total += inc
    if weight_total > 0.0:
        return weighted_sum / weight_total
    return None


def _network_summary(per_link: dict[int, LinkDeviation]) -> tuple[float, float]:
    """Return (network_max, network_mean) summed in ascending link order.

    A NaN link score makes both values NaN, so the maximum cannot hide a link
    that the mean reports.
    """
    ids = sorted(per_link)
    network_max = 0.0
    for link in ids:
        tv = per_link[link].composition_tv
        if math.isnan(tv):
            network_max = math.nan
            break
        network_max = nan_ignoring_max(network_max, tv)
    total_volume = left_fold_sum(per_link[link].volume for link in ids)
    if total_volume > 0.0:
        weighted = left_fold_sum(per_link[link].composition_tv * per_link[link].volume for link in ids)
        network_mean = weighted / total_volume
    else:
        network_mean = 0.0
    return network_max, network_mean


def _validate_totals(curves) -> None:
    """Refuse link totals that are not the sums of the link's route curves.

    The score reads its shares as route counts over link totals, so totals that
    disagree with the routes give shares that do not sum to 1. For each link
    with a total, every step's total must equal the sum of the link's route
    curves, taken in ascending route order, within ``SHAPE_TOL * max(1, sum)``.
    A link with an exit total also needs an entry total. Raises ``ValueError``.
    Time O(total curve length).
    """
    routes_of: dict[int, list[int]] = {}
    for link, route in sorted(curves.up):
        routes_of.setdefault(link, []).append(route)
    for a in curves.links:
        if a in curves.total_down and a not in curves.total_up:
            raise ValueError(f"link {a} has an exit total and no entry total")
        for what, total, per_route in (
            ("entry", curves.total_up.get(a), curves.up),
            ("exit", curves.total_down.get(a), curves.down),
        ):
            if total is None:
                continue
            routes = [per_route[(a, i)] for i in routes_of.get(a, [])]
            if any(len(c) != len(total) for c in routes):
                raise ValueError(f"link {a}: the {what} total and the route curves cover different numbers of ticks")
            for t, tot in enumerate(total):
                summed = 0.0
                for c in routes:
                    summed += c[t]
                if not (abs(tot - summed) <= SHAPE_TOL * nan_ignoring_max(1.0, abs(summed))):
                    raise ValueError(
                        f"link {a}: the {what} total {tot!r} at tick {t} is not the sum {summed!r}"
                        " of the route curves"
                    )


def fifo_deviation(curves, dv: float, clock_tick_s: float) -> FifoDeviation:
    """Compute the link score of every recorded link with traffic.

    For link a with volume g_a, the score is

        TV_a = (1 / g_a) * sum over k of dv * 0.5 * sum over r of |s_in_r(k dv) - s_out_r(k dv)|,

    for k = 1, 2, ... while k dv <= g_a + 1e-9. The share s_in_r(v) is route
    r's entry count divided by the link's entry count at the first step where
    the link's entry count reaches v, and s_out_r(v) is the same at the exit.
    Dividing by the count at that step rather than by v keeps each share
    vector summing to 1.

    Domain: ``dv > 1e-9`` and ``clock_tick_s > 0``, and ``curves`` is a
    ``CommodityCurves`` with per-route curves. Links with no exit total or
    with g_a <= 0 are skipped. Codomain: scores in [0, 1]. Guards: a ``dv``
    that is not finite or not above the crossing slack 1e-9 raises
    ``ValueError``, since a smaller count can be read in a step with no entry
    and would divide by 0. A ``clock_tick_s`` that is not positive and finite
    raises ``ValueError``, and so do curves carrying only link totals, since a
    zero from them would read as a clean run. The route curves must pass the
    pair count's input checks (finite, nondecreasing, equal lengths, no exit
    before entry), and every link total must equal the sum of its route
    curves within ``SHAPE_TOL``, otherwise ``ValueError``. A link whose volume
    is below ``dv`` samples no count and scores 0, which is logged as a
    warning on ``calc.verify``. Time O(links * (g_a / dv) * (T + n_routes))
    for the scores and O(links * n_routes * T) for the travel-time spread.
    """
    if not (dv > CROSS_TOL and math.isfinite(dv)):
        raise ValueError(f"dv must be finite and above the crossing slack {CROSS_TOL}, got {dv!r}")
    if not (clock_tick_s > 0.0 and math.isfinite(clock_tick_s)):
        raise ValueError(f"clock_tick_s must be positive and finite, got {clock_tick_s!r}")
    if not curves.up and curves.total_up:
        raise ValueError(
            "CommodityCurves carries per-link totals but no per-route curves, so no "
            "route order can be read; this is the totals-only light mode, which these "
            "measures cannot be computed from"
        )
    _validate(curves)
    _validate_totals(curves)
    per_link: dict[int, LinkDeviation] = {}
    for a in curves.links:
        total_down = curves.total_down.get(a)
        if total_down is None:
            continue
        g_a = total_down[-1] if total_down else 0.0
        if g_a <= 0.0:
            continue
        total_up = curves.total_up[a]
        if dv > g_a + CROSS_TOL:
            _log.warning(
                "link score link=%s: dv %r exceeds the link volume %r, so no count is sampled and the score reads 0",
                a, dv, g_a,
            )

        tv_acc = 0.0
        k = 1
        while True:
            v = dv * float(k)
            if v > g_a + CROSS_TOL:
                break
            t_tail = _cross(total_up, v)
            t_head = _cross(total_down, v)
            tv_v = 0.0
            for i in range(curves.n_routes):
                up_i = curves.up.get((a, i))
                down_i = curves.down.get((a, i))
                if up_i is None or down_i is None:
                    continue
                su = up_i[t_tail] / total_up[t_tail]
                sd = down_i[t_head] / total_down[t_head]
                tv_v += abs(su - sd)
            tv_acc += 0.5 * tv_v * dv
            k += 1
        composition_tv = tv_acc / g_a

        route_means: list[float] = []
        for i in range(curves.n_routes):
            up_i = curves.up.get((a, i))
            down_i = curves.down.get((a, i))
            if up_i is None or down_i is None:
                continue
            mean_tt = _flow_weighted_mean_tt(up_i, down_i, clock_tick_s)
            if mean_tt is not None:
                route_means.append(mean_tt)
        if len(route_means) >= 2:
            hi = float("-inf")
            lo = float("inf")
            for m in route_means:
                hi = nan_ignoring_max(hi, m)
            for m in route_means:
                lo = nan_ignoring_min(lo, m)
            max_tt_spread_s = hi - lo
        else:
            max_tt_spread_s = 0.0

        if _debug.DEBUG:
            _log.debug(
                "link score link=%s composition_tv=%r max_tt_spread_s=%r volume=%r",
                a, composition_tv, max_tt_spread_s, g_a,
            )
        per_link[a] = LinkDeviation(
            composition_tv=composition_tv, max_tt_spread_s=max_tt_spread_s, volume=g_a
        )

    network_max, network_mean = _network_summary(per_link)
    return FifoDeviation(per_link=per_link, network_max=network_max, network_mean=network_mean)
