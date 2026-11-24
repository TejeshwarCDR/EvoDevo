"""Amendment 3 (I4): at 5x5 every arm is bit-identical to before I4.

Digests are sha256 over every per-evaluation record of run_ea (surrogate
evaluator, the campaign's resolved settings from benchmark.yaml, Walker-v0,
seed 0, 60 evaluations), wall time and artifact fields dropped -- the same
digest as tests/evolution/test_a3_direct_v.py. Computed at commit 4231378
(before I4)."""
import dataclasses
import hashlib
import json
from pathlib import Path

import pytest

from evodevo.campaign.plan import RunPlan
from evodevo.campaign.scheduler import encoder_and_config_for
from evodevo.evaluation.ppo_runner import evaluate_body_surrogate
from evodevo.evolution.ea import run_ea
from evodevo.experiments.benchmark import BenchmarkConfig, _resolved_arm_kwargs, resolve_configs

REPO = Path(__file__).resolve().parents[2]
DIGESTS_BEFORE_I4 = {
    "direct": "0f93bee12e3e58b6ffdf5530222c583f2d69e3b411ad1aa20026b5b1185cf9e7",
    "nca": "54c45005c8237ce19b88e185c79a1eb9f494e0ddaf7fc55697eb60f8188b9d57",
    "rule_based": "b6c23e422a30ce545ca265254e283f8eed9e7a09ec3fcb2ad1da408388d652ec",
    "rule_based_monotone": "b3dccf1cb12ed1dbf4672323565c7e3eb5794be903afb2f61ab175c85b0a5ea2",
    "direct_v": "81b5a16e824c03fee17eaf3dc4d89284ee509c017918b0148191c3ea4b663002",
}
DROP = {"wall_clock_s", "policy_paths", "training_log_paths", "policy_file_sizes", "training_log_file_sizes"}


def _digest(records):
    rows = [{k: v for k, v in r.items() if k not in DROP} for r in records]
    keys = sorted({k for r in rows for k in r})
    blob = json.dumps({"keys": keys, "rows": rows}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


@pytest.mark.parametrize("arm", sorted(DIGESTS_BEFORE_I4))
def test_every_arm_is_bit_identical_to_before_i4_at_5x5(arm):
    bench = BenchmarkConfig.from_yaml(str(REPO / "evodevo/experiments/configs/benchmark.yaml"))
    bench.encoders = list(bench.encoders) + ["direct_v"]
    spec = next(a for a in bench.resolved_arms() if a.arm_id == arm)
    config = dataclasses.replace(resolve_configs(bench)[(arm, "Walker-v0")], seed=0, eval_budget=60,
                                 ppo_timesteps=1000).to_dict()
    assert "grid_size" not in config
    config["campaign_encoder_kwargs"] = {**dict(bench.factors), **_resolved_arm_kwargs(bench, spec)}
    encoder, run_config = encoder_and_config_for(RunPlan(arm, "Walker-v0", 0, config))
    assert encoder.grid_shape == (5, 5) and run_config.grid_size is None
    assert _digest(run_ea(encoder, evaluate_body_surrogate, run_config, arm=arm).records) == DIGESTS_BEFORE_I4[arm]
