"""Amendment 3 (I5): the independent watchdog. Standard-library-only imports,
daily-summary scheduling with a fake clock (midnight, sleep gaps, restarts),
liveness alerts, --legacy, and --summary-now against a fake ntfy sink."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from evodevo.campaign import watchdog as watchdog_mod
from evodevo.campaign.watchdog import Watchdog, summary_due
from tests.campaign.ntfy_sink import NtfySink

REPO = Path(__file__).resolve().parents[2]
IST = ZoneInfo("Asia/Kolkata")
HEAVY = ("numpy", "torch", "yaml", "evogym", "psutil", "stable_baselines3", "gymnasium")


def ist(*args):
    return dt.datetime(*args, tzinfo=IST).timestamp()


# --- standard library only ---------------------------------------------------------------

def _python(code, *args):
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code), *args], cwd=REPO, capture_output=True,
                          text=True, timeout=120, env={**os.environ, "PYTHONPATH": str(REPO)})


def test_importing_the_watchdog_and_its_packages_pulls_in_nothing_heavy():
    result = _python(f"""
        import sys
        import evodevo, evodevo.campaign
        assert not [m for m in {HEAVY!r} if m in sys.modules], "package import"
        import evodevo.campaign.watchdog
        heavy = [m for m in {HEAVY!r} if m in sys.modules]
        assert not heavy, heavy
        print("STDLIB ONLY")
    """)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "STDLIB ONLY" in result.stdout


def test_the_watchdog_runs_with_the_heavy_libraries_unimportable(tmp_path):
    """Block numpy/torch/yaml/evogym/psutil outright, then do a full summary."""
    _fake_campaign(tmp_path / "camp")
    result = _python(f"""
        import sys
        for name in {HEAVY!r}:
            sys.modules[name] = None  # any import of these now raises ImportError
        from evodevo.campaign.watchdog import Watchdog
        sent = []
        dog = Watchdog(sys.argv[1], {{"machine_id": "mac"}}, state_path=sys.argv[2],
                       sender=lambda *a: sent.append(a))
        assert dog.send_summary(dog.clock()) and "daily summary" in sent[0][0]
        print("OK")
    """, str(tmp_path / "camp"), str(tmp_path / "state.json"))
    assert result.returncode == 0, result.stdout + result.stderr


# --- summary scheduling --------------------------------------------------------------------

def test_summary_is_due_at_1800_ist_once_per_day_across_midnight():
    state = {"initialized_at": ist(2026, 11, 24, 9, 0)}
    assert summary_due(ist(2026, 11, 24, 17, 59), state, IST, "18:00") is None
    due = summary_due(ist(2026, 11, 24, 18, 0), state, IST, "18:00")
    assert due == {"date": "2026-11-24", "due_epoch": ist(2026, 11, 24, 18, 0), "late": False}
    state["last_summary_date"] = "2026-11-24"
    for moment in (ist(2026, 11, 24, 23, 59), ist(2026, 11, 25, 0, 1), ist(2026, 11, 25, 17, 59)):
        assert summary_due(moment, state, IST, "18:00") is None
    assert summary_due(ist(2026, 11, 25, 18, 1), state, IST, "18:00")["date"] == "2026-11-25"
    # a summary time just after midnight belongs to the new local date
    early = {"initialized_at": ist(2026, 11, 24, 9, 0), "last_summary_date": "2026-11-24"}
    assert summary_due(ist(2026, 11, 24, 23, 59), early, IST, "00:10") is None
    assert summary_due(ist(2026, 11, 25, 0, 10), early, IST, "00:10")["date"] == "2026-11-25"


def test_the_zone_is_the_configured_one_not_utc_or_the_system():
    state = {"initialized_at": 0}
    utc_noon_thirty = dt.datetime(2026, 11, 24, 12, 30, tzinfo=dt.timezone.utc).timestamp()  # = 18:00 IST
    assert summary_due(utc_noon_thirty - 1, state, IST, "18:00")["date"] == "2026-11-23"
    assert summary_due(utc_noon_thirty, state, IST, "18:00")["date"] == "2026-11-24"


def test_a_summary_missed_while_asleep_is_sent_on_wake_marked_late_and_only_once():
    state = {"initialized_at": ist(2026, 11, 20, 9, 0), "last_summary_date": "2026-11-24"}
    # slept 25 Nov 17:00 -> 26 Nov 09:00: 25 Nov's summary is owed, late
    due = summary_due(ist(2026, 11, 26, 9, 0), state, IST, "18:00")
    assert due["date"] == "2026-11-25" and due["late"]
    state["last_summary_date"] = due["date"]
    assert summary_due(ist(2026, 11, 26, 9, 5), state, IST, "18:00") is None
    on_time = summary_due(ist(2026, 11, 26, 18, 2), state, IST, "18:00")
    assert on_time["date"] == "2026-11-26" and not on_time["late"]
    # three days asleep: one late summary, for the most recent day
    state = {"initialized_at": 0, "last_summary_date": "2026-11-24"}
    assert summary_due(ist(2026, 11, 28, 10, 0), state, IST, "18:00")["date"] == "2026-11-27"


def test_no_catch_up_for_times_before_the_first_ever_start():
    state = {"initialized_at": ist(2026, 11, 24, 19, 0)}
    assert summary_due(ist(2026, 11, 24, 19, 1), state, IST, "18:00") is None
    assert summary_due(ist(2026, 11, 25, 12, 0), state, IST, "18:00") is None
    assert summary_due(ist(2026, 11, 25, 18, 0), state, IST, "18:00")["date"] == "2026-11-25"


# --- the watchdog object -------------------------------------------------------------------

class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def _fake_campaign(root, *, status="running", heartbeat=None, stop="2026-12-18T18:00:00+05:30"):
    root.mkdir(parents=True, exist_ok=True)
    runs = [{"arm": arm, "task": "Walker-v0", "seed": seed, "config": {"eval_budget": 10, "ppo_seeds": 1}}
            for arm in ("direct", "nca") for seed in (0, 1)]
    plan = {"phases": [{"task": "Walker-v0", "phase_id": "Walker-v0:s0-1", "runs": runs}],
            "amendment3": {"stop_dispatch_at": stop, "cache_enabled": True, "block_start_rule": None}}
    (root / "manifest.json").write_text(json.dumps({
        "campaign_id": root.name, "status": status, "plan": plan, "started_at": ist(2026, 11, 20, 9, 0),
        "phase_status": {"Walker-v0:s0-1": {"status": "running", "started_at": ist(2026, 11, 20, 9, 0)}},
        "worker_slots": {"slots": [[0], [1], [2]]}}))
    for run in runs:
        directory = root / "runs" / run["arm"] / "Walker-v0" / f"seed_{run['seed']}"
        directory.mkdir(parents=True, exist_ok=True)
        rows = 10 if (run["arm"], run["seed"]) == ("nca", 0) else 4
        with open(directory / "run_log.jsonl", "w") as handle:
            for index in range(rows):
                valid = run["arm"] == "nca" or index % 2 == 0
                handle.write(json.dumps({"eval_index": index, "valid": valid, "fitness": index * 1.25}) + "\n")
    now = ist(2026, 11, 24, 18, 0)
    with open(root / "journal.jsonl", "w") as handle:
        for index, finished in enumerate((now - 3600, now - 7200, now - 90000)):
            handle.write(json.dumps({"run_key": "direct/Walker-v0/seed_0", "eval_index": index, "ppo_k": 0,
                                     "completed_at": finished,
                                     "result": {"finished_at": finished, "wall_clock_s": 600.0, "reason": None}}) + "\n")
        handle.write(json.dumps({"run_key": "nca/Walker-v0/seed_1", "completed_at": now - 60,
                                 "result": {"finished_at": now - 60, "wall_clock_s": 1.0,
                                            "reason": "infra_failure: BrokenProcessPool"}}) + "\n")
    (root / "dispatch_status.json").write_text(json.dumps({"tasks_running": 2, "updated_at": now}))
    if heartbeat is not None:
        (root / "heartbeat.json").write_text(json.dumps({"ts": heartbeat, "pid": os.getpid(), "state": "running",
                                                         "started_at": ist(2026, 11, 23, 9, 0)}))
    (root / "progress.json").write_text(json.dumps({"updated_at": now - 600, "eta": {
        "mean_epoch": ist(2026, 12, 10, 4, 0), "p95_epoch": ist(2026, 12, 11, 2, 0)}}))
    return root


def _dog(tmp_path, clock, *, config=None, legacy=False, root=None):
    sent = []
    dog = Watchdog(root or tmp_path / "camp", {"machine_id": "lab", **(config or {})}, legacy=legacy,
                   state_path=tmp_path / "state.json", clock=clock,
                   sender=lambda title, body, priority, tags: sent.append((title, body, priority, tags)),
                   heat_reader=lambda: {"available": True, "hot": False, "temperature_c": 71.0, "source": "x"},
                   disk_reader=lambda path: 812.25, out=lambda line: None)
    return dog, sent


def test_daily_summary_contents(tmp_path):
    clock = Clock(ist(2026, 11, 24, 9, 0))
    _fake_campaign(tmp_path / "camp", heartbeat=ist(2026, 11, 24, 18, 0))
    dog, sent = _dog(tmp_path, clock)
    clock.now = ist(2026, 11, 24, 18, 0, 30)
    dog.tick()
    summaries = [s for s in sent if "daily summary" in s[0]]
    assert len(summaries) == 1
    title, body, priority, _tags = summaries[0]
    assert title == "[lab] camp: daily summary 2026-11-24" and priority == "low"
    for needle in ("machine lab", "status running", "uptime: campaign 4d 9.0h", "scheduler process 1d 9.0h",
                   "progress 60.0%: 3 trainings of 5 expected",
                   "phase Walker-v0:s0-1 [running]: runs 1/4, evaluations 22/40; trainings today 2, total 3 of 5 expected",
                   "valid share per arm: direct 50.0%, nca 100.0%", "workers busy 2/3",
                   "trainings finished in the last 24 h: 2; today 2", "ETA not measured yet",
                   "failures in the last 24 h: 1, CPU timeouts 0 (infra failures 1 in all)",
                   "undelivered messages: none", "last mirror success: no mirror configured",
                   "disk free 812.2 GB", "temperature: 71 °C package",
                   "next milestone: 70% of Walker-v0:s0-1 (trainings to go: 1); Walker-v0:s0-1 ends"):
        assert needle in body, (needle, body)
    assert "fitness" not in body  # summary_include_fitness defaults to false


def test_fitness_only_with_the_flag(tmp_path):
    clock = Clock(ist(2026, 11, 24, 9, 0))
    _fake_campaign(tmp_path / "camp", heartbeat=ist(2026, 11, 24, 18, 0))
    dog, sent = _dog(tmp_path, clock, config={"summary_include_fitness": True})
    dog.send_summary(ist(2026, 11, 24, 18, 0))
    assert "best fitness per arm: direct 2.5000, nca 11.2500" in sent[0][1]


def test_one_summary_per_day_across_restarts_and_late_after_sleep(tmp_path):
    clock = Clock(ist(2026, 11, 24, 9, 0))
    _fake_campaign(tmp_path / "camp", heartbeat=ist(2026, 11, 24, 18, 0))
    dog, sent = _dog(tmp_path, clock)
    for minute in range(0, 120, 1):
        clock.now = ist(2026, 11, 24, 17, 30) + 60 * minute
        dog.tick()
    restarted, sent_again = _dog(tmp_path, clock)  # same state file
    clock.now = ist(2026, 11, 24, 21, 0)
    restarted.tick()
    assert len([s for s in sent if "daily summary" in s[0]]) == 1 and not sent_again
    clock.now = ist(2026, 11, 26, 8, 0)  # asleep through 25 Nov 18:00
    restarted.tick()
    late = [s for s in sent_again if "daily summary" in s[0]]
    assert [s[0] for s in late] == ["[lab] camp: daily summary 2026-11-25 (late)"]
    clock.now = ist(2026, 11, 26, 8, 1)
    restarted.tick()
    assert len([s for s in sent_again if "daily summary" in s[0]]) == 1


def test_persisted_tick_survives_restart_and_detects_one_reboot(tmp_path):
    clock = Clock(ist(2026, 11, 24, 9, 0))
    _fake_campaign(tmp_path / "camp", heartbeat=clock.now)
    dog, _sent = _dog(tmp_path, clock)
    previous_tick = clock.now
    dog.state["last_tick"] = previous_tick
    dog._save_state()

    clock.now += 1800
    restarted, sent = _dog(tmp_path, clock)
    assert restarted.state["last_tick"] == previous_tick
    restarted.boot_reader = lambda: previous_tick + 600
    restarted.detect_gaps = True
    assert restarted.check_gap(clock.now) == {"kind": "reboot", "gap_s": 1800}
    assert len(sent) == 1 and "resumed after reboot" in sent[0][0]
    restarted.state["last_tick"] = clock.now
    restarted._save_state()

    clock.now += 60
    again, repeated = _dog(tmp_path, clock)
    again.boot_reader = lambda: previous_tick + 600
    again.detect_gaps = True
    assert again.check_gap(clock.now) is None
    assert not repeated


def test_persisted_boot_detects_fast_reboot_without_repeating_on_restart(tmp_path):
    clock = Clock(ist(2026, 11, 24, 9, 0))
    _fake_campaign(tmp_path / "camp", heartbeat=clock.now)
    old_tick = clock.now
    dog, _sent = _dog(tmp_path, clock)
    dog.boot_reader = lambda: old_tick - 3600
    dog.detect_gaps = True
    assert dog.check_gap(clock.now) is None
    dog.state["last_tick"] = clock.now
    dog._save_state()

    # A normal quick reboot can finish before the five-minute sleep threshold,
    # and can boot less than two minutes after the previous watchdog tick.
    clock.now += 150
    restarted, sent = _dog(tmp_path, clock)
    restarted.boot_reader = lambda: old_tick + 30
    restarted.detect_gaps = True
    assert restarted.check_gap(clock.now) == {"kind": "reboot", "gap_s": 150}
    assert len(sent) == 1 and "resumed after reboot" in sent[0][0]
    restarted.state["last_tick"] = clock.now
    restarted._save_state()

    clock.now += 60
    again, repeated = _dog(tmp_path, clock)
    again.boot_reader = lambda: old_tick + 30
    again.detect_gaps = True
    assert again.check_gap(clock.now) is None
    assert not repeated


def test_legacy_watchdog_keeps_its_existing_boot_gap_rule(tmp_path):
    clock = Clock(ist(2026, 11, 24, 9, 0))
    _fake_campaign(tmp_path / "camp", heartbeat=clock.now)
    old_tick = clock.now
    dog, sent = _dog(tmp_path, clock, legacy=True)
    dog.state["last_tick"] = old_tick
    dog.state["boot_time"] = old_tick - 3600
    calls = []
    dog.boot_reader = lambda: calls.append(True) or old_tick + 30
    dog.detect_gaps = True
    clock.now += 150
    assert dog.check_gap(clock.now) is None
    assert not calls and not sent
    assert dog.state["boot_time"] == old_tick - 3600


def test_a_failed_summary_is_retried_on_the_next_tick(tmp_path):
    clock = Clock(ist(2026, 11, 24, 9, 0))
    _fake_campaign(tmp_path / "camp", heartbeat=ist(2026, 11, 24, 18, 0))
    calls = []

    def flaky(title, body, priority, tags):
        calls.append(title)
        if len(calls) == 1:
            raise OSError("network down")
    dog = Watchdog(tmp_path / "camp", {"machine_id": "lab"}, state_path=tmp_path / "s.json", clock=clock,
                   sender=flaky, out=lambda line: None, disk_reader=lambda p: 1.0, heat_reader=lambda: {})
    clock.now = ist(2026, 11, 24, 18, 0)
    dog.tick()
    assert "last_summary_date" not in dog.state
    clock.now += 60
    dog.tick()
    assert dog.state["last_summary_date"] == "2026-11-24" and len(calls) == 2


def test_stale_heartbeat_and_vanished_scheduler_alert_until_cleared(tmp_path):
    clock = Clock(ist(2026, 11, 24, 10, 0))
    root = _fake_campaign(tmp_path / "camp", heartbeat=ist(2026, 11, 24, 10, 0))
    dead = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    dead.wait()
    (root / "scheduler.pgid").write_text(f"{dead.pid}\n")
    dog, sent = _dog(tmp_path, clock)
    dog.tick()
    gone = [s for s in sent if "scheduler process GONE" in s[0]]
    assert len(gone) == 1 and gone[0][2] == "high"
    clock.now += 46 * 60
    dog.tick()
    stale = [s for s in sent if "heartbeat" in s[0] and "min old" in s[0]]
    assert len(stale) == 1 and stale[0][2] == "high" and "heartbeat.json" in stale[0][1]
    clock.now += 3600
    dog.tick()
    assert len([s for s in sent if "min old" in s[0]]) == 1  # not again within 6 h
    clock.now += 6 * 3600
    dog.tick()
    assert len([s for s in sent if "min old" in s[0]]) == 2
    (root / "heartbeat.json").write_text(json.dumps({"ts": clock.now, "pid": os.getpid(), "state": "running"}))
    (root / "scheduler.pgid").write_text(f"{os.getpgrp()}\n")
    dog.tick()
    cleared = [s for s in sent if "cleared" in s[0]]
    assert len(cleared) == 2 and all(s[2] == "default" for s in cleared)


def test_complete_or_drained_means_no_liveness_alerts_and_a_final_summary(tmp_path):
    clock = Clock(ist(2026, 11, 24, 10, 0))
    root = _fake_campaign(tmp_path / "camp", status="DRAINED", heartbeat=ist(2026, 11, 23, 10, 0))
    dog, sent = _dog(tmp_path, clock)
    assert dog.run(interval_s=0, sleep=lambda s: None) == 0
    assert [s[0] for s in sent] == ["[lab] camp: final summary 2026-11-24"]
    assert "status DRAINED" in sent[0][1]
    assert not (root / "watchdog_state.json").exists()  # the campaign directory is only read


def test_legacy_mode_uses_scheduler_file_times_as_the_heartbeat(tmp_path):
    clock = Clock(ist(2026, 11, 24, 10, 0))
    root = _fake_campaign(tmp_path / "a2camp")
    for name in ("progress.json",):
        (root / name).unlink()
    old = clock.now - 3 * 3600
    for path in root.iterdir():
        if path.is_file():
            os.utime(path, (old, old))
    (root / "dispatch_status.json").write_text(json.dumps({"tasks_running": 2, "updated_at": old}))
    os.utime(root / "dispatch_status.json", (old, old))
    before = {p: p.stat().st_mtime for p in root.rglob("*") if p.is_file()}
    dog, sent = _dog(tmp_path, clock, legacy=True, root=root)
    dog.tick()
    stale = [s for s in sent if "min old" in s[0]]
    assert len(stale) == 1 and "legacy" in stale[0][1] and stale[0][0].startswith("[lab] a2camp: ")
    dog.send_summary(clock.now)
    summary = sent[-1][1]
    assert "[legacy watch]" in summary and "last-24 h throughput" in summary
    assert {p: p.stat().st_mtime for p in root.rglob("*") if p.is_file()} == before  # read-only


# --- the command line ----------------------------------------------------------------------

def test_summary_now_cli_delivers_one_summary(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=ist(2026, 11, 24, 18, 0))
    with NtfySink() as sink:
        config = tmp_path / "campaign.local.yaml"
        config.write_text(sink.config_text(machine="msi"))
        result = subprocess.run([sys.executable, "-m", "evodevo.campaign.watchdog", "--campaign-dir", str(root),
                                 "--local-config", str(config), "--summary-now"],
                                cwd=REPO, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(sink.requests) == 1
    request = sink.requests[0]
    assert request["headers"]["Title"].startswith("[msi] camp: daily summary ")
    assert request["headers"]["Priority"] == "2" and "valid share per arm" in request["body"]
    assert (tmp_path / ".watchdog" / "camp.json").is_file()


def test_cli_refuses_without_an_ntfy_target(tmp_path):
    config = tmp_path / "c.yaml"
    config.write_text("shell_command: 'true'\n")
    result = subprocess.run([sys.executable, "-m", "evodevo.campaign.watchdog", "--campaign-dir", str(tmp_path),
                             "--local-config", str(config)], cwd=REPO, capture_output=True, text=True, timeout=60)
    assert result.returncode == 2 and "NO NTFY TARGET" in result.stderr


def test_a_legacy_ntfy_topic_url_file_drives_the_watchdog(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=ist(2026, 11, 24, 18, 0))
    with NtfySink() as sink:
        config = tmp_path / "campaign.local.yaml"
        config.write_text(f"ntfy_topic_url: {sink.url}/evodevo-lab\n")
        result = subprocess.run([sys.executable, "-m", "evodevo.campaign.watchdog", "--campaign-dir", str(root),
                                 "--local-config", str(config), "--summary-now", "--legacy"],
                                cwd=REPO, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert sink.requests[0]["path"] == "/evodevo-lab"
    assert sink.requests[0]["headers"]["Title"].startswith("[lab] camp: daily summary")


def test_scheduler_killed_alone_is_gone_although_its_group_lives(tmp_path):
    """I7 rehearsal: after kill -9 of the scheduler PID only, its orphaned
    workers keep the process group alive. A running heartbeat of that same
    group with a dead pid means GONE; one from an earlier group (a resume
    starting up) does not."""
    import json
    import os
    import subprocess
    import sys
    from evodevo.campaign.watchdog import Watchdog
    camp = tmp_path / "camp"
    camp.mkdir()
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    group = os.getpgrp()  # alive: this test's own group
    (camp / "scheduler.pgid").write_text(f"{group}\n")
    dog = Watchdog(camp, {"machine_id": "mac"}, state_path=tmp_path / "s.json", clock=lambda: 0.0)

    def beat(**fields):
        (camp / "heartbeat.json").write_text(json.dumps({"state": "running", "pgid": group, "pid": dead.pid, **fields}))
    beat()
    assert dog.scheduler_alive() is False
    beat(pgid=group + 1)  # an earlier scheduler's heartbeat, before the new one writes its own
    assert dog.scheduler_alive() is True
    beat(pid=os.getpid())
    assert dog.scheduler_alive() is True
    beat(state="exited_clean")
    assert dog.scheduler_alive() is True


def test_two_watchdogs_share_daily_claim_even_with_separate_state_files(tmp_path):
    clock = Clock(ist(2026, 11, 24, 9, 0))
    first, sent = _dog(tmp_path, clock)
    other = Watchdog(first.dir, first.config, state_path=tmp_path / "other.json", clock=clock,
                     sender=lambda *args: sent.append(args), out=lambda line: None)
    clock.now = ist(2026, 11, 24, 18, 0)
    first.send_summary = lambda *a, **kw: sent.append(kw["for_date"]) or True
    assert first.maybe_summary(clock.now)
    assert not other.maybe_summary(clock.now)
    assert sent == ["2026-11-24"]


def test_watchdog_refuses_symlinked_state_inside_campaign(tmp_path):
    campaign = tmp_path / "camp"
    campaign.mkdir()
    manifest = campaign / "manifest.json"
    manifest.write_text("{}")
    state = tmp_path / "outside.json"
    state.symlink_to(manifest)
    with pytest.raises(ValueError, match="outside the campaign"):
        Watchdog(campaign, {}, state_path=state)
    assert manifest.read_text() == "{}"
