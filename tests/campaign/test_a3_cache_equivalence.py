"""Amendment 3 (I2 B3): with real PPO, the evaluation cache changes nothing but
how many trainings run. rule_based and nca, Walker-v0, seed 0, 2,000 PPO steps,
45 evaluations for rule_based and 120 for nca (generations of 15), through the campaign scheduler in real
mode with the campaign's own resolved encoder settings; cache on vs off must
give the same genome sequence, body hashes, fitness sequence, survivor sets and
champion. This holds because the PPO seed depends only on (run seed, k), never
on the evaluation index (evaluation/ppo_runner.py ppo_seed).

OPS: nca runs 120 evaluations because its genomes develop through floating-point
NCA steps, so which bodies repeat depends on the CPU. With 45 evaluations lab-1 had
no valid repeated body (before the OPS changes too), so there was nothing to compare;
with 120 it has two."""
import dataclasses
import json
from pathlib import Path

import pytest

import evodevo.campaign.scheduler as scheduler_module
from evodevo.campaign.plan import CampaignPlan, PhasePlan, RunPlan
from evodevo.campaign.scheduler import CampaignScheduler
from evodevo.evolution.ea import selection_key
from evodevo.evolution.eval_bookkeeping import Individual
from evodevo.experiments.benchmark import BenchmarkConfig, _resolved_arm_kwargs, resolve_configs

try:
    import evogym.simulator_cpp  # noqa: F401
    HAS_SIMULATOR = True
except Exception:  # noqa: BLE001
    HAS_SIMULATOR = False

REPO = Path(__file__).resolve().parents[2]
EVALS = {"rule_based": 45, "nca": 120}
TIMESTEPS, TASK, SEED = 2000, "Walker-v0", 0


def _plan(arm, cache_enabled):
    bench = BenchmarkConfig.from_yaml(str(REPO / "evodevo/experiments/configs/benchmark.yaml"))
    resolved = resolve_configs(bench)
    spec = next(a for a in bench.resolved_arms() if a.arm_id == arm)
    config = dataclasses.replace(resolved[(arm, TASK)], seed=SEED, eval_budget=EVALS[arm], ppo_timesteps=TIMESTEPS,
                                 ppo_seeds=1, cache_enabled=cache_enabled).to_dict()
    config["campaign_encoder_kwargs"] = {**dict(bench.factors), **_resolved_arm_kwargs(bench, spec)}
    assert config["population_size"] == 15 and config["offspring_size"] == 15
    run = RunPlan(arm, TASK, SEED, config)
    return CampaignPlan((PhasePlan(TASK, (run,), TIMESTEPS, 1, "max", 600.0),), "test")


def _run(tmp_path, arm, cache_enabled, monkeypatch):
    monkeypatch.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
    name = f"{arm}-cache-{'on' if cache_enabled else 'off'}"
    scheduler = CampaignScheduler(_plan(arm, cache_enabled), name, output_root=tmp_path, workers=4,
                                  mode="real", no_mirror=True, cpu_profile="standard",
                                  local_config=str(tmp_path / "no-notifier.yaml"))
    scheduler.run()
    run_dir = tmp_path / name / "runs" / arm / TASK / f"seed_{SEED}"
    return [json.loads(line) for line in (run_dir / "run_log.jsonl").read_text().splitlines()]


def _survivors(records, mu=15):
    """Replay truncation selection with the pipeline's key; one list per generation."""
    by_gen = {}
    for r in records:
        by_gen.setdefault(r["generation"], []).append(Individual(r["genome_id"], r["parent_id"], None,
                                                                 r["fitness"], r["valid"]))
    population, out = by_gen[0], []
    for generation in sorted(g for g in by_gen if g > 0):
        survivors = sorted(population, key=selection_key, reverse=True)[:mu]
        out.append([i.genome_id for i in survivors])
        population = survivors + by_gen[generation]
    out.append([i.genome_id for i in sorted(population, key=selection_key, reverse=True)[:mu]])
    return out


def _champion(records):
    best = max(r["fitness"] for r in records if r["valid"])
    return min(r["eval_index"] for r in records if r["valid"] and r["fitness"] == best)


@pytest.mark.slow
@pytest.mark.skipif(not HAS_SIMULATOR, reason="evogym.simulator_cpp is not built")
@pytest.mark.parametrize("arm", ["rule_based", "nca"])
def test_cache_on_and_off_give_identical_runs_with_real_ppo(tmp_path, arm, monkeypatch):
    monkeypatch.chdir(REPO)
    off = _run(tmp_path, arm, False, monkeypatch)
    on = _run(tmp_path, arm, True, monkeypatch)
    assert len(off) == len(on) == EVALS[arm]
    assert [r["genome"] for r in on] == [r["genome"] for r in off]
    assert [r["body_hash"] for r in on] == [r["body_hash"] for r in off]
    assert [r["valid"] for r in on] == [r["valid"] for r in off]
    assert [r["fitness"] for r in on] == [r["fitness"] for r in off]
    assert [r["per_seed_fitness"] for r in on] == [r["per_seed_fitness"] for r in off]
    assert _survivors(on) == _survivors(off)
    assert _champion(on) == _champion(off)
    hits = [r for r in on if r["cache_hit"]]
    assert not any(r["cache_hit"] for r in off)
    assert all(r["wall_clock_s"] == 0.0 for r in hits)
    # the equivalence must be exercised, not vacuous: a valid repeated body
    # was served from the cache instead of being trained again
    assert any(r["valid"] for r in hits), f"{arm}: no valid cache hit in {EVALS[arm]} evaluations"
    print(f"{arm}: {len(hits)} cache hits ({sum(r['valid'] for r in hits)} valid) of {EVALS[arm]}")
