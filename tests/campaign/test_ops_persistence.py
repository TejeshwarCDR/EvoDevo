"""OPS: auto-resume from the user's crontab, a lab resume without root, the WSL profile, heat_fallback, and
the Linux launcher's watchdog. The crontab, sudo and the scheduler are fakes; tmux runs on a private socket."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from evodevo.campaign import a3_launch, cron, ctl, intent, launch_checks, localcfg
from tests.campaign import test_f4_governor as f4
from tests.campaign.ntfy_sink import NtfySink
from tests.campaign.test_f3_control import _campaign, _ctl, notify_config  # noqa: F401 (fixture)

REPO = Path(__file__).resolve().parents[2]
SCRIPT = "scripts/campaign/run_a3_campaign.sh"
OTHERS = "MAILTO=me@example.org\n# my own jobs\n5 4 * * * /usr/bin/backup --to '/mnt/x' >/dev/null\n"


class Crontab:
    """`crontab -l`, `crontab -` and pgrep."""

    def __init__(self, text=None, error=None, cron_running=True):
        self.text, self.error, self.cron_running, self.writes = text, error, cron_running, 0

    def __call__(self, argv, input=None, **_kw):
        def result(code, out="", err=""):
            return SimpleNamespace(returncode=code, stdout=out, stderr=err)
        if argv[0] == "pgrep":
            return result(0 if self.cron_running and argv[-1] == "cron" else 1)
        if argv == ["crontab", "-l"]:
            if self.error:
                return result(1, err=self.error)
            return result(1, err="no crontab for ubuntu\n") if self.text is None else result(0, self.text)
        assert argv == ["crontab", "-"]
        self.text, self.writes = input, self.writes + 1
        return result(0)


def install(table, tmp_path, **options):
    lines = []
    code = cron.install(repo="/srv/Evo Devo", python="/srv/venv/bin/python", output_root="/srv/results/100%",
                        log=tmp_path / "logs/_machine/autoresume.log", out=lines.append, run=table, **options)
    return code, "\n".join(lines)


# --- the crontab -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("existing", [None, "", OTHERS, OTHERS.rstrip("\n")])
def test_installing_is_idempotent_and_keeps_every_other_line(tmp_path, existing):
    table = Crontab(existing)
    code, text = install(table, tmp_path)
    assert code == 0 and "at boot and every 30 min" in text and (tmp_path / "logs/_machine").is_dir()
    entries = [line for line in table.text.splitlines() if "ctl autoresume" in line]
    command = ("cd '/srv/Evo Devo' && PATH=/usr/local/bin:/usr/bin:/bin /srv/venv/bin/python -m evodevo.campaign.ctl "
               f"autoresume --cron --output-root /srv/results/100\\% >> {tmp_path}/logs/_machine/autoresume.log 2>&1")
    assert entries == [f"@reboot sleep 120 && {command}", f"*/30 * * * * {command}"]
    if existing:
        assert table.text.startswith(OTHERS)
    once = table.text
    code, text = install(table, tmp_path)
    assert code == 0 and "already installed" in text and table.text == once and table.writes == 1
    code, _text = install(table, tmp_path, local_config="/srv/other.yaml")  # a change replaces the block
    assert table.text.count(cron.BEGIN) == 1 and "--local-config /srv/other.yaml" in table.text
    code, text = install(table, tmp_path, uninstall=True)
    assert code == 0 and (table.text or "").rstrip("\n") == (existing or "").rstrip("\n")
    writes = table.writes
    assert "not installed" in install(table, tmp_path, uninstall=True)[1] and table.writes == writes


def test_an_unreadable_or_damaged_crontab_is_never_written(tmp_path):
    for table in (Crontab(error="crontab: cannot open: Permission denied"),
                  Crontab(OTHERS + cron.BEGIN + "\n*/30 * * * * x\n" + OTHERS)):
        before = table.text
        for uninstall in (False, True):
            with pytest.raises(cron.CronError):
                install(table, tmp_path, uninstall=uninstall)
        assert table.text == before and table.writes == 0


def test_no_secret_enters_the_crontab_and_a_missing_daemon_is_said(tmp_path, monkeypatch):
    monkeypatch.setenv("EVODEVO_NTFY_TOKEN", "tk_secret")
    table = Crontab(cron_running=False)
    _code, text = install(table, tmp_path)
    assert "tk_secret" not in table.text + text and "put the token into campaign.local.yaml" in text
    assert "no cron daemon is running" in text and "systemd=true" in text


def test_the_command_line_refuses_other_systems(tmp_path, capsys):
    table = Crontab()
    args = SimpleNamespace(output_root=str(tmp_path), local_config=None, uninstall=False)
    for kind in ("windows", "macos"):
        assert ctl.install_autoresume(args, run=table, kind=kind) == 2
    assert table.writes == 0 and "install.ps1" in capsys.readouterr().err


def test_ctl_installs_into_the_crontab(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ctl.platform_base, "kind", lambda: "wsl")
    monkeypatch.setattr(ctl.platform_paths, "log_dir", lambda name, *a: tmp_path / name)
    if os.geteuid() == 0:
        pytest.skip("refused for root by design")
    table = Crontab(OTHERS)
    assert ctl.main(["install-autoresume", "--output-root", str(tmp_path / "out")], run=table) == 0
    assert f"cd {REPO} &&" in table.text and f">> {tmp_path}/_machine/autoresume.log" in table.text
    assert ctl.main(["install-autoresume", "--uninstall"], run=table) == 0 and table.text == OTHERS
    capsys.readouterr()


def test_a_cron_run_dates_its_log_and_retries_undelivered_messages(tmp_path, notify_config, capsys):  # noqa: F811
    from evodevo.campaign import ntfy
    root = _campaign(tmp_path)
    intent.update(root, intent=intent.STOPPED_BY_OWNER, by="x", command="stop")
    box = ntfy.Courier(("http://127.0.0.1:9/t", None), root, clock=lambda: time.time() - 600)
    box.enqueue({"title": "[msi] c1: relaunch FAILED", "body": "b", "priority": "high"})
    code, lines, sent = _ctl(tmp_path, "autoresume", "--cron", start=lambda *a, **k: pytest.fail("the owner stopped it"))
    assert code == 0 and lines[0].startswith("c1: nothing (STOPPED_BY_OWNER")
    assert [s["title"] for s in sent] == ["[msi] c1: relaunch FAILED"] and box.outbox()["pending"] == []
    assert capsys.readouterr().out.startswith("--- 20") and "outbox: [msi] c1: relaunch FAILED: delivered" in lines


# --- the lab without root ------------------------------------------------------------------------------------

LAB = {"campaign_id": "c1", "scheduler_argv": ["--x"], "profile": "lab", "config": "a.yaml", "local_config": "l.yaml",
       "output_root": "results/campaign", "workers": 18, "cpu_profile": "thermal-validated", "repo_root": str(REPO)}


@pytest.mark.parametrize("root_ok, starts", [(True, True), (False, True), (False, False)])
def test_a_lab_resume_without_root_runs_uncapped_and_names_the_sudo_command(tmp_path, notify_config, monkeypatch,  # noqa: F811
                                                                            root_ok, starts):
    root = _campaign(tmp_path, launch={**LAB, "local_config": str(notify_config)})
    intent.update(root, intent=intent.CRASHED, by="watchdog", command="scheduler gone")
    started = []
    monkeypatch.setattr(ctl, "scheduler_pid", lambda campaign: 4321 if started and starts else None)
    monkeypatch.setattr(ctl, "end_dead_group", lambda *a, **k: None)
    monkeypatch.setattr(ctl, "tmux_cleanup", lambda *a, **k: None)

    def run(argv, **_kw):
        assert argv[:3] == ["sudo", "-n", "bash"] and argv[-1] == "--help"
        return SimpleNamespace(returncode=0 if root_ok else 1, stdout="", stderr="")
    code, lines, sent = _ctl(tmp_path, "autoresume", run=run, start=lambda argv, **kw: started.append(argv) or 1)
    assert code == (0 if starts else 1) and len(started) == 1 and len(sent) == 1
    if root_ok:
        assert started[0][:3] == ["sudo", "-n", "bash"] and "--without-power-caps" not in started[0]
        assert sent[0]["priority"] == "default" and "POWER CAPS" not in sent[0]["title"]
        return
    assert started[0][0] == "bash" and started[0][-1] == "--without-power-caps" and "sudo" not in started[0]
    assert sent[0]["priority"] == "high"
    if starts:
        assert "relaunched WITHOUT POWER CAPS" in sent[0]["title"]
        assert (f"sudo {REPO}/scripts/campaign/with_cpu_power_cap.sh --turbo --p-max-mhz 4200 --p-cpus 0-15 --pl1-w 125 "
                "--pl2-w 160 -- tail --pid=4321 -f /dev/null") in sent[0]["body"]
    else:
        assert f"cd {REPO} && sudo bash {REPO}/{SCRIPT} --profile lab --campaign-id c1" in sent[0]["body"]
        assert "--resume" in sent[0]["body"] and "--without-power-caps" not in sent[0]["body"]


def test_the_caps_the_alert_names_are_the_launchers():
    text = (REPO / SCRIPT).read_text()
    assert "--turbo --p-max-mhz 4200 --p-cpus 0-15 --pl1-w 125 --pl2-w 160" in text
    assert " ".join(ctl.POWER_CAPS) == "--turbo --p-max-mhz 4200 --p-cpus 0-15 --pl1-w 125 --pl2-w 160"


def test_the_named_command_holds_the_caps_until_the_scheduler_exits(tmp_path):
    bash = subprocess.run(["bash", "-c", 'test -n "${BASHPID:-}"'], capture_output=True)
    tail = subprocess.run(["tail", "--version"], capture_output=True, text=True)
    if bash.returncode or "GNU coreutils" not in tail.stdout:
        pytest.skip("Power supervisor requires BASHPID and GNU tail --pid")
    power = tmp_path / "power"
    values = {"sys/devices/system/cpu/intel_pstate/no_turbo": "0",
              "sys/class/powercap/intel-rapl:0/constraint_0_power_limit_uw": "253000000",
              "sys/class/powercap/intel-rapl:0/constraint_1_power_limit_uw": "253000000",
              **{f"sys/devices/system/cpu/cpufreq/policy{n}/scaling_max_freq": "5600000" for n in range(16)}}
    for name, value in values.items():
        (power / name).parent.mkdir(parents=True, exist_ok=True)
        (power / name).write_text(value)
    scheduler = subprocess.Popen(["sleep", "300"])
    argv = ctl.caps_command({"repo_root": str(REPO)}, scheduler.pid).split()[1:]
    argv.insert(1, "--run-as-root")  # i.e. no change of user: the test is not root
    holder = subprocess.Popen(argv, stdout=subprocess.DEVNULL, env={
        **os.environ, "EVODEVO_POWER_CONTROL_TEST_ROOT": str(power), "EVODEVO_ALLOW_UNPRIVILEGED_POWER_TEST": "1"})
    pl1 = power / "sys/class/powercap/intel-rapl:0/constraint_0_power_limit_uw"
    try:
        deadline = time.monotonic() + 20
        while pl1.read_text() != "125000000" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pl1.read_text() == "125000000" and holder.poll() is None
    finally:
        scheduler.kill()
        scheduler.wait()
    holder.wait(timeout=30)
    assert {name: (power / name).read_text() for name in values} == values  # restored


def test_an_uncapped_resume_needs_a_working_heat_governor(tmp_path, monkeypatch):
    local = tmp_path / "local.yaml"
    local.write_text("machine_id: lab\ngovernor: {enabled: true}\n")
    hot = {"available": True, "temperature_c": 50.0, "source": "x"}
    assert launch_checks.uncapped_refusals(str(local), read_heat=lambda: hot) == []
    assert "temperature is needed" in launch_checks.uncapped_refusals(str(local), read_heat=lambda: {
        "available": False, "reason": "none"})[0]
    local.write_text("machine_id: lab\ngovernor: {enabled: false}\n")
    assert "must be on" in launch_checks.uncapped_refusals(str(local), read_heat=lambda: hot)[0]
    # by default the power contract still fails closed; the option records what it waived
    monkeypatch.setattr(launch_checks, "power_refusals", lambda: (["RAPL PL1 must be 125 W"], {"pl1_uw": 253}))
    monkeypatch.setattr(launch_checks, "notifier_status", lambda *a, **k: {})
    monkeypatch.setattr(launch_checks, "notifier_refusals", lambda *a: [])
    monkeypatch.setattr(launch_checks, "mirror_check", lambda args: ([], {}))
    monkeypatch.setattr(launch_checks, "uncapped_refusals", lambda config: [])
    args = SimpleNamespace(local_config=str(local), mode="real", production_power=True, no_notify=False, workers=18,
                           cpu_profile=launch_checks.PRODUCTION_CPU_PROFILE, without_power_caps=False)
    assert launch_checks.launch_refusals(args, a3=True)[0] == ["RAPL PL1 must be 125 W"]
    args.without_power_caps = True
    refusals, record = launch_checks.launch_refusals(args, a3=True)
    assert refusals == [] and record["production_power"]["waived"] == ["RAPL PL1 must be 125 W"]


def test_the_option_is_only_for_an_unprivileged_lab_resume():
    base = ["--campaign-id", "c", "--config", SCRIPT, "--local-config", SCRIPT, "--without-power-caps"]
    for extra, message in ((["--profile", "lab"], "only for --resume"), (["--profile", "linux", "--resume"], "lab profile")):
        result = subprocess.run(["bash", SCRIPT, *base, *extra, "--dry-run"], cwd=REPO, capture_output=True, text=True,
                                timeout=60, env={**os.environ, "EVODEVO_CAMPAIGN_PYTHON": sys.executable})
        assert result.returncode == 2 and message in result.stderr, result.stderr


# --- WSL ------------------------------------------------------------------------------------------------------

def wsl_launch(tmp_path, *argv, osrelease="6.6.87.2-microsoft-standard-WSL2\n", local=""):
    """run_a3_campaign.sh --dry-run with a Python that prints the checklist's arguments."""
    (tmp_path / "osrelease").write_text(osrelease)
    (tmp_path / "local.yaml").write_text("machine_id: lab2\n" + local)
    fake = tmp_path / "python"
    fake.write_text(f"#!/bin/bash\ncase \"$*\" in *'a3_launch defaults'*) exec {sys.executable} \"$@\" ;; esac\necho \"$@\"\n")
    fake.chmod(0o755)
    return subprocess.run(["bash", SCRIPT, "--campaign-id", "c", "--config", SCRIPT, "--local-config",
                           str(tmp_path / "local.yaml"), "--dry-run", *argv], cwd=REPO, capture_output=True, text=True,
                          timeout=60, env={**os.environ, "EVODEVO_OSRELEASE_FILE": str(tmp_path / "osrelease"),
                                           "EVODEVO_CAMPAIGN_PYTHON": str(fake), "PYTHONPATH": str(REPO)})


@pytest.mark.parametrize("argv", [(), ("--profile", "linux"), ("--profile", "wsl")])
def test_wsl_is_detected_and_runs_unpinned_without_sudo_or_caps(tmp_path, argv):
    result = wsl_launch(tmp_path, *argv)
    assert result.returncode == 0, result.stderr
    assert "--profile wsl" in result.stdout and "--cpu-profile unpinned" in result.stdout
    assert f"--workers {max(1, os.cpu_count() - 2)} " in result.stdout
    assert ("WSL detected" in result.stderr) == (argv != ("--profile", "wsl"))
    assert "--workers 14 " in wsl_launch(tmp_path, *argv, local="workers: 14\n").stdout
    assert "--workers 5 " in wsl_launch(tmp_path, *argv, "--workers", "5", local="workers: 14\n").stdout


@pytest.mark.parametrize("argv, message", [(("--profile", "lab"), "this is WSL"), (("--profile", "macos"), "this is WSL"),
                                           (("--profile", "wsl", "--pin"), "WSL does not show the real cores")])
def test_wsl_refuses_what_it_cannot_do(tmp_path, argv, message):
    result = wsl_launch(tmp_path, *argv)
    assert result.returncode == 2 and message in result.stderr


def test_plain_linux_still_needs_a_profile(tmp_path):
    result = wsl_launch(tmp_path, osrelease="7.0.0-31-generic\n")
    assert result.returncode == 2 and "--profile must be" in result.stderr


def test_worker_settings(tmp_path):
    assert a3_launch.default_workers("wsl") == max(1, os.cpu_count() - 2)
    assert localcfg.workers_setting({}) is None and localcfg.workers_setting({"workers": 3}) == 3
    for bad in (0, -1, True, "all", 2.5):
        with pytest.raises(localcfg.LocalConfigError):
            localcfg.workers_setting({"workers": bad})
    assert localcfg.normalize({"machine_id": "lab2"})["machine_id"] == "lab2"


def test_the_dry_run_warns_when_the_laptop_defaults_would_idle_a_desktop(tmp_path):
    local = tmp_path / "local.yaml"
    args = SimpleNamespace(local_config=str(local), workers=18)
    local.write_text("machine_id: lab\ngovernor: {enabled: true}\n")
    status, text = a3_launch.check_governor(args)
    assert status == "WARN" and "2 worker(s) 09:00-23:00" in text and "duty cycle" in text
    local.write_text("machine_id: lab\ngovernor: {enabled: true, workers_day: 18, workers_night: 18, "
                     "rest_every_minutes: 0, heat_fallback: alert_only}\n")
    status, text = a3_launch.check_governor(args)
    assert status == "INFO" and "18 worker(s)" in text and text.endswith("alert only")


# --- heat_fallback ----------------------------------------------------------------------------------------------

def test_alert_only_alerts_once_and_never_slows_down(tmp_path):
    clock = f4.Clock(f4.at(2))
    gov, sensor = f4.make(tmp_path, clock, workers_day=2, heat_fallback="alert_only")
    notes = f4.run_for(gov, clock, 2 * 3600)
    assert [(n["kind"], n["priority"]) for n in notes] == [("no_temperature", "high")]
    assert "heat" not in gov.limits and gov.sensorless and "alert only" in f4.governor_mod.summary_line(gov.snapshot())
    f4.run_for(gov, clock, 60, write=lambda: sensor.write(package=60))  # the readings come back, and go again
    assert not gov.sensorless
    sensor.remove()
    assert f4.run_for(gov, clock, 3600) == [] and "heat" not in gov.limits
    # with a reading the heat rules themselves still apply
    f4.run_for(gov, clock, 60, write=lambda: sensor.write(package=93))
    assert gov.limits["heat"] < 8


def test_the_default_fallback_is_unchanged_and_the_option_is_validated():
    assert localcfg.governor_settings({})["heat_fallback"] == "duty_cycle"
    assert localcfg.governor_settings({"heat_fallback": "alert_only"})["heat_fallback"] == "alert_only"
    assert localcfg.governor_settings({"heat_fallback": "alert_only", "governor": {"heat_fallback": "duty_cycle"}})[
        "heat_fallback"] == "duty_cycle"
    with pytest.raises(localcfg.LocalConfigError):
        localcfg.governor_settings({"governor": {"heat_fallback": "none"}})


# --- run_a3_campaign.sh starts the watchdog, which outlives the scheduler --------------------------------------------

@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_group_of_unreaped_processes_is_gone():
    """tmux sometimes leaves a dead pane's shell unreaped: its group answered kill(0), so the watchdog took
    the dead scheduler for a running one."""
    from evodevo.platform import process
    child = subprocess.Popen(["sleep", "300"], start_new_session=True)
    assert process.group_alive(child.pid) is True
    child.kill()
    os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)  # dead, and left a zombie
    os.killpg(child.pid, 0)
    assert process.group_alive(child.pid) is False
    child.wait()
    assert process.group_alive(child.pid) is False


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_the_launchers_watchdog_outlives_the_scheduler(tmp_path):
    socket = f"evodevo-ops-{os.getpid()}"
    out, release = tmp_path / "campaigns", tmp_path / "release"
    fake = tmp_path / "python"
    fake.write_text(f"#!{sys.executable}\n" + textwrap.dedent(f"""
        import json, os, pathlib, sys, time
        args = sys.argv[1:]
        if "evodevo.campaign" not in args:          # the watchdog and the status view: the real ones
            os.execv({sys.executable!r}, [{sys.executable!r}, *args])
        if "--check-only" in args:
            sys.exit(0)
        root = pathlib.Path({str(out)!r}) / "c-ops"
        root.mkdir(parents=True, exist_ok=True)
        now = time.time()
        (root / "manifest.json").write_text(json.dumps({{"campaign_id": "c-ops", "status": "running", "started_at": now,
            "plan": {{"amendment3": {{"cache_enabled": True}}, "phases": []}}}}))
        (root / "heartbeat.json").write_text(json.dumps({{"ts": now, "pid": os.getpid(), "state": "running",
                                                         "started_at": now}}))
        (root / "scheduler.pgid").write_text(str(os.getpgrp()) + "\\n")
        while not pathlib.Path({str(release)!r}).exists():
            time.sleep(0.05)
        sys.exit(9)
    """))
    fake.chmod(0o755)
    env = {**os.environ, "EVODEVO_TMUX_SOCKET": socket, "EVODEVO_CAMPAIGN_PYTHON": str(fake), "PYTHONPATH": str(REPO)}
    env.pop("TMUX", None)

    def panes():
        shown = subprocess.run(["tmux", "-L", socket, "list-panes", "-s", "-t", "=c-ops", "-F",
                                "#{window_name} #{pane_dead} #{pane_pid}"], capture_output=True, text=True).stdout
        return {line.split()[0]: (line.split()[1] == "1", int(line.split()[2])) for line in shown.splitlines()}

    def wait(condition, seconds=60):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.1)
        return False
    state = out / ".watchdog" / "c-ops.json"
    with NtfySink() as sink:
        local = tmp_path / "campaign.local.yaml"
        local.write_text(sink.config_text(machine="lab2"))
        try:
            result = subprocess.run(
                ["bash", SCRIPT, "--profile", "linux", "--campaign-id", "c-ops", "--config", SCRIPT, "--local-config",
                 str(local), "--output-root", str(out), "--workers", "2"], cwd=REPO, env=env, capture_output=True,
                text=True, timeout=120, stdin=subprocess.DEVNULL)
            assert result.returncode == 0, result.stderr
            assert wait(state.is_file), "the watchdog did not start"
            assert set(panes()) == {"scheduler", "watchdog", "status"}
            release.touch()
            assert wait(lambda: panes()["scheduler"][0]), "the fake scheduler did not exit"
            assert not panes()["watchdog"][0]
            assert wait(lambda: any(r["headers"].get("Priority") in ("high", "4") for r in sink.requests), 150), \
                state.read_text()  # it saw the scheduler go, and said so
            assert not panes()["watchdog"][0]
        finally:
            subprocess.run(["tmux", "-L", socket, "kill-server"], capture_output=True)
