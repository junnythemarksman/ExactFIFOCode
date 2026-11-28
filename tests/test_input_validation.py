"""Input validation and route sanity checks at the preparation layer."""
from __future__ import annotations

import math

import pytest

from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.discretize import DiscretizeParams
from exactfifo.loader import LoadParams
from exactfifo.network import Link, Network, Node, NodeKind, SelfLoopLink


def n(id: int, kind: NodeKind = NodeKind.REGULAR) -> Node:
    return Node(id, 0.0, 0.0, kind)


def lk(id, s, e, dummy=False, spd=40.0, length=1000.0, cap=1800.0) -> Link:
    return Link(id, s, e, 400.0, 20.0, dummy, spd, length, 135.0, cap)


# Network.


def test_network_rejects_self_loop_link():
    with pytest.raises(SelfLoopLink, match="link 7 starts and ends at node 1"):
        Network([n(1), n(2)], [lk(1, 1, 2), lk(7, 1, 1)])


# Discretization.


@pytest.mark.parametrize("tick", [0.0, -30.0, math.inf, math.nan])
def test_discretize_params_reject_bad_clock_tick(tick):
    with pytest.raises(ValueError, match="clock_tick_s must be finite and above 0"):
        DiscretizeParams(clock_tick_s=tick)


# Demand and load parameters.


@pytest.mark.parametrize("bad", [-1.0, math.nan, math.inf, -math.inf])
def test_od_demand_rejects_bad_amounts(bad):
    with pytest.raises(ValueError, match="demand 100->105 period 1 must be finite and at least 0"):
        OdDemand(100, 105, [1.0, bad])


def test_demand_profile_rejects_entry_changed_after_construction():
    e = OdDemand(100, 105, [1.0])
    e.per_period.append(-2.0)
    with pytest.raises(ValueError, match="period 1"):
        DemandProfile([e])


def test_od_demand_accepts_zero_and_negative_zero():
    assert OdDemand(100, 105, [0.0, -0.0, 3]).per_period == [0.0, -0.0, 3]


@pytest.mark.parametrize("bad", [-1, 2.0, True, "3", None])
def test_load_params_reject_bad_num_steps(bad):
    with pytest.raises(ValueError, match="num_steps must be an int of at least 0"):
        LoadParams(bad)


def test_load_params_accept_zero():
    assert LoadParams(0).num_steps == 0

