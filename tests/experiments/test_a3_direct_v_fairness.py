"""Amendment 3 (I3 test 6): fairness allows exactly the registered sampler block
for direct_v and still rejects every other difference."""
import dataclasses
from pathlib import Path

import pytest

from evodevo.campaign.plan import CampaignPlan, RunPlan
from evodevo.campaign.scheduler import encoder_and_config_for
from evodevo.core.config import ExperimentConfig
from evodevo.evolution.samplers import DIRECT_V, DIRECT_V_SAMPLER, SAMPLER_FIELDS
from evodevo.experiments.benchmark import ArmSpec, BenchmarkConfig, _resolved_arm_kwargs, check_fairness, resolve_configs
from evodevo.experiments.fairness import _REQUIRED_EQUAL_FIELDS, FairnessViolation, assert_comparable
from evodevo.experiments.lock_hash import compute_lock_hash
from tests.data_requirements import needs_final_estimate

REPO = Path(__file__).resolve().parents[2]
BENCHMARK = REPO / "evodevo/experiments/configs/benchmark.yaml"


def _bench(extra=("direct_v",), **changes):
    bench = BenchmarkConfig.from_yaml(str(BENCHMARK))
    bench.encoders = list(bench.encoders) + list(extra)
    for key, value in changes.items():
        setattr(bench, key, value)
    return bench


def _pair(task="Walker-v0"):
    resolved = resolve_configs(_bench())
    return resolved[(DIRECT_V, task)], resolved[("direct", task)]


def _changed(field, value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    if isinstance(value, tuple):
        return tuple(v + 2 for v in value)
    if field == "ppo_seed_aggregation":
        return "mean" if value == "max" else "max"
    return value + "-changed"


def test_direct_v_resolves_to_direct_plus_the_registered_block_and_passes():
    resolved = check_fairness(_bench())
    for task in ("Walker-v0", "UpStepper-v0"):
        direct_v, direct = resolved[(DIRECT_V, task)], resolved[("direct", task)]
        assert direct_v.sampler == DIRECT_V_SAMPLER and direct.sampler is None
        assert dataclasses.replace(direct_v, sampler=None) == direct
    arm = next(a for a in _bench().resolved_arms() if a.arm_id == DIRECT_V)
    assert (arm.encoder, arm.variant) == ("direct", "v")
    bench = _bench()
    assert _resolved_arm_kwargs(bench, arm) == _resolved_arm_kwargs(bench, ArmSpec(encoder="direct"))
    assert _resolved_arm_kwargs(bench, arm)["mutation_rate"] == pytest.approx(0.1535, abs=1e-4)


def test_direct_v_alone_passes_and_every_legacy_benchmark_still_passes():
    check_fairness(_bench(extra=(), encoders=["direct_v"]))
    for path in sorted((REPO / "evodevo/experiments/configs").glob("*.yaml")):
        bench = BenchmarkConfig.from_yaml(str(path))
        if (bench.amendment3 or {}).get("design") is not None:
            continue  # F6: generated Amendment 3 machine configs run direct_v by design; not legacy benchmarks
        check_fairness(bench)
        assert all(config.sampler is None for config in resolve_configs(bench).values())


def test_the_evogym_gen0_fallback_cannot_be_selected_for_grid_five():
    fallback = {**DIRECT_V_SAMPLER, "gen0_sampler": "evogym"}
    with pytest.raises(FairnessViolation, match="E4"):
        check_fairness(_bench(extra=({"encoder": "direct", "variant": "v", "sampler": fallback},)))


@pytest.mark.parametrize("field", _REQUIRED_EQUAL_FIELDS)
def test_a_direct_v_config_that_changes_any_shared_field_is_rejected(field):
    direct_v, direct = _pair()
    override = {field: _changed(field, getattr(direct_v, field))}
    if field == "grid_shape":
        override["grid_size"] = 7
    changed = dataclasses.replace(direct_v, **override)
    with pytest.raises(FairnessViolation, match=field):
        assert_comparable(changed, direct, arm_a=DIRECT_V, arm_b="direct")
    with pytest.raises(FairnessViolation):
        assert_comparable(changed, direct)  # arm implied by the sampler block
    assert_comparable(direct_v, direct, arm_a=DIRECT_V, arm_b="direct")  # unchanged: allowed


@pytest.mark.parametrize("key,value", [("kind", "other"), ("child_max_tries", 9999),
                                       ("gen0_max_draws_per_valid", 10_000_001), ("gen0_sampler", "uniform")])
def test_a_direct_v_config_that_changes_the_block_itself_is_rejected(key, value):
    direct_v, direct = _pair()
    changed = dataclasses.replace(direct_v, sampler={**DIRECT_V_SAMPLER, key: value})
    with pytest.raises(FairnessViolation, match="sampler"):
        assert_comparable(changed, direct, arm_a=DIRECT_V, arm_b="direct")
    with pytest.raises(FairnessViolation):
        check_fairness(_bench(extra=({"encoder": "direct", "variant": "v",
                                      "sampler": {**DIRECT_V_SAMPLER, key: value}},)))


def test_missing_extra_or_misplaced_sampler_blocks_are_rejected():
    direct_v, direct = _pair()
    with pytest.raises(FairnessViolation):  # an unknown extra key
        assert_comparable(dataclasses.replace(direct_v, sampler={**DIRECT_V_SAMPLER, "extra": 1}), direct)
    with pytest.raises(FairnessViolation):  # direct_v without its block
        assert_comparable(dataclasses.replace(direct_v, sampler=None), direct, arm_a=DIRECT_V, arm_b="direct")
    with pytest.raises(FairnessViolation):  # the block on the plain direct arm
        assert_comparable(direct_v, direct, arm_a="direct", arm_b="direct")
    nca = resolve_configs(_bench())[("nca", "Walker-v0")]
    with pytest.raises(FairnessViolation):  # the block on another encoder
        assert_comparable(dataclasses.replace(nca, sampler=dict(DIRECT_V_SAMPLER)), direct)
    with pytest.raises(FairnessViolation):  # direct_v built on another encoder
        assert_comparable(dataclasses.replace(direct_v, encoder="nca"), nca, arm_a=DIRECT_V, arm_b="nca")
    with pytest.raises(FairnessViolation):  # a sampler declared on a non-sampler arm in the benchmark
        check_fairness(_bench(extra=({"encoder": "nca", "variant": "v2", "sampler": dict(DIRECT_V_SAMPLER)},)))
    with pytest.raises(FairnessViolation):  # two direct_v configs whose blocks differ
        assert_comparable(direct_v, dataclasses.replace(direct_v, sampler={**DIRECT_V_SAMPLER, "gen0_sampler": "evogym"}))


@pytest.mark.parametrize("kwargs", [{"mutation_rate": 0.2}, {"empty_prob": 0.5}, {"dev_steps": 10},
                                    {"mutation_scale": 2.0}])
def test_a_direct_v_arm_that_changes_any_encoder_setting_is_rejected(kwargs):
    with pytest.raises(FairnessViolation, match="encoder kwargs"):
        check_fairness(_bench(encoder_kwargs={DIRECT_V: kwargs}))
    with pytest.raises(FairnessViolation, match="encoder kwargs"):
        check_fairness(_bench(extra=({"encoder": "direct", "variant": "v", "encoder_kwargs": kwargs},)))
    # also when the benchmark has no direct arm to compare against
    with pytest.raises(FairnessViolation, match="encoder kwargs"):
        check_fairness(_bench(extra=(), encoders=["direct_v"], encoder_kwargs={DIRECT_V: kwargs}))


@needs_final_estimate
def test_a_campaign_plan_with_a_modified_direct_v_is_refused(tmp_path):
    bench = _bench(profile="campaign", encoder_kwargs={DIRECT_V: {"mutation_rate": 0.2}})
    with pytest.raises(FairnessViolation):
        CampaignPlan.from_benchmark(bench)
    plan = CampaignPlan.from_benchmark(_bench(profile="campaign"))
    runs = [run for phase in plan.phases for run in phase.runs if run.arm == DIRECT_V]
    assert len(runs) == 2 * 5 and all(run.config["sampler"] == DIRECT_V_SAMPLER for run in runs)
    direct_runs = {(r.task, r.seed): r for phase in plan.phases for r in phase.runs if r.arm == "direct"}
    for run in runs:
        reference = direct_runs[(run.task, run.seed)].config
        assert {k: v for k, v in run.config.items() if k != "sampler"} == reference
        encoder, config = encoder_and_config_for(run)
        assert encoder.name == "direct" and config.seed == run.seed and config.sampler == DIRECT_V_SAMPLER


def test_the_sampler_block_is_hashed_and_round_trips():
    direct_v, _direct = _pair()
    assert direct_v.to_dict()["sampler"] == DIRECT_V_SAMPLER
    assert ExperimentConfig(**{**direct_v.to_dict(), "grid_shape": (5, 5)}) == direct_v
    a = compute_lock_hash({(DIRECT_V, "Walker-v0"): direct_v})
    b = compute_lock_hash({(DIRECT_V, "Walker-v0"): dataclasses.replace(
        direct_v, sampler={**DIRECT_V_SAMPLER, "gen0_sampler": "evogym"})})
    assert a != b
    assert set(SAMPLER_FIELDS) == set(DIRECT_V_SAMPLER)
    assert RunPlan(DIRECT_V, "Walker-v0", 0, direct_v.to_dict()).run_key == "direct_v/Walker-v0/seed_0"


def test_benchmark_path_runs_direct_v_with_its_sampler_and_records_the_summary(tmp_path):
    import json
    from evodevo.experiments.benchmark import run_benchmark
    real = BenchmarkConfig.from_yaml(str(BENCHMARK))
    bconfig = BenchmarkConfig(encoders=["direct", "direct_v"], tasks=["Walker-v0"], seeds=[0],
                              configs_root=real.configs_root, output_dir=str(tmp_path), surrogate=True,
                              factors={"dev_steps": 5, "init_condition": "center_seed"},
                              profile_overrides={"eval_budget": 45})
    manifest = run_benchmark(bconfig, dry_run=False, allow_dirty=True)
    entries = {e["arm_id"]: e for e in manifest["run_matrix"]}
    assert entries["direct"]["output_dir"] != entries[DIRECT_V]["output_dir"]
    logs = {arm: [json.loads(line) for line in Path(e["output_dir"], "run_log.jsonl").read_text().splitlines()]
            for arm, e in entries.items()}
    assert len(logs[DIRECT_V]) == len(logs["direct"]) == 45
    assert all(r["valid"] for r in logs[DIRECT_V]) and "rejected_draws" not in logs["direct"][0]
    meta = json.loads(Path(entries[DIRECT_V]["output_dir"], "run_meta.json").read_text())
    assert meta["config"]["arm_id"] == DIRECT_V and meta["config"]["sampler"] == DIRECT_V_SAMPLER
    assert meta["config"]["sampler_summary"]["total_rejected_draws"] == sum(r["rejected_draws"]
                                                                             for r in logs[DIRECT_V])
