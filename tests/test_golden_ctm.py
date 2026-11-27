"""Parity of the cell graph, the routes and both CTM variants with the reference traces.

On test networks 1 and 3 every cell has at most two routes, so every sum whose
order is not fixed by the reference implementation is still exact, and all
values match bit for bit.

On test network 2 the proportional CTM holds up to four routes per cell. The
reference implementation sums the occupancy of the routes bound for one
out-cell (which sets the junction fractions) and the per-cell inflow and
outflow totals in hash-map order, which changes from run to run. This port sums
them in ascending route order, so those values and everything downstream of
them agree within 1e-9 instead of exactly. The aggregate CTM, the cell graph
and the routes still match exactly there.
"""
from __future__ import annotations

import math

import pytest

import golden_io as G
from exactfifo.aggregate_ctm import AggregateCtm
from exactfifo.discretize import build_cell_graph
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.proportional_ctm import ProportionalCtm
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import test_network_1, test_network_2, test_network_3

HASH_ORDER_TOL = 1e-9


def scenario(name):
    if name == "test_network_1":
        net, d = test_network_1.build()
        return net, d, routes_for_demand(net, d)
    if name == "test_network_3":
        net, d = test_network_3.build()
        return net, d, routes_for_demand(net, d)
    net, routes, d = test_network_2.build(test_network_2.Cfg.faithful(False))
    return net, d, routes


NAMES = ["test_network_1", "test_network_3", "test_network_2_t100"]


@pytest.fixture(scope="module", params=NAMES)
def case(request):
    name = request.param
    doc = G.load(name)
    net, demand, routes = scenario(name)
    g = build_cell_graph(net)
    return name, doc, net, demand, routes, g


def same(a: float, b: float) -> bool:
    return a == b or (math.isnan(a) and math.isnan(b))


def test_cell_graph_matches(case):
    _, doc, _, _, _, g = case
    gg = doc["graph"]
    assert g.clock_tick_s == gg["clock_tick_s"]
    assert len(g.cells) == len(gg["cells"])
    for c, e in zip(g.cells, gg["cells"]):
        assert c.id == e["id"]
        assert c.link == e["link"]
        assert c.index_in_link == e["index_in_link"]
        assert c.kind.value == e["kind"]
        assert same(c.n_max, G._num(e["n_max"]))
        assert same(c.q_max, G._num(e["q_max"]))
        assert c.is_dummy == e["is_dummy"]
    assert g.succ == gg["succ"]
    assert g.pred == gg["pred"]


def test_routes_match(case):
    _, doc, _, _, routes, _ = case
    assert [
        {"origin": r.origin, "dest": r.dest, "nodes": r.nodes, "links": r.links} for r in routes
    ] == doc["routes"]


def compare_steps(got, want, tol):
    assert len(got) == len(want)
    worst = 0.0
    for t, (a, b) in enumerate(zip(got, want)):
        for key, attr in (("occ", "occupancy"), ("inflow", "inflow"), ("outflow", "outflow")):
            vals = [getattr(cs, attr) for cs in a.cells]
            assert len(vals) == len(b[key])
            for c, (x, y) in enumerate(zip(vals, b[key])):
                if tol == 0.0:
                    assert same(x, y), f"t={t} {key} cell {c}: {x!r} != {y!r}"
                else:
                    d = abs(x - y)
                    worst = max(worst, d)
                    assert d <= tol, f"t={t} {key} cell {c}: {x!r} vs {y!r}"
    return worst


def test_aggregate_matches_exactly(case):
    _, doc, net, demand, routes, g = case
    sink = CollectingSink()
    summ = AggregateCtm().load(g, net, demand, routes, LoadParams(doc["num_steps"]), sink)
    compare_steps(sink.steps, G.steps(doc, "aggregate"), 0.0)
    assert summ.cumulative_injected == G._num(doc["aggregate"]["injected"])
    assert summ.cumulative_exited == G._num(doc["aggregate"]["exited"])


def test_proportional_matches(case):
    name, doc, _, demand, routes, g = case
    tol = HASH_ORDER_TOL if name == "test_network_2_t100" else 0.0
    sink = CollectingSink()
    summ, cc = ProportionalCtm().load_commodity(
        g, demand, routes, LoadParams(doc["num_steps"]), doc["links"], sink
    )
    compare_steps(sink.steps, G.steps(doc, "proportional"), tol)
    want = G.curves(doc, "proportional")
    assert cc.links == want.links and cc.n_routes == want.n_routes
    for field in ("up", "down", "total_up", "total_down"):
        got_d, want_d = getattr(cc, field), getattr(want, field)
        assert set(got_d) == set(want_d), field
        for k in want_d:
            if tol == 0.0:
                assert got_d[k] == want_d[k], (field, k)
            else:
                assert all(abs(x - y) <= tol for x, y in zip(got_d[k], want_d[k])), (field, k)
    inj, ex = G._num(doc["proportional"]["injected"]), G._num(doc["proportional"]["exited"])
    assert summ.cumulative_injected == inj
    if tol == 0.0:
        assert summ.cumulative_exited == ex
    else:
        assert abs(summ.cumulative_exited - ex) <= tol
