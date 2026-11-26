# Amendment 3.1: pre-registration update to Amendment 3

**Date: 2026-11-25. Status: ACCEPTED, decided by Tejeshwar.**

This update is committed before (a) any run of the new experiments E2–E5 and (b) the analysis of E1 seeds 5–9. It is not edited afterwards. Any later change is a dated "Deviation from pre-registration (Amendment 3)" row in `docs/decisions.md`, as Amendment 3.0 requires. The machine-readable form is the `"3.1"` section of [a3_registration.json](a3_registration.json). Where this text and that section disagree, that is a defect to be recorded, not silently resolved.

**Relation to Amendment 3.0.** [AMENDMENT_3.md](AMENDMENT_3.md) (here "3.0") stays in force, and its text is kept unchanged. The top-level keys of `a3_registration.json` are the 3.0 record and are also unchanged. This update changes only the 3.0 rules it names below. Where it changes one, 3.1 applies and the 3.0 text stays for the record. Everything else in 3.0 applies as written. That includes its names (§0), its disclosure (§1), the direct_v arm (§2), the shared rules (§4) except the cutoff dates, the predictions (§5), the statistics (§6) and the verdict rules (§7).

**Disclosure.** The 3.0 disclosure still stands. The only outcome values used in this update are the Walker-v0 seeds 0–4 values in change 1. They come from the original campaign and were already known when 3.0 was written. No production direct_v run exists. The only direct_v runs so far are I7's REHEARSAL-labelled runs with tiny budgets (2,000 PPO steps), which are not data for any endpoint.

---

## Summary of changes

"SCIENTIFIC" marks a change to what is measured. Every other change is logistics: it changes where or when work runs, never what a run is.

| # | Kind | Change | 3.0 rules it replaces |
|---|---|---|---|
| 1 | **SCIENTIFIC** | E2 Walker-v0 direct_v: seeds 0–4 only | §3 E2 table, Walker-v0 row (seeds 0–9) |
| 2 | **SCIENTIFIC** | E3 runs both tasks under one priority order and per-block cutoffs | §3 E3 "Machine assignment" (all three bullets) |
| 3 | **SCIENTIFIC** | E4: seeds 0–2 and an all-or-nothing start gate. New cutoffs: E4 2026-12-19 18:00 IST, everything else 2026-12-18 18:00 IST | §3 E4 seeds, blocks and B18 "Seeds" column; §3 E3 dates 2026-12-16 and 2026-12-14; §4 hard stop for E4 |
| 4 | logistics | Machines: the Mac no longer runs experiments; executors lab, msi, acer, lenovo; no WSL2; initial allocation | §8 machine list; §3 E3 and E4 machine lines; §8 E2 split |
| 5 | logistics | Pooling across x86 machines | §8 "E3 each task on one machine", "E4 entirely on the i7", "mac never pooled" |
| 6 | logistics | Operations that cannot change results; CPU-time timeouts | — (new) |
| 7 | logistics | Work units with fixed IDs; ledger of moves | — (new) |
| 8 | logistics | Where screens run; screen decisions fixed for every machine | — (new; E3 screening rules unchanged) |

---

## 1. SCIENTIFIC — E2 Walker-v0 direct_v reduced to seeds 0–4

| Task | Arm, seeds | Evaluations | PPO steps | K | Champion re-evaluation |
|---|---|---:|---:|---:|---|
| Walker-v0 | direct_v, **seeds 0–4** | 200 | 1,000,000 | 1 | none (ceiling) |
| UpStepper-v0 | direct_v, seeds 0–9 (unchanged) | 300 | 1,200,000 | 2 (max) | unchanged: 10 trainings per champion at 1,200,000 steps, seeds `ppo_seed(20261101, k)` |

- **Comparators are unchanged:** E1's nca, rule_based and direct Walker-v0 runs, seeds 0–9 (10 runs per arm), read at evaluation 200. So each Walker-v0 pair is 10 runs against direct_v's 5. 3.0 §6 already allows unequal n for the exact Mann–Whitney test.
- **Endpoints, families, tests and verdict rules are unchanged** (3.0 §6–§7). The registered Walker-v0 endpoint is still evaluations to reach 10.0 (total and valid), plus best at evaluation 200.
- **Reason.** Walker-v0's final fitness is at a ceiling. Its registered endpoint (evaluations to reach 10.0) showed very large differences in seeds 0–4: direct took 56–229 evaluations and the developmental arms took 2–72. 5 runs against 10 can detect differences that large. For 5 against 10, the smallest exact two-sided p is 2 / C(15, 5) = 2 / 3,003 ≈ 0.0007, so a Holm-corrected p below 0.05 is reachable within E2's family of three pairs.
- **Decided before any direct_v data exists.**
- **The seeds 0–4 values behind the reason**, checked against this repo's copy of the original campaign `20260930T044002Z`. Here "evaluations to reach 10.0" is the evaluation count (`evals_spent`) of the first valid evaluation with fitness ≥ 10.0, over the full 300-evaluation runs:

  | Arm | seed 0 | seed 1 | seed 2 | seed 3 | seed 4 |
  |---|---:|---:|---:|---:|---:|
  | nca | 3 | 4 | 72 | 22 | 3 |
  | rule_based | 5 | 14 | 2 | 12 | 9 |
  | direct | not reached (best 8.947 in 300) | 112 | 56 | 202 | 229 |

  "direct 56–229" therefore covers the four direct seeds that reached 10.0. Within the 200 evaluations that E2 reads, direct seeds 0, 3 and 4 have not reached it.

---

## 2. SCIENTIFIC — E3 runs both tasks, in priority order

- **Tasks:** both slots run: carrying (Carrier-v0, fallback BeamToppler-v0) and pushing (Pusher-v0, fallback Pusher-v1). The candidates, fallback rule, screening, FLOOR and CEILING gates, D6 budget, D16 K and minimum-return record are unchanged (3.0 §3 E3).
- **Design:** 4 arms (nca, rule_based, direct, direct_v); 300 evaluations; target seeds 0–4, as block 1 (seeds 0–2) and then block 2 (seeds 3–4). Unchanged from 3.0.
- **Priority across all experiments**, highest first:
  1. E2 UpStepper-v0
  2. E2 Walker-v0
  3. Carrier block 1
  4. Pusher block 1
  5. Carrier block 2
  6. Pusher block 2
  7. E4

  "Carrier" and "Pusher" mean whichever task holds the slot after screening, so a fallback takes its primary's place in this list. *Reading:* the order decides which work goes first when machines are short, and which work goes without when time runs out.
- **Block start rule:** a block starts only if its projected p95 finish is before its cutoff (change 3). A block of seeds 3–4 starts only after the same task's block of seeds 0–2.
- **Replaced from 3.0:**
  - "The task with the larger projected cost runs on the mac, the other on the lab" (replaced by changes 4 and 5).
  - "A task whose projected p95 finish is after 2026-12-16 18:00 IST keeps block 1 only" (replaced by the block start rule and the 2026-12-18 cutoff).
- **Consequence for 3.0's conditional E3 re-evaluation** (Mac only, 5 trainings per champion, only if all runs finished before 2026-12-14 18:00 IST). Its only registered machine no longer runs experiments (change 4), and it is not in the priority list. Under 3.1 it therefore does not run. Its condition depended on time only, so this does not depend on any result. E3 is reported on its primary endpoint.

---

## 3. SCIENTIFIC — E4 seeds 0–2 and a start gate; new cutoffs

**E4** is still Walker-v0 at 7×7 with arms nca, rule_based, direct_v and direct, 1M PPO steps and K = 1. T, mutation and the direct_v generation-0 sampler still come from the grid study (`A3_GRID_DECISIONS.json`).

- **Seeds 0–2, as one block.** This replaces 3.0's seeds 0–4 in blocks 0–2 then 3–4.
- **Evaluations by rule B18:** multiplier up to 1.8 → 300 evaluations; above 1.8 → 200. The bands are unchanged. B18's "Seeds" column no longer applies: E4 uses seeds 0–2 in every band.
- **Start gate:** E4 runs only if all three seeds are projected (p95) to finish by 2026-12-19 18:00 IST. *Reading:* the projection is made when E4 would start. Otherwise E4 has no physics runs and scaling is reported from E5 alone. P7 is then reported as not tested: its comparison needs 7×7 physics runs.
- **5×5 references** are unchanged: E1 arms and E2 Walker-v0 direct_v at the same evaluation count. Under change 1, E2 Walker-v0 direct_v means seeds 0–4.

**Cutoffs:**

| Work | No new trainings dispatched after |
|---|---|
| E4 | **2026-12-19 18:00 IST** |
| Everything else (E2, E3, screens, re-evaluations) | **2026-12-18 18:00 IST** |

- Trainings already running at a cutoff finish (unchanged).
- The 3.0 E3 dates 2026-12-16 18:00 IST (block 1 only) and 2026-12-14 18:00 IST (Mac re-evaluation) no longer apply.
- **Results freeze on 2026-12-20** (unchanged). Unfinished runs are excluded and may resume later for the thesis (unchanged).

---

## 4. Machines

**The Mac no longer runs experiments.**

| Executor | CPU | OS |
|---|---|---|
| lab | Intel i7-14700K | Linux |
| msi | Intel i7-12650H | Windows 11, native |
| acer | Intel 13th-gen i7 | Windows, native |
| lenovo | AMD Ryzen 7 7840HS | Windows, native |

**WSL2 is not used.** Online-assessment proctoring flags the Hyper-V hypervisor that WSL2 needs. This replaces 3.0 §8's "msi (i7-12650H under WSL2)". 3.0's machine "i7" is not among the executors. *Reading:* E4's machine line "runs entirely on the i7" is replaced by the allocation below.

**Initial allocation** (units may later move under change 7):

| Machine | Work, in order |
|---|---|
| acer | E2 UpStepper-v0 direct_v seeds 0–3 and their re-evaluations |
| msi | Pusher screen; then E2 Walker-v0 direct_v seeds 0–4; then E2 UpStepper-v0 direct_v seed 9 and its re-evaluation |
| lenovo | Carrier screen; then Carrier blocks |
| lab (from about 2026-12-08, after E1) | E2 UpStepper-v0 direct_v seeds 4–8 and their re-evaluations; then Pusher blocks; then Carrier block 2 if lenovo cannot finish it; then E4 |

"Carrier" and "Pusher" mean the task that holds the slot after screening (change 2).

---

## 5. Pooling

- Runs of one experiment may come from several x86 machines: Intel or AMD, Linux or Windows. They are pooled.
- Each run's machine and OS are recorded. Per-machine results are also reported.
- An ARM machine may only take a whole task. So ARM runs are never pooled with x86 runs of the same task.
- **Replaced from 3.0 §8:** "E3: each task runs entirely on one machine", "E4: runs entirely on the i7", and "mac (ARM): its runs are never pooled with x86 runs of the same task" (now the whole-task rule above).
- **Kept from 3.0 §8:** the replay check against recorded lab evaluations (IDENTICAL or DIFFERENT; DIFFERENT still pools, is disclosed, and per-machine results are reported). *Reading:* it applies to every non-lab machine that contributes pooled runs. 3.0 named only msi because msi was its only non-lab x86 executor.
- Library versions follow AGENT_RULES R10, unchanged. Machine-specific builds are recorded.

---

## 6. Operations that cannot change results

These operations change only when a training runs, never its result:

- freeze, drain, stop and resume;
- the heat governor;
- rest breaks;
- day and night worker counts;
- battery pauses;
- auto-resume.

They may be used at any time and need no amendment.

- **Reason.** Training is deterministic given (run seed, k). An interrupted training is rerun from its start with identical results. A frozen training continues unchanged.
- *Reading:* "identical" here means on the same machine and build. Whether two machines give identical results is what the replay check (change 5) measures.
- **Timeouts use CPU time, not wall-clock time.** A frozen, paused or throttled training is therefore not timed out for the time it was not running.

---

## 7. Work units and offloading

- Every run and every re-evaluation is a unit with a fixed ID.
- Moving a unit between machines changes only where it runs, never what it is: not its task, arm, seed, grid, budget, K, settings or PPO seeds.
- Every move is logged in `docs/campaign_prep/a3/A3_LEDGER.json` with its date and reason.
- A moved unit's result enters the analysis like any other pooled run (change 5), under the machine that ran it.

---

## 8. Screens

- Each E3 screen runs on the laptop that runs that task (Carrier on lenovo) or on a free laptop (Pusher on msi).
- A screen's decisions are applied mechanically by the registered rules: fallback choice, FLOOR and CEILING, D6 budget, D16 K and minimum valid return. They are then fixed for every machine. For example, Pusher blocks that run on lab use msi's Pusher screen decisions.
- The screening procedure itself is unchanged (3.0 §3 E3).

---

## 9. Unchanged

- Everything in E1 (a2-production).
- H1, P1–P4, and the predictions P3', P5, P6 and P7.
- The direct_v arm (3.0 §2).
- E2 UpStepper-v0 (seeds 0–9, 300 evaluations, re-evaluation).
- E3's tasks, screening, gates, design and blocks.
- E4's task, grid, arms, PPO, K, B18 bands, and T and mutation source.
- E5.
- The ranking, cache and complete-runs rules (3.0 §4).
- The hard-stop rules other than the cutoff dates.
- The results freeze date.
- The statistics and verdict rules (3.0 §6–§7).
- The 5×5 mutation calibration.

## 10. Implementation status at this commit

This update is documentation only. At this commit the campaign code still implements 3.0's logistics, and must follow 3.1 before any production derivation. That covers machines, start dates, the 2026-12-16 and 2026-12-14 dates, the msi/lab split, E2 Walker-v0 seeds 0–9, E3 on mac and lab, E4 on the i7 with seeds 0–4, and wall-clock timeouts. Work-unit IDs and the ledger do not exist yet. The details are in [reports/F1.md](reports/F1.md).

## Logistics log

- **2026-11-26.** Under §6, block scheduling uses per-million-step bench timings scaled to the locked screen decisions and switches to the campaign's median journaled throughput after six completed trainings for the same task and grid.
