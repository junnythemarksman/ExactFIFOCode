"""Sioux Falls input checks. Skipped until scripts/fetch_sioux_falls.py has been run."""
from __future__ import annotations

import pytest

from exactfifo._numerics import left_fold_sum
from exactfifo.discretize import build_cell_graph
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import sioux_falls

pytestmark = pytest.mark.skipif(
    not sioux_falls.available(), reason="run scripts/fetch_sioux_falls.py to fetch the data"
)


def test_derived_inputs_match_published_facts():
    net, demand = sioux_falls.build()
    g = build_cell_graph(net)
    assert len(g.cells) == sioux_falls.expected.CELLS == 676
    assert len(routes_for_demand(net, demand)) == sioux_falls.expected.ROUTES == 528
    veh = left_fold_sum(v for e in demand.entries for v in e.per_period)
    assert abs(veh - 36060.0) < 0.5
