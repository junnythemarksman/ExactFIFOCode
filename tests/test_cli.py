"""Tests of the command-line tool, ported from the reference implementation's CLI tests.

The commands run in process through ``main`` and once through a subprocess.
The Sioux Falls report is built once per session by the ``sioux_run_report``
fixture and shared with the paper parity tests.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from exactfifo import _debug, cli
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import sioux_falls, network_1, network_3

NAMES = ["test-network-1", "test-network-2", "test-network-3", "sioux-falls"]


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_list_names_all_four_networks(capsys):
    code, out, _ = run(capsys, "list")
    assert code == 0
    assert [line.split()[0] for line in out.splitlines()] == NAMES


def test_list_json_is_a_four_element_array(capsys):
    code, out, _ = run(capsys, "list", "--json")
    assert code == 0
    v = json.loads(out)
    assert [d["name"] for d in v] == NAMES
    assert all(d["about"] for d in v)


def test_unknown_network_exits_2_and_lists_names(capsys):
    code, out, err = run(capsys, "run", "nope")
    assert code == 2 and out == ""
    assert "sioux-falls" in err and "test-network-1" in err


def test_unreported_variant_exits_2(capsys):
    code, _, err = run(capsys, "run", "test-network-3", "--variant", "afifo")
    assert code == 2 and "aggregate" in err


def test_sioux_falls_without_data_exits_2_and_names_the_script(capsys, monkeypatch):
    monkeypatch.setattr(sioux_falls, "available", lambda: False)
    for cmd in ("run", "verify"):
        code, out, err = run(capsys, cmd, "sioux-falls")
        assert code == 2 and out == ""
        assert "python scripts/fetch_sioux_falls.py" in err
        assert "pip install -e ." in err


def test_run_network_1_reports_all_three_variants(capsys):
    code, out, _ = run(capsys, "run", "test-network-1")
    assert code == 0
    assert out.startswith("network    test-network-1 (cells 19, routes 2, steps 200, vehicles 80)")
    assert "link3_link_score" in out
    for v in ("exact", "proportional", "afifo"):
        assert f"variant    {v} " in out


def test_run_network_1_is_deterministic(capsys):
    a = run(capsys, "run", "test-network-1")
    b = run(capsys, "run", "test-network-1")
    assert a == b, "identical stdout across invocations"


def test_run_network_1_json_carries_schema_and_metrics(capsys):
    code, out, _ = run(capsys, "run", "test-network-1", "--json")
    assert code == 0
    v = json.loads(out)
    assert v["schema_version"] == 1
    assert v["network"] == "test-network-1"
    assert [e["name"] for e in v["variants"]] == ["exact", "proportional", "afifo"]
    assert v["check"]["enabled"] is False


def test_check_network_1_reproduces(capsys):
    code, out, _ = run(capsys, "run", "test-network-1", "--check")
    assert code == 0
    assert "PASS expected 0.1525" in out and "FAIL" not in out
    assert out.rstrip().endswith("check      15/15 reproduced")


def test_check_network_3_reproduces(capsys):
    code, out, _ = run(capsys, "run", "test-network-3", "--check")
    assert code == 0 and "4/4 reproduced" in out


def test_check_network_2_reproduces(capsys):
    code, out, _ = run(capsys, "run", "test-network-2", "--check")
    assert code == 0 and "8/8 reproduced" in out


def test_check_json_carries_check_block(capsys):
    code, out, _ = run(capsys, "run", "test-network-1", "--json", "--check")
    assert code == 0
    v = json.loads(out)
    assert v["check"] == {"enabled": True, "passed": True, "mismatches": []}


def test_check_reports_a_mismatch_and_exits_1(capsys, monkeypatch):
    monkeypatch.setattr(network_1.expected, "COMMODITY_TV_LINK3", 0.5)
    code, out, _ = run(capsys, "run", "test-network-1", "--check")
    assert code == 1
    assert "FAIL expected 0.5 tolerance 5e-05 observed 0.15245986328744487" in out
    assert "14/15 reproduced, 1 FAIL" in out
    code, out, _ = run(capsys, "run", "test-network-1", "--check", "--json")
    assert code == 1
    assert json.loads(out)["check"]["mismatches"] == [
        {"variant": "proportional", "metric": "link3_link_score", "expected": 0.5, "observed": 0.15245986328744487}
    ]


def test_check_nan_never_passes():
    m = cli.Metric("x", float("nan"), 43.0, 0.0)
    assert not m.passed()


def test_steps_drops_the_pins_and_refuses_check(capsys):
    code, out, _ = run(capsys, "run", "test-network-1", "--steps", "50", "--json")
    assert code == 0
    v = json.loads(out)
    assert ["steps", 50] in v["facts"]
    assert all("expected" not in m for e in v["variants"] for m in e["metrics"])
    code, _, err = run(capsys, "run", "test-network-1", "--steps", "50", "--check")
    assert code == 2 and "--steps" in err


def test_aggregate_variant_reports_vehicle_totals(capsys):
    code, out, _ = run(capsys, "run", "test-network-1", "--variant", "aggregate")
    assert code == 0
    assert "variant    aggregate     vehicles_injected" in out


def test_verify_network_1_passes_all_checks(capsys):
    code, out, _ = run(capsys, "verify", "test-network-1")
    assert code == 0
    for name in ("occupancy_bounds", "inflow_breakdown", "record", "split_proportional", "overall"):
        assert name in out
    assert "FAIL" not in out


def test_verify_network_1_json_overall_true(capsys):
    code, out, _ = run(capsys, "verify", "test-network-1", "--json")
    assert code == 0
    v = json.loads(out)
    assert v["overall"] is True
    # The exact engine (first entry) carries the record checks; the proportional model does not.
    assert v["variants"][0]["record"]["overall"] is True
    assert v["variants"][1]["record"] is None


def test_verify_network_2_passes_all_checks(capsys):
    code, out, _ = run(capsys, "verify", "test-network-2")
    assert code == 0
    assert "occupancy_bounds" in out and "overall" in out
    # The bounded ring, which the paper reports beside the faithful run.
    assert "exact-bounded" in out and "order_preserved" in out
    assert "FAIL" not in out


def test_verify_network_3_passes_all_checks(capsys):
    code, out, _ = run(capsys, "verify", "test-network-3")
    assert code == 0
    assert "tiling_conserved" in out and "overall" in out
    assert "FAIL" not in out


def test_verify_accepts_every_variant(capsys):
    for variant in ("afifo", "aggregate"):
        code, out, _ = run(capsys, "verify", "test-network-1", "--variant", variant, "--json")
        assert code == 0
        v = json.loads(out)
        assert v["overall"] is True and v["variants"][0]["name"] == variant
    assert len(json.loads(out)["variants"][0]["checks"]) == 6, "the aggregate model records no route curves"


def test_one_exact_run_feeds_every_recorder_as_separate_runs_do():
    net, demand = network_3.build()
    g = build_cell_graph(net)
    routes = routes_for_demand(net, demand)
    params = LoadParams(network_3.NUM_STEPS)
    links = network_3.LINKS
    s1, s2 = CollectingSink(), CollectingSink()
    cc, ch, rec = cli._exact_records(g, demand, routes, params.num_steps, links, s1, chunks=True, lineage=True)
    _, cc_alone = ExactFifoCtm().load_commodity(g, demand, routes, params, links, s2)
    _, ch_alone = ExactFifoCtm().load_chunks(g, demand, routes, params, links, CollectingSink())
    _, rec_alone = ExactFifoCtm().load_lineage(g, demand, routes, params, links, CollectingSink())
    assert cc == cc_alone and ch == ch_alone and rec == rec_alone
    assert [[(c.occupancy, c.inflow, c.outflow) for c in s.cells] for s in s1.steps] == [
        [(c.occupancy, c.inflow, c.outflow) for c in s.cells] for s in s2.steps
    ]


def test_debug_flag_turns_on_checks_and_calc_logs_for_the_run_only(capsys, monkeypatch):
    seen = {}
    real = cli.build_report

    def spy(*args, **kwargs):
        seen["debug"] = _debug.DEBUG
        seen["calc"] = logging.getLogger("calc.exactfifo").isEnabledFor(logging.DEBUG)
        seen["perf"] = logging.getLogger("perf.ctm").isEnabledFor(logging.DEBUG)
        return real(*args, **kwargs)

    monkeypatch.setattr(cli, "build_report", spy)
    try:
        assert _debug.DEBUG is False
        code, _, _ = run(capsys, "run", "test-network-1", "--variant", "proportional", "--debug")
        assert code == 0
        assert seen == {"debug": True, "calc": True, "perf": True}
        # main restores the switch it changed.
        assert _debug.DEBUG is False
        assert logging.getLogger("calc").level == logging.NOTSET
    finally:
        _debug.set_debug(False)


def test_debug_is_accepted_only_after_the_subcommand(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--debug", "list"])
    assert e.value.code == 2
    assert "--debug" in capsys.readouterr().err
    code, _, _ = run(capsys, "list", "--debug")
    assert code == 0 and _debug.DEBUG is False


def test_check_without_pinned_metrics_exits_2(capsys):
    code, out, err = run(capsys, "run", "test-network-1", "--variant", "aggregate", "--check")
    assert code == 2 and out == ""
    assert "--check: no pinned metrics for this variant" in err


def test_check_without_pinned_metrics_is_refused_before_the_run(capsys, monkeypatch):
    def no_run(*args, **kwargs):
        raise AssertionError("build_report ran")

    monkeypatch.setattr(sioux_falls, "available", lambda: True)
    monkeypatch.setattr(cli, "build_report", no_run)
    code, out, err = run(capsys, "run", "sioux-falls", "--variant", "aggregate", "--check")
    assert code == cli.EXIT_USAGE == 2 and out == ""
    assert "no pinned metrics" in err


def test_version_prints_the_package_version(capsys, monkeypatch):
    import exactfifo

    def not_installed(name):
        raise cli.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(cli.metadata, "version", not_installed)
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0
    assert capsys.readouterr().out == f"exactfifo {exactfifo.__version__}\n"


@pytest.mark.parametrize(
    "error",
    [
        cli.IoError("SiouxFallsVehs.csv has SHA-256 0, not the pinned 1"),
        cli.NetworkError("link 3 names unknown node 9"),
        PermissionError(13, "Permission denied"),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
    ],
)
def test_an_input_error_exits_3_with_one_line(capsys, monkeypatch, error):
    def fail():
        raise error

    monkeypatch.setattr(sioux_falls, "available", lambda: True)
    monkeypatch.setattr(sioux_falls, "build", fail)
    for cmd in ("run", "verify"):
        code, out, err = run(capsys, cmd, "sioux-falls")
        assert code == cli.EXIT_INPUT == 3 and out == ""
        assert err.startswith("exactfifo: cannot use the input:") and err.count("\n") == 1


def test_an_internal_error_keeps_its_traceback(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("a bug, not an input error")

    monkeypatch.setattr(cli, "build_report", fail)
    with pytest.raises(ValueError, match="a bug"):
        cli.main(["run", "test-network-1"])


def test_check_network_1_reproduces_the_pair_score_d(capsys):
    code, out, _ = run(capsys, "run", "test-network-1", "--check", "--json")
    assert code == 0
    got = {
        v["name"]: next(m for m in v["metrics"] if m["name"] == "pair_score_d")
        for v in json.loads(out)["variants"]
    }
    exp = network_1.expected
    assert {k: m["expected"] for k, m in got.items()} == {
        "exact": exp.EXACT_ORDER_D, "proportional": exp.COMMODITY_ORDER_D, "afifo": exp.LEVEL2_ORDER_D,
    }
    assert all(m["passed"] for m in got.values())


def test_value_format_matches_the_reference_tool():
    assert [cli.fmt_value(x) for x in (980.0, 0.017797939, 0.30375, 2.5, -0.0, float("nan"))] == [
        "980", "0.0178", "0.3038", "2.5", "0", "NaN",
    ]


def test_module_entry_point_runs_in_a_subprocess():
    src = Path(__file__).resolve().parent.parent / "src"
    env = dict(os.environ, PYTHONPATH=str(src))
    done = subprocess.run(
        [sys.executable, "-m", "exactfifo", "run", "test-network-3", "--check"],
        capture_output=True, text=True, env=env, timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert "4/4 reproduced" in done.stdout


@pytest.mark.slow
def test_check_sioux_falls_reproduces(sioux_run_report, capsys):
    assert cli.apply_check(sioux_run_report)
    cli.print_run(sioux_run_report)
    out = capsys.readouterr().out
    assert "25/25 reproduced" in out and "FAIL" not in out


@pytest.mark.slow
def test_verify_sioux_falls_passes_all_checks(capsys):
    if not sioux_falls.available():
        pytest.skip("run scripts/fetch_sioux_falls.py to fetch the data")
    code, out, _ = run(capsys, "verify", "sioux-falls")
    assert code == 0
    assert "split_proportional" in out and "overall" in out
    assert "FAIL" not in out
