STATUS: PASS

# I8b — Review fixes

## Files changed

- Campaign launch, dispatch, notifications, watchdog and reporting in `evodevo/campaign/`.
- Config, rule-based encoder metadata, EA selection and bookkeeping, sampler, pool shutdown and aggregate analysis in `evodevo/{core,encoders,evolution,parallel,analysis}/`.
- Grid resolution and experiment entry points in `evodevo/experiments/`. Screening and canonical plan verification in `evodevo/extension/`.
- Regression tests and dated clarification and deviation entries in `docs/decisions.md`. The accepted amendment and generated scientific records retain their original contents.

## Findings, fixes and coverage

| Finding | Fix | Coverage |
|---|---|---|
| B1 · Legacy notifications and scheduler blocking | Only A3 enables CampaignEvents, the new local-config validation and live-file mirror exclusions. Legacy scheduler delivery and alert self-test behavior are restored. A3 queues callbacks before file I/O, log scans or delivery. Queue saturation drops work and exit has a bounded flush. | `test_a_legacy_plan_has_no_cutoff_and_writes_no_final_record`, `test_scheduler_event_submission_does_not_wait_for_event_journaling`, `test_a_hanging_sink_does_not_hold_up_the_scheduler`, `test_scheduler_keeps_going_when_the_sink_returns_errors`, `test_the_mirror_leaves_out_the_live_status_files_so_a_sync_still_verifies`. |
| B2 · Sentinel equality | Original and A2 use the historical stable numeric sort. A3 selects validity first, including on resume. The dated clarification gives the strict greater-than-sentinel condition for equivalence. | `test_sentinel_tie_keeps_legacy_order_and_uses_valid_first_in_a3`, `test_selection_inside_the_run_keeps_a_valid_body_scored_below_the_sentinel`, legacy bit-identity and plan-hash tests. |
| B3 · Generated plan fairness | Launch re-derives and compares the canonical decision record, including its plan hash and encoder kwargs. Derivation checks direct_v against the registered direct base even when direct_v is the only arm. A3 plan construction checks named arms, grids, tasks, seeds, budgets and cache policy. | `test_launch_plan_rejects_matching_yaml_and_record_edits`, `test_derive_determinism_check_and_all_four_plans_build`, direct_v fairness tests. |
| B4 · x86 versions and machine provenance | Real A3 launch and resume require a derived machine plan. Checks cover architecture, OS, local machine ID, worker count and installed versions. Each production segment records observed versions and architecture. Stamped rehearsals can model any plan on the Mac. | `test_production_environment_enforces_pooling_identity_and_versions` checks x86 match, mismatch, missing library, ARM refusal for msi and the recorded ARM Mac build. |
| B5 · E3 CEILING budget | Train the twelve random bodies and compare the proxy checkpoint at the same chosen D6 budget. Random-body resume keys include the budget and cached measurements must match seed and timesteps. Production derive refuses older screens without same-budget evidence. | `test_screen_fallback_and_resume`, `test_screen_uses_registered_rules_floor_ceiling_and_minimum_return`. |
| B6 · Validity-aware endpoint and champion | A3 bookkeeping leaves best fitness unset until a valid result. Milestones and re-evaluation choose the highest valid return with ties resolved by evaluation index. A3 marks no-valid runs explicitly and assigns them the lowest rank. Numeric summaries and plots use available valid returns. No best-body export is created for an A3 arm with no valid body. Invalid evaluation rows retain −10. | `test_a3_finals_and_champions_rank_no_valid_below_all_valid_returns`, `test_a3_champion_uses_validity_before_negative_fitness`, `test_selection_inside_the_run_keeps_a_valid_body_scored_below_the_sentinel`, milestone package tests. |
| B7 · Undeclared grids | Require explicit odd `grid_size` outside 5×5. Benchmark and standalone experiment entry points require the per-size decision settings. Conflicting overrides, empty mutation values and missing sampler decisions fail early. Low-level utilities still accept caller-supplied shapes and encoder instances for analysis and tests. The 7×7 integration fixture now declares its rejection sampler. | `test_nonlegacy_shape_requires_explicit_grid_size`, explicit even-grid and grid-settings tests, `tests/evaluation/test_a3_grid_env.py`. |
| B8 · Empty pool shutdown | The A3 scheduler enables the empty-pool manager startup option. The default retains the original shutdown path. | `test_campaign_pool_shut_down_before_any_task_lets_the_interpreter_exit` with both wait modes. |
| B9 · Cutoff between submissions | The A3 predicate checks the cutoff immediately before each reservation. A refused item stays queued and the scheduler drains already submitted work. | `test_refill_checks_cutoff_between_submissions`, cutoff, checkpoint and resume tests. |
| S1 · Daily summary duplicates | Claim the date under one lock per campaign before sending. Optional separate state files share the same claim. A reported delivery failure releases the claim for retry. | `test_two_watchdogs_share_daily_claim_even_with_separate_state_files`, `test_one_summary_per_day_across_restarts_and_late_after_sleep`, `test_a_failed_summary_is_retried_on_the_next_tick`. |
| S2 · Watchdog writes inside a campaign | State, ledger and lock paths resolve outside the watched campaign. Symlink aliases into the campaign are refused. State writes use unique temporary files and atomic replacement. | `test_watchdog_refuses_symlinked_state_inside_campaign`, `test_legacy_mode_uses_scheduler_file_times_as_the_heartbeat`, `test_the_watchdog_runs_with_the_heavy_libraries_unimportable`. |
| S3 · Encoder metadata and readiness | The opted-in encoder describes `extended_horizon=True`. The contract permits omission for the disabled legacy default. The one-step interpreter uses a named step count, separate from the experiment horizon. | `test_extended_rule_horizon_reaches_405_without_clipping`, encoder contract suite, `test_p1_docstring_mention_is_not_counted_as_code`. |
| S4 · Source provenance | Derive hashes all Python sources under `evodevo/`, campaign scripts and scientific inputs. Canonical verification checks the complete set. The version check records runtime identity for each production segment. | `test_launch_plan_rejects_matching_yaml_and_record_edits` includes a removed sampler hash and `test_check_refuses_every_kind_of_hand_edit` includes a changed input. |
| S5 · Sampler deviations | Only the declared E4 grid decision can select the alternate prior. Rejection exhaustion records an incomplete run without changing the prior mid-run. The dated deviation records the 3/7 arithmetic, isolated RNG, structural gate and execution caps. Repicks remain uniform after each 10,000 rejected mutations. | `test_gen0_exhaustion_never_switches_the_prior`, `test_declared_evogym_gen0_sampler_requires_grid_seven_and_passes_validity`, repick, hard-cap and 5×5 fairness tests. |
| S6 · Missing finals on resumed drain | A cutoff on entry to a started phase writes each run's final metadata from its durable checkpoint. The scheduler leaves proposals and logs untouched. | `test_resume_after_cutoff_writes_final_for_every_started_run`. |
| N1 · Duration wording | Deferred. The event still reports elapsed phase time. | Outside the requested fix scope. |
| N2 · Progress wording | Deferred. The counter still measures settled planned slots. | Outside the requested fix scope. |
| N3 · Watchdog state failure | State-write errors are reported and the tick loop can retry. | Independent state-write failure probe and existing watchdog tick tests. |

## Legacy hunk classification

The classifications use the original and A2 production contracts as the reference. Restorations undo legacy changes identified by I8.

| Module | NO-OP for original/A2 | NEW-PATH-ONLY |
|---|---|---|
| `campaign/a2_report.py`, `milestone.py` | Default branches retain numeric endpoints, tie ordering, columns and file requirements. | Validity-aware provenance, tables, curves, champions and missing-body metadata. |
| `campaign/a3_launch.py`, `alerts.py`, `launch_checks.py` | Restores original legacy notifier channels, launch record and self-test payload. | A3 version and machine attestation, local-config validation and self-test. |
| `campaign/amend3.py`, `dispatch.py`, `events.py`, `plan.py` | Legacy dispatch omits the predicate and plan formats and hashes are unchanged. | Run finals, named-arm checks, A3 record-format guard, bounded event queue and per-dispatch predicate. |
| `campaign/mirror.py` | Restores legacy checksum and rsync file coverage. | A3 live-file exclusions are detected from the manifest. |
| `campaign/scheduler.py` | Restores original notifications, completion marker, ranking and checkpoint behavior. | Queued callbacks, validity rank, exhaustion and drain finals, cutoff, empty-pool shutdown and environment gate. |
| `campaign/watchdog.py` | Independent operator command with no legacy scheduler calls. | State path checks and daily claims for watchdog use. |
| `core/config.py` | The named legacy campaigns use 5×5 and keep their serialized configs. | Refuses an undeclared larger training grid. |
| `encoders/rule_based/encoder.py` | Disabled extension leaves legacy metadata and decode unchanged. | Named one-step call and opted-in descriptor. |
| `evolution/ea.py`, `evolution/eval_bookkeeping.py` | Restores original selection. Default fitness counters and checkpoints keep their values. | A3 validity rank and missing best-fitness markers. |
| `evolution/samplers.py` | Plain direct has no sampler. | direct_v prior selection and rejection exhaustion. |
| `parallel/worker_pool.py` | Default shutdown matches the original. | Empty-pool manager startup requires the option. |

Evaluation and morphology modules have no I8b hunks.

The exact new-side hunk start lines are listed below. Mixed hunks are listed as NO-OP when they also restore or refactor legacy behavior while keeping the original/A2 outcome.

| File under evodevo/ | NO-OP | NEW-PATH-ONLY |
|---|---|---|
| `campaign/a2_report.py` | 100, 177, 196, 215 | 152, 288, 324 |
| `campaign/a3_launch.py` | — | 93, 103 |
| `campaign/alerts.py` | 380 | — |
| `campaign/amend3.py` | — | 123, 150, 162 |
| `campaign/dispatch.py` | — | 127 |
| `campaign/events.py` | — | 26, 110, 527 |
| `campaign/launch_checks.py` | 16, 38, 53 | — |
| `campaign/milestone.py` | 15, 56, 178, 211, 253 | 307, 371, 402, 418, 430, 476, 532, 550, 597, 610, 676 |
| `campaign/mirror.py` | 27, 54, 203 | — |
| `campaign/plan.py` | — | 87 |
| `campaign/scheduler.py` | 30, 144, 222, 394, 470, 554, 572, 645, 677, 761 | 256, 283, 406, 714, 823, 1054, 1096 |
| `campaign/watchdog.py` | — | 31, 96, 107, 385, 426 |
| `core/config.py` | — | 109 |
| `encoders/rule_based/encoder.py` | — | 294, 365 |
| `evolution/ea.py` | 29, 54, 62, 72, 93, 176 | 216, 228 |
| `evolution/eval_bookkeeping.py` | 78, 97, 112, 193 | — |
| `evolution/samplers.py` | — | 208, 233 |
| `parallel/worker_pool.py` | — | 288, 302, 685 |

Total: 82 hunks across the shared module directories.

## Tests run

- Focused affected suite: **364 passed** in 77.15 seconds.
- Empty-pool shutdown tests: **2 passed**, 11 deselected, in 2.22 seconds.
- Corrected 7×7 integration fixture: **12 passed** in 49.44 seconds, including real PPO.
- Read-only legacy hash audit: **9/9 lock hashes and 9/9 plan hashes** match I2.
- Independent temporary probes: the real launch check records exact x86 library evidence and fails with missing NumPy. A milestone built from negative valid returns and an all-invalid arm ranks the valid run first and exports its earliest tied champion. A forced sampler exhaustion produces an incomplete record at zero evaluations. An injected watchdog state-write error leaves the tick loop usable.
- Full suite on the clean candidate checkout ran all **1,698 collected tests** in 1,036.74 seconds. The run reported **1,647 passed, 44 failed, 7 skipped**. Nine failures shared the 7×7 test fixture that omitted `gen0_sampler`. The corrected module passed all 12 tests on rerun. Every production file was identical between the full run and the rerun. Combining the full run and the fixture rerun gives **1,656 passed, 35 failed, 7 skipped**.
- The remaining 35 failures match I7 by test ID. They cover the recorded torch build tag (3), lab CPU profile (5), macOS shell tooling (2), Linux power-control supervisor (7), affinity and process-group behavior (2), unavailable `psutil` (14), and differences in the local copy of the original campaign (2). Both additional I7 failures addressed by S3 passed. See [I7](I7.md) and [the Mac baseline](../ENV_MAC.md).
- The isolated full-suite checkout had no tracked changes afterward. No tracked test output needed restoration.

## Deviations from the prompt

Initial test runs exhausted transient disk space. One focused attempt overlapped a scheduler edit and detected a changed source hash. The completed full suite used an isolated clean candidate checkout and released successful tests' temporary directories during the run. The fixture correction was verified by rerunning its entire module.

## Open questions

- A lost server response can lead to duplicate delivery on retry. A crash after persisting a daily claim and before sending can miss a summary. The HTTP endpoint lacks server-side idempotency.
- Pre-fix E3 screens require same-budget remeasurement before production derivation. No production campaign or screening job ran.
- The Mac run cannot establish the lab or msi environment and replay results.
