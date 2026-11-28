# General intersections

A general intersection is a node with several entering links and several exiting links. Tampère et al. (2011) use the term for a node with any number of incoming and outgoing links. In the cell graph it is a junction with more than one in-cell and more than one out-cell. The code is in `src/exactfifo/exact/general.py`, and the engine calls it after the pure merges and the pure diverges of each time step.

## Why rounds are needed

At a pure merge every in-cell feeds one out-cell, and at a pure diverge one in-cell feeds every out-cell. At a general intersection an out-cell can be fed by several in-cells, and each in-cell feeds several out-cells. The capacity of an out-cell has to be shared among the in-cells that want it. What an in-cell can actually release, however, depends on FIFO order inside its queue.

Suppose an in-cell's front component is bound for an exit that has just filled up. Under FIFO that component cannot leave, and it blocks every component behind it, even those bound for exits with room. So an in-cell may release less than its share of an out-cell. The capacity it was granted but did not use would be lost if the sharing ran only once. The engine therefore runs the sharing again in rounds. Each round hands the unused capacity back to the in-cells that can still use it.

## One round

Each round has four steps.

1. Each in-cell offers the front of its queue. It walks its components from the front and adds them up to its remaining sending flow. It stops before a component that sends more than 1e-12 vehicles to an out-cell with no receiving capacity left, because under FIFO that component blocks everything behind it. Dust of at most 1e-12 vehicles bound for a full out-cell does not block, as at a pure diverge. The last component it reaches may be offered only in part. The offer is a demand per out-cell. The queue itself is not changed in this step.
2. For each out-cell separately, its remaining receiving capacity is shared among the in-cells that offer traffic to it. The sharing calls `node_flows` as a merge with one out-cell. The priority of in-cell $i$ toward out-cell $j$ is the oriented priority of Wright et al. (2017), given below. This is the capacity-proportional rule of Tampère et al. (2011) applied to one out-cell at a time, so no out-cell's capacity is promised twice.
3. Each in-cell then releases from the front of its queue as at a diverge (see `docs/exact_fifo.md`). Its shares act as the receiving capacities of its out-cells, and its offer acts as its sending flow.
4. The remaining capacities drop by what was actually released, not by the shares. Capacity that was shared out but not used, because a component blocked, returns to the pool. The next round shares it again.

The oriented priority in step 2 uses the in-cell's capacity $Q_i$ and the share of its offer bound for out-cell $j$. A connector in-cell has infinite capacity, and `effective_priorities` replaces it by the capacity of out-cell $j$, as at a pure merge (see `docs/exact_fifo.md`). A connector therefore competes with road in-cells instead of taking the whole out-cell.

$$
p_{ij} = Q_i\,\beta_{ij}, \qquad \beta_{ij} = \frac{d_{ij}}{\sum_{j'} d_{ij'}}
$$

Here $d_{ij}$ is in-cell $i$'s offered demand for out-cell $j$. An in-cell with total offer at or below 1e-12 gets priority 0. Shares at or below 1e-12 are left out. The function `oriented_partition` computes these shares. `tests/test_exact_units.py` pins one case. Two in-cells have capacity 10. In-cell 1 offers 4 to out-cell 0 and 4 to out-cell 1, and in-cell 2 offers 4 to out-cell 0. Out-cell 0 can take 3. The first in-cell's priority toward out-cell 0 is $10 \times 0.5 = 5$ and the second's is $10 \times 1 = 10$. So out-cell 0 gives 1 vehicle to the first in-cell and 2 to the second.

The module also keeps `combined_shares`, which shares in proportion to demand instead of capacity. The engine does not use it, and it is kept for comparison only.

## When the rounds stop

The loop stops in any of these cases.

- No in-cell offers more than 1e-12 vehicles.
- Every out-cell has at most 1e-9 of receiving capacity left.
- A fallback round, described below, releases nothing.
- The hard round cap is passed.

The two caps depend on the size of the problem. Let $G$ be the number of components in the in-cell queues when the general intersection runs, which is after the deliveries of that step. Let $n$ be the number of in-cells and $m$ the number of out-cells.

$$
c_1 = G + m + 2, \qquad c_2 = 2\,c_1 + G + n + m + 4
$$

After round $c_1$, every round ends with a fallback. The fallback serves each in-cell's front component directly against the remaining capacity. Each route takes at most what its out-cell can still receive after the routes before it, so the routes bound for one out-cell never together exceed its remaining receiving capacity. A front component that sends more than 1e-12 vehicles to a full out-cell is skipped. The fallback exists so that dust left at a queue front cannot stall the loop. If a fallback round releases nothing, the loop stops, because the remaining block is a real FIFO block. Past round $c_2$ the loop stops, logs one message at ERROR level on `calc.exactfifo` and keeps what it released so far. The vehicles it did not release stay in their in-cell queues for the next step. Mass is conserved, but that step may leave receiving capacity unused. The docstring of `compute_combined_stage` states the same rule.

```mermaid
flowchart TB
    START["Start of the general intersection in one step"]
    OFFER["Each in-cell offers its queue front up to its sending flow"]
    ANY{"Does any in-cell offer traffic?"}
    SHARE["Share each out-cell among the in-cells that offer to it"]
    REL["Each in-cell releases from its front against its shares"]
    UPD["Reduce capacities by what was released"]
    FULL{"Is every out-cell full?"}
    CAP1{"Is the round count past the first cap?"}
    FB["Fallback serves each front component directly"]
    RESC{"Did the fallback release anything?"}
    CAP2{"Is the round count past the hard cap?"}
    COMPOSE["Place each in-cell's rounds on one timeline"]
    MERGE["Each out-cell merges its arrivals at breakpoints"]
    END["Return the stage to the engine"]

    START --> OFFER --> ANY
    ANY -->|"no"| COMPOSE
    ANY -->|"yes"| SHARE --> REL --> UPD --> FULL
    FULL -->|"yes"| COMPOSE
    FULL -->|"no"| CAP1
    CAP1 -->|"no"| CAP2
    CAP1 -->|"yes"| FB --> RESC
    RESC -->|"no"| COMPOSE
    RESC -->|"yes"| CAP2
    CAP2 -->|"no"| OFFER
    CAP2 -->|"yes, log an error"| COMPOSE
    COMPOSE --> MERGE --> END

    classDef step fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef dec fill:#f0f9ff,stroke:#0891b2,stroke-width:2px,color:#1e293b
    classDef fb fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    classDef out fill:#f0fdf4,stroke:#059669,stroke-width:2px,color:#1e293b
    class START,OFFER,SHARE,REL,UPD step
    class ANY,FULL,CAP1,RESC,CAP2 dec
    class FB fb
    class COMPOSE,MERGE,END out
```

## After the rounds

Each in-cell may release in several rounds, and each round stamps its parts with exit intervals that cover the whole step. The engine places the rounds of one in-cell on one timeline of the step, round after round. Let $y_k$ be the in-cell's total release in the step, $y_{\text{round}}$ the release of one round and $b$ the release of its earlier rounds. A stamp $s$ of that round moves to the following time.

$$
s' = \frac{b + \dfrac{s}{\Delta t}\, y_{\text{round}}}{y_k}\,\Delta t
$$

Each out-cell then merges the parts it received from all in-cells at their breakpoints, as at a pure merge. The merged components enter the out-cell in time order. An in-cell's position counter keeps counting across rounds, so every cut in the solution record carries the parent's position in the queue at the start of the step.

## The worked step of the working paper

`test_section_4_4_worked_time_step_3_5_1_3_2_3` in `tests/test_paper_parity.py` runs the worked time step of Section 4.4 of the working paper. It shows why a second round is needed. Two in-cells $i_1$ and $i_2$ each have capacity 10 and hold 10 vehicles. Out-cell $j_1$ can receive 6 vehicles and out-cell $j_2$ can receive 3.

| In-cell | Front component | Second component |
|---|---|---|
| $i_1$ | 5 vehicles for $j_2$ | 5 vehicles for $j_1$ |
| $i_2$ | 4 vehicles for $j_1$ | 6 vehicles for $j_1$ |

In round 1, $i_1$ offers 5 to $j_2$ and 5 to $j_1$, and $i_2$ offers 10 to $j_1$. At $j_1$ the oriented priorities are $10 \times 0.5 = 5$ for $i_1$ and $10 \times 1 = 10$ for $i_2$. The 6 places of $j_1$ are shared 2 to $i_1$ and 4 to $i_2$, and $j_2$ gives its 3 places to $i_1$.

$i_1$ releases its front component toward $j_2$, which has 3 places for 5 vehicles. So 3 of the 5 leave ($\phi = 3/5$), and the release of $i_1$ stops there. Its share of 2 at $j_1$ is not used, because the vehicles for $j_1$ wait behind the blocked front. $i_2$ releases its front component of 4 whole, which uses its share at $j_1$.

The unused 2 places at $j_1$ return to the pool. In round 2, $i_1$ offers nothing, because its front now needs the full $j_2$. $i_2$ offers its second component of 6 to $j_1$ and gets the 2 places. It releases 2 of the 6 ($\phi = 1/3$). Every out-cell is now full, and the loop ends after 2 rounds.

On the timeline of $i_2$, the 4 vehicles of round 1 take the first 2/3 of the step and the 2 vehicles of round 2 take the last 1/3. So $j_1$ receives a component of 4 and then a component of 2, in that order. $j_2$ receives one component of 3. $i_1$ keeps 2 vehicles for $j_2$ in front of its 5 vehicles for $j_1$. Without the second round, the 2 places at $j_1$ would stay empty although $i_2$ had vehicles for them.

## A worked step on test network 3

`tests/test_exact_trace.py` follows one step of the general intersection of test network 3 through the `calc.exactfifo` trace. Node 3 has in-link 1 (cell 3) and in-link 2 (cell 7). Out-link 3 is open with 15 vehicles per step, and out-link 4 is capped at 1 vehicle per step. At engine step 35 (time step 36 of the working paper) the front of cell 3 holds 1 vehicle bound for out-link 4. Behind it is a component of 8 vehicles bound for out-link 4, and behind that is traffic bound for out-link 3.

- In round 1 cell 3 offers 15 vehicles, which are 9 for out-link 4 and 6 for out-link 3. Cell 3 is the only in-cell that offers. The sharing grants 1 vehicle at out-link 4 and 6 at out-link 3, a total of 7. The test asserts the split of 9 and 6, the capacities of 1 and 15 and the total of 7, and these fix both grants.
- The front vehicle leaves whole, and out-link 4 is then full. The component of 8 finds no capacity at out-link 4, so its exit fraction is 0 and the release stops at 1 vehicle.
- In round 2 no in-cell offers anything, because the front of cell 3 now needs the full out-link 4. The loop ends after 2 rounds.

The 6 vehicles granted at out-link 3 are not used in this step, since the traffic for out-link 3 waits behind the blocked component. This is the FIFO blocking that the rounds respect.

Over the full 300 steps of test network 3, no step needs more than 2 rounds, so the fallback never runs. No out-cell ever receives offers from two in-cells in the same round.

## Counts on Sioux Falls

The slow test `test_sioux_falls_shares_full_out_cells_without_the_fallback` runs E-FIFO-CTM on Sioux Falls for 300 steps and counts the sharing rows of the trace. A row is one out-cell in one round. The working paper reports the count of 148, and `test_tn4_148_rounds_in_which_road_in_cells_share_a_full_out_cell` checks it too.

| Count over 300 steps | Value |
|---|---|
| Rows where at least two in-cells offered to an out-cell and their offers exceeded its capacity | 202 |
| The same rows counted only when at least two of those in-cells are road cells with finite capacity | 148 |
| Largest number of rounds in one step | 3 |
| Fallback rounds that released nothing | 0 |

These counts were measured while connector in-cells still had infinite priority at general intersections, and they have not been measured again since connectors got a finite priority. So on Sioux Falls the rounds do share full out-cells among several in-cells. The first cap is at least 4, because every general intersection has at least two out-cells. With at most 3 rounds, no step reaches the fallback.

## What the tests check

- On a general intersection with a capped exit, no cell ever holds more than its jam occupancy, no out-cell receives more than its flow capacity in a step, and no more vehicles leave than entered (`tests/test_exact_units.py`).
- When all routes enter with one mix, the per-link cumulative counts of E-FIFO-CTM equal those of the aggregate CTM within 1e-9 (`test_combined_uniform_composition_aggregate_matches_standard_ctm`).
- Turning the trace on does not change any result (`test_trace_off_changes_nothing`).
- The record check `phi_priority` in `docs/verification.md` checks that, in each cell and step, only the last component cut by the rounds stays partly behind.

## References

- Tampère, C.M.J., Corthout, R., Cattrysse, D., Immers, L.H., 2011. A generic class of first order node models for dynamic macroscopic simulation of traffic flows. Transportation Research Part B 45 (1), 289-309. https://doi.org/10.1016/j.trb.2010.06.004
- Wright, M.A., Gomes, G., Horowitz, R., Kurzhanskiy, A.A., 2017. On node models for high-dimensional road networks. Transportation Research Part B 105, 212-234. https://doi.org/10.1016/j.trb.2017.09.001
