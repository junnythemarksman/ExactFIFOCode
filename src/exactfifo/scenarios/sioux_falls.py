"""The Sioux Falls network (LeBlanc, Morlok and Pierskalla, 1975).

The input files are not shipped with the package because their source limits
use to academic research. Run ``scripts/fetch_sioux_falls.py`` once to download
and derive them into ``DATA_DIR``. The network has 24 zones and 76 links, which
discretize into 676 cells, and 528 origin-destination pairs with positive
demand.
"""
from __future__ import annotations

from pathlib import Path

from exactfifo.demand import DemandProfile
from exactfifo.io_csv import read_demand, read_network
from exactfifo.network import Network

DATA_DIR = Path(__file__).parent / "data" / "sioux_falls"
NUM_STEPS_GROWTH = 500
NUM_STEPS_DEVIATION = 300


def available() -> bool:
    """True when the derived input files are present."""
    return all((DATA_DIR / n).is_file() for n in ("SiouxFallsNode.csv", "SiouxFallsLink.csv", "SiouxFallsVehs.csv"))


def build() -> tuple[Network, DemandProfile]:
    """Network and demand read from ``DATA_DIR``. Raises ``FileNotFoundError`` when absent."""
    net = read_network(DATA_DIR / "SiouxFallsNode.csv", DATA_DIR / "SiouxFallsLink.csv")
    demand = read_demand(DATA_DIR / "SiouxFallsVehs.csv")
    return net, demand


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
