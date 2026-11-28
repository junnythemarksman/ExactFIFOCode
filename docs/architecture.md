# Architecture

This document describes how the package is organized. It covers the modules one by one, the main data types, the order of work in a run, the logging and the rules the code follows for floating-point arithmetic. Every formula and constant here is taken from the source in `src/exactfifo/`.

## Overview

The package has three layers. The first layer prepares a run. It reads or builds a network, cuts it into cells and finds routes. The second layer holds the four model variants, which move traffic step by step. The third layer reads a finished run, through the solution checks, the record checks and the metrics.

```mermaid
flowchart TB
    subgraph Prep["Preparation"]
        IO["io_csv"]
        NETW["network"]
        DISC["discretize"]
        ROUT["routing and paths"]
        DEMD["demand"]
    end
    subgraph Models["Model variants"]
        AGG["aggregate_ctm"]
        PROP["proportional_ctm"]
        EXA["exact.engine"]
        AF["afifo_ctm"]
    end
    subgraph Shared["Shared physics"]
        FLOW["flow"]
        NODE["node_model"]
        TURN["turning"]
    end
    subgraph Exact["Exact engine parts"]
        COMP["exact.components"]
        REL["exact.release"]
        MRG["exact.merge"]
        DIV["exact.diverge"]
        GEN["exact.general"]
        RECD["exact.record"]
    end
    subgraph Read["Reading a run"]
        CUR["curves and chunks"]
        VER["verify"]
        MET["metrics"]
    end

    IO --> NETW
    IO --> DEMD
    NETW --> DISC
    NETW --> ROUT
    DISC --> AGG
    DISC --> PROP
    DISC --> EXA
    AGG --> FLOW
    AGG --> NODE
    AGG --> TURN
    PROP --> FLOW
    PROP --> NODE
    EXA --> FLOW
    EXA --> NODE
    EXA --> REL
    EXA --> MRG
    EXA --> DIV
    EXA --> GEN
    EXA --> RECD
    REL --> COMP
    GEN --> DIV
    GEN --> MRG
    AF -->|"wraps"| EXA
    EXA --> CUR
    PROP --> CUR
    CUR --> VER
    CUR --> MET
    RECD --> VER

    classDef prep fill:#f0f9ff,stroke:#0891b2,stroke-width:2px,color:#1e293b
    classDef model fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef phys fill:#f8fafc,stroke:#1e293b,stroke-width:1px,color:#1e293b
    classDef ex fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    classDef read fill:#f0fdf4,stroke:#059669,stroke-width:2px,color:#1e293b
    class IO,NETW,DISC,ROUT,DEMD prep
    class AGG,PROP,EXA,AF model
    class FLOW,NODE,TURN phys
    class COMP,REL,MRG,DIV,GEN,RECD ex
    class CUR,VER,MET read
```

## Module schematic

The schematic below draws every module of the package and the two scripts. A solid arrow points from a module to what it imports. An arrow that ends on a group means the module imports at least one module of that group, and an arrow inside a group joins two single modules. The solid arrows were drawn from the import statements and cover every import, and `tests/test_schematic.py` fails when the two disagree. A dashed arrow shows data that one part writes and another reads without importing it. The helpers `_debug.py` and `_numerics.py` are left out because every module uses them. The README shows the same program group by group.

```mermaid
flowchart TB
    subgraph Scripts["Scripts"]
        FETCH["scripts/fetch_sioux_falls.py"]
        GROW["scripts/growth_charts.py"]
    end
    subgraph Entry["Command-line tool"]
        MAIN["__main__.py"]
        CLI["cli.py"]
    end
    subgraph Inputs["Test networks and input files"]
        SC123["scenarios/network_1.py, network_2.py, network_3.py"]
        SCSF["scenarios/sioux_falls.py"]
        IO["io_csv.py"]
        DATA[("scenarios/data/sioux_falls, not tracked")]
    end
    subgraph Prep["Network preparation"]
        NET["network.py"]
        DEM["demand.py"]
        DISC["discretize.py"]
        ROUTE["routing.py"]
        PATHS["paths.py"]
        TURN["turning.py"]
    end
    subgraph Physics["Cell and node physics"]
        FLOW["flow.py"]
        NODE["node_model.py"]
    end
    subgraph Variants["Model variants"]
        AGG["aggregate_ctm.py"]
        PROP["proportional_ctm.py"]
        AF["afifo_ctm.py"]
        subgraph Exact["exact/, the E-FIFO-CTM engine"]
            ENG["engine.py"]
            REL["release.py"]
            DIV["diverge.py"]
            MRG["merge.py"]
            GEN["general.py"]
            COMP["components.py"]
        end
    end
    subgraph Records["Run outputs"]
        LOAD["loader.py, per-step cell records"]
        CURV["curves.py, per-route curves"]
        CHK["chunks.py, chunk sequences"]
        REC["exact/record.py, solution record"]
    end
    subgraph Checks["Checks"]
        SOLC["verify/solution_checks.py"]
        RECC["verify/record_checks.py"]
    end
    subgraph Metrics["Metrics"]
        PAIR["metrics/pair_count.py"]
        LINKS["metrics/link_score.py"]
        SLICE["metrics/slice_score.py"]
        ORDER["metrics/order_deviation.py"]
    end

    MAIN --> CLI
    AF --> Records
    AF --> Prep
    AF --> Exact
    AGG --> Prep
    AGG --> Physics
    AGG --> Records
    CLI --> Variants
    CLI --> Records
    CLI --> Prep
    CLI --> Exact
    CLI --> Metrics
    CLI --> Inputs
    CLI --> Checks
    CURV --> Prep
    CURV --> LOAD
    DISC --> NET
    DIV --> Prep
    DIV --> COMP
    DIV --> Physics
    ENG --> Records
    ENG --> Prep
    ENG --> COMP
    ENG --> DIV
    ENG --> GEN
    ENG --> MRG
    ENG --> REL
    ENG --> Physics
    GEN --> Prep
    GEN --> COMP
    GEN --> DIV
    GEN --> MRG
    GEN --> Physics
    MRG --> COMP
    REL --> COMP
    IO --> Prep
    SLICE --> LINKS
    LINKS --> PAIR
    ORDER --> PAIR
    PATHS --> DISC
    PATHS --> ROUTE
    PROP --> AGG
    PROP --> Records
    PROP --> Prep
    PROP --> Physics
    ROUTE --> DEM
    ROUTE --> NET
    SC123 --> Prep
    SCSF --> Prep
    SCSF --> IO
    TURN --> DEM
    TURN --> DISC
    TURN --> NET
    TURN --> ROUTE
    RECC --> Records
    RECC --> SOLC
    SOLC --> Records
    SOLC --> Prep
    SOLC --> Physics
    GROW --> Variants
    GROW --> Prep
    GROW --> Exact
    GROW --> Records
    GROW --> Inputs
    FETCH --> Inputs
    FETCH -.->|"writes"| DATA
    DATA -.->|"read by"| SCSF
    CURV -.->|"read by"| PAIR
    CURV -.->|"read by"| LINKS
    CURV -.->|"read by"| ORDER
    CHK -.->|"read by"| SLICE

    classDef script fill:#fefce8,stroke:#ca8a04,stroke-width:2px,color:#1e293b
    classDef entry fill:#f8fafc,stroke:#475569,stroke-width:2px,color:#1e293b
    classDef input fill:#f0f9ff,stroke:#0891b2,stroke-width:2px,color:#1e293b
    classDef prep fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef run fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    classDef out fill:#fdf2f8,stroke:#db2777,stroke-width:2px,color:#1e293b
    classDef check fill:#f0fdf4,stroke:#059669,stroke-width:2px,color:#1e293b
    class FETCH,GROW script
    class MAIN,CLI entry
    class SC123,SCSF,IO,DATA input
    class NET,DEM,DISC,ROUTE,PATHS,TURN,FLOW,NODE prep
    class AGG,PROP,AF,ENG,REL,DIV,MRG,GEN,COMP run
    class LOAD,CURV,CHK,REC out
    class SOLC,RECC,PAIR,LINKS,SLICE,ORDER check
```

## Identifiers and units

Node and link ids are `int` values read from the network files. Cell ids are 0-based `int` indices into `CellGraph.cells`. Vehicle amounts are `float` values, and fractional vehicles are expected because the model is a fluid model. Link attributes keep the units of the input files. Free speed is in km/h, length in m, jam density in veh/km and capacity in veh/h. Cell quantities are in vehicles, and flows are in vehicles per clock tick.

## Modules

### Preparation

`network.py` holds `Node`, `Link`, `NodeKind` and `Network`. A node is `REGULAR`, `ORIGIN` or `DESTINATION`, read from the CSV types `SndNode`, `o-centroid` and `d-centroid`. The `Network` constructor rejects duplicate node ids, duplicate link ids, links that name an unknown node and links that start and end at the same node. The reference implementation accepts such a self-loop, and the cell graph would then join the link to itself so that the node models process it twice per step. It also requires every real link to have a positive and finite free speed, jam density and capacity and a finite length of at least 0. Dummy links are connectors and are not checked. Nodes are kept in ascending id order, which fixes the order in which the discretization visits them. Links keep their input order.

`io_csv.py` reads three files. The node file has the columns `NodeID, X, Y, Type`. The link file has `LinkID, StNode, EnNode, FFTT, MinHW(0.1s/veh), dummy, FreeSpd(km/hour), Length(m), Jamdens(veh/km), Capacity`. The demand file has `Orig, Dest, VehType, Duration, Number` followed by one column per period. Number parsing is strict, so a field with surrounding whitespace or an underscore raises `IoError`.

`demand.py` holds `OdDemand`, the vehicles that leave one origin for one destination in each clock period, and `DemandProfile`, the list of such entries. Both reject an amount that is negative, NaN or infinite, while the reference implementation checks amounts only when it reads a demand file.

`discretize.py` cuts each link into cells. A cell is as long as the distance a vehicle covers at free-flow speed in one clock tick. The Courant number is the distance covered in one tick divided by the cell length, so it is 1 by construction for every real link. The `cfl` check can therefore fail only for a link with a free speed that is not positive. For a real link with free speed $v$ in km/h, length $L$ in m, jam density $k_j$ in veh/km, capacity $C$ in veh/h and clock tick $\Delta t$ in s, the code computes the following quantities.

$$
\ell = v \cdot \frac{\Delta t}{3600} \cdot 1000, \qquad
n_{\text{cells}} = \max\left(\mathrm{round}\left(\frac{L}{\ell}\right),\, 1\right), \qquad
N = k_j \cdot \frac{\ell}{1000}, \qquad
Q = C \cdot \frac{\Delta t}{3600}
$$

Here $\ell$ is the cell length in m, $N$ (`n_max`) is the jam occupancy of a cell and $Q$ (`q_max`) is the largest flow per tick, both in vehicles. The rounding sends halves away from zero. Rounding the cell count changes the modeled length of a link to $n_{\text{cells}} \cdot \ell$ whenever $L$ is not a multiple of $\ell$. That changes the link's free-flow time and its storage. The shipped networks are not affected. A link of 1000 m at 40 km/h is exactly 3 cells of 333.3 m. Test network 2 uses links of 500 m with cells of 500 m. Every Sioux Falls length is a multiple of the 500 m cell. A dummy link becomes one cell with infinite `n_max` and `q_max`. The default tick is 30 s (`DiscretizeParams.clock_tick_s`). A tick that is not finite and positive raises `ValueError`, where the reference implementation divides by zero or builds negative capacities. A test link of 1000 m at 40 km/h with 135 veh/km and 1800 veh/h gives 3 cells, each with `n_max` 45 and `q_max` 15.

The cell graph joins consecutive cells of a link. At each node it joins the last cell of every in-link to the first cell of every out-link. A node with at least one in-link and one out-link becomes a `Junction` with its in-cells and out-cells in link order. Entry cells are the first cells of links that start at an origin, and sink cells are the last cells of links that end at a destination.

`routing.py` finds one route per origin-destination pair by Dijkstra's algorithm. The weight of a link is its free-flow travel time in seconds, `length_m / (free_speed_kmh * 1000 / 3600)`, which is infinite when the free speed is not positive or not finite. A later path replaces an earlier one only when it is strictly shorter. `routes_for_demand` skips pairs with no positive demand. A pair with positive demand raises `ValueError` when its origin or destination is not in the network, when the origin is the destination or when the destination cannot be reached, which also covers a pair behind a dummy link with free speed 0. The reference implementation skips such pairs silently and so drops their vehicles. `align_entries_to_routes` maps each demand entry to the route that carries it. `paths.py` expands a route into the cells it passes. Every model variant expands its routes there, so `cell_path` also rejects a route without links and a route whose last cell is not a sink cell without successors, which the reference implementation does not check.

### Shared physics

`flow.py` holds the per-cell equations of Daganzo (1994, 1995). With occupancy $n$, flow capacity $Q$ and jam occupancy $N$, they read as follows.

$$
S = \min(n, Q), \qquad R = \min\big(Q,\ \max(N - n, 0)\big), \qquad y = \min(S_{\text{up}}, R_{\text{down}})
$$

$S$ is the sending flow, the most a cell can send in one tick. $R$ is the receiving flow, the most a cell can accept. It is the receiving function of Daganzo (1994) with the ratio of backward wave speed to free speed equal to 1. Congestion therefore moves back at the free speed, and the fundamental diagram is a trapezoid whenever $N > 2Q$. Every link of 1800 veh/h on test networks 1 and 3 has $N = 3Q$. Every real link of Sioux Falls has $N = 4Q$ up to the rounding of its link file. The free space is clamped at 0, so a cell that is over full by rounding error reports no space rather than negative space.

`node_model.py` resolves a junction into turn flows with `node_flows`. Supply is shared in proportion to in-link priority, which is the in-link capacity. `docs/exact_fifo.md` explains the algorithm. `effective_priorities` replaces the infinite capacity of a connector by a finite feed capacity, or by 1e6 when that feed capacity is not finite and positive. The aggregate and proportional CTM pass the largest finite capacity among the junction's out-cells, and the exact engine passes the capacity of the merge cell at a pure merge. At general intersections the exact engine does not call `effective_priorities`. There `oriented_partition` uses the raw cell capacity, so a connector in-cell has infinite priority. `node_flows` serves in-links with infinite priority first as a dominant tier, so a connector in-cell is served before any road in-cell. The published Sioux Falls results depend on this asymmetry with the pure merge, so it is kept.

`turning.py` computes fixed turning fractions for the aggregate CTM. Each route adds the total demand of its pair to every turn it takes. The totals are then normalized per in-cell so that the fractions of an in-cell sum to 1.

### Model variants

`aggregate_ctm.py` runs the aggregate CTM. Demand enters the first cell of the route that carries it, and positive demand without a route raises `ValueError`. The reference implementation injects at the first listed link out of the origin whatever the route, and it drops demand from an origin without an entry cell. Each step injects demand, moves flow between cells of one link, resolves every junction with `node_flows` and the fixed turning fractions, lets sink cells absorb their sending flow and updates occupancies.

`proportional_ctm.py` runs the CTM with one occupancy per route in each cell. Aggregate flows follow the same equations. At a junction the fraction of in-cell $i$ bound for out-cell $j$ is the occupancy of the routes in $i$ whose next cell is $j$, divided by the total occupancy of $i$. Every flow is then split among routes in proportion to their occupancy.

`exact/engine.py` runs E-FIFO-CTM, and `afifo_ctm.py` wraps the same engine with an end-of-step merge. The engine reports events to a `FlowRecorder`. Its subclasses `CommodityRecorder`, `ChunkRecorder`, `LineageRecorder` and `GrowthRecorder` build the curves, the chunk sequences, the solution record and the component counts. The methods `load_commodity`, `load_chunks`, `load_lineage` and `load_growth` choose the recorder.

### Reading a run

`curves.py` builds per-route cumulative curves at both ends of each recorded link. `chunks.py` records the ordered slices of a link's flow and converts per-step curves into one slice per step. `verify/` holds the checks and `metrics/` holds the metrics.

### Command-line tool

`cli.py` holds the `list`, `run` and `verify` commands, and `__main__.py` lets them run as `python -m exactfifo`. Each network has its own runner, which builds the network, runs the requested variants and attaches the pins of the scenario module's `expected` class to the metrics. One E-FIFO-CTM run can feed several recorders at once through a recorder that forwards every event. A test checks that this gives the same curves, chunks and solution record as separate runs. The README lists the commands and their options.

## Data types

| Type | Module | What it holds |
|---|---|---|
| `Network` | `network` | It holds the validated nodes in ascending id order and the links in input order. |
| `CellGraph` | `discretize` | It holds the cells, the successor and predecessor lists, the first and last cell of each link, the entry and sink cells, the junctions and the clock tick. |
| `Route` | `routing` | It holds the origin, the destination, the node ids and the link ids of one route, with one more node than links. |
| `StepState` | `loader` | It holds the step index and one `CellState` per cell, with the occupancy after the step and the inflow and outflow during it. |
| `CommodityCurves` | `curves` | It holds `up[(link, route)][t]` and `down[(link, route)][t]`, the cumulative counts that entered and left a link by the end of step `t`, and their totals per link. |
| `ChunkCurves` | `chunks` | It holds for each link the `tail` chunks that entered it and the `head` chunks that left it, in FIFO order, each with a total and per-route amounts. |
| `SolutionRecord` | `exact.record` | It holds every component at creation, every split edge, every end of a component and the order of components at both ends of each recorded link. |

The class diagram below shows these types with their main fields, named as in the code. A solid arrow with a diamond means that one type holds a list or a map of the other. A dashed arrow means that one type refers to the other by its id. `TrafficComponent` and `Cohort` live only inside a run of the exact engine. The engine writes their history into the `SolutionRecord`.

```mermaid
classDiagram
    direction LR
    class Network {
        nodes
        links
    }
    class Link {
        id int
        start int
        end int
        length_m float
        free_speed_kmh float
        capacity_vph float
        jam_density_vpk float
        is_dummy bool
    }
    class CellGraph {
        clock_tick_s float
        cells list~Cell~
        succ list
        pred list
        first_of_link dict
        last_of_link dict
    }
    class Cell {
        id int
        link int
        index_in_link int
        n_max float
        q_max float
        is_dummy bool
    }
    class DemandProfile {
        entries list~OdDemand~
    }
    class OdDemand {
        origin int
        dest int
        per_period list~float~
    }
    class Route {
        origin int
        dest int
        nodes list~int~
        links list~int~
    }
    class StepState {
        time int
        cells list~CellState~
    }
    class CellState {
        occupancy float
        inflow float
        outflow float
    }
    class CommodityCurves {
        links list~int~
        n_routes int
        up dict
        down dict
        total_up dict
        total_down dict
    }
    class ChunkCurves {
        links list~int~
        n_routes int
        per_link dict
    }
    class RouteChunks {
        tail list~Chunk~
        head list~Chunk~
    }
    class Chunk {
        total float
        per_route list
    }
    class TrafficComponent {
        id int
        entry_start_s float
        entry_end_s float
        cohorts list~Cohort~
    }
    class Cohort {
        route int
        size float
    }
    class SolutionRecord {
        groups list~GroupRecord~
        edges list~SplitEdge~
        terminals list~Terminal~
        links list~int~
        per_link dict
    }
    class GroupRecord {
        id int
        tick int
        cell int
        cause SplitCause
        per_route list
    }
    class SplitEdge {
        parent int
        child int
        phi float
        parent_mass float
        cause SplitCause
        tick int
        cell int or None
        g int or None
    }
    class Terminal {
        id int
        tick int
        cause SplitCause
        mass float
    }
    class LinkIdSeq {
        tail list
        head list
    }

    Network "1" *-- "many" Link
    CellGraph "1" *-- "many" Cell
    Cell ..> Link : link id
    DemandProfile "1" *-- "many" OdDemand
    Route ..> Link : link ids
    StepState "1" *-- "many" CellState
    ChunkCurves "1" *-- "many" RouteChunks
    RouteChunks "1" *-- "many" Chunk
    TrafficComponent "1" *-- "many" Cohort
    Cohort ..> Route : route index
    SolutionRecord "1" *-- "many" GroupRecord
    SolutionRecord "1" *-- "many" SplitEdge
    SolutionRecord "1" *-- "many" Terminal
    SolutionRecord "1" *-- "many" LinkIdSeq
    SplitEdge ..> GroupRecord : parent and child ids
    TrafficComponent ..> GroupRecord : recorded as
```

A loader never holds the whole history. It passes each `StepState` to a sink as soon as it is computed. `CollectingSink` keeps every step and is the sink the tests use.

## The order of work in a run

```mermaid
sequenceDiagram
    participant User as Caller
    participant Prep as Network preparation
    participant Model as Model variant
    participant Rec as Recorder
    participant Sink as Step sink
    participant Read as Checks and metrics

    User->>Prep: build or read the network and demand
    Prep-->>User: CellGraph and routes
    User->>Model: load with LoadParams(num_steps)
    loop every time step
        Model->>Rec: per-route flows, departures, arrivals, splits
        Model->>Sink: StepState of the step
    end
    Model-->>User: LoadSummary and the recorder output
    User->>Read: step records, curves, chunks, solution record
    Read-->>User: check reports and metric values
```

A run follows these steps.

1. A scenario module builds a `Network` and a `DemandProfile`, or `io_csv` reads them from files.
2. `build_cell_graph` turns the network into a `CellGraph` for one clock tick.
3. `routes_for_demand` finds one route per pair. Test network 2 passes its own four routes instead.
4. A model variant runs for `LoadParams.num_steps` steps. Each step goes to the sink, and the recorder collects curves, chunks or the solution record.
5. The run returns a `LoadSummary` with the number of steps and the cumulative injected and exited vehicles.
6. `verify_solution`, `verify_record` and the metric functions read the outputs.

## Logging and debug checks

Two switches control extra output. Neither changes a result.

The environment variable `EXACTFIFO_DEBUG=1` turns on invariant checks. The function `_debug.set_debug(True)` does the same at run time and also sets the `calc` and `perf` loggers to DEBUG level. The command-line option `--debug` calls it. They check the mass balance of every step to 1e-6, that no occupancy or route amount is negative beyond -1e-9, that every node-model solution is valid and that every split conserves mass. They only read values, so a run with them on gives the same numbers as a run with them off. A failed check raises `AssertionError`.

```bash
# Run the fast tests with every invariant check on
EXACTFIFO_DEBUG=1 python -m pytest -q -m "not slow"
```

The package logs through the standard `logging` module under these names.

| Logger | What it reports |
|---|---|
| `calc.ctm` | It logs the mass balance of each step of the two CTM variants and warns about an in-cell with demand but no turning fraction. |
| `calc.exactfifo` | It logs the decisions of the exact engine, such as diverge blocking, the rounds at general intersections and the mass balance. Each event carries its numbers in the record attribute `fields`. |
| `calc.verify` | It logs the overall result of the checks and the per-link scores of the metrics. |
| `perf.ctm` | It logs the start of a run with its number of steps. |
| `perf.discretize` | It logs the number of cells of a new cell graph. |
| `perf.io` | It logs the number of nodes and links read from CSV files. |
| `perf.cli` | It logs the network, the variants and the step count of each command-line run. |

The events of `calc.exactfifo` are built only when that logger is enabled at DEBUG level, so they cost one level check when it is off. The `calc.ctm` and `calc.verify` messages are written only while the debug switch is on. The command-line tool prints the numeric fields of each event after its message when it runs with `--debug`. In your own code, the following snippet does the same.

```python
import logging

class ShowFields(logging.Filter):
    """Copy the numeric fields of an exact-engine event into the message text."""
    def filter(self, record):
        record.fields_text = getattr(record, "fields", "")
        return True

handler = logging.StreamHandler()
handler.addFilter(ShowFields())
handler.setFormatter(logging.Formatter("%(name)s %(message)s %(fields_text)s"))
logging.basicConfig(level=logging.DEBUG, handlers=[handler])
```

The general intersection writes one message at ERROR level on `calc.exactfifo` if its hard round cap is ever hit. `docs/general_intersections.md` describes that cap.

## Float rules

The stored traces in `tests/golden` were written by an earlier implementation of the same model that is not public. The tests compare this package with those traces value for value. The code follows a few fixed rules for floating-point arithmetic, which make its results agree with the reference traces bit for bit.

- Sums use `left_fold_sum`, a plain left-to-right fold that starts at `-0.0`. The built-in `sum` uses compensated summation since Python 3.12, so it can return different bits. Starting at `-0.0` also makes the sum of an empty list `-0.0`, as the reference traces do.
- Rounding uses `round_half_away`, which sends halves away from zero. The built-in `round` sends halves to the nearest even number. The code computes `x - trunc(x)` exactly, so a value just below one half, such as 0.49999999999999994, rounds down.
- Minimum and maximum use `nan_ignoring_min` and `nan_ignoring_max`, which ignore a NaN operand.
- Close values in a sorted list are merged with `dedup_by`, which compares each value with the last one kept.
- Heap entries in Dijkstra's algorithm compare by cost alone. Entries with equal cost compare equal, so ties pop in the order the heap operations leave them, as in the earlier implementation.
- Where the earlier implementation iterates over a hash map whose order changes from run to run, this package iterates in ascending key order. This affects the turning fractions of an in-cell with three or more turns and some sums of the proportional CTM in cells with three or more routes. These values agree with the reference traces within 1e-9 rather than bit for bit. The exact engine depends on no such order, so its golden tests need no tolerance.

Other running totals, such as the per-cell inflow and outflow of a step, start at `0.0` as in the earlier implementation. The rules above apply only where the code calls the helpers.

The tolerances of the exact engine are defined once in `_numerics.py`. E-FIFO-CTM keeps FIFO order exactly up to floating-point rounding and the tolerances below.

- The constant `DUST` is 1e-12 vehicles. Route amounts, components, offers and chunk increases at or below it count as float noise (`exact/release.py`, `exact/diverge.py`, `exact/general.py`, `exact/merge.py`, `exact/record.py`, `chunks.py`).
- The release from the front of a cell uses `dust_level(y)`, which is `DUST` times the larger of 1 and the outflow `y`. A component counts as whole when its size is within this tolerance of what remains, and a front component no larger than it is pruned. The tolerance grows with `y` because each subtraction of a popped size leaves a rounding residue that grows with `y`.
- A component leaves whole at a diverge when its exit fraction is within 1e-9 of 1. The fraction is then set to 1, so all of the component leaves (`exact/diverge.py`).
- The merge compares time stamps with tolerances that are fractions of the clock tick. Breakpoints closer than `STAMP_TOL_FRAC` times the tick are kept once, and a part narrower than `STAMP_WIDTH_FRAC` times the tick is not divided. At the default tick of 30 s these are 1e-9 s and 1e-12 s. Every stamp is proportional to the tick, so the results do not depend on its length beyond float rounding (`exact/merge.py`).
- At a general intersection a receiving capacity of at most 1e-9 counts as full (`exact/general.py`).

The solution record stores the mass of every component removed as dust with its end, so `tiling_conserved` can account for it. Dust cohorts of at most `DUST` that leave a live component, or that a diverge leaves behind when it releases a component whole, are not recorded. Each is at most 1e-12 vehicles.

### Known differences from the earlier implementation

The earlier implementation shares the defects below. This package fixes them, so its results differ from that implementation wherever one of them occurs. The golden trace of test network 2 was written again for the exact and A-FIFO variants after the diverge fix, and every value in it moved by at most 2.1e-12. No other stored trace changed.

- The release tolerance is `dust_level(y)` instead of an absolute 1e-12, so releasing a large queue no longer cuts a spurious fragment with a fraction just below 1.
- The terminals of pruned and dropped components store the mass the component held, where the earlier implementation stored `-0.0`. At a sink the terminal mass leaves out dust cohorts, as the outflow and the exited total do.
- A diverge that releases a component whole moves and counts all of it, where the earlier implementation lost the part `(1 - exit_frac)` of it.
- At a general intersection an out-cell blocks a component only when the component sends it more than `DUST`, and offers count when they exceed `DUST` instead of 1e-9.
- The fallback of a general intersection caps each out-cell cumulatively across the cohorts of one component, so cohorts bound for one out-cell never together exceed its remaining receiving capacity. The earlier implementation caps each cohort on its own.
- The merge gives a part that covers no window a window of its own, and it moves dust cohorts to the window that takes the largest share of their part. The earlier implementation lost both.
- The merge tolerances are fractions of the clock tick instead of absolute seconds, so results no longer depend on the tick length.
- The per-step chunk adapter carries an increase of at most `DUST` into the next chunk instead of dropping it.
- With the debug checks on, `node_flows` rejects NaN inputs.
- The demand reader refuses a row whose origin equals its destination, and a row that names a node missing from the network when the network is given, where the earlier implementation accepts both.
- The Sioux Falls loader checks each input file against its pinned SHA-256 digest before parsing it, which the earlier implementation's scenario module does not do.
- The command-line tool exits with code 3 and one line on standard error when an input file cannot be read or is invalid, a code the earlier tool does not use.
- The pair score D counts inverted sample pairs in one sweep over the sorted sample times rather than by a double loop, and it gives the same count and the same bits.
- Every solution check and record check fails on a NaN, while the earlier implementation passed it because its comparisons were written as `x > tol`.
- `cell_flow_conservation` and `inflow_breakdown` also check step 0 against an empty network, while the earlier implementation started at step 1.
- `forest_wellformed` fails when the parent edges form a cycle, which the earlier implementation did not test.
- `split_proportional` fails when a cut gives no child of its cut event any of a parent route, while the earlier implementation checked only the routes each child carries.
- The link score refuses route curves that fail the pair count's input checks, link totals that are not the sums of their route curves and a spacing of 1e-9 or less, warns when the spacing exceeds a link's volume, and reports a NaN network maximum when a link score is NaN.
- The pair count refuses an exit curve that has no entry curve and a segment whose exit curve exceeds its entry curve.
- The pair count reads a count reached at index 0 of a curve as step 0, while the earlier implementation folded step 0 into step 1.
- The slice score refuses a chunk total that is negative or not finite, while the earlier implementation looped without end on a NaN total.
