"""Hand-built curve fixtures shared by the metric tests."""
from __future__ import annotations

from exactfifo.curves import CommodityCurves
from exactfifo.routing import Route


def single_link(rs, link=1, totals=True, n_routes=None):
    """One link, one entry and exit curve pair per route, all routes on that link.

    ``rs`` lists (entry curve, exit curve) per route. Totals are summed left to
    right over routes, as the reference fixtures do.
    """
    up, down = {}, {}
    tu = [0.0] * len(rs[0][0])
    td = [0.0] * len(rs[0][1])
    for i, (a, b) in enumerate(rs):
        up[(link, i)] = list(a)
        down[(link, i)] = list(b)
        for k, v in enumerate(a):
            tu[k] += v
        for k, v in enumerate(b):
            td[k] += v
    cc = CommodityCurves(
        links=[link],
        n_routes=len(rs) if n_routes is None else n_routes,
        up=up,
        down=down,
        total_up={link: tu} if totals else {},
        total_down={link: td} if totals else {},
    )
    routes = [Route(origin=0, dest=0, nodes=[], links=[link]) for _ in rs]
    return cc, routes


def from_vehicles(units, horizon):
    """Cumulative entry and exit curves from (entry step, exit step) per vehicle."""
    cin = [float(sum(1 for e, _ in units if e <= t)) for t in range(horizon + 1)]
    cout = [float(sum(1 for _, x in units if x <= t)) for t in range(horizon + 1)]
    return cin, cout
