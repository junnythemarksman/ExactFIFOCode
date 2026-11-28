"""First-order node model with first-in first-out (FIFO) holding.

``node_flows`` resolves a junction with ``n_in`` in-links and ``n_out``
out-links into turn flows ``q[i][j]``. The solution is non-negative, conserves
vehicles, respects demand (``q_ij <= S_i * beta_ij``) and supply
(``sum_i q_ij <= R_j``), and is flow-maximal. FIFO holds because each in-link
``i`` scales all of its turns by one factor ``alpha_i``, so a blocked out-link
holds back the whole in-link. Supply is shared in proportion to in-link
priority (capacity), not demand, which satisfies the invariance principle.
The construction follows Tampere et al. (2011) in the form given by Wright et
al. (2017), section 3.3, equations 3.42 to 3.50.
"""
from __future__ import annotations

import math

from exactfifo import _debug
from exactfifo._numerics import nan_ignoring_max, left_fold_sum


def node_flows(
    sendings: list[float],
    betas: list[list[float]],
    receivings: list[float],
    priorities: list[float],
) -> list[list[float]]:
    """Turn flows of one junction, shared in proportion to in-link priority.

    Inputs:

    - ``sendings[i]`` is the demand of in-link ``i``, in ``[0, inf)``.
    - ``betas[i][j]`` is the fraction of in-link ``i``'s flow bound for
      out-link ``j``, in ``[0, 1]``. The row of every in-link with demand must
      sum to exactly 1. An all-zero row is allowed and means the in-link's flow
      is held. A row that sums strictly between 0 and 1 is not supported,
      because it breaks conservation of turning fractions and lets the
      demand-capped test over-allocate supply. Debug checks reject it.
    - ``receivings[j]`` is the supply of out-link ``j``, in ``[0, inf]``.
    - ``priorities[i]`` is the capacity of in-link ``i``, in ``[0, inf]``. It
      must not depend on ``sendings``, or invariance fails. When every competing
      in-link has priority 0 their supply is split equally. In-links with
      infinite priority form a dominant tier that is served first with equal
      weights.

    Output: ``q[i][j]`` in ``[0, sendings[i] * betas[i][j]]``, supply-feasible.

    Guards: no input may be NaN, because a NaN supply never binds and would
    act as an infinite one. The debug checks reject NaN inputs. An out-link
    with zero supply drives the flow into it to 0, never to NaN. Out-links with infinite supply never bind; when only such out-links
    remain, the remaining feeders pass their full demand. No division by a
    denominator at or below 1e-12 is attempted.

    Each pass settles at least one in-link, so the loop ends after at most
    ``n_in`` passes. Time O(n_in^2 * n_out), space O(n_in * n_out).
    """
    n_in = len(sendings)
    n_out = len(receivings)
    if _debug.DEBUG:
        # A NaN supply would never bind and so act as an infinite one.
        for name, xs in (("sendings", sendings), ("receivings", receivings), ("priorities", priorities)):
            _debug.check(not any(math.isnan(x) for x in xs), f"calc.verify: node_flows {name} contain NaN: {xs}")
        _debug.check(
            not any(math.isnan(b) for row in betas for b in row), f"calc.verify: node_flows betas contain NaN: {betas}"
        )
        for i in range(n_in):
            if sendings[i] > 1e-12:
                rs = left_fold_sum(betas[i])
                _debug.check(
                    rs < 1e-9 or abs(rs - 1.0) < 1e-9,
                    f"calc.verify: node_flows in-link {i} beta row sums to {rs}, must be 0 (flow held) or 1",
                )
    # Remaining oriented demand of each turn. It shrinks when an in-link is throttled.
    s = [[sendings[i] * betas[i][j] for j in range(n_out)] for i in range(n_in)]
    r_rem = list(receivings)
    settled = [False] * n_in
    q = [[0.0] * n_out for _ in range(n_in)]

    while True:
        active_all = [
            i for i in range(n_in) if not settled[i] and any(s[i][j] > 1e-12 for j in range(n_out))
        ]
        if not active_all:
            break
        # Dummy conduits carry infinite capacity, hence infinite priority. While
        # any of them is active, a pass serves only that tier with unit weights,
        # and finite-priority in-links compete for the leftover supply later.
        use_inf = any(math.isinf(priorities[i]) for i in active_all)
        if use_inf:
            active = [i for i in active_all if math.isinf(priorities[i])]
        else:
            active = active_all
        all_zero = (not use_inf) and all(priorities[i] <= 0.0 for i in active)
        unit = use_inf or all_zero

        def weight(i: int) -> float:
            return 1.0 if unit else priorities[i]

        # Most binding out-link: the smallest supply per unit of weighted demand.
        js: int | None = None
        best_a = math.inf
        for j in range(n_out):
            denom = -0.0
            for i in active:
                if s[i][j] > 1e-12:
                    denom += weight(i) * betas[i][j]
            if denom > 1e-12:
                a = r_rem[j] / denom
                if a < best_a - 1e-15:
                    best_a = a
                    js = j
        if js is None:
            # Only out-links with infinite supply remain, and they never bind.
            for i in active:
                for j in range(n_out):
                    q[i][j] += s[i][j]
                    r_rem[j] -= s[i][j]
                    s[i][j] = 0.0
                settled[i] = True
            continue
        a = nan_ignoring_max(best_a, 0.0)
        feeders = [i for i in active if s[i][js] > 1e-12]
        demand_capped = [
            i for i in feeders if left_fold_sum(s[i][j] for j in range(n_out)) <= weight(i) * a + 1e-12
        ]
        if demand_capped:
            # Freeze at full remaining demand; leftover supply goes to the others next pass.
            for i in demand_capped:
                for j in range(n_out):
                    q[i][j] += s[i][j]
                    r_rem[j] -= s[i][j]
                    s[i][j] = 0.0
                settled[i] = True
        else:
            # Every feeder is supply-constrained: scale its flow into js to its
            # priority share and apply the same factor to its other turns.
            for i in feeders:
                new_sij = weight(i) * betas[i][js] * a
                shrink = new_sij / s[i][js] if s[i][js] > 1e-12 else 0.0
                for j in range(n_out):
                    s[i][j] *= shrink
                    q[i][j] += s[i][j]
                    r_rem[j] -= s[i][j]
                    s[i][j] = 0.0
                settled[i] = True
    if _debug.DEBUG:
        assert_node_flows_valid(sendings, betas, receivings, priorities, q)
    return q


def assert_node_flows_valid(
    sendings: list[float],
    betas: list[list[float]],
    receivings: list[float],
    priorities: list[float],
    q: list[list[float]],
) -> None:
    """Check that ``q`` meets the node-model requirements of Tampere et al. (2011).

    The checks are non-negativity, demand feasibility, supply feasibility,
    conservation per in-link, and flow-maximality (each in-link is either
    demand-capped or feeds an out-link that is at supply). Raises
    ``AssertionError`` on the first violation, also under ``python -O``.
    ``priorities`` is accepted for a stable signature and not used. Tolerance
    1e-6. Time O(n_in * n_out).
    """
    del priorities
    n_out = len(receivings)
    eps = 1e-6
    for i, row in enumerate(q):
        out_sum = 0.0
        for j, qij in enumerate(row):
            _debug.check(qij >= -1e-9, f"calc.verify: negative flow q[{i}][{j}]={qij}")
            demand_ij = sendings[i] * betas[i][j]
            _debug.check(qij <= demand_ij + eps, f"calc.verify: demand infeasible q[{i}][{j}]={qij} > {demand_ij}")
            out_sum += qij
        _debug.check(out_sum <= sendings[i] + eps, f"calc.verify: in-link {i} sent {out_sum} > offered {sendings[i]}")
    for j in range(n_out):
        col = left_fold_sum(r[j] for r in q)
        if math.isfinite(receivings[j]):
            _debug.check(col <= receivings[j] + eps, f"calc.verify: out-link {j} flow {col} > supply {receivings[j]}")
    at_supply = [
        math.isfinite(receivings[j]) and abs(left_fold_sum(r[j] for r in q) - receivings[j]) < eps
        for j in range(n_out)
    ]
    for i in range(len(q)):
        demand_capped = all(abs(q[i][j] - sendings[i] * betas[i][j]) < eps for j in range(n_out))
        binds = any(betas[i][j] > 1e-12 and at_supply[j] for j in range(n_out))
        _debug.check(demand_capped or binds, f"calc.verify: in-link {i} non-maximal; q[i]={q[i]}")


def effective_priorities(in_q_max: list[float], feed_cap: float) -> list[float]:
    """In-link priorities for ``node_flows`` with infinite conduits made finite.

    A dummy conduit carries ``q_max = inf``. Following Wright et al. (2017) and
    the finite-capacity convention for centroid connectors, a connector gets a
    large but finite capacity close to the link it feeds, so it competes with
    real in-links instead of dominating the merge. Finite values are kept;
    infinite ones become ``feed_cap``, or 1e6 when ``feed_cap`` is not finite or
    not positive. Codomain: finite values. Time O(n).
    """
    fallback = feed_cap if (math.isfinite(feed_cap) and feed_cap > 0.0) else 1.0e6
    return [q if math.isfinite(q) else fallback for q in in_q_max]
