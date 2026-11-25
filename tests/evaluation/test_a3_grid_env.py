"""Amendment 3 (I4): the evaluation path validates against the run's own
grid and thresholds, and EvoGym's Walker-v0 builds and steps with 7x7 bodies
from every arm (body array 7x7, connections from the existing connectivity
function). Before I4, every PPO-path validation used a fixed 5x5 shape, so
every 7x7 body was refused as "wrong shape"."""
import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest

import evodevo.campaign.scheduler as scheduler_module
from evodevo.campaign.plan import CampaignPlan, PhasePlan, RunPlan
from evodevo.campaign.scheduler import CampaignScheduler, encoder_and_config_for
from evodevo.core.factors import ExperimentFactors
from evodevo.encoders import get_encoder
from evodevo.evaluation.ppo_runner import evaluate_body, evaluate_body_surrogate, validate_and_decode
from evodevo.evolution.ea import EvolutionRun
from evodevo.experiments.benchmark import BenchmarkConfig, _resolved_arm_kwargs, resolve_configs
from evodevo.experiments.grid_settings import GRID_DECISIONS_FORMAT
from evodevo.morphology import connectivity
from evodevo.morphology.validate import validate_body

try:
    import evogym.simulator_cpp  # noqa: F401
    HAS_SIMULATOR = True
except Exception:  # noqa: BLE001
    HAS_SIMULATOR = False

REPO = Path(__file__).resolve().parents[2]
ARMS = ("direct", "direct_v", "nca", "rule_based")
TASK = "Walker-v0"
# TEST record: the 5x5 values reused at 7x7 only so 7x7 bodies can be built
# here. Not the grid study's decisions.
RECORD = {"format": GRID_DECISIONS_FORMAT, "grids": {"7": {
    "dev_steps": 100,
    "readout_window": {"nca": 50, "rule_based": 6},
    "provenance": {"gen0_sampler": "rejection"},
    "mutation": {"direct": {"mutation_rate": 0.15353558}, "nca": {"mutation_sigma": 0.03045},
                 "rule_based": {"mutation_rate": 0.07785}}}}}


def _bench(tmp_path):
    path = tmp_path / "A3_GRID_DECISIONS.json"
    path.write_text(json.dumps(RECORD))
    bench = BenchmarkConfig.from_yaml(str(REPO / "evodevo/experiments/configs/benchmark.yaml"))
    bench.encoders = list(ARMS)
    bench.grid_size, bench.grid_decisions_path = 7, str(path)
    return bench


def _run_plan(bench, arm, seed=0, **changes):
    spec = next(s for s in bench.resolved_arms() if s.arm_id == arm)
    config = dataclasses.replace(resolve_configs(bench)[(arm, TASK)], seed=seed, **changes).to_dict()
    config["campaign_encoder_kwargs"] = {**dict(bench.factors), **_resolved_arm_kwargs(bench, spec)}
    return RunPlan(arm, TASK, seed, config)


def _valid_body(bench, arm, seed=0):
    """The first valid 7x7 body of the arm: direct_v's generation-0 sampler,
    else the arm's random genomes in order."""
    encoder, config = encoder_and_config_for(_run_plan(bench, arm, seed))
    if arm == "direct_v":
        return EvolutionRun(encoder, config, arm=arm).propose()[0].body
    rng = np.random.default_rng(seed)
    for _ in range(200_000):
        body = encoder.decode(encoder.random_genome(rng))
        if validate_body(body, grid_shape=(7, 7)).valid:
            return body
    raise AssertionError(f"no valid 7x7 {arm} body")


def _bar(n):
    body = np.zeros((n, n), dtype=int)
    body[(n - 1) // 2, :] = 3
    body[(n - 1) // 2 + 1, 0] = 2
    return body


# --- validation on the evaluation path -------------------------------------------

def test_surrogate_and_real_evaluators_validate_on_the_given_grid():
    body = _bar(7)
    assert evaluate_body_surrogate(body, grid_shape=(7, 7)).valid
    refused = evaluate_body_surrogate(body)  # the earlier fixed-5x5 call
    assert not refused.valid and "wrong shape" in refused.reason
    # thresholds are wired through (values stay 3 and 1 in every config)
    assert not evaluate_body_surrogate(body, grid_shape=(7, 7), min_actuators=8).valid
    assert not evaluate_body_surrogate(body, grid_shape=(7, 7), min_voxels=9).valid
    # the real evaluator refuses before touching EvoGym with the earlier call...
    assert "wrong shape" in evaluate_body(body, TASK, 10, 1, 0).reason
    # ...and with an explicit 5x5 body is unchanged
    small = _bar(5)
    assert evaluate_body_surrogate(small).fitness == evaluate_body_surrogate(small, grid_shape=(5, 5)).fitness


def test_validate_and_decode_uses_the_encoders_grid():
    factors = ExperimentFactors(dev_steps=1, init_condition="center_seed", seed=0)
    encoder = get_encoder("direct", factors=factors, grid_shape=(7, 7))
    body, connections, sentinel = validate_and_decode(_bar(7).ravel(), encoder)
    if HAS_SIMULATOR:
        assert sentinel is None and connections.shape[0] == 2
    _body, _c, sentinel = validate_and_decode(_bar(7).ravel(), encoder, grid_shape=(5, 5))
    assert sentinel is not None and "wrong shape" in sentinel.reason


@pytest.mark.parametrize("arm", ARMS)
def test_scheduler_surrogate_run_at_7x7(tmp_path, monkeypatch, arm):
    """A 7x7 run through the campaign scheduler (surrogate mode): every body is
    7x7 and every valid 7x7 body is scored as valid."""
    monkeypatch.chdir(REPO)
    monkeypatch.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
    run = _run_plan(_bench(tmp_path), arm, eval_budget=30, ppo_timesteps=100, ppo_seeds=1)
    plan = CampaignPlan((PhasePlan(TASK, (run,), 100, 1, "max", 600.0),), "test")
    CampaignScheduler(plan, "grid7", output_root=tmp_path, workers=1, mode="surrogate", no_mirror=True,
                      cpu_profile="standard", local_config=str(tmp_path / "none.yaml")).run()
    log = tmp_path / "grid7" / "runs" / arm / TASK / "grid_7" / "seed_0" / "run_log.jsonl"
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(records) == 30
    for r in records:
        body = np.array(r["body"])
        assert body.shape == (7, 7)
        assert r["valid"] == validate_body(body, grid_shape=(7, 7)).valid, r["reason"]
        assert "wrong shape" not in (r["reason"] or "")
    if arm == "direct_v":
        assert all(r["valid"] for r in records)


# --- connectivity and env construction at 7x7 ---------------------------------------

@pytest.mark.skipif(not HAS_SIMULATOR, reason="evogym.simulator_cpp is not built")
def test_evogym_connectivity_equals_the_native_mirror_at_7x7():
    from evogym import get_full_connectivity
    rng = np.random.default_rng(0)
    for n in (5, 7, 9, 11):
        for _ in range(200):
            body = rng.choice(5, size=(n, n), p=[0.5, 0.125, 0.125, 0.125, 0.125])
            a, b = get_full_connectivity(body), connectivity.get_full_connectivity(body)
            assert a.shape == b.shape and np.array_equal(a, b)


@pytest.mark.skipif(not HAS_SIMULATOR, reason="evogym.simulator_cpp is not built")
@pytest.mark.parametrize("arm", ARMS)
def test_walker_builds_and_steps_with_a_7x7_body(tmp_path, arm):
    import evogym.envs  # noqa: F401
    import gymnasium as gym
    from evogym import get_full_connectivity
    body = _valid_body(_bench(tmp_path), arm)
    assert body.shape == (7, 7)
    env = gym.make(TASK, body=body, connections=get_full_connectivity(body))
    try:
        obs, _info = env.reset(seed=0)
        n_actuators = int(np.isin(body, (3, 4)).sum())
        assert env.action_space.shape == (n_actuators,)
        rng = np.random.default_rng(0)
        for _ in range(50):
            obs, reward, terminated, truncated, _info = env.step(
                rng.uniform(env.action_space.low, env.action_space.high).astype(np.float64))
            assert np.all(np.isfinite(obs)) and np.isfinite(reward)
            if terminated or truncated:
                break
    finally:
        env.close()


@pytest.mark.slow
@pytest.mark.skipif(not HAS_SIMULATOR, reason="evogym.simulator_cpp is not built")
def test_real_ppo_scheduler_run_trains_7x7_bodies(tmp_path, monkeypatch):
    """The E4 blocker from I3: the scheduler's real-mode validation used 5x5,
    so a 7x7 direct_v run would have been all sentinels. 15 evaluations,
    500 PPO steps: every evaluation is valid and trained."""
    monkeypatch.chdir(REPO)
    monkeypatch.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
    run = _run_plan(_bench(tmp_path), "direct_v", eval_budget=15, ppo_timesteps=500, ppo_seeds=1)
    plan = CampaignPlan((PhasePlan(TASK, (run,), 500, 1, "max", 600.0),), "test")
    CampaignScheduler(plan, "grid7real", output_root=tmp_path, workers=2, mode="real", no_mirror=True,
                      cpu_profile="standard", local_config=str(tmp_path / "none.yaml")).run()
    root = tmp_path / "grid7real"
    records = [json.loads(line) for line in
               (root / "runs" / "direct_v" / TASK / "grid_7" / "seed_0" / "run_log.jsonl").read_text().splitlines()]
    assert len(records) == 15
    assert all(np.array(r["body"]).shape == (7, 7) and r["valid"] for r in records), \
        [r["reason"] for r in records]
    journal = [json.loads(line) for line in (root / "journal.jsonl").read_text().splitlines()]
    assert sorted(row["eval_index"] for row in journal) == list(range(15))
