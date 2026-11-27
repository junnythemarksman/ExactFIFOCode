"""Parity of the exact engine and the A-FIFO model with the reference traces.

Every per-step cell value, every curve value, the injected and exited totals
and the solution record are compared for exact equality. Floats are also
compared by sign, so that ``-0.0`` and ``0.0`` are told apart. No value in the
exact engine depends on a summation order that the reference implementation
leaves open, so no tolerance is needed on any of the three networks.
"""
from __future__ import annotations

import math

import pytest

import golden_io as G
from exactfifo.afifo_ctm import AFifoCtm
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from test_golden_ctm import NAMES, scenario

ENGINES = {"exact": ExactFifoCtm, "afifo": AFifoCtm}


def same(a: float, b: float) -> bool:
    """Equal values with equal signs, or both NaN."""
    if isinstance(a, float) and math.isnan(a):
        return isinstance(b, float) and math.isnan(b)
    return a == b and math.copysign(1.0, a) == math.copysign(1.0, b)


@pytest.fixture(scope="module", params=NAMES)
def case(request):
    name = request.param
    doc = G.load(name)
    net, demand, routes = scenario(name)
    return name, doc, demand, routes, build_cell_graph(net)


@pytest.fixture(scope="module", params=list(ENGINES))
def run(request, case):
    name, doc, demand, routes, g = case
    variant = request.param
    sink = CollectingSink()
    summ, cc = ENGINES[variant]().load_commodity(g, demand, routes, LoadParams(doc["num_steps"]), doc["links"], sink)
    return variant, doc, sink, summ, cc


def test_steps_match(run):
    variant, doc, sink, _, _ = run
    want = G.steps(doc, variant)
    assert len(sink.steps) == len(want)
    for t, (a, b) in enumerate(zip(sink.steps, want)):
        assert a.time == t
        for key, attr in (("occ", "occupancy"), ("inflow", "inflow"), ("outflow", "outflow")):
            vals = [getattr(cs, attr) for cs in a.cells]
            assert len(vals) == len(b[key])
            for c, (x, y) in enumerate(zip(vals, b[key])):
                assert same(x, y), f"{variant} t={t} {key} cell {c}: {x!r} != {y!r}"


def test_curves_match(run):
    variant, doc, _, _, cc = run
    want = G.curves(doc, variant)
    assert cc.links == want.links and cc.n_routes == want.n_routes
    for fld in ("up", "down", "total_up", "total_down"):
        got_d, want_d = getattr(cc, fld), getattr(want, fld)
        assert set(got_d) == set(want_d), fld
        for k in want_d:
            assert len(got_d[k]) == len(want_d[k])
            assert all(same(x, y) for x, y in zip(got_d[k], want_d[k])), (fld, k)


def test_totals_match(run):
    variant, doc, _, summ, _ = run
    assert same(summ.cumulative_injected, G._num(doc[variant]["injected"]))
    assert same(summ.cumulative_exited, G._num(doc[variant]["exited"]))
    assert summ.num_steps == doc["num_steps"]


@pytest.mark.parametrize("name", ["test_network_1", "test_network_3"])
def test_solution_record_matches(name):
    doc = G.load(name)
    net, demand, routes = scenario(name)
    g = build_cell_graph(net)
    _, rec = ExactFifoCtm().load_lineage(g, demand, routes, LoadParams(doc["num_steps"]), doc["links"], CollectingSink())
    want = G.record(doc)

    assert len(rec.groups) == len(want.groups)
    for a, b in zip(rec.groups, want.groups):
        assert (a.id, a.tick, a.cell, a.cause) == (b.id, b.tick, b.cell, b.cause)
        assert len(a.per_route) == len(b.per_route)
        for (ra, ma), (rb, mb) in zip(a.per_route, b.per_route):
            assert ra == rb and same(ma, mb), (a.id, a.per_route, b.per_route)

    assert len(rec.edges) == len(want.edges)
    for a, b in zip(rec.edges, want.edges):
        assert (a.parent, a.child, a.cause, a.tick, a.cell, a.g) == (b.parent, b.child, b.cause, b.tick, b.cell, b.g)
        assert same(a.phi, b.phi) and same(a.parent_mass, b.parent_mass), (a, b)

    assert len(rec.terminals) == len(want.terminals)
    for a, b in zip(rec.terminals, want.terminals):
        assert (a.id, a.tick, a.cause) == (b.id, b.tick, b.cause)
        assert same(a.mass, b.mass), (a, b)

    assert rec.links == want.links
    assert set(rec.per_link) == set(want.per_link)
    for link, seq in want.per_link.items():
        got = rec.per_link[link]
        for side in ("tail", "head"):
            ga, wa = getattr(got, side), getattr(seq, side)
            assert len(ga) == len(wa), (link, side)
            for (ia, ma), (ib, mb) in zip(ga, wa):
                assert ia == ib and same(ma, mb), (link, side, ia, ib, ma, mb)


@pytest.mark.parametrize("name", ["test_network_1", "test_network_3"])
def test_chunks_match(name):
    num_steps, want = G.exact_chunks(name)
    net, demand, routes = scenario(name)
    g = build_cell_graph(net)
    _, ch = ExactFifoCtm().load_chunks(g, demand, routes, LoadParams(num_steps), want.links, CollectingSink())
    assert ch.links == want.links and ch.n_routes == want.n_routes
    assert set(ch.per_link) == set(want.per_link)
    for link, rc in want.per_link.items():
        for side in ("tail", "head"):
            got, exp = getattr(ch.per_link[link], side), getattr(rc, side)
            assert len(got) == len(exp), (link, side)
            for a, b in zip(got, exp):
                assert same(a.total, b.total), (link, side, a, b)
                assert len(a.per_route) == len(b.per_route)
                assert all(ra == rb and same(ma, mb) for (ra, ma), (rb, mb) in zip(a.per_route, b.per_route))
