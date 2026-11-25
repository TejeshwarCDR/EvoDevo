"""Scientific determinism, legacy parity and decision safety for E5."""
import subprocess
import sys

import numpy as np
import pytest

from evodevo.extension.grid_study import (
    ARMS, _direct_valid_mask, decision_entry, design, make_encoder,
    prior_metrics, run_study,
)
from evodevo.experiments.grid_settings import GridDecisionsError, grid_arm_kwargs
from evodevo.morphology.validate import validate_body


def test_same_seed_produces_same_json_across_serial_and_spawned_workers(tmp_path):
    # Exercise the real CLI import/thread bootstrap as well as multiprocessing.
    for folder, workers in (("first", "1"), ("second", "2")):
        out = tmp_path / folder
        bootstrap = ("import sys; from evodevo.extension.__main__ import main; "
                     "main(sys.argv[1:]); "
                     "assert not {'evogym', 'gymnasium', 'stable_baselines3', 'torch'} & set(sys.modules)")
        subprocess.run([sys.executable, "-c", bootstrap, "amend3", "grid-study",
                        "--sizes", "7,5", "--n", "4", "--seed", "51", "--workers", workers,
                        "--out", str(out), "--decisions", str(out / "decisions.json")], check=True,
                       capture_output=True, text=True)
    left, right = tmp_path / "first", tmp_path / "second"
    for name in ("study.json", "grid_5.json", "grid_7.json", "decisions.json"):
        assert (left / name).read_bytes() == (right / name).read_bytes(), name
    assert (left / "timing.json").exists()
    assert list((left / "figures").glob("*.png"))
    with pytest.raises(GridDecisionsError, match="not deployable"):
        grid_arm_kwargs(7, "direct", "direct", left / "decisions.json")


@pytest.mark.parametrize("size", [5, 7, 9, 11])
def test_batch_direct_rejection_equals_shared_validator(size):
    encoder = make_encoder("direct", size)
    rng = np.random.default_rng(87)
    bodies = [encoder.decode(encoder.random_genome(rng)) for _ in range(200)]
    # Include known accepted, empty, no actuator, too small and disconnected grids.
    for materials in ((3, 1, 2), (), (1, 1, 1), (3,), (3, 0, 0, 1)):
        body = np.zeros((size, size), dtype=int)
        body[0, :len(materials)] = materials
        bodies.append(body)
    batch = np.asarray(bodies)
    assert _direct_valid_mask(batch).tolist() == [validate_body(b, grid_shape=(size, size)).valid for b in bodies]


@pytest.mark.parametrize("size", [5, 7, 11])
def test_incremental_rule_trajectory_and_cycles_equal_legacy_readout(size):
    fast = make_encoder("rule_based", size)
    legacy = make_encoder("rule_based", size)
    legacy.extended_horizon = False
    rng = np.random.default_rng(41)
    for _ in range(6):
        genome = fast.random_genome(rng)
        assert np.array_equal(fast.decode(genome), legacy.decode(genome))
        trajectory = fast.develop_trajectory(genome)
        old = legacy.develop_trajectory(genome)
        assert len(trajectory) == len(old) == 101
        assert all(np.array_equal(a, b) for a, b in zip(trajectory, old))


def test_extended_rule_horizon_reaches_405_without_clipping():
    encoder = make_encoder("rule_based", 7, 405)
    assert encoder.describe()["extended_horizon"] is True
    genome = encoder.random_genome(np.random.default_rng(5))
    assert len(encoder.develop_trajectory(genome)) == 406
    encoder.extended_horizon = False
    with pytest.raises(ValueError, match="iterations must be"):
        encoder.develop_trajectory(genome)


def test_frozen_five_matches_deployed_values_including_full_precision():
    result = {"size": 5, "dev_steps": 100, "status": "PASS", "horizon_study": {}, "arms": {},
              "mutation": {arm: {"mutation_sigma" if arm == "nca" else "mutation_rate":
                                  getattr(make_encoder(arm, 5), "mutation_sigma" if arm == "nca" else "mutation_rate")}
                           for arm in ARMS}}
    entry = decision_entry(result)
    assert entry["mutation"]["direct_v"] == entry["mutation"]["direct"]
    result["mutation"]["direct"]["mutation_rate"] = 0.1535  # rounded value is NOT deployed value
    with pytest.raises(AssertionError):
        decision_entry(result)


def test_full_design_counts_and_smoke_are_explicit():
    full = design(10000)
    assert (full["parents"], full["horizon_n"], full["walks"], full["walk_steps"]) == (2000, 2000, 50, 1000)
    assert not design(200)["full"]


def test_metrics_have_documented_denominators():
    body = np.zeros((5, 5), dtype=int)
    body[2, 1:4] = [3, 1, 3]
    metrics = prior_metrics(body)
    assert metrics["fill"] == pytest.approx(3 / 25)
    assert metrics["compactness"] == 1
    assert metrics["actuator_fraction"] == pytest.approx(2 / 25)
    assert metrics["actuator_fraction_occupied"] == pytest.approx(2 / 3)
    assert metrics["left_right_symmetry"] == metrics["top_bottom_symmetry"] == 1
    assert not metrics["outer_ring"]


def test_cli_rejects_even_size_before_writing(tmp_path):
    with pytest.raises(ValueError, match="distinct members"):
        run_study([10], 200, 0, tmp_path, tmp_path / "decisions.json")
