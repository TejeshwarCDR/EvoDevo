"""F8b: fixes for the F8 review (docs/campaign_prep/a3/reports/F8_REVIEW.md), campaign side.

One or more tests per finding; the finding's ID starts each test's docstring. Everything runs on
fakes, temporary directories or this process; no PPO training and no network.
Ledger, transfer and scheduler-world tests are in tests/extension/test_a3_f6.py (F8b section),
install.ps1 and shortcut tests in tests/campaign/test_f7_windows_kit.py (F8b section).
"""
from __future__ import annotations

import concurrent.futures
import dataclasses
import http.client
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from evodevo.campaign import a3_launch, ctl, events as events_mod, intent as intent_mod, localcfg
from evodevo.campaign import a3_units_runtime as runtime
from evodevo.campaign import watchdog as watchdog_mod
from evodevo.campaign.governor import Governor
from evodevo.campaign.journal import ResultJournal
from evodevo.campaign.runcontrol import RunControl
from evodevo.campaign.scheduler import CampaignScheduler, drained_resume_refusal, job_refusal
from evodevo.evaluation.ppo_runner import PPOTaskResult
from evodevo.parallel import worker_pool
from evodevo.platform import files as platform_files
from evodevo.platform import hashing

from tests.campaign.test_f2_windows_runtime import _launch_args, launch_env  # noqa: F401 (fixture)
from tests.campaign.test_f3_control import _campaign, _ctl
from tests.campaign.test_f5_fleet import fleet
from tests.campaign.test_f5_notify import NOW, Clock, _beating_dog

REPO = Path(__file__).resolve().parents[2]
TIMEOUT_REASON = ("infra_failure: task failed after 3 attempt(s): infra_failure: TimeoutError: PPO task exceeded "
                  "its CPU-time limit of 100 s (CPU time, not wall-clock)")


def _result(reason=None, completed=True):
    return PPOTaskResult(1.0 if completed else None, completed, reason, 1.0, None, None, [], None, None, None, None)


@pytest.fixture
def notify_config(tmp_path, monkeypatch):
    path = tmp_path / "local.yaml"
    path.write_text("machine_id: msi\nntfy:\n  server: http://127.0.0.1:9\n  topic: t\ntimezone: Asia/Kolkata\n")
    monkeypatch.setenv("EVODEVO_NOTIFY_CONFIG", str(path))
    return path


# --- B1: CPU-time timeouts: recorded per training, counted per run, alerted ------------------------------

def test_b1_cpu_pools_record_each_trainings_cpu_seconds_outside_the_journalled_result():
    """B1 / S1: an A3 ("cpu") training carries its CPU seconds and limit; asdict() (the journal's result) does not."""
    task = SimpleNamespace(debug_meta={"sleep_s": 0.0, "fitness": 2.0}, validation_meta=None)
    out = worker_pool._run_ppo_task(task, 600.0, 0, "cpu")
    assert out.completed and out.fitness == 2.0
    assert out.cpu_seconds >= 0.0 and out.cpu_limit_s == 600.0 and out.cpu_timed_out is False
    assert "cpu_seconds" not in dataclasses.asdict(out)
    legacy = worker_pool._run_ppo_task(task, 600.0, 0)  # every legacy pool: the SIGALRM path, unchanged
    assert legacy.completed and not hasattr(legacy, "cpu_seconds")


def test_n1_a_cpu_timeout_becomes_a_timeout_result_and_the_slot_is_never_left_busy(monkeypatch):
    """N1: the watcher is cancelled in an inner finally; the timeout is a TimeoutError result, the busy token cleared."""
    import evodevo.evaluation.ppo_runner as ppo_runner

    def busy(_task):
        started = time.process_time()
        while time.process_time() - started < 20:
            pass
        raise AssertionError("the CPU-time limit should have stopped this")

    monkeypatch.setattr(ppo_runner, "evaluate_ppo_task", busy)
    tokens = [0]
    monkeypatch.setitem(worker_pool._WORKER_STATE, "slot", 0)
    monkeypatch.setitem(worker_pool._WORKER_STATE, "active_tokens", tokens)
    out = worker_pool._run_ppo_task(SimpleNamespace(debug_meta=None, validation_meta=None), 0.3, 7, "cpu")
    assert not out.completed and out.reason.startswith("infra_failure: TimeoutError: PPO task exceeded its CPU-time")
    assert out.cpu_timed_out is True and out.cpu_seconds >= 0.3
    assert tokens == [0]


def test_b1_journal_rows_are_unchanged_without_extra_and_carry_cpu_seconds_for_a3(tmp_path):
    """B1: ResultJournal.append_task(extra=None) writes exactly the old row; A3 adds cpu_s beside "result"."""
    journal = ResultJournal(tmp_path / "journal.jsonl")
    task = SimpleNamespace(run_key="k", generation=0, genome_id=1, eval_index=0, ppo_k=0)
    journal.append_task(task, _result(), "h")
    journal.append_task(task, _result(), "h", extra={"cpu_s": 1.5, "cpu_limit_s": 9.0})
    old, new = journal.records()
    assert set(old) == {"run_key", "generation", "genome_id", "eval_index", "ppo_k", "genome_hash",
                        "completed_at", "result"}
    assert new["cpu_s"] == 1.5 and new["result"] == old["result"]


def test_b1_the_scheduler_journals_cpu_seconds_counts_cpu_timeouts_and_alerts_for_a3_only(tmp_path):
    """B1: _journal_extra only for A3 plans; a CPU timeout is a HIGH cpu_timeout event and counted per run."""
    events = []
    fake = SimpleNamespace(plan=SimpleNamespace(amendment3={}), journal=ResultJournal(tmp_path / "j.jsonl"),
                           _control_event=lambda *a, **k: events.append((a, k)))
    result = _result()
    result.cpu_seconds, result.cpu_limit_s = 12.3456, 100.0
    assert CampaignScheduler._journal_extra(fake, result) == {"cpu_s": 12.346, "cpu_limit_s": 100.0}
    assert CampaignScheduler._journal_extra(fake, _result()) is None  # no CPU seconds (surrogate, wall pools)
    legacy = SimpleNamespace(plan=SimpleNamespace(amendment3=None))
    assert CampaignScheduler._journal_extra(legacy, result) is None
    task = SimpleNamespace(run_key="nca/Walker-v0/grid_5/seed_0", eval_index=4, ppo_k=1)
    CampaignScheduler._note_cpu_timeout(fake, task, _result("infra_failure: worker crashed", completed=False))
    assert events == []
    CampaignScheduler._note_cpu_timeout(fake, task, _result(TIMEOUT_REASON, completed=False))
    (args, kwargs), = events
    assert args[0] == "cpu_timeout" and kwargs["priority"] == "high" and "disclosed" in " ".join(args[2])
    CampaignScheduler._note_cpu_timeout(legacy, task, _result(TIMEOUT_REASON, completed=False))  # no-op
    for key, reason in ((task.run_key, TIMEOUT_REASON), (task.run_key, TIMEOUT_REASON), ("other", TIMEOUT_REASON),
                        (task.run_key, "infra_failure: worker crashed")):
        fake.journal.append_task(SimpleNamespace(run_key=key, generation=0, genome_id=0, eval_index=0, ppo_k=0),
                                 _result(reason, completed=False), "h")
    assert CampaignScheduler._cpu_timeouts_of(fake, task.run_key) == 2
    assert "cpu_timeout" in events_mod.TAGS


def test_s6_the_projection_uses_the_workers_the_governor_lets_run():
    """S6: 2 workers 09:00-23:00, the night count otherwise, minus the rest share; the pool size without a governor."""
    settings = dict(localcfg.GOVERNOR_DEFAULTS, enabled=True)
    governor = Governor(settings, workers=8, physical_cores=8)  # night: 8 - 2 = 6
    average, words = runtime.governed_workers(SimpleNamespace(affinity_plan=SimpleNamespace(n_workers=8),
                                                              governor=governor))
    assert average == pytest.approx((2 * 840 + 6 * 600) / 1440 * 120 / 130)
    assert "2 day / 6 night" in words
    assert runtime.governed_workers(SimpleNamespace(affinity_plan=SimpleNamespace(n_workers=8),
                                                    governor=None)) == (8.0, "pool size (no governor)")
    a, b = {"seconds_per_million_steps": {"Walker-v0|5": {"mean": 1}}}, {"seconds_per_million_steps": {}}
    assert runtime.throughput_sha256(a) != runtime.throughput_sha256(b) == runtime.throughput_sha256(dict(b))


# --- B2: stop-oa never touches a campaign that is not an A3 campaign of this machine -------------------------

A2_SCHEDULER = "/home/lab/EvoGym_Project/.venv/bin/python -m evodevo.campaign --config campaign_a2.yaml --resume a2-production"


def test_b2_schedulers_and_launchers_of_other_campaigns_are_foreign():
    """B2: an a2 scheduler and run_campaign.sh are foreign; the A3 scheduler, its launcher and ctl are not."""
    table = [
        {"pid": 101, "ppid": 1, "pgid": 101, "command": A2_SCHEDULER},
        {"pid": 102, "ppid": 1, "pgid": 102, "command": "bash scripts/campaign/run_campaign.sh --config campaign_a2.yaml"},
        {"pid": 103, "ppid": 101, "pgid": 101, "command": "python -c from multiprocessing.spawn import spawn_main"},
        {"pid": 201, "ppid": 1, "pgid": 200, "command": "python -m evodevo.campaign --campaign-id a3-msi"},
        {"pid": 202, "ppid": 1, "pgid": 200, "command": "bash scripts/campaign/run_a3_campaign.sh --profile linux"},
        {"pid": 203, "ppid": 1, "pgid": 203, "command": "python -m evodevo.campaign.ctl stop-oa"},
        {"pid": 204, "ppid": 1, "pgid": 204, "command": "python -m evodevo.campaign.watchdog --legacy"},
    ]
    foreign = ctl.foreign_campaign_processes(table, {201}, {200})
    assert [pid for pid, _command in foreign] == [101, 102]
    assert ctl.foreign_campaign_processes(table, {201}, {200}, alive=lambda pid: pid != 101) == [(102, table[1]["command"])]
    assert ctl.foreign_campaign_processes(table, {201, 101}, {200}, exclude={102}) == []


@pytest.mark.parametrize("windows", [True, False])
def test_b2_venv_shim_requires_windows_ancestry_and_identical_arguments(monkeypatch, windows):
    monkeypatch.setattr(ctl.platform_base, "is_windows", lambda: windows)
    arguments = "-m evodevo.campaign --config rehearsal.yaml --campaign-id rehearsal-a3-msi --rehearsal"
    table = [
        {"pid": 100, "ppid": 1, "pgid": None, "command": '"C:\\venv\\python.exe" ' + arguments},
        {"pid": 101, "ppid": 100, "pgid": None, "command": '"C:\\native\\python.exe" ' + arguments},
        {"pid": 200, "ppid": 1, "pgid": None, "command": "python " + arguments},
        {"pid": 300, "ppid": 1, "pgid": None, "command": A2_SCHEDULER},
        {"pid": 301, "ppid": 300, "pgid": None, "command": "python " + arguments},
        {"pid": 400, "ppid": 1, "pgid": None, "command": "bash scripts/campaign/run_campaign.sh"},
    ]
    foreign = ctl.foreign_campaign_processes(table, {101, 301}, set())
    assert [pid for pid, _ in foreign] == ([200, 300, 400] if windows else [100, 200, 300, 400])


def test_b2_stop_oa_refuses_and_ends_nothing_while_an_a2_campaign_runs(tmp_path, notify_config):
    """B2: with a live non-A3 scheduler, stop-oa exits 2, ends nothing and changes no intent."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        root = _campaign(tmp_path, "a3-msi", launch={"campaign_id": "a3-msi"})
        intent_mod.update(root, intent=intent_mod.RUNNING, by="t", command="start")
        table = [{"pid": child.pid, "ppid": 1, "pgid": child.pid, "command": A2_SCHEDULER}]
        ended = []
        code, lines, sent = _ctl(tmp_path, "stop-oa", table=lambda: table, end=ended.append)
        assert code == 2 and ended == [] and lines[-1].startswith("REFUSED: a campaign that is not")
        assert intent_mod.read(root)["intent"] == intent_mod.RUNNING
        assert sent and sent[-1]["priority"] == "high" and "REFUSED" in sent[-1]["title"]
    finally:
        child.kill()
        child.wait()


def test_b2_stop_oa_is_refused_on_the_lab(tmp_path, monkeypatch):
    """B2: machine_id lab refuses stop-oa before anything is listed or stopped."""
    path = tmp_path / "local.yaml"
    path.write_text("machine_id: lab\nntfy_topic_url: http://127.0.0.1:9/lab-alerts\ntimezone: Asia/Kolkata\n")
    monkeypatch.setenv("EVODEVO_NOTIFY_CONFIG", str(path))
    root = _campaign(tmp_path, "a3-lab", launch={"campaign_id": "a3-lab"})
    intent_mod.update(root, intent=intent_mod.RUNNING, by="t", command="start")
    listed = []
    code, lines, _sent = _ctl(tmp_path, "stop-oa", table=lambda: listed.append(1) or [])
    assert code == 2 and listed == [] and "the lab never needs OA mode" in lines[-1]
    assert intent_mod.read(root)["intent"] == intent_mod.RUNNING


# --- S2: SAFE FOR OA only when the Task Scheduler says the bridge stopped ---------------------------------------

def test_s2_the_bridge_task_state_is_asked_of_the_task_scheduler():
    """S2: Running then Ready -> stopped; always Running, or unreadable -> still running (never SAFE on a guess)."""
    states = iter(["Running", "Running", "Ready"])
    run = lambda *a, **k: SimpleNamespace(returncode=0, stdout=next(states) + "\n")  # noqa: E731
    assert ctl.bridge_task_running(run=run, sleep=lambda s: None, windows=True, wait_s=60) is False
    always = lambda *a, **k: SimpleNamespace(returncode=0, stdout="Running\n")  # noqa: E731
    assert ctl.bridge_task_running(run=always, sleep=lambda s: None, windows=True, wait_s=0) is True
    broken = lambda *a, **k: SimpleNamespace(returncode=1, stdout="")  # noqa: E731
    assert ctl.bridge_task_running(run=broken, sleep=lambda s: None, windows=True, wait_s=0) is True
    assert ctl.bridge_task_running(run=broken, windows=False) is False


def test_s2_stop_oa_says_not_safe_while_the_bridge_task_still_runs(tmp_path, notify_config, monkeypatch):
    """S2: /End "succeeded" but the SYSTEM bridge still runs (invisible in the process list): NOT SAFE."""
    monkeypatch.setattr(ctl, "bridge_task", lambda action, **k: f"temperature bridge: scheduled task '{ctl.BRIDGE_TASK}' stopped")
    monkeypatch.setattr(ctl, "bridge_task_running", lambda **k: True)
    code, lines, _sent = _ctl(tmp_path, "stop-oa", table=lambda: [])
    assert code == 1 and lines[-1].startswith("NOT SAFE FOR OA") and ctl.BRIDGE_TASK in lines[-1]
    monkeypatch.setattr(ctl, "bridge_task_running", lambda **k: False)
    code, lines, _sent = _ctl(tmp_path, "stop-oa", table=lambda: [])
    assert code == 0 and lines[-1] == "SAFE FOR OA: no EvoDevo processes running"


def test_s2_a_windows_launch_starts_the_bridge_task(tmp_path, monkeypatch, launch_env):
    """S2: the sensors task has no logon trigger; launch-windows (every launch and relaunch) runs it."""
    started = []
    monkeypatch.setattr(ctl, "bridge_task", lambda action, **k: started.append(action) or "temperature bridge: started")
    outputs = []
    code = a3_launch.launch_windows(_launch_args(tmp_path), python="py", start=launch_env["starter"],
                                    run=launch_env["runner"], out=outputs.append, sleep=lambda s: None)
    assert code == 0, outputs
    assert started == ["run"] and "temperature bridge: started" in outputs


# --- S3: Windows orphans and the Job Object -------------------------------------------------------------------

def test_s3_an_orphaned_windows_worker_is_found_by_its_parent_pid():
    """S3: no process groups on Windows: a spawn worker naming a recorded scheduler pid is ours."""
    table = [{"pid": 202, "ppid": 77, "pgid": None,
              "command": "C:\\evodevo\\.venv\\Scripts\\python.exe -c \"from multiprocessing.spawn import spawn_main; "
                         "spawn_main(parent_pid=77, pipe_handle=500)\" --multiprocessing-fork"},
             {"pid": 203, "ppid": 1, "pgid": None,
              "command": "python.exe -c \"from multiprocessing.spawn import spawn_main; spawn_main(parent_pid=999)\" "
                         "--multiprocessing-fork"}]
    found = ctl.our_processes(table, groups=[77])
    assert sorted(found) == [202] and found[202][1] == "worker of scheduler 77"


def test_s3_an_a3_scheduler_refuses_to_run_outside_its_job_object():
    """S3: job_refusal for an A3 plan whose Job Object could not be applied; nothing for legacy plans."""
    a3, legacy = SimpleNamespace(amendment3={}), SimpleNamespace(amendment3=None)
    assert "could not be applied (OSError: nested)" in job_refusal({"applied": False, "reason": "OSError: nested"}, a3)
    assert job_refusal({"applied": True}, a3) is None and job_refusal(None, legacy) is None


# --- S5: one campaign at a time on a laptop ------------------------------------------------------------------

def test_s5_launch_windows_refuses_while_another_a3_campaign_runs(tmp_path, launch_env):
    """S5: c-win is refused while a3-msi's scheduler is alive; a dead one does not count."""
    from evodevo.platform import process
    for name, ident in (("a3-msi", process.process_group_id()), ("a3-old", 99999999)):
        (tmp_path / "campaigns" / name).mkdir(parents=True)
        (tmp_path / "campaigns" / name / "scheduler.pgid").write_text(f"{ident}\n")
    assert a3_launch.other_live_schedulers(str(tmp_path / "campaigns"), "c-win") == \
        [("a3-msi", process.process_group_id())]
    outputs = []
    code = a3_launch.launch_windows(_launch_args(tmp_path), python="py", start=launch_env["starter"],
                                    run=launch_env["runner"], out=outputs.append, sleep=lambda s: None)
    assert code == 1 and launch_env["start"] == []
    assert any("campaign a3-msi is running on this machine" in line for line in outputs)


# --- S9 / N3 / N5: the fleet check ------------------------------------------------------------------------------

class StubNtfy:
    def __init__(self, beats=(), fail=None):
        self.beats, self.fail, self.posts = list(beats), fail, []

    def poll(self, topic, since):
        if self.fail:
            raise self.fail
        messages = [{"event": "message", "time": b["ts"], "message": json.dumps(b)} for b in self.beats]
        return messages[-1:] if since == "latest" else messages

    def post(self, topic, **kwargs):
        self.posts.append(kwargs)


def _beat(campaign, state, ts, intent="RUNNING", **extra):
    return {"format": fleet.FORMAT, "machine_id": "msi", "campaign_id": campaign, "state": state, "intent": intent,
            "ts": ts, "state_since": ts, "trainings_24h": 5, **extra}


def test_s9_a_finished_campaign_cannot_hide_a_silent_one_on_the_same_machine(tmp_path):
    """S9: a3-msi-r2's newest beat is COMPLETE; a3-msi's last beat (RUNNING) is 3 h old: a silence alert for a3-msi."""
    now = 1796473800.0
    client = StubNtfy([_beat("a3-msi", "RUNNING", now - 3 * 3600 + 60), _beat("a3-msi-r2", "COMPLETE", now - 600)])
    env = {"HB_TOPIC_MSI": "hb-msi", "FLEET_TOPIC": "fleet"}
    state = tmp_path / "state.json"
    lines = []
    assert fleet.run("check", env, now=now, client=client, state_path=str(state), out=lines.append) == 0
    titles = [p["title"] for p in client.posts]
    assert titles == ["[fleet] msi:a3-msi: no heartbeat for 3.0 h while the intent was RUNNING"], titles
    assert any(line.startswith("  also a3-msi: RUNNING") for line in lines)
    recorded = json.loads(state.read_text())["machines"]["msi"]["campaigns"]
    assert sorted(recorded) == ["a3-msi", "a3-msi-r2"]
    later = StubNtfy([])  # the old beat aged out of ntfy's cache: judged from the state file
    fleet.run("check", env, now=now + 7 * 3600, client=later, state_path=str(state), out=lambda line: None)
    assert later.posts and "a3-msi" in later.posts[0]["title"]


def test_n3_an_incomplete_http_read_is_a_failed_poll_not_a_crash(tmp_path):
    """N3: http.client.IncompleteRead (not an OSError) is handled like any failed poll."""
    client = StubNtfy(fail=http.client.IncompleteRead(b"partial"))
    lines = []
    code = fleet.run("summary", {"HB_TOPIC_MSI": "hb"}, now=1e9, client=client, out=lines.append)
    assert code == 0 and any("msi: no heartbeat seen (since=latest failed (IncompleteRead" in line for line in lines)


def test_n5_launching_beats_raise_an_alert_after_an_hour():
    """N5: a campaign stuck in LAUNCHING for over an hour is alerted; within the hour it is not."""
    now = 1796473800.0
    young = _beat("a3-acer", "LAUNCHING", now - 600, intent=None, state_since=now - 1800)
    old = dict(young, state_since=now - 2 * 3600)
    assert [k for k, _t in fleet.conditions("acer", young, now)] == []
    assert [k for k, _t in fleet.conditions("acer", old, now)] == ["launching"]


def test_n5_the_watchdog_says_launching_when_the_scheduler_never_starts(tmp_path):
    """N5: a stateless beat is held for 10 min, then sent as LAUNCHING (state_since = the first tick)."""
    root = tmp_path / "camp"
    root.mkdir()
    clock = Clock(NOW)
    dog, beats, _sent = _beating_dog(tmp_path, clock, root=root)
    assert dog.maybe_heartbeat(NOW) is False and beats == []
    assert dog.maybe_heartbeat(NOW + 300) is False and beats == []
    assert dog.maybe_heartbeat(NOW + 601) is True
    assert beats[-1]["state"] == "LAUNCHING" and beats[-1]["state_since"] == NOW


def test_n4_a_hanging_heartbeat_post_never_stalls_the_watchdog(tmp_path, monkeypatch):
    """N4: a post that does not return within the timeout is a failed attempt (retried later), not a hang."""
    monkeypatch.setattr(watchdog_mod, "HEARTBEAT_POST_TIMEOUT_S", 0.2)
    with pytest.raises(TimeoutError):
        watchdog_mod._call_with_timeout(lambda: time.sleep(5), 0.2)
    assert watchdog_mod._call_with_timeout(lambda: 7, 1.0) == 7
    from tests.campaign.test_a3_watchdog import _fake_campaign
    _fake_campaign(tmp_path / "camp", heartbeat=NOW - 5)
    dog, _beats, _sent = _beating_dog(tmp_path, Clock(NOW))
    dog.heartbeat_sender = lambda config, payload: time.sleep(5)
    started = time.monotonic()
    assert dog.maybe_heartbeat(NOW) is False and time.monotonic() - started < 3
    assert "did not return" in dog.state["last_heartbeat_error"]["error"]


# --- S10 / S11: an unreadable intent, and durable state files --------------------------------------------------

class FakePool:
    def worker_activity(self):
        return [(11, True), (12, True)]


def test_s10_an_unreadable_intent_keeps_the_owners_freeze(tmp_path):
    """S10: intent.json present but unreadable this poll: the applied freeze stays; read_checked says so."""
    suspended = []
    control = RunControl(tmp_path, workers=2, suspend=lambda pid: suspended.append(pid) or True,
                         resume=lambda pid: suspended.remove(pid) or True)
    control.attach_pool(FakePool())
    intent_mod.update(tmp_path, intent=intent_mod.FROZEN, by="t", command="freeze")
    assert control.apply_once()["mode"] == "frozen" and sorted(suspended) == [11, 12]
    (tmp_path / intent_mod.INTENT_FILE).write_text("{ torn")
    assert intent_mod.read_checked(tmp_path) == (None, False)
    assert control.apply_once()["mode"] == "frozen" and sorted(suspended) == [11, 12]
    assert any("unreadable" in e for e in control.errors)
    assert intent_mod.read_checked(tmp_path / "none") == (None, True)


def test_s10_a_starting_scheduler_never_overwrites_an_unreadable_intent(tmp_path):
    """S10: _intent_at_start leaves an unreadable intent.json exactly as it is."""
    (tmp_path / intent_mod.INTENT_FILE).write_text("{ torn")
    CampaignScheduler._intent_at_start(SimpleNamespace(control=object(), root=str(tmp_path)))
    assert (tmp_path / intent_mod.INTENT_FILE).read_text() == "{ torn"
    assert RunControl(tmp_path, workers=1).apply_once()["mode"] == "frozen"


def test_s11_control_state_and_heartbeat_files_are_fsynced(tmp_path, monkeypatch):
    """S11: control_state.json (RunControl) and heartbeat/progress (event stream) are fsynced before the replace."""
    calls = []
    real = platform_files.atomic_write_text
    monkeypatch.setattr(platform_files, "atomic_write_text",
                        lambda path, text, **kw: calls.append((Path(path).name, kw.get("fsync"))) or real(path, text, **kw))
    control = RunControl(tmp_path, workers=1)
    control.apply_once()
    assert ("control_state.json", True) in calls
    synced = []
    monkeypatch.setattr(events_mod.os, "fsync", lambda fd: synced.append(fd))
    events_mod.CampaignEvents._write_json(SimpleNamespace(root=str(tmp_path)), "heartbeat.json", {"ts": 1})
    assert synced and json.loads((tmp_path / "heartbeat.json").read_text()) == {"ts": 1}


# --- S12: a drain at one cutoff with a later unit still to start ------------------------------------------------

def _drained_manifest(e4_status=None, cutoff="2026-12-19T18:00:00+05:30"):
    design = {"format_version": 2, "unit_cutoffs": {"Pusher:g5:s3-4": "2026-12-18T18:00:00+05:30",
                                                    "Walker-v0:g7:s0-2": cutoff}}
    phase_status = {"Pusher:g5:s3-4": {"status": "drained"}}
    if e4_status:
        phase_status["Walker-v0:g7:s0-2"] = {"status": e4_status}
    return {"status": "DRAINED", "plan": {"amendment3": {"design": design, "stop_dispatch_at": "2026-12-18T18:00:00+05:30"}},
            "phase_status": phase_status}


def test_s12_a_later_unit_cutoff_keeps_a_drained_campaign_resumable():
    """S12: lab drained at 12-18, E4 (12-19) not started: resumable until 12-19 18:00 IST, then finished."""
    from evodevo.campaign import amend3
    before = amend3.parse_instant("2026-12-19T09:00:00+05:30").timestamp()
    after = amend3.parse_instant("2026-12-19T19:00:00+05:30").timestamp()
    manifest = _drained_manifest()
    assert runtime.later_cutoff_pending(manifest, before) and not runtime.later_cutoff_pending(manifest, after)
    assert not runtime.later_cutoff_pending(_drained_manifest("complete"), before)
    plan = SimpleNamespace(amendment3=manifest["plan"]["amendment3"])
    assert drained_resume_refusal(manifest, plan, False, before) is None
    assert "past its dispatch cutoff" in drained_resume_refusal(manifest, plan, False, after)
    campaign = SimpleNamespace(status="DRAINED", manifest=manifest)
    assert ctl.later_work(campaign, before) and not ctl.later_work(campaign, after)


def test_s12_autoresume_relaunches_a_drained_lab_campaign_whose_e4_may_still_start(tmp_path, notify_config, monkeypatch):
    """S12: auto-resume relaunches the DRAINED campaign (intent RUNNING, scheduler gone) while E4's cutoff is ahead."""
    from evodevo.campaign import amend3
    root = _campaign(tmp_path, "a3-lab", status="DRAINED",
                     launch={"campaign_id": "a3-lab", "relaunch_argv": [sys.executable, "-c", "pass"]})
    manifest = json.loads((root / "manifest.json").read_text())
    manifest.update(_drained_manifest())
    (root / "manifest.json").write_text(json.dumps(manifest))
    intent_mod.update(root, intent=intent_mod.RUNNING, by="t", command="start")
    monkeypatch.setattr(ctl.time, "time", lambda: amend3.parse_instant("2026-12-19T09:00:00+05:30").timestamp())
    launched = []
    code, lines, _sent = _ctl(tmp_path, "autoresume", start=lambda argv, **k: launched.append(argv) or 1)
    assert launched and launched[0][:2] == [sys.executable, "-c"], lines


# --- S13: the lab's legacy watch runs from its own clone --------------------------------------------------------

def test_s13_the_legacy_watch_refuses_a_campaign_inside_its_own_checkout(tmp_path, monkeypatch):
    """S13: --legacy on a campaign directory inside this checkout is refused; outside it is allowed."""
    inside, outside = tmp_path / "repo" / "results" / "campaign" / "a2-production", tmp_path / "elsewhere"
    inside.mkdir(parents=True)
    outside.mkdir()
    assert watchdog_mod.legacy_same_checkout(inside, tmp_path / "repo")
    assert not watchdog_mod.legacy_same_checkout(outside, tmp_path / "repo")
    monkeypatch.setattr(watchdog_mod, "REPO_ROOT", tmp_path / "repo")
    local = tmp_path / "l.yaml"
    local.write_text("machine_id: lab\nntfy_topic_url: http://127.0.0.1:9/x\n")
    with pytest.raises(SystemExit) as exit_info:
        watchdog_mod.main(["--campaign-dir", str(inside), "--local-config", str(local), "--legacy", "--summary-now"])
    assert exit_info.value.code == 2


# --- N2 / N8 ------------------------------------------------------------------------------------------------------

def test_n2_gitattributes_forces_lf_for_every_suffix_hashed_as_text():
    """N2: .gitattributes, LF_FORCED_PATTERNS and TEXT_SUFFIXES list the same suffixes."""
    patterns = {line.split()[0] for line in (REPO / ".gitattributes").read_text().splitlines()
                if line.strip() and not line.startswith("#") and "eol=lf" in line}
    assert patterns == set(hashing.LF_FORCED_PATTERNS)
    assert {p.lstrip("*") for p in patterns} == set(hashing.TEXT_SUFFIXES)


def test_n8_process_pool_executor_still_keeps_its_workers_in_processes():
    """N8: abort_ppo relies on ProcessPoolExecutor._processes (CPython 3.10); fail loudly if an upgrade renames it."""
    with concurrent.futures.ProcessPoolExecutor(1) as executor:
        assert executor.submit(abs, -1).result(timeout=60) == 1
        assert isinstance(getattr(executor, "_processes", None), dict) and executor._processes
