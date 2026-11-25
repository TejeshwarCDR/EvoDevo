"""Helpers for scripts/campaign/run_a3_campaign.sh (Amendment 3, I5).

    python -m evodevo.campaign.a3_launch defaults --profile lab|wsl|linux|macos
    python -m evodevo.campaign.a3_launch checklist --profile P --campaign-id ID --config YAML
        --local-config FILE --workers N --cpu-profile CP [--output-root DIR] [--mirror-dir DIR] [--resume]

``checklist`` is the launcher's ``--dry-run``: it starts nothing and writes
nothing (it does send one ntfy test message), prints one line per check and
ends with ``LAUNCH CHECKS: PASS`` or ``LAUNCH CHECKS: FAIL`` (exit 0 / 1).

Profiles: ``lab`` is the production machine (18 workers, the thermal-validated
pinning and the root-held power caps of run_production_campaign.sh); ``wsl`` and
``linux`` run unpinned by default; ``macos`` runs unpinned under caffeinate.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

from . import localcfg, machine

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILES = ("lab", "wsl", "linux", "macos")
LAB_WORKERS = 18
BRANCH = "amend3"
# Machine-specific builds recorded in docs/campaign_prep/a3/ENV_MAC.md (R10
# allows them on the Mac); every other difference from the recorded versions fails.
RECORDED_MACOS_BUILDS = {"torch": "2.14.0"}


def default_workers(profile: str) -> int:
    if profile == "lab":
        return LAB_WORKERS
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


def check_config(args, python):
    command = [python, "-m", "evodevo.campaign", "--check-only", "--config", args.config,
               "--output-root", args.output_root, "--workers", str(args.workers),
               "--cpu-profile", args.cpu_profile, "--mode", "real", "--local-config", args.local_config]
    command += ["--resume", args.campaign_id] if args.resume else ["--campaign-id", args.campaign_id]
    command += ["--mirror-dir", args.mirror_dir] if args.mirror_dir else ["--no-mirror"]
    if getattr(args, "rehearsal", False):
        command.append("--rehearsal")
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
        compatible = arch in {"x86_64", "amd64"} and system == "Linux"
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
    return status, f"disk free: {free:.1f} GB at {os.path.abspath(output_root)} (alert threshold {limit:g} GB)"


def other_evodevo_processes(ps_output=None, own=None):
    if ps_output is None:
        try:
            ps_output = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True,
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
            lambda: check_tools(args.profile, args.campaign_id),
            lambda: check_schedule(args.config, _zone_or_utc(config), rehearsal=getattr(args, "rehearsal", False)),
        ]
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
    args = parser.parse_args(argv)
    if args.command == "defaults":
        print(default_workers(args.profile))
        return 0
    return run_checklist(args, python=args.python)


if __name__ == "__main__":
    sys.exit(main())
