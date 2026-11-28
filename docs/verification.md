# Verification

The package checks a finished run without running a simulation again. It has two sets of checks. The seven solution checks in `src/exactfifo/verify/solution_checks.py` read the per-step cell records that every model variant writes. The six record checks in `src/exactfifo/verify/record_checks.py` read the solution record that only E-FIFO-CTM writes. A third layer of checks runs inside the models while `EXACTFIFO_DEBUG=1` is set.

Each check returns a `CheckResult` with its name, whether it passed and up to 64 failure locations. Every comparison in the solution checks and the record checks is written so that a NaN, or an infinite value where a finite one is required, fails the check instead of passing it. A failure location holds a cell id or another id named below, a time step and a description. `verify_solution` and `verify_record` run their checks and report `overall`, which is true only when every check passed.

```mermaid
flowchart TB
    RUN["Finished run"]
    STEPS["Per-step cell records"]
    NETP["Network and clock tick"]
    CURV["Per-route curves"]
    REC["Solution record"]
    CHK["Chunk curves of the same run"]

    subgraph Solution["verify_solution"]
        S1["occupancy_bounds"]
        S2["cell_flow_conservation"]
        S3["flow_conservation"]
        S4["flow_maximal"]
        S5["merge_rule"]
        S6["cfl"]
        S7["inflow_breakdown"]
    end
    subgraph Record["verify_record"]
        R1["forest_wellformed"]
        R2["split_proportional"]
        R3["tiling_conserved"]
        R4["order_preserved"]
        R5["phi_priority"]
        R6["chunk_crosscheck"]
    end

    RUN --> STEPS
    RUN --> CURV
    RUN --> REC
    RUN --> CHK
    STEPS --> S1
    STEPS --> S2
    STEPS --> S3
    STEPS --> S4
    STEPS --> S5
    NETP --> S6
    STEPS --> S7
    CURV -.->|"when given"| S7
    REC --> R1
    REC --> R2
    REC --> R3
    REC --> R4
    REC --> R5
    REC --> R6
    CHK -.->|"when given"| R6

    classDef src fill:#f0f9ff,stroke:#0891b2,stroke-width:2px,color:#1e293b
    classDef sol fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef rec fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    class RUN,STEPS,NETP,CURV,REC,CHK src
    class S1,S2,S3,S4,S5,S6,S7 sol
    class R1,R2,R3,R4,R5,R6 rec
```

## Solution checks

`verify_solution(steps, graph, net, params, curves=None, tol=1e-6)` runs the first six checks always and `inflow_breakdown` only when `curves` is given. The default slack is `TOL_SOLUTION = 1e-6`. Three checks raise the slack to at least `RECOMPUTE_TOL_FLOOR = 1e-3`. Two of them, `flow_maximal` and `merge_rule`, recompute flows from occupancy, and recomputed flows carry larger rounding error than sums of occupancy. The third, `inflow_breakdown`, does not recompute flows. It compares the cumulative curves with the recorded outflow.

### occupancy_bounds

A cell holds a non-negative number of vehicles and never more than its jam occupancy $N$. The check fails when an occupancy is not finite, below $-\text{tol}$ or above $N + \text{tol}$. Dummy cells have infinite $N$ and so have no upper bound. A failure means the model created vehicles out of nothing or overfilled a cell.

### cell_flow_conservation

Vehicles are neither created nor lost inside a cell. The occupancy at the end of step $t$ must therefore equal the occupancy at the end of step $t-1$ plus the inflow minus the outflow of step $t$.

$$
\big|\, n_t - (n_{t-1} + \text{in}_t - \text{out}_t) \,\big| \le \text{tol}
$$

Every cell is empty before step 0, so step 0 is checked against $n_{-1} = 0$. For E-FIFO-CTM this is a real cross-check, because its occupancy is the sum of its traffic components and its flows are counted separately. For the aggregate CTM it holds by construction. A failure means one of the two bookkeepings lost or invented vehicles.

### flow_conservation

A node stores no vehicles. In each step the total outflow of the cells entering a junction must equal the total inflow of the cells leaving it, within `tol`. A failure is placed at the junction's first entering cell. It means a junction delivered more or less than it received.

### flow_maximal

Between two cells in series the CTM sends $\min(S, R)$, both computed from the occupancies at the start of the step (Daganzo, 1994). A smaller flow holds vehicles back without cause, and a larger one overfills the receiving cell. The check covers only cells with one successor that is not a sink and whose successor has one predecessor. Junction cells are covered by the node-model checks and by `merge_rule`. The check fails when the recorded outflow differs from the recomputed value by more than $\max(\text{tol}, 10^{-3})$.

### merge_rule

A cell with several predecessors can accept at most its receiving flow, computed from its occupancy at the start of the step, or from 0 before the first step. The check fails when the inflow exceeds the receiving flow by more than $\max(\text{tol}, 10^{-3})$ or when either value is NaN. An infinite receiving flow sets no bound on a finite inflow. This is a coarse check of the merge. The exact share of each entering cell is checked by the node model while the run is in progress.

### cfl

The CTM is stable only when no vehicle can cross more than one cell in one step. This is the Courant condition, and it is a property of the network and the clock tick, not of the run. The check fails when the Courant number of a real link exceeds $1 + 10^{-9}$ (`CFL_TOL`). The cell length is the free speed times the clock tick, so the Courant number is 1 by construction. The check can therefore fail only for a free speed that is not positive, which the network constructor already rejects. Rounding the number of cells does not show up here. It changes the modeled link length to the number of cells times the cell length, which changes free-flow time and storage (see `docs/architecture.md`). Dummy links are skipped. The failure's `cell` is the link's position in the network's link list, and its time step is 0.

### inflow_breakdown

A run records flow twice, once as per-step cell outflow and once as cumulative curves summed over routes at each recorded link's exit. The outflow of a link's last cell in step $t$ must equal the increase of the link's total exit curve from step $t-1$ to step $t$. The curve is 0 before step 0, so step 0 compares the curve's first value with the outflow of step 0. The check fails when the two differ by more than $\max(\text{tol}, 10^{-3})$. A failure means one of the two recordings lost or invented flow.

## Record checks

`verify_record(run, curves=None, tol=1e-9)` runs the first five checks always and `chunk_crosscheck` only when chunk curves are given. The default slack is `TOL_DEFAULT = 1e-9`. The checks follow Bar-Gera and Carey (2017), who define FIFO through the order of traffic components. Every component that enters a link must leave it in the same order, and a component split by a cell boundary or a node keeps the route mix of the component it came from. E-FIFO-CTM is built to have these properties, and these checks test them on the record instead of assuming them.

### forest_wellformed

Every traffic component either enters from demand or is cut from earlier components. Each of its routes must come from exactly one parent, or the ancestor of a vehicle, and with it the order the vehicle inherits, is not defined. The check fails in five cases. An edge names an unknown component, a child is created before its parent, a component that was not injected has no parent, one of a child's routes is carried by no parent or by two or more, or the parent edges form a cycle. A cycle within one time step passes the test on creation times, so the check removes components from both ends with Kahn's algorithm and reports every component that remains. Without a cycle every component reaches an injected root by climbing its parent edges. The check is exact and needs no tolerance. The failure's `cell` is a component id.

### split_proportional

Under FIFO a cut through a component takes the same fraction $\phi$ of every route in it, so the route mix never changes (Bar-Gera and Carey, 2017, equation 13b). For each edge and each route that the child shares with the parent, the child's amount must match the following value.

$$
d^{\text{child}}_r = \phi \cdot m^{\text{parent}} \cdot \text{share}_r, \qquad
\big|\, d^{\text{child}}_r - \phi\, m^{\text{parent}}\, \text{share}_r \,\big| \le \text{tol} \cdot \max\big(m^{\text{parent}} \text{share}_r,\ 1\big)
$$

Here $m^{\text{parent}}$ is the parent's mass at the split as recorded on the edge, and $\text{share}_r$ is the route's share of the parent's mass at creation. All children cut by one event share that base. A route the parent does not carry belongs to another parent and is skipped.

The cut must also keep every route of the parent. A diverge sends each route to its own exit cell, so one cut can give several children that each carry only some of the parent's routes. These children share the parent, the time step, the cause, the cell, the priority, $\phi$ and $m^{\text{parent}}$, and the check treats them as one cut event. A route of the parent that no child of the event carries counts as a child amount of 0. It fails unless $\phi\, m^{\text{parent}}\, \text{share}_r$ is itself within the tolerance, as for a route pruned to dust. The check relies on `forest_wellformed` for the single source of each route and on `tiling_conserved` to audit the recorded parent mass.

### tiling_conserved

A component's mass at creation must equal the mass it passed to its children plus the mass it had when it ended. The check fails when the remainder exceeds $\text{tol} \cdot \max(\text{mass}, 1)$. Components with no end record are still in the network when the run stops, so they are not checked. The helper `live_residual_mass` returns the mass they still hold, and the golden tests require it to be below 1e-6 because all demand on test networks 1 and 3 leaves within the run.

### order_preserved

Under FIFO the components leave a link in the order they entered it (Bar-Gera and Carey, 2017, equation 13a). For each recorded link the check walks the exit sequence. It maps each component to the earliest entry position of itself or of its nearest ancestors that entered the link. These positions must not decrease along the exit sequence. Equal positions are allowed, because one entering component can leave as several children. Components with no ancestor on the link are skipped. The search up the parent edges uses an explicit stack, so a long chain of parents cannot exhaust the call stack, and a cycle in the parents cannot make it loop. The check is exact. The failure's `cell` is the position in the exit sequence where the order first breaks.

### phi_priority

In one step a cell releases its components in priority order. Priorities 1 to $k-1$ leave whole and only priority $k$ may leave in part. So at most one released component stays partly behind. Every edge that records a cut at a cell carries the cell and its priority `g`. Edges with neither come from the window cuts of a merge. Such cuts touch no queue, and the check skips them. For each cell and step the check requires the following.

- The cell and `g` are both present or both absent, and `g` is at least 1.
- All cuts of one parent carry the same `g`, and different parents carry different values of `g`.
- Every parent except the one with the highest `g` is fully released. The mass left after its last cut, $m^{\text{parent}}(1 - \phi)$, must be at most $\text{tol} \cdot \max(m^{\text{parent}}, 1)$.

The condition is on the remaining mass and not on $\phi$, because the engine retires dust through its 1e-12 floors. The record cannot show whether the priorities start at 1 without gaps, because components that leave whole are not cut and leave no edge. Their order is covered by `order_preserved`.

### chunk_crosscheck

The engine records each link crossing twice, in the solution record and as chunk curves, through separate code. For every link in both recordings, the number of entries and of exits must agree, and the mass at each position must agree within $\max(\text{tol}, 10^{-9})$. This check guards the recording, not the algorithm. The failure's `cell` is the link id.

## Match matrix checks

The working paper describes how one cell passes its traffic from one time step to the next with a match matrix $M$ (its equation 14).

$$
[\,V\ \ Z\,] = [\,Y\ \ U\,]\, M
$$

The rows belong to the old components. $Y$ holds the components in the cell at the start of the step and $U$ the components that enter during it. The columns belong to the new components. $V$ holds the components that leave during the step and $Z$ the components in the cell at its end. An entry of $M$ is the fraction of a row's component that goes into a column's component. The working paper states the conditions below. The first four hold for every FIFO variant, and the others tell an E-FIFO-CTM matrix from an A-FIFO-CTM matrix. Its Tables 1 and 2 give one worked matrix of each kind.

E-FIFO-CTM never stores $M$ as a matrix. It records the same information as split edges in the solution record, each with a fraction $\phi$, a cell and a match priority $g$. The record checks therefore test the conditions on those edges. The diagram shows which check or test covers each condition. A solid box is a check that tests the condition. A dashed box marks a condition that holds by construction or a check that tests only part of it.

```mermaid
flowchart LR
    M["Match matrix of one cell and time step, which builds the new components V and Z from the old components Y and U"]

    subgraph Every["Every FIFO variant"]
        C1["Entries are not negative and each row sums to one, so no traffic is lost or created"]
        C2["Traffic that enters in a step cannot leave in it, so the block from U to V is zero"]
        C3["Non-zero entries form a staircase that only moves down or right, which is FIFO within a route"]
        C4["The same matrix applies to every route, which is FIFO between routes"]
    end

    W["Worked match matrices of Tables 1 and 2"]

    subgraph Efifo["E-FIFO-CTM only"]
        E1["Every column has exactly one non-zero entry, so each new component comes from one old component"]
        E2["At a merge every in-cell sends at a constant rate over the step, equation 15"]
    end

    subgraph Afifo["A-FIFO-CTM only"]
        A1["One entering component per cell and step, with at most one split"]
    end

    subgraph Code["Where the code checks it"]
        K1["tiling_conserved, record check"]
        K1b["cell_flow_conservation, solution check"]
        K2["Holds by construction with no separate check, because sending flows use the start-of-step occupancy and arrivals join the back of the queue"]
        K3["order_preserved and phi_priority, record checks"]
        K4["split_proportional, record check"]
        K5["test_table_1_a_fifo_match_matrix and test_table_2_e_fifo_match_matrix"]
        K6["forest_wellformed, record check, route by route only"]
        K7["The merge builds its breakpoints from equation 15, recomputed by the Section 3.3 and 3.4 tests, and its debug check requires the exit intervals to tile the step"]
        K8["Debug check of A-FIFO-CTM that keeps at most one arrival component per cell after its merge"]
    end

    M --> Every
    M --> Efifo
    M --> Afifo
    M --> W
    C1 --> K1
    C1 --> K1b
    C2 --> K2
    C3 --> K3
    C4 --> K4
    W --> K5
    E1 -.->|"weaker form"| K6
    E1 --> K5
    E2 --> K7
    A1 --> K8

    classDef mat fill:#f0f9ff,stroke:#0891b2,stroke-width:2px,color:#1e293b
    classDef cond fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef efifo fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    classDef afifo fill:#fefce8,stroke:#ca8a04,stroke-width:2px,color:#1e293b
    classDef chk fill:#f0fdf4,stroke:#059669,stroke-width:2px,color:#1e293b
    classDef nochk fill:#f8fafc,stroke:#475569,stroke-width:2px,stroke-dasharray:4 3,color:#1e293b
    class M mat
    class C1,C2,C3,C4,W cond
    class E1,E2 efifo
    class A1 afifo
    class K1,K1b,K3,K4,K5,K8 chk
    class K2,K6,K7 nochk
```

Each mapping in the diagram rests on what the check tests. The rest of this section explains each one.

- `tiling_conserved` requires that the mass of a component at creation equals what it passed to its children plus what it held at its end. That is the row-sum condition for one component across all the steps it lives. `cell_flow_conservation` tests the same balance for the total of each cell in every variant.
- `order_preserved` requires that components leave a link in the order they entered it. `phi_priority` requires that in each cell and step only the last released component, the one with the highest priority $g$, leaves in part. Together they give the staircase within each route.
- `split_proportional` requires that a cut takes the same fraction $\phi$ of every route in a component. That is the condition that one matrix applies to every route.
- `forest_wellformed` requires that each route of a new component comes from exactly one parent. That is a weaker, route-by-route form of the condition that each column holds one non-zero entry. A merge of E-FIFO-CTM can build one entering component from pieces of two in-cells, one piece for each route, as equation 15 forms entering flow components. On test network 1 four components are built this way. The full column condition is tested only on the matrix of Table 2.
- The tests of Tables 1 and 2 multiply the old components by the paper's matrices and check that every row sums to one. For Table 2 they also check that every column holds exactly one non-zero entry.

The condition on the block from $U$ to $V$ has no check of its own. Every phase of a time step reads the occupancy frozen at its start, and releases take from the front of each queue while arrivals join its back. An arrival therefore cannot leave in the step in which it arrives. The constant-rate condition at merges is how the merge computes its breakpoints, so it holds by construction. The debug check and the Section 3.3 and 3.4 tests guard that computation.

## Checks inside the models

While `EXACTFIFO_DEBUG=1` is set, the models check their own invariants as they run. A failed check raises `AssertionError` at once.

- Every model checks the mass balance of each step to 1e-6.
- `node_flows` rejects a row of turning fractions that sums to neither 0 nor 1 within 1e-9. It then checks its result for non-negativity, demand and supply limits, conservation and flow-maximality to 1e-6, so that each in-link is either served in full or feeds an out-link that is full.
- The release, the diverge and the merge each check that they conserve mass to 1e-6.
- `oriented_partition` checks that no out-cell's capacity is promised twice.
- A pure merge checks that the exit intervals of each in-cell tile the step without gaps or overlaps.
- The proportional CTM and the exact engine check that no route amount is below -1e-9.
- A-FIFO-CTM checks that the arrivals of a step form a contiguous run at the back of each queue and that at most one arrival component remains after its merge.

These checks only read values, so a run with them on gives the same numbers as a run with them off.

## How the tests show that each check catches its own failure

A check that never fails proves nothing. The tests therefore plant one defect at a time and require that exactly the intended check fails and no other.

The solution checks are planted on copies of the E-FIFO-CTM reference records of test networks 1 and 3 (`tests/test_solution_checks.py`). Each defect changes the smallest thing that breaks one property and keeps the others consistent.

| Check | Planted defect |
|---|---|
| `occupancy_bounds` | Every occupancy of one dummy sink cell is lowered by 1 vehicle, and 1 more vehicle leaves it in step 0. The cell's balance still holds from the empty start, and an exit curve that reads the cell is raised by the same vehicle, so only the sign is wrong. |
| `cell_flow_conservation` | One occupancy of a dummy sink cell is raised by 5 vehicles in one step, and nothing else reads that value. |
| `flow_conservation` | The inflow of the first cell behind a junction is raised by 1e-4 vehicles in one step, with its occupancy raised from then on. This is inside the 1e-3 slack of the other checks but outside the 1e-6 slack of this one. |
| `flow_maximal` | One step holds back 0.5 vehicles between two cells of one link and the next step releases them, so every balance still holds. |
| `merge_rule` | One merge cell's jam occupancy is cut to the largest occupancy it ever held, so a recorded inflow exceeds what it could receive. |
| `cfl` | One real link gets a free speed of 0, placed past the network constructor that would reject it. |
| `inflow_breakdown` | One link's total exit curve is raised by 1 vehicle from one step on. |

The record checks are planted on copies of the reference solution records of test networks 1 and 3 (`tests/test_record_checks.py`).

| Check | Planted defect |
|---|---|
| `forest_wellformed` | One child's creation is moved to before its parent's. |
| `split_proportional` | One split fraction is raised by 10 percent. |
| `tiling_conserved` | One component is reported to end with 1 more vehicle than it held. |
| `order_preserved` | Two adjacent exits whose entry positions differ are swapped. |
| `phi_priority` | Three defects are planted in turn. One cut gets priority 0, one cut loses its cell but keeps its priority, and one parent takes the priority of another parent cut in the same cell and step. |
| `chunk_crosscheck` | One chunk total is raised by 1 vehicle. |

The duplicate-priority defect needs a cell and step in which two parents were cut. The test skips that case if a record has none. The tests also run each check on small hand-built records, one clean and one with a single defect per check. They pin the sizes of the reference records at 155 components, 151 edges and 97 ends on test network 1, and 211, 191 and 82 on test network 3.

On clean data every check passes. The solution checks pass on the reference records of all four variants on test networks 1, 2 and 3. They also pass on runs of the proportional CTM and E-FIFO-CTM on a small two-origin network and, in slow tests, on Sioux Falls over 500 steps. The record checks pass on the reference solution records of test networks 1 and 3, including the cross-check against the chunk curves of a fresh run.

## References

- Bar-Gera, H., Carey, M., 2017. Representation requirements for perfect first-in-first-out verification in continuous flow dynamic models. Transportation Research Part B 100, 284-301. https://doi.org/10.1016/j.trb.2017.02.002
- Daganzo, C.F., 1994. The cell transmission model: a dynamic representation of highway traffic consistent with the hydrodynamic theory. Transportation Research Part B 28 (4), 269-287. https://doi.org/10.1016/0191-2615(94)90002-7
