"""Fitness-blind checks of the direct_v validity filter (Amendment 3 section 2; I3).

1. Generation-0 distribution: material frequencies of ``n_gen0`` direct_v
   generation-0 bodies (the sampler's own rejection path) against direct
   genomes conditioned on validity (``n_filter`` plain direct draws, invalid
   ones dropped). Reports the largest absolute frequency difference, overall
   and per (cell, material).
2. Accepted children: from ``n_parents`` valid parents (direct_v generation-0
   bodies), one accepted child each through the sampler's offspring rule.
   Reports the mean and median changed cells (Hamming distance over the grid),
   the neutral share (0 changed cells), the share of rejected draws, parent
   re-picks, and for reference the unfiltered direct child (one mutate() of the
   same parents, valid or not).

No PPO, no evogym. Run: ``python -m evodevo.analysis.direct_v_sampler``.
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from evodevo.core.config import ExperimentConfig
from evodevo.core.factors import ExperimentFactors
from evodevo.core.materials import MATERIAL_NAMES, N_MATERIALS
from evodevo.encoders.direct import DirectEncoder
from evodevo.evolution.eval_bookkeeping import Individual
from evodevo.evolution.samplers import DIRECT_V, DIRECT_V_SAMPLER, ValidityFilterSampler

# 5x5 calibrated direct mutation rate (results/mutation/mutation_calibration_raw.json).
CALIBRATED_DIRECT_RATE_5X5 = 0.15353558052434457
# Analysis streams, kept apart from every run stream (run seeds are 0-9).
SEED_GEN0, SEED_FILTER, SEED_PARENTS, SEED_CHILDREN = 910_001, 910_002, 910_003, 910_004


def _encoder(mutation_rate: float, grid_shape=(5, 5)) -> DirectEncoder:
    factors = ExperimentFactors(dev_steps=100, init_condition="center_seed", seed=0)
    return DirectEncoder(factors=factors, grid_shape=grid_shape, mutation_rate=mutation_rate)


def _sampler(encoder, grid_shape=(5, 5)) -> ValidityFilterSampler:
    config = ExperimentConfig(seed=0, encoder="direct", task="Walker-v0", population_size=15, offspring_size=15,
                              eval_budget=300, ppo_timesteps=1, ppo_eval_episodes=1, output_dir="unused",
                              grid_shape=tuple(grid_shape), sampler=dict(DIRECT_V_SAMPLER))
    return ValidityFilterSampler(encoder, config, DIRECT_V)


def _frequencies(bodies: np.ndarray) -> tuple:
    """(overall material frequency [5], per-cell material frequency [cells, 5])."""
    flat = bodies.reshape(len(bodies), -1)
    overall = np.array([(flat == m).mean() for m in range(N_MATERIALS)])
    per_cell = np.stack([(flat == m).mean(axis=0) for m in range(N_MATERIALS)], axis=1)
    return overall, per_cell


def gen0_distribution(n_gen0: int = 2000, n_filter: int = 200_000, mutation_rate=CALIBRATED_DIRECT_RATE_5X5) -> dict:
    encoder = _encoder(mutation_rate)
    sampler = _sampler(encoder)
    accepted = sampler.initial(np.random.default_rng(SEED_GEN0), n_gen0)
    sampled = np.stack([encoder.decode(genome) for genome, _info in accepted])
    rejected = sum(info["rejected_draws"] for _genome, info in accepted)

    rng = np.random.default_rng(SEED_FILTER)
    kept = []
    for _ in range(n_filter):
        genome = encoder.random_genome(rng)
        if sampler.is_valid(genome):
            kept.append(encoder.decode(genome))
    reference = np.stack(kept)

    overall_s, cell_s = _frequencies(sampled)
    overall_r, cell_r = _frequencies(reference)
    diff = np.abs(overall_s - overall_r)
    cell_diff = np.abs(cell_s - cell_r)
    worst = int(np.argmax(diff))
    cell_index, cell_material = np.unravel_index(int(np.argmax(cell_diff)), cell_diff.shape)
    # Scale of the difference expected from sampling alone: per-body material
    # shares are averaged, so the standard error comes from their spread.
    shares_s = np.stack([(sampled.reshape(len(sampled), -1) == m).mean(axis=1) for m in range(N_MATERIALS)], 1)
    shares_r = np.stack([(reference.reshape(len(reference), -1) == m).mean(axis=1) for m in range(N_MATERIALS)], 1)
    se = np.sqrt(shares_s.var(axis=0, ddof=1) / len(shares_s) + shares_r.var(axis=0, ddof=1) / len(shares_r))
    return {
        "n_direct_v_gen0": len(sampled), "direct_v_draws": rejected + len(sampled),
        "direct_v_draws_per_valid": (rejected + len(sampled)) / len(sampled),
        "n_filter_draws": n_filter, "n_filter_valid": len(reference),
        "filter_validity_rate": len(reference) / n_filter,
        "materials": list(MATERIAL_NAMES),
        "freq_direct_v_gen0": overall_s.round(5).tolist(), "freq_direct_valid": overall_r.round(5).tolist(),
        "abs_diff": diff.round(5).tolist(), "se_of_diff": se.round(5).tolist(),
        "largest_abs_diff": float(diff[worst]), "largest_abs_diff_material": MATERIAL_NAMES[worst],
        "largest_abs_diff_in_se": float(diff[worst] / se[worst]),
        "largest_abs_diff_any_cell_material": float(cell_diff.max()),
        "largest_cell": [int(cell_index // 5), int(cell_index % 5)],
        "largest_cell_material": MATERIAL_NAMES[int(cell_material)],
    }


def accepted_children(n_parents: int = 2000, mutation_rate=CALIBRATED_DIRECT_RATE_5X5) -> dict:
    encoder = _encoder(mutation_rate)
    sampler = _sampler(encoder)
    parents = [Individual(i, None, genome, 0.0, True)
               for i, (genome, _info) in enumerate(sampler.initial(np.random.default_rng(SEED_PARENTS), n_parents))]
    rng = np.random.default_rng(SEED_CHILDREN)
    changed, rejected, repicks, unfiltered = [], 0, 0, []
    for parent in parents:
        # One parent at a time, so a re-pick (if any) returns to the same parent
        # and every child is measured against the parent that produced it.
        (child, parent_id, info), = sampler.offspring(rng, [parent], 1)
        assert parent_id == parent.genome_id and sampler.is_valid(child)
        changed.append(int((encoder.decode(child) != encoder.decode(parent.genome)).sum()))
        rejected += info["rejected_draws"]
        repicks += info["parent_repicks"]
    rng_plain = np.random.default_rng(SEED_CHILDREN + 1)
    for parent in parents:
        plain = encoder.mutate(parent.genome, rng_plain)
        unfiltered.append(int((encoder.decode(plain) != encoder.decode(parent.genome)).sum()))
    changed_arr, plain_arr = np.array(changed), np.array(unfiltered)
    draws = rejected + n_parents
    return {
        "grid": [5, 5], "mutation_rate": mutation_rate, "n_parents": n_parents,
        "mean_changed_cells": float(changed_arr.mean()), "median_changed_cells": float(np.median(changed_arr)),
        "neutral_share": float((changed_arr == 0).mean()),
        "changed_cells_histogram": np.bincount(changed_arr).tolist(),
        "total_draws": draws, "rejected_draws": rejected, "rejected_share": rejected / draws,
        "mean_draws_per_accepted_child": draws / n_parents, "parent_repicks": repicks,
        "unfiltered_mean_changed_cells": float(plain_arr.mean()),
        "unfiltered_median_changed_cells": float(np.median(plain_arr)),
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--n-gen0", type=int, default=2000)
    parser.add_argument("--n-filter", type=int, default=200_000)
    parser.add_argument("--n-parents", type=int, default=2000)
    args = parser.parse_args(argv)
    print(json.dumps({"gen0_distribution": gen0_distribution(args.n_gen0, args.n_filter),
                      "accepted_children": accepted_children(args.n_parents)}, indent=1))


if __name__ == "__main__":
    main()
