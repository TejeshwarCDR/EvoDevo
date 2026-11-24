"""Amendment 3 (I3): the direct_v arm's validity_filter sampler, without PPO.

Covers: generation 0 and offspring are the direct encoder's own draws filtered
by the shared validate_body (test 3 is the distribution check); the budget
counts evaluated genomes only; the caps, the parent re-pick and the gen-0
fallback (test 4); logging and the run summary; the arm's own RNG stream and
the seed-collision proof (test 5); resume; and that the evolution layer never
imports evogym."""
import ast
import copy
import dataclasses
from pathlib import Path

import numpy as np
import pytest

import evodevo.evolution.samplers as samplers
from evodevo.analysis.direct_v_sampler import accepted_children, gen0_distribution
from evodevo.core.config import ExperimentConfig
from evodevo.core.factors import ExperimentFactors
from evodevo.encoders.direct import DirectEncoder
from evodevo.encoders.nca.encoder import NCAEncoder
from evodevo.evaluation.ppo_runner import evaluate_body_surrogate, ppo_seed
from evodevo.evolution.ea import EvolutionRun, run_ea
from evodevo.evolution.eval_bookkeeping import Individual
from evodevo.evolution.samplers import (DIRECT_V, DIRECT_V_SAMPLER, SamplerConfigError, SamplerExhausted,
                                        ValidityFilterSampler, arm_rng, arm_stream_entropy, evogym_draw_body)
from evodevo.morphology.validate import validate_body

REPO = Path(__file__).resolve().parents[2]
RATE = 0.15353558052434457  # calibrated 5x5 direct mutation rate
SAMPLER_FIELDS = ("rejected_draws", "parent_repicks", "sampler_kind", "sampler_stage", "gen0_sampler_used",
                  "gen0_fallback")


def _factors():
    return ExperimentFactors(dev_steps=100, init_condition="center_seed", seed=0)


def _encoder():
    return DirectEncoder(factors=_factors(), mutation_rate=RATE)


def _config(sampler=None, **overrides):
    values = dict(seed=0, encoder="direct", task="Walker-v0", population_size=15, offspring_size=15,
                  eval_budget=60, ppo_timesteps=1, ppo_eval_episodes=1, output_dir="unused",
                  sampler=dict(DIRECT_V_SAMPLER) if sampler is None else sampler)
    values.update(overrides)
    return ExperimentConfig(**values)


def _valid(body):
    return validate_body(body).valid


# --- the direct encoder's own operators, filtered --------------------------------

def test_generation0_is_the_first_valid_genomes_of_the_arms_own_stream():
    run = EvolutionRun(_encoder(), _config(), arm=DIRECT_V)
    candidates = run.propose()
    rng, encoder, expected, rejected = arm_rng(0, DIRECT_V), _encoder(), [], []
    count = 0
    while len(expected) < 15:
        genome = encoder.random_genome(rng)
        if _valid(encoder.decode(genome)):
            expected.append(genome)
            rejected.append(count)
            count = 0
        else:
            count += 1
    assert [c.genome.tolist() for c in candidates] == [g.tolist() for g in expected]
    assert [c.sampler_info["rejected_draws"] for c in candidates] == rejected
    assert all(c.sampler_info["gen0_sampler_used"] == "rejection" for c in candidates)


def test_offspring_follow_the_parent_rule_and_mutate_until_valid():
    run = EvolutionRun(_encoder(), _config(), arm=DIRECT_V)
    run.tell([(c.eval_index, evaluate_body_surrogate(c.body, task="Walker-v0", seed=0)) for c in run.propose()])
    # replay the offspring rule independently from the saved stream
    state = copy.deepcopy(run.rng.bit_generator.state)
    survivors = sorted(run.population, key=lambda i: (bool(i.valid), i.fitness), reverse=True)[:15]
    children = run.propose()
    rng = np.random.default_rng()
    rng.bit_generator.state = state
    encoder = _encoder()
    for child in children:
        parent = survivors[rng.integers(0, len(survivors))]
        rejected = 0
        while True:
            genome = encoder.mutate(parent.genome, rng)
            if _valid(encoder.decode(genome)):
                break
            rejected += 1
        assert child.genome.tolist() == genome.tolist()
        assert child.parent_id == parent.genome_id
        assert child.sampler_info["rejected_draws"] == rejected
        assert child.sampler_info["parent_repicks"] == 0


def test_every_evaluation_is_valid_and_the_budget_counts_evaluated_genomes_only():
    result = run_ea(_encoder(), evaluate_body_surrogate, _config(eval_budget=200), arm=DIRECT_V)
    records = result.records
    assert result.evaluations_used == len(records) == 200
    assert [r["eval_index"] for r in records] == list(range(200))
    assert [r["evals_spent"] for r in records] == list(range(1, 201))
    assert all(r["valid"] for r in records) and all(_valid(np.array(r["body"])) for r in records)
    sizes = [sum(r["generation"] == g for r in records) for g in range(14)]
    assert sizes == [15] * 13 + [5]  # 15 + 12 x 15 + 5, the existing last-batch truncation
    assert result.sampler_summary["total_rejected_draws"] > 0  # discarded draws happened, none was evaluated


def test_every_record_carries_the_sampler_fields_and_the_summary_adds_them_up():
    result = run_ea(_encoder(), evaluate_body_surrogate, _config(eval_budget=90), arm=DIRECT_V)
    for record in result.records:
        assert set(SAMPLER_FIELDS) <= set(record)
        assert record["sampler_stage"] == ("gen0" if record["generation"] == 0 else "offspring")
    summary = result.sampler_summary
    children = [r for r in result.records if r["generation"] > 0]
    assert summary["total_rejected_draws"] == sum(r["rejected_draws"] for r in result.records)
    assert summary["accepted_children"] == len(children) == 75
    assert summary["mean_draws_per_accepted_child"] == pytest.approx(
        (sum(r["rejected_draws"] for r in children) + len(children)) / len(children))
    assert summary["total_parent_repicks"] == 0 and summary["gen0_fallback"] is False


def test_runs_without_a_sampler_log_no_sampler_fields():
    config = dataclasses.replace(_config(), sampler=None)
    result = run_ea(_encoder(), evaluate_body_surrogate, config)
    assert result.sampler_summary is None
    assert not set(SAMPLER_FIELDS) & set(result.records[0])
    assert "sampler" not in config.to_dict()


def test_resume_from_a_checkpoint_continues_identically():
    def evaluate(candidates):
        return [(c.eval_index, evaluate_body_surrogate(c.body, task="Walker-v0", seed=0)) for c in candidates]
    whole = EvolutionRun(_encoder(), _config(eval_budget=75), arm=DIRECT_V)
    while not whole.done:
        whole.tell(evaluate(whole.propose()))
    first = EvolutionRun(_encoder(), _config(eval_budget=75), arm=DIRECT_V)
    for _ in range(2):
        first.tell(evaluate(first.propose()))
    resumed = EvolutionRun.from_state(_encoder(), _config(eval_budget=75), copy.deepcopy(first.get_state()),
                                      arm=DIRECT_V)
    while not resumed.done:
        resumed.tell(evaluate(resumed.propose()))
    def strip(records):  # the surrogate's own timing is the only machine-dependent field
        return [{k: v for k, v in r.items() if k != "wall_clock_s"} for r in records]
    assert strip(resumed.tracker.records) == strip(whole.tracker.records)


# --- caps and the fallback (test 4) --------------------------------------------

class _AlwaysEmptyDirect(DirectEncoder):
    def random_genome(self, rng):
        rng.random()  # consume, as the real draw would
        return np.zeros(self.genome_length(), dtype=int)


def test_gen0_cap_switches_to_the_evogym_sampler_and_logs_the_fallback():
    block = {**DIRECT_V_SAMPLER, "gen0_max_draws_per_valid": 200}
    sampler = ValidityFilterSampler(_AlwaysEmptyDirect(factors=_factors()), _config(sampler=block), DIRECT_V)
    out = sampler.initial(np.random.default_rng(1), 15)
    assert len(out) == 15 and all(_valid(g.reshape(5, 5)) for g, _info in out)
    first = out[0][1]
    assert first["gen0_fallback"] and first["gen0_sampler_used"] == "evogym"
    assert first["rejected_draws"] >= 200  # the 200 rejection draws are counted, then the EvoGym ones
    assert all(info["gen0_sampler_used"] == "evogym" and info["gen0_fallback"] for _g, info in out)


def test_a_cap_reached_under_the_evogym_sampler_raises_instead_of_looping(monkeypatch):
    monkeypatch.setattr(samplers, "evogym_draw_body", lambda rng, shape, pd=None: np.zeros(shape, dtype=int))
    block = {**DIRECT_V_SAMPLER, "gen0_max_draws_per_valid": 5}
    sampler = ValidityFilterSampler(_AlwaysEmptyDirect(factors=_factors()), _config(sampler=block), DIRECT_V)
    with pytest.raises(SamplerExhausted):
        sampler.initial(np.random.default_rng(0), 1)
    sampler = ValidityFilterSampler(_encoder(), _config(sampler={**block, "gen0_sampler": "evogym"}), DIRECT_V)
    with pytest.raises(SamplerExhausted):
        sampler.initial(np.random.default_rng(0), 1)


def test_configured_evogym_gen0_sampler_gives_valid_bodies_from_its_own_prior():
    block = {**DIRECT_V_SAMPLER, "gen0_sampler": "evogym"}
    sampler = ValidityFilterSampler(_encoder(), _config(sampler=block), DIRECT_V)
    out = sampler.initial(np.random.default_rng(3), 300)
    bodies = np.stack([g.reshape(5, 5) for g, _ in out])
    assert all(_valid(b) for b in bodies)
    assert all(info["gen0_sampler_used"] == "evogym" and not info["gen0_fallback"] for _g, info in out)
    # EvoGym's default relative weights (0.6, 0.2, 0.2, 0.2, 0.2): P(EMPTY) = 3/7 per drawn cell
    rng = np.random.default_rng(5)
    raw = np.concatenate([evogym_draw_body(rng, (5, 5)).ravel() for _ in range(4000)])
    assert abs((raw == 0).mean() - 3 / 7) < 0.01
    assert all(abs((raw == m).mean() - 1 / 7) < 0.01 for m in range(1, 5))


class _ScriptedDirect(DirectEncoder):
    """mutate() of the 'bad' parent is always invalid; of any other parent it is the parent."""
    bad = None

    def mutate(self, genome, rng):
        rng.random()
        if np.array_equal(genome, self.bad):
            return np.zeros_like(genome)
        return np.asarray(genome).copy()


def test_after_child_max_tries_failures_a_new_parent_is_drawn_and_counted():
    good = np.array([[3, 3, 3, 0, 0]] + [[0] * 5] * 4).ravel()
    bad = np.array([[4, 4, 4, 4, 0]] + [[0] * 5] * 4).ravel()
    encoder = _ScriptedDirect(factors=_factors())
    encoder.bad = bad
    block = {**DIRECT_V_SAMPLER, "child_max_tries": 3}
    sampler = ValidityFilterSampler(encoder, _config(sampler=block), DIRECT_V)
    survivors = [Individual(10, None, bad, 1.0, True), Individual(11, None, good, 0.5, True)]
    out = sampler.offspring(np.random.default_rng(0), survivors, 40)
    assert all(parent_id == 11 for _g, parent_id, _info in out)
    assert any(info["parent_repicks"] > 0 for _g, _p, info in out)
    for _genome, _parent, info in out:
        assert info["rejected_draws"] == 3 * info["parent_repicks"]


def test_a_child_that_can_never_be_valid_stops_at_the_hard_cap(monkeypatch):
    monkeypatch.setattr(samplers, "MAX_PARENT_REPICKS", 4)
    encoder = _ScriptedDirect(factors=_factors())
    encoder.bad = np.array([[4, 4, 4, 4, 0]] + [[0] * 5] * 4).ravel()
    sampler = ValidityFilterSampler(encoder, _config(sampler={**DIRECT_V_SAMPLER, "child_max_tries": 2}), DIRECT_V)
    with pytest.raises(SamplerExhausted):
        sampler.offspring(np.random.default_rng(0), [Individual(0, None, encoder.bad, 1.0, True)], 1)


# --- configuration guards --------------------------------------------------------

def test_a_sampler_config_needs_the_registered_arm_and_encoder():
    with pytest.raises(SamplerConfigError):
        EvolutionRun(_encoder(), _config())  # arm name missing: the stream cannot be derived
    with pytest.raises(SamplerConfigError):
        EvolutionRun(_encoder(), _config(), arm="direct")
    with pytest.raises(SamplerConfigError):
        EvolutionRun(NCAEncoder(factors=_factors()), _config(encoder="nca"), arm=DIRECT_V)
    with pytest.raises(SamplerConfigError):
        EvolutionRun(_encoder(), _config(sampler={**DIRECT_V_SAMPLER, "kind": "other"}), arm=DIRECT_V)
    with pytest.raises(SamplerConfigError):
        EvolutionRun(_encoder(), _config(use_crossover=True), arm=DIRECT_V)


def test_the_evolution_layer_and_encoders_never_import_learning_or_simulator_libraries():
    forbidden = {"evogym", "gymnasium", "stable_baselines3", "torch"}
    for path in [REPO / "evodevo/evolution/samplers.py", REPO / "evodevo/evolution/ea.py",
                 REPO / "evodevo/evolution/eval_bookkeeping.py", *sorted((REPO / "evodevo/encoders").rglob("*.py"))]:
        tree = ast.parse(path.read_text())
        names = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                 for alias in node.names}
        names |= {node.module.split(".")[0] for node in ast.walk(tree)
                  if isinstance(node, ast.ImportFrom) and node.module}
        assert not names & forbidden, f"{path} imports {names & forbidden}"


# --- test 3: generation-0 distribution ---------------------------------------------

def test_generation0_matches_direct_genomes_conditioned_on_validity():
    stats = gen0_distribution(n_gen0=2000, n_filter=200_000)
    print("largest material frequency difference:", stats["largest_abs_diff"], stats["largest_abs_diff_material"],
          f"({stats['largest_abs_diff_in_se']:.2f} SE)")
    assert stats["n_direct_v_gen0"] == 2000 and stats["n_filter_draws"] == 200_000
    assert stats["largest_abs_diff"] < 0.01
    assert stats["largest_abs_diff_in_se"] < 4.0


def test_accepted_children_statistics_are_reproducible():
    stats = accepted_children(n_parents=300)
    assert stats["parent_repicks"] == 0 and 0 < stats["rejected_share"] < 1
    assert stats["mean_changed_cells"] < stats["unfiltered_mean_changed_cells"]


# --- test 5: seed derivations cannot collide ---------------------------------------

def _pool_key(entropy):
    """What SeedSequence actually mixes: the entropy as 32-bit words, zero-padded
    to its 4-word pool (so [s] and [s, 0] are the same input)."""
    words = []
    for value in (entropy if isinstance(entropy, (list, tuple)) else [entropy]):
        value = int(value)
        chunk = []
        while True:
            chunk.append(value & 0xFFFFFFFF)
            value >>= 32
            if value == 0:
                break
        words += chunk
    while len(words) < 4:
        words.append(0)
    if len(words) == 4:
        while len(words) > 1 and words[-1] == 0:
            words.pop()
        words += [0] * (4 - len(words))
    return tuple(words)


def _existing_derivations(seeds=range(0, 100)):
    """Every numpy seeding input the campaign, preflight, re-evaluation and
    robustness code uses (CODE_MAP d; evodevo grep of default_rng/SeedSequence)."""
    out = {}
    for s in seeds:
        out[f"EA default_rng(seed={s})"] = [s]
        for k in range(10):
            out[f"PPO ppo_seed({s},{k})"] = [ppo_seed(s, k)] if k else [s]
            out[f"PPO SeedSequence([{s},{k}])"] = [s, k]
    for base, n, label in ((20261101, 10, "re-evaluation"), (20261201, 3, "robustness"),
                           (20261016, 4, "preflight noise"), (20261015, 1, "preflight curve")):
        for k in range(n):
            out[f"{label} ppo_seed({base},{k})"] = [ppo_seed(base, k)]
            out[f"{label} SeedSequence([{base},{k}])"] = [base, k]
    for arm_index in range(4):
        for attempt in range(0, 10_001, 97):
            out[f"preflight random body [{20261015},{arm_index},{attempt}]"] = [20261015, arm_index, attempt]
    out["FullNonsymmetric 20260902"] = [20260902]
    out["milestone bootstrap 0"] = [0]
    return out


def test_direct_v_streams_cannot_collide_with_any_existing_seed_derivation():
    existing = _existing_derivations()
    existing_keys = {_pool_key(v): label for label, v in existing.items()}
    for seed in range(100):
        entropy = arm_stream_entropy(seed, DIRECT_V)
        assert len(entropy) >= 5 and all(word != 0 for word in entropy[1:])
        key = _pool_key(entropy)
        assert len(key) >= 5  # longer than any existing input, which all fit the 4-word pool
        assert key not in existing_keys
    assert all(len(key) == 4 for key in existing_keys)
    # and the generated streams differ in practice (first 4 words of state)
    states = {tuple(np.random.SeedSequence(v).generate_state(4)) for v in existing.values()}
    for seed in range(100):
        assert tuple(np.random.SeedSequence(arm_stream_entropy(seed, DIRECT_V)).generate_state(4)) not in states
    # the arm's stream is not the plain run-seed stream, and differs per seed and per arm
    assert arm_rng(0, DIRECT_V).integers(0, 2**62) != np.random.default_rng(0).integers(0, 2**62)
    assert arm_stream_entropy(0, DIRECT_V) != arm_stream_entropy(1, DIRECT_V)
    assert arm_stream_entropy(0, DIRECT_V)[1:] != arm_stream_entropy(0, "direct_w")[1:]


# --- test 2: the direct arm is bit-identical to before I3 ---------------------------

# sha256 over every per-evaluation record of run_ea (surrogate evaluator, the
# campaign's resolved direct settings from benchmark.yaml, 300 evaluations),
# machine-dependent fields dropped. Computed at commit 67b807b (before I3).
DIRECT_DIGESTS_BEFORE_I3 = {
    0: "09a727ca94fa39230221c5787ff4740945e3fae3b773cf5522ab339f9f6a8a0b",
    1: "5a2da486c14ff34231bfe483ef3feee2f5ab480e37f201ec8327b196a927f893",
    2: "cf83c598c9055dcdf985875dc5d0ca9d90ef90ca78d68a3a9431ccd121a2297a",
}


def _digest(records):
    import hashlib
    import json
    drop = {"wall_clock_s", "policy_paths", "training_log_paths", "policy_file_sizes", "training_log_file_sizes"}
    rows = [{k: v for k, v in r.items() if k not in drop} for r in records]
    keys = sorted({k for r in rows for k in r})
    blob = json.dumps({"keys": keys, "rows": rows}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


@pytest.mark.parametrize("seed", sorted(DIRECT_DIGESTS_BEFORE_I3))
def test_the_direct_arm_is_bit_identical_to_before_i3(seed):
    from evodevo.campaign.plan import RunPlan
    from evodevo.campaign.scheduler import encoder_and_config_for
    from evodevo.experiments.benchmark import BenchmarkConfig, _resolved_arm_kwargs, resolve_configs
    bench = BenchmarkConfig.from_yaml(str(REPO / "evodevo/experiments/configs/benchmark.yaml"))
    spec = next(a for a in bench.resolved_arms() if a.arm_id == "direct")
    config = dataclasses.replace(resolve_configs(bench)[("direct", "Walker-v0")], seed=seed, eval_budget=300,
                                 ppo_timesteps=1000, ppo_seeds=1).to_dict()
    config["campaign_encoder_kwargs"] = {**dict(bench.factors), **_resolved_arm_kwargs(bench, spec)}
    encoder, run_config = encoder_and_config_for(RunPlan("direct", "Walker-v0", seed, config))
    assert run_config.sampler is None
    assert _digest(run_ea(encoder, evaluate_body_surrogate, run_config).records) == DIRECT_DIGESTS_BEFORE_I3[seed]
