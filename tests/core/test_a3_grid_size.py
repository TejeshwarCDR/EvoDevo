"""Amendment 3 (I4): ExperimentConfig.grid_size -- odd N >= 5, absent from
every legacy config and from its hashed dict."""
import dataclasses

import pytest
import yaml

from evodevo.core.config import ExperimentConfig, check_grid_size


def _config(**changes):
    base = dict(seed=0, encoder="direct", task="Walker-v0", population_size=15, offspring_size=15,
                eval_budget=300, ppo_timesteps=1000, ppo_eval_episodes=1, output_dir="out")
    base.update(changes)
    return ExperimentConfig(**base)


@pytest.mark.parametrize("n", [5, 7, 9, 11, 13])
def test_odd_sizes_of_at_least_five_are_accepted(n):
    assert check_grid_size(n) == n
    config = _config(grid_size=n, grid_shape=(n, n))
    assert config.grid_size == n and tuple(config.grid_shape) == (n, n)


@pytest.mark.parametrize("n", [4, 6, 8, 10, 12])
def test_even_sizes_raise_the_centre_cell_error(n):
    with pytest.raises(ValueError, match="the centre seed needs a centre cell"):
        check_grid_size(n)
    with pytest.raises(ValueError, match="the centre seed needs a centre cell"):
        _config(grid_size=n, grid_shape=(n, n))


@pytest.mark.parametrize("bad", [3, 1, -1, 0, 7.0, "7", True, None])
def test_other_bad_sizes_are_refused(bad):
    with pytest.raises(ValueError):
        check_grid_size(bad)


def test_grid_shape_must_match_grid_size_and_is_never_rewritten():
    with pytest.raises(ValueError, match="does not match grid_size 7"):
        _config(grid_size=7)  # grid_shape left at its (5, 5) default
    with pytest.raises(ValueError, match="does not match grid_size 7"):
        _config(grid_size=7, grid_shape=(7, 9))


def test_legacy_config_has_no_grid_size_key_and_new_one_has_it():
    legacy = _config()
    assert legacy.grid_size is None
    assert "grid_size" not in legacy.to_dict()
    assert legacy.to_dict()["grid_shape"] == [5, 5]
    seven = _config(grid_size=7, grid_shape=(7, 7))
    assert seven.to_dict()["grid_size"] == 7 and seven.to_dict()["grid_shape"] == [7, 7]
    # Explicit 5 is a new config: it is recorded (and therefore hashed).
    assert _config(grid_size=5).to_dict()["grid_size"] == 5


def test_legacy_to_dict_keys_are_exactly_the_pre_i4_keys():
    keys = set(_config().to_dict())
    assert keys == {f.name for f in dataclasses.fields(ExperimentConfig)} - {"sampler", "grid_size"}


def test_grid_size_round_trips_through_yaml(tmp_path):
    path = tmp_path / "c.yaml"
    _config(grid_size=9, grid_shape=(9, 9)).to_yaml(str(path))
    loaded = ExperimentConfig.from_yaml(str(path))
    assert loaded.grid_size == 9 and loaded.grid_shape == (9, 9)
    legacy = tmp_path / "legacy.yaml"
    _config().to_yaml(str(legacy))
    assert "grid_size" not in yaml.safe_load(legacy.read_text())
    assert ExperimentConfig.from_yaml(str(legacy)).grid_size is None


@pytest.mark.parametrize("size", [6, 7])
def test_nonlegacy_shape_requires_explicit_grid_size(size):
    with pytest.raises(ValueError, match="explicit odd grid_size"):
        _config(grid_shape=(size, size))
