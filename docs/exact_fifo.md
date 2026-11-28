# How the exact FIFO calculation works

This document explains how E-FIFO-CTM keeps the first-in first-out (FIFO) order of traffic. It follows the code in `src/exactfifo/exact/` and `src/exactfifo/node_model.py`. Every worked number comes from a test in `tests/`, and the test is named next to it.

The calculation has two stages in each time step. The first stage decides how much traffic leaves each cell. It uses the sending and receiving flows of the cell transmission model and, at a merge, the node model. The second stage decides which vehicles leave. It takes them from the front of the cell's queue of traffic components, so the vehicles that have waited longest go first.

## Traffic components

A traffic component (`TrafficComponent` in `exact/components.py`) is a slice of vehicles that entered a cell together. It holds one amount per route, called a cohort here, and the vehicles inside it are treated as fully mixed. In Bar-Gera and Carey (2017) a cohort is traffic of a single route, and a cohort-bundle is a union of consecutive cohorts on one route. A traffic component mixes routes, so it is only analogous to their bundles. A component therefore has one route mix that holds for every part of it. If a component holds 4 vehicles of route 0 and 6 of route 1, any part of it is 40 percent route 0 and 60 percent route 1.

Each cell keeps its components in a queue ordered by entry, with the front first. New traffic joins the back, and traffic leaves only from the front. This is what keeps FIFO order inside a cell.

A component also stores `entry_start_s` and `entry_end_s`. These bound the part of the time step, in seconds within $[0, \Delta t]$, during which it crossed into the cell. The merge uses these times to interleave traffic from several cells.

Every new component takes an identifier from an `IdMinter`, which starts at 1. A component that only moves to the next cell keeps its identifier. A component made by a split, a merge or an injection takes a new one. The solution record uses these identifiers to follow each component from its creation to its end.

## Sending and receiving flows

Each cell $i$ has a jam occupancy $N_i$ and a flow capacity $Q_i$ per tick (see `docs/architecture.md`). With occupancy $n_i$ at the start of the step, `flow.py` computes the following.

$$
S_i = \min(n_i, Q_i), \qquad R_i = \min\big(Q_i,\ \max(N_i - n_i, 0)\big)
$$

The sending flow $S_i$ is the most the cell can send in one tick. The receiving flow $R_i$ is the most it can accept. This is the receiving function of Daganzo (1994) with the ratio of backward wave speed to free speed equal to 1. Congestion therefore moves back at the free speed, and the fundamental diagram is a trapezoid whenever $N_i > 2 Q_i$. Every link of 1800 veh/h on test networks 1 and 3 has $N = 3Q$, with 45 and 15 vehicles. Every real link of Sioux Falls has $N = 4Q$ up to the four-decimal rounding of its link file. Between two cells of one link the flow is $y = \min(S_{\text{up}}, R_{\text{down}})$. A sink cell sends its full sending flow out of the network.

## The node model

At a merge several cells send into one cell, and their sending flows can exceed its receiving flow. `node_model.node_flows` decides how much each in-cell may send. It follows the node model of Tampère et al. (2011) in the form given by Wright et al. (2017).

The inputs are the sending flow $S_i$ of each in-link, the turning fraction $\beta_{ij}$ of in-link $i$ toward out-link $j$, the receiving flow $R_j$ of each out-link and a priority $p_i$ for each in-link. The priority is the in-link capacity. The output is a turn flow $q_{ij}$ that meets these conditions.

$$
0 \le q_{ij} \le S_i \beta_{ij}, \qquad \sum_i q_{ij} \le R_j, \qquad q_{ij} = \alpha_i S_i \beta_{ij} \ \text{with one } \alpha_i \in [0, 1] \text{ per in-link}
$$

The single factor $\alpha_i$ is the FIFO condition at the node. If one out-link of in-link $i$ is blocked, the whole in-link is held back, not just the vehicles bound for the blocked out-link. The supply is shared in proportion to priority, not to demand. The model therefore satisfies the invariance principle. Raising the demand of an in-link whose flow is limited by supply changes no flow (Tampère et al., 2011, Section 2, following Lebacque and Khoshyaran, 2005).

The algorithm works in passes. In each pass it keeps the in-links that are not yet settled. It gives each a weight $w_i$, which is $p_i$, or 1 for every in-link of a tier with infinite priority or when all priorities are 0. For every out-link it computes the supply per unit of weighted demand.

$$
a_j = \frac{R_j^{\text{rem}}}{\sum_{i \text{ active},\ s_{ij} > 10^{-12}} w_i \beta_{ij}}
$$

The out-link $j^*$ with the smallest $a_j$ binds first. If some in-links that feed $j^*$ need less than $w_i a_{j^*}$ in total, they are frozen at their full remaining demand, and the leftover supply goes to the others in the next pass. Otherwise every feeder of $j^*$ is cut to $w_i \beta_{ij^*} a_{j^*}$ into $j^*$, and the same factor scales its other turns. Each pass settles at least one in-link, so the loop ends after at most one pass per in-link.

The tests in `tests/test_node_model.py` pin these cases.

| Case | Inputs | Result |
|---|---|---|
| Both in-links constrained | $S = (2, 2)$, $R = 2$, $p = (2, 3)$ | $q = (0.8, 1.2)$, in the ratio of the priorities |
| Invariance | $S = (0.5, 2)$ or $S = (0.5, 3)$, $R = 2$, $p = (2, 3)$ | $q = (0.5, 1.5)$ in both cases |
| Diverge holdback | $S = 15$, $\beta = (0.5, 0.5)$, $R = (3, 100)$, $p = 1$ | $q = (3, 3)$, so the open exit is held back too |

In the invariance case the first pass gives $a = 2 / (2 + 3) = 0.4$. The first in-link needs only 0.5, which is below $2 \times 0.4 = 0.8$, so it is frozen at 0.5. The second in-link then gets the remaining 1.5. Raising its demand from 2 to 3 does not change the result.

A connector link (a dummy link) has infinite capacity. At a pure merge of the exact engine, `effective_priorities` gives it a finite priority equal to the capacity of the merge cell, or 1e6 when that capacity is not finite and positive. There `node_flows` decides the outflow of every in-cell, with all turning fractions equal to 1. The aggregate and proportional CTMs also give connectors a finite priority at every junction. At general intersections `node_flows` shares capacity too (see `docs/general_intersections.md`). There `oriented_partition` uses the raw cell capacity, so a connector in-cell has infinite priority. `node_flows` serves in-links with infinite priority first as a dominant tier, so a connector in-cell is served before any road in-cell. This differs from the pure merge, and it is kept because the published Sioux Falls results depend on it.

## Release from the front of a queue

Once the outflow $y$ of a cell is known, `exact/release.py` takes $y$ vehicles from the front of its queue. Let the queue hold components of sizes $x_1, x_2, \ldots$ from the front. The release finds the boundary component $k$ and the release fraction $f$ such that

$$
y = f\,x_k + \sum_{g < k} x_g, \qquad 0 < f \le 1 .
$$

Components $1$ to $k-1$ leave whole and keep their identifiers. Component $k$ leaves in part. The leaving fragment takes the fraction $f$ of every route of component $k$ and gets a new identifier. The rest stays at the front with every route scaled by $1 - f$. Both parts therefore keep the route mix of component $k$. No vehicle behind component $k$ leaves before it, and no route inside it overtakes another.

In the code, `f = remaining / size` with `remaining` the part of $y$ still to release. A component counts as whole when its size is within $10^{-12}\max(1, y)$ of what remains, so $f$ is never computed with a zero size. The tolerance grows with $y$ because the subtraction of each popped size leaves a rounding residue that grows with $y$. After the release a front component of at most $10^{-12}\max(1, y)$ vehicles is removed as dust, and so is a front whose route amounts are all at or below 1e-12. The solution record stores the removed mass with the end of the component.

The leaving parts get consecutive exit intervals that cover the time step in proportion to their sizes. If parts of sizes $z_1, z_2, \ldots$ leave with total $Z$, part $m$ gets the following interval.

$$
\left[\ \frac{\sum_{l < m} z_l}{Z}\,\Delta t,\ \ \frac{\sum_{l \le m} z_l}{Z}\,\Delta t\ \right]
$$

These worked cases come from `tests/test_exact_units.py` with $\Delta t = 30$ s.

| Queue from the front | Outflow $y$ | What leaves | What stays |
|---|---|---|---|
| 10 of route 0, then 10 of route 1 | 15 | 10 of route 0 whole, then 5 of route 1 ($f = 0.5$) | 5 of route 1 |
| 4 of route 0 and 6 of route 1 in one component | 5 | 2 of route 0 and 3 of route 1 ($f = 0.5$) | 2 of route 0 and 3 of route 1 |
| 6 of route 0, then 2 of route 1 | 8 | Both whole, with intervals [0, 22.5] and [22.5, 30] | Nothing |

`tests/test_manuscript_examples.py` recomputes the release example of Section 3.3 of the working paper with its equation (16). One cell holds components of sizes 1, 4, 3, 4, 1 and 6 and sends 12 vehicles. The release gives $k = 4$ and $f = 1$, so the first four components leave whole. Another cell holds 6, 4, 20 and 5 and sends 24 vehicles. Here $k = 3$ and $f = (24 - 10)/20 = 0.7$, so the parts that leave are 6, 4 and 14.

## Delivery between cells of one link

When a cell has one successor and that successor has one predecessor, the released parts move to the back of the successor's queue. They keep their identifiers, because they move and do not split. A sink cell removes its released parts from the network.

## Diverge

At a diverge one in-cell feeds several out-cells, and each component may hold vehicles for several exits. Under FIFO a vehicle may not pass the vehicles ahead of it. A component whose vehicles for one exit cannot all leave therefore also holds back its vehicles for the other exits, and every component behind it. This is diverge blocking.

`exact/diverge.py` serves the queue one component at a time from the front. For the front component of size $x_g$ with remaining sending flow $S^{\text{rem}}$, it computes the sending fraction $\sigma$. With $d_j$ the component's demand for out-cell $j$, it then computes the exit fraction $\phi$.

$$
\sigma = \frac{\min(x_g, S^{\text{rem}})}{x_g}, \qquad
f = \min\left(1,\ \min_{j:\ d_j \sigma > 10^{-12}} \frac{R_j^{\text{rem}}}{d_j\,\sigma}\right), \qquad
\phi = f\,\sigma
$$

Every route of the component releases the fraction $\phi$. If $\phi$ is within 1e-9 of 1, it is set to 1 before any route is scaled, so the component leaves whole and the next one is served. Otherwise the release stops after this component, and the rest of the queue waits. Each part that leaves is split by out-cell into new components, one per out-cell, with routes in ascending order. The parts get exit intervals in release order, as in a release.

These cases come from `tests/test_exact_units.py`. Route 0 goes to out-cell 100 and route 1 to out-cell 200.

| Front of the queue | Sending | Receiving | Released | Left in the cell |
|---|---|---|---|---|
| 5 of route 0 and 5 of route 1 | 10 | 100 and 2 | 2 to each exit ($\phi = 0.4$) | 6 |
| 5 of route 0 and 5 of route 1 | 4 | 100 and 1 | 1 to each exit ($\phi = 0.2$) | 8 |
| Two components, 6 and 4, then 5 and 5 | 100 | 100 and 100 | Both whole, 20 vehicles | Nothing |

In the first row exit 200 can take only 2 vehicles while the component wants to send 5 there. So $f = 2/5 = 0.4$, and only 2 vehicles of route 0 leave, although exit 100 has room for 100. In the third row the first part leaves in the interval [0, 15] s, since it holds 10 of the 20 vehicles.

## Merge

At a pure merge several in-cells send into one merge cell. The node model first fixes each in-cell's outflow, and each in-cell then releases from its front as above. Each released part carries the sub-interval of the step during which it left. Traffic from different in-cells that leaves at the same moment enters the merge cell at the same moment, so it cannot be ordered and is mixed.

`exact/merge.py` cuts the time step at every interval end of every in-cell. This is the union of breakpoints of Bar-Gera and Carey (2017, section 4.1). The breakpoints are 0, $\Delta t$ and every interval start and end, sorted, with breakpoints closer than $\Delta t / (3 \times 10^{10})$ kept once. This tolerance is 1e-9 s at the default tick of 30 s. It is a fraction of the tick because every stamp is proportional to the tick, so the merge gives the same result for any tick length up to float rounding. Inside each window $[l_w, h_w]$, exactly one part of each in-cell is active. The window takes the share of that part proportional to the window's length. For in-cell $k$ with active part $[t_k^{\text{start}}, t_k^{\text{end}}]$ holding $x_{k,r}$ vehicles of route $r$, the new component of window $w$ holds the following amount of route $r$.

$$
z_{w,r} = \sum_k \frac{h_w - l_w}{t_k^{\text{end}} - t_k^{\text{start}}}\, x_{k,r}
$$

Two rules keep every vehicle. A part that is too narrow to cover any window becomes a window of its own, placed in time order. A route amount of at most 1e-12 in a window moves to the window that takes the largest share of the part that carries it. A window with a positive total becomes a new component, and the new components enter the merge cell in time order. This keeps FIFO order across the merge.

`tests/test_exact_units.py` (`test_paper_bc_example_aligns_intervals`) checks a merge with a time step of 12 s. In-cell B releases 2, 5 and 4 vehicles of route 0 in the intervals [1, 3], [3, 8] and [8, 12]. In-cell C releases 4 and 7 vehicles of route 1 in [1, 5] and [5, 12]. The breakpoints are 0, 1, 3, 5, 8 and 12. The window [0, 1] has no active part, so the merge makes four components.

| Window (s) | Route 0 from B | Route 1 from C |
|---|---|---|
| [1, 3] | 2 | 2/4 of 4, which is 2 |
| [3, 5] | 2/5 of 5, which is 2 | 2/4 of 4, which is 2 |
| [5, 8] | 3/5 of 5, which is 3 | 3/7 of 7, which is 3 |
| [8, 12] | 4 | 4/7 of 7, which is 4 |

The test checks the four windows, the amounts of window [3, 5] and the total of 22 vehicles. The other rows follow from the same rule.

`tests/test_manuscript_examples.py` recomputes the merge example of Section 3.3 of the working paper. Its two in-cells release 12 and 24 vehicles with tentative breakpoints 0, 1/12, 5/12, 8/12 and 1 and 0, 6/24, 10/24 and 1, as fractions of the step. The union is 0, 1/12, 3/12, 5/12, 8/12 and 1, which gives five windows. The final flow components are 1, 2, 2, 3 and 4 from the first in-cell and 2, 4, 4, 6 and 8 from the second.

```mermaid
sequenceDiagram
    participant NM as Node model
    participant B as In-cell B queue
    participant C as In-cell C queue
    participant M as Merge
    participant MC as Merge cell queue

    NM->>B: outflow y_B from node_flows
    NM->>C: outflow y_C from node_flows
    B->>M: released parts with exit intervals
    C->>M: released parts with exit intervals
    M->>M: sort and merge all interval ends into breakpoints
    loop each window between two breakpoints
        M->>M: take the window's share of each active part
        M->>MC: one new component at the back
    end
```

## Injection

Demand enters after all deliveries of the step. Each positive demand amount becomes a new component with one route at the back of its route's entry cell, with interval $[0, \Delta t]$. Injected traffic therefore cannot leave in its first step. Route demands that enter one entry cell in the same step are queued in the order of the demand list. Each of them covers the whole step, so their order within that step follows the input order.

## One time step in order

`exact/engine.py` runs these phases in each step. All of them read the occupancies frozen at the start of the step. Pure diverges and general intersections release after the deliveries of step 4, so a queue can grow before it releases. Traffic that arrives in a step still cannot leave in that step. Sending flows come from the occupancy at the start of the step, and a release takes from the front of the cell. Arrivals are placed at the back, so they cannot leave in the same step.

1. The engine freezes the occupancy of every cell.
2. It computes the outflow of each one-to-one cell from $\min(S, R)$, of each sink cell from $S$, and of each in-cell of a pure merge from `node_flows`.
3. Every such cell releases its outflow from the front of its queue.
4. Released parts move to the back of the next cell's queue, or leave the network at a sink.
5. Pure merges re-cut the released parts of their in-cells at the breakpoints and push the result into the merge cell.
6. Pure diverges serve their queues front by front against the receiving flows of their out-cells.
7. General intersections share capacity in rounds (see `docs/general_intersections.md`).
8. Demand is injected at the entry cells.
9. The recorder's tick-end hook runs. A-FIFO-CTM merges the step's arrivals here.
10. The engine records the occupancy, inflow and outflow of every cell and hands the step to the sink.

```mermaid
sequenceDiagram
    participant E as Engine
    participant Q as Cell queues
    participant N as Node model
    participant J as Merge, diverge and general
    participant R as Recorder

    E->>Q: freeze start-of-step occupancy
    E->>N: outflow of pure-merge in-cells
    E->>Q: release y from each queue front
    Q-->>R: fragments, split edges, pruned dust
    E->>Q: deliver to the next cell or a sink
    E->>J: pure merges, then pure diverges, then general intersections
    J-->>R: new components, edges, departures, arrivals
    J->>Q: push new components to the back of out-cells
    E->>Q: inject demand at entry cells
    E->>R: tick-end hook with the cell queues
    E->>R: population, commit, step record
```

The engine checks the mass balance of every step to 1e-6 while `EXACTFIFO_DEBUG=1` is set. The occupancy of every cell is the sum of its components, so this check compares two independent bookkeepings.

## The solution record

`load_lineage` returns a `SolutionRecord` (`exact/record.py`). It holds four kinds of entries.

- A `GroupRecord` stores a component at creation, with its identifier, time step, cell, cause and amount per route.
- A `SplitEdge` states that `child` took the fraction `phi` of `parent`, whose mass at the split was `parent_mass`. A cut of a cell's queue also carries the cell and `g`, the parent's 1-based position in that queue at the start of the step. A merge window carries neither, because it cuts no queue.
- A `Terminal` stores the end of a component, when it leaves the network or is removed as dust, with its mass at that time.
- For each recorded link, a `LinkIdSeq` lists the identifiers and amounts of the components in the order they entered the link (`tail`) and left it (`head`).

The cause of a creation, split or end is one of `INJECTION`, `TICK_BOUNDARY`, `PRUNE`, `DROPPED`, `DEPARTURE`, `MERGE`, `DIVERGE` and `COMBINED`. A tick-boundary split is the cut of a boundary component in a release. A `COMBINED` entry comes from a general intersection.

The smallest record in the tests (`run_two_split` in `tests/test_record_checks.py`) shows the pieces. Component 1 enters with 8 vehicles of route 0. In step 1 a release cuts it with $\phi = 0.25$, so child 2 holds $0.25 \times 8 = 2$ vehicles. Component 2 ends with 2 vehicles and component 1 ends with the remaining 6. The record checks in `docs/verification.md` read such records.

The working paper writes the splits of a step as a match matrix $M$ with $[V\ Z] = [Y\ U]\,M$ (its equation 14). Each row of $M$ is an old component and each column a new one, and every row sums to one. `tests/test_manuscript_examples.py` recomputes its Tables 1 and 2. In the A-FIFO example of Table 1, the first new component of 5 vehicles takes all 3 vehicles of one old component and half of another of 4. In the E-FIFO example of Table 2, every column has one non-zero entry, so every new component comes from one old component.

## A-FIFO-CTM

`afifo_ctm.AFifoCtm` runs the same engine and adds one action at the tick-end hook. All components that arrived at a cell during the step are merged into one component with a single route mix. The arrivals of one step form a contiguous run at the back of each queue, so the merge leaves at most one new component per cell per step. Vehicles that entered a cell in the same step then have no order among themselves, while components from different steps keep their order. This is FIFO level 2 of Carey et al. (2014). With `Level.L3` the merge runs only at the first cell of each link, so a component keeps the label of the step in which it entered the link.

`tests/test_afifo_ctm.py` shows the merge on a queue of three components. Component 1 holds 5 vehicles of route 0, and components 2 and 3 arrived in this step with 30 of route 0 and 10 of route 1. After the merge the queue holds component 1 and one component 2 of 40 vehicles, with 30 of route 0 and 10 of route 1.

On test network 2 over 100 steps the same test compares A-FIFO-CTM with E-FIFO-CTM. The largest difference in a cell's outflow in one step is 4.1234 vehicles. It is first reached at engine step 17 (time step 18 in the working paper) on link 201 and moves downstream one cell per step to link 300. A-FIFO-CTM also lets 2.7215 fewer vehicles leave the network in those 100 steps, because a merged component blocks as one unit at a diverge.

## What the tests pin

- E-FIFO-CTM gives the same per-link cumulative counts as the aggregate CTM within 1e-9 on a corridor and a merge with one exit. It does the same on a diverge and a general intersection where all routes enter with one mix (`tests/test_exact_units.py`).
- On a corridor where route 0 enters before route 1, no chunk of route 1 leaves link 1 before route 0 has finished (`test_load_chunks_are_fifo_ordered_on_staggered_corridor`).
- On test network 3 the slice score of link 1 is below 1e-9 for E-FIFO-CTM and 0.3831 for the proportional CTM (`tests/test_metric_pins.py`).
- On test network 3 the first vehicle bound for the open exit leaves link 1 at engine step 43 under E-FIFO-CTM and at engine step 9 under the proportional CTM. These are time steps 44 and 10 in the working paper. Under E-FIFO-CTM it waits behind the vehicles for the capped exit, so it leaves 34 steps, or 17 minutes, later (`tests/test_paper_parity.py`).
- On Sioux Falls over 500 steps the number of live components peaks at 34259 at engine step 59 (time step 60 in the working paper) (`tests/test_exact_sioux_falls.py`).

## References

- Bar-Gera, H., Carey, M., 2017. Representation requirements for perfect first-in-first-out verification in continuous flow dynamic models. Transportation Research Part B 100, 284-301. https://doi.org/10.1016/j.trb.2017.02.002
- Carey, M., Bar-Gera, H., Watling, D., Balijepalli, C., 2014. Implementing first-in-first-out in the cell transmission model for networks. Transportation Research Part B 65, 105-118. https://doi.org/10.1016/j.trb.2014.04.001
- Daganzo, C.F., 1994. The cell transmission model: a dynamic representation of highway traffic consistent with the hydrodynamic theory. Transportation Research Part B 28 (4), 269-287. https://doi.org/10.1016/0191-2615(94)90002-7
- Lebacque, J.-P., Khoshyaran, M.M., 2005. First-order macroscopic traffic flow models. In: Transportation and Traffic Theory. Elsevier, pp. 365-386. https://doi.org/10.1016/B978-008044680-6/50021-0
- Tampère, C.M.J., Corthout, R., Cattrysse, D., Immers, L.H., 2011. A generic class of first order node models for dynamic macroscopic simulation of traffic flows. Transportation Research Part B 45 (1), 289-309. https://doi.org/10.1016/j.trb.2010.06.004
- Wright, M.A., Gomes, G., Horowitz, R., Kurzhanskiy, A.A., 2017. On node models for high-dimensional road networks. Transportation Research Part B 105, 212-234. https://doi.org/10.1016/j.trb.2017.09.001
