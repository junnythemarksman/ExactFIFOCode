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

_log = logging.getLogger("calc.verify")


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
    the total volume is 0.
    """

    per_link: dict[int, LinkDeviation] = field(default_factory=dict)
    network_max: float = 0.0
    network_mean: float = 0.0


def _cross(cum: list[float], v: float) -> int:
    """Return the first step whose cumulative count is at least ``v - 1e-9``.

    Domain: ``cum`` non-empty and non-decreasing. Codomain: a step index, or
    the last index when the count never reaches ``v``. Time O(T).
    """
    for t, level in enumerate(cum):
        if level >= v - 1e-9:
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
    """Return (network_max, network_mean) summed in ascending link order."""
    ids = sorted(per_link)
    network_max = 0.0
    for link in ids:
        network_max = nan_ignoring_max(network_max, per_link[link].composition_tv)
    total_volume = left_fold_sum(per_link[link].volume for link in ids)
    if total_volume > 0.0:
        weighted = left_fold_sum(per_link[link].composition_tv * per_link[link].volume for link in ids)
        network_mean = weighted / total_volume
    else:
        network_mean = 0.0
    return network_max, network_mean


def fifo_deviation(curves, dv: float, clock_tick_s: float) -> FifoDeviation:
    """Compute the link score of every recorded link with traffic.

    For link a with volume g_a, the score is

        TV_a = (1 / g_a) * sum over k of dv * 0.5 * sum over r of |s_in_r(k dv) - s_out_r(k dv)|,

    for k = 1, 2, ... while k dv <= g_a + 1e-9. The share s_in_r(v) is route
    r's entry count divided by the link's entry count at the first step where
    the link's entry count reaches v, and s_out_r(v) is the same at the exit.
    Dividing by the count at that step rather than by v keeps each share
    vector summing to 1.

    Domain: ``dv > 0`` and ``clock_tick_s > 0``, and ``curves`` is a
    ``CommodityCurves`` with per-route curves. Links with no exit total or
    with g_a <= 0 are skipped. Codomain: scores in [0, 1]. Guards: a ``dv``
    or ``clock_tick_s`` that is not positive and finite raises
    ``ValueError``, and so do curves carrying only link totals, since a zero
    from them would read as a clean run. Time O(links * (g_a / dv) * (T + n_routes))
    for the scores and O(links * n_routes * T) for the travel-time spread.
    """
    if not (dv > 0.0 and math.isfinite(dv)):
        raise ValueError(f"dv must be positive and finite, got {dv!r}")
    if not (clock_tick_s > 0.0 and math.isfinite(clock_tick_s)):
        raise ValueError(f"clock_tick_s must be positive and finite, got {clock_tick_s!r}")
    if not curves.up and curves.total_up:
        raise ValueError(
            "CommodityCurves carries per-link totals but no per-route curves, so no "
            "route order can be read; this is the totals-only light mode, which these "
            "measures cannot be computed from"
        )
    per_link: dict[int, LinkDeviation] = {}
    for a in curves.links:
        total_down = curves.total_down.get(a)
        if total_down is None:
            continue
        g_a = total_down[-1] if total_down else 0.0
        if g_a <= 0.0:
            continue
        total_up = curves.total_up[a]

        tv_acc = 0.0
        k = 1
        while True:
            v = dv * float(k)
            if v > g_a + 1e-9:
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
