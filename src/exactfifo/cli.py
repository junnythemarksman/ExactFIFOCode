"""Command-line tool that lists, runs and verifies the four test networks.

``exactfifo list`` names the networks. ``exactfifo run <network>`` runs the
model variants on a network and prints the metrics the reference
implementation's tool prints for it, with ``--check`` comparing each pinned
metric against the ``expected`` values of the scenario module. ``exactfifo
verify <network>`` runs the second-stage solution checks on each variant's
per-step cell records and, for the exact engine, the checks of its solution
record.

Reports go to standard output and diagnostics to standard error through the
``logging`` module. ``--debug`` turns on the invariant checks and the ``calc.*``
and ``perf.*`` debug logs (see ``exactfifo._debug``).

Exit codes are 0 on success, 1 when a pin is not reproduced or a check fails,
2 on a usage error and 3 when an input file cannot be read or is invalid.
Usage errors include an unknown network, a variant the network does not
report, ``--check`` on a variant with no pinned metric and missing Sioux Falls
data. Input errors include a Sioux Falls file that differs from its pinned
digest, a malformed CSV file, an invalid network and a file that cannot be
opened or decoded. They print one line to standard error. ``--debug`` goes
after the subcommand, and ``--version`` before it.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from dataclasses import dataclass, field
from importlib import metadata

import exactfifo
from exactfifo import _debug
from exactfifo.afifo_ctm import AFifoCtm, Level
from exactfifo.aggregate_ctm import AggregateCtm
from exactfifo.chunks import ChunkCurvesBuilder, commodity_to_chunks
from exactfifo.curves import CommodityCurvesBuilder
from exactfifo.discretize import DiscretizeParams, build_cell_graph
from exactfifo.exact.engine import (
    ChunkRecorder,
    CommodityRecorder,
    ExactFifoCtm,
    FlowRecorder,
    LineageRecorder,
)
from exactfifo.exact.record import SolutionRecordBuilder
from exactfifo.io_csv import IoError
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.metrics.link_score import fifo_deviation
from exactfifo.metrics.order_deviation import fifo_order_deviation
from exactfifo.metrics.pair_count import fifo_order_bounds
from exactfifo.metrics.slice_score import fifo_deviation_chunks
from exactfifo.network import NetworkError, ParseNodeKindError
from exactfifo.proportional_ctm import ProportionalCtm
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import sioux_falls, network_1, network_2, network_3
from exactfifo.verify.record_checks import TOL_DEFAULT, verify_record
from exactfifo.verify.solution_checks import verify_solution

_log = logging.getLogger("perf.cli")

SCHEMA_VERSION = 1
VARIANTS = ("aggregate", "proportional", "exact", "afifo")
# Slack of the solution checks, as in the reference tool.
VERIFY_TOL = 1e-6
# Spacing of the cumulative counts at which the link and slice scores are read.
DV = 0.5
# Tolerance of the pair score's FIFO verdict, as in the reference tool. Only the
# score is reported, so it does not change a printed value.
ORDER_TOL = 1e-9
# Variants whose runs carry pins at the reference step counts. The aggregate
# model records no per-route curves, so it has none.
PINNED_VARIANTS = ("exact", "proportional", "afifo")
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_INPUT = 3
# Errors of reading or validating input files. They exit with EXIT_INPUT and one
# line on standard error. Any other exception is a bug and keeps its traceback.
INPUT_ERRORS = (IoError, NetworkError, ParseNodeKindError, UnicodeDecodeError, OSError)
SIOUX_LINKS = list(range(1, 77))
SIOUX_MISSING = (
    "the Sioux Falls input files are not present; run "
    "`python scripts/fetch_sioux_falls.py` once to download and derive them; the script "
    "writes into the source tree, so it needs a clone of the repository installed with "
    "`pip install -e .`"
)


@dataclass(frozen=True)
class NetworkInfo:
    """One network of ``exactfifo list``.

    ``run_variants`` are the variants the reference tool reports for the
    network and ``verify_variants`` the ones it verifies. ``--variant all``
    selects them. ``run`` also accepts ``aggregate`` on every network, and
    ``verify`` accepts every variant.
    """

    name: str
    about: str
    run_variants: tuple[str, ...]
    verify_variants: tuple[str, ...]


NETWORKS: dict[str, NetworkInfo] = {
    n.name: n
    for n in (
        NetworkInfo(
            "test-network-1",
            "two routes merge onto link 3 and diverge after it; the proportional model mixes their order",
            ("exact", "proportional", "afifo"),
            ("exact", "proportional"),
        ),
        NetworkInfo(
            "test-network-2",
            "a loop with four overlapping routes; the number of traffic components grows under sustained demand",
            ("exact",),
            ("exact",),
        ),
        NetworkInfo(
            "test-network-3",
            "a general intersection; vehicles at the front of in-link 1 hold back the vehicles behind them",
            ("exact", "proportional"),
            ("exact", "proportional"),
        ),
        NetworkInfo(
            "sioux-falls",
            "24 zones and 76 links; growth, link scores and pair counts at scale (data fetched separately)",
            ("exact", "proportional", "afifo"),
            ("exact", "proportional"),
        ),
    )
}


# ---------------------------------------------------------------- report types


@dataclass
class Metric:
    """One reported value. ``expected`` and ``tolerance`` are set for pinned metrics only."""

    name: str
    value: float
    expected: float | None = None
    tolerance: float | None = None

    def passed(self) -> bool:
        """``|value - expected| <= tolerance`` with a finite value, so a NaN never passes."""
        assert self.expected is not None and self.tolerance is not None
        return math.isfinite(self.value) and abs(self.value - self.expected) <= self.tolerance


@dataclass
class VariantReport:
    name: str
    metrics: list[Metric] = field(default_factory=list)

    def get(self, name: str) -> Metric:
        """The metric called ``name``. Raises ``KeyError`` when absent."""
        for m in self.metrics:
            if m.name == name:
                return m
        raise KeyError(name)


@dataclass
class RunReport:
    """Facts and per-variant metrics of one network run, plus the outcome of ``--check``."""

    network: str
    facts: list[tuple[str, float]] = field(default_factory=list)
    variants: list[VariantReport] = field(default_factory=list)
    check_enabled: bool = False
    check_passed: bool = True

    def variant(self, name: str) -> VariantReport:
        """The report of variant ``name``. Raises ``KeyError`` when absent."""
        for v in self.variants:
            if v.name == name:
                return v
        raise KeyError(name)

    def pinned(self) -> list[tuple[str, Metric]]:
        return [(v.name, m) for v in self.variants for m in v.metrics if m.expected is not None]


def apply_check(report: RunReport) -> bool:
    """Compare every pinned metric with its expected value and record the outcome."""
    report.check_enabled = True
    report.check_passed = all(m.passed() for _, m in report.pinned())
    return report.check_passed


# ---------------------------------------------------------------- shared helpers


class _NullSink:
    def on_step(self, step) -> None:
        pass


def _fan_out(hook: str):
    def forward(self, *args) -> None:
        for r in self.recorders:
            getattr(r, hook)(*args)

    return forward


class _Tee(FlowRecorder):
    """Forwards every engine event to several recorders, so one exact run feeds them all.

    The recorders only read the events, so the run is the same as one run per
    recorder and the outputs are identical.
    """

    def __init__(self, *recorders: FlowRecorder) -> None:
        self.recorders = recorders


for _hook in (
    "on_outflow", "on_inflow", "on_departure", "on_arrival", "commit", "on_split",
    "on_population", "on_group_created", "on_split_edge", "on_tick_end", "on_terminal",
):
    setattr(_Tee, _hook, _fan_out(_hook))


def _exact_records(graph, demand, routes, steps, links, sink, chunks=False, lineage=False):
    """Run the exact engine once and return its commodity curves, chunks and solution record.

    Chunks and the record are ``None`` unless requested.
    """
    cc_b = CommodityCurvesBuilder.new(graph, links, routes, steps)
    recorders: list[FlowRecorder] = [CommodityRecorder(cc_b)]
    ch_b = ChunkCurvesBuilder(graph, links, len(routes)) if chunks else None
    if ch_b is not None:
        recorders.append(ChunkRecorder(ch_b))
    rec_b = SolutionRecordBuilder(graph, links) if lineage else None
    if rec_b is not None:
        recorders.append(LineageRecorder(rec_b))
    ExactFifoCtm().run(graph, demand, routes, LoadParams(steps), sink, _Tee(*recorders))
    return (
        cc_b.finish(),
        ch_b.finish() if ch_b is not None else None,
        rec_b.finish() if rec_b is not None else None,
    )


def _commodity(variant, graph, demand, routes, steps, links, sink=None):
    """Commodity curves of ``links`` from the proportional, exact or A-FIFO model."""
    sink = _NullSink() if sink is None else sink
    params = LoadParams(steps)
    if variant == "proportional":
        return ProportionalCtm().load_commodity(graph, demand, routes, params, links, sink)[1]
    if variant == "afifo":
        return AFifoCtm(Level.L2).load_commodity(graph, demand, routes, params, links, sink)[1]
    return _exact_records(graph, demand, routes, steps, links, sink)[0]


class _Pins:
    """Builds metrics, attaching pins only when the run uses the reference step counts."""

    def __init__(self, active: bool) -> None:
        self.active = active

    def __call__(self, name: str, value: float, expected: float | None = None, tol: float | None = None) -> Metric:
        if self.active and expected is not None:
            return Metric(name, value, float(expected), float(tol if tol is not None else 0.0))
        return Metric(name, value)


def _order_metrics(
    pin: _Pins,
    curves,
    routes,
    pins: tuple[float, float, float, float] | None,
    tol4: float,
    tol_pairs: float,
    dv: float,
    tick_s: float,
):
    """Pair score D, pair count Q, coverage, upper bound Q + tau, PVP and VPU over the network.

    ``pins`` holds the expected D, Q, coverage and upper bound, or ``None``.
    D is read at count spacing ``dv`` and tick ``tick_s``.
    """
    d = fifo_order_deviation(curves, routes, dv, tick_s, ORDER_TOL).network_max
    b = fifo_order_bounds(curves, routes)
    dp, q, cov, up = pins if pins is not None else (None, None, None, None)
    return [
        pin("pair_score_d", d, dp, tol4),
        pin("pair_count_q", b.network_lower_veh2, q, tol_pairs),
        pin("coverage", b.coverage(), cov, tol4),
        pin("upper_bound", b.network_upper_veh2, up, tol_pairs),
        pin("pvp", b.pvp),
        pin("vpu", b.vpu),
    ]


def _aggregate(pin: _Pins, graph, net, demand, routes, steps) -> VariantReport:
    """Vehicle totals of the aggregate model, which records no per-route curves."""
    s = AggregateCtm().load(graph, net, demand, routes, LoadParams(steps), _NullSink())
    return VariantReport(
        "aggregate",
        [
            pin("vehicles_injected", s.cumulative_injected),
            pin("vehicles_exited", s.cumulative_exited),
            pin("vehicles_in_network", s.cumulative_injected - s.cumulative_exited),
        ],
    )


def _link_tv(dev, link: int) -> float:
    d = dev.per_link.get(link)
    return d.composition_tv if d is not None else math.nan


def _variant_order(requested: tuple[str, ...]) -> list[str]:
    """Requested variants in display order: exact, proportional, afifo, aggregate."""
    return [v for v in ("exact", "proportional", "afifo", "aggregate") if v in requested]


# ---------------------------------------------------------------- per-network runs


def _run_network_1(variants, steps: int | None) -> RunReport:
    m, exp = network_1, network_1.expected
    pin = _Pins(steps is None)
    steps = m.NUM_STEPS if steps is None else steps
    net, demand = m.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    r = RunReport("test-network-1")
    r.facts = [("cells", len(g.cells)), ("routes", len(routes)), ("steps", steps), ("vehicles", demand.total())]
    pins = {
        "exact": ("EXACT_TV_LINK3", "EXACT_ORDER"),
        "proportional": ("COMMODITY_TV_LINK3", "COMMODITY_ORDER"),
        "afifo": ("LEVEL2_TV_LINK3", "LEVEL2_ORDER"),
    }
    for v in _variant_order(variants):
        if v == "aggregate":
            r.variants.append(_aggregate(pin, g, net, demand, routes, steps))
            continue
        cc = _commodity(v, g, demand, routes, steps, m.LINKS)
        tv_name, order = pins[v]
        tv = _link_tv(fifo_deviation(cc, m.DV, m.TICK_S), 3)
        order_pins = tuple(getattr(exp, f"{order}_{k}") for k in ("D", "PAIRS", "COVERAGE", "UPPER"))
        r.variants.append(
            VariantReport(
                v,
                [pin("link3_link_score", tv, getattr(exp, tv_name), exp.TOL_4DP)]
                + _order_metrics(pin, cc, routes, order_pins, exp.TOL_4DP, exp.TOL_PAIRS, m.DV, m.TICK_S),
            )
        )
    return r


def _population(report, step: int) -> float:
    return float(report.per_tick[step].population) if step < len(report.per_tick) else math.nan


def _run_network_2(variants, steps: int | None) -> RunReport:
    m, exp = network_2, network_2.expected
    pin = _Pins(steps is None)
    steps = exp.NUM_STEPS if steps is None else steps
    net, routes, demand = m.build(m.Cfg.faithful(False))
    g = build_cell_graph(net)
    r = RunReport("test-network-2")
    r.facts = [("cells", len(g.cells)), ("routes", len(routes)), ("steps", steps)]
    for v in _variant_order(variants):
        if v == "aggregate":
            r.variants.append(_aggregate(pin, g, net, demand, routes, steps))
            continue

        def growth(cfg):
            n, rs, d = m.build(cfg)
            return ExactFifoCtm().load_growth(build_cell_graph(n), d, rs, LoadParams(steps), _NullSink())[1]

        def populations(prefix, report, pinned):
            return [
                pin(f"{prefix}population_step_{t}", _population(report, t), want)
                for t, want in pinned
                if t < steps
            ]

        faithful = growth(m.Cfg.faithful(False))
        irr = growth(m.Cfg.bench(False))
        rat = growth(m.Cfg.bench(True))
        metrics = populations(
            "",
            faithful,
            [(79, exp.FAITHFUL_POP_T79), (200, exp.FAITHFUL_POP_T200), (399, exp.FAITHFUL_POP_T399)],
        )
        metrics.append(pin("accounting_closes", 1.0 if faithful.accounting_closes() else 0.0, 1.0, 0.0))
        metrics += populations("bounded_irrational_", irr, [(200, exp.BENCH_IRR[0]), (399, exp.BENCH_IRR[1])])
        metrics += populations("bounded_rational_", rat, [(200, exp.BENCH_RAT[0]), (399, exp.BENCH_RAT[1])])
        r.variants.append(VariantReport(v, metrics))
    return r


def _first_open_exit(cc) -> float:
    """First step with a departure of route 0 (the open exit) from link 1, NaN if none."""
    down = cc.down.get((1, 0))
    if down is None:
        return math.nan
    return next((float(t) for t, x in enumerate(down) if x > 1e-9), math.nan)


def _run_network_3(variants, steps: int | None) -> RunReport:
    m, exp = network_3, network_3.expected
    pin = _Pins(steps is None)
    steps = m.NUM_STEPS if steps is None else steps
    net, demand = m.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    r = RunReport("test-network-3")
    r.facts = [("cells", len(g.cells)), ("routes", len(routes)), ("steps", steps), ("vehicles", demand.total())]
    for v in _variant_order(variants):
        if v == "aggregate":
            r.variants.append(_aggregate(pin, g, net, demand, routes, steps))
        elif v == "exact":
            cc, ch, _ = _exact_records(g, demand, routes, steps, m.LINKS, _NullSink(), chunks=True)
            tv = _link_tv(fifo_deviation_chunks(ch, DV), 1)
            r.variants.append(
                VariantReport(
                    v,
                    [
                        pin("link1_slice_score", tv, 0.0, exp.EXACT_TV_LINK1_MAX),
                        pin("first_open_exit_step", _first_open_exit(cc), exp.FIRST_OPEN_EXIT_TICK_EXACT, 0.0),
                    ],
                )
            )
        else:
            cc = _commodity(v, g, demand, routes, steps, m.LINKS)
            tv = _link_tv(fifo_deviation_chunks(commodity_to_chunks(cc), DV), 1)
            r.variants.append(
                VariantReport(
                    v,
                    [
                        pin("link1_slice_score", tv, exp.COMMODITY_TV_LINK1, exp.TOL_4DP),
                        pin("first_open_exit_step", _first_open_exit(cc), exp.FIRST_OPEN_EXIT_TICK_COMMODITY, 0.0),
                    ],
                )
            )
    return r


def _last_max(per_tick):
    """The last sample with the largest population, as a maximum by key that keeps the last tie."""
    best = per_tick[0]
    for tg in per_tick[1:]:
        if tg.population >= best.population:
            best = tg
    return best


def _max_link(dev) -> float:
    """Link with the largest link score, the last in ascending link order on a tie."""
    best, best_tv = math.nan, -math.inf
    for link in sorted(dev.per_link):
        tv = dev.per_link[link].composition_tv
        if tv >= best_tv:
            best, best_tv = float(link), tv
    return best


def _run_sioux_falls(variants, steps: int | None) -> RunReport:
    m, exp = sioux_falls, sioux_falls.expected
    pin = _Pins(steps is None)
    growth_steps = m.NUM_STEPS_GROWTH if steps is None else steps
    dev_steps = m.NUM_STEPS_DEVIATION if steps is None else steps
    net, demand = m.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    veh = demand.total()
    r = RunReport("sioux-falls")
    r.facts = [
        ("cells", len(g.cells)),
        ("routes", len(routes)),
        ("vehicles", veh),
        ("growth_steps", growth_steps),
        ("deviation_steps", dev_steps),
    ]
    order_pins = {
        v: tuple(getattr(exp, f"{p}_ORDER_{k}") for k in ("D", "PAIRS", "COVERAGE", "UPPER"))
        for v, p in (("exact", "EXACT"), ("proportional", "COMMODITY"), ("afifo", "LEVEL2"))
    }
    for v in _variant_order(variants):
        if v == "aggregate":
            r.variants.append(_aggregate(pin, g, net, demand, routes, dev_steps))
            continue
        metrics: list[Metric] = []
        if v == "exact":
            _, growth = ExactFifoCtm().load_growth(g, demand, routes, LoadParams(growth_steps), _NullSink())
            peak = _last_max(growth.per_tick)
            drained = next(
                (float(tg.tick) for tg in growth.per_tick if tg.tick > peak.tick and tg.population == 0), math.nan
            )
            tick_delta, node_delta = growth.tick_vs_node()
            metrics += [
                pin("peak_population", peak.population, exp.PEAK_POPULATION, 0.0),
                pin("peak_step", peak.tick, exp.PEAK_TICK, 0.0),
                pin("drained_by_step", drained, exp.DRAINED_BY_TICK, 0.0),
                pin("tick_boundary_delta", tick_delta, exp.TICK_BOUNDARY_DELTA, 0.0),
                pin("node_delta", node_delta, exp.NODE_DELTA, 0.0),
                pin("cells", len(g.cells), exp.CELLS, 0.0),
                pin("routes", len(routes), exp.ROUTES, 0.0),
                pin("vehicles", veh, exp.VEH_TOTAL, 0.5),
            ]
        cc = _commodity(v, g, demand, routes, dev_steps, SIOUX_LINKS)
        dev = fifo_deviation(cc, DV, 30.0)
        if v == "proportional":
            metrics += [
                pin("link_score_network_mean", dev.network_mean, exp.COMMODITY_DEV_MEAN, exp.TOL_4DP),
                pin("link_score_network_max", dev.network_max, exp.COMMODITY_DEV_MAX, exp.TOL_4DP),
                pin("link_score_max_link", _max_link(dev), exp.COMMODITY_DEV_MAX_LINK, 0.0),
            ]
        else:
            want = exp.EXACT_DEV_MAX if v == "exact" else exp.LEVEL2_DEV_MAX
            metrics.append(pin("link_score_network_max", dev.network_max, want, exp.TOL_4DP))
        metrics += _order_metrics(pin, cc, routes, order_pins[v], exp.TOL_4DP, exp.TOL_PAIRS, DV, 30.0)
        r.variants.append(VariantReport(v, metrics))
    return r


_RUNNERS = {
    "test-network-1": _run_network_1,
    "test-network-2": _run_network_2,
    "test-network-3": _run_network_3,
    "sioux-falls": _run_sioux_falls,
}


def build_report(network: str, variants: tuple[str, ...], steps: int | None = None) -> RunReport:
    """Run ``variants`` on ``network`` and collect the reported metrics.

    ``steps=None`` runs the reference step counts and attaches the pins.
    Another value runs that many steps on every run of the network and
    attaches no pins, because the pins hold only at the reference counts.
    """
    _log.debug("run network=%s variants=%s steps=%s", network, variants, steps)
    return _RUNNERS[network](variants, steps)


# ---------------------------------------------------------------- verify


@dataclass
class VerifyRun:
    """Checks of one variant's run. ``record`` is set for the exact engine only."""

    name: str
    solution: object
    record: object | None = None

    @property
    def overall(self) -> bool:
        return self.solution.overall and (self.record is None or self.record.overall)


def _verify_one(label, variant, net, graph, demand, routes, steps, links) -> VerifyRun:
    params = DiscretizeParams()
    sink = CollectingSink()
    if variant == "aggregate":
        AggregateCtm().load(graph, net, demand, routes, LoadParams(steps), sink)
        return VerifyRun(label, verify_solution(sink.steps, graph, net, params, None, VERIFY_TOL))
    if variant == "exact":
        cc, ch, record = _exact_records(graph, demand, routes, steps, links, sink, chunks=True, lineage=True)
        return VerifyRun(
            label,
            verify_solution(sink.steps, graph, net, params, cc, VERIFY_TOL),
            verify_record(record, ch, TOL_DEFAULT),
        )
    cc = _commodity(variant, graph, demand, routes, steps, links, sink)
    return VerifyRun(label, verify_solution(sink.steps, graph, net, params, cc, VERIFY_TOL))


def build_verification(network: str, variants: tuple[str, ...]) -> list[VerifyRun]:
    """Run ``variants`` on ``network`` at the reference step counts and check their solutions.

    Test network 2 verifies the exact engine on the bounded ring as well,
    under the name ``exact-bounded``, as the reference tool does.
    """
    runs: list[VerifyRun] = []
    if network == "test-network-2":
        m = network_2
        cfgs = [("", m.Cfg.faithful(False))]
        for v in _variant_order(variants):
            if v == "exact":
                cfgs_v = cfgs + [("-bounded", m.Cfg.bench(False))]
            else:
                cfgs_v = cfgs
            for suffix, cfg in cfgs_v:
                net, routes, demand = m.build(cfg)
                g = build_cell_graph(net)
                runs.append(_verify_one(v + suffix, v, net, g, demand, routes, m.expected.NUM_STEPS, []))
        return runs
    if network == "sioux-falls":
        net, demand = sioux_falls.build()
        steps, links = sioux_falls.NUM_STEPS_DEVIATION, SIOUX_LINKS
    else:
        m = network_1 if network == "test-network-1" else network_3
        net, demand = m.build()
        steps, links = m.NUM_STEPS, m.LINKS
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    for v in _variant_order(variants):
        runs.append(_verify_one(v, v, net, g, demand, routes, steps, links))
    return runs


# ---------------------------------------------------------------- output


def fmt_value(v: float) -> str:
    """Up to four decimals with trailing zeros trimmed, and integral values without a point."""
    if math.isnan(v):
        return "NaN"
    if math.isinf(v):
        return "inf" if v > 0 else "-inf"
    if v == math.trunc(v) and abs(v) < 1e15:
        return str(int(v))
    s = f"{v:.4f}"
    return s.rstrip("0").rstrip(".")


def _json_number(v: float) -> float | None:
    """JSON has no NaN or infinity, so such values are written as null."""
    return v if math.isfinite(v) else None


def print_run(report: RunReport) -> None:
    facts = ", ".join(f"{k} {fmt_value(float(v))}" for k, v in report.facts)
    print(f"network    {report.network} ({facts})")
    for v in report.variants:
        for m in v.metrics:
            line = f"variant    {v.name:<13} {m.name:<40} {fmt_value(float(m.value))}"
            if report.check_enabled and m.expected is not None:
                mark = "PASS" if m.passed() else "FAIL"
                line += f"  {mark} expected {m.expected!r} tolerance {m.tolerance!r} observed {float(m.value)!r}"
            print(line)
    if report.check_enabled:
        pinned = report.pinned()
        failed = sum(1 for _, m in pinned if not m.passed())
        tail = "" if failed == 0 else f", {failed} FAIL"
        print(f"check      {len(pinned) - failed}/{len(pinned)} reproduced{tail}")


def run_json(report: RunReport) -> dict:
    def metric(m: Metric) -> dict:
        d = {"name": m.name, "value": _json_number(float(m.value))}
        if m.expected is not None:
            d["expected"] = m.expected
            d["tolerance"] = m.tolerance
            if report.check_enabled:
                d["passed"] = m.passed()
        return d

    return {
        "schema_version": SCHEMA_VERSION,
        "tool_version": _tool_version(),
        "network": report.network,
        "facts": [[k, _json_number(float(v))] for k, v in report.facts],
        "variants": [{"name": v.name, "metrics": [metric(m) for m in v.metrics]} for v in report.variants],
        "check": {
            "enabled": report.check_enabled,
            "passed": report.check_passed,
            "mismatches": [
                {
                    "variant": name,
                    "metric": m.name,
                    "expected": m.expected,
                    "observed": _json_number(float(m.value)),
                }
                for name, m in report.pinned()
                if report.check_enabled and not m.passed()
            ],
        },
    }


def _print_checks(label: str, variant: str, result) -> None:
    for c in result.checks:
        print(f"{label:<10} {variant:<16} {c.name:<26} {'PASS' if c.passed else 'FAIL'}")
        for f in c.failures[:3]:
            print(f"           cell {f.cell} step {f.tick}: {f.detail}")
    print(f"{label:<10} {variant:<16} {'overall':<26} {'PASS' if result.overall else 'FAIL'}")


def print_verification(network: str, runs: list[VerifyRun]) -> None:
    print(f"network    {network}")
    for r in runs:
        _print_checks("solution", r.name, r.solution)
        if r.record is not None:
            _print_checks("record", r.name, r.record)


def verification_json(network: str, runs: list[VerifyRun]) -> dict:
    def block(result) -> dict:
        return {
            "overall": result.overall,
            "checks": [{"name": c.name, "passed": c.passed, "failures": len(c.failures)} for c in result.checks],
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "network": network,
        "variants": [
            {"name": r.name, **block(r.solution), "record": block(r.record) if r.record is not None else None}
            for r in runs
        ],
        "overall": all(r.overall for r in runs),
    }


def _tool_version() -> str:
    """The installed package version, or ``exactfifo.__version__`` when run from a source tree."""
    try:
        return metadata.version("exactfifo")
    except metadata.PackageNotFoundError:
        return exactfifo.__version__


# ---------------------------------------------------------------- entry point


class _FieldsFormatter(logging.Formatter):
    """Appends the ``fields`` of a ``calc.exactfifo`` trace event to its message."""

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        fields = getattr(record, "fields", None)
        if fields:
            text += " " + " ".join(f"{k}={v!r}" for k, v in fields.items())
        return text


def _configure_logging(debug: bool) -> None:
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(_FieldsFormatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    if debug:
        _debug.set_debug(True)


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--debug",
        action="store_true",
        help="turn on the invariant checks and the calc.* and perf.* debug logs (on standard error)",
    )
    p = argparse.ArgumentParser(
        prog="exactfifo",
        description="Run the exact FIFO cell transmission model and its variants on the test networks.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {_tool_version()}")
    sub = p.add_subparsers(dest="cmd", required=True)
    lp = sub.add_parser("list", help="list the networks", parents=[common])
    lp.add_argument("--json", action="store_true", help="print a JSON array")
    variant_help = (
        "model variant; 'all' (the default) selects the variants the reference tool reports for the network"
    )
    rp = sub.add_parser("run", help="run a network and print its metrics", parents=[common])
    rp.add_argument("network")
    rp.add_argument("--variant", choices=VARIANTS + ("all",), default="all", help=variant_help)
    rp.add_argument("--steps", type=int, help="number of time steps (drops the pins)")
    rp.add_argument("--json", action="store_true", help="print the report as JSON")
    rp.add_argument(
        "--check", action="store_true", help="compare pinned metrics with the expected values; exit 1 on a mismatch"
    )
    vp = sub.add_parser("verify", help="run a network and check its solutions", parents=[common])
    vp.add_argument("network")
    vp.add_argument("--variant", choices=VARIANTS + ("all",), default="all", help=variant_help)
    vp.add_argument("--json", action="store_true", help="print the report as JSON")
    return p


def _usage_error(msg: str) -> int:
    print(f"exactfifo: {msg}", file=sys.stderr)
    return EXIT_USAGE


def _select(info: NetworkInfo, variant: str, command: str) -> tuple[str, ...] | None:
    """The variants to run, or ``None`` when ``run`` does not report ``variant`` on this network."""
    if command == "run":
        if variant == "all":
            return info.run_variants
        return (variant,) if variant in info.run_variants + ("aggregate",) else None
    return info.verify_variants if variant == "all" else (variant,)


def main(argv: list[str] | None = None) -> int:
    """Parse ``argv`` (default ``sys.argv[1:]``), run the command and return its exit code.

    ``--debug`` is accepted only after the subcommand. When it turns the debug
    switch on, the switch is turned off again before ``main`` returns.
    """
    args = _parser().parse_args(argv)
    debug_before = _debug.DEBUG
    _configure_logging(args.debug)
    try:
        return _dispatch(args)
    except INPUT_ERRORS as e:
        print(f"exactfifo: cannot use the input: {e}", file=sys.stderr)
        return EXIT_INPUT
    finally:
        if _debug.DEBUG != debug_before:
            _debug.set_debug(debug_before)


def _dispatch(args: argparse.Namespace) -> int:
    """Run the parsed command and return its exit code."""
    if args.cmd == "list":
        if args.json:
            print(json.dumps([{"name": n.name, "about": n.about} for n in NETWORKS.values()], indent=2))
        else:
            for n in NETWORKS.values():
                print(f"{n.name:<16} {n.about}")
        return 0

    info = NETWORKS.get(args.network)
    if info is None:
        return _usage_error(f"unknown network '{args.network}'; available: {', '.join(NETWORKS)}")
    if info.name == "sioux-falls" and not sioux_falls.available():
        return _usage_error(SIOUX_MISSING)
    variants = _select(info, args.variant, args.cmd)
    if variants is None:
        allowed = ", ".join(info.run_variants + ("aggregate",))
        return _usage_error(f"{info.name} does not report variant '{args.variant}'; available: {allowed}")

    if args.cmd == "run":
        if args.steps is not None and args.steps < 1:
            return _usage_error("--steps must be at least 1")
        if args.steps is not None and args.check:
            return _usage_error("--check compares against pins that hold at the reference step counts only, "
                                "so it cannot be combined with --steps")
        # Refuse before the run, which takes minutes on Sioux Falls.
        if args.check and not any(v in PINNED_VARIANTS for v in variants):
            return _usage_error("--check: no pinned metrics for this variant")
        report = build_report(info.name, variants, args.steps)
        passed = apply_check(report) if args.check else True
        if args.json:
            print(json.dumps(run_json(report), indent=2))
        else:
            print_run(report)
        return 0 if passed else EXIT_FAIL

    runs = build_verification(info.name, variants)
    if args.json:
        print(json.dumps(verification_json(info.name, runs), indent=2))
    else:
        print_verification(info.name, runs)
    return 0 if all(r.overall for r in runs) else EXIT_FAIL
