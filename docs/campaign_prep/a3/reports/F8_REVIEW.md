STATUS: FAIL — 4 blockers: CPU-time timeouts can still change a pooled run's record depending on the machine and its worker count; `ctl stop-oa` on the lab would kill the running a2 campaign; the SYSTEM sensors task runs a script the owner can edit; and a unit can run twice (reassign while in flight, or a second campaign ID) with nothing downstream to notice. No legacy-path hunk is BEHAVIOURAL.

# F8 — Independent review of F1–F7

Reviewed on 2026-11-26 (IST), 14:10–15:10, read-only.

- **Committed range:** `git diff 1a4e870..amend3`. `1a4e870` is the I8b commit (`git log --grep "a3(I8b)"`). `amend3` is at `a4ac885` (F6).
- **F7 is not committed.** Its files exist only in the working tree: 15 modified tracked files and 8 untracked ones. Its report still has the placeholders `SUITE_LINE`, `SUITE_NEW`, `SUITE_FULL` and `SUITE_GIT`. I reviewed that working tree as it stood at 15:06 IST. The sha256 prefixes are listed under "Files reviewed", so a later F7 commit can be compared with what was reviewed.
- **Read first:** AGENT_RULES.md, AMENDMENT_3.md, AMENDMENT_3_1.md, CODE_MAP.md (sections q–v), and reports F1–F7.

## Files changed

Only this file, `docs/campaign_prep/a3/reports/F8_REVIEW.md`. Nothing else was changed:
- no code, config, test or result;
- not F7's uncommitted work;
- nothing pushed, no campaign launched, no notification sent.

## Blockers

### B1 — A CPU-time timeout can still change a run's record, and whether it fires depends on the machine and the governor

**Where:**
- `evodevo/campaign/scheduler.py:471` (an all-seeds infra failure becomes `sentinel_fitness` and is told to the EA; with K = 2, one timed-out seed becomes a partial max);
- `evodevo/parallel/worker_pool.py:88` (the CPU-time limit);
- `evodevo/campaign/scheduler.py:837` (A3 pools use `"cpu"`);
- `scripts/win/install.ps1:487` (AC maximum processor state 99 %, which turns turbo off);
- `evodevo/campaign/a3_units_runtime.py:237`.

**What is wrong.** 3.1 §6 says that pausing, the governor, and day and night worker counts change only *when* a training runs. CPU time removes frozen and asleep time. It does not remove slowness. A worker that is slower per instruction uses more CPU seconds for the same training. That happens on:
- an E-core;
- a core held at base clock (turbo off at 99 %);
- a core sharing its physical core with an SMT sibling;
- a heat-throttled CPU.

So the governor's worker count (2 by day, cores − 2 by night, `light`) changes the CPU seconds per training on a laptop with SMT. 3.1 §6's word "throttled" is also wrong for CPU time: throttling *adds* CPU seconds.

**Failure scenario.**
- E2 uses the E1 lab timeouts: Walker 13,014 s, UpStepper 15,119 s. F6 open question 3 puts them at about 5× the lab's mean training.
- An i7-12650H E-core at its 1.7 GHz base, with turbo off, against a 14700K P-core at turbo is roughly 3× slower on clock alone, and slower again on IPC and SMT contention.
- A training near the limit then times out on msi at night (6 workers) and not by day (2 workers).
- After the pool's two retries it is journalled as `infra_failure`. The genome gets −10 (K = 1), or the other seed's value (K = 2). Selection changes, and so does every later evaluation of that run.
- The run is pooled with lab runs that never hit the limit. The same holds for E3 phases: their timeout comes from the screen machine (see S1).

**Suggested fix (before any laptop production launch):**
- (a) At S3, measure CPU seconds per training on each laptop at 99 %, on E-cores, with every worker busy. Then set or confirm A3 timeouts at ≥ 2× the worst measured p99. If that changes a timeout, record it as a dated decisions row.
- (b) Add per-training CPU seconds (`os.times` delta) to each journal row, A3 plans only, so the analysis can show that no pooled run came near its limit.
- (c) Have the A3 analysis flag every `infra_failure` that is a CPU timeout for disclosure.
- An alternative is to make an A3 CPU timeout stop the campaign with a HIGH alert instead of journalling a failed evaluation. That changes the shared pipeline's failure rule for A3, so it needs a dated pre-registration row before E2 data exist.
- Also record in `docs/decisions.md` that 3.1 §6's "throttled" holds only for time not running.

### B2 — `ctl stop-oa` on the lab kills the running a2-production campaign

**Where:** `evodevo/campaign/ctl.py:81` (`OUR_COMMAND` matches `-m evodevo.` and `run_campaign.sh`/`with_cpu_power_cap.sh`), `:327` and `:329` (`our_processes`), `:874` (`stop_oa` ends every match, not only A3 campaigns' processes).

**Failure scenario.**
- On the lab, the amend3 checkout has `ctl` (the legacy watchdog, F5's L0, runs from it).
- Someone runs `python -m evodevo.campaign.ctl stop-oa`: by habit, from TEAM_GUIDE wording, or by copying a laptop command.
- `stop-oa` terminates and then kills `python -m evodevo.campaign --resume a2-production`, its `run_campaign.sh` and every spawned worker, as "child of an evodevo process".
- Probe (in-memory process table, no signals sent): all three were selected, pids 101, 102 and 103.
- a2 can be resumed, but the lab's a2 is the campaign 3.0/3.1 say nothing may disturb.

**Suggested fix:**
- Limit `stop-oa` to the processes of A3 campaigns: their recorded scheduler groups or jobs, their watchdogs, the bridge, and descendants of those.
- Refuse `stop-oa` outright when `machine_id` is `lab`, or when any running non-A3 campaign (a manifest without `amendment3` and a live `scheduler.pgid`) exists under any output root. Print which.
- Add a test with an a2-shaped command line that must survive.

### B3 — The SYSTEM "EvoDevo sensors" task runs a file the owner can edit

**Where:**
- `scripts/win/install.ps1:378–381` (the task runs `powershell.exe -File <repo>\scripts\win\evodevo_sensors.ps1` as S-1-5-18);
- `:372–376` (the owner may `/Run` the task);
- `:497–498` (`%ProgramData%\EvoDevo` created with inherited ACLs);
- `:407` (the task XML is written to the user's `%TEMP%`, then `schtasks /Create` runs from the elevated process);
- `scripts/win/evodevo_sensors.ps1:146` (`AssemblyResolve` `LoadFrom`s any `<name>.dll` found in the library folder).

**What is wrong.** The repository is owned by and writable by the owner (and by anything running as the owner), and so is `%TEMP%`. With the default ProgramData ACL, Users may also create new files in subfolders, so a DLL that is not there yet can be planted next to LibreHardwareMonitorLib. Any of these turns user-level code into SYSTEM code at the next logon or `schtasks /Run`, with no UAC prompt. That is the opposite of "only the sensors task elevated, with the least privilege it needs".

**Failure scenario.** Any program running as the teammate appends a line to `scripts\win\evodevo_sensors.ps1`, or a `git pull` of a bad commit does. It then runs `schtasks /Run /TN "EvoDevo sensors"`, which the SDDL allows. The line runs as SYSTEM on the teammate's personal laptop.

**Suggested fix.** In the elevated step:
- copy `evodevo_sensors.ps1` into `%ProgramData%\EvoDevo\bin\`;
- break inheritance on `%ProgramData%\EvoDevo` (`icacls /inheritance:r`): BA and SY full control, Users read and execute;
- check the script copy against a sha256 pinned in install.ps1;
- point the task at that copy;
- write the task XML inside that protected folder, not in `%TEMP%`;
- have `AssemblyResolve` load only the file names that the pinned zip contains.

Re-running install refreshes the copy. A test under `-Simulate` should assert the task's command path is outside the repository.

### B4 — A unit can run twice, and nothing downstream notices

**Where:**
- `evodevo/extension/a3_ledger.py:246` (only `running`/`done` units are refused; `assigned → assigned` is allowed at `:39`);
- `evodevo/campaign/scheduler.py:1397` (an A3 launch never compares `--campaign-id` with `design.campaign_id`, written at `evodevo/extension/a3_alloc.py:460`);
- `evodevo/campaign/scheduler.py:1071` and `evodevo/campaign/amend3.py:130` (`run_final.json` has no campaign ID, configured plan hash, label or PPO settings).

**Path 1: a move while the unit is in flight.**
- acer's `a3-acer` runs phase `UpStepper-v0:g5:s0-3`, so all four seeds start together. The ledger still says `assigned:acer`, because `running` is set only by hand on the Mac (F6 open question 5).
- `amend3 reassign --units U-UpStepper-direct_v-s3 R-UpStepper-direct_v-s3 --to msi` is accepted (probe: `[]`).
- msi's r2 config includes s3. acer's r1 still runs it, because no `release --campaign-id` was sent.
- Two complete `run_final.json` files for `U-UpStepper-direct_v-s3` now exist, one from each machine.

**Path 2: a second campaign ID.**
- `--campaign-id a3-acer-b` with `campaign_a3_acer.yaml` is not refused, because only the machine ID is compared (`a3_launch.py:147`).
- So every unit can be rerun under a fresh ID, after a crash or a disappointing screen. lenovo's S-Carrier is then screened again, because the screen lock is per campaign directory.

No analysis merge exists (F6 deviation 9), so nothing checks for duplicate unit IDs.

**Suggested fix:**
- `reassign` refuses a unit whose current machine has a derived config containing it, unless the ledger state is `released:X` with a matching release receipt. The ledger records revisions, and `a3_alloc.existing_revisions` lists the configs.
- The scheduler refuses a v2 PRODUCTION plan whose `--campaign-id` differs from `design.campaign_id`.
- `_run_extra` also records `campaign_id`, the configured plan hash, `label`, `ppo_timesteps` and `ppo_seeds`.
- The future merge (I10), and `amend3 check` in the meantime, refuses two non-released `run_final.json` files with the same `unit_id`, and refuses any REHEARSAL or SURROGATE record.
- The Mac's `import-decisions` and `import-run` record each campaign's `started_at`, so a second fresh start of a machine's campaign is visible.

## Should-fix

**S1 — The E3 timeout comes from wall-clock seconds, so pausing a screen changes the resolved plan.** `evodevo/campaign/a3_units_runtime.py:416–419` stores `wall_clock_s` of the noise trainings. `evodevo/extension/a3_alloc.py:170` turns them into the CPU-time `timeout_s` of every E3 phase. A freeze, governor cap or sleep during the screen's noise trainings inflates mean and sd. That changes `timeout_s`, and with it the resolved plan hash, for every machine that later runs the slot. The direction is lenient, but a registered derived value now depends on pausing, and on the screen machine's speed (see B1). *Fix:* record CPU seconds per screen training (worker-side `os.times` delta in the result row) and use those. Until then, document that the value is an upper bound.

**S2 — "SAFE FOR OA" does not prove the sensor bridge stopped.**
- `evodevo/campaign/ctl.py:899`: the result of `schtasks /End` is printed but not checked.
- `evodevo/platform/system.py:249`: a non-elevated psutil sees an empty command line for SYSTEM processes, so the bridge can never appear in "left" (probe: blank command line, not selected).
- If the owner may not `/End` the task (F4 Q5 and F7 Q1 are still open), the window says SAFE FOR OA while the SYSTEM PowerShell bridge and PawnIO stay active through the exam.
- `TEAM_GUIDE.md:16` and `evodevo_actions.py:198` also say a restart "stops everything". The sensors task's logon trigger (`install.ps1:393`) restarts the bridge at the next logon, OA or not.

*Fix:*
- After `/End`, query the task (`schtasks /Query /TN … /FO CSV /V`, or `Get-ScheduledTask` state) and require it not to be Running; otherwise NOT SAFE.
- Drop the logon trigger. Start the bridge from launch, resume, resume-after-oa and autoresume (`schtasks /Run`) only when an A3 campaign is RUNNING.
- Correct the guide sentence.

**S3 — On Windows, an orphaned worker is invisible to stop-oa.** `evodevo/platform/process.py:113–119` continues without containment when the Job Object cannot be applied (it is only recorded in the manifest). `ctl.py:329` matches a multiprocessing child only by `pgid`, which is None on Windows. A worker whose scheduler died outside a job is therefore neither ended nor reported, and the window says SAFE (probe 4). *Fix:*
- Refuse a production launch when `process_tree.applied` is false.
- On Windows, treat `--multiprocessing-fork` processes whose `parent_pid=` (in their command line) is a recorded scheduler pid as ours, alive or not.

**S4 — `reassign` enforces "block 2 runs where block 1 runs" in one direction only.** `evodevo/extension/a3_ledger.py:266–275` checks only when a block-2 unit moves. Moving Carrier block 1 (12 units) to lab with block 2 left on lenovo is accepted (probe: `[]`). On lenovo the released block-1 runs end their phase "complete" (`scheduler.py:970`). Block 2's dependency is then met, and block 2 starts while block 1 runs on lab. That breaks 3.1 §2 ("starts only after the same task's block of seeds 0–2"). *Fix:* apply the rule whenever block-1 or block-2 units of a slot move, and record a phase whose runs were all released as `released`, not `complete`, in `phase_status`.

**S5 — On Windows, two A3 campaigns can run on one laptop at once.** `evodevo/campaign/a3_launch.py:280` and `:435` refuse only a running scheduler *with the same ID*. The POSIX checklist refuses any other evodevo process (`:209`). F7 expects `a3-msi` and `a3-msi-r2` on one laptop. Each would have its own governor (2 day workers each), its own heat rules and its own `n_workers`. That oversubscribes the CPU and feeds B1. *Fix:* in `launch-windows`, refuse when any other A3 scheduler is alive on the machine. r2 runs when r1 is done, or r1 is drained first.

**S6 — The block-start projection ignores the governor, and a block that starts leaves no record of it.**
- `evodevo/campaign/a3_units_runtime.py:237`: `workers` defaults to the pool size, although the governor holds a laptop at `workers_day = 2` for 14 h a day. The p95 is then optimistic, and blocks start that cannot finish by the cutoff.
- `:245`: the projection details are kept only for a skip.
- The input is the unhashed, hand-editable `throughput:` block.

*Fix:*
- Compute available worker-hours from the governor schedule, `workers_day`/`workers_night` and the day window, unless `effective_workers` is given.
- Store the projection, and the sha256 of the `throughput:` block, in `phase_status` for started blocks too, so the registered rule can be audited.

**S7 — `export-decisions` reads rehearsal results too.** `evodevo/extension/a3_transfer.py:222` globs `results/**/screens/S-*/A3_SCREEN_DECISIONS.json`, which includes `results/a3/rehearsal/…`. A laptop that ran a REHEARSAL plan and then production either gets "two different decision files" (export refused) or ships a REHEARSAL file. The Mac's import then refuses the whole archive. *Fix:* export only PRODUCTION-labelled files from production campaign directories, outside `results/a3/rehearsal`, and say which were skipped.

**S8 — The power setting is not always restored, and uninstall can leave the autoresume task.**
- `scripts/win/install.ps1:565–571`: if the active plan changed since the first install, the saved `power` entry is *replaced* by the new plan's value. The first plan then stays at 99 % after `-Uninstall`.
- `:582` and `:658`: when the autoresume task had to be registered elevated (the fallback), the non-elevated `Remove-Task` can fail with only a warning, and the elevated uninstall removes only the sensors task.

*Fix:*
- Keep a map `scheme → original value`, written once per scheme, and restore every entry.
- In the elevated uninstall, also remove "EvoDevo autoresume" if it is still present.
- Add both cases to the `-Simulate` tests.

**S9 — Heartbeats per campaign, judged per machine.** F7 open question 2. `.github/fleet/fleet_check.py:162–186` judges only the newest beat on a machine's topic. A COMPLETE beat from `a3-msi-r2` masks a dying `a3-msi` until its next beat. With S5 fixed, only one campaign runs at a time. Even so, a finished campaign's watchdog beat can follow a crash of the next one. *Fix:* the watchdog and ctl post one machine-level beat that lists every unfinished campaign's state, and the fleet check alerts on the worst.

**S10 — An unreadable `intent.json` counts as RUNNING.**
- `evodevo/campaign/runcontrol.py:221`, through `intent.read` (`intent.py:82`): `read_json` returns None after 2 s of `PermissionError` on Windows, for example an antivirus or indexer handle. RunControl then applies RUNNING for one poll, thawing an owner freeze or dropping the cap.
- `evodevo/campaign/scheduler.py:751`: a relaunch in the same situation overwrites FROZEN with RUNNING.

*Fix:* distinguish "no file" from "unreadable". On unreadable, keep the last applied intent, and in `_intent_at_start` skip the write.

**S11 — `manifest.json` is replaced without fsync.** `evodevo/campaign/scheduler.py:305–307`. Laptops get power cuts and hard shutdowns, and NTFS may leave a zero-length file after a rename whose data was not flushed. The resume then fails, and auto-resume gives up after 3 attempts. Not a results change. *Fix:* fsync the temporary file before the replace (A3 plans only, to keep legacy bytes and timing unchanged), and fsync `control_state.json`/`heartbeat.json` where cheap.

**S12 — Auto-resume ignores a later unit cutoff.** `evodevo/campaign/ctl.py:70`/`:1019` treat manifest `DRAINED` as terminal. On lab, a scheduler that drains at the 12-18 cutoff and dies before entering E4 (cutoff 12-19, `scheduler.py:1034`) is never relaunched. `drained_resume_refusal` (`scheduler.py:1211`) reads the single `stop_dispatch_at`. The E4 gate makes this unlikely to matter. *Fix:* let both read `design.unit_cutoffs` and treat DRAINED as terminal only when no remaining unit has a later cutoff.

**S13 — The lab's legacy watchdog needs its own clone.** F5's L0 runs `watchdog --legacy` "from an amend3 checkout". If that is the a2 working tree, a branch switch puts amend3 code under the running a2. Its spawned workers import from disk at every pool rebuild (crash retry, next phase pool), while the manifest records the a2 commit. *Fix:* document a separate clone, for example `~/EvoGym_amend3`, in WINDOWS_SETUP/lab notes. `watchdog --legacy` should refuse when its own repository root equals the watched campaign's recorded repository.

**S14 — The Resume shortcut overrides Tejeshwar's stops.** `scripts/win/evodevo_actions.py:153–183` relaunches any STOPPED_BY_OWNER campaign, whoever set it. Only a drain is left alone. A stop Tejeshwar made for a reason (a bad environment, a move in progress) is undone by one click. *Fix:* relaunch only when `set_by` is the shortcut, the local owner, or the auto-resume task; otherwise print "ask Tejeshwar", as for a drain.

## Nits

- **N1** `evodevo/parallel/worker_pool.py:133–142`. A CPU-timeout exception delivered inside the `except` block, before its `cancel()`, escapes `_run_ppo_task`. The pool then reports it as an infra failure, which is harmless. One delivered in the `finally` before line 142 would leave the slot "busy", and the worker cap could then suspend an idle worker that holds the queue lock. The window is microseconds. *Fix:* cancel in an outer `try/finally` around the whole body, and clear the token first.
- **N2** `.gitattributes` forces LF for six patterns. `evodevo/platform/hashing.py:22` normalises nine suffixes (`.yml`, `.jsonl` and `.txt` too). Add the same three to `.gitattributes`, or `* text=auto eol=lf`, so the two agree.
- **N3** `.github/fleet/fleet_check.py:178` and `:182` catch `(OSError, ValueError)`. `http.client.IncompleteRead` (an `HTTPException`, not an `OSError`) would end the whole run. Catch `http.client.HTTPException` too.
- **N4** `evodevo/campaign/watchdog.py:319` posts heartbeats on the watchdog's own loop. `urlopen`'s timeout does not cover DNS lookup, so a hanging resolver stalls the watchdog's other checks. Post from a short-lived thread with a join timeout.
- **N5** `evodevo/campaign/watchdog.py` (F7 hunk, `maybe_heartbeat`). A scheduler that never writes a manifest is never announced: the stateless beat is held forever. The fleet check shows "no heartbeat seen" and never alerts (F5 deviation 6). *Fix:* send one beat with `state: LAUNCHING` after 10 min without state, and let the fleet check alert on LAUNCHING older than 1 h.
- **N6** `scripts/win/install.ps1:482`. The `powercfg` parse is English-only ("Current AC Power Setting Index"). Parse the hex value by position, or use `powercfg /qh`.
- **N7** `scripts/win/install.ps1:668`. Refuse a repository under `%OneDrive%`. Its sync locks file handles (`PermissionError` beyond the 10 s replace retry) and uploads results.
- **N8** `evodevo/parallel/worker_pool.py:607`. `abort_ppo` uses the private `ProcessPoolExecutor._processes`. It is fine on 3.10.20, which is pinned; add a test that fails loudly if a Python upgrade renames it.
- **N9** F7 report: `reports/F7.md:1`, `:204`, `:224–225` still hold `SUITE_*` placeholders. The six `A3_*_DECISIONS.{json,md}` in HEAD are older than F7's code: they were re-derived only in the working tree. F7's commit must include them, and `amend3 check --units --machine acer|msi|lenovo` must be rerun on the committed tree.
- **N10** `docs/campaign_prep/a3/TEAM_GUIDE.md`: the phone number is blank (F7 open question 7).
- **N11** `.github/workflows/fleet-check.yml` runs only once it is on the default branch (F5 open question 1). Until then no cloud alert exists, so the laptops have no off-machine watcher.

## The six requested checks

1. **Training-path hunks.** Every hunk in evaluation, evolution, encoders, morphology, parallel, core and campaign is in the ledger below.
   - evaluation, evolution, encoders, morphology and core: no hunk in the committed range or in F7's working tree.
   - parallel and campaign: every hunk is NO-OP or NEW-PATH-ONLY for the original campaign and a2-production. **No BEHAVIOURAL hunk on a legacy path.**
   - The conditional ones: the CRLF-normalising hashes are NO-OP only for LF content. Every tracked text file is LF (F2's test hashes each one both ways), and the lab's a2 runs from its own checkout anyway.
   - Legacy plan hashes were not recomputed here. F2–F7 report them identical (original `e50111cb…55cd0`, a2-production `ff8d339e…5c814`), and `tests/campaign/test_a3_campaign.py` pins both.
2. **Pausing cannot change results.** Holds for:
   - freeze, because suspended workers accrue no CPU time;
   - drain, because in-flight trainings finish and are told and checkpointed;
   - stop and crash-resume, because discarded trainings are never journalled and rerun with the same seeds;
   - the cap, because only busy workers are suspended, re-checked after the stop (`runcontrol.py:360–384`);
   - the governor's freeze path.

   F3, F4 and F7 show identical final records on real pools. **Exceptions:** B1 (timeouts depend on slowness, including governor worker counts), S1 (the screen-derived timeout depends on pausing), S10 (a transient unreadable intent). Timeouts do use CPU time on A3 pools (`scheduler.py:837`), and legacy pools keep the SIGALRM wall clock.
3. **Windows safety.**
   - **Job Objects:** kill-on-close, no breakaway flags on the job, handles not inheritable, structure layout correct for x64 (`winapi.py:38–56`, `:136–167`). Gaps: S3, plus the unverified Task Scheduler job (F7 Q1).
   - **Atomic writes:** temp file and retrying `os.replace`. Gap: S11.
   - **LF/CRLF hashes:** correct, including a CRLF split across blocks (`hashing.py:39–56`). Gap: N2.
   - **Installer:** idempotent except S8. Uninstall restores the power setting except S8.
   - **Task privileges:** autoresume runs as InteractiveToken + LeastPrivilege. The sensors task is the only elevated one, but its payload is owner-writable (B3).
   - **Virtualisation:** nothing installs or enables WSL, Hyper-V, Virtual Machine Platform or other virtualisation. grep over `scripts/win`: no `wsl`, `dism`, `Enable-WindowsOptionalFeature` or `bcdedit`. The winget VS Build Tools VCTools workload adds none.
   - **stop-oa:** S2, S3.
4. **Notifications.**
   - Scheduler-side notices go through `CampaignEvents.enqueue` (`put_nowait`, dropped when full; `events.py:610`) and `_guarded` methods. RunControl's events and `_alert` are enqueued for A3 too (`scheduler.py:717`). The exit heartbeat runs on the event thread with a 5 s HTTP timeout, inside the bounded close.
   - Fitness appears only under `summary_include_fitness: true` (`events.py:310`, `watchdog.py:563`). Heartbeats, screen decisions and the fleet check carry none.
   - `fleet_check.py` handles a missing `HB_TOPIC_*` ("not configured yet", not polled) and a missing `FLEET_TOPIC` (print only, exit 0). Gaps: N3, N4, N5, S9.
5. **Units, ledger, derive.**
   - Units have no timestamp. Derive replays a ledger revision, and `resolve` orders phases by the sequence.
   - The automatic derive after a screen applies the registered rules exactly as `a3_measure.screen` does. Both use the same proxy, noise and random item keys and seeds (`CURVE_SEED`, `ppo_seed(NOISE_SEED_BASE, rep)`, 20261127), the same budgets, `screen_decision`, the fallback only after a primary fails, and D6/D16. Row order into `decide_seeds` is the same per body, reps 0–3.
   - The one derived value outside the rules is the timeout (S1).
   - `reassign` enforces 3.1 change 4 (executors) and change 5 (ARM whole task, currently unreachable because the Mac is not an executor), plus F6's extra rules, one of them in one direction only (S4).
   - **A unit can run twice unnoticed:** B4.
6. **Leaks into the lab's a2.**
   - **Direct:** B2.
   - **Possible:** S13.
   - **Safe:**
     - main's `load_local_config` ignores the new keys (`owner`, `heartbeat_topic`, `governor`, `throughput`), so editing the lab's `campaign.local.yaml` does not break a2;
     - the POSIX A3 launch refuses while any other evodevo process runs (`a3_launch.py:209`);
     - `autoresume` and `end_dead_group` act only on A3 campaigns' recorded groups;
     - the legacy watch writes nothing in the a2 directory (F5 test);
     - F7's held-heartbeat change does not touch the legacy beat, which always has a state.

## Tests and probes run

- **No test suite was run.** Another session was running the full suite in this tree during the review (pid 10996, finished before this report).
- **Read-only, in-memory probes** with `.venv/bin/python -I` against the committed `A3_UNITS.json`/`A3_LEDGER.json` and fake process tables. No file was written, no signal sent.
  1. `reassign_problems(U/R-UpStepper-direct_v-s3 → msi)` while assigned to acer: `[]` (B4).
  2. Carrier block 1 → lab with block 2 on lenovo: `[]`. Block 2 alone: refused (S4).
  3. `our_processes` on an a2-shaped lab table selects the a2 scheduler, `run_campaign.sh` and its worker (B2).
  4. Windows-shaped table, with a blank SYSTEM command line and an orphan `--multiprocessing-fork` whose scheduler is gone: nothing selected (S2, S3).
- `git status` before and after: only F7's 15 modified and 8 untracked files. No tracked file changed.

## Deviations from the prompt

- **F7 reviewed from the working tree.** The prompt's `git diff I8B..amend3` does not contain F7, which is not committed. The prompt asks for F1–F7, so F7's uncommitted files were reviewed as of 15:06 IST (hashes below).
- **The ledger groups hunks.** Hunks are listed by the new-side start line of each `@@` in the default 3-line-context diff. Whole new files are one row each.

## Open questions

1. **B1 needs a decision:** measured headroom (a), or a pre-registered A3 timeout rule.
2. **B4's analysis check:** should it live in `amend3 check` now, or wait for I10?
3. **S2:** should the bridge be started only with a running campaign, so that no logon trigger exists?
4. **Still open from earlier prompts:**
   - the R10 ruling for Windows production launches (`a3_launch.py:144`);
   - the B18 source machine;
   - msi's queue order;
   - lab auto-resume's sudo rule;
   - PawnIO and proctoring (F4 Q4).

## Files reviewed (F7 working tree, sha256 prefix, 15:06 IST)

Modified tracked files:
`A3_ACER_DECISIONS.json 6d11c35b2c00`, `.md 96ec6d0ab63f`; `A3_LENOVO_DECISIONS.json ef08d7cb6d0c`, `.md 1cef70e2841b`; `A3_MSI_DECISIONS.json 73e8ab057973`, `.md ecc4c061b243`; `CODE_MAP.md 036ea197eece`; `WINDOWS_SETUP.md fc3038c945ab`; `campaign/a3_units_runtime.py ff4616edd37e`; `campaign/watchdog.py 8ed3e3c30d86`; `extension/a3_alloc.py 842728d16af0`; `a3_cli.py ca31908a1536`; `a3_derive.py 0bc2e9da59c5`; `a3_transfer.py 189f96d73c41`; `amend3.py 9069a71ddf1b`.

Untracked files:
`TEAM_GUIDE.md f8ebdea981af`; `reports/F7.md 122446dfb86b`; `scripts/win/evodevo_actions.py aedc1e02159f`; `evodevo_button.ps1 f31a7c94d565`; `install.ps1 1b92d53ba279`; `requirements-windows.txt 36c458d153fd`; `tests/campaign/test_f7_windows_kit.py 26fb664f578a`; `tests/extension/test_f7_rehearsal_v2.py 417ac6934023`.

## Hunk ledger (training paths)

"Legacy" means the original campaign and a2-production plans: no `amendment3` block, so `control`, `events`, `governor` and `v2` are all None or False.

| File:hunk | Class | Reason |
|---|---|---|
| `parallel/evaluator_entry.py:16` | NO-OP | `resource` still imported on POSIX; None only where it does not exist |
| `parallel/evaluator_entry.py:127` | NEW-PATH-ONLY | psutil RSS helper, called only without `resource` (Windows) |
| `parallel/evaluator_entry.py:266` | NO-OP | same `getrusage` expression on POSIX |
| `parallel/worker_pool.py:14` | NO-OP | docstring |
| `parallel/worker_pool.py:60` | NO-OP | `spawn_context()` returns `get_context("spawn")` |
| `parallel/worker_pool.py:71` | NEW-PATH-ONLY | `timeout_clock` defaults to "wall"; the CPU watcher only for "cpu" |
| `parallel/worker_pool.py:103` | NEW-PATH-ONLY | watcher start only when set |
| `parallel/worker_pool.py:128` | NO-OP / NEW-PATH-ONLY | with no watcher, the failure name and detail are exactly as before |
| `parallel/worker_pool.py:157` | NO-OP | initializer gains `worker_priority=None` |
| `parallel/worker_pool.py:180` | NEW-PATH-ONLY | priority applied only when requested |
| `parallel/worker_pool.py:224` | NO-OP | `_WORKER_STATE` key only when set |
| `parallel/worker_pool.py:321` | NO-OP | new keyword arguments with old defaults |
| `parallel/worker_pool.py:337` | NO-OP | stores the options; validates `timeout_clock` |
| `parallel/worker_pool.py:350` | NO-OP | same context |
| `parallel/worker_pool.py:397` | NO-OP | initargs tuple unchanged when no priority |
| `parallel/worker_pool.py:443` | NO-OP | same submit call for "wall" |
| `parallel/worker_pool.py:535` | NO-OP | `should_abort=None` gives the same loop |
| `parallel/worker_pool.py:596` | NEW-PATH-ONLY | new `abort_ppo`, `inflight_count`, `worker_activity` |
| `campaign/a3_launch.py:1, 14, 35, 92, 181, 230, 347, 368, 583` | NEW-PATH-ONLY | A3 launcher and windows profile; the lab/linux/macos check lists are pinned by test |
| `campaign/alerts.py:3, 17` | NO-OP | imports (fcntl moved behind the platform layer) |
| `campaign/alerts.py:152, 218, 248` | NO-OP | POSIX: the same `flock` on the same descriptor; the unlock is now also reached on an exception |
| `campaign/alerts.py:359` | NO-OP | marker written atomically, same bytes |
| `campaign/amend2.py:63` | NO-OP (LF content) | CRLF-normalising hash, identical for every LF file |
| `campaign/amend2.py:297, 305, 375` | NO-OP | `should_abort=None` gives the same call |
| `campaign/amend3.py:28` | NO-OP | import |
| `campaign/amend3.py:120, 138` | NO-OP | `extra=None` for every non-v2 caller |
| `campaign/amend3.py:148` | NO-OP | POSIX replace |
| `campaign/amend3.py:190` | NEW-PATH-ONLY | screen and pending keys exist only in v2 designs |
| `campaign/checkpoint.py:4, 17` | NO-OP | POSIX replace |
| `campaign/events.py:18, 46, 71, 79, 131, 147, 184, 203, 211, 234, 255, 315, 401, 465, 574, 588, 632` | NEW-PATH-ONLY | `CampaignEvents` is built only for `amendment3` plans (`scheduler.py:184–187`); notification and journal only |
| `campaign/localcfg.py:3, 35` | NO-OP | docstring, imports |
| `campaign/localcfg.py:364, 387` | NEW-PATH-ONLY | `normalize` adds machines, `owner` and `heartbeat_topic` (None when absent); read only by A3 code |
| `campaign/localcfg.py:419, 462` | NEW-PATH-ONLY | `heartbeat_target`, governor and throughput settings |
| `campaign/machine.py:11, 28` | NO-OP | docstring; re-exports; `platform_kind` delegates to moved code (adds "windows") |
| `campaign/machine.py:92, 175` | NEW-PATH-ONLY | sensors.json reader, Windows heat branch |
| `campaign/milestone.py:66` | NO-OP | same temporary name and bytes |
| `campaign/mirror.py:2, 198` | NO-OP | `fcntl` import moved into `sync` |
| `campaign/mirror.py:19` | NEW-PATH-ONLY | live-file exclusions, applied only to A3 campaigns |
| `campaign/ntfy.py:10, 165` | NEW-PATH-ONLY | `Deduper`, `tail_jsonl` |
| `campaign/plan.py:48` | NO-OP (LF content) | superseded-record hash through `file_sha256` |
| `campaign/plan.py:82, 212` | NEW-PATH-ONLY | v2 record branch; `ScreenPlan`/`PendingPhase` classes |
| `campaign/plan.py:444` | NO-OP | `units()` unchanged without v2 screens or pending phases |
| `campaign/progress.py:148` | NEW-PATH-ONLY | screen and pending units |
| `campaign/scheduler.py:35, 48` | NO-OP | imports |
| `campaign/scheduler.py:72` | NEW-PATH-ONLY | `RunPlanKey`, used only on v2 paths |
| `campaign/scheduler.py:149` | NO-OP | `load_local_config` read earlier with no side effect; priority resolves to "normal"; `restore` only for v2 |
| `campaign/scheduler.py:207` | NEW-PATH-ONLY | RunControl and governor only with `amendment3` |
| `campaign/scheduler.py:272` | NO-OP | `_signal_stop` read only by RunControl |
| `campaign/scheduler.py:281` | NO-OP | `config_plan is plan` |
| `campaign/scheduler.py:304, 329, 352` | NO-OP | POSIX replace |
| `campaign/scheduler.py:384, 496` | NO-OP | `extra` None; `_released()` empty |
| `campaign/scheduler.py:506` | NEW-PATH-ONLY | the `allowed` gate exists only for A3 |
| `campaign/scheduler.py:521` | NEW-PATH-ONLY | release, v2 only (empty set otherwise) |
| `campaign/scheduler.py:566` | NEW-PATH-ONLY | needs `control` |
| `campaign/scheduler.py:583` | NO-OP | `_abort_kwargs()` is `{}` |
| `campaign/scheduler.py:671` | NO-OP | POSIX replace |
| `campaign/scheduler.py:680` | NEW-PATH-ONLY | v2 stage filter |
| `campaign/scheduler.py:698` | NO-OP | `control is None` makes `dispatch_allowed` the old value; no abort keyword |
| `campaign/scheduler.py:726` | NO-OP | intent hooks return at once without `control`; same return and raise |
| `campaign/scheduler.py:832` | NO-OP | no pool options; the unit loop walks the same list; completion condition unchanged |
| `campaign/scheduler.py:903` | NEW-PATH-ONLY | owner halt and v2 cutoffs |
| `campaign/scheduler.py:922` | NO-OP | `extra` None; `ScreenPlan` never occurs |
| `campaign/scheduler.py:950, 1011` | NEW-PATH-ONLY | screen units, v2 helpers |
| `campaign/scheduler.py:1093` | NO-OP | `extra` None |
| `campaign/scheduler.py:1171` | NEW-PATH-ONLY | `write_launch_context` (A3) |
| `campaign/scheduler.py:1286` | NO-OP | `--worker-priority` default None resolves to "normal" |
| `campaign/scheduler.py:1340` | NO-OP | no `unresolved_plan` in legacy manifests |
| `campaign/scheduler.py:1380` | NEW-PATH-ONLY | governor-block refusal, A3 only |
| `campaign/scheduler.py:1397` | NO-OP | workers check unchanged when set; the construction-error refusal is on the error path only |
| `campaign/scheduler.py:1439` | NO-OP / NEW-PATH-ONLY | `scheduler.pgid` same bytes, now atomic; Windows block and launch context are new; same "Resume:" line for legacy |
| `campaign/units.py:13, 35` | NEW-PATH-ONLY | screen and pending kinds |
| `campaign/watchdog.py:26, 67, 80, 133, 151, 197, 225, 238, 378, 510, 574, 594, 621, 673, 691` | NEW-PATH-ONLY / NO-OP (POSIX) | operational only: lock, replace and `O_NOFOLLOW` NO-OP; intent, CRASHED, heartbeats and summaries act only with `intent.json` or a heartbeat topic; the legacy watch is read-only |
| `campaign/{a3_units_runtime, ctl, governor, heartbeat, intent, runcontrol, screen_events}.py` (new files) | NEW-PATH-ONLY | used only by A3 plans, ctl or the screen CLI |
| `platform/*.py` (new files) | NEW-PATH-ONLY | the layer itself; its use in legacy code is the NO-OP rows above |
| `experiments/configs/campaign_a3_{acer,msi,lenovo}.yaml` (new) | NEW-PATH-ONLY | generated v2 configs |
| F7 working tree: `campaign/a3_units_runtime.py` (`surrogate_rows`, `ScreenRunner`, label) | NO-OP / NEW-PATH-ONLY | `outcomes=None` uses the same table; the rehearsal branch needs `design.rehearsal` |
| F7 working tree: `campaign/watchdog.py` (`maybe_heartbeat`) | NEW-PATH-ONLY | needs a heartbeat topic; a legacy beat always has a state |
