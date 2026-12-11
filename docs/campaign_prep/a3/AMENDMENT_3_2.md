# Amendment 3.2: pre-registration update to Amendment 3

**Date: 2026-12-08. Status: ACCEPTED.**

This update is committed before any direct_v training and any E3 production training. It is not edited afterwards. Any later change is a dated "Deviation from pre-registration (Amendment 3)" row in `docs/decisions.md`. The machine-readable form is the `"3.2"` section of [a3_registration.json](a3_registration.json). If this text and that section disagree, that is a defect to record, not to resolve silently.

**Relation to 3.0 and 3.1.** [AMENDMENT_3.md](AMENDMENT_3.md) (3.0) and [AMENDMENT_3_1.md](AMENDMENT_3_1.md) (3.1) stay in force with their text unchanged. 3.2 changes only the rules it names below.

**Disclosure.** E1 (a2-production) completed on 2026-12-07 at 13:24 IST. This update uses no E1 outcome value. The only outcome values it uses come from the two E3 screens, which train proxy and random bodies and never compare arms.

## Summary

| Item | Kind | Change | Replaces |
|---|---|---|---|
| a | record | Screen outcomes: Pusher-v0 runs; the carrying slot has no task | — |
| b | logistics | lab-1 runs all of E2; lab2 runs E3; laptops run no production units | 3.1 §4 and §8 (machines) |
| c | **SCIENTIFIC** | Core and extension tiers; new cutoffs; results freeze 2026-12-30 | 3.1 §3 (cutoffs and freeze) |
| d | **SCIENTIFIC** | E3 evaluations per run set by a capacity rule (150–300) | 3.1 §2 (300 evaluations, blocks) |
| e | **SCIENTIFIC** | E4 (7×7) withdrawn | 3.0 §3 E4; 3.1 §3 |
| f | **SCIENTIFIC** | direct_v gets the post-run stages a2's arms have | 3.0 §3 E2 and 3.1 §1 (no Walker re-evaluation) |
| g | logistics | Sources of projections and CPU-time limits | — |
| h | logistics | Pusher falls back to lab-1 if lab2 has not launched by 2026-12-12 12:00 IST | — |
| i | logistics | Priority order | 3.1 §2 (priority) |
| j | logistics | acer and lenovo configs superseded | — |

Every SCIENTIFIC item also has a row in `docs/decisions.md`.

## a. Record: the screens

Both outcomes follow the registered rules mechanically and are not revisited. **Values recorded from the screen reports; zip import pending.**

| | S-Pusher | S-Carrier: Carrier-v0 | S-Carrier: BeamToppler-v0 |
|---|---|---|---|
| Machine, locked (IST) | msi, 2026-12-04 17:20 | acer, 2026-12-05 16:48 | same screen (fallback) |
| **Outcome** | **Pusher-v0 selected** | **failed** | **failed** |
| PPO steps (D6) | 1,100,000 | 1,500,000 (capped) | 700,000 |
| K (D16) | 1 | 1 | 1 |
| FLOOR gate | passed | passed | passed |
| CEILING gate | passed | **failed** | **failed** |
| Best proxy / best random body | 7.5777 / 6.1715 | 6.018 / 6.224 | 2.676 / 2.472 |
| Minimum valid return | 4.850e-12 | −2.533 | 0.263 |
| Decision sha256 | `8f766be4…2a084` | `fdfad5ec73a6cbe5…c93` | same file |

Sources: `S-Pusher_SCREEN_REPORT.md` Appendix A; `S-CARRIER-RESULT.md` §2 and §5.

- **The carrying slot has no task.** P5 is not tested. The 20 Carrier units are `not_run` (reason: no task passed its gates). *Consequence:* the H1 stance (3.0 §7) names UpStepper and Carrier as the tasks where structure matters; only UpStepper remains.
- **Both screens go in the E3 appendix**, with this disclosure: the Carrier-v0 CEILING decision rested on one random body, within one training-noise SD of the threshold (6.224 against 5.417; SD about 1.30).
- **The decision zips are still on the laptops.** Plans are derived from the values above. `amend3 import-decisions` stops if a zip does not match these values and sha256 prefixes. The import is required before E3's analysis, not before its launch.

## b. Logistics: machines

| Machine | Runs | Why |
|---|---|---|
| `lab` (lab-1: i7-14700K, Ubuntu, 18 workers) | all of E2 | It is a2's machine, so every comparison with a2 stays on one machine |
| `lab2` (x86, Windows host; experiments in WSL2 Ubuntu) | E3 Pusher-v0, all four arms of each seed, seed by seed | One machine per comparison |
| `msi`, `acer`, `lenovo` | no production units | They overheated and their throughput is too low |

Evidence for the laptops: on msi, turbo off with 4 workers was the only setting that met both the heat and the CPU-time limits, and its benchmark was 1.3–1.45× too optimistic (`S-Pusher_SCREEN_REPORT.md`); acer runs 1 worker in its normal settings (`S-CARRIER-RESULT.md`). 3.1's "WSL2 is not used" applied to the laptops and does not apply to lab2.

## c. SCIENTIFIC: tiers and cutoffs

| Tier | Work | Rule for starting |
|---|---|---|
| **Core** | E2 UpStepper-v0 direct_v s0–4 and E2 Walker-v0 direct_v s0–4 (200 evaluations), each with its post-run stages; E3 Pusher-v0 s0–4, all four arms | p95 finish by **2026-12-25 18:00 IST** |
| **Extension** | E2 UpStepper-v0 direct_v s5–9 with its post-run stages | p95 finish before **2026-12-29 18:00 IST** |

- **Hard stop for new trainings: 2026-12-29 18:00 IST.** Trainings already running finish.
- Only complete runs enter the analysis. **Results freeze on 2026-12-30.**
- *Reading:* a tier's date decides whether a unit starts. A unit that has started may dispatch trainings until the hard stop.

## d. SCIENTIFIC: E3 capacity rule

Evaluations per run = the largest multiple of 15, at most 300, whose p95 projection finishes all 5 seeds × 4 arms by the core cutoff, using the E3 machine's measured throughput.

- **Floor: 150.** Below it, E3 is reported from the screen only.
- The number is the same for every arm and seed. It is computed once, at E3 launch, then recorded and locked (`amend3 capacity`).
- **5 seeds per arm is fixed.** With 5 against 5, the smallest exact two-sided Mann–Whitney p is 2/252 = 0.0079, below Holm's 0.05/6 = 0.0083. With 4 against 4 it is 2/70 = 0.029 and no pair can pass.

## e. SCIENTIFIC: E4 (7×7) withdrawn

The NCA at 7×7 is chaotic: at the calibrated sigma, 86% of children are unchanged (`reports/F10.md` §7). Its 12 units are `withdrawn`. Scaling is reported from E5 only, and P7 is not tested.

## f. SCIENTIFIC: post-run stages for direct_v

direct_v gets every post-run stage that a2's arms have on the same task, with a2-production's rules. They were read from its manifest and records.

| Task | Stage | Units | Trainings per champion | PPO steps | Seeds | Label |
|---|---|---|---:|---:|---|---|
| UpStepper-v0 | re-evaluation | R-UpStepper-direct_v-s0…s9 | 10 | 1,200,000 | `ppo_seed(20261101, k)` | registered (3.0) |
| UpStepper-v0 | 2× robustness | B-UpStepper-direct_v-s0…s9 | 3 | 2,400,000 | `ppo_seed(20261201, k)` | **EXPLORATORY** |
| Walker-v0 | re-evaluation | R-Walker-direct_v-s0…s4 | 10 | 1,000,000 | `ppo_seed(20261101, k)` | **EXPLORATORY** |
| Walker-v0 | 2× robustness | B-Walker-direct_v-s0…s4 | 3 | 2,000,000 | `ppo_seed(20261201, k)` | **EXPLORATORY** |

- An invalid champion is recorded and not trained, as in a2.
- **Limit of the Walker-v0 comparison:** direct_v's champions come from 200-evaluation runs; a2's come from 300-evaluation runs.

## g. Logistics: projections and CPU-time limits

- Projections use journal throughput where it exists (lab-1: the a2-production journal), otherwise bench × 1.45.
- CPU-time limits come from the executing machine's measured cost, never from a laptop screen.

## h. Logistics: Pusher fallback

If lab2 has not launched E3 by **2026-12-12 12:00 IST**, the 20 Pusher units move to lab-1. They run after the E2 core and before the UpStepper extension. The capacity rule is applied on lab-1's throughput at that moment, and the move is logged in the ledger.

## i. Priority

1. E2 UpStepper-v0 core
2. E2 Walker-v0 core
3. E3 Pusher (seed by seed)
4. E2 UpStepper-v0 extension

## j. Superseded configs

`campaign_a3_acer.yaml` and `campaign_a3_lenovo.yaml` are superseded. `amend3 check` and the launchers refuse them. *Reading:* `campaign_a3_msi.yaml` and `campaign_a3_acer_r2.yaml` are refused too, because their screens are done and their other units have moved.

## Unchanged

Everything in E1; H1, P1–P4, P3′ and P6; the direct_v arm; E2's tasks, evaluations, PPO settings, K and comparators; E5; the ranking, cache and complete-runs rules; the statistics and verdict rules.

## 3.2a (logistics): lab2 runs native Windows (2026-12-11)

Logistics only. No unit, seed, budget, evaluation count, K, arm or rule of 3.0–3.2 changes.

- **Platform.** lab2 runs E3 natively on Windows 11 (launch profile `windows`) instead of WSL2 Ubuntu (b). Reason: lab2 runs native Windows: no admin, WSL impossible. The account has no administrator rights, so WSL2 cannot be installed. `LAUNCH_PROFILES["lab2"]` is now `windows`. The registered `MACHINES` entry in `A3_UNITS.json` still reads `"os": "Linux"`: it is left as registered, so the catalog stays byte-identical. lab2's derived record copies that entry, so its `machine_os` also reads Linux. The real OS is recorded by its `campaign_spec.design.launch_profile` (`windows`) and by each run's own machine and OS record (3.1 §5).
- **Records.** lab2's record was re-derived. Only `campaign_spec.design.launch_profile` (wsl → windows), and with it the plan hash, the commit and the input hashes changed. Its queue, units and lock hash are unchanged. lab's record was re-derived with an identical plan hash and lock hash; only its commit and input hashes changed. lab-1's own checkout is unaffected and is not pulled while a3-lab runs.
- **EvoGym.** lab2 uses the PyPI `evogym 2.0.0` cp310 win_amd64 wheel (sha256 `e2c27e78f2bf90c151b8a7737d2ddfda6fbded74ac799fa8e4c84f7d51764c63`), installed with `--no-deps` and pinned by hash. Building from source was not possible without administrator rights: there is no Windows SDK and no CMake. Every non-compiled file in the wheel is byte-identical to `external/evogym` at `f63c649` (1,188 files, including all 28 simulator C++ sources). The compiled `.pyd` is unverified.
- **Replay.** `amend3 replay-check --subset walker` on lab2 is **DIFFERENT**: largest |Δ| = 0.6942704456014326 (nca/Walker-v0/s0/e0: 6.6149764302390395 on lab2, 7.309246875840472 recorded) over the three Walker-v0 evaluations (the other two: nca/Walker-v0/s0/e285 0.015695408175815828, rule_based/Walker-v0/s0/e135 0.009887953769066371). Disclosed under 3.1 §5. On lab2 itself the same evaluation is IDENTICAL run to run (two runs of nca/Walker-v0/s0/e0, bit-identical fitness 6.6149764302390395, also equal to the replay-check's own value).
- **E3 has no cross-machine comparison.** All 4 arms × 5 seeds run on lab2. E3 units must never be split between lab2 and another machine. If lab2 fails mid-campaign, unfinished E3 runs resume on lab2 only; otherwise E3 is reported from its complete runs. The 2026-12-12 fallback (h) applies only if lab2 has not launched at all.
- **Operations (3.1 §6).** Without administrator rights there is no temperature task. lab2's governor uses `heat_fallback: alert_only`, the same worker count by day and night, and no rest breaks, so there is no duty-cycle fallback. Its installer runs with `-NoAdmin`, and every task dot-sources `C:\evodevo\env.ps1`. These settings decide only when trainings run.
- **Power throttling (LAB2-W2).** Windows 11's power throttling (EcoQoS) held lab2's hidden BELOW_NORMAL workers to about 0.4 core each (22 workers on the 8 E-cores, 35 % total CPU). Since LAB2-W2 every low-priority Windows process of a campaign (workers, scheduler, watchdog) explicitly opts out (SetProcessInformation, ProcessPowerThrottling), giving each worker a full core (measured 0.40 -> 1.00). It changes only how fast a process runs, never what it computes. A first 16-minute calibration wave that ran throttled is kept as a record and not used for throughput.
