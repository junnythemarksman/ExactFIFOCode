"""Tests for the slice score."""
import pytest

from exactfifo.chunks import Chunk, ChunkCurves, RouteChunks
from exactfifo.metrics.slice_score import fifo_deviation_chunks


def ch(t, pr):
    return Chunk(total=t, per_route=list(pr))


def curves(rc):
    return ChunkCurves(links=[7], n_routes=2, per_link={7: rc})


def test_identical_tail_head_reads_zero():
    rc = RouteChunks(
        tail=[ch(10.0, [(0, 10.0)]), ch(10.0, [(1, 10.0)])],
        head=[ch(10.0, [(0, 10.0)]), ch(10.0, [(1, 10.0)])],
    )
    assert fifo_deviation_chunks(curves(rc), 0.5).network_max < 1e-9


def test_straddle_split_bounded_by_mixed_chunk_width():
    """A 6-vehicle mixed chunk across the route boundary reads (6 * 0.5) / 20 = 0.15."""
    rc = RouteChunks(
        tail=[ch(10.0, [(0, 10.0)]), ch(10.0, [(1, 10.0)])],
        head=[ch(7.0, [(0, 7.0)]), ch(6.0, [(0, 3.0), (1, 3.0)]), ch(7.0, [(1, 7.0)])],
    )
    d = fifo_deviation_chunks(curves(rc), 0.5).network_max
    assert abs(d - 0.15) < 1e-9
    assert d < 0.2


def test_fully_mixed_head_reads_positive():
    rc = RouteChunks(
        tail=[ch(10.0, [(0, 10.0)]), ch(10.0, [(1, 10.0)])],
        head=[ch(10.0, [(0, 5.0), (1, 5.0)]), ch(10.0, [(0, 5.0), (1, 5.0)])],
    )
    assert fifo_deviation_chunks(curves(rc), 0.5).network_max > 0.2


def test_links_without_tail_or_volume_are_skipped():
    c = ChunkCurves(
        links=[7, 8, 9],
        n_routes=1,
        per_link={7: RouteChunks(tail=[], head=[ch(1.0, [(0, 1.0)])]), 8: RouteChunks()},
    )
    dev = fifo_deviation_chunks(c, 0.5)
    assert dev.per_link == {} and dev.network_max == 0.0 and dev.network_mean == 0.0


@pytest.mark.parametrize("dv", [0.0, -0.5, float("nan"), float("inf")])
def test_spacing_must_be_positive_and_finite(dv):
    rc = RouteChunks(tail=[ch(10.0, [(0, 10.0)])], head=[ch(10.0, [(0, 10.0)])])
    with pytest.raises(ValueError, match="dv"):
        fifo_deviation_chunks(curves(rc), dv)


@pytest.mark.parametrize("total", [float("nan"), float("inf"), -1.0])
def test_chunk_totals_that_are_negative_or_not_finite_are_refused(total):
    # A NaN total once made the sampling loop run forever.
    rc = RouteChunks(tail=[ch(10.0, [(0, 10.0)])], head=[ch(total, [(0, 10.0)])])
    with pytest.raises(ValueError, match="chunk total"):
        fifo_deviation_chunks(curves(rc), 0.5)


def _scan_score(rc, n_routes, dv):
    """The slice score of one link by a fresh linear scan per sample, as first written."""

    def share_at(chunks, v):
        prefix = [0.0]
        for c in chunks:
            prefix.append(prefix[-1] + c.total)
        k = len(chunks) - 1
        for i in range(len(chunks)):
            if prefix[i] < v and v <= prefix[i + 1] + 1e-9:
                k = i
                break
        shares = [0.0] * n_routes
        if chunks[k].total > 0.0:
            for r, amount in chunks[k].per_route:
                if r < n_routes:
                    shares[r] = amount / chunks[k].total
        return shares

    g = -0.0
    for c in rc.head:
        g += c.total
    acc, k = 0.0, 1
    while dv * k <= g + 1e-9:
        tv = -0.0
        for t, h in zip(share_at(rc.tail, dv * k), share_at(rc.head, dv * k)):
            tv += abs(t - h)
        acc += 0.5 * tv * dv
        k += 1
    return acc / g


def test_cursor_gives_the_same_bits_as_a_linear_scan():
    import random

    rng = random.Random(7)
    for _ in range(200):
        def chunks(n):
            out = []
            for _ in range(n):
                a, b = rng.choice([0.0, rng.uniform(0, 3)]), rng.uniform(0, 3)
                out.append(ch(a + b, [(0, a), (1, b)]))
            return out

        rc = RouteChunks(tail=chunks(rng.randint(1, 8)), head=chunks(rng.randint(1, 8)))
        for dv in (0.5, 0.37, 0.05):
            got = fifo_deviation_chunks(curves(rc), dv).per_link[7].composition_tv
            assert got == _scan_score(rc, 2, dv)
