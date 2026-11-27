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
