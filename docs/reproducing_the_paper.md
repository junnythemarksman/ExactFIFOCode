# Reproducing the numbers of the working paper

This page maps each number of the working paper by Peque and Bar-Gera to the command that prints it and to the test that asserts it.
The tests live in `tests/test_paper_parity.py`, and every test there is named after the paper item it reproduces.

## Running the commands and the tests

Install the package with `pip install -e .[test]` from the repository root, or put `src` on `PYTHONPATH`.
Each command below prints a table of metrics.
With `--check` it also compares every pinned metric with its reference value and exits with code 1 when one differs.

```
python -m exactfifo list
python -m exactfifo run test-network-1 --check
python -m exactfifo run test-network-2 --check
python -m exactfifo run test-network-3 --check
python -m exactfifo run sioux-falls --check
python -m exactfifo verify test-network-1
python -m pytest tests/test_paper_parity.py
```

The Sioux Falls input files are not shipped with the package.
Run `python scripts/fetch_sioux_falls.py` once to download and derive them.
The script writes into the source tree, so this step needs a clone of the repository installed with `pip install -e .`.
Until then the Sioux Falls commands exit with code 2 and the Sioux Falls tests are skipped.
The Sioux Falls run takes about two minutes, so its tests are marked `slow`, and `-m "not slow"` leaves them out.

## Reading the printed values

The paper numbers time steps from 1, while the engine counts them from 0.
A metric whose name ends in `_step` is an engine step, so the paper's time step is that value plus one.
For example, `first_open_exit_step 43` is time step 44 of the paper.

The metrics `pvp` and `vpu` are fractions, and the paper prints them in percent.
The metric `coverage` is the share of pairs whose order the counts settle.
The paper's coverage is VPU minus PVP, which equals one minus the printed `coverage`.
The paper gives these three values in percent.

The run command also prints `pair_score_d`, the pair score D of `docs/metrics.md`, for every variant except the aggregate CTM.
The paper does not print it, so no table below lists it, but `--check` compares it with its pin.

Each test checks a value twice where a pin exists.
It compares the computed value with the pin in the scenario module under the reference tolerance.
It then rounds the computed value to the precision the paper prints and compares the text.

## Test network 1

All values in this table come from `python -m exactfifo run test-network-1 --check`.

| Paper number | Item | Printed metric | Test |
|---|---|---|---|
| 19, 2, 200, 80 | Cells, routes, time steps, vehicles | facts line | `test_tn1_19_cells_2_routes_80_vehicles_200_steps` |
| 0.1525 | Link score, proportional, link 3 | `proportional link3_link_score` | `test_tn1_link_score_proportional_0_1525` |
| 0.0178 | Link score, E-FIFO-CTM and A-FIFO-CTM, link 3 | `exact` and `afifo link3_link_score` | `test_tn1_link_score_e_fifo_and_a_fifo_0_0178` |
| 452.85 | Q, proportional | `proportional pair_count_q` | `test_tn1_q_proportional_452_85` |
| 0 | Q, E-FIFO-CTM and A-FIFO-CTM | `exact` and `afifo pair_count_q` | `test_tn1_q_e_fifo_and_a_fifo_0` |
| 522.60 | Upper value, proportional | `proportional upper_bound` | `test_tn1_upper_value_proportional_522_60` |
| 41.5 | Upper value, E-FIFO-CTM and A-FIFO-CTM | `exact` and `afifo upper_bound` | `test_tn1_upper_value_e_fifo_and_a_fifo_41_5` |
| 28.30, 32.66, 4.36 | PVP, VPU and coverage in percent, proportional | `proportional pvp`, `vpu`, `coverage` | `test_tn1_proportional_pvp_28_30_vpu_32_66_coverage_4_36_percent` |
| 2.59 | VPU and coverage in percent, E-FIFO-CTM and A-FIFO-CTM | `exact` and `afifo vpu`, `coverage` | `test_tn1_e_fifo_and_a_fifo_pvp_0_vpu_and_coverage_2_59_percent` |
| 0.5 | Spacing of the counts at which the link score is read | none | `test_link_score_spacing_0_5` |

## Test network 2

The populations come from `python -m exactfifo run test-network-2 --check`.
The other values in this table are not printed by a command, and only the named test reproduces them.

| Paper number | Item | Printed metric | Test |
|---|---|---|---|
| 54, 18 | Cells, and the paper's 18 links, each modeled as three one-cell links | facts line (cells) | `test_tn2_54_cells_in_18_links_of_3_cells` |
| 4, 9, 10 | Routes and their origin nodes | facts line (routes) | `test_tn2_four_routes_from_origin_nodes_9_and_10` |
| 7, 9, 30 | Demand in time steps 1 to 7, sustained from time step 9 at 30 vehicles per step | none | `test_tn2_demand_steps_1_to_7_then_sustained_from_step_9` |
| 25, 75, 5 | Cell capacity, maximum occupancy, bottleneck capacity | none | `test_tn2_cell_capacity_25_maximum_occupancy_75_bottleneck_5` |
| 5/30, 25/30 | Capacity shares at a merge fed by a bottleneck | none | `test_tn2_merge_shares_5_30_and_25_30` |
| 400, 980, 2,962, 6,247, 80, 201 | Time steps, and components after 80, 201 and 400 time steps | `exact population_step_79`, `_200`, `_399` | `test_tn2_400_steps_and_components_980_2962_6247_after_80_201_400_steps` |
| 645, 635, 18 | Bounded ring plateau at 18 vehicles per step | `exact bounded_irrational_population_step_200`, `_399` | `test_tn2_bounded_ring_plateau_645_and_635_at_18_vehicles_per_step` |
| 70, 17, 33 | Cell 4003 holds 70 vehicles from time step 17 to 33 | none | `test_tn2_cell_4003_holds_70_from_time_step_17_to_33` |
| 25/6 | Outflow of the bottleneck cells 307 and 701 | none | `test_tn2_bottleneck_outflow_25_6` |
| 306, 700 | Cells that hold 75 minus 25/6 vehicles | none | `test_tn2_cells_306_and_700_hold_75_minus_25_6_from_time_step_151` |
| 4.12, 18, 201 | Largest A-FIFO-CTM difference, its time step and its cell | none | `test_tn2_largest_a_fifo_difference_4_12_at_time_step_18_on_cell_201` |
| 20, 100 | Time step at which the difference reaches cell 300, over 100 time steps | none | `test_tn2_difference_reaches_cell_300_at_time_step_20_over_100_steps` |
| 105.4, 26.2 | Variation of the exits of cell 300, E-FIFO-CTM and A-FIFO-CTM | none | `test_tn2_cell_300_exit_variation_105_4_and_26_2` |
| 17 | Largest difference at cell 300 in percent of the E-FIFO-CTM peak | none | `test_tn2_largest_difference_is_17_percent_of_the_e_fifo_peak_at_cell_300` |

## Test network 3

All printed values in this table come from `python -m exactfifo run test-network-3 --check`.

| Paper number | Item | Printed metric | Test |
|---|---|---|---|
| 14, 3, 300, 120 | Cells, routes, time steps, vehicles | facts line | `test_tn3_14_cells_3_routes_120_vehicles_300_steps` |
| 0.3831 | Slice score on in-link 1, proportional | `proportional link1_slice_score` | `test_tn3_slice_score_on_in_link_1_proportional_0_3831` |
| 9 | Bound 10 to the minus 9 on the E-FIFO-CTM slice score | `exact link1_slice_score` | `test_tn3_slice_score_on_in_link_1_e_fifo_below_10_to_the_minus_9` |
| 44, 10 | First open-exit departure, E-FIFO-CTM and proportional | `first_open_exit_step` (43 and 9) | `test_tn3_first_open_exit_time_steps_44_and_10` |
| 34, 17 | Delay in time steps and in minutes | `first_open_exit_step` | `test_tn3_delay_of_34_time_steps_or_17_minutes` |
| 15, 8, 6 | Offer, component behind the front vehicle, open-exit vehicles in one round | none | `test_tn3_worked_round_offer_15_front_1_next_8_open_exit_6` |

## Test network 4 (Sioux Falls)

All printed values in this table come from `python -m exactfifo run sioux-falls --check`.

| Paper number | Item | Printed metric | Test |
|---|---|---|---|
| 24, 76, 60, 300 | Zones, links, loading time steps, time steps of the run | `deviation_steps` | `test_tn4_24_zones_76_links_60_loading_time_steps_300_steps` |
| 676, 528, 36,060 | Cells, routes, vehicles | facts line | `test_tn4_676_cells_528_routes_36060_vehicles` |
| 10,547.8, 9.67, 0 | Q, proportional, A-FIFO-CTM and E-FIFO-CTM | `pair_count_q` | `test_tn4_q_proportional_10547_8_a_fifo_9_67_e_fifo_0` |
| 391,826.8, 386,601.0, 396,705.5 | Upper values, proportional, A-FIFO-CTM and E-FIFO-CTM | `upper_bound` | `test_tn4_upper_values_391826_8_386601_0_396705_5` |
| 0.037, 1.391, 1.354 | PVP, VPU and coverage in percent, proportional | `proportional pvp`, `vpu`, `coverage` | `test_tn4_proportional_pvp_0_037_vpu_1_391_coverage_1_354_percent` |
| 0.00003, 1.373 | PVP, and VPU and coverage in percent, A-FIFO-CTM | `afifo pvp`, `vpu`, `coverage` | `test_tn4_a_fifo_pvp_0_00003_vpu_and_coverage_1_373_percent` |
| 1.409 | VPU and coverage in percent, E-FIFO-CTM | `exact vpu`, `coverage` | `test_tn4_e_fifo_pvp_0_vpu_and_coverage_1_409_percent` |
| 122 | Time step by which the network is empty | `exact drained_by_step` (121) | `test_tn4_empty_by_time_step_122` |
| 148 | Rounds in which road in-cells share a full out-cell | none | `test_tn4_148_rounds_in_which_road_in_cells_share_a_full_out_cell` |

The same command prints further pinned values that the paper does not report.
These are the peak number of components, the growth attributed to release boundaries and to junctions, and the largest link score of each variant.
The test `test_tn4_reference_pins_growth_and_link_scores` asserts them.

## Worked examples and settings

No command prints these values.
Each test builds the example by hand or calls the function the paper describes.

| Paper number | Item | Test |
|---|---|---|
| 1.2, 0.24, 0.64, 0.40 | Fractional example of Section 2.2 | `test_section_2_2_fractional_example_q_1_2_pvp_0_24_vpu_0_64_gamma_0_40` |
| 1, 2, 5/6, 1/6, 2/6 | Worked case with whole vehicles | `test_worked_case_q_1_upper_2_coverage_5_6_pvp_1_6_vpu_2_6` |
| Table 1 | A-FIFO match matrix | `test_table_1_a_fifo_match_matrix` |
| 0.25, 0.75 | E-FIFO match fractions of Table 2 | `test_table_2_e_fifo_match_fractions_0_25_and_0_75` |
| 12, 24, 0.3, 0.4, 0.7 | Merge example of Section 3.3 | `test_section_3_3_merge_example_12_and_24_with_fractions_0_3_0_4_0_7` |
| 0.3, 0.7 | Continuation of Section 3.4 | `test_section_3_4_continuation_matrices` |
| 20, 9 | Uniform demand over 20 time steps, agreement within 10 to the minus 9 | `test_section_3_uniform_gate_20_steps_within_10_to_the_minus_9` |
| 3/5, 1/3, 2/3 | Worked time step of Section 4.4 | `test_section_4_4_worked_time_step_3_5_1_3_2_3` |
| 12 | Pruning floor of 10 to the minus 12 | `test_pruning_floor_10_to_the_minus_12` |
| 30 | Length of a time step in seconds | `test_time_step_of_30_seconds` |

## Numbers that are not reproduced

Equation numbers, section numbers and the step labels of Figure 1 are not computed values, so no test covers them.
The same holds for the name of the IEEE 754 standard and for the numbering of the test networks.
