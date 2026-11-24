# Mac environment (Amendment 3, I0)

Machine role: `mac` (development and analysis; not a campaign run machine). Recorded 2026-11-24 on branch `amend3` at `076dbe2`.

## Hardware and OS

| | |
|---|---|
| Model / chip | MacBook Pro, Apple M4 |
| Cores | 10 logical = 10 physical: **4 performance + 6 efficiency** (`hw.perflevel0` / `hw.perflevel1`) |
| RAM | 16 GiB (17,179,869,184 bytes) |
| Disk | 460 GiB volume, about 42 GiB free at the time of the check |
| OS | macOS 27.0.1 (build 26A434), arm64 |
| Shell tools | GNU bash 3.2.57 (macOS system bash), tmux present; `setsid`, `flock`, `runuser`, `systemd-inhibit`, `taskset` absent |

## Python environment (`.venv`, existing, reused)

Interpreter: CPython 3.10.20 (Homebrew `python@3.10`, Clang 21), arm64.

| Package | Installed | R10 requirement | Match |
|---|---|---|---|
| Python | 3.10.20 | 3.10.20 | yes |
| stable-baselines3 | 2.9.0 | 2.9.0 | yes |
| gymnasium | 1.3.0 | 1.3.0 | yes |
| numpy | 1.26.4 | 1.26.4 | yes |
| torch | **2.14.0** (macOS arm64 wheel, no `+cpu` tag; MPS available but unused) | 2.14.0 | yes (see change below) |
| evogym | 2.0.0, built from `external/evogym` at `f63c649c688adda1accad5f86731aad96606388a` (see "EvoGym source") | 2.0.0 from `external/evogym` at `f63c649c` | yes |
| pytest | 9.1.1 | not pinned | n/a |
| PyYAML 6.0.3, pandas 2.3.3, matplotlib 3.10.9, imageio 2.37.4, imageio-ffmpeg 0.6.0, cloudpickle 3.1.2 | as listed | not pinned | n/a |

`pip check`: no broken requirements. `scipy` and `psutil` are **not** installed.

### Change made to the environment in this prompt

- `torch` 2.13.0 -> **2.14.0** (`pip install torch==2.14.0`) to satisfy R10 (I0). In I0b only `evogym` was reinstalled. This was the only package that changed (verified by diffing `pip freeze` before and after). To roll back: `.venv/bin/python -m pip install torch==2.13.0`.
- `psutil` 7.2.2 was installed temporarily and **removed again** (see "psutil" below). The venv ends with no psutil.

### EvoGym source (I0b)

| | |
|---|---|
| Source | `~/Academics/FYP/EvoGym_Project/external/evogym` at `f63c649c688adda1accad5f86731aad96606388a`; submodules initialised (`pybind11` `bcb6d63c`, `glfw` `df8d7bc8`, `glew` `7c2b7514`; the two examples-only submodules are not needed to build) |
| Install type | regular (non-editable) wheel install into `.venv/lib/python3.10/site-packages/evogym` |
| Built from | a clean copy of the tracked files, including submodule files (`git ls-files --recurse-submodules`), not from the directory in place. Reason: `external/evogym/build/` and `external/evogym/evogym/simulator_cpp.*.so` are stale artifacts from an earlier build at a different path (`CMakeCache.txt` points at `~/Academics/EvoGym_Project/evogym`), which an in-place build would have reused or tripped on. `external/evogym` itself was not modified. |
| Build command | `CMAKE_POLICY_VERSION_MINIMUM=3.5 .venv/bin/python -m pip wheel --no-deps -w <dir> <clean copy>` (pip build isolation, so only the transient build environment used a newer setuptools) |
| Why that env var | Homebrew CMake 4.4.3 rejects EvoGym's old `cmake_minimum_required` ("Compatibility with CMake < 3.5 has been removed"); the variable is CMake's documented opt-out. No source change. |
| Wheel | `evogym-2.0.0-cp310-cp310-macosx_27_0_arm64.whl`, 4,470,289 bytes, sha256 `c4f9fe2292265a1e4ea56f36c86ce268cb902706ca727b6d005bc2ca7dc56417`. **Permanent copy (outside the repo): `/Users/tejeshwarcdr/Academics/FYP/archive/wheels/evogym-2.0.0-cp310-cp310-macosx_27_0_arm64.whl`**, with a `.sha256` file beside it; the copy's sha256 was verified equal to the built wheel's. Reinstall with `.venv/bin/python -m pip install --no-deps --no-index --force-reinstall <that path>`. |
| Native module | `evogym/simulator_cpp.cpython-310-darwin.so`, 1,174,448 bytes in the wheel, sha256 of the installed file `47e4deb2d786…`. It differs from the previous `.so` (a different toolchain and build date), so this is a new binary, not a copy of the old one. Simulator banner: "Evolution Gym Simulator v2.2.5". |
| Recorded source in `pip` metadata | the build-time scratchpad path (`direct_url.json`), so `pip freeze` shows a temporary path that may no longer exist; the wheel's sha256 and the permanent copy above are the durable identity |
| Environment diff | only the `evogym` line of `pip freeze` changed; `pip check`: no broken requirements |
| Smoke test | `pip show evogym` -> `.venv/lib/python3.10/site-packages`; `import evogym, evogym.envs` works; `Walker-v0` with a 5x5 body ran 100 `step()` calls (observation shape (74,), finite rewards) |
| Known quirk | `import evogym.envs` prints a `pkg_resources` deprecation warning under setuptools 80.10.2 (EvoGym `envs/base.py` imports it); harmless here, and the reason `requirements.txt` pins `setuptools<81` |

### Caveats

- ~~evogym provenance~~ **resolved in I0b**: EvoGym was rebuilt from `external/evogym` and reinstalled; see "EvoGym source" below. (Before I0b the install pointed at `file:///Users/tejeshwarcdr/Academics/EvoGym_Project/evogym`, a path that no longer exists, with a `.so` of 1,225,520 bytes, sha256 `dc8fd291973c…`.)
- The original campaign recorded torch as `2.14.0+cpu` (Linux CPU wheel). The Mac wheel reports `2.14.0`. Same release, different build; allowed by R10 as a machine-specific build.
- `requirements.txt` does not list `psutil`, but `evodevo/preflight/telemetry.py` and the dashboard import it, and `ENVIRONMENT_REPORT.md` records the lab at `psutil==7.2.2`.

### psutil (finding)

- Without psutil: 14 `tests/preflight` tests fail (module missing or no telemetry samples), and the rest of the suite behaves as in the lab.
- With psutil 7.2.2 installed: 4 telemetry tests recover, but `psutil.sensors_temperatures` does not exist on macOS, and `evodevo/preflight/telemetry.py:76` calls it without a guard. That breaks `dashboard.collect` and therefore the surrogate campaign-scheduler tests: a measured run had **53 failed, 10 errors** against 38 failed without psutil. I removed psutil and did not change code (R4).
- Implication for Amendment 3 on the Mac: do not install psutil here unless that call is guarded (a separate, reviewed change).
- **I5 (2026-11-24): the call is now guarded** (`hasattr(psutil, "sensors_temperatures")` in both temperature readers; no sensor means `None`, as for any missing sensor). Verified with a stub `psutil` that has macOS's surface (no `sensors_temperatures`): without the guard the scheduler/dashboard tests fail again (5 failed in `test_scheduler_resume.py` + `test_notification_dashboard.py`); with it they pass (11 passed, 4 skipped).
- **psutil is still not installed.** I5 asked for `psutil==7.2.2` (the version in `ENVIRONMENT_REPORT.md`; the lab manifest has no psutil entry), but this session had no name resolution for pypi.org (`NameResolutionError`, also outside the sandbox), no cached wheel existed, and the only local copy (pgAdmin's bundled Python) is an x86_64 build. To finish: `.venv/bin/python -m pip install psutil==7.2.2`, then `.venv/bin/python -m pytest -q tests/campaign tests/preflight` (expect the group F failures below to shrink).

## Test summary

Command: `.venv/bin/python -m pytest -q -p no:cacheprovider -rsfE` (final environment: torch 2.14.0, rebuilt evogym, no psutil), run on a **clean, committed tree**.

**1,289 collected: 1,246 passed, 36 failed, 7 skipped** in 692 s (about 11.5 minutes).

**Correction to I0.** I0 reported 1,244 / 38 / 7. That run was made with this directory's new files still uncommitted, and two tests refuse to start a campaign from a dirty tree ("refusing a dirty working tree (commit first)"): `test_entry_point.py::test_real_ppo_cli_smoke` and `::test_real_cli_graceful_group_sigint_exits_promptly`. I0 filed them under group B (lab CPU profile), which was wrong. They pass on a clean tree (re-checked: they fail with a deliberate untracked probe file and pass without it). The other 36 failures are identical to I0's. **Any full-suite run needs `git status --porcelain` to be empty first**; an uncommitted file costs these two tests.

### Skipped (7), all platform or hardware guards

| Test | Reason given |
|---|---|
| `tests/campaign/test_mirror_disk.py:162` | backup disk not mounted |
| `tests/campaign/test_scheduler_resume.py:63`, `:73` | thermal profile targets the 12-E-core lab machine |
| `tests/campaign/test_scheduler_resume.py:81`, `:91` | thermal profile targets the 28-logical-CPU lab machine |
| `tests/parallel/test_affinity.py:19`, `:37` | platform lacks `os.sched_setaffinity` |

### Failed (36), grouped by cause. None is an unexplained failure of shared evaluation, evolution, encoder or morphology code.

| Cause | n | Tests |
|---|---:|---|
| **A. Build-tag difference** (`torch 2.14.0` vs recorded `2.14.0+cpu`) | 3 | `test_a2_plan.py`: `test_installed_versions_equal_the_recorded_ones_on_this_machine`, `test_launch_checks_pass_for_production_on_this_machine`, `test_only_a_test_labelled_config_may_skip_the_config_check` |
| **B. Default CPU profile `thermal-validated` needs the lab's 28-logical-CPU P/E layout** (error: "requires logical CPUs [10, 12, 14, 16, 17, ...], which are unavailable") | 5 | `test_a2_superseded.py::test_the_launcher_refuses_it_too`; `test_dry_run.py` (2: `test_dry_run_of_a_non_campaign_design_shows_no_calendar`, `test_run_script_dry_run_writes_nothing_and_prints_everything`); `test_mirror_disk.py::test_cli_refuses_same_disk_mirror_and_override_is_recorded`; `test_operations.py::test_launcher_starts_and_cleans_tiny_surrogate_campaign` |
| **C. macOS shell tooling** | 3 | `test_operations.py`: `test_stop_script_kills_process_group_and_tmux_session` (no `setsid`), `test_stop_idempotently_removes_dead_scheduler_pid` (bash 3.2: `TMUX_ARGS[@]: unbound variable` under `set -u`), `test_stale_session_with_dead_scheduler_is_never_silently_attached` (`find -printf` is GNU-only, so "no campaign to resume") |
| **D. Root-held power-control supervisor** (sysfs controls, `runuser`, `setsid`, root) | 7 | `test_production_launcher_lifecycle.py`: `test_controlled_stop_restores_and_reaps_guardian`, `test_controls_wait_for_delayed_scheduler_and_normal_completion`, `test_guardian_signal_restores_exactly_once[SIGINT]`, `[SIGTERM]`, `test_production_dry_run_applies_verifies_restores_without_campaign`, `test_scheduler_startup_failure_restores_once_without_orphan`, `test_ssh_hangup_does_not_release_controls` |
| **E. CPU affinity / process-group behaviour** | 2 | `tests/parallel/test_worker_pool.py`: `test_workers_get_distinct_cpu_affinity_sets` (`sched_setaffinity` absent, so `applied` is False), `test_campaign_workers_survive_a_group_sigint_only_when_asked[True]` |
| **F. psutil absent, and its temperature sensors are Linux-only** | 14 | `tests/preflight/test_b1_b2.py` (4: `test_b2_*`), `test_cli.py::test_sigint_during_a_stage_leaves_a_resumable_manifest_and_resume_completes_it`, `test_report.py` (3), `test_telemetry.py` (6) |
| **G. This Mac's copy of the original campaign differs from the lab's recorded one** (`reference.run_bytes` 4,158,800,330 here vs 4,158,757,294 recorded: 43,036 bytes more; `bytes_per_training` differs accordingly) | 2 | `tests/extension/test_amend2.py`: `test_committed_files_equal_a_fresh_derivation_from_the_preflight_and_original_campaign`, `test_derive_is_deterministic_and_matches_the_committed_files_apart_from_stamp_and_commit` |

Evidence level: A, B, C, F and G were confirmed from the failure messages (G by diffing fresh against committed estimate inputs). D and E (the `[True]` case) were attributed by mechanism, because these tests drive Linux-only tools that are absent here; I did not step through each.

### Test side effect to know about

`tests/` can modify a tracked file during a run: after one full run, `results/rule_based/ORDER_INDEPENDENCE_AUDIT.md` differed from HEAD by one timing figure ("27.47s" became "27.26s"). I restored it with `git checkout`. It happened again in the I0b run (same file, one timing line), so it is reproducible, not a one-off. Check `git status` after any full test run, before committing.
