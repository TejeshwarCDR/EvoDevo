
# Reliability: re-evaluated champions and 2x robustness

Registered (Amendment 2 (g),(h)): each run's champion (maximum recorded fitness, ties to the lowest evaluation index) re-trained 10 [P:REG/A2/reeval_n] times at the task budget (`ppo_seed(20261101 [P:REG/A2/reeval_seed_base], k)`), and 3 [P:REG/A2/robust_n] times at 2x budget (`ppo_seed(20261201 [P:REG/A2/robust_seed_base], k)`). The re-evaluated champion mean is a **secondary endpoint**; the robustness comparison is descriptive ('arm rankings and A12 at the task budget and at 2x'). The unit is the champion (one per run); an invalid champion is not trained and keeps the sentinel (registered behaviour). Champions in the stage records that match the champion recomputed from the run log (evaluation index, body hash, recorded fitness): 90 [P:E1/champion_consistency/all_match] of 90 [P:E1/champion_consistency/total] (`tables/e1_champion_consistency.csv`).

## Walker-v0

| arm | champions | mean recorded (search) | mean of re-eval means | median of re-eval means | mean within-champion sd | winner's-curse gap mean / median [min, max] (valid champions) | invalid champions | ID |
|---|---|---|---|---|---|---|---|---|
| direct | 10 | 7.273 | 6.725 | 8.827 | 0.6925 | 0.6087 / 0.3259 [-0.9416, 2.054] | 1 | E1/Walker-v0/reliability/direct |
| nca | 10 | 10.58 | 9.979 | 10.27 | 0.6216 | 0.6012 / 0.3188 [0.00887, 2.789] | 0 | E1/Walker-v0/reliability/nca |
| rule_based | 10 | 10.58 | 9.730 | 9.907 | 0.6791 | 0.853 / 0.6675 [0.001761, 2.531] | 0 | E1/Walker-v0/reliability/rule_based |

Cells: `<ID>/<column key>`; gap cells `E1/<task>/gap/<arm>/mean|median|min|max`. Gap = recorded − re-evaluated mean, per run (`tables/e1_reliability_per_run.csv`, IDs `E1/<task>/reliability/<arm>/s<seed>/gap`). 'Mean of re-eval means' includes the invalid champion at −10 (registered); the gap excludes it.

| pair | search A12 / Holm p | re-eval A12 [95% CI] | re-eval p (registered) | re-eval Holm p | re-eval p exact | re-eval reading | ID |
|---|---|---|---|---|---|---|---|
| direct vs nca | 0.29 / 0.2248 | 0.28 [0.06, 0.54] | 0.0963 | 0.2089 | 0.1051 | no detectable difference at this sample size | E1/Walker-v0/reeval/pair/direct-vs-nca |
| direct vs rule_based | 0.24 / 0.1481 | 0.32 [0.08, 0.6] | 0.1736 | 0.2089 | 0.1903 | no detectable difference at this sample size | E1/Walker-v0/reeval/pair/direct-vs-rule_based |
| nca vs rule_based | 0.57 / 0.5967 | 0.74 [0.48, 0.97] | 0.06964 | 0.2089 | 0.07526 | no detectable difference at this sample size | E1/Walker-v0/reeval/pair/nca-vs-rule_based |

Kruskal-Wallis on champion means: p = 0.08886 [P:E1/Walker-v0/reeval/kw/p]. Cells: `<ID>/a12|a12_ci_low|a12_ci_high|p_raw|p_holm|p_exact`.

## UpStepper-v0

| arm | champions | mean recorded (search) | mean of re-eval means | median of re-eval means | mean within-champion sd | winner's-curse gap mean / median [min, max] (valid champions) | invalid champions | ID |
|---|---|---|---|---|---|---|---|---|
| direct | 10 | 1.303 | 0.7321 | 1.530 | 0.3813 | 0.6342 / 0.422 [-0.01561, 1.477] | 1 | E1/UpStepper-v0/reliability/direct |
| nca | 10 | 4.444 | 2.197 | 2.120 | 1.258 | 2.247 / 1.987 [1.016, 5.900] | 0 | E1/UpStepper-v0/reliability/nca |
| rule_based | 10 | 2.841 | 1.820 | 1.413 | 0.8555 | 1.021 / 1.207 [-0.7714, 1.707] | 0 | E1/UpStepper-v0/reliability/rule_based |

Cells: `<ID>/<column key>`; gap cells `E1/<task>/gap/<arm>/mean|median|min|max`. Gap = recorded − re-evaluated mean, per run (`tables/e1_reliability_per_run.csv`, IDs `E1/<task>/reliability/<arm>/s<seed>/gap`). 'Mean of re-eval means' includes the invalid champion at −10 (registered); the gap excludes it.

| pair | search A12 / Holm p | re-eval A12 [95% CI] | re-eval p (registered) | re-eval Holm p | re-eval p exact | re-eval reading | ID |
|---|---|---|---|---|---|---|---|
| direct vs nca | 0.14 / 0.013 | 0.37 [0.13, 0.63] | 0.3258 | 0.8698 | 0.3527 | no detectable difference at this sample size | E1/UpStepper-v0/reeval/pair/direct-vs-nca |
| direct vs rule_based | 0.33 / 0.1988 | 0.57 [0.31, 0.82] | 0.5967 | 0.8698 | 0.6305 | no detectable difference at this sample size | E1/UpStepper-v0/reeval/pair/direct-vs-rule_based |
| nca vs rule_based | 0.9 / 0.007491 | 0.64 [0.38, 0.9] | 0.2899 | 0.8698 | 0.315 | no detectable difference at this sample size | E1/UpStepper-v0/reeval/pair/nca-vs-rule_based |

Kruskal-Wallis on champion means: p = 0.4593 [P:E1/UpStepper-v0/reeval/kw/p]. Cells: `<ID>/a12|a12_ci_low|a12_ci_high|p_raw|p_holm|p_exact`.

## ObstacleTraverser-v1

| arm | champions | mean recorded (search) | mean of re-eval means | median of re-eval means | mean within-champion sd | winner's-curse gap mean / median [min, max] (valid champions) | invalid champions | ID |
|---|---|---|---|---|---|---|---|---|
| direct | 10 | 0.8999 | -0.01759 | 1.133 | 0.4572 | 1.019 / 0.6727 [0.1828, 2.338] | 1 | E1/ObstacleTraverser-v1/reliability/direct |
| nca | 10 | 4.029 | 1.445 | 1.359 | 0.5629 | 2.584 / 2.376 [1.497, 4.222] | 0 | E1/ObstacleTraverser-v1/reliability/nca |
| rule_based | 10 | 3.295 | 1.500 | 1.428 | 0.7838 | 1.796 / 1.250 [0.3544, 3.490] | 0 | E1/ObstacleTraverser-v1/reliability/rule_based |

Cells: `<ID>/<column key>`; gap cells `E1/<task>/gap/<arm>/mean|median|min|max`. Gap = recorded − re-evaluated mean, per run (`tables/e1_reliability_per_run.csv`, IDs `E1/<task>/reliability/<arm>/s<seed>/gap`). 'Mean of re-eval means' includes the invalid champion at −10 (registered); the gap excludes it.

| pair | search A12 / Holm p | re-eval A12 [95% CI] | re-eval p (registered) | re-eval Holm p | re-eval p exact | re-eval reading | ID |
|---|---|---|---|---|---|---|---|
| direct vs nca | 0.07 / 0.003456 | 0.23 [0.04, 0.46] | 0.04125 | 0.0825 | 0.04326 | no detectable difference at this sample size | E1/ObstacleTraverser-v1/reeval/pair/direct-vs-nca |
| direct vs rule_based | 0.19 / 0.03822 | 0.18 [0.02, 0.39] | 0.01556 | 0.04669 | 0.01436 | detectable difference: rule_based higher | E1/ObstacleTraverser-v1/reeval/pair/direct-vs-rule_based |
| nca vs rule_based | 0.71 / 0.1124 | 0.49 [0.23, 0.76] | 0.9397 | 0.9397 | 0.9532 | no detectable difference at this sample size | E1/ObstacleTraverser-v1/reeval/pair/nca-vs-rule_based |

Kruskal-Wallis on champion means: p = 0.03387 [P:E1/ObstacleTraverser-v1/reeval/kw/p]. Cells: `<ID>/a12|a12_ci_low|a12_ci_high|p_raw|p_holm|p_exact`.

## Descriptive 2× ranking by task

Arms are ordered by the mean of their champion means at double the task budget. The registration specifies descriptive results at 2×.

- **Walker-v0** · nca (10.23 [P:E1/Walker-v0/rankvalue/2x_budget/nca]) → rule_based (10.15 [P:E1/Walker-v0/rankvalue/2x_budget/rule_based]) → direct (7.232 [P:E1/Walker-v0/rankvalue/2x_budget/direct])
- **UpStepper-v0** · nca (3.067 [P:E1/UpStepper-v0/rankvalue/2x_budget/nca]) → rule_based (1.974 [P:E1/UpStepper-v0/rankvalue/2x_budget/rule_based]) → direct (0.646 [P:E1/UpStepper-v0/rankvalue/2x_budget/direct])
- **ObstacleTraverser-v1** · rule_based (1.615 [P:E1/ObstacleTraverser-v1/rankvalue/2x_budget/rule_based]) → nca (1.386 [P:E1/ObstacleTraverser-v1/rankvalue/2x_budget/nca]) → direct (0.03782 [P:E1/ObstacleTraverser-v1/rankvalue/2x_budget/direct])

## Rank agreement across stages

Search ranks use the mean of per-run best fitness. Re-evaluation ranks use the mean of champion means. Kendall tau-b across the stages is **EXPLORATORY**.

| task | stage | order (value) | ID |
|---|---|---|---|
| Walker-v0 | search (mean of run bests) | rule_based (10.6) > nca (10.6) > direct (7.27) | E1/Walker-v0/rank/search_mean/<arm> |
| Walker-v0 | re-eval x1 | nca (9.98) > rule_based (9.73) > direct (6.72) | E1/Walker-v0/rank/task_budget/<arm> |
| UpStepper-v0 | search (mean of run bests) | nca (4.44) > rule_based (2.84) > direct (1.30) | E1/UpStepper-v0/rank/search_mean/<arm> |
| UpStepper-v0 | re-eval x1 | nca (2.20) > rule_based (1.82) > direct (0.732) | E1/UpStepper-v0/rank/task_budget/<arm> |
| ObstacleTraverser-v1 | search (mean of run bests) | nca (4.03) > rule_based (3.30) > direct (0.9) | E1/ObstacleTraverser-v1/rank/search_mean/<arm> |
| ObstacleTraverser-v1 | re-eval x1 | rule_based (1.50) > nca (1.44) > direct (-0.0176) | E1/ObstacleTraverser-v1/rank/task_budget/<arm> |

Values: `E1/<task>/rankvalue/<stage>/<arm>`.

| task | tau search vs re-eval | tau re-eval vs 2x | tau search vs 2x |
|---|---|---|---|
| Walker-v0 | 0.343 | 0.361 | 0.503 |
| UpStepper-v0 | 0.457 | 0.637 | 0.591 |
| ObstacleTraverser-v1 | 0.276 | 0.641 | 0.359 |

Cell ID: `E1/<task>/tau/<column>` (EXPLORATORY).

| task | pair | A12 x1 [95% CI] | A12 2x [95% CI] | ID |
|---|---|---|---|---|
| Walker-v0 | direct vs nca | 0.28 [0.06, 0.54] | 0.38 [0.14, 0.66] | E1/Walker-v0/robust_a12/direct-vs-nca |
| Walker-v0 | direct vs rule_based | 0.32 [0.08, 0.6] | 0.37 [0.13, 0.64] | E1/Walker-v0/robust_a12/direct-vs-rule_based |
| Walker-v0 | nca vs rule_based | 0.74 [0.48, 0.97] | 0.51 [0.25, 0.78] | E1/Walker-v0/robust_a12/nca-vs-rule_based |
| UpStepper-v0 | direct vs nca | 0.37 [0.13, 0.63] | 0.18 [0, 0.41] | E1/UpStepper-v0/robust_a12/direct-vs-nca |
| UpStepper-v0 | direct vs rule_based | 0.57 [0.31, 0.82] | 0.47 [0.22, 0.74] | E1/UpStepper-v0/robust_a12/direct-vs-rule_based |
| UpStepper-v0 | nca vs rule_based | 0.64 [0.38, 0.9] | 0.78 [0.54, 0.97] | E1/UpStepper-v0/robust_a12/nca-vs-rule_based |
| ObstacleTraverser-v1 | direct vs nca | 0.23 [0.04, 0.46] | 0.25 [0.0598, 0.5] | E1/ObstacleTraverser-v1/robust_a12/direct-vs-nca |
| ObstacleTraverser-v1 | direct vs rule_based | 0.18 [0.02, 0.39] | 0.1 [0, 0.26] | E1/ObstacleTraverser-v1/robust_a12/direct-vs-rule_based |
| ObstacleTraverser-v1 | nca vs rule_based | 0.49 [0.23, 0.76] | 0.37 [0.12, 0.63] | E1/ObstacleTraverser-v1/robust_a12/nca-vs-rule_based |

Registered robustness table (descriptive; no test is registered at 2x).

## Figures
- `figures/fig03_recorded_vs_reevaluated.png|pdf` — recorded champion fitness vs the mean of its 10 re-trainings, per run; dashed line y = x (points below it = winner's curse). Invalid champions omitted.
- `figures/fig04_rank_stability.png|pdf` — arm means at search, re-evaluation and 2x budget.
