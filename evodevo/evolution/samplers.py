"""Pipeline-level proposal samplers (Amendment 3 section 2: the direct_v arm).

A sampler decides WHICH genomes the EA proposes; it never changes an encoder.
The encoder contract stays true for every encoder: ``decode`` never decides
validity and ``mutate`` never loops. The only sampler is ``validity_filter``,
registered for exactly one arm, ``direct_v``:

- genome, ``decode``, ``random_genome`` and ``mutate`` are the direct encoder's,
  unchanged (P(EMPTY) = 0.6, each other material 0.1, per-cell redraw with the
  configured ``mutation_rate``; 0.1535 at 5x5);
- generation 0 keeps the first ``population_size`` valid random genomes;
- an invalid child is discarded and the same parent is mutated again; after
  ``child_max_tries`` failures a new parent is drawn uniformly from the
  survivors (the pipeline's existing parent rule) and the search continues;
- validity is the shared ``morphology.validate.validate_body`` (at least
  ``min_voxels`` non-empty cells, one 4-connected component -- the shared
  connectivity check -- and at least ``min_actuators`` actuators).

Discarded draws are never simulated, never logged as evaluations and never
consume budget; every proposed candidate is a valid body. Their counts are
attached to the evaluation that follows them (``rejected_draws``,
``parent_repicks``) and summarised per run (``sampler_summary``).

The run's random stream is its own: ``arm_rng(run_seed, arm)`` derives it from
the run seed and the arm name, so no other arm's stream changes, while PPO
seeds keep the shared ``ppo_seed(run_seed, k)`` scheme.

This module imports neither evogym nor any learning library.
"""
from __future__ import annotations

import hashlib
from typing import List, Optional

import numpy as np

from evodevo.core.materials import ACTUATORS
from evodevo.morphology.validate import is_connected, validate_body

VALIDITY_FILTER = "validity_filter"
SAMPLER_KINDS = (VALIDITY_FILTER,)
GEN0_REJECTION, GEN0_EVOGYM = "rejection", "evogym"
GEN0_SAMPLERS = (GEN0_REJECTION, GEN0_EVOGYM)
SAMPLER_FIELDS = ("kind", "child_max_tries", "gen0_max_draws_per_valid", "gen0_sampler")

DIRECT_V = "direct_v"
# The registered block (AMENDMENT_3 section 2; the I3 prompt). gen0_sampler may
# instead be "evogym", but only by the fitness-blind grid-study rule (E4).
DIRECT_V_SAMPLER = {
    "kind": VALIDITY_FILTER,
    "child_max_tries": 10_000,
    "gen0_max_draws_per_valid": 10_000_000,
    "gen0_sampler": GEN0_REJECTION,
}
# Arm registry: an arm id -> its base encoder and its registered sampler block.
SAMPLER_ARMS = {DIRECT_V: {"encoder": "direct", "variant": "v", "sampler": DIRECT_V_SAMPLER}}

# Hard stop for one child: after this many parent re-picks (that is,
# MAX_PARENT_REPICKS * child_max_tries discarded draws for one slot) the run
# fails loudly instead of looping forever. Not reachable in practice at 5x5:
# mutate() leaves every cell unchanged with probability >= (1 - p)^25 = 0.0155
# at p = 0.1535, and an unchanged child of a valid parent is valid, so one
# parent fails 10,000 tries with probability below 0.9845^10000 < 1e-67.
# On an N x N grid the same bound is (1 - p)^(N^2) per try, for the grid's
# own p (Amendment 3: from the grid decision record); it is only a floor,
# since most mutated children of a valid parent are valid.
MAX_PARENT_REPICKS = 1_000

# EvoGym's default relative voxel weights in sample_robot (pd = get_uniform(5),
# then pd[0] = 0.6): empty 0.6, each other material 0.2, i.e. P(EMPTY) = 0.6 / 1.4 = 3/7
# (0.4286). AMENDMENT_3 section 3 (E4) states 0.375; that figure is an arithmetic
# slip in the amendment text (reported in docs/campaign_prep/a3/reports/I3.md).
EVOGYM_DEFAULT_PD = (0.6, 0.2, 0.2, 0.2, 0.2)

# Domain tag of the per-arm stream (see arm_stream_entropy).
STREAM_TAG = "evodevo/a3/arm-stream/"


class SamplerConfigError(ValueError):
    """A sampler block that is incomplete, unknown or used by an arm that may not have one."""


class SamplerExhausted(RuntimeError):
    """A hard cap was reached: no valid genome could be found within the caps."""


def normalize_sampler(block) -> dict:
    """The sampler block validated, with exactly the keys in ``SAMPLER_FIELDS``."""
    if not isinstance(block, dict):
        raise SamplerConfigError(f"sampler must be a mapping, got {type(block).__name__}")
    unknown = sorted(set(block) - set(SAMPLER_FIELDS))
    missing = [key for key in SAMPLER_FIELDS if key not in block]
    if unknown or missing:
        raise SamplerConfigError(f"sampler keys must be exactly {list(SAMPLER_FIELDS)}; "
                                 f"unknown {unknown}, missing {missing}")
    if block["kind"] not in SAMPLER_KINDS:
        raise SamplerConfigError(f"unknown sampler kind {block['kind']!r}; known: {list(SAMPLER_KINDS)}")
    for key in ("child_max_tries", "gen0_max_draws_per_valid"):
        value = block[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise SamplerConfigError(f"sampler.{key} must be an integer >= 1, got {value!r}")
    if block["gen0_sampler"] not in GEN0_SAMPLERS:
        raise SamplerConfigError(f"unknown sampler.gen0_sampler {block['gen0_sampler']!r}; "
                                 f"known: {list(GEN0_SAMPLERS)}")
    return {key: block[key] for key in SAMPLER_FIELDS}


def registered_sampler_problems(arm: str, block) -> list:
    """Why ``block`` is not an allowed sampler block for ``arm`` (empty if it is).

    A sampler arm must carry exactly its registered block; the only permitted
    variation is gen0_sampler, rejection (registered) or evogym (the grid-study
    fallback). Every other arm must carry no sampler block at all."""
    if arm not in SAMPLER_ARMS:
        return [] if block is None else [f"sampler block is allowed only for {sorted(SAMPLER_ARMS)}, not {arm!r}"]
    if block is None:
        return [f"{arm} needs its sampler block {SAMPLER_ARMS[arm]['sampler']}"]
    try:
        normalized = normalize_sampler(block)
    except SamplerConfigError as exc:
        return [f"{arm} sampler: {exc}"]
    registered = SAMPLER_ARMS[arm]["sampler"]
    return [f"{arm} sampler.{key}: {normalized[key]!r} != registered {registered[key]!r}"
            for key in SAMPLER_FIELDS if key != "gen0_sampler" and normalized[key] != registered[key]]


def base_encoder(arm: str) -> Optional[str]:
    """The encoder a sampler arm is built on (None for any other arm)."""
    entry = SAMPLER_ARMS.get(arm)
    return None if entry is None else entry["encoder"]


def _tag_words(arm: str) -> list:
    digest = hashlib.sha256((STREAM_TAG + arm).encode("utf-8")).digest()
    return [int.from_bytes(digest[i:i + 4], "little") for i in range(0, 16, 4)]


def arm_stream_entropy(run_seed: int, arm: str) -> list:
    """SeedSequence entropy of ``arm``'s own EA stream: the run seed followed by
    four 32-bit words of sha256("evodevo/a3/arm-stream/<arm>").

    Every other derivation in the repository seeds numpy with one integer
    below 2**128 or a list of at most three words, that is at most four 32-bit
    words, which SeedSequence zero-pads to its four-word pool. This entropy
    always has at least five words (the four tag words are nonzero for
    direct_v), so it equals no other derivation's input."""
    if isinstance(run_seed, bool) or not isinstance(run_seed, (int, np.integer)) or run_seed < 0:
        raise ValueError(f"run seed must be a non-negative integer, got {run_seed!r}")
    return [int(run_seed)] + _tag_words(arm)


def arm_rng(run_seed: int, arm: str) -> np.random.Generator:
    return np.random.default_rng(np.random.SeedSequence(arm_stream_entropy(run_seed, arm)))


def evogym_draw_body(rng: np.random.Generator, shape, pd=EVOGYM_DEFAULT_PD) -> np.ndarray:
    """One candidate of EvoGym's random-robot sampler, natively.

    Mirrors ``evogym.utils.sample_robot`` and ``evogym.utils.draw`` at
    external/evogym commit f63c649c (evogym/utils.py): every cell is drawn in
    row-major order from the relative weights ``pd`` (default (0.6, 0.2, 0.2,
    0.2, 0.2), P(EMPTY) = 3/7) by inverse-CDF on one uniform variate
    (``rand <= cumulative sum``). EvoGym draws the variate from Python's
    ``random`` module; here it comes from the run's own numpy stream. One call
    is one iteration of sample_robot's ``while`` loop; acceptance is decided by
    the caller (sample_robot accepts ``is_connected and has_actuator``).
    """
    weights = np.asarray(pd, dtype=float)
    weights = weights / weights.sum()
    cumulative = np.cumsum(weights)
    rows, cols = shape
    body = np.zeros((rows, cols), dtype=int)
    for i in range(rows):
        for j in range(cols):
            rand = rng.random()
            index = int(np.searchsorted(cumulative, rand, side="left"))
            body[i, j] = min(index, len(weights) - 1)
    return body


def evogym_accepts(body) -> bool:
    """sample_robot's own acceptance test (connected and has an actuator); it
    does not check the 3-voxel minimum, so the caller also applies validate_body."""
    body = np.asarray(body)
    return bool(is_connected(body) and np.isin(body, list(ACTUATORS)).any())


class ValidityFilterSampler:
    """The ``validity_filter`` sampler (see module docstring)."""

    def __init__(self, encoder, config, arm: str):
        # Structure, arm and encoder are checked here; that the caps equal the
        # registered values is the fairness gate's job (experiments.fairness,
        # run by check_fairness and by every campaign plan with a sampler arm),
        # so tests can exercise the caps with small values.
        if arm not in SAMPLER_ARMS:
            raise SamplerConfigError(f"a sampler block is allowed only for {sorted(SAMPLER_ARMS)}, not {arm!r}")
        if normalize_sampler(config.sampler)["kind"] != SAMPLER_ARMS[arm]["sampler"]["kind"]:
            raise SamplerConfigError(f"{arm} uses the {SAMPLER_ARMS[arm]['sampler']['kind']!r} sampler")
        if encoder.name != SAMPLER_ARMS[arm]["encoder"]:
            raise SamplerConfigError(f"{arm} is built on the {SAMPLER_ARMS[arm]['encoder']!r} encoder, "
                                     f"got {encoder.name!r}")
        if bool(getattr(config, "use_crossover", False)):
            raise SamplerConfigError("the validity_filter sampler does not support crossover")
        block = normalize_sampler(config.sampler)
        self.encoder, self.arm, self.block = encoder, arm, block
        self.child_max_tries = block["child_max_tries"]
        self.gen0_max_draws = block["gen0_max_draws_per_valid"]
        self.gen0_sampler = block["gen0_sampler"]
        self.grid_shape = tuple(config.grid_shape)
        self.min_voxels = int(getattr(config, "min_voxels", 3))
        self.min_actuators = int(getattr(config, "min_actuators", 1))

    def is_valid_body(self, body) -> bool:
        return validate_body(body, grid_shape=self.grid_shape, min_voxels=self.min_voxels,
                             min_actuators=self.min_actuators).valid

    def is_valid(self, genome) -> bool:
        return self.is_valid_body(self.encoder.decode(genome))

    def _info(self, stage: str, rejected: int, repicks: int, gen0_used: Optional[str], fallback: bool) -> dict:
        return {"sampler_kind": self.block["kind"], "sampler_stage": stage,
                "rejected_draws": int(rejected), "parent_repicks": int(repicks),
                "gen0_sampler_used": gen0_used, "gen0_fallback": bool(fallback)}

    def _evogym_genome(self, rng):
        """One EvoGym-sampler candidate as a direct genome, or None if rejected."""
        body = evogym_draw_body(rng, self.grid_shape)
        if not (evogym_accepts(body) and self.is_valid_body(body)):
            return None
        return body.reshape(-1).astype(int)

    def initial(self, rng: np.random.Generator, n: int) -> List[tuple]:
        """The first ``n`` valid random genomes: [(genome, info)].

        Each slot is capped at ``gen0_max_draws_per_valid`` draws. Under
        rejection, reaching the cap switches the rest of generation 0 to the
        EvoGym sampler (``gen0_fallback``); under the EvoGym sampler, reaching
        the cap raises SamplerExhausted."""
        out, mode, fallback = [], self.gen0_sampler, False
        for _slot in range(n):
            rejected = 0     # every discarded draw of this slot
            mode_draws = 0   # discarded draws of this slot under the current mode
            while True:
                if mode_draws >= self.gen0_max_draws:
                    if mode == GEN0_EVOGYM:
                        raise SamplerExhausted(
                            f"{self.arm}: the EvoGym sampler found no valid {self.grid_shape} body in "
                            f"{self.gen0_max_draws} draws")
                    mode, fallback, mode_draws = GEN0_EVOGYM, True, 0
                if mode == GEN0_REJECTION:
                    genome = self.encoder.random_genome(rng)
                    if self.is_valid(genome):
                        break
                else:
                    genome = self._evogym_genome(rng)
                    if genome is not None:
                        break
                rejected += 1
                mode_draws += 1
            out.append((genome, self._info("gen0", rejected, 0, mode, fallback)))
        return out

    def offspring(self, rng: np.random.Generator, survivors: list, n: int) -> List[tuple]:
        """``n`` valid children: [(genome, parent_id, info)]. The parent is drawn
        uniformly from ``survivors`` exactly as the plain EA does."""
        out = []
        for _slot in range(n):
            parent = survivors[rng.integers(0, len(survivors))]
            rejected = repicks = tries = 0
            while True:
                child = self.encoder.mutate(parent.genome, rng)
                if self.is_valid(child):
                    break
                rejected += 1
                tries += 1
                if tries >= self.child_max_tries:
                    repicks += 1
                    if repicks > MAX_PARENT_REPICKS:
                        raise SamplerExhausted(
                            f"{self.arm}: no valid child after {MAX_PARENT_REPICKS} parent re-picks of "
                            f"{self.child_max_tries} tries each")
                    parent = survivors[rng.integers(0, len(survivors))]
                    tries = 0
            out.append((child, parent.genome_id, self._info("offspring", rejected, repicks, None, False)))
        return out


def make_sampler(encoder, config, arm: Optional[str]):
    """The sampler a config asks for, or None (every config without a sampler block)."""
    block = getattr(config, "sampler", None)
    if block is None:
        return None
    if arm is None:
        raise SamplerConfigError("a config with a sampler block needs its arm name (the arm's own RNG "
                                 "stream is derived from it)")
    kind = block.get("kind") if isinstance(block, dict) else None
    if kind == VALIDITY_FILTER:
        return ValidityFilterSampler(encoder, config, arm)
    normalize_sampler(block)  # raises with the reason
    raise SamplerConfigError(f"no sampler implementation for kind {kind!r}")


def sampler_summary(records: list) -> Optional[dict]:
    """Run-level sampler totals from the per-evaluation records (None for a run
    without a sampler). A draw is one proposed genome; an accepted child is an
    offspring evaluation."""
    rows = [r for r in records if r.get("sampler_kind") is not None]
    if not rows:
        return None
    gen0 = [r for r in rows if r["sampler_stage"] == "gen0"]
    children = [r for r in rows if r["sampler_stage"] == "offspring"]
    gen0_rejected = sum(int(r["rejected_draws"]) for r in gen0)
    child_rejected = sum(int(r["rejected_draws"]) for r in children)
    return {
        "sampler_kind": rows[0]["sampler_kind"],
        "total_rejected_draws": gen0_rejected + child_rejected,
        "gen0_rejected_draws": gen0_rejected,
        "offspring_rejected_draws": child_rejected,
        "accepted_gen0": len(gen0),
        "accepted_children": len(children),
        "mean_draws_per_valid_gen0": ((gen0_rejected + len(gen0)) / len(gen0)) if gen0 else None,
        "mean_draws_per_accepted_child": ((child_rejected + len(children)) / len(children)) if children else None,
        "total_parent_repicks": sum(int(r["parent_repicks"]) for r in children),
        "gen0_samplers_used": sorted({r["gen0_sampler_used"] for r in gen0}),
        "gen0_fallback": any(bool(r["gen0_fallback"]) for r in gen0),
    }
