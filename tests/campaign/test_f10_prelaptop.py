"""F10: pre-laptop fixes from the A1 audit.

- results backup (evodevo/campaign/backup.py, ctl backup, scripts/win/backup.ps1, the "EvoDevo backup" task
  and the "EvoDevo Backup now" shortcut), run here with a stand-in for robocopy (simulate mode);
- the throughput: block (schema, amend3 bench --write-local-throughput, the Windows dry-run check);
- CPU-time headroom (CPU-clocked bench pool, per-task ratio, dry-run warning below 2);
- re-deriving an existing revision at a later ledger revision (msi queue order, pure reorders only).

Nothing here trains a policy, runs robocopy or touches a real campaign.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from evodevo.campaign import a3_launch, backup, ctl, heartbeat, intent, localcfg
from evodevo.extension import a3_alloc, a3_headroom, a3_ledger, a3_measure, a3_units

from tests.campaign.test_a3_watchdog import _fake_campaign
from tests.campaign.test_f7_windows_kit import NS, SID, Sim, _actions, _pwsh, _runs, needs_pwsh

REPO = Path(__file__).resolve().parents[2]
WIN = REPO / "scripts" / "win"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW = dt.datetime(2026, 12, 1, 19, 0, tzinfo=IST).timestamp()
DAY = 24 * 3600


# --- backup -----------------------------------------------------------------------------------------

class Robocopy:
    """Records robocopy commands; answers with the given exit codes (default 1: files copied)."""

    def __init__(self, codes=()):
        self.codes = list(codes)
        self.commands = []

    def __call__(self, command):
        self.commands.append(command)
        code = self.codes.pop(0) if self.codes else 1
        return SimpleNamespace(returncode=code, stdout=f"   Files :  3  3  0\n   Bytes :  1024\nexit {code}\n")


@pytest.fixture
def laptop(tmp_path):
    """A repository with results/a3 and three campaign folders, and a backup folder outside it."""
    repo = tmp_path / "repo"
    (repo / "results" / "a3" / "logs").mkdir(parents=True)
    (repo / "results" / "a3" / "bench.json").write_text("{}")
    for name in ("a3-acer", "a2-production", "rehearsal-a3-acer"):
        (repo / "results" / "campaign" / name).mkdir(parents=True)
        (repo / "results" / "campaign" / name / "manifest.json").write_text(json.dumps({"campaign_id": name}))
    target = tmp_path / "OneDrive" / "EvoDevo-backup"
    target.mkdir(parents=True)
    sent = []
    config = localcfg.normalize({"machine_id": "acer", "backup_dir": str(target),
                                 "ntfy": {"server": "http://127.0.0.1:9", "topic": "f10-test"}})

    def run(cfg=None, **kwargs):
        kwargs.setdefault("runner", Robocopy())
        kwargs.setdefault("robocopy", "robocopy.exe")
        kwargs.setdefault("publish", lambda url, **message: sent.append(message))
        kwargs.setdefault("sleep", lambda s: None)
        kwargs.setdefault("out", lambda text: None)
        return backup.run_backup(cfg or config, repo_root=repo, now=kwargs.pop("now", NOW), **kwargs), kwargs["runner"]
    return SimpleNamespace(repo=repo, target=target, config=config, sent=sent, run=run)


def _snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_backup_copies_results_a3_and_every_a3_campaign_and_never_deletes(laptop):
    before = _snapshot(laptop.repo / "results" / "campaign")
    code, robocopy = laptop.run()
    assert code == 0
    sources = [Path(c[1]).relative_to(laptop.repo).as_posix() for c in robocopy.commands]
    assert sources == ["results/a3", "results/campaign/a3-acer"]  # not a2-production, not rehearsals
    for command in robocopy.commands:
        assert Path(command[2]) == laptop.target / "EvoDevo-acer" / Path(command[1]).relative_to(laptop.repo)
        flags = {part.upper() for part in command[3:]}
        assert "/E" in flags and not flags & {"/MIR", "/PURGE", "/MOV", "/MOVE"}
        assert "*.lock" in command
    assert _snapshot(laptop.repo / "results" / "campaign") == before  # the laptop's files are only read
    state = backup.read_state(laptop.repo)
    assert state["last_status"] == "ok" and state["last_ok_ts"] == NOW
    log = (laptop.repo / "results" / "a3" / "logs" / "backup.log").read_text()
    assert "=== backup 2026-12-01 19:00 IST machine acer" in log and "OK: 2 folder(s)" in log
    assert [(m["title"], m["priority"]) for m in laptop.sent] == [("[acer] backup OK", "default")]


def test_a_failed_copy_is_retried_once_then_sends_a_high_alert(laptop):
    code, robocopy = laptop.run(runner=Robocopy([8, 1, 16, 16]))
    assert code == 1 and len(robocopy.commands) == 4  # a3: 8 then 1 (ok); campaign: 16 then 16 (failed)
    state = backup.read_state(laptop.repo)
    assert state["last_status"] == "failed" and "results/campaign/a3-acer: robocopy exit 16" in state["last_error"]
    assert "last_ok_ts" not in state
    assert [(m["title"], m["priority"]) for m in laptop.sent] == [("[acer] backup FAILED", "high")]
    code, _ = laptop.run(now=NOW + 60)
    assert code == 0 and backup.read_state(laptop.repo)["last_ok_ts"] == NOW + 60


def test_an_unreachable_backup_folder_alerts_once_a_day_and_never_touches_a_campaign(laptop):
    campaign = _fake_campaign(laptop.repo / "results" / "campaign" / "a3-msi")
    before = _snapshot(campaign)
    shutil.rmtree(laptop.target)  # the USB drive is unplugged
    for offset, alerts in ((0, 1), (3600, 1), (DAY, 2)):
        code, robocopy = laptop.run(now=NOW + offset)
        assert code == 1 and robocopy.commands == []
        assert len([m for m in laptop.sent if m["priority"] == "high"]) == alerts
    assert "cannot be reached" in laptop.sent[0]["body"] and "keeps running" in laptop.sent[0]["body"]
    assert "not repeated (already sent today)" in (laptop.repo / "results/a3/logs/backup.log").read_text()
    assert _snapshot(campaign) == before
    unset = localcfg.normalize({"machine_id": "acer"})
    code, _ = laptop.run(unset, now=NOW + 3 * DAY)
    assert code == 1 and "backup_dir is not set" in backup.read_state(laptop.repo)["last_error"]


def test_a_backup_folder_inside_the_repository_is_refused(laptop):
    inside = localcfg.normalize({"machine_id": "acer", "backup_dir": str(laptop.repo / "results")})
    code, robocopy = laptop.run(inside)
    assert code == 1 and robocopy.commands == []
    assert "inside the repository" in backup.read_state(laptop.repo)["last_error"]


def test_backup_runs_only_on_windows_unless_a_stand_in_is_given(laptop, monkeypatch):
    monkeypatch.setattr(backup.platform_base, "is_windows", lambda: False)
    code, robocopy = laptop.run(robocopy=None)
    assert code == 2 and robocopy.commands == []
    monkeypatch.setattr(backup, "ROBOCOPY_FLAGS", (*backup.ROBOCOPY_FLAGS, "/MIR"))
    with pytest.raises(backup.BackupError, match="delete"):
        backup.robocopy_command("robocopy.exe", Path("a"), Path("b"))


def test_robocopy_flags_never_delete():
    assert not {f.upper() for f in backup.ROBOCOPY_FLAGS} & set(backup.FORBIDDEN_FLAGS)
    assert backup.robocopy_command("r.exe", Path("s"), Path("d"))[:3] == ["r.exe", "s", "d"]


def test_ctl_backup_passes_through_and_a_second_run_waits_for_the_lock(laptop, tmp_path, monkeypatch):
    local = tmp_path / "campaign.local.yaml"
    local.write_text(f"machine_id: acer\nbackup_dir: '{laptop.target}'\n")
    fake = tmp_path / "robocopy"
    fake.write_text(f"#!{sys.executable}\nimport sys\nprint('robocopy', *sys.argv[1:])\nsys.exit(1)\n")
    fake.chmod(0o755)
    monkeypatch.setattr(backup, "REPO_ROOT", laptop.repo)
    assert ctl.main(["backup", "--local-config", str(local), "--robocopy", str(fake), "--reason", "test"]) == 0
    assert backup.read_state(laptop.repo)["last_status"] == "ok"
    assert "(test)" in (laptop.repo / "results/a3/logs/backup.log").read_text()
    assert "backup" in ctl.PASS_THROUGH


def test_heartbeat_and_summary_show_the_last_backup_only_where_backup_dir_is_set(laptop, tmp_path, monkeypatch):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW - 60)
    intent.update(root, intent=intent.RUNNING, by="scheduler", command="scheduler start", now=NOW - 3600)
    monkeypatch.setattr(backup, "REPO_ROOT", laptop.repo)
    heat = {"available": False, "reason": "none"}
    lab = heartbeat.build(root, {"machine_id": "lab"}, now=NOW, heat=heat, scheduler_alive=True)
    assert "last_backup_ts" not in lab and "backup_status" not in lab  # the lab's heartbeat is unchanged
    assert backup.summary_line(backup.status({"machine_id": "lab"}), str) is None
    config = {"machine_id": "acer", "backup_dir": str(laptop.target)}
    before = heartbeat.build(root, config, now=NOW, heat=heat, scheduler_alive=True)
    assert before["last_backup_ts"] is None and before["backup_status"] is None
    assert backup.summary_line(backup.status(config), lambda t: "t") == "backup: no backup yet"
    laptop.run()
    after = heartbeat.build(root, config, now=NOW, heat=heat, scheduler_alive=True)
    assert after["last_backup_ts"] == NOW and after["backup_status"] == "ok"
    when = lambda t: dt.datetime.fromtimestamp(t, IST).strftime("%Y-%m-%d %H:%M")  # noqa: E731
    assert backup.summary_line(backup.status(config), when) == "backup: last backup 2026-12-01 19:00"
    shutil.rmtree(laptop.target)
    laptop.run(now=NOW + DAY)
    line = backup.summary_line(backup.status(config), when)
    assert line.startswith("backup: last backup 2026-12-01 19:00; the last attempt (2026-12-02 19:00) FAILED")


def test_the_watchdog_summary_has_a_backup_line_only_with_backup_dir(laptop, tmp_path, monkeypatch):
    from tests.campaign.test_a3_watchdog import _dog
    monkeypatch.setattr(backup, "REPO_ROOT", laptop.repo)
    laptop.run()
    for name, config, expected in (("lab", {}, False),
                                   ("acer", {"machine_id": "acer", "backup_dir": str(laptop.target)}, True)):
        root = _fake_campaign(tmp_path / f"camp-{name}", heartbeat=NOW - 60)
        dog, _sent = _dog(tmp_path / name, lambda: NOW, config=config, root=root)
        _title, body = dog.summary(NOW)
        assert ("backup: last backup" in body) is expected
        assert ("backup" in body.lower()) is expected  # the lab's summary does not mention backups at all


def test_localcfg_backup_dir_is_validated_and_idempotent():
    assert localcfg.normalize({})["backup_dir"] is None
    settings = localcfg.normalize(localcfg.parse_yaml_subset("backup_dir: 'C:\\Users\\a b\\OneDrive\\EvoDevo'\n"))
    assert settings["backup_dir"] == "C:\\Users\\a b\\OneDrive\\EvoDevo" and localcfg.normalize(settings) == settings
    for bad in (True, 5, ["x"]):
        with pytest.raises(localcfg.LocalConfigError, match="backup_dir"):
            localcfg.normalize({"backup_dir": bad})


def test_the_backup_actions_pass_the_right_reason(monkeypatch, tmp_path, capsys):
    actions = _actions()
    calls = []
    monkeypatch.setattr(ctl, "main", lambda argv: calls.append(list(argv)) or 0)
    assert actions.main(["backup"]) == 0
    assert "BACKUP DONE" in capsys.readouterr().out
    assert actions.main(["backup", "--log", str(tmp_path / "task.log")]) == 0
    assert calls == [["backup", "--reason", "EvoDevo Backup now shortcut"],
                     ["backup", "--reason", "EvoDevo backup task (daily 19:00)"]]
    monkeypatch.setattr(ctl, "main", lambda argv: 1)
    assert actions.main(["backup"]) == 1 and "keeps running" in capsys.readouterr().out


@needs_pwsh
def test_backup_ps1_runs_ctl_backup_on_its_own_repository(laptop, tmp_path):
    (laptop.repo / "scripts" / "win").mkdir(parents=True)
    shutil.copy(WIN / "backup.ps1", laptop.repo / "scripts" / "win" / "backup.ps1")
    (laptop.repo / "campaign.local.yaml").write_text(f"machine_id: acer\nbackup_dir: '{laptop.target}'\n")
    fake = tmp_path / "robocopy"
    fake.write_text(f"#!{sys.executable}\nimport sys\nopen({str(tmp_path / 'calls.txt')!r}, 'a').write("
                    "' '.join(sys.argv[1:]) + '\\n')\nsys.exit(1)\n")
    fake.chmod(0o755)
    env = {"EVODEVO_CAMPAIGN_PYTHON": sys.executable, "PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO)}
    result = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-File",
                             str(laptop.repo / "scripts" / "win" / "backup.ps1"), "-Robocopy", str(fake)],
                            capture_output=True, text=True, env=env, cwd=tmp_path, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = (tmp_path / "calls.txt").read_text().splitlines()
    assert len(calls) == 2 and all(" /E " in f" {c} " and "/MIR" not in c for c in calls)
    assert backup.read_state(laptop.repo)["last_status"] == "ok"
    assert (laptop.repo / "results" / "a3" / "logs" / "backup.log").is_file()


@needs_pwsh
def test_install_registers_the_daily_backup_task_and_the_backup_shortcut(tmp_path):
    sim = Sim(tmp_path)
    assert sim.run().returncode == 0
    task = sim.task("backup")
    trigger = task.find("t:Triggers/t:CalendarTrigger", NS)
    assert trigger.find("t:StartBoundary", NS).text.endswith("T19:00:00")  # local time, no zone
    assert trigger.find("t:ScheduleByDay/t:DaysInterval", NS).text == "1"
    assert task.find("t:Principals/t:Principal/t:UserId", NS).text == SID
    assert task.find("t:Principals/t:Principal/t:RunLevel", NS).text == "LeastPrivilege"
    settings = task.find("t:Settings", NS)
    assert settings.find("t:StartWhenAvailable", NS).text == "true"  # a missed 19:00 runs at the next start
    assert settings.find("t:DisallowStartIfOnBatteries", NS).text == "false"
    exec_ = task.find("t:Actions/t:Exec", NS)
    assert exec_.find("t:Command", NS).text.endswith("pythonw.exe")  # no console window (OA proctoring)
    assert "evodevo_actions.py\" backup --log " in exec_.find("t:Arguments", NS).text
    assert "-Action backup" in (tmp_path / "desk" / "EvoDevo Backup now.lnk").read_text()


@needs_pwsh
def test_the_elevated_step_registers_the_backup_task_when_the_owner_cannot(tmp_path):
    sim = Sim(tmp_path)
    config = sim.config()
    config["answers"].insert(0, {"match": "schtasks.exe /Create /TN EvoDevo backup", "seq": [{"code": 1}, {"code": 0}]})
    path = tmp_path / "sim.json"
    path.write_text(json.dumps(config))
    result = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-File", str(sim.repo / "scripts/win/install.ps1"),
                             "-Simulate", str(path), "-RepoRoot", str(sim.repo)], capture_output=True, text=True,
                            timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    log = sim.log.read_text().splitlines()
    assert len(_runs(log, r"/Create /TN EvoDevo backup")) == 2
    assert "Scheduled task 'EvoDevo backup' (registered elevated" in result.stdout


# --- throughput and CPU headroom --------------------------------------------------------------------

BENCH = {"cells": {
    "Walker-v0|5": {"measured_timesteps": 200_000, "protocol_timesteps": 1_000_000, "measured_seconds_mean": 520.0,
                    "protocol_seconds_sd": 60.0, "measured_cpu_seconds_mean": 500.0},
    "UpStepper-v0|5": {"measured_timesteps": 200_000, "protocol_timesteps": 1_200_000,
                       "measured_seconds_mean": 600.0, "protocol_seconds_sd": 72.0,
                       "measured_cpu_seconds_mean": 580.0}}}
LOCAL = """machine_id: acer
owner: Suhas
# a comment that stays
# throughput:   (a commented example is not the block)
governor:
  workers_day: 2
"""


def test_cpu_mean_is_an_optional_validated_cell_field():
    raw = localcfg.parse_yaml_subset('throughput:\n  seconds_per_million_steps:\n    "Walker-v0|5": '
                                     '{mean: 2600, sd: 120, cpu_mean: 2500}\n')
    assert localcfg.throughput_settings(raw)["seconds_per_million_steps"]["Walker-v0|5"] == {
        "mean": 2600.0, "sd": 120.0, "cpu_mean": 2500.0}
    for bad in (0, -1, True, "fast"):
        with pytest.raises(localcfg.LocalConfigError, match="cpu_mean"):
            localcfg.throughput_settings({"throughput": {"seconds_per_million_steps": {
                "Walker-v0|5": {"mean": 1, "cpu_mean": bad}}}})


def test_write_local_throughput_replaces_only_its_block_and_keeps_earlier_cells(tmp_path):
    path = tmp_path / "campaign.local.yaml"
    with pytest.raises(localcfg.LocalConfigError, match="does not exist"):
        a3_headroom.write_local_throughput(BENCH, path)
    path.write_text(LOCAL + 'throughput:\n  measured: "old"\n  utilization: 0.9\n  seconds_per_million_steps:\n'
                            '    "Carrier-v0|5": {mean: 3000, sd: 100}\n    "Walker-v0|5": {mean: 9, sd: 9}\n')
    settings = a3_headroom.write_local_throughput(BENCH, path, now=dt.datetime(2026, 12, 1, 10, 30))
    text = path.read_text()
    assert text.startswith(LOCAL) and text.count("throughput:") == 2  # the comment and the block
    cells = settings["seconds_per_million_steps"]
    assert cells["Carrier-v0|5"] == {"mean": 3000.0, "sd": 100.0}  # kept: not measured again
    assert cells["Walker-v0|5"] == {"mean": 2600.0, "sd": 60.0, "cpu_mean": 2500.0}  # 520 s per 200k steps
    assert cells["UpStepper-v0|5"] == {"mean": 3000.0, "sd": 60.0, "cpu_mean": 2900.0}
    assert settings["utilization"] == 0.9 and settings["measured"] == "amend3 bench, 2026-12-01 10:30"
    raw = localcfg.parse_yaml_subset(text)
    assert raw["owner"] == "Suhas" and raw["governor"] == {"workers_day": 2}
    again = a3_headroom.write_local_throughput(BENCH, path, now=dt.datetime(2026, 12, 1, 10, 30))
    assert again == settings and path.read_text() == text  # idempotent


def test_replace_top_level_block_appends_when_absent_and_keeps_what_follows():
    text = "a: 1\nthroughput:\n  x: 1\n\n  y: 2\n\nb: 2\n"
    assert localcfg.replace_top_level_block(text, "throughput", "throughput:\n  z: 3\n") == \
        "a: 1\nthroughput:\n  z: 3\n\nb: 2\n"
    assert localcfg.replace_top_level_block("a: 1\n\n", "throughput", "throughput: {}\n") == "a: 1\n\nthroughput: {}\n"


@pytest.fixture
def plans(monkeypatch):
    """The committed revision-1 laptop configs, built without their decision-record check (this is about
    limits). RA1: acer's latest config is revision 2 (S-Carrier only); revision 1 keeps the UpStepper blocks."""
    import evodevo.campaign.plan as plan_module
    monkeypatch.setattr(plan_module, "verify_decision_record", lambda *a, **k: None)
    return {m: a3_alloc.paths(m, 1)[0] for m in ("acer", "msi", "lenovo")}


def _limits(config):
    from evodevo.campaign.plan import CampaignPlan
    from evodevo.experiments.benchmark import BenchmarkConfig
    return a3_headroom.plan_limits(CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config))))


def test_plan_limits_and_headroom_ratios(plans):
    acer = _limits(plans["acer"])
    assert [(r["unit"], r["task"], r["steps"]) for r in acer] == [
        ("UpStepper-v0:g5:s0-3", "UpStepper-v0", 1_200_000), ("reeval:UpStepper-v0:g5:s0-3", "UpStepper-v0", 1_200_000)]
    assert all(r["cpu_limit_s"] > 0 for r in acer)
    rows = a3_headroom.headroom(acer, a3_headroom.bench_cells(BENCH))
    expected = 2900.0 * 1.2  # cpu_mean per 1M steps * 1.2M steps
    assert rows[0]["cpu_s"] == pytest.approx(expected) and rows[0]["ratio"] == pytest.approx(
        acer[0]["cpu_limit_s"] / expected)
    lenovo = _limits(plans["lenovo"])
    assert [r["task"] for r in lenovo] == [None, None]
    assert lenovo[0]["candidates"] == ["Carrier-v0", "BeamToppler-v0"]
    slow = a3_headroom.headroom(acer, {"UpStepper-v0|5": {"mean": 1, "cpu_mean": acer[0]["cpu_limit_s"] / 1.5}})
    assert any("below 2" in line for line in a3_headroom.headroom_lines(slow))


def test_bench_reports_cpu_headroom_and_writes_the_block(plans, tmp_path):
    from evodevo.extension import amend3
    local = tmp_path / "campaign.local.yaml"
    local.write_text(LOCAL)
    lines = []
    args = SimpleNamespace(machine="acer", config=plans["acer"], local_config=local, write_local_throughput=True,
                           out=tmp_path / "bench.json")
    assert amend3.bench_report(BENCH, args, out=lines.append) == 0
    text = "\n".join(lines)
    assert "UpStepper-v0|5: elapsed 3,000 s, CPU 2,900 s" in text
    assert "UpStepper-v0:g5:s0-3 (UpStepper-v0 5x5, 1,200,000 steps): CPU 3,480 s per training, limit" in text
    assert "wrote the throughput: block" in text
    assert localcfg.throughput_settings(localcfg.read_raw(str(local)))["seconds_per_million_steps"]["UpStepper-v0|5"]


def test_the_bench_pool_is_cpu_clocked_and_its_rows_carry_cpu_seconds(monkeypatch, tmp_path):
    from evodevo.extension import preflight
    built = []

    class Pool:
        def __init__(self, *args, **kwargs):
            built.append(kwargs)
    monkeypatch.setattr("evodevo.parallel.worker_pool.EvaluationPool", Pool)
    preflight.make_pool(1, "standard")
    preflight.make_pool(1, "standard", timeout_clock="cpu")
    assert "timeout_clock" not in built[0] and built[1]["timeout_clock"] == "cpu"  # default: exactly the old pool
    rows = [{"task": "Walker-v0", "grid": 5, "completed": True, "fitness": 1.0, "wall_clock_s": w, "cpu_seconds": c,
             "worker_slot": 0} for w, c in ((10.0, 9.0), (12.0, 11.0))]
    cell = a3_measure.summarize_bench(rows, {"Walker-v0": 1_000_000}, {"name": "acer"}, 1, 8)["cells"]["Walker-v0|5"]
    assert cell["measured_cpu_seconds_mean"] == 10.0 and cell["protocol_cpu_seconds_mean"] == 50.0
    for row in rows:
        row.pop("cpu_seconds")
    assert "measured_cpu_seconds_mean" not in a3_measure.summarize_bench(
        rows, {"Walker-v0": 1_000_000}, {"name": "acer"}, 1, 8)["cells"]["Walker-v0|5"]


def _dry_args(tmp_path, config, local_text):
    local = tmp_path / "campaign.local.yaml"
    local.write_text(local_text)
    return SimpleNamespace(config=str(config), local_config=str(local), output_root=str(tmp_path / "out"),
                           campaign_id="a3-x", workers=8, rehearsal=False)


def test_the_windows_dry_run_fails_without_the_block_and_names_the_bench_command(plans, tmp_path):
    status, text = a3_launch.check_throughput(_dry_args(tmp_path, plans["acer"], LOCAL))
    assert status == "FAIL" and "no throughput: block" in text
    assert "amend3 bench --tasks UpStepper-v0 --workers 8" in text and "--write-local-throughput" in text
    partial = LOCAL + 'throughput:\n  seconds_per_million_steps:\n    "Walker-v0|5": {mean: 1, sd: 0}\n'
    status, text = a3_launch.check_throughput(_dry_args(tmp_path, plans["acer"], partial))
    assert status == "FAIL" and "no measured throughput for UpStepper-v0|5" in text
    full = partial + '    "UpStepper-v0|5": {mean: 3000, sd: 60, cpu_mean: 2900}\n'
    assert a3_launch.check_throughput(_dry_args(tmp_path, plans["acer"], full))[0] == "PASS"
    status, text = a3_launch.check_throughput(_dry_args(tmp_path, plans["lenovo"], full))
    assert status == "FAIL" and "BeamToppler-v0|5, Carrier-v0|5" in text
    assert "amend3 bench --tasks BeamToppler-v0,Carrier-v0" in text
    assert a3_launch.check_throughput(_dry_args(tmp_path, plans["msi"], full))[0] == "PASS"
    carrier = full + '    "Carrier-v0|5": {mean: 3000, sd: 60, cpu_mean: 2900}\n'
    assert a3_launch.check_throughput(_dry_args(tmp_path, plans["lenovo"], carrier))[0] == "FAIL"
    both = carrier + '    "BeamToppler-v0|5": {mean: 3000, sd: 60, cpu_mean: 2900}\n'
    args = _dry_args(tmp_path, plans["lenovo"], both)
    assert a3_launch.check_throughput(args)[0] == "PASS"
    assert "S-Carrier deferred until the screen is locked" in a3_launch.check_cpu_headroom(args)[1]


def test_the_windows_dry_run_warns_when_cpu_headroom_is_below_two(plans, tmp_path):
    limit = _limits(plans["acer"])[0]["cpu_limit_s"]
    block = LOCAL + 'throughput:\n  seconds_per_million_steps:\n    "UpStepper-v0|5": {mean: 3000, sd: 60, cpu_mean: %s}\n'
    ok = a3_launch.check_cpu_headroom(_dry_args(tmp_path, plans["acer"], block % (limit / 1.2 / 3)))
    assert ok[0] == "PASS" and "UpStepper-v0:g5:s0-3 3.0" in ok[1]
    low = a3_launch.check_cpu_headroom(_dry_args(tmp_path, plans["acer"], block % (limit / 1.2 / 1.5)))
    assert low[0] == "WARN" and "below 2" in low[1] and "1.50" in low[1]


def test_ra1_acer_latest_config_is_the_screen_only_revision(plans, tmp_path):
    latest = a3_headroom.machine_config("acer")
    assert latest == a3_alloc.paths("acer", 2)[0] and _limits(latest) == []
    status, text = a3_launch.check_throughput(_dry_args(tmp_path, latest, LOCAL))
    assert status == "INFO" and "no training blocks" in text
    assert a3_launch.check_cpu_headroom(_dry_args(tmp_path, latest, LOCAL))[0] == "PASS"
    unknown = LOCAL + 'throughput:\n  seconds_per_million_steps:\n    "UpStepper-v0|5": {mean: 3000, sd: 60}\n'
    status, text = a3_launch.check_cpu_headroom(_dry_args(tmp_path, plans["acer"], unknown))
    assert status == "WARN" and "no cpu_mean" in text


def test_posix_checklists_check_the_throughput_but_not_the_cpu_headroom(monkeypatch, tmp_path):
    from tests.campaign.test_f2_windows_runtime import _launch_args
    for name in ("check_git", "check_config", "check_versions", "check_notifier", "check_timezone", "check_disk",
                 "check_processes", "check_schedule", "check_tools", "check_throughput"):
        monkeypatch.setattr(a3_launch, name, lambda *a, _n=name, **k: ("PASS", _n))
    monkeypatch.setattr(a3_launch, "check_cpu_headroom", lambda *a: pytest.fail("check_cpu_headroom on the lab"))
    for profile in ("lab", "linux", "macos"):
        lines = []
        assert a3_launch.run_checklist(_launch_args(tmp_path, profile=profile), out=lines.append) == 0
        assert "[PASS] check_throughput" in lines  # OPS: the dry run names each projection's source everywhere


# --- msi queue order: re-derive an existing revision at a later ledger revision -------------------

def test_a_pure_reorder_rederives_the_same_revision_and_anything_else_is_refused(tmp_path, registration_3_1):
    from tests.extension.test_a3_f6 import NOW as F6_NOW, derive_kwargs, ledger
    units_path, ledger_path = tmp_path / "A3_UNITS.json", tmp_path / "A3_LEDGER.json"
    a3_units.write(units_path)
    units = a3_units.load(units_path)
    a3_ledger.save(a3_ledger.assign(units, now=F6_NOW), ledger_path)
    world = {"units_path": units_path, "ledger_path": ledger_path, "out": tmp_path / "gen",
             "imported": tmp_path / "imported", "units": units}
    first = a3_alloc.write("msi", **derive_kwargs(world))
    assert first["campaign_spec"]["design"]["sequence"] == [
        "S-Pusher", "Walker-v0:g5:s0-4", "UpStepper-v0:g5:s9", "reeval:UpStepper-v0:g5:s9"]
    moved = a3_ledger.reassign(units, ledger(world), ["U-UpStepper-direct_v-s9", "R-UpStepper-direct_v-s9"], "msi",
                               "AMENDMENT_3_1 section 2 priority", before="U-Walker-direct_v-s0", now=F6_NOW)
    a3_ledger.save(moved, ledger_path)
    assert [u for u, _ in a3_ledger.machine_queue(moved, "msi")][:4] == [
        "S-Pusher", "U-UpStepper-direct_v-s9", "R-UpStepper-direct_v-s9", "U-Walker-direct_v-s0"]
    same = a3_alloc.write("msi", **derive_kwargs(world))  # without --ledger-revision: unchanged (pinned)
    assert same["plan_hash"] == first["plan_hash"] and same["ledger_revision"] == 1
    reordered = a3_alloc.write("msi", revision=1, ledger_revision=2, **derive_kwargs(world))
    assert reordered["revision"] == 1 and reordered["campaign_id"] == "a3-msi" and reordered["ledger_revision"] == 2
    assert reordered["campaign_spec"]["design"]["sequence"] == [
        "S-Pusher", "UpStepper-v0:g5:s9", "reeval:UpStepper-v0:g5:s9", "Walker-v0:g5:s0-4"]
    assert reordered["plan_hash"] != first["plan_hash"] and set(reordered["units"]) == set(first["units"])
    assert a3_alloc.check("msi", **derive_kwargs(world)) == []
    away = a3_ledger.reassign(units, a3_ledger.load(ledger_path, units), ["U-Walker-direct_v-s4"], "acer",
                              "test: a unit leaves msi", now=F6_NOW)
    a3_ledger.save(away, ledger_path)
    with pytest.raises(a3_alloc.AllocError, match="changes its units"):
        a3_alloc.write("msi", revision=1, ledger_revision=3, **derive_kwargs(world))
