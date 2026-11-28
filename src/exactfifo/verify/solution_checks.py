"""Second-stage checks of a solution, read from the per-step cell records of a run.

Each check reads the occupancy, inflow and outflow that a loading model
recorded for every cell in every time step and tests one property that every
correct solution of the cell transmission model has. The checks run no
simulation. ``verify_solution`` runs them all and reports ``overall`` as the
logical AND of the individual results. Each failed check keeps the cell, the
time step and a description of up to 64 failures, so a failure can be located.
Every comparison is written so that a NaN or an infinite value where a finite
one is required fails the check instead of slipping past it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal

from exactfifo import _debug
from exactfifo._numerics import nan_ignoring_max, nan_ignoring_min, left_fold_sum
from exactfifo.curves import CommodityCurves
from exactfifo.discretize import CellGraph, DiscretizeParams, courant_number
from exactfifo.flow import receiving, sending
from exactfifo.loader import StepState
from exactfifo.network import Network

# A check keeps at most this many failure locations.
MAX_FAILURES = 64

# Default numeric slack of verify_solution.
TOL_SOLUTION = 1e-6

# Floor on the slack of the checks that recompute flows from occupancy.
RECOMPUTE_TOL_FLOOR = 1e-3

# Fixed slack of the Courant-number check.
CFL_TOL = 1e-9


def fmt(x: float) -> str:
    """Format a float the way the reference implementation prints it.

    Integral values print without a decimal point and no value uses an
    exponent, so ``5.0`` prints as ``5`` and ``1e-7`` as ``0.0000001``.
    Infinities print as ``inf`` and ``-inf`` and NaN as ``NaN``. The text is
    for failure messages only and never enters a computation.
    """
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "inf" if x > 0 else "-inf"
    s = format(Decimal(repr(x)), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


@dataclass
class Failure:
    """One failure location.

    ``cell`` is a cell id for the solution checks. The record checks use it
    for the id their docstring names (a component id, a position or a link).
    ``tick`` is the time step.
    """

    cell: int
    tick: int
    detail: str


@dataclass
class CheckResult:
    """The result of one check: its name, whether it passed and where it failed."""

    name: str
    passed: bool = True
    failures: list[Failure] = field(default_factory=list)

    def fail(self, cell: int, tick: int, detail: str) -> None:
        """Mark the check failed and keep the location while fewer than 64 are kept."""
        self.passed = False
        if len(self.failures) < MAX_FAILURES:
            self.failures.append(Failure(cell, tick, detail))


@dataclass
class SolutionVerification:
    """All check results of one run. ``overall`` is true when every check passed."""

    overall: bool
    checks: list[CheckResult]

    def check(self, name: str) -> CheckResult:
        """The result of the check called ``name``. Raises ``KeyError`` when absent."""
        for c in self.checks:
            if c.name == name:
                return c
        raise KeyError(name)


def verify_solution(
    steps: list[StepState],
    graph: CellGraph,
    net: Network,
    params: DiscretizeParams,
    curves: CommodityCurves | None = None,
    tol: float = TOL_SOLUTION,
) -> SolutionVerification:
    """Run the solution checks on the per-step cell records of one run.

    ``steps[t].cells[c]`` holds cell ``c`` at the end of time step ``t``. The
    seventh check, ``inflow_breakdown``, runs only when ``curves`` is given.
    ``tol`` is the numeric slack. The checks ``flow_maximal``, ``merge_rule``
    and ``inflow_breakdown`` raise it to at least 1e-3, because flows
    recomputed from occupancy carry larger rounding error than sums of
    occupancy. The ``cfl`` check uses a fixed slack of 1e-9.

    Time O(steps x cells + links), space O(1) beyond the report.
    """
    checks = [
        occupancy_bounds(steps, graph, tol),
        cell_flow_conservation(steps, tol),
        flow_conservation(steps, graph, tol),
        flow_maximal(steps, graph, tol),
        merge_rule(steps, graph, tol),
        cfl(net, params),
    ]
    if curves is not None:
        checks.append(inflow_breakdown(steps, graph, curves, tol))
    overall = all(c.passed for c in checks)
    if _debug.DEBUG:
        _debug.calc_verify.debug(
            "verify_solution overall=%s failed=%s",
            overall,
            [c.name for c in checks if not c.passed],
        )
    return SolutionVerification(overall, checks)


def occupancy_bounds(steps: list[StepState], graph: CellGraph, tol: float) -> CheckResult:
    """Check that every occupancy lies between 0 and the cell's jam occupancy.

    A cell holds a nonnegative number of vehicles and can never hold more
    than its jam occupancy ``n_max``, so a value outside ``[0, n_max]`` means
    the model created or overfilled mass. The check fails when an occupancy is
    not finite, below ``-tol`` or above ``n_max + tol``. Cells with infinite
    ``n_max`` (dummy cells) have no upper bound. Time O(steps x cells).
    """
    r = CheckResult("occupancy_bounds")
    for t, step in enumerate(steps):
        for c, cs in enumerate(step.cells):
            if not math.isfinite(cs.occupancy):
                r.fail(c, t, f"occupancy {fmt(cs.occupancy)} is not finite")
                continue
            if cs.occupancy < -tol:
                r.fail(c, t, f"negative occupancy {fmt(cs.occupancy)}")
            nmax = graph.cells[c].n_max
            if not (cs.occupancy <= nmax + tol):
                r.fail(c, t, f"occ {fmt(cs.occupancy)} > n_max {fmt(nmax)}")
    return r


def cell_flow_conservation(steps: list[StepState], tol: float) -> CheckResult:
    """Check that each cell's occupancy changes by its inflow minus its outflow.

    Vehicles are neither created nor lost inside a cell, so the occupancy at
    the end of time step ``t`` must equal the occupancy at the end of step
    ``t - 1`` plus the inflow minus the outflow of step ``t``. Every cell is
    empty before step 0, so step 0 is balanced against an occupancy of 0. For
    the exact
    engine this is a real cross-check, because its occupancy is the sum of its
    traffic components. For the aggregate model it holds by construction. The
    check fails when the two sides differ by more than ``tol`` or the
    difference is not finite. Time O(steps x cells).
    """
    r = CheckResult("cell_flow_conservation")
    for t in range(len(steps)):
        for c in range(len(steps[t].cells)):
            prev = 0.0 if t == 0 else steps[t - 1].cells[c].occupancy
            cur = steps[t].cells[c]
            expected = prev + cur.inflow - cur.outflow
            if not (abs(cur.occupancy - expected) <= tol):
                r.fail(
                    c,
                    t,
                    f"occ {fmt(cur.occupancy)} != prev {fmt(prev)} + in {fmt(cur.inflow)}"
                    f" - out {fmt(cur.outflow)}",
                )
    return r


def flow_conservation(steps: list[StepState], graph: CellGraph, tol: float) -> CheckResult:
    """Check that every junction passes on exactly the flow it receives.

    A node stores no vehicles, so in each time step the total outflow of the
    cells entering a junction must equal the total inflow of the cells leaving
    it. The check fails when the two totals differ by more than ``tol``. The
    failure is placed at the junction's first entering cell.
    Time O(steps x junction cells).
    """
    r = CheckResult("flow_conservation")
    for t, step in enumerate(steps):
        for junc in graph.junctions():
            out_of_in = left_fold_sum(step.cells[c].outflow for c in junc.in_cells)
            into_out = left_fold_sum(step.cells[c].inflow for c in junc.out_cells)
            if not (abs(out_of_in - into_out) <= tol):
                r.fail(
                    junc.in_cells[0],
                    t,
                    f"junction {junc.node}: in-outflow {fmt(out_of_in)} != out-inflow"
                    f" {fmt(into_out)}",
                )
    return r


def flow_maximal(steps: list[StepState], graph: CellGraph, tol: float) -> CheckResult:
    """Check that flow between two cells in series is as large as the model allows.

    The cell transmission model sends ``min(sending, receiving)`` from a cell
    to its only successor, where both are computed from the occupancies at the
    start of the time step (Daganzo, 1994). A smaller flow holds vehicles back
    without cause and a larger one overfills the receiving cell. The check
    covers only cells with exactly one successor that is not a sink and whose
    successor has exactly one predecessor. Junction cells are covered by the
    node-model checks and by ``merge_rule``. The check fails when the recorded
    outflow differs from the recomputed value by more than ``max(tol, 1e-3)``.
    Time O(steps x cells).
    """
    r = CheckResult("flow_maximal")
    slack = nan_ignoring_max(tol, RECOMPUTE_TOL_FLOOR)
    for t in range(1, len(steps)):
        for c in range(len(steps[t].cells)):
            if len(graph.succ[c]) != 1 or graph.is_sink(c):
                continue
            d = graph.succ[c][0]
            if len(graph.pred[d]) != 1:
                continue  # merge receivers are covered by the node model
            occ_prev = steps[t - 1].cells[c].occupancy
            occ_d_prev = steps[t - 1].cells[d].occupancy
            s = sending(occ_prev, graph.cells[c].q_max)
            rr = receiving(occ_d_prev, graph.cells[d].q_max, graph.cells[d].n_max)
            expected = nan_ignoring_min(s, rr)
            got = steps[t].cells[c].outflow
            if not (abs(got - expected) <= slack):
                r.fail(
                    c,
                    t,
                    f"outflow {fmt(got)} != min(send {fmt(s)}, recv {fmt(rr)})={fmt(expected)}",
                )
    return r


def merge_rule(steps: list[StepState], graph: CellGraph, tol: float) -> CheckResult:
    """Check that no merge cell receives more than its receiving flow.

    A cell with several predecessors can accept at most its receiving flow,
    computed from its occupancy at the start of the time step (zero before the
    first step). More inflow than that would overfill the cell. This is a
    coarse check of the merge. The exact share each entering cell gets is
    checked by the node model while the run is in progress. The check fails
    when the inflow exceeds the receiving flow by more than
    ``max(tol, 1e-3)``, or when either is NaN. An infinite receiving flow sets
    no bound on a finite inflow. Time O(steps x cells).
    """
    r = CheckResult("merge_rule")
    slack = nan_ignoring_max(tol, RECOMPUTE_TOL_FLOOR)
    for t, step in enumerate(steps):
        for c in range(len(step.cells)):
            if not graph.is_merge(c):
                continue
            nmax = graph.cells[c].n_max
            occ_prev = 0.0 if t == 0 else steps[t - 1].cells[c].occupancy
            rr = receiving(occ_prev, graph.cells[c].q_max, nmax)
            if not (step.cells[c].inflow <= rr + slack):
                r.fail(c, t, f"merge inflow {fmt(step.cells[c].inflow)} > receiving {fmt(rr)}")
    return r


def cfl(net: Network, params: DiscretizeParams) -> CheckResult:
    """Check that the Courant number of every real link is at most 1.

    The cell transmission model is stable only when no vehicle can cross more
    than one cell in one time step (Courant, Friedrichs and Lewy, 1928;
    Daganzo, 1994). This is a property of the network and the time step, not
    of the run. Dummy links are skipped. The check fails when a Courant number
    exceeds ``1 + 1e-9``. The failure's ``cell`` is the link's position in the
    network's link list and its ``tick`` is 0. Time O(links).
    """
    r = CheckResult("cfl")
    for i, link in enumerate(net.links()):
        if link.is_dummy:
            continue
        cn = courant_number(link, params)
        if not (cn <= 1.0 + CFL_TOL):
            r.fail(i, 0, f"link {link.id} courant {fmt(cn)} > 1")
    return r


def inflow_breakdown(
    steps: list[StepState],
    graph: CellGraph,
    curves: CommodityCurves,
    tol: float,
) -> CheckResult:
    """Check that the cell records and the cumulative curves report the same flow.

    A run records flow twice, once as per-step cell outflow and once as
    cumulative curves summed over routes at each recorded link's exit. The
    outflow of a link's last cell in time step ``t`` must equal the increase of
    the link's total exit curve from step ``t - 1`` to step ``t``. The curve is
    0 before step 0, so step 0 compares the curve's first value with the
    outflow of step 0. A difference means one of the two recordings lost or
    invented flow. Links without a last
    cell or without a total exit curve are skipped. The check fails when the
    two values differ by more than ``max(tol, 1e-3)``.
    Time O(links x steps).
    """
    r = CheckResult("inflow_breakdown")
    slack = nan_ignoring_max(tol, RECOMPUTE_TOL_FLOOR)
    for link in curves.links:
        head = graph.last_cell_of(link)
        if head is None:
            continue
        total = curves.total_down.get(link)
        if total is None:
            continue
        for t in range(min(len(total), len(steps))):
            curve_delta = total[t] - (0.0 if t == 0 else total[t - 1])
            step_out = steps[t].cells[head].outflow
            if not (abs(curve_delta - step_out) <= slack):
                r.fail(
                    head,
                    t,
                    f"link {link} curve down-delta {fmt(curve_delta)} != cell outflow"
                    f" {fmt(step_out)}",
                )
    return r
