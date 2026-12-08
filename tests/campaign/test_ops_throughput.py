"""OPS: throughput measured from a campaign's journal, and the start gate's order of sources."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from types import SimpleNamespace

import pytest

from evodevo.campaign import a3_launch, a3_units_runtime as runtime, localcfg, measure
from evodevo.extension import a3_headroom, amend3
from tests.campaign.test_f10_prelaptop import BENCH, LOCAL, _dry_args, plans  # noqa: F401 (fixture)

T0 = 1_793_000_000.0
P_WALL, E_WALL = 1000.0, 2000.0


def a2_journal(root, *, rounds=100, cpu=False, moved=0):
    """a2's shape: 1 P-core and 1 E-core worker, wall start/finish but no cpu_s; a re-evaluation with an
    excluded champion. P trains twice as fast, so 2 of 3 trainings are P's."""
    root.mkdir(parents=True)
    run = {"arm": "nca", "task": "Walker-v0", "seed": 0, "config": {"eval_budget": 300, "ppo_seeds": 1}}
    plan = {"phases": [{"task": "Walker-v0", "phase_id": "W", "runs": [run], "ppo_timesteps": 500_000}],
            "stages": [{"stage_id": "reeval:W", "kind": "reeval", "task": "Walker-v0", "n": 5, "budget": 500_000,
                        "sources": [{"phase": "W"}]}],
            "amendment2": {"sequence": ["W", "reeval:W"]}}
    end = T0 + rounds * E_WALL
    (root / "manifest.json").write_text(json.dumps({
        "campaign_id": "a2", "status": "complete", "started_at": T0, "ended_at": end, "plan": plan,
        "worker_slots": {"slots": [[0], [16]]},
        "topology": {"cores": [{"logical_id": 0, "kind": "P"}, {"logical_id": 16, "kind": "E"}]}}))
    rows, index = [], 0
    for cpu_id, wall, count in ((0, P_WALL, 2 * rounds), (16, E_WALL, rounds)):
        for n in range(count):
            row = {"run_key": "nca/Walker-v0/seed_0", "eval_index": index, "ppo_k": 0, "completed_at": T0 + (n + 1) * wall,
                   "result": {"completed": True, "started_at": T0 + n * wall, "finished_at": T0 + (n + 1) * wall,
                              "wall_clock_s": wall, "cpu_ids": [cpu_id]}}
            if cpu:
                row["cpu_s"] = wall * 0.9
            rows.append(row)
            index += 1
    rows.append({**rows[0], "eval_index": 9000, "result": {**rows[0]["result"], "completed": False, "wall_clock_s": 9e9}})
    rows.append({**rows[0], "run_key": "nca/Other-v0/seed_0"})
    (root / "journal.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    stage = [{"stage": "reeval:W", "run_key": "nca/Walker-v0/seed_0", "champion_eval_index": 3, "k": k, "completed": k < 8,
              "started_at": T0 + k * 1000, "finished_at": T0 + (k + 1) * 1000, "wall_time_s": 1000.0, "cpu_ids": [0],
              "reason": None if k < 8 else "invalid_champion: x"} for k in range(10)]
    (root / "reeval.jsonl").write_text("".join(json.dumps(r) + "\n" for r in stage))
    if moved:
        path = root / "runs" / "nca/Walker-v0/seed_0"
        path.mkdir(parents=True)
        (path / "moved.json").write_text(json.dumps({"segments": [{"evaluations_used": moved}, {"machine": "lab"}]}))
    return root


def tree(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def test_a_two_core_kind_journal_without_cpu_seconds(tmp_path):
    root = a2_journal(tmp_path / "a2")
    before = tree(root)
    cell = a3_headroom.journal_cells(root, "Walker-v0", "main", 2)["Walker-v0|5"]
    # the rate of both workers together: 1 per 1000 s + 1 per 2000 s = 129.6 a day
    assert cell["trainings_per_day"] == pytest.approx(129.6, rel=0.01) and cell["trainings"] == 300
    assert cell["mean"] == pytest.approx(2 * (2 * P_WALL + E_WALL) / 3, abs=0.1)  # per 1M steps, at 500k a training
    assert 2 * 86400 / (cell["mean"] / 2) == pytest.approx(cell["trainings_per_day"], rel=0.01)
    assert cell["sd"] == 0.0  # two kinds of core are not uncertainty
    assert (cell["wall_p50_s"], cell["wall_p90_s"], cell["wall_p95_s"], cell["wall_max_s"]) == (1000, 2000, 2000, 2000)
    assert cell["p_core"]["wall_p50_s"] == 1000 and cell["e_core"] == {"trainings": 100, "wall_mean_s": 2000,
                                                                       "wall_p50_s": 2000, "wall_p95_s": 2000}
    assert cell["source"] == "journal" and cell["steps"] == 500_000 and "cpu_mean" not in cell
    assert tree(root) == before  # a campaign's results are only read
    assert a3_headroom.journal_cells(a2_journal(tmp_path / "c", cpu=True), "Walker-v0", "main", 2)[
        "Walker-v0|5"]["cpu_mean"] == pytest.approx(0.9 * cell["mean"], abs=0.1)


def test_stages_refusals_and_moved_rows(tmp_path):
    root = a2_journal(tmp_path / "a2")
    cell = a3_headroom.journal_cells(root, "Walker-v0", "reeval", 2)["Walker-v0|5"]
    assert cell["trainings"] == 8 and cell["mean"] == 2000.0 and cell["trainings_per_day"] == 86.4
    with pytest.raises(localcfg.LocalConfigError, match="ran 2 workers, not 18"):
        a3_headroom.journal_cells(root, "Walker-v0", "main", 18)
    with pytest.raises(localcfg.LocalConfigError, match="fewer than 6"):
        a3_headroom.journal_cells(root, "Climber-v0", "main", 2)
    with pytest.raises(localcfg.LocalConfigError, match="not a campaign directory"):
        a3_headroom.journal_cells(tmp_path, "Walker-v0", "main", 2)
    few = a2_journal(tmp_path / "moved", moved=296)  # rows that came with the run from another machine
    with pytest.raises(localcfg.LocalConfigError, match="fewer than 6"):
        a3_headroom.journal_cells(few, "Walker-v0", "main", 2)


def test_the_command_writes_only_the_throughput_block(tmp_path, capsys):
    root = a2_journal(tmp_path / "a2")
    local = tmp_path / "campaign.local.yaml"
    local.write_text(LOCAL)
    argv = ["throughput", "--from-journal", str(root), "--task", "Walker-v0", "--stage", "main", "--workers", "2",
            "--local-config", str(local)]
    assert amend3.main(argv) == 0 and local.read_text() == LOCAL  # print only
    assert "source: journal" in capsys.readouterr().out
    assert amend3.main([*argv, "--write-local-throughput"]) == 0
    text = local.read_text()
    assert text.startswith(LOCAL.rstrip("\n"))
    yaml = pytest.importorskip("yaml")
    assert yaml.safe_load(text) == localcfg.parse_yaml_subset(text)  # both readers agree on the nested cell
    written = localcfg.throughput_settings(localcfg.read_raw(str(local)))["seconds_per_million_steps"]["Walker-v0|5"]
    assert written == a3_headroom.journal_cells(root, "Walker-v0", "main", 2)["Walker-v0|5"]
    # a later bench adds its other cells and the missing CPU seconds, and never replaces the measurement
    settings = a3_headroom.write_local_throughput(BENCH, local, now=dt.datetime(2026, 12, 1))
    cells = settings["seconds_per_million_steps"]
    assert cells["Walker-v0|5"] == {**written, "cpu_mean": 2500.0} and "source" not in cells["UpStepper-v0|5"]
    for bad in (["throughput"], ["throughput", "bench.json", "--from-journal", str(root)],
                ["throughput", "--from-journal", str(root)]):
        with pytest.raises(SystemExit):
            amend3.main(bad)
    capsys.readouterr()
    assert amend3.main(argv[:-4] + ["--workers", "3"]) == 2 and "ran 2 workers" in capsys.readouterr().out


@pytest.mark.parametrize("cell, message", [
    ({"mean": 1, "source": "guess"}, "source must be"), ({"mean": 1, "workers": 2}, "only a 'source: journal'"),
    ({"mean": 1, "source": "journal", "wall_p95_s": -1}, "must be a number > 0"),
    ({"mean": 1, "source": "journal", "p_core": {"fitness": 1}}, "may hold only"), ({"mean": 1, "x": 1}, "must be")])
def test_a_malformed_journal_cell_is_refused(cell, message):
    with pytest.raises(localcfg.LocalConfigError, match=message):
        localcfg.throughput_settings({"throughput": {"seconds_per_million_steps": {"Walker-v0|5": cell}}})


def test_the_start_gates_order_of_sources():
    throughput = {"seconds_per_million_steps": {"Walker-v0|5": {"mean": 1000.0, "sd": 100.0}}}
    own = {"mean": 5.0, "sd": 1.0, "samples": 6}
    assert runtime.start_gate_cell(own, throughput, "Walker-v0", 5) == (own, "measured")
    cell, source = runtime.start_gate_cell(None, throughput, "Walker-v0", 5)
    assert source == "bench x 1.45" and cell == {"mean": pytest.approx(1450.0), "sd": pytest.approx(145.0)}
    throughput["seconds_per_million_steps"]["Walker-v0|5"]["source"] = "journal"
    assert runtime.start_gate_cell(None, throughput, "Walker-v0", 5) == ({"mean": 1000.0, "sd": 100.0}, "journal")
    assert runtime.start_gate_cell(own, throughput, "Walker-v0", 5)[1] == "measured"
    assert runtime.start_gate_cell(None, throughput, "Walker-v0", 7) == (None, None)
    assert measure.BENCH_REAL_FACTOR == 1.45


def test_the_dry_run_names_each_projections_source(plans, tmp_path):  # noqa: F811
    cells = LOCAL + ("throughput:\n  measured: \"x\"\n  seconds_per_million_steps:\n"
                     '    "UpStepper-v0|5": {mean: 3000, sd: 60%s}\n')
    status, text = a3_launch.check_throughput(_dry_args(tmp_path, plans["acer"], cells % ""))
    assert status == "PASS" and "UpStepper-v0|5 from bench x 1.45" in text
    args = _dry_args(tmp_path, plans["acer"], cells % ", source: journal, workers: 18, trainings_per_day: 542.4")
    assert "UpStepper-v0|5 from imported journal (542.4 trainings/day on 18 workers)" in a3_launch.check_throughput(args)[1]
    # a resume: the campaign's own journal has six trainings
    from evodevo.campaign.plan import CampaignPlan
    from evodevo.experiments.benchmark import BenchmarkConfig
    run = CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(plans["acer"]))).phases[0].runs[0].run_key
    root = tmp_path / "out" / "a3-x"
    root.mkdir(parents=True)
    (root / "journal.jsonl").write_text("".join(json.dumps({
        "run_key": run, "eval_index": n, "ppo_k": 0, "result": {"completed": True, "wall_clock_s": 100.0 + n}}) + "\n"
        for n in range(6)))
    before = tree(root)
    assert "UpStepper-v0|5 from this campaign's journal (6 trainings)" in a3_launch.check_throughput(args)[1]
    assert tree(root) == before


def test_the_status_view_shows_the_start_gates_source(tmp_path):
    from evodevo.campaign import dashboard
    from tests.campaign.test_ops_status import T0 as START, a3_campaign
    root = a3_campaign(tmp_path / "c")
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["phase_status"]["W"]["projection"]["throughput_source"] = "bench x 1.45"
    manifest["phase_status"]["C"] = {"status": "skipped", "throughput_source": "journal"}
    (root / "manifest.json").write_text(json.dumps(manifest))
    lines = dashboard.unit_lines(measure.campaign(root, START + 4 * 3600))
    assert lines[0].endswith("start gate used: bench x 1.45") and lines[1].endswith("start gate used: journal")
