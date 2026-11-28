"""Tests of the second-stage solution checks.

The unit tests run the aggregate CTM on a one-link corridor and plant a single
defect in its step records. The golden tests run the checks on the reference
step records of all four model variants. The planted-defect tests mutate a
copy of the exact engine's reference step records, or a copy of the cell
graph, the network or the curves for the three checks that read those, and
require that exactly the intended check fails.
"""
from __future__ import annotations

import copy
import dataclasses

import pytest

import golden_io as G
from exactfifo.aggregate_ctm import AggregateCtm
from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.discretize import DiscretizeParams, build_cell_graph
from exactfifo.flow import receiving, sending
from exactfifo.io_csv import read_demand_from, read_network_from
from exactfifo.loader import CellState, CollectingSink, LoadParams, StepState
from exactfifo.network import Link, Network, Node, NodeKind
from exactfifo.proportional_ctm import ProportionalCtm
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import sioux_falls, network_1, network_2, network_3
from exactfifo.verify.solution_checks import cell_flow_conservation, verify_solution
from test_ctm import LINKS_2Y, NODES_2Y

TOL = 1e-6
CHECK_NAMES = [
    "occupancy_bounds",
    "cell_flow_conservation",
    "flow_conservation",
    "flow_maximal",
    "merge_rule",
    "cfl",
    "inflow_breakdown",
]


def failed(v) -> set[str]:
    return {c.name for c in v.checks if not c.passed}


# ---------------------------------------------------------------- corridor unit tests


def mk(id, s, e, dummy):
    return Link(id, s, e, 400.0, 20.0, dummy, 40.0, 1000.0, 135.0, 1800.0)


def corridor():
    node = lambda id, kind: Node(id, 0.0, 0.0, kind)  # noqa: E731
    net = Network(
        [
            node(100, NodeKind.ORIGIN),
            node(1, NodeKind.REGULAR),
            node(2, NodeKind.REGULAR),
            node(105, NodeKind.DESTINATION),
        ],
        [mk(11, 100, 1, True), mk(1, 1, 2, False), mk(12, 2, 105, True)],
    )
    demand = DemandProfile([OdDemand(100, 105, [10.0] * 10)])
    return net, DiscretizeParams(), demand


def corridor_run():
    net, params, demand = corridor()
    g = build_cell_graph(net, params)
    sink = CollectingSink()
    AggregateCtm().load(g, net, demand, routes_for_demand(net, demand), LoadParams(30), sink)
    return net, params, g, sink


def test_clean_run_passes_all_checks():
    net, params, g, sink = corridor_run()
    v = verify_solution(sink.steps, g, net, params, None, TOL)
    assert v.overall, [c for c in v.checks if not c.passed]
    assert [c.name for c in v.checks] == CHECK_NAMES[:6]


def test_injected_overfill_is_flagged():
    net, params, g, sink = corridor_run()
    c = next(i for i, cell in enumerate(g.cells) if cell.n_max != float("inf"))
    sink.steps[5].cells[c].occupancy = g.cells[c].n_max + 100.0
    v = verify_solution(sink.steps, g, net, params, None, TOL)
    assert not v.overall
    occ = v.check("occupancy_bounds")
    assert not occ.passed and any(f.cell == c and f.tick == 5 for f in occ.failures)


def test_cell_flow_conservation_flags_injected_imbalance():
    net, params, g, sink = corridor_run()
    c = next(i for i, cell in enumerate(g.cells) if cell.n_max != float("inf"))
    sink.steps[6].cells[c].outflow += 50.0
    v = verify_solution(sink.steps, g, net, params, None, TOL)
    cfc = v.check("cell_flow_conservation")
    assert not cfc.passed and any(f.tick == 6 for f in cfc.failures)


def test_flow_conservation_flags_asymmetric_bookkeeping():
    net, params, g, sink = corridor_run()
    oc = g.junctions()[0].out_cells[0]
    sink.steps[5].cells[oc].inflow += 50.0
    v = verify_solution(sink.steps, g, net, params, None, TOL)
    fc = v.check("flow_conservation")
    assert not fc.passed and any(f.tick == 5 for f in fc.failures)


def test_flow_maximal_flags_wrong_outflow():
    net, params, g, sink = corridor_run()

    def carries_flow(c):
        if len(g.succ[c]) != 1 or g.is_sink(c) or g.cells[c].n_max == float("inf"):
            return False
        d = g.succ[c][0]
        if len(g.pred[d]) != 1:
            return False
        s = sending(sink.steps[5].cells[c].occupancy, g.cells[c].q_max)
        rr = receiving(sink.steps[5].cells[d].occupancy, g.cells[d].q_max, g.cells[d].n_max)
        return min(s, rr) > 1e-3

    c = next(c for c in range(len(g.cells)) if carries_flow(c))
    sink.steps[6].cells[c].outflow = 0.0
    v = verify_solution(sink.steps, g, net, params, None, TOL)
    fm = v.check("flow_maximal")
    assert not fm.passed and any(f.cell == c and f.tick == 6 for f in fm.failures)


def test_proportional_corridor_is_deterministic_and_passes():
    net, params, demand = corridor()
    g = build_cell_graph(net, params)
    routes = routes_for_demand(net, demand)
    links = [l.id for l in net.links() if not l.is_dummy]
    sink = CollectingSink()
    _, cc = ProportionalCtm().load_commodity(g, demand, routes, LoadParams(30), links, sink)
    v1 = verify_solution(sink.steps, g, net, params, cc, TOL)
    v2 = verify_solution(sink.steps, g, net, params, cc, TOL)
    assert v1.overall == v2.overall
    assert v1.overall, failed(v1)


# ---------------------------------------------------------------- golden step records


def scenario(name):
    if name == "test_network_1":
        net, d = network_1.build()
        return net, d, routes_for_demand(net, d)
    if name == "test_network_3":
        net, d = network_3.build()
        return net, d, routes_for_demand(net, d)
    net, routes, d = network_2.build(network_2.Cfg.faithful(False))
    return net, d, routes


def to_steps(golden_steps) -> list[StepState]:
    return [
        StepState(t, [CellState(o, i, x) for o, i, x in zip(s["occ"], s["inflow"], s["outflow"])])
        for t, s in enumerate(golden_steps)
    ]


@pytest.fixture(scope="module", params=["test_network_1", "test_network_3", "test_network_2_t100"])
def case(request):
    name = request.param
    doc = G.load(name)
    net, demand, routes = scenario(name)
    return name, doc, net, build_cell_graph(net)


@pytest.mark.parametrize("variant", G.VARIANTS)
def test_golden_variant_passes(case, variant):
    _, doc, net, g = case
    curves = G.curves(doc, variant) if "curves" in doc[variant] else None
    v = verify_solution(to_steps(G.steps(doc, variant)), g, net, DiscretizeParams(), curves, TOL)
    assert v.overall, {c.name: c.failures[:3] for c in v.checks if not c.passed}
    assert len(v.checks) == (7 if curves is not None else 6)


def test_report_is_deterministic(case):
    _, doc, net, g = case
    steps = to_steps(G.steps(doc, "exact"))
    curves = G.curves(doc, "exact")
    v1 = verify_solution(steps, g, net, DiscretizeParams(), curves, TOL)
    v2 = verify_solution(steps, g, net, DiscretizeParams(), curves, TOL)
    summary = lambda v: [(c.name, c.passed, len(c.failures)) for c in v.checks]  # noqa: E731
    assert v1.overall == v2.overall and summary(v1) == summary(v2)


# ---------------------------------------------------------------- planted defects
#
# Each planted defect changes the smallest thing that breaks one property and
# no other. Steps are mutated so the other checks still see a consistent
# record, which is why some defects move occupancy and flow together.


def golden_inputs(name):
    doc = G.load(name)
    net, _, _ = scenario(name)
    return net, build_cell_graph(net), to_steps(G.steps(doc, "exact")), G.curves(doc, "exact")


def plant_occupancy_bounds(net, g, steps, curves):
    # Lower every recorded occupancy of one dummy sink cell by 1 vehicle and
    # let 1 more vehicle leave it in step 0, so the per-cell balance still
    # holds from the empty start. When the sink is the last cell of a recorded
    # link, that link's total exit curve is raised by the same vehicle, so the
    # two recordings still agree. A sink's infinite jam occupancy gives it
    # infinite receiving flow, so only the sign of the occupancy is wrong.
    c = g.sink_cells[0]
    steps[0].cells[c].outflow += 1.0
    for s in steps:
        s.cells[c].occupancy -= 1.0
    for link in curves.links:
        if g.last_cell_of(link) == c and link in curves.total_down:
            curves.total_down[link] = [v + 1.0 for v in curves.total_down[link]]
    return net, g, steps, curves


def plant_cell_flow_conservation(net, g, steps, curves):
    # Add 5 vehicles to one occupancy of a dummy sink cell at one step. Nothing
    # else reads that occupancy, so only the cell's own balance breaks.
    c = g.sink_cells[0]
    t = len(steps) // 2
    steps[t].cells[c].occupancy += 5.0
    return net, g, steps, curves


def plant_flow_conservation(net, g, steps, curves):
    # Raise the inflow of the first cell behind a junction by 1e-4 vehicles in
    # one step and its occupancy by the same amount from that step on. The
    # cell's own balance holds, and 1e-4 is far inside the 1e-3 slack of the
    # checks that recompute flows, but the junction now delivers more than its
    # entering cells sent, which the 1e-6 slack of this check catches.
    delta = 1e-4
    c = g.junctions()[0].out_cells[0]
    t = len(steps) // 2
    assert all(s.cells[c].occupancy + delta <= g.cells[c].n_max for s in steps[t:])
    steps[t].cells[c].inflow += delta
    for s in steps[t:]:
        s.cells[c].occupancy += delta
    return net, g, steps, curves


def plant_flow_maximal(net, g, steps, curves):
    # Hold back 0.5 vehicles between two cells inside one link for one step
    # and release them in the next. Every balance still holds, but the held
    # step sends less than min(sending, receiving).
    def inside(c):
        if len(g.succ[c]) != 1 or g.is_sink(c):
            return False
        d = g.succ[c][0]
        return len(g.pred[d]) == 1 and g.cells[c].link == g.cells[d].link

    for c in (c for c in range(len(g.cells)) if inside(c)):
        d = g.succ[c][0]
        for t in range(1, len(steps) - 1):
            if (
                steps[t].cells[c].outflow > 1.0
                and steps[t].cells[d].occupancy >= 0.5
                and steps[t].cells[c].occupancy + 0.5 <= g.cells[c].n_max
            ):
                steps[t].cells[c].outflow -= 0.5
                steps[t].cells[c].occupancy += 0.5
                steps[t].cells[d].inflow -= 0.5
                steps[t].cells[d].occupancy -= 0.5
                steps[t + 1].cells[c].outflow += 0.5
                steps[t + 1].cells[d].inflow += 0.5
                return net, g, steps, curves
    raise AssertionError("no cell pair inside a link carries flow")


def plant_merge_rule(net, g, steps, curves):
    # Shrink one merge cell's jam occupancy to the largest occupancy it ever
    # held. Occupancy stays within bounds, but at some step the recorded inflow
    # exceeds what the cell could then receive.
    for c in range(len(g.cells)):
        if not g.is_merge(c) or g.cells[c].n_max == float("inf"):
            continue
        peak = max(s.cells[c].occupancy for s in steps)
        new_g = copy.copy(g)
        new_g.cells = list(g.cells)
        new_g.cells[c] = dataclasses.replace(g.cells[c], n_max=peak)
        for t in range(1, len(steps)):
            rr = receiving(steps[t - 1].cells[c].occupancy, g.cells[c].q_max, peak)
            if steps[t].cells[c].inflow > rr + 1e-3:
                return net, new_g, steps, curves
    raise AssertionError("no merge cell where a smaller jam occupancy binds")


def plant_cfl(net, g, steps, curves):
    # A real link with zero free speed has no positive cell length. The network
    # constructor rejects it, so it is planted past the constructor.
    bad = copy.copy(net)
    links = list(net.links())
    i = next(i for i, l in enumerate(links) if not l.is_dummy)
    links[i] = dataclasses.replace(links[i], free_speed_kmh=0.0)
    bad._links = links
    return bad, g, steps, curves


def plant_inflow_breakdown(net, g, steps, curves):
    # Add 1 vehicle to one link's total exit curve from one step on, so one
    # step's curve increase disagrees with the cell outflow.
    curves = copy.deepcopy(curves)
    link = curves.links[0]
    tot = curves.total_down[link]
    t = len(tot) // 3
    for k in range(t, len(tot)):
        tot[k] += 1.0
    return net, g, steps, curves


PLANTS = {
    "occupancy_bounds": plant_occupancy_bounds,
    "cell_flow_conservation": plant_cell_flow_conservation,
    "flow_conservation": plant_flow_conservation,
    "flow_maximal": plant_flow_maximal,
    "merge_rule": plant_merge_rule,
    "cfl": plant_cfl,
    "inflow_breakdown": plant_inflow_breakdown,
}


@pytest.mark.parametrize("name", ["test_network_1", "test_network_3"])
@pytest.mark.parametrize("check", list(PLANTS))
def test_planted_defect_fails_only_its_check(name, check):
    net, g, steps, curves = golden_inputs(name)
    v0 = verify_solution(steps, g, net, DiscretizeParams(), curves, TOL)
    assert v0.overall
    net, g, steps, curves = PLANTS[check](net, g, copy.deepcopy(steps), curves)
    v = verify_solution(steps, g, net, DiscretizeParams(), curves, TOL)
    assert failed(v) == {check}, {c.name: c.failures[:2] for c in v.checks if not c.passed}


# ---------------------------------------------------------------- non-finite values and step 0

NAN = float("nan")


def nan_occupancy(net, g, steps, curves):
    steps[len(steps) // 2].cells[g.sink_cells[0]].occupancy = NAN
    return net, g, steps, curves


def nan_junction_inflow(net, g, steps, curves):
    steps[len(steps) // 2].cells[g.junctions()[0].out_cells[0]].inflow = NAN
    return net, g, steps, curves


def nan_series_outflow(net, g, steps, curves):
    c = next(
        c for c in range(len(g.cells))
        if len(g.succ[c]) == 1 and not g.is_sink(c) and len(g.pred[g.succ[c][0]]) == 1
    )
    steps[len(steps) // 2].cells[c].outflow = NAN
    return net, g, steps, curves


def nan_merge_inflow(net, g, steps, curves):
    c = next(c for c in range(len(g.cells)) if g.is_merge(c))
    steps[len(steps) // 2].cells[c].inflow = NAN
    return net, g, steps, curves


def nan_free_speed(net, g, steps, curves):
    bad = copy.copy(net)
    links = list(net.links())
    i = next(i for i, l in enumerate(links) if not l.is_dummy)
    links[i] = dataclasses.replace(links[i], free_speed_kmh=NAN)
    bad._links = links
    return bad, g, steps, curves


def nan_exit_curve(net, g, steps, curves):
    curves = copy.deepcopy(curves)
    tot = curves.total_down[curves.links[0]]
    tot[len(tot) // 2] = NAN
    return net, g, steps, curves


NAN_PLANTS = [
    ("occupancy_bounds", nan_occupancy),
    ("cell_flow_conservation", nan_occupancy),
    ("flow_conservation", nan_junction_inflow),
    ("flow_maximal", nan_series_outflow),
    ("merge_rule", nan_merge_inflow),
    ("cfl", nan_free_speed),
    ("inflow_breakdown", nan_exit_curve),
]


@pytest.mark.parametrize("check,plant", NAN_PLANTS, ids=[f"{c}-{p.__name__}" for c, p in NAN_PLANTS])
def test_nan_fails_the_check_that_reads_it(check, plant):
    net, g, steps, curves = golden_inputs("test_network_1")
    net, g, steps, curves = plant(net, g, copy.deepcopy(steps), curves)
    v = verify_solution(steps, g, net, DiscretizeParams(), curves, TOL)
    assert not v.check(check).passed


def test_infinite_occupancy_fails_on_a_cell_without_jam_occupancy():
    net, g, steps, curves = golden_inputs("test_network_1")
    c = g.sink_cells[0]
    assert g.cells[c].n_max == float("inf")
    steps = copy.deepcopy(steps)
    steps[3].cells[c].occupancy = float("inf")
    assert not verify_solution(steps, g, net, DiscretizeParams(), None, TOL).check("occupancy_bounds").passed


def test_step_0_is_balanced_against_an_empty_network():
    steps = [StepState(0, [CellState(1.0, 0.0, 0.0)]), StepState(1, [CellState(1.0, 0.0, 0.0)])]
    r = cell_flow_conservation(steps, TOL)
    assert not r.passed and [(f.cell, f.tick) for f in r.failures] == [(0, 0)]


def test_step_0_exit_curve_is_compared_with_step_0_outflow():
    # Raising the whole exit curve by 1 vehicle keeps every step-to-step
    # increase, so only the comparison of step 0 with an empty start finds it.
    net, g, steps, curves = golden_inputs("test_network_1")
    curves = copy.deepcopy(curves)
    link = curves.links[0]
    curves.total_down[link] = [v + 1.0 for v in curves.total_down[link]]
    r = verify_solution(steps, g, net, DiscretizeParams(), curves, TOL).check("inflow_breakdown")
    assert not r.passed and [f.tick for f in r.failures] == [0]


# ---------------------------------------------------------------- 2Y and Sioux Falls

VEHS_2Y = """Orig,Dest,VehType,Duration,Number,0,1,2,3,4,5,6,7,8,9,10
100,105,small,3600,11,1,0,0,0,0,0,0,0,0,0,0
102,107,small,3600,11,1,0,0,0,0,0,0,0,0,0,0
"""


def network_inputs(which):
    if which == "2y":
        net = read_network_from(NODES_2Y, LINKS_2Y)
        demand = read_demand_from(VEHS_2Y)
        return net, demand, 60
    if not sioux_falls.available():
        pytest.skip("run scripts/fetch_sioux_falls.py to fetch the data")
    net, demand = sioux_falls.build()
    return net, demand, 500


def run_and_verify(which, engine):
    net, demand, num_steps = network_inputs(which)
    params = DiscretizeParams()
    g = build_cell_graph(net, params)
    routes = routes_for_demand(net, demand)
    links = [l.id for l in net.links() if not l.is_dummy]
    sink = CollectingSink()
    _, cc = engine.load_commodity(g, demand, routes, LoadParams(num_steps), links, sink)
    return verify_solution(sink.steps, g, net, params, cc, TOL)


def test_proportional_verifies_on_2y():
    v = run_and_verify("2y", ProportionalCtm())
    assert v.overall, failed(v)


@pytest.mark.slow
def test_proportional_verifies_on_sioux_falls():
    v = run_and_verify("sioux", ProportionalCtm())
    assert v.overall, failed(v)


def exact_engine():
    mod = pytest.importorskip("exactfifo.exact.engine")
    return mod.ExactFifoCtm()


def test_exact_engine_verifies_on_2y():
    v = run_and_verify("2y", exact_engine())
    assert v.overall, failed(v)


@pytest.mark.slow
def test_exact_engine_verifies_on_sioux_falls():
    v = run_and_verify("sioux", exact_engine())
    assert v.overall, failed(v)


def test_failure_numbers_print_like_the_reference():
    from exactfifo.verify.solution_checks import fmt

    assert [fmt(x) for x in (5.0, -0.0, 0.1, 1e-7, 2.5e20, float("inf"), float("nan"))] == [
        "5", "-0", "0.1", "0.0000001", "250000000000000000000", "inf", "NaN",
    ]
