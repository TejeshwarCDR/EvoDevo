"""I7: REHEARSAL plans from `amend3 derive --rehearsal` and the --rehearsal launch gate."""
import argparse
import json

import pytest

from evodevo.campaign import a3_launch
from evodevo.campaign.plan import CampaignPlan
from evodevo.campaign.scheduler import _plan_from_config, cli_main
from evodevo.experiments.benchmark import BenchmarkConfig
from evodevo.extension import a3_derive as derive
from evodevo.extension.a3_io import write_json

from .test_a3_i6b import inputs  # noqa: F401  (synthetic measurement fixture)


def _relabel(path, label, protocol_timesteps=None):
    value = json.loads(path.read_text())
    value["label"] = label
    if protocol_timesteps:
        for cell in value.get("cells", {}).values():
            cell["protocol_timesteps"] = protocol_timesteps
        for task in value.get("tasks", {}).values():
            task["ppo_timesteps"] = protocol_timesteps
    write_json(path, value)


@pytest.fixture
def rehearsal(inputs, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(derive, "REHEARSAL_BASE", tmp_path)
    for path in [inputs["screen"], *inputs["bench"]]:
        _relabel(path, derive.REHEARSAL, 2000)
    spec = {"format": derive.REHEARSAL_FORMAT, "label": derive.REHEARSAL,
            "plan_start": "2026-11-24T22:00:00+05:30", "stop_dispatch_at": "2026-11-25T04:00:00+05:30",
            "task_deadline": "2026-11-25T03:00:00+05:30", "reeval_deadline": "2026-11-25T02:00:00+05:30",
            "workers": 6, "ppo_timesteps": 2000, "eval_budget": 30, "population_size": 5,
            "offspring_size": 5, "seeds_per_block": 2}
    spec_path = tmp_path / "spec.json"
    write_json(spec_path, spec)
    kwargs = {k: v for k, v in inputs.items() if k not in {"allow_test", "output_root"}}
    return {"kwargs": {**kwargs, "rehearsal": spec_path}, "spec": spec, "out": tmp_path / "plans"}


@pytest.mark.parametrize("machine", derive.MACHINES)
def test_rehearsal_plan_has_tiny_budgets_two_seeds_per_block_and_its_own_calendar(rehearsal, machine):
    record = derive.write(machine, **rehearsal["kwargs"], output_root=rehearsal["out"])
    spec = rehearsal["spec"]
    design = record["campaign_spec"]["design"]
    assert record["label"] == derive.REHEARSAL and record["campaign_id"] == f"rehearsal-a3-{machine}"
    assert record["campaign_spec"]["stop_dispatch_at"] == spec["stop_dispatch_at"]
    assert design["plan_start"] == spec["plan_start"] and design["workers"] == 6
    assert record["arguments"]["rehearsal"].endswith("spec.json")
    for phase in design["phases"]:
        assert phase["ppo_timesteps"] == 2000 and phase["eval_budget"] == 30 and len(phase["seeds"]) == 2
        for run in phase["runs"]:
            assert (run["config"]["population_size"], run["config"]["offspring_size"]) == (5, 5)
    for stage in design["stages"]:
        assert stage["budget"] == 2000
    if machine == "mac":
        (condition,) = design["stage_conditions"].values()
        assert condition["all_runs_finished_before"] == spec["reeval_deadline"]
    config_path, record_path = derive.paths(machine, rehearsal["out"], rehearsal=True)
    assert config_path.name == f"campaign_a3_{machine}_REHEARSAL.yaml"
    assert record_path.name == f"A3_{machine.upper()}_REHEARSAL_DECISIONS.json"
    assert derive.check(machine, output_root=rehearsal["out"], rehearsal=True) == []
    benchmark = BenchmarkConfig.from_yaml(str(config_path))
    assert derive.is_rehearsal_config(benchmark)
    with pytest.raises(Exception, match="production"):
        CampaignPlan.from_benchmark(benchmark)  # never launchable as a registered plan
    plan = CampaignPlan.from_benchmark(benchmark, allow_test_record=True)
    assert plan.config_hash == record["plan_hash"]


def test_rehearsal_refuses_non_rehearsal_inputs_and_output_outside_results(rehearsal, inputs, tmp_path):  # noqa: F811
    with pytest.raises(ValueError, match="must be under"):
        derive.write("msi", **rehearsal["kwargs"], output_root=tmp_path.parent / "elsewhere")
    _relabel(inputs["bench"][1], "TEST")
    with pytest.raises(ValueError, match="REHEARSAL-labelled"):
        derive.derive("msi", **rehearsal["kwargs"])
    _relabel(inputs["bench"][1], "PRODUCTION")
    with pytest.raises(ValueError, match="REHEARSAL-labelled"):
        derive.derive("msi", **rehearsal["kwargs"])


@pytest.mark.parametrize("change", [{"eval_budget": 32}, {"extra": 1}, {"label": "TEST"},
                                    {"stop_dispatch_at": "2026-11-25T04:00:00"}, {"workers": 0}])
def test_rehearsal_spec_is_validated(rehearsal, change):
    path = rehearsal["kwargs"]["rehearsal"]
    write_json(path, {**rehearsal["spec"], **change})
    with pytest.raises(ValueError):
        derive.derive("msi", **rehearsal["kwargs"])


def test_production_check_refuses_a_rehearsal_record_and_vice_versa(rehearsal):
    derive.write("msi", **rehearsal["kwargs"], output_root=rehearsal["out"])
    config_path, record_path = derive.paths("msi", rehearsal["out"], rehearsal=True)
    production_named = derive.paths("msi", rehearsal["out"])[1]
    production_named.parent.mkdir(parents=True)
    production_named.write_text(record_path.read_text())
    assert derive.check("msi", output_root=rehearsal["out"])[0].startswith("A3 check failed")


def _parser():
    parser = argparse.ArgumentParser()
    parser.error = lambda message: (_ for _ in ()).throw(SystemExit(message))
    return parser


def test_scheduler_accepts_rehearsal_record_only_with_flag_and_flag_only_for_rehearsal(rehearsal):
    derive.write("msi", **rehearsal["kwargs"], output_root=rehearsal["out"])
    config_path, record_path = (str(p) for p in derive.paths("msi", rehearsal["out"], rehearsal=True))
    assert _plan_from_config(_parser(), config_path, rehearsal=True).amendment3 is not None
    with pytest.raises(SystemExit, match="refusing to start: .*production"):
        _plan_from_config(_parser(), config_path)
    # A TEST-labelled record (I6b's synthetic tests) is not a rehearsal.
    from pathlib import Path
    _relabel(Path(record_path), "TEST")
    with pytest.raises(SystemExit, match="REHEARSAL"):
        _plan_from_config(_parser(), config_path, rehearsal=True)
    # The registered original-campaign config refuses --rehearsal too.
    with pytest.raises(SystemExit, match="REHEARSAL"):
        _plan_from_config(_parser(), "evodevo/experiments/configs/benchmark.yaml", rehearsal=True)


def test_rehearsal_flag_forces_its_stamp():
    with pytest.raises(SystemExit):
        cli_main(["--rehearsal", "--stamp", "VALIDATION - NOT A RESULT", "--no-mirror", "--check-only"])


def test_checklist_schedule_line_builds_a_rehearsal_plan_only_with_the_flag(rehearsal):
    import datetime as dt
    derive.write("i7", **rehearsal["kwargs"], output_root=rehearsal["out"])
    config_path = str(derive.paths("i7", rehearsal["out"], rehearsal=True)[0])
    status, text = a3_launch.check_schedule(config_path, dt.timezone.utc, rehearsal=True)
    assert status == "INFO" and "stop_dispatch_at" in text and "cannot be built" not in text
    status, text = a3_launch.check_schedule(config_path, dt.timezone.utc)
    assert status == "FAIL" and "cannot be built" in text
    status, text = a3_launch.check_schedule("evodevo/experiments/configs/benchmark.yaml", dt.timezone.utc,
                                            rehearsal=True)
    assert status == "FAIL" and "REHEARSAL" in text


@pytest.mark.parametrize("grid", [None, 5, 7])
def test_progress_and_dashboard_read_grid_qualified_and_legacy_run_directories(tmp_path, grid):
    """I7 rehearsal finding: progress.compute (and the dashboard's current-phase
    count) looked for arm/task/seed_N only, so every A3 campaign read 0%."""
    from evodevo.campaign import progress
    from evodevo.campaign.plan import RunPlan
    config = {"eval_budget": 4, "ppo_seeds": 2, **({"grid_size": grid} if grid else {})}
    run = {"arm": "nca", "task": "Walker-v0", "seed": 3, "config": config}
    manifest = {"campaign_id": "t", "status": "running", "started_at": 0,
                "plan": {"phases": [{"task": "Walker-v0", "key": "Walker-v0", "runs": [run]}]},
                "phase_status": {}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    directory = tmp_path / "runs" / RunPlan(**run).run_key
    assert ("grid_" in str(directory)) == bool(grid)
    directory.mkdir(parents=True)
    rows = [{"eval_index": i, "generation": 0, "valid": True, "fitness": 0.0} for i in range(3)]
    (directory / "run_log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    snapshot = progress.compute(tmp_path, now=10.0)
    assert snapshot["evaluations_done"] == 3 and snapshot["trainings_done"] == 6
    assert snapshot["trainings_planned"] == 8


@pytest.mark.parametrize("grid", [None, 7])
def test_complete_runs_of_a_campaign_finds_grid_qualified_runs(tmp_path, grid):
    """I7 finding: analysis.aggregate.complete_runs looked for arm/task/seed_N,
    so every A3 run counted as incomplete (excluded)."""
    from evodevo.analysis.aggregate import complete_runs
    from evodevo.campaign.plan import RunPlan
    runs = [{"arm": "nca", "task": "Walker-v0", "seed": s, "config": {"eval_budget": 2, **({"grid_size": grid} if grid else {})}}
            for s in (0, 1)]
    (tmp_path / "manifest.json").write_text(json.dumps({"plan": {"phases": [{"task": "Walker-v0", "runs": runs}]}}))
    for run, n in zip(runs, (2, 1)):
        directory = tmp_path / "runs" / RunPlan(**run).run_key
        directory.mkdir(parents=True)
        (directory / "run_log.jsonl").write_text("".join(json.dumps({"eval_index": i}) + "\n" for i in range(n)))
    assert complete_runs(str(tmp_path)) == [str(tmp_path / "runs" / RunPlan(**runs[0]).run_key)]
