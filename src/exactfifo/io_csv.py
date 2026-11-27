"""Readers for the node, link and demand CSV files.

The node file has the columns ``NodeID, X, Y, Type``. The link file has
``LinkID, StNode, EnNode, FFTT, MinHW(0.1s/veh), dummy, FreeSpd(km/hour),
Length(m), Jamdens(veh/km), Capacity``. Columns are found by header name and
extra columns are ignored. In these two files every row must have as many
fields as the header, and numeric fields must not carry surrounding whitespace.

The demand file has the columns ``Orig, Dest, VehType, Duration, Number``
followed by one column per period. Rows may differ in length, and numeric
fields are trimmed before parsing. A period value must be finite and at least
0. Files are read as UTF-8, and a leading byte order mark is skipped.
"""
from __future__ import annotations

import csv
import io
import logging
import math
import re
from pathlib import Path

from exactfifo.demand import DemandProfile, OdDemand
from exactfifo.network import Link, Network, Node, NodeKind

_INT_RE = re.compile(r"[+-]?[0-9]+\Z")
_FLOAT_RE = re.compile(
    r"[+-]?(?:(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|inf|infinity|nan)\Z",
    re.IGNORECASE,
)


class IoError(ValueError):
    """A malformed input file."""


def parse_int(s: str) -> int:
    """Parse a decimal integer with an optional sign and no whitespace."""
    if not _INT_RE.match(s):
        raise IoError(f"invalid digit found in string: {s!r}")
    return int(s)


def parse_float(s: str) -> float:
    """Parse a float in the strict decimal syntax, with no whitespace or underscores.

    Accepted forms are decimal numbers with an optional exponent and the words
    ``inf``, ``infinity`` and ``nan`` in any case, each with an optional sign.
    The value is correctly rounded.
    """
    if not _FLOAT_RE.match(s):
        raise IoError(f"invalid float literal: {s!r}")
    return float(s)


def _rows(text: str) -> list[list[str]]:
    return [r for r in csv.reader(io.StringIO(text)) if r]


def _records(text: str) -> list[dict[str, str]]:
    rows = _rows(text)
    if not rows:
        return []
    header = rows[0]
    out = []
    for n, r in enumerate(rows[1:], start=2):
        if len(r) != len(header):
            raise IoError(
                f"found record with {len(r)} fields, but the previous record has {len(header)} fields (line {n})"
            )
        out.append(dict(zip(header, r)))
    return out


def _field(rec: dict[str, str], name: str) -> str:
    try:
        return rec[name]
    except KeyError:
        raise IoError(f"missing field `{name}`") from None


def parse_nodes(text: str) -> list[Node]:
    out = []
    for rec in _records(text):
        out.append(
            Node(
                id=parse_int(_field(rec, "NodeID")),
                x=parse_float(_field(rec, "X")),
                y=parse_float(_field(rec, "Y")),
                kind=NodeKind.from_csv(_field(rec, "Type")),
            )
        )
    return out


def parse_links(text: str) -> list[Link]:
    out = []
    for rec in _records(text):
        out.append(
            Link(
                id=parse_int(_field(rec, "LinkID")),
                start=parse_int(_field(rec, "StNode")),
                end=parse_int(_field(rec, "EnNode")),
                fftt_ds=parse_float(_field(rec, "FFTT")),
                min_headway_ds=parse_float(_field(rec, "MinHW(0.1s/veh)")),
                is_dummy=parse_int(_field(rec, "dummy")) != 0,
                free_speed_kmh=parse_float(_field(rec, "FreeSpd(km/hour)")),
                length_m=parse_float(_field(rec, "Length(m)")),
                jam_density_vpk=parse_float(_field(rec, "Jamdens(veh/km)")),
                capacity_vph=parse_float(_field(rec, "Capacity")),
            )
        )
    return out


def read_network_from(nodes_text: str, links_text: str) -> Network:
    """Parse and validate a network from in-memory CSV text."""
    nodes = parse_nodes(nodes_text)
    links = parse_links(links_text)
    logging.getLogger("perf.io").debug("parsed network: nodes=%d links=%d", len(nodes), len(links))
    return Network(nodes, links)


def read_network(node_path: str | Path, link_path: str | Path) -> Network:
    """Parse and validate a network from a node file and a link file."""
    return read_network_from(
        Path(node_path).read_text(encoding="utf-8-sig"), Path(link_path).read_text(encoding="utf-8-sig")
    )


def read_demand_from(text: str) -> DemandProfile:
    """Parse demand from in-memory CSV text. The first row is the header.

    Raises ``IoError`` when a period value is negative, infinite or NaN.
    """
    rows = _rows(text)
    entries = []
    for r in rows[1:]:
        if len(r) < 5:
            raise IoError(
                f"demand row has {len(r)} fields, need at least 5 (Orig,Dest,VehType,Duration,Number)"
            )
        origin = parse_int(r[0].strip())
        dest = parse_int(r[1].strip())
        per_period = [parse_float(s.strip()) for s in r[5:]]
        for v in per_period:
            if not (math.isfinite(v) and v >= 0.0):
                raise IoError(f"demand of {origin} to {dest} has a period value {v!r}; it must be finite and at least 0")
        entries.append(OdDemand(origin, dest, per_period))
    return DemandProfile(entries)


def read_demand(path: str | Path) -> DemandProfile:
    """Parse demand from a file."""
    return read_demand_from(Path(path).read_text(encoding="utf-8-sig"))
