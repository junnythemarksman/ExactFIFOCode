"""Every number of the working paper by Peque and Bar-Gera that this package can reproduce.

Each test is named after the paper item it reproduces and asserts the value
twice where a pin exists. The first assertion compares the computed value with
the pin of the scenario module, using the reference tolerance. The second
checks that the computed value, rounded to the precision the paper prints,
gives the printed text. The paper numbers its time steps from 1, while the
engine counts steps from 0, so a paper time step is an engine step plus one.

Runs are shared through module fixtures, and the Sioux Falls report through
the session fixture ``sioux_run_report``. The Sioux Falls tests are marked
slow and are skipped when the data folder is absent.
"""
from __future__ import annotations

import math
from collections import deque
from types import SimpleNamespace

import pytest

import test_afifo_ctm as afifo_cmp_mod
import test_exact_trace as trace_mod
import test_exact_units as units_mod
import test_manuscript_examples as manuscript
import test_pair_count as plane_mod
from exactfifo import cli
from exactfifo._numerics import left_fold_sum
from exactfifo.discretize import DiscretizeParams, build_cell_graph
from exactfifo.exact.components import Cohort, IdMinter, TrafficComponent
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.exact.general import compute_combined_stage
from exactfifo.exact.release import prune_front
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.metrics.pair_count import fifo_order_bounds
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import sioux_falls, network_1, network_2, network_3
from metric_fixtures import single_link

E1, E2, E3, E4 = network_1.expected, network_2.expected, network_3.expected, sioux_falls.expected
EPS = 1e-9


def printed(value: float, text: str) -> None:
    """Assert that ``value`` rounded to the decimals of ``text`` prints as ``text`` (commas ignored)."""
    text = text.replace(",", "")
    decimals = len(text.split(".")[1]) if "." in text else 0
    assert f"{value:.{decimals}f}" == text, f"{value!r} does not print as {text}"


def near(value: float, want: float, tol: float) -> None:
    assert math.isfinite(value) and abs(value - want) <= tol, f"{value!r} vs {want!r} (tolerance {tol})"


def metric(report, variant: str, name: str) -> float:
    return float(report.variant(variant).get(name).value)


def fact(report, name: str) -> float:
    return dict(report.facts)[name]


# ---------------------------------------------------------------- shared runs


@pytest.fixture(scope="module")
def tn1():
    return cli.build_report("test-network-1", ("exact", "proportional", "afifo"))


@pytest.fixture(scope="module")
def tn2():
    return cli.build_report("test-network-2", ("exact",))


@pytest.fixture(scope="module")
def tn3():
    return cli.build_report("test-network-3", ("exact", "proportional"))


@pytest.fixture(scope="module")
def tn2_cells():
    """The exact engine on test network 2 over 400 steps, with every step's cell states."""
    net, routes, demand = network_2.build(network_2.Cfg.faithful(False))
    g = build_cell_graph(net)
    sink = CollectingSink()
    ExactFifoCtm().load_growth(g, demand, routes, LoadParams(E2.NUM_STEPS), sink)

    def cell(link: int) -> int:
        return next(i for i, c in enumerate(g.cells) if c.link == link)

    return SimpleNamespace(g=g, steps=sink.steps, cell=cell, routes=routes, demand=demand, net=net)


@pytest.fixture(scope="module")
def tn2_afifo():
    """A-FIFO-CTM against E-FIFO-CTM on test network 2 over 100 steps."""
    return afifo_cmp_mod.compare(network_2.Cfg.faithful(False), afifo_cmp_mod.WAVE)


@pytest.fixture(scope="module")
def tn4_rounds():
    """The rounds at general intersections of Sioux Falls over 300 steps, read from the trace."""
    if not sioux_falls.available():
        pytest.skip("run scripts/fetch_sioux_falls.py to fetch the data")
    net, demand = sioux_falls.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    keep = {trace_mod.SHARE, trace_mod.ROUNDS}
    with trace_mod.captured(keep) as events:
        ExactFifoCtm().load(g, net, demand, routes, LoadParams(sioux_falls.NUM_STEPS_DEVIATION), CollectingSink())
    return events


# ---------------------------------------------------------------- settings shared by the runs


def test_time_step_of_30_seconds():
    assert DiscretizeParams().clock_tick_s == 30.0


def test_link_score_spacing_0_5():
    assert network_1.DV == 0.5 and cli.DV == 0.5


def test_pruning_floor_10_to_the_minus_12():
    dust, kept = TrafficComponent(1, 0.0, 30.0, [Cohort(0, 1e-12), Cohort(1, 2e-12)]), TrafficComponent(
        2, 0.0, 30.0, [Cohort(0, 1e-12)]
    )
    q = deque([dust])
    assert prune_front(q, 1.0) == [] and [c.route for c in q[0].cohorts] == [1]
    q = deque([kept])
    assert prune_front(q, 1.0) == [(2, 1e-12)] and not q


# ---------------------------------------------------------------- Section 2.2 and the worked cases of the metrics


def test_section_2_2_fractional_example_q_1_2_pvp_0_24_vpu_0_64_gamma_0_40():
    # Index t is the end of time step t. Route A: 1.5 enter in step 1 and 1 in step 2, all 2.5
    # leave in step 4. Route B: 2 enter in step 2, 0.8 leave in step 3 and 1.2 in step 5.
    a = ([0.0, 1.5, 2.5, 2.5, 2.5, 2.5], [0.0, 0.0, 0.0, 0.0, 2.5, 2.5])
    b = ([0.0, 0.0, 2.0, 2.0, 2.0, 2.0], [0.0, 0.0, 0.0, 0.8, 0.8, 2.0])
    cc, routes = single_link([a, b])
    got = fifo_order_bounds(cc, routes)
    near(2.5 * 2.0, 5.0, 0.0)
    near(got.network_lower_veh2, 1.5 * 0.8, 1e-12)
    printed(got.network_lower_veh2, "1.2")
    near(got.width(), 2.0, 1e-12)
    printed(got.pvp, "0.24")
    printed(got.vpu, "0.64")
    printed(got.tied_share, "0.40")


def test_worked_case_q_1_upper_2_coverage_5_6_pvp_1_6_vpu_2_6():
    got = plane_mod.bounds(plane_mod.PLANE_A, plane_mod.PLANE_B)
    near(got.network_lower_veh2, 1.0, EPS)
    near(got.network_upper_veh2, 2.0, EPS)
    near(got.coverage(), 5.0 / 6.0, EPS)
    near(got.pvp, 1.0 / 6.0, 1e-12)
    near(got.vpu, 2.0 / 6.0, 1e-12)
    near(got.tied_share, 1.0 / 6.0, 1e-12)


# ---------------------------------------------------------------- Section 3: the manuscript's examples


def test_table_1_a_fifo_match_matrix():
    manuscript.test_table_1_a_fifo_match_matrix()


def test_table_2_e_fifo_match_fractions_0_25_and_0_75():
    manuscript.test_table_2_e_fifo_match_matrix()


def test_section_3_3_merge_example_12_and_24_with_fractions_0_3_0_4_0_7():
    manuscript.test_section_3_3_merge_example()


@pytest.mark.parametrize(
    "g_count,kprime,fprime,want",
    [
        (6, 4, 0.0, [[0, 0], [0, 0], [0, 0], [0, 0], [1, 0], [0, 1]]),
        (4, 2, 0.7, [[0, 0], [0, 0], [0.3, 0], [0, 1]]),
    ],
)
def test_section_3_4_continuation_matrices(g_count, kprime, fprime, want):
    manuscript.test_section_3_4_continuation(g_count, kprime, fprime, want)


def test_section_3_uniform_gate_20_steps_within_10_to_the_minus_9():
    """Constant demand over 20 time steps: the exact engine's link exits equal the aggregate CTM's within 1e-9."""
    assert len(units_mod.four_od(5.0, 20).entries[0].per_period) == 20
    units_mod.test_combined_uniform_composition_aggregate_matches_standard_ctm()


# ---------------------------------------------------------------- Section 4.4: a worked time step


def test_section_4_4_worked_time_step_3_5_1_3_2_3():
    """Two in-cells of capacity 10 holding 10 each, out-cells receiving 6 and 3."""
    inf = math.inf
    graph = SimpleNamespace(
        cells=[
            SimpleNamespace(q_max=10.0, n_max=100.0),  # i_1
            SimpleNamespace(q_max=10.0, n_max=100.0),  # i_2
            SimpleNamespace(q_max=6.0, n_max=inf),  # j_1
            SimpleNamespace(q_max=3.0, n_max=inf),  # j_2
        ]
    )
    i1 = deque([TrafficComponent(1, 0.0, 30.0, [Cohort(0, 5.0)]), TrafficComponent(2, 0.0, 30.0, [Cohort(1, 5.0)])])
    i2 = deque([TrafficComponent(3, 0.0, 30.0, [Cohort(2, 4.0)]), TrafficComponent(4, 0.0, 30.0, [Cohort(3, 6.0)])])
    out_cell_of = {0: {0: 3, 1: 2}, 1: {2: 2, 3: 2}}
    with trace_mod.captured({trace_mod.ROUNDS, "combined round emit"}) as events:
        stage = compute_combined_stage(
            [0, 1], [2, 3], [i1, i2], [10.0, 10.0, 0.0, 0.0], graph, out_cell_of, 30.0, IdMinter(5)
        )
    emits = [(f["round"], f["in_cell"], f["emitted"]) for m, f in events if m == "combined round emit"]
    assert emits == [(1, 0, 3.0), (1, 1, 4.0), (2, 1, 2.0)]
    assert [f["rounds"] for m, f in events if m == trace_mod.ROUNDS] == [2]
    cuts = {(e.parent, e.cell): e.phi for e in stage.edges if e.cell is not None}
    near(cuts[(1, 0)], 3.0 / 5.0, 1e-15)
    near(cuts[(4, 1)], 1.0 / 3.0, 1e-15)
    j1 = [(p[1].size(), p[1].entry_start_s / 30.0, p[1].entry_end_s / 30.0) for p in stage.pushes if p[0] == 2]
    assert len(j1) == 2
    assert (j1[0][0], j1[1][0]) == (4.0, 2.0)
    near(j1[0][2], 2.0 / 3.0, 1e-15)
    near(j1[1][2] - j1[1][1], 1.0 / 3.0, 1e-15)
    assert [p[1].size() for p in stage.pushes if p[0] == 3] == [3.0]
    assert [g.size() for g in i1] == [2.0, 5.0], "5 vehicles stay behind the front component"


# ---------------------------------------------------------------- test network 1


def test_tn1_19_cells_2_routes_80_vehicles_200_steps(tn1):
    assert fact(tn1, "cells") == 19 and fact(tn1, "routes") == 2
    assert fact(tn1, "steps") == network_1.NUM_STEPS == 200
    near(fact(tn1, "vehicles"), 4 * 10 + 4 * 10, 0.0)
    a, b = (e.per_period for e in network_1.build()[1].entries)
    assert sum(1 for x in a if x == 10.0) == 4 and sum(1 for x in b if x == 10.0) == 4


def test_tn1_link_score_proportional_0_1525(tn1):
    v = metric(tn1, "proportional", "link3_link_score")
    near(v, E1.COMMODITY_TV_LINK3, E1.TOL_4DP)
    printed(v, "0.1525")


def test_tn1_link_score_e_fifo_and_a_fifo_0_0178(tn1):
    for variant, pin in (("exact", E1.EXACT_TV_LINK3), ("afifo", E1.LEVEL2_TV_LINK3)):
        v = metric(tn1, variant, "link3_link_score")
        near(v, pin, E1.TOL_4DP)
        printed(v, "0.0178")


def test_tn1_q_proportional_452_85(tn1):
    v = metric(tn1, "proportional", "pair_count_q")
    near(v, E1.COMMODITY_ORDER_PAIRS, E1.TOL_PAIRS)
    near(v, 452.85, 0.005)
    printed(v, "452.85")


def test_tn1_q_e_fifo_and_a_fifo_0(tn1):
    for variant, pin in (("exact", E1.EXACT_ORDER_PAIRS), ("afifo", E1.LEVEL2_ORDER_PAIRS)):
        v = metric(tn1, variant, "pair_count_q")
        near(v, pin, E1.TOL_PAIRS)
        assert v == 0.0


def test_tn1_upper_value_proportional_522_60(tn1):
    v = metric(tn1, "proportional", "upper_bound")
    near(v, E1.COMMODITY_ORDER_UPPER, E1.TOL_PAIRS)
    printed(v, "522.60")


def test_tn1_upper_value_e_fifo_and_a_fifo_41_5(tn1):
    for variant, pin in (("exact", E1.EXACT_ORDER_UPPER), ("afifo", E1.LEVEL2_ORDER_UPPER)):
        v = metric(tn1, variant, "upper_bound")
        near(v, pin, E1.TOL_PAIRS)
        printed(v, "41.5")


def test_tn1_coverage_pins(tn1):
    for variant, pin in (
        ("exact", E1.EXACT_ORDER_COVERAGE),
        ("proportional", E1.COMMODITY_ORDER_COVERAGE),
        ("afifo", E1.LEVEL2_ORDER_COVERAGE),
    ):
        near(metric(tn1, variant, "coverage"), pin, E1.TOL_4DP)


def test_tn1_proportional_pvp_28_30_vpu_32_66_coverage_4_36_percent(tn1):
    pvp, vpu = metric(tn1, "proportional", "pvp"), metric(tn1, "proportional", "vpu")
    printed(100 * pvp, "28.30")
    printed(100 * vpu, "32.66")
    printed(100 * (vpu - pvp), "4.36")
    printed(100 * (1 - metric(tn1, "proportional", "coverage")), "4.36")


def test_tn1_e_fifo_and_a_fifo_pvp_0_vpu_and_coverage_2_59_percent(tn1):
    for variant in ("exact", "afifo"):
        pvp, vpu = metric(tn1, variant, "pvp"), metric(tn1, variant, "vpu")
        assert pvp == 0.0
        printed(100 * vpu, "2.59")
        printed(100 * (1 - metric(tn1, variant, "coverage")), "2.59")


# ---------------------------------------------------------------- test network 3 (general intersection)


def test_tn3_14_cells_3_routes_120_vehicles_300_steps(tn3):
    assert fact(tn3, "cells") == 14 and fact(tn3, "routes") == 3
    assert fact(tn3, "steps") == network_3.NUM_STEPS == 300
    near(fact(tn3, "vehicles"), 5 * 8 + 5 * 8 + 10 * 4, 0.0)


def test_tn3_slice_score_on_in_link_1_proportional_0_3831(tn3):
    v = metric(tn3, "proportional", "link1_slice_score")
    near(v, E3.COMMODITY_TV_LINK1, E3.TOL_4DP)
    printed(v, "0.3831")


def test_tn3_slice_score_on_in_link_1_e_fifo_below_10_to_the_minus_9(tn3):
    assert E3.EXACT_TV_LINK1_MAX == 1e-9
    near(metric(tn3, "exact", "link1_slice_score"), 0.0, E3.EXACT_TV_LINK1_MAX)


def test_tn3_first_open_exit_time_steps_44_and_10(tn3):
    e, p = metric(tn3, "exact", "first_open_exit_step"), metric(tn3, "proportional", "first_open_exit_step")
    assert e == E3.FIRST_OPEN_EXIT_TICK_EXACT and p == E3.FIRST_OPEN_EXIT_TICK_COMMODITY
    assert (e + 1, p + 1) == (44, 10)


def test_tn3_delay_of_34_time_steps_or_17_minutes(tn3):
    delay = metric(tn3, "exact", "first_open_exit_step") - metric(tn3, "proportional", "first_open_exit_step")
    assert delay == 34
    assert delay * DiscretizeParams().clock_tick_s / 60.0 == 17.0


def test_tn3_worked_round_offer_15_front_1_next_8_open_exit_6():
    """Engine step 35 (time step 36) at node 3: an offer of 15 split into 1, 8 and 6 vehicles."""
    evs = trace_mod.events_of_tick(trace_mod.run_network_3(36), 35)
    offer = trace_mod.with_msg(evs, "combined round offer/partition")[0]
    decisions = [f["x_g"] for f in trace_mod.with_msg(evs, "diverge group blocking decision")]
    near(offer["offer"], 15.0, EPS)
    near(decisions[0], 1.0, EPS)
    near(decisions[1], 8.0, EPS)
    near(offer["offer"] - decisions[0] - decisions[1], 6.0, EPS)
    near(offer["share_sum"] - 1.0, 6.0, EPS)


# ---------------------------------------------------------------- test network 2 (loop)


def test_tn2_54_cells_in_18_links_of_3_cells(tn2, tn2_cells):
    assert fact(tn2, "cells") == E2.CELLS_VARIANT_A == 54
    succ = dict(network_2.ADJ)
    preds: dict[int, list[int]] = {c: [] for c in succ}
    for c, s in succ.items():
        for x in s:
            preds[x].append(c)
    starts = [c for c in succ if not (len(preds[c]) == 1 and len(succ[preds[c][0]]) == 1)]

    def chain(c):
        out = [c]
        while len(succ[out[-1]]) == 1 and len(preds[succ[out[-1]][0]]) == 1:
            out.append(succ[out[-1]][0])
        return out

    assert len(starts) == 54 // 3 == 18
    assert all(len(chain(c)) == 3 for c in starts)


def test_tn2_four_routes_from_origin_nodes_9_and_10(tn2_cells):
    origins = [r.origin for r in tn2_cells.routes]
    assert len(origins) == 4 and origins == [9, 9, 10, 10]


def test_tn2_demand_steps_1_to_7_then_sustained_from_step_9(tn2_cells):
    for e in tn2_cells.demand.entries:
        assert len(set(e.per_period[:7])) == 1 and e.per_period[6] != e.per_period[7]
        assert len(set(e.per_period[8:])) == 1 and e.per_period[7] != e.per_period[8]
    sustained = [e.per_period[8] for e in tn2_cells.demand.entries]
    assert sustained == [10.0, 5.0, 10.0, 5.0] and sum(sustained) == 30.0


def test_tn2_cell_capacity_25_maximum_occupancy_75_bottleneck_5(tn2_cells):
    g, cell = tn2_cells.g, tn2_cells.cell
    assert g.cells[cell(300)].q_max == 25.0 and g.cells[cell(300)].n_max == 75.0
    assert network_2.BOTTLENECK == [307, 701]
    assert all(g.cells[cell(c)].q_max == 5.0 for c in (307, 701))
    assert 300 in dict(network_2.ADJ) and 4003 in dict(network_2.ADJ)


def test_tn2_merge_shares_5_30_and_25_30(tn2_cells):
    """At the merge fed by bottleneck 307 the other in-cell is 501; capacity shares are 5/30 and 25/30."""
    g, cell = tn2_cells.g, tn2_cells.cell
    q307, q501 = g.cells[cell(307)].q_max, g.cells[cell(501)].q_max
    near(q307 / (q307 + q501), 5.0 / 30.0, 1e-15)
    near(q501 / (q307 + q501), 25.0 / 30.0, 1e-15)


def test_tn2_400_steps_and_components_980_2962_6247_after_80_201_400_steps(tn2):
    assert E2.NUM_STEPS == 400 and fact(tn2, "steps") == 400
    for step, pin in ((79, E2.FAITHFUL_POP_T79), (200, E2.FAITHFUL_POP_T200), (399, E2.FAITHFUL_POP_T399)):
        assert metric(tn2, "exact", f"population_step_{step}") == pin
    assert (79 + 1, 200 + 1, 399 + 1) == (80, 201, 400)
    assert (E2.FAITHFUL_POP_T79, E2.FAITHFUL_POP_T200, E2.FAITHFUL_POP_T399) == (980, 2962, 6247)
    assert metric(tn2, "exact", "accounting_closes") == 1.0


def test_tn2_bounded_ring_plateau_645_and_635_at_18_vehicles_per_step(tn2):
    assert metric(tn2, "exact", "bounded_irrational_population_step_200") == E2.BENCH_IRR[0] == 645
    assert metric(tn2, "exact", "bounded_irrational_population_step_399") == E2.BENCH_IRR[1] == 635
    _, _, demand = network_2.build(network_2.Cfg.bench(False))
    assert sum(e.per_period[8] for e in demand.entries) == 6 + 3 + 6 + 3 == 18


def test_tn2_cell_4003_holds_70_from_time_step_17_to_33(tn2_cells):
    occ = [s.cells[tn2_cells.cell(4003)].occupancy for s in tn2_cells.steps[:100]]
    at_70 = [t for t, x in enumerate(occ) if abs(x - 70.0) < EPS]
    assert at_70 == list(range(16, 33))
    assert (at_70[0] + 1, at_70[-1] + 1) == (17, 33)
    assert max(occ) <= 70.0 + EPS


def test_tn2_bottleneck_outflow_25_6(tn2_cells):
    for link in (307, 701):
        c = tn2_cells.cell(link)
        assert all(abs(tn2_cells.steps[t].cells[c].outflow - 25.0 / 6.0) < EPS for t in range(59, 99))


def test_tn2_cells_306_and_700_hold_75_minus_25_6_from_time_step_151(tn2_cells):
    for link in (306, 700):
        c = tn2_cells.cell(link)
        assert all(abs(tn2_cells.steps[t].cells[c].occupancy - (75.0 - 25.0 / 6.0)) < EPS for t in range(150, 400))


def test_tn2_largest_a_fifo_difference_4_12_at_time_step_18_on_cell_201(tn2_afifo):
    a = tn2_afifo
    near(a["max"], afifo_cmp_mod.A_MAX, afifo_cmp_mod.PIN_EPS)
    printed(a["max"], "4.12")
    assert (a["tick"] + 1, a["cell"]) == (18, 201)


def test_tn2_difference_reaches_cell_300_at_time_step_20_over_100_steps(tn2_afifo):
    assert afifo_cmp_mod.GATE_STEPS == 100
    assert tn2_afifo["tick300"] + 1 == 20


def test_tn2_cell_300_exit_variation_105_4_and_26_2(tn2_afifo):
    e, a = tn2_afifo["series"]
    tv = lambda v: left_fold_sum(abs(y - x) for x, y in zip(v, v[1:]))  # noqa: E731
    printed(tv(e), "105.4")
    printed(tv(a), "26.2")


def test_tn2_largest_difference_is_17_percent_of_the_e_fifo_peak_at_cell_300(tn2_afifo):
    e, _ = tn2_afifo["series"]
    assert round(100 * tn2_afifo["max300"] / max(e)) == 17


# ---------------------------------------------------------------- test network 4 (Sioux Falls)


@pytest.mark.slow
@pytest.mark.skipif(not sioux_falls.available(), reason="run scripts/fetch_sioux_falls.py to fetch the data")
def test_tn4_24_zones_76_links_60_loading_time_steps_300_steps():
    net, demand = sioux_falls.build()
    assert sum(1 for l in net.links() if not l.is_dummy) == 76
    assert len({e.origin for e in demand.entries}) == 24
    assert all(len(e.per_period) == 60 and len(set(e.per_period)) == 1 for e in demand.entries)
    assert sioux_falls.NUM_STEPS_DEVIATION == 300


@pytest.mark.slow
def test_tn4_676_cells_528_routes_36060_vehicles(sioux_run_report):
    r = sioux_run_report
    assert fact(r, "cells") == E4.CELLS == 676
    assert fact(r, "routes") == E4.ROUTES == 528
    near(fact(r, "vehicles"), E4.VEH_TOTAL, 0.5)
    printed(fact(r, "vehicles"), "36,060")


@pytest.mark.slow
def test_tn4_q_proportional_10547_8_a_fifo_9_67_e_fifo_0(sioux_run_report):
    r = sioux_run_report
    p, a, e = (metric(r, v, "pair_count_q") for v in ("proportional", "afifo", "exact"))
    near(p, E4.COMMODITY_ORDER_PAIRS, E4.TOL_PAIRS)
    near(a, E4.LEVEL2_ORDER_PAIRS, E4.TOL_PAIRS)
    near(e, E4.EXACT_ORDER_PAIRS, E4.TOL_PAIRS)
    printed(p, "10,547.8")
    printed(a, "9.67")
    assert e == 0.0


@pytest.mark.slow
def test_tn4_upper_values_391826_8_386601_0_396705_5(sioux_run_report):
    r = sioux_run_report
    for variant, pin, text in (
        ("proportional", E4.COMMODITY_ORDER_UPPER, "391,826.8"),
        ("afifo", E4.LEVEL2_ORDER_UPPER, "386,601.0"),
        ("exact", E4.EXACT_ORDER_UPPER, "396,705.5"),
    ):
        v = metric(r, variant, "upper_bound")
        near(v, pin, E4.TOL_PAIRS)
        printed(v, text)


@pytest.mark.slow
def test_tn4_coverage_pins(sioux_run_report):
    r = sioux_run_report
    for variant, pin in (
        ("exact", E4.EXACT_ORDER_COVERAGE),
        ("proportional", E4.COMMODITY_ORDER_COVERAGE),
        ("afifo", E4.LEVEL2_ORDER_COVERAGE),
    ):
        near(metric(r, variant, "coverage"), pin, E4.TOL_4DP)


@pytest.mark.slow
def test_tn4_proportional_pvp_0_037_vpu_1_391_coverage_1_354_percent(sioux_run_report):
    r = sioux_run_report
    printed(100 * metric(r, "proportional", "pvp"), "0.037")
    printed(100 * metric(r, "proportional", "vpu"), "1.391")
    printed(100 * (1 - metric(r, "proportional", "coverage")), "1.354")


@pytest.mark.slow
def test_tn4_a_fifo_pvp_0_00003_vpu_and_coverage_1_373_percent(sioux_run_report):
    r = sioux_run_report
    printed(100 * metric(r, "afifo", "pvp"), "0.00003")
    printed(100 * metric(r, "afifo", "vpu"), "1.373")
    printed(100 * (1 - metric(r, "afifo", "coverage")), "1.373")


@pytest.mark.slow
def test_tn4_e_fifo_pvp_0_vpu_and_coverage_1_409_percent(sioux_run_report):
    r = sioux_run_report
    assert metric(r, "exact", "pvp") == 0.0
    printed(100 * metric(r, "exact", "vpu"), "1.409")
    printed(100 * (1 - metric(r, "exact", "coverage")), "1.409")


@pytest.mark.slow
def test_tn4_empty_by_time_step_122(sioux_run_report):
    v = metric(sioux_run_report, "exact", "drained_by_step")
    assert v == E4.DRAINED_BY_TICK and v + 1 == 122


@pytest.mark.slow
def test_tn4_reference_pins_growth_and_link_scores(sioux_run_report):
    """Pins the paper does not print: growth attribution and the link-score maxima of each variant."""
    r = sioux_run_report
    assert metric(r, "exact", "peak_population") == E4.PEAK_POPULATION
    assert metric(r, "exact", "peak_step") == E4.PEAK_TICK
    assert metric(r, "exact", "tick_boundary_delta") == E4.TICK_BOUNDARY_DELTA
    assert metric(r, "exact", "node_delta") == E4.NODE_DELTA
    near(metric(r, "proportional", "link_score_network_mean"), E4.COMMODITY_DEV_MEAN, E4.TOL_4DP)
    near(metric(r, "proportional", "link_score_network_max"), E4.COMMODITY_DEV_MAX, E4.TOL_4DP)
    assert metric(r, "proportional", "link_score_max_link") == E4.COMMODITY_DEV_MAX_LINK
    near(metric(r, "exact", "link_score_network_max"), E4.EXACT_DEV_MAX, E4.TOL_4DP)
    near(metric(r, "afifo", "link_score_network_max"), E4.LEVEL2_DEV_MAX, E4.TOL_4DP)
    assert cli.apply_check(r)


@pytest.mark.slow
def test_tn4_148_rounds_in_which_road_in_cells_share_a_full_out_cell(tn4_rounds):
    share = trace_mod.with_msg(tn4_rounds, trace_mod.SHARE)
    road_shared = sum(1 for f in share if f["n_road_demanding"] >= 2 and f["demand_sum"] > f["recv"] + EPS)
    assert road_shared == 148
