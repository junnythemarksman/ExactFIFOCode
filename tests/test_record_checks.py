"""Tests of the checks on the exact engine's solution record.

The unit tests build small records by hand, one clean and one with a single
planted defect per check. The golden tests run every check on the reference
solution records of test networks 1 and 3 and pin their sizes. The
planted-defect tests mutate a copy of a reference record and require that
exactly the intended check fails. The tests that need chunk curves from the
exact engine are skipped until ``exactfifo.exact.engine`` exists.
"""
from __future__ import annotations

import copy

import pytest

import golden_io as G
from exactfifo.chunks import Chunk, ChunkCurves, RouteChunks
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.record import (
    GroupRecord,
    LinkIdSeq,
    SolutionRecord,
    SplitCause,
    SplitEdge,
    Terminal,
)
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import network_1, network_3
from exactfifo.verify.record_checks import (
    TOL_DEFAULT,
    _resolve_min_tail_pos,
    chunk_crosscheck,
    forest_wellformed,
    live_residual_mass,
    order_preserved,
    phi_priority,
    split_proportional,
    tiling_conserved,
    verify_record,
)

# ---------------------------------------------------------------- hand-built records


def ch(t, pr):
    return Chunk(t, list(pr))


def run_two_roots_one_link(tail, head):
    """Two injected roots (1, 2) and no edges, with link 1's entry and exit sequences."""
    return SolutionRecord(
        groups=[
            GroupRecord(1, 0, 0, SplitCause.INJECTION, [(0, 5.0)]),
            GroupRecord(2, 0, 0, SplitCause.INJECTION, [(0, 5.0)]),
        ],
        links=[1],
        per_link={1: LinkIdSeq(tail, head)},
    )


def run_two_split():
    """Root 1 (route 0, 8.0) sheds 2 (phi 0.25, 2.0); 2 leaves with 2.0, then 1 with 6.0."""
    return SolutionRecord(
        groups=[
            GroupRecord(1, 0, 0, SplitCause.INJECTION, [(0, 8.0)]),
            GroupRecord(2, 1, 0, SplitCause.TICK_BOUNDARY, [(0, 2.0)]),
        ],
        edges=[SplitEdge(1, 2, 0.25, 8.0, SplitCause.TICK_BOUNDARY, 1, 0, 1)],
        terminals=[
            Terminal(2, 2, SplitCause.DEPARTURE, 2.0),
            Terminal(1, 3, SplitCause.DEPARTURE, 6.0),
        ],
    )


def test_wellformed_passes_on_clean_run():
    r = verify_record(run_two_split(), None, TOL_DEFAULT)
    assert r.overall, r.checks


def test_orphan_group_fails_forest():
    run = run_two_split()
    run.groups.append(GroupRecord(9, 1, 0, SplitCause.MERGE, [(0, 1.0)]))
    c = verify_record(run, None, TOL_DEFAULT).check("forest_wellformed")
    assert not c.passed and c.failures[0].cell == 9


def test_perturbed_phi_fails_proportional():
    run = run_two_split()
    run.edges[0].phi = 0.3
    assert not verify_record(run, None, TOL_DEFAULT).check("split_proportional").passed


def test_leaked_mass_fails_tiling():
    run = run_two_split()
    run.terminals[1].mass = 1.0  # group 1 really held 6.0
    assert not verify_record(run, None, TOL_DEFAULT).check("tiling_conserved").passed


def test_order_preserved_passes_in_order():
    run = run_two_roots_one_link([(1, 5.0), (2, 5.0)], [(1, 5.0), (2, 5.0)])
    c = order_preserved(run)
    assert c.passed, c.failures


def test_swapped_head_order_fails_order_preserved():
    run = run_two_roots_one_link([(1, 5.0), (2, 5.0)], [(2, 5.0), (1, 5.0)])
    c = order_preserved(run)
    assert not c.passed
    assert c.failures[0].cell == 1


def diamond_dag_edges():
    """Edges t->p, p->u, u->q, p->w, q->w, so p reaches w directly and through q and u.

    Only t and z are on the link's entry sequence, at positions 0 and 1. A
    resolver that wrongly gives u no position would skip u and miss the
    order violation planted below.
    """
    t, z, p, q, u, w = 1, 2, 3, 4, 5, 6
    e = lambda a, b, cause: SplitEdge(a, b, 1.0, 5.0, cause, 0, None, None)  # noqa: E731
    edges = [
        e(t, p, SplitCause.TICK_BOUNDARY),
        e(p, u, SplitCause.TICK_BOUNDARY),
        e(u, q, SplitCause.TICK_BOUNDARY),
        e(p, w, SplitCause.MERGE),
        e(q, w, SplitCause.MERGE),
    ]
    return edges, t, z, p, q, u, w


def test_diamond_parent_dag_resolves_min_tail():
    edges, t, z, _p, _q, u, w = diamond_dag_edges()
    # w resolves to 0, z to 1, u to 0 through p and t: 0, 1, 0 breaks at u.
    run = SolutionRecord(
        edges=edges,
        links=[1],
        per_link={1: LinkIdSeq([(t, 5.0), (z, 5.0)], [(w, 5.0), (z, 5.0), (u, 5.0)])},
    )
    c = order_preserved(run)
    assert not c.passed, c.failures
    assert c.failures[0].cell == 2


def test_diamond_parent_dag_consistent_order_passes():
    edges, t, z, _p, _q, u, w = diamond_dag_edges()
    run = SolutionRecord(
        edges=edges,
        links=[1],
        per_link={1: LinkIdSeq([(t, 5.0), (z, 5.0)], [(w, 5.0), (u, 5.0), (z, 5.0)])},
    )
    c = order_preserved(run)
    assert c.passed, c.failures


def test_cycle_in_parents_terminates():
    # A cycle 3 -> 4 -> 3 above an entering root must not loop and must not
    # hide the root's position.
    edges = [
        SplitEdge(1, 3, 1.0, 5.0, SplitCause.MERGE, 0, None, None),
        SplitEdge(4, 3, 1.0, 5.0, SplitCause.MERGE, 0, None, None),
        SplitEdge(3, 4, 1.0, 5.0, SplitCause.MERGE, 0, None, None),
    ]
    parents_of = {}
    for e in edges:
        parents_of.setdefault(e.child, []).append(e.parent)
    assert _resolve_min_tail_pos(3, {1: 0}, parents_of, {}) == 0
    assert _resolve_min_tail_pos(4, {1: 0}, parents_of, {}) == 0


def run_priority_bucket():
    """Priority 1 drains fully over two cuts, priority 2 stays partly behind. Passes."""
    return SolutionRecord(
        groups=[
            GroupRecord(1, 0, 0, SplitCause.INJECTION, [(0, 4.0)]),
            GroupRecord(2, 0, 0, SplitCause.INJECTION, [(0, 6.0)]),
            GroupRecord(3, 1, 7, SplitCause.COMBINED, [(0, 2.0)]),
            GroupRecord(4, 1, 7, SplitCause.COMBINED, [(0, 2.0)]),
            GroupRecord(5, 1, 7, SplitCause.COMBINED, [(0, 3.0)]),
        ],
        edges=[
            SplitEdge(1, 3, 0.5, 4.0, SplitCause.COMBINED, 1, 7, 1),
            SplitEdge(1, 4, 1.0, 2.0, SplitCause.COMBINED, 1, 7, 1),
            SplitEdge(2, 5, 0.5, 6.0, SplitCause.COMBINED, 1, 7, 2),
        ],
    )


def test_priority_bucket_passes_clean():
    c = phi_priority(run_priority_bucket(), TOL_DEFAULT)
    assert c.passed, c.failures


def test_nonfinal_fractional_priority_fails():
    run = run_priority_bucket()
    run.edges[1].phi = 0.9
    c = phi_priority(run, TOL_DEFAULT)
    assert not c.passed
    assert c.failures[0].cell == 7


def test_duplicate_priority_fails():
    run = run_priority_bucket()
    run.edges[2].g = 1
    assert not phi_priority(run, TOL_DEFAULT).passed


def test_parent_with_two_ranks_fails():
    run = run_priority_bucket()
    run.edges[1].g = 3
    assert not phi_priority(run, TOL_DEFAULT).passed


def test_unpaired_cell_g_fails():
    run = run_priority_bucket()
    run.edges[0].cell = None
    assert not phi_priority(run, TOL_DEFAULT).passed


def test_zero_priority_fails():
    run = run_priority_bucket()
    run.edges[0].g = 0
    assert not phi_priority(run, TOL_DEFAULT).passed


def test_window_edges_are_skipped():
    run = run_priority_bucket()
    for e in run.edges:
        e.cell = None
        e.g = None
    c = phi_priority(run, TOL_DEFAULT)
    assert c.passed, c.failures


def test_negative_priority_fails():
    # Both cuts of parent 1 carry g = -1, so the parent keeps one priority and
    # only the sign is wrong.
    run = run_priority_bucket()
    run.edges[0].g = -1
    run.edges[1].g = -1
    c = phi_priority(run, TOL_DEFAULT)
    assert not c.passed and "g=-1" in c.failures[0].detail


def run_three_route_cut(children):
    """Root 1 carries 4.0 on each of routes 0, 1 and 2 and is cut at phi 0.5 into ``children``."""
    groups = [GroupRecord(1, 0, 0, SplitCause.INJECTION, [(0, 4.0), (1, 4.0), (2, 4.0)])]
    edges = []
    for cid, per_route in children:
        groups.append(GroupRecord(cid, 1, 5, SplitCause.DIVERGE, per_route))
        edges.append(SplitEdge(1, cid, 0.5, 12.0, SplitCause.DIVERGE, 1, 5, 1))
    return SolutionRecord(groups=groups, edges=edges)


def test_cut_that_drops_a_route_fails_proportional():
    run = run_three_route_cut([(2, [(0, 2.0), (1, 2.0)])])
    c = split_proportional(run, TOL_DEFAULT)
    assert not c.passed and "drops route 2" in c.failures[0].detail


def test_diverge_cut_split_by_route_passes_proportional():
    run = run_three_route_cut([(2, [(0, 2.0)]), (3, [(1, 2.0)]), (4, [(2, 2.0)])])
    c = split_proportional(run, TOL_DEFAULT)
    assert c.passed, c.failures


def test_diverge_cut_that_drops_a_route_fails_proportional():
    run = run_three_route_cut([(2, [(0, 2.0)]), (3, [(1, 2.0)])])
    c = split_proportional(run, TOL_DEFAULT)
    assert not c.passed and all("drops route 2" in f.detail for f in c.failures)


def test_cycle_in_parent_edges_fails_forest():
    # Groups 2 and 3 each have one parent that carries their route, and both
    # were created in one time step, so only the cycle 2 -> 3 -> 2 is wrong.
    run = run_two_split()
    run.groups += [
        GroupRecord(3, 1, 0, SplitCause.MERGE, [(0, 1.0)]),
        GroupRecord(4, 1, 0, SplitCause.MERGE, [(0, 1.0)]),
    ]
    run.edges += [
        SplitEdge(3, 4, 1.0, 1.0, SplitCause.MERGE, 1, None, None),
        SplitEdge(4, 3, 1.0, 1.0, SplitCause.MERGE, 1, None, None),
    ]
    c = forest_wellformed(run)
    assert not c.passed
    assert sorted(f.cell for f in c.failures) == [3, 4]


def test_self_loop_fails_forest():
    run = run_two_split()
    run.edges.append(SplitEdge(2, 2, 1.0, 2.0, SplitCause.MERGE, 1, None, None))
    cycles = [f.cell for f in forest_wellformed(run).failures if "cycle" in f.detail]
    assert cycles == [2]


NAN = float("nan")


def test_nan_child_amount_fails_proportional():
    run = run_two_split()
    run.groups[1].per_route = [(0, NAN)]
    assert not split_proportional(run, TOL_DEFAULT).passed


def test_nan_parent_mass_at_creation_fails_proportional():
    run = run_two_split()
    run.groups[0].per_route = [(0, NAN)]
    assert not split_proportional(run, TOL_DEFAULT).passed


def test_nan_terminal_mass_fails_tiling():
    run = run_two_split()
    run.terminals[1].mass = NAN
    assert not tiling_conserved(run, TOL_DEFAULT).passed


def test_nan_chunk_total_fails_crosscheck():
    run = run_two_roots_one_link([(1, 5.0)], [(1, 5.0)])
    curves = ChunkCurves([1], 1, {1: RouteChunks([ch(5.0, [(0, 5.0)])], [ch(NAN, [(0, 5.0)])])})
    assert not chunk_crosscheck(run, curves, TOL_DEFAULT).passed


def test_nan_phi_of_a_non_final_priority_fails():
    run = run_priority_bucket()
    run.edges[1].phi = NAN
    assert not phi_priority(run, TOL_DEFAULT).passed


def test_chunk_count_mismatch_fails_crosscheck():
    run = run_two_roots_one_link([(1, 5.0)], [(1, 5.0)])
    curves = ChunkCurves(
        [1], 1, {1: RouteChunks([ch(3.0, [(0, 3.0)]), ch(2.0, [(0, 2.0)])], [ch(5.0, [(0, 5.0)])])}
    )
    c = chunk_crosscheck(run, curves, TOL_DEFAULT)
    assert not c.passed
    assert c.failures[0].cell == 1


def test_crosscheck_mass_mismatch_fails():
    run = run_two_roots_one_link([(1, 5.0)], [(1, 5.0)])
    curves = ChunkCurves([1], 1, {1: RouteChunks([ch(6.0, [(0, 6.0)])], [ch(5.0, [(0, 5.0)])])})
    assert not chunk_crosscheck(run, curves, TOL_DEFAULT).passed


def test_crosscheck_skipped_when_none():
    r = verify_record(run_two_split(), None, TOL_DEFAULT)
    assert len(r.checks) == 5
    assert all(c.name != "chunk_crosscheck" for c in r.checks)


# ---------------------------------------------------------------- golden solution records

# (groups, edges, terminals) of the reference solution records.
PINS = {"test_network_1": (155, 151, 97), "test_network_3": (211, 191, 82)}
SCENARIOS = {"test_network_1": network_1, "test_network_3": network_3}
RECORD_CHECKS = [
    "forest_wellformed",
    "split_proportional",
    "tiling_conserved",
    "order_preserved",
    "phi_priority",
]


def golden_record(name):
    return G.record(G.load(name))


@pytest.mark.parametrize("name", list(PINS))
def test_golden_record_passes_and_drains(name):
    run = golden_record(name)
    report = verify_record(run, None, TOL_DEFAULT)
    assert report.overall, {c.name: c.failures[:3] for c in report.checks if not c.passed}
    assert [c.name for c in report.checks] == RECORD_CHECKS
    assert (len(run.groups), len(run.edges), len(run.terminals)) == PINS[name]
    # Finite demand over the run's horizon: everything leaves the network.
    assert live_residual_mass(run) < 1e-6


@pytest.mark.parametrize("name", list(PINS))
def test_golden_record_report_is_deterministic(name):
    run = golden_record(name)
    r1, r2 = verify_record(run), verify_record(run)
    summary = lambda r: [(c.name, c.passed, len(c.failures)) for c in r.checks]  # noqa: E731
    assert r1.overall == r2.overall and summary(r1) == summary(r2)


# ---------------------------------------------------------------- planted defects


def plant_forest(run):
    # Move one child's creation to before its parent's.
    groups = {g.id: g for g in run.groups}
    e = run.edges[len(run.edges) // 2]
    groups[e.child].tick = groups[e.parent].tick - 1


def plant_split(run):
    # Raise one split fraction by 10 percent. The child's amounts no longer
    # equal phi times the parent's amounts. A larger phi leaves less mass
    # behind, so the priority check is not affected.
    groups = {g.id: g for g in run.groups}
    e = next(e for e in run.edges if all(m > 1e-3 for _, m in groups[e.child].per_route))
    e.phi *= 1.1


def plant_tiling(run):
    # Report one more vehicle at the end of one component than it held.
    run.terminals[len(run.terminals) // 2].mass += 1.0


def plant_order(run):
    # Swap two adjacent exit entries whose entry positions differ.
    parents_of = {}
    for e in run.edges:
        parents_of.setdefault(e.child, []).append(e.parent)
    for link in run.links:
        seq = run.per_link.get(link)
        if seq is None:
            continue
        tail_pos = {}
        for i, (cid, _) in enumerate(seq.tail):
            tail_pos.setdefault(cid, i)
        cache = {}
        pos = [_resolve_min_tail_pos(h, tail_pos, parents_of, cache) for h, _ in seq.head]
        for i in range(len(pos) - 1):
            if pos[i] is not None and pos[i + 1] is not None and pos[i] < pos[i + 1]:
                seq.head[i], seq.head[i + 1] = seq.head[i + 1], seq.head[i]
                return
    raise AssertionError("no adjacent exits with distinct entry positions")


def plant_priority_zero(run):
    # Record one cut at priority 0. Priorities start at 1.
    e = next(e for e in run.edges if e.g is not None)
    e.g = 0


def plant_priority_unpaired(run):
    # Drop the cell of one cut but keep its priority.
    e = next(e for e in run.edges if e.g is not None)
    e.cell = None


def plant_priority_duplicate(run):
    # Give a second parent the priority of another parent cut in the same
    # cell and time step.
    buckets = {}
    for e in run.edges:
        if e.cell is not None:
            buckets.setdefault((e.cell, e.tick), {}).setdefault(e.parent, []).append(e)
    for parents in buckets.values():
        if len(parents) >= 2:
            (pa, ea), (pb, eb) = sorted(parents.items())[:2]
            for e in eb:
                e.g = ea[0].g
            return
    pytest.skip("no cell and time step with two cut parents in this record")


PLANTS = [
    ("forest_wellformed", plant_forest),
    ("split_proportional", plant_split),
    ("tiling_conserved", plant_tiling),
    ("order_preserved", plant_order),
    ("phi_priority", plant_priority_zero),
    ("phi_priority", plant_priority_unpaired),
    ("phi_priority", plant_priority_duplicate),
]


@pytest.mark.parametrize("name", list(PINS))
@pytest.mark.parametrize("check,plant", PLANTS, ids=[p.__name__ for _, p in PLANTS])
def test_planted_defect_fails_only_its_check(name, check, plant):
    run = copy.deepcopy(golden_record(name))
    plant(run)
    report = verify_record(run, None, TOL_DEFAULT)
    assert {c.name for c in report.checks if not c.passed} == {check}, {
        c.name: c.failures[:2] for c in report.checks if not c.passed
    }


# ---------------------------------------------------------------- with the exact engine


def engine_run(name, method):
    mod = pytest.importorskip("exactfifo.exact.engine")
    sc = SCENARIOS[name]
    net, demand = sc.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    out = getattr(mod.ExactFifoCtm(), method)(
        g, demand, routes, LoadParams(sc.NUM_STEPS), list(sc.LINKS), CollectingSink()
    )
    return out[1]


@pytest.mark.parametrize("name", list(PINS))
def test_golden_record_matches_chunk_curves(name):
    curves = engine_run(name, "load_chunks")
    run = golden_record(name)
    report = verify_record(run, curves, TOL_DEFAULT)
    assert report.overall, {c.name: c.failures[:3] for c in report.checks if not c.passed}
    assert report.checks[-1].name == "chunk_crosscheck"


@pytest.mark.parametrize("name", list(PINS))
def test_planted_chunk_mass_fails_only_crosscheck(name):
    curves = copy.deepcopy(engine_run(name, "load_chunks"))
    link = next(l for l in curves.links if curves.per_link.get(l) and curves.per_link[l].head)
    curves.per_link[link].head[0].total += 1.0
    report = verify_record(golden_record(name), curves, TOL_DEFAULT)
    assert {c.name for c in report.checks if not c.passed} == {"chunk_crosscheck"}


@pytest.mark.parametrize("name", list(PINS))
def test_engine_record_is_deterministic(name):
    a = engine_run(name, "load_lineage")
    b = engine_run(name, "load_lineage")
    assert a == b


def test_network_1_has_four_merge_components_with_two_parents():
    """docs/verification.md states that four components on test network 1 have two parents,
    one for each route, and that all of them come from merges."""
    from collections import defaultdict

    run = G.record(G.load("test_network_1"))
    parents = defaultdict(list)
    for e in run.edges:
        parents[e.child].append(e)
    multi = {c: es for c, es in parents.items() if len(es) > 1}
    assert len(multi) == 4
    by_id = {g.id: g for g in run.groups}
    for child, edges in multi.items():
        assert by_id[child].cause == SplitCause.MERGE
        routes = [r for e in edges for r, _ in by_id[e.parent].per_route]
        assert len(routes) == len(set(routes)), "each route comes from one parent"
