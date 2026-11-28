"""The program schematics must match the import statements.

The module schematic in docs/architecture.md and the group schematic in
README.md are both checked.

The test reads every ``from exactfifo... import`` statement, maps each module
to its node in the schematic, and maps a target in another group to that group.
The solid arrows of the schematic must be exactly the arrows this gives.
The helpers ``_debug`` and ``_numerics`` are left out, as the README says.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "exactfifo"

NODE = {
    "__main__": "MAIN", "cli": "CLI",
    "scenarios": "SC123", "scenarios.network_1": "SC123", "scenarios.network_2": "SC123",
    "scenarios.network_3": "SC123", "scenarios.sioux_falls": "SCSF", "io_csv": "IO",
    "network": "NET", "demand": "DEM", "discretize": "DISC", "routing": "ROUTE",
    "paths": "PATHS", "turning": "TURN", "flow": "FLOW", "node_model": "NODE",
    "aggregate_ctm": "AGG", "proportional_ctm": "PROP", "afifo_ctm": "AF",
    "exact.engine": "ENG", "exact.release": "REL", "exact.diverge": "DIV",
    "exact.merge": "MRG", "exact.general": "GEN", "exact.components": "COMP",
    "loader": "LOAD", "curves": "CURV", "chunks": "CHK", "exact.record": "REC",
    "verify.solution_checks": "SOLC", "verify.record_checks": "RECC",
    "metrics.pair_count": "PAIR", "metrics.link_score": "LINKS", "metrics.slice_score": "SLICE",
    "metrics.order_deviation": "ORDER",
    "scripts.growth_charts": "GROW", "scripts.fetch_sioux_falls": "FETCH",
}
HELPERS = {"_debug", "_numerics"}
GROUP = {
    "MAIN": "Entry", "CLI": "Entry", "SC123": "Inputs", "SCSF": "Inputs", "IO": "Inputs",
    "NET": "Prep", "DEM": "Prep", "DISC": "Prep", "ROUTE": "Prep", "PATHS": "Prep", "TURN": "Prep",
    "FLOW": "Physics", "NODE": "Physics", "AGG": "Variants", "PROP": "Variants", "AF": "Variants",
    "ENG": "Exact", "REL": "Exact", "DIV": "Exact", "MRG": "Exact", "GEN": "Exact", "COMP": "Exact",
    "LOAD": "Records", "CURV": "Records", "CHK": "Records", "REC": "Records",
    "SOLC": "Checks", "RECC": "Checks", "PAIR": "Metrics", "LINKS": "Metrics", "SLICE": "Metrics", "ORDER": "Metrics",
    "GROW": "Scripts", "FETCH": "Scripts",
}


def _imports(path: Path) -> set[str]:
    out = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("exactfifo"):
            if n.module == "exactfifo":
                out |= {a.name for a in n.names}
            else:
                out.add(n.module.removeprefix("exactfifo."))
    return out


def _sources() -> dict[str, Path]:
    found = {}
    for p in sorted(PKG.rglob("*.py")):
        if p.name != "__init__.py":
            found[".".join(p.relative_to(PKG).with_suffix("").parts)] = p
    for name in ("growth_charts", "fetch_sioux_falls"):
        found[f"scripts.{name}"] = ROOT / "scripts" / f"{name}.py"
    return found


def expected_edges() -> set[tuple[str, str]]:
    edges = set()
    for module, path in _sources().items():
        if module in HELPERS:
            continue
        src = NODE[module]
        for dep in _imports(path) - HELPERS:
            dst = NODE[dep]
            if dst != src:
                edges.add((src, dst if GROUP[dst] == GROUP[src] else GROUP[dst]))
    return edges


def _block(path: str, heading: str) -> str:
    text = (ROOT / path).read_text(encoding="utf-8")
    return text.split(heading, 1)[1].split("```mermaid", 1)[1].split("```", 1)[0]


def _solid(block: str) -> set[tuple[str, str]]:
    return set(re.findall(r"^\s+(\w+) --> (\w+)\s*$", block, flags=re.M))


def group_edges() -> set[tuple[str, str]]:
    out = set()
    for src, dst in expected_edges():
        a = GROUP[src]
        b = GROUP.get(dst, dst)
        if a != b:
            out.add((a, b))
    return out


def test_every_module_has_a_node():
    assert set(_sources()) - HELPERS <= set(NODE)


def test_module_schematic_arrows_equal_the_imports():
    assert _solid(_block("docs/architecture.md", "## Module schematic")) == expected_edges()


def test_readme_schematic_arrows_equal_the_imports_between_groups():
    assert _solid(_block("README.md", "## Program schematic")) == group_edges()
