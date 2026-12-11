"""LAB2-W2: a one-wave calibration journal is measured over its whole makespan; multi-wave journals are unchanged."""
import json

import pytest

from evodevo.extension import a3_headroom


def _campaign(tmp_path, rows, workers=4):
    run = {"arm": "nca", "task": "Pusher-v0", "seed": 9029, "config": {"ppo_timesteps": 1_000_000}}
    plan = {"phases": [{"task": "Pusher-v0", "runs": [run], "ppo_timesteps": 1_000_000, "ppo_seeds": 1,
                        "ppo_seed_aggregation": "max", "timeout_s": 1e6}]}
    manifest = {"plan": plan, "worker_slots": {"slots": [{"slot": i} for i in range(workers)]}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    lines = [json.dumps({"run_key": "nca/Pusher-v0/seed_9029", "eval_index": i, "ppo_k": 0, "cpu_s": wall,
                         "result": {"completed": True, "wall_clock_s": wall, "started_at": began,
                                    "finished_at": began + wall}}) for i, (began, wall) in enumerate(rows)]
    (tmp_path / "journal.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tmp_path


def test_single_wave_with_close_finishes_is_measured(tmp_path):
    rows = [(1000.0 + i, 7600.0 + 10 * i) for i in range(8)]  # all end within the last 10 % of the makespan
    cell = a3_headroom.journal_cells(_campaign(tmp_path, rows, 8), "Pusher-v0", "main", 8)["Pusher-v0|5"]
    assert cell["trainings"] == 8
    assert cell["mean"] == pytest.approx(sum(w for _b, w in rows) / 8, abs=0.1)
    makespan = max(b + w for b, w in rows) - min(b for b, _w in rows)
    assert cell["trainings_per_day"] == pytest.approx(round(8 / makespan * 86400, 1))


def test_multi_wave_keeps_the_steady_window(tmp_path):
    rows = [(1000.0 + 100 * (i // 2) * 0 + (i // 2) * 1000.0, 1000.0) for i in range(12)]  # 6 waves of 2
    cell = a3_headroom.journal_cells(_campaign(tmp_path, rows, 2), "Pusher-v0", "main", 2)["Pusher-v0|5"]
    left, right = 1000.0, 7000.0
    span = right - left
    lo, hi = left + a3_headroom.STEADY_FROM * span, left + a3_headroom.STEADY_TO * span
    count = sum(lo <= b + w <= hi for b, w in rows)
    assert cell["trainings_per_day"] == pytest.approx(round(count / (hi - lo) * 86400, 1))