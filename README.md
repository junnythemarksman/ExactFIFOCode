# ExactFIFOCode

ExactFIFOCode is a pure-Python cell transmission model that keeps the first-in first-out order of traffic exactly, up to floating-point rounding and the small tolerances listed in `docs/architecture.md`. It also measures how far simpler variants break that order.

## What this package is for

A fluid traffic model treats traffic as a continuous amount of vehicles rather than as single cars. The cell transmission model (CTM) of Daganzo (1994, 1995) cuts every road into short cells. Once per clock tick it moves vehicles from each cell to the next one. The plain CTM, called the aggregate CTM here, stores one number per cell, the count of vehicles in it. It does not know which vehicle is which or where each vehicle is going.

That gap matters when vehicles on different routes share a road. A junction can only send each vehicle the right way if the model knows the mix of routes inside each cell. The usual approximations keep that mix as shares and let the vehicles of different routes mix freely inside a cell. Vehicles can then leave a cell in a different order from the one in which they entered it. This breaks first-in first-out (FIFO) order, the rule that a vehicle in a queue does not pass the vehicles ahead of it.

This package keeps the order. It stores the content of each cell as a queue of traffic components. A traffic component is a slice of vehicles that entered a cell together, with a known amount for each route. Vehicles leave only from the front of a queue, so every cell releases its traffic in the order in which the traffic arrived. This holds up to floating-point rounding and the small tolerances listed in `docs/architecture.md`. The package also measures how much the approximate variants break FIFO order. It does so with the pair count, two proportions called PVP and VPU, the link score and the slice score.

The package is written for traffic-flow researchers and Python developers who want to reproduce or check the results of the working paper by Peque and Bar-Gera. It needs Python 3.11 or later and uses only the standard library. The tests use pytest.

## The four model variants

All four variants share the same cell discretization, the same sending and receiving functions and the same node model for merges. They differ in how they keep track of routes and of the order of vehicles.

| Variant name | Class | What it does |
|---|---|---|
| `aggregate` | `exactfifo.aggregate_ctm.AggregateCtm` | The aggregate CTM keeps one vehicle count per cell and splits flow at junctions by fixed turning fractions that it computes from route demand. |
| `proportional` | `exactfifo.proportional_ctm.ProportionalCtm` | The proportional CTM keeps one count per route in each cell and splits every outflow among routes in proportion to their current shares, so routes mix inside a cell. |
| `afifo` | `exactfifo.afifo_ctm.AFifoCtm` | A-FIFO-CTM runs the exact engine but merges all components that entered a cell in the same time step into one, which is FIFO level 2 of Carey et al. (2014). |
| `exact` | `exactfifo.exact.engine.ExactFifoCtm` | E-FIFO-CTM keeps a queue of traffic components in each cell and releases traffic only from the front, so the order of vehicles is kept exactly, up to floating-point rounding and the small tolerances listed in `docs/architecture.md`. |

## Install

```bash
# Get the code
git clone https://github.com/junnythemarksman/ExactFIFOCode.git
cd ExactFIFOCode

# Install the package in editable mode (it has no runtime dependencies)
pip install -e .

# Install it together with pytest for the test suite
pip install -e .[test]

# The same command for zsh, which needs the brackets quoted
pip install -e ".[test]"
```

## Quick start

The command-line tool lists the networks, runs a model variant and checks a run.

```bash
# List the available test networks
python -m exactfifo list

# Run test network 1 and compare the run with its stored reference values
python -m exactfifo run test-network-1 --check

# Run the solution checks and the record checks on test network 1
python -m exactfifo verify test-network-1
```

The same work can be done from Python. The example below runs E-FIFO-CTM on test network 1 and reads the link score of link 3, which is the link that the two routes share.

```python
from exactfifo.discretize import build_cell_graph
from exactfifo.exact.engine import ExactFifoCtm
from exactfifo.loader import CollectingSink, LoadParams
from exactfifo.metrics.link_score import fifo_deviation
from exactfifo.metrics.pair_count import fifo_order_bounds
from exactfifo.routing import routes_for_demand
from exactfifo.scenarios import network_1 as tn1

net, demand = tn1.build()                 # network and demand of test network 1
graph = build_cell_graph(net)             # cells for a 30 s clock tick (the default)
routes = routes_for_demand(net, demand)   # one shortest route per origin-destination pair
sink = CollectingSink()                   # keeps the per-step cell records in memory

summary, curves = ExactFifoCtm().load_commodity(
    graph, demand, routes, LoadParams(tn1.NUM_STEPS), tn1.LINKS, sink
)

score = fifo_deviation(curves, tn1.DV, graph.clock_tick_s)
print(round(score.per_link[3].composition_tv, 4))   # 0.0178, the value pinned in tn1.expected

bounds = fifo_order_bounds(curves, routes)
print(bounds.network_lower_veh2, bounds.pvp)         # the pair count Q and PVP are 0.0 for E-FIFO-CTM
```

The other variants have the same entry point. Replace `ExactFifoCtm()` with `ProportionalCtm()` or `AFifoCtm()` to run them, and use `AggregateCtm().load(graph, net, demand, routes, params, sink)` for the aggregate CTM.

## Command-line interface

The command-line tool lives in `src/exactfifo/cli.py`. It runs as `python -m exactfifo` and is also installed as the `exactfifo` script.

```text
python -m exactfifo --version
python -m exactfifo list [--json] [--debug]
python -m exactfifo run <network> [--variant aggregate|proportional|exact|afifo|all] [--steps N] [--json] [--check] [--debug]
python -m exactfifo verify <network> [--variant aggregate|proportional|exact|afifo|all] [--json] [--debug]
```

- The `list` command prints the four networks with one line about each.
- The `run` command runs model variants on a network and prints the metrics of each variant. The option `--check` compares every pinned metric with the `expected` values of the network's scenario module and prints PASS or FAIL beside each.
- The option `--version` prints the package version.
- The `verify` command runs model variants and applies the seven solution checks to their per-step records. For E-FIFO-CTM it also applies the six record checks to its solution record. On test network 2 it verifies E-FIFO-CTM a second time on the bounded ring, under the name `exact-bounded`.

The default `--variant all` selects the variants that the table below lists for each network. `run` also accepts `aggregate` on every network, and `verify` accepts every variant.

| Network | Variants of `run --variant all` | Variants of `verify --variant all` | Pins checked by `run --check` |
|---|---|---|---|
| `test-network-1` | exact, proportional, afifo | exact, proportional | 15 |
| `test-network-2` | exact | exact | 8 |
| `test-network-3` | exact, proportional | exact, proportional | 4 |
| `sioux-falls` | exact, proportional, afifo | exact, proportional | 25 |

The option `--steps N` runs N time steps instead of the reference counts. The pins hold only at the reference counts, so `--steps` drops them and cannot be combined with `--check`. The option `--json` prints the report as JSON with a `schema_version` field. The option `--debug` turns on the invariant checks and the `calc.*` and `perf.*` debug logs, which go to standard error.

The exit code is 0 on success and 1 when a pin is not reproduced or a check fails. It is 2 on a usage error, such as an unknown network, a variant the network does not report, `--check` on the aggregate variant, which has no pins, or missing Sioux Falls data. It is 3 when an input file cannot be read or is invalid, for example when a Sioux Falls file differs from its pinned SHA-256 digest. An input error prints one line to standard error.

```bash
# Reproduce the pinned metrics of test network 1
python -m exactfifo run test-network-1 --check
# The last line reads "check      15/15 reproduced"

# Run test network 3 with every invariant check and debug log on, as JSON
python -m exactfifo run test-network-3 --json --debug

# Run test network 1 for 50 steps only (no pins)
python -m exactfifo run test-network-1 --steps 50

# Verify the proportional CTM on Sioux Falls (needs the data step below)
python -m exactfifo verify sioux-falls --variant proportional
```

The document `docs/reproducing_the_paper.md` maps every number of the working paper to the command that prints it and the test that asserts it.

The four networks come from `src/exactfifo/scenarios/`.

- `test-network-1` has two routes that merge onto a shared link and then diverge. Route A departs in engine steps 0 to 3 (time steps 1 to 4 in the working paper) and route B in engine steps 4 to 7 (time steps 5 to 8), with 10 vehicles per step each. Both tail links have a capacity of 120 veh/h, so the shared link keeps a mixed queue. The run lasts 200 steps.
- `test-network-2` is a loop with four overlapping routes. Each of the paper's 18 links is modeled as three one-cell links, which gives 54 cells. The loop has two bottlenecks of 5 vehicles per tick. Two of its demand rates are the irrational numbers 2π and 2e. Every junction is a pure merge or a pure diverge, and the run lasts 400 steps.
- `test-network-3` has one general intersection with two entering and two exiting links. Exit link 4 is capped at 120 veh/h. Its entering link 1 carries vehicles for the capped exit first and vehicles for the open exit second. The run lasts 300 steps.
- `sioux-falls` is the Sioux Falls network of LeBlanc, Morlok and Pierskalla (1975), called test network 4 in the working paper. It has 24 zones and 76 links, which become 676 cells, and 528 origin-destination pairs with positive demand. Its runs take about two minutes.

## Sioux Falls data

The Sioux Falls files are not included in this repository. They come from the Transportation Networks for Research repository, whose terms limit their use to academic research. A script downloads them once and derives the three input files. The script writes into the source tree, so the data step needs a clone of the repository installed with `pip install -e .`.

```bash
# Download the TNTP files from a pinned commit, check their SHA-256 digests,
# derive SiouxFallsNode.csv, SiouxFallsLink.csv and SiouxFallsVehs.csv,
# and check the digests of the derived files
python scripts/fetch_sioux_falls.py
# On success it prints a line that ends with "all digests match"
```

The script pins commit `d1639b4ef218c17928ba573e806ddf8ba5e7ae6d` of that repository. It stops if a downloaded file or a derived file has a different SHA-256 digest from the pinned one. The package checks the digests of the derived files again each time it loads them. The derivation gives every link a free speed of 60 km/h and a length equal to that speed times its free-flow time. The TNTP file gives free-flow times in units of 0.01 h, and the script reads them as minutes. The jam density of each link is four times its capacity divided by the speed, so a cell holds four times its flow capacity per step. The receiving flow is that of Daganzo (1994) with the ratio of backward wave speed to free speed equal to 1. Congestion therefore moves back at the free speed, and the fundamental diagram is a trapezoid. Each zone becomes a physical node with an origin centroid and a destination centroid, joined by connector links. The demand is the trip table scaled to 10 percent and spread evenly over 60 periods of 30 s. The TNTP trip table is already 0.1 of the daily flows of LeBlanc, Morlok and Pierskalla (1975), so the demand is 1 percent of those flows. Intrazonal pairs and pairs with zero demand are left out. The folder `src/exactfifo/scenarios/data/sioux_falls/` is not tracked by git.

## How a run works

A run starts from a network, either read from CSV files or built by a scenario module. The network is cut into cells, every origin-destination pair gets one shortest route, and a model variant moves traffic step by step. The variant hands each step's cell records to a sink and reports finer events to a recorder. The recorder builds per-route curves, chunk sequences or the solution record. The checks and metrics read these outputs after the run.

```mermaid
flowchart TB
    subgraph Input["Input"]
        CSV["Node, link and demand CSV files"]
        SCN["Scenario builder"]
    end
    subgraph Build["Network preparation"]
        NET["Network"]
        CG["Cell graph"]
        RT["Routes"]
        DEM["Demand profile"]
    end
    subgraph Run["Model run"]
        VAR["Model variant"]
        STEP["Per-step cell records"]
        OUT["Curves, chunks and solution record"]
    end
    subgraph Check["After the run"]
        SOL["Solution checks"]
        REC["Record checks"]
        MET["Metrics"]
    end

    CSV -->|"io_csv"| NET
    CSV -->|"io_csv"| DEM
    SCN --> NET
    SCN --> DEM
    NET -->|"build_cell_graph"| CG
    NET -->|"routes_for_demand"| RT
    CG --> VAR
    RT --> VAR
    DEM --> VAR
    VAR --> STEP
    VAR --> OUT
    STEP --> SOL
    OUT --> SOL
    OUT --> REC
    OUT --> MET

    classDef input fill:#f0f9ff,stroke:#0891b2,stroke-width:2px,color:#1e293b
    classDef prep fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef run fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    classDef check fill:#f0fdf4,stroke:#059669,stroke-width:2px,color:#1e293b
    class CSV,SCN input
    class NET,CG,RT,DEM prep
    class VAR,STEP,OUT run
    class SOL,REC,MET check
```

## Program schematic

The schematic below shows the parts of the program and how they depend on each other. Each box is a group of modules, and its label lists them. A solid arrow points from a group to a group that it imports from. The solid arrows were drawn from the import statements of the code and cover every import between groups, and `tests/test_schematic.py` fails when the two disagree. A dashed arrow shows data that one part writes and another reads without importing it. The metrics import nothing else from the package, because they read only the curves and chunk sequences they are given. `docs/architecture.md` draws the same program module by module and adds a class diagram of the data types.

```mermaid
flowchart TB
    Scripts["Scripts<br/>scripts/growth_charts.py<br/>scripts/fetch_sioux_falls.py"]
    Entry["Command-line tool<br/>cli.py, __main__.py"]
    Inputs["Test networks and input files<br/>scenarios/network_1.py to network_3.py<br/>scenarios/sioux_falls.py, io_csv.py"]
    Data[("Sioux Falls data files, not tracked")]
    Prep["Network preparation<br/>network.py, demand.py, discretize.py<br/>routing.py, paths.py, turning.py"]
    Physics["Cell and node physics<br/>flow.py, node_model.py"]
    Variants["Model variants<br/>aggregate_ctm.py, proportional_ctm.py<br/>afifo_ctm.py"]
    Exact["E-FIFO-CTM engine, exact/<br/>engine.py, release.py, diverge.py<br/>merge.py, general.py, components.py"]
    Records["Run outputs<br/>loader.py, curves.py, chunks.py<br/>exact/record.py"]
    Checks["Checks<br/>verify/solution_checks.py<br/>verify/record_checks.py"]
    Metrics["Metrics<br/>metrics/pair_count.py, link_score.py<br/>slice_score.py, order_deviation.py"]

    Checks --> Physics
    Checks --> Prep
    Checks --> Records
    Entry --> Checks
    Entry --> Exact
    Entry --> Inputs
    Entry --> Metrics
    Entry --> Prep
    Entry --> Records
    Entry --> Variants
    Exact --> Physics
    Exact --> Prep
    Exact --> Records
    Inputs --> Prep
    Records --> Prep
    Scripts --> Exact
    Scripts --> Inputs
    Scripts --> Prep
    Scripts --> Records
    Scripts --> Variants
    Variants --> Exact
    Variants --> Physics
    Variants --> Prep
    Variants --> Records
    Scripts -.->|"fetch script writes"| Data
    Data -.->|"read by"| Inputs
    Records -.->|"curves and chunks read by"| Metrics

    classDef script fill:#fefce8,stroke:#ca8a04,stroke-width:2px,color:#1e293b
    classDef entry fill:#f8fafc,stroke:#475569,stroke-width:2px,color:#1e293b
    classDef input fill:#f0f9ff,stroke:#0891b2,stroke-width:2px,color:#1e293b
    classDef prep fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef run fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    classDef out fill:#fdf2f8,stroke:#db2777,stroke-width:2px,color:#1e293b
    classDef check fill:#f0fdf4,stroke:#059669,stroke-width:2px,color:#1e293b
    class Scripts script
    class Entry entry
    class Inputs,Data input
    class Prep,Physics prep
    class Variants,Exact run
    class Records out
    class Checks,Metrics check
```

Every module also imports two small helpers that the schematic leaves out. `_debug.py` switches the debug checks and logging on, and `_numerics.py` holds the summing and rounding rules described in `docs/architecture.md`.

## One E-FIFO-CTM time step

The exact engine in `src/exactfifo/exact/engine.py` runs the phases below in this order in every time step. Every phase reads the occupancies frozen at the start of the step. Pure diverges and general intersections release after the deliveries, but traffic that arrives in a step still cannot leave in it. Sending flows come from the occupancy at the start of the step, and a release takes from the front of the cell. Arrivals are placed at the back, so they cannot leave in the same step.

```mermaid
flowchart TB
    S1["Freeze the start-of-step occupancy of every cell"]
    S2["Compute the outflow of one-to-one, sink and pure-merge in-cells"]
    S3["Release that outflow from the front of each queue"]
    S4["Deliver to the next cell, or remove at a sink"]
    S5["Pure merges re-cut released parts at breakpoints"]
    S6["Pure diverges serve their queue front by front"]
    S7["General intersections share capacity in rounds"]
    S8["Inject the demand of the step at entry cells"]
    S9["Tick-end hook, where A-FIFO-CTM merges arrivals"]
    S10["Record occupancy, inflow and outflow of every cell"]

    S1 --> S2 --> S3 --> S4 --> S5 --> S6 --> S7 --> S8 --> S9 --> S10

    classDef phase fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef junc fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    classDef tail fill:#f0fdf4,stroke:#059669,stroke-width:2px,color:#1e293b
    class S1,S2,S3,S4 phase
    class S5,S6,S7 junc
    class S8,S9,S10 tail
```

The document `docs/exact_fifo.md` explains each phase with worked numbers from the tests.

## How a run is verified

Three kinds of reading follow a run. The solution checks read the per-step cell records of any variant. The record checks read the solution record that only E-FIFO-CTM writes. The metrics read per-route curves or chunk sequences.

```mermaid
flowchart LR
    RUN["Model run"]
    STEPS["Per-step cell records"]
    CURVES["Per-route cumulative curves"]
    CHUNKS["Chunk sequences"]
    RECORD["Solution record of E-FIFO-CTM"]
    SOL["Seven solution checks"]
    REC["Six record checks"]
    PAIR["Pair count, PVP and VPU"]
    LINK["Link score"]
    SLICE["Slice score"]

    RUN --> STEPS
    RUN --> CURVES
    RUN --> CHUNKS
    RUN --> RECORD
    STEPS --> SOL
    CURVES -->|"inflow_breakdown"| SOL
    RECORD --> REC
    CHUNKS -->|"chunk_crosscheck"| REC
    CURVES --> PAIR
    CURVES --> LINK
    CURVES -.->|"commodity_to_chunks"| CHUNKS
    CHUNKS --> SLICE

    classDef src fill:#f0f9ff,stroke:#0891b2,stroke-width:2px,color:#1e293b
    classDef data fill:#eff6ff,stroke:#2563eb,stroke-width:2px,color:#1e293b
    classDef chk fill:#f0fdf4,stroke:#059669,stroke-width:2px,color:#1e293b
    classDef met fill:#faf5ff,stroke:#7c3aed,stroke-width:2px,color:#1e293b
    class RUN src
    class STEPS,CURVES,CHUNKS,RECORD data
    class SOL,REC chk
    class PAIR,LINK,SLICE met
```

The checks are described in `docs/verification.md`, which also draws the match matrix checks, and the metrics in `docs/metrics.md`. `docs/growth.md` plots how the number of traffic components grows on each test network.

## Package map

| Module | What it holds | Concept it implements |
|---|---|---|
| `network.py` | It holds nodes, directed links and the checks that reject a malformed network. | Network topology |
| `io_csv.py` | It reads the node, link and demand CSV files. | Input data |
| `demand.py` | It holds the time-varying demand of each origin-destination pair. | Origin-destination demand |
| `discretize.py` | It cuts each link into cells and builds the cell graph and its junctions. | Cell discretization (Daganzo, 1994) |
| `routing.py` | It finds one shortest route per pair by free-flow travel time. | Routes |
| `paths.py` | It expands a route into the cells it passes. | Cell path of a route |
| `flow.py` | It holds the sending, receiving and one-to-one flow functions. | Sending and receiving flows (Daganzo, 1994) |
| `node_model.py` | It shares out-link supply among in-links in proportion to capacity. | Node model (Tampère et al., 2011, in the form of Wright et al., 2017) |
| `turning.py` | It computes fixed turning fractions from route demand. | Turning fractions |
| `aggregate_ctm.py` | It runs the aggregate CTM. | Aggregate CTM |
| `proportional_ctm.py` | It runs the CTM with one count per route in each cell. | Proportional CTM |
| `afifo_ctm.py` | It runs the exact engine with an end-of-step merge of arrivals. | A-FIFO-CTM, FIFO level 2 (Carey et al., 2014) |
| `exact/components.py` | It defines traffic components and their route amounts. | Traffic components |
| `exact/release.py` | It releases vehicles from the front of a queue and splits the boundary component. | Front-first release (Bar-Gera and Carey, 2017) |
| `exact/merge.py` | It re-cuts the released parts of several in-cells at their breakpoints. | FIFO merge |
| `exact/diverge.py` | It serves a diverge queue front by front and splits each part by exit. | FIFO diverge with blocking |
| `exact/general.py` | It resolves a node with several in-cells and out-cells in rounds. | General intersection |
| `exact/record.py` | It records every component, split and end during a run. | Solution record |
| `exact/engine.py` | It runs the exact engine step by step and reports events to a recorder. | E-FIFO-CTM |
| `loader.py` | It defines the per-step cell record and the sink that receives it. | Step records |
| `curves.py` | It builds per-route cumulative curves at both ends of each link. | Cumulative curves |
| `chunks.py` | It records ordered slices of a link's flow with a fixed route mix. | Chunks |
| `verify/solution_checks.py` | It holds the seven checks on per-step cell records. | Solution checks |
| `verify/record_checks.py` | It holds the six checks on the solution record. | Record checks |
| `metrics/pair_count.py` | It computes the pair count Q, the tie mass, PVP and VPU. | Pair count |
| `metrics/link_score.py` | It compares route mixes at equal cumulative counts from per-step curves. | Link score, derived from the FIFO definition of Bar-Gera and Carey (2017, Definition 4) |
| `metrics/slice_score.py` | It compares route mixes at equal cumulative counts from chunks. | Slice score |
| `metrics/order_deviation.py` | It computes the pair score D, the share of sampled vehicle pairs whose order inverts on a shared segment. | Pair score D, after Bar-Gera and Carey (2017, Definitions 2 and 3) |
| `scenarios/` | It builds test networks 1 to 3 and reads Sioux Falls, each with its reference values. | Test networks |
| `cli.py`, `__main__.py` | They hold the `list`, `run` and `verify` commands. | Command-line tool |
| `_numerics.py` | It holds float helpers that make results match the reference traces bit for bit. | Float rules |
| `_debug.py` | It holds the switch for debug checks and the logger names. | Debug instrumentation |

The document `docs/architecture.md` describes each module, the data types and the logging in more detail.

## Correctness

The folder `tests/golden` holds stored traces for test networks 1 and 3 and for a 100-step run of test network 2. An earlier implementation of the same model wrote them, and that implementation is not public. The tests compare this package with those traces value for value. Each trace holds the cell graph, the routes, the per-step records and curves of all four variants, and the solution record. The tests compare this package's output with these traces as follows.

| Test file | What it checks |
|---|---|
| `test_golden_ctm.py` | The cell graph, the routes and the aggregate CTM match the traces bit for bit on all three networks. The proportional CTM matches bit for bit on networks 1 and 3 and within 1e-9 on network 2. |
| `test_golden_exact.py` | E-FIFO-CTM and A-FIFO-CTM match every per-step value, curve value and total bit for bit, including the sign of zero, on all three networks. The solution record and the chunk sequences match on networks 1 and 3. |
| `test_metric_pins.py` | The link score, the pair count, PVP and VPU reproduce the working paper's values on networks 1 and 3 and the exact bits of the reference traces. |
| `test_paper_parity.py` | Every number of the working paper that the package can compute is recomputed and compared with the pin of the scenario module and with the text the paper prints. |
| `test_cli.py` | The command-line tool lists the networks, reproduces all pins with `--check`, verifies every network, returns the documented exit codes and runs as `python -m exactfifo`. |
| `test_fetch_sioux_falls.py` | The fetch script parses a few synthetic TNTP lines and derives the three input files offline. It exits with code 1 and one line of text when a download or a write fails, and it leaves no `.part` file behind. |
| `test_sioux_falls_digests.py` | The Sioux Falls loader refuses a file whose SHA-256 digest differs from the pinned one. |
| `test_growth_doc.py` | The growth charts and table in `docs/growth.md` equal fresh runs of the three small networks and the pinned Sioux Falls peak. Without the Sioux Falls data the growth script keeps the Sioux Falls row and chart unchanged. |
| `test_packaging.py` | The source distribution carries the tests, the docs and the scripts. |
| `test_schematic.py` | The arrows of both program schematics equal the import statements of the code. |
| `test_manuscript_examples.py` | The match matrices of Tables 1 and 2 and the merge example of Sections 3.3 and 3.4 of the working paper are recomputed from its equations. |
| `test_exact_units.py` | Release, merge, diverge and the sharing at general intersections give the expected numbers on small cases, and the exact engine equals the aggregate CTM when all routes share one mix. |
| `test_exact_network2.py`, `test_exact_sioux_falls.py` | The number of traffic components over time matches the reference runs on test network 2 and Sioux Falls. |
| `test_exact_trace.py` | The rounds at the general intersection of test network 3 match a worked case, and the fallback never runs. |
| `test_afifo_ctm.py` | The end-of-step merge of A-FIFO-CTM and its gap to E-FIFO-CTM on test network 2 match the reference pins. |
| `test_solution_checks.py`, `test_record_checks.py` | Every check passes on clean runs, and each planted defect fails exactly the check meant to catch it. |
| `test_pair_count.py`, `test_link_score.py`, `test_slice_score.py`, `test_order_deviation.py`, `test_chunks.py` | The metrics agree with hand counts, with exhaustive enumeration of orders and with the paper's examples, and they refuse curves they cannot read. |
| `test_network_core.py`, `test_io_csv.py`, `test_node_model.py`, `test_ctm.py`, `test_sioux_falls.py` | The network, the CSV readers, the routing, the node model and the two CTM variants behave as their docstrings state. |

The suite holds 489 tests, and 17 of them are marked slow because they run Sioux Falls for several hundred steps.

```bash
# Fast tests only (deselects the 17 slow tests)
python -m pytest -q -m "not slow"

# The full suite, including the Sioux Falls runs
python -m pytest -q

# Any run with the debug checks on (they only read values, so results do not change)
EXACTFIFO_DEBUG=1 python -m pytest -q -m "not slow"
```

The Sioux Falls tests need the data from `scripts/fetch_sioux_falls.py`. They are skipped when the data are absent, so run the fetch script before the full suite.

## Related software

The packages below also load traffic onto networks. The list holds only these four and is not complete.

- DTAnx (https://github.com/SaiKiran92/DTAnx) is a Python package with a CTM and a FIFO model that follows Carey et al. (2014). It handles merge and diverge nodes only.
- dyntapy (https://pypi.org/project/dyntapy/) is a Python package built on the link transmission model.
- OTM (https://github.com/ggomes/otm-sim) is a Java simulator with a multi-commodity CTM.
- PLANit (https://github.com/TrafficPLANit/PLANit) is a Java platform that implements the node model of Tampère et al. (2011).

This package differs from them in two ways. It keeps the order of traffic components exactly at merges, at diverges and at general intersections with several entering and exiting links, up to floating-point rounding and the small tolerances listed in `docs/architecture.md`. It also ships checks and metrics that measure FIFO order in a finished run. Other software outside this list may do the same.

## Further documentation

- `docs/architecture.md` describes the modules with a module schematic, the data types with a class diagram, the order of work in a run, the logging and the float rules.
- `docs/exact_fifo.md` explains the exact FIFO calculation with worked numbers.
- `docs/general_intersections.md` explains the rounds at a node with several entering and exiting links.
- `docs/verification.md` describes the seven solution checks and the six record checks. It also maps each condition of the working paper's match matrix to the check that covers it.
- `docs/growth.md` plots how many traffic components each test network holds over time under E-FIFO-CTM and A-FIFO-CTM.
- `docs/metrics.md` defines the pair count, PVP, VPU, the coverage, the link score and the slice score.
- `docs/reproducing_the_paper.md` maps each number of the working paper to a command and a test.

## Citing

Please cite this package with the metadata in `CITATION.cff`. GitHub builds its "Cite this repository" entry from that file.

## License

The code is released under the MIT License, which is in `LICENSE`. The Sioux Falls data are not covered by this license. They come from the Transportation Networks for Research repository, and its terms limit their use to academic research.

## References

- Bar-Gera, H., Carey, M., 2017. Representation requirements for perfect first-in-first-out verification in continuous flow dynamic models. Transportation Research Part B 100, 284-301. https://doi.org/10.1016/j.trb.2017.02.002
- Carey, M., Bar-Gera, H., Watling, D., Balijepalli, C., 2014. Implementing first-in-first-out in the cell transmission model for networks. Transportation Research Part B 65, 105-118. https://doi.org/10.1016/j.trb.2014.04.001
- Daganzo, C.F., 1994. The cell transmission model: a dynamic representation of highway traffic consistent with the hydrodynamic theory. Transportation Research Part B 28 (4), 269-287. https://doi.org/10.1016/0191-2615(94)90002-7
- Daganzo, C.F., 1995. The cell transmission model, part II: network traffic. Transportation Research Part B 29 (2), 79-93. https://doi.org/10.1016/0191-2615(94)00022-R
- LeBlanc, L.J., Morlok, E.K., Pierskalla, W.P., 1975. An efficient approach to solving the road network equilibrium traffic assignment problem. Transportation Research 9 (5), 309-318. https://doi.org/10.1016/0041-1647(75)90030-1
- Peque, G., Bar-Gera, H. Working paper in preparation.
- Tampère, C.M.J., Corthout, R., Cattrysse, D., Immers, L.H., 2011. A generic class of first order node models for dynamic macroscopic simulation of traffic flows. Transportation Research Part B 45 (1), 289-309. https://doi.org/10.1016/j.trb.2010.06.004
- Transportation Networks for Research Core Team, n.d. Transportation Networks for Research. https://github.com/bstabler/TransportationNetworks
- Wright, M.A., Gomes, G., Horowitz, R., Kurzhanskiy, A.A., 2017. On node models for high-dimensional road networks. Transportation Research Part B 105, 212-234. https://doi.org/10.1016/j.trb.2017.09.001
