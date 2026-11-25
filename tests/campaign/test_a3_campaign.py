"""Amendment 3 (I2 B-E): declared settings, hashes, dispatch cutoff with a fake
clock, block-start rule, DRAINED resume refusal and run completeness."""
import copy
import dataclasses
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import evodevo.campaign.scheduler as scheduler_module
from evodevo.analysis.aggregate import complete_runs, run_completeness
from evodevo.campaign import amend3
from evodevo.campaign.plan import CampaignPlan
from evodevo.campaign.scheduler import CampaignScheduler, drained_resume_refusal
from tests.campaign.a2_helpers import EVALS, make_original, make_plan

REPO = Path(__file__).resolve().parents[2]
STOP = "2026-12-18T18:00:00+05:30"
STOP_EPOCH = dt.datetime.fromisoformat(STOP).timestamp()
SPEC = {"cache_enabled": True, "stop_dispatch_at": STOP, "block_start_rule": "p95_finish_before_stop"}
# One changed value per declared field. The test below fails if a field is
# added to amend3.FIELDS without a variant here, so every new field (the
# direct_v sampler block, grid_size) must show that it changes both hashes.
VARIANTS = {"cache_enabled": False, "stop_dispatch_at": "2026-12-18T18:00:01+05:30", "block_start_rule": None}


# --- declared settings ----------------------------------------------------------

@pytest.mark.parametrize("change, message", [
    ({"extra": 1}, "unknown key"),
    ({"cache_enabled": "yes"}, "true or false"),
    ({"stop_dispatch_at": "2026-12-18T18:00:00"}, "no UTC offset"),
    ({"stop_dispatch_at": "18 Dec"}, "not ISO 8601"),
    ({"block_start_rule": "always"}, "unknown block_start_rule"),
    ({"stop_dispatch_at": None}, "needs stop_dispatch_at"),
])
def test_invalid_declarations_are_refused(change, message):
    with pytest.raises(amend3.Amendment3Error, match=message):
        amend3.normalize_spec({**SPEC, **change})


@pytest.mark.parametrize("field", amend3.FIELDS)
def test_every_field_must_be_declared_explicitly(field):
    spec = dict(SPEC)
    del spec[field]
    with pytest.raises(amend3.Amendment3Error, match="declare"):
        amend3.normalize_spec(spec)


# --- hashes (E) -----------------------------------------------------------------

def _plan_with(world_plan, spec, p95=None):
    estimate = {"format": "evodevo-estimate-v2",
                "result": {"phase_h": {p.key: {"p95": (p95 or {}).get(p.key, 1.0)} for p in world_plan.phases}}}
    return CampaignPlan._with_amendment3(world_plan, SimpleNamespace(amendment3=spec), estimate, "estimate.json")


@pytest.fixture
def world(tmp_path, monkeypatch):
    original = make_original(tmp_path / "orig")
    plan = make_plan(original)
    calls = []
    monkeypatch.setattr(scheduler_module, "run_subprocess",
                        lambda root, key, alerts=None, **kw: calls.append(key) or {"ok": True})
    return tmp_path, plan, calls


def test_every_declared_field_has_a_hash_variant():
    assert set(VARIANTS) == set(amend3.FIELDS)


@pytest.mark.parametrize("field", amend3.FIELDS)
def test_changing_each_new_field_changes_the_plan_hash_and_the_derive_hash(world, field):
    _, plan, _ = world
    changed = {**SPEC, field: VARIANTS[field]}
    assert amend3.spec_hash(changed) != amend3.spec_hash(SPEC)
    assert _plan_with(plan, changed).config_hash != _plan_with(plan, SPEC).config_hash


def test_the_derived_block_p95_is_part_of_the_plan_hash(world):
    _, plan, _ = world
    key = plan.phases[0].key
    assert _plan_with(plan, SPEC, {key: 2.0}).config_hash != _plan_with(plan, SPEC).config_hash


def test_a_plan_without_amendment3_is_returned_unchanged_and_hashes_as_before(world):
    _, plan, _ = world
    same = CampaignPlan._with_amendment3(plan, SimpleNamespace(), {}, "unused")
    assert same is plan and "amendment3" not in plan.to_dict()


def test_the_cache_declaration_reaches_every_run_config(world):
    _, plan, _ = world
    for value in (True, False):
        built = _plan_with(plan, {**SPEC, "cache_enabled": value})
        assert {run.config["cache_enabled"] for phase in built.phases for run in phase.runs} == {value}
        assert built.amendment3["spec_hash"] == amend3.spec_hash({**SPEC, "cache_enabled": value})


def test_an_amendment3_plan_round_trips_through_its_manifest_form(world):
    _, plan, _ = world
    built = _plan_with(plan, SPEC)
    again = CampaignPlan.from_dict(json.loads(json.dumps(built.to_dict())))
    assert again.config_hash == built.config_hash and again.amendment3 == built.amendment3


ORIGINAL = REPO / "results/campaign/20260930T044002Z/manifest.json"


@pytest.mark.parametrize("config, pinned", [
    ("benchmark.yaml", "e50111cbefae4089462d81b33d79f38c1b97e302d3c8f63eed4f3fd052a55cd0"),
    ("campaign_a2.yaml", "ff8d339ee1f232ee"),
])
def test_legacy_plan_hashes_are_unchanged(config, pinned, monkeypatch):
    from evodevo.experiments.benchmark import BenchmarkConfig
    if config == "campaign_a2.yaml" and not ORIGINAL.is_file():
        pytest.skip("needs the original campaign's manifest (results/ is not in git)")
    monkeypatch.chdir(REPO)
    bench = BenchmarkConfig.from_yaml(str(REPO / "evodevo/experiments/configs" / config))
    if config == "benchmark.yaml":
        from evodevo.campaign import estimate
        if not estimate.LEGACY_ESTIMATE_PATH.is_file():
            pytest.skip("needs the gitignored legacy estimate")
    plan = CampaignPlan.from_benchmark(bench)
    assert plan.config_hash.startswith(pinned) and "amendment3" not in plan.to_dict()


# --- dispatch cutoff (C) with a fake clock --------------------------------------

class CountingClock:
    """Starts at ``start`` and advances one second on every read."""

    def __init__(self, start):
        self.now = float(start)

    def __call__(self):
        self.now += 1.0
        return self.now


def _scheduler(tmp_path, plan, clock, name="a3", **kwargs):
    return CampaignScheduler(plan, name, output_root=tmp_path, workers=2, mode="surrogate", no_mirror=True,
                             local_config=str(tmp_path / "no-notifier.yaml"), clock=clock, **kwargs)


def _rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def _no_rule(spec=SPEC):
    return {**spec, "block_start_rule": None}


def test_the_cutoff_drains_mid_phase_checkpoints_and_dispatches_nothing_new(world):
    tmp_path, plan, _ = world
    built = _plan_with(plan, _no_rule())
    scheduler = _scheduler(tmp_path, built, CountingClock(STOP_EPOCH - 12))
    scheduler.run()
    root = tmp_path / "a3"
    manifest = json.loads((root / "manifest.json").read_text())
    assert manifest["status"] == amend3.DRAINED and scheduler.drained
    first = built.phases[0].key
    assert manifest["phase_status"][first]["status"] == "drained"
    assert list(manifest["phase_status"]) == [first]  # no later unit was started
    assert json.loads((root / "phase_metrics.json").read_text())[first]["status"] == "drained"
    events = _rows(root / "alerts.jsonl")
    assert [e for e in events if e["condition"] == "drained"]
    finals = [json.loads(p.read_text()) for p in sorted(root.glob("runs/*/*/seed_*/run_final.json"))]
    assert len(finals) == len(built.phases[0].runs)  # every run of the block has a final record
    drained = [f for f in finals if f["status"] == "drained"]
    assert drained and all(not f["complete"] for f in drained)
    assert all(f["complete"] and f["evaluations_used"] == EVALS for f in finals if f["status"] == "complete")
    for final in drained:
        run_dir = root / "runs" / final["arm"] / final["task"] / f"seed_{final['seed']}"
        logged = _rows(run_dir / "run_log.jsonl")
        assert len(logged) == final["evaluations_used"] < EVALS
        assert final["evaluations_used"] % 6 == 0  # whole generations only, all checkpointed
        checkpoint = sorted((run_dir / "checkpoint").glob("*.json"))
        assert checkpoint
    completed = sorted(str(root / "runs" / f["arm"] / f["task"] / f"seed_{f['seed']}")
                       for f in finals if f["complete"])
    assert complete_runs(root) == completed


def test_resuming_a_drained_campaign_is_refused_unless_overridden(world):
    tmp_path, plan, _ = world
    built = _plan_with(plan, _no_rule())
    _scheduler(tmp_path, built, CountingClock(STOP_EPOCH - 12)).run()
    manifest = json.loads((tmp_path / "a3" / "manifest.json").read_text())
    assert "--override-cutoff" in drained_resume_refusal(manifest, built, False, STOP_EPOCH + 1)
    assert drained_resume_refusal(manifest, built, True, STOP_EPOCH + 1) is None
    assert drained_resume_refusal({"status": "stopped"}, built, False, STOP_EPOCH + 1) is None
    # the scheduler itself dispatches nothing past the cutoff without the override
    before = sorted(p.read_text() for p in (tmp_path / "a3").glob("runs/*/*/seed_*/run_log.jsonl"))
    again = _scheduler(tmp_path, built, CountingClock(STOP_EPOCH + 100))
    again.run()
    after = sorted(p.read_text() for p in (tmp_path / "a3").glob("runs/*/*/seed_*/run_log.jsonl"))
    assert before == after and again.drained


def test_an_overridden_resume_finishes_with_the_same_results_as_an_uninterrupted_run(world):
    tmp_path, plan, _ = world
    built = _plan_with(plan, _no_rule())
    _scheduler(tmp_path, built, CountingClock(STOP_EPOCH - 12)).run()
    resumed = _scheduler(tmp_path, built, CountingClock(STOP_EPOCH + 100), override_cutoff=True)
    resumed.run()
    root = tmp_path / "a3"
    assert json.loads((root / "manifest.json").read_text())["status"] == "complete"
    clean = _scheduler(tmp_path, built, CountingClock(0), name="clean")
    clean.run()
    for log in sorted(root.glob("runs/*/*/seed_*/run_log.jsonl")):
        twin = tmp_path / "clean" / log.relative_to(root)
        strip = lambda rows: [dict(r, wall_clock_s=0) for r in rows]  # noqa: E731
        assert strip(_rows(log)) == strip(_rows(twin))
    finals = [json.loads(p.read_text()) for p in root.glob("runs/*/*/seed_*/run_final.json")]
    assert finals and all(f["complete"] and f["evaluations_used"] == EVALS for f in finals)
    assert len(complete_runs(root)) == len(finals)


def test_a_block_whose_p95_finish_is_after_the_cutoff_is_skipped_with_its_stages(world):
    tmp_path, plan, _ = world
    skipped = "UpStepper-v0:s5"
    built = _plan_with(plan, SPEC, {skipped: 1000.0, **{p.key: 0.0 for p in plan.phases if p.key != skipped}})
    clock = lambda: STOP_EPOCH - 10 * 3600  # noqa: E731  fixed: 10 h before the cutoff
    scheduler = _scheduler(tmp_path, built, clock)
    scheduler.run()
    root = tmp_path / "a3"
    manifest = json.loads((root / "manifest.json").read_text())
    status = manifest["phase_status"]
    assert manifest["status"] == "complete" and not scheduler.drained
    assert status[skipped]["status"] == "skipped" and status[skipped]["rule"] == "p95_finish_before_stop"
    dependent = [s.stage_id for s in built.stages if any(src.get("phase") == skipped for src in s.sources)]
    assert dependent and all(status[key]["status"] == "skipped" for key in dependent)
    assert all(v["status"] == "complete" for k, v in status.items() if k != skipped and k not in dependent)
    conditions = {e["condition"] for e in _rows(root / "alerts.jsonl")}
    assert f"block_skipped:{skipped}" in conditions
    assert not list(root.glob(f"runs/*/UpStepper-v0/seed_5/run_log.jsonl"))


def test_block_skip_reason_compares_now_plus_p95_with_the_cutoff():
    block = amend3.plan_block(SPEC, {"b": 2.0})
    assert amend3.block_skip_reason(block, "b", STOP_EPOCH - 2 * 3600) is None
    reason = amend3.block_skip_reason(block, "b", STOP_EPOCH - 2 * 3600 + 1)
    assert reason["block"] == "b" and reason["p95_h"] == 2.0
    assert amend3.block_skip_reason(amend3.plan_block(_no_rule(), {}), "b", STOP_EPOCH + 10) is None


def test_a_legacy_plan_has_no_cutoff_and_writes_no_final_record(world):
    tmp_path, plan, _ = world
    scheduler = _scheduler(tmp_path, plan, CountingClock(STOP_EPOCH + 10 ** 9))
    scheduler.run()
    root = tmp_path / "a3"
    assert scheduler.cutoff is None and not scheduler.drained
    assert scheduler.events is None
    assert not any((root / name).exists() for name in ("events.jsonl", "heartbeat.json", "progress.json"))
    assert json.loads((root / "manifest.json").read_text())["status"] == "complete"
    assert not list(root.glob("runs/*/*/seed_*/run_final.json"))
    # completeness falls back to the log and the plan's budget
    assert len(complete_runs(root)) == sum(len(p.runs) for p in plan.phases)


# --- run completeness (D) -------------------------------------------------------

def test_run_completeness_reads_the_final_record_first(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run_log.jsonl").write_text("".join(json.dumps({"eval_index": i}) + "\n" for i in range(4)))
    assert run_completeness(str(run_dir), 4)["complete"]
    assert not run_completeness(str(run_dir), 5)["complete"]
    assert not run_completeness(str(run_dir))["complete"]  # no budget known: never complete
    (run_dir / "run_final.json").write_text(json.dumps(
        {"complete": False, "evaluations_used": 4, "eval_budget": 4}))
    assert run_completeness(str(run_dir), 4) == {"run_dir": str(run_dir), "complete": False,
                                                 "evaluations_used": 4, "eval_budget": 4,
                                                 "source": "run_final.json"}
    assert complete_runs([str(run_dir)]) == []


def test_refill_checks_cutoff_between_submissions(world):
    from types import SimpleNamespace

    tmp_path, plan, _ = world
    built = _plan_with(plan, _no_rule())
    now = [STOP_EPOCH - 1]
    now_at_submit = []
    scheduler = _scheduler(tmp_path, built, lambda: now[0])
    scheduler.mode = "real"
    phase = built.phases[0]
    active = [(rp, *scheduler._make_run(rp)) for rp in phase.runs]

    def submit(task, timeout_s):
        now_at_submit.append(now[0])
        now[0] = STOP_EPOCH

    pool = SimpleNamespace(worker_pids=[], submit_ppo_task=submit, next_ppo_result=lambda **kw: None)
    try:
        scheduler._run_phase(active, pool, phase, {})
    finally:
        for ctx in active:
            ctx[4].close()
    assert now_at_submit == [STOP_EPOCH - 1]


def test_resume_after_cutoff_writes_final_for_every_started_run(world):
    tmp_path, plan, _ = world
    built = _plan_with(plan, _no_rule())
    _scheduler(tmp_path, built, CountingClock(STOP_EPOCH - 12)).run()
    root = tmp_path / "a3"
    # Model an older interrupted scheduler that never wrote final metadata.
    for path in root.glob("runs/**/run_final.json"):
        path.unlink()
    logs = {p: p.read_bytes() for p in root.glob("runs/**/run_log.jsonl")}
    _scheduler(tmp_path, built, lambda: STOP_EPOCH + 1).run()
    phase = built.phases[0]
    for rp in phase.runs:
        directory = root / "runs" / rp.run_key
        final = json.loads((directory / "run_final.json").read_text())
        assert final["evaluations_used"] == len(_rows(directory / "run_log.jsonl"))
        assert final["complete"] == (final["evaluations_used"] == EVALS)
    assert {p: p.read_bytes() for p in logs} == logs
