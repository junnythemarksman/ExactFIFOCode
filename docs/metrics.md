# Metrics

The metrics measure how far a run departs from first-in first-out (FIFO) order. They read the per-route cumulative curves or the chunk sequences of a finished run and run no simulation. The code is in `src/exactfifo/metrics/`.

- `pair_count.py` computes the pair count $Q$, the tie mass $\tau$, the upper bound $Q + \tau$ and the proportions PVP and VPU.
- `link_score.py` computes the link score, which compares the route mix at the two ends of a link from per-step curves.
- `slice_score.py` computes the slice score, which asks the same question from chunks.

## Inputs

A per-route cumulative curve $N_r(t)$ counts the vehicles of route $r$ that have passed one end of a link by the end of step $t$. `CommodityCurves.up[(link, r)]` holds the curve at the link's entry, and `down[(link, r)]` holds it at the exit. Under FIFO the travel time is the horizontal gap between the two curves.

A chunk is a contiguous slice of a link's flow in FIFO order with a fixed route mix. E-FIFO-CTM records chunks below the time step, so a step in which the route mix changes gives two chunks. `chunks.commodity_to_chunks` turns per-step curves into one chunk per step with flow, which mixes the routes of a step into one chunk.

## The pair count Q

Two vehicles on different routes form a pair. A pair is crossed when one of the two enters a shared road segment ahead of the other and leaves it behind the other. Bar-Gera and Carey (2017) call such pairs direct FIFO violations. A shared segment of two routes is a run of consecutive links that both routes traverse in the same order. The entry curves are read at the segment's first link and the exit curves at its last link.

The curves are kept per time step. They order two vehicles only when the two pass an end of the segment in different steps. A pair whose two vehicles enter in the same step, or leave in the same step, is a tied pair, and the curves do not say which of the two went first. The tied pairs of one entry step, or of one exit step, form a rectangle of pairs called a tie block.

The code splits each route's traffic into buckets by entry step and exit step. It assumes that each route keeps its own order, so the $v$-th vehicle of a route enters at the first step where its entry curve reaches $v$ and leaves at the first step where its exit curve reaches $v$. Index 0 of a curve is the count at the end of step 0, and the engines record flow in step 0, so a vehicle counted at index 0 belongs to step 0 and is not tied with the vehicles of step 1. The cut points of the volume are the values the two curves take. Each piece between two cut points falls into one bucket $(e, x)$ with mass $m$. For two routes $r$ and $s$ with buckets $B_r$ and $B_s$, the code sums bucket products into three parts.

$$
Q_{rs} = \sum_{(e,x,m) \in B_r}\ \sum_{(e',x',m') \in B_s} m\,m'\ \mathbf{1}\big[e \ne e',\ x \ne x',\ (e < e') \ne (x < x')\big]
$$

$$
\tau_{rs} = \sum_{(e,x,m) \in B_r}\ \sum_{(e',x',m') \in B_s} m\,m'\ \mathbf{1}\big[e = e' \ \text{or}\ x = x'\big]
$$

$$
C_{rs} = \sum_{(e,x,m) \in B_r}\ \sum_{(e',x',m') \in B_s} m\,m'\ \mathbf{1}\big[e \ne e',\ x \ne x'\big]
$$

$Q_{rs}$ is the mass of pairs that the curves prove to be crossed, because both orders are fixed and they disagree. $\tau_{rs}$ is the tie mass, with a pair tied at both ends counted once. $C_{rs}$ is the settled mass, whose order the curves fix at both ends, and $Q_{rs}$ is part of it. All three are in vehicles squared, and one vehicle squared is one pair of whole vehicles. The settled and tied masses add up to the total pair mass, $C_{rs} + \tau_{rs} = N_r N_s$.

If each route keeps its own order, every order that the curves allow gives a crossed mass between $Q$ and $Q + \tau$. $Q$ is the fewest crossed pairs any such order gives. $Q + \tau$ is an upper bound that need not be reached. `test_the_upper_reading_is_a_bound_and_not_always_reached` shows a case. Route A has two vehicles that both enter in step 2 and leave in steps 3 and 6, and route B has one vehicle that enters in step 2 and leaves in step 5. At most one pair can cross, but $Q + \tau = 2$.

The network values sum over every route pair and every shared segment, in ascending order of route pairs. `OrderBounds.network_lower_veh2` is $Q$ and `network_upper_veh2` is $Q + \tau$.

## PVP, VPU and the coverage

The working paper divides the pair count and its upper bound by the total pair mass $P = C + \tau$.

$$
\mathrm{PVP} = \frac{Q}{P}, \qquad \mathrm{VPU} = \frac{Q + \tau}{P}, \qquad \gamma = \mathrm{VPU} - \mathrm{PVP} = \frac{\tau}{P}
$$

PVP is the proven violation proportion, the share of pairs that the curves prove to be crossed. VPU is the violation proportion upper limit, which adds the tied pairs to the proven ones. VPU bounds the share of crossed pairs from above only if each route keeps its own order. The paper calls the difference $\gamma$ the coverage. It is the share of pairs that lie in tie blocks, so a smaller $\gamma$ means the curves settle more pairs.

The code exposes two shares under similar names, and they are complements of each other.

| Attribute | Value | Meaning |
|---|---|---|
| `OrderBounds.pvp` | $Q / P$ | It is the paper's PVP. |
| `OrderBounds.vpu` | $(Q + \tau) / P$ | It is the paper's VPU. |
| `OrderBounds.tied_share` | $\tau / P$ | It is the paper's coverage $\gamma$, which equals VPU minus PVP. |
| `OrderBounds.coverage()` | $C / P$ | It is the settled share, which equals $1 - \gamma$, and it is the value the published reference pins use. |
| `OrderBounds.ordered_share` | $1 - \tau / P$ | It equals `coverage()` up to rounding in the last bit. |

All four ratios are NaN when the total pair mass is at most 1e-12, since then no pair exists. For a network the ratios are taken of sums over route pairs and shared segments, not averaged over pairs.

### The plane example

`tests/test_pair_count.py` uses the example of the working paper's figure. Each vehicle is given as (entry step, exit step). Route A has three vehicles, (1, 3), (2, 4) and (3, 6). Route B has two, (2, 5) and (4, 5). The six pairs read as follows.

| Pair | Entry order | Exit order | Reading |
|---|---|---|---|
| A (1, 3) and B (2, 5) | A first | A first | settled, kept order |
| A (1, 3) and B (4, 5) | A first | A first | settled, kept order |
| A (2, 4) and B (2, 5) | tied in step 2 | A first | tied |
| A (2, 4) and B (4, 5) | A first | A first | settled, kept order |
| A (3, 6) and B (2, 5) | B first | B first | settled, kept order |
| A (3, 6) and B (4, 5) | A first | B first | settled, crossed |

So $Q = 1$, $\tau = 1$ and $Q + \tau = 2$. The settled mass is $C = 5$, and the total pair mass is $P = 6$. The test checks PVP $= 1/6$, VPU $= 2/6$ and $\gamma = 1/6$, while `coverage()` returns $5/6$.

### The fractional example

The same test file checks the fractional example of the working paper. On route A, 1.5 vehicles enter in step 1 and 1 vehicle enters in step 2, and all 2.5 leave in step 4. On route B, 2 vehicles enter in step 2. Of these, 0.8 leave in step 3 and 1.2 leave in step 5. The buckets give the following products.

| Bucket of A | Bucket of B | Pair mass | Reading |
|---|---|---|---|
| 1.5 entering in step 1, leaving in step 4 | 0.8 entering in step 2, leaving in step 3 | 1.2 | crossed |
| 1.5 entering in step 1, leaving in step 4 | 1.2 entering in step 2, leaving in step 5 | 1.8 | kept order |
| 1 entering in step 2, leaving in step 4 | 0.8 entering in step 2, leaving in step 3 | 0.8 | tied |
| 1 entering in step 2, leaving in step 4 | 1.2 entering in step 2, leaving in step 5 | 1.2 | tied |

The test checks $Q = 1.2$, $\tau = 2$, PVP $= 0.24$, VPU $= 0.64$ and $\gamma = 0.40$, with `coverage()` at 0.60. The total pair mass is $2.5 \times 2 = 5$.

### Inputs the pair count refuses

`fifo_order_bounds` raises `ValueError` rather than return a number for curves it cannot read. Each route's entry and exit curves must both exist and have one length, shared with the other routes on the link. An exit curve without an entry curve is refused like an entry curve without an exit curve. The curves must be finite, start at or above zero and never decrease, and no more may leave than entered. A segment of several links reads its entry at its first link and its exit at its last, so for each route the two curves must also have one length, and by no step may more have left the segment than entered it. The shape checks allow a slack of `SHAPE_TOL = 1e-9`. Curves that carry only link totals are refused too, since a zero from them would read as a clean run.

## The link score

Under FIFO on a link, the traffic at cumulative count $v$ of the link's exit is the traffic that was at count $v$ of its entry. The route mix at count $v$ must therefore be the same at both ends. This is Definition 4 of Bar-Gera and Carey (2017), which defines FIFO and gives no score. The link score is derived from it here. `link_score.fifo_deviation(curves, dv, clock_tick_s)` samples the counts $v = \Delta v, 2\Delta v, \ldots$ up to the link's volume $g_a$. At each count it reads the route shares at both ends and averages their total variation distance.

$$
\mathrm{TV}_a = \frac{1}{g_a} \sum_{k=1}^{K} \Delta v \cdot \frac{1}{2} \sum_r \big|\, s^{\text{in}}_r(k \Delta v) - s^{\text{out}}_r(k \Delta v) \,\big|
$$

Here $K$ is the largest $k$ with $k \Delta v \le g_a + 10^{-9}$, and $g_a$ is the final value of the link's total exit curve. The share $s^{\text{in}}_r(v)$ is route $r$'s entry count divided by the link's entry count, both read at the first step where the link's entry count reaches $v$. The share $s^{\text{out}}_r(v)$ is the same at the exit. The division is by the count at that step rather than by $v$, which keeps each share vector summing to 1. A score of 0 means the mixes agree at every sampled count. The tests use $\Delta v = 0.5$.

The curves are per step, so a step in which two routes pass the same end mixes their shares. A link that keeps FIFO can therefore score above 0, as E-FIFO-CTM does on test network 1.

Each link also gets `max_tt_spread_s`, the spread of the routes' flow-weighted mean travel times on the link, in seconds. It is 0 when fewer than two routes leave the link. The network summary has `network_max`, the largest link score, and `network_mean`, the mean of the link scores weighted by link volume. A link score that is NaN makes both summaries NaN.

`fifo_deviation` raises `ValueError` for inputs it cannot read. The route curves must pass the checks of the pair count listed above. Every link total must equal the sum of the link's route curves at every step within `SHAPE_TOL` times the larger of 1 and the sum, because the shares divide route counts by these totals. The spacing $\Delta v$ must be finite and above 1e-9, the slack with which a count is matched to a step. A smaller count can be matched to a step in which nothing has entered yet, and its share would divide by 0. A link whose volume is below $\Delta v$ has no sampled count and scores 0, and the code logs a warning on `calc.verify` when that happens.

`tests/test_link_score.py` gives worked values with $\Delta v = 0.5$. Route A has five vehicles, (1, 3), (1, 3), (1, 4), (1, 4) and (1, 6), and route B has one, (2, 5). The link score is 0.0333. Moving the crossing to a different mix, with route A at (1, 4) and route B at (2, 3), (2, 5), (2, 6), (2, 7) and (2, 8), gives 0.2694 for the same single crossing. Adding route-A vehicles at (1, 1), which meet nobody, lowers the score of the first case. With 5 such vehicles it is 0.0091, and with 15 it is 0.0024.

## The slice score

`slice_score.fifo_deviation_chunks(curves, dv)` asks the same question as the link score but reads the route mix from chunks. The link volume $g_a$ is the sum of the exit chunk totals. For each count $v$ it finds the entry chunk and the exit chunk that hold $v$ and takes each route's share inside that chunk. A chunk's mix is uniform. The sampled counts only grow, so the code finds these chunks with one cursor per link end that only moves forward, and each link costs time in proportion to its number of chunks plus its number of samples. Every chunk total must be finite and at least 0, otherwise the code raises `ValueError`. The formula is the same as for the link score. The slice score carries no travel-time spread, because chunks carry no clock time.

With chunks from E-FIFO-CTM, two routes that pass an end in the same step stay in separate chunks, so the slice score does not blend them. `tests/test_slice_score.py` checks a case with route 0 entering as 10 vehicles and then route 1 as 10. The exit has 7 of route 0, then a mixed chunk of 3 and 3, then 7 of route 1. The score is $(6 \times 0.5)/20 = 0.15$, the width of the mixed chunk times one half, divided by the volume.

## Values on the test networks

`tests/test_metric_pins.py` reads the reference curves of test networks 1 and 3 and checks these values. The bits match the values the reference tool prints. The golden tests check that this package's runs give the same curves.

On test network 1, link 3 is the link the two routes share.

| Variant | Link score of link 3 | $Q$ (veh²) | $Q + \tau$ (veh²) | `coverage()` | PVP (%) | VPU (%) | $\gamma$ (%) |
|---|---|---|---|---|---|---|---|
| Proportional CTM | 0.1525 | 452.8516 | 522.6038 | 0.956405 | 28.30 | 32.66 | 4.36 |
| A-FIFO-CTM | 0.0178 | 0 | 41.5 | 0.974063 | 0 | 2.59 | 2.59 |
| E-FIFO-CTM | 0.0178 | 0 | 41.5 | 0.974063 | 0 | 2.59 | 2.59 |

On test network 3, the slice score of link 1 is 0.3831 when it is read from the per-step curves of the proportional CTM. It is below 1e-9 when it is read from the chunks that E-FIFO-CTM records.

On Sioux Falls over 300 steps, the slow tests of `tests/test_paper_parity.py` check these values against the pins of the scenario module and the text of the working paper.

| Variant | $Q$ (veh²) | $Q + \tau$ (veh²) | PVP (%) | VPU (%) | $\gamma$ (%) |
|---|---|---|---|---|---|
| Proportional CTM | 10,547.8 | 391,826.8 | 0.037 | 1.391 | 1.354 |
| A-FIFO-CTM | 9.67 | 386,601.0 | 0.00003 | 1.373 | 1.373 |
| E-FIFO-CTM | 0 | 396,705.5 | 0 | 1.409 | 1.409 |

E-FIFO-CTM has a positive $\gamma$ on both networks although it keeps FIFO order exactly, up to floating-point rounding and the small tolerances listed in `docs/architecture.md`. Its tied pairs come from the per-step curves, which cannot order two vehicles that pass an end in the same step. A positive $\gamma$ is therefore a limit of the curves, not a sign of broken order.

## References

- Bar-Gera, H., Carey, M., 2017. Representation requirements for perfect first-in-first-out verification in continuous flow dynamic models. Transportation Research Part B 100, 284-301. https://doi.org/10.1016/j.trb.2017.02.002

## The pair score D

`order_deviation.fifo_order_deviation(curves, routes, dv, tick_s, tolerance)` computes the pair score D, which the run command prints as `pair_score_d`. It reads the same shared segments as the pair count. For each route on a segment it samples the volumes $v = \Delta v, 2\Delta v, \ldots$ up to the route's volume $g_r$ at the segment's entry. It reads the times at which each sample enters and leaves the segment from the per-step curves by linear interpolation between steps. A pair of samples from two routes is inverted when one enters first and the other leaves first. Two times closer than $10^{-9}$ s are tied, and a tied pair is not inverted.

$$
D_{rs} = \frac{\Delta v^2 \cdot \#\{\text{inverted sample pairs}\}}{g_r \, g_s}
$$

A route pair takes the largest $D_{rs}$ over its shared segments, and `network_max` is the largest value over route pairs. The interpolation can order two samples that the per-step curves leave tied, so D can be positive where $Q$ is 0. On Sioux Falls, E-FIFO-CTM has a D of 0.015 and a $Q$ of 0. The pins are 0.30375 for the proportional CTM on test network 1 and 0 for the two FIFO variants. On Sioux Falls they are 0.035833, 0.0090 and 0.0150 for the proportional CTM, A-FIFO-CTM and E-FIFO-CTM. The reference implementation counts the inverted pairs by a double loop. This package counts them in one sweep over the sorted sample times, which gives the same count, and `tests/test_order_deviation.py` checks the two against each other.
