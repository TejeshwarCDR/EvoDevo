STATUS: FAIL — legacy operational behavior changes, launch fairness/version gaps, an incorrect screening budget, a cutoff race, and incomplete validity-aware analysis prevent sign-off.

# I8 — Independent review of amend3

Reviewed on 2026-11-25 (Asia/Kolkata), at `2c35dd0707e74e024ceea9a0f3e58f58448c0cce`, against `origin/main...amend3` (merge base `076dbe2a3f5fba4af0a55db5bf03eda990f382dc`). Read AGENT_RULES.md, AMENDMENT_3.md, CODE_MAP.md and I0, I0b, I1–I5, I6a, I6b and I7; also consulted M1 and the generated grid decisions. Findings distinguish existing-data identity from guarantees over every allowed input. A successful hash check does not establish unchanged operational behavior.

## Files changed

Only `docs/campaign_prep/a3/reports/I8_REVIEW.md`. No source, test, configuration, environment or result was changed. Existing untracked `results/a3/` files were left alone. No production campaign was launched; tests used temporary tiny-budget schedulers. No external notifications were sent, and nothing was pushed.

## Blockers

**B1 — The new event system changes legacy campaigns and can block their scheduler.** `evodevo/campaign/scheduler.py:145`, `:566`, `:390`; `evodevo/campaign/events.py:145`, `:160`, `:224`; `evodevo/campaign/mirror.py:192`; `evodevo/campaign/launch_checks.py:18`. Every scheduler constructs/starts CampaignEvents, including a plan without amendment3 and the lab's old `ntfy_topic_url` file. That URL now disables the old scheduler AlertManager's ntfy channel and routes notices through different messages/retry semantics; legacy runs gain event/heartbeat/progress files, sensor/log scans and a 20-second exit flush. Mirror exclusions and local-config validation also apply globally. These are BEHAVIOURAL legacy hunks, even though the fitness/genome tests pass. Furthermore, `emit` appends on the scheduler thread under `_file_lock`; `unit_end`/`drained` scan run logs synchronously. The guard catches exceptions, not blocking. A probe holding `_file_lock` left `unit_start` blocked until release. Queue-full callbacks can also perform synchronous journal writes (`ntfy.py:105`, `:113`). **Suggested fix:** explicitly opt the event system, new validation/routing and mirror policy into A3; retain the original legacy notifier. Queue the complete event/journaling/progress work with nonblocking submission and bounded shutdown, including drop reporting. Keep the a2 production checkout pinned; use a separate checkout for the read-only legacy watchdog.

**B2 — “No valid fitness below −10” is insufficient for identical selection.** `evodevo/evolution/ea.py:24`, `:96`, `:180`; `docs/campaign_prep/a3/AMENDMENT_3.md:188`. For an invalid incumbent at −10 followed by a valid candidate at −10, the old stable sort returns ids `[0,1]`, the new sort `[1,0]`; with mu=1 the survivor changes. This is a BEHAVIOURAL legacy possibility under the stated precondition, not just for values below −10. Existing local data have no equal-or-below case, so their selections remain identical. **Suggested fix:** record the contradiction as a dated amendment defect/clarification: the identity precondition must exclude valid fitness **at or below** the sentinel. Recheck the full live lab logs before any legacy resume on this code. Preserve valid-first ranking for A3; do not silently weaken that registered rule to preserve sentinel ties.

**B3 — Generated A3 plans bypass the strong direct_v fairness gate and are not checked against derivation at launch.** `evodevo/campaign/plan.py:233`; `evodevo/campaign/amend3.py:157`; `evodevo/extension/a3_derive.py:251`, `:488`. The design branch returns before `check_fairness`. `build_plan` only compares ExperimentConfig objects to neighboring runs, infers arm identity rather than passing it, and never compares direct_v encoder kwargs to direct. A single-arm E2 phase gets no pairwise check at all. `verify_record` checks input hashes and a config lock that explicitly excludes `campaign_encoder_kwargs`; it neither re-derives nor checks the stored plan_hash. Probe: change direct_v `empty_prob` to 0.1 in matching YAML/record copies; lock remains identical and `CampaignPlan.from_benchmark` accepts the altered plan. The separate `check` command rejects it, but launch does not call that command. TEST mode was used only to permit synthetic measurements; the same verification code handles PRODUCTION. **Suggested fix:** make production launch verify the canonical re-derivation/plan hash, and validate every named arm plus its resolved kwargs against its registered base, including single-arm phases. Also bind cache policy, phase/run metadata and grid decisions to the derived design, rather than trusting mutually edited output files.

**B4 — Normal A3 launches do not enforce or record the x86 version gate.** `scripts/campaign/run_a3_campaign.sh:117`, `:140`; `evodevo/campaign/a3_launch.py:86`; `evodevo/campaign/scheduler.py:1012`; `evodevo/campaign/amend2.py:485`. The version check exists in the optional `--dry-run` checklist. Actual launch invokes only the scheduler's `--check-only`; its version check returns `([], {})` for A3 because `plan.amendment2` is absent (confirmed by probe). A fresh or resumed msi/lab run can therefore use different scientific libraries without refusal; its launch record lacks A3 installed-version evidence. **Suggested fix:** run an A3 version/architecture/machine check in the shared real launch/resume checks and persist its observations. Require the exact lab versions on x86; allow only recorded Mac builds on ARM and prevent an ARM run from acquiring a pooled x86 identity. Re-run the check on every launch, even following a successful dry run.

**B5 — E3 CEILING screening uses the wrong training budget.** `evodevo/extension/a3_measure.py:244`, `:259`, `:293`; `docs/campaign_prep/a3/AMENDMENT_3.md:115`. The 12 random bodies always train at 500,000 steps and are compared to proxies at the chosen D6 budget (500k–1.5M). The amendment says the best random body must reach 90% of the best proxy **at the chosen budget**. A body below the threshold at 500k but above it at 1M incorrectly lets the primary task pass, changing the fallback, assignment and subsequent experiment. Disclosure in I6b is not an approved amendment deviation. **Suggested fix:** train the random bodies at `budget.ppo_timesteps`, key/validate resume records by that budget, and regenerate screen decisions and dependent plans. Any alternative requires a dated pre-registration deviation before screening.

**B6 — A3 milestone endpoints/champions still rank invalid sentinels above worse valid bodies.** `evodevo/campaign/milestone.py:349`, `:408`, `:449`; `evodevo/analysis/aggregate.py:90`; `evodevo/evolution/eval_bookkeeping.py:195`; `evodevo/campaign/amend3.py:128`. A3 now routes through the old milestone code, which uses numeric cummax/idxmax and the old per_seed_finals. For `[invalid −10, valid −20]`, the primary final is −10 and the exported best body is invalid. An all-invalid run can outrank a valid negative-return run, contradicting §4. Re-evaluation uses valid-first champions (`amend2.py:125`), so the same campaign can export and re-evaluate different champions. **Suggested fix:** add an A3-specific validity-aware endpoint/champion/curve path, carrying an explicit no-valid marker that receives the worst family rank. Use the same validity/fitness/evaluation-index key for all A3 exports. Keep the legacy analysis path and recorded −10 sentinel unchanged.

**B7 — Omitting grid_size bypasses odd-grid and decision requirements.** `evodevo/core/config.py:111`; `evodevo/morphology/validate.py:77`; `evodevo/evaluation/ppo_runner.py:151`; `evodevo/experiments/benchmark.py:523`. `grid_shape=(6,6)` or `(7,7)` with `grid_size=None` constructs successfully. The newly wired validation then accepts a structurally valid body on that shape. Encoder construction and low-level EA therefore permit an even grid or an undeclared larger grid using old mutation/readout defaults. Probes returned valid=True for both shapes without grid_size. Explicit `grid_size=6` is correctly refused, and normal derive emits explicit grids; that does not enforce the public pipeline invariant. **Suggested fix:** require legacy shape exactly (5,5) when grid_size is absent on a training config; require explicit odd grid_size and authoritative per-size settings for larger-grid experiment entry points. Retain shape-generic low-level analysis utilities where needed, with explicit analysis-only contracts.

**B8 — The pool shutdown fix is a legacy behavioral change.** `evodevo/parallel/worker_pool.py:682`. Starting the executor manager thread when eager workers have received no task changes stop-before-first-dispatch behavior for any campaign, including original/A2 plans. It fixes a hang, but is not NO-OP or inherently A3-only as I7's training-only classification suggests. **Suggested fix:** scope this lifecycle change to an explicit A3 pool option, preserving legacy behavior under this review's rule, or obtain a separately recorded exception to R4 before broadening the fix. Do not describe a reachable legacy hang fix as a no-op.

**B9 — Dispatch cutoff is checked once per refill, not per submission.** `evodevo/campaign/scheduler.py:402`. The clock guard surrounds a while loop that submits multiple tasks. If time crosses the cutoff during the first submit, the next task is still dispatched. A fake pool advancing the clock after its first submission produced dispatch epochs `[99.0,101.0]` with cutoff 100.0, without running any PPO. This differs from the already disclosed case of work queued *before* the cutoff. **Suggested fix:** check stop/cutoff before taking each next dispatch item and immediately before submission, with safe rollback/requeue if an item was reserved. Keep tasks submitted before cutoff eligible to finish and journal normally.

## Should-fix

**S1 — Daily summaries are only deduplicated within one watchdog incarnation.** `evodevo/campaign/watchdog.py:113`, `:360`, `:385`. Two watchdogs reading the same state can both send the same local date; a probe produced two sends at 18:00. State is persisted after network delivery, leaving a restart window too. **Suggested fix:** enforce a singleton/locked state outside the campaign directory, persist the claimed date safely, and define retry/idempotency semantics. Under a single healthy process, the configured-zone 18:00 scheduling, sleep catch-up and restart tests pass; exact once delivery across HTTP acknowledgement loss is not currently guaranteed.

**S2 — --state-file can break the watchdog's read-only contract.** `evodevo/campaign/watchdog.py:107`, `:121`, `:409`. The override may name a file inside the campaign directory, including a result or manifest; saving overwrites that path. A scratch campaign accepted `state_path=<campaign>/manifest.json` and wrote it. Default state placement is correctly outside the campaign. **Suggested fix:** resolve symlinks and reject state files within the campaign tree (and collisions with watched inputs); keep all writes in the external watchdog-state directory.

**S3 — Two existing checks remain red after I6a.** `evodevo/encoders/rule_based/encoder.py:118`, `:301`, `:346`; `tests/encoders/_contract_checks.py:156`; `tests/analysis/test_readiness_check.py:21`. The new constructor flag is omitted from describe(), and the deliberate one-step interpreter call fails the P1 literal-iteration check. Both failures reproduced. **Suggested fix:** record extended_horizon when opted in, keep legacy describe bytes unchanged, and adapt the contract check narrowly for an omitted false compatibility flag, with positive coverage for true. Teach the readiness check to distinguish this deliberate synchronous single-step primitive from a hard-coded experiment horizon. Do not disable either check wholesale.

**S4 — The derivation source lock is incomplete for scientific execution.** `evodevo/extension/a3_derive.py:442`. It hashes campaign, core and encoder modules but not evolution (including samplers), evaluation, parallel, morphology or fairness. Changing those files after derive can pass its input checks while changing acceptance, seeds, selection, PPO execution or fairness. **Suggested fix:** record and verify the full relevant source closure or an explicit execution tree identity, plus measured environment provenance, on both machines and every resume. Preserve historic segments in the manifest instead of overwriting their identity.

**S5 — Sampler deviations need formal resolution before claiming an exact match.** `evodevo/evolution/samplers.py:54`, `:233`, `:276`; `docs/campaign_prep/a3/AMENDMENT_3.md:159`; `docs/decisions.md:88`. The 1,000-parent-repick hard stop is absent from §2; the runtime gen0 fallback is also available at 5×5, although the registered distribution exception is E4. EvoGym's weights yield 3/7 empty, while the immutable amendment says 0.375; the implementation mirrors the distribution with NumPy rather than calling the named Python-random sampler. I3 discloses these, but no dated Amendment 3 defect/deviation row resolves them. The offspring cap is astronomically unlikely at deployed 5×5 settings, yet it is an extra rule. **Suggested fix:** record an explicit resolution without editing the accepted amendment, gate the prior-changing fallback to the registered experiment/grid decision, and make exhaustion a clearly recorded incomplete run. Keep direct/direct_v's one-draw mutation identical; accepted-child displacement need not equal the unfiltered operator's calibration.

**S6 — Some drain paths omit final records.** `evodevo/campaign/scheduler.py:683`, `:764`. A resumed campaign draining at unit start has no loaded active runs, so `_drain` writes no run_final.json for its incomplete runs. This is already observed in I7. The completeness loader's log fallback avoids admitting them as complete. **Suggested fix:** enumerate the started unit's runs and write final records from checkpoints/logs without proposing or training anything.

## Nits

**N1 — Per-run duration is phase duration.** `evodevo/campaign/scheduler.py:393`. Every run-complete event uses `time.time() - phase_started_at`, including resume downtime and time before that run's first dispatch. **Suggested fix:** track active per-run elapsed time or label this explicitly as elapsed block time.

**N2 — “Trainings done” also counts cache hits and invalid genomes.** `evodevo/campaign/progress.py:141`, `:172`. The internally documented upper-bound slot accounting is consistent, but notification wording can be read as actual PPO work. Skipped units also leave a completed campaign below 100%. **Suggested fix:** label this as planned training slots settled, show actual journaled PPO trainings separately, and state skipped work explicitly.

**N3 — watch-state failures can end the watcher.** `evodevo/campaign/watchdog.py:387`. `_save_state` runs outside the tick exception handler in finally, so disk/full/permission errors terminate the independent observer. It does not affect the scheduler process. **Suggested fix:** catch/report state-write errors and retry while clearly warning that deduplication persistence is unavailable.

## Requested checks and evidence

1. **Hunks:** all 118 default-context diff hunks in the seven requested module directories are classified individually below. BEHAVIOURAL legacy hunks are blockers under the requested rule; “NO-OP for training” was not accepted as a substitute for operational invariance.
2. **direct_v:** the normal registered rejection/offspring path uses DirectEncoder unchanged, retains the first 15 valid gen0 genomes, retries the same survivor parent, and uniformly repicks after 10,000 failures. Rejections precede Candidate construction and never reach tracker, PPO task construction or budget counters. Its per-arm SeedSequence is separate from legacy `default_rng(seed)` and never reseeds a global RNG; PPO still uses `ppo_seed(run_seed,k)`. These mechanics and resume/RNG/kwargs checks passed. Exact-match qualifications: B3 and S5.
3. **Ranking:** valid fitness strictly above −10 gives the same ordering and stable ties as before, provided invalid results carry the sentinel. Equality is B2. Independently replayed the available original campaign: 40 logs, 8,813 valid evaluations, minimum −2.6674825699883513, 800 survivor sets, zero differences; stale local A2: 30 logs, 3,754 valid evaluations, minimum −2.5999825583749043, 413 survivor sets, zero differences. Neither copy has valid fitness <=−10. This is not evidence about unseen live lab evaluations.
4. **Cache:** run-local body hashes include shape/dtype/bytes; task, PPO steps, evaluation episodes, K and run seed are fixed within that cache. PPO/env construction resets from task.seed, which depends only on (run seed,k), never on evaluation identity. On successful deterministic trainings, a cache hit therefore returns the same aggregate and per-seed values, with no EA RNG draw. `record_result` increments the budget unconditionally, including hits; in-batch duplicates also settle a slot. Cache equivalence is about successful execution, not a promise that independent infrastructure/timeouts fail identically. Real-PPO cache checks are recorded under Tests.
5. **N×N:** all nine legacy lock hashes and plan hashes independently match I2, including original plan `e50111cbefae4089462d81b33d79f38c1b97e302d3c8f63eed4f3fd052a55cd0` and A2 `ff8d339ee1f232eeab05eddafa5cbdc8fe8c2893c733a0028352ebe3c715c814`. Explicit odd grids use the decision loader; 7 is PASS with T=320, windows 50/6, and recorded mutation. 9/11 are CALIBRATION_FAILED and refused. Missing entries/settings and explicit even sizes are refused. Omitted grid_size remains the B7 escape.
6. **Notifications/watchdog:** HTTP delivery has bounded queues, retry/backoff and exception isolation; a slow sink does not directly block dispatch through HTTP. End-to-end nonblocking is nevertheless false (B1). Watchdog imports are stdlib-only, default campaign reads are read-only, zoneinfo scheduling targets 18:00, and normal restarts preserve the local summary date. See S1/S2/N3 for limits. Routine run events, progress and daily summaries honor the strict boolean `summary_include_fitness`; tests cover both settings. No new routine fitness exposure was found. Legacy monitor notifications remain a separate operational channel.
7. **derive:** repeated derivation from the same files/commit is deterministic (no current timestamp); check byte-compares YAML/JSON/Markdown. Assignment sorts protocol seconds × K descending for Mac, alphabetical on ties. B18 uses <=1.8: 300/s0–4; <=2.8: 200/s0–4; >2.8: 200/s0–2. E2 seeds split msi 0–4/lab 5–9; E3/E4 blocks are 0–2 then 3–4; dependencies prevent block 2 after a skipped block 1. E3 projected p95 after Dec 16 18:00 IST removes block 2, including earlier lab work in the forecast. Runtime rejects blocks whose now+p95 exceeds Dec 18 18:00 IST; Mac re-evaluation requires actual phase completion strictly before Dec 14 18:00 IST. Search PPO seeds are unchanged; E2 champion seed base is 20261101 with 10 retrainings. B3/B5/B9 prevent blanket sign-off on the rules despite these passing normal cases.
8. **Pooling/a2:** x86 replay DIFFERENT is explicitly poolable under §8; ARM/x86 same-task pooling is forbidden. CPU pinning differences affect throughput and do not alone prove unequal scientific outcomes. Actual x86 versions and replay outcomes were not measured here; B4/S4 leave substantive pooling/provenance gaps. No legacy config/calibration or result was modified, but adopting amend3 in a live a2 checkout would introduce B1/B2/B8, potentially including newly spawned/replacement workers importing different code. A separate checkout is required to avoid that leak.

## Tests run

- Focused regression command: `.venv/bin/python -m pytest -q -p no:cacheprovider` over `tests/core/test_a3_grid_size.py`, all `tests/evolution`, direct_v fairness, grid settings, lock hashes, original extension invariance, A2 plan/scheduler, scheduler resume, A3 campaign/localcfg/notify/watchdog, I6b/rehearsal/replay checks, encoder contract and readiness checks. **513 collected: 504 passed, 5 failed, 4 skipped (217.36 s).** Three failures are the documented Mac `torch 2.14.0` versus x86 `2.14.0+cpu` checks; two are S3. Pinned real-PPO pre-refactor identity and the five-arm grid bit-identity tests passed. Four scheduler/dashboard skips require unavailable psutil.
- Additional real-PPO/grid run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/campaign/test_a3_cache_equivalence.py tests/campaign/test_a3_direct_v_campaign.py tests/evaluation/test_a3_grid_env.py tests/encoders/test_a3_odd_grids.py tests/extension/test_a3_grid_study.py`: **83 passed (292.58 s)**. This includes both cache on/off equivalence runs, 60/60 valid direct_v evaluations and champion re-evaluation, real 7×7 PPO, encoder isolation, odd-grid invariants and grid-study determinism.
- Empty-pool lifecycle check: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/parallel/test_worker_pool.py -k shut_down_before_any_task`: **2 passed, 11 deselected (1.72 s)**. The fix works; its unguarded legacy reach remains B8.
- Across these disjoint selected tests: **589 passed, 5 failed, 4 skipped**. All five failures are identified above; no failure was suppressed by changing the environment or source.
- Independent read-only checks: **9/9 lock hashes and 9/9 plan hashes match** the I2 table. Historical superseded/TEST configs were built with explicit audit-only allow_superseded/allow_test_record options; no production refusal was removed. **1,213/1,213 local legacy survivor sets identical**, with counts above.
- Scratch probes (temporary directories only): sentinel equality changes ordering; omitted grid_size accepts 6/7; numeric analysis picks invalid −10 over valid −20; matching YAML/record kwargs edits pass launch validation while failing derive check; A3 version launch checks return empty; an event call blocks on its file lock; a legacy plan emits a new event file; two watchdogs send the same date twice; an in-campaign state override writes there; and a refill submits after cutoff. These reproduce failures, not passing assertions of the desired contract.
- No repository-wide full suite was rerun. Test artifacts used temporary directories; tracked-file status was checked after test runs and before commit. No tracked file required restoration.

## Deviations from the prompt

None in the authorized report-only work. The immutable amendment's sentinel equality and sampler arithmetic/rule discrepancies are reported for explicit resolution, not guessed away. No code fix or generated-config edit was made.

## Open questions

- Full live lab ranking precondition (including equality), exact x86 environments and original-budget replay results remain unavailable on this Mac. The local a2 mirror is stale.
- The dated resolutions in B2/S5 and the scope exception or A3-only lifecycle change in B8 must precede sign-off. This review does not authorize changing the running a2 campaign.

## Complete hunk ledger

The table uses the **new-side start line of each `@@` hunk in the default `git diff origin/main...amend3`**, so every row identifies one exact hunk, including merged import/body hunks. New files have one whole-file hunk. Classifications refer to original/A2 configurations and execution paths; NEW-PATH-ONLY means explicitly opted-in functionality. Where one hunk combines a no-op refactor and a new branch, the reason states both. B2 identifies the ranking precondition under which the otherwise observed no-op can become behavioral.

| File:hunk start | Class | Reason |
|---|---|---|
| `evodevo/campaign/a2_report.py:42` | NEW-PATH-ONLY | A3 design source branch only; old A2 source path retained. |
| `evodevo/campaign/a2_report.py:233` | NEW-PATH-ONLY | Only A3 designs acquire the non-interim stage label. |
| `evodevo/campaign/a3_launch.py:1` | NEW-PATH-ONLY | Explicit new launcher/checklist CLI; legacy launcher never imports it. B4 concerns its missing use at actual A3 launch. |
| `evodevo/campaign/alerts.py:18` | NO-OP | Stdlib helper imports; no delivery or I/O on import. |
| `evodevo/campaign/alerts.py:83` | NO-OP | Without an ntfy block or explicit title, old channels/plain POST are retained; new API branches require those inputs. Scheduler routing is separately B1. |
| `evodevo/campaign/alerts.py:363` | NEW-PATH-ONLY | New drained/block_skipped methods are called only for an A3 block/cutoff. |
| `evodevo/campaign/alerts.py:385` | BEHAVIOURAL | Legacy alerts --test now changes payload, headers, validation and output; operational B1. |
| `evodevo/campaign/amend2.py:87` | NEW-PATH-ONLY | Optional grid is None on legacy champions; their run keys remain identical. |
| `evodevo/campaign/amend2.py:116` | NO-OP | Defaults keep select_champion and all legacy Champion fields/keys unchanged; valid-first/grid parameters are opt-in. |
| `evodevo/campaign/amend2.py:150` | NO-OP | Every A2 plan still supplies the same amendment2 dictionary. |
| `evodevo/campaign/amend2.py:164` | NO-OP | Legacy RunPlan path is identical; valid_first is false without amendment3; grid is None. |
| `evodevo/campaign/amend2.py:294` | NEW-PATH-ONLY | New dispatch_allowed callback defaults True; only A3 cutoff can return False. |
| `evodevo/campaign/amend2.py:347` | NEW-PATH-ONLY | Extra surrogate dispatch guard always True for legacy calls. |
| `evodevo/campaign/amend2.py:360` | NEW-PATH-ONLY | Extra pooled dispatch guard always True for legacy calls. |
| `evodevo/campaign/amend3.py:1` | NEW-PATH-ONLY | New plan/cutoff/final-record functions require A3 settings or the new sampler; no legacy call writes finals. |
| `evodevo/campaign/dashboard.py:211` | NO-OP | RunPlan builds the same arm/task/seed path, retaining fallback to phase task for old manifests. |
| `evodevo/campaign/dashboard.py:261` | NO-OP | Same legacy paths/counts; grid-qualified branch requires an explicit grid. |
| `evodevo/campaign/dry_run.py:134` | NO-OP | A2 sequence/label/reference strings unchanged; A3 design is the additional else branch. |
| `evodevo/campaign/dry_run.py:224` | NEW-PATH-ONLY | Plan-hash design comparison requires amendment3.design. |
| `evodevo/campaign/estimate.py:47` | NEW-PATH-ONLY | Only the new A3 format gains v2 handling; old formats return the same result. |
| `evodevo/campaign/estimate.py:106` | NEW-PATH-ONLY | Only an A3 estimate enters new block timing arithmetic. |
| `evodevo/campaign/events.py:1` | BEHAVIOURAL | Instantiated for legacy schedulers: extra files, threads, probes, notification routing and synchronous work; B1. |
| `evodevo/campaign/launch_checks.py:10` | NO-OP | Stdlib import only. |
| `evodevo/campaign/launch_checks.py:18` | BEHAVIOURAL | Legacy local files now undergo extra validation and launch records gain machine/zone fields; B1. |
| `evodevo/campaign/localcfg.py:1` | BEHAVIOURAL | New interpretation/validation is invoked unconditionally by legacy launch and scheduler paths; B1. |
| `evodevo/campaign/machine.py:1` | BEHAVIOURAL | New periodic heat/disk probes are run by the legacy scheduler event thread; B1. Process probes alone are read-only. |
| `evodevo/campaign/milestone.py:19` | NO-OP | Imports only; same validator available. |
| `evodevo/campaign/milestone.py:283` | NEW-PATH-ONLY | New unit routing requires A3 design; original/A2 route retained. A3 reuse of old endpoint arithmetic is B6. |
| `evodevo/campaign/milestone.py:316` | NO-OP | Legacy provenance has no arm override, so the same directory-derived arm is used. |
| `evodevo/campaign/milestone.py:463` | NO-OP | For legacy 5x5 bodies own_grid_shape returns the exact old validation grid. |
| `evodevo/campaign/milestone.py:597` | NEW-PATH-ONLY | A3 stage-package routing only; old unit lookup and package paths are unchanged. |
| `evodevo/campaign/milestone.py:630` | NO-OP | Legacy source provenance has no arm override; fallback produces the same arm set. |
| `evodevo/campaign/mirror.py:12` | NO-OP | Constant/helper definitions alone do not change legacy I/O. |
| `evodevo/campaign/mirror.py:33` | BEHAVIOURAL | Legacy resumes now create live files which this global checksum rule omits; B1. |
| `evodevo/campaign/mirror.py:192` | BEHAVIOURAL | Every sync gets new root exclusions; they apply to legacy campaigns after events start; B1. |
| `evodevo/campaign/ntfy.py:1` | BEHAVIOURAL | New async delivery replaces legacy scheduler ntfy through unconditional events; retries/drop/exit behavior differ (B1). |
| `evodevo/campaign/plan.py:8` | NO-OP | Imports only; registry is immutable in legacy plan construction. |
| `evodevo/campaign/plan.py:81` | NEW-PATH-ONLY | Verification branch requires new A3 decision-record format. |
| `evodevo/campaign/plan.py:164` | NEW-PATH-ONLY | Grid-qualified run keys only when grid_size is explicit. |
| `evodevo/campaign/plan.py:210` | NEW-PATH-ONLY | New optional amendment3 field is None on old plans and omitted from serialization. |
| `evodevo/campaign/plan.py:222` | NEW-PATH-ONLY | Old payloads restore amendment3=None; only new payloads restore a block. |
| `evodevo/campaign/plan.py:230` | NEW-PATH-ONLY | Design routing/fairness require A3 or a sampler arm; old _with_amendment3 returns the same plan object. |
| `evodevo/campaign/plan.py:287` | NEW-PATH-ONLY | Old plan construction is wrapped by an identity-return branch when amendment3 is absent. |
| `evodevo/campaign/plan.py:387` | NEW-PATH-ONLY | Absent amendment3 is dropped from the hash; new sequence branch requires its design. All nine legacy hashes match. |
| `evodevo/campaign/progress.py:1` | BEHAVIOURAL | Read-only progress scans are newly invoked by legacy event callbacks and ticker; extra main-thread I/O is B1. |
| `evodevo/campaign/scheduler.py:30` | NO-OP | Helper/registry/affinity imports only; imports do not draw RNG or construct an encoder. |
| `evodevo/campaign/scheduler.py:45` | NO-OP | New stdlib/A3 helper imports only; event instantiation is classified separately. |
| `evodevo/campaign/scheduler.py:60` | NEW-PATH-ONLY | New unpinned profile constant/choice; no old profile selection changes. |
| `evodevo/campaign/scheduler.py:84` | NEW-PATH-ONLY | Base encoder remapping applies only to registered sampler arms such as direct_v. |
| `evodevo/campaign/scheduler.py:102` | NEW-PATH-ONLY | Unpinned placement requires the explicit new CPU profile. |
| `evodevo/campaign/scheduler.py:137` | BEHAVIOURAL | All schedulers create events, normalize local settings and can reroute old ntfy to async delivery; B1. |
| `evodevo/campaign/scheduler.py:162` | NEW-PATH-ONLY | Without amendment3 cutoff=None, _cutoff_reached stays false; override requires explicit flag. |
| `evodevo/campaign/scheduler.py:220` | BEHAVIOURAL | Legacy dispatch now locks/updates event state on each status write; part of the unconditional event integration B1. |
| `evodevo/campaign/scheduler.py:233` | NO-OP | RunPlan.run_key gives the exact old legacy directory. |
| `evodevo/campaign/scheduler.py:254` | NO-OP | Arm argument is ignored when sampler=None; same legacy RNG/checkpoint restoration. |
| `evodevo/campaign/scheduler.py:296` | NO-OP | Legacy validation arguments remain (5,5),3,1; surrogate arithmetic unchanged. |
| `evodevo/campaign/scheduler.py:316` | NO-OP | Same arguments/seed in legacy validation mode; larger-grid changes require nonlegacy config. |
| `evodevo/campaign/scheduler.py:387` | BEHAVIOURAL | Adds synchronous run-complete event/journal and possible queue submission to legacy finish handling; B1. Cutoff/final-record branches are A3-only. |
| `evodevo/campaign/scheduler.py:418` | NEW-PATH-ONLY | Final-record/cutoff additions cannot alter legacy complete/prepare branch. |
| `evodevo/campaign/scheduler.py:436` | NEW-PATH-ONLY | Drain break requires an A3 cutoff to set drained. |
| `evodevo/campaign/scheduler.py:463` | BEHAVIOURAL | Legacy settled tasks now update/possibly emit events on the scheduler thread; B1. |
| `evodevo/campaign/scheduler.py:501` | NEW-PATH-ONLY | Only an A3 drain acquires a new phase-metrics status. |
| `evodevo/campaign/scheduler.py:547` | BEHAVIOURAL | Legacy re-training progress now calls event state/condition reporting; B1. Its dispatch_allowed callback remains True without cutoff. |
| `evodevo/campaign/scheduler.py:566` | BEHAVIOURAL | Every legacy run now starts/closes the event thread, emits exit/start notices, reads ETA/manifest and may wait for flush; B1. |
| `evodevo/campaign/scheduler.py:639` | NEW-PATH-ONLY | Extra completion guard is always true for legacy (drained=False). |
| `evodevo/campaign/scheduler.py:663` | BEHAVIOURAL | Adds a legacy completion event and synchronous event-file write; B1. |
| `evodevo/campaign/scheduler.py:679` | BEHAVIOURAL | A3 skip/cutoff is isolated, but merged hunk adds unit_start on all legacy units; B1. |
| `evodevo/campaign/scheduler.py:706` | NEW-PATH-ONLY | Only a drained A3 unit can call the new drain handler. |
| `evodevo/campaign/scheduler.py:718` | BEHAVIOURAL | All legacy unit ends now scan progress/write events and report package failures through the new channel; B1. |
| `evodevo/campaign/scheduler.py:734` | BEHAVIOURAL | Adds legacy mirror-failure events (B1); newly defined block/drain helpers otherwise require A3. |
| `evodevo/campaign/scheduler.py:848` | NEW-PATH-ONLY | DRAINED/rehearsal handling requires new inputs; default _plan_from_config retains normal old plan construction. |
| `evodevo/campaign/scheduler.py:887` | NEW-PATH-ONLY | Only adds an explicit new profile choice; default remains the old production profile. |
| `evodevo/campaign/scheduler.py:912` | NEW-PATH-ONLY | Adds opt-in rehearsal/override flags; neither is set by legacy invocations. |
| `evodevo/campaign/scheduler.py:942` | NEW-PATH-ONLY | Rehearsal-only stamp enforcement; legacy CLI branch unchanged. |
| `evodevo/campaign/scheduler.py:954` | NO-OP | False rehearsal default preserves legacy dry-run plan construction. |
| `evodevo/campaign/scheduler.py:977` | NO-OP | False rehearsal default preserves current-config/resume hash check. |
| `evodevo/campaign/scheduler.py:990` | NEW-PATH-ONLY | DRAINED refusal cannot apply to an original/A2 plan/status; fresh-plan call retains false rehearsal default. |
| `evodevo/campaign/scheduler.py:1021` | NEW-PATH-ONLY | False override default leaves legacy cutoff absent; override history is only written on explicit request. |
| `evodevo/campaign/units.py:29` | NEW-PATH-ONLY | A3 design sequence lookup falls through to the same A2/legacy order when absent. |
| `evodevo/campaign/watchdog.py:1` | NEW-PATH-ONLY | Explicit independent CLI/new launcher only; no scheduler import or writes on default read-only legacy watch. S1/S2/N3 qualify guarantees. |
| `evodevo/core/config.py:4` | NO-OP | Optional typing import only. |
| `evodevo/core/config.py:44` | NEW-PATH-ONLY | Grid validation helper runs only for explicit grid_size. |
| `evodevo/core/config.py:79` | NO-OP | Comment change only. |
| `evodevo/core/config.py:92` | NEW-PATH-ONLY | sampler/grid_size optional fields default None; new validation only on explicit settings. B7 identifies the omitted-grid escape. |
| `evodevo/core/config.py:191` | NO-OP | Drops both absent new fields; legacy to_dict and all lock hashes remain identical. |
| `evodevo/encoders/base.py:51` | NO-OP | Docstring only. |
| `evodevo/encoders/base.py:100` | NO-OP | Docstring only. |
| `evodevo/encoders/direct/encoder.py:1` | NO-OP | Docstring only; no random/mutation/decode change. |
| `evodevo/encoders/rule_based/_rules/interpreter.py:552` | NO-OP | Docstring proof generalized to rows*cols; executed interpreter unchanged. |
| `evodevo/encoders/rule_based/encoder.py:118` | NEW-PATH-ONLY | extended_horizon defaults False; legacy development/readout stays on old path (S3 metadata failure). |
| `evodevo/encoders/rule_based/encoder.py:256` | NEW-PATH-ONLY | New fixed-T trajectory readout requires extended_horizon=True. |
| `evodevo/encoders/rule_based/encoder.py:293` | NEW-PATH-ONLY | Incremental/cycle-expanded trajectory requires extended_horizon=True; legacy list construction is retained. |
| `evodevo/evaluation/ppo_runner.py:20` | NO-OP | Same validation defaults imported as named constants. |
| `evodevo/evaluation/ppo_runner.py:138` | NO-OP | Legacy encoders have (5,5); min thresholds stay 3/1, returning same structural/connection gate. |
| `evodevo/evaluation/ppo_runner.py:271` | NO-OP | New arguments default to old constants; actual original/A2 callers pass those values. |
| `evodevo/evaluation/ppo_runner.py:312` | NO-OP | Legacy fixed K=1 validation sees exactly the old arguments. |
| `evodevo/evaluation/ppo_runner.py:383` | NO-OP | Surrogate parameters default to old constants. |
| `evodevo/evaluation/ppo_runner.py:398` | NO-OP | Legacy surrogate validity outcome unchanged. |
| `evodevo/evaluation/ppo_runner.py:438` | NO-OP | Curve parameters default to old constants. |
| `evodevo/evaluation/ppo_runner.py:461` | NO-OP | Legacy curve validation sees exactly the old arguments. |
| `evodevo/evolution/ea.py:9` | NO-OP | Adds imports/export/pure key helper; no legacy RNG or I/O on import. Key use is classified below. |
| `evodevo/evolution/ea.py:47` | NO-OP | sampler_info defaults None; make_sampler returns None and legacy default_rng(seed) is unchanged. |
| `evodevo/evolution/ea.py:93` | BEHAVIOURAL | Valid-first sort changes sentinel ties (B2); sampler proposal branch itself requires explicit sampler. |
| `evodevo/evolution/ea.py:133` | NO-OP | Additional candidate metadata is None on legacy runs and not logged. |
| `evodevo/evolution/ea.py:168` | BEHAVIOURAL | Second valid-first sort has the same equality behavior (B2); extra sampler metadata is None on legacy. |
| `evodevo/evolution/ea.py:187` | NO-OP | Legacy result gains only unused optional sampler_summary=None; logs, counters and population are unchanged. |
| `evodevo/evolution/ea.py:216` | NO-OP | Arm defaults None and is ignored without sampler; saved RNG restoration unchanged. |
| `evodevo/evolution/ea.py:237` | NO-OP | Optional arm parameter is ignored on legacy calls; same run_ea loop. |
| `evodevo/evolution/ea.py:258` | NO-OP | Legacy configs pass the old default structural constraints; evaluator seed/budget unchanged. |
| `evodevo/evolution/eval_bookkeeping.py:21` | NO-OP | Import only. |
| `evodevo/evolution/eval_bookkeeping.py:83` | NO-OP | Unused optional result summary defaults None; no legacy records change. |
| `evodevo/evolution/eval_bookkeeping.py:147` | NO-OP | Legacy validation receives the same (5,5),3,1. |
| `evodevo/evolution/eval_bookkeeping.py:165` | NO-OP | extra defaults None; unchanged legacy call semantics. |
| `evodevo/evolution/eval_bookkeeping.py:204` | NEW-PATH-ONLY | Zero cache-hit wall time only with cache enabled; every original/A2 run has it disabled. |
| `evodevo/evolution/eval_bookkeeping.py:234` | NEW-PATH-ONLY | Record augmentation runs only with sampler metadata; absent on legacy arms. |
| `evodevo/evolution/samplers.py:1` | NEW-PATH-ONLY | No sampler constructed without a sampler block; legacy RNG is untouched. S5 covers new-path registration deviations. |
| `evodevo/morphology/validate.py:69` | NO-OP | Original/A2 config values equal constants (5,5),3,1; own_grid_shape matches their bodies. Generic nonlegacy acceptance/omitted declarations are B7. |
| `evodevo/parallel/worker_pool.py:682` | BEHAVIOURAL | Empty eagerly spawned legacy pools now start a manager and exit rather than hang; reachable lifecycle behavior change, B8. |

Ledger totals: 50 NO-OP, 46 NEW-PATH-ONLY, 22 BEHAVIOURAL. Every BEHAVIOURAL legacy entry maps to B1, B2 or B8; no such entry is accepted as a harmless training-only change.
