"""Tests for the chunk builder and the per-step adapter."""
from types import SimpleNamespace

from exactfifo.chunks import ChunkCurvesBuilder, commodity_to_chunks
from exactfifo.curves import CommodityCurves


def test_adapter_makes_one_chunk_per_nonzero_tick():
    cc = CommodityCurves(
        links=[5],
        n_routes=2,
        up={(5, 0): [0.0, 2.0, 2.0, 3.0], (5, 1): [0.0, 0.0, 0.0, 2.0]},
        down={(5, 0): [0.0, 0.0, 2.0, 3.0], (5, 1): [0.0, 0.0, 0.0, 2.0]},
        total_up={5: [0.0, 2.0, 2.0, 5.0]},
        total_down={5: [0.0, 0.0, 2.0, 5.0]},
    )
    rc = commodity_to_chunks(cc).per_link[5]
    assert len(rc.tail) == 2
    assert abs(rc.tail[0].total - 2.0) < 1e-9
    assert abs(rc.tail[1].total - 3.0) < 1e-9
    t1 = dict(rc.tail[1].per_route)
    assert abs(t1[0] - 1.0) < 1e-9 and abs(t1[1] - 2.0) < 1e-9
    assert len(rc.head) == 2
    assert abs(rc.head[0].total - 2.0) < 1e-9


def test_adapter_handles_shorter_down_series_without_error():
    cc = CommodityCurves(
        links=[7],
        n_routes=1,
        up={(7, 0): [0.0, 1.0, 2.0, 4.0]},
        down={(7, 0): [0.0, 3.0]},
        total_up={7: [0.0, 1.0, 2.0, 4.0]},
        total_down={7: [0.0, 3.0]},
    )
    rc = commodity_to_chunks(cc).per_link[7]
    assert len(rc.tail) == 3
    assert len(rc.head) == 1
    assert abs(rc.head[0].total - 3.0) < 1e-9


def _graph():
    """Stand-in cell graph: dummy link 11 (one cell), link 1 (three cells), dummy link 12."""
    spec = [(11, 0, True), (1, 0, False), (1, 1, False), (1, 2, False), (12, 0, True)]
    cells = [
        SimpleNamespace(id=i, link=l, index_in_link=k, is_dummy=d, kind="Middle", n_max=1.0, q_max=1.0)
        for i, (l, k, d) in enumerate(spec)
    ]
    return SimpleNamespace(clock_tick_s=30.0, cells=cells, succ=[], pred=[])


def test_builder_records_group_chunks_in_order():
    g = _graph()
    f1, l1 = 1, 3
    b = ChunkCurvesBuilder(g, [1], 2)
    b.on_arrival(f1, [(0, 3.0)])
    b.on_arrival(f1, [(1, 4.0)])
    b.on_departure(l1, [(0, 3.0)])
    b.on_arrival(f1, [(0, 0.0)])  # total 0, skipped
    b.on_arrival(2, [(0, 5.0)])  # middle cell, ignored
    b.on_departure(f1, [(0, 5.0)])  # first cell is not the last cell, ignored
    ch = b.finish()
    rc = ch.per_link[1]
    assert len(rc.tail) == 2
    assert abs(rc.tail[0].total - 3.0) < 1e-9
    assert abs(rc.tail[1].total - 4.0) < 1e-9
    assert len(rc.head) == 1
    assert ch.links == [1] and ch.n_routes == 2


def test_builder_one_cell_link_is_both_first_and_last():
    b = ChunkCurvesBuilder(_graph(), [11, 1], 1)
    b.on_arrival(0, [(0, 2.0)])
    b.on_departure(0, [(0, 2.0)])
    ch = b.finish()
    assert len(ch.per_link[11].tail) == 1 and len(ch.per_link[11].head) == 1
    assert ch.per_link[1].tail == [] and ch.per_link[1].head == []


def test_adapter_carries_increases_below_the_threshold_forward():
    # Each step adds 6e-13, below the 1e-12 threshold. The increases add up
    # until they pass it, so no flow is dropped for good.
    vals = [0.0, 6e-13, 1.2e-12, 1.8e-12, 2.4e-12]
    cc = CommodityCurves(
        links=[5], n_routes=1, up={(5, 0): vals}, down={(5, 0): vals},
        total_up={5: vals}, total_down={5: vals},
    )
    rc = commodity_to_chunks(cc).per_link[5]
    assert [c.total for c in rc.tail] == [1.2e-12, 2.4e-12 - 1.2e-12]
    assert sum(c.total for c in rc.tail) == vals[-1]
