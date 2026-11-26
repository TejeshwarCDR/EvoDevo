STATUS: PASS — F8 blockers and should-fix items addressed. Verification results are recorded below.

# F8b — Review fixes

F7 was finalized first as `c1b1f55`. The F8b changes were recovered from the detached worktree at `d999bee` by saving the tracked diff and copying both untracked files, `a3_runs.py` and `test_f8b_fixes.py`. Before applying the patch, the live F7 inputs matched the scratch baseline, apart from the finalized F7 report. The scratch commit stayed outside `amend3` history. The running lab a2 campaign and its checkout were left untouched.

## Files changed

- Campaign scheduling, run control, notifications, and worker timing in `evodevo/campaign/`, `evodevo/parallel/worker_pool.py`, and `evodevo/platform/`.
- Unit allocation, ledger, transfer, and result checks in `evodevo/extension/a3_*.py` and `evodevo/extension/amend3.py`.
- Windows installer, sensor bridge and actions in `scripts/win/`. Fleet monitoring in `.github/fleet/fleet_check.py` and line-ending rules in `.gitattributes`.
- The team and Windows guides, the dated pre-registration in `docs/decisions.md`, the six re-derived Acer/MSI/Lenovo decision files, and this report.
- Regression tests in `tests/campaign/` and `tests/extension/`.

## Blockers

| Finding | Fix | Coverage |
|---|---|---|
| B1 — CPU-time limits could affect selection | The 2026-11-26 pre-registration adopts the review’s fail-stop option. A real v2 A3 campaign stops with a HIGH alert on a surfaced CPU-timeout result. The timed-out seed stays out of the journal, fitness aggregation, screen decisions, and reevaluation results. Explicit resume retries it with the same seed. The manifest records the incident, and auto-resume and the desktop shortcuts leave it stopped. Completed A3 PPO journal, screen and reevaluation rows capture worker CPU seconds. The result check flags older scored timeouts where recorded. | `test_b1_production_cpu_timeout_leaves_the_seed_unsettled`, `test_b1_cpu_pools_record_each_trainings_cpu_seconds_outside_the_journalled_result`, and `test_b1_the_scheduler_journals_cpu_seconds_counts_cpu_timeouts_and_alerts_for_a3_only`. |
| B2 — Stop for OA could terminate a2 | The command refuses on `lab` or when the process table shows a foreign scheduler or legacy launcher. Termination is scoped to known A3 schedulers, matching watchdogs, their descendants and recorded workers, plus the temperature bridge. A process table that cannot be read blocks the safety confirmation. | `test_b2_stop_oa_refuses_and_ends_nothing_while_an_a2_campaign_runs`, `test_b2_stop_oa_is_refused_on_the_lab`, `test_b2_schedulers_and_launchers_of_other_campaigns_are_foreign`, and `test_stop_oa_reports_not_safe_when_a_process_survives`. End-to-end scope is covered by `test_stop_oa_stops_the_a3_campaign_but_leaves_unrelated_processes_alone`. |
| B3 — SYSTEM sensor payload was writable by the laptop owner | The installer replaces the ProgramData folder ACL with an Administrators/SYSTEM write ACL and Users read/execute. It stages fresh, administrator-owned script, DLL and XML files below that folder. It verifies the copied script pin and the archive and library pins. The assembly resolver uses the dependency filenames extracted from that verified archive. The scheduled task executes the protected copy and elevated task registration reads protected XML. | `test_the_scheduled_tasks_are_what_ctl_and_the_guide_expect`, `test_install_on_a_fresh_laptop_does_every_step_once`, `test_b3_rejects_a_changed_sensors_payload_before_registering_it`, and `test_a_download_that_is_not_the_pinned_file_is_deleted_and_stops_the_setup`. |
| B4 — Duplicate unit results and campaign identities | A derived source campaign must acknowledge release before Mac reassignment. Pass its `release_receipts.json` with `--release-receipt`; the move checks the unit, machine and source campaign ID. An unstarted source can write receipts with its derived `--config`. A real v2 launch and run import use the configured campaign ID. Run finals record campaign start, configured hash, label and PPO settings. `amend3 check-runs ROOT [ROOT ...]` refuses duplicate non-released finals, multiple start times for one campaign, and rehearsal/surrogate records. Move archives and decisions imports retain campaign start provenance. | `test_b4_reassign_requires_receipts_for_each_source_campaign`, `test_b4_real_v2_check_only_refuses_a_second_campaign_id`, `test_b4_check_runs_accepts_release_then_refuses_duplicate_and_nonproduction`, `test_export_and_import_of_a_run_mid_campaign_matches_an_unmoved_run`, and `test_s7_decision_exports_select_production_and_record_campaign_starts`. |

## Should-fix findings

| Finding | Fix | Coverage |
|---|---|---|
| S1 — Screen wall time fed the E3 CPU timeout | Derive the screen’s timing mean and SD from worker CPU seconds. Older measurement rows without CPU seconds retain the wall-time upper-bound fallback. | `test_s1_screen_timeout_inputs_are_independent_of_wall_clock`. |
| S2 — Sensor bridge could outlive a SAFE FOR OA message | Verify the Task Scheduler state after requesting a stop. The bridge task has no logon trigger and the Windows launcher starts it after scheduler acknowledgement. The team guide requires a new stop check after a restart. | `test_s2_the_bridge_task_state_is_asked_of_the_task_scheduler`, `test_s2_stop_oa_says_not_safe_while_the_bridge_task_still_runs`, `test_s2_a_windows_launch_starts_the_bridge_task`, and `test_the_scheduled_tasks_are_what_ctl_and_the_guide_expect`. |
| S3 — Windows workers could escape containment | A Windows A3 scheduler refuses to proceed when its Job Object cannot be applied. Stop for OA matches orphaned multiprocessing workers by the recorded parent PID. | `test_s3_an_orphaned_windows_worker_is_found_by_its_parent_pid` and `test_s3_an_a3_scheduler_refuses_to_run_outside_its_job_object`. |
| S4 — Block dependencies could be bypassed by moving block 1 | Check colocation when either E3 block moves. A fully released phase records `released`. A dependent phase also rejects a partially released prerequisite. | `test_reassign_refuses_moves_that_break_the_pooling_rules` and `test_s4_entirely_released_first_phase_cannot_unlock_block_two`. |
| S5 — Two Windows schedulers could run concurrently | The launcher checks the output root for a live scheduler. A machine-wide Windows mutex guards scheduler startup across output roots and simultaneous starts. V2 environment checks now recognize the three registered x86 Windows laptops and the Linux lab. | `test_s5_launch_windows_refuses_while_another_a3_campaign_runs` and `test_production_environment_enforces_pooling_identity_and_versions`. The mutex API still needs a native check. |
| S6 — Block start projections ignored the governor | Use available worker-hours between projection and cutoff, accounting for the day/night schedule and rest share. An explicit effective-worker count takes precedence. Started blocks keep the projection and throughput SHA-256 in phase status through completion or resume. | `test_s6_the_projection_uses_the_workers_the_governor_lets_run`, `test_block_rule_uses_measured_throughput_and_missing_throughput_stops`, and the started projection assertion in `test_export_and_import_of_a_run_mid_campaign_matches_an_unmoved_run`. |
| S7 — Production decisions export included rehearsal | Select production records and exclude rehearsal paths and surrogate records. Report skipped sources. Rehearsal export takes an explicit `--rehearsal`. Production imports detect a changed start time for an already imported campaign. | `test_s7_decision_exports_select_production_and_record_campaign_starts`, `test_export_and_import_decisions`, and `test_rehearsal_decisions_never_enter_the_registered_machines_directory`. |
| S8 — Uninstall could lose power settings or leave autoresume | Save the original AC value once per power scheme, including migration of the F7 state, and restore each one while retaining the active scheme. Elevated uninstall retries removal of the autoresume task. | `test_s8_restores_two_schemes_and_retries_autoresume_deletion_elevated`, `test_uninstall_removes_tasks_and_shortcuts_and_restores_the_power_setting`, and `test_install_again_changes_nothing_and_keeps_the_saved_power_value`. |
| S9 — A completed campaign could mask a silent one | The fleet check reads recent topic history and persists the latest heartbeat per campaign. It evaluates each campaign independently even when a newer heartbeat says another campaign completed. This keeps the existing heartbeat wire format. | `test_s9_a_finished_campaign_cannot_hide_a_silent_one_on_the_same_machine` and `tests/campaign/test_f5_fleet.py`. |
| S10 — An unreadable intent thawed a freeze | Run control distinguishes missing from unreadable intent, holds the last applied state, and starts frozen when there is no readable state yet. Startup and conditional writes preserve the unreadable file. Auto-resume defers during an unreadable poll. | `test_s10_an_unreadable_intent_keeps_the_owners_freeze` and `test_s10_a_starting_scheduler_never_overwrites_an_unreadable_intent`. |
| S11 — Manifest data was not flushed before replacement | Flush and fsync the A3 manifest before rename. Fsync control state and the A3 event stream’s heartbeat/progress snapshots. | `test_s11_control_state_and_heartbeat_files_are_fsynced` and an in-process probe that checked fsync before replace on A3 manifests and the legacy write sequence. |
| S12 — A drain at one cutoff blocked later work | Scheduler resume and ctl consult unit cutoffs and phase status. A drained campaign with later eligible work remains resumable and visible to fleet monitoring. | `test_s12_a_later_unit_cutoff_keeps_a_drained_campaign_resumable` and `test_s12_autoresume_relaunches_a_drained_lab_campaign_whose_e4_may_still_start`. |
| S13 — The legacy watchdog could share a2’s checkout | The guide documents a dedicated `amend3` clone. The watchdog refuses a campaign inside its checkout or one whose recorded repository equals its checkout. | `test_s13_the_legacy_watch_refuses_a_campaign_inside_its_own_checkout`. |
| S14 — The Resume shortcut could undo a maintenance stop | Only a local shortcut stop, an identified local owner stop or a local autoresume stop is eligible for shortcut restart. A stop from another operator stays in place. | `test_resume_is_back_to_normal_whatever_the_state`, including a maintenance stop whose reason resembles a shortcut reason. |

## Other review notes

- N1 — The worker cancels the CPU watcher before leaving the protected body and clears the busy token in cleanup. `test_n1_a_cpu_timeout_becomes_a_timeout_result_and_the_slot_is_never_left_busy`.
- N2 — LF rules cover every suffix normalized by the hasher. `test_n2_gitattributes_forces_lf_for_every_suffix_hashed_as_text`.
- N3 — Fleet polling and posting catch HTTP protocol errors. `test_n3_an_incomplete_http_read_is_a_failed_poll_not_a_crash`.
- N4 — Watchdog heartbeat posting has a bounded wait even if DNS hangs. `test_n4_a_hanging_heartbeat_post_never_stalls_the_watchdog`.
- N5 — A missing startup heartbeat becomes LAUNCHING after 10 minutes and alerts after an hour. `test_n5_the_watchdog_says_launching_when_the_scheduler_never_starts` and `test_n5_launching_beats_raise_an_alert_after_an_hour`.
- N6 — Power settings are identified by GUID and AC/DC value order. The S8 simulation includes localized output.
- N7 — The installer refuses a repository inside OneDrive.
- N8 — `test_n8_process_pool_executor_still_keeps_its_workers_in_processes` pins the CPython pool interface.
- N9 — F7 placeholders were filled from the suite log and its decisions were committed with F7. `amend3 check --units --machine` passed for Acer, MSI and Lenovo on both the F7 commit and the F8b tree.
- N10 — The emergency phone field needs a number from Tejeshwar.
- N11 — Scheduled cloud checks depend on the workflow reaching the default branch.

## Tests run

- F7 focused tests, with PowerShell 7.4.6 on PATH — **34 passed**. F7’s recovered full run reported **1,975 passed, 37 failed, 7 skipped**, pytest exit **1**. The failure names matched 35 entries in the Mac baseline and two dirty-tree refusals. See [F7.md](F7.md).
- F8b affected suite — **438 passed, 2 failed, 2 skipped** (442 tests, 15 warnings) in 144.09 s, exit **1**. The two failures exactly match Mac baseline group E, `test_workers_get_distinct_cpu_affinity_sets` and `test_campaign_workers_survive_a_group_sigint_only_when_asked[True]`. The skips are the Linux affinity guards. The campaign and transfer regression tests and PowerShell simulations passed.
- The first full run exposed an F3 comparison that still treated per-training CPU seconds as deterministic, and an OA test that expected unrelated commands to be stopped. The comparison now ignores measured timing while comparing the outcome and CPU limit. The OA test checks that the unrelated command survives. After these test updates, the F3 resilience run passed **10 tests in 63.94 s** and the F4 governor end-to-end run passed **1 test in 30.98 s**.
- In-process probes passed for the A3/legacy manifest flush order, an external campaign carrying the watched checkout’s repository identity, and collision handling at the Windows mutex API boundary.
- F8b full suite (`python -m pytest -q -p no:cacheprovider -rsfE`, PowerShell 7.4.6 on PATH) — **2,013 passed, 35 failed, 7 skipped** (2,055 tests, 79 warnings) in 1,279.41 s (21:19), pytest exit **1**. The 35 failure IDs are exactly the F7 list with its two dirty-tree failures removed, which matches the Mac baseline (A 3, B 5, C 2, D 7, E 2, F 14, G 2). Both real CLI smoke tests passed in the clean run.
- The full run used a clean local copy of the F8b Git tree so the original and a2 launch guards could be tested under normal conditions. The tested snapshot and final commit have identical code, generated decisions and tests. The checkout was clean at the start and end of the suite. No tracked test rewrite was present.

## Legacy invariance (R4)

`hashes.py` produced byte-identical JSON against `hashes_before.json` on both F7 and F8b. All 21 computed hashes across the 12 configs are identical. Three pre-existing probe refusals also match, consisting of the superseded extension campaign plan and the generic lock helper for the two unresolved A3 screen plans. The re-derived A3 decisions retain their configured plan hashes and record current source hashes.

| Campaign | Plan hash | Lock hash |
|---|---|---|
| Original | `e50111cbefae4089462d81b33d79f38c1b97e302d3c8f63eed4f3fd052a55cd0` | `e5c2aa7547d4e08e6e0dad9e57f5a6e928355b3c671606d867f7709b404af638` |
| a2-production | `ff8d339ee1f232eeab05eddafa5cbdc8fe8c2893c733a0028352ebe3c715c814` | `4a0623d34ade109d25c9f4961de0a8e939897652e9f1d9d1289e89520d3534d3` |

| Path and hunk group | Classification on original and a2 paths |
|---|---|
| `scheduler.py`: shared initialization, start timestamp, optional journal fields and stage callback, generic phase status assembly | **NO-OP.** Default calls use the same results, timestamps, status and serialized fields. |
| `scheduler.py`: A3 manifest flush, halt, release, provenance, projection, cutoff, intent and launch guards | **NEW-PATH-ONLY.** These branches require an A3 or v2 plan or its operational state. |
| `amend2.py`: stage result callback and optional timing fields | **NEW-PATH-ONLY.** The default callback remains absent and leaves the existing reevaluation rows and result handling intact. |
| `journal.py`: optional row extras | **NO-OP** with the original call. **NEW-PATH-ONLY** when A3 supplies CPU fields. |
| `a3_launch.py`, `a3_units_runtime.py`, `ctl.py`, `events.py`, `intent.py`, `runcontrol.py` | **NEW-PATH-ONLY.** A3 launch, control, unit state and notices. The laboratory legacy campaign is read-only to these commands. |
| `heartbeat.py`, `watchdog.py` | **NEW-PATH-ONLY** for A3 heartbeat state and the watchdog’s operational legacy observer, which runs outside the a2 checkout. |
| `parallel/worker_pool.py`: common task cleanup | **NO-OP.** The wall-clock branch keeps SIGALRM, the same retry rule and the same result representation. |
| `parallel/worker_pool.py`, `platform/cputime.py`, `platform/winapi.py`: CPU timing, A3 abort, Windows scheduler singleton | **NEW-PATH-ONLY.** Runtime measurement and limit metadata apply to CPU pools, and the mutex guards Windows A3 execution. |
| `platform/hashing.py`, `.gitattributes`: LF rules | **NO-OP** on the existing tracked bytes and verified hashes. |

No changes in evaluation, evolution, encoders, morphology, or core.

## Deviations and open verification

- B1 uses the registered fail-stop option. Native headroom measurements at full worker load remain open, and the existing registered numeric timeouts were retained.
- S9 uses per-campaign fleet state on the current topics. A previously unseen campaign requires a retained heartbeat in the topic history before its silence can be judged.
- Native Windows verification remains open for Windows PowerShell 5.1, UAC and ProgramData ACL inheritance and ownership, task permissions and post-End state, Job Object assignment under Task Scheduler, cross-session mutex behavior, PawnIO and sensor readings, and changing and restoring multiple actual power schemes. The Windows kit was exercised through PowerShell 7.4.6 simulation on macOS.
- Two existing local A3 log files were retained in place and added to this checkout’s local Git exclude file. They are outside the commits.
