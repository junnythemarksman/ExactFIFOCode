"""Write the growth charts of docs/growth.md from fresh runs of the engines.

The charts show how many traffic components each test network holds at the end
of each time step under E-FIFO-CTM and A-FIFO-CTM. Every number in the charts
and tables comes from the runs made by this script, never from a stored copy.
The script replaces the text between the two marker lines of docs/growth.md.
Sioux Falls is included when its data are present (see fetch_sioux_falls.py).

Run it from the repository root after ``pip install -e .``::

    python scripts/growth_charts.py

``tests/test_growth_doc.py`` runs ``build_section`` and fails when the page
differs from its output, so the page cannot drift from the code.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from exactfifo.afifo_ctm import AFifoCtm
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import network_1, network_2, network_3, sioux_falls

DOC = Path(__file__).resolve().parent.parent / "docs" / "growth.md"
BEGIN = "<!-- growth charts: begin (written by scripts/growth_charts.py) -->"
END = "<!-- growth charts: end -->"


@dataclass
class Series:
    """Component counts at the end of each engine step, for both FIFO variants."""

    key: str
    title: str
    exact: list[int]
    afifo: list[int]
    stride: int


def _run(net, routes, demand, steps: int) -> tuple[list[int], list[int]]:
    graph = build_cell_graph(net)
    if routes is None:
        routes = routes_for_demand(net, demand)
    params = LoadParams(steps)
    _, growth = ExactFifoCtm().load_growth(graph, demand, routes, params, CollectingSink())
    _, _, state = AFifoCtm().load_commodity_growth(graph, demand, routes, params, [], CollectingSink())
    return [s.population for s in growth.per_tick], list(state.per_tick_total)


def collect(include_sioux_falls: bool) -> list[Series]:
    """Run every network and return its two series. Time is dominated by Sioux Falls."""
    out = []
    net, demand = network_1.build()
    out.append(Series("test-network-1", "Test network 1", *_run(net, None, demand, network_1.NUM_STEPS), 5))
    net, routes, demand = network_2.build(network_2.Cfg.faithful(False))
    out.append(Series("test-network-2", "Test network 2", *_run(net, routes, demand, network_2.expected.NUM_STEPS), 10))
    net, demand = network_3.build()
    out.append(Series("test-network-3", "Test network 3", *_run(net, None, demand, network_3.NUM_STEPS), 10))
    if include_sioux_falls:
        net, demand = sioux_falls.build()
        out.append(Series("sioux-falls", "Sioux Falls", *_run(net, None, demand, sioux_falls.NUM_STEPS_GROWTH), 10))
    return out


def _last_step(s: Series) -> int:
    """Last time step a chart shows. It is one sample past the step at which both
    variants hold no component for the rest of the run, or the final step."""
    busy = [t + 1 for t, (e, a) in enumerate(zip(s.exact, s.afifo)) if e or a]
    if not busy:
        return len(s.exact)
    end = (busy[-1] // s.stride + 2) * s.stride
    return min(end, len(s.exact))


def _sample(values: list[int], stride: int, last: int) -> tuple[list[int], list[int]]:
    """Time steps (1-based, as in the working paper) up to ``last`` and values at every ``stride`` steps.

    The samples are evenly spaced, so a numeric x-axis from the first to the
    last sample places every value at its time step. ``last`` is a multiple of
    ``stride`` for every network here.
    """
    if last % stride:
        raise ValueError("the last plotted step must be a multiple of the stride")
    steps = list(range(stride, last + 1, stride))
    return steps, [values[t - 1] for t in steps]


def _peak(values: list[int]) -> tuple[int, int]:
    """Largest value and the first time step (1-based) at which it occurs."""
    best = max(values)
    return best, values.index(best) + 1


def chart(s: Series) -> str:
    """One mermaid line chart with the E-FIFO-CTM line first and the A-FIFO-CTM line second."""
    last = _last_step(s)
    steps, exact = _sample(s.exact, s.stride, last)
    _, afifo = _sample(s.afifo, s.stride, last)
    return "\n".join([
        "```mermaid",
        '%%{init: {"themeVariables": {"xyChart": {"plotColorPalette": "#c2410c, #1d4ed8"}}}}%%',
        "xychart-beta",
        f'    title "{s.title}, traffic components at the end of each time step"',
        f'    x-axis "Time step" {steps[0]} --> {steps[-1]}',
        '    y-axis "Traffic components"',
        f"    line [{', '.join(map(str, exact))}]",
        f"    line [{', '.join(map(str, afifo))}]",
        "```",
    ])


def legend(s: Series) -> str:
    """The legend written under each chart, because ``xychart-beta`` draws none.

    The squares match the line colors of ``chart``. When the two sampled lines
    are equal they are drawn as one line, and the legend says so.
    """
    last = _last_step(s)
    _, exact = _sample(s.exact, s.stride, last)
    _, afifo = _sample(s.afifo, s.stride, last)
    text = (
        "🟧 The orange line is E-FIFO-CTM, which keeps the order of every vehicle. "
        "🟦 The blue line is A-FIFO-CTM, which joins the components that arrive in a cell "
        "during one time step. "
        "Each point is the number of traffic components in the whole network at the end "
        f"of that time step, plotted every {s.stride} time steps."
    )
    if exact == afifo:
        text += " The two lines are equal at every plotted step, so they are drawn as one line."
    return text


def table(series: list[Series]) -> str:
    rows = [
        "| Network | Time steps | E-FIFO-CTM peak (time step) | E-FIFO-CTM at the last step "
        "| A-FIFO-CTM peak (time step) | A-FIFO-CTM at the last step |",
        "|---|---|---|---|---|---|",
    ]
    for s in series:
        ep, et = _peak(s.exact)
        ap, at = _peak(s.afifo)
        rows.append(f"| {s.title} | {len(s.exact)} | {ep:,} ({et}) | {s.exact[-1]:,} | {ap:,} ({at}) | {s.afifo[-1]:,} |")
    return "\n".join(rows)


def build_section(series: list[Series]) -> str:
    """The generated part of docs/growth.md. It checks that A-FIFO-CTM never holds more components."""
    for s in series:
        if any(a > e for a, e in zip(s.afifo, s.exact)):
            raise ValueError(f"{s.title}: A-FIFO-CTM holds more components than E-FIFO-CTM at some step")
    parts = [BEGIN, "", table(series), ""]
    for s in series:
        parts += [f"### {s.title}", "", chart(s), "", legend(s), ""]
    parts.append(END)
    return "\n".join(parts)


def splice(text: str, section: str) -> str:
    """Replace the text between the markers, markers included, with ``section``."""
    head, sep, rest = text.partition(BEGIN)
    if not sep or END not in rest:
        raise ValueError("docs/growth.md lacks the growth chart markers")
    return head + section + rest.partition(END)[2]


def main() -> int:
    if not sioux_falls.available():
        print("Sioux Falls data not found, so its chart is left out", file=sys.stderr)
    section = build_section(collect(sioux_falls.available()))
    DOC.write_text(splice(DOC.read_text(encoding="utf-8"), section), encoding="utf-8")
    print(f"wrote {DOC.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
