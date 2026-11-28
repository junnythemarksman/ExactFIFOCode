"""The pair count Q, the tie mass and the upper bound of FIFO order violation.

Two vehicles on different routes form a pair. A pair is crossed when one of
the two enters a shared road segment ahead of the other and leaves it behind
the other. Bar-Gera and Carey (2017) call such pairs direct FIFO violations.

The cumulative counts are kept per time step, so they order two vehicles only
when the two pass an end of the segment in different time steps. A pair whose
two vehicles enter in the same time step, or leave in the same time step, is a
tied pair, and the counts do not say which of the two went first. The tied
pairs of one entry step, or of one exit step, form a rectangle of pairs called
a tie block.

The pair count Q is the mass of pairs that the counts prove to be crossed,
meaning both the entry order and the exit order are fixed and they disagree.
The tie mass tau is the mass of tied pairs, with a pair tied at both ends
counted once. The upper bound is Q + tau. Both are in vehicles squared, and one
vehicle squared is one pair of whole vehicles. If each route keeps its own
order, every order that the counts allow gives a crossed mass between Q and
Q + tau. Q is the fewest crossed pairs any such order gives, and Q + tau need
not be reached.

Each route's traffic is split into buckets by its entry step and its exit
step. Bucket masses multiply into pair masses, so no sampling or quadrature is
involved. Time O(B_r * B_s) per route pair and shared segment, where B is the
number of buckets and is bounded by the number of time steps.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from exactfifo._numerics import dedup_by, left_fold_sum

# Slack allowed on the curve shape before the input is refused. Exits leading
# entries by about 2e-13 occur in sound engine output, so this sits far above
# that noise and far below any volume that would change a reading.
SHAPE_TOL = 1e-9


def shared_segments(r1, r2) -> list[tuple[int, int]]:
    """Return the maximal shared runs of two routes as (first link, last link).

    A shared run is a sequence of consecutive links that both routes traverse
    in the same order. The walk partitions the path of the route that sorts
    first by (number of links, link ids), so the result does not depend on the
    argument order. Links shared in opposite order give runs of length one.
    Domain: two objects with a ``links`` list. Time O(|r1| * |r2|) per start,
    so O(|r1|^2 * |r2|) in the worst case.
    """
    if (len(r1.links), list(r1.links)) > (len(r2.links), list(r2.links)):
        r1, r2 = r2, r1
    l1, l2 = r1.links, r2.links
    segs: list[tuple[int, int]] = []
    i = 0
    while i < len(l1):
        best = 0
        for j in range(len(l2)):
            if l2[j] == l1[i]:
                k = 0
                while i + k < len(l1) and j + k < len(l2) and l1[i + k] == l2[j + k]:
                    k += 1
                if k > best:
                    best = k
        if best > 0:
            segs.append((l1[i], l1[i + best - 1]))
            i += best
        else:
            i += 1
    return segs


def _tick_of(cum: list[float], v: float) -> int:
    """Return the first step whose cumulative count reaches ``v``.

    Index ``k`` of a curve is the count at the end of step ``k``, and the
    engines record flow in step 0, so a count reached at index 0 is reached in
    step 0, its own step, and is not folded into step 1. Domain: ``cum``
    non-decreasing and ``v > 0``. A count that never reaches ``v`` gives the
    last step, which reads traffic still inside the segment as leaving in the
    last step. Time O(T).
    """
    for k, c in enumerate(cum):
        if c >= v - 1e-12:
            return k
    return len(cum) - 1


def _tick_buckets(cum_in: list[float], cum_out: list[float]) -> list[tuple[tuple[int, int], float]]:
    """Split one route's volume by (entry step, exit step).

    The route keeps its own order, so its v-th unit enters at the first step
    where ``cum_in`` reaches v and leaves at the first step where ``cum_out``
    reaches v. Both steps change only at values the curves take, so those
    values cut the interval [0, total] into pieces with one bucket each.
    Domain: non-decreasing curves of equal length. Codomain: buckets sorted by
    (entry step, exit step) with positive masses that sum to ``cum_in[-1]``
    up to pieces of 1e-12 or less, which are dropped. An empty or zero route
    gives no buckets. Time O(T^2) for the bucket lookup, O(T log T) for the
    sort.
    """
    total = cum_in[-1] if cum_in else 0.0
    if total <= 0.0:
        return []
    cuts = [0.0, total]
    for c in list(cum_in) + list(cum_out):
        if 0.0 < c < total:
            cuts.append(c)
    cuts.sort()
    dedup_by(cuts, lambda a, b: abs(a - b) < 1e-12)

    out: dict[tuple[int, int], float] = {}
    for lo, hi in zip(cuts, cuts[1:]):
        mass = hi - lo
        if mass <= 1e-12:
            continue
        mid = 0.5 * (lo + hi)
        key = (_tick_of(cum_in, mid), _tick_of(cum_out, mid))
        out[key] = out.get(key, 0.0) + mass
    return sorted(out.items(), key=lambda kv: kv[0])


@dataclass
class _Parts:
    """Pair mass between two routes split by what the counts settle."""

    # Both orders fixed and in agreement, so the pair provably kept its order.
    concordant: float = 0.0
    # Both orders fixed and in disagreement, so the pair is provably crossed.
    discordant: float = 0.0
    # At least one order not fixed, so the pair is tied.
    incomparable: float = 0.0


def _pair_parts(br, bs) -> _Parts:
    """Split the pair mass of two routes on one segment into its three parts.

    Every pair of buckets contributes the product of its masses to one part.
    ``br`` and ``bs`` are the two routes' buckets from ``_tick_buckets``.
    Time O(B_r * B_s).
    """
    p = _Parts()
    for (er, xr), mr in br:
        for (es, xs), ms in bs:
            mass = mr * ms
            if er != es and xr != xs:
                if (er < es) != (xr < xs):
                    p.discordant += mass
                else:
                    p.concordant += mass
            else:
                p.incomparable += mass
    return p


@dataclass
class PairBounds:
    """Bounds for one route pair, summed over the pair's shared segments.

    ``lower_veh2`` is the pair count Q and ``upper_veh2`` is Q + tau, both in
    vehicles squared. ``comparable_veh2`` is the pair mass whose order the
    counts settle and ``incomparable_veh2`` is the tie mass tau.
    """

    lower_veh2: float
    upper_veh2: float
    comparable_veh2: float
    incomparable_veh2: float

    def width(self) -> float:
        """Return the tie mass the counts cannot resolve, upper minus lower."""
        return self.upper_veh2 - self.lower_veh2


@dataclass
class OrderBounds:
    """Network values of the pair count, the upper bound and the pair shares.

    ``network_lower_veh2`` is the pair count Q summed over route pairs and
    shared segments, and ``network_upper_veh2`` is Q + tau summed the same
    way. Every network sum runs over route pairs in ascending order, so the
    result does not depend on dictionary order.

    Three shares of the total pair mass are offered, and they divide by the
    same total. The total pair mass is the settled mass plus the tie mass,
    which equals the sum of N_A * N_B over route pairs and shared segments.

    * ``coverage()`` is the share of the pair mass whose order the counts
      settle, settled / (settled + tied). It reproduces the reference value
      exactly and is the quantity the published pins use.
    * ``tied_share`` is tied / (settled + tied), the share of pairs in tie
      blocks. ``ordered_share`` is 1 - ``tied_share``. It equals
      ``coverage()`` up to rounding in the last bit.
    * ``pvp`` and ``vpu`` divide Q and Q + tau by the total pair mass.

    The working paper defines its proven violation proportion (PVP) as "the
    proportion of the pairs that per-route cumulative counts at the two ends
    of the segment prove to be crossed", that is Q divided by N_A * N_B. Its
    violation proportion upper limit (VPU) "adds the pairs of such vehicles"
    that are tied "to the proven ones", that is (Q + tau) divided by
    N_A * N_B. It calls the difference VPU - PVP the coverage, which is
    tau / (N_A * N_B) and so equals ``tied_share`` here, while ``coverage()``
    returns its complement. Network values are ratios of sums over route pairs
    and shared segments, as here. Which share a reader calls coverage is left
    to the caller.
    """

    per_pair: dict[tuple[int, int], PairBounds] = field(default_factory=dict)
    network_lower_veh2: float = 0.0
    network_upper_veh2: float = 0.0

    def _sum(self, attr: str) -> float:
        """Sum one per-pair quantity over route pairs in ascending order."""
        return left_fold_sum(getattr(self.per_pair[k], attr) for k in sorted(self.per_pair))

    def _pair_mass(self) -> tuple[float, float]:
        return self._sum("comparable_veh2"), self._sum("incomparable_veh2")

    def coverage(self) -> float:
        """Share of the cross-route pair mass whose order the counts settle.

        Domain: any result of ``fifo_order_bounds``. Codomain: [0, 1], or NaN
        when the total pair mass is at most 1e-12, since then no pair exists.
        This describes how much the counts can resolve and is not a measure of
        violation. Time O(P log P) for P route pairs.
        """
        c, i = self._pair_mass()
        if c + i <= 1e-12:
            return float("nan")
        return c / (c + i)

    @property
    def tied_share(self) -> float:
        """Share of the cross-route pair mass that lies in tie blocks.

        Codomain: [0, 1], or NaN under the same guard as ``coverage()``.
        """
        c, i = self._pair_mass()
        if c + i <= 1e-12:
            return float("nan")
        return i / (c + i)

    @property
    def ordered_share(self) -> float:
        """One minus ``tied_share``. Codomain: [0, 1], or NaN when no pair exists."""
        return 1.0 - self.tied_share

    @property
    def pvp(self) -> float:
        """Proven violation proportion, Q over the total pair mass.

        Codomain: [0, 1], or NaN when no pair exists.
        """
        c, i = self._pair_mass()
        if c + i <= 1e-12:
            return float("nan")
        return self.network_lower_veh2 / (c + i)

    @property
    def vpu(self) -> float:
        """Violation proportion upper limit, (Q + tau) over the total pair mass.

        It bounds the proportion of crossed pairs from above only if each route
        keeps its own order. Codomain: [0, 1], or NaN when no pair exists.
        """
        c, i = self._pair_mass()
        if c + i <= 1e-12:
            return float("nan")
        return self.network_upper_veh2 / (c + i)

    def width(self) -> float:
        """Return the network tie mass, upper bound minus pair count."""
        return self.network_upper_veh2 - self.network_lower_veh2

    def is_decisive(self) -> bool:
        """True when the counts settle every pair, so the two bounds coincide.

        The tolerance is relative, 1e-9 times the larger of the upper bound
        and 1, because rounding in the two sums grows with the network.
        """
        return self.width() <= 1e-9 * max(abs(self.network_upper_veh2), 1.0)


def _validate(curves) -> None:
    """Refuse curves this measure cannot read, rather than return a number.

    Each route's entry and exit curves must exist together, have one length,
    share that length with the other routes of the link, be finite, start at
    or above zero, never decrease, and never let more leave than entered. The
    shape checks allow ``SHAPE_TOL`` of slack. Raises ``ValueError``.
    Time O(total curve length).
    """
    for link, route in curves.down:
        if (link, route) not in curves.up:
            raise ValueError(f"link {link} route {route} has an exit curve and no entry curve")
    length_of: dict[int, int] = {}
    for (link, route), up in curves.up.items():
        down = curves.down.get((link, route))
        if down is None:
            raise ValueError(f"link {link} route {route} has an entry curve and no exit curve")
        if len(up) != len(down):
            raise ValueError(
                f"link {link} route {route}: entry and exit curves cover different numbers of ticks"
            )
        n = length_of.setdefault(link, len(up))
        if len(up) != n:
            raise ValueError(
                f"link {link} route {route}: routes on one link must share a tick horizon, "
                "or their tick indices are not comparable"
            )
        for what, c in (("entry", up), ("exit", down)):
            if not all(math.isfinite(v) for v in c):
                raise ValueError(
                    f"link {link} route {route}: the {what} curve holds a value that is not finite"
                )
            if c and not c[0] >= -SHAPE_TOL:
                raise ValueError(f"link {link} route {route}: the {what} curve starts below zero")
            if not all(c[k + 1] >= c[k] - SHAPE_TOL for k in range(len(c) - 1)):
                raise ValueError(
                    f"link {link} route {route}: the {what} curve decreases, and a cumulative "
                    "count cannot"
                )
        if not all(o <= i + SHAPE_TOL for i, o in zip(up, down)):
            raise ValueError(f"link {link} route {route}: volume leaves before it enters")


def _check_segment(route: int, a_in: int, a_out: int, up: list[float], down: list[float]) -> None:
    """Refuse a segment whose exit curve does not fit its entry curve.

    ``_validate`` compares the two curves of one link. A segment of several
    links reads its entry at the first link and its exit at the last, so the
    two must also cover one tick horizon, and no more may leave the segment by
    any step than entered it, within ``SHAPE_TOL``. Raises ``ValueError``.
    Time O(T).
    """
    if len(up) != len(down):
        raise ValueError(
            f"route {route} segment {a_in}..{a_out}: entry and exit curves cover different numbers of ticks"
        )
    if not all(o <= i + SHAPE_TOL for i, o in zip(up, down)):
        raise ValueError(
            f"route {route} segment {a_in}..{a_out}: more volume leaves the segment than entered it"
        )


def fifo_order_bounds(curves, routes) -> OrderBounds:
    """Compute the pair count Q and the upper bound Q + tau over a network.

    For every unordered pair of routes and every shared segment of the two,
    the entry curves are read at the segment's first link and the exit curves
    at its last link. Segments whose curves are not all recorded are skipped,
    and a route pair with no readable segment is left out.

    Domain: ``curves`` is a ``CommodityCurves`` with per-route curves and
    ``routes`` is the route list the curves were recorded for. Codomain: Q and
    Q + tau in [0, sum of N_r * N_s], with Q <= Q + tau. Guards: invalid curves
    raise ``ValueError`` (see ``_validate`` and ``_check_segment``), and curves
    that carry only link totals raise ``ValueError``, since a zero from them
    would read as a clean run. Time O(pairs * segments * B^2) for the bucket
    products, plus O(T^2) once per route and segment for its buckets, plus
    O(routes^2 * links) to find the pairs.
    """
    _validate(curves)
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
                pairs.add((min(here[x], here[y]), max(here[x], here[y])))

    # Buckets of one route on one segment, keyed by (route, first link, last
    # link). A route meets many partners on the same segment, and its buckets
    # depend only on its own curves, so each is built once.
    buckets: dict[tuple[int, int, int], list[tuple[tuple[int, int], float]]] = {}

    def segment_buckets(r: int, a_in: int, a_out: int, up, down):
        key = (r, a_in, a_out)
        got = buckets.get(key)
        if got is None:
            _check_segment(r, a_in, a_out, up, down)
            got = buckets[key] = _tick_buckets(up, down)
        return got

    per_pair: dict[tuple[int, int], PairBounds] = {}
    for r1, r2 in sorted(pairs):
        lo = hi = comp = incomp = 0.0
        any_seg = False
        for a_in, a_out in shared_segments(routes[r1], routes[r2]):
            u1 = curves.up.get((a_in, r1))
            d1 = curves.down.get((a_out, r1))
            u2 = curves.up.get((a_in, r2))
            d2 = curves.down.get((a_out, r2))
            if u1 is None or d1 is None or u2 is None or d2 is None:
                continue
            any_seg = True
            p = _pair_parts(
                segment_buckets(r1, a_in, a_out, u1, d1), segment_buckets(r2, a_in, a_out, u2, d2)
            )
            lo += p.discordant
            hi += p.discordant + p.incomparable
            comp += p.concordant + p.discordant
            incomp += p.incomparable
        if any_seg:
            per_pair[(r1, r2)] = PairBounds(
                lower_veh2=lo, upper_veh2=hi, comparable_veh2=comp, incomparable_veh2=incomp
            )
    ids = sorted(per_pair)
    return OrderBounds(
        per_pair=per_pair,
        network_lower_veh2=left_fold_sum(per_pair[k].lower_veh2 for k in ids),
        network_upper_veh2=left_fold_sum(per_pair[k].upper_veh2 for k in ids),
    )
