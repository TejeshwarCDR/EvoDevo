
# Pending campaigns and the final update

Status is read from each campaign's own manifest by `run_all.py`; nothing here is a result.

## `a3-lab` — E2 UpStepper-v0 direct_v s0-9 (core s0-4 + extension s5-9) and Walker-v0 direct_v s0-4, with re-evaluation and 2x robustness

- Derived record `A3_LAB_DECISIONS.json` (commit `8f5c338`, plan hash `fd55cd34518b…`, lock hash `c5aa5aec7029…`).
- Sequence: `UpStepper-v0:g5:s0-4`, `reeval:UpStepper-v0:g5:s0-4`, `robustness:UpStepper-v0:g5:s0-4`, `Walker-v0:g5:s0-4`, `reeval:Walker-v0:g5:s0-4`, `robustness:Walker-v0:g5:s0-4`, `UpStepper-v0:g5:s5-9`, `reeval:UpStepper-v0:g5:s5-9`, `robustness:UpStepper-v0:g5:s5-9`.
- Cutoff (no new trainings after): 2026-12-29T18:00:00+05:30; results freeze 2026-12-30 (Amendment 3.2 c).
- Start-by (a unit starts only if its p95 finish is before this): `UpStepper-v0:g5:s0-4` 2026-12-25T18:00:00+05:30 (core); `UpStepper-v0:g5:s5-9` 2026-12-29T18:00:00+05:30 (extension); `Walker-v0:g5:s0-4` 2026-12-25T18:00:00+05:30 (core); `reeval:UpStepper-v0:g5:s0-4` 2026-12-25T18:00:00+05:30 (core); `reeval:UpStepper-v0:g5:s5-9` 2026-12-29T18:00:00+05:30 (extension); `reeval:Walker-v0:g5:s0-4` 2026-12-25T18:00:00+05:30 (core); `robustness:UpStepper-v0:g5:s0-4` 2026-12-25T18:00:00+05:30 (core); `robustness:UpStepper-v0:g5:s5-9` 2026-12-29T18:00:00+05:30 (extension); `robustness:Walker-v0:g5:s0-4` 2026-12-25T18:00:00+05:30 (core).
- Expected: 15 [P:PENDING/a3-lab/expected_runs] runs, 195 [P:PENDING/a3-lab/expected_trainings] post-run trainings, 45 [P:PENDING/a3-lab/units] units. Current status here: **PENDING**.

| stage | champions | trainings per champion | PPO steps | trainings | label |
|---|---|---|---|---|---|
| reeval:UpStepper-v0:g5:s0-4 | 5 | 10 | 1,200,000 | 50 | registered |
| robustness:UpStepper-v0:g5:s0-4 | 5 | 3 | 2,400,000 | 15 | EXPLORATORY |
| reeval:Walker-v0:g5:s0-4 | 5 | 10 | 1,000,000 | 50 | EXPLORATORY |
| robustness:Walker-v0:g5:s0-4 | 5 | 3 | 2,000,000 | 15 | EXPLORATORY |
| reeval:UpStepper-v0:g5:s5-9 | 5 | 10 | 1,200,000 | 50 | registered |
| robustness:UpStepper-v0:g5:s5-9 | 5 | 3 | 2,400,000 | 15 | EXPLORATORY |

| task | arm | seeds | evaluations per run |
|---|---|---|---|
| UpStepper-v0 | direct_v | 0,1,2,3,4,5,6,7,8,9 | 300 |
| Walker-v0 | direct_v | 0,1,2,3,4 | 200 |

## `a3-lab-wx` — E2 Walker-v0 direct_v s5-9 with re-evaluation and 2x robustness (Amendment 3.3 a)

- Derived record `A3_LAB_WX_DECISIONS.json` (commit `8f5c338`, plan hash `48f123e22497…`, lock hash `113d894e6380…`).
- Sequence: `Walker-v0:g5:s5-9`, `reeval:Walker-v0:g5:s5-9`, `robustness:Walker-v0:g5:s5-9`.
- Cutoff (no new trainings after): 2026-12-29T18:00:00+05:30; results freeze 2026-12-30 (Amendment 3.2 c). Starts only after `a3-lab` is complete.
- Start-by (a unit starts only if its p95 finish is before this): `Walker-v0:g5:s5-9` 2026-12-29T18:00:00+05:30 (3.3); `reeval:Walker-v0:g5:s5-9` 2026-12-29T18:00:00+05:30 (3.3); `robustness:Walker-v0:g5:s5-9` 2026-12-29T18:00:00+05:30 (3.3).
- Expected: 5 [P:PENDING/a3-lab-wx/expected_runs] runs, 65 [P:PENDING/a3-lab-wx/expected_trainings] post-run trainings, 15 [P:PENDING/a3-lab-wx/units] units. Current status here: **PENDING**.

| stage | champions | trainings per champion | PPO steps | trainings | label |
|---|---|---|---|---|---|
| reeval:Walker-v0:g5:s5-9 | 5 | 10 | 1,000,000 | 50 | EXPLORATORY |
| robustness:Walker-v0:g5:s5-9 | 5 | 3 | 2,000,000 | 15 | EXPLORATORY |

| task | arm | seeds | evaluations per run |
|---|---|---|---|
| Walker-v0 | direct_v | 5,6,7,8,9 | 200 |

## `a3-lab2` — E3 Pusher-v0, arms direct, direct_v, nca, rule_based, seeds 0-4

- Derived record `A3_LAB2_DECISIONS.json` (commit `8f5c338`, plan hash `92cabeaabc0e…`, lock hash `4f53cda18c2b…`).
- Sequence: `Pusher:g5:s0`, `Pusher:g5:s1`, `Pusher:g5:s2`, `Pusher:g5:s3`, `Pusher:g5:s4`.
- Cutoff (no new trainings after): 2026-12-29T18:00:00+05:30; results freeze 2026-12-30 (Amendment 3.2 c).
- Start-by (a unit starts only if its p95 finish is before this): `Pusher:g5:s0` 2026-12-25T18:00:00+05:30 (core); `Pusher:g5:s1` 2026-12-25T18:00:00+05:30 (core); `Pusher:g5:s2` 2026-12-25T18:00:00+05:30 (core); `Pusher:g5:s3` 2026-12-25T18:00:00+05:30 (core); `Pusher:g5:s4` 2026-12-25T18:00:00+05:30 (core).
- Expected: 20 [P:PENDING/a3-lab2/expected_runs] runs, 0 [P:PENDING/a3-lab2/expected_trainings] post-run trainings, 20 [P:PENDING/a3-lab2/units] units. Current status here: **PENDING**.

| task | arm | seeds | evaluations per run |
|---|---|---|---|
| Pusher-v0 | direct | 0,1,2,3,4 | from capacity |
| Pusher-v0 | direct_v | 0,1,2,3,4 | from capacity |
| Pusher-v0 | nca | 0,1,2,3,4 | from capacity |
| Pusher-v0 | rule_based | 0,1,2,3,4 | from capacity |

## `a3-lab2-post` — E3 Pusher-v0 champion re-evaluation and 2x robustness (Amendment 3.3 b, EXPLORATORY)

- Derived record `A3_LAB2_POST_DECISIONS.json` (commit `8f5c338`, plan hash `15179409fb2b…`, lock hash `4f53cda18c2b…`).
- Sequence: `reeval:Pusher-v0:g5:s0-4`, `robustness:Pusher-v0:g5:s0-4`.
- Cutoff (no new trainings after): 2026-12-29T18:00:00+05:30; results freeze 2026-12-30 (Amendment 3.2 c). Source campaign `a3-lab2` must be complete with 0 failures.
- Start-by (a unit starts only if its p95 finish is before this): `reeval:Pusher-v0:g5:s0-4` 2026-12-29T18:00:00+05:30 (3.3); `robustness:Pusher-v0:g5:s0-4` 2026-12-29T18:00:00+05:30 (3.3).
- Expected: 0 [P:PENDING/a3-lab2-post/expected_runs] runs, 260 [P:PENDING/a3-lab2-post/expected_trainings] post-run trainings, 40 [P:PENDING/a3-lab2-post/units] units. Current status here: **PENDING**.

| stage | champions | trainings per champion | PPO steps | trainings | label |
|---|---|---|---|---|---|
| reeval:Pusher-v0:g5:s0-4 | 20 | 10 | 1,100,000 | 200 | EXPLORATORY |
| robustness:Pusher-v0:g5:s0-4 | 20 | 3 | 2,200,000 | 60 | EXPLORATORY |

## Files expected and where to copy them

Copy each finished campaign directory **whole** (it is `results/campaign/<id>/` on its machine) to a folder outside the repository, such as `campaign_data/<id>/`, keeping its inner layout. Include `manifest.json`, `journal.jsonl`, run logs and final records, and the stage logs and locks required for that campaign. Include `mirror_checksums.json` when shipped. List any intentional exclusions in `TRANSFER_EXCLUDES.txt` beside the data.

```sh
nice -n 10 python -m evodevo.analysis.final run --data . campaign_data --out docs/results
```

## Checks the final analysis applies on arrival (all must pass before any fitness is read)

1. `manifest.json` status `complete`; the plan re-hashes to the manifest's `config_hash`.
2. Every registered run has `run_final.json` with `complete: true` (full evaluation budget; Amendment 3 section 4).
3. Every post-run stage has all its trainings settled (an invalid champion counts once per planned training).
4. `journal.jsonl` holds 0 failed trainings.
5. a3-lab2: `capacity_lock.json` present (E3 evaluations per run); a3-lab2-post: `champions.lock.json` present.
6. If `mirror_checksums.json` is shipped, every non-excluded file matches it. Report paths from `TRANSFER_EXCLUDES.txt` as excluded.
Then: complete runs only enter; the A3 ranking rule (valid above invalid; no-valid runs ranked worst) is applied and the valid-fitness < −10 precondition is re-checked.

## Registered slots

| Slot | Status | Campaigns | Registered rule |
|---|---|---|---|
| E2 | PENDING | a3-lab | Amendment 3 §6 and 3.1 §1: per-task exact MWU and Holm over three pairs against direct_v. Best at budget, and Walker-v0 best at 200 and evaluations to 10.0. |
| E2_Walker_secondary | PENDING | a3-lab, a3-lab-wx | Amendment 3.3(a): Walker-v0 direct_v seeds 0–9 with its own Holm family. The primary seeds 0–4 analysis governs. |
| E2_post_run | PENDING | a3-lab, a3-lab-wx | Amendments 3.2 and 3.3(a): UpStepper-v0 champion means at the task budget are registered. 2× and Walker-v0 post-run are EXPLORATORY. |
| E3 | PENDING | a3-lab2 | Amendment 3 §6 and 3.2(a,d): secondary Pusher endpoint at the locked budget. Kruskal–Wallis and exact MWU over six pairs, with Holm. |
| E3_post_run | PENDING | a3-lab2-post | Amendment 3.3(b): evaluate the locked champions from the complete E3 source campaign at the task and 2× budgets. EXPLORATORY. |
| H1 | PENDING | a3-lab, a3-lab2 | Amendment 3 §7: V1 where structure matters and V2/V0 elsewhere supports the conditional form. V2 throughout refutes the mechanism. V3 weighs against H1. |
| P3 | PENDING | a3-lab | Final decisions D1: assess whether the total-evaluation advantage shrinks or vanishes when counted in valid evaluations. D1 specifies a qualitative rule. |
| P3' | PENDING | a3-lab | Amendments 3 and 3.1, with A3.3a: Walker-v0 threshold for total and valid counts within 200. Runs that do not reach 10.0 tie for worst. A12 above 0.5 means faster. |
| P6 | PENDING | a3-lab2 | Amendment 3 §§5–6: use the nca vs direct_v pair in the E3 Holm family. Rule out very large effects only when the 90% A12 interval is inside [0.25, 0.75]. |
| V-rules | PENDING | a3-lab, a3-lab2 | Amendment 3 §7: assign V1, V2, V3 or V0 to each developmental arm within each available task, using the registered A12 and Holm rules. |
| V-rule Walker-v0 nca | PENDING | a3-lab | Amendment 3 §7: assign V1, V2, V3 or V0 to each developmental arm within each available task, using the registered A12 and Holm rules. |
| V-rule Walker-v0 rule_based | PENDING | a3-lab | Amendment 3 §7: assign V1, V2, V3 or V0 to each developmental arm within each available task, using the registered A12 and Holm rules. |
| V-rule UpStepper-v0 nca | PENDING | a3-lab | Amendment 3 §7: assign V1, V2, V3 or V0 to each developmental arm within each available task, using the registered A12 and Holm rules. |
| V-rule UpStepper-v0 rule_based | PENDING | a3-lab | Amendment 3 §7: assign V1, V2, V3 or V0 to each developmental arm within each available task, using the registered A12 and Holm rules. |
| V-rule Pusher-v0 nca | PENDING | a3-lab2 | Amendment 3 §7: assign V1, V2, V3 or V0 to each developmental arm within each available task, using the registered A12 and Holm rules. |
| V-rule Pusher-v0 rule_based | PENDING | a3-lab2 | Amendment 3 §7: assign V1, V2, V3 or V0 to each developmental arm within each available task, using the registered A12 and Holm rules. |

## Amendment 3.3: Walker-v0 primary vs secondary

- **Primary (unchanged, governs):** direct_v seeds 0-4 (a3-lab, 200 evaluations) vs E1 nca, rule_based and direct seeds 0-9, read at evaluation 200; family of 3 pairs vs direct_v; exact MWU with unequal n (5 v 10; smallest exact two-sided p = 0.000666 [P:MATH/min_exact_p_5v10]); Holm; A12 95% and 90% CIs.
- **Secondary (pre-specified):** direct_v seeds 0-9 (a3-lab + a3-lab-wx) vs E1 seeds 0-9, same tests and wording, Holm over the same 3 pairs corrected on its own; reported beside the primary.
- **If they disagree, the primary governs. If seeds 5-9 do not all complete, the secondary is 'not run'.** `run_all.py` implements exactly this (`evodevo.analysis.final.a3`).
