"""Synthetic measurements exercise all machine plans without a campaign."""
import copy
import dataclasses
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from evodevo.campaign import amend3, units
from evodevo.campaign.amend2 import champions_for_stage, planned_trainings
from evodevo.campaign.plan import CampaignPlan, RunPlan
from evodevo.campaign.scheduler import CampaignScheduler, encoder_and_config_for
from evodevo.experiments.benchmark import BenchmarkConfig
from evodevo.extension import a3_derive as derive, a3_measure as measure
from evodevo.extension.a3_io import ROOT, write_json


@pytest.fixture
def inputs(tmp_path):
    screen = {"format": "evodevo-a3-screen-decisions-v1", "status": "FINAL", "label": "TEST",
              "selected": {"carrying": "Carrier-v0", "pushing": "Pusher-v0"},
              "tasks": {t: {"passed": True, "ppo_timesteps": 1_000_000, "ppo_seeds": 1}
                        for t in ("Carrier-v0", "Pusher-v0")}}
    screen_path = tmp_path / "screen.json"
    write_json(screen_path, screen)
    benches = []
    for machine in ("mac", "msi", "i7"):
        cells = {}
        for task, cost, budget in (("Walker-v0", 10, 1_000_000), ("UpStepper-v0", 12, 1_200_000),
                                   ("Carrier-v0", 20, 1_000_000), ("Pusher-v0", 15, 1_000_000)):
            for grid in (5, 7):
                cells[f"{task}|{grid}"] = {"measured_seconds_mean": cost * (1.7 if grid == 7 else 1) / 5,
                                          "protocol_seconds_mean": cost * (1.7 if grid == 7 else 1),
                                          "protocol_seconds_sd": 0.0, "protocol_timesteps": budget,
                                          "protocol_cost_ratio_to_walker5": cost / 10}
        path = tmp_path / f"bench_{machine}.json"
        write_json(path, {"format": "evodevo-a3-bench-v1", "label": "TEST", "machine": {"name": machine},
                          "workers": 14 if machine == "i7" else 8, "physical_cores": 16, "cells": cells})
        benches.append(path)
    estimate = tmp_path / "lab.json"
    write_json(estimate, {"workers": 18, "inputs": {"busy_s_per_walker_training": 10,
                                                    "walker_utilization": 0.9, "backtest_relative_error": 0.07,
                                                    "cost_ratios": {"UpStepper-v0": {"ratio": 1.2}}}})
    return {"screen": screen_path, "bench": benches, "lab_estimate": estimate,
            "allow_test": True, "output_root": tmp_path / "generated", "commit": "test-fixed-commit"}


@pytest.mark.parametrize("multiplier,evaluations,seeds", [(1.0, 300, 5), (1.8, 300, 5),
    (1.80001, 200, 5), (2.8, 200, 5), (2.80001, 200, 3)])
def test_b18_boundaries(multiplier, evaluations, seeds):
    result = measure.b18(multiplier)
    assert result["eval_budget"] == evaluations and result["seeds"] == list(range(seeds))


@pytest.mark.parametrize("machine", derive.MACHINES)
def test_derive_determinism_check_and_all_four_plans_build(inputs, machine):
    first = derive.write(machine, **inputs)
    config_path, record_path = derive.paths(machine, inputs["output_root"])
    original = {p: p.read_bytes() for p in (config_path, record_path, record_path.with_suffix(".md"))}
    second = derive.write(machine, **inputs)
    assert first == second
    assert all(p.read_bytes() == value for p, value in original.items())
    assert derive.check(machine, output_root=inputs["output_root"], allow_test=True) == []
    plan = CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config_path)), allow_test_record=True)
    assert plan.config_hash == first["plan_hash"]
    assert CampaignPlan.from_dict(plan.to_dict()).config_hash == plan.config_hash
    assert [u["key"] for u in units.plan_units(plan.to_dict())] == [getattr(u, "key", getattr(u, "stage_id", None)) for u in plan.units()]
    for phase in plan.phases:
        for run in phase.runs:
            assert f"grid_{run.config['grid_size']}" in run.run_key
            encoder, config = encoder_and_config_for(run)
            assert encoder.grid_shape == tuple(config.grid_shape)
            assert config.cache_enabled
    if machine in {"msi", "lab"}:
        assert plan.units()[1] == plan.stages[0]
        assert planned_trainings(dataclasses.asdict(plan.stages[0]), plan.to_dict()) == 50
        assert plan.phases[1].runs[0].config["eval_budget"] == 200
    if machine == "i7":
        assert first["workers"] == 14
        assert BenchmarkConfig.from_yaml(str(config_path)).factors["dev_steps"] == 320
        assert plan.phases[0].runs[0].config["campaign_encoder_kwargs"]["dev_steps"] == 320


@pytest.mark.parametrize("target", ["yaml", "json", "markdown", "input"])
def test_check_refuses_every_kind_of_hand_edit(inputs, target):
    derive.write("mac", **inputs)
    config, record = derive.paths("mac", inputs["output_root"])
    path = {"yaml": config, "json": record, "markdown": record.with_suffix(".md"), "input": inputs["bench"][0]}[target]
    path.write_text(path.read_text() + "\n")
    assert derive.check("mac", output_root=inputs["output_root"], allow_test=True)


def test_assignment_uses_protocol_cost_times_k_and_is_order_independent(inputs):
    screen = json.loads(inputs["screen"].read_text())
    bench = json.loads(inputs["bench"][0].read_text())
    assert derive.assignment(screen, bench)["mac"] == "Carrier-v0"
    screen["tasks"]["Pusher-v0"]["ppo_seeds"] = 2
    assert derive.assignment(screen, bench)["mac"] == "Pusher-v0"
    screen["selected"] = dict(reversed(list(screen["selected"].items())))
    assert derive.assignment(screen, bench)["mac"] == "Pusher-v0"


def test_assignment_refuses_unregistered_tasks_that_would_break_namespaces(inputs):
    screen = json.loads(inputs["screen"].read_text())
    bench = json.loads(inputs["bench"][0].read_text())
    screen["selected"]["pushing"] = "Walker-v0"
    screen["tasks"]["Walker-v0"] = {"passed": True, "ppo_seeds": 1}
    with pytest.raises(ValueError, match="registered carrying"):
        derive.assignment(screen, bench)


def test_all_four_run_namespaces_are_disjoint(inputs):
    plans = {}
    for machine in derive.MACHINES:
        record = derive.derive(machine, **inputs)
        plans[machine] = amend3.build_plan(BenchmarkConfig([], [], [], profile="campaign", amendment3=record["campaign_spec"]))
    assert derive.collision_check(plans) == 80
    assert derive.registered_collision_check()["assignment_cases"] == 8
    with pytest.raises(ValueError, match="collision"):
        derive.collision_check({"one": plans["msi"], "two": plans["msi"]})


def test_late_task_keeps_block_one_and_runtime_skips_unfinishable_block(inputs):
    path = inputs["bench"][0]
    bench = json.loads(path.read_text())
    bench["cells"]["Carrier-v0|5"]["protocol_seconds_mean"] = 10000
    write_json(path, bench)
    record = derive.derive("mac", **inputs)
    design = record["campaign_spec"]["design"]
    assert len(design["phases"]) == 1
    assert any("keep block 1 only" in rule for rule in record["rules_applied"])
    plan = amend3.build_plan(BenchmarkConfig([], [], [], profile="campaign", amendment3=record["campaign_spec"]))
    epoch = amend3.parse_instant(record["plan_start"]).timestamp()
    assert amend3.block_skip_reason(plan.amendment3, plan.phases[0].key, epoch)


def test_mac_reevaluation_condition_uses_actual_completions_strictly_before_deadline(inputs):
    record = derive.derive("mac", **inputs)
    plan = amend3.build_plan(BenchmarkConfig([], [], [], profile="campaign", amendment3=record["campaign_spec"]))
    cutoff = amend3.parse_instant(derive.REEVAL_DEADLINE).timestamp()
    key = plan.stages[0].stage_id
    states = {p.key: {"status": "complete", "ended_at": cutoff - 1} for p in plan.phases}
    assert amend3.conditional_stage_skip(plan.amendment3, key, states, cutoff - 1) is None
    states[plan.phases[-1].key]["ended_at"] = cutoff
    assert amend3.conditional_stage_skip(plan.amendment3, key, states, cutoff)["rule"] == "all_runs_finished_before"


def test_later_seed_block_cannot_start_after_first_block_was_skipped(inputs):
    record = derive.derive("i7", **inputs)
    plan = amend3.build_plan(BenchmarkConfig([], [], [], profile="campaign", amendment3=record["campaign_spec"]))
    unit = plan.phases[1]
    scheduler = SimpleNamespace(plan=plan, override_cutoff=False, clock=lambda: 0)
    skipped = CampaignScheduler._block_skip(scheduler, unit, unit.key, True,
                                             {plan.phases[0].key: {"status": "skipped"}})
    assert skipped["rule"] == "required_block_not_complete"


def test_new_design_cannot_remove_its_required_decision_record(inputs):
    record = derive.derive("msi", **inputs)
    with pytest.raises(ValueError, match="locked decision record"):
        CampaignPlan.from_benchmark(BenchmarkConfig([], [], [], profile="campaign", amendment3=record["campaign_spec"]))


def test_a3_estimate_feeds_calendar_and_stall_reader(inputs):
    from evodevo.campaign import estimate
    from evodevo.campaign.dry_run import _design_matches_v2
    record = derive.derive("mac", **inputs)
    plan = amend3.build_plan(BenchmarkConfig([], [], [], profile="campaign", amendment3=record["campaign_spec"]))
    assert estimate.is_v2(record)
    assert _design_matches_v2(plan, record)[0]
    for unit in plan.units():
        key = getattr(unit, "key", getattr(unit, "stage_id", None))
        assert estimate.phase_band(record, key)["p95"] > 0
        assert estimate.unit_p95_ecore_s(record, key) > 0


def test_a3_champion_uses_validity_before_negative_fitness(inputs, tmp_path):
    from evodevo.campaign.amend2 import _champion_from_run
    body = [[3, 1, 2, 0, 0]] + [[0] * 5 for _ in range(4)]
    rows = [{"body": body, "body_hash": "valid", "valid": True, "fitness": -20.0, "eval_index": 0},
            {"body": body, "body_hash": "invalid", "valid": False, "fitness": -10.0, "eval_index": 1}]
    (tmp_path / "run_log.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    champion = _champion_from_run(tmp_path, "Carrier-v0", "direct", 0, 2,
                                  "a3-mac", "commit", "campaign", "p", grid_size=5, valid_first=True)
    assert champion.valid and champion.fitness == -20.0 and "grid_5" in champion.run_key


def test_bench_extrapolation_worker_samples_and_b18():
    rows = [{"task": task, "grid": grid, "wall_clock_s": seconds, "fitness": 1.0, "completed": True, "worker_slot": worker}
            for task, grid, seconds in (("Walker-v0", 5, 10), ("Walker-v0", 7, 28), ("Carrier-v0", 5, 20))
            for worker in (0, 1)]
    result = measure.summarize_bench(rows, {"Walker-v0": 1_000_000, "Carrier-v0": 500_000}, {"name": "mac"}, 2, 10)
    cell = result["cells"]["Carrier-v0|5"]
    assert cell["protocol_seconds_mean"] == 50
    assert cell["raw_step_cost_ratio_to_walker5"] == 2
    assert cell["protocol_cost_ratio_to_walker5"] == 1
    assert len(cell["seconds_per_training_per_worker"]) == 2
    assert result["B18"]["Walker-v0"]["seeds"] == list(range(5))


def _screen_rows(finals=(10, 8, 6, 4, 2, 1), random_fitness=0.5):
    curves = [{"body": f"b{i}", "curve": [[t, final * min(t / 500_000, 1)] for t in range(100_000, 2_000_001, 100_000)],
               "completed": True, "fitness": final} for i, final in enumerate(finals)]
    noise = [{"body": f"b{i}", "fitness": final, "completed": True} for i, final in enumerate(finals) for _ in range(4)]
    chosen = measure.rules.decide_budget("Carrier-v0", {r["body"]: r["curve"] for r in curves}).ppo_timesteps
    random = [{"fitness": random_fitness, "completed": True, "timesteps": chosen} for _ in range(12)]
    return curves, noise, random


def test_screen_uses_registered_rules_floor_ceiling_and_minimum_return():
    rows = _screen_rows()
    result = measure.screen_decision("Carrier-v0", *rows)
    assert result["passed"] and 500000 <= result["ppo_timesteps"] <= 1500000
    assert result["ppo_seeds"] == 1 and result["minimum_valid_episode_return"] == 0.2
    assert measure.screen_decision("Carrier-v0", *_screen_rows(random_fitness=9))["CEILING"]
    assert measure.screen_decision("Carrier-v0", *_screen_rows(finals=(-1,) * 6))["FLOOR"]
    curves, noise, random = _screen_rows()
    random.pop()
    assert not measure.screen_decision("Carrier-v0", curves, noise, random)["measurements_complete"]


def test_production_derive_refuses_test_measurements(inputs):
    with pytest.raises(ValueError, match="production measurements"):
        derive.derive("mac", **{**inputs, "allow_test": False})


class FakePool:
    def __init__(self):
        self.pending, self.submitted = [], []

    def submit_ppo_task(self, task, timeout_s=None):
        self.pending.append(task)
        self.submitted.append(task)

    def next_ppo_result(self, **kwargs):
        if not self.pending:
            return None
        task = self.pending.pop(0)
        curve = [[t, 10 * min(t / 500000, 1)] for t in range(100000, 2000001, 100000)] if task.curve_eval_interval else []
        random = task.run_key.startswith("random|")
        fitness = (20 if task.task == "Pusher-v0" else 0.1) if random else 10
        seconds = (12 if task.task == "UpStepper-v0" else 10) * (2.5 if task.body.shape == (7, 7) else 1)
        return task, SimpleNamespace(fitness=fitness, completed=True, reason=None, curve=curve,
                                     wall_clock_s=seconds, cpu_seconds=seconds * 0.8, worker_slot=0, worker_pid=123, cpu_ids=[0])

    def shutdown(self, **kwargs):
        pass


@pytest.fixture
def fake_measurements(monkeypatch):
    pools = []
    def proxies(out, reference=None):
        out.mkdir(parents=True, exist_ok=True)
        body = np.zeros((5, 5), dtype=int)
        body[2, 1:4] = [1, 3, 2]
        value = {"bodies": {f"b{i}": {"body": body.tolist()} for i in range(6)}}
        write_json(out / "bodies.json", value)
        return value
    def open_pool(workers, **kwargs):  # F10: the bench asks for timeout_clock="cpu"
        pool = FakePool()
        pools.append(pool)
        return pool, SimpleNamespace(physical_count=16), None
    monkeypatch.setattr(measure, "fixed_proxies", proxies)
    monkeypatch.setattr(measure, "_open_pool", open_pool)
    return pools


def test_screen_fallback_and_resume(tmp_path, fake_measurements):
    args = (["Carrier-v0", "Pusher-v0"], {"Carrier-v0": "BeamToppler-v0", "Pusher-v0": "Pusher-v1"},
            2, tmp_path / "screen", tmp_path / "decisions.json")
    result = measure.screen(*args)
    assert result["selected"] == {"Carrier-v0": "Carrier-v0", "Pusher-v0": "Pusher-v1"}
    assert set(result["tasks"]) == {"Carrier-v0", "Pusher-v0", "Pusher-v1"}
    assert result["tasks"]["Pusher-v0"]["CEILING"]
    random_tasks = [t for t in fake_measurements[0].submitted if t.run_key.startswith("random|")]
    assert len(random_tasks) == 36
    assert all(t.timesteps == result["tasks"][t.task]["ppo_timesteps"] for t in random_tasks)
    assert len(fake_measurements[0].submitted) == 126
    assert all(t.timesteps == 2_000_000 for t in fake_measurements[0].submitted if t.curve_eval_interval)
    measure.screen(*args)
    assert not fake_measurements[-1].submitted


def test_bench_orchestration_200k_and_automatic_baseline(tmp_path, fake_measurements):
    result = measure.bench(["UpStepper-v0"], [7], 2, 3, tmp_path / "benchmark.json", machine="msi")
    assert len(fake_measurements[0].submitted) == 12
    assert {t.timesteps for t in fake_measurements[0].submitted} == {200000}
    assert result["B18"]["Walker-v0"]["eval_budget"] == 200
    assert result["cells"]["UpStepper-v0|5"]["protocol_seconds_mean"] == 72
    assert result["machine"]["name"] == "msi"


@pytest.mark.parametrize("tasks", [("Carrier-v0", "BeamToppler-v0"), ("Pusher-v0", "Pusher-v1")])
def test_bench_cli_writes_both_candidates_before_the_screen(tmp_path, fake_measurements, tasks):
    from evodevo.campaign import localcfg
    from evodevo.extension import amend3

    output, local = tmp_path / "bench.json", tmp_path / "campaign.local.yaml"
    local.write_text("machine_id: mac\n")
    assert amend3.main(["bench", "--tasks", ",".join(tasks), "--workers", "2", "--trainings", "2",
                        "--out", str(output), "--local-config", str(local), "--write-local-throughput"]) == 0
    submitted = fake_measurements[0].submitted
    assert len(submitted) == 6 and {t.timesteps for t in submitted} == {200_000}
    result = json.loads(output.read_text())
    cells = localcfg.throughput_settings(localcfg.read_raw(str(local)))["seconds_per_million_steps"]
    for task in tasks:
        key = f"{task}|5"
        assert result["cells"][key]["protocol_timesteps"] is None
        assert result["cells"][key]["protocol_seconds_mean"] is None
        assert cells[key] == {"mean": 50.0, "sd": 0.0, "cpu_mean": 40.0}
    assert all(not path.endswith("A3_SCREEN_DECISIONS.json") for path in result["provenance"]["inputs"])


def test_resume_refuses_a_different_measurement_machine(tmp_path, fake_measurements, monkeypatch):
    path = tmp_path / "benchmark.json"
    measure.bench(["Walker-v0"], [5], 2, 1, path, machine="mac")
    monkeypatch.setattr(measure.platform, "node", lambda: "a-different-machine")
    with pytest.raises(ValueError, match="measurement inputs changed"):
        measure.bench(["Walker-v0"], [5], 2, 1, path, machine="mac")


def test_failed_training_is_retried_without_deleting_history(tmp_path):
    path = tmp_path / "rows.jsonl"
    write = {"key": "retry", "completed": False, "fitness": None}
    path.write_text(json.dumps(write) + "\n")
    task = SimpleNamespace(run_key="", curve_eval_interval=None, task="Walker-v0", body=np.ones((5, 5)), seed=1, timesteps=200000)
    pool = FakePool()
    rows = measure.run_items(pool, [("retry", {"task": "Walker-v0"}, task)], path)
    assert len(pool.submitted) == 1 and len(rows) == 1 and rows[0]["completed"]
    assert len(path.read_text().splitlines()) == 2


@pytest.mark.parametrize("machine", derive.MACHINES)
def test_tiny_surrogate_execution_with_reevaluation(inputs, tmp_path, monkeypatch, machine):
    import evodevo.campaign.scheduler as scheduler_module
    record = derive.derive(machine, **inputs)
    plan = amend3.build_plan(BenchmarkConfig([], [], [], profile="campaign", amendment3=record["campaign_spec"]))
    payload = plan.to_dict()
    for phase in payload["phases"]:
        for run in phase["runs"]:
            run["config"].update(population_size=2, offspring_size=2, eval_budget=2)
    for stage in payload.get("stages", []):
        stage["n"] = 1
    synthetic_deadline = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).isoformat()
    for condition in payload["amendment3"]["design"].get("stage_conditions", {}).values():
        condition["all_runs_finished_before"] = synthetic_deadline
    rehearsal = CampaignPlan.from_dict(payload)
    monkeypatch.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
    before_registered_cutoffs = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc).timestamp()
    scheduler = CampaignScheduler(rehearsal, f"tiny-{machine}", output_root=tmp_path / "runs", workers=1,
                                  mode="surrogate", no_mirror=True, cpu_profile="unpinned",
                                  local_config=str(tmp_path / "missing.yaml"),
                                  clock=lambda: before_registered_cutoffs)
    scheduler.run()
    root = Path(scheduler.root)
    manifest = json.loads((root / "manifest.json").read_text())
    assert manifest["status"] == "complete"
    assert all(v["status"] == "complete" for v in manifest["phase_status"].values())
    for phase in rehearsal.phases:
        for run in phase.runs:
            assert len((root / "runs" / run.run_key / "run_log.jsonl").read_text().splitlines()) == 2
    if rehearsal.stages:
        assert (root / "reeval.jsonl").is_file()


@pytest.mark.parametrize("change", ["encoder kwargs", "plan hash", "removed input hash"])
def test_launch_plan_rejects_matching_yaml_and_record_edits(inputs, change):
    record = derive.write("msi", **inputs)
    config_path, record_path = derive.paths("msi", inputs["output_root"])
    if change == "encoder kwargs":
        phase = record["campaign_spec"]["design"]["phases"][0]
        phase["runs"][0]["config"]["campaign_encoder_kwargs"]["empty_prob"] = 0.1
    elif change == "plan hash":
        record["plan_hash"] = "bad"
    else:
        del record["inputs"]["evodevo/evolution/samplers.py"]
    write_json(record_path, record)
    config_path.write_text(derive.render_yaml(record, record_path))
    with pytest.raises(ValueError, match="canonical derivation"):
        CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config_path)), allow_test_record=True)


def test_a3_finals_and_champions_rank_no_valid_below_all_valid_returns():
    import pandas as pd
    from evodevo.analysis.aggregate import best_fitness_curve, per_seed_finals
    from evodevo.campaign.milestone import _best_row, _primary_summary, _stats

    rows = pd.DataFrame([
        {"encoder": "direct", "seed": 0, "eval_index": 0, "fitness": -10.0, "valid": False},
        {"encoder": "direct_v", "seed": 0, "eval_index": 0, "fitness": -10.0, "valid": False},
        {"encoder": "direct_v", "seed": 0, "eval_index": 1, "fitness": -20.0, "valid": True},
        {"encoder": "direct_v", "seed": 0, "eval_index": 2, "fitness": -10.0, "valid": False},
    ])
    valid_run = rows[rows["encoder"] == "direct_v"]
    assert best_fitness_curve(valid_run, valid_first=True).iloc[1:].tolist() == [-20.0, -20.0]
    assert _best_row(valid_run, valid_first=True)["eval_index"] == 1
    assert _best_row(rows[rows["encoder"] == "direct"], valid_first=True) is None
    assert per_seed_finals(rows) == {"direct": [-10.0], "direct_v": [-10.0]}
    finals = per_seed_finals(rows, valid_first=True)
    assert finals == {"direct": [None], "direct_v": [-20.0]}
    assert _stats(finals)[1][0]["a12"] == 0
    assert _primary_summary(finals, "COMPLETE", 1, valid_first=True)[0]["n_no_valid"] == 1
