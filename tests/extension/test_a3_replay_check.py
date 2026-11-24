"""Frozen fixture loader is portable and requires no PPO/physics."""
import json
import sys
from types import SimpleNamespace

import pytest

from evodevo.extension.replay_check import FIXTURE, load_fixture


def test_frozen_reference_loads_exact_seed_fitness_and_generation_coverage():
    entries = load_fixture()
    walker = load_fixture(subset="walker")
    assert len(entries) == 4 and len(walker) == 3
    assert any(e["generation"] == 0 for e in walker)
    assert any(e["generation"] == e["last_generation"] for e in walker)
    assert all(len(e["ppo_seeds"]) == 1 and e["timesteps"] == 1000000 for e in walker)
    up, = [e for e in entries if e["task"] == "UpStepper-v0"]
    assert len(up["ppo_seeds"]) == 2 and up["timesteps"] == 1200000
    assert up["ppo_seeds"][0] == up["run_seed"]
    assert up["per_seed_fitness_repr"] == ['0.6954235952330237', '0.7030023413499293']


@pytest.mark.parametrize("change,match", [
    (lambda r: r.update(format="unknown"), "original-campaign"),
    (lambda r: r["evaluations"].pop(), "four distinct"),
    (lambda r: r["evaluations"][0].update(cache_hit=True), "valid, uncached"),
    (lambda r: r["evaluations"][0].update(ppo_seeds=[5]), "seed derivation"),
    (lambda r: r["evaluations"][0].update(per_seed_fitness_repr=["7.3"]), "float repr"),
    (lambda r: r["evaluations"][0]["source"].update(sha256="no"), "source provenance"),
    (lambda r: r["evaluations"][0]["body"][0].__setitem__(0, 1), "decode"),
])
def test_corrupt_fixture_is_refused(tmp_path, change, match):
    record = json.loads(FIXTURE.read_text())
    change(record)
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match=match):
        load_fixture(path)


@pytest.mark.parametrize("failed", [False, True])
def test_replay_dispatches_exact_worker_tasks_and_reports_per_seed_difference(tmp_path, monkeypatch, failed):
    from evodevo.evaluation import ppo_runner
    from evodevo.extension.replay_check import replay_check
    entries = load_fixture()
    references = {e["id"]: e for e in entries}
    seen = []

    def evaluate(task):
        reference = references[task.run_key]
        assert task.seed == reference["ppo_seeds"][task.ppo_k]
        assert task.timesteps == reference["timesteps"]
        assert task.eval_index == reference["eval_index"]
        assert task.eval_episodes == reference["eval_episodes"]
        assert task.artifact_dir is None
        seen.append(task)
        value = reference["per_seed_fitness"][task.ppo_k]
        if task.ppo_k == 1:
            value += 0.125
        return SimpleNamespace(fitness=None if failed else value, completed=not failed,
                               reason="test failure" if failed else None)

    monkeypatch.setattr(ppo_runner, "evaluate_ppo_task", evaluate)
    thread_counts = {}
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        set_num_threads=lambda n: thread_counts.update(intra=n),
        set_num_interop_threads=lambda n: thread_counts.update(inter=n),
        get_num_threads=lambda: thread_counts["intra"],
        get_num_interop_threads=lambda: thread_counts["inter"]))
    out = tmp_path / "replay.json"
    assert replay_check(out) == int(failed)
    assert len(seen) == 5  # three K=1 plus one K=2, all trained afresh
    record = json.loads(out.read_text())
    assert thread_counts == {"intra": 1, "inter": 1}
    assert [e["status"] for e in record["evaluations"]] == (
        ["DIFFERENT"] * 4 if failed else ["IDENTICAL", "IDENTICAL", "IDENTICAL", "DIFFERENT"])
    assert record["evaluations"][-1]["largest_absolute_difference"] == (None if failed else 0.125)
