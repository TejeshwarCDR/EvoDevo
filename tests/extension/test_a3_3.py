"""Amendment 3.3: E2 Walker-v0 direct_v seeds 5-9 (a3-lab-wx) and the stand-alone E3 post-run campaign
(a3-lab2-post).

The source campaign is a finished surrogate run of the committed lab2 plan in a temporary directory (15
evaluations per run); every champion, lock and gate test reads only that fixture, never a real campaign."""
import copy
import dataclasses
import json
import shutil
from pathlib import Path

import pytest

from evodevo.campaign import a3_units_runtime as runtime, amend2, amend3, localcfg, post_run
from evodevo.campaign import scheduler as scheduler_module
from evodevo.campaign.plan import CampaignPlan
from evodevo.campaign.scheduler import CampaignScheduler
from evodevo.experiments.benchmark import BenchmarkConfig
from evodevo.extension import a3_alloc, a3_capacity, a3_ledger, a3_units
from evodevo.extension.a3_io import write_json
from tests.extension.test_a3_2 import A2_ROW_KEYS, LOCAL, NOTE

STOP = "2026-12-29T18:00:00+05:30"
SOURCE = "a3-lab2"
POST = "a3-lab2-post"
ARMS = ["nca", "rule_based", "direct", "direct_v"]
# Plan and lock hashes of the configs running when 3.3 was written; 3.3 must not change them.
REGISTERED = {"lab": ("fd55cd34518b8b7a6e1fa5df9dafa8a55f55ee6b139a44d69840115fd2dca79a",
                      "c5aa5aec70292748cd32b762e71f49318c158ab22672b9eedd0c910da5510978"),
              "lab2": ("92cabeaabc0eaaace2fcac03778765fe81a20adde2dee86942625df79f62c718",
                       "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945")}


def epoch(text):
    return amend3.parse_instant(text).timestamp()


def record_of(machine, revision):
    return json.loads(a3_alloc.paths(machine, revision)[1].read_text(encoding="utf-8"))


def post_plan():
    return a3_alloc.plan_of(record_of("lab2", 2)["campaign_spec"])


def rows_of(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write_rows(path, rows, newline="\n"):
    Path(path).write_bytes("".join(json.dumps(r) + newline for r in rows).encode("utf-8"))


# --- fixtures ------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def finished_source(tmp_path_factory):
    """A finished surrogate a3-lab2: the committed lab2 plan with 15 evaluations per run and a 100 s CPU limit."""
    base = tmp_path_factory.mktemp("lab2")
    with pytest.MonkeyPatch.context() as mp:
        from evodevo.campaign import ntfy
        mp.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
        mp.setattr(ntfy, "publish", lambda url, **kwargs: None)
        mp.setitem(localcfg.GOVERNOR_DEFAULTS, "enabled", False)
        mp.setattr(runtime, "SURROGATE_OUTCOMES", {})
        local = base / "campaign.local.yaml"
        local.write_text(LOCAL.format(machine="lab2", pusher=1))
        spec = copy.deepcopy(record_of("lab2", 1)["campaign_spec"])
        spec["design"]["capacity"].update(floor=15, maximum=15)
        plan = a3_alloc.plan_of(spec)
        resolved = runtime.capacity_plan(plan, 15, 100.0)
        root = base / "results/campaign"
        write_json(root / SOURCE / "capacity_lock.json",
                   {"format": runtime.CAPACITY_FORMAT, "config_hash": plan.config_hash, "evaluations": 15,
                    "timeout_s": 100.0, "resolved_plan_hash": resolved.config_hash})
        sched = CampaignScheduler(plan, SOURCE, output_root=root, workers=1, mode="surrogate", no_mirror=True,
                                  cpu_profile="unpinned", local_config=str(local),
                                  clock=lambda: epoch("2026-12-12T12:00:00+05:30"))
        sched.run()
    assert json.loads((root / SOURCE / "manifest.json").read_text())["status"] == "complete"
    return root / SOURCE


@pytest.fixture
def repo(tmp_path, finished_source, monkeypatch):
    """A repository root whose results/campaign/a3-lab2 is a fresh copy of the finished source."""
    shutil.copytree(finished_source, tmp_path / "results/campaign" / SOURCE)
    monkeypatch.setattr(post_run, "REPO_ROOT", tmp_path)
    local = tmp_path / "campaign.local.yaml"
    local.write_text(LOCAL.format(machine="lab2", pusher=1))
    return tmp_path


def source_dir(repo):
    return repo / "results/campaign" / SOURCE


def run_dir(repo, arm, seed):
    return source_dir(repo) / "runs" / arm / "Pusher-v0/grid_5" / f"seed_{seed}"


def args(repo, resume=False, workers=18):
    from types import SimpleNamespace
    return SimpleNamespace(output_root=str(repo / "results/campaign"), resume=resume, workers=workers,
                           local_config=str(repo / "campaign.local.yaml"))


def with_ties_and_an_invalid_champion(repo):
    """nca s0: two valid evaluations share the best fitness (4 and 9) and an invalid one is higher still;
    rule_based s0: every evaluation invalid."""
    path = run_dir(repo, "nca", 0) / "run_log.jsonl"
    rows = rows_of(path)
    for row in rows:
        row.update(fitness=1.0, valid=True, reason=None)
    rows[4]["fitness"] = rows[9]["fitness"] = 5.0
    rows[2].update(fitness=100.0, valid=False, reason="disconnected")
    write_rows(path, rows)
    path = run_dir(repo, "rule_based", 0) / "run_log.jsonl"
    rows = rows_of(path)
    for index, row in enumerate(rows):
        row.update(fitness=-10.0 + (index % 3), valid=False, reason="disconnected")
    write_rows(path, rows)


# --- units, ledger and plans -------------------------------------------------------------------------------

def test_the_units_add_walker_seeds_5_9_and_the_pusher_post_run_stages():
    assert a3_units.check() == []
    units = a3_units.by_id(a3_units.load())
    assert len(units) == 154
    for seed in range(5, 10):
        for letter in "URB":
            unit, template = units[f"{letter}-Walker-direct_v-s{seed}"], units[f"{letter}-Walker-direct_v-s0"]
            same = {k: v for k, v in unit.items() if k not in ("id", "seed", "requires", "priority", "tier",
                                                                 "start_if_p95_finish_by", "cutoff")}
            assert same == {k: v for k, v in template.items() if k in same}
            assert (unit["tier"], unit["start_if_p95_finish_by"], unit["cutoff"]) == ("3.3", STOP, STOP)
            assert unit["priority"] == {"rank": 5, "label": "E2 Walker-v0 s5-9"}
        assert units[f"U-Walker-direct_v-s{seed}"]["evaluation_budget"] == 200
        assert units[f"U-Walker-direct_v-s{seed}"]["ppo"] == {"timesteps": 1_000_000, "K": 1, "aggregation": "max"}
    for arm in ARMS:
        for seed in range(5):
            r, b = units[f"R-Pusher-{arm}-s{seed}"], units[f"B-Pusher-{arm}-s{seed}"]
            assert r["ppo"] == {"timesteps": 1_100_000, "trainings": amend2.REEVAL_PER_CHAMPION,
                                "seed_base": amend2.SEED_BASE_REEVAL}
            assert b["ppo"] == {"timesteps": amend2.ROBUSTNESS_FACTOR * 1_100_000,
                                "trainings": amend2.ROBUSTNESS_PER_CHAMPION, "seed_base": amend2.SEED_BASE_ROBUSTNESS}
            assert r["requires"] == b["requires"] == [f"U-Pusher-{arm}-s{seed}"]
            assert r["label"] == b["label"] == "EXPLORATORY" and r["experiment"] == "E3"
    assert not any(u.startswith(("U-Walker7x7", "R-Carrier", "U-Walker-direct_v-s1")) and units[u].get("tier") == "3.3"
                   for u in units)


def test_the_ledger_assigns_them_in_revision_7_after_each_queue():
    units = a3_units.load()
    value = a3_ledger.load(units=units)
    assert a3_ledger.revision(value) == 7
    added = {u: e for u, e in value["units"].items() if e["history"][0]["rev"] == 7}
    assert len(added) == 55 and all(len(e["history"]) == 1 and e["history"][0]["reason"].endswith(NOTE)
                                    for e in added.values())
    assert all(h["rev"] <= 6 for u, e in value["units"].items() if u not in added for h in e["history"])
    lab = [u for u, _ in a3_ledger.machine_queue(value, "lab")]
    assert lab[:45] == [u for u, _ in a3_ledger.machine_queue(value, "lab", 6)]
    assert lab[45:] == [f"{x}-Walker-direct_v-s{s}" for x in "URB" for s in range(5, 10)]
    lab2 = [u for u, _ in a3_ledger.machine_queue(value, "lab2")]
    assert lab2[20:] == [f"{x}-Pusher-{a}-s{s}" for x in "RB" for s in range(5) for a in ARMS]
    with pytest.raises(a3_ledger.LedgerError, match="already in this ledger"):
        a3_ledger.apply_3_3(units, value, NOTE)


@pytest.mark.parametrize("machine", ["lab", "lab2"])
def test_the_running_plans_keep_their_hashes_and_every_revision_passes_check(machine):
    assert a3_alloc.check(machine) == []
    record = record_of(machine, 1)
    assert (record["plan_hash"], record["lock_hash"]) == REGISTERED[machine]
    assert record["ledger_revision"] == 6
    config = a3_alloc.paths(machine, 1)[0]
    plan = CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config)))
    assert (plan.config_hash, plan.amendment3["design"]["lock_hash"]) == REGISTERED[machine]


def test_the_wx_config_runs_walker_seeds_5_9_exactly_as_seeds_0_4():
    config, path = a3_alloc.paths("lab", 2)
    assert (config.name, path.name) == ("campaign_a3_lab_wx.yaml", "A3_LAB_WX_DECISIONS.json")
    record = record_of("lab", 2)
    design = record["campaign_spec"]["design"]
    assert record["campaign_id"] == design["campaign_id"] == "a3-lab-wx" and record["ledger_revision"] == 7
    assert design["sequence"] == ["Walker-v0:g5:s5-9", "reeval:Walker-v0:g5:s5-9", "robustness:Walker-v0:g5:s5-9"]
    assert design["after_campaign"] == {"campaign_id": "a3-lab", "campaign_root": "results/campaign"}
    assert set(design["unit_start_by"].values()) == set(design["unit_cutoffs"].values()) == {STOP}
    lab = record_of("lab", 1)["campaign_spec"]
    old = next(p for p in lab["design"]["phases"] if p["id"] == "Walker-v0:g5:s0-4")
    new = design["phases"][0]
    assert {k: new[k] for k in ("task", "eval_budget", "ppo_timesteps", "ppo_seeds", "grid", "timeout_s")} == \
        {k: old[k] for k in ("task", "eval_budget", "ppo_timesteps", "ppo_seeds", "grid", "timeout_s")}
    for run, seed in zip(new["runs"], range(5, 10)):
        template = old["runs"][0]
        assert run["seed"] == seed and run["config"]["seed"] == seed
        assert {k: v for k, v in run["config"].items() if k != "seed"} == \
            {k: v for k, v in template["config"].items() if k != "seed"}
    stages = {s["id"].split(":")[0]: s for s in design["stages"]}
    old_stages = {s["id"].split(":")[0]: s for s in lab["design"]["stages"] if "Walker-v0:g5:s0-4" in s["id"]}
    for kind in ("reeval", "robustness"):
        assert {k: v for k, v in stages[kind].items() if k not in ("id", "sources")} == \
            {k: v for k, v in old_stages[kind].items() if k not in ("id", "sources")}
    assert record["campaign_spec"]["cache_enabled"] == lab["cache_enabled"]
    assert design["ranking"] == lab["design"]["ranking"]


def test_the_post_config_re_trains_the_lab2_champions():
    config, path = a3_alloc.paths("lab2", 2)
    assert (config.name, path.name) == ("campaign_a3_lab2_post.yaml", "A3_LAB2_POST_DECISIONS.json")
    record = record_of("lab2", 2)
    design = record["campaign_spec"]["design"]
    assert record["campaign_id"] == design["campaign_id"] == POST and design["launch_profile"] == "windows"
    assert design["post_run_source"] == {"campaign_id": SOURCE, "campaign_root": "results/campaign",
                                         "task": "Pusher-v0", "arms": ARMS, "seeds": [0, 1, 2, 3, 4]}
    assert design["phases"] == [] and design["pending_phases"] == [] and "capacity" not in design
    stages = {s["id"]: s for s in design["stages"]}
    assert stages["reeval:Pusher-v0:g5:s0-4"]["n"] == 10 and stages["robustness:Pusher-v0:g5:s0-4"]["n"] == 3
    assert all(s["timeout_s"] is None for s in stages.values())  # read from the source at launch
    assert "&id" not in config.read_text()
    assert a3_alloc.benchmark_hash(config) == record["plan_hash"]


# --- the source -------------------------------------------------------------------------------------------

def test_an_incomplete_or_failed_source_is_refused(repo):
    plan = post_plan()
    source = post_run.source_of(plan)
    assert post_run.source_problems(source) == []
    manifest_path = source_dir(repo) / "manifest.json"
    original = manifest_path.read_text()
    manifest = json.loads(original)
    manifest_path.write_text(json.dumps({**manifest, "status": "running"}))
    assert any("status 'running', not complete" in p for p in post_run.source_problems(source))
    manifest_path.write_text(json.dumps({**manifest, "phase_status": {
        **manifest["phase_status"], "Pusher:g5:s3": {"status": "skipped"}}}))
    assert any("phase Pusher:g5:s3 is 'skipped'" in p for p in post_run.source_problems(source))
    manifest_path.write_text(original)
    final = run_dir(repo, "direct", 2) / "run_final.json"
    final.write_text(json.dumps({**json.loads(final.read_text()), "complete": False, "status": "drained"}))
    assert any("direct/Pusher-v0/grid_5/seed_2 is not complete" in p for p in post_run.source_problems(source))
    final.unlink()
    assert any("seed_2 is not complete (run_final.json: missing)" in p for p in post_run.source_problems(source))
    shutil.rmtree(source_dir(repo))
    assert "no readable manifest" in post_run.source_problems(source)[0]


def test_an_infra_failure_in_the_source_is_refused(repo):
    source = post_run.source_of(post_plan())
    with (source_dir(repo) / "journal.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"run_key": "nca/Pusher-v0/grid_5/seed_0", "eval_index": 0, "ppo_k": 0,
                                 "result": {"completed": False, "reason": "infra_failure: worker lost"}}) + "\n")
    assert any("1 infra failure(s)" in p for p in post_run.source_problems(source))
    problems, record = post_run.launch_problems(args(repo), post_plan(), POST, now=epoch("2026-12-20T12:00:00+05:30"))
    assert any("infra failure" in p for p in problems) and record["post_run"]["source_checks"] == "refused"
    assert not (repo / "results/campaign" / POST / post_run.LOCK).exists()


def test_a_source_missing_a_listed_run_is_refused(repo):
    spec = copy.deepcopy(record_of("lab2", 2)["campaign_spec"])
    spec["design"]["post_run_source"]["seeds"] = [0, 1, 2, 3, 4, 5]
    problems = post_run.source_problems(a3_alloc.plan_of(spec).amendment3["design"]["post_run_source"])
    assert any("its plan has no run" in p and "seed_5" in p for p in problems)


# --- champions and the lock -------------------------------------------------------------------------------

def test_champions_rank_invalid_below_valid_with_ties_to_the_lowest_index(repo):
    with_ties_and_an_invalid_champion(repo)
    source = post_run.source_of(post_plan())
    found = {(c.arm, c.seed): c for c in post_run.champions(source)}
    assert len(found) == 20 and list(found)[:5] == [("nca", s) for s in range(5)]
    assert (found[("nca", 0)].eval_index, found[("nca", 0)].valid) == (4, True)
    invalid = found[("rule_based", 0)]
    assert not invalid.valid and invalid.eval_index == 2 and invalid.invalid_reason == "disconnected"
    for (arm, seed), champion in found.items():
        same = amend2._champion_from_run(run_dir(repo, arm, seed), "Pusher-v0", arm, seed, 15, SOURCE, "x",
                                         "campaign", champion.phase_id, 5, valid_first=True)
        assert (same.eval_index, same.valid, same.body_hash) == (champion.eval_index, champion.valid,
                                                                  champion.body_hash)
        assert champion.phase_id == f"Pusher:g5:s{seed}" and champion.source_campaign == SOURCE


def test_the_lock_is_written_once_holds_no_fitness_and_refuses_changed_records(repo):
    with_ties_and_an_invalid_champion(repo)
    plan, root = post_plan(), repo / "results/campaign" / POST
    with pytest.raises(post_run.PostRunError, match="not locked"):
        runtime.restore(plan, root)
    lock = post_run.ensure_lock(plan, root, POST)
    path = root / post_run.LOCK
    text = path.read_text()
    assert "fitness" not in text
    assert lock["source_config_hash"] == json.loads((source_dir(repo) / "manifest.json").read_text())["config_hash"]
    assert len(lock["champions"]) == 20 and len(lock["source_records_sha256"]) == 40
    entry = next(e for e in lock["champions"] if (e["arm"], e["seed"]) == ("rule_based", 0))
    assert (entry["valid"], entry["trained"]) == (False, False)
    assert all(len(e["genome_sha256"]) == len(e["body_sha256"]) == 64 for e in lock["champions"])
    assert lock["stage_timeouts_s"] == {"reeval:Pusher-v0:g5:s0-4": 100.0, "robustness:Pusher-v0:g5:s0-4": 200.0}
    resolved = runtime.restore(plan, root)
    assert {s.stage_id: s.timeout_s for s in resolved.stages} == lock["stage_timeouts_s"]
    assert resolved.config_hash != plan.config_hash
    # Written once: a second launch verifies and never rewrites.
    before = path.read_bytes()
    assert post_run.ensure_lock(plan, root, POST)["written_at"] == lock["written_at"]
    assert path.read_bytes() == before
    with pytest.raises(FileExistsError):
        with open(path, "x"):
            pass
    # A changed source record refuses the resume.
    log = run_dir(repo, "direct", 3) / "run_log.jsonl"
    rows = rows_of(log)
    rows[0]["genome"] = {"changed": True}
    write_rows(log, rows)
    with pytest.raises(post_run.PostRunError, match="source_records_sha256.*start refused"):
        post_run.ensure_lock(plan, root, POST)
    problems, _record = post_run.launch_problems(args(repo, resume=True), plan, POST)
    assert any("changed since the lock was written" in p for p in problems)
    assert path.read_bytes() == before
    # A lock of another config is refused too.
    path.write_text(json.dumps({**lock, "config_hash": "other"}))
    with pytest.raises(post_run.PostRunError, match="different campaign config"):
        runtime.restore(plan, root)


def test_check_only_passes_on_a_finished_source_and_prints_no_fitness(repo, monkeypatch, capsys):
    from evodevo.campaign import a3_launch, launch_checks
    from evodevo.preflight import dirty_check
    monkeypatch.setattr(a3_launch, "production_environment", lambda *a: ([], {}))
    monkeypatch.setattr(launch_checks, "launch_refusals", lambda *a, **k: ([], {"notifier": {}}))
    monkeypatch.setattr(dirty_check, "project_is_dirty", lambda *a: False)
    output = repo / "results/campaign"
    command = ["--config", str(a3_alloc.paths("lab2", 2)[0]), "--no-mirror", "--cpu-profile", "unpinned",
               "--check-only", "--campaign-id", POST, "--output-root", str(output),
               "--local-config", str(repo / "campaign.local.yaml")]
    assert scheduler_module.cli_main(command) == 0
    out = capsys.readouterr().out
    trained = sum(c.valid for c in post_run.champions(post_run.source_of(post_plan())))
    assert f"launch checks passed for {POST}" in out and '"in_time": true' in out
    assert f'"champions": 20' in out and f'"trained": {trained}' in out and f'"invalid": {20 - trained}' in out
    assert "fitness" not in out
    values = {repr(float(r["fitness"])) for p in source_dir(repo).glob("runs/**/run_log.jsonl") for r in rows_of(p)}
    assert not [v for v in values if len(v) > 6 and v in out]
    assert not (output / POST).exists()  # check-only writes nothing, the lock included
    # The same config is refused while its source still runs.
    manifest_path = source_dir(repo) / "manifest.json"
    manifest_path.write_text(json.dumps({**json.loads(manifest_path.read_text()), "status": "running"}))
    with pytest.raises(SystemExit):
        scheduler_module.cli_main(command)
    assert "not complete" in capsys.readouterr().err


# --- the start gate ---------------------------------------------------------------------------------------

def test_the_gate_refuses_a_p95_finish_after_the_hard_stop(repo):
    plan, now = post_plan(), epoch("2026-12-26T12:00:00+05:30")
    problems, record = post_run.launch_problems(args(repo), plan, POST, now=now)
    gate = record["post_run"]["gate"]
    assert problems == [] and gate["in_time"] and gate["start_by"] == "2026-12-29T18:00:00+05:30"
    trained = record["post_run"]["trained"]
    assert [s["trainings"] for s in gate["stages"]] == [10 * trained, 3 * trained]  # invalid champions: no training
    # A bench of 7,200 s per 1M steps counts x 1.45: a re-evaluation takes 3.2 h, a robustness training 6.4 h.
    (repo / "campaign.local.yaml").write_text(LOCAL.format(machine="lab2", pusher=7200))
    problems, record = post_run.launch_problems(args(repo), plan, POST, now=now)
    gate = record["post_run"]["gate"]
    assert problems == [] and gate["in_time"] and gate["throughput_source"] == "bench x 1.45"
    hours = gate["p95_h"]
    late = epoch(STOP) - hours * 3600 + 60
    problems, record = post_run.launch_problems(args(repo), plan, POST, now=late)
    assert len(problems) == 1 and "p95 finish" in problems[0] and "after 2026-12-29T18:00:00+05:30" in problems[0]
    assert post_run.launch_problems(args(repo), plan, POST, now=late - 120)[0] == []


def test_the_gate_prefers_the_source_journal_and_needs_a_measurement(repo):
    plan, now = post_plan(), epoch("2026-12-28T12:00:00+05:30")
    (repo / "campaign.local.yaml").write_text("machine_id: lab2\n")
    problems, _record = post_run.launch_problems(args(repo), plan, POST, now=now)
    assert any("no measured throughput for Pusher-v0|5" in p for p in problems)
    rows = [{"run_key": f"{arm}/Pusher-v0/grid_5/seed_0", "eval_index": 100 + i, "ppo_k": 0,
             "result": {"completed": True, "wall_clock_s": 110.0 + i, "reason": None}}
            for i in range(3) for arm in ("nca", "direct")]
    with (source_dir(repo) / "journal.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("".join(json.dumps(r) + "\n" for r in rows))
    measured = post_run.source_throughput(post_run.source_of(plan))
    assert measured["samples"] >= 6 and measured["mean"] > 0
    problems, record = post_run.launch_problems(args(repo), plan, POST, now=now)
    assert problems == [] and record["post_run"]["gate"]["throughput_source"] == "source journal"


def test_wx_launches_only_after_a3_lab_is_complete(repo):
    plan = a3_alloc.plan_of(record_of("lab", 2)["campaign_spec"])
    problems, record = post_run.launch_problems(args(repo), plan, "a3-lab-wx")
    assert len(problems) == 1 and "only after campaign a3-lab is complete" in problems[0]
    write_json(repo / "results/campaign/a3-lab/manifest.json", {"campaign_id": "a3-lab", "status": "running"})
    assert post_run.launch_problems(args(repo), plan, "a3-lab-wx")[0]
    write_json(repo / "results/campaign/a3-lab/manifest.json", {"campaign_id": "a3-lab", "status": "complete"})
    assert post_run.launch_problems(args(repo), plan, "a3-lab-wx") == ([], {"after_campaign": {
        "campaign_id": "a3-lab", "status": "complete"}})
    lab = a3_alloc.plan_of(record_of("lab", 1)["campaign_spec"])
    assert post_run.launch_problems(args(repo), lab, "a3-lab") == ([], {})  # the running configs: nothing new


# --- Windows -----------------------------------------------------------------------------------------------

def test_paths_are_repository_relative_and_crlf_records_lock_the_same(repo, monkeypatch, tmp_path):
    plan, root = post_plan(), repo / "results/campaign" / POST
    source = post_run.source_of(plan)
    assert post_run.campaign_dir(source) == repo / "results" / "campaign" / SOURCE
    monkeypatch.chdir(tmp_path.parent)  # the working directory does not matter
    assert post_run.campaign_dir(source) == repo / "results" / "campaign" / SOURCE
    lock = post_run.ensure_lock(plan, root, POST)
    assert all("\\" not in key and key.startswith("runs/") for key in lock["source_records_sha256"])
    # As written on Windows: CRLF line endings and int32 body labels in place of the hash.
    for path in source_dir(repo).glob("runs/**/run_log.jsonl"):
        write_rows(path, rows_of(path), newline="\r\n")
    for path in source_dir(repo).glob("runs/**/run_final.json"):
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert post_run.lock_problems(json.loads((root / post_run.LOCK).read_text()), plan, POST) == []
    log = run_dir(repo, "nca", 1) / "run_log.jsonl"
    rows = rows_of(log)
    for row in rows:
        row["body_hash"] = "label-int32"
    write_rows(log, rows, newline="\r\n")
    fresh = post_run.lock_payload(plan, POST)
    old = {(e["arm"], e["seed"]): e for e in lock["champions"]}
    new = {(e["arm"], e["seed"]): e for e in fresh["champions"]}
    assert new[("nca", 1)]["body_sha256"] == old[("nca", 1)]["body_sha256"]
    assert new[("nca", 1)]["body_hash"] == "label-int32"
    text = Path(post_run.__file__).read_text(encoding="utf-8")
    assert "os.fork" not in text and "os.path.join" not in text and "SIGKILL" not in text


# --- the stages ---------------------------------------------------------------------------------------------

def test_the_post_run_campaign_runs_a2_stage_counts_and_records(repo, monkeypatch):
    from evodevo.campaign import ntfy
    from evodevo.evaluation.ppo_runner import ppo_seed
    monkeypatch.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(ntfy, "publish", lambda url, **kwargs: None)
    with_ties_and_an_invalid_champion(repo)
    plan, output = post_plan(), repo / "results/campaign"
    post_run.ensure_lock(plan, output / POST, POST)
    sched = CampaignScheduler(plan, POST, output_root=output, workers=1, mode="surrogate", no_mirror=True,
                              cpu_profile="unpinned", local_config=str(repo / "campaign.local.yaml"),
                              clock=lambda: epoch("2026-12-26T12:00:00+05:30"))
    assert {s.stage_id: s.timeout_s for s in sched.plan.stages} == {"reeval:Pusher-v0:g5:s0-4": 100.0,
                                                                    "robustness:Pusher-v0:g5:s0-4": 200.0}
    sched.run()
    lock = json.loads((output / POST / post_run.LOCK).read_text())
    invalid = {(e["arm"], e["seed"]) for e in lock["champions"] if not e["valid"]}
    assert ("rule_based", 0) in invalid and ("nca", 0) not in invalid
    state = json.loads((output / POST / "manifest.json").read_text())
    assert state["status"] == "complete" and state["config_hash"] == plan.config_hash
    assert all(state["phase_status"][k]["status"] == "complete" for k in plan.amendment3["design"]["sequence"])
    for kind, n, base, budget in (("reeval", amend2.REEVAL_PER_CHAMPION, amend2.SEED_BASE_REEVAL, 1_100_000),
                                  ("robustness", amend2.ROBUSTNESS_PER_CHAMPION, amend2.SEED_BASE_ROBUSTNESS,
                                   amend2.ROBUSTNESS_FACTOR * 1_100_000)):
        rows = rows_of(output / POST / f"{kind}.jsonl")
        assert len(rows) == n * 20
        assert all(set(r) == A2_ROW_KEYS and r["kind"] == kind and r["budget"] == budget for r in rows)
        assert {r["ppo_seed"] for r in rows} == {ppo_seed(base, k) for k in range(n)}
        assert {(r["arm"], r["seed"]) for r in rows} == {(a, s) for a in ARMS for s in range(5)}
        assert {r["source_campaign"] for r in rows} == {SOURCE}
        attempted = [r for r in rows if r["training_attempted"]]
        assert len(attempted) == n * (20 - len(invalid))  # an invalid champion is recorded, never trained
        skipped = [r for r in rows if not r["training_attempted"]]
        assert {(r["arm"], r["seed"]) for r in skipped} == invalid and len(skipped) == n * len(invalid)
        assert all(r["reason"].startswith("invalid_champion: ") for r in skipped)
        nca0 = {r["champion_eval_index"] for r in rows if (r["arm"], r["seed"]) == ("nca", 0)}
        assert nca0 == {4}
    # A resume re-runs nothing.
    again = CampaignScheduler(plan, POST, output_root=output, workers=1, mode="surrogate", no_mirror=True,
                              cpu_profile="unpinned", local_config=str(repo / "campaign.local.yaml"),
                              clock=lambda: epoch("2026-12-26T13:00:00+05:30"))
    again.run()
    assert len(rows_of(output / POST / "reeval.jsonl")) == 200


def test_a_released_post_run_unit_is_not_re_trained(repo, monkeypatch):
    from evodevo.campaign import ntfy
    monkeypatch.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(ntfy, "publish", lambda url, **kwargs: None)
    spec = copy.deepcopy(record_of("lab2", 2)["campaign_spec"])
    for stage in spec["design"]["stages"]:
        stage["n"] = 1
    plan, output = a3_alloc.plan_of(spec), repo / "results/campaign"
    post_run.ensure_lock(plan, output / POST, POST)
    runtime.request_release(output / POST, {"B-Pusher-direct-s2": None}, "test")
    sched = CampaignScheduler(plan, POST, output_root=output, workers=1, mode="surrogate", no_mirror=True,
                              cpu_profile="unpinned", local_config=str(repo / "campaign.local.yaml"),
                              clock=lambda: epoch("2026-12-26T12:00:00+05:30"))
    sched.run()
    assert len(rows_of(output / POST / "reeval.jsonl")) == 20
    robustness = rows_of(output / POST / "robustness.jsonl")
    assert len(robustness) == 19 and ("direct", 2) not in {(r["arm"], r["seed"]) for r in robustness}


def test_amend3_project_counts_every_post_run_champion(repo):
    rate = a3_capacity.Rate("lab2", repo / "campaign.local.yaml", 18)
    rows = a3_capacity.projection(post_plan(), rate, epoch("2026-12-26T12:00:00+05:30"), 300)
    assert [r["key"] for r in rows] == ["reeval:Pusher-v0:g5:s0-4", "robustness:Pusher-v0:g5:s0-4"]
    assert [r["trainings"] for r in rows] == [200, 60] and all(r["in_time"] for r in rows)
