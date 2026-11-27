"""Readers for the reference traces stored in ``tests/golden``.

Each file holds, for one test network, the cell graph, the routes and the
per-step cell records of the four model variants, written by the reference
implementation. Floats are stored in shortest round-trip form, so reading them
back gives the identical binary values. Non-finite values are stored as the
strings "inf", "-inf" and "nan".
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

from exactfifo.curves import CommodityCurves

GOLDEN_DIR = Path(__file__).parent / "golden"
VARIANTS = ("aggregate", "proportional", "exact", "afifo")


def _num(x):
    if isinstance(x, str):
        return float(x)
    return x


def load(name: str) -> dict:
    with gzip.open(GOLDEN_DIR / f"{name}.json.gz", "rt", encoding="utf-8") as fh:
        return json.load(fh)


def steps(doc: dict, variant: str) -> list[dict[str, list[float]]]:
    """Per-step lists ``occ``, ``inflow`` and ``outflow``, indexed by cell id."""
    return [
        {k: [_num(v) for v in s[k]] for k in ("occ", "inflow", "outflow")}
        for s in doc[variant]["steps"]
    ]


def curves(doc: dict, variant: str) -> CommodityCurves:
    c = doc[variant]["curves"]
    vals = lambda xs: [_num(v) for v in xs]  # noqa: E731
    return CommodityCurves(
        links=list(c["links"]),
        n_routes=c["n_routes"],
        up={(e["link"], e["route"]): vals(e["values"]) for e in c["up"]},
        down={(e["link"], e["route"]): vals(e["values"]) for e in c["down"]},
        total_up={e["link"]: vals(e["values"]) for e in c["total_up"]},
        total_down={e["link"]: vals(e["values"]) for e in c["total_down"]},
    )


_CAUSE = {
    "Injection": "INJECTION", "TickBoundary": "TICK_BOUNDARY", "Prune": "PRUNE",
    "Dropped": "DROPPED", "Departure": "DEPARTURE", "Merge": "MERGE",
    "Diverge": "DIVERGE", "Combined": "COMBINED",
}


def record(doc: dict):
    """The exact engine's solution record, as a ``SolutionRecord``."""
    from exactfifo.exact.record import (
        GroupRecord, LinkIdSeq, SolutionRecord, SplitCause, SplitEdge, Terminal,
    )

    r = doc["record"]
    cause = lambda s: SplitCause[_CAUSE[s]]  # noqa: E731
    return SolutionRecord(
        groups=[GroupRecord(g["id"], g["tick"], g["cell"], cause(g["cause"]),
                            [(a, _num(m)) for a, m in g["per_route"]]) for g in r["groups"]],
        edges=[SplitEdge(e["parent"], e["child"], _num(e["phi"]), _num(e["parent_mass"]),
                         cause(e["cause"]), e["tick"], e["cell"], e["g"]) for e in r["edges"]],
        terminals=[Terminal(t["id"], t["tick"], cause(t["cause"]), _num(t["mass"]))
                   for t in r["terminals"]],
        links=list(doc["links"]),
        per_link={p["link"]: LinkIdSeq([(i, _num(m)) for i, m in p["tail"]],
                                       [(i, _num(m)) for i, m in p["head"]])
                  for p in r["per_link"]},
    )


def exact_chunks(name: str):
    """The exact engine's chunk sequences for one network, from ``exact_chunks.json.gz``.

    The file holds ``ExactFifoCtm.load_chunks`` output of the reference
    implementation for test networks 1 and 3, keyed by network name.
    """
    from exactfifo.chunks import Chunk, ChunkCurves, RouteChunks

    with gzip.open(GOLDEN_DIR / "exact_chunks.json.gz", "rt", encoding="utf-8") as fh:
        d = json.load(fh)[name]
    ser = lambda xs: [Chunk(_num(c["total"]), [(r, _num(m)) for r, m in c["per_route"]]) for c in xs]  # noqa: E731
    return d["num_steps"], ChunkCurves(
        links=list(d["links"]),
        n_routes=d["n_routes"],
        per_link={p["link"]: RouteChunks(ser(p["tail"]), ser(p["head"])) for p in d["per_link"]},
    )
