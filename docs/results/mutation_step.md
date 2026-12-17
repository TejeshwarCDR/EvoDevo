# Mutation step size (threat to validity)

**DEVIATION [P:MUT/classification]** · EXPLORATORY comparison at the deployed settings

The 5×5 calibration measured the mean Hamming distance in decoded voxel states. It drew valid random parents, mutated each once and counted every decoded child, including structurally invalid children and unchanged children. The parameter sweep used 2000 [P:MUT/registered/n_samples] parents per point and 10 [P:MUT/registered/grid_points] points per arm with seed 0 [P:MUT/registered/seed]. Interpolation targeted 2.500 [P:MUT/registered/target] changed cells. An independent verification sample with seed 10,000 [P:MUT/registered/verify_seed] required the mean to be within ±0.5 [P:MUT/registered/tolerance] cells.

| Arm | Calibrated parameter | Calibration mean | E5 mean | E5 median | E5 unchanged | E5 against calibration target |
|---|---|---|---|---|---|---|
| direct | `mutation_rate` 0.15354 [P:MUT/direct/parameter_value] | 2.5030 [P:MUT/direct/calibration_mean] | 2.5025 [P:MUT/direct/e5_mean] | 2.000 [P:MUT/direct/e5_median] | 8.050% [P:MUT/direct/e5_unchanged_percent] | CONSISTENT-UNDER-REGISTERED-METRIC [P:MUT/direct/classification] |
| nca | `mutation_sigma` 0.030454 [P:MUT/nca/parameter_value] | 2.6885 [P:MUT/nca/calibration_mean] | 10.149 [P:MUT/nca/e5_mean] | 10.00 [P:MUT/nca/e5_median] | 5.850% [P:MUT/nca/e5_unchanged_percent] | DEVIATION [P:MUT/nca/classification] |
| rule_based | `mutation_rate` 0.077853 [P:MUT/rule_based/parameter_value] | 2.6330 [P:MUT/rule_based/calibration_mean] | 2.8725 [P:MUT/rule_based/e5_mean] | 0 [P:MUT/rule_based/e5_median] | 75.65% [P:MUT/rule_based/e5_unchanged_percent] | CONSISTENT-UNDER-REGISTERED-METRIC [P:MUT/rule_based/classification] |

E5 used the exact calibrated parameter for each arm. The E5 comparison recomputes the mean, median and unchanged share from the raw distances. E5 measured fresh valid random parents (2000 [P:MUT/nca/e5_parents] for NCA) with independent parent and mutation streams. The metric and child inclusion match calibration. Calibration used 20 [P:MUT/registered/dev_steps] development steps and fixed-time NCA readout. E5 used 100 [P:E5/g5/dev_steps] steps and the deployed NCA readout `mode_of_window [P:MUT/e5_nca_readout]`. These differences prevent attributing the NCA gap to either the horizon or readout alone. The E5 mean exceeds the registered tolerance under the same metric, so the study cannot assume equal mutation displacement across arms.

Evidence: [decision log](../decisions.md), [5×5 design](../final_decisions.md#d3-grid-size-run-55-and-report-the-capacity-analysis-regardless-), [A2 registration](../campaign_prep/ext/A2_DECISIONS.json), [recorded calibration](../../results/mutation/MUTATION_CALIBRATION.md), [E5 encoding study](e5_encoding.md). The separate readout-cascade report used an earlier target and parameter setting. The benchmark decision points to the joint calibration artifact in the table above.
