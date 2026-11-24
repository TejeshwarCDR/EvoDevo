STATUS: PASS

# I6a — grid-study and replay-check

Implemented on `amend3`, using AGENT_RULES.md, AMENDMENT_3.md §3 E5 and §8, and CODE_MAP k/m/n/p. No campaign launched, no original result changed, no push. Full E5 and the original-budget replay trainings remain for M1/run machines as requested.

## Files changed

- `evodevo/extension/{__main__,amend3,a3_io,grid_study,replay_check}.py`: command routing, deterministic JSON/provenance, E5 measurements, one-time fixture builder, portable loader and single-threaded worker-equivalent replay.
- `evodevo/encoders/rule_based/encoder.py`: explicit `extended_horizon=False` option. Opt-in trajectories apply the existing synchronous one-step interpreter incrementally and expand exact detected cycles, permitting T=400 and the +5 shift without clipping the endpoint. Default development/readout is unchanged.
- `evodevo/experiments/{grid_settings,benchmark}.py`: refuse non-deployable smoke/failed decisions; enable the extended rule horizon for larger-grid T>105; consume direct_v's recorded generation-0 sampler. Read explicit per-arm mutation records, retaining the identical direct/direct_v encoder-parameter contract and older base-encoder records.
- `tests/extension/test_a3_{grid_study,replay_check}.py`, `tests/experiments/test_a3_grid_settings.py`: determinism, loader corruption, exact worker-task construction, thread counts, per-seed comparisons, batch-validation parity, trajectory parity, frozen full-precision settings and decision safety.
- `tests/fixtures/a3_replay_reference.json`: frozen four-evaluation fixture.
- `docs/campaign_prep/a3/{A3_GRID_DECISIONS.json,A3_GRID_DECISIONS.md,MAC_ORIGINAL_COPY_MANIFEST.json}` and this report.
- `.gitignore`: generated E5 raw data/figures stay local under `results/a3/grid_study/`, as on run machines. They were written, not committed.

## Grid study

Command run here:

```sh
.venv/bin/python -m evodevo.extension amend3 grid-study --sizes 5,7,9,11 --n 200 --out results/a3/grid_study --workers 4
```

The full command with `--n 10000` uses 10,000 random genomes per arm/size, 2,000 valid parents for displacement and calibration, 2,000 fresh verification parents, 2,000 horizon genomes, and 50 walks of 1,000 mutation steps. Seeds are derived from integer domain tags for size, arm, stage and replicate; worker scheduling and requested size order do not affect scientific JSON.

The smoke automatically scales those auxiliary counts: 10 parents, 10 horizon genomes, one 50-step walk, and a 2,000-consecutive-rejection cap. Its larger-grid settings are `SMOKE_PENDING_M1` and cannot build a campaign config, even where an individual calibration passes. T values from this small sample (7:160, 9:330, 11:220) are diagnostics only. At N=5, PASS means the frozen settings were asserted, not that a full calibration study was performed.

Raw samples, serialized parents, displacement distributions/histograms, walk coverage, horizon shift outcomes/equivalence, calibration probes/verification and morphology metrics are in `grid_{5,7,9,11}.json` and `study.json`. Four composite figures are in `figures/`; the 5×5 figure was visually inspected. Measured seconds, including direct_v seconds per valid generation-0 genome, are in `timing.json`. All recorded input/raw-file hashes were verified against the final files.

5×5 settings are asserted against today's benchmark resolution at full precision: T=100, rule_based W=6, NCA W=50; direct/direct_v p=0.15353558052434457, rule_based p=0.07785310734463277, NCA sigma=0.03045437279788335. They are not changed by the study. The smoke's ten-parent mean displacements were direct 2.9, direct_v 3.0, rule_based 4.0 and NCA 10.1 cells: too small a sample to close the scientific calibration item; M1 supplies that estimate.

For larger grids, the original NCA and rule-based selection functions are reused, with fixed deployed windows and candidate T in steps of 10 through 400. Their original data-derived fallback thresholds remain explicit. The shared horizon is the maximum of the two selections; no passing candidate is reported as `NO_HORIZON_PASSES`. The original early shifted-window behavior is retained: NCA's T=50 negative shifts have shorter available history and emit the existing warning. T=400,+5 is fully developed, never endpoint-clipped.

Mutation fitting uses the original ten-point sweeps, interpolation, up to six secant probes and fresh-seed verification, with the requested fixed target 2.5±0.5 cells. Larger grids can require parameters below the original 5×5 floor, so additional ten-point ranges extend downward by decades, at most sixteen times (through float64 precision); every extension is recorded. Valid random parents are shared across parameter probes, with separate independent verification and displacement-audit streams. direct and direct_v share the fit of their identical one-draw encoder operator, preserving Amendment 3 §2; direct_v's accepted-child displacement and rejection cost are also measured independently. Failed verification, missing parents and unbracketed targets yield no deployable mutation settings.

Random-genome statistics use the encoder prior before filtering for every arm. Failure counts overlap. Fill and actuator fraction use total area, with an additional occupied-area actuator fraction; compactness is occupied/bounding-box area; symmetry compares material IDs including empty cells; entropy uses nonempty materials. Growth reach reports both all random bodies and valid bodies. Walks include the initial valid body, advance through invalid genotypes for unfiltered arms, and retry the same parent for direct_v. Genome bits follow D3's combinatorial description length and 32-effective-bit NCA assumption, with fixed-length 64-bit storage also recorded.

Direct rejection is batched with a flood-fill gate verified against `validate_body` at every grid size. Generation-0 cost targets 15 valid genomes in the full study and records censored attempts explicitly; the full 1e7-failure cap can select the disclosed EvoGym fallback. A smoke with zero accepted samples cannot make that fallback decision. Calibration never substitutes an EvoGym prior when the registered random-parent prior is too sparse.

## Replay fixture and Mac copy

Source: `results/campaign/20260930T044002Z`, the complete original-campaign archive identified in CODE_MAP p. No missing-archive clarification was needed. The inventory hashes every file, including ancillary files: **28,776 files, 4,293,490,106 bytes**. It records the **lab** as the reference and the user-reported **43,036-byte Mac excess**; no lab inventory was available to independently verify the difference. This total covers the entire campaign directory, not only the `reference.run_bytes` subset in old cost estimates.

| Evaluation | Generation | K | Recorded per-seed fitness |
|---|---:|---:|---|
| nca / Walker-v0 / seed 0 / evaluation 0 | 0 | 1 | 7.309246875840472 |
| nca / Walker-v0 / seed 0 / evaluation 285 | 19 (last) | 1 | 10.573227118977229 |
| rule_based / Walker-v0 / seed 0 / evaluation 135 | 9 | 1 | 10.568924333943869 |
| direct / UpStepper-v0 / seed 0 / evaluation 28 | 1 | 2 | 0.6954235952330237; 0.7030023413499293 |

All are valid, uncached and completed. Each records genome, body, original resolved config, run/evaluation identity, PPO seeds, exact timesteps, evaluation episodes, full float repr, run-log file/line/sha256 and each training-log file/line/sha256. The loader decodes each genome under its archived config and verifies its body and seed derivation without requiring the source archive on another machine. All four source lines and five training records were independently checked against their original source files and hashes.

```sh
python -m evodevo.extension amend3 replay-check --subset walker --out results/a3/replay_walker.json
python -m evodevo.extension amend3 replay-check --subset all --out results/a3/replay_all.json
```

Replay creates fresh `PPOTask`s and calls the same `evaluate_ppo_task` as a campaign worker: no cache or saved-policy reuse. The CLI configures numeric-library threads before imports; Torch intra/inter-op threads are explicitly one. Output prints IDENTICAL/DIFFERENT and the largest per-seed absolute difference for every evaluation, plus machine/library/thread/EvoGym-commit information. Numerical differences do not fail the pooling gate; training errors return exit 1. ARM macOS is explicitly informational. Original-budget replay training was not run here; dispatch and comparison were verified with controlled evaluator results in tests.

## Tests run

- Final focused run: `tests/extension/test_a3_grid_study.py tests/extension/test_a3_replay_check.py tests/experiments/test_a3_grid_settings.py`: **63 passed**. Includes byte-identical scientific/decision JSON across serial and spawned workers, and asserts no torch/EvoGym/Gymnasium/SB3 imports in the grid-study subprocess.
- Broader regression run: benchmark/grid settings/profile/lock hashes; rule encoder/readout/resolved-config/odd-grid tests; all evolution and evaluation tests; original extension invariance; a2 plan; real-PPO cache equivalence; grid config; encoder-isolation checks: **411 passed, 3 failed** (386.37 s). The three failures are exactly documented ENV_MAC.md group A: `test_only_a_test_labelled_config_may_skip_the_config_check`, `test_launch_checks_pass_for_production_on_this_machine`, `test_installed_versions_equal_the_recorded_ones_on_this_machine`. Each reports Mac `torch==2.14.0` versus lab `2.14.0+cpu`; no code or environment was changed to suppress them. All bit-identity and invariance tests passed.
- Manual checks: fixture source provenance and inventory totals; final raw/input sha256 verification; CLI help; `git diff --check`; composite figure inspection.
- After testing, tracked changes were limited to this prompt's intended edits. No test-rewritten tracked file required restoration. No repository-wide full-suite run was performed.

Original lock/plan hashes remain `e5c2aa75…af638` / `e50111cb…55cd0`; a2-production remains `4a0623d3…534d3` / `ff8d339e…5c814`.

Environment: macOS 27.0.1 arm64, Python 3.10.20, numpy 1.26.4, torch 2.14.0 (Mac build), stable-baselines3 2.9.0, gymnasium 1.3.0, EvoGym 2.0.0 from `f63c649c688adda1accad5f86731aad96606388a`.

## R4 hunk classification

- `rule_based/encoder.py` constructor: **NO-OP** on legacy calls (new flag defaults false). New fixed-T and trajectory branches: **NEW-PATH-ONLY**, explicitly opted in for the study or larger-grid T>105. Legacy trajectory/decode code and interpreter semantics remain unchanged; parity tests compare every time index and readout at N=5,7,11.
- `experiments/grid_settings.py`: **NEW-PATH-ONLY**, used only for N other than 5. Handles study status, extended horizon, explicit per-arm mutation and generation-0 sampler decisions.
- `experiments/benchmark.py`: **NEW-PATH-ONLY**, generation-0 override is reached only for a sampler arm on a larger grid. Legacy and explicit 5×5 resolution is unchanged.
- `extension/__main__.py`: **NEW-PATH-ONLY**, explicit `amend3` dispatch. All other implementation is in new modules; shared evaluation, evolution, morphology, core, parallel and campaign code is untouched.

## Deviations and open questions

- Per the requested Mac smoke, the committed larger-grid records are pending M1, not final scientific decisions. The open 5×5 calibration item requires the full 2,000-parent audit; smoke means above do not resolve it.
- Timing JSON is intentionally separate from deterministic scientific JSON: elapsed seconds cannot be byte-identical across runs. All scientific JSON determinism checks exclude only `timing.json`.
- Parameter-range extensions and reuse of direct's identical one-draw fit for direct_v are disclosed above. Neither changes the target, deployed 5×5 settings, mutation operators, fitness-blind criterion or validity prior.
- M1 must inspect insufficient-parent counts and independent calibration verification. Very sparse direct priors can exhaust the bounded rejection probe; the implementation reports this instead of inventing calibration values or changing the parent distribution.
- Lab-versus-Mac archive differences remain unverified without the lab inventory. Original-budget replay outcomes remain unmeasured here and must be disclosed on the run machines.
- The decision record's commit is the HEAD at invocation (the parent I5 commit); source sha256 values identify the actual implementation used while preparing this commit. Full M1 runs will record the committed implementation HEAD.
