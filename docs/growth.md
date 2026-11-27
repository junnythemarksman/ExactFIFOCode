# How the number of traffic components grows

A traffic component is a slice of vehicles in one cell whose share of each route stays fixed. Each cell holds its components as a queue in FIFO order. The two FIFO variants differ in how many components they keep, and this page shows that difference on the four test networks.

E-FIFO-CTM keeps the order of every vehicle. It cuts a component in two whenever only part of it leaves a cell in a time step. It also cuts components where routes merge, diverge or cross. The count therefore grows while traffic keeps arriving. It falls when components leave the network or are removed because their size fell below the floor of 1e-12 vehicles.

A-FIFO-CTM runs the same engine. At the end of each time step it then joins the components that arrived in a cell during that step into one component. That join keeps the route totals but gives up the order inside the step. The count per cell therefore stays bounded.

The charts below plot the number of components in the whole network at the end of each time step. The upper line, drawn in orange, is E-FIFO-CTM, and the lower line, drawn in blue, is A-FIFO-CTM. `scripts/growth_charts.py` checks that the A-FIFO-CTM count never exceeds the E-FIFO-CTM count, so the upper line is always E-FIFO-CTM. Each chart shows every fifth or tenth time step on a numeric axis. It stops shortly after the network is empty, while the table covers the whole run and gives the exact peaks. Time steps are counted from 1, as in the working paper.

GitHub draws these charts with the `xychart-beta` diagram of mermaid. A viewer that does not render mermaid shows the chart source, whose two `line` rows hold the plotted values in the same order.

## What the charts show

On test network 2 the demand never stops, and four routes share the loop. E-FIFO-CTM holds 980 components at time step 80, 2,962 at time step 201 and 6,247 at time step 400, and the count keeps rising. A-FIFO-CTM never holds more than 258. This contrast is the growth that the working paper discusses for this network.

On test networks 1 and 3 the demand stops, and the network empties. Both variants then return to zero components, and their counts stay close on these networks. On test network 3 the two counts differ only at time steps 44 to 48, when the held front starts to leave. They are equal at every plotted step, so the two lines coincide.

On Sioux Falls the demand lasts 60 time steps. E-FIFO-CTM peaks at 34,259 components at time step 60 and then falls as the network drains. A-FIFO-CTM peaks at 803 components at the same time step.

## Charts and peaks

<!-- growth charts: begin (written by scripts/growth_charts.py) -->

| Network | Time steps | E-FIFO-CTM peak (time step) | E-FIFO-CTM at the last step | A-FIFO-CTM peak (time step) | A-FIFO-CTM at the last step |
|---|---|---|---|---|---|
| Test network 1 | 200 | 43 (41) | 0 | 38 (40) | 0 |
| Test network 2 | 400 | 6,247 (400) | 6,247 | 258 (396) | 258 |
| Test network 3 | 300 | 36 (39) | 0 | 36 (39) | 0 |
| Sioux Falls | 500 | 34,259 (60) | 0 | 803 (60) | 0 |

### Test network 1

```mermaid
%%{init: {"themeVariables": {"xyChart": {"plotColorPalette": "#c2410c, #1d4ed8"}}}}%%
xychart-beta
    title "Test network 1, traffic components at the end of each time step"
    x-axis "Time step" 5 --> 90
    y-axis "Traffic components"
    line [6, 16, 22, 25, 28, 32, 35, 41, 42, 41, 25, 20, 15, 9, 6, 1, 0, 0]
    line [6, 14, 17, 21, 24, 28, 32, 38, 37, 33, 24, 19, 14, 9, 6, 1, 0, 0]
```

🟧 The orange line is E-FIFO-CTM, which keeps the order of every vehicle. 🟦 The blue line is A-FIFO-CTM, which joins the components that arrive in a cell during one time step. Each point is the number of traffic components in the whole network at the end of that time step, plotted every 5 time steps.

### Test network 2

```mermaid
%%{init: {"themeVariables": {"xyChart": {"plotColorPalette": "#c2410c, #1d4ed8"}}}}%%
xychart-beta
    title "Test network 2, traffic components at the end of each time step"
    x-axis "Time step" 10 --> 400
    y-axis "Traffic components"
    line [54, 142, 294, 375, 476, 652, 801, 980, 1152, 1347, 1473, 1700, 1880, 1992, 2106, 2298, 2474, 2643, 2755, 2920, 3104, 3288, 3396, 3614, 3802, 3899, 4069, 4281, 4320, 4531, 4747, 4841, 4995, 5265, 5306, 5549, 5697, 5758, 5992, 6247]
    line [24, 78, 114, 124, 130, 134, 140, 142, 145, 148, 154, 166, 167, 172, 176, 178, 181, 186, 188, 192, 196, 198, 202, 206, 208, 212, 216, 218, 222, 226, 228, 232, 236, 238, 242, 246, 248, 252, 256, 258]
```

🟧 The orange line is E-FIFO-CTM, which keeps the order of every vehicle. 🟦 The blue line is A-FIFO-CTM, which joins the components that arrive in a cell during one time step. Each point is the number of traffic components in the whole network at the end of that time step, plotted every 10 time steps.

### Test network 3

```mermaid
%%{init: {"themeVariables": {"xyChart": {"plotColorPalette": "#c2410c, #1d4ed8"}}}}%%
xychart-beta
    title "Test network 3, traffic components at the end of each time step"
    x-axis "Time step" 10 --> 60
    y-axis "Traffic components"
    line [21, 21, 29, 36, 0, 0]
    line [21, 21, 29, 36, 0, 0]
```

🟧 The orange line is E-FIFO-CTM, which keeps the order of every vehicle. 🟦 The blue line is A-FIFO-CTM, which joins the components that arrive in a cell during one time step. Each point is the number of traffic components in the whole network at the end of that time step, plotted every 10 time steps. The two lines are equal at every plotted step, so they are drawn as one line.

### Sioux Falls

```mermaid
%%{init: {"themeVariables": {"xyChart": {"plotColorPalette": "#c2410c, #1d4ed8"}}}}%%
xychart-beta
    title "Sioux Falls, traffic components at the end of each time step"
    x-axis "Time step" 10 --> 140
    y-axis "Traffic components"
    line [5520, 12322, 19929, 26570, 30938, 34259, 29140, 18746, 7262, 981, 140, 12, 0, 0]
    line [579, 650, 668, 687, 729, 803, 638, 527, 377, 115, 23, 2, 0, 0]
```

🟧 The orange line is E-FIFO-CTM, which keeps the order of every vehicle. 🟦 The blue line is A-FIFO-CTM, which joins the components that arrive in a cell during one time step. Each point is the number of traffic components in the whole network at the end of that time step, plotted every 10 time steps.

<!-- growth charts: end -->

## How to reproduce the charts

```bash
# Rewrite the charts and the table from fresh runs (Sioux Falls only when its data are present)
python scripts/growth_charts.py

# Check that this page matches the runs of the three small networks
python -m pytest -q tests/test_growth_doc.py
```

The values for test network 2 and Sioux Falls are also pinned in `src/exactfifo/scenarios/network_2.py` and `src/exactfifo/scenarios/sioux_falls.py`. `tests/test_growth_doc.py` checks the page against those pins as well.
