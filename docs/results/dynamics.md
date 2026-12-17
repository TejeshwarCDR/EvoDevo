
# Search dynamics and mechanism

Labels: **registered secondary** = listed in the 2026-09-27 plan / PREREGISTRATION_EXT 7.3 (validity by generation, evaluations to 90% of the arm's final median); **Amendment 3 endpoint** = registered for E2 and computed here for its E1 comparators; everything else is **EXPLORATORY** (Amendment 3 section 3 E5 lists matched-valid and matched-distinct curves and parent-child correlation as exploratory follow-ups; Amendment 3.3 c: analysis only).

## Validity, distinct bodies and repeats (per arm, median over 10 runs)

| task | arm | validity gen 0 (prior) | validity in run | valid evaluations | distinct valid bodies | repeat rate | PPO trainings | ID |
|---|---|---|---|---|---|---|---|---|
| Walker-v0 | direct | 0 | 0.237 | 71.00 | 60.50 | 0.14 | 71.00 | E1/Walker-v0/dyn/direct |
| Walker-v0 | nca | 0.7 | 0.887 | 266.0 | 218.0 | 0.166 | 266.0 | E1/Walker-v0/dyn/nca |
| Walker-v0 | rule_based | 0.533 | 0.905 | 271.5 | 40.00 | 0.854 | 271.5 | E1/Walker-v0/dyn/rule_based |
| UpStepper-v0 | direct | 0 | 0.24 | 72.00 | 62.50 | 0.139 | 144.0 | E1/UpStepper-v0/dyn/direct |
| UpStepper-v0 | nca | 0.7 | 0.87 | 261.0 | 221.5 | 0.128 | 522.0 | E1/UpStepper-v0/dyn/nca |
| UpStepper-v0 | rule_based | 0.533 | 0.913 | 274.0 | 47.00 | 0.824 | 548.0 | E1/UpStepper-v0/dyn/rule_based |
| ObstacleTraverser-v1 | direct | 0 | 0.262 | 78.50 | 66.00 | 0.141 | 78.50 | E1/ObstacleTraverser-v1/dyn/direct |
| ObstacleTraverser-v1 | nca | 0.7 | 0.912 | 273.5 | 241.5 | 0.104 | 273.5 | E1/ObstacleTraverser-v1/dyn/nca |
| ObstacleTraverser-v1 | rule_based | 0.533 | 0.928 | 278.5 | 43.50 | 0.84 | 278.5 | E1/ObstacleTraverser-v1/dyn/rule_based |

Cells: `<ID>/<metric>/median` (registered secondary for validity; others EXPLORATORY). Repeats return identical fitness (0 [P:AUD/repeat_evaluations_with_different_fitness] of 10,692 [P:AUD/repeat_evaluations] differ), so the distinct-body count is the number of genuinely different trainings. Validity by generation: `tables/e1_validity_by_generation.csv`, figure fig05.

## Evaluations to the registered thresholds

| task | arm | evaluations to 90% of arm's final median: median [IQR] over runs that reached it | runs reaching | runs not reaching | ID |
|---|---|---|---|---|---|
| Walker-v0 | direct | 189.5 [128.2, 213.2] | 6 | 4 | E1/Walker-v0/dyn/direct/evals_to_90pct_arm_median |
| Walker-v0 | nca | 18.00 [6.000, 41.25] | 10 | 0 | E1/Walker-v0/dyn/nca/evals_to_90pct_arm_median |
| Walker-v0 | rule_based | 6.000 [5.000, 8.750] | 10 | 0 | E1/Walker-v0/dyn/rule_based/evals_to_90pct_arm_median |
| UpStepper-v0 | direct | 208.0 [197.0, 285.0] | 5 | 5 | E1/UpStepper-v0/dyn/direct/evals_to_90pct_arm_median |
| UpStepper-v0 | nca | 142.0 [97.00, 170.0] | 9 | 1 | E1/UpStepper-v0/dyn/nca/evals_to_90pct_arm_median |
| UpStepper-v0 | rule_based | 191.5 [114.0, 239.0] | 6 | 4 | E1/UpStepper-v0/dyn/rule_based/evals_to_90pct_arm_median |
| ObstacleTraverser-v1 | direct | 173.0 [128.8, 179.0] | 6 | 4 | E1/ObstacleTraverser-v1/dyn/direct/evals_to_90pct_arm_median |
| ObstacleTraverser-v1 | nca | 74.00 [38.50, 194.2] | 8 | 2 | E1/ObstacleTraverser-v1/dyn/nca/evals_to_90pct_arm_median |
| ObstacleTraverser-v1 | rule_based | 15.00 [13.00, 105.0] | 9 | 1 | E1/ObstacleTraverser-v1/dyn/rule_based/evals_to_90pct_arm_median |

Registered secondary endpoint (milestone definition). The threshold differs per arm (90% of *that arm's* median), so it measures speed relative to the arm's own end point, not a common target.

### Walker-v0: E1 full-run threshold and best at evaluation 200

| arm | evals to 10.0, total: median [IQR] of runs reaching | runs reaching (of 10, within 300) | evals to 10.0, valid | best at evaluation 200 | ID |
|---|---|---|---|---|---|
| direct | 177.0 [112.0, 202.0] | 5 | 8.000 [8.000, 15.00] | 7.659 [-5.982, 10.15] | E1/Walker-v0/dyn/direct |
| nca | 18.00 [6.000, 41.25] | 10 | 11.00 [3.250, 28.25] | 10.58 [10.57, 10.58] | E1/Walker-v0/dyn/nca |
| rule_based | 6.000 [5.000, 8.750] | 10 | 3.000 [2.000, 4.000] | 10.57 [10.57, 10.57] | E1/Walker-v0/dyn/rule_based |

Definition as Amendment 3.1 section 1: `evals_spent` of the first valid evaluation with fitness >= 10.0. For seeds 0-4, Amendment 3.1's quoted table (parsed from AMENDMENT_3_1.md) is reproduced exactly: yes [P:DOC/A3.1/walker_evals_to_10_table_reproduced] (per-run IDs `E1/Walker-v0/dyn/<arm>/s<seed>/evals_to_10_total`). The threshold summaries describe E1 over its full run. P3′ compares both counters within the first 200 evaluations and ties unreached runs at the worst rank, per A3.3a. See [hypotheses.md](hypotheses.md) for E2 status.

## Fitness vs number of distinct valid trainings (EXPLORATORY)

| task | Spearman, all 30 runs | within direct | within nca | within rule_based |
|---|---|---|---|---|
| Walker-v0 | 0.295 | 0.709 | -0.139 | -0.0365 |
| UpStepper-v0 | 0.675 | 0.952 | -0.552 | -0.0671 |
| ObstacleTraverser-v1 | 0.541 | 0.806 | -0.0973 | 0.225 |

Cell IDs `E1/<task>/distinct_vs_best/[<arm>/]spearman`. The pooled correlation mixes arms, so it partly restates the arm difference; the within-arm values are the cleaner check. Figure fig06.

## Parent-child fitness correlation (EXPLORATORY)

| task | arm | valid parent-child pairs | Spearman pooled | median per-run Spearman | ID |
|---|---|---|---|---|---|
| Walker-v0 | direct | 569 | 0.608 | 0.498 | E1/Walker-v0/parent_child/direct |
| Walker-v0 | nca | 2468 | 0.478 | 0.266 | E1/Walker-v0/parent_child/nca |
| Walker-v0 | rule_based | 2650 | 0.722 | 0.679 | E1/Walker-v0/parent_child/rule_based |
| UpStepper-v0 | direct | 556 | 0.388 | 0.287 | E1/UpStepper-v0/parent_child/direct |
| UpStepper-v0 | nca | 2466 | 0.169 | 0.113 | E1/UpStepper-v0/parent_child/nca |
| UpStepper-v0 | rule_based | 2618 | 0.748 | 0.701 | E1/UpStepper-v0/parent_child/rule_based |
| ObstacleTraverser-v1 | direct | 596 | 0.385 | 0.387 | E1/ObstacleTraverser-v1/parent_child/direct |
| ObstacleTraverser-v1 | nca | 2609 | 0.141 | 0.1 | E1/ObstacleTraverser-v1/parent_child/nca |
| ObstacleTraverser-v1 | rule_based | 2667 | 0.662 | 0.657 | E1/ObstacleTraverser-v1/parent_child/rule_based |

Repeat evaluations of an identical child count as pairs, which inflates rule_based's correlation (its children are often copies of the parent body; see the repeat rate above).

## Figures
- fig05 validity by generation (median and IQR)
- fig06 distinct valid bodies versus best at 300 (EXPLORATORY)
- fig12 Walker-v0 evaluations to 10.0 over the full E1 run

## APPENDIX · EXPLORATORY — Matched valid evaluations and distinct bodies

- Walker-v0: matched count m = 5 [P:E1/Walker-v0/matched/m_valid] valid evaluations / 5 [P:E1/Walker-v0/matched/m_distinct] distinct bodies. Runs without a valid body tie for worst (1 [P:E1/Walker-v0/matched/runs_without_valid] runs).
- UpStepper-v0: matched count m = 5 [P:E1/UpStepper-v0/matched/m_valid] valid evaluations / 5 [P:E1/UpStepper-v0/matched/m_distinct] distinct bodies. Runs without a valid body tie for worst (1 [P:E1/UpStepper-v0/matched/runs_without_valid] runs).
- ObstacleTraverser-v1: matched count m = 11 [P:E1/ObstacleTraverser-v1/matched/m_valid] valid evaluations / 10 [P:E1/ObstacleTraverser-v1/matched/m_distinct] distinct bodies. Runs without a valid body tie for worst (1 [P:E1/ObstacleTraverser-v1/matched/runs_without_valid] runs).

| task | endpoint | pair | A12 [95% CI] | Holm p (m=3, descriptive) | ID |
|---|---|---|---|---|---|
| Walker-v0 | matched_valid | direct vs nca | 0.15 [0.01, 0.35] | 0.0163 | E1/Walker-v0/matched_valid/pair/direct-vs-nca |
| Walker-v0 | matched_valid | direct vs rule_based | 0.01 [0, 0.06] | 0.0006365 | E1/Walker-v0/matched_valid/pair/direct-vs-rule_based |
| Walker-v0 | matched_valid | nca vs rule_based | 0.23 [0.02, 0.48] | 0.04125 | E1/Walker-v0/matched_valid/pair/nca-vs-rule_based |
| Walker-v0 | matched_distinct | direct vs nca | 0.15 [0.01, 0.35] | 0.0163 | E1/Walker-v0/matched_distinct/pair/direct-vs-nca |
| Walker-v0 | matched_distinct | direct vs rule_based | 0.01 [0, 0.06] | 0.0006365 | E1/Walker-v0/matched_distinct/pair/direct-vs-rule_based |
| Walker-v0 | matched_distinct | nca vs rule_based | 0.23 [0.02, 0.48] | 0.04125 | E1/Walker-v0/matched_distinct/pair/nca-vs-rule_based |
| UpStepper-v0 | matched_valid | direct vs nca | 0.51 [0.25, 0.78] | 1.000 | E1/UpStepper-v0/matched_valid/pair/direct-vs-nca |
| UpStepper-v0 | matched_valid | direct vs rule_based | 0.52 [0.26, 0.8] | 1.000 | E1/UpStepper-v0/matched_valid/pair/direct-vs-rule_based |
| UpStepper-v0 | matched_valid | nca vs rule_based | 0.49 [0.23, 0.76] | 1.000 | E1/UpStepper-v0/matched_valid/pair/nca-vs-rule_based |
| UpStepper-v0 | matched_distinct | direct vs nca | 0.64 [0.38, 0.88] | 0.8698 | E1/UpStepper-v0/matched_distinct/pair/direct-vs-nca |
| UpStepper-v0 | matched_distinct | direct vs rule_based | 0.64 [0.38, 0.88] | 0.8698 | E1/UpStepper-v0/matched_distinct/pair/direct-vs-rule_based |
| UpStepper-v0 | matched_distinct | nca vs rule_based | 0.45 [0.2, 0.72] | 0.8698 | E1/UpStepper-v0/matched_distinct/pair/nca-vs-rule_based |
| ObstacleTraverser-v1 | matched_valid | direct vs nca | 0.17 [0.01, 0.38] | 0.02522 | E1/ObstacleTraverser-v1/matched_valid/pair/direct-vs-nca |
| ObstacleTraverser-v1 | matched_valid | direct vs rule_based | 0.13 [0, 0.33] | 0.01548 | E1/ObstacleTraverser-v1/matched_valid/pair/direct-vs-rule_based |
| ObstacleTraverser-v1 | matched_valid | nca vs rule_based | 0.4 [0.15, 0.66] | 0.4497 | E1/ObstacleTraverser-v1/matched_valid/pair/nca-vs-rule_based |
| ObstacleTraverser-v1 | matched_distinct | direct vs nca | 0.21 [0.04, 0.43] | 0.05673 | E1/ObstacleTraverser-v1/matched_distinct/pair/direct-vs-nca |
| ObstacleTraverser-v1 | matched_distinct | direct vs rule_based | 0.14 [0, 0.35] | 0.01951 | E1/ObstacleTraverser-v1/matched_distinct/pair/direct-vs-rule_based |
| ObstacleTraverser-v1 | matched_distinct | nca vs rule_based | 0.4 [0.15, 0.66] | 0.4497 | E1/ObstacleTraverser-v1/matched_distinct/pair/nca-vs-rule_based |

A3.3a sets the common count using the direct run with the fewest positive valid evaluations, so these comparisons mostly measure the first handful of valid bodies; they are not a substitute for E2's direct_v arm. fig07 shows the full matched-valid curves (median over the runs that reached each count, drawn while >= 5 runs contribute).
