"""Amendment 3 (I2 A, B): invalid-below-valid ranking and the cache-hit record."""
import numpy as np
import pytest

from evodevo.core.config import ExperimentConfig
from evodevo.core.factors import ExperimentFactors
from evodevo.encoders.direct import DirectEncoder
from evodevo.evaluation.ppo_runner import EvalResult, evaluate_body_surrogate
from evodevo.evolution.ea import EvolutionRun, run_ea, selection_key
from evodevo.evolution.eval_bookkeeping import Individual


def _factors():
    return ExperimentFactors(dev_steps=1, init_condition="center_seed", seed=0)


def _config(**overrides):
    values = dict(seed=0, encoder="direct", task="dummy-task", population_size=3, offspring_size=3,
                  eval_budget=9, ppo_timesteps=1, ppo_eval_episodes=1, output_dir="unused")
    values.update(overrides)
    return ExperimentConfig(**values)


def _ind(genome_id, fitness, valid):
    return Individual(genome_id, None, np.zeros(25, dtype=int), fitness, valid)


def _old_key(ind):
    return ind.fitness


def test_a_valid_genome_ranks_above_every_invalid_one_even_below_the_sentinel():
    population = [_ind(0, -10.0, False), _ind(1, -25.0, True), _ind(2, -10.0, False), _ind(3, 0.5, True)]
    ranked = sorted(population, key=selection_key, reverse=True)
    assert [i.genome_id for i in ranked] == [3, 1, 0, 2]
    # the old key would have put the invalid sentinels above the valid -25
    assert [i.genome_id for i in sorted(population, key=_old_key, reverse=True)] == [3, 0, 2, 1]


def test_ties_keep_the_existing_rule_incumbents_first_then_eval_order():
    population = [_ind(0, 1.0, True), _ind(1, 2.0, True), _ind(2, 1.0, True), _ind(3, -10.0, False),
                  _ind(4, 1.0, True), _ind(5, -10.0, False)]
    ranked = sorted(population, key=selection_key, reverse=True)
    assert [i.genome_id for i in ranked] == [1, 0, 2, 4, 3, 5]


@pytest.mark.parametrize("seed", range(20))
def test_new_key_equals_old_key_whenever_no_valid_fitness_is_at_or_below_the_sentinel(seed):
    rng = np.random.default_rng(seed)
    population = []
    for index in range(30):
        valid = bool(rng.random() < 0.6)
        fitness = float(rng.choice([1.0, 2.0, rng.normal(0, 3)])) if valid else -10.0
        fitness = max(fitness, -9.999) if valid else fitness
        population.append(_ind(index, fitness, valid))
    for mu in (1, 5, 15, 30):
        old = [i.genome_id for i in sorted(population, key=_old_key, reverse=True)[:mu]]
        new = [i.genome_id for i in sorted(population, key=selection_key, reverse=True)[:mu]]
        assert old == new


class _ScriptedEncoder(DirectEncoder):
    """Genome i decodes to a distinct body; validity and fitness come from a script."""

    def random_genome(self, rng):
        rng.random()
        return np.zeros(25, dtype=int)

    def mutate(self, genome, rng):
        rng.random()
        return genome.copy()


def test_selection_inside_the_run_keeps_a_valid_body_scored_below_the_sentinel():
    run = EvolutionRun(_ScriptedEncoder(factors=_factors()), _config(population_size=2, offspring_size=2,
                                                                      eval_budget=4), valid_first=True)
    batch = run.propose()
    run.tell(list(zip([c.eval_index for c in batch], [
        EvalResult(-10.0, False, "disconnected", 0.0, "h0"), EvalResult(-40.0, True, None, 0.0, "h1")])))
    batch = run.propose()  # generation 1: both survivors are parents
    run.tell(list(zip([c.eval_index for c in batch], [
        EvalResult(-10.0, False, "disconnected", 0.0, "h2"), EvalResult(-10.0, False, "x", 0.0, "h3")])))
    survivors = sorted(run.population, key=selection_key, reverse=True)[:2]
    assert survivors[0].valid and survivors[0].fitness == -40.0
    assert [r["best_fitness_so_far"] for r in run.tracker.records] == [None, -40.0, -40.0, -40.0]
    # the stored fitness of an invalid genome is still the sentinel
    assert all(r["fitness"] == -10.0 for r in run.tracker.records if not r["valid"])
    assert batch[0].generation == 1


class _AlwaysSameGenomeDirectEncoder(DirectEncoder):
    def random_genome(self, rng):
        return np.zeros(self.genome_length(), dtype=int)

    def mutate(self, genome, rng):
        return genome.copy()


def _walker_body_evaluator(body, **kwargs):
    """A deterministic K=2 stand-in with per-seed values and a nonzero wall time."""
    result = evaluate_body_surrogate(body, task=kwargs["task"], seed=kwargs["seed"])
    return EvalResult(result.fitness, result.valid, result.reason, 7.5, result.body_hash,
                      per_seed_fitness=[result.fitness - 1.0, result.fitness], per_seed_completed=[True, True],
                      aggregation="max", policy_paths=[], training_log_paths=[])


def test_a_cache_hit_consumes_a_slot_returns_stored_values_exactly_and_has_zero_wall_time():
    encoder = _AlwaysSameGenomeDirectEncoder(factors=_factors())
    result = run_ea(encoder, _walker_body_evaluator, _config(cache_enabled=True, eval_budget=6))
    assert result.evaluations_used == 6 and len(result.records) == 6
    first, hits = result.records[0], [r for r in result.records if r["cache_hit"]]
    assert not first["cache_hit"] and first["wall_clock_s"] == 7.5
    assert len(hits) == 5
    for record in hits:
        assert record["fitness"] == first["fitness"]
        assert record["per_seed_fitness"] == first["per_seed_fitness"]
        assert record["valid"] == first["valid"]
        assert record["wall_clock_s"] == 0.0


def test_cache_off_keeps_the_evaluator_wall_time_on_every_record():
    encoder = _AlwaysSameGenomeDirectEncoder(factors=_factors())
    result = run_ea(encoder, _walker_body_evaluator, _config(cache_enabled=False, eval_budget=6))
    assert all(not r["cache_hit"] and r["wall_clock_s"] == 7.5 for r in result.records)


@pytest.mark.parametrize("valid_first, expected", [(False, 0), (True, 1)])
def test_sentinel_tie_keeps_legacy_order_and_uses_valid_first_in_a3(valid_first, expected):
    config = _config(population_size=2, offspring_size=1, eval_budget=4)
    run = EvolutionRun(_ScriptedEncoder(factors=_factors()), config, valid_first=valid_first)
    batch = run.propose()
    run.tell(list(zip([c.eval_index for c in batch], [
        EvalResult(-10.0, False, "disconnected", 0.0, "h0"),
        EvalResult(-10.0, True, None, 0.0, "h1")])))
    restored = EvolutionRun.from_state(run.encoder, config, run.get_state(), valid_first=valid_first)
    assert sorted(restored.population, key=restored.selection_key, reverse=True)[0].genome_id == expected
