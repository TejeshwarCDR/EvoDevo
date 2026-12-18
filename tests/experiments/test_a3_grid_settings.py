"""Amendment 3 (I4): per-grid settings come only from the grid decision record
for N != 5; 5x5 (and every legacy benchmark) keeps today's values and hashes."""
import copy
import dataclasses
import json
from pathlib import Path

import pytest

from evodevo.campaign.plan import CampaignPlan, RunPlan
from evodevo.campaign.scheduler import encoder_and_config_for
from evodevo.experiments.benchmark import (BenchmarkConfig, _load_calibrated_mutation_kwargs,
                                           _resolved_arm_kwargs, check_fairness, resolve_configs)
from evodevo.experiments.fairness import FairnessViolation, assert_comparable
from evodevo.experiments.grid_settings import (GRID_DECISIONS_FORMAT, GridDecisionsError, grid_arm_kwargs,
                                               resolve_decisions_path, uses_grid_decisions)
from evodevo.experiments.lock_hash import compute_lock_hash
from tests.data_requirements import needs_final_estimate

REPO = Path(__file__).resolve().parents[2]
BENCHMARK = REPO / "evodevo/experiments/configs/benchmark.yaml"
ARMS = ["direct", "nca", "rule_based", "direct_v"]

# A TEST record. Its values are placeholders chosen to differ from every 5x5
# value, so a test can tell which source a setting came from. Not the grid
# study's decisions.
RECORD = {
    "format": GRID_DECISIONS_FORMAT,
    "provenance": {"note": "test fixture, not a grid-study decision"},
    "grids": {
        str(n): {
            "dev_steps": 60 + n,
            "provenance": {"gen0_sampler": "rejection"},
            "readout_window": {"nca": 30 + n, "rule_based": n, "rule_based_monotone": n},
            "mutation": {"direct": {"mutation_rate": 0.01 * n},
                         "nca": {"mutation_sigma": 0.001 * n},
                         "rule_based": {"mutation_rate": 0.002 * n}},
        }
        for n in (7, 9, 11)
    },
}


def _write(tmp_path, record=RECORD):
    path = tmp_path / "A3_GRID_DECISIONS.json"
    path.write_text(json.dumps(record))
    return str(path)


def _bench(grid_size=None, path=None, encoders=ARMS):
    bench = BenchmarkConfig.from_yaml(str(BENCHMARK))
    bench.encoders = list(encoders)
    bench.grid_size = grid_size
    bench.grid_decisions_path = path
    return bench


# --- the record -------------------------------------------------------------

def test_the_default_record_path_is_the_committed_location():
    assert resolve_decisions_path() == REPO / "docs/campaign_prep/a3/A3_GRID_DECISIONS.json"


def test_uses_grid_decisions_only_for_sizes_other_than_five():
    assert not uses_grid_decisions(None)
    assert not uses_grid_decisions(5)
    assert all(uses_grid_decisions(n) for n in (7, 9, 11))
    with pytest.raises(ValueError, match="centre cell"):
        uses_grid_decisions(10)


@pytest.mark.parametrize("arm,encoder,expected", [
    ("direct", "direct", {"dev_steps": 67, "mutation_rate": 0.07}),
    ("direct_v", "direct", {"dev_steps": 67, "mutation_rate": 0.07}),
    ("nca", "nca", {"dev_steps": 67, "readout_window": 37, "mutation_sigma": 0.007}),
    ("rule_based", "rule_based", {"dev_steps": 67, "readout_window": 7, "mutation_rate": 0.014}),
])
def test_record_supplies_each_arms_settings(tmp_path, arm, encoder, expected):
    got = grid_arm_kwargs(7, arm, encoder, _write(tmp_path))
    assert got.keys() == expected.keys()
    assert all(got[k] == pytest.approx(v) for k, v in expected.items())


def _mutated(change):
    record = copy.deepcopy(RECORD)
    change(record)
    return record


@pytest.mark.parametrize("record,match", [
    (_mutated(lambda r: r["grids"].pop("7")), "no entry for grid size 7"),
    (_mutated(lambda r: r.update(format="v0")), "format"),
    (_mutated(lambda r: r.update(extra=1)), "unknown top-level"),
    (_mutated(lambda r: r["grids"]["7"].pop("dev_steps")), "no dev_steps"),
    (_mutated(lambda r: r["grids"]["7"].update(dev_steps=0)), "dev_steps must be"),
    (_mutated(lambda r: r["grids"]["7"].update(seed=1)), "unknown key"),
    (_mutated(lambda r: r["grids"]["7"]["readout_window"].pop("nca")), "readout_window for arm 'nca'"),
    (_mutated(lambda r: r["grids"]["7"]["readout_window"].update(nca=500)), "exceeds dev_steps"),
    (_mutated(lambda r: r["grids"]["7"]["mutation"].pop("nca")), "no mutation parameters for encoder 'nca'"),
    (_mutated(lambda r: r["grids"]["7"]["mutation"]["nca"].update(sigma=1)), "unknown parameter"),
    (_mutated(lambda r: r["grids"]["7"]["mutation"]["nca"].update(mutation_sigma=-1)), "positive"),
])
def test_an_incomplete_or_malformed_record_refuses(tmp_path, record, match):
    with pytest.raises(GridDecisionsError, match=match):
        grid_arm_kwargs(7, "nca", "nca", _write(tmp_path, record))


def test_a_missing_record_refuses(tmp_path):
    with pytest.raises(GridDecisionsError, match="does not exist"):
        grid_arm_kwargs(7, "direct", "direct", str(tmp_path / "absent.json"))


def test_rule_based_extended_grid_horizon_is_explicitly_opted_in(tmp_path):
    record = _mutated(lambda r: r["grids"]["7"].update(dev_steps=200))
    assert grid_arm_kwargs(7, "rule_based", "rule_based", _write(tmp_path, record))["extended_horizon"] is True


def test_new_grid_record_supplies_sampler_and_preserves_identical_direct_mutation(tmp_path):
    record = _mutated(lambda r: r["grids"]["7"].update(provenance={"status": "PASS", "gen0_sampler": "evogym"}))
    record["grids"]["7"]["mutation"]["direct_v"] = dict(record["grids"]["7"]["mutation"]["direct"])
    bench = _bench(7, _write(tmp_path, record))
    check_fairness(bench)
    configs = resolve_configs(bench)
    assert configs[("direct_v", "Walker-v0")].sampler["gen0_sampler"] == "evogym"
    assert configs[("direct", "Walker-v0")].sampler is None


@pytest.mark.parametrize("status", ["SMOKE_PENDING_M1", "CALIBRATION_FAILED", "NO_HORIZON_PASSES"])
def test_incomplete_study_refuses_even_with_plausible_settings(tmp_path, status):
    record = _mutated(lambda r: r["grids"]["7"].update(provenance={"status": status}))
    with pytest.raises(GridDecisionsError, match="not deployable"):
        resolve_configs(_bench(7, _write(tmp_path, record)))


# --- benchmark resolution -----------------------------------------------------

def test_without_an_entry_the_config_is_not_built(tmp_path):
    path = _write(tmp_path, _mutated(lambda r: r["grids"].pop("9")))
    with pytest.raises(GridDecisionsError, match="no entry for grid size 9"):
        resolve_configs(_bench(9, path))
    with pytest.raises(GridDecisionsError, match="no entry for grid size 9"):
        _resolved_arm_kwargs(_bench(9, path), _bench(9, path).resolved_arms()[0])


def test_the_committed_m1_record_builds_seven():
    assert resolve_decisions_path().exists()
    record = json.loads(resolve_decisions_path().read_text())
    assert record["provenance"]["design"]["full"]
    assert record["grids"]["7"]["provenance"]["status"] == "PASS"
    assert resolve_configs(_bench(7))


@pytest.mark.parametrize("n", [4, 6, 10])
def test_even_benchmark_grid_refuses(n):
    with pytest.raises(ValueError, match="centre seed needs a centre cell"):
        resolve_configs(_bench(n))


@pytest.mark.parametrize("n", [7, 9, 11])
def test_resolved_configs_and_kwargs_at_n(tmp_path, n):
    bench = _bench(n, _write(tmp_path))
    resolved = resolve_configs(bench)
    for (arm, _task), config in resolved.items():
        assert config.grid_size == n and tuple(config.grid_shape) == (n, n)
        assert config.min_voxels == 3 and config.min_actuators == 1
    entry = RECORD["grids"][str(n)]
    for spec in bench.resolved_arms():
        kwargs = _resolved_arm_kwargs(bench, spec)
        assert kwargs["dev_steps"] == entry["dev_steps"]
        for name, value in entry["mutation"][spec.encoder].items():
            assert kwargs[name] == value
        if spec.encoder != "direct":
            assert kwargs["readout_window"] == entry["readout_window"][spec.arm_id]
    # non-size settings keep their resolved values
    rb = next(s for s in bench.resolved_arms() if s.arm_id == "rule_based")
    assert _resolved_arm_kwargs(bench, rb)["readout_mode"] == "mode_of_window"
    nca = next(s for s in bench.resolved_arms() if s.arm_id == "nca")
    assert _resolved_arm_kwargs(bench, nca)["hidden_channels"] == 0


def test_explicit_five_keeps_todays_settings(tmp_path):
    legacy, five = _bench(None), _bench(5, _write(tmp_path))
    calibrated = _load_calibrated_mutation_kwargs()
    for spec in five.resolved_arms():
        assert _resolved_arm_kwargs(five, spec) == _resolved_arm_kwargs(legacy, spec)
        for name, value in calibrated[spec.encoder].items():
            assert _resolved_arm_kwargs(five, spec)[name] == value
    for key, config in resolve_configs(five).items():
        old = resolve_configs(legacy)[key]
        assert config.grid_size == 5 and old.grid_size is None
        assert dataclasses.replace(config, grid_size=None) == old
    # explicit 5 is a different (new) config, so it hashes differently
    assert compute_lock_hash(resolve_configs(five)) != compute_lock_hash(resolve_configs(legacy))


def test_legacy_benchmark_has_no_grid_size_anywhere():
    bench = BenchmarkConfig.from_yaml(str(BENCHMARK))
    assert bench.grid_size is None and bench.grid_decisions_path is None
    for config in resolve_configs(bench).values():
        assert "grid_size" not in config.to_dict()


def test_benchmark_yaml_lock_hash_is_unchanged():
    bench = BenchmarkConfig.from_yaml(str(BENCHMARK))
    assert compute_lock_hash(resolve_configs(bench)) == \
        "e5c2aa7547d4e08e6e0dad9e57f5a6e928355b3c671606d867f7709b404af638"


def test_seven_by_seven_passes_fairness_and_mixed_grids_do_not(tmp_path):
    bench = _bench(7, _write(tmp_path))
    check_fairness(bench)
    resolved = resolve_configs(bench)
    a, b = resolved[("nca", "Walker-v0")], resolved[("direct", "Walker-v0")]
    assert_comparable(a, b)
    with pytest.raises(FairnessViolation, match="grid_size"):
        assert_comparable(a, dataclasses.replace(b, grid_size=9, grid_shape=(9, 9)))
    five = resolve_configs(_bench(5))[("direct", "Walker-v0")]
    with pytest.raises(FairnessViolation, match="grid_size: 5 != None"):
        assert_comparable(five, resolve_configs(_bench(None))[("nca", "Walker-v0")])


@pytest.mark.parametrize("arm", ARMS)
def test_campaign_run_plan_builds_an_n_by_n_encoder(tmp_path, arm):
    bench = _bench(7, _write(tmp_path))
    spec = next(s for s in bench.resolved_arms() if s.arm_id == arm)
    config = dataclasses.replace(resolve_configs(bench)[(arm, "Walker-v0")], seed=3).to_dict()
    config["campaign_encoder_kwargs"] = {**dict(bench.factors), **_resolved_arm_kwargs(bench, spec)}
    assert config["grid_size"] == 7 and config["grid_shape"] == [7, 7]
    encoder, run_config = encoder_and_config_for(RunPlan(arm, "Walker-v0", 3, config))
    assert encoder.grid_shape == (7, 7) and run_config.grid_size == 7
    assert encoder.factors.dev_steps == RECORD["grids"]["7"]["dev_steps"]
    import numpy as np
    body = encoder.decode(encoder.random_genome(np.random.default_rng(0)))
    assert body.shape == (7, 7)


@needs_final_estimate
def test_grid_size_changes_the_campaign_plan_hash(tmp_path):
    bench = BenchmarkConfig.from_yaml(str(REPO / "evodevo/experiments/configs/campaign_mini_validation.yaml"))
    legacy = CampaignPlan.from_benchmark(bench, allow_test_record=True, allow_superseded=True)
    assert all("grid_size" not in run.config for phase in legacy.phases for run in phase.runs)
    bench.grid_size, bench.grid_decisions_path = 7, _write(tmp_path)
    seven = CampaignPlan.from_benchmark(bench, allow_test_record=True, allow_superseded=True)
    assert all(run.config["grid_size"] == 7 for phase in seven.phases for run in phase.runs)
    assert seven.config_hash != legacy.config_hash
