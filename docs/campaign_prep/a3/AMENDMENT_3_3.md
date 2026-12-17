# Amendment 3.3: pre-registration update to Amendment 3

**Date: 2026-12-15, 15:39 IST. Status: ACCEPTED.**

This update is committed before any Walker-v0 direct_v seed 5–9 training, before any E3 champion re-training, and before E3 (`a3-lab2`) finished. It is not edited afterwards. Any later change is a dated "Deviation from pre-registration (Amendment 3)" row in `docs/decisions.md`. The machine-readable form is the `"3.3"` section of [a3_registration.json](a3_registration.json). If this text and that section disagree, that is a defect to record, not to resolve silently.

**Relation to 3.0–3.2.** [AMENDMENT_3.md](AMENDMENT_3.md) (3.0), [AMENDMENT_3_1.md](AMENDMENT_3_1.md) (3.1) and [AMENDMENT_3_2.md](AMENDMENT_3_2.md) (3.2, with its note 3.2a) stay in force with their text unchanged. 3.3 only adds the units and rules below. Nothing registered earlier changes.

**Disclosure.** See item d.

## Summary

| Item | Kind | Change | Replaces |
|---|---|---|---|
| a | **SCIENTIFIC** | E2 Walker-v0 direct_v seeds 5–9, with a pre-specified secondary analysis | 3.1 §1 seeds (0–4 only), for seeds 5–9 only |
| b | **SCIENTIFIC**, EXPLORATORY | E3 Pusher-v0 champion re-evaluation and 2× robustness | — |
| c | logistics | E4 stays withdrawn; laptops run nothing; E5 follow-ups are analysis only | — |
| d | disclosure | When this amendment was committed | — |

Each SCIENTIFIC item also has a row in `docs/decisions.md`.

## a. SCIENTIFIC: E2 Walker-v0 direct_v seeds 5–9

Five more direct_v runs on Walker-v0. Every setting is that of seeds 0–4:

| Setting | Value (as seeds 0–4) |
|---|---|
| Evaluations per run | 200 |
| PPO steps per training | 1,000,000 |
| K | 1 (max) |
| Seeding | each run seeded by its own seed, as seeds 0–4 |
| Cache rule | unchanged (on iff the I2 equivalence passed) |
| Ranking rule | unchanged (3.0 §4: invalid below valid, ties to the lowest evaluation index) |
| Post-run stages | those of seeds 0–4 under 3.2 f: re-evaluation (10 trainings at 1,000,000 steps, `ppo_seed(20261101, k)`) and 2× robustness (3 trainings at 2,000,000 steps, `ppo_seed(20261201, k)`), both **EXPLORATORY** |

Units: `U-`, `R-` and `B-Walker-direct_v-s5`…`s9`.

- **Machine and order.** lab-1 (`lab`) only. The units run in their own campaign, `a3-lab-wx` (`campaign_a3_lab_wx.yaml`). It launches only after the E2 extension (E2 UpStepper-v0 direct_v seeds 5–9 with its post-run stages) has completed. The launcher refuses `a3-lab-wx` until the `a3-lab` manifest says complete.
- **Dates.** A unit starts only if its p95 finish is before **2026-12-29 18:00 IST**. No new training starts after 2026-12-29 18:00 IST (the 3.2 c hard stop). Only complete runs enter the analysis.
- **Analysis.**
  - *Primary, unchanged:* direct_v seeds 0–4 against E1 seeds 0–9 (3.1 §1).
  - *Secondary, pre-specified:* direct_v seeds 0–9 against E1 seeds 0–9. It uses the primary's tests (exact Mann–Whitney U with unequal n, A12 with bootstrap CIs), endpoints and wording rules. Holm runs over the same family of three pairs (nca, rule_based and direct, each against direct_v), corrected on its own. The secondary is reported beside the primary.
  - *If the two disagree,* the primary governs.
  - *If seeds 5–9 do not all complete,* the secondary is reported as not run.

## b. SCIENTIFIC, EXPLORATORY: E3 Pusher-v0 champion re-evaluation and 2× robustness

Every E3 run (4 arms × seeds 0–4, Pusher-v0) gets the two post-run stages a2's arms have. The rules are a2-production's own. They are read from its manifest (config hash `ff8d339e…c814`, read-only), as 3.2 f did.

| Stage | Units | Trainings per champion | Budget multiple | PPO steps | Seeds | CPU-time limit |
|---|---|---:|---:|---:|---|---|
| re-evaluation | R-Pusher-<arm>-s0…s4 | 10 | ×1 | 1,100,000 | `ppo_seed(20261101, k)` | the run phase's limit |
| 2× robustness | B-Pusher-<arm>-s0…s4 | 3 | ×2 | 2,200,000 | `ppo_seed(20261201, k)` | the run phase's limit ×2 |

The task budget (×1) is S-Pusher's 1,100,000 steps (3.2 a). The run phase's CPU-time limit is the one `amend3 capacity` locked for `a3-lab2`. It is read from the `a3-lab2` manifest at launch.

- **Champion.** The milestone definition under the 3.0 §4 ranking rule: the evaluation with the highest fitness, invalid below valid, ties to the lowest evaluation index.
- **Invalid champion.** Recorded with `training_attempted` false and not trained, as in a2-production.
- **Machine and conditions.** lab2 only, in a stand-alone campaign `a3-lab2-post` (`campaign_a3_lab2_post.yaml`, source `a3-lab2` under `results/campaign`). It launches only if both hold:
  - `a3-lab2` has completed with 0 failures: every run complete and 0 infra failures;
  - its p95 finish, projected from measured throughput, is before **2026-12-29 18:00 IST**.

  The same hard stop applies.
- **Champions lock.** At launch the campaign resolves the champions and writes `champions.lock.json` once. The lock holds the source records' sha256 and each champion's genome and body hashes, never a fitness. A resume refuses a changed source record.
- **Label.** EXPLORATORY. Not part of any confirmatory family.

## c. Logistics

- E4 (7×7) stays withdrawn (3.2 e).
- The laptops (msi, acer, lenovo) run nothing (3.2 b).
- E5 follow-ups are analysis only; no training.

## d. Disclosure

This amendment was committed after the E2 Walker-v0 core run phase ended at 2026-12-15 15:33 IST and before any of its results were viewed; its re-evaluation stage was running (started 2026-12-15 15:33 IST) and its robustness stage had not started; a3-lab2 had not finished. Source: the `a3-lab` manifest's phase status, read at 2026-12-15 15:39 IST; no fitness was read.

No Walker-v0 direct_v or E3 Pusher-v0 result had been viewed when this amendment was committed (Tejeshwar).

## Unchanged

Everything in E1; H1, P1–P4, P3′ and P6; the direct_v arm; E2 UpStepper-v0 and Walker-v0 seeds 0–4 (units, settings, stages and tiers); the primary analysis of E2 Walker-v0; E3's runs (arms, seeds, capacity rule, families and tests); the ranking and cache rules; the statistics and verdict rules; the hard stop (2026-12-29 18:00 IST) and the results freeze (2026-12-30).
2026-12-17: implementation note ANALYSIS_NOTE_A3_3a.md (no change to any registered element).
