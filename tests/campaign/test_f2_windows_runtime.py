"""F2: the Windows profile of the A3 launcher, the watchdog and the event stream on Windows
(platform layer mocked), and the import closure without POSIX-only modules."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from evodevo.campaign import a3_launch
from evodevo.platform import base, paths as platform_paths, process, winapi

REPO = Path(__file__).resolve().parents[2]
PS1 = REPO / "scripts" / "win" / "evodevo.ps1"


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(base, "is_windows", lambda: True)
    monkeypatch.setattr(winapi, "_kernel32", lambda: pytest.fail("a test reached the real kernel32"))
    return monkeypatch


def _launch_args(tmp_path, **overrides):
    config = tmp_path / "plan.yaml"
    config.write_text("profile: campaign\n")
    local = tmp_path / "campaign.local.yaml"
    local.write_text("machine_id: msi\n")
    values = dict(campaign_id="c-win", config=str(config), local_config=str(local), workers=4,
                  output_root=str(tmp_path / "campaigns"), mirror_dir=None, grace_s=120, resume=False,
                  rehearsal=False, profile="windows", cpu_profile="unpinned")
    values.update(overrides)
    return types.SimpleNamespace(**values)


@pytest.fixture
def launch_env(tmp_path, monkeypatch):
    """launch_windows with every side effect captured: no process starts, no repo file is written."""
    monkeypatch.setattr(platform_paths, "REPO_ROOT", tmp_path / "repo")
    monkeypatch.setattr(a3_launch, "check_line_endings", lambda config: ("PASS", "line endings: ok"))
    calls = {"run": [], "start": []}

    def run(command, **kwargs):
        calls["run"].append((command, kwargs))
        return types.SimpleNamespace(returncode=0, stdout="launch checks passed", stderr="")

    def start(argv, *, cwd, env, log_path, priority):
        calls["start"].append({"argv": argv, "env": env, "log": Path(log_path), "priority": priority})
        if "evodevo.campaign" in argv and "evodevo.campaign.watchdog" not in argv:
            root = Path(argv[argv.index("--output-root") + 1]) / "c-win"
            (root / "scheduler.pgid").write_text(f"{process.process_group_id()}\n")  # a live scheduler
        return 1000 + len(calls["start"])
    calls["runner"], calls["starter"] = run, start
    return calls


def test_windows_profile_defaults_and_exact_versions():
    assert "windows" in a3_launch.PROFILES
    assert a3_launch.default_workers("windows") == max(1, a3_launch.machine.physical_cores() - 2)
    recorded = {"python": "3.10.20", "torch": "2.14.0+cpu"}
    assert a3_launch.check_versions("windows", installed=dict(recorded), recorded=recorded)[0] == "PASS"
    status, text = a3_launch.check_versions("windows", installed={**recorded, "torch": "2.14.0"}, recorded=recorded)
    assert status == "FAIL" and "torch" in text


def test_windows_checklist_adds_line_endings_and_replaces_the_tmux_check(monkeypatch, tmp_path):
    for name in ("check_git", "check_config", "check_versions", "check_notifier", "check_timezone", "check_disk",
                 "check_processes", "check_schedule", "check_throughput", "check_cpu_headroom"):
        monkeypatch.setattr(a3_launch, name, lambda *a, _n=name, **k: ("PASS", _n))
    monkeypatch.setattr(a3_launch, "check_tools", lambda *a: pytest.fail("tmux check on Windows"))
    monkeypatch.setattr(a3_launch, "check_line_endings", lambda config: ("PASS", "line endings"))
    monkeypatch.setattr(a3_launch, "check_windows_runtime", lambda args: ("PASS", "windows runtime"))
    args = _launch_args(tmp_path)
    local = Path(args.local_config)
    local.write_text("machine_id: msi\nntfy: {server: 'http://127.0.0.1:1', topic: t}\n")
    lines = []
    assert a3_launch.run_checklist(args, out=lines.append) == 0
    texts = [line.split("] ", 1)[1] for line in lines[1:-1]]
    assert texts[:2] == ["check_git", "line endings"] and "windows runtime" in texts
    assert texts[-2:] == ["check_throughput", "check_cpu_headroom"]  # F10: the headroom only on Windows
    assert lines[0].startswith("A3 LAUNCH CHECKLIST: campaign c-win, profile windows")
    assert lines[-1] == "LAUNCH CHECKS: PASS"


def test_linux_and_macos_checklists_have_no_windows_checks(monkeypatch, tmp_path):
    seen = []
    for name in ("check_git", "check_config", "check_versions", "check_notifier", "check_timezone", "check_disk",
                 "check_processes", "check_schedule", "check_tools", "check_throughput"):
        monkeypatch.setattr(a3_launch, name, lambda *a, _n=name, **k: seen.append(_n) or ("PASS", _n))
    monkeypatch.setattr(a3_launch, "check_line_endings", lambda *a: pytest.fail("line-ending check on POSIX"))
    for profile in ("linux", "macos"):
        seen.clear()
        assert a3_launch.run_checklist(_launch_args(tmp_path, profile=profile), out=lambda line: None) == 0
        assert seen == ["check_git", "check_config", "check_versions", "check_notifier", "check_timezone",
                        "check_disk", "check_processes", "check_tools", "check_schedule",
                        "check_throughput"]  # OPS: the throughput sources on every profile


def test_windows_runtime_check(tmp_path, monkeypatch):
    args = _launch_args(tmp_path)
    status, text = a3_launch.check_windows_runtime(args, psutil_present=True)
    assert status == "PASS" and "results/a3/logs/c-win" in text
    status, text = a3_launch.check_windows_runtime(_launch_args(tmp_path, mirror_dir="D:/m", cpu_profile="standard"),
                                                   psutil_present=False)
    assert status == "FAIL" and "rsync" in text and "psutil==7.2.2" in text and "unpinned" in text
    camp = Path(args.output_root) / "c-win"
    camp.mkdir(parents=True)
    (camp / "scheduler.pgid").write_text(f"{os.getpgrp() if hasattr(os, 'getpgrp') else os.getpid()}\n")
    status, text = a3_launch.check_windows_runtime(args, psutil_present=True)
    assert status == "FAIL" and "already has a running scheduler" in text


@pytest.mark.parametrize("windows", [True, False])
def test_scheduler_pid_from_previous_boot_is_stale_only_on_windows(tmp_path, monkeypatch, windows):
    campaign = tmp_path / "c-win"
    campaign.mkdir()
    recorded = campaign / "scheduler.pgid"
    recorded.write_text("7748\n")
    os.utime(recorded, (100, 100))
    monkeypatch.setattr(base, "is_windows", lambda: windows)
    monkeypatch.setattr(a3_launch.platform_system, "boot_time", lambda: 200)
    monkeypatch.setattr(process, "group_alive", lambda pid: pid == 7748)
    assert a3_launch.live_scheduler(str(tmp_path), "c-win") == (None if windows else 7748)
    assert recorded.read_text() == "7748\n"


@pytest.mark.parametrize("command,expected", [
    ("MSI.CentralServer.exe", None),
    ("python -m evodevo.campaign --campaign-id another-campaign", None),
    ("python -m evodevo.campaign --campaign-id c-win", 4242),
])
def test_windows_live_scheduler_checks_recorded_campaign_identity(tmp_path, monkeypatch, command, expected):
    from evodevo.campaign import ctl
    campaign = tmp_path / "c-win"
    campaign.mkdir()
    (campaign / "scheduler.pgid").write_text("4242\n")
    (campaign / "manifest.json").write_text(json.dumps({"campaign_id": "c-win"}))
    (campaign / "launch_context.json").write_text(json.dumps({"scheduler_pid": 4242}))
    monkeypatch.setattr(base, "is_windows", lambda: True)
    monkeypatch.setattr(a3_launch.platform_system, "boot_time", lambda: 1)
    monkeypatch.setattr(ctl, "running", lambda pid: pid == 4242)
    monkeypatch.setattr(a3_launch.platform_system, "list_process_table", lambda: [
        {"pid": 4242, "ppid": 1, "pgid": None, "command": command},
    ])
    assert a3_launch.live_scheduler(str(tmp_path), "c-win") == expected
    assert (campaign / "scheduler.pgid").read_text() == "4242\n"


def test_line_ending_check_on_this_repository(tmp_path):
    lf = tmp_path / "lf.yaml"
    lf.write_bytes(b"a: 1\n")
    status, text = a3_launch.check_line_endings(str(lf))
    assert status == "PASS", text  # the checkout itself has no CRLF in any tracked text file
    crlf = tmp_path / "crlf.yaml"
    crlf.write_bytes(b"a: 1\r\n")
    assert a3_launch.check_line_endings(str(crlf))[0] == "FAIL"


def test_launch_starts_scheduler_then_watchdog_detached_with_the_windows_profile(tmp_path, launch_env):
    args = _launch_args(tmp_path, resume=True, rehearsal=True)
    lines = []
    code = a3_launch.launch_windows(args, python="py.exe", start=launch_env["starter"], run=launch_env["runner"],
                                    out=lines.append, sleep=lambda s: None)
    assert code == 0, lines
    (check_command, check_kwargs), = launch_env["run"]
    scheduler, watchdog = launch_env["start"]
    assert check_command == scheduler["argv"] + ["--check-only"]
    argv = scheduler["argv"]
    for flag, value in (("--cpu-profile", "unpinned"), ("--worker-priority", "low"), ("--resume", "c-win"),
                        ("--workers", "4"), ("--mode", "real")):
        assert argv[argv.index(flag) + 1] == value
    assert "--no-mirror" in argv and "--rehearsal" in argv and "--campaign-id" not in argv
    assert watchdog["argv"][1:3] == ["-m", "evodevo.campaign.watchdog"]
    assert scheduler["priority"] == watchdog["priority"] == "low"
    env = scheduler["env"]
    assert env["OMP_NUM_THREADS"] == env["MKL_NUM_THREADS"] == env["OPENBLAS_NUM_THREADS"] == "1"
    assert env["MKL_DYNAMIC"] == "FALSE" and env["PYTHONUTF8"] == "1"
    assert env["EVODEVO_NOTIFY_CONFIG"] == args.local_config and check_kwargs["env"] == env
    logs = tmp_path / "repo" / "results" / "a3" / "logs" / "c-win"
    assert scheduler["log"] == logs / "scheduler.log" and watchdog["log"] == logs / "watchdog.log"
    record = json.loads((logs / "launch.json").read_text())
    assert record["scheduler"]["pid"] == 1001 and record["watchdog"]["pid"] == 1002
    assert any("scheduler pid 1001, watchdog pid 1002." in line for line in lines)


def test_a_resume_keeps_the_watchdog_that_is_still_running(tmp_path, launch_env, monkeypatch):
    logs = tmp_path / "repo" / "results" / "a3" / "logs" / "c-win"
    logs.mkdir(parents=True)
    camp = (Path(_launch_args(tmp_path).output_root) / "c-win").resolve()
    (logs / "launch.json").write_text(json.dumps({"watchdog": {"pid": 777}}))
    monkeypatch.setattr(process, "pid_alive", lambda pid: True)
    monkeypatch.setattr("evodevo.platform.system.list_processes",
                        lambda: [(777, f"python -m evodevo.campaign.watchdog --campaign-dir {camp}")])
    lines = []
    assert a3_launch.launch_windows(_launch_args(tmp_path, resume=True), python="py", start=launch_env["starter"],
                                    run=launch_env["runner"], out=lines.append, sleep=lambda s: None) == 0
    assert len(launch_env["start"]) == 1  # the scheduler only
    assert json.loads((logs / "launch.json").read_text())["watchdog"] == {
        "pid": 777, "argv": launch_env["start"][0]["argv"][:1] + ["-m", "evodevo.campaign.watchdog", "--campaign-dir",
                                                                  str(camp), "--local-config",
                                                                  _launch_args(tmp_path).local_config],
        "log": str(logs / "watchdog.log"), "kept": True}
    assert "kept from the earlier launch" in lines[0]
    # a recycled pid running something else is not mistaken for the watchdog
    assert a3_launch.running_watchdog("c-win", camp, listing=[(777, "notepad.exe")]) is None


@pytest.mark.parametrize("case", ["mirror", "crlf", "running", "check_only", "missing_config", "bad_id"])
def test_launch_refusals_start_nothing(tmp_path, launch_env, monkeypatch, case):
    args = _launch_args(tmp_path)
    if case == "mirror":
        args.mirror_dir = "E:/mirror"
    elif case == "crlf":
        monkeypatch.setattr(a3_launch, "check_line_endings", lambda config: ("FAIL", "line endings: CRLF"))
    elif case == "running":
        monkeypatch.setattr(a3_launch, "live_scheduler", lambda root, cid: 4242)
    elif case == "check_only":
        launch_env["runner"] = lambda command, **k: types.SimpleNamespace(returncode=2, stdout="",
                                                                          stderr="usage: x\n  [--a]\nprog: error: refusing a dirty tree\n")
    elif case == "missing_config":
        args.config = str(tmp_path / "nope.yaml")
    else:
        args.campaign_id = "../x"
    lines = []
    assert a3_launch.launch_windows(args, python="py", start=launch_env["starter"], run=launch_env["runner"],
                                    out=lines.append, sleep=lambda s: None) == 1
    assert launch_env["start"] == [] and lines[-1] == "Launch refused; nothing was started."
    if case == "check_only":
        assert "config check refused: prog: error: refusing a dirty tree" in lines[0]


def test_launch_reports_a_scheduler_that_dies_or_never_acknowledges(tmp_path, launch_env, monkeypatch):
    starts = []
    monkeypatch.setattr(process, "pid_alive", lambda pid: False)
    lines = []
    code = a3_launch.launch_windows(_launch_args(tmp_path), python="py", run=launch_env["runner"],
                                    start=lambda argv, **k: starts.append(argv) or 55, out=lines.append,
                                    sleep=lambda s: None)
    assert code == 1 and len(starts) == 1 and "exited before acknowledging" in lines[-1]
    monkeypatch.setattr(process, "pid_alive", lambda pid: True)
    killed = []
    monkeypatch.setattr(process, "terminate_tree", lambda **k: killed.append(k) or True)
    clock = iter(range(0, 1000, 50))
    code = a3_launch.launch_windows(_launch_args(tmp_path), python="py", run=launch_env["runner"],
                                    start=lambda argv, **k: 56, out=lines.append, sleep=lambda s: None,
                                    start_timeout_s=120, monotonic=lambda: next(clock))
    assert code == 1 and killed == [{"pid": 56, "job": "Local\\evodevo-campaign-c-win"}]
    assert "did not acknowledge" in lines[-1]


def test_status_lines_show_heartbeat_processes_and_last_events(tmp_path, monkeypatch):
    camp = tmp_path / "c1"
    camp.mkdir()
    (camp / "heartbeat.json").write_text(json.dumps({"ts": 100.0, "state": "running", "machine_id": "msi",
                                                     "pid": 7, "inflight": 3}))
    rows = [{"ts": 50.0 + i, "priority": "low", "title": f"[msi] c1: event {i}"} for i in range(7)]
    (camp / "events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + '{"delivery": "x"}\n')
    monkeypatch.setattr(process, "pid_alive", lambda pid: pid == 7)
    launch = {"scheduler": {"pid": 7, "log": "s.log"}, "watchdog": {"pid": 8, "log": "w.log"}}
    lines = a3_launch.status_lines(camp, "c1", now=130.0, launch=launch)
    assert lines[0] == "Heartbeat: 30 s ago (running, machine msi, pid 7, in flight 3)"
    assert lines[1] == "Scheduler: pid 7 running; log s.log" and lines[2] == "Watchdog: pid 8 not running; log w.log"
    assert [line.split()[-1] for line in lines[3:]] == ["2", "3", "4", "5", "6"]


def test_windows_process_listing_feeds_the_other_processes_check(windows):
    windows.setattr("evodevo.platform.system.list_processes",
                    lambda: [(11, "python -m evodevo.campaign --config x"), (12, "explorer.exe")])
    assert a3_launch.other_evodevo_processes(own=set()) == ["11 python -m evodevo.campaign --config x"]


def test_watchdog_liveness_on_windows_uses_the_scheduler_pid(windows, tmp_path):
    from evodevo.campaign.watchdog import Watchdog
    camp = tmp_path / "camp"
    camp.mkdir()
    (camp / "scheduler.pgid").write_text("4242\n")
    (camp / "heartbeat.json").write_text(json.dumps({"state": "running", "pgid": 4242, "pid": 4242}))
    alive = {4242: True}
    windows.setattr(winapi, "pid_alive", lambda pid: alive.get(pid, False))
    windows.setattr(os, "killpg", lambda *a: pytest.fail("killpg on Windows"), raising=False)
    windows.setattr(os, "kill", lambda *a: pytest.fail("os.kill on Windows"))
    dog = Watchdog(camp, {"machine_id": "msi"}, state_path=tmp_path / "s.json", clock=lambda: 0.0)
    assert dog.scheduler_alive() is True
    alive[4242] = False
    assert dog.scheduler_alive() is False


def test_heartbeat_pgid_is_the_scheduler_pid_on_windows(windows, tmp_path):
    from evodevo.campaign import localcfg
    from evodevo.campaign.events import CampaignEvents
    events = CampaignEvents(tmp_path, "c1", localcfg.normalize({"machine_id": "msi"}), plan={"amendment3": {}})
    try:
        events._heartbeat()
        beat = json.loads((tmp_path / "heartbeat.json").read_text())
        assert beat["pgid"] == beat["pid"] == os.getpid()
    finally:
        if hasattr(events, "close"):
            events.close()


_BLOCKED = """
import importlib, os, signal, sys
for name in ("fcntl", "resource", "pwd", "grp", "termios"):
    sys.modules[name] = None
for attr in ("getpgrp", "getpgid", "killpg", "setsid", "sched_getaffinity", "sched_setaffinity", "nice",
             "getpriority", "setpriority"):
    if hasattr(os, attr):
        delattr(os, attr)
for attr in ("setitimer", "pthread_sigmask", "SIGALRM", "ITIMER_REAL"):
    if hasattr(signal, attr):
        delattr(signal, attr)
failed = []
for module in sys.argv[1:]:
    try:
        importlib.import_module(module)
    except Exception as exc:
        failed.append(f"{module}: {type(exc).__name__}: {exc}")
print("\\n".join(failed))
sys.exit(1 if failed else 0)
"""


def test_the_runtime_imports_without_posix_only_modules():
    """What Windows lacks (fcntl, resource, process groups, setitimer) is not needed to import the runtime."""
    modules = ["evodevo.platform", "evodevo.platform.__main__", "evodevo.campaign.scheduler",
               "evodevo.campaign.watchdog", "evodevo.campaign.events", "evodevo.campaign.alerts",
               "evodevo.campaign.mirror", "evodevo.campaign.a3_launch", "evodevo.campaign.dashboard",
               "evodevo.parallel.worker_pool", "evodevo.parallel.evaluator_entry", "evodevo.extension.a3_derive",
               "evodevo.extension.amend3", "evodevo.campaign.amend3"]
    result = subprocess.run([sys.executable, "-c", _BLOCKED, *modules], cwd=REPO, capture_output=True, text=True,
                            timeout=300, env=dict(os.environ, PYTHONPATH=str(REPO)))
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_powershell_launcher_is_ascii_with_lf_endings():
    data = PS1.read_bytes()
    assert data.isascii() and b"\r\n" not in data  # PowerShell 5.1 reads BOM-less files as ANSI


@pytest.mark.skipif(shutil.which("pwsh") is None and shutil.which("powershell") is None,
                    reason="no PowerShell on this machine")
def test_the_powershell_launcher_parses_and_refuses_bad_input(tmp_path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    parse = subprocess.run([shell, "-NoProfile", "-Command",
                            "$t=$null;$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
                            f"'{PS1}',[ref]$t,[ref]$e); $e.Count"], capture_output=True, text=True, timeout=120)
    assert parse.stdout.strip() == "0", parse.stdout + parse.stderr
    run = lambda *a: subprocess.run([shell, "-NoProfile", "-File", str(PS1), *a], cwd=tmp_path,  # noqa: E731
                                    capture_output=True, text=True, timeout=120,
                                    env=dict(os.environ, EVODEVO_CAMPAIGN_PYTHON=sys.executable))
    assert run("help").returncode == 0
    bad = run("frobnicate")
    assert bad.returncode == 2 and "unknown command" in bad.stderr
    assert "-CampaignId is required" in run("launch").stderr
    missing = run("launch", "-CampaignId", "c1", "-Config", "nope.yaml", "-LocalConfig", "x")
    assert missing.returncode == 2 and "-Config nope.yaml does not exist" in missing.stderr
    ctl = run("ctl", "stop", "--campaign-id", "c1", "--output-root", str(tmp_path))
    # F3: the control CLI exists now; the launcher passes the arguments through to it unchanged
    assert ctl.returncode == 2 and "refused: no campaign c1" in ctl.stderr
    status = run("status", "-CampaignId", "no-such-campaign", "-Watch", "0")
    assert status.returncode == 0 and "no manifest yet" in status.stdout


def test_windows_setup_document_states_the_build_and_the_clone():
    text = (REPO / "docs" / "campaign_prep" / "a3" / "WINDOWS_SETUP.md").read_text(encoding="utf-8")
    for needle in ("f63c649c688adda1accad5f86731aad96606388a", "CMAKE_POLICY_VERSION_MINIMUM=3.5",
                   "Visual Studio 2022 Build Tools", "3.10.20", "not a git submodule", "scripts\\win\\evodevo.ps1"):
        assert needle in text, needle
