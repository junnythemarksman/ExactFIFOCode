"""Published values of the metrics on the reference traces of test networks 1 and 3.

Each value is checked twice. The first check uses the published value and
tolerance of the reference scenario. The second compares the bits with the
value the reference command-line tool prints for the same run.
"""
import pytest

import golden_io
from exactfifo.chunks import commodity_to_chunks
from exactfifo.metrics.link_score import fifo_deviation
from exactfifo.metrics.pair_count import fifo_order_bounds
from exactfifo.metrics.slice_score import fifo_deviation_chunks
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.routing import Route, routes_for_demand
from exactfifo.scenarios import test_network_3

TOL_4DP = 5e-5
TOL_PAIRS = 1e-3
DV = 0.5


def _routes(doc):
    return [Route(origin=r["origin"], dest=r["dest"], nodes=list(r["nodes"]), links=list(r["links"])) for r in doc["routes"]]


@pytest.fixture(scope="module")
def net1():
    return golden_io.load("test_network_1")


@pytest.fixture(scope="module")
def net3():
    return golden_io.load("test_network_3")


@pytest.mark.parametrize(
    "variant,pin,bits",
    [
        ("exact", 0.0178, 0.017797939020309073),
        ("afifo", 0.0178, 0.017797939020309073),
        ("proportional", 0.1525, 0.15245986328744487),
    ],
)
def test_network_1_link_3_link_score(net1, variant, pin, bits):
    tick = net1["graph"]["clock_tick_s"]
    assert tick == 30.0
    tv = fifo_deviation(golden_io.curves(net1, variant), DV, tick).per_link[3].composition_tv
    assert abs(tv - pin) <= TOL_4DP
    assert tv == bits


@pytest.mark.parametrize(
    "variant,pairs,upper,coverage,bits",
    [
        ("exact", 0.0, 41.5, 0.974063, (0.0, 41.5, 0.9740625)),
        ("afifo", 0.0, 41.5, 0.974063, (0.0, 41.5, 0.9740625)),
        (
            "proportional",
            452.8516,
            522.6038,
            0.956405,
            (452.85156954753916, 522.6038180768446, 0.9564048446691839),
        ),
    ],
)
def test_network_1_pair_count(net1, variant, pairs, upper, coverage, bits):
    b = fifo_order_bounds(golden_io.curves(net1, variant), _routes(net1))
    assert abs(b.network_lower_veh2 - pairs) <= TOL_PAIRS
    assert abs(b.network_upper_veh2 - upper) <= TOL_PAIRS
    assert abs(b.coverage() - coverage) <= TOL_4DP
    assert (b.network_lower_veh2, b.network_upper_veh2, b.coverage()) == bits


@pytest.mark.parametrize(
    "variant,pvp,vpu,gamma",
    [("proportional", 28.30, 32.66, 4.36), ("exact", 0.0, 2.59, 2.59), ("afifo", 0.0, 2.59, 2.59)],
)
def test_network_1_pvp_vpu_match_the_paper_table(net1, variant, pvp, vpu, gamma):
    """The paper's table gives PVP, VPU and their difference in percent to two decimals."""
    b = fifo_order_bounds(golden_io.curves(net1, variant), _routes(net1))
    assert abs(100.0 * b.pvp - pvp) <= 0.005
    assert abs(100.0 * b.vpu - vpu) <= 0.005
    assert abs(100.0 * (b.vpu - b.pvp) - gamma) <= 0.005 + 1e-12
    assert abs((b.vpu - b.pvp) - b.tied_share) < 1e-12


def test_network_3_link_1_slice_score_on_proportional_steps(net3):
    cc = golden_io.curves(net3, "proportional")
    tv = fifo_deviation_chunks(commodity_to_chunks(cc), DV).per_link[1].composition_tv
    assert abs(tv - 0.3831) <= TOL_4DP
    assert tv == 0.3831304855633998


def test_network_3_link_1_slice_score_on_exact_engine_chunks():
    """The exact engine's own chunks of link 1 keep FIFO order, so the slice score is 0 within 1e-9."""
    net, demand = test_network_3.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    _, ch = ExactFifoCtm().load_chunks(
        g, demand, routes, LoadParams(test_network_3.NUM_STEPS), test_network_3.LINKS, CollectingSink()
    )
    tv = fifo_deviation_chunks(ch, DV).per_link[1].composition_tv
    assert tv < 1e-9


def test_network_2_metrics_run_and_bracket():
    doc = golden_io.load("test_network_2_t100")
    for variant in ("proportional", "exact", "afifo"):
        cc = golden_io.curves(doc, variant)
        b = fifo_order_bounds(cc, _routes(doc))
        assert -1e-9 <= b.network_lower_veh2 <= b.network_upper_veh2 + 1e-9
        dev = fifo_deviation(cc, DV, doc["graph"]["clock_tick_s"])
        assert 0.0 <= dev.network_max <= 1.0 + 1e-9
        sl = fifo_deviation_chunks(commodity_to_chunks(cc), DV)
        assert 0.0 <= sl.network_max <= 1.0 + 1e-9
