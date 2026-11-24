# Amendment 3: pre-registration of experiments E2–E5

**Date: 2026-11-25. Status: ACCEPTED, decided by Tejeshwar.**

This amendment is committed before (a) the final analysis of Walker-v0 and UpStepper-v0 seeds 5–9 and (b) any run of the new experiments E2–E5. It is not edited afterwards. Any later change is a dated "Deviation from pre-registration (Amendment 3)" row in `docs/decisions.md`. The machine-readable form is [a3_registration.json](a3_registration.json). Where this text and the JSON disagree, that is a defect to be recorded, not silently resolved.

It builds on, and does not replace:
- [docs/final_decisions.md](../../final_decisions.md): H1 and P1–P3 (D1), and the D-rules.
- [docs/decisions.md](../../decisions.md): the pre-registered analysis plan of 2026-09-27.
- [docs/analysis-protocol.md](../../analysis-protocol.md): the statistics protocol.
- [PREREGISTRATION_EXT.md](../ext/PREREGISTRATION_EXT.md) with Amendments 1 and 2: D6-ext, D16-ext, exploratory P4, and the a2-production design.
- [A2_DECISIONS.md](../ext/A2_DECISIONS.md) / `A2_DECISIONS.json`: the generated Amendment 2 decision record.

---

## 0. Names used here, and the repo's names

Where the repo already has a name for something, that name is used and the mapping is given here.

| In this amendment | Repo name / definition | Note |
|---|---|---|
| E1 | Campaign `a2-production` (Amendment 2; plan hash `ff8d339e…815`). For Walker-v0 and UpStepper-v0, Amendment 2 pools its seeds 5–9 with seeds 0–4 of the original campaign `20260930T044002Z` (config hash `e50111cb…cd0`). | "E1's runs" of Walker-v0/UpStepper-v0 seeds 0–9 therefore means original-campaign seeds 0–4 plus a2-production seeds 5–9, as Amendment 2 (d) defines. |
| E2–E5 | New in this amendment | Not the same as the roadmap's experiments E0–E3 (`docs/evodevo-implementation-roadmap.md`), which are earlier, different experiments. |
| arms nca, rule_based, direct | arm ids `nca`, `rule_based`, `direct` | Same as the repo. `rule_based_monotone` is not run in any new experiment. |
| direct_v | new arm id `direct_v` | No repo name exists yet. |
| evaluations | `eval_budget`, counted in genomes (one genome = one budget slot, however many PPO seeds it is trained with; D15) | |
| K | `ppo_seeds`, with `ppo_seed_aggregation: max` | |
| PPO steps | `ppo_timesteps` | |
| P(EMPTY)=0.6, each other material 0.1 | `DirectEncoder.empty_prob = 0.6`; the other four materials (RIGID, SOFT, H_ACT, V_ACT; ids 1–4) share the remaining 0.4 equally | `evodevo/encoders/direct/encoder.py` |
| per-cell redraw p | `DirectEncoder.mutation_rate`: each cell is redrawn with probability p from the same material distribution (a redraw can return the old value) | Calibrated 5×5 value 0.1535 (`results/mutation/mutation_calibration_raw.json`) |
| valid body | `morphology/validate.py` `validate_body`: at least 3 non-empty cells, one 4-connected component, at least one actuator (material 3 or 4) | |
| invalid fitness −10 | `sentinel_fitness = -10.0` | |
| shared pipeline | `evolution/ea.py` `EvolutionRun` (`propose`/`tell`) and `evolution/eval_bookkeeping.py` `EvaluationTracker` | |
| A2 re-evaluation PPO seed base | `SEED_BASE_REEVAL = 20261101`; seeds `ppo_seed(20261101, k)` (`campaign/amend2.py`) | |
| protocol budget | the task's `ppo_timesteps` (UpStepper-v0 1,200,000) | |
| champion | the milestone definition (Amendment 2 (g)): the evaluation with the maximum recorded fitness, ties to the lowest evaluation index, read under the ranking rule of §4 | |
| proxy bodies | the extension preflight's "representative bodies" (`extension/preflight.py` `build_bodies`; PREREGISTRATION_EXT §3) | |
| FLOOR gate, "the extension preflight's non-learning test" | D6-ext's `non_learning` branch (`extension/rules.py` `decide_budget`): fewer than 2 qualifying bodies (2M fitness ≥ 10% of the best body's, best > 0) | |
| registered D6 rule (cap 1.5M) | D6-ext (`decide_budget`; `BUDGET_CAP = 1_500_000`) | |
| D16 rule | D16-ext as amended by Amendment 1 (`decide_seeds`; 4 repeats, unbiased max-of-2 variance) | |
| noise repeats | B5x (`NOISE_REPS = 4`, seeds `ppo_seed(20261016, r)`) | |
| learning curves to 2M | B4x (`CURVE_SEED = 20261015`, checkpoints every 100,000) | |
| episode return | a genome's fitness on one deterministic evaluation episode of a trained controller | |
| cache | `cache_enabled`; a hit still consumes one budget slot (`CACHE_CHARGING_POLICY`) | unchanged |
| valid evaluations | `evals_valid_cumulative` (P6 dual-counter) | |
| T | `dev_steps` | |
| centre seed | `init_condition: center_seed` (`core/initial_conditions.py` `CenterSeed`: one SOFT cell at `[rows // 2, cols // 2]`, 0-indexed) | At 7×7 this is row 3, column 3. |
| T-shift-stability criterion | `analysis/t_primary_unified.py` (`results/T_PRIMARY_UNIFIED.md`) | |
| open calibration item | The 5×5 mutation calibration was run at `dev_steps = 20` with NCA at `fixed_t`/10 readout, while the campaign deploys `dev_steps = 100` with mode-of-window readouts (CODE_MAP item n; I0 open question 4) | |
| genome size in bits | D3's capacity analysis | |
| H1, P1–P3 | `docs/final_decisions.md` D1 | |
| P4 | PREREGISTRATION_EXT §7.6 (exploratory) | |
| P3', P5, P6, P7 | new predictions (§5) | "P6" and "P7" are also roadmap step names (the P6 dual counter, the P7 random-search decomposition). In this amendment they always mean predictions. |
| machines mac, msi, lab, i7 | names as in AGENT_RULES R8 and ENV_MAC.md | |

---

## 1. Motivation and disclosure

Seeds 0–4 showed two confounds in the primary endpoint:

1. **Validity.** direct spends about 72% of its budget on invalid bodies.
2. **The number of distinct trainings.** Search fitness follows how many distinct bodies were trained. On ObstacleTraverser-v1, champion re-evaluation removed the only significant search difference.

**Disclosure.** Before this amendment was written, the authors had seen interim ObstacleTraverser-v1 seeds 5–9 values and interim direct validity outcomes.

**No change to E1.** No a2-production setting, endpoint or test changes.

---

## 2. New arm: direct_v (validity-filtered direct)

- **Same as direct:** genome, decoder, random-genome distribution (P(EMPTY)=0.6, each other material 0.1) and mutation (per-cell redraw with probability p).
- **Validity filter, added in the shared pipeline:**
  - Generation 0 keeps the first 15 valid random genomes (15 = `population_size`).
  - An invalid child is discarded, and the same parent is mutated again.
  - After 10,000 failures, a new parent is drawn uniformly. "Uniformly" here is read as the pipeline's existing parent rule: uniform among the survivors (`ea.py`).
- **Discarded draws** are never simulated and never use budget. Their count is logged and reported.
- **Precedent.** This mirrors EvoGym's baseline practice of sampling only connected bodies with an actuator.
- **Purpose.** It removes the validity confound and gives about as many distinct valid trainings as nca.

---

## 3. Experiments

### E2: ablation

| Task | Arm, seeds | Evaluations | PPO steps | K | Champion re-evaluation |
|---|---|---:|---:|---:|---|
| UpStepper-v0 | direct_v, seeds 0–9 | 300 | 1,200,000 | 2 (max) | 10 trainings per champion at the protocol budget (1,200,000), seeds `ppo_seed(20261101, k)` |
| Walker-v0 | direct_v, seeds 0–9 | 200 | 1,000,000 | 1 | none (ceiling) |

**Comparators.** E1's nca, rule_based and direct runs of the same task and seeds, read at the same evaluation count (UpStepper-v0 300, Walker-v0 200). For UpStepper-v0 also E1's re-evaluated champions.

**Note on 200 evaluations.** 200 is not a multiple of 15, so a 200-evaluation run ends with a 5-offspring generation (15 + 12 × 15 + 5), by the existing last-batch truncation in `ea.py`. Reading E1 at evaluation 200 means best-so-far over its first 200 evaluations.

### E3: new task family

**Candidates.**

| Slot | Primary | Fallback |
|---|---|---|
| carrying | Carrier-v0 | BeamToppler-v0 |
| pushing | Pusher-v0 | Pusher-v1 |

A fallback is screened only if its primary fails. A fallback task inherits its primary's prediction (§5).

**Screening** uses proxy bodies only, never arm comparisons:
- learning curves to 2M;
- noise repeats;
- 12 random valid bodies per task.

**Gates.**
- **FLOOR:** the extension preflight's non-learning test.
- **CEILING:** at the chosen budget, the best random body reaches at least 90% of the best proxy body.

**Settings.**
- **PPO budget:** the registered D6 rule (cap 1.5M).
- **K:** the D16 rule.
- **Minimum return:** record the minimum valid episode return per task.

**Design.**
- Arms: nca, rule_based, direct, direct_v.
- Seeds 0–4, run as block 1 (seeds 0–2), then block 2 (seeds 3–4).
- 300 evaluations.

**Machine assignment.**
- The task with the larger projected cost runs on the mac, the other on the lab.
- A task whose projected p95 finish is after 2026-12-16 18:00 IST keeps block 1 only.
- **Mac only, conditional re-evaluation:** 5 trainings per champion, run only if all runs finished before 2026-12-14 18:00 IST. The condition depends on time only.

**Rationale for manipulation tasks.** D2 (`final_decisions.md`) rejected manipulation tasks for the original second task, because a changed controller problem would confound the morphology comparison. E3 is a separate experiment with its own claims:
- Claims are per task.
- The action interface is unchanged.
- The observation adds object terms (n+6), just as the locomotion tasks already add orientation and terrain terms. In EvoGym's code this is `6 + num_robot_points`, where `num_robot_points` (the n here) is the size of the robot's point-mass position array; Walker-v0 is n+2.
- Encoding comparisons that mix EvoGym locomotion and manipulation tasks have precedent: Pigozzi, Camerota Verdù and Medvet, "How the Morphology Encoding Influences the Learning Ability in Body-Brain Co-Optimization", GECCO 2023.
- Carrier-v0 and Pusher-v0 are standard in recent co-design work.

**Reporting.** Every screened task, pass or fail, is reported in an appendix.

### E4: scaling

- **Task and grid:** Walker-v0 at 7×7 (odd grid; centre seed at row 3, column 3).
- **Arms:** nca, rule_based, direct_v, direct.
- **Seeds:** 0–4, in blocks 0–2 then 3–4.
- **PPO:** 1M steps, K=1.
- **Evaluations, by rule B18 from the i7 benchmark** (7×7/5×5 per-training cost multiplier):

  | Multiplier | Evaluations | Seeds |
  |---|---:|---|
  | up to 1.8 | 300 | 0–4 |
  | 1.8 to 2.8 | 200 | 0–4 |
  | above 2.8 | 200 | 0–2 only |

  Neither the benchmark nor the rule's code exists in the repo yet.
- **T and mutation at 7×7** come from the fitness-blind grid study (not yet in the repo):
  - T by the original T-shift-stability criterion;
  - mutation recalibrated to 2.5 changed cells (±0.5) for every arm.
- **direct_v generation-0 sampler:** rejection sampling if it needs at most 1e7 draws per valid genome; otherwise EvoGym's random-robot sampler (disclosed). That sampler is `evogym.utils.sample_robot`. It is itself a rejection sampler, with default relative weights (0.6, 0.2, 0.2, 0.2, 0.2), which is P(EMPTY) = 0.375 after normalisation. It draws from Python's `random` module, and it checks connectivity and an actuator but not the 3-voxel minimum.
- **5×5 references:** E1 arms and E2 Walker direct_v at the same evaluation count.
- **Other grid sizes:** larger grids get no physics (they are covered by E5). 10×10 is excluded (no centre cell).

### E5: encoding study, no physics

Grid sizes 5, 7, 9, 11. Per arm:
- random-genome validity and failure reasons;
- distinct valid bodies;
- mutation displacement at the deployed readout: mean, median, distribution, neutral share. This closes the open calibration item;
- coverage along mutation random walks;
- prior structure of random valid bodies: fill, compactness, symmetry, material entropy, actuator fraction;
- growth reach;
- direct_v draws per valid genome;
- genome size in bits.

**Exploratory, after the data exist:**
- matched-valid and matched-distinct-body curves;
- a lottery-ticket null: the expected best of n draws from each arm's own random valid bodies;
- compute-matched curves;
- parent–child fitness correlation.

---

## 4. Shared rules

- **Ranking.**
  - Every valid body ranks above every invalid body. Invalid fitness is still stored as −10.
  - In analysis, a run with no valid body takes the worst rank in its family.
  - Precondition: no valid evaluation in existing data scored below −10. This is checked on the Mac and again on the lab with the full data. If it holds, the rule is a no-op on existing data.
- **Cache.** On in all new experiments if the equivalence test passes (identical genomes, fitness and survivors with cache on and off). Off otherwise.
- **Complete runs only.** A run enters the analysis only if it used its full evaluation budget.
- **Hard stop.**
  - No new trainings are dispatched after 2026-12-18 18:00 IST. In-flight trainings finish.
  - A block whose projected p95 finish is later is not started.
  - Results freeze on 2026-12-20. Unfinished runs are excluded and may resume later for the thesis.

---

## 5. Predictions

- **P3' (Walker-v0):** direct_v reaches fitness 10.0 in about as few evaluations as nca and rule_based. That is, the developmental speed advantage on Walker is validity. (P3' is related to P3; P3 itself is unchanged.)
- **P5 (Carrier-v0):** nca ≥ direct_v; rule_based lowest (uniform blocks cannot hold the box).
- **P6 (Pusher-v0):** nca ≈ direct_v (little structure needed).
- **P7 (7×7):** the nca-versus-direct_v gap (A12) in evaluations-to-target and best-at-evaluation grows from 5×5 to 7×7.
- A fallback task inherits its primary's prediction.

---

## 6. Statistics

- **Unit:** the run.
- **Families:** per task, and per grid size.
  - E2: {nca vs direct_v, rule_based vs direct_v, direct vs direct_v}, Holm within the family.
  - E3 and E4: Kruskal–Wallis over 4 arms, then 6 pairs with Holm.
  - E1 families unchanged.
- **Tests:** exact Mann–Whitney, unequal n allowed.
- **Effect size:** A12 with bootstrap 95% CI (reported) and 90% CI (used for wording).
- **Wording:**
  - "very large effect ruled out" only if the 90% CI lies inside [0.25, 0.75];
  - otherwise "no detectable difference at this sample size";
  - never "equivalent".
- **Status:** E3 and E4 (n = 5) are secondary.
- **Endpoints:**
  - primary: best fitness at the evaluation budget;
  - E2 UpStepper-v0 secondary: re-evaluated champion mean;
  - Walker-v0: evaluations to reach 10.0 (total and valid), and best at evaluation 200;
  - all experiments (exploratory): best at matched valid-evaluation count.

**Relation to the analysis protocol.** `docs/analysis-protocol.md` §1 registered a normal-approximation p-value, because scipy is absent. For E2–E5 this amendment registers the exact test. The current milestone code (`campaign/milestone.py` `_mann_whitney`) enumerates exactly only when C(n_a + n_b, n_a) ≤ 100,000. For E2's 10 vs 10, C(20, 10) = 184,756, so an implementation is still needed. E1's tests are unchanged.

---

## 7. Verdict rules, per task

The same rules apply to rule_based vs direct_v (replace nca with rule_based throughout).

- **V1, prior beyond validity:** nca vs direct_v A12 ≥ 0.71 on the primary endpoint with Holm p below 0.05. On UpStepper-v0, also the re-evaluated A12 ≥ 0.64 in the same direction.
- **V2, validity only:** nca vs direct A12 ≥ 0.64, and nca vs direct_v A12 between 0.36 and 0.64.
- **V3, prior hurts:** direct_v vs nca A12 ≥ 0.71 with Holm p below 0.05.
- **V0, otherwise:** inconclusive at this sample size (report the CIs).

**The paper's stance on H1** is the pattern across tasks:
- V1 where structure matters (UpStepper, Carrier), with V2 or V0 elsewhere, supports H1's conditional form.
- V2 everywhere refutes its mechanism.
- V3 anywhere is reported as evidence against H1.

---

## 8. Machines and pooling

- **x86 machines:** lab (i7-14700K) and msi (i7-12650H under WSL2).
- **E2:** seeds 0–4 run on msi and seeds 5–9 on lab, and are pooled. A replay check against recorded lab evaluations gives IDENTICAL or DIFFERENT. DIFFERENT still pools (no systematic bias); it is disclosed, and per-machine results are also reported.
- **E3:** each task runs entirely on one machine.
- **E4:** runs entirely on the i7.
- **mac (ARM):** its runs are never pooled with x86 runs of the same task.
- **Versions:** library versions as recorded (AGENT_RULES R10); machine-specific builds recorded.

---

## 9. Unchanged

- Everything in E1 (a2-production).
- H1, P1–P4.
- The shared pipeline semantics, other than the ranking rule (a no-op on existing data).
- The 5×5 mutation calibration.
