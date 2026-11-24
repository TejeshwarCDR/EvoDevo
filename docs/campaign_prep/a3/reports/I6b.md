STATUS: PASS

# I6b — bench, screen, derive and check

Read AGENT_RULES.md, AMENDMENT_3.md and CODE_MAP k. Work is on `amend3`, based on M1 commit `7fb0abc`. M1's N=7 decision is PASS: T=320, W=50/6, calibrated parameters and rejection generation-0 sampler. Original/A2 campaigns and M1 results were read only. No production campaign, full benchmark or full screening run was launched.

## Files changed

- New `evodevo/extension/a3_measure.py`: 200k proxy benchmark, B18, E3 screening, resumable measurement rows, machine/body/source identity checks.
- New `evodevo/extension/a3_derive.py`: machine plans, assignment/projections, native config lock hashes, generated YAML/JSON/Markdown and byte-for-byte checking.
- `evodevo/extension/{amend3,__main__}.py`: command routing/help.
- `evodevo/campaign/{amend3,plan,units}.py`: optional A3 design, ordered phases/stages, explicit-grid run keys, source/run validation and Mac conditional re-evaluation.
- `evodevo/campaign/{amend2,scheduler,dashboard,a2_report,milestone,estimate,dry_run}.py`: grid-qualified paths, A3 champion/re-evaluation support, stage/block conditions and forecast/package readers.
- New `tests/extension/test_a3_i6b.py`; updated `tests/experiments/test_a3_grid_settings.py` for completed M1 and `tests/evaluation/test_a3_grid_env.py` for grid-qualified paths.
- `.gitignore`: generated bench/screen raw directories. This report.

## Bench

`python -m evodevo.extension amend3 bench --tasks T1[,T2...] --grid 5[,7] --workers N --trainings M --out FILE`

Each cell performs M fresh PPO trainings at 200,000 requested timesteps, cycling the extension's six fixed evolved/random Walker proxies. Walker-v0/5x5 is automatically included; a request for 7x7 includes matching 5x5 cells. For 7x7, fixed bodies are physically scaled by nearest-neighbour row/column replication from 5x5, with structural validity checked. This transformation is recorded in the output.

Elapsed PPO-plus-evaluation seconds are multiplied by `task_budget/200000`, with no nonlinear correction. Output includes raw rows, worker slot/PID/CPU assignment, per-worker samples/means, machine/library/physical-core information, equal-200k task/Walker ratios, protocol-budget ratios and B18. Inclusive boundaries: <=1.8 gives 300/s0-4; <=2.8 gives 200/s0-4; >2.8 gives 200/s0-2.

`--machine lab|msi|mac|i7` tags benchmarks for derivation. Mac defaults automatically; other hosts default to hostname, so specify the registered name explicitly. New-task budgets come from completed production screen decisions (default `A3_SCREEN_DECISIONS.json`, or `--screen FILE`); Walker/UpStepper remain 1M/1.2M.

## Screen

`python -m evodevo.extension amend3 screen --tasks Carrier-v0,Pusher-v0 --fallbacks Carrier-v0:BeamToppler-v0,Pusher-v0:Pusher-v1 --workers N --out results/a3/screen`

Reuses the extension's exact six-proxy builder, PPO pool/task evaluator, original D6/D16 functions, 2M curves with 100k checkpoints and four noise repeats at the chosen budget using the original preflight seed family. Adds four valid random genomes from each of rule_based, nca and direct_v at 500k. Bodies/seeds/genomes/hashes are saved once and reused across tasks.

FLOOR is D6's `non_learning` branch. CEILING compares the best random-body 500k return with 90% of the best proxy checkpoint at the chosen D6 budget, explicitly disclosing the two budgets. Minimum finite, completed episode return includes curve checkpoints, noise and random-body results. Full decisions and every screened task are written to `docs/campaign_prep/a3/A3_SCREEN_DECISIONS.json/.md`. A fallback runs only after its primary fails a scientific gate.

Incomplete/failed measurement sets are retained and reported as incomplete; no fallback gate is inferred from missing measurements. Repeating the command retries failed jobs, retaining append-only history. Machine identity, versions, source/body hashes and job design must match to resume. SIGINT/SIGTERM uses the preflight stop/worker cleanup mechanism.

## Derive and check

`python -m evodevo.extension amend3 derive --machine lab|msi|mac|i7 [--screen FILE] [--grid FILE] [--bench FILE ...] [--lab-estimate FILE]`

Writes `evodevo/experiments/configs/campaign_a3_MACHINE.yaml` and `docs/campaign_prep/a3/A3_MACHINE_DECISIONS.json/.md` (lowercase machine in YAML, uppercase in decision filenames). Records input sha256, invocation commit, native config lock hash, plan hash, rules, workloads and p5/mean/p95 finish per block. All read measurement/grid/estimate/I2 evidence, base/config/calibration and implementation inputs are hashed. i7's YAML factors and run encoder kwargs both use M1's T=320.

Missing measurements and TEST-labelled inputs refuse production derivation. `--bench` may be repeated or take multiple files; otherwise `results/a3/bench/*.json` is searched. msi/i7 require their own benchmarks; lab/mac require screen decisions and the Mac benchmark. Lab defaults to the committed A2 estimate. No missing speed or task choice is invented.

`python -m evodevo.extension amend3 check --machine X` re-derives from recorded paths and the original derivation commit, compares all three output files byte-for-byte, verifies input hashes and rebuilds the plan. Whitespace/comment edits, record/Markdown edits and changed inputs are refused. A generated design without its locked decision-record reference is refused. Derivation contains no timestamp.

## Plan rules

- Cache follows I2's equivalence PASS; shared invalid-below-valid ranking, population/offspring 15 and max over K. A3 re-evaluation champion selection prefers valid bodies even below the invalid sentinel.
- All plans carry dispatch cutoff `2026-12-18T18:00:00+05:30` and `p95_finish_before_stop`. In-flight work completes. A skipped first seed block prevents its second block; re-evaluation follows skipped sources.
- msi: UpStepper direct_v s0-4 (300, 1.2M, K2), then 10/champion at 1.2M with `SEED_BASE_REEVAL=20261101`, then Walker direct_v s0-4 (200, 1M, K1). Start November 28, 12:00 IST; 8 workers.
- lab: the E2 sequence for s5-9, then assigned E3 task, arms nca/rule_based/direct/direct_v, s0-2 then s3-4, 300 evaluations, screened budget/K. Start December 5, 18:00 IST; 18 workers.
- mac: assigned E3 task with the same arms/blocks/evaluations/budget/K, then five/champion at protocol budget. Starts re-evaluation only if every planned evolutionary phase actually completed strictly before December 14, 18:00 IST. Start November 29, 12:00 IST; 8 workers.
- i7: Walker 7x7, arms nca/rule_based/direct_v/direct, s0-2 then s3-4, evaluations/seeds from B18. M1 supplies T, mutation and generation-0 sampler. Start December 1, 12:00 IST; workers = benchmark-recorded physical cores minus two.
- Assignment uses Mac protocol seconds/training times K; common run counts cancel. Larger cost goes to Mac; alphabetical tie-break. Lab uses A2 Walker pool-busy seconds/utilization scaled by the Mac protocol-cost ratio. Bench protocol budgets must match planned/screened budgets.
- E3's full two-block p95 includes earlier machine work. A finish after December 16, 18:00 IST keeps block 1 only, then recomputes the forecast. Runtime separately enforces the hard stop.
- Projection conservatively assumes a distinct valid training in every evaluation slot, counts K/champion trainings, and uses `trainings*seconds/(workers*utilization) + half a training` for the tail. Bands are +/- max(10%, absolute A2 backtest error, 1.645*training_SD/mean), p5 floored at zero. These are modelled forecast bands. Decoder/rejection overhead is excluded; bench throughput is assumed to scale with worker count.
- Campaign IDs are a3-lab/msi/mac/i7; use them with the I5 launcher's required `--campaign-id`. Run keys/directories include grid_5/grid_7. Collision checks cover all four namespaces and all eight fallback/assignment combinations, reusing I3's `arm_stream_entropy`. Shared PPO/re-evaluation seeds remain intentional.

## Tests and checks

- Final `tests/extension/test_a3_i6b.py`: **33 passed**. Derive determinism; edits/changed inputs refused; synthetic assignment and registered task-family validation; B18 boundaries; block dependencies/skipping; Mac timing condition; negative valid champion; forecast readers; resume identity/retry history; fallback order; 200k task construction; tiny surrogate execution of every machine sequence including re-evaluation.
- Broader suite: **195 passed** (189.27 s). Grid settings, original extension invariance, I2 cutoff/cache declarations, A2 scheduler/resume/reports/stages, lock hashes, 5x5 grid bit identity and pinned pre-refactor real-PPO bit identity. Includes 26 earlier focused tests, so counts are not additive unique totals.
- Grid/launcher/dashboard integration: **29 passed** (47.08 s), including real 7x7 simulator/PPO smoke and grid-qualified paths.
- Earlier disk-exhausted attempts: **111 passed / 2 failed / 41 errors**, then **107 passed / 1 failed / 4 errors**, with failures/errors caused by ENOSPC. Removed only this turn's failed pytest-117 temporary directory. After more space became available, the complete retry passed. No campaign/M1 result was deleted or moved.
- CLI help, compilation and `git diff --check` passed. No repository-wide full suite was run. Tracked changes after tests were limited to intended edits; no test-rewritten tracked file needed restoration. Pre-existing untracked M1 logs were left untouched.

Original lock/plan hashes remain `e5c2aa7547d4e08e6e0dad9e57f5a6e928355b3c671606d867f7709b404af638` / `e50111cbefae4089462d81b33d79f38c1b97e302d3c8f63eed4f3fd052a55cd0`. A2 remains `4a0623d34ade109d25c9f4961de0a8e939897652e9f1d9d1289e89520d3534d3` / `ff8d339ee1f232eeab05eddafa5cbdc8fe8c2893c733a0028352ebe3c715c814`.

Environment: Mac arm64, Python 3.10.20, numpy 1.26.4, torch 2.14.0 (Mac build), SB3 2.9.0, Gymnasium 1.3.0, EvoGym 2.0.0 at f63c649c688adda1accad5f86731aad96606388a. No environment changes.

## R4 hunk classification

- `campaign/amend3.py`: optional design validation/builder/conditions are **NEW-PATH-ONLY**. Existing three-field normalization/hash unchanged.
- `campaign/plan.py`: A3 verification/routing/required record/sequence are **NEW-PATH-ONLY**. Grid-qualified keys are **NEW-PATH-ONLY** for explicit grids. Original/A2 have no grid_size and retain identical keys.
- `campaign/units.py`: A3 sequence lookup **NEW-PATH-ONLY**; old order unchanged.
- `campaign/amend2.py`: optional champion grid/valid-first parameters and A3 spec support **NEW-PATH-ONLY**. Default Champion key/selection unchanged. RunPlan-based phase directory construction **NO-OP** for original/A2.
- `campaign/scheduler.py`: directory construction **NO-OP** on legacy grids; dependencies/conditional stage rules **NEW-PATH-ONLY** behind A3 design.
- `campaign/dashboard.py`: path construction **NO-OP** for original/A2, **NEW-PATH-ONLY** for explicit grids.
- `campaign/a2_report.py`: A3 sources and stage-label branches **NEW-PATH-ONLY**.
- `campaign/milestone.py`: A3 unit/package routing and arm metadata **NEW-PATH-ONLY**; old source/path fallback **NO-OP**.
- `campaign/estimate.py`: new record-format and block timing readers **NEW-PATH-ONLY**; original/v2/A2 outputs unchanged.
- `campaign/dry_run.py`: A3 sequence/calendar **NEW-PATH-ONLY**; retained A2 string/sequence branch **NO-OP**.
- Evaluation, evolution, encoders, morphology, parallel and core code are untouched. Original/A2 configs/results unchanged.

## Deviations and open questions

Production 200k timing and 2M screening jobs were not executed in this implementation prompt. Production screen decisions and machine YAML/records will be generated by the commands when those measurements exist. Synthetic artifacts stayed in test temporary directories and cannot pass production verification.

The benchmark's 7x7 proxy transformation and conservative complete-measurement screening policy are disclosed above. Timings estimate those proxies rather than observed evolution workloads. Production finish dates, E3 choices and i7 B18 outcome await measured inputs. No unresolved implementation/test failure remains.
