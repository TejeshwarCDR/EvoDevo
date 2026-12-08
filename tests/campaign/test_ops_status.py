"""OPS: what the status view counts (real trainings, screens, frozen clocks), its ETAs, its headline
and JSON, and CAMPAIGN_COMPLETE.txt. Fake campaign directories only."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from evodevo.campaign import a3_launch, a3_units_runtime, dashboard, machine, measure
from evodevo.campaign.scheduler import completion_lines

REPO = Path(__file__).resolve().parents[2]
IST = ZoneInfo("Asia/Kolkata")
T0 = dt.datetime(2026, 11, 1, 9, 0, tzinfo=IST).timestamp()
H = 3600.0


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


# --- an a2-shaped campaign: one finished phase, its re-evaluation with an invalid champion ---------------

def a2_campaign(root, *, status="complete"):
    """2 runs of 10 evaluations (6 and 4 of them trained), then a 2 x 5 re-evaluation whose second
    champion has no valid body, as a2-production had."""
    root.mkdir(parents=True)
    runs = [{"arm": arm, "task": "Walker-v0", "seed": 0, "config": {"eval_budget": 10, "ppo_seeds": 1,
                                                                    "ppo_timesteps": 500_000}} for arm in ("direct", "nca")]
    plan = {"phases": [{"task": "Walker-v0", "phase_id": "Walker-v0:s0", "runs": runs, "ppo_timesteps": 500_000}],
            "stages": [{"stage_id": "reeval:Walker-v0:s0", "kind": "reeval", "task": "Walker-v0", "n": 5,
                        "budget": 500_000, "sources": [{"phase": "Walker-v0:s0"}]}],
            "amendment2": {"sequence": ["Walker-v0:s0", "reeval:Walker-v0:s0"]}}
    end = T0 + 10 * H
    manifest = {"campaign_id": root.name, "status": status, "started_at": T0, "plan": plan,
                "phase_status": {"Walker-v0:s0": {"status": "complete", "started_at": T0, "ended_at": T0 + 6 * H},
                                 "reeval:Walker-v0:s0": {"status": "complete", "started_at": T0 + 6 * H, "ended_at": end}},
                "worker_slots": {"slots": [[0], [2]]}, "last_mirror_success": end}
    if status == "complete":
        manifest["ended_at"] = end
    (root / "manifest.json").write_text(json.dumps(manifest))
    journal = []
    for arm, trained in (("direct", 6), ("nca", 4)):
        write_rows(root / "runs" / arm / "Walker-v0" / "seed_0" / "run_log.jsonl",
                   [{"eval_index": i, "valid": i < trained, "generation": 0} for i in range(10)])
        journal += [{"run_key": f"{arm}/Walker-v0/seed_0", "eval_index": i, "ppo_k": 0, "completed_at": T0 + (i + 1) * H,
                     "result": {"started_at": T0 + i * H, "finished_at": T0 + (i + 1) * H, "wall_clock_s": H,
                                "worker_slot": arm == "nca", "completed": True, "reason": None}} for i in range(trained)]
    write_rows(root / "journal.jsonl", journal)
    base = {"stage": "reeval:Walker-v0:s0", "task": "Walker-v0", "seed": 0, "champion_eval_index": 1, "budget": 500_000}
    trained = [{**base, "arm": "direct", "run_key": "direct/Walker-v0/seed_0", "k": k, "completed": True, "reason": None,
                "started_at": T0 + (6 + k * 0.5) * H, "finished_at": T0 + (6.5 + k * 0.5) * H, "wall_time_s": H / 2,
                "completed_at": T0 + (6.5 + k * 0.5) * H} for k in range(5)]
    excluded = [{**base, "arm": "nca", "run_key": "nca/Walker-v0/seed_0", "k": k, "completed": False,
                 "reason": "invalid_champion: no structurally valid body", "completed_at": T0 + 6 * H} for k in range(5)]
    write_rows(root / "reeval.jsonl", trained + excluded)
    (root / "dispatch_status.json").write_text(json.dumps({"task": "reeval:Walker-v0:s0", "tasks_running": 2,
                                                           "tasks_queued": 3, "updated_at": end}))
    return root


def test_real_trainings_exclude_invalid_bodies_and_invalid_champions(tmp_path):
    data = measure.campaign(a2_campaign(tmp_path / "a2"), T0 + 20 * H)
    phase, stage = data["units"]
    assert (phase["real_done"], phase["real_expected"], phase["invalid"], phase["evaluations_done"]) == (10, 10, 10, 20)
    assert (stage["real_done"], stage["real_expected"], stage["excluded"], stage["slots_total"]) == (5, 5, 5, 10)
    assert data["real_done"] == data["real_expected"] == 15 and data["real_pct"] == 100.0


def test_the_view_counts_trainings_not_slots(tmp_path):
    snapshot = dashboard.collect(str(a2_campaign(tmp_path / "a2")), now=T0 + 20 * H, telemetry={})
    assert snapshot["completed_ppo"] == 15 and snapshot["excluded_slots"] == 5
    text = dashboard.render(snapshot, ascii_only=True)
    assert "Phase 5/5 re-trainings (5 slots excluded: no valid champion)" in text
    assert "real PPO trainings 15 of 15 expected (slots without a training: 10 invalid bodies, 5 excluded champions)" in text
    assert "PPO 20" not in text


def test_after_completion_every_clock_stands_still(tmp_path):
    root = str(a2_campaign(tmp_path / "a2"))
    soon, late = (dashboard.collect(root, now=T0 + hours * H, telemetry={}) for hours in (10.5, 2000))
    for key in ("elapsed_s", "seconds_since_last_task", "throughput_now_per_h", "throughput_average_per_h",
                "worker_utilization_last_hour", "utilization_1h", "utilization_24h", "hourly_rates_24h"):
        assert soon[key] == late[key], key
    assert late["elapsed_s"] == 10 * H and late["tasks_running"] == late["tasks_queued"] == 0
    assert "Ended 2026-11-01 19:00 IST after 10.0 h" in dashboard.render(late)
    running = dashboard.collect(str(a2_campaign(tmp_path / "live", status="running")), now=T0 + 20 * H, telemetry={})
    assert running["elapsed_s"] == 20 * H


def test_utilization_is_busy_worker_time_with_the_running_trainings(tmp_path):
    def training(slot, began, ended):
        return {"slot": slot, "began": began, "ended": ended}
    rows = [training(0, 0, 1800), training(1, 0, 900)]
    assert measure.utilization(rows, 2, 0, 3600) == pytest.approx((1800 + 900) / 7200)
    # both workers busy again since their last finish
    assert measure.utilization(rows, 2, 0, 3600, running=2, now=3600) == pytest.approx(1.0)
    # one busy: the slot that finished last is taken as the busy one
    assert measure.utilization(rows, 2, 0, 3600, running=1, now=3600) == pytest.approx((1800 + 900 + 1800) / 7200)
    assert measure.utilization(rows, 0, 0, 3600) is None


# --- an Amendment 3 phase: measured ETAs and priors -----------------------------------------------------

def a3_campaign(root, *, samples=8, cutoff="2026-11-03T09:00:00+05:30"):
    root.mkdir(parents=True)

    def phase(task, name):
        runs = [{"arm": "nca", "task": task, "seed": s, "config": {"eval_budget": 20, "ppo_seeds": 1, "grid_size": 5,
                                                                   "ppo_timesteps": 1_000_000}} for s in (0, 1)]
        return {"task": task, "phase_id": name, "runs": runs, "ppo_timesteps": 1_000_000}
    plan = {"phases": [phase("Walker-v0", "W"), phase("Climber-v0", "C")],
            "amendment3": {"stop_dispatch_at": "2026-11-30T09:00:00+05:30",
                           "design": {"format_version": 2, "sequence": ["W", "C"], "unit_cutoffs": {"W": cutoff}}}}
    (root / "manifest.json").write_text(json.dumps({
        "campaign_id": root.name, "status": "running", "started_at": T0, "plan": plan, "mirror_dir": "/mnt/backup",
        "phase_status": {"W": {"status": "running", "started_at": T0,
                               "projection": {"seconds_per_training": 3600, "workers": 2}}},
        "worker_slots": {"slots": [[0], [1]]}}))
    rows = [{"run_key": f"nca/Walker-v0/grid_5/seed_{i % 2}", "eval_index": i // 2, "ppo_k": 0,
             "completed_at": T0 + (i // 2 + 1) * H,
             "result": {"started_at": T0 + (i // 2) * H, "finished_at": T0 + (i // 2 + 1) * H, "wall_clock_s": H,
                        "worker_slot": i % 2, "completed": True}} for i in range(samples)]
    write_rows(root / "journal.jsonl", rows)
    for seed in (0, 1):
        write_rows(root / "runs" / "nca" / "Walker-v0" / "grid_5" / f"seed_{seed}" / "run_log.jsonl",
                   [{"eval_index": i, "valid": True, "generation": 0} for i in range((samples + 1 - seed) // 2)])
    (root / "dispatch_status.json").write_text(json.dumps({"task": "W", "tasks_running": 4, "updated_at": T0 + 4 * H}))
    return root


def test_a_unit_is_measured_from_six_trainings_and_later_units_are_labelled_priors(tmp_path):
    data = measure.campaign(a3_campaign(tmp_path / "c"), T0 + 4 * H)
    walker, climber = data["units"]
    assert walker["eta_source"] == "measured" and walker["real_done"] == 8 and walker["real_expected"] == 40
    assert walker["eta_p50"] == pytest.approx(T0 + 20 * H, rel=1e-9)  # 32 left x 1 h / 2 busy workers
    assert walker["eta_p95"] > walker["eta_p50"] and walker["margin_s"] == pytest.approx(T0 + 48 * H - walker["eta_p95"])
    assert climber["eta_p50"] is None and data["eta"]["partial"] == "W" and data["planned_per_day"] == 48
    cell = {"seconds_per_million_steps": {"Climber-v0|5": {"mean": 3600.0, "sd": 0.0}}, "effective_workers": 2}
    climber = measure.campaign(tmp_path / "c", T0 + 4 * H, throughput=cell)["units"][1]
    assert climber["eta_source"] == "prior: bench x 1.45"
    assert climber["eta_p50"] - walker["eta_p50"] == pytest.approx(40 * 3600 * 1.45 / 2)
    cell["seconds_per_million_steps"]["Climber-v0|5"]["source"] = "journal"
    climber = measure.campaign(tmp_path / "c", T0 + 4 * H, throughput=cell)["units"][1]
    assert climber["eta_source"] == "prior: imported journal"
    few = measure.campaign(a3_campaign(tmp_path / "few", samples=5), T0 + 4 * H)
    assert few["units"][0]["eta_p50"] is None and few["eta"]["p50"] is None


def test_an_a3_view_never_shows_the_original_campaigns_hours(tmp_path):
    snapshot = dashboard.collect(str(a3_campaign(tmp_path / "c", samples=2)), now=T0 + 4 * H, telemetry={})
    assert snapshot["phase_eta_s"] == snapshot["campaign_eta_s"] == (None, None)
    assert snapshot["eta_source"] == "not measured yet" and snapshot["projection_total_h"] is None
    text = dashboard.render(snapshot)
    assert "ETA: not measured yet" in text and "Walker milestone" not in text and "P2 " not in text
    snapshot = dashboard.collect(str(a3_campaign(tmp_path / "m")), now=T0 + 4 * H, telemetry={})
    assert snapshot["eta_source"] == "measured" and snapshot["phase_eta_s"][0] == pytest.approx(16 * H)


def test_released_runs_are_not_planned_here_any_more(tmp_path):
    root = a3_campaign(tmp_path / "c")
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["plan"]["amendment3"]["design"]["units"] = {"W-nca-1": {"kind": "run", "key": "W", "arm": "nca", "seed": 1}}
    (root / "manifest.json").write_text(json.dumps(manifest))
    (root / "released_units.json").write_text(json.dumps({"units": {"W-nca-1": {}}}))
    unit = measure.campaign(root, T0 + 4 * H)["units"][0]
    assert (unit["runs_total"], unit["real_expected"]) == (1, 24)  # 8 done + 16 left of the run that stays


def test_the_headline(tmp_path, monkeypatch):
    root = a3_campaign(tmp_path / "c")
    now = T0 + 4 * H
    (root / "heartbeat.json").write_text(json.dumps({"ts": now - 30, "state": "running", "started_at": T0}))
    write_rows(root / "alerts.jsonl", [
        {"condition": "phase_started:W", "status": "active", "timestamp": now - 500},
        {"record": "delivery", "ts": now - 60, "kind": "run_complete", "title": "[lab] c: run x complete", "ok": False,
         "cause": "dns", "http_status": None, "attempts": 3, "topic_tail": "...abcd", "queued": True},
        {"record": "delivery", "ts": now - 5, "kind": "heartbeat", "title": "[lab] heartbeat c: RUNNING", "ok": True}])
    watch = tmp_path / ".watchdog" / "c.json"
    watch.parent.mkdir()
    watch.write_text(json.dumps({"last_tick": now - 20}))
    local = tmp_path / "local.yaml"
    local.write_text("machine_id: lab\ntimezone: Asia/Kolkata\ndaily_summary_time: '18:00'\n")
    (root / "launch_context.json").write_text(json.dumps({"local_config": str(local)}))
    snapshot = dashboard.collect(str(root), now=now, telemetry={})
    lines = dashboard.headline_lines(snapshot)
    assert lines[0] == "STATE RUNNING | unit W | 10.0% of the real trainings (8 of 80 expected)"
    assert lines[1].startswith("ETA unit: p50 2026-11-02 05:00 IST, p95 ") and "(measured), margin to its cutoff +" in lines[1]
    assert "(only up to W)" in lines[2]
    assert lines[3].endswith("[lab] c: run x complete: waiting in the outbox (dns)")
    assert lines[4] == ("Next daily summary: 2026-11-01 18:00 IST | watchdog tick 20 s ago | heartbeat 30 s ago | "
                        "last mirror n/a")
    assert snapshot["last_alert"]["condition"] == "phase_started:W"  # a delivery record is not an alert
    (root / "intent.json").write_text(json.dumps({"intent": "STOPPED_OA", "revision": 2, "set_at": now}))
    assert dashboard.collect(str(root), now=now, telemetry={})["headline"]["state"].startswith("STOPPED_OA")
    (root / "intent.json").unlink()
    stale = dashboard.collect(str(root), now=now + 2 * H + 30, telemetry={})["headline"]["state"]
    assert stale == "RUNNING but the scheduler's heartbeat is 121 min old"


def test_the_phase_key_survives_the_generation_loop(tmp_path):
    """collect() used to overwrite its own phase key with an (arm, seed) pair."""
    root = a2_campaign(tmp_path / "a2", status="running")
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["phase_status"] = {"Walker-v0:s0": {"status": "running", "started_at": T0}}
    (root / "manifest.json").write_text(json.dumps(manifest))
    (root / "dispatch_status.json").write_text(json.dumps({"task": "Walker-v0:s0", "tasks_running": 1,
                                                           "run_generations": {"nca/Walker-v0/seed_0": 7}}))
    snapshot = dashboard.collect(str(root), now=T0 + H, telemetry={})
    assert snapshot["phase"] == "Walker-v0:s0" and snapshot["generation"][("nca", 0)] == 7


# --- a screen (STATUS-DIAG-ACER: 6 workers, Carrier-v0, at 12:20 on 12-04) --------------------------------

NOISE_FINISH = {  # worker slot -> finish times (h) of its noise repeats; the curves ended at hour 0
    0: (4.9, 10.0, 14.85, 19.7), 1: (5.0, 10.2, 15.1), 2: (5.0, 10.1, 15.1),
    3: (5.0, 10.3, 15.1), 4: (5.05, 10.2, 15.15), 5: (5.1, 10.2, 15.27)}


def screen_campaign(root, *, noise=True):
    root.mkdir(parents=True)
    start = T0
    plan = {"phases": [], "stages": [], "amendment3": {"stop_dispatch_at": "2026-12-18T18:00:00+05:30", "design": {
        "format_version": 2, "sequence": ["S-Carrier", "E3-Carrier"], "unit_cutoffs": {},
        "screens": [{"id": "S-Carrier", "primary": "Carrier-v0", "fallback": "Carrier-v1", "slot": "Carrier"}],
        "pending_phases": [{"id": "E3-Carrier", "primary": "Carrier-v0", "screen": "S-Carrier"}]}}}
    (root / "manifest.json").write_text(json.dumps({
        "campaign_id": root.name, "status": "running", "started_at": start, "plan": plan,
        "phase_status": {"S-Carrier": {"status": "running", "started_at": start}},
        "worker_slots": {"slots": [[n] for n in range(6)]}}))
    out = root / "screens" / "S-Carrier"
    barrier = start + 5.2 * H

    def row(key, steps, slot, began, ended):
        return {"key": key, "task": "Carrier-v0", "timesteps": steps, "completed": True, "worker_slot": slot,
                "wall_clock_s": ended - began, "started_at": began, "finished_at": ended, "fitness": 1.0}
    write_rows(out / "curves.jsonl", [row(f"curve{n}", 2_000_000, n, start, start + (5.0 + 0.04 * n) * H) for n in range(6)])
    if noise:
        rows = []
        for slot, ends in NOISE_FINISH.items():
            began = barrier
            for hours in ends:
                rows.append(row(f"noise{slot}-{hours}", 1_500_000, slot, began, barrier + hours * H))
                began = barrier + hours * H
        write_rows(out / "noise.jsonl", rows)
    (root / "dispatch_status.json").write_text(json.dumps({"task": "S-Carrier", "tasks_running": 5, "tasks_queued": 0}))
    return root, barrier


def test_a_screen_shows_its_stages_and_a_stage_based_eta(tmp_path):
    root, barrier = screen_campaign(tmp_path / "s")
    now = barrier + 19.95 * H
    data = measure.campaign(root, now)
    screen, pending = data["units"]
    assert screen["stages"] == {"Carrier-v0": {"curves": {"done": 6, "total": 6}, "noise": {"done": 19, "total": 24},
                                               "random": {"done": 0, "total": 12}}}
    assert (screen["real_done"], screen["real_expected"]) == (25, 42)
    # the report's own projection: noise done about 20 min from now, then two waves of ~5 h: hour 30.2 to 30.9
    assert 30.0 < (screen["eta_p50"] - barrier) / H < 30.8 and screen["eta_p95"] > screen["eta_p50"]
    assert screen["eta_source"] == "measured" and pending["eta_p50"] is None and data["eta"]["partial"] == "S-Carrier"
    snapshot = dashboard.collect(str(root), now=now, telemetry={})
    assert (snapshot["phase_completed"], snapshot["phase_total"], snapshot["unit_kind"]) == (25, 42, "screen")
    text = dashboard.render(snapshot)
    assert "Phase 25/42 screen trainings" in text
    assert "S-Carrier [running]: 25/42 trainings (Carrier-v0 curves 6/6, noise 19/24, random 0/12)" in text
    assert "E3-Carrier [pending]: waits for its screen" in text
    assert data["utilization_24h"] > 0.9


def test_a_screens_fallback_counts_only_once_it_started(tmp_path):
    root, barrier = screen_campaign(tmp_path / "s")
    assert list(measure.campaign(root, barrier)["units"][0]["stages"]) == ["Carrier-v0"]
    write_rows(root / "screens" / "S-Carrier" / "random.jsonl",
               [{"key": f"r{n}", "task": "Carrier-v0", "completed": True, "wall_clock_s": 1.0} for n in range(12)])
    with open(root / "screens" / "S-Carrier" / "curves.jsonl", "a") as handle:
        handle.write(json.dumps({"key": "curve|Carrier-v1", "task": "Carrier-v1", "completed": True, "timesteps": 2_000_000,
                                 "wall_clock_s": 5 * H}) + "\n")
    unit = measure.campaign(root, barrier)["units"][0]
    assert unit["real_expected"] == 84 and unit["current_task"] == "Carrier-v1"


def test_screen_rows_written_before_ops_still_count(tmp_path):
    root, barrier = screen_campaign(tmp_path / "s")
    for name in ("curves", "noise"):
        path = root / "screens" / "S-Carrier" / f"{name}.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        write_rows(path, [{k: v for k, v in row.items() if k not in ("started_at", "finished_at")} for row in rows])
    unit = measure.campaign(root, barrier + 20 * H)["units"][0]
    assert unit["real_done"] == 25 and unit["eta_p50"] > barrier + 20 * H


def test_the_stage_simulation():
    assert measure._stage_seconds(12, 8, [], 0, 100) == 200            # two waves
    assert measure._stage_seconds(5, 6, [0] * 5, 90, 100) == 10        # the last five are nearly done
    assert measure._stage_seconds(8, 2, [0, 0], 50, 100) == 350


def test_the_screen_dispatcher_writes_status_after_each_change_and_full_rows(tmp_path):
    class Pool:
        def __init__(self):
            self.tasks = []

        def submit_ppo_task(self, task, timeout_s):
            self.tasks.append((task, timeout_s))

        def next_ppo_result(self, **_kw):
            task, _limit = self.tasks.pop(0)
            return task, SimpleNamespace(fitness=1.0, completed=True, reason=None, curve=None, wall_clock_s=9.0,
                                         worker_slot=1, worker_pid=11, cpu_ids=[3], cpu_seconds=8.0, cpu_limit_s=None,
                                         started_at=100.0, finished_at=109.0)
    statuses = []
    scheduler = SimpleNamespace(root=str(tmp_path), plan=None, stop_requested=False, prefetch=1, grace_s=1,
                                affinity_plan=SimpleNamespace(n_workers=2), _cutoff_reached=lambda: False,
                                _gate=lambda n: True, _owner_halt=lambda: False, _abort_kwargs=dict,
                                _stop_on_cpu_timeout=lambda t, r: False, _event=lambda *a: None,
                                _dispatch_status=lambda running, queued, task: statuses.append((running, queued)))
    runner = a3_units_runtime.ScreenRunner(scheduler, SimpleNamespace(key="S-X"), Pool())
    body = [[3] * 5 for _ in range(5)]
    items = [(f"k{n}", {"task": "Walker-v0", "body": "b"}, {"task": "Walker-v0", "body": body, "seed": 1,
                                                            "timesteps": 10, "interval": None}) for n in range(4)]
    path = tmp_path / "screens" / "S-X" / "noise.jsonl"
    path.parent.mkdir(parents=True)
    assert runner._dispatch(items, path) is True
    assert statuses == [(1, 3), (2, 2), (3, 1), (2, 1), (3, 0), (2, 0), (1, 0), (0, 0)]
    row = json.loads(path.read_text().splitlines()[0])
    from evodevo.extension import spec
    assert (row["started_at"], row["finished_at"], row["cpu_limit_s"]) == (100.0, 109.0, spec.CURVE_TIMEOUT_S)
    assert row["cpu_s"] == 8.0


# --- telemetry ------------------------------------------------------------------------------------------

def test_the_view_samples_the_cpu_for_one_second_and_the_scheduler_does_not_wait(tmp_path, monkeypatch):
    import psutil
    asked = []
    monkeypatch.setattr(psutil, "cpu_percent", lambda percpu, interval: asked.append(interval) or [10.0, 30.0])
    monkeypatch.setattr(machine, "read_heat", lambda **kw: {"available": True, "hot": False, "temperature_c": 61.0,
                                                            "source": "hwmon:k10temp:Tctl"})
    root = a2_campaign(tmp_path / "a2")
    dashboard.collect(str(root), now=T0 + 20 * H)
    snapshot = dashboard.collect(str(root), now=T0 + 20 * H, cpu_interval=1.0)
    assert asked == [None, 1.0] and snapshot["cpu_percent"] == 20.0
    text = dashboard.render(snapshot)
    assert "temp 61.0 °C (hwmon:k10temp:Tctl)" in text and " GB used, " in text and " GB available" in text


def test_wsl_has_no_temperature_unless_a_file_is_configured(tmp_path):
    assert machine.read_heat("wsl") == {"available": False, "hot": False, "reason": "not available (WSL)"}
    import time
    path = tmp_path / "sensors.json"
    path.write_text(json.dumps({"format": machine.SENSORS_FORMAT, "status": "ok", "ts": time.time(), "package_c": 70.0}))
    assert machine.read_heat("wsl", sensors_file=str(path))["temperature_c"] == 70.0


# --- JSON, the entry points and CAMPAIGN_COMPLETE.txt ------------------------------------------------------

def test_status_json_is_one_object_without_fitness(tmp_path):
    a2_campaign(tmp_path / "a2")
    for argv in (["-m", "evodevo.campaign", "status", "--json", "--campaign", "a2"],
                 ["-m", "evodevo.campaign.a3_launch", "status", "--json", "--campaign-id", "a2"]):
        result = subprocess.run([sys.executable, *argv, "--output-root", str(tmp_path)], cwd=REPO, text=True,
                                capture_output=True, timeout=120, env={**os.environ, "PYTHONPATH": str(REPO)})
        assert result.returncode == 0, result.stderr
        data = json.loads(result.stdout)
        assert data["format"] == "evodevo-status-v1" and data["headline"]["state"] == "COMPLETE"
        assert data["measured"]["real_done"] == 15 and "fitness" not in result.stdout
    lines = []
    args = SimpleNamespace(output_root=str(tmp_path), campaign_id="absent", json=True)
    assert a3_launch.show_status(args, out=lines.append) == 0 and json.loads(lines[0])["campaign_status"] is None


def test_the_snapshot_keeps_the_keys_the_scheduler_reads(tmp_path):
    snapshot = dashboard.collect(str(a2_campaign(tmp_path / "a2")), now=T0 + 20 * H, telemetry={})
    for key in ("campaign_id", "phase", "unit_kind", "task", "elapsed_s", "phase_completed", "phase_total", "generation",
                "tasks_running", "tasks_queued", "completed_evaluations", "worker_rss_bytes", "total_evaluations",
                "completed_ppo", "throughput_now_per_h", "throughput_average_per_h", "hourly_rates_24h", "phase_eta_s",
                "campaign_eta_s", "eta_source", "worker_count", "worker_utilization_since_phase_start",
                "worker_utilization_last_hour", "phase_completion_fraction", "phase_started_at", "future_eta_source",
                "walker_milestone_epoch", "walker_milestone_reached", "p2_mean_h", "p2_p95_h", "guard_h", "estimate_v2",
                "projection_total_h", "projection_exceeds_432h", "infra_failure_count", "last_error",
                "seconds_since_last_task", "last_alert", "alert_states", "mirror_disabled", "notify_disabled",
                "same_disk_mirror", "last_mirror_success", "as_of_epoch", "campaign_status", "campaign_complete",
                "phase_transitioning", "campaign_status_object"):
        assert key in snapshot, key
    assert len(snapshot["phase_eta_s"]) == len(snapshot["campaign_eta_s"]) == 2


def test_campaign_complete_names_the_screens_trainings(tmp_path):
    root, barrier = screen_campaign(tmp_path / "s")
    text = completion_lines(measure.campaign(root, barrier + 30 * H))
    assert text.startswith("PPO trainings completed: 25 (screen 25)\n")
    assert "no evolution unit ran in this campaign, so its evaluation count is 0; its work is the 25 trainings" in text
    text = completion_lines(measure.campaign(a2_campaign(tmp_path / "a2"), T0 + 20 * H))
    assert "PPO trainings completed: 15 (evolution 10, re-evaluation 5)" in text and "Note:" not in text
    assert "Slots excluded (champion without a valid body, nothing to train): 5" in text


def test_measure_is_standard_library_only():
    code = textwrap.dedent("""
        import sys
        for name in ("numpy", "torch", "yaml", "evogym", "psutil", "stable_baselines3", "gymnasium"):
            sys.modules[name] = None
        import evodevo.campaign.measure
    """)
    subprocess.run([sys.executable, "-c", code], cwd=REPO, check=True, env={**os.environ, "PYTHONPATH": str(REPO)})
