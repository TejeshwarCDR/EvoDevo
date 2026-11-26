READY FOR LAPTOPS: YES

# A1 — Final implementation audit (report only)

Read first: [AGENT_RULES.md](../AGENT_RULES.md). Audited on this Mac on 2026-11-26 (13:00–13:35 UTC), branch `amend3` at `94e5a14` before this report. No code, config or test was changed. Derive was run only in throwaway worktrees in the session scratchpad, and they were removed afterwards. No campaign was launched (R3). Every statement below quotes the command that was run or the file:line that was read.

## 1. Branch state

```
$ git fetch origin --tags
$ git rev-parse amend3 origin/amend3
94e5a14a3a4b29e8469b870aa5eef246f5e2a561
94e5a14a3a4b29e8469b870aa5eef246f5e2a561
$ git ls-remote origin refs/heads/amend3 refs/heads/main 'refs/tags/a3-impl-v2*'
94e5a14a3a4b29e8469b870aa5eef246f5e2a561  refs/heads/amend3
454f1377cf431b6c267eff93292ddb8766699387  refs/heads/main
35fee09addf331d6cb8a065cdefc6697a2e284d2  refs/tags/a3-impl-v2
7d6b35b57be2e1d15afa2f0ea447ba2f89fc1a86  refs/tags/a3-impl-v2^{}
$ git cat-file -t a3-impl-v2           -> tag (annotated)
  tagger TejeshwarCDR <tejeshwarcdr@gmail.com> 2026-11-26 18:23:55 +0530
$ git merge-base --is-ancestor a3-impl-v2 amend3   -> yes
$ git log --oneline a3-impl-v2..amend3
94e5a14 a3(F9): final checks and push report
$ git diff --stat 7d6b35b amend3 -- evodevo tests scripts .github   -> (empty: F9 added only its report)
```

**main.** `origin/main` = local `main` = `454f137`, parent `076dbe2`. Author and committer TejeshwarCDR; message `fleet: add fleet-check workflow`, no trailers.

```
$ git diff --name-status 076dbe2 origin/main
A  .github/fleet/fleet_check.py
A  .github/workflows/fleet-check.yml
 2 files changed, 457 insertions(+)
```

| File | blob on main | blob on amend3 |
|---|---|---|
| `.github/workflows/fleet-check.yml` | `28113df4842e3721f8c6b838956f0ab76ace216d` | `28113df4842e3721f8c6b838956f0ab76ace216d` |
| `.github/fleet/fleet_check.py` | `199a1b1f2161473c5eaaaccb0510c683bc892ebf` | `199a1b1f2161473c5eaaaccb0510c683bc892ebf` |

`gh workflow list` shows `fleet-check  active`. `gh api repos/TejeshwarCDR/EvoDevo/actions/runs` returns `total_count: 0`. At 13:03 UTC no scheduled run had happened yet. main was pushed at 12:30 UTC, and the next cron slot is 14:00 UTC.

**Result: PASS.** amend3 = origin/amend3; the tag is annotated, points to 7d6b35b, and is an ancestor of amend3; main's only commit since 076dbe2 adds exactly the two fleet files, byte-identical to amend3.

## 2. Commit hygiene

```
$ git merge-base --is-ancestor 076dbe2 amend3   -> yes
$ git rev-list --count 076dbe2..amend3          -> 28
$ git log --format='%an <%ae> / %cn <%ce>' 076dbe2..amend3 | sort | uniq -c
  28 TejeshwarCDR <tejeshwarcdr@gmail.com> / TejeshwarCDR <tejeshwarcdr@gmail.com>
```

| # | SHA | Author = committer | Subject |
|---:|---|---|---|
| 1 | 3cd4988 | TejeshwarCDR | a3(I0): rules, env, code map |
| 2 | 8ee9145 | TejeshwarCDR | a3(I0b): rebuild evogym from external/evogym |
| 3 | 988d75b | TejeshwarCDR | a3(I0b): record evogym wheel location |
| 4 | 594345b | TejeshwarCDR | a3(I1): Amendment 3 pre-registration |
| 5 | 67b807b | TejeshwarCDR | a3(I2): ranking, cache, cutoff, completeness |
| 6 | 4231378 | TejeshwarCDR | a3(I3): direct_v arm |
| 7 | 7cdef1f | TejeshwarCDR | a3(I4): odd N×N grids |
| 8 | 3f692b5 | TejeshwarCDR | a3(I5): notifications, watchdog, launcher |
| 9 | 93e29d0 | TejeshwarCDR | a3(I6a): grid-study, replay-check |
| 10 | 7fb0abc | TejeshwarCDR | a3(M1): record full grid study and 7x7 settings |
| 11 | f54004b | TejeshwarCDR | a3(I6b): bench, screen, derive |
| 12 | cc17d3b | TejeshwarCDR | a3(I7): rehearsal derive and launch path; dashboard legacy run key |
| 13 | 0981175 | TejeshwarCDR | a3(I7): progress and dashboard read grid-qualified A3 run directories |
| 14 | 9982627 | TejeshwarCDR | a3(I7): campaign pool exits when shut down before any task; complete_runs finds A3 runs |
| 15 | 7e7ff90 | TejeshwarCDR | a3(I7): watchdog reports a killed scheduler whose process group lives on |
| 16 | 2c35dd0 | TejeshwarCDR | a3(I7): rehearsal report |
| 17 | 7140657 | TejeshwarCDR | a3(I8): review |
| 18 | 1a4e870 | TejeshwarCDR | a3(I8b): review fixes |
| 19 | 5228d44 | TejeshwarCDR | a3(F1): Amendment 3.1 |
| 20 | 8365bc2 | TejeshwarCDR | a3(F2): Windows-native runtime |
| 21 | 2d7634a | TejeshwarCDR | a3(F3): run control |
| 22 | facc7e4 | TejeshwarCDR | a3(F4): heat and usability |
| 23 | 2abf7f4 | TejeshwarCDR | a3(F5): notifications and fleet check |
| 24 | a4ac885 | TejeshwarCDR | a3(F6): units, ledger, allocation |
| 25 | f573372 | TejeshwarCDR | a3(F8): review |
| 26 | c1b1f55 | TejeshwarCDR | a3(F7): Windows kit, team guide, rehearsal |
| 27 | 7d6b35b | TejeshwarCDR | a3(F8b): review fixes |
| 28 | 94e5a14 | TejeshwarCDR | a3(F9): final checks and push report |

All 28 use the `a3(ID): summary` format. The email of every author and committer is `tejeshwarcdr@gmail.com`.

**AI attribution.**

```
$ git log --format='%h%x00%B' 076dbe2..amend3 | grep -inE 'co-authored-by|claude-session|generated with|anthropic|claude|chatgpt|openai|copilot|gemini|codex|\bAI\b'
(no output)
$ git log --format='%h %(trailers:only,unfold)' 076dbe2..amend3   -> no trailers on any commit
$ git log --format=%B 076dbe2..origin/main | grep -iE 'co-authored|claude|anthropic|generated with'   -> none
$ git diff --name-only 076dbe2 amend3 | grep -iE 'claude|anthropic'   -> none
$ git diff 076dbe2 amend3 | grep -E '^\+' | grep -ciE 'claude|anthropic'   -> 6
```

The six added lines are descriptive mentions, not attribution: `AGENT_RULES.md:6` (the R2 rule itself), `reports/F9.md:26-27` (F9's own attribution search), `reports/I0.md:9` and `reports/I1.md:14` (local `.claude/` settings and a worktree path), and `CODE_MAP.md:162` (lists a local worktree branch name). Older mentions of "Claude Code" in `docs/LAB_MACHINE_SETUP.md`, `ENVIRONMENT_REPORT.md` and `docs/campaign_prep/ext/LAB_PROMPTS.md` predate 076dbe2 and are outside this range. The `"claude"` entry in the process allow-list at `evodevo/campaign/idle_gate.py:17` also predates it.

**Hooks.**

```
$ git config --show-origin --list | grep -i hook   -> no hook setting in any scope (system, global, local)
$ git config --get core.hooksPath                  -> exit 1 (unset)
$ ls .git/hooks                                    -> only the 14 stock *.sample files
```

`core.hooksPath` is not overridden, so git uses `.git/hooks`. That directory holds no active hook, so nothing ran or was bypassed. No `--no-verify` appears in any report.

**Result: PASS.**

## 3. Tests

Command, on the clean committed tree at `94e5a14` (`git status --porcelain` empty before the run), with PowerShell 7.4.6 (portable, osx-arm64) on PATH so the PowerShell tests run, as in F8b/F9:

```
.venv/bin/python -m pytest -q -p no:cacheprovider -rsfE
```

**2,013 passed, 35 failed, 7 skipped** (79 warnings) in 1,439.12 s (0:23:59), pytest exit 1. Started 12:58:07 UTC, ended 13:22:07 UTC. These are the same counts as F8b and F9.

Every failure is a documented Mac environment failure ([ENV_MAC.md](../ENV_MAC.md) lines 87–95), matched by test name:

| ENV_MAC group (documented cause) | n | Failed tests in this run |
|---|---:|---|
| A: torch build tag `2.14.0` here vs recorded `2.14.0+cpu` | 3 | `test_a2_plan.py::test_only_a_test_labelled_config_may_skip_the_config_check`, `::test_launch_checks_pass_for_production_on_this_machine`, `::test_installed_versions_equal_the_recorded_ones_on_this_machine` |
| B: `thermal-validated` CPU profile needs the lab's 28-CPU P/E layout | 5 | `test_a2_superseded.py::test_the_launcher_refuses_it_too`, `test_dry_run.py::test_run_script_dry_run_writes_nothing_and_prints_everything`, `::test_dry_run_of_a_non_campaign_design_shows_no_calendar`, `test_mirror_disk.py::test_cli_refuses_same_disk_mirror_and_override_is_recorded`, `test_operations.py::test_launcher_starts_and_cleans_tiny_surrogate_campaign` |
| C: macOS shell tooling (no `setsid`, BSD `find`); C2 was fixed in I5 | 2 | `test_operations.py::test_stop_script_kills_process_group_and_tmux_session`, `::test_stale_session_with_dead_scheduler_is_never_silently_attached` |
| D: root-held power-control supervisor (sysfs, `runuser`, root) | 7 | `test_production_launcher_lifecycle.py::test_controls_wait_for_delayed_scheduler_and_normal_completion`, `::test_ssh_hangup_does_not_release_controls`, `::test_scheduler_startup_failure_restores_once_without_orphan`, `::test_controlled_stop_restores_and_reaps_guardian`, `::test_guardian_signal_restores_exactly_once[SIGINT]`, `[SIGTERM]`, `::test_production_dry_run_applies_verifies_restores_without_campaign` |
| E: no `sched_setaffinity`; process-group behaviour | 2 | `test_worker_pool.py::test_workers_get_distinct_cpu_affinity_sets`, `::test_campaign_workers_survive_a_group_sigint_only_when_asked[True]` |
| F: psutil absent (`.venv/bin/python -c "import psutil"` → `ModuleNotFoundError`, also in the log). ENV_MAC lists this group by file. | 14 | `test_b1_b2.py` (4: `test_b2_runs_with_surrogate_evaluator…`, `test_b2_warm_up_runs_once…`, `test_b2_warm_up_disabled…`, `test_b2_ascending_order…`), `test_cli.py::test_sigint_during_a_stage_leaves_a_resumable_manifest_and_resume_completes_it`, `test_report.py` (3), `test_telemetry.py` (6) |
| G: this Mac's copy of the original campaign is 43,036 bytes larger than the lab's | 2 | `test_amend2.py::test_committed_files_equal_a_fresh_derivation_from_the_preflight_and_original_campaign`, `::test_derive_is_deterministic_and_matches_the_committed_files_apart_from_stamp_and_commit` |

There are no dirty-tree failures. The known flaky `test_crash_yields_error_after_retry_and_pool_continues` passed.

**Skips (7)**, all platform or hardware guards (ENV_MAC.md:76):
- `test_mirror_disk.py:162` (backup disk not mounted);
- `test_scheduler_resume.py:63,73,81,91` (lab thermal profile);
- `test_affinity.py:19,37` (no `sched_setaffinity`).

**Tree afterwards:** `git status --porcelain` printed nothing, both after the full run and after the targeted run in §4. No file needed restoring (R11).

**Result: PASS** (matches the Mac baseline exactly; no undocumented failure).

## 4. Feature checklist

The **Result** column comes from a separate verbose run of the 79 listed tests after the full run (`pytest -v -p no:cacheprovider` on the node IDs below): **101 passed** (the 79 node IDs, some parametrized), 0 failed, 0 skipped, 366.56 s, exit 0, PowerShell 7.4.6 on PATH. Each of the 79 node IDs appears with PASSED (`comm` of the list against the PASSED IDs is empty). Every one of these tests also passed in the full run in §3 (none is in its failure or skip list). Where a row names several tests, all are listed.

| # | Feature | Implementation (file:function) | Tests (all `tests/…`) | Result |
|---:|---|---|---|---|
| 1 | direct_v arm | `evodevo/evolution/samplers.py:188` `ValidityFilterSampler` (`initial` :235, `offspring` :256), `:281` `make_sampler` | `evolution/test_a3_direct_v.py::test_generation0_is_the_first_valid_genomes_of_the_arms_own_stream`, `::test_every_evaluation_is_valid_and_the_budget_counts_evaluated_genomes_only`, `::test_the_direct_arm_is_bit_identical_to_before_i3`; `experiments/test_a3_direct_v_fairness.py::test_direct_v_resolves_to_direct_plus_the_registered_block_and_passes`; `campaign/test_a3_direct_v_campaign.py::test_direct_v_real_ppo_run_is_all_valid_and_its_champion_is_reevaluable` | PASS |
| 2 | Invalid-below-valid ranking | `evodevo/evolution/ea.py:26` `selection_key` → `(bool(ind.valid), ind.fitness)`; used only when `valid_first` (`ea.py:65`) | `evolution/test_a3_ranking_cache.py::test_a_valid_genome_ranks_above_every_invalid_one_even_below_the_sentinel`, `::test_selection_inside_the_run_keeps_a_valid_body_scored_below_the_sentinel`, `::test_sentinel_tie_keeps_legacy_order_and_uses_valid_first_in_a3` | PASS |
| 3 | Cache equivalence | `evodevo/evaluation/cache.py:7` `FitnessCache`; `evodevo/evolution/eval_bookkeeping.py:125` `EvaluationTracker.evaluate` (a hit still costs a slot, `CACHE_CHARGING_POLICY` :31) | `evolution/test_a3_ranking_cache.py::test_a_cache_hit_consumes_a_slot_returns_stored_values_exactly_and_has_zero_wall_time`; `campaign/test_a3_cache_equivalence.py::test_cache_on_and_off_give_identical_runs_with_real_ppo` (real PPO; the simulator imports here: `import evogym.simulator_cpp` OK) | PASS |
| 4 | Dispatch cutoff and block rule | `evodevo/campaign/scheduler.py:271` `_cutoff_reached` (sticky), `:1051` `_block_skip`, `:1087` `_enter_unit_cutoff`; `evodevo/campaign/amend3.py:104` `block_skip_reason`; `evodevo/campaign/a3_units_runtime.py:224` `projection_skip` (v2: measured throughput) | `campaign/test_a3_campaign.py::test_the_cutoff_drains_mid_phase_checkpoints_and_dispatches_nothing_new`, `::test_a_block_whose_p95_finish_is_after_the_cutoff_is_skipped_with_its_stages`, `::test_refill_checks_cutoff_between_submissions`, `::test_a_legacy_plan_has_no_cutoff_and_writes_no_final_record`; `extension/test_a3_f6.py::test_block_rule_uses_measured_throughput_and_missing_throughput_stops` | PASS |
| 5 | Odd N×N grids | `evodevo/core/config.py:53` `check_grid_size` (odd ≥ 5; even refused for the centre seed) | `core/test_a3_grid_size.py::test_odd_sizes_of_at_least_five_are_accepted`, `::test_even_sizes_raise_the_centre_cell_error`; `evolution/test_a3_grid_bitidentity.py::test_every_arm_is_bit_identical_to_before_i4_at_5x5`; `evaluation/test_a3_grid_env.py::test_real_ppo_scheduler_run_trains_7x7_bodies` | PASS |
| 6 | Grid decisions (7×7) | `evodevo/experiments/grid_settings.py:81` `load_grid_decisions`, `:106` `grid_arm_kwargs`, `:174` `grid_gen0_sampler`; record `docs/campaign_prep/a3/A3_GRID_DECISIONS.json` (sha256 `2e4779b8…84dd`, format `evodevo-a3-grid-decisions-v1`, study commit `93e29d0`, full study) | `experiments/test_a3_grid_settings.py::test_the_committed_m1_record_builds_seven`, `::test_resolved_configs_and_kwargs_at_n`, `::test_explicit_five_keeps_todays_settings` | PASS |
| 7 | Amendment 3 and 3.1 | `docs/campaign_prep/a3/AMENDMENT_3.md` (sha256 `e16e7f6dd4a299437689b28e2e812791879032ce84401efeaa98cc27960b1757`; only commit touching it `594345b` I1), `AMENDMENT_3_1.md` (`8496ab600945afefd9d99ec03e1aba63f1bfe498ff2079e4dd33bc5d68a81405`; only commit `5228d44` F1), `a3_registration.json` (`fb89aca3…f0f7`, has key `"3.1"`) | consistency checked below; `extension/test_a3_f6.py::test_committed_units_file_matches_the_registration`, `::test_initial_allocation_follows_amendment_3_1_section_4` | PASS |
| 8 | Units and ledger | `evodevo/extension/a3_units.py:67` `generate`, `:178` `check`; `evodevo/extension/a3_ledger.py:212` `assign`, `:294` `reassign`, `:319` `release`, `:92` `require_mac` | `extension/test_a3_f6.py::test_units_generation_is_deterministic_and_check_refuses_hand_edits`, `::test_ledger_transitions_history_and_replay`, `::test_only_the_mac_changes_the_ledger`; CLI `amend3 check --units` → `byte-for-byte check PASS` (exit 0) | PASS |
| 9 | Derive and check (acer, msi, lenovo) | `evodevo/extension/a3_alloc.py:287` `derive`, `:642` `check`, `:625` `verify_record` (launch-time) | CLI below; `extension/test_a3_f6.py::test_committed_initial_configs_pass_check` | PASS |
| 10 | Automatic derive after a screen | `evodevo/campaign/a3_units_runtime.py:561` `run_screen_unit` (locks the record, `resolved_plan` → `scheduler._set_plan`; both-fail → `screen_failed` HIGH, stop) | primary: `extension/test_a3_f6.py::test_screen_applies_the_rules_locks_the_decisions_and_continues`; fallback: `::test_primary_failing_its_gates_screens_the_fallback`; both fail: `::test_both_candidates_failing_stops_with_a_high_alert` | PASS |
| 11 | freeze, drain, stop, stop-oa, resume-after-oa | `evodevo/campaign/ctl.py` `Controller.freeze` :819, `.drain` :885, `.stop` :931, `.stop_oa` :939, `.resume_after_oa` :1028; `evodevo/campaign/runcontrol.py:102` `RunControl.gate` :177 | `campaign/test_f3_resilience.py::test_freeze_suspends_real_workers_and_resume_continues_identically`, `::test_drain_finishes_running_trainings_then_exits_and_is_not_auto_resumed`, `::test_stop_exits_within_60_s_discarding_in_flight_and_resume_is_identical`, `::test_stop_oa_stops_the_a3_campaign_but_leaves_unrelated_processes_alone`; `campaign/test_f8b_fixes.py::test_b2_stop_oa_refuses_and_ends_nothing_while_an_a2_campaign_runs`, `::test_b2_stop_oa_is_refused_on_the_lab`; `campaign/test_f4_governor.py::test_resume_after_oa_starts_the_bridge_task_when_no_command_is_configured` | PASS |
| 12 | Intent and auto-resume | `evodevo/campaign/intent.py:132` `update` (compare-and-set), `:86` `read_checked`; `ctl.py:1058` `Controller.autoresume`, `:1134` `autoresume_decision` | `campaign/test_f3_control.py::test_intent_updates_are_compare_and_set_and_logged`, `::test_autoresume_relaunches_running_or_crashed_and_gives_up_after_three`; `campaign/test_f3_resilience.py::test_watchdog_marks_a_killed_scheduler_crashed_and_autoresume_relaunches_it`; `campaign/test_f8b_fixes.py::test_s10_an_unreadable_intent_keeps_the_owners_freeze` | PASS |
| 13 | CPU-time timeouts | `evodevo/platform/cputime.py:43` `CpuTimeout`; pool `timeout_clock="cpu"` in `evodevo/parallel/worker_pool.py`; fail-stop in `scheduler.py` (:1195) | `platform/test_f3_suspend_cputime.py::test_cpu_timeout_fires_on_cpu_time_only_with_a_fake_clock`, `::test_a_frozen_child_is_not_timed_out_for_its_frozen_time`, `::test_pool_timeout_clock_cpu_ignores_idle_time_and_wall_keeps_the_old_timeout`; `extension/test_a3_f6.py::test_b1_production_cpu_timeout_leaves_the_seed_unsettled`; `campaign/test_f8b_fixes.py::test_b1_the_scheduler_journals_cpu_seconds_counts_cpu_timeouts_and_alerts_for_a3_only` | PASS |
| 14 | Heat governor and missing-sensor fallback | `evodevo/campaign/governor.py:134` `Governor`, `:331` `_heat_rules`, `:298` `_heat_sample` (no reading for 5 min → one alert, duty cycle 40/10 at `workers_day`, :303–312) | `campaign/test_f4_governor.py::test_sustained_heat_halves_then_freezes_all_then_thaws_step_by_step`, `::test_no_reading_for_5_minutes_alerts_once_and_duty_cycles_with_the_day_count`, `::test_sensors_file_readings_ok_unavailable_stale_missing_and_garbage`; `campaign/test_f4_governor_e2e.py::test_heat_freezes_half_then_all_then_thaws_and_the_records_are_identical` | PASS |
| 15 | Rest breaks | `governor.py:387` `_rest_rules` | `campaign/test_f4_governor.py::test_rest_after_120_minutes_of_compute_freezes_all_for_10_minutes` | PASS |
| 16 | Day and night workers | `governor.py:404` `_day_workers`, `:94` `default_night_workers`, `:118` `in_day` | `campaign/test_f4_governor.py::test_day_and_night_worker_counts_freeze_and_thaw_at_the_boundaries` | PASS |
| 17 | Battery pause | `governor.py:419` `_battery_rules` | `campaign/test_f4_governor.py::test_more_than_2_minutes_on_battery_freezes_all_and_plugging_in_thaws` | PASS |
| 18 | RAM guard | `governor.py:437` `_ram_rules` | `campaign/test_f4_governor.py::test_low_ram_freezes_one_worker_at_a_time_and_thaws_one_at_a_time` | PASS |
| 19 | Notification events | `evodevo/campaign/events.py:112` `CampaignEvents`; `evodevo/campaign/ntfy.py:67` `AsyncNotifier`, `:175` `Deduper` (30 min) | `campaign/test_a3_notify.py::test_scheduler_notifies_every_event_with_machine_titles`; `campaign/test_f5_notify.py::test_the_deduper_suppresses_identical_notifications_for_30_minutes` | PASS |
| 20 | Heartbeats | `evodevo/campaign/heartbeat.py:138` `build`, `:225` `post`; `evodevo/campaign/watchdog.py:358` `heartbeat` | `campaign/test_f5_notify.py::test_the_heartbeat_payload_has_every_field_and_no_fitness`, `::test_the_watchdog_posts_a_heartbeat_every_30_minutes_and_retries_after_5` | PASS |
| 21 | Fleet check (main = amend3) | `.github/fleet/fleet_check.py:275` `run`; `.github/workflows/fleet-check.yml`; blob IDs identical on main and amend3 (§1) | `campaign/test_f5_fleet.py::test_silent_machine_raises_one_high_alert`, `::test_missing_secrets_mean_not_configured_and_no_fleet_topic_posts_nothing`; `campaign/test_f8b_fixes.py::test_s9_a_finished_campaign_cannot_hide_a_silent_one_on_the_same_machine` | PASS (Mac); not yet run on GitHub (0 runs, no secrets) |
| 22 | Windows platform layer | `evodevo/platform/winapi.py` (`create_kill_on_close_job` :150, `assign_current_process` :166, `claim_singleton` :137, `pid_alive` :109); `evodevo/platform/process.py` (`terminate_tree` :122, `contain_process_tree` :106, `cpu_seconds` :273, `suspend_tree` :156) | `platform/test_process.py::test_windows_terminate_tree_kills_the_job_then_falls_back_to_the_pid`, `::test_cpu_seconds_on_windows_uses_get_process_times`; `campaign/test_f2_windows_runtime.py::test_the_runtime_imports_without_posix_only_modules`; `campaign/test_f8b_fixes.py::test_s3_an_a3_scheduler_refuses_to_run_outside_its_job_object` | PASS, mocks only (§6) |
| 23 | LF/CRLF hash invariance | `evodevo/platform/hashing.py:31` `normalize_newlines`, `:39` `file_sha256`; `.gitattributes` | `platform/test_files_hashing_system.py::test_text_hash_ignores_crlf_and_equals_the_raw_hash_for_lf`, `::test_every_tracked_text_file_hashes_exactly_as_before`; `extension/test_f2_line_endings.py::test_derive_record_and_hashes_are_identical_for_lf_and_crlf_inputs`, `::test_check_passes_on_crlf_copies_of_the_written_plan_and_lock_hash_is_unchanged`; `campaign/test_f8b_fixes.py::test_n2_gitattributes_forces_lf_for_every_suffix_hashed_as_text` | PASS |
| 24 | install.ps1 (idempotent, -Uninstall) | `scripts/win/install.ps1` (`param` :62, `-Uninstall` :63; saved state `%ProgramData%\EvoDevo\install_state.json`, :43) | `campaign/test_f7_windows_kit.py::test_install_on_a_fresh_laptop_does_every_step_once`, `::test_install_again_changes_nothing_and_keeps_the_saved_power_value`, `::test_uninstall_removes_tasks_and_shortcuts_and_restores_the_power_setting`, `::test_s8_restores_two_schemes_and_retries_autoresume_deletion_elevated`, `::test_the_windows_manifest_is_the_lab_list_with_torch_and_evogym_moved_out_and_colorama_added` | PASS, under pwsh 7.4.6 `-Simulate` only (§6) |
| 25 | TEAM_GUIDE.md | `docs/campaign_prep/a3/TEAM_GUIDE.md` (51 lines) | `campaign/test_f7_windows_kit.py::test_the_team_guide_names_the_six_shortcuts_and_the_never_list`, `::test_the_scheduled_tasks_are_what_ctl_and_the_guide_expect` | PASS. The phone number is still blank (`TEAM_GUIDE.md:51`). |

**Grid decisions: the 7×7 values** (`A3_GRID_DECISIONS.json` `grids["7"]`, status **PASS**):

| Setting | 7×7 | 5×5 (frozen) |
|---|---|---|
| shared dev steps T | 320 (NCA selects 320, rule_based 280; shared = max) | 100 |
| readout window W | NCA 50, rule_based 6 | NCA 50, rule_based 6 |
| direct `mutation_rate` | 0.07813987022350397 | 0.15353558052434457 |
| direct_v `mutation_rate` | 0.07813987022350397 (= direct, as §2 requires) | 0.15353558052434457 |
| rule_based `mutation_rate` | 0.03458539264140582 | 0.07785310734463277 |
| NCA `mutation_sigma` | 2.099260823653644e-08 | 0.03045437279788335 |
| direct_v gen-0 sampler | `rejection` | `rejection` |

9×9 and 11×11 are `CALIBRATION_FAILED` and are refused by the loader (`test_an_incomplete_or_malformed_record_refuses` passed in §3). The NCA 7×7 sigma is tiny. `reports/M1.md:125` says it is a measured result after six downward decade extensions, and fresh verification gave 2.5500 cells (target 2.5 ± 0.5, M1.md:123). It is not a rounding to zero. See risk 8.

**Amendment 3 / 3.1 against the generated configs.**
- **Input hashes.** All three decision records (`A3_{ACER,MSI,LENOVO}_DECISIONS.json` `inputs`) record:
  - `AMENDMENT_3.md` = `e16e7f6d…1757`;
  - `AMENDMENT_3_1.md` = `8496ab60…1405`;
  - `a3_registration.json` = `fb89aca3…f0f7`;
  - `A3_UNITS.json` = `5dc84667…b161`;
  - `A3_GRID_DECISIONS.json` = `2e4779b8…84dd`.

  Each equals `shasum -a 256` of the file at HEAD. `A3_GRID_DECISIONS.json` itself records `AMENDMENT_3.md` = `e16e7f6d…1757`.
- **3.1 §4 allocation vs the queues** (`AMENDMENT_3_1.md:114-117` vs each record's `queue`):
  - acer: UpStepper direct_v s0–3, then R-UpStepper s0–3.
  - msi: S-Pusher → Walker direct_v s0–4 → UpStepper direct_v s9 → R-UpStepper s9.
  - lenovo: S-Carrier, then the Carrier blocks for the 4 arms, s0–2 then s3–4.
  - All three match.
- **Cutoffs.** 3.1 change 1 (Walker direct_v seeds 0–4) matches msi's `Walker-v0:g5:s0-4`. 3.1 change 3 cutoffs (`AMENDMENT_3_1.md:88-89`): every laptop `unit_cutoffs` entry is `2026-12-18T18:00:00+05:30`. The laptops have no E4, so the 12-19 cutoff does not appear.
- **Records.** Every record has label `PRODUCTION`, status `FINAL`, format `evodevo-a3-machine-decisions-v2`, `machine_os` `Windows`, ledger revision 1.

**Derive and check: commands and config hashes.**

```
$ .venv/bin/python -m evodevo.extension amend3 check --machine acer     -> a3-acer: byte-for-byte check PASS   (exit 0)
$ .venv/bin/python -m evodevo.extension amend3 check --machine msi      -> a3-msi: byte-for-byte check PASS    (exit 0)
$ .venv/bin/python -m evodevo.extension amend3 check --machine lenovo   -> a3-lenovo: byte-for-byte check PASS (exit 0)
$ .venv/bin/python -m evodevo.extension amend3 check --units            -> byte-for-byte check PASS            (exit 0)

# derive, in a throwaway detached worktree at 94e5a14 (PYTHONPATH=worktree), then git status / git diff there:
a3-acer:   revision 1 ledger r1 label=PRODUCTION lock=5d447dc4d9adb350865a9eed1abdc183a9c363a2395d1352d79653cc323c31de plan=0479d379f5c215fb50bff1a7dd03f2b7a728fd4b86b776003885a95a6e115d35
a3-msi:    revision 1 ledger r1 label=PRODUCTION lock=715856b7f0ded27fbd3b62e9ef07927b0f1f25ad3587c6f6451d14959627288b plan=367b3129babad4e2f61bd5ce44560532d5a25d70ba04137d27efaed4c49e6f60
a3-lenovo: revision 1 ledger r1 label=PRODUCTION lock=4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945 plan=4187d2938d23ace3df87f2c5847ec2b3c777f0f883c4faaec60ae768bd502e56
```

| Machine | campaign_id | plan hash (= committed record) | lock hash | sha256 of `evodevo/experiments/configs/campaign_a3_<m>.yaml` |
|---|---|---|---|---|
| acer | a3-acer | `0479d379f5c215fb50bff1a7dd03f2b7a728fd4b86b776003885a95a6e115d35` | `5d447dc4d9adb350865a9eed1abdc183a9c363a2395d1352d79653cc323c31de` | `b39d6d350fd616665916312e2c3e69ce3e69a8597d313702fd621aa64157ec23` |
| msi | a3-msi | `367b3129babad4e2f61bd5ce44560532d5a25d70ba04137d27efaed4c49e6f60` | `715856b7f0ded27fbd3b62e9ef07927b0f1f25ad3587c6f6451d14959627288b` | `ca240956fce05c1c78fcdf9ed79bb5b82f9ef4fdf7daa329497514983dc232ae` |
| lenovo | a3-lenovo | `4187d2938d23ace3df87f2c5847ec2b3c777f0f883c4faaec60ae768bd502e56` | `4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945` | `c0027ddd3d3a7500e2d46f16ecb48ce3467d532b319abbc3a3bc772ce65da2c8` |

In the worktree, the fresh derive left the three YAMLs byte-identical. It changed only one line in each of the six decision files: `"commit": "c1b1f55…"` became `"commit": "94e5a14…"` (and the same in the `.md`). The plan and lock hashes were unchanged. See risk 2.

## 5. Legacy safety (R4)

**BEHAVIOURAL hunks on legacy paths: none.**

- `git diff --stat 076dbe2 amend3 -- evodevo/{evaluation,evolution,encoders,morphology,parallel,core,campaign}`: 42 files, +9,263/−283. Every training-path hunk was classified in the report of the prompt that made it (I2–I7, F2–F6, F8b), and every classification is NO-OP or NEW-PATH-ONLY.
- The only review that found BEHAVIOURAL legacy hunks was `I8_REVIEW.md:208`: 22 hunks, grouped as blockers B1 (event system on legacy schedulers), B2 (valid-first sort ties) and B8 (empty-pool shutdown). `I8b.md:16,17,23` resolved all three. `F8_REVIEW.md:193` re-checked parallel and campaign after F2–F7: "No BEHAVIOURAL hunk on a legacy path." `F8b.md:75-87` classified F8b's own hunks as NO-OP/NEW-PATH-ONLY, and F9 changed no code (`git diff --stat 7d6b35b amend3 -- evodevo tests scripts .github` is empty).
- I re-read the gates that I8b introduced, and they are present at HEAD:
  - B1: `evodevo/campaign/scheduler.py:186-189`. `self.events = None`; `CampaignEvents` is constructed only `if plan.amendment3 is not None`.
  - B2: `evodevo/evolution/ea.py:65`. `self.selection_key = selection_key if valid_first else lambda ind: ind.fitness`. `valid_first` is `True` only at `scheduler.py:366` (`self.plan.amendment3 is not None`) and at `scheduler.py:962`, inside the cutoff branch, which a legacy plan never reaches (no cutoff: `test_a_legacy_plan_has_no_cutoff_and_writes_no_final_record`).
  - B8: `scheduler.py:879`. `shutdown_empty_pool=self.plan.amendment3 is not None`; the default in `parallel/worker_pool.py:334` is `False`.
- Bit-identity tests passed in §3: `test_the_direct_arm_is_bit_identical_to_before_i3` and `test_every_arm_is_bit_identical_to_before_i4_at_5x5`. The `test_extension_invariance.py` and `test_a2_*` suites are not in the failure list except for the documented ENV_MAC entries.

**Legacy config hashes, before and after: identical.**

| Config | "Before" source | config_hash before | config_hash now (94e5a14) | lock_hash before (076dbe2) | lock_hash now |
|---|---|---|---|---|---|
| `benchmark.yaml` (original, `20260930T044002Z`) | the campaign's own `results/campaign/20260930T044002Z/manifest.json` `config_hash`, and recomputed with the pre-A3 code at `076dbe2` | `e50111cbefae4089462d81b33d79f38c1b97e302d3c8f63eed4f3fd052a55cd0` (both) | `e50111cbefae4089462d81b33d79f38c1b97e302d3c8f63eed4f3fd052a55cd0` | `e5c2aa7547d4e08e6e0dad9e57f5a6e928355b3c671606d867f7709b404af638` | `e5c2aa7547d4e08e6e0dad9e57f5a6e928355b3c671606d867f7709b404af638` |
| `campaign_a2.yaml` (a2-production) | the campaign's own `results/campaign/a2-production/manifest.json` `config_hash`, and recomputed at `076dbe2` | `ff8d339ee1f232eeab05eddafa5cbdc8fe8c2893c733a0028352ebe3c715c814` (both) | `ff8d339ee1f232eeab05eddafa5cbdc8fe8c2893c733a0028352ebe3c715c814` | `4a0623d34ade109d25c9f4961de0a8e939897652e9f1d9d1289e89520d3534d3` | `4a0623d34ade109d25c9f4961de0a8e939897652e9f1d9d1289e89520d3534d3` |

Method:
- "Now": `CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(...)).config_hash` and `compute_lock_hash(resolve_configs(...))`, run in the main tree.
- "Before (076dbe2)": the same calls with `PYTHONPATH` set to a detached worktree at `076dbe2` in the scratchpad. The worktree got a copy of the git-ignored `final_estimate.json`, which the original plan needs, and was removed afterwards.
- Neither plan contains an `amendment3` key.
- `git diff --stat 076dbe2 amend3 -- evodevo/experiments/configs/benchmark.yaml evodevo/experiments/configs/campaign_a2.yaml` is empty.

**Result: PASS.**

## 6. Verified only on Windows (to be proven in S2 on the first laptop)

Everything below was exercised on this Mac only with mocks, a faked `kernel32`, or PowerShell 7.4.6 under `-Simulate`. Sources: `F2.md:222-235`, `F3.md:241-249`, `F4.md:228,261,265`, `F5.md:261`, `F7.md:247-252`, `F8b.md:91`.

1. **Build and environment:**
   - EvoGym 2.0.0 built from `external\evogym` at `f63c649c` with VS 2022 and CMake (MSVC, pybind11 2.9, Python 3.10.20), and the smoke test.
   - The `torch==2.14.0+cpu` cp310 win_amd64 wheel exists and reports `2.14.0+cpu` (the launch gate compares the exact string, `evodevo/campaign/amend2.py:53-57`).
   - `pip freeze` equals `scripts/win/requirements-windows.txt` plus torch and evogym.
2. **Real kernel32/msvcrt calls in `evodevo/platform/winapi.py` and `process.py`:**
   - ctypes signatures.
   - Job Object creation and assignment (`create_kill_on_close_job`, `assign_current_process`), including nested jobs under Windows Terminal or VS Code and under Task Scheduler.
   - Kill-on-close really ending the workers.
   - Breakaway; `CREATE_NO_WINDOW`; `BELOW_NORMAL` inherited.
   - `GetProcessTimes` (CPU seconds), `GetSystemPowerStatus` (battery), `GlobalMemoryStatusEx` (RAM guard), `GetLogicalProcessorInformationEx` (cores), `SetThreadExecutionState` (keep awake), `msvcrt.locking`.
   - The cross-session scheduler mutex (`claim_singleton`).
3. **Process control:**
   - psutil suspend/resume for freeze and the governor.
   - Detached start surviving the console window being closed.
   - `stop.request` graceful stop.
   - The async-exception CPU-time timeout under Windows CPython.
   - Atomic replace under real sharing violations.
   - `launch-windows --resume` as the relaunch command.
4. **Windows PowerShell 5.1:**
   - `evodevo.ps1`, `install.ps1`, `evodevo_button.ps1`, `evodevo_sensors.ps1`. They are 5.1-compatible by construction and tested only under pwsh 7.4.6.
   - UAC prompts.
   - The ProgramData ACL and ownership (F8b B3).
5. **Task Scheduler:**
   - Whether the task SDDL lets a non-elevated owner `/Run` and `/End` "EvoDevo sensors".
   - Whether a non-elevated owner can register the logon-triggered "EvoDevo autoresume" task.
   - Whether ending the autoresume task kills the campaign it relaunched.
   - The post-`/End` state that `stop-oa` relies on (F8b S2).
6. **Sensors:**
   - LibreHardwareMonitor 0.9.6 and PawnIO 2.1.0 giving real temperatures through `evodevo_sensors.ps1` → `sensors.json`.
   - Whether online-assessment proctoring objects to the PawnIO driver that stays installed after `stop-oa` (F4 open question 4).
7. **Power:**
   - Whether each laptop's active plan accepts maximum processor state 99 % (Modern Standby plans hide it) and whether turbo actually stops.
   - Restoring several real power schemes on `-Uninstall` (F8b S8).
8. **Git for Windows:**
   - Whether it honours `.gitattributes` on clone.
   - Whether `amend3 check --machine X` on the laptop prints PASS, which proves its hashes equal the Mac's.
9. **Determinism:** whether the Windows/AMD replay check (3.1 change 5; `amend3 replay-check`) is IDENTICAL or DIFFERENT.
10. **Timing:** CPU-time headroom at full worker load on each laptop. Under F8b's fail-stop rule (`F8b.md:19`), a CPU timeout stops the campaign.

## 7. Open issues and risks (most serious first)

1. **The Windows runtime has never run on Windows (§6).** Every Windows branch was tested only with mocks or under pwsh 7.4.6 `-Simulate` on macOS. The most likely S2 failures are the ones a mock cannot show: Job Object assignment under Task Scheduler or a nested job, the task SDDL letting the owner `/Run` and `/End`, Windows PowerShell 5.1, and the EvoGym MSVC build. *Mitigation:* run S2 completely on one laptop, including the replay check and a real freeze, stop-oa and resume-after-oa, before installing the other two.
2. **The decision records name the wrong commit.** All three `A3_*_DECISIONS.json` record `"commit": "c1b1f55…"` (and so do their `.md` files). At `c1b1f55`, 21 of the 217 hashed inputs differ from the recorded sha256 (for example `evodevo/campaign/a3_launch.py`, `a3_units_runtime.py`, `ctl.py`, `events.py`). At `7d6b35b` and `94e5a14`, all 217 match. F8b re-derived them with its patch applied on top of c1b1f55 and committed them in 7d6b35b. *Effect on launch:* none. `a3_alloc.py:625-640` `verify_record` checks each input's sha256 and re-derives with the recorded commit string, and `check` passes (§4). *Effect on provenance:* the commit field does not identify the code that the plan hash covers. Cite the plan hash and the input hashes, or `a3-impl-v2` (7d6b35b), not `c1b1f55`. Do not run `derive` on a laptop, because it would rewrite this field and dirty the tree, which the launch gate refuses (`a3_launch.py:76-81`).
3. **CPU-time timeouts stop a campaign, and the laptops' headroom has not been measured.** Under F8b's registered fail-stop rule (`F8b.md:19`), a surfaced CPU timeout stops the A3 campaign with a HIGH alert. Auto-resume and the shortcuts then leave it stopped, and it needs an explicit resume. `F8b.md:91` lists "native headroom measurements at full worker load" as open. A laptop slower than the timeouts assume would therefore stop repeatedly and lose wall time before 2026-12-18. *Mitigation:* in S2/S3, compare measured CPU seconds per training against the configured limits on each laptop.
4. **No off-machine copy of laptop results.** The mirror is refused on Windows (`a3_launch.py:269`, `:448`: "--mirror-dir is not available on Windows (the mirror uses rsync)"). `grep -iE "backup|mirror|export-run|copy .*results"` finds nothing in `WINDOWS_SETUP.md`, `TEAM_GUIDE.md` or `AMENDMENT_3_1.md`. A lost or wiped laptop (shared with a teammate until about 19 December) loses all of its runs. *Mitigation:* decide a periodic copy of `results/a3/` (for example a daily zip to the Mac) before handover.
5. **Fleet monitoring is off, and with no secrets it does not fail visibly.** `gh secret list` is empty. `fleet_check.py:347-350`: when `FLEET_TOPIC` is unset, every message is printed as `NOT POSTED (no FLEET_TOPIC secret)`, and the run returns 0 (only a failed post sets `code = 1`, `:356`). Scheduled runs will be green and deliver nothing. This contradicts `F9.md:92` ("If `FLEET_TOPIC` is missing … a scheduled run fails (exit 1)"); the code is right, and the F9 sentence is wrong. *Mitigation:* add the five secrets (§8), then run the workflow once by hand with `dry_run` and once without it.
6. **The measured-throughput block is not covered by any in-repo guide.** The v2 block rule needs `throughput:` in the laptop's `campaign.local.yaml` (`localcfg.py:577-587`, "written in S3"). Without it, a block's start decision is `throughput_missing` (`a3_units_runtime.py:253-256`), and the campaign stops (`test_block_rule_uses_measured_throughput_and_missing_throughput_stops`). Neither `WINDOWS_SETUP.md` nor `TEAM_GUIDE.md` mentions `throughput` or `amend3 bench`. The S3 prompt must cover it.
7. **TEAM_GUIDE.md:51 still has a blank phone number** ("Phone: ______________ (write it here)"). Fill it in, or write it on the printed copy, before handover.
8. **Scientific limitations (documented, not implementation defects).**
   - NCA 7×7 `mutation_sigma` = 2.1e-08 after six decade extensions (`M1.md:125`).
   - NCA's deployed 5×5 readout gives mean displacement 10.15 cells against the calibrated 2.69 (`M1.md:140`).
   - 9×9 and 11×11 are not deployable (`M1.md:145-146`).
   - Carry all of these into interpretation, as M1 says (`M1.md:148`).
9. **msi queue order is still an open question** (`F6.md:231,259`). msi runs Walker s0–4 (priority 2) before UpStepper s9 (priority 1), because 3.1 §4 lists them in that order. If priority should win, the fix is one `amend3 reassign --before` on the Mac before msi starts. That would give msi a new config revision.
10. **The lab is not derived** (S-Pusher decisions and the B18 bench are needed). This is expected and does not affect the laptops.
11. **Mac housekeeping (does not affect laptops).**
    - Two stale worktrees: the scratchpad `wt` at `d999bee` from an earlier session, and `.claude/worktrees/agent-a0a83c152ec67c94c`.
    - The Mac's `external/evogym` has a modified `.gitignore` and an untracked `requirements-working.txt` (`git -C external/evogym status --short`).
    - psutil is absent in the Mac `.venv` (ENV_MAC group F).
    - `tests/parallel/test_worker_pool.py::test_crash_yields_error_after_retry_and_pool_continues` is known to be flaky under load. It passed in this run.

## 8. Laptop instructions

| Item | Value | Evidence |
|---|---|---|
| Repository URL | `https://github.com/TejeshwarCDR/EvoDevo.git` (public) | `git remote -v`; `gh repo view` → `"visibility":"PUBLIC"` |
| Clone | `git clone -c core.autocrlf=false https://github.com/TejeshwarCDR/EvoDevo.git C:\evodevo\EvoGym_Project` | `WINDOWS_SETUP.md:67` |
| Branch | **`amend3`**, checked out *as a branch* (`git checkout amend3`). A detached checkout of a SHA or of the tag fails the launch gate. | `a3_launch.py:53` `BRANCH = "amend3"`; `:67-84` `check_git` fails unless `rev-parse --abbrev-ref HEAD` is `amend3` and nothing outside `results/` is uncommitted |
| Exact commit | The tip of `amend3`, which is the commit `a3(A1): audit` that adds this report. Its parent is `94e5a14a3a4b29e8469b870aa5eef246f5e2a561`. Its code, configs and tests are those of tag `a3-impl-v2` = `7d6b35b57be2e1d15afa2f0ea447ba2f89fc1a86`. A commit cannot contain its own SHA, so the SHA is printed when this report is pushed. Verify on the laptop: `git rev-parse HEAD~1` → `94e5a14a…e561`, and `git diff --quiet a3-impl-v2 HEAD -- . ":(exclude)docs/campaign_prep/a3/reports"` → exit 0. | §1 |
| external/evogym | **A separate clone, not a submodule**: no `.gitmodules`; `.gitignore:21` `external/evogym/` (`git check-ignore -v`). Upstream `https://github.com/EvolutionGym/evogym.git` at **`f63c649c688adda1accad5f86731aad96606388a`** (`describe`: `2.0.0-4-gf63c649`), with three simulator submodules: pybind11 `bcb6d63c`, glfw `df8d7bc8`, glew `7c2b7514`. | `WINDOWS_SETUP.md:85-103`; `git -C external/evogym rev-parse HEAD` and `submodule status` on this Mac; launch gate reads `evogym_commit` (`amend2.py:56`) |
| Python | **3.10.20** (uv) | R10; `amend2.py:54` `RECORDED_VERSIONS["python"]`; `WINDOWS_SETUP.md:18` |
| Pinned manifest | **`scripts/win/requirements-windows.txt`** (sha256 `36c458d153fd0218e9acf1f870769e3edd147ef9cc9e747b3678418543cf545d`). It is the lab's `pip list` minus torch and evogym, plus `colorama`, installed `--no-deps`. Also install `torch==2.14.0+cpu` from the PyTorch CPU index and `evogym 2.0.0` built from `external/evogym`. `evodevo_actions.py check-env` must pass. | file header lines 1–12; `amend2.py:53-57` (torch `2.14.0+cpu`, sb3 2.9.0, gymnasium 1.3.0, numpy 1.26.4, cloudpickle 3.1.2, evogym 2.0.0); `test_the_windows_manifest_is_the_lab_list_…` PASS |
| Installer | `scripts\win\install.ps1` (rerunnable; `-Uninstall` restores) | §4 row 24 |
| Per-laptop config | `evodevo/experiments/configs/campaign_a3_{acer,msi,lenovo}.yaml`; plan hashes in §4. The first command after install is `python -m evodevo.extension amend3 check --machine <acer|msi|lenovo>`, which must print `byte-for-byte check PASS`. | §4 |
| Before the first launch | `campaign.local.yaml` with `machine_id` = acer/msi/lenovo (`a3_launch.py:148` refuses a mismatch), `heartbeat_topic`, `owner`, and the measured `throughput:` block (risk 6). | as cited |
| GitHub secrets (Settings → Secrets and variables → Actions) | **`HB_TOPIC_LAB`, `HB_TOPIC_MSI`, `HB_TOPIC_ACER`, `HB_TOPIC_LENOVO`, `FLEET_TOPIC`**. None is set (`gh secret list` is empty). `NTFY_SERVER`/`NTFY_TOKEN` are read by the script but not passed by the workflow. | `.github/workflows/fleet-check.yml:61-65` |

## Files changed

- `docs/campaign_prep/a3/reports/A1_AUDIT.md` (this report). Nothing else. `git status` after the full run: empty (no tracked file changed, no untracked file outside ignored paths).

## Deviations from the prompt

- The prompt's first line is "READY FOR LAPTOPS: …". R8 asks for "STATUS: …" first. I followed the prompt, because it names this exact first line.
- "Derive … for acer, msi and lenovo": running `amend3 derive` in the main tree would rewrite the `commit` field of all six decision files from `c1b1f55` to the current HEAD (risk 2). That would change files other than the report. So derive ran in a throwaway worktree, and `check` ran in the main tree.
- I did not reclassify all 118+ legacy-path hunks from scratch. §5 relies on the per-prompt classifications and I8/F8 reviews (cited by line), plus the gates I re-read at HEAD, the bit-identity tests, and the hashes I recomputed myself.
- The pwsh used is a portable 7.4.6 left in an earlier session's scratchpad (`…/13ac88ca-…/scratchpad/pwsh/pwsh`, `$PSVersionTable` → 7.4.6).

## Verdict

**READY FOR LAPTOPS: YES.** The code is ready to install on the first laptop and start S2:
- §1–§3 and §5 pass;
- every checklist item has an implementation and a named passing test;
- the three laptop configs pass the byte-for-byte check and reproduce from a fresh derive;
- legacy hashes are unchanged.

"Ready" means ready for S2 on one laptop, not production on all three. Risk 1 can only be closed by S2. Risks 4–7 need actions by Tejeshwar before laptops are handed over (backup plan, secrets, throughput step, phone number); none needs a code change. Risk 2 is a provenance note; it does not block a launch.
