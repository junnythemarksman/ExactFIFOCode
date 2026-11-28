"""The Sioux Falls network (LeBlanc, Morlok and Pierskalla, 1975).

The input files are not shipped with the package because their source limits
use to academic research. Run ``scripts/fetch_sioux_falls.py`` once to download
and derive them into ``DATA_DIR``. The network has 24 zones and 76 links, which
discretize into 676 cells, and 528 origin-destination pairs with positive
demand. ``build`` checks each file against its pinned SHA-256 digest before it
parses the file, so the pins are never compared with a run on other inputs.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from exactfifo.demand import DemandProfile
from exactfifo.io_csv import IoError, read_demand_from, read_network_from
from exactfifo.network import Network

DATA_DIR = Path(__file__).parent / "data" / "sioux_falls"
NUM_STEPS_GROWTH = 500
NUM_STEPS_DEVIATION = 300
# SHA-256 digests of the three derived files. scripts/fetch_sioux_falls.py checks
# its output against the same table, so the two can never disagree.
OUTPUT_SHA256 = {
    "SiouxFallsNode.csv": "81d8995b843a85328679b073f9b737468a48dfa10dea0d882dcb00119911baf0",
    "SiouxFallsLink.csv": "66bbd573af91ca624d1506975e5018676a4dfa1caeaf4ba9723cda7501c8a780",
    "SiouxFallsVehs.csv": "8d58747885559703fb35a54c461eea195cf5dd7be8869590302f443b15d9287b",
}


def available() -> bool:
    """True when the derived input files are present. ``build`` checks their digests."""
    return all((DATA_DIR / n).is_file() for n in OUTPUT_SHA256)


def _read_checked(name: str) -> str:
    """Read one derived file, check its SHA-256 digest and return its text.

    The digest is taken of the same bytes that are parsed. Raises ``IoError``
    on a mismatch and ``FileNotFoundError`` when the file is absent.
    """
    data = (DATA_DIR / name).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != OUTPUT_SHA256[name]:
        raise IoError(
            f"{DATA_DIR / name} has SHA-256 {digest}, not the pinned {OUTPUT_SHA256[name]}; "
            "run `python scripts/fetch_sioux_falls.py` again to restore it"
        )
    return data.decode("utf-8-sig")


def build() -> tuple[Network, DemandProfile]:
    """Network and demand read from ``DATA_DIR``.

    Raises ``FileNotFoundError`` when a file is absent and ``IoError`` when a
    file differs from its pinned digest.
    """
    nodes, links, vehs = (_read_checked(n) for n in OUTPUT_SHA256)
    net = read_network_from(nodes, links)
    return net, read_demand_from(vehs, net)


class expected:
    """Reference values on Sioux Falls at 4-decimal precision where noted."""

    PEAK_POPULATION = 34259
    PEAK_TICK = 59
    DRAINED_BY_TICK = 121
    TICK_BOUNDARY_DELTA = 265
    NODE_DELTA = 117290
    COMMODITY_DEV_MEAN = 0.0002
    COMMODITY_DEV_MAX = 0.0029
    COMMODITY_DEV_MAX_LINK = 52
    CELLS = 676
    ROUTES = 528
    VEH_TOTAL = 36060.0
    TOL_4DP = 5e-5

    # Order measures on the proportional run, network-wide.
    COMMODITY_ORDER_D = 0.035833
    COMMODITY_ORDER_PAIRS = 10547.8151
    COMMODITY_ORDER_COVERAGE = 0.986462
    COMMODITY_ORDER_UPPER = 391826.7951
    # The exact and level-2 engines on the same 300-tick record.
    EXACT_DEV_MAX = 0.0076
    EXACT_ORDER_D = 0.0150
    EXACT_ORDER_PAIRS = 0.0
    EXACT_ORDER_COVERAGE = 0.985914
    EXACT_ORDER_UPPER = 396705.5268
    LEVEL2_DEV_MAX = 0.0031
    LEVEL2_ORDER_D = 0.0090
    LEVEL2_ORDER_PAIRS = 9.6743
    LEVEL2_ORDER_COVERAGE = 0.986274
    LEVEL2_ORDER_UPPER = 386600.9818
    # Pair mass is in veh^2 and runs to five figures on this network.
    TOL_PAIRS = 1e-2
