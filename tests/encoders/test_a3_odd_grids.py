"""Amendment 3 (I4): every arm decodes, validates, mutates and is measured on
odd N x N grids (N = 5, 7, 9, 11); rule_based stays translation-equivariant
and NCA stays bounded at 7x7. Decode-only (no physics)."""
import random as _global_random

import numpy as np
import pytest

from evodevo.analysis.windowed_readout import windowed_body_at
from evodevo.core.factors import ExperimentFactors
from evodevo.core.initial_conditions import CenterSeed
from evodevo.core.materials import EMPTY, N_MATERIALS, SOFT
from evodevo.encoders import get_encoder
from evodevo.encoders.nca import NCAEncoder
from evodevo.encoders.rule_based._rules.genome import sample_developmental_rules
from evodevo.encoders.rule_based._rules.interpreter import develop_rules
from evodevo.encoders.rule_based.resolved_config import PRIMARY as RB_PRIMARY
from evodevo.morphology.connectivity import get_full_connectivity, largest_component_size
from evodevo.morphology.metrics import body_hash, body_metrics
from evodevo.morphology.validate import validate_body, validation_kwargs

GRIDS = (5, 7, 9, 11)
ARMS = ("direct", "nca", "rule_based")


def _encoder(arm, n, dev_steps=30):
    factors = ExperimentFactors(dev_steps=dev_steps, init_condition="center_seed", seed=0,
                                hidden_channels=0)
    kwargs = {}
    if arm == "nca":
        kwargs = dict(readout_window=10)
    if arm == "rule_based":
        kwargs = dict(readout_mode="mode_of_window", readout_window=6,
                      conflict_resolution=RB_PRIMARY.conflict_resolution)
    return get_encoder(arm, factors=factors, grid_shape=(n, n), **kwargs)


# --- centre seed ---------------------------------------------------------------

@pytest.mark.parametrize("n", GRIDS)
def test_centre_seed_is_at_the_centre_cell(n):
    c = (n - 1) // 2
    grid = CenterSeed().as_discrete_grid((n, n))
    assert grid.shape == (n, n) and grid[c, c] == SOFT and int((grid != EMPTY).sum()) == 1
    state = CenterSeed().as_state_tensor((n, n), N_MATERIALS)
    assert np.array_equal(np.argmax(state, axis=-1), grid)
    # the rule interpreter's own default seed agrees
    _global_random.seed(0)
    genome = sample_developmental_rules()
    assert np.array_equal(develop_rules(genome, shape=(n, n), iterations=0), grid)


# --- decode / validate / mutate / metrics per N ----------------------------------

@pytest.mark.parametrize("n", GRIDS)
@pytest.mark.parametrize("arm", ARMS)
def test_decode_validate_mutate_and_metrics_have_the_n_by_n_shape(arm, n):
    encoder = _encoder(arm, n)
    rng = np.random.default_rng(n)
    valid = 0
    for _ in range(400 if arm == "direct" else 25 if arm == "nca" else 10):
        genome = encoder.random_genome(rng)
        child = encoder.mutate(genome, rng)
        for g in (genome, child):
            body = encoder.decode(g)
            assert body.shape == (n, n) and np.issubdtype(body.dtype, np.integer)
            assert set(np.unique(body)) <= set(range(N_MATERIALS))
            result = validate_body(body, grid_shape=(n, n))
            assert not any("shape" in r for r in result.reasons)
            valid += result.valid
            # the earlier fixed-5x5 validation refused every non-5x5 body
            if n != 5:
                assert not validate_body(body).valid
            metrics = body_metrics(body)
            assert metrics["occupied_count"] + metrics["empty_count"] == n * n
            assert 0.0 <= metrics["horizontal_symmetry_score"] <= 1.0
            assert 0.0 <= metrics["vertical_symmetry_score"] <= 1.0
            assert metrics["largest_component_size"] <= metrics["occupied_count"]
            # genome serialization round trip decodes to the same N x N body
            assert np.array_equal(encoder.decode(encoder.deserialize_genome(encoder.serialize_genome(g))), body)
    if arm == "direct" and n == 5:
        assert valid > 0  # ~2.3% of random direct genomes are valid at 5x5 (I3); far fewer at 7x7+


@pytest.mark.parametrize("n", GRIDS)
def test_direct_genome_length_is_n_squared(n):
    encoder = _encoder("direct", n)
    assert encoder.genome_length() == n * n
    genome = encoder.random_genome(np.random.default_rng(0))
    assert genome.shape == (n * n,)
    assert np.array_equal(encoder.decode(genome), genome.reshape(n, n))
    assert encoder.mutate(genome, np.random.default_rng(1)).shape == (n * n,)


@pytest.mark.parametrize("n", GRIDS)
def test_nca_has_501_parameters_at_every_grid(n):
    encoder = _encoder("nca", n)
    assert encoder.genome_length() == 501
    assert encoder.input_dim == 25 and encoder.channels == 5


@pytest.mark.parametrize("n", GRIDS)
def test_nca_perception_zero_pads_over_n_by_n(n):
    encoder = _encoder("nca", n)
    state = np.random.default_rng(n).normal(size=(n, n, encoder.channels))
    p = encoder._perceive(state)
    c = encoder.channels
    assert p.shape == (n, n, 5 * c)
    assert np.array_equal(p[..., :c], state)
    # blocks: up, down, left, right neighbours; zero beyond the edge
    assert np.array_equal(p[1:, :, c:2 * c], state[:-1]) and not p[0, :, c:2 * c].any()
    assert np.array_equal(p[:-1, :, 2 * c:3 * c], state[1:]) and not p[-1, :, 2 * c:3 * c].any()
    assert np.array_equal(p[:, 1:, 3 * c:4 * c], state[:, :-1]) and not p[:, 0, 3 * c:4 * c].any()
    assert np.array_equal(p[:, :-1, 4 * c:], state[:, 1:]) and not p[:, -1, 4 * c:].any()


@pytest.mark.parametrize("n", GRIDS)
def test_rule_based_readout_window_uses_the_n_by_n_grid(n):
    encoder = _encoder("rule_based", n)
    genome = encoder.random_genome(np.random.default_rng(0))
    trajectory = encoder.develop_trajectory(genome)
    assert all(b.shape == (n, n) for b in trajectory)
    assert np.array_equal(encoder.decode(genome),
                          windowed_body_at(trajectory, encoder.developmental_iterations, 6,
                                           validity_aware=True, grid_shape=(n, n)))


@pytest.mark.parametrize("n", GRIDS)
def test_validator_and_connectivity_on_n_by_n(n):
    body = np.zeros((n, n), dtype=int)
    c = (n - 1) // 2
    body[c, :] = 3  # a horizontal actuator bar through the centre: valid
    assert validate_body(body, grid_shape=(n, n)).valid
    assert largest_component_size(body != EMPTY) == n
    edges = get_full_connectivity(body)
    assert edges.shape == (2, n - 1)
    split = body.copy()
    split[c, c] = EMPTY  # breaks the bar in two
    assert "connected component" in validate_body(split, grid_shape=(n, n)).reasons[0]
    tiny = np.zeros((n, n), dtype=int)
    tiny[0, 0:2] = 3
    assert validate_body(tiny, grid_shape=(n, n), min_voxels=3).valid is False
    assert validate_body(tiny, grid_shape=(n, n), min_voxels=2).valid is True


def test_own_grid_shape_accepts_only_odd_square_grids():
    from evodevo.morphology.validate import own_grid_shape
    for n in GRIDS:
        assert own_grid_shape(np.zeros((n, n), dtype=int)) == (n, n)
    for shape in [(6, 6), (3, 3), (5, 7), (25,), (5, 5, 1), (10, 10)]:
        assert own_grid_shape(np.zeros(shape, dtype=int)) == (5, 5)
    assert not validate_body(np.zeros((6, 6), dtype=int), grid_shape=own_grid_shape(np.zeros((6, 6)))).valid


def test_validation_kwargs_reads_grid_and_thresholds_from_the_config():
    class C:
        grid_shape = [7, 7]
        min_voxels = 3
        min_actuators = 1
    assert validation_kwargs(C()) == {"grid_shape": (7, 7), "min_voxels": 3, "min_actuators": 1}
    assert validation_kwargs(object()) == {"grid_shape": (5, 5), "min_voxels": 3, "min_actuators": 1}


@pytest.mark.parametrize("n", GRIDS)
def test_body_hash_distinguishes_grids(n):
    a = np.zeros((n, n), dtype=int)
    b = np.zeros((n + 2, n + 2), dtype=int)
    assert body_hash(a) != body_hash(b)
    assert body_hash(a) == body_hash(np.zeros((n, n), dtype=int))


@pytest.mark.parametrize("n", (7, 9, 11))
def test_static_visualization_draws_an_n_by_n_body(n, tmp_path):
    import matplotlib
    matplotlib.use("Agg")
    from evodevo.visualization.morphology import plot_body
    body = np.zeros((n, n), dtype=int)
    body[(n - 1) // 2, :] = 3
    axes = plot_body(body, title=f"{n}x{n}")
    path = tmp_path / "b.png"
    axes.figure.savefig(path)
    assert path.stat().st_size > 0


# --- rule_based translation-equivariance at 7x7 -----------------------------------

def _rule_genome(rng, position_predicate):
    _global_random.seed(int(rng.integers(0, 2**31 - 1)))
    return sample_developmental_rules(position_predicate=position_predicate)


@pytest.mark.parametrize("iterations", [1, 5])
@pytest.mark.parametrize("shift", [(1, 0), (0, 1), (3, 2)])
def test_rule_based_is_translation_equivariant_at_7x7(iterations, shift):
    """D(translate(s)) == translate(D(s)) on the 7x7 torus, for the deployed
    position_predicate ("disabled") and conflict rule -- the R3 test of
    analysis/rule_based_locality_study.py, at 7x7."""
    rng = np.random.default_rng(7)
    weights = np.array([0.5, 0.125, 0.125, 0.125, 0.125])
    for _ in range(150):
        genome = _rule_genome(rng, "disabled")
        s = rng.choice(N_MATERIALS, size=(7, 7), p=weights).astype(int)
        moved = np.roll(s, shift, axis=(0, 1))
        kwargs = dict(shape=(7, 7), iterations=iterations, boundary="toroidal",
                      conflict_resolution=RB_PRIMARY.conflict_resolution)
        assert np.array_equal(develop_rules(genome, initial_grid=moved, **kwargs),
                              np.roll(develop_rules(genome, initial_grid=s, **kwargs), shift, axis=(0, 1)))


def test_the_equivariance_check_has_power_at_7x7():
    """POSITION conditions read absolute coordinates, so enabling them must
    break equivariance somewhere -- otherwise the test above proves nothing."""
    rng = np.random.default_rng(7)
    weights = np.array([0.5, 0.125, 0.125, 0.125, 0.125])
    failures = 0
    for _ in range(300):
        genome = _rule_genome(rng, "enabled")
        s = rng.choice(N_MATERIALS, size=(7, 7), p=weights).astype(int)
        kwargs = dict(shape=(7, 7), iterations=1, boundary="toroidal",
                      conflict_resolution=RB_PRIMARY.conflict_resolution)
        failures += not np.array_equal(develop_rules(genome, initial_grid=np.roll(s, 1, axis=0), **kwargs),
                                       np.roll(develop_rules(genome, initial_grid=s, **kwargs), 1, axis=0))
    assert failures > 0


def test_rule_based_off_grid_growth_is_discarded_at_7x7():
    """The deployed no_op boundary: growth aimed off the 7x7 grid does nothing,
    exactly as at 5x5 (off-grid category unchanged)."""
    from evodevo.encoders.rule_based._rules.genome import DevelopmentalRuleGenome
    from evodevo.encoders.rule_based._rules.types import (ActionType, ConditionType, DevelopmentalRule,
                                                          Direction, VoxelState)
    grow_up = DevelopmentalRuleGenome([
        DevelopmentalRule(condition_type=ConditionType.CELL_TYPE, condition_params={"state": VoxelState.SOFT},
                          action_type=ActionType.GROW_DIRECTIONAL,
                          action_params={"direction": Direction.UP, "voxel_type": VoxelState.SOFT}),
        DevelopmentalRule(condition_type=ConditionType.CELL_TYPE, condition_params={"state": VoxelState.EMPTY},
                          action_type=ActionType.SET_EMPTY, action_params={}),
    ])
    body = develop_rules(grow_up, shape=(7, 7), iterations=20)
    assert body.shape == (7, 7)
    # the seed at (3, 3) grows up to row 0 and stops at the edge: rows 0..3 of column 3
    assert (body[:4, 3] == SOFT).all() and int((body != EMPTY).sum()) == 4


# --- NCA boundedness at 7x7 ------------------------------------------------------

@pytest.mark.parametrize("init_condition", ["center_seed", "full_nonsymmetric"])
def test_nca_bounded_leaky_state_stays_within_bound_at_7x7(init_condition):
    state_bound = 5.0
    encoder = NCAEncoder(factors=ExperimentFactors(dev_steps=100, init_condition=init_condition, seed=0,
                                                   hidden_channels=0),
                         grid_shape=(7, 7), update_rule="bounded_leaky", state_bound=state_bound)
    limit = max(np.max(np.abs(encoder._initial_state)), state_bound) + 1e-9
    rng = np.random.default_rng(0)
    for _ in range(200):
        genome = rng.normal(scale=rng.choice([0.01, 1.0, 50.0, 500.0]), size=encoder.genome_length())
        w1, b1, w2, b2 = encoder._unpack(genome)
        state = encoder._initial_state.copy()
        assert state.shape == (7, 7, encoder.channels)
        for _ in range(encoder.dev_steps):
            state = encoder._step(state, w1, b1, w2, b2)
            assert np.max(np.abs(state)) <= limit
