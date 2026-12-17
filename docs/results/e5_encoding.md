
# E5: encoding study without physics (grids 5, 7, 9, 11)

Source: `results/a3/grid_study/grid_<N>.json` (each verified against the sha256 recorded in `A3_GRID_DECISIONS.json`; 02). Amendment 3 section 3 E5 lists the measures; the study is descriptive (no tests are registered for E5). 10,000 [P:REG/E5/design/n] random genomes per arm and grid; 2000 [P:REG/E5/design/parents] valid parents for mutation; 50 [P:REG/E5/design/walks] random walks of 1000 [P:REG/E5/design/walk_steps] steps. At 5x5 the deployed (calibrated) mutation settings are measured; at N > 5 the grid-study calibration's settings where it passed, else the measurement is diagnostic only (status column).

| grid | arm | validity (random) | distinct valid bodies | fail: disconnected / no actuator / too few | mutation: mean cells changed | median | neutral share | walk: distinct valid bodies (mean of 50) | genome bits (mean) | settings status | ID |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 5x5 | direct | 0.0231 | 231 | 9768/35/4 | 2.50 | 2.00 | 0.0805 | 25.44 | 58.05 | DEPLOYED_5x5 | E5/g5/direct |
| 5x5 | direct_v | 0.0219 | 219 | 9781/47/5 | 2.49 | 2.00 | 0.0685 | 843.3 | 58.05 | DEPLOYED_5x5 | E5/g5/direct_v |
| 5x5 | nca | 0.673 | 6681 | 3048/363/108 | 10.1 | 10.0 | 0.0585 | 635.1 | 16032.0 | DEPLOYED_5x5 | E5/g5/nca |
| 5x5 | rule_based | 0.5813 | 2528 | 875/4052/776 | 2.87 | 0 | 0.756 | 52.14 | 48.28 | DEPLOYED_5x5 | E5/g5/rule_based |
| 7x7 | direct | 0.0006 | 6 | 9994/0/0 | 2.52 | 2.00 | 0.0755 | 2.640 | 113.8 | CALIBRATED | E5/g7/direct |
| 7x7 | direct_v | 0.0008 | 8 | 9992/0/0 | 2.57 | 2.00 | 0.0705 | 844.0 | 113.8 | CALIBRATED | E5/g7/direct_v |
| 7x7 | nca | 0.6291 | 6239 | 3543/293/67 | 2.55 | 0 | 0.864 | 78.64 | 16032.0 | CALIBRATED | E5/g7/nca |
| 7x7 | rule_based | 0.5635 | 2404 | 958/4181/773 | 2.25 | 0 | 0.894 | 24.96 | 48.17 | CALIBRATED | E5/g7/rule_based |
| 9x9 | direct | 0.0001 | 1 | 9999/0/0 | 2.55 | 2.00 | 0.082 | 2.080 | 188.1 | CALIBRATED | E5/g9/direct |
| 9x9 | direct_v | 0 | 0 | 10,000/0/0 | 2.55 | 2.00 | 0.0775 | 842.9 | 188.1 | CALIBRATED | E5/g9/direct_v |
| 9x9 | nca | 0.6019 | 5975 | 3824/250/48 | 39.7 | 43.0 | 0.0245 | 640.5 | 16032.0 | UNCALIBRATED_DIAGNOSTIC_ONLY | E5/g9/nca |
| 9x9 | rule_based | 0.5763 | 2476 | 980/4018/722 | 2.73 | 0 | 0.928 | 18.30 | 48.09 | CALIBRATED | E5/g9/rule_based |
| 11x11 | direct | 0 | 0 | 10,000/0/0 | 8.00 | 8.00 | 0 | 1.040 | 281.0 | UNCALIBRATED_DIAGNOSTIC_ONLY | E5/g11/direct |
| 11x11 | direct_v | 0 | 0 | 10,000/0/0 | NOT AVAILABLE | NOT AVAILABLE | NOT AVAILABLE | NOT AVAILABLE | 281.0 | UNCALIBRATED_DIAGNOSTIC_ONLY | E5/g11/direct_v |
| 11x11 | nca | 0.5733 | 5695 | 4128/240/62 | 2.63 | 0 | 0.889 | 52.50 | 16032.0 | CALIBRATED | E5/g11/nca |
| 11x11 | rule_based | 0.5603 | 2398 | 1083/4146/761 | 12.6 | 0 | 0.767 | 48.40 | 48.40 | UNCALIBRATED_DIAGNOSTIC_ONLY | E5/g11/rule_based |

Cells: `<ID>/<column key>` (keys in `tables/e5_by_grid_arm.csv`). Failure counts overlap (one body can fail several ways).

## direct_v generation-0 draw cost

| grid | draws | valid collected (target 15) | draws per valid | right-censored | gen-0 sampler decided | accepted-child displacement mean / neutral share | ID |
|---|---|---|---|---|---|---|---|
| 5x5 | 740 | 15 | 49.33 | no | rejection | 1.84 / 0.157 | E5/g5/direct_v |
| 7x7 | 20,550 | 15 | 1370.0 | no | rejection | 1.81 / 0.172 | E5/g7/direct_v |
| 9x9 | 1,617,292 | 15 | 1.078e+05 | no | rejection | 1.85 / 0.158 | E5/g9/direct_v |
| 11x11 | 10,000,000 | 0 | NOT AVAILABLE | yes | evogym | NOT AVAILABLE / NOT AVAILABLE | E5/g11/direct_v |

A censored run stopped at the 10,000,000 [P:REG/E5/design/max_consecutive_rejections]-draw cap with fewer than 15 [P:REG/E5/design/gen0_valid_target] valid genomes; its draws-per-valid is a lower bound, which is why 11x11 falls back to EvoGym's sampler (disclosed in the record).

## Grid-level status

| grid | shared T (dev_steps) | record status |
|---|---|---|
| 5x5 | 100 | PASS |
| 7x7 | 320 | PASS |
| 9x9 | 380 | CALIBRATION_FAILED |
| 11x11 | 340 | CALIBRATION_FAILED |

`CALIBRATION_FAILED` (9x9, 11x11): at least one arm could not reach the 2.5 +/- 0.5 changed-cells target, so those grids have no registered mutation settings for every arm; E4 (7x7 physics) was withdrawn (Amendment 3.2 e) because NCA at 7x7 leaves most children unchanged at its calibrated sigma (see the 7x7 nca neutral share).

Figure: `figures/fig10_e5_encoding_vs_grid.png|pdf` — validity, distinct valid bodies, mutation neutral share and direct_v draws per valid genome (log scale; open triangle = censored lower bound) vs grid size. Hollow markers in the neutral-share panel are grids where that arm's calibration did not pass, so its mutation was measured at uncalibrated settings (diagnostic only); the nca zigzag reflects which sigma was measured, not a trend.
