"""F3 run control, unit level: the intent state machine and its record, idempotent
ctl commands, the auto-resume decision table, RunControl's freeze and worker cap
(fake pool), the dispatch gate, active-time stall detection and the watchdog's
sleep/reboot notices (fake clocks), process classification for stop-oa, relaunch
commands per launcher profile, and the launcher hooks."""
import json
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from evodevo.campaign import ctl, intent
from evodevo.campaign import events as events_mod
from evodevo.campaign.runcontrol import ActiveClock, RunControl
from evodevo.campaign.watchdog import Watchdog

REPO = Path(__file__).resolve().parents[2]


def _campaign(tmp_path, name="c1", status="running", a3=True, launch=None, workers=4):
    root = tmp_path / "campaigns" / name
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({
        "campaign_id": name, "status": status, "worker_slots": {"n_workers": workers},
        "plan": {"amendment3": {"cache_enabled": True}} if a3 else {"phases": []}}))
    if launch is not None:
        (root / "launch_context.json").write_text(json.dumps(launch))
    return root


def _ctl(tmp_path, *argv, **options):
    lines, sent = [], []
    options.setdefault("publish", lambda url, **kw: sent.append(kw))
    options.setdefault("sleep", lambda s: None)
    options.setdefault("relaunch_wait_s", 1.0)
    code = ctl.main([argv[0], "--output-root", str(tmp_path / "campaigns"), *argv[1:]], out=lines.append, **options)
    return code, lines, sent


@pytest.fixture
def notify_config(tmp_path, monkeypatch):
    path = tmp_path / "local.yaml"
    path.write_text("machine_id: msi\nntfy:\n  server: http://127.0.0.1:9\n  topic: t\ntimezone: Asia/Kolkata\n")
    monkeypatch.setenv("EVODEVO_NOTIFY_CONFIG", str(path))
    return path


# --- intent record ----------------------------------------------------------------------------------

def test_intent_updates_are_compare_and_set_and_logged(tmp_path):
    d = tmp_path / "camp"
    assert intent.read(d) is None
    before, after, changed = intent.update(d, intent=intent.RUNNING, by="a", command="start", now=1.0)
    assert before is None and changed and after["revision"] == 1 and after["intent"] == "RUNNING"
    _b, after2, changed = intent.update(d, intent=intent.FROZEN, until=50.0, by="b", command="freeze", reason="x",
                                        now=2.0)
    assert changed and after2["revision"] == 2 and after2["until"] == 50.0 and after2["previous"] == "RUNNING"
    # unchanged: no new revision, but the attempt is logged
    _b, same, changed = intent.update(d, intent=intent.FROZEN, by="b", command="freeze", now=3.0)
    assert not changed and same["revision"] == 2
    # conditional writes that do not apply are not logged
    assert intent.update(d, intent=intent.CRASHED, by="w", command="gone", expect_revision=1)[2] is False
    assert intent.update(d, intent=intent.CRASHED, by="w", command="gone", only_from=(intent.RUNNING,))[2] is False
    # leaving FROZEN clears until
    _b, running, _ = intent.update(d, intent=intent.RUNNING, by="c", command="resume", now=4.0)
    assert running["until"] is None and running["revision"] == 3
    log = intent.read_log(d)
    assert [(r["command"], r["from"], r["to"], r["changed"]) for r in log] == [
        ("start", None, "RUNNING", True), ("freeze", "RUNNING", "FROZEN", True),
        ("freeze", "FROZEN", "FROZEN", False), ("resume", "FROZEN", "RUNNING", True)]
    assert log[1]["reason"] == "x" and log[1]["by"] == "b"
    with pytest.raises(ValueError):
        intent.update(d, intent="PAUSED", by="x", command="x")


def test_intent_updates_from_many_threads_never_lose_a_revision(tmp_path):
    d = tmp_path / "camp"
    intent.update(d, intent=intent.RUNNING, by="a", command="start")
    caps = list(range(1, 41))
    threads = [threading.Thread(target=lambda c=c: intent.update(d, worker_cap=c, by="t", command="light"))
               for c in caps]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert intent.read(d)["revision"] == 1 + len(caps)
    assert len(intent.read_log(d)) == 1 + len(caps)


def test_who_names_user_host_and_tool():
    text = intent.who("ctl")
    assert "@" in text and text.endswith("(ctl)")


@pytest.mark.parametrize("text, seconds", [("90m", 5400), ("2h", 7200), ("1h30m", 5400), ("1d", 86400),
                                           ("45s", 45), ("30", 1800), ("1.5h", 5400)])
def test_durations(text, seconds):
    assert ctl.parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "soon", "0m", "-5m", "2x"])
def test_bad_durations_are_refused(text):
    with pytest.raises(ctl.CtlError):
        ctl.parse_duration(text)


# --- auto-resume decision table ---------------------------------------------------------------------

NOW = 1_000_000.0


@pytest.mark.parametrize("record, status, alive, recent, action", [
    (None, "running", False, 0, "nothing"),
    ({"intent": "RUNNING"}, "running", True, 0, "nothing"),
    ({"intent": "RUNNING"}, "running", False, 0, "relaunch"),
    ({"intent": "RUNNING"}, "stopped", False, 0, "relaunch"),
    ({"intent": "RUNNING"}, "complete", False, 0, "nothing"),
    ({"intent": "RUNNING"}, "DRAINED", False, 0, "nothing"),
    ({"intent": "CRASHED"}, "running", False, 0, "relaunch"),
    ({"intent": "CRASHED"}, "running", True, 0, "nothing"),
    ({"intent": "FROZEN", "until": None}, "running", True, 0, "nothing"),
    ({"intent": "FROZEN", "until": None}, "running", False, 0, "nothing"),
    ({"intent": "FROZEN", "until": NOW + 60}, "running", False, 0, "nothing"),
    ({"intent": "FROZEN", "until": NOW - 60}, "running", True, 0, "unfreeze"),
    ({"intent": "FROZEN", "until": NOW - 60}, "running", False, 0, "relaunch"),
    ({"intent": "STOPPED_BY_OWNER"}, "stopped", False, 0, "nothing"),
    ({"intent": "STOPPED_OA"}, "stopped", False, 0, "nothing"),
    ({"intent": "DRAINED_BY_OWNER"}, "stopped", False, 0, "nothing"),
    ({"intent": "RUNNING"}, "running", False, 3, "gave_up"),
    ({"intent": "CRASHED"}, "running", False, 2, "relaunch"),
])
def test_autoresume_decisions(record, status, alive, recent, action):
    assert ctl.autoresume_decision(record, status, alive, NOW, recent)[0] == action


# --- ctl commands without a running scheduler -------------------------------------------------------

def test_commands_refuse_legacy_and_missing_campaigns(tmp_path):
    _campaign(tmp_path, "old", a3=False)
    code, _lines, _sent = _ctl(tmp_path, "freeze", "--campaign-id", "old")
    assert code == 2
    assert _ctl(tmp_path, "freeze", "--campaign-id", "nope")[0] == 2
    assert _ctl(tmp_path, "status")[0] == 2  # no unfinished A3 campaign to pick


def test_freeze_resume_light_normal_are_idempotent_and_notify(tmp_path, notify_config, capsys):
    root = _campaign(tmp_path)
    intent.update(root, intent=intent.RUNNING, by="scheduler", command="scheduler start")
    code, lines, sent = _ctl(tmp_path, "freeze", "--for", "2h", "--reason", "lecture")
    assert code == 0 and lines[-1].startswith("c1: FROZEN until ") and "scheduler is not running" in lines[-1]
    record = intent.read(root)
    assert record["intent"] == "FROZEN" and record["until"] > time.time() + 7000 and record["reason"] == "lecture"
    assert sent[-1]["title"].startswith("[msi] c1: freeze: FROZEN") and "why: lecture" in sent[-1]["body"]
    code, lines, sent = _ctl(tmp_path, "freeze", "--for", "2h")
    assert code == 0 and intent.read(root)["revision"] == record["revision"] + 1  # a new until is a change
    code, lines, sent = _ctl(tmp_path, "light", "--workers", "2")
    assert code == 0 and intent.read(root)["worker_cap"] == 2 and "applies when the scheduler starts" in lines[-1]
    code, lines, sent = _ctl(tmp_path, "light", "--workers", "2")
    assert code == 0 and "(unchanged)" in lines[-1] and sent[-1]["title"].endswith("(no change)")
    assert _ctl(tmp_path, "light", "--workers", "9")[0] == 2  # more than the campaign's 4 workers
    assert _ctl(tmp_path, "light")[0] == 0 and intent.read(root)["worker_cap"] == 2  # default: half of 4
    assert _ctl(tmp_path, "normal")[0] == 0 and intent.read(root)["worker_cap"] is None
    events = [json.loads(line) for line in (root / "events.jsonl").read_text().splitlines()]
    assert events and all(e["kind"] == "control" and e["source"] == "ctl" for e in events)
    log = intent.read_log(root)
    assert all("(ctl)" in row["by"] for row in log[1:])


def test_drain_and_stop_on_a_stopped_campaign_change_only_the_intent(tmp_path, notify_config):
    root = _campaign(tmp_path, status="stopped")
    intent.update(root, intent=intent.RUNNING, by="scheduler", command="scheduler start")
    code, lines, _ = _ctl(tmp_path, "drain")
    assert code == 0 and intent.read(root)["intent"] == "DRAINED_BY_OWNER" and "nothing to drain" in lines[-1]
    code, lines, _ = _ctl(tmp_path, "stop")
    assert code == 0 and intent.read(root)["intent"] == "STOPPED_BY_OWNER" and "was not running" in lines[-1]
    revision = intent.read(root)["revision"]
    code, lines, _ = _ctl(tmp_path, "stop")
    assert code == 0 and "(unchanged)" in lines[-1] and intent.read(root)["revision"] == revision
    code, lines, _ = _ctl(tmp_path, "drain")
    assert code == 0 and "(unchanged)" in lines[-1] and intent.read(root)["intent"] == "STOPPED_BY_OWNER"
    assert _ctl(tmp_path, "freeze")[0] == 2  # nothing to freeze once stopped


def test_complete_campaigns_refuse_changes(tmp_path, notify_config):
    _campaign(tmp_path, status="complete")
    for command in ("freeze", "resume", "light", "normal"):
        assert _ctl(tmp_path, command, "--campaign-id", "c1")[0] == 2
    assert _ctl(tmp_path, "drain", "--campaign-id", "c1")[0] == 0  # nothing to do, not an error


def test_status_prints_intent_scheduler_and_autoresume(tmp_path, notify_config):
    root = _campaign(tmp_path)
    intent.update(root, intent=intent.FROZEN, until=time.time() + 600, by="me", command="freeze", reason="oa soon")
    code, lines, sent = _ctl(tmp_path, "status", table=lambda: [])
    text = "\n".join(lines)
    assert code == 0 and sent == []  # status changes nothing and notifies nobody
    for needle in ("Intent: FROZEN until", "Scheduler: not running", "Auto-resume would: nothing (frozen until",
                   "why: oa soon"):
        assert needle in text, (needle, text)


def test_autoresume_relaunches_running_or_crashed_and_gives_up_after_three(tmp_path, notify_config):
    root = _campaign(tmp_path, launch={"campaign_id": "c1", "relaunch_argv": ["true"], "workers": 4})
    intent.update(root, intent=intent.CRASHED, by="watchdog", command="scheduler gone")
    started = []
    code, lines, sent = _ctl(tmp_path, "autoresume", start=lambda argv, **kw: started.append(argv) or 1,
                             )
    assert started == [["true"]] and code == 1  # the fake launcher never brings a scheduler up
    assert intent.read(root)["intent"] == "RUNNING"
    assert any("relaunch FAILED" in s["title"] for s in sent)


def test_autoresume_gives_up_and_says_so_once(tmp_path, notify_config):
    root = _campaign(tmp_path, launch={"campaign_id": "c1", "relaunch_argv": ["true"]})
    intent.update(root, intent=intent.RUNNING, by="scheduler", command="scheduler start")
    (root / ctl.AUTORESUME_FILE).write_text(json.dumps({"attempts": [time.time() - 60] * 3}))
    code, lines, sent = _ctl(tmp_path, "autoresume", start=lambda *a, **k: pytest.fail("must not relaunch"))
    assert code == 0 and "gave_up" in lines[0] and [s["priority"] for s in sent] == ["high"]
    code, lines, sent = _ctl(tmp_path, "autoresume", start=lambda *a, **k: pytest.fail("must not relaunch"))
    assert sent == []  # said once


def test_autoresume_ends_an_expired_freeze_of_a_running_scheduler(tmp_path, notify_config, monkeypatch):
    root = _campaign(tmp_path)
    intent.update(root, intent=intent.FROZEN, until=time.time() - 5, by="me", command="freeze")
    monkeypatch.setattr(ctl, "scheduler_pid", lambda campaign, table=None: 4242)
    code, lines, sent = _ctl(tmp_path, "autoresume", start=lambda *a, **k: pytest.fail("must not relaunch"))
    assert code == 0 and intent.read(root)["intent"] == "RUNNING" and "unfreeze" in lines[0]


def test_drain_or_stop_in_progress_refuses_freeze_and_resume(tmp_path, notify_config, monkeypatch):
    root = _campaign(tmp_path)
    intent.update(root, intent=intent.DRAINED_BY_OWNER, by="me", command="drain")
    (root / "control_state.json").write_text(json.dumps({"revision": 1, "mode": "draining"}))
    monkeypatch.setattr(ctl, "scheduler_pid", lambda campaign, table=None: 4242)
    assert _ctl(tmp_path, "resume")[0] == 2
    assert _ctl(tmp_path, "freeze")[0] == 2


# --- RunControl with a fake pool ---------------------------------------------------------------------

class FakePool:
    def __init__(self, busy):
        self.busy = dict(busy)  # pid -> busy

    def worker_activity(self):
        return sorted(self.busy.items())


class Signals:
    def __init__(self, pool=None, on_suspend=None):
        self.stopped, self.calls, self.pool, self.on_suspend = set(), [], pool, on_suspend

    def suspend(self, pid):
        self.calls.append(("stop", pid))
        self.stopped.add(pid)
        if self.on_suspend:
            self.on_suspend(pid)
        return True

    def resume(self, pid):
        self.calls.append(("cont", pid))
        self.stopped.discard(pid)
        return True


def _control(tmp_path, pool, signals, **kwargs):
    control = RunControl(tmp_path, workers=len(pool.busy), suspend=signals.suspend, resume=signals.resume, **kwargs)
    control.attach_pool(pool)
    return control


def test_freeze_suspends_every_worker_and_resume_releases_them(tmp_path):
    pool, signals = FakePool({11: True, 12: False, 13: True}), Signals()
    control = _control(tmp_path, pool, signals)
    intent.update(tmp_path, intent=intent.FROZEN, by="t", command="freeze")
    state = control.apply_once()
    assert signals.stopped == {11, 12, 13} and state["mode"] == "frozen" and state["dispatch"] == "paused"
    assert control.apply_once()["suspended_pids"] == [11, 12, 13]  # idempotent: no second SIGSTOP
    assert [c for c in signals.calls if c[0] == "stop"] == [("stop", 11), ("stop", 12), ("stop", 13)]
    intent.update(tmp_path, intent=intent.RUNNING, by="t", command="resume")
    assert control.apply_once()["mode"] == "running" and signals.stopped == set()
    saved = json.loads((tmp_path / "control_state.json").read_text())
    assert saved["revision"] == intent.read(tmp_path)["revision"] and saved["mode"] == "running"


def test_the_cap_suspends_only_busy_workers_and_resumes_waiting_ones_first(tmp_path):
    pool, signals = FakePool({11: True, 12: True, 13: True, 14: False}), Signals()
    control = _control(tmp_path, pool, signals)
    intent.update(tmp_path, intent=intent.RUNNING, worker_cap=1, by="t", command="light")
    control.apply_once()
    assert signals.stopped == {12, 13}  # the idle worker 14 is never suspended
    pool.busy[11] = False  # the running training finished
    control.apply_once()
    assert signals.stopped == {13}  # a frozen one runs again before anything new
    assert control.gate(inflight=2) is False and control.gate(inflight=0) is True
    intent.update(tmp_path, worker_cap=None, by="t", command="normal")
    control.apply_once()
    assert signals.stopped == set() and control.gate(inflight=50) is True


def test_a_worker_that_went_idle_while_being_suspended_is_resumed_at_once(tmp_path):
    pool = FakePool({11: True, 12: True})
    signals = Signals(on_suspend=lambda pid: pool.busy.__setitem__(pid, False))  # finishes just as it is stopped
    control = _control(tmp_path, pool, signals)
    intent.update(tmp_path, intent=intent.RUNNING, worker_cap=1, by="t", command="light")
    control.apply_once()
    assert signals.stopped == set() and ("cont", 12) in signals.calls


def test_drain_and_stop_release_every_worker_and_are_sticky(tmp_path):
    halts = []
    pool, signals = FakePool({11: True, 12: True}), Signals()
    control = _control(tmp_path, pool, signals, on_halt=halts.append)
    intent.update(tmp_path, intent=intent.FROZEN, by="t", command="freeze")
    control.apply_once()
    intent.update(tmp_path, intent=intent.DRAINED_BY_OWNER, by="t", command="drain")
    state = control.apply_once()
    assert signals.stopped == set() and control.drain and state["mode"] == "draining" and halts == ["drain"]
    assert control.gate(inflight=0) is False
    intent.update(tmp_path, intent=intent.RUNNING, by="t", command="resume")
    assert control.apply_once()["mode"] == "draining"  # a drain under way is not undone
    intent.update(tmp_path, intent=intent.STOPPED_BY_OWNER, by="t", command="stop")
    assert control.apply_once()["mode"] == "stopping" and control.should_abort() and halts == ["drain", "stop"]
    control.apply_once()
    assert halts == ["drain", "stop"]  # reported once


def test_an_expired_freeze_is_ended_by_the_scheduler_with_a_notice(tmp_path):
    notices = []
    pool, signals = FakePool({11: True}), Signals()
    control = _control(tmp_path, pool, signals, on_event=lambda *a, **k: notices.append((a, k)))
    intent.update(tmp_path, intent=intent.FROZEN, until=time.time() + 0.2, by="me (ctl)", command="freeze")
    control.apply_once()
    assert signals.stopped == {11}
    time.sleep(0.3)
    control.apply_once()
    record = intent.read(tmp_path)
    assert record["intent"] == "RUNNING" and record["command"] == "freeze expired" and signals.stopped == set()
    assert notices and notices[0][0][0] == "freeze_ended" and notices[0][1]["notify"] is True


def test_the_gate_blocks_while_frozen_with_nothing_in_flight_until_resumed(tmp_path):
    pool, signals = FakePool({11: False}), Signals()
    control = _control(tmp_path, pool, signals, poll_s=0.02)
    intent.update(tmp_path, intent=intent.FROZEN, by="t", command="freeze")
    control.start()
    try:
        assert control.gate(inflight=1) is False  # trainings in flight: the caller waits for results
        result = []
        waiter = threading.Thread(target=lambda: result.append(control.gate(inflight=0)))
        waiter.start()
        time.sleep(0.2)
        assert waiter.is_alive() and result == []
        intent.update(tmp_path, intent=intent.RUNNING, by="t", command="resume")
        waiter.join(5)
        assert result == [True]
    finally:
        control.close()


def test_a_stop_signal_releases_frozen_workers_for_the_grace_period(tmp_path):
    stop = [False]
    pool, signals = FakePool({11: True}), Signals()
    control = _control(tmp_path, pool, signals, should_release=lambda: stop[0])
    intent.update(tmp_path, intent=intent.FROZEN, by="t", command="freeze")
    control.apply_once()
    stop[0] = True
    assert control.apply_once()["mode"] == "stopping (signal)" and signals.stopped == set()


def test_close_resumes_every_suspended_worker(tmp_path):
    pool, signals = FakePool({11: True, 12: False}), Signals()
    control = _control(tmp_path, pool, signals)
    intent.update(tmp_path, intent=intent.FROZEN, by="t", command="freeze")
    control.start()
    assert signals.stopped == {11, 12}
    control.close()
    assert signals.stopped == set()


# --- active time and stalls ----------------------------------------------------------------------------

class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_active_clock_excludes_paused_time_and_gaps():
    clock, paused = Clock(), [False]
    active = ActiveClock(clock, max_step_s=180.0, paused=lambda: paused[0])
    for _ in range(10):
        clock.now += 60
        active.advance()
    assert active.now() == 600
    paused[0] = True
    for _ in range(10):
        clock.now += 60
        active.advance()
    assert active.now() == 600 and active.paused_s == 600
    paused[0] = False
    clock.now += 3 * 3600  # asleep: one long step
    assert active.advance() == 600 and active.gaps == [(clock.now - 3 * 3600, 3 * 3600)]
    clock.now += 60
    assert active.advance() == 660


def _stall_events(tmp_path, clock):
    return events_mod.CampaignEvents(tmp_path / "camp", "camp", {"machine_id": "msi"}, notifier=None, clock=clock,
                                     expected_training_s=lambda key: 100.0,
                                     heat_reader=lambda: {"available": False}, disk_reader=lambda p: 100.0)


def _stalls(tmp_path):
    path = tmp_path / "camp" / "events.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [r for r in rows if r.get("kind") == "stall"]


def test_freezes_and_sleep_never_cause_a_stall_alert_but_a_real_stall_does(tmp_path):
    clock, frozen = Clock(), [False]
    events = _stall_events(tmp_path, clock)
    events.set_run_control(lambda: frozen[0])
    events.active.max_step_s = 3 * events_mod.TICK_S  # as start() sets it
    events.unit_start("Walker-v0:s0", "phase", "Walker-v0")
    events.set_inflight(4)
    events.training_finished(100.0)
    frozen[0] = True
    for _ in range(60):  # one hour frozen, ticking every minute
        clock.now += 60
        events.tick()
    assert _stalls(tmp_path) == []
    frozen[0] = False
    clock.now += 8 * 3600  # the lid was closed for 8 h
    events.tick()
    assert _stalls(tmp_path) == []
    for _ in range(119):  # 119 min of active time: under the 2 h floor
        clock.now += 60
        events.tick()
    assert _stalls(tmp_path) == []
    for _ in range(3):  # over 2 h of active time with nothing finishing: a real stall
        clock.now += 60
        events.tick()
    stalls = _stalls(tmp_path)
    assert len(stalls) == 1 and "active time only" in stalls[0]["body"]


def test_the_heartbeat_carries_the_applied_control_state(tmp_path):
    clock = Clock()
    events = _stall_events(tmp_path, clock)
    events.set_run_control(lambda: True, lambda: {"intent": "FROZEN", "frozen": True})
    events._heartbeat()
    beat = json.loads((tmp_path / "camp" / "heartbeat.json").read_text())
    assert beat["control"] == {"intent": "FROZEN", "frozen": True} and beat["state"] == "running"


# --- watchdog: sleep, reboot, intent ------------------------------------------------------------------

def _dog(tmp_path, clock, boot, *, status="running", heartbeat=None):
    root = tmp_path / "camp"
    root.mkdir(exist_ok=True)
    (root / "manifest.json").write_text(json.dumps({"campaign_id": "camp", "status": status,
                                                    "started_at": clock.now - 3600}))
    if heartbeat is not None:
        (root / "heartbeat.json").write_text(json.dumps({"ts": heartbeat, "pid": os.getpid(), "state": "running"}))
    (root / "scheduler.pgid").write_text(f"{os.getpgrp()}\n")
    sent = []
    dog = Watchdog(root, {"machine_id": "acer" if False else "msi", "timezone": "Asia/Kolkata"},
                   state_path=tmp_path / "wd.json", clock=clock, boot_reader=lambda: boot[0],
                   sender=lambda title, body, priority, tags: sent.append((title, body, priority)),
                   heat_reader=lambda: {"available": False}, disk_reader=lambda p: 500.0, out=lambda line: None)
    dog.detect_gaps = True
    return root, dog, sent


def test_watchdog_reports_resumed_after_sleep_with_the_gap_and_no_stale_alert(tmp_path):
    clock, boot = Clock(1_800_000_000.0), [1_700_000_000.0]
    root, dog, sent = _dog(tmp_path, clock, boot, heartbeat=clock.now)
    for _ in range(3):
        clock.now += 60
        (root / "heartbeat.json").write_text(json.dumps({"ts": clock.now, "pid": os.getpid(), "state": "running"}))
        dog.tick()
    assert sent == []
    clock.now += 2 * 3600 + 15 * 60  # lid closed; the scheduler's heartbeat is as old as the gap
    dog.tick()
    titles = [s[0] for s in sent]
    assert titles == ["[msi] camp: resumed after sleep (gap 2.2h)"], titles
    assert "from " in sent[0][1] and sent[0][2] == "default"
    clock.now += 60
    dog.tick()  # still within heartbeat_stale_minutes of the wake-up: no stale alert
    assert not [s for s in sent if "min old" in s[0]]


def test_watchdog_reports_resumed_after_reboot_once_and_not_after_a_plain_restart(tmp_path):
    clock, boot = Clock(1_800_000_000.0), [1_700_000_000.0]
    root, dog, sent = _dog(tmp_path, clock, boot, heartbeat=clock.now)
    dog.tick()
    # the machine reboots 10 min later; a new watchdog starts 30 min after the last tick
    boot[0] = clock.now + 600
    clock.now += 1800
    _root, dog2, sent2 = _dog(tmp_path, clock, boot, heartbeat=clock.now)
    dog2.tick()
    assert [s[0] for s in sent2] == ["[msi] camp: resumed after reboot (gap 0.5h)"]
    assert "machine booted" in sent2[0][1]
    # a watchdog restarted without a reboot sends nothing
    clock.now += 1800
    _root, dog3, sent3 = _dog(tmp_path, clock, boot, heartbeat=clock.now)
    dog3.tick()
    assert sent3 == []


def test_watchdog_marks_running_crashed_and_leaves_owner_stops_alone(tmp_path):
    import subprocess
    clock, boot = Clock(time.time()), [None]
    root, dog, sent = _dog(tmp_path, clock, boot, heartbeat=clock.now)
    dead = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    dead.wait()
    (root / "scheduler.pgid").write_text(f"{dead.pid}\n")
    intent.update(root, intent=intent.STOPPED_BY_OWNER, by="me (ctl)", command="stop")
    dog.tick()
    assert sent == [] and intent.read(root)["intent"] == "STOPPED_BY_OWNER"
    intent.update(root, intent=intent.RUNNING, by="scheduler", command="scheduler start", now=clock.now)
    dog.tick()
    # just set: a relaunch may still be starting the scheduler, so not a crash yet
    assert intent.read(root)["intent"] == "RUNNING"
    clock.now += 181
    dog.tick()
    record = intent.read(root)
    assert record["intent"] == "CRASHED" and "(watchdog)" in record["set_by"]
    assert any("scheduler process GONE" in s[0] for s in sent)


def test_watchdog_writes_nothing_in_a_campaign_without_intent(tmp_path):
    clock, boot = Clock(time.time()), [None]
    root, dog, sent = _dog(tmp_path, clock, boot, heartbeat=clock.now - 7200)
    before = sorted(p.name for p in root.iterdir())
    dog.tick()
    assert sorted(p.name for p in root.iterdir()) == before


# --- stop-oa: which processes are ours ----------------------------------------------------------------

def test_our_processes_finds_evodevo_commands_workers_and_children_but_never_itself(tmp_path):
    table = [
        {"pid": 1, "ppid": 0, "pgid": 1, "command": "/sbin/launchd"},
        {"pid": 50, "ppid": 1, "pgid": 50, "command": "zsh"},
        {"pid": 60, "ppid": 50, "pgid": 60, "command": ".venv/bin/python -m evodevo.campaign.ctl stop-oa"},
        {"pid": 70, "ppid": 1, "pgid": 70, "command": "python -m evodevo.campaign --resume a3"},
        {"pid": 71, "ppid": 70, "pgid": 70, "command": "Python -c from multiprocessing.spawn import spawn_main"},
        {"pid": 80, "ppid": 1, "pgid": 75, "command": "Python -c from multiprocessing.spawn import spawn_main"},
        {"pid": 81, "ppid": 1, "pgid": 999, "command": "Python -c from multiprocessing.spawn import spawn_main"},
        {"pid": 82, "ppid": 1, "pgid": 75, "command": "vim notes.txt"},
        {"pid": 90, "ppid": 1, "pgid": 90, "command": "powershell -File scripts\\win\\evodevo.ps1 status -Watch 30"},
        {"pid": 91, "ppid": 1, "pgid": 91, "command": f"code {tmp_path / 'EvoGym_Project'}"},
        {"pid": 92, "ppid": 1, "pgid": 92, "command": "python3 -m evodevo.campaign.watchdog --campaign-dir x"},
        {"pid": 95, "ppid": 1, "pgid": 95, "command": "bridge.exe"},
        {"pid": 96, "ppid": 95, "pgid": 95, "command": "helper.exe"},
    ]
    found = ctl.our_processes(table, exclude=ctl.process_ancestors(table, 60), groups=[75], extra_pids=[95])
    assert sorted(found) == [70, 71, 80, 90, 92, 95, 96]
    assert found[80][1] == "worker of scheduler group 75" and found[71][1] == "child of an evodevo process"
    assert ctl.process_ancestors(table, 60) == {60, 50, 1}


DEAD_PID = 2 ** 22 + 4321  # above Linux's and macOS's largest pid, so never a live process of this host


def test_stop_oa_reports_not_safe_when_a_process_survives(tmp_path, notify_config):
    import subprocess
    # a live process of this test that the (no-op) end function leaves running
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "-m", "evodevo.campaign.watchdog"])
    try:
        directory = _campaign(tmp_path, status="complete")
        table = [{"pid": child.pid, "ppid": os.getpid(), "pgid": child.pid,
                  "command": f"python -c sleep -m evodevo.campaign.watchdog --campaign-dir {directory}"},
                 {"pid": DEAD_PID, "ppid": 1, "pgid": DEAD_PID, "command": "python -m evodevo.campaign --resume gone"}]
        ended = []
        code, lines, sent = _ctl(tmp_path, "stop-oa", table=lambda: table, end=ended.append)
        assert ended == [[child.pid]]
        assert code == 1 and lines[-1].startswith("NOT SAFE FOR OA: 1 EvoDevo process(es) still running: "
                                                  f"{child.pid}")  # DEAD_PID is not alive, so not left over
        assert sent[-1]["priority"] == "high" and "NOT SAFE" in sent[-1]["title"]
    finally:
        child.kill()
        child.wait()


def test_stop_oa_with_nothing_running_is_safe(tmp_path, notify_config):
    code, lines, sent = _ctl(tmp_path, "stop-oa", table=lambda: [])
    assert code == 0 and lines[-1] == "SAFE FOR OA: no EvoDevo processes running"
    assert "watchdog loops: none running" in lines and sent[-1]["title"].startswith("[msi] all campaigns: stop-oa")


def test_resume_after_oa_starts_a_configured_bridge_and_relaunches_oa_stopped_only(tmp_path, monkeypatch):
    config = tmp_path / "local.yaml"
    config.write_text(f"machine_id: msi\ntemperature_bridge_command: [\"{sys.executable}\", \"-c\", \"pass\"]\n")
    monkeypatch.setenv("EVODEVO_NOTIFY_CONFIG", str(config))
    monkeypatch.setattr(ctl, "bridge_record_path", lambda: tmp_path / "bridge.json")
    oa = _campaign(tmp_path, "oa1", status="stopped", launch={"campaign_id": "oa1", "relaunch_argv": ["x"]})
    other = _campaign(tmp_path, "own", status="stopped", launch={"campaign_id": "own", "relaunch_argv": ["y"]})
    intent.update(oa, intent=intent.STOPPED_OA, by="me", command="stop-oa")
    intent.update(other, intent=intent.STOPPED_BY_OWNER, by="me", command="stop")
    started = []
    monkeypatch.setattr(ctl, "relaunch", lambda campaign, **kw: started.append(campaign.id) or True)
    code, lines, _ = _ctl(tmp_path, "resume-after-oa", start=lambda argv, **kw: 777)
    assert code == 0 and lines[0] == "temperature bridge: started (pid 777)"
    assert started == ["oa1"] and intent.read(oa)["intent"] == "RUNNING"
    assert intent.read(other)["intent"] == "STOPPED_BY_OWNER"
    assert any("own: intent STOPPED_BY_OWNER, not stopped for an OA; left alone" in line for line in lines)
    monkeypatch.setattr(ctl, "bridge_record_path", lambda: tmp_path / "none.json")
    config.write_text("machine_id: msi\n")
    assert ctl.start_bridge(config).startswith("temperature bridge: not configured")


# --- relaunch commands ----------------------------------------------------------------------------------

LAUNCH = {"campaign_id": "a3-msi", "scheduler_argv": ["--config", "c.yaml", "--resume", "a3-msi"],
          "python": "/py", "repo_root": "/repo", "config": "c.yaml", "local_config": "/l.yaml",
          "output_root": "results/campaign", "workers": 8, "grace_s": 120, "cpu_profile": "unpinned",
          "env": {"PATH": "/bin"}}


def test_relaunch_commands_go_through_each_launcher_with_resume():
    argv, env = ctl.relaunch_command({**LAUNCH, "profile": "windows", "rehearsal": True})
    assert argv[:4] == ["/py", "-m", "evodevo.campaign.a3_launch", "launch-windows"]
    assert "--resume" in argv and argv[argv.index("--workers") + 1] == "8" and argv[-1] == "--rehearsal"
    assert env["PATH"] == "/bin"
    argv, _ = ctl.relaunch_command({**LAUNCH, "profile": "macos"})
    assert argv[:2] == ["bash", "/repo/scripts/campaign/run_a3_campaign.sh"] and "--resume" in argv
    assert argv[argv.index("--profile") + 1] == "macos"
    argv, _ = ctl.relaunch_command({**LAUNCH, "profile": "linux", "cpu_profile": "standard", "mirror_dir": "/m"})
    assert "--pin" in argv and argv[argv.index("--mirror-dir") + 1] == "/m"
    argv, _ = ctl.relaunch_command({**LAUNCH, "profile": "lab", "cpu_profile": "thermal-validated"})
    assert argv[:2] == ["sudo", "-n"]
    argv, _ = ctl.relaunch_command({**LAUNCH, "profile": ""})
    assert argv == ["/py", "-m", "evodevo.campaign", "--config", "c.yaml", "--resume", "a3-msi"]
    with pytest.raises(ctl.CtlError, match="launch_context"):
        ctl.relaunch_command({})


def test_the_scheduler_records_its_launch_context_as_a_resume(tmp_path, monkeypatch):
    from evodevo.campaign.scheduler import write_launch_context
    monkeypatch.setenv("EVODEVO_LAUNCH_PROFILE", "windows")
    args = SimpleNamespace(output_root="results/campaign", config="c.yaml", local_config="l.yaml", workers=6,
                           grace_s=120.0, cpu_profile="unpinned", mirror_dir=None, rehearsal=True)
    write_launch_context(tmp_path, "a3-x", ["--config", "c.yaml", "--campaign-id", "a3-x", "--workers", "6",
                                            "--rehearsal", "--check-only"], args)
    record = json.loads((tmp_path / "launch_context.json").read_text())
    assert record["scheduler_argv"] == ["--config", "c.yaml", "--workers", "6", "--rehearsal", "--resume", "a3-x"]
    assert record["profile"] == "windows" and record["scheduler_pid"] == os.getpid() and record["workers"] == 6


def test_launchers_pass_the_profile_to_the_scheduler():
    from evodevo.campaign.a3_launch import windows_environment
    assert windows_environment("l.yaml", base={})["EVODEVO_LAUNCH_PROFILE"] == "windows"
    text = (REPO / "scripts/campaign/run_a3_campaign.sh").read_text()
    assert 'LAUNCH_ENV=("EVODEVO_LAUNCH_PROFILE=$PROFILE")' in text and '"${LAUNCH_ENV[@]}"' in text


def test_the_mirror_leaves_out_the_run_control_files(tmp_path):
    from evodevo.campaign.mirror import _is_live
    for name in ("intent.json", "intent.lock", "control_state.json", "autoresume.json",
                 "intent.json.123.456.tmp"):
        assert _is_live(tmp_path / name, tmp_path)
    assert not _is_live(tmp_path / "control.jsonl", tmp_path)  # the record of every change is mirrored


def test_ctl_and_intent_import_only_the_standard_library():
    import subprocess
    code = ("import sys\nfor name in ('numpy', 'torch', 'yaml', 'psutil', 'evogym'):\n    sys.modules[name] = None\n"
            "import evodevo.campaign.ctl, evodevo.campaign.intent, evodevo.campaign.runcontrol\n"
            "import evodevo.platform.cputime\nprint('ok')")
    result = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True,
                            env={**os.environ, "PYTHONPATH": str(REPO)})
    assert result.stdout.strip() == "ok", result.stderr


def test_the_powershell_front_end_passes_ctl_through():
    text = (REPO / "scripts/win/evodevo.ps1").read_text()
    assert "evodevo.campaign.ctl" in text and "added in F3 and is not in this checkout" in text


def test_a_dead_schedulers_group_is_ended_only_when_every_member_is_ours(tmp_path, monkeypatch):
    root = _campaign(tmp_path)
    (root / "scheduler.pgid").write_text("4839\n")
    campaign = ctl.Campaign.at(root)
    ours = [{"pid": 4839, "ppid": 1, "pgid": 4839, "command": "/bin/bash -c trap true INT TERM HUP; caffeinate -dimsu "
                                                              "env X=1 .venv/bin/python -m evodevo.campaign --resume c1"},
            {"pid": 4843, "ppid": 4839, "pgid": 4839, "command": "tee -i -a /x/results/campaign/c1/transcript.log"},
            {"pid": 4859, "ppid": 1, "pgid": 4839,
             "command": "Python -c from multiprocessing.spawn import spawn_main; spawn_main(tracker_fd=7)"},
            {"pid": 9000, "ppid": 1, "pgid": 9000, "command": "vim"}]
    assert ctl.dead_group_leftovers(campaign, ours) == [4839, 4843, 4859]
    reused = ours + [{"pid": 4900, "ppid": 1, "pgid": 4839, "command": "/usr/bin/ssh-agent"}]
    assert ctl.dead_group_leftovers(campaign, reused) is None  # a reused group number: touch nothing
    ended, lines = [], []
    ctl.end_dead_group(campaign, out=lines.append, end=ended.append, table=reused)
    assert ended == [] and "left alone" in lines[0]
    ctl.end_dead_group(campaign, out=lines.append, end=ended.append, table=ours)
    assert ended == [[4839, 4843, 4859]] and "ended 3 leftover" in lines[1]
    monkeypatch.setattr(ctl.platform_base, "is_windows", lambda: True)
    assert ctl.dead_group_leftovers(campaign, ours) == []  # the Job Object already ended them
