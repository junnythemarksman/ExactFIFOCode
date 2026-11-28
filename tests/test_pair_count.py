"""Tests for the pair count Q, the tie mass, the upper bound and the pair shares."""
import math

import pytest

from exactfifo.curves import CommodityCurves
from exactfifo.metrics.pair_count import fifo_order_bounds, shared_segments
from exactfifo.routing import Route
from metric_fixtures import from_vehicles, single_link

HORIZON = 10


def lo_hi(rs):
    cc, r = single_link(rs)
    b = fifo_order_bounds(cc, r)
    return b.network_lower_veh2, b.network_upper_veh2


def near(got, want, what, tol=1e-6):
    assert abs(got - want) < tol, f"{what}: got {got}, want {want}"


def bounds(a, b):
    cc, r = single_link([from_vehicles(a, HORIZON), from_vehicles(b, HORIZON)])
    return fifo_order_bounds(cc, r)


# The worked example on the plane of route A's volume against route B's volume.
PLANE_A = [(1, 3), (2, 4), (3, 6)]
PLANE_B = [(2, 5), (4, 5)]
TIED_A = [(1, 3), (1, 3), (1, 4), (1, 4), (1, 5)]
TIED_B = [(2, 5)]
CLEAN_A = [(1, 3), (1, 4)]
CLEAN_B = [(1, 3)]


def delta_area(x, y, tie):
    """Pairs whose entry and exit order differ, counted one by one.

    ``tie`` is "strict" (a tie reads as y first), "weak" (a tie reads as x
    first) or "aside" (a pair tied at either end is not counted).
    """
    def first(p, q):
        return p < q if tie == "strict" else p <= q

    area = 0.0
    for ex, xx in x:
        for ey, xy in y:
            if tie == "aside" and (ex == ey or xx == xy):
                continue
            if first(ex, ey) != first(xx, xy):
                area += 1.0
    return area


def tie_area(x, y):
    return float(sum(1 for ex, xx in x for ey, xy in y if ex == ey or xx == xy))


def time_at(cum, v):
    for k in range(1, len(cum)):
        if cum[k] >= v - 1e-12:
            lo, hi = cum[k - 1], cum[k]
            return (k - 1) + (v - lo) / (hi - lo) if hi > lo else float(k - 1)
    return float(len(cum) - 1)


def volume_at(cum, t):
    if t <= 0.0:
        return 0.0
    k = math.floor(t)
    if k + 1 >= len(cum):
        return cum[-1]
    return cum[k] + (cum[k + 1] - cum[k]) * (t - k)


def interpolated(x, y, n=40_000):
    """The corresponding-volume probe integrated over route x's volume.

    The midpoint rule uses fewer samples than the reference test, which keeps
    the quadrature error near 1e-4, below the 1e-3 tolerance used here.
    """
    total = x[0][-1]
    h = total / n
    acc = 0.0
    for i in range(n):
        v = (i + 0.5) * h
        acc += abs(volume_at(y[0], time_at(x[0], v)) - volume_at(y[1], time_at(x[1], v))) * h
    return acc


def test_plane_example_counts():
    a, b = from_vehicles(PLANE_A, HORIZON), from_vehicles(PLANE_B, HORIZON)
    assert a[0][:7] == [0.0, 1.0, 2.0, 3.0, 3.0, 3.0, 3.0]
    assert a[1][:7] == [0.0, 0.0, 0.0, 1.0, 2.0, 2.0, 3.0]
    assert b[0][:7] == [0.0, 0.0, 1.0, 1.0, 2.0, 2.0, 2.0]
    assert b[1][:7] == [0.0, 0.0, 0.0, 0.0, 0.0, 2.0, 2.0]


def test_plane_example_q_and_coverage():
    got = bounds(PLANE_A, PLANE_B)
    q = delta_area(PLANE_A, PLANE_B, "aside")
    near(q, 1.0, "Q counted pair by pair", 1e-12)
    near(got.network_lower_veh2, q, "the reported measure is that area", 1e-9)
    near(tie_area(PLANE_A, PLANE_B), 1.0, "one tie block", 1e-12)
    near(got.network_upper_veh2, 2.0, "Q plus the tie block", 1e-9)
    near(got.coverage(), 5.0 / 6.0, "five of six unit squares settled", 1e-9)
    near(delta_area(PLANE_B, PLANE_A, "aside"), 1.0, "Q from B's side", 1e-12)


def test_plane_example_pvp_vpu_and_tied_share():
    """The paper's figure: PVP 1/6, VPU 2/6, and their difference 1/6."""
    got = bounds(PLANE_A, PLANE_B)
    near(got.pvp, 1.0 / 6.0, "PVP", 1e-12)
    near(got.vpu, 2.0 / 6.0, "VPU", 1e-12)
    near(got.vpu - got.pvp, 1.0 / 6.0, "VPU - PVP", 1e-12)
    near(got.tied_share, 1.0 / 6.0, "tied share", 1e-12)
    near(got.ordered_share, got.coverage(), "ordered share against coverage", 1e-15)


@pytest.mark.parametrize(
    "a,b,sab,sba,wab,wba",
    [
        (PLANE_A, PLANE_B, 2.0, 1.0, 1.0, 2.0),
        (TIED_A, TIED_B, 1.0, 0.0, 0.0, 1.0),
    ],
)
def test_a_tie_convention_lets_the_labels_decide(a, b, sab, sba, wab, wba):
    near(delta_area(a, b, "strict"), sab, "strict ab", 1e-12)
    near(delta_area(b, a, "strict"), sba, "strict ba", 1e-12)
    near(delta_area(a, b, "weak"), wab, "weak ab", 1e-12)
    near(delta_area(b, a, "weak"), wba, "weak ba", 1e-12)
    got = bounds(a, b)
    near(delta_area(a, b, "aside"), got.network_lower_veh2, "aside ab", 1e-9)
    near(delta_area(b, a, "aside"), got.network_lower_veh2, "aside ba", 1e-9)


def test_interpolation_picks_a_point_inside_the_bounds():
    for a, b, want in [(PLANE_A, PLANE_B, 1.5), (TIED_A, TIED_B, 0.5), (CLEAN_A, CLEAN_B, 0.5)]:
        ca, cb = from_vehicles(a, HORIZON), from_vehicles(b, HORIZON)
        from_a, from_b = interpolated(ca, cb), interpolated(cb, ca)
        got = bounds(a, b)
        near(from_a, want, "from A", 1e-3)
        near(from_b, want, "from B", 1e-3)
        assert got.network_lower_veh2 - 1e-9 <= from_a <= got.network_upper_veh2 + 1e-9
    clean = bounds(CLEAN_A, CLEAN_B)
    near(clean.network_lower_veh2, 0.0, "clean lower", 1e-9)
    near(clean.network_upper_veh2, 2.0, "clean upper", 1e-9)
    near(clean.coverage(), 0.0, "clean coverage", 1e-9)
    tied = bounds(TIED_A, TIED_B)
    near(tied.network_upper_veh2, 1.0, "tied upper", 1e-9)
    near(tied.coverage(), 0.8, "tied coverage", 1e-9)


def tick_probe(x, y):
    cy = from_vehicles(y, HORIZON)
    return float(sum(abs(cy[0][e] - cy[1][o]) for e, o in x))


def test_the_tick_record_probe_is_the_strict_convention():
    for a, b, fa, fb in [
        (PLANE_A, PLANE_B, 2.0, 1.0),
        (TIED_A, TIED_B, 1.0, 0.0),
        (CLEAN_A, CLEAN_B, 0.0, 1.0),
    ]:
        near(tick_probe(a, b), fa, "probe ab", 1e-12)
        near(tick_probe(b, a), fb, "probe ba", 1e-12)
        near(tick_probe(a, b), delta_area(a, b, "strict"), "strict ab", 1e-12)
        near(tick_probe(b, a), delta_area(b, a, "strict"), "strict ba", 1e-12)
        near(delta_area(a, b, "strict"), delta_area(b, a, "weak"), "swap ab", 1e-12)
        near(delta_area(b, a, "strict"), delta_area(a, b, "weak"), "swap ba", 1e-12)


def _interleavings(na, nb):
    if na == 0 and nb == 0:
        return [[]]
    out = []
    if na > 0:
        out += [[True] + r for r in _interleavings(na - 1, nb)]
    if nb > 0:
        out += [[False] + r for r in _interleavings(na, nb - 1)]
    return out


def _ranks(a, b, m):
    ia = ib = last = 0
    ra, rb = [0] * len(a), [0] * len(b)
    for k, is_a in enumerate(m):
        t = a[ia] if is_a else b[ib]
        if t < last:
            return None
        last = t
        if is_a:
            ra[ia] = k
            ia += 1
        else:
            rb[ib] = k
            ib += 1
    return ra, rb


def crossing_range(a, b):
    """Fewest and most crossed pairs over every order the record admits."""
    ea, eb = [v[0] for v in a], [v[0] for v in b]
    xa, xb = [v[1] for v in a], [v[1] for v in b]
    lo, hi = 10**9, 0
    for mi in _interleavings(len(a), len(b)):
        rin = _ranks(ea, eb, mi)
        if rin is None:
            continue
        for mo in _interleavings(len(a), len(b)):
            rout = _ranks(xa, xb, mo)
            if rout is None:
                continue
            c = sum(
                1
                for p in range(len(a))
                for q in range(len(b))
                if (rin[0][p] < rin[1][q]) != (rout[0][p] < rout[1][q])
            )
            lo, hi = min(lo, c), max(hi, c)
    return lo, hi


def test_the_upper_reading_is_a_bound_and_not_always_reached():
    for a, b in [(PLANE_A, PLANE_B), (TIED_A, TIED_B), (CLEAN_A, CLEAN_B)]:
        lo, hi = crossing_range(a, b)
        got = bounds(a, b)
        near(float(lo), got.network_lower_veh2, "lower", 1e-9)
        near(float(hi), got.network_upper_veh2, "upper", 1e-9)
    a, b = [(2, 3), (2, 6)], [(2, 5)]
    lo, hi = crossing_range(a, b)
    got = bounds(a, b)
    near(float(lo), got.network_lower_veh2, "minimum is Q", 1e-9)
    near(float(hi), 1.0, "at most one pair can cross", 1e-12)
    near(got.network_upper_veh2, 2.0, "the upper reading counts both tied pairs", 1e-9)


def test_counting_a_tie_as_one_half_is_symmetric():
    def ind(p, q):
        return 1.0 if p < q else (0.5 if p == q else 0.0)

    def half(x, y):
        return sum(abs(ind(ex, ey) - ind(xx, xy)) for ex, xx in x for ey, xy in y)

    for a, b, want in [(PLANE_A, PLANE_B, 1.5), (TIED_A, TIED_B, 0.5), (CLEAN_A, CLEAN_B, 0.5)]:
        near(half(a, b), want, "half ab", 1e-12)
        near(half(b, a), want, "half ba", 1e-12)


def test_fractional_example_of_the_paper():
    """1.5 + 1 vehicles of A against 2 of B gives Q 1.2, tau 2, PVP 0.24, VPU 0.64."""
    a = ([0.0, 1.5, 2.5, 2.5, 2.5, 2.5], [0.0, 0.0, 0.0, 0.0, 2.5, 2.5])
    b = ([0.0, 0.0, 2.0, 2.0, 2.0, 2.0], [0.0, 0.0, 0.0, 0.8, 0.8, 2.0])
    cc, r = single_link([a, b])
    got = fifo_order_bounds(cc, r)
    near(got.network_lower_veh2, 1.2, "Q", 1e-12)
    near(got.width(), 2.0, "tau", 1e-12)
    near(got.pvp, 0.24, "PVP", 1e-12)
    near(got.vpu, 0.64, "VPU", 1e-12)
    near(got.vpu - got.pvp, 0.40, "VPU - PVP", 1e-12)
    near(got.tied_share, 0.40, "tied share", 1e-12)
    near(got.coverage(), 0.60, "coverage as the settled share", 1e-12)


def test_pvp_vpu_identities_with_the_bounds():
    """PVP and VPU are the bounds over the total pair mass, and differ by the tied share."""
    for a, b in [(PLANE_A, PLANE_B), (TIED_A, TIED_B), (CLEAN_A, CLEAN_B), ([(2, 3), (2, 6)], [(2, 5)])]:
        got = bounds(a, b)
        p = got.per_pair[(0, 1)]
        area = len(a) * len(b)
        near(p.comparable_veh2 + p.incomparable_veh2, area, "pair mass is N_A N_B", 1e-12)
        near(p.incomparable_veh2, p.width(), "tie mass is upper minus lower", 1e-12)
        near(got.pvp * area, got.network_lower_veh2, "PVP times area", 1e-12)
        near(got.vpu * area, got.network_upper_veh2, "VPU times area", 1e-12)
        near(got.vpu - got.pvp, got.tied_share, "VPU - PVP", 1e-12)
        near(got.tied_share + got.coverage(), 1.0, "tied share plus coverage", 1e-12)


def test_empty_pair_mass_gives_nan_shares():
    z = [0.0] * 4
    cc, r = single_link([(z, z), (z, z)])
    got = fifo_order_bounds(cc, r)
    assert math.isnan(got.coverage()) and math.isnan(got.tied_share)
    assert math.isnan(got.pvp) and math.isnan(got.vpu)


# Behavior established by exhaustive enumeration in the reference tests.


def test_full_reversal_is_decisive():
    for na, nb in [(5.0, 5.0), (10.0, 3.0), (100.0, 100.0)]:
        a = ([0.0, na, na, na], [0.0, 0.0, 0.0, na])
        b = ([0.0, 0.0, nb, nb], [0.0, 0.0, nb, nb])
        lo, hi = lo_hi([a, b])
        near(lo, na * nb, "lower")
        near(hi, na * nb, "upper")


def test_one_tick_exit_is_maximally_ignorant():
    for na, nb in [(5.0, 5.0), (50.0, 50.0), (5.0, 500.0)]:
        a = ([0.0, na, na, na], [0.0, 0.0, 0.0, na])
        b = ([0.0, 0.0, nb, nb], [0.0, 0.0, 0.0, nb])
        lo, hi = lo_hi([a, b])
        near(lo, 0.0, "lower")
        near(hi, na * nb, "upper")


def test_provably_ordered_run_has_zero_lower_bound():
    a = ([0.0, 5.0, 5.0, 5.0, 5.0, 5.0], [0.0, 2.0, 4.0, 5.0, 5.0, 5.0])
    b = ([0.0, 0.0, 5.0, 5.0, 5.0, 5.0], [0.0, 0.0, 0.0, 1.0, 3.0, 5.0])
    near(lo_hi([a, b])[0], 0.0, "clean run lower")


def test_same_disorder_reads_the_same_across_mixtures():
    seen = []
    for na, nb in [(10.0, 10.0), (100.0, 10.0), (10.0, 100.0), (995.0, 5.0), (5.0, 995.0)]:
        a = ([0.0, na, na, na, na, na], [0.0, na - 1.0, na - 1.0, na, na, na])
        b = ([0.0, 0.0, nb, nb, nb, nb], [0.0, 0.0, 1.0, 1.0, nb, nb])
        seen.append(lo_hi([a, b]))
    for s in seen:
        near(s[0], seen[0][0], "lower")
        near(s[1], seen[0][1], "upper")


def test_scales_with_violation_size():
    prev = -1.0
    for k in [1.0, 2.0, 5.0, 10.0, 25.0]:
        a = ([0.0, 100.0, 100.0, 100.0, 100.0], [0.0, 100.0 - k, 100.0 - k, 100.0, 100.0])
        b = ([0.0, 0.0, 100.0, 100.0, 100.0], [0.0, 0.0, k, k, 100.0])
        lo, _ = lo_hi([a, b])
        assert lo > prev
        prev = lo


def test_symmetric_under_route_swap():
    a = ([0.0, 7.0, 7.0, 7.0, 7.0], [0.0, 3.0, 5.0, 7.0, 7.0])
    b = ([0.0, 0.0, 4.0, 4.0, 4.0], [0.0, 0.0, 1.0, 2.0, 4.0])
    f, g = lo_hi([a, b]), lo_hi([b, a])
    near(g[0], f[0], "lower")
    near(g[1], f[1], "upper")


def test_degenerate_records():
    z = [0.0, 0.0, 0.0, 0.0]
    full = ([0.0, 5.0, 5.0, 5.0], [0.0, 0.0, 5.0, 5.0])
    lo, hi = lo_hi([full, (z, z)])
    near(lo, 0.0, "empty route lower")
    near(hi, 0.0, "empty route upper")
    undrained = ([0.0, 5.0, 5.0, 5.0], z)
    near(lo_hi([undrained, undrained])[0], 0.0, "undrained lower")
    near(lo_hi([full, full])[0], 0.0, "identical curves lower")


def test_lower_never_exceeds_upper_on_many_shapes():
    state = [12345]
    mask = (1 << 64) - 1

    def rng():
        state[0] = (state[0] * 6364136223846793005 + 1442695040888963407) & mask
        return float((state[0] >> 33) % 1000) / 100.0

    def mk():
        c = [0.0]
        for _ in range(5):
            c.append(c[-1] + rng())
        return c

    def outflow(cin):
        co = mk()
        for k in range(len(co)):
            co[k] = min(co[k], cin[k])
        for k in range(1, len(co)):
            co[k] = max(co[k], co[k - 1])
        co[-1] = cin[-1]
        return co

    for _ in range(500):
        a_in = mk()
        ao = outflow(a_in)
        b_in = mk()
        bo = outflow(b_in)
        lo, hi = lo_hi([(a_in, ao), (b_in, bo)])
        assert lo >= -1e-9
        assert hi >= lo - 1e-9
        assert hi <= a_in[-1] * b_in[-1] + 1e-6


def test_multi_route_clean_route_contributes_nothing():
    a = ([0.0, 10.0, 10.0, 10.0, 10.0, 10.0], [0.0, 0.0, 9.0, 10.0, 10.0, 10.0])
    b = ([0.0, 0.0, 10.0, 10.0, 10.0, 10.0], [0.0, 0.0, 1.0, 10.0, 10.0, 10.0])
    c = ([0.0, 0.0, 0.0, 10.0, 10.0, 10.0], [0.0, 0.0, 0.0, 0.0, 0.0, 10.0])
    two, three = lo_hi([a, b]), lo_hi([a, b, c])
    near(three[0], two[0], "third route")
    near(lo_hi([c, a, b])[0], three[0], "relabelled")


@pytest.mark.parametrize(
    "a,b,want_lo,want_hi",
    [
        (([0, 2, 2, 2, 2, 2, 2], [0, 0, 0, 1, 2, 2, 2]), ([0, 0, 2, 2, 2, 2, 2], [0, 0, 0, 1, 1, 2, 2]), 1.0, 2.0),
        (([0, 2, 2, 2, 2, 2, 2], [0, 0, 2, 2, 2, 2, 2]), ([0, 2, 2, 2, 2, 2, 2], [0, 0, 2, 2, 2, 2, 2]), 0.0, 4.0),
        (([0, 1, 2, 2, 2, 2, 2], [0, 0, 0, 0, 2, 2, 2]), ([0, 1, 2, 2, 2, 2, 2], [0, 0, 0, 2, 2, 2, 2]), 1.0, 3.0),
        (([0, 1, 2, 2, 2, 2, 2], [0, 0, 0, 0, 0, 2, 2]), ([0, 0, 0, 1, 2, 2, 2], [0, 0, 0, 0, 0, 2, 2]), 0.0, 4.0),
        (([0, 2, 3, 3, 3, 3, 3], [0, 0, 1, 2, 3, 3, 3]), ([0, 0, 1, 2, 2, 2, 2], [0, 0, 1, 2, 2, 2, 2]), 2.0, 5.0),
    ],
)
def test_curve_form_agrees_with_exhaustive_enumeration(a, b, want_lo, want_hi):
    fl = lambda c: [float(x) for x in c]  # noqa: E731
    lo, hi = lo_hi([(fl(a[0]), fl(a[1])), (fl(b[0]), fl(b[1]))])
    near(lo, want_lo, "lower")
    near(hi, want_hi, "upper")


def test_censored_records_are_read_as_evidence_not_as_gaps():
    last = -1.0
    for d, want_lo in [(10.0, 5.0), (6.0, 7.0), (3.0, 8.5), (0.0, 10.0)]:
        a = ([0.0, 10.0, 10.0, 10.0, 10.0], [0.0, 0.0, d * 0.5, d, d])
        b = ([0.0, 0.0, 10.0, 10.0, 10.0], [0.0, 0.0, 1.0, 1.0, 1.0])
        lo, hi = lo_hi([a, b])
        near(lo, want_lo, f"drained {d}")
        assert hi >= lo and lo >= last
        last = lo


def test_lower_bound_telescopes_across_cells_upper_does_not():
    x0a, x1a = [0.0, 4.0, 4.0, 4.0, 4.0, 4.0], [0.0, 0.0, 3.0, 4.0, 4.0, 4.0]
    x2a, x3a = [0.0, 0.0, 0.0, 3.0, 4.0, 4.0], [0.0, 0.0, 0.0, 0.0, 3.0, 4.0]
    x0b, x1b = [0.0, 0.0, 4.0, 4.0, 4.0, 4.0], [0.0, 0.0, 1.0, 4.0, 4.0, 4.0]
    x2b, x3b = [0.0, 0.0, 0.0, 1.0, 4.0, 4.0], [0.0, 0.0, 0.0, 0.0, 1.0, 4.0]
    c1 = lo_hi([(x0a, x1a), (x0b, x1b)])
    c2 = lo_hi([(x1a, x2a), (x1b, x2b)])
    c3 = lo_hi([(x2a, x3a), (x2b, x3b)])
    ends = lo_hi([(x0a, x3a), (x0b, x3b)])
    near(c2[0], 0.0, "c2")
    near(c3[0], 0.0, "c3")
    near(c1[0] + c2[0] + c3[0], ends[0], "telescopes")
    assert c1[1] + c2[1] + c3[1] > ends[1] + 1.0


def test_reversal_is_seen_per_cell_and_missed_at_the_endpoints():
    x0a, x1a, x2a = [0.0, 4.0, 4.0, 4.0, 4.0, 4.0], [0.0, 0.0, 3.0, 4.0, 4.0, 4.0], [0.0, 0.0, 0.0, 3.0, 4.0, 4.0]
    r3a = [0.0, 0.0, 0.0, 0.0, 4.0, 4.0]
    x0b, x1b, x2b = [0.0, 0.0, 4.0, 4.0, 4.0, 4.0], [0.0, 0.0, 1.0, 4.0, 4.0, 4.0], [0.0, 0.0, 0.0, 1.0, 4.0, 4.0]
    r3b = [0.0, 0.0, 0.0, 0.0, 0.0, 4.0]
    c1 = lo_hi([(x0a, x1a), (x0b, x1b)])
    c3 = lo_hi([(x2a, r3a), (x2b, r3b)])
    ends = lo_hi([(x0a, r3a), (x0b, r3b)])
    assert c1[0] > 0.5 and c3[0] > 0.5
    near(ends[0], 0.0, "endpoint lower")
    near(ends[1], 0.0, "endpoint upper")


def test_interleaved_entry_violation_is_caught():
    a_in = [0.0, 2.0, 4.0, 6.0, 8.0, 8.0, 8.0, 8.0]
    b_in = list(a_in)
    ok = [0.0, 0.0, 0.0, 0.0, 2.0, 4.0, 6.0, 8.0]
    a_bad = [0.0, 0.0, 0.0, 0.0, 2.0, 3.0, 6.0, 8.0]
    b_bad = [0.0, 0.0, 0.0, 0.0, 2.0, 5.0, 6.0, 8.0]
    near(lo_hi([(a_in, ok), (b_in, list(ok))])[0], 0.0, "clean")
    lo, hi = lo_hi([(a_in, a_bad), (b_in, b_bad)])
    assert lo >= 1.0 - 1e-9 and hi >= lo


def test_measure_equals_hand_count_on_settled_records():
    """Routes on odd and even steps never tie, so the measure equals the hand count."""
    cases = [
        ([(1, 5)], [(2, 4)], 1.0),
        ([(1, 5), (3, 7)], [(2, 4), (6, 8)], 1.0),
        ([(1, 9), (3, 11)], [(2, 4), (6, 8)], 3.0),
        ([(1, 11), (3, 13)], [(2, 4), (6, 8), (10, 12)], 4.0),
    ]
    for ua, ub, hand in cases:
        counted = float(sum(1 for ea, xa in ua for eb, xb in ub if (ea < eb) != (xa < xb)))
        near(counted, hand, "hand count")
        cc, r = single_link([from_vehicles(ua, 16), from_vehicles(ub, 16)])
        got = fifo_order_bounds(cc, r)
        assert got.is_decisive()
        near(got.network_lower_veh2, hand, "measure")


def test_same_violation_reads_the_same_as_the_record_coarsens():
    seen = []
    for lam in [0, 2, 10, 50]:
        ua = [(1, 7)] + [(9, 11)] * lam
        ub = [(2, 6)] + [(9, 11)] * lam
        cc, r = single_link([from_vehicles(ua, 14), from_vehicles(ub, 14)])
        got = fifo_order_bounds(cc, r)
        near(got.network_lower_veh2, 1.0, "measure")
        seen.append(got.coverage())
    assert all(b < a for a, b in zip(seen, seen[1:]))
    assert seen[0] > 0.99 and seen[-1] < 0.05


def test_refining_the_clock_contracts_the_set():
    def refine(cum, m):
        out = [cum[0]]
        for lo, hi in zip(cum, cum[1:]):
            for j in range(1, m + 1):
                out.append(lo + (hi - lo) * float(j) / float(m))
        return out

    a = ([0.0, 20.0, 20.0, 20.0, 20.0, 20.0], [0.0, 0.0, 15.0, 15.0, 20.0, 20.0])
    b = ([0.0, 0.0, 20.0, 20.0, 20.0, 20.0], [0.0, 0.0, 5.0, 5.0, 20.0, 20.0])
    prev = None
    for m in [1, 2, 4, 8]:
        lo, hi = lo_hi([(refine(a[0], m), refine(a[1], m)), (refine(b[0], m), refine(b[1], m))])
        if prev is not None:
            assert lo >= prev[0] - 1e-9 and hi <= prev[1] + 1e-9
        prev = (lo, hi)
    assert prev[0] > 85.0 and prev[1] < 115.0


# Inputs the measure refuses.


def _sound():
    return [
        ([0.0, 2.0, 2.0, 2.0], [0.0, 0.0, 0.0, 2.0]),
        ([0.0, 0.0, 2.0, 2.0], [0.0, 0.0, 2.0, 2.0]),
    ]


def _read_no_totals(rs):
    cc, r = single_link(rs, totals=False)
    return fifo_order_bounds(cc, r).network_lower_veh2


def test_the_sound_fixture_reads_a_crossing():
    assert _read_no_totals(_sound()) > 0.0


def _broken(edit):
    fx = [(list(a), list(b)) for a, b in _sound()]
    edit(fx)
    return fx


@pytest.mark.parametrize(
    "edit,msg",
    [
        (lambda fx: fx[0][0].__setitem__(2, float("nan")), "not finite"),
        (lambda fx: fx[0][0].__setitem__(3, float("nan")), "not finite"),
        (lambda fx: (fx[0][0].__setitem__(3, math.inf), fx[0][1].__setitem__(3, math.inf)), "not finite"),
        (lambda fx: fx[0][0].__setitem__(slice(None), [0.0, 5.0, 1.0, 5.0]), "decreases"),
        (lambda fx: fx[0][0].__setitem__(0, -3.0), "starts below zero"),
    ],
)
def test_bad_curves_are_refused(edit, msg):
    with pytest.raises(ValueError, match=msg):
        _read_no_totals(_broken(edit))


def test_volume_that_leaves_before_it_enters_is_refused():
    fx = [
        ([0.0, 0.0, 0.0, 2.0], [0.0, 2.0, 2.0, 2.0]),
        ([0.0, 0.0, 2.0, 2.0], [0.0, 0.0, 2.0, 2.0]),
    ]
    with pytest.raises(ValueError, match="leaves before it enters"):
        _read_no_totals(fx)


def test_routes_on_one_link_with_different_horizons_are_refused():
    fx = [([0.0, 2.0, 2.0, 2.0], [0.0, 0.0, 0.0, 2.0]), ([0.0, 0.0, 2.0], [0.0, 0.0, 2.0])]
    cc, r = single_link(fx[:1], totals=False)
    cc.up[(1, 1)], cc.down[(1, 1)] = fx[1]
    cc.n_routes = 2
    r.append(Route(origin=0, dest=0, nodes=[], links=[1]))
    with pytest.raises(ValueError, match="share a tick horizon"):
        fifo_order_bounds(cc, r)


def test_a_route_whose_two_curves_disagree_on_length_is_refused():
    cc, r = single_link(_sound(), totals=False)
    cc.down[(1, 0)] = [0.0, 0.0, 2.0]
    with pytest.raises(ValueError, match="different numbers of ticks"):
        fifo_order_bounds(cc, r)


def test_an_entry_curve_with_no_exit_curve_is_refused():
    cc, r = single_link(_sound(), totals=False)
    del cc.down[(1, 0)]
    with pytest.raises(ValueError, match="no exit curve"):
        fifo_order_bounds(cc, r)


def test_float_noise_in_a_sound_curve_is_tolerated():
    fx = _sound()
    fx[0] = (fx[0][0], [v + 2.3e-13 for v in fx[0][1]])
    assert _read_no_totals(fx) > 0.0


def test_totals_only_curves_are_refused():
    cc, r = single_link(_sound())
    cc.up.clear()
    cc.down.clear()
    with pytest.raises(ValueError, match="no route order can be read"):
        fifo_order_bounds(cc, r)


def test_shared_segments_one_run_two_runs_none_and_direction():
    def route(links):
        return Route(origin=0, dest=0, nodes=[], links=list(links))

    assert shared_segments(route([1, 2, 3, 4]), route([9, 2, 3, 8])) == [(2, 3)]
    assert shared_segments(route([2, 7, 5]), route([2, 9, 5])) == [(2, 2), (5, 5)]
    assert shared_segments(route([1, 2]), route([3, 4])) == []
    assert len(shared_segments(route([2, 3]), route([3, 2]))) == 2


def test_an_exit_curve_with_no_entry_curve_is_refused():
    cc, r = single_link(_sound(), totals=False)
    del cc.up[(1, 0)]
    with pytest.raises(ValueError, match="no entry curve"):
        fifo_order_bounds(cc, r)


def two_link_segment(up_first, down_last):
    """Two routes that share links 1 and 2, with route 0's curves given at the segment's ends."""
    sound = ([0.0, 0.0, 2.0, 2.0], [0.0, 0.0, 0.0, 2.0])
    up, down = {}, {}
    for link in (1, 2):
        for i in (0, 1):
            up[(link, i)], down[(link, i)] = list(sound[0]), list(sound[1])
    up[(1, 0)] = list(up_first)
    down[(1, 0)] = list(up_first)
    up[(2, 0)] = list(down_last)
    down[(2, 0)] = list(down_last)
    cc = CommodityCurves(links=[1, 2], n_routes=2, up=up, down=down)
    routes = [Route(origin=0, dest=0, nodes=[], links=[1, 2]) for _ in range(2)]
    return cc, routes


def test_a_segment_that_releases_more_than_entered_it_is_refused():
    # Each link alone is sound, but route 0 leaves link 2 with 3 vehicles
    # after only 2 entered link 1.
    cc, r = two_link_segment([0.0, 2.0, 2.0, 2.0], [0.0, 0.0, 3.0, 3.0])
    with pytest.raises(ValueError, match="segment"):
        fifo_order_bounds(cc, r)


def test_a_sound_two_link_segment_is_read():
    cc, r = two_link_segment([0.0, 2.0, 2.0, 2.0], [0.0, 0.0, 2.0, 2.0])
    near(fifo_order_bounds(cc, r).per_pair[(0, 1)].comparable_veh2, 4.0, "settled mass")


def test_traffic_that_enters_in_step_0_is_not_tied_with_step_1():
    # Route A enters in step 0 and leaves in step 3, route B enters in step 1
    # and leaves in step 2. The counts order both ends, so the pair is crossed.
    a = ([1.0, 1.0, 1.0, 1.0], [0.0, 0.0, 0.0, 1.0])
    b = ([0.0, 1.0, 1.0, 1.0], [0.0, 0.0, 1.0, 1.0])
    lo, hi = lo_hi([a, b])
    near(lo, 1.0, "lower")
    near(hi, 1.0, "upper")
