# Windows-native setup for Amendment 3 run machines (F2)

For msi, acer and lenovo ([AMENDMENT_3_1.md](AMENDMENT_3_1.md) change 4): Windows 11, **native**. No WSL2 and no Hyper-V, because online-assessment proctoring flags the hypervisor. Nothing below needs bash, tmux or WSL at run time.

Every command runs in **Windows PowerShell 5.1 or later**, from the repository root unless it says otherwise. Paths assume the repository at `C:\evodevo\EvoGym_Project`; any path without spaces works.

The first laptop to follow this document (S2) is also the first place the Windows code paths run for real. Section 8 says what to check there. [reports/F2.md](reports/F2.md) lists what this Mac could and could not verify.

## 0. One command: `scripts\win\install.ps1` (F7)

Sections 1-5 and 9 are automated by `scripts\win\install.ps1`. The laptop's owner runs it once, from a normal (not administrator) Windows PowerShell window in the repository, after the clone of section 2:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\win\install.ps1
```

- **Checks first.** Git with `core.autocrlf false` and `core.longpaths true`, Visual Studio 2022 Build Tools with C++, CMake and uv. For anything missing it prints the exact `winget` (or `git config`) command and stops before changing anything.
- **Builds.** `.venv` with uv's Python 3.10.20; torch `2.14.0+cpu` from the CPU index; [scripts/win/requirements-windows.txt](../../../scripts/win/requirements-windows.txt) (the lab's exact `pip list`, ENVIRONMENT_REPORT.md, plus pytest's Windows-only `colorama`) with `--no-deps`; `external\evogym` cloned at `f63c649c` with its three submodules and built as in section 4; the smoke test. Then `pip list --format=freeze` must equal that manifest plus torch and evogym (`scripts\win\evodevo_actions.py check-env`), or it stops.
- **One UAC prompt** for the elevated part:
  - LibreHardwareMonitor 0.9.6 (zip and DLL sha256 as in section 9) into `%ProgramData%\EvoDevo`;
  - the PawnIO 2.1.0 installer (sha256 checked; started only when PawnIO is not installed);
  - the "EvoDevo sensors" task;
  - the power setting.
- **Tasks.**
  - **"EvoDevo autoresume"**: the owner, at logon (2 min delay) and every 30 min. It runs `pythonw.exe scripts\win\evodevo_actions.py autoresume`, so no window opens, and logs to `results\a3\logs\_machine\autoresume.log`.
  - **"EvoDevo sensors"**: SYSTEM, highest privileges, on demand, restarted every minute on failure, no time limit. Its access list lets the owner run and end it (`ctl stop-oa`, `resume-after-oa`) but not change it.
  - **"EvoDevo backup"** (F10): the owner, every day at 19:00, or at the next start when the laptop was off then. It runs `pythonw.exe scripts\win\evodevo_actions.py backup` (no window opens) and copies the results to `backup_dir` (section 7b).
  - No task stops on battery.
- **Power.** The active plan's AC "maximum processor state" is set to 99 % (turbo off). The original value for each changed plan is saved in `%ProgramData%\EvoDevo\install_state.json` and restored on uninstall. Sleep, lid and update settings are not touched: [TEAM_GUIDE.md](TEAM_GUIDE.md) covers them, and so does section 5.
- **Desktop shortcuts** for the owner: EvoDevo Status, Freeze, Resume, Light mode, Stop for OA or shutdown, Resume after OA, Backup now. Each runs `scripts\win\evodevo_button.ps1 -Action ...`; the guide explains them.
- **Running it again** is safe: every step checks first. `-SkipBuild` redoes only the tasks, shortcuts and power setting. `-DryRun` changes nothing. `-Uninstall` removes the three tasks and the seven shortcuts and restores the saved power value; the repository, `.venv`, results, the backup folder and PawnIO are untouched, and a running campaign is not stopped.
- **Without administrator rights** (lab2, Amendment 3.2a): `-NoAdmin` skips the Build Tools and CMake checks, the EvoGym build, the sensors task, LibreHardwareMonitor, PawnIO and the power setting, and never asks for UAC. It installs the pinned wheels plus the PyPI `evogym==2.0.0` cp310 win_amd64 wheel (`--require-hashes`, sha256 in the script) and registers only the owner's autoresume and backup tasks. `-EnvScript C:\evodevo\env.ps1` makes every task and shortcut run `powershell -NoProfile -ExecutionPolicy Bypass` and dot-source that file first, so they work with only the machine PATH (a temporary profile loses the user PATH at sign-out). lab2's command: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\win\install.ps1 -NoAdmin -EnvScript C:\evodevo\env.ps1`. With no temperature task, set `governor: {heat_fallback: alert_only, workers_day: N, workers_night: N, rest_every_minutes: 0}`; the launch checklist warns otherwise. `disk_watch: ['C:\', 'D:\']` adds low-disk alerts for those drives.

---

## 1. Tools

| Tool | Version | Why |
|---|---|---|
| Git for Windows | any current | `git` itself, which the launch checks and the scheduler call. Its bundled bash is **not** used. |
| Visual Studio 2022 Build Tools | 17.x, workload **"Desktop development with C++"** (MSVC v143 and a Windows 11 SDK) | compiles EvoGym's C++ simulator (`evogym.simulator_cpp`) |
| CMake | 3.x, or 4.x with the variable in section 4 | EvoGym's `setup.py` calls `cmake` |
| uv | any current | installs Python 3.10.20 and creates the venv |

```powershell
winget install --id Git.Git -e
winget install --id Microsoft.VisualStudio.2022.BuildTools -e --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
winget install --id Kitware.CMake -e
winget install --id astral-sh.uv -e
```

Open a new PowerShell window afterwards, so `git`, `cmake` and `uv` are on `PATH`. Then check them:

```powershell
git --version; cmake --version; uv --version
```

PowerShell runs no local scripts by default. Allow scripts for your user once:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

Or call the launcher as `powershell -ExecutionPolicy Bypass -File scripts\win\evodevo.ps1 ...`.

## 2. This repository

```powershell
git clone -c core.autocrlf=false <repository URL> C:\evodevo\EvoGym_Project
cd C:\evodevo\EvoGym_Project
git checkout amend3
```

- **Line endings.** [.gitattributes](../../../.gitattributes) forces LF for `*.py`, `*.yaml`, `*.json`, `*.md`, `*.sh` and `*.ps1`, whatever `core.autocrlf` says. `core.autocrlf=false` keeps every other file LF too.
- **Hashes.** Derive, check and lock hash content with CRLF normalised to LF. A CRLF checkout would therefore still hash like Linux. However, the launch check refuses a tracked text file or a launch config that contains CRLF, so a CRLF checkout cannot launch.
- **Repairing a CRLF checkout.** If an earlier clone was made with `autocrlf=true`, re-checkout once:

  ```powershell
  git rm --cached -r -q .
  git reset --hard
  ```

  Do this only with a clean tree; it discards uncommitted edits.

## 3. EvoGym source: `external/evogym`

**`external/evogym` is not a git submodule of this repository.** This repository has no `.gitmodules`, and `.gitignore` excludes `external/evogym/`. It is a **separate clone** of the upstream repository, with its own git history, kept at commit **`f63c649c688adda1accad5f86731aad96606388a`** (R10). The launch gate reads that commit with `git -C external/evogym rev-parse HEAD`. EvoGym itself does have submodules; the simulator needs three of them.

```powershell
git clone -c core.autocrlf=false https://github.com/EvolutionGym/evogym.git external\evogym
git -C external\evogym checkout f63c649c688adda1accad5f86731aad96606388a
git -C external\evogym submodule update --init evogym/simulator/externals/pybind11 evogym/simulator/externals/glfw evogym/simulator/externals/glew
git -C external\evogym rev-parse HEAD
git -C external\evogym submodule status
```

| Submodule | Commit at f63c649c | Needed |
|---|---|---|
| `evogym/simulator/externals/pybind11` | `bcb6d63c` | yes |
| `evogym/simulator/externals/glfw` | `df8d7bc8` | yes |
| `evogym/simulator/externals/glew` (glew-cmake) | `7c2b7514` | yes |
| `examples/externals/PyTorch-NEAT`, `examples/externals/pytorch_a2c_ppo_acktr_gail` | n/a | no (examples only) |

- `rev-parse HEAD` must print `f63c649c688adda1accad5f86731aad96606388a`.
- `submodule status` must show the three commits above, each without a leading `+` or `-`.
- Eigen is vendored in the EvoGym tree, not a submodule.
- **Do not edit anything in `external/evogym`.** The build in section 4 writes only `build/` and `*.egg-info`, which EvoGym's own `.gitignore` ignores. `git -C external\evogym status --short` must still print nothing afterwards.

## 4. Python 3.10.20, the venv and the libraries

```powershell
uv python install 3.10.20
uv venv --python 3.10.20 --seed .venv
.venv\Scripts\python.exe --version
```

`--seed` puts pip into the venv. The EvoGym build below uses pip, like the Mac and lab builds.

**Libraries (R10).** Install them at exactly the lab's versions. torch comes from the PyTorch CPU index, so its version string is `2.14.0+cpu`, as on the lab. The default PyPI wheel reports a different version string, which the launch gate refuses on x86.

```powershell
.venv\Scripts\python.exe -m pip install "setuptools<81"
.venv\Scripts\python.exe -m pip install torch==2.14.0+cpu --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\python.exe -m pip install numpy==1.26.4 gymnasium==1.3.0 stable-baselines3==2.9.0 cloudpickle==3.1.2 psutil==7.2.2
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`psutil` is needed on Windows to suspend and resume a campaign. The Windows launch checklist fails without it.

**EvoGym 2.0.0 from `external/evogym`.** Build in a **Developer PowerShell for VS 2022** (Start menu), or load the build environment into the current window first:

```powershell
& "${env:ProgramFiles(x86)}\Microsoft Visual Studio\2022\BuildTools\Common7\Tools\Launch-VsDevShell.ps1" -Arch amd64 -HostArch amd64
cd C:\evodevo\EvoGym_Project
```

```powershell
# CMAKE_POLICY_VERSION_MINIMUM=3.5, only when `cmake --version` reports 4.x. CMake 4 rejects EvoGym's old cmake_minimum_required
# ("Compatibility with CMake < 3.5 has been removed"); this is CMake's documented opt-out, no source change.
$env:CMAKE_POLICY_VERSION_MINIMUM = "3.5"

New-Item -ItemType Directory -Force C:\evodevo\wheels | Out-Null
.venv\Scripts\python.exe -m pip wheel --no-deps -w C:\evodevo\wheels .\external\evogym
.venv\Scripts\python.exe -m pip install --no-deps --force-reinstall (Get-ChildItem C:\evodevo\wheels\evogym-2.0.0-cp310-cp310-win_amd64.whl).FullName
Remove-Item Env:CMAKE_POLICY_VERSION_MINIMUM -ErrorAction SilentlyContinue
```

On Windows, EvoGym's `setup.py` configures CMake with `-A x64` and builds `--config Release -- /m`. With Visual Studio 2022 installed, CMake chooses the "Visual Studio 17 2022" generator. On Windows the simulator links `opengl32`, `gdi32`, `user32`, `shell32` and `kernel32`, and builds GLEW and GLFW from the submodules. No system OpenGL development package is needed.

Record the build, as ENV_MAC.md does for the Mac, in `results/a3/machine_reports/` (never committed, R8):

```powershell
Get-FileHash C:\evodevo\wheels\evogym-2.0.0-*.whl -Algorithm SHA256
cmake --version
.venv\Scripts\python.exe -m pip freeze
```

The record should give:
- the wheel name and its sha256;
- the CMake and MSVC versions (the `cl` banner in the Developer PowerShell);
- whether `CMAKE_POLICY_VERSION_MINIMUM` was set;
- the output of `pip freeze`.

**Smoke test:**

```powershell
.venv\Scripts\python.exe -c "import evogym, evogym.envs, gymnasium as gym, numpy as np; from evogym import sample_robot; body, conn = sample_robot((5, 5)); env = gym.make('Walker-v0', body=body); env.reset(seed=0); [env.step(env.action_space.sample()) for _ in range(100)]; print('evogym OK', evogym.__file__)"
.venv\Scripts\python.exe -c "import torch, numpy; print(torch.__version__, torch.get_num_threads(), numpy.__version__)"
```

## 5. Power settings (laptops)

The scheduler blocks *idle* sleep while it runs (`SetThreadExecutionState`). Closing the lid, the power button and a flat battery still follow the power plan. For a campaign, set the following on AC power:

```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0   # lid close: do nothing (on AC)
powercfg /setactive SCHEME_CURRENT
```

Keep the laptop plugged in. Windows Update may restart the machine: set active hours, or pause updates for the campaign window. A restart kills the campaign (resume it with `-Resume`).

## 6. Local config

Copy `campaign.local.yaml.example` to `campaign.local.yaml`, then:
- set `machine_id` (`acer`, `msi` or `lenovo`);
- set the machine's own ntfy topic and `heartbeat_topic`, and `owner`;
- set `timezone: Asia/Kolkata`;
- set `backup_dir` (F10, section 7b), in single quotes, e.g. `backup_dir: 'C:\Users\owner\OneDrive\EvoDevo-backup'` or `backup_dir: 'E:\EvoDevo-backup'`;
- add the measured `throughput:` block (section 7a).

**Governor (F4).** The heat governor, rest breaks, day and night worker counts, the battery pause and the RAM guard are set in the `governor:` block of the same file (all keys and defaults: `campaign.local.yaml.example`). They decide only when trainings run, never what they compute (AMENDMENT_3_1 §6), so they live only here and never in a hash-locked config. A malformed block refuses the launch. The defaults are for these laptops: 2 workers from 09:00 to 23:00, physical cores − 2 at night, workers at BELOW_NORMAL priority. Day and night follow `timezone`; this Python has no time-zone database on Windows unless the `tzdata` package is installed. `install.ps1` installs it (`tzdata==2026.4` is in the lab's own list). Without it, day and night follow the laptop's own clock zone (`ctl status` says so).

## 7. Launch, status, stop

All three subcommands work from any directory. The script finds the repository from its own location and uses `.venv\Scripts\python.exe` (override with `$env:EVODEVO_CAMPAIGN_PYTHON`).

```powershell
# Checklist only: one line per check, ending in "LAUNCH CHECKS: PASS" or "LAUNCH CHECKS: FAIL"; starts nothing.
# It sends one ntfy test message.
scripts\win\evodevo.ps1 launch -DryRun -CampaignId ID -Config <plan.yaml> -LocalConfig campaign.local.yaml

# Start: scheduler, then watchdog, as detached background processes. Closing the window does not stop them.
scripts\win\evodevo.ps1 launch -CampaignId ID -Config <plan.yaml> -LocalConfig campaign.local.yaml
#   options: -Workers N (default: physical cores - 2), -OutputRoot DIR (default results/campaign),
#            -GraceS SEC (default 120), -Resume, -Rehearsal

# Status view, refreshed every 30 s (-Watch SEC; -Watch 0 prints once). Ctrl+C leaves it; the campaign keeps running.
scripts\win\evodevo.ps1 status -CampaignId ID

# Control CLI (F3), passed through unchanged:
scripts\win\evodevo.ps1 ctl <arguments>
```

**Logs** are under `results\a3\logs\ID\`:
- `scheduler.log`: the scheduler's console output;
- `watchdog.log`;
- `launch.json`: pids, command lines, start time.

The campaign directory `results\campaign\ID\` holds `manifest.json`, `heartbeat.json`, `progress.json`, `events.jsonl` and `scheduler.pgid` (on Windows: the scheduler's pid), and since F3 `intent.json`, `control_state.json`, `control.jsonl` and `launch_context.json`.

**Run control** (F3; the same commands on Linux with `python -m evodevo.campaign.ctl ...`):

```powershell
scripts\win\evodevo.ps1 ctl status --campaign-id ID
scripts\win\evodevo.ps1 ctl freeze --campaign-id ID [--for 90m] [--reason "lecture"]   # suspend every worker
scripts\win\evodevo.ps1 ctl resume --campaign-id ID          # end a freeze, or relaunch a stopped campaign
scripts\win\evodevo.ps1 ctl light --campaign-id ID [--workers N]   # lower the worker cap now; normal restores it
scripts\win\evodevo.ps1 ctl drain --campaign-id ID           # no new trainings; running ones finish; exit
scripts\win\evodevo.ps1 ctl stop --campaign-id ID            # exit within 60 s; in-flight trainings rerun on resume
scripts\win\evodevo.ps1 ctl stop-oa                          # before an online assessment: prints "SAFE FOR OA: ..."
scripts\win\evodevo.ps1 ctl resume-after-oa                  # afterwards
```

`--campaign-id` may be left out when exactly one unfinished campaign exists. Every command prints the
new state, records who, when and why in `results\campaign\ID\control.jsonl` and sends one ntfy message.
None of them changes any result (AMENDMENT_3_1 §6). `intent.json` in the campaign directory holds what the
owner asked for. The "EvoDevo autoresume" task (installed by `install.ps1`, section 0; it runs `ctl autoresume` at logon and every 30 min) relaunches a
campaign that crashed or whose freeze ran out, and never one the owner stopped or drained.

The F2 platform-level stop remains for emergencies:

```powershell
.venv\Scripts\python.exe -m evodevo.platform stop --campaign-dir results\campaign\ID --kill
```

The scheduler and every worker run in one Windows Job Object with kill-on-close. If the scheduler dies or is killed, Windows ends all its workers, so no orphan processes are left. The watchdog is outside the job, so it can report the death.

**The "windows" profile:**
- no CPU pinning (CPU profile `unpinned`);
- no power caps;
- one thread per worker (OMP, MKL, OpenBLAS, NumExpr, vecLib and torch, enforced by `configure_threading` before numpy or torch load);
- the scheduler, every worker and the watchdog at BELOW_NORMAL priority;
- UTF-8 mode (`PYTHONUTF8=1`) for every process.

## 7a. Measured throughput and CPU headroom (F10–F11)

An Amendment 3.1 campaign starts a block only if its projected p95 finish is before its cutoff. It takes the time of a training from the first of these that exists (OPS):

1. `measured`: the campaign's own journal, once it contains six completed, timed PPO trainings for the same task and grid: their median elapsed seconds per million steps and their sample standard deviation. Timings imported with a moved run and timings in the separate screen logs are excluded.
2. `journal`: a cell of `campaign.local.yaml` with `source: journal`, measured from an earlier campaign's journal (below), as it is.
3. `bench x 1.45`: a bench cell of `campaign.local.yaml`, mean and standard deviation multiplied by 1.45. A bench times short trainings: real ones cost about 1.33 to 1.45 times as much (S-Pusher screen report, section 7; `measure.BENCH_REAL_FACTOR`).

If none is available, the campaign stops with a HIGH "throughput missing" alert. The source appears in the dry run, the status view, the run manifest and the block start or skip event.

Exact schema (all keys of the block; anything else is refused):

```yaml
throughput:
  measured: "amend3 bench bench.json, 2026-12-01 10:30"   # free text, for the record
  utilization: 1                    # optional, 0 < u <= 1 (default 1): share of worker time spent training
  relative_error: 0.1               # optional, >= 0 (default 0.1): p95 = mean * (1 + max(10 %, this, 1.645 sd/mean))
  effective_workers: 8              # optional whole number >= 1; absent = the workers the governor allows
  seconds_per_million_steps:        # one training's elapsed seconds per 1M PPO steps, by "task|grid"
    "Walker-v0|5": {mean: 2600.0, sd: 120.0, cpu_mean: 2550.0}
    "UpStepper-v0|5": {mean: 2900.0, sd: 150.0, cpu_mean: 2850.0}
```

- Keys of `seconds_per_million_steps` are `"Task-v0|N"` (N = grid size). Each value is `{mean, sd}` with `mean > 0` and `sd >= 0`, plus the optional `cpu_mean > 0` (worker CPU seconds per 1M steps, used only for the CPU headroom check below).
- Cells each laptop needs: **acer** `UpStepper-v0|5`; **msi** `Walker-v0|5` and `UpStepper-v0|5`; **lenovo** both `Carrier-v0|5` and `BeamToppler-v0|5` before its screen.

**Write it from a campaign's journal (OPS)**, when this machine has run the task before. The campaign directory is only read:

```bash
python -m evodevo.extension amend3 throughput --from-journal results/campaign/ID --task Walker-v0 --stage main \
    --workers 18 --write-local-throughput     # without the last option: print only
```

It writes the same block with more keys in the cell, for example (a2-production on lab-1):

```yaml
    "Walker-v0|5": {mean: 2555.1, sd: 77.2, source: journal, stage: main, workers: 18, trainings: 2837,
                    trainings_per_day: 606.8, steps: 1000000, wall_p50_s: 1830.1, wall_p90_s: 3898.2,
                    wall_p95_s: 3912.1, wall_max_s: 4014.2,
                    p_core: {trainings: 1781, wall_mean_s: 1809.2, wall_p50_s: 1810.4, wall_p95_s: 1855.0},
                    e_core: {trainings: 1056, wall_mean_s: 3813.0, wall_p50_s: 3861.9, wall_p95_s: 3933.1}}
```

(in the file each cell is one line). `mean` is the mean, not the median: on a machine with P- and E-cores the median is the P-cores' time alone. `sd` is the spread within a core class. `trainings_per_day` is the steady rate, without the first 5% and the last 10% of each block. `--stage` is `main`, `reeval` or `robustness`. `--workers` must be the worker count that campaign ran. `cpu_mean` is written only if the journal has CPU seconds. A later bench does not replace a journal cell; it only adds a missing `cpu_mean`.

**Otherwise write it with the bench**, never by hand (the bench always includes Walker-v0):

```powershell
.venv\Scripts\python.exe -m evodevo.extension amend3 bench --tasks UpStepper-v0 --workers 8 --trainings 3 `
    --machine acer --out results\a3\bench\bench.json --write-local-throughput
```

`--write-local-throughput` replaces only the `throughput:` block of `campaign.local.yaml` (or `--local-config FILE`), keeps cells measured earlier that this bench did not measure again, and refuses if any other key would change. `amend3 throughput results\a3\bench\bench.json --write-local-throughput` writes it from an existing bench result. The bench also prints, per task, the CPU seconds of one training on this machine, the plan's CPU-time limit and their ratio (limit / CPU seconds; flagged below 2).

For the screened Carrier slot, bench both candidates before launching lenovo:

```powershell
.venv\Scripts\python.exe -m evodevo.extension amend3 bench --tasks Carrier-v0,BeamToppler-v0 --workers 8 --trainings 3 `
    --machine lenovo --out results\a3\bench\carrier.json --write-local-throughput
```

The same command accepts `--tasks Pusher-v0,Pusher-v1` for a machine that will run Pusher blocks. msi's Pusher screen only produces decisions, so its dry run requires the Walker and UpStepper cells listed above.

For a pre-screen candidate, the bench JSON reports `protocol_timesteps` and the extrapolated protocol fields as `null` and includes `measured_seconds_sd` at the 200,000-step bench budget. The local YAML uses the existing `seconds_per_million_steps` schema for these cells too. Bench extrapolates the elapsed mean and SD and the CPU mean linearly from 200,000 steps. `--screen FILE` still produces protocol-budget estimates when FINAL production decisions are available.

Once the screen is locked, the scheduler scales the selected cell by the chosen PPO budget. K multiplies the number of trainings in the block projection. CPU headroom compares the scaled CPU seconds for one training with that training's CPU-time limit. The scheduler warns when the ratio is below 2 and can proceed directly to block 1 when the projection fits the cutoff.

The dry run (`evodevo.ps1 launch -DryRun`; on Linux `run_a3_campaign.sh --dry-run`, the throughput line only) reports:

- `[PASS] throughput` with the source of each projection, `[FAIL] throughput` when a required cell is missing. Before a screen that feeds a training block, the check requires a cell for each candidate. After the screen is locked, it checks the selected task.
- `[WARN] cpu headroom` when a known CPU-time limit is less than twice the expected CPU seconds for one training, or a required cell has no `cpu_mean` for a known limit. Pending blocks get their CPU-headroom ratio once the screen determines the budget and limit. A CPU timeout stops the campaign under F8b.

## 7b. Results backup (F10)

The laptop's results exist only on the laptop: the mirror (rsync) is not available on Windows. `ctl backup` copies them to `backup_dir` in `campaign.local.yaml`: the owner's OneDrive folder or a USB drive.

- **What:** `results\a3\` and every Amendment 3 campaign folder `results\campaign\a3-*\`, into `<backup_dir>\EvoDevo-<machine_id>\` with the same layout.
- **How:** robocopy, incremental (only new and changed files). It only reads the laptop's files and **never deletes anything**, on the laptop or in the backup (`/E`; no `/MIR`, `/PURGE` or `/MOV`). Lock files are skipped. A failed copy is retried once.
- **When:**
  - the "EvoDevo backup" task, every day at 19:00, or at the next start;
  - the "EvoDevo Backup now" shortcut;
  - `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\win\backup.ps1`;
  - `scripts\win\evodevo.ps1 ctl backup`.
- **Reporting:**
  - each run appends to `results\a3\logs\backup.log` and sends ntfy "backup OK", or a HIGH "backup FAILED";
  - a missing or unreachable `backup_dir` (USB drive unplugged) is alerted at most once a day;
  - the 18:00 summary and the heartbeat (`last_backup_ts`, `backup_status`) show the last backup.
- **Never affects a campaign:** it never pauses, stops or slows one.
- **Linux and the lab are unchanged:** without `backup_dir`, nothing about backups appears.

## 8. First-laptop verification (S2)

Run these in order. Report to `results/a3/machine_reports/S2.md` (R8).

1. Sections 1–4: tool versions, EvoGym commit and submodules, wheel sha256, `pip freeze`, and the output of the smoke test.
2. **Unit tests:**

   ```powershell
   .venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests\platform tests\campaign\test_f2_windows_runtime.py tests\extension\test_f2_line_endings.py
   ```

   On Windows these tests run the real kernel32 paths where they are not mocked.
3. **Full suite:**

   ```powershell
   .venv\Scripts\python.exe -m pytest -q -p no:cacheprovider -rsfE
   ```

   Record the failures. Many POSIX-only tests (tmux, bash scripts, process groups) are expected to fail or skip on Windows. List them; do not fix them on the laptop.
4. **Hashes match the Mac and the lab:**

   ```powershell
   .venv\Scripts\python.exe -m evodevo.extension amend3 check --machine <id>
   ```

   Also compare `lock_hash` and `config_hash` of the committed configs with the table in reports/F2.md.
5. `launch -DryRun` on a rehearsal plan (`amend3 derive --rehearsal`). The result should be `LAUNCH CHECKS: PASS`.
6. A tiny `-Rehearsal` launch to completion. Check:
   - the scheduler and its workers appear in Task Manager at "Below normal" priority;
   - no console windows pop up;
   - closing the PowerShell window does not stop the campaign;
   - `status` refreshes;
   - ntfy messages arrive.
7. **Drills:**
   - graceful stop, then `-Resume`;
   - `stop --kill`: no `python.exe` process of the campaign is left, then `-Resume`;
   - `Stop-Process -Id <scheduler pid> -Force`: the watchdog reports "scheduler process GONE" and the workers are gone.

## 9. Temperature bridge (F4)

The heat governor needs the CPU temperature, which Windows does not give a normal user. An elevated scheduled task, **"EvoDevo sensors"** (`install.ps1` installs it, section 0), runs a hash-pinned copy of `evodevo_sensors.ps1` in Windows PowerShell 5.1. The copy, DLLs extracted from the pinned archive and registration XML live in an Administrators/SYSTEM-writable payload directory under `%ProgramData%\EvoDevo`. Every 5 s it loads LibreHardwareMonitorLib, reads the CPU package temperature (Intel "CPU Package", AMD "Core (Tctl/Tdie)") and the hottest core, and writes them with a timestamp to `%ProgramData%\EvoDevo\sensors.json` (format `evodevo-sensors-v1`). If it cannot read a temperature (driver missing or blocked, unsupported CPU, library missing or not the pinned build) it writes `"status": "unavailable"` with the reason and keeps trying. The scheduler reads the file; a reading older than 30 s counts as none. After 5 minutes without a reading the governor sends one alert and falls back to duty cycling (40 min on, 10 min all frozen, at most the day worker count).

**Pinned downloads** (both hashes checked against a download on 2026-11-26; GitHub reports the same digests):

| What | URL | sha256 |
|---|---|---|
| LibreHardwareMonitor v0.9.6 (2026-02-14; uses PawnIO, not WinRing0) | https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/LibreHardwareMonitor.zip | `086d9f1b5a99e643edc2cfaaac16051685b551e4c5ac0b32a57c58c0e529c001` |
| `LibreHardwareMonitorLib.dll` inside that zip (.NET Framework 4.7.2 build; the script refuses any other) | (in the zip) | `6ebc194316536ba61af5be24508ad9fcbb2ecc685e716c12e787c79530f66bf0` |
| PawnIO driver installer 2.1.0 (2026-02-12; LHM 0.9.6 contains the fix for this release) | https://github.com/namazso/PawnIO.Setup/releases/download/2.1.0/PawnIO_setup.exe | `a3a46226c5e2824f4cdd42be0eecbabfc672c86f7889710f5ab1e6ad385b47a0` |

Do not use LibreHardwareMonitor 0.9.4 or earlier: they load the WinRing0 driver, which Windows Defender flags as vulnerable and blocks. `LibreHardwareMonitor.NET.10.zip` is a .NET 10 build and does not load in Windows PowerShell 5.1.

**Install** (elevated PowerShell, from the repository):

```powershell
$dir = "$env:ProgramData\EvoDevo"
New-Item -ItemType Directory -Force "$dir\LibreHardwareMonitor" | Out-Null
Invoke-WebRequest https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/LibreHardwareMonitor.zip -OutFile "$dir\LibreHardwareMonitor.zip"
(Get-FileHash "$dir\LibreHardwareMonitor.zip" -Algorithm SHA256).Hash   # must be 086D9F1B...C001
Expand-Archive "$dir\LibreHardwareMonitor.zip" "$dir\LibreHardwareMonitor" -Force
Get-ChildItem "$dir\LibreHardwareMonitor" | Unblock-File
Invoke-WebRequest https://github.com/namazso/PawnIO.Setup/releases/download/2.1.0/PawnIO_setup.exe -OutFile "$dir\PawnIO_setup.exe"
(Get-FileHash "$dir\PawnIO_setup.exe" -Algorithm SHA256).Hash          # must be A3A46226...47A0
& "$dir\PawnIO_setup.exe"                                               # installs the signed PawnIO driver
```

**Check by hand** (elevated): one reading, then look at it.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\win\evodevo_sensors.ps1 -Once
Get-Content "$env:ProgramData\EvoDevo\sensors.json"      # "status": "ok", "package_c": ..., "hottest_core_c": ...
```

The launcher starts the SYSTEM task after a scheduler acknowledges its launch or relaunch. The task has no logon trigger. A named mutex keeps it to one copy. `ctl stop-oa` asks Task Scheduler to end the bridge and verifies the task state before reporting SAFE FOR OA. PawnIO stays installed when the bridge stops. Check Task Scheduler permissions, job containment and PawnIO on the first native Windows setup.

**S2 additions:**
- `-Once` gives `"status": "ok"` and a plausible temperature on each laptop (Intel msi and acer: "CPU Package"; AMD lenovo: "Core (Tctl/Tdie)");
- `ctl status` of a running rehearsal shows `Governor: NN °C (sensors.json:CPU Package)`;
- stop the task for 5 minutes: one "no temperature reading" alert arrives and duty cycling starts; start it again: "temperature readings back".

## Lab legacy watchdog

Run `python -m evodevo.campaign.watchdog --legacy` from a dedicated `amend3` clone such as
`~/EvoGym_amend3`. Pass the absolute campaign directory in the existing a2 checkout to
`--campaign-dir`. Keep the a2 checkout on its running revision because newly spawned a2 workers
import code from that checkout. The watchdog only reads the a2 campaign directory.
