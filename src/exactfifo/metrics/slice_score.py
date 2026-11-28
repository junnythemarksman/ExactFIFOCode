"""The slice score: the link score read off ordered slices of traffic.

The slice score asks the same question as the link score (see
``link_score``), whether the route mix at cumulative count v of a link's exit
matches the mix at count v of its entry. It reads the mix from chunks instead
of per-step cumulative counts. A chunk is a contiguous slice of the link's
traffic in FIFO order with a fixed route mix, so an engine that resolves order
below the time step gives chunks that do not blend two routes passing an end
in the same step. Inside a chunk the mix is taken as uniform. The score
carries no travel-time spread, because chunks carry no clock time.
"""
from __future__ import annotations

import logging
import math

from exactfifo import _debug
from exactfifo._numerics import left_fold_sum
from exactfifo.metrics.link_score import FifoDeviation, LinkDeviation, _network_summary

_log = logging.getLogger("calc.verify")


def _prefix(chunks) -> list[float]:
    """Return the cumulative start counts [0, c0, c0 + c1, ...] of ``chunks``.

    Codomain: a list of length ``len(chunks) + 1``, ``[0.0]`` for no chunks.
    Time O(len(chunks)).
    """
    p = [0.0]
    acc = 0.0
    for c in chunks:
        acc += c.total
        p.append(acc)
    return p


def _chunk_at(prefix: list[float], v: float, start: int) -> tuple[int, int]:
    """Return the index of the chunk that holds cumulative count ``v``, and the next cursor.

    The chunk is the first k with prefix[k] < v <= prefix[k + 1] + 1e-9, or
    the last chunk when ``v`` lies past the end through rounding. The prefix
    sums never decrease, so the indices with prefix[k] < v form a run at the
    front and the indices with v <= prefix[k + 1] + 1e-9 form a run at the
    back. The first index of the back run is therefore the answer whenever
    its prefix is below ``v``. That index only grows as ``v`` grows, so a
    caller that asks for nondecreasing counts passes the returned cursor back
    as ``start`` and walks the chunks once in total. Domain: ``prefix`` from
    ``_prefix`` of at least one chunk with nonnegative totals, ``v > 0``, and
    ``start`` the cursor returned for a count at most ``v`` (0 at first).
    Time amortized O(1) per call over a nondecreasing sequence of counts.
    """
    n = len(prefix) - 1
    m = start
    while m < n and not (v <= prefix[m + 1] + 1e-9):
        m += 1
    k = m if m < n and prefix[m] < v else n - 1
    return k, m


def _shares(chunk, n_routes: int) -> list[float]:
    """Return each route's share of ``chunk``.

    A route listed twice takes its last amount, and routes at or above
    ``n_routes`` are ignored. Codomain: a list of ``n_routes`` shares, all 0
    when the chunk total is not positive. Time O(n_routes + routes in chunk).
    """
    shares = [0.0] * n_routes
    if chunk.total > 0.0:
        for r, amount in chunk.per_route:
            if r < n_routes:
                shares[r] = amount / chunk.total
    return shares


def fifo_deviation_chunks(curves, dv: float) -> FifoDeviation:
    """Compute the slice score of every recorded link with traffic.

    For link a, g_a is the sum of its exit chunk totals, and the score is

        TV_a = (1 / g_a) * sum over k of dv * 0.5 * sum over r of |s_in_r(k dv) - s_out_r(k dv)|,

    for k = 1, 2, ... while k dv <= g_a + 1e-9, where s_in_r(v) and
    s_out_r(v) are route r's shares in the entry and exit chunks that hold
    count v. Domain: ``dv > 0`` and finite, and every chunk total finite and
    at least 0, otherwise ``ValueError``, and ``curves`` is a ``ChunkCurves``.
    Links with no chunk record, with g_a <= 0 or with no entry chunks are
    skipped. Codomain: scores in [0, 1], with ``max_tt_spread_s`` always 0.
    The chunks that hold the sampled counts are found by one cursor per link
    end that only moves forward. Time O(links * ((g_a / dv) * n_routes +
    chunks per link)).
    """
    if not (dv > 0.0 and math.isfinite(dv)):
        raise ValueError(f"dv must be positive and finite, got {dv!r}")
    per_link: dict[int, LinkDeviation] = {}
    for a in curves.links:
        rc = curves.per_link.get(a)
        if rc is None:
            continue
        for end, chunks in (("entry", rc.tail), ("exit", rc.head)):
            if not all(math.isfinite(c.total) and c.total >= 0.0 for c in chunks):
                raise ValueError(f"link {a}: an {end} chunk total is negative or not finite")
        g_a = left_fold_sum(c.total for c in rc.head)
        if g_a <= 0.0 or not rc.tail:
            continue
        tail_prefix = _prefix(rc.tail)
        head_prefix = _prefix(rc.head)

        tv_acc = 0.0
        k = 1
        tail_cursor = head_cursor = 0
        while True:
            v = dv * float(k)
            if v > g_a + 1e-9:
                break
            i_tail, tail_cursor = _chunk_at(tail_prefix, v, tail_cursor)
            i_head, head_cursor = _chunk_at(head_prefix, v, head_cursor)
            share_tail = _shares(rc.tail[i_tail], curves.n_routes)
            share_head = _shares(rc.head[i_head], curves.n_routes)
            tv_v = left_fold_sum(abs(t - h) for t, h in zip(share_tail, share_head))
            tv_acc += 0.5 * tv_v * dv
            k += 1
        composition_tv = tv_acc / g_a

        if _debug.DEBUG:
            _log.debug("slice score link=%s composition_tv=%r volume=%r", a, composition_tv, g_a)
        per_link[a] = LinkDeviation(composition_tv=composition_tv, max_tt_spread_s=0.0, volume=g_a)

    network_max, network_mean = _network_summary(per_link)
    return FifoDeviation(per_link=per_link, network_max=network_max, network_mean=network_mean)
