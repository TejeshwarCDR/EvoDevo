STATUS: PASS
Code tip: `34bd4353f0bbf905badc78462f45725c41e5b2cf` on `amend3` (this report is the next commit). No change to any training path; plan and lock hashes are unchanged.
Full suite: 2178 passed, 0 failed, 20 skipped (PowerShell tests; lab-1 has no `pwsh`) in 27 min 34 s; tree clean afterwards.
Before launching lab-1 E2: it has no derived plan, its local config needs a `governor:` and a `throughput:` block (section 2), and the uncapped auto-resume needs your approval (section 1).
Not verified here: PowerShell and Windows behaviour, WSL2, a real reboot and real ntfy delivery (section 6).

# OPS — operations code for lab-1 E2 and lab2 E3

## 1. Decisions needed

1. **Auto-resume runs lab-1 without its power caps when it has no root.** lab-1 has no passwordless sudo, and the scheduler used to refuse any start without the caps, so auto-resume could never have worked there. I read "a resume without them sends a HIGH alert" as: resume anyway, and alert. The waiver (`--without-power-caps`) is accepted only for resuming a real Amendment 3 campaign. It also needs the heat governor on and a readable CPU temperature. It is recorded in the manifest. Every other start still refuses. The alert gives a command that puts the caps back on without interrupting a training. **If you would rather have it wait for you, say so, or add a NOPASSWD sudo rule for `run_a3_campaign.sh`.**
2. **lab2 is not a registered machine.** This work lets it run and report (`machine_id: lab2`). It is not in the unit list, the ledger, `amend3 derive` or the cloud fleet check. Those are registration changes, so they were left alone.
3. **The start gate's own-journal rule (median of at least six trainings) is unchanged, as asked, but does not suit lab-1.** P-cores there train about twice as fast as E-cores. The first six trainings to finish are mostly P-core ones, so an early projection is too optimistic. With many trainings, the median is the P-core time and the spread is large, so the p95 is too cautious. The imported throughput (section 4, item 7) avoids both. Should the own-journal rule use the same method?

## 2. To do before lab-1 E2

- **Governor.** Its defaults are for laptops: 2 workers from 09:00 to 23:00. Without this block in `campaign.local.yaml`, lab-1 would run 2 of its 18 workers by day. The dry run now warns.

  ```yaml
  governor: {workers_day: 18, workers_night: 18, rest_every_minutes: 0}
  ```

- **Throughput.** The dry run now fails on Linux too if a block has none. For each task:

  ```bash
  python -m evodevo.extension amend3 throughput --from-journal results/campaign/a2-production \
      --task UpStepper-v0 --stage main --workers 18 --write-local-throughput
  ```

- **Auto-resume:** `python -m evodevo.campaign.ctl install-autoresume`, run from the production clone after the switch. It was not installed by this work.

For lab2, also set `machine_id: lab2` and `heat_fallback: alert_only` (a ready block is in `campaign.local.yaml.example`), and set Windows never to sleep. Under WSL, cron needs `systemd=true` in `/etc/wsl.conf`, and Windows must start the distribution after a reboot.

## 3. The merge

`origin/msi-s2` (47c49aa) merged with `--no-ff` as 2007061.

| Commit | What it brought |
|---|---|
| fef5a97 | The watchdog closes its temporary state file before replacing the old one |
| d8d5561 | Reboots are detected from the saved boot time, also fast ones |
| fffc4f4 | `ctl` recognises the Windows launcher shim as the scheduler (the "Stop for OA" refusals) |
| 613017e | A scheduler PID from before a reboot is rejected |
| 6d94a1f | Legacy watchdogs do not use the new reboot detection |
| 47c49aa | Refreshed msi's input hashes |

Conflicts: only `A3_MSI_DECISIONS.json` and `.md`. They were re-derived, not picked. The four records (acer r1 and r2, msi r1, lenovo r1) were re-derived again after the last code change. `check` passes for acer, msi and lenovo, and the plan and lock hashes equal those before the merge.

## 4. What changed

| Item | Commit | Result |
|---|---|---|
| 1 Windows gaps | 8876978 | Orphaned temporary files cleaned at start; `Write-ElevatedResult` out of `Die`; turbo-off sets both processor classes; recorded body hashes are int64 everywhere |
| 2–4 Notifications, events, watchdog | e59bbaa | Every A3 message goes through `ntfy.py` with retries, delivery records, an outbox and a daily budget. Each watchdog step fails alone. The 18:00 summary is in the configured zone, with late catch-up |
| 4 Watchdog survival | 6b50651 | Confirmed: `run_a3_campaign.sh` starts it, and it outlives the scheduler |
| 5 Status | 1cc6125 | Real trainings, screens, frozen clocks, measured ETAs, headline, `status --json` |
| 6 Journal | 36904c0 | Screen rows have start, finish and CPU limit |
| 7 Throughput | 79a3024 | `--from-journal` reproduces a2-production: 265.0, 542.4 and 606.8 trainings a day (Obstacle, UpStepper, Walker) |
| 8 Persistence, WSL | 6b50651 | `ctl install-autoresume`, the `wsl` profile, `heat_fallback` |

Three bugs found on the way:

- **The suite's stall.** Without a terminal, `ps` cuts commands at 80 columns, so `ctl` could not find a running scheduler and each relaunch test waited 180 s. Auto-resume from cron would have failed the same way. Fixed with `ps -ww`. One slow test (`test_rule_based_readiness_check`, about 340 s without output) also looks like a stall.
- **A dead scheduler could look alive.** tmux sometimes leaves the shell of a dead pane unreaped, and the watchdog counted it as a running process. The new test failed 5 of 44 runs before the fix and none of 20 after.
- **The status view of a screen-only campaign** showed no unit at all.

## 5. Hunk classification

No hunk is BEHAVIOURAL on a training path. BEHAVIOURAL below means operations: when work starts, and what is sent or shown.

| Files | Class | Why |
|---|---|---|
| `morphology/metrics.py`, `evolution/eval_bookkeeping.py`, `campaign/replay_check.py`, body label in `extension/a3_measure.py` | NO-OP on Linux and macOS; label only on Windows | Only the `body_hash` written to records changes. The cache and checkpoints still use `body_hash()`, which is untouched |
| Row fields in `extension/a3_measure.py`; screen rows and dispatch status in `a3_units_runtime.py` | NEW-PATH-ONLY | Extra fields and status writes |
| Start gate in `a3_units_runtime.py` | BEHAVIOURAL (when blocks start) | Requested: own journal, imported journal, bench × 1.45 |
| `ntfy.py`, `events.py`, `watchdog.py`, `heartbeat.py`, `screen_events.py`, `mirror.py`, `backup.py`, `alerts.py` | BEHAVIOURAL (notifications) | Requested. The `--legacy` watchdog still works |
| `scheduler.py` | BEHAVIOURAL (A3 only) | Measured ETA, one mirror retry after 30 s, `CAMPAIGN_COMPLETE.txt`, `--without-power-caps` |
| `launch_checks.py` | NEW-PATH-ONLY | Acts only with `--without-power-caps` |
| `dashboard.py`, `measure.py` (new), `a3_launch.py`, `__main__.py`, `machine.py`, `status_a3_campaign.sh`, `evodevo.ps1` | BEHAVIOURAL (display, dry run) | `collect()` keeps its keys. For A3, the two ETA pairs may be `(None, None)` and `projection_total_h` may be `None` |
| `cron.py` (new), `ctl.py`, `run_a3_campaign.sh` | NEW-PATH-ONLY, except auto-resume without root | Section 1. `--pin` is now refused under WSL |
| `governor.py`, `localcfg.py`, `a3_headroom.py`, `a3_cli.py`, `amend3.py` | NEW-PATH-ONLY | New options; defaults unchanged |
| `platform/system.py`, `platform/process.py`, `validate_resilience.py` | BEHAVIOURAL (process detection) | The two process-detection fixes in section 4 |
| `install.ps1` | BEHAVIOURAL (Windows setup) | Item 1 |

## 6. Tests

Full suite in one process at the code tip: **2178 passed, 0 failed, 20 skipped**, 27 min 34 s, no file changed. All 20 skips need PowerShell. An earlier complete run had 8 failures, all caused by this work and fixed: six test fakes without the new time fields, one fake sensor, one line in the config template.

New tests: `test_ops_notify.py`, `test_ops_persistence.py`, `test_ops_status.py`, `test_ops_throughput.py` and `test_ops_windows.py` in `tests/campaign`.

**Only on Windows:** the PowerShell tests (no `pwsh` on lab-1), the installer and turbo settings on a hybrid CPU, the state-file replacement, `status -Json`, "Stop for OA".

**Only in a live run:** the crontab entries over a real reboot; a resume without caps, and the caps command as root; WSL2 itself (detection was tested with a fake kernel name); delivery through the real ntfy server; the 18:00 summary of a running campaign; screen ETAs on real data.

**Test data.** A fresh clone lacks data that some tests read. Git-ignored copies from production are now in `~/evodevo_dev/results` (`campaign/20260930T044002Z`, 4.1 GB; `campaign_prep`; `extension_preflight`), with links for `.venv` and `external/evogym`. Production was only read.

## 7. Deviations

- **Body labels.** A Windows run resumed across this update would have old and new labels in one log. It affects only diversity counts.
- **Old tests changed** where the prompt changed the rule: the start gate's source and factor, the Linux dry run's throughput line, the notification rules.
- **`test_a3_cache_equivalence[nca]`** now runs 120 evaluations instead of 45. On lab-1 no valid body repeated within 45, before this work too, so it had nothing to compare.
