"""Helpers for scripts/campaign/run_a3_campaign.sh (Amendment 3, I5).

    python -m evodevo.campaign.a3_launch defaults --profile lab|wsl|linux|macos|windows
    python -m evodevo.campaign.a3_launch checklist --profile P --campaign-id ID --config YAML
        --local-config FILE --workers N --cpu-profile CP [--output-root DIR] [--mirror-dir DIR] [--resume]
    python -m evodevo.campaign.a3_launch launch-windows --campaign-id ID --config YAML --local-config FILE
        [--workers N] [--output-root DIR] [--resume] [--rehearsal] [--grace-s SEC]
    python -m evodevo.campaign.a3_launch status --campaign-id ID [--output-root DIR]

``checklist`` is the launcher's ``--dry-run``: it starts nothing and writes
nothing (it does send one ntfy test message), prints one line per check and
ends with ``LAUNCH CHECKS: PASS`` or ``LAUNCH CHECKS: FAIL`` (exit 0 / 1).

Profiles: ``lab`` is the production machine (18 workers, the thermal-validated
pinning and the root-held power caps of run_production_campaign.sh); ``wsl`` and
``linux`` run unpinned by default; ``macos`` runs unpinned under caffeinate.

``windows`` (F2) is native Windows, driven by scripts/win/evodevo.ps1 instead
of bash and tmux: no pinning, no power caps, one thread per worker, workers
and scheduler at BELOW_NORMAL priority, scheduler and watchdog started as
detached background processes (``launch-windows``) with their output under
results/a3/logs/<campaign id>/. Its checklist adds the line-ending check
(no tracked text file and no launch config with CRLF) and replaces the tmux
check with the Windows runtime check.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

from evodevo.platform import base as platform_base
from evodevo.platform import files as platform_files
from evodevo.platform import hashing as platform_hashing
from evodevo.platform import paths as platform_paths
from evodevo.platform import process as platform_process
from evodevo.platform import system as platform_system

from . import localcfg, machine

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILES = ("lab", "wsl", "linux", "macos", "windows")
WINDOWS_PROFILE = "windows"
WINDOWS_CPU_PROFILE = "unpinned"
CAMPAIGN_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
LAB_WORKERS = 18
BRANCH = "amend3"
# Machine-specific builds recorded in docs/campaign_prep/a3/ENV_MAC.md (R10
# allows them on the Mac); every other difference from the recorded versions fails.
RECORDED_MACOS_BUILDS = {"torch": "2.14.0"}


def default_workers(profile: str, local_config=None) -> int:
    if profile == "lab":
        return LAB_WORKERS
    if profile == "wsl":  # OPS: WSL's "physical cores" are not the machine's
        configured = localcfg.workers_setting(localcfg.read_raw(local_config)) if local_config else None
        return configured or max(1, (os.cpu_count() or 3) - 2)
    return max(1, machine.physical_cores() - 2)


# --- individual checks: each returns (status, text) with status PASS/FAIL/INFO -----------

def check_git(repo=REPO_ROOT):
    from evodevo.preflight.dirty_check import dirty_paths_outside_results
    try:
        branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo, capture_output=True,
                                text=True, timeout=30).stdout.strip()
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True,
                              text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return "FAIL", f"git unavailable: {exc}"
    dirty = dirty_paths_outside_results(str(repo))
    problems = []
    if branch != BRANCH:
        problems.append(f"on branch {branch!r}, not {BRANCH!r}")
    if dirty:
        problems.append(f"{len(dirty)} uncommitted path(s) outside results/: " + ", ".join(dirty[:5]))
    if problems:
        return "FAIL", "git tree: " + "; ".join(problems)
    return "PASS", f"git tree: clean on {branch} at {head}"


def launch_profile(config_path) -> str | None:
    """Amendment 3.2 (b): the launcher profile a derived plan names (lab: lab, lab2: windows), or None."""
    from evodevo.experiments.benchmark import BenchmarkConfig
    try:
        design = (BenchmarkConfig.from_yaml(str(config_path)).amendment3 or {}).get("design") or {}
    except Exception:  # noqa: BLE001 -- an unreadable config is reported by the check itself
        return None
    return design.get("launch_profile")


def check_config(args, python):
    wanted = launch_profile(args.config)
    if wanted not in (None, args.profile) and not getattr(args, "rehearsal", False):
        return "FAIL", f"config check refused: {args.config} runs under the {wanted} profile, not {args.profile}"
    command = [python, "-m", "evodevo.campaign", "--check-only", "--config", args.config,
               "--output-root", args.output_root, "--workers", str(args.workers),
               "--cpu-profile", args.cpu_profile, "--mode", "real", "--local-config", args.local_config]
    command += ["--resume", args.campaign_id] if args.resume else ["--campaign-id", args.campaign_id]
    command += ["--mirror-dir", args.mirror_dir] if args.mirror_dir else ["--no-mirror"]
    if getattr(args, "rehearsal", False):
        command.append("--rehearsal")
    if args.profile == WINDOWS_PROFILE:
        command += ["--worker-priority", "low"]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        result = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True, timeout=600, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return "FAIL", f"config check could not run: {exc}"
    if result.returncode == 0:
        return "PASS", f"config check (python -m evodevo.campaign --check-only): passed for {args.config}"
    lines = (result.stderr or result.stdout).strip().splitlines()
    start = next((i for i, line in enumerate(lines) if "error:" in line), max(0, len(lines) - 4))
    reason = " | ".join(line.strip() for line in lines[start:start + 6])
    return "FAIL", f"config check refused: {reason}"


def check_versions(profile, installed=None, recorded=None):
    from .amend2 import RECORDED_VERSIONS, installed_versions
    installed = installed if installed is not None else installed_versions(REPO_ROOT)
    recorded = recorded if recorded is not None else RECORDED_VERSIONS
    allowed = RECORDED_MACOS_BUILDS if profile == "macos" else {}
    bad, noted = [], []
    for name, want in sorted(recorded.items()):
        have = installed.get(name)
        if have == want:
            continue
        if name in allowed and allowed[name] == have:
            noted.append(f"{name} {have} (recorded macOS build; lab {want})")
        else:
            bad.append(f"{name}: recorded {want!r}, installed {have!r}")
    if bad:
        return "FAIL", "library versions: " + "; ".join(bad)
    text = f"library versions: match the recorded manifest ({platform.machine()})"
    return "PASS", text + (" except recorded " + "; ".join(noted) if noted else "")


def production_environment(design, notifier):
    """Return the launch refusal and observed environment for a registered machine."""
    from .amend2 import installed_versions

    machine_id = design["machine"]
    arch = platform.machine().lower()
    system = platform.system()
    is_mac = machine_id == "mac"
    installed = installed_versions(REPO_ROOT)
    status, message = check_versions("macos" if is_mac else "linux", installed=installed)
    problems = [message] if status != "PASS" else []
    if is_mac:
        compatible = system == "Darwin" and arch in {"arm64", "aarch64"}
    else:
        windows_laptop = design.get("format_version") == 2 and machine_id in {"acer", "msi", "lenovo"}
        # 3.2a: a plan derived with launch profile windows (lab2: no admin, WSL impossible) runs natively on Windows.
        windows_plan = windows_laptop or design.get("launch_profile") == WINDOWS_PROFILE
        compatible = arch in {"x86_64", "amd64"} and system == ("Windows" if windows_plan else "Linux")
    if not compatible:
        problems.append(f"A3 machine {machine_id!r} cannot run on {system} {arch}")
    if notifier.get("machine_id") != machine_id:
        problems.append(f"A3 plan machine {machine_id!r} differs from local machine_id {notifier.get('machine_id')!r}")
    return problems, {"machine_id": machine_id, "system": system, "architecture": arch,
                      "installed_versions": installed}


def check_notifier(local_config, python):
    try:
        result = subprocess.run([python, "-m", "evodevo.campaign.alerts", "--test", "--a3", "--config", local_config],
                                cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return "FAIL", f"notifier test could not run: {exc}"
    text = (result.stdout or result.stderr).strip().splitlines()
    detail = text[-1] if text else f"exit {result.returncode}"
    return ("PASS" if result.returncode == 0 else "FAIL"), f"notifier test: {detail}"


def check_timezone(config):
    try:
        zone = localcfg.zone(config)
    except localcfg.LocalConfigError as exc:
        return "FAIL", f"time zone: {exc}"
    now = dt.datetime.now(zone)
    return "PASS", (f"time zone: {config['timezone']} resolves (now {now.strftime('%Y-%m-%d %H:%M %Z')}); "
                    f"machine_id {config['machine_id']}; summary daily at {config['daily_summary_time']}")


def check_disk(output_root, config):
    free = machine.disk_free_gb(output_root)
    limit = config["disk_free_alert_gb"]
    if free is None:
        return "FAIL", f"disk free: cannot read {output_root}"
    status = "PASS" if free >= limit else "FAIL"
    text = f"disk free: {free:.1f} GB at {os.path.abspath(output_root)} (alert threshold {limit:g} GB)"
    for path in config.get("disk_watch") or ():  # 3.2a: also watched while the campaign runs
        extra = machine.disk_free_gb(path)
        if extra is None or extra < limit:
            status = "FAIL"
        text += f"; {path}: " + ("cannot read" if extra is None else f"{extra:.1f} GB")
    return status, text


def other_evodevo_processes(ps_output=None, own=None):
    if ps_output is None and platform_base.is_windows():
        rows = platform_system.list_processes()
        if rows is None:
            return None
        ps_output = "\n".join(f"{pid} {args}" for pid, args in rows)
    if ps_output is None:
        try:
            ps_output = subprocess.run(["ps", "-axwwo", "pid=,args="], capture_output=True, text=True,
                                       timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return None
    own = set(own if own is not None else {os.getpid(), os.getppid()})
    found = []
    for line in ps_output.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        pid, args = int(parts[0]), parts[1]
        if pid in own or "evodevo.campaign.a3_launch" in args:
            continue
        if any(marker in args for marker in ("-m evodevo.campaign", "-m evodevo.preflight", "-m evodevo.extension")):
            found.append(f"{pid} {args[:120]}")
    return found


def check_processes():
    found = other_evodevo_processes()
    if found is None:
        return "FAIL", "other evodevo processes: cannot list processes"
    if found:
        return "FAIL", f"other evodevo processes running: {'; '.join(found[:3])}"
    return "PASS", "other evodevo processes: none"


def check_tools(profile, campaign_id):
    import shutil
    problems = [] if shutil.which("tmux") else ["tmux not found"]
    if profile == "macos" and not shutil.which("caffeinate"):
        problems.append("caffeinate not found")
    if not problems and shutil.which("tmux"):
        socket = os.environ.get("EVODEVO_TMUX_SOCKET")
        tmux = ["tmux", "-L", socket] if socket else ["tmux"]
        if subprocess.run([*tmux, "has-session", "-t", f"={campaign_id}"], capture_output=True).returncode == 0:
            problems.append(f"a tmux session named {campaign_id} already exists")
    if problems:
        return "FAIL", "tools: " + "; ".join(problems)
    return "PASS", "tools: tmux" + (" and caffeinate" if profile == "macos" else "") + " present; no session " + campaign_id


def check_line_endings(config_path, repo=REPO_ROOT):
    """F2: refuse CRLF in the launch config or in any tracked text file .gitattributes forces to LF."""
    problems = []
    try:
        if platform_hashing.has_crlf(config_path):
            problems.append(f"launch config {config_path} has CRLF line endings")
    except OSError as exc:
        return "FAIL", f"line endings: cannot read {config_path}: {exc}"
    try:
        tracked = platform_hashing.tracked_crlf_files(repo)
    except (OSError, subprocess.SubprocessError) as exc:
        return "FAIL", f"line endings: git cannot list tracked files: {exc}"
    if tracked:
        problems.append(f"{len(tracked)} tracked file(s) with CRLF: " + ", ".join(tracked[:5]))
    if problems:
        return "FAIL", ("line endings: " + "; ".join(problems)
                        + " (re-checkout with .gitattributes: git rm --cached -r . && git reset --hard)")
    return "PASS", "line endings: LF in the launch config and in every tracked " + "/".join(
        p[2:] for p in platform_hashing.LF_FORCED_PATTERNS) + " file"


def live_scheduler(output_root, campaign_id):
    """The live recorded scheduler, rejecting Windows PID reuse across boots."""
    path = platform_paths.CampaignFiles.at(output_root, campaign_id).scheduler_pgid
    try:
        ident = int(path.read_text(encoding="ascii").strip())
        if platform_base.is_windows():
            boot = platform_system.boot_time()
            if boot is not None and path.stat().st_mtime < boot:
                return None
            if (path.parent / platform_paths.MANIFEST).is_file():
                from .ctl import Campaign, scheduler_pid
                return scheduler_pid(Campaign.at(path.parent))
    except (OSError, ValueError):
        return None
    return ident if platform_process.group_alive(ident) else None


def check_windows_runtime(args, *, psutil_present=None):
    """F2: what the Windows profile needs instead of tmux and caffeinate."""
    problems = []
    if getattr(args, "mirror_dir", None):
        problems.append("--mirror-dir is not available on Windows (the mirror uses rsync); use no mirror")
    if args.cpu_profile != WINDOWS_CPU_PROFILE:
        problems.append(f"the windows profile runs cpu profile {WINDOWS_CPU_PROFILE!r}, not {args.cpu_profile!r}")
    if psutil_present is None:
        try:
            import psutil  # noqa: F401,PLC0415
            psutil_present = True
        except ImportError:
            psutil_present = False
    if not psutil_present:
        problems.append("psutil is not installed (needed to suspend and resume a campaign): "
                        "pip install psutil==7.2.2")
    running = live_scheduler(args.output_root, args.campaign_id)
    if running:
        problems.append(f"campaign {args.campaign_id} already has a running scheduler ({running})")
    if problems:
        return "FAIL", "windows runtime: " + "; ".join(problems)
    return "PASS", ("windows runtime: psutil present; no running scheduler for " + args.campaign_id
                    + "; no mirror; logs under " + (platform_paths.LOG_ROOT / args.campaign_id).as_posix())


BENCH_HINT = ("python -m evodevo.extension amend3 bench --tasks {tasks} --workers {workers} --trainings 3 "
              "--machine {machine} --out results\\a3\\bench\\bench.json --write-local-throughput "
              "(WINDOWS_SETUP.md section 7a)")


def _a3_plan_for_checks(args):
    """The A3 plan the launch would run (with locked screens applied on a resume), or None."""
    from evodevo.experiments.benchmark import BenchmarkConfig
    from .plan import CampaignPlan
    rehearsal = bool(getattr(args, "rehearsal", False))
    plan = CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(args.config), allow_test_record=rehearsal)
    if plan.amendment3 is None:
        return None
    root = Path(args.output_root)
    root = (root if root.is_absolute() else REPO_ROOT / root) / args.campaign_id
    if (root / "manifest.json").is_file() or (root / "capacity_lock.json").is_file():
        from .a3_units_runtime import restore
        try:
            plan = restore(plan, root)
        except Exception:  # noqa: BLE001 -- the config check reports a refused resume
            pass
    return plan


def _throughput_rows(args):
    from evodevo.extension import a3_headroom
    raw = localcfg.read_raw(args.local_config)
    plan = _a3_plan_for_checks(args)
    if plan is None or plan.amendment3.get("block_start_rule") is None:
        return None, None, None
    settings = localcfg.throughput_settings(raw)
    cells = (settings or {}).get("seconds_per_million_steps") or {}
    rows = a3_headroom.headroom(a3_headroom.plan_limits(plan), cells)
    machine_id = localcfg.normalize(raw).get("machine_id")
    return settings, rows, machine_id


def _journal_samples(args):
    """{(task, grid): own-journal cell} the start gate would use now (a resume; nothing is written)."""
    from types import SimpleNamespace
    from .a3_units_runtime import _journal_throughput
    from .progress import iter_jsonl
    root = Path(args.output_root)
    root = (root if root.is_absolute() else REPO_ROOT / root) / args.campaign_id
    plan = _a3_plan_for_checks(args) if (root / "journal.jsonl").is_file() else None
    if plan is None:
        return lambda task, grid: None
    rows = {(r["run_key"], r["eval_index"], r["ppo_k"]): r for r in iter_jsonl(root / "journal.jsonl")}
    scheduler = SimpleNamespace(plan=plan, root=str(root), journal=SimpleNamespace(indexed=lambda: rows))
    return lambda task, grid: _journal_throughput(scheduler, task, grid)


def _source_text(cell, source, imported):
    if source == "measured":
        return f"this campaign's journal ({cell['samples']} trainings)"
    if source == "journal":
        per_day = (imported or {}).get("trainings_per_day")
        return "imported journal" + (f" ({per_day:g} trainings/day on {imported.get('workers', '?')} workers)"
                                     if per_day else "")
    return source


def check_throughput(args):
    """F10: the measured throughput: block the block-start rule needs, and (OPS) which source each
    projection will use: this campaign's journal, an imported journal, or the bench x 1.45."""
    try:
        settings, rows, machine_id = _throughput_rows(args)
    except localcfg.LocalConfigError as exc:
        return "FAIL", f"throughput: campaign.local.yaml is not valid: {exc}"
    if rows is None:
        return "INFO", "throughput: this plan has no Amendment 3.1 block-start rule (not needed)"
    required = {(r["task"], r["grid"]) for r in rows if r["task"]}
    required.update((task, r["grid"]) for r in rows if r["task"] is None for task in r["candidates"] if task)
    if not required:
        return "INFO", "throughput: this plan has no training blocks or re-evaluations"
    hint = BENCH_HINT.format(tasks=",".join(sorted({task for task, _grid in required})),
                             workers=max(1, int(args.workers)), machine=machine_id or "<machine>")
    from .a3_units_runtime import start_gate_cell
    samples = _journal_samples(args)
    sources, missing = [], []
    for task, grid in sorted(required):
        cell, source = start_gate_cell(samples(task, grid), settings, task, grid)
        if cell is None:
            missing.append(f"{task}|{grid}")
        else:
            imported = settings["seconds_per_million_steps"].get(f"{task}|{grid}") if settings else None
            sources.append(f"{task}|{grid} from {_source_text(cell, source, imported)}")
    if settings is None and not sources:
        return "FAIL", ("throughput: campaign.local.yaml has no throughput: block, so no block of this campaign "
                        f"can start (it would stop with 'throughput missing'). Measure it first: {hint}")
    if missing:
        return "FAIL", (f"throughput: campaign.local.yaml has no measured throughput for {', '.join(missing)}. "
                        f"Measure it: {hint}")
    return "PASS", ("throughput: " + "; ".join(sources)
                    + f" (campaign.local.yaml: {(settings or {}).get('measured') or 'no source given'})")


def governor_check(args):
    """The dry run's governor line: lab and wsl, and (3.2a) a plan that names the windows profile, which is
    lab2 natively on Windows; None for the laptops, whose plans name no profile."""
    if args.profile in ("lab", "wsl"):
        return lambda: check_governor(args)
    if args.profile == WINDOWS_PROFILE and launch_profile(args.config) == WINDOWS_PROFILE:
        return lambda: check_governor(args, desktop=True)
    return None


def check_governor(args, *, desktop=False):
    """OPS, lab and wsl (desktops): what the heat/day/night governor, whose defaults are for laptops, allows.

    ``desktop`` (3.2a, a native-Windows desktop without administrator rights, so without the temperature task):
    rest breaks and duty cycling are warned too; it wants workers by day = by night, rest_every_minutes 0 and
    heat_fallback alert_only."""
    settings = localcfg.governor_settings(localcfg.read_raw(args.local_config))
    if not settings["enabled"]:
        return "INFO", "governor: off"
    workers = int(args.workers)
    day = min(workers, settings["workers_day"])
    night = min(workers, settings["workers_night"] or max(1, machine.physical_cores() - 2))
    rest = (f", {settings['rest_minutes']:g} min rest every {settings['rest_every_minutes']:g} min"
            if settings["rest_every_minutes"] else "")
    text = (f"governor: {day} worker(s) {settings['day_start']}-{settings['day_end']} and {night} otherwise, of {workers}"
            f"{rest}; without a temperature: {settings['heat_fallback'].replace('_', ' ')}")
    problems = []
    if min(day, night) < workers:
        problems.append("set workers_day and workers_night in the governor: block to use them all")
    if desktop and settings["rest_every_minutes"]:
        problems.append("rest breaks are on: set rest_every_minutes: 0")
    if desktop and settings["heat_fallback"] != "alert_only":
        problems.append("no temperature task without administrator rights, so the governor would duty-cycle: "
                        "set heat_fallback: alert_only")
    if problems:
        return "WARN", text + " (" + "; ".join(problems) + ")"
    return "INFO", text


def check_cpu_headroom(args):
    """F10 (Windows dry run): CPU-time limit / CPU seconds per training on this machine; WARN below 2."""
    from evodevo.extension import a3_headroom
    try:
        settings, rows, _machine = _throughput_rows(args)
    except localcfg.LocalConfigError as exc:
        return "WARN", f"cpu headroom: not checked ({exc})"
    if rows is None:
        return "INFO", "cpu headroom: not an Amendment 3.1 plan"
    known = [r for r in rows if r["task"] and r.get("cpu_limit_s")]
    unknown = sorted({r["cell"] for r in known if r.get("ratio") is None})
    low = [r for r in known if r.get("ratio") is not None and r["ratio"] < a3_headroom.HEADROOM_WARN_BELOW]
    if low:
        return "WARN", ("cpu headroom: below " + f"{a3_headroom.HEADROOM_WARN_BELOW:g}" + " for "
                        + "; ".join(f"{r['unit']} {r['ratio']:.2f} ({r['cpu_s']:,.0f} s CPU per training, limit "
                                    f"{r['cpu_limit_s']:,.0f} s)" for r in low)
                        + ". A training over its limit stops the campaign (F8b); tell Tejeshwar before launching")
    if unknown:
        return "WARN", ("cpu headroom: not checked for " + ", ".join(unknown) + " (no cpu_mean in the throughput: "
                        "block; re-run amend3 bench ... --write-local-throughput)")
    ratios = [f"{r['unit']} {r['ratio']:.1f}" for r in known]
    ratios.extend(f"{screen} deferred until the screen is locked"
                  for screen in sorted({r["screen"] for r in rows if r["task"] is None}))
    return "PASS", f"cpu headroom (limit / CPU seconds per training): {', '.join(ratios) or 'nothing to check'}"


def check_schedule(config_path, zone, now=None, rehearsal=False):
    """stop_dispatch_at and the estimate's projected finish (informational)."""
    from evodevo.experiments.benchmark import BenchmarkConfig
    from . import estimate as estimates
    from .plan import CampaignPlan, resolve_estimate_path
    now = time.time() if now is None else now
    try:
        benchmark = BenchmarkConfig.from_yaml(config_path)
        if rehearsal:
            from evodevo.extension.a3_derive import is_rehearsal_config
            if not is_rehearsal_config(benchmark):
                return "FAIL", "stop_dispatch_at: --rehearsal needs a REHEARSAL-labelled A3 decision record"
        plan = CampaignPlan.from_benchmark(benchmark, allow_test_record=rehearsal)
    except Exception as exc:  # noqa: BLE001 -- reported as a failed check
        return "FAIL", f"stop_dispatch_at: the plan cannot be built: {type(exc).__name__}: {exc}"
    stop_text = (plan.amendment3 or {}).get("stop_dispatch_at")
    path = resolve_estimate_path(benchmark)
    band = estimates.total_band(estimates.load(path))

    def when(epoch):
        return dt.datetime.fromtimestamp(epoch, zone).strftime("%Y-%m-%d %H:%M %Z")
    parts = []
    if stop_text:
        stop = dt.datetime.fromisoformat(stop_text).timestamp()
        parts.append(f"stop_dispatch_at {when(stop)}")
    else:
        stop = None
        parts.append("stop_dispatch_at none (no amendment3 cutoff in this config)")
    if band.get("mean") is not None:
        mean = now + float(band["mean"]) * 3600
        p95 = now + float(band.get("p95", band["mean"])) * 3600
        text = f"projected finish if started now: mean {when(mean)}, p95 {when(p95)}"
        if stop is not None:
            text += f"; p95 margin {(stop - p95) / 3600:+.1f} h"
            if p95 > stop:
                text += " (blocks whose p95 finish is later are skipped by the block-start rule)"
        parts.append(text + f" [estimate {os.path.relpath(path, REPO_ROOT) if str(path).startswith(str(REPO_ROOT)) else path}]")
    else:
        parts.append(f"projected finish: the estimate {path} has no total band")
    return "INFO", "; ".join(parts)


def check_power_throttling():
    """3.2a (LAB2-W2): Windows 11 power throttling (EcoQoS) held hidden BELOW_NORMAL workers to ~0.4 core each.
    The launcher (scheduler, watchdog) and the pool (workers) opt every low-priority process out; warn when
    this machine refuses the opt-out."""
    result = platform_process.power_throttling_off()
    if result != "off":
        return "WARN", f"power throttling: cannot be turned off ({result}); workers may run at about 0.4 core each"
    from evodevo.platform import winapi
    try:
        control, state = winapi.power_throttling_state()
    except (OSError, platform_base.PlatformError) as exc:
        return "WARN", f"power throttling: state unreadable ({exc})"
    if not control & winapi.PROCESS_POWER_THROTTLING_EXECUTION_SPEED or state & winapi.PROCESS_POWER_THROTTLING_EXECUTION_SPEED:
        return "WARN", f"power throttling: still active (control {control}, state {state}); workers may run slowly"
    return "PASS", "power throttling (EcoQoS): off for the scheduler, workers and watchdog (opt-out verified here)"


def run_checklist(args, *, python=None, checks=None, out=print) -> int:
    python = python or sys.executable
    try:
        config = localcfg.normalize(localcfg.read_raw(args.local_config))
        config_error = None
    except localcfg.LocalConfigError as exc:
        config, config_error = localcfg.normalize({}), str(exc)
    if checks is None:
        checks = [
            lambda: check_git(),
            lambda: ("FAIL", f"local config: {config_error}") if config_error else
            ("PASS", f"local config: {args.local_config} (machine_id {config['machine_id']}, ntfy "
                     f"{'configured' if localcfg.ntfy_target(config) else 'NOT configured'})"),
            lambda: check_config(args, python),
            lambda: check_versions(args.profile),
            lambda: check_notifier(args.local_config, python),
            lambda: check_timezone(config),
            lambda: check_disk(args.output_root, config),
            lambda: check_processes(),
            (lambda: check_windows_runtime(args)) if args.profile == WINDOWS_PROFILE else
            (lambda: check_tools(args.profile, args.campaign_id)),
            lambda: check_schedule(args.config, _zone_or_utc(config), rehearsal=getattr(args, "rehearsal", False)),
        ]
        if args.profile == WINDOWS_PROFILE:
            checks.insert(1, lambda: check_line_endings(args.config))
            checks.append(check_power_throttling)  # 3.2a (LAB2-W2)
        # F10: the block-start rule needs measured throughput; CPU-time headroom is warned. OPS: the throughput
        # check on every profile (a lab campaign without it would stop as a laptop's does).
        governor = governor_check(args)
        if governor is not None:
            checks.append(governor)
        checks.append(lambda: check_throughput(args))
        if args.profile == WINDOWS_PROFILE:
            checks.append(lambda: check_cpu_headroom(args))
    out(f"A3 LAUNCH CHECKLIST: campaign {args.campaign_id}, profile {args.profile}, workers {args.workers}, "
        f"cpu profile {args.cpu_profile}" + (", resume" if getattr(args, "resume", False) else "")
        + (", REHEARSAL" if getattr(args, "rehearsal", False) else ""))
    failed = False
    for check in checks:
        try:
            status, text = check()
        except Exception as exc:  # noqa: BLE001 -- a crashing check is a failed check
            status, text = "FAIL", f"check crashed: {type(exc).__name__}: {exc}"
        failed = failed or status == "FAIL"
        out(f"[{status}] {text}")
    out(f"LAUNCH CHECKS: {'FAIL' if failed else 'PASS'}")
    return 1 if failed else 0


# --- Windows launch (F2) -----------------------------------------------------------------------

def windows_environment(local_config, base=None) -> dict:
    """Environment of the detached scheduler and watchdog: one thread per worker, UTF-8 mode."""
    from evodevo.parallel.threading_control import _DYNAMIC_FLAG_VARS, _NUMERIC_THREAD_VARS
    env = dict(os.environ if base is None else base)
    env.update({var: "1" for var in _NUMERIC_THREAD_VARS})
    env.update({var: "FALSE" for var in _DYNAMIC_FLAG_VARS})
    env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "EVODEVO_NOTIFY_CONFIG": str(local_config),
                "EVODEVO_LAUNCH_PROFILE": WINDOWS_PROFILE,  # F3: recorded in launch_context.json for relaunch
                "EVODEVO_SLEEP_INHIBITOR": "SetThreadExecutionState" if platform_base.is_windows() else "none"})
    return env


def windows_scheduler_command(args, python) -> list:
    command = [python, "-m", "evodevo.campaign", "--config", str(args.config), "--output-root", str(args.output_root),
               "--workers", str(args.workers), "--cpu-profile", WINDOWS_CPU_PROFILE, "--mode", "real",
               "--grace-s", str(args.grace_s), "--local-config", str(args.local_config), "--worker-priority", "low",
               "--no-mirror"]
    command += ["--resume", args.campaign_id] if args.resume else ["--campaign-id", args.campaign_id]
    if args.rehearsal:
        command.append("--rehearsal")
    return command


def running_watchdog(campaign_id, campaign_dir, *, listing=None):
    """The pid of this campaign's watchdog from an earlier launch, if it still runs.

    Checked by command line, not by pid alone, so a recycled pid is not mistaken for it."""
    record = platform_files.read_json(platform_paths.launch_record(campaign_id), {}) or {}
    pid = (record.get("watchdog") or {}).get("pid")
    if not pid or not platform_process.pid_alive(pid):
        return None
    rows = platform_system.list_processes() if listing is None else listing
    for row_pid, command in rows or ():
        if row_pid == pid and "evodevo.campaign.watchdog" in command and str(campaign_dir) in command:
            return pid
    return None


def other_live_schedulers(output_root, campaign_id) -> list:
    """[(campaign ID, pid)] of every other campaign under ``output_root`` whose scheduler is alive (F8b S5)."""
    root = platform_paths.CampaignFiles.at(output_root, campaign_id).root.parent
    found = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if entry.name == campaign_id or not (entry / "scheduler.pgid").is_file():
            continue
        pid = live_scheduler(output_root, entry.name)
        if pid:
            found.append((entry.name, pid))
    return found


def launch_windows(args, *, python=None, start=None, run=subprocess.run, out=print, sleep=time.sleep,
                   start_timeout_s=120.0, monotonic=time.monotonic) -> int:
    """Start the scheduler, then the watchdog, as detached background processes (Windows profile).

    Every refusal is decided before anything starts. Exit 0 once the
    scheduler has acknowledged (scheduler.pgid names a live process) and the
    watchdog is running; 1 on a refusal or a failed start."""
    import re
    python = python or sys.executable
    start = start or platform_process.start_detached
    refusals = []
    if not re.match(CAMPAIGN_ID_PATTERN, args.campaign_id or ""):
        refusals.append("campaign ID may hold only letters, digits, '.', '_' and '-'")
    for name in ("config", "local_config"):
        if not os.path.isfile(getattr(args, name)):
            refusals.append(f"--{name.replace('_', '-')} {getattr(args, name)} does not exist")
    if args.workers < 1:
        refusals.append("--workers must be a positive integer")
    if getattr(args, "mirror_dir", None):
        refusals.append("--mirror-dir is not available on Windows (the mirror uses rsync)")
    if not refusals:
        status, text = check_line_endings(args.config)
        if status == "FAIL":
            refusals.append(text)
        running = live_scheduler(args.output_root, args.campaign_id)
        if running:
            refusals.append(f"campaign {args.campaign_id} already has a running scheduler ({running})")
        # F8b (S5): one campaign at a time per laptop. Two would each run their own governor and
        # worker count on the same CPU (and make every training slower, see B1).
        for other, pid in other_live_schedulers(args.output_root, args.campaign_id):
            refusals.append(f"campaign {other} is running on this machine (scheduler {pid}); finish or drain it "
                            "first")
    env = windows_environment(args.local_config)
    command = windows_scheduler_command(args, python)
    if not refusals:
        result = run(command + ["--check-only"], cwd=str(REPO_ROOT), env=env, capture_output=True, text=True,
                     timeout=600)
        if result.returncode != 0:
            lines = (result.stderr or result.stdout or "").strip().splitlines()
            first = next((i for i, line in enumerate(lines) if "error:" in line), max(0, len(lines) - 6))
            refusals.append("config check refused: " + " | ".join(line.strip() for line in lines[first:first + 8]))
    if refusals:
        for reason in refusals:
            out(f"refusing to start: {reason}")
        out("Launch refused; nothing was started.")
        return 1
    files = platform_paths.CampaignFiles.at(args.output_root, args.campaign_id)
    files.root.mkdir(parents=True, exist_ok=True)
    for stale in (files.scheduler_pgid, files.stop_request):
        if stale.exists():
            stale.unlink()
    logs = platform_paths.log_dir(args.campaign_id)
    logs.mkdir(parents=True, exist_ok=True)
    scheduler_log = platform_paths.scheduler_log(args.campaign_id)
    scheduler_pid = start(command, cwd=REPO_ROOT, env=env, log_path=scheduler_log, priority="low")
    deadline = monotonic() + start_timeout_s
    while not live_scheduler(args.output_root, args.campaign_id):
        if platform_process.pid_alive(scheduler_pid) is False:
            out(f"The scheduler (pid {scheduler_pid}) exited before acknowledging its start; see {scheduler_log}")
            return 1
        if monotonic() >= deadline:
            platform_process.terminate_tree(pid=scheduler_pid, job=platform_process.job_name(args.campaign_id))
            out(f"The scheduler did not acknowledge its start within {start_timeout_s:.0f} s and was stopped; "
                f"see {scheduler_log}")
            return 1
        sleep(0.5)
    # F8b (S2): the temperature bridge runs only while a campaign does (the task has no logon trigger),
    # so a reboot before an OA never brings it back. Started here, by every launch and relaunch.
    from .ctl import bridge_task
    bridge = bridge_task("run", run=run)
    if bridge:
        out(bridge)
    watchdog_command = [python, "-m", "evodevo.campaign.watchdog", "--campaign-dir", str(files.root.resolve()),
                        "--local-config", str(args.local_config)]
    watchdog_log = platform_paths.watchdog_log(args.campaign_id)
    # After a crash the earlier watchdog is still running (it reported the death and
    # clears its alerts once the resumed scheduler beats again): keep it, start no second one.
    watchdog_pid = running_watchdog(args.campaign_id, files.root.resolve())
    kept = watchdog_pid is not None
    if not kept:
        watchdog_pid = start(watchdog_command, cwd=REPO_ROOT, env=env, log_path=watchdog_log, priority="low")
    record = {"campaign_id": args.campaign_id, "profile": WINDOWS_PROFILE, "started_at": time.time(),
              "resume": bool(args.resume), "rehearsal": bool(args.rehearsal),
              "scheduler": {"pid": scheduler_pid, "argv": command, "log": str(scheduler_log)},
              "watchdog": {"pid": watchdog_pid, "argv": watchdog_command, "log": str(watchdog_log), "kept": kept},
              "campaign_dir": str(files.root.resolve()), "python": python, "platform": platform_base.kind()}
    platform_files.atomic_write_text(platform_paths.launch_record(args.campaign_id),
                                     json.dumps(record, indent=2, sort_keys=True) + "\n")
    priority = "BELOW_NORMAL priority" if platform_base.is_windows() else "workers at nice 10"
    out(f"Started campaign {args.campaign_id} (profile windows, {args.workers} workers, cpu profile "
        f"{WINDOWS_CPU_PROFILE}, {priority}): scheduler pid {scheduler_pid}, watchdog pid {watchdog_pid}"
        + (" (kept from the earlier launch)." if kept else "."))
    out(f"Logs: {logs}")
    out(f"Status: scripts\\win\\evodevo.ps1 status -CampaignId {args.campaign_id}")
    return 0


def status_lines(campaign_dir, campaign_id, *, now=None, launch=None) -> list:
    """Heartbeat, processes and the last five notifications (the status view's footer)."""
    now = time.time() if now is None else now
    files = platform_paths.CampaignFiles(Path(campaign_dir))
    lines = []
    beat = platform_files.read_json(files.heartbeat, None)
    if isinstance(beat, dict) and "ts" in beat:
        lines.append(f"Heartbeat: {now - float(beat['ts']):.0f} s ago ({beat.get('state')}, machine "
                     f"{beat.get('machine_id')}, pid {beat.get('pid')}, in flight {beat.get('inflight')})")
    else:
        lines.append("Heartbeat: none yet")
    lines += control_lines(campaign_dir)
    launch = launch if launch is not None else platform_files.read_json(platform_paths.launch_record(campaign_id), {})
    for role in ("scheduler", "watchdog"):
        pid = (launch or {}).get(role, {}).get("pid")
        if pid:
            state = platform_process.pid_alive(pid)
            lines.append(f"{role.capitalize()}: pid {pid} {'running' if state else 'not running'}; "
                         f"log {launch[role].get('log')}")
    rows = []
    try:
        with open(files.events, encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip() and '"title"' in line][-5:]
    except (OSError, ValueError):
        pass
    for row in rows:
        lines.append(f"  {time.strftime('%m-%d %H:%M', time.localtime(row['ts']))} [{row['priority']}] {row['title']}")
    return lines


def control_lines(campaign_dir) -> list:
    """F4: what run control applied, every limit with its reason, and the governor's readings."""
    from . import ctl, governor, intent
    state = intent.read_control_state(campaign_dir)
    if not state:
        return []
    lines = [f"Applied: {ctl.applied_words(state)}"]
    lines += [f"  {line}" for line in governor.describe_limits(state.get("limits") or {}, state.get("workers") or 0,
                                                              when=lambda epoch: time.strftime("%H:%M",
                                                                                               time.localtime(epoch)))]
    if "governor" in state:
        lines.append(governor.summary_line(state["governor"]).replace("governor:", "Governor:", 1))
    return lines


def show_status(args, *, python=None, run=subprocess.run, out=print) -> int:
    files = platform_paths.CampaignFiles.at(args.output_root, args.campaign_id)
    if getattr(args, "json", False):
        # OPS: one JSON object for scripts and the phone, nothing around it.
        if not files.manifest.is_file():
            out(json.dumps({"format": "evodevo-status-v1", "campaign_id": args.campaign_id, "campaign_status": None}))
            return 0
        result = run([python or sys.executable, "-m", "evodevo.campaign", "status", "--json", "--campaign",
                      args.campaign_id, "--output-root", str(args.output_root)], cwd=str(REPO_ROOT),
                     capture_output=True, text=True, timeout=300)
        out((result.stdout or "").rstrip() if result.returncode == 0 else (result.stderr or "").rstrip())
        return result.returncode
    if not files.manifest.is_file():
        out(f"Campaign {args.campaign_id}: no manifest yet in {files.root} (scheduler starting?)")
        for line in status_lines(files.root, args.campaign_id)[1:]:
            out(line)
        return 0
    python = python or sys.executable
    result = run([python, "-m", "evodevo.campaign", "status", "--campaign", args.campaign_id,
                  "--output-root", str(args.output_root)], cwd=str(REPO_ROOT), capture_output=True, text=True,
                 timeout=300)
    text = (result.stdout or "") + (result.stderr if result.returncode else "")
    for line in text.rstrip().splitlines():
        out(line)
    for line in status_lines(files.root, args.campaign_id):
        out(line)
    return 0


def _zone_or_utc(config):
    try:
        return localcfg.zone(config)
    except localcfg.LocalConfigError:
        return dt.timezone.utc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    defaults = sub.add_parser("defaults")
    defaults.add_argument("--profile", choices=PROFILES, required=True)
    defaults.add_argument("--local-config", help="its workers: setting (wsl only)")
    checklist = sub.add_parser("checklist")
    checklist.add_argument("--profile", choices=PROFILES, required=True)
    checklist.add_argument("--campaign-id", required=True)
    checklist.add_argument("--config", required=True)
    checklist.add_argument("--local-config", required=True)
    checklist.add_argument("--workers", type=int, required=True)
    checklist.add_argument("--cpu-profile", required=True)
    checklist.add_argument("--output-root", default="results/campaign")
    checklist.add_argument("--mirror-dir")
    checklist.add_argument("--resume", action="store_true")
    checklist.add_argument("--rehearsal", action="store_true",
                           help="I7 rehearsal: a REHEARSAL-labelled A3 config (passed on to the config check)")
    checklist.add_argument("--python", default=sys.executable)
    launch = sub.add_parser("launch-windows", help="F2: start scheduler and watchdog detached (windows profile)")
    launch.add_argument("--campaign-id", required=True)
    launch.add_argument("--config", required=True)
    launch.add_argument("--local-config", required=True)
    launch.add_argument("--workers", type=int)
    launch.add_argument("--output-root", default="results/campaign")
    launch.add_argument("--mirror-dir")
    launch.add_argument("--grace-s", type=int, default=120)
    launch.add_argument("--resume", action="store_true")
    launch.add_argument("--rehearsal", action="store_true")
    launch.add_argument("--start-timeout-s", type=float, default=120.0)
    launch.add_argument("--python", default=sys.executable)
    status = sub.add_parser("status", help="F2: one status view (dashboard, heartbeat, processes, last events)")
    status.add_argument("--campaign-id", required=True)
    status.add_argument("--output-root", default="results/campaign")
    status.add_argument("--json", action="store_true", help="OPS: one JSON object (format evodevo-status-v1)")
    status.add_argument("--python", default=sys.executable)
    args = parser.parse_args(argv)
    if args.command == "defaults":
        print(default_workers(args.profile, args.local_config))
        return 0
    if args.command == "launch-windows":
        if args.workers is None:
            args.workers = default_workers(WINDOWS_PROFILE)
        return launch_windows(args, python=args.python, start_timeout_s=args.start_timeout_s)
    if args.command == "status":
        return show_status(args, python=args.python)
    return run_checklist(args, python=args.python)


if __name__ == "__main__":
    sys.exit(main())
