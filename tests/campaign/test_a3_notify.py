"""Amendment 3 (I5): ntfy delivery, the scheduler event stream, and the
scheduler carrying on when ntfy fails. Every HTTP request goes to a local fake
sink (tests/campaign/ntfy_sink.py); nothing reaches the network."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import evodevo.campaign.scheduler as scheduler_module
from evodevo.campaign import events as events_mod
from evodevo.campaign import ntfy
from evodevo.campaign.events import CampaignEvents
from evodevo.campaign.scheduler import CampaignScheduler, cpu_placement
from evodevo.parallel.topology import detect_topology
from tests.campaign.a2_helpers import make_original, make_plan
from tests.campaign.ntfy_sink import NtfySink

REPO = Path(__file__).resolve().parents[2]


class Clock:
    def __init__(self, now=1_790_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def _rows(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines()] if Path(path).is_file() else []


def _wait(predicate, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


# --- publish and the async notifier -------------------------------------------------

def test_publish_sends_ntfy_headers_and_raises_unless_2xx():
    with NtfySink() as sink:
        status = ntfy.publish(f"{sink.url}/topic", title="[msi] camp: hello", body="línea", priority="high",
                              tags=["warning", "skull"], token="tk_1")
        assert status == 200
        request = sink.requests[0]
        assert request["path"] == "/topic" and request["body"] == "línea"
        assert request["headers"]["Title"] == "[msi] camp: hello"
        assert request["headers"]["Priority"] == "4" and request["headers"]["Tags"] == "warning,skull"
        assert request["headers"]["Authorization"] == "Bearer tk_1"
        ntfy.publish(f"{sink.url}/topic", title="température 95 °C", body="x")
        assert sink.requests[1]["headers"]["Title"].startswith("=?UTF-8?B?")  # RFC 2047, as ntfy accepts
        sink.status = 500
        with pytest.raises(ntfy.NtfyError, match="500"):
            ntfy.publish(f"{sink.url}/topic", title="t", body="b")
    with pytest.raises(ntfy.NtfyError, match="unreachable"):
        ntfy.publish(f"{sink.url}/topic", title="t", body="b", timeout=2)  # server is gone


def test_async_notifier_retries_with_backoff_then_logs_and_drops():
    results = []
    calls = []

    def flaky(message):
        calls.append(message)
        if len(calls) < 3:
            raise RuntimeError("boom")

    notifier = ntfy.AsyncNotifier(flaky, attempts=4, backoff_s=0.01,
                                  on_result=lambda m, ok, err, n: results.append((m, ok, n)))
    assert notifier.submit("a")
    assert notifier.flush(5)
    assert results == [("a", True, 3)] and notifier.delivered == 1

    def always(message):
        raise RuntimeError("down")
    failing = ntfy.AsyncNotifier(always, attempts=3, backoff_s=0.01,
                                 on_result=lambda m, ok, err, n: results.append((m, ok, err, n)))
    failing.submit("b")
    assert failing.flush(5)
    assert results[-1] == ("b", False, "RuntimeError: down", 3) and failing.failed == 1


def test_a_hanging_sink_never_blocks_the_caller_and_a_full_queue_drops():
    gate = []

    def hang(message):
        while not gate:
            time.sleep(0.01)

    notifier = ntfy.AsyncNotifier(hang, maxsize=2, attempts=1)
    started = time.perf_counter()
    accepted = [notifier.submit(i) for i in range(10)]
    assert time.perf_counter() - started < 0.5
    assert accepted.count(True) <= 3 and notifier.dropped >= 7  # bounded: the rest is dropped and logged
    assert not notifier.flush(0.05)
    gate.append(1)
    assert notifier.close(5)


# --- the event stream ---------------------------------------------------------------

def _fake_campaign(root, *, budget=10, done=(0, 0), status="running", amendment3=None):
    root.mkdir(parents=True, exist_ok=True)
    runs = [{"arm": arm, "task": "Walker-v0", "seed": 0, "config": {"eval_budget": budget, "ppo_seeds": 1}}
            for arm in ("direct", "nca")]
    plan = {"phases": [{"task": "Walker-v0", "phase_id": "Walker-v0:s0", "runs": runs}]}
    if amendment3:
        plan["amendment3"] = amendment3
    (root / "manifest.json").write_text(json.dumps({
        "campaign_id": root.name, "status": status, "plan": plan, "started_at": 1_789_990_000.0,
        "phase_status": {"Walker-v0:s0": {"status": "running", "started_at": 1_789_990_000.0}},
        "worker_slots": {"slots": [[0], [1]]}}))
    for arm, count in zip(("direct", "nca"), done):
        directory = root / "runs" / arm / "Walker-v0" / "seed_0"
        directory.mkdir(parents=True, exist_ok=True)
        with open(directory / "run_log.jsonl", "w") as handle:
            for index in range(count):
                handle.write(json.dumps({"eval_index": index, "valid": index % 2 == 0, "fitness": 1.5 * index}) + "\n")
    with open(root / "journal.jsonl", "w") as handle:  # every evaluation here trained
        for arm, count in zip(("direct", "nca"), done):
            for index in range(count):
                handle.write(json.dumps({"run_key": f"{arm}/Walker-v0/seed_0", "eval_index": index, "ppo_k": 0,
                                         "completed_at": 1_789_995_000.0, "result": {"completed": True}}) + "\n")


def _events(tmp_path, clock, **kwargs):
    config = {"machine_id": "msi", "timezone": "Asia/Kolkata", **kwargs.pop("config", {})}
    return CampaignEvents(tmp_path / "camp", "camp", config, notifier=kwargs.pop("notifier", None),
                          clock=clock, **kwargs)


def _sent(root):
    return [row for row in _rows(Path(root) / "events.jsonl") if "title" in row]


def test_titles_priorities_and_no_fitness_unless_asked(tmp_path):
    clock = Clock()
    events = _events(tmp_path, clock)
    events.run_complete("direct/Walker-v0/seed_0", evaluations=10, budget=10, valid=7, duration_s=7200,
                        best_fitness=3.25)
    events.infra_failure("nca/Walker-v0/seed_1", 42, 0, "Traceback...\nBrokenProcessPool: worker died")
    events.drained("Walker-v0:s0", "2026-12-18T18:00:00+05:30")
    events.complete(wall_clock="10 days", evaluations=100, infra_failures=0, infra_failure_rate=0.0)
    events.scheduler_exit(clean=False, status="running", reason="RuntimeError: x")
    rows = _sent(tmp_path / "camp")
    assert all(row["title"].startswith("[msi] camp: ") for row in rows)
    by_kind = {row["kind"]: row for row in rows}
    assert by_kind["run_complete"]["priority"] == "low"
    assert "valid share 70.0%" in by_kind["run_complete"]["body"] and "fitness" not in by_kind["run_complete"]["body"]
    assert by_kind["infra_failure"]["priority"] == "high"
    assert "evaluation index 42" in by_kind["infra_failure"]["body"]
    assert "BrokenProcessPool: worker died" in by_kind["infra_failure"]["body"]
    assert by_kind["drained"]["priority"] == "default" and by_kind["complete"]["priority"] == "default"
    assert by_kind["scheduler_died"]["priority"] == "high"
    assert " IST" in rows[0]["body"].splitlines()[0]  # message times in the configured zone
    flagged = _events(tmp_path / "f", clock, config={"summary_include_fitness": True})
    flagged.run_complete("r", evaluations=1, budget=1, valid=1, duration_s=1, best_fitness=3.25)
    assert "best fitness 3.2500" in _sent(tmp_path / "f" / "camp")[0]["body"]


def test_progress_every_ten_percent_and_not_on_restart(tmp_path):
    clock = Clock()
    root = tmp_path / "camp"
    _fake_campaign(root, budget=10, done=(1, 0))
    events = _events(tmp_path, clock)
    events.check_progress()  # 5%: remembered, nothing announced
    assert not [r for r in _sent(root) if r["kind"] == "progress"]
    _fake_campaign(root, budget=10, done=(3, 2))  # 25%
    clock.now += 300
    events.check_progress()
    progress = [r for r in _sent(root) if r["kind"] == "progress"]
    assert len(progress) == 1 and progress[0]["title"].endswith("Walker-v0:s0: progress 20%") and progress[0]["priority"] == "low"
    events.check_progress()
    assert len([r for r in _sent(root) if r["kind"] == "progress"]) == 1
    assert json.loads((root / "progress.json").read_text())["progress"]["trainings_done"] == 5
    restarted = _events(tmp_path, clock)
    restarted.check_progress()
    assert len([r for r in _sent(root) if r["kind"] == "progress"]) == 1


def test_stall_is_max_of_three_p95_and_two_hours_once_then_every_6h_and_clears(tmp_path):
    clock = Clock()
    events = _events(tmp_path, clock, expected_training_s=lambda key: 1000.0)
    events.unit_start("Walker-v0:s0", "phase", "Walker-v0", phase_starts=True)
    events.set_inflight(2)
    for seconds in (100.0, 100.0, 100.0, 100.0, 3600.0):
        events.training_finished(seconds)  # observed p95 2900 s: 3 x that is 8700 s, above the 2 h floor
    clock.now += 8699
    events.check_stall()
    assert not [r for r in _sent(tmp_path / "camp") if r["kind"] == "stall"]
    clock.now += 2
    events.check_stall()
    clock.now += 600
    events.check_stall()
    stalls = [r for r in _sent(tmp_path / "camp") if r["kind"] == "stall"]
    assert len(stalls) == 1 and stalls[0]["priority"] == "high" and "max(3 x 0.8 h p95" in stalls[0]["body"]
    clock.now += 6 * 3600
    events.check_stall()
    assert len([r for r in _sent(tmp_path / "camp") if r["kind"] == "stall"]) == 2
    events.training_finished(100.0)
    cleared = [r for r in _sent(tmp_path / "camp") if r["kind"] == "cleared"]
    assert len(cleared) == 1 and "stall cleared" in cleared[0]["title"]
    events.set_inflight(0)  # draining or between units: no stall
    clock.now += 10_000
    events.check_stall()
    assert len([r for r in _sent(tmp_path / "camp") if r["kind"] == "stall"]) == 2


def test_disk_heat_and_eta_shift(tmp_path):
    clock = Clock()
    disk = [50.0]
    heat = [{"available": True, "hot": False, "temperature_c": 80.0, "source": "hwmon"}]
    unit = {"key": "Walker-v0:s0", "kind": "phase", "status": "running", "eta_p50": clock.now + 100 * 3600,
            "eta_p95": clock.now + 120 * 3600, "eta_source": "measured", "margin_s": 9 * 3600.0}
    data = {"units": [unit], "current": "Walker-v0:s0", "eta": {"p50": None, "p95": None}}
    events = _events(tmp_path, clock, disk_reader=lambda path: disk[0], heat_reader=lambda: heat[0],
                     measurement=lambda: data)

    def check_eta(shift_h=0.0):
        unit["eta_p50"] += shift_h * 3600
        clock.now += 120  # past the measurement's cache
        events.check_eta()
        return [r for r in _sent(tmp_path / "camp") if r["kind"] == "eta_shift"]
    events.check_disk()
    events.check_heat()
    check_eta()
    assert _sent(tmp_path / "camp") == []
    disk[0] = 9.5
    heat[0] = {"available": True, "hot": True, "temperature_c": 96.0, "source": "hwmon"}
    events.check_disk()
    events.check_heat()
    assert check_eta(11) == []  # under the 12 h threshold
    assert [r["kind"] for r in _sent(tmp_path / "camp")] == ["disk_low", "heat"]
    unit["kind"] = "screen"
    assert check_eta(2) == []   # never during a screen
    unit["kind"], unit["eta_source"] = "phase", "prior: bench x 1.45"
    assert check_eta() == []    # measured ETAs only
    unit["eta_source"] = "measured"
    shifts = check_eta()
    assert len(shifts) == 1 and shifts[0]["title"].endswith("Walker-v0:s0: ETA shift +13.0 h")
    assert "margin to its cutoff 9.0 h" in shifts[0]["body"] and shifts[0]["priority"] == "default"
    assert len(check_eta(40)) == 1   # at most once per 24 h
    clock.now += 24 * 3600
    assert len(check_eta()) == 2
    clock.now += 25 * 3600
    unit["eta_p50"] = clock.now + 400 * 3600
    unit["key"] = data["current"] = "Walker-v0:s1"
    check_eta()                      # a new unit has its own baseline
    assert len(check_eta(13)) == 2   # 13 h is under 10% of the 400 h that were left


def test_heat_without_a_sensor_is_quiet(tmp_path):
    clock = Clock()
    wsl = _events(tmp_path / "w", clock, heat_reader=lambda: {"available": False, "hot": False, "reason": "not available (WSL)"})
    wsl.check_heat()
    assert _sent(tmp_path / "w" / "camp") == []


def test_infra_failure_notifications_are_rate_limited_but_all_journalled(tmp_path):
    clock = Clock()
    submitted = []

    class Recorder:
        def submit(self, message):
            submitted.append(message)
            return True

        def close(self, timeout):
            return True
    events = _events(tmp_path, clock, notifier=Recorder())
    for index in range(13):
        events.infra_failure("r", index, 0, "boom")
    assert len(submitted) == events_mod.INFRA_NOTIFY_PER_HOUR
    assert len([r for r in _sent(tmp_path / "camp") if r["kind"] == "infra_failure"]) == 13
    clock.now += 3601
    events.infra_failure("r", 99, 0, "boom")
    assert "3 further infra failures" in submitted[-1]["body"]


def test_tick_writes_the_heartbeat(tmp_path):
    clock = Clock()
    events = _events(tmp_path, clock, disk_reader=lambda p: 100.0, heat_reader=lambda: {"available": False})
    events.tick()
    beat = json.loads((tmp_path / "camp" / "heartbeat.json").read_text())
    assert beat["ts"] == clock.now and beat["pid"] == os.getpid() and beat["state"] == "running"
    assert beat["machine_id"] == "msi"


def test_event_methods_never_raise(tmp_path, monkeypatch):
    events = _events(tmp_path, Clock())
    monkeypatch.setattr(events, "emit", lambda *a, **k: 1 / 0)
    events.block_skipped("k", {})
    events.infra_failure("r", 1)
    events.complete(wall_clock="x", evaluations=1, infra_failures=0, infra_failure_rate=0.0)


# --- the scheduler with a real (fake) ntfy server ---------------------------------------

@pytest.fixture
def surrogate_world(tmp_path, monkeypatch):
    original = make_original(tmp_path / "orig")
    import dataclasses
    plan = dataclasses.replace(make_plan(original), amendment3={})
    monkeypatch.setattr(scheduler_module, "run_subprocess",
                        lambda root, key, alerts=None, **kw: {"ok": True})
    monkeypatch.setattr(events_mod, "NOTIFY_BACKOFF_S", 0.01)
    monkeypatch.setattr(events_mod, "FLUSH_TIMEOUT_S", 5.0)
    # not this host's sensor: under a full test run the lab's CPU is hot, and a "heat" event came first
    monkeypatch.setattr(events_mod.machine, "read_heat", lambda *a, **k: {"available": False, "hot": False, "reason": "test"})
    return tmp_path, plan


def _run(tmp_path, plan, sink, name):
    local = tmp_path / f"{name}.yaml"
    local.write_text(sink.config_text(machine="mac", extra="disk_free_alert_gb: 0\n"))
    scheduler = CampaignScheduler(plan, name, output_root=tmp_path, workers=2, mode="surrogate",
                                  no_mirror=True, local_config=str(local))
    started = time.perf_counter()
    scheduler.run()
    return scheduler, time.perf_counter() - started


def test_scheduler_notifies_every_event_with_machine_titles(surrogate_world):
    tmp_path, plan = surrogate_world
    with NtfySink() as sink:
        scheduler, _ = _run(tmp_path, plan, sink, "ok")
        root = tmp_path / "ok"
        sent = _sent(root)
        assert _wait(lambda: len(sink.requests) == len(sent))
    assert json.loads((root / "manifest.json").read_text())["status"] == "complete"
    kinds = [row["kind"] for row in sent]
    assert kinds[0] == "campaign_start" and kinds[-1] == "scheduler_exit"
    assert "complete" in kinds and "block_start" in kinds and "block_end" in kinds
    assert "reeval_start" in kinds and "reeval_end" in kinds and "run_complete" in kinds
    assert all(title.startswith("[mac] ok: ") for title in sink.titles())
    start = next(r for r in sink.requests if r["headers"]["Title"] == "[mac] ok: campaign start")
    assert f"config hash {plan.config_hash}" in start["body"] and "workers 2" in start["body"]
    assert any("phase ObstacleTraverser-v1 starts" in title for title in sink.titles())
    deliveries = [row for row in _rows(root / "events.jsonl") if "delivery" in row]
    assert deliveries and all(row["delivery"] == "delivered" for row in deliveries)
    # ntfy goes through the event stream only; alerts.jsonl still journals every notice
    assert all(row.get("delivery") == "journal_only" for row in _rows(root / "alerts.jsonl") if row.get("message"))


def test_scheduler_keeps_going_when_the_sink_returns_errors(surrogate_world):
    tmp_path, plan = surrogate_world
    with NtfySink(status=500) as sink:
        scheduler, elapsed = _run(tmp_path, plan, sink, "failing")
        attempts = len(sink.requests)
    root = tmp_path / "failing"
    assert json.loads((root / "manifest.json").read_text())["status"] == "complete"
    assert attempts >= len(_sent(root))  # every event was tried (with retries)
    failed = [row for row in _rows(root / "events.jsonl") if row.get("delivery") == "failed"]
    assert failed and all("500" in row["error"] for row in failed)
    assert elapsed < 60


def test_a_hanging_sink_does_not_hold_up_the_scheduler(surrogate_world, monkeypatch):
    tmp_path, plan = surrogate_world
    monkeypatch.setattr(events_mod, "FLUSH_TIMEOUT_S", 1.0)
    with NtfySink(delay=3.0) as sink:
        scheduler, elapsed = _run(tmp_path, plan, sink, "hanging")
    sent = _sent(tmp_path / "hanging")
    assert json.loads((tmp_path / "hanging" / "manifest.json").read_text())["status"] == "complete"
    # delivering every message would take 3 s each (> 1.5 min); the scheduler
    # only waits for the bounded 1 s exit flush
    assert len(sent) > 20 and elapsed < 20


def test_unpinned_profile_gives_every_worker_the_whole_cpu_set():
    plan, scheduler_cpus = cpu_placement(detect_topology(), 3, "unpinned")
    assert scheduler_cpus == [] and plan.n_workers == 3
    assert len(set(plan.slots)) == 1 and len(plan.slots[0]) >= 1


# --- alerts --test -----------------------------------------------------------------------

def test_alerts_test_cli_shows_machine_id_and_time_zone(tmp_path):
    with NtfySink() as sink:
        config = tmp_path / "campaign.local.yaml"
        config.write_text(sink.config_text(machine="i7"))
        result = subprocess.run([sys.executable, "-m", "evodevo.campaign.alerts", "--test", "--a3", "--config", str(config)],
                                cwd=REPO, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "machine_id i7" in result.stdout and "Asia/Kolkata" in result.stdout
    request = sink.requests[0]
    assert request["headers"]["Title"] == "[i7] test notification (Asia/Kolkata)"
    assert "machine_id: i7" in request["body"] and "time zone: Asia/Kolkata" in request["body"]
    assert "[test] EvoDevo campaign notification" in request["body"]


def test_telemetry_temperature_is_none_where_psutil_has_no_sensors(monkeypatch):
    import types
    from evodevo.preflight import telemetry
    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace())  # macOS psutil: no sensors_temperatures
    assert telemetry.read_cpu_package_temp_c() is None
    assert telemetry.read_cpu_package_temp_critical_c() is None


def test_the_mirror_leaves_out_the_live_status_files_so_a_sync_still_verifies(tmp_path):
    import threading
    from evodevo.campaign import mirror
    source = tmp_path / "camp"
    (source / "runs").mkdir(parents=True)
    (source / "journal.jsonl").write_text("row\n")
    (source / "events.jsonl").write_text("{}\n")
    (source / "progress.json").write_text("{}")
    (source / "runs" / "heartbeat.json").write_text("a nested file of the same name is an ordinary file")
    (tmp_path / "mirror").mkdir()
    stop = threading.Event()

    (source / "manifest.json").write_text(json.dumps({"plan": {"amendment3": {}}}))

    def beat():  # the event thread rewrites the heartbeat while the copy runs
        count = 0
        while not stop.is_set():
            (source / "heartbeat.json.tmp").write_text(str(count))
            os.replace(source / "heartbeat.json.tmp", source / "heartbeat.json")
            count += 1
    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        result = mirror.sync(source, tmp_path / "mirror")
    finally:
        stop.set()
        thread.join()
    assert result["ok"], result
    target = tmp_path / "mirror" / "camp"
    assert (target / "journal.jsonl").read_text() == "row\n" and (target / "runs" / "heartbeat.json").is_file()
    assert not any((target / name).exists() for name in mirror.LIVE_FILES)


def test_a_fresh_launch_is_a_start_even_with_cli_mains_manifest_and_a_rerun_is_a_resume(surrogate_world):
    tmp_path, plan = surrogate_world

    def scheduler():
        return CampaignScheduler(plan, "fresh", output_root=tmp_path, workers=2, mode="surrogate",
                                 no_mirror=True, local_config=str(tmp_path / "absent.yaml"))
    first = scheduler()
    first._manifest(git_commit="c0ffee")  # what cli_main writes before run()
    first.run()
    second = scheduler()
    second.run()
    starts = [row for row in _sent(tmp_path / "fresh") if row["kind"] == "campaign_start"]
    assert [row["title"] for row in starts] == ["[lab] fresh: campaign start", "[lab] fresh: campaign resumed"]
    assert "commit c0ffee" in starts[0]["body"]
    assert all(not row["notify"] for row in starts)  # no ntfy target configured: journalled only


def test_scheduler_event_submission_does_not_wait_for_event_journaling(surrogate_world):
    import threading

    tmp_path, plan = surrogate_world
    scheduler = CampaignScheduler(plan, "blocked-events", output_root=tmp_path, workers=2,
                                  mode="surrogate", no_mirror=True)
    events = scheduler.events
    events.start()
    finished = threading.Event()
    try:
        with events._file_lock:
            thread = threading.Thread(target=lambda: (scheduler._event("unit_start", "phase", "phase", "task"),
                                                       finished.set()), daemon=True)
            thread.start()
            assert finished.wait(1)
    finally:
        events.close()
    assert any(row["kind"] == "block_start" for row in _sent(tmp_path / "blocked-events"))
