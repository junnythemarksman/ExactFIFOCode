"""Growth of the number of traffic components on Sioux Falls, pinned to the reference run.

The peak population, the step it falls on and the growth attributed to release
boundaries and to junctions over 500 steps must equal the reference values
exactly. This is the largest whole-network check of the exact engine here and
is marked slow.
"""
from __future__ import annotations

import pytest

from exactfifo.discretize import build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import sioux_falls
from exactfifo.scenarios.sioux_falls import expected as exp


@pytest.mark.skipif(not sioux_falls.available(), reason="run python scripts/fetch_sioux_falls.py first")
@pytest.mark.slow
def test_sioux_falls_growth_pins():
    net, demand = sioux_falls.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    _, report = ExactFifoCtm().load_growth(
        g, demand, routes, LoadParams(sioux_falls.NUM_STEPS_GROWTH), CollectingSink()
    )
    assert report.accounting_closes()
    peak = max(tg.population for tg in report.per_tick)
    # The last step that reaches the peak, as a maximum by key that keeps the last tie.
    peak_tick = [tg.tick for tg in report.per_tick if tg.population == peak][-1]
    assert peak == exp.PEAK_POPULATION
    assert peak_tick == exp.PEAK_TICK
    assert report.tick_vs_node() == (exp.TICK_BOUNDARY_DELTA, exp.NODE_DELTA)
