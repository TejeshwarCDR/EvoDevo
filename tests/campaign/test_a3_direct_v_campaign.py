"""Amendment 3 (I3 test 1 and re-evaluation): a direct_v run with real PPO through
the campaign scheduler (Walker-v0, seed 0, 2,000 PPO steps, 60 evaluations) has
exactly 60 evaluations, all of them valid bodies; its PPO seeds follow the
shared ppo_seed(run_seed, k) scheme exactly as direct's; and its champion is
re-evaluable by the existing Amendment 2 re-evaluation stage with the A2
protocol seed base (A2_DECISIONS.json: 20261101), with the same PPO seeds any
other arm's champion gets."""
import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest

import evodevo.campaign.scheduler as scheduler_module
from evodevo.campaign.amend2 import (SEED_BASE_REEVAL, Champion, champions_for_stage, run_stage, select_champion,
                                     stage_trainings)
from evodevo.campaign.plan import CampaignPlan, PhasePlan, RunPlan
from evodevo.campaign.scheduler import CampaignScheduler
from evodevo.evaluation.ppo_runner import evaluate_ppo_task, ppo_seed
from evodevo.evolution.samplers import DIRECT_V, DIRECT_V_SAMPLER
from evodevo.experiments.benchmark import BenchmarkConfig, _resolved_arm_kwargs, check_fairness
from evodevo.morphology.validate import validate_body

try:
    import evogym.simulator_cpp  # noqa: F401
    HAS_SIMULATOR = True
except Exception:  # noqa: BLE001
    HAS_SIMULATOR = False

REPO = Path(__file__).resolve().parents[2]
EVALS, TIMESTEPS, TASK, SEED = 60, 2000, "Walker-v0", 0
A2_DECISIONS = REPO / "docs/campaign_prep/ext/A2_DECISIONS.json"


def _plan():
    bench = BenchmarkConfig.from_yaml(str(REPO / "evodevo/experiments/configs/benchmark.yaml"))
    bench.encoders = list(bench.encoders) + [DIRECT_V]
    resolved = check_fairness(bench)
    arm = next(a for a in bench.resolved_arms() if a.arm_id == DIRECT_V)
    config = dataclasses.replace(resolved[(DIRECT_V, TASK)], seed=SEED, eval_budget=EVALS, ppo_timesteps=TIMESTEPS,
                                 ppo_seeds=1).to_dict()
    config["campaign_encoder_kwargs"] = {**dict(bench.factors), **_resolved_arm_kwargs(bench, arm)}
    assert config["sampler"] == DIRECT_V_SAMPLER and config["population_size"] == 15
    run = RunPlan(DIRECT_V, TASK, SEED, config)
    return CampaignPlan((PhasePlan(TASK, (run,), TIMESTEPS, 1, "max", 600.0),), "test")


def _reeval_seed_base():
    record = json.loads(A2_DECISIONS.read_text())
    bases = {record["reevaluation"]["seed_base"]} | {
        stage["seed_base"] for stage in record["campaign_spec"]["stages"] if stage["kind"] == "reeval"}
    assert len(bases) == 1
    return bases.pop()


@pytest.mark.slow
@pytest.mark.skipif(not HAS_SIMULATOR, reason="evogym.simulator_cpp is not built")
def test_direct_v_real_ppo_run_is_all_valid_and_its_champion_is_reevaluable(tmp_path, monkeypatch):
    monkeypatch.chdir(REPO)
    monkeypatch.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
    plan = _plan()
    scheduler = CampaignScheduler(plan, "direct-v", output_root=tmp_path, workers=4, mode="real", no_mirror=True,
                                  cpu_profile="standard", local_config=str(tmp_path / "no-notifier.yaml"))
    scheduler.run()
    root = tmp_path / "direct-v"
    run_dir = root / "runs" / DIRECT_V / TASK / f"seed_{SEED}"
    records = [json.loads(line) for line in (run_dir / "run_log.jsonl").read_text().splitlines()]

    # Test 1: exactly 60 evaluations, 100% valid bodies, budget = evaluated genomes
    assert len(records) == EVALS
    assert [r["eval_index"] for r in records] == list(range(EVALS))
    assert all(validate_body(np.array(r["body"])).valid for r in records)
    assert all(r["valid"] for r in records), [r["reason"] for r in records if not r["valid"]]
    assert [sum(r["generation"] == g for r in records) for g in range(4)] == [15, 15, 15, 15]
    journal = [json.loads(line) for line in (root / "journal.jsonl").read_text().splitlines()]
    assert sorted(row["eval_index"] for row in journal) == list(range(EVALS))  # one training per evaluation
    final = json.loads((run_dir / "run_final.json").read_text())
    assert final["evaluations_used"] == EVALS and final["complete"] and final["evals_valid_cumulative"] == EVALS
    assert final["sampler"] == DIRECT_V_SAMPLER
    assert final["total_rejected_draws"] == sum(r["rejected_draws"] for r in records)
    children = [r for r in records if r["generation"] > 0]
    assert final["mean_draws_per_accepted_child"] == pytest.approx(
        (sum(r["rejected_draws"] for r in children) + len(children)) / len(children))

    # PPO seeds: ppo_seed(run_seed, k), the same as direct for the same seed
    for record in records:
        log = run_dir / "training_logs" / f"e{record['eval_index']:05d}_k0.json"
        assert json.loads(log.read_text())["seed"] == ppo_seed(SEED, 0) == SEED

    # Re-evaluation with the A2 protocol seed base
    base = _reeval_seed_base()
    assert base == SEED_BASE_REEVAL == 20261101
    stage = {"stage_id": f"reeval:{TASK}:direct_v-test", "kind": "reeval", "task": TASK, "n": 2,
             "seed_base": base, "budget": TIMESTEPS, "sources": [{"phase": TASK}], "timeout_s": 600.0}
    plan_dict = {**plan.to_dict(), "amendment2": {}}
    champions = champions_for_stage(stage, plan_dict, root)
    best = select_champion(records)
    assert [(c.arm, c.seed, c.eval_index) for c in champions] == [(DIRECT_V, SEED, best["eval_index"])]
    assert champions[0].valid
    trainings = stage_trainings(stage, champions, root)
    seeds = [seed for _champion, _k, seed, _task in trainings]
    assert seeds == [ppo_seed(base, k) for k in range(2)]
    # an arm-agnostic stage: a direct champion of the same body gets exactly the same PPO seeds
    other = Champion(TASK, "direct", SEED, 0, 0.0, champions[0].body, champions[0].body_hash, "x", "y",
                     "campaign", TASK)
    assert [seed for _c, _k, seed, _t in stage_trainings(stage, [other], root)] == seeds
    results = [evaluate_ppo_task(task) for _champion, _k, _seed, task in trainings]
    assert all(result.completed for result in results), [result.reason for result in results]
    # the stage machinery itself (surrogate path) writes its rows for the direct_v champion
    metrics = run_stage(root, "direct-v", plan_dict, stage, None, workers=1)
    rows = [json.loads(line) for line in (root / "reeval.jsonl").read_text().splitlines()]
    assert metrics["status"] == "complete" and len(rows) == 2
    assert {(row["arm"], row["ppo_seed"]) for row in rows} == {(DIRECT_V, s) for s in seeds}
    print(f"direct_v: {final['total_rejected_draws']} rejected draws, "
          f"{final['mean_draws_per_accepted_child']:.3f} draws per accepted child, "
          f"{final['mean_draws_per_valid_gen0']:.2f} draws per valid gen-0 genome; "
          f"champion eval {best['eval_index']} fitness {best['fitness']:.4f}; "
          f"re-evaluation fitness {[round(r.fitness, 4) for r in results]}")
