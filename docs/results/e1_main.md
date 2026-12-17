
# E1 main results (a2-production)

**CONFIRMATORY**: the registered primary endpoint (best-so-far fitness at evaluation 300, one value per run) with the registered per-task test: Kruskal-Wallis over 3 arms, pairwise two-sided Mann-Whitney U, Holm over the task's 3 pairs, A12 with a bootstrap 95% CI (seed 0 [P:REG/milestone/bootstrap_seed], 4000 [P:REG/milestone/bootstrap_n] resamples) — PREREGISTRATION_EXT section 7.2 and Amendment 2 (j). Walker-v0 and UpStepper-v0 pool original-campaign seeds 0-4 with a2-production seeds 5-9 (Amendment 2 (d)); tasks are never pooled. Values come from the registered implementation (`evodevo.campaign.milestone._stats`) and reproduce the campaign's own milestone packages.

A3.3a specifies the registered normal approximation as primary at 10 versus 10. The exact permutation p-value is reported alongside it. The registered implementation uses a normal approximation without tie or continuity correction when the number of permutations (184,756 [P:MATH/comb_20_10]) exceeds its enumeration limit (100,000 [P:REG/milestone/exact_enumeration_limit]).

## Walker-v0 (easy)

| arm | n | median [IQR] | mean ± sd | per-seed values (s0…s9) | ID |
|---|---|---|---|---|---|
| direct | 10 | 10.05 [8.750, 10.59] | 7.273 ± 6.540 | 8.947 10.57 10.61 10.57 10.60 10.60 -10.00 9.540 2.612 8.685 | E1/Walker-v0/primary/direct |
| nca | 10 | 10.58 [10.57, 10.58] | 10.58 ± 0.009246 | 10.58 10.60 10.57 10.58 10.57 10.59 10.57 10.57 10.58 10.59 | E1/Walker-v0/primary/nca |
| rule_based | 10 | 10.57 [10.57, 10.59] | 10.58 ± 0.0167 | 10.57 10.61 10.57 10.61 10.57 10.60 10.57 10.57 10.57 10.58 | E1/Walker-v0/primary/rule_based |

Cells: `<ID>/n|median|q25|q75|mean|sd|s<seed>`. Kruskal-Wallis H = 4.328 [P:E1/Walker-v0/kw/H], p = 0.1149 [P:E1/Walker-v0/kw/p] (SciPy: not run).

| pair (A12 = P(first > second)) | U | p (registered, normal approx.) | Holm p (task, m=3) | p exact | A12 [95% CI] | 90% CI | reading | ID |
|---|---|---|---|---|---|---|---|---|
| direct vs nca | 29.00 | 0.1124 | 0.2248 | 0.123 | 0.29 [0, 0.6] | [0.09, 0.5] | no detectable difference at this sample size | E1/Walker-v0/pair/direct-vs-nca |
| direct vs rule_based | 24.00 | 0.04937 | 0.1481 | 0.05243 | 0.24 [0, 0.5] | [0.07, 0.45] | no detectable difference at this sample size | E1/Walker-v0/pair/direct-vs-rule_based |
| nca vs rule_based | 57.00 | 0.5967 | 0.5967 | 0.6305 | 0.57 [0.3, 0.85] | [0.34, 0.8] | no detectable difference at this sample size | E1/Walker-v0/pair/nca-vs-rule_based |

Cells: `<ID>/U|p_registered|p_holm_task|p_exact|a12|a12_ci95_lo|a12_ci95_hi|a12_ci90_lo|a12_ci90_hi`.

## UpStepper-v0 (medium)

| arm | n | median [IQR] | mean ± sd | per-seed values (s0…s9) | ID |
|---|---|---|---|---|---|
| direct | 10 | 2.028 [1.594, 2.751] | 1.303 ± 4.118 | 2.483 2.262 4.413 1.609 4.472 1.795 -10.00 2.840 1.566 1.589 | E1/UpStepper-v0/primary/direct |
| nca | 10 | 3.999 [3.768, 4.482] | 4.444 ± 1.523 | 4.555 4.260 3.610 3.849 3.068 4.816 8.548 3.741 3.901 4.098 | E1/UpStepper-v0/primary/nca |
| rule_based | 10 | 2.722 [2.407, 3.012] | 2.841 ± 0.8559 | 2.798 2.405 1.480 4.684 2.358 2.940 3.648 2.645 2.412 3.036 | E1/UpStepper-v0/primary/rule_based |

Cells: `<ID>/n|median|q25|q75|mean|sd|s<seed>`. Kruskal-Wallis H = 11.76 [P:E1/UpStepper-v0/kw/H], p = 0.002795 [P:E1/UpStepper-v0/kw/p] (SciPy: not run).

| pair (A12 = P(first > second)) | U | p (registered, normal approx.) | Holm p (task, m=3) | p exact | A12 [95% CI] | 90% CI | reading | ID |
|---|---|---|---|---|---|---|---|---|
| direct vs nca | 14.00 | 0.006502 | 0.013 | 0.005196 | 0.14 [0, 0.36] | [0, 0.32] | detectable difference: nca higher | E1/UpStepper-v0/pair/direct-vs-nca |
| direct vs rule_based | 33.00 | 0.1988 | 0.1988 | 0.2176 | 0.33 [0.09, 0.59] | [0.12, 0.54] | no detectable difference at this sample size | E1/UpStepper-v0/pair/direct-vs-rule_based |
| nca vs rule_based | 90.00 | 0.002497 | 0.007491 | 0.001505 | 0.9 [0.71, 1.00] | [0.75, 1.00] | detectable difference: nca higher | E1/UpStepper-v0/pair/nca-vs-rule_based |

Cells: `<ID>/U|p_registered|p_holm_task|p_exact|a12|a12_ci95_lo|a12_ci95_hi|a12_ci90_lo|a12_ci90_hi`.

## ObstacleTraverser-v1 (hard)

| arm | n | median [IQR] | mean ± sd | per-seed values (s0…s9) | ID |
|---|---|---|---|---|---|
| direct | 10 | 1.515 [1.249, 2.988] | 0.8999 ± 3.966 | 3.511 3.388 1.424 1.606 3.710 1.237 -10.00 1.785 1.053 1.284 | E1/ObstacleTraverser-v1/primary/direct |
| nca | 10 | 3.757 [3.680, 4.654] | 4.029 ± 0.6454 | 4.916 3.744 4.642 3.151 3.283 3.771 3.664 4.657 4.731 3.729 | E1/ObstacleTraverser-v1/primary/nca |
| rule_based | 10 | 2.593 [2.501, 4.444] | 3.295 ± 1.074 | 2.329 2.489 2.641 2.465 2.539 4.812 4.757 3.677 2.545 4.700 | E1/ObstacleTraverser-v1/primary/rule_based |

Cells: `<ID>/n|median|q25|q75|mean|sd|s<seed>`. Kruskal-Wallis H = 12.48 [P:E1/ObstacleTraverser-v1/kw/H], p = 0.00195 [P:E1/ObstacleTraverser-v1/kw/p] (SciPy: not run).

| pair (A12 = P(first > second)) | U | p (registered, normal approx.) | Holm p (task, m=3) | p exact | A12 [95% CI] | 90% CI | reading | ID |
|---|---|---|---|---|---|---|---|---|
| direct vs nca | 7.000 | 0.001152 | 0.003456 | 0.0004871 | 0.07 [0, 0.2] | [0, 0.18] | detectable difference: nca higher | E1/ObstacleTraverser-v1/pair/direct-vs-nca |
| direct vs rule_based | 19.00 | 0.01911 | 0.03822 | 0.01854 | 0.19 [0, 0.43] | [0.05, 0.38] | detectable difference: rule_based higher | E1/ObstacleTraverser-v1/pair/direct-vs-rule_based |
| nca vs rule_based | 71.00 | 0.1124 | 0.1124 | 0.123 | 0.71 [0.43, 0.94] | [0.48, 0.91] | no detectable difference at this sample size | E1/ObstacleTraverser-v1/pair/nca-vs-rule_based |

Cells: `<ID>/U|p_registered|p_holm_task|p_exact|a12|a12_ci95_lo|a12_ci95_hi|a12_ci90_lo|a12_ci90_hi`.

## SciPy cross-checks

SciPy cross-checks: not run (SciPy unavailable).

## Sensitivity to the Holm family (flagged in earlier analysis)

Three families exist in the files: (i) **per task, 3 pairs** — registered primary (PREREGISTRATION_EXT 7.2, Amendment 2 (j)); (ii) one correction over all 9 cross-arm pairs of the three tasks; (iii) the `stats_protocol` family over every planned comparison (9 cross-arm + 2 rule_based vs monotone ablations), which 7.2 keeps 'only as a secondary, more conservative view'.

| task | pair | p-values | Holm m=3 (primary) | Holm m=9 | Holm m=11 | ID |
|---|---|---|---|---|---|---|
| Walker-v0 | direct vs nca | registered | 0.2248 | 0.4496 | 0.6745 | E1/Walker-v0/pair/direct-vs-nca |
| Walker-v0 | direct vs rule_based | registered | 0.1481 | 0.2468 | 0.3456 | E1/Walker-v0/pair/direct-vs-rule_based |
| Walker-v0 | nca vs rule_based | registered | 0.5967 | 0.5967 | 1.000 | E1/Walker-v0/pair/nca-vs-rule_based |
| UpStepper-v0 | direct vs nca | registered | 0.013 | 0.04551 | 0.05852 | E1/UpStepper-v0/pair/direct-vs-nca |
| UpStepper-v0 | direct vs rule_based | registered | 0.1988 | 0.4496 | 0.7951 | E1/UpStepper-v0/pair/direct-vs-rule_based |
| UpStepper-v0 | nca vs rule_based | registered | 0.007491 | 0.01998 | 0.02497 | E1/UpStepper-v0/pair/nca-vs-rule_based |
| ObstacleTraverser-v1 | direct vs nca | registered | 0.003456 | 0.01037 | 0.01267 | E1/ObstacleTraverser-v1/pair/direct-vs-nca |
| ObstacleTraverser-v1 | direct vs rule_based | registered | 0.03822 | 0.1147 | 0.1529 | E1/ObstacleTraverser-v1/pair/direct-vs-rule_based |
| ObstacleTraverser-v1 | nca vs rule_based | registered | 0.1124 | 0.4496 | 0.6745 | E1/ObstacleTraverser-v1/pair/nca-vs-rule_based |
| Walker-v0 | direct vs nca | exact | 0.246 | 0.492 | 0.738 | E1/Walker-v0/pair/direct-vs-nca |
| Walker-v0 | direct vs rule_based | exact | 0.1573 | 0.2621 | 0.367 | E1/Walker-v0/pair/direct-vs-rule_based |
| Walker-v0 | nca vs rule_based | exact | 0.6305 | 0.6305 | 1.000 | E1/Walker-v0/pair/nca-vs-rule_based |
| UpStepper-v0 | direct vs nca | exact | 0.01039 | 0.03637 | 0.04676 | E1/UpStepper-v0/pair/direct-vs-nca |
| UpStepper-v0 | direct vs rule_based | exact | 0.2176 | 0.492 | 0.8703 | E1/UpStepper-v0/pair/direct-vs-rule_based |
| UpStepper-v0 | nca vs rule_based | exact | 0.004514 | 0.01204 | 0.01505 | E1/UpStepper-v0/pair/nca-vs-rule_based |
| ObstacleTraverser-v1 | direct vs nca | exact | 0.001461 | 0.004384 | 0.005358 | E1/ObstacleTraverser-v1/pair/direct-vs-nca |
| ObstacleTraverser-v1 | direct vs rule_based | exact | 0.03709 | 0.1113 | 0.1483 | E1/ObstacleTraverser-v1/pair/direct-vs-rule_based |
| ObstacleTraverser-v1 | nca vs rule_based | exact | 0.123 | 0.492 | 0.738 | E1/ObstacleTraverser-v1/pair/nca-vs-rule_based |

Cells: `<ID>/holm_<registered|exact>_<task3|all9|all11>`.

**Pairs whose 0.05 decision depends on the family or p-method:**

- UpStepper-v0 direct vs nca (registered p): significant at 0.05 under m=3/m=9/m=11 = yes/yes/no
- ObstacleTraverser-v1 direct vs rule_based (registered p): significant at 0.05 under m=3/m=9/m=11 = yes/no/no
- ObstacleTraverser-v1 direct vs rule_based (exact p): significant at 0.05 under m=3/m=9/m=11 = yes/no/no

The registered primary family (m=3 per task) governs; the others are reported so a reader can see the dependence.

## Registered sensitivity: mean-of-K (UpStepper-v0, K = 2)

| pair | p (registered) | Holm p | A12 [95% CI] | reading | ID |
|---|---|---|---|---|---|
| direct vs nca | 0.02334 | 0.04669 | 0.2 [0.00975, 0.45] | detectable difference: nca higher | E1/UpStepper-v0/meanofK/direct-vs-nca |
| direct vs rule_based | 0.4963 | 0.4963 | 0.41 [0.16, 0.67] | no detectable difference at this sample size | E1/UpStepper-v0/meanofK/direct-vs-rule_based |
| nca vs rule_based | 0.01556 | 0.04669 | 0.82 [0.6, 1.00] | detectable difference: nca higher | E1/UpStepper-v0/meanofK/nca-vs-rule_based |

Kruskal-Wallis p under mean-of-2: 0.02231 [P:E1/UpStepper-v0/meanofK/kw/p]. Cells: `<ID>/p_raw|p_holm|a12|a12_ci_low|a12_ci_high`.

## Registered floor-effect check (ObstacleTraverser-v1)

Q75 of valid generation-0 fitness (pooled, n = 177 [P:E1/ObstacleTraverser-v1/floor/n_generation0_valid]) = 1.157 [P:E1/ObstacleTraverser-v1/floor/q75_generation0_valid]; arm medians: direct 1.515 [P:E1/ObstacleTraverser-v1/floor/direct/median_final_best], nca 3.757 [P:E1/ObstacleTraverser-v1/floor/nca/median_final_best], rule_based 2.593 [P:E1/ObstacleTraverser-v1/floor/rule_based/median_final_best]. Floor-limited: no [P:E1/ObstacleTraverser-v1/floor/task_floor_limited]. Because generation 0 is shared across tasks (e1_main.md), the pooled generation-0 sample has 10 distinct seeds per arm, not 30.

## The rule_based_monotone ablation (registered, separate; original seeds 0-4)

| task | median rule_based / monotone | U | p (registered = exact, 5 v 5) | p exact | A12 rule_based > monotone [95% CI] | reading | ID |
|---|---|---|---|---|---|---|---|
| UpStepper-v0 | 2.405 / 2.231 | 13.00 | 1.000 | 1.000 | 0.52 [0.16, 1.00] | no detectable difference at this sample size | E1m/UpStepper-v0/rule_based-vs-rule_based_monotone |
| Walker-v0 | 10.57 / 10.57 | 13.50 | 0.8889 | 0.8889 | 0.54 [0.16, 0.9] | no detectable difference at this sample size | E1m/Walker-v0/rule_based-vs-rule_based_monotone |

The contrast is one comparison per task, not part of the 3-pair family (Amendment 2 (j)); at 5 v 5 the registered p is an exact enumeration (C(10,5) = 252 [P:MATH/comb_10_5]). Medians: `E1m/<task>/primary/<arm>/median`.

## Figures

- `figures/fig01_best_so_far_curves.png|pdf` — best-so-far fitness vs evaluations, median line and IQR band across 10 seeds per arm, one panel per task (registered primary figure). Marker at evaluation 300.
- `figures/fig02_primary_endpoint.png|pdf` — the primary endpoint per run (dots) with the arm median (bar).
- `figures/fig11_monotone_contrast.png|pdf` — rule_based vs rule_based_monotone, seeds 0-4.



## Integrity audit

Scope: the 90 E1 runs (3 tasks x 3 arms x seeds 0-9) plus the 10 `rule_based_monotone` runs, all re-read from their `run_log.jsonl`, checkpoints and the campaign manifests. Implementation: `evoan/audit.py`, `evoan/integrity.py`.

## Checksums

- `20260930T044002Z` at `repo:results/campaign/20260930T044002Z`: 28,767 [P:INV/20260930T044002Z/mirror/matched] of 28,767 [P:INV/20260930T044002Z/mirror/entries] entries match the shipped `mirror_checksums.json`. Missing 0 [P:INV/20260930T044002Z/mirror/missing]. Mismatched 0 [P:INV/20260930T044002Z/mirror/mismatched]. Unlisted files 0 [P:INV/20260930T044002Z/mirror/extra_local].
- `a2-production` at `repo:results/campaign/a2-production`: 32,982 [P:INV/a2-production/mirror/matched] of 32,982 [P:INV/a2-production/mirror/entries] entries match the shipped `mirror_checksums.json`. Missing 0 [P:INV/a2-production/mirror/missing]. Mismatched 0 [P:INV/a2-production/mirror/mismatched]. Unlisted files 0 [P:INV/a2-production/mirror/extra_local].
- E1 seed merge equals the registered resolver `a2_report.phase_sources`: yes [P:E1/merge_matches_registered_resolver].

## Budget consumption and sentinels

- Runs audited: 100 [P:AUD/total/runs]; complete (300 contiguous evaluation indices): 100 [P:AUD/total/runs_complete]; last checkpoint agrees with the run log (evaluations used, valid count): 100 [P:AUD/total/runs_checkpoint_agrees].
- Evaluations: 30,000 [P:AUD/total/evaluations] = valid 20,568 [P:AUD/total/valid] + invalid 9432 [P:AUD/total/invalid]. Rows at the sentinel −10: 9432 [P:AUD/total/sentinel_fitness_rows]; invalid rows not at the sentinel: 0 [P:AUD/total/invalid_not_at_sentinel].
- **Valid fitness below −10: 0 [P:AUD/total/valid_below_minus10]** (expected 0; Amendment 3 section 4 precondition holds, so the valid-above-invalid ranking rule is a no-op on E1). Valid fitness at or below −10: 0 [P:AUD/total/valid_at_or_below_sentinel].
- Partial K completions (one of K=2 trainings failed): 0 [P:AUD/total/partial_k_completions]; run-log infra failures: 0 [P:AUD/total/infra_failure_count_sum]; cache hits: 0 [P:AUD/total/cache_hits] (cache disabled in E1). Timeouts and retries: none recorded (journal: 0 errors, 0 duplicate keys; 02).
- Runs with **no valid body in 300 evaluations**: 3 [P:AUD/total/runs_without_valid], all `direct` seed 6 (Walker-v0 1 [P:AUD/Walker-v0/direct/runs_without_valid], UpStepper-v0 1 [P:AUD/UpStepper-v0/direct/runs_without_valid], ObstacleTraverser-v1 1 [P:AUD/ObstacleTraverser-v1/direct/runs_without_valid]). They stay in every test at the sentinel (analysis protocol section 6).
- Walker-v0/UpStepper-v0 seeds 5-9 configs differ from the original seed-0 config in fields other than seed and output_dir: 0 [P:AUD/total/a2_seed59_runs_config_differs] runs (Amendment 2 (d): only the seed may differ).

### Invalid share of evaluations per arm

| task | direct | nca | rule_based | direct, seeds 0-4 only |
|---|---|---|---|---|
| Walker-v0 | 0.805 | 0.14 | 0.0887 | 0.72 |
| UpStepper-v0 | 0.809 | 0.141 | 0.0997 | 0.729 |
| ObstacleTraverser-v1 | 0.796 | 0.093 | 0.0833 | 0.717 |

Amendment 3 (section 1) quoted 'about 72 [P:DOC/A3.0/direct_invalid_percent_s0_4]%' of direct's budget invalid in seeds 0-4; the seeds 0-4 column above is the check of that statement against the run logs.

Cell ID: `AUD/<task>/<arm>/invalid_share`. Per-run budget rows: `tables/integrity_run_audit.csv` (IDs `AUD/<task>/<arm>/s<seed>/<field>`).

## Independence

- **Generation 0 is shared across tasks.** For every arm, the generation-0 body sequence of seed s is identical on all three tasks: direct 10 [P:AUD/gen0_identical_across_tasks/direct]/10, nca 10 [P:AUD/gen0_identical_across_tasks/nca]/10, rule_based 10 [P:AUD/gen0_identical_across_tasks/rule_based]/10 seeds. The EA's random stream is seeded by the run seed only, so runs with the same arm and seed on different tasks are not independent (they start from the same population). Within a task every run has its own seed, so the per-task tests are unaffected; any cross-task statement must not treat tasks as independent replicates.
- Full 300-evaluation body sequences identical on all three tasks: direct/s6 [P:AUD/identical_full_trajectories_across_tasks] (an all-invalid run never meets fitness, so its trajectory cannot diverge).
- **Repeated bodies return identical fitness.** 10,692 [P:AUD/repeat_evaluations] valid evaluations re-trained a body already evaluated in the same run; 0 [P:AUD/repeat_evaluations_with_different_fitness] of them gave a different fitness. The PPO seed depends only on (run seed, k) (CODE_MAP d), so a repeat is a deterministic duplicate that consumes a budget slot and PPO compute without new information (cache disabled).
- **Identical champion bodies across seeds:** ObstacleTraverser-v1: rule_based/s1; rule_based/s4; Walker-v0: rule_based/s2; rule_based_monotone/s2; UpStepper-v0: rule_based_monotone/s0; rule_based_monotone/s4. Per task: Walker-v0 0 [P:E1/Walker-v0/morph/duplicate_champion_groups] shared-body group(s), UpStepper-v0 0 [P:E1/UpStepper-v0/morph/duplicate_champion_groups] shared-body group(s), ObstacleTraverser-v1 1 [P:E1/ObstacleTraverser-v1/morph/duplicate_champion_groups] shared-body group(s). Different seeds reaching the same body is convergence, not shared data; the runs remain separate units.

## Exclusions

No E1 run is excluded: every run used its full budget (Amendment 3's complete-runs rule is therefore a no-op on E1). Excluded *campaign directories* (not data of any registered experiment): `bounded-postfix-lifecycle`, `bounded-postfix-lifecycle-repeat`, `20260930T034016Z`, `results/a3/rehearsal/*` (REHEARSAL, tiny budgets).
