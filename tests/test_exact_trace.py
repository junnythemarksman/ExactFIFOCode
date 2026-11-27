"""Checks of the rounds at a general intersection, read from the ``calc.exactfifo`` trace.

The worked case is one time step of the general intersection of test network
3, node 3. Its approach cells are 3 (in-link 1) and 7 (in-link 2). Out-link 3
is open (15 vehicles per time step) and out-link 4 is capped at 1 vehicle per
time step. At engine step 35 (the paper's time step 36) the front of cell 3 is
1 vehicle bound for out-link 4, then a component of 8 bound for out-link 4,
then traffic bound for out-link 3. Round 1 offers 15 vehicles and the sharing
grants 1 at out-link 4 and 6 at out-link 3. The front vehicle leaves whole,
the component of 8 then finds no capacity left at out-link 4, so the release
stops at 1 vehicle. Round 2 offers nothing and the loop ends.

The Sioux Falls run checks that rounds there do share a full out-cell among
in-cells and that the fallback never runs. It takes about 25 seconds and is
marked slow.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager

import pytest

from exactfifo.discretize import build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import sioux_falls, network_3

EPS = 1e-9
SHARE = "combined round out-cell demand"
ROUNDS = "combined-node rounds"
RESCUE = "combined-node: no rescuable front, legitimate FIFO block, partial emission"


class _Capture(logging.Handler):
    def __init__(self, keep=None) -> None:
        super().__init__(logging.DEBUG)
        self.events: list[tuple[str, dict]] = []
        self.keep = keep

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if self.keep is None or msg in self.keep:
            self.events.append((msg, dict(getattr(record, "fields", {}))))


@contextmanager
def captured(keep=None):
    log = logging.getLogger("calc.exactfifo")
    h = _Capture(keep)
    old_level, old_prop = log.level, log.propagate
    log.addHandler(h)
    log.setLevel(logging.DEBUG)
    log.propagate = False
    try:
        yield h.events
    finally:
        log.removeHandler(h)
        log.setLevel(old_level)
        log.propagate = old_prop


def run_network_3(num_steps: int, keep=None):
    net, demand = network_3.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    with captured(keep) as events:
        ExactFifoCtm().load(g, net, demand, routes, LoadParams(num_steps), CollectingSink())
    return events


def events_of_tick(events, tick):
    """The events of one step: those after the mass balance of step ``tick - 1`` and before its own."""
    current = []
    for msg, f in events:
        if msg == "mass balance":
            if f["t"] == tick:
                return current
            current = []
        else:
            current.append((msg, f))
    raise AssertionError(f"step {tick} never closed")


def with_msg(events, msg):
    return [f for m, f in events if m == msg]


def test_rounds_at_the_general_intersection_match_the_worked_case():
    tick = 35
    evs = events_of_tick(run_network_3(tick + 1), tick)
    offers = with_msg(evs, "combined round offer/partition")
    assert len(offers) == 1, "only cell 3 offers, and only in round 1"
    o = offers[0]
    assert o["round"] == 1 and o["in_cell"] == 3
    assert abs(o["offer"] - 15.0) < EPS and abs(o["share_sum"] - 7.0) < EPS
    # The offer of 15 splits 9 for out-link 4 and 6 for out-link 3. Cell 3 is the
    # only feeder, so its grants are min(9, 1) = 1 at out-link 4 and min(6, 15) = 6
    # at out-link 3, which add up to the share sum of 7.
    g = build_cell_graph(network_3.build()[0])
    out3, out4 = g.first_cell_of(3), g.first_cell_of(4)
    shares = {f["out_cell"]: f for f in with_msg(evs, SHARE) if f["round"] == 1}
    assert abs(shares[out4]["demand_sum"] - 9.0) < EPS and abs(shares[out4]["recv"] - 1.0) < EPS
    assert abs(shares[out3]["demand_sum"] - 6.0) < EPS and abs(shares[out3]["recv"] - 15.0) < EPS
    assert shares[out4]["n_demanding"] == 1 and shares[out3]["n_demanding"] == 1
    decisions = [(f["x_g"], f["f"]) for f in with_msg(evs, "diverge group blocking decision")]
    assert len(decisions) == 2
    assert abs(decisions[0][0] - 1.0) < EPS and abs(decisions[0][1] - 1.0) < EPS
    assert abs(decisions[1][0] - 8.0) < EPS and abs(decisions[1][1] - 0.0) < EPS
    emits = with_msg(evs, "combined round emit")
    assert len(emits) == 1 and emits[0]["in_cell"] == 3 and abs(emits[0]["emitted"] - 1.0) < EPS
    rounds = with_msg(evs, ROUNDS)
    assert len(rounds) == 1 and rounds[0]["rounds"] == 2


def test_the_reported_run_never_reaches_the_fallback():
    events = run_network_3(network_3.NUM_STEPS)
    rounds = [f["rounds"] for f in with_msg(events, ROUNDS)]
    assert len(rounds) == network_3.NUM_STEPS
    assert max(rounds) == 2
    assert not with_msg(events, RESCUE)


def test_the_reported_run_never_shares_an_out_cell():
    events = run_network_3(network_3.NUM_STEPS)
    rows = with_msg(events, SHARE)
    assert rows
    assert not [f for f in rows if f["n_demanding"] >= 2]


def test_trace_off_changes_nothing():
    net, demand = network_3.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    a, b = CollectingSink(), CollectingSink()
    ExactFifoCtm().load(g, net, demand, routes, LoadParams(network_3.NUM_STEPS), a)
    with captured():
        ExactFifoCtm().load(g, net, demand, routes, LoadParams(network_3.NUM_STEPS), b)
    assert [[(c.occupancy, c.inflow, c.outflow) for c in s.cells] for s in a.steps] == [
        [(c.occupancy, c.inflow, c.outflow) for c in s.cells] for s in b.steps
    ]


@pytest.mark.skipif(not sioux_falls.available(), reason="run python scripts/fetch_sioux_falls.py first")
@pytest.mark.slow
def test_sioux_falls_shares_full_out_cells_without_the_fallback():
    net, demand = sioux_falls.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    with captured({SHARE, ROUNDS, RESCUE}) as events:
        ExactFifoCtm().load(g, net, demand, routes, LoadParams(sioux_falls.NUM_STEPS_DEVIATION), CollectingSink())
    share = with_msg(events, SHARE)
    full_shared = sum(1 for f in share if f["n_demanding"] >= 2 and f["demand_sum"] > f["recv"] + EPS)
    road_shared = sum(1 for f in share if f["n_road_demanding"] >= 2 and f["demand_sum"] > f["recv"] + EPS)
    assert road_shared == 148
    assert full_shared == 202
    rounds = [f["rounds"] for f in with_msg(events, ROUNDS)]
    assert rounds and max(rounds) == 3
    assert max(rounds) <= 4
    assert not with_msg(events, RESCUE)
