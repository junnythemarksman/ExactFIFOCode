"""docs/growth.md must match fresh runs of the engines and the pinned values.

The three small networks are run again and their charts and table rows must
equal what the page shows. Sioux Falls is not rerun here. Its table row must
agree with the pinned peak in ``sioux_falls.expected``.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from exactfifo.scenarios import network_2, sioux_falls

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("growth_charts", ROOT / "scripts" / "growth_charts.py")
growth_charts = importlib.util.module_from_spec(_spec)
sys.modules["growth_charts"] = growth_charts
_spec.loader.exec_module(growth_charts)

PAGE = (ROOT / "docs" / "growth.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def small_series():
    return growth_charts.collect(include_sioux_falls=False)


def test_page_charts_match_fresh_runs(small_series):
    for s in small_series:
        assert f"### {s.title}\n\n{growth_charts.chart(s)}\n" in PAGE, s.title


def test_page_table_rows_match_fresh_runs(small_series):
    table = growth_charts.table(small_series).splitlines()
    for row in table[2:]:
        assert row in PAGE, row


def test_a_fifo_never_holds_more_components(small_series):
    growth_charts.build_section(small_series)


def test_network_2_counts_equal_the_pins(small_series):
    tn2 = next(s for s in small_series if s.key == "test-network-2")
    exp = network_2.expected
    assert [tn2.exact[79], tn2.exact[200], tn2.exact[399]] == [
        exp.FAITHFUL_POP_T79, exp.FAITHFUL_POP_T200, exp.FAITHFUL_POP_T399,
    ]


def test_network_3_lines_coincide_at_every_plotted_step(small_series):
    tn3 = next(s for s in small_series if s.key == "test-network-3")
    last = growth_charts._last_step(tn3)
    _, exact = growth_charts._sample(tn3.exact, tn3.stride, last)
    _, afifo = growth_charts._sample(tn3.afifo, tn3.stride, last)
    assert exact == afifo


def test_sioux_falls_row_matches_the_pinned_peak():
    exp = sioux_falls.expected
    row = next(line for line in PAGE.splitlines() if line.startswith("| Sioux Falls |"))
    assert f"| {exp.PEAK_POPULATION:,} ({exp.PEAK_TICK + 1}) |" in row


def test_network_3_counts_differ_only_at_time_steps_44_to_48(small_series):
    tn3 = next(s for s in small_series if s.key == "test-network-3")
    differ = [t + 1 for t, (e, a) in enumerate(zip(tn3.exact, tn3.afifo)) if e != a]
    assert differ == [44, 45, 46, 47, 48]


def _page_section(text: str) -> str:
    return growth_charts.BEGIN + text.partition(growth_charts.BEGIN)[2].partition(growth_charts.END)[0] + growth_charts.END


def test_carry_over_keeps_the_sioux_falls_row_and_chart(small_series):
    section = growth_charts.carry_over(PAGE, growth_charts.build_section(small_series), "Sioux Falls")
    assert section == _page_section(PAGE)


def test_main_without_sioux_falls_data_leaves_the_page_unchanged(small_series, tmp_path, monkeypatch):
    doc = tmp_path / "growth.md"
    doc.write_text(PAGE, encoding="utf-8")
    monkeypatch.setattr(growth_charts, "DOC", doc)
    monkeypatch.setattr(growth_charts.sioux_falls, "available", lambda: False)
    monkeypatch.setattr(growth_charts, "collect", lambda include_sioux_falls: small_series)
    assert growth_charts.main() == 0
    assert doc.read_text(encoding="utf-8") == PAGE


def test_carry_over_refuses_a_page_without_the_network(small_series):
    section = growth_charts.build_section(small_series)
    with pytest.raises(ValueError, match="Sioux Falls"):
        growth_charts.carry_over(growth_charts.splice(PAGE, section), section, "Sioux Falls")
