"""Amendment 3.2: recorded screens, tiers, the E3 capacity rule, post-run stages, the ledger and the lab plans.

Surrogate evaluations in temporary directories only; the committed registration, units, ledger and configs are
read, never written."""
import copy
import json
from pathlib import Path

import pytest

from evodevo.campaign import a3_launch, a3_units_runtime as runtime, amend3, scheduler as scheduler_module
from evodevo.campaign.plan import CampaignPlan, DecisionRecordError
from evodevo.experiments.benchmark import BenchmarkConfig
from evodevo.extension import a3_alloc, a3_capacity, a3_ledger, a3_transfer, a3_units
from evodevo.extension.a3_io import write_json
from tests.extension.test_a3_f6 import manifest, quiet_milestones, scheduler, sent, tiny  # noqa: F401 (fixtures)

NOTE = "edited on lab-1 (Mac unavailable)"
CORE, STOP = "2026-12-25T18:00:00+05:30", "2026-12-29T18:00:00+05:30"
LOCAL = """machine_id: {machine}
ntfy: {{server: http://127.0.0.1:9, topic: a32-test}}
governor: {{enabled: false}}
throughput:
  measured: "test"
  seconds_per_million_steps:
    "UpStepper-v0|5": {{mean: 1, sd: 0}}
    "Walker-v0|5": {{mean: 1, sd: 0}}
    "Pusher-v0|5": {{mean: {pusher}, sd: 0}}
"""
# The keys of every row of a2-production's reeval.jsonl and robustness.jsonl.
A2_ROW_KEYS = set("""arm body_hash budget campaign_id champion_eval_index champion_fitness champion_valid completed
    completed_at core_kind cpu_ids finished_at fitness k kind phase_id policy_path ppo_seed reason run_key seed
    source_campaign source_commit source_kind stage started_at task training_attempted training_log_path
    wall_time_s""".split())


def ledger_at_revision_6():
    """The committed ledger as Amendment 3.2 left it (revision 6): Amendment 3.3's revision 7 and its units removed
    (tests/extension/test_a3_3.py covers them)."""
    value = json.loads(a3_ledger.LEDGER_PATH.read_text(encoding="utf-8"))
    units = {}
    for unit_id, entry in value["units"].items():
        history = [h for h in entry["history"] if h["rev"] <= 6]
        if history:
            units[unit_id] = {**entry, "history": history, "state": history[-1]["state"],
                              "order": history[-1].get("order")}
    return {**value, "units": units}


@pytest.fixture
def world(tmp_path, registration_3_2):
    units_path, ledger_path = tmp_path / "A3_UNITS.json", tmp_path / "A3_LEDGER.json"
    a3_units.write(units_path)
    a3_ledger.save(ledger_at_revision_6(), ledger_path)
    local = tmp_path / "campaign.local.yaml"
    local.write_text(LOCAL.format(machine="lab2", pusher=1))
    return {"tmp": tmp_path, "ledger_path": ledger_path, "units_path": units_path, "units": a3_units.load(units_path),
            "out": tmp_path / "generated", "local": local}


def kwargs(world, **extra):
    return {"units_path": world["units_path"], "ledger_path": world["ledger_path"], "output_root": world["out"],
            "commit": "test-commit", **extra}


def ledger(world):
    return a3_ledger.load(world["ledger_path"], world["units"])


def epoch(text):
    return amend3.parse_instant(text).timestamp()


# --- units and ledger -----------------------------------------------------------------------------

def test_the_committed_units_match_the_registration_and_carry_tiers(tmp_path):
    assert a3_units.check() == []
    # The 3.2 units, as generated from the registration without its "3.3" section (3.3: test_a3_3.py).
    registration = json.loads(a3_units.REGISTRATION.read_text(encoding="utf-8"))
    registration.pop("3.3")
    path = tmp_path / "a3_registration.json"
    path.write_text(json.dumps(registration), encoding="utf-8")
    units = a3_units.by_id(a3_units.generate(path))
    assert len(units) == 99
    assert {u["id"]: u for u in a3_units.load()["units"] if u["id"] in units} == units
    for k in range(10):
        tier, by = ("core", CORE) if k < 5 else ("extension", STOP)
        for letter in "URB":
            unit = units[f"{letter}-UpStepper-direct_v-s{k}"]
            assert (unit["tier"], unit["start_if_p95_finish_by"], unit["cutoff"]) == (tier, by, STOP)
    assert units["R-UpStepper-direct_v-s0"]["label"] == "registered (3.0)"
    for unit_id, ppo in (("B-UpStepper-direct_v-s9", (2_400_000, 3, 20261201)),
                         ("R-Walker-direct_v-s4", (1_000_000, 10, 20261101)),
                         ("B-Walker-direct_v-s4", (2_000_000, 3, 20261201))):
        unit = units[unit_id]
        assert tuple(unit["ppo"][k] for k in ("timesteps", "trainings", "seed_base")) == ppo
        assert unit["label"] == "EXPLORATORY" and unit["requires"] == ["U" + unit_id[1:]]
    assert "R-Walker-direct_v-s5" not in units
    pusher = units["U-Pusher-rule_based-s4"]
    assert pusher["evaluation_budget"] == "from capacity" and pusher["block"] == "seed_4"
    assert pusher["ppo"] == {"timesteps": 1_100_000, "K": 1, "aggregation": "max"}
    ranks = [units[u]["priority"]["rank"] for u in ("U-UpStepper-direct_v-s0", "B-Walker-direct_v-s0",
                                                   "U-Pusher-nca-s0", "U-UpStepper-direct_v-s5")]
    assert ranks == [1, 2, 3, 4]


def test_the_committed_ledger_is_revision_6_with_a_reason_for_every_change():
    units = a3_units.load()
    value = a3_ledger.load(units=units)
    assert a3_ledger.revision(value) >= 6
    assert value["units_sha256"] == a3_transfer._sha(a3_units.UNITS_PATH.read_bytes())
    state = {u: a3_ledger.state_at(value, u, 6)[0] for u, e in value["units"].items()
             if e["history"][0]["rev"] <= 6}  # units added by Amendment 3.3 enter at revision 7
    assert state["S-Pusher"] == "done:msi" and state["S-Carrier"] == "done:acer"
    assert {s for u, s in state.items() if u.startswith("U-Carrier-")} == {"not_run"}
    assert {s for u, s in state.items() if u.startswith("U-Walker7x7-")} == {"withdrawn"}
    assert {s for u, s in state.items() if u.startswith("U-Pusher-")} == {"assigned:lab2"}
    assert {s for u, s in state.items() if "-UpStepper-" in u or u[1:].startswith("-Walker-")} == {"assigned:lab"}
    for unit_id, entry in value["units"].items():
        if entry["history"][0]["rev"] > 6:
            continue  # added by Amendment 3.3 (revision 7)
        change = [h for h in entry["history"] if h["rev"] == 6]
        assert len(change) == 1 and change[0]["reason"].endswith(NOTE), unit_id
    msi = [h for u in ("U-UpStepper-direct_v-s9", "R-UpStepper-direct_v-s9", "U-Walker-direct_v-s0")
           for h in value["units"][u]["history"] if h["rev"] == 6]
    assert all("MSI-8" in h["reason"] and "utilization 0.5" in h["reason"] for h in msi)
    queue = [u for u, _ in a3_ledger.machine_queue(value, "lab2", 6)]
    assert [u[-2:] for u in queue] == [f"s{s}" for s in range(5) for _ in range(4)]


def test_amendment_3_2_enters_a_ledger_once(world):
    with pytest.raises(a3_ledger.LedgerError, match="already in this ledger"):
        a3_ledger.apply_3_2(world["units"], ledger(world), NOTE)
    with pytest.raises(a3_ledger.LedgerError, match="reason"):
        a3_ledger.apply_3_2(world["units"], ledger(world), " ")


def test_not_run_and_withdrawn_are_final_and_name_no_machine(world):
    value = ledger(world)
    for bad in ("not_run:lab", "withdrawn:lab", "assigned"):
        with pytest.raises(a3_ledger.LedgerError):
            a3_ledger.parse_state(bad)
    for unit in ("U-Carrier-nca-s0", "U-Walker7x7-nca-s0"):
        assert "does not run" in " ".join(a3_ledger.reassign_problems(world["units"], value, [unit], "lab"))
        with pytest.raises(a3_ledger.LedgerError):
            a3_ledger.mark(value, [unit], "running", "x")


def test_reassign_rules_of_3_2(world):
    units, value = world["units"], ledger(world)

    def problems(ids, target):
        return " | ".join(a3_ledger.reassign_problems(units, value, ids, target))
    stages = ["U-Walker-direct_v-s0", "R-Walker-direct_v-s0", "B-Walker-direct_v-s0"]
    assert "B-Walker-direct_v-s0 must run where its run" in problems(stages[:2], "lab2")
    assert problems(stages, "lab2") == ""
    for laptop in ("msi", "acer", "lenovo"):
        assert "runs no production units" in problems(stages, laptop)
    pusher = [u for u in a3_units.by_id(units) if u.startswith("U-Pusher-")]
    assert "one machine" in problems(pusher[:4], "lab")
    assert problems(pusher, "lab") == ""


# --- recorded screens and superseded configs --------------------------------------------------------

@pytest.mark.parametrize("machine", ["lab", "lab2"])
def test_committed_plans_pass_check(machine):
    assert a3_alloc.check(machine) == []
    config, record_path = a3_alloc.paths(machine)
    plan = CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config)))
    record = json.loads(record_path.read_text())
    assert plan.config_hash == record["plan_hash"] and record["label"] == "PRODUCTION"
    design = plan.amendment3["design"]
    assert plan.amendment3["stop_dispatch_at"] == STOP and set(design["unit_cutoffs"].values()) == {STOP}
    assert design["launch_profile"] == {"lab": "lab", "lab2": "windows"}[machine]  # 3.2a: lab2 native Windows


def test_the_lab_plan_runs_e2_in_priority_order_with_its_stages():
    record = json.loads(a3_alloc.paths("lab")[1].read_text())
    design = record["campaign_spec"]["design"]

    def block(task, seeds):
        return [f"{task}:g5:{seeds}", f"reeval:{task}:g5:{seeds}", f"robustness:{task}:g5:{seeds}"]
    core = block("UpStepper-v0", "s0-4") + block("Walker-v0", "s0-4")
    extension = block("UpStepper-v0", "s5-9")
    assert design["sequence"] == core + extension
    assert design["unit_tiers"] == {**{k: "core" for k in core}, **{k: "extension" for k in extension}}
    assert design["unit_start_by"] == {**{k: CORE for k in core}, **{k: STOP for k in extension}}
    a2 = json.loads((a3_alloc.ROOT / "docs/campaign_prep/ext/final_estimate_a2.json").read_text())["a2"]["timeout_s"]
    stages = {s["id"]: s for s in design["stages"]}
    for key, kind, n, budget, base, limit in (
            ("reeval:UpStepper-v0:g5:s0-4", "reeval", 10, 1_200_000, 20261101, "reeval:UpStepper-v0:s0-9"),
            ("robustness:UpStepper-v0:g5:s5-9", "robustness", 3, 2_400_000, 20261201, "robustness:UpStepper-v0"),
            ("reeval:Walker-v0:g5:s0-4", "reeval", 10, 1_000_000, 20261101, "reeval:Walker-v0:s0-9"),
            ("robustness:Walker-v0:g5:s0-4", "robustness", 3, 2_000_000, 20261201, "robustness:Walker-v0")):
        s = stages[key]
        assert (s.get("kind", "reeval"), s["n"], s["budget"], s["seed_base"]) == (kind, n, budget, base)
        assert s["timeout_s"] == a2[limit]


@pytest.mark.parametrize("machine,revision", [("acer", 1), ("acer", 2), ("msi", 1), ("lenovo", 1)])
def test_superseded_configs_are_refused_by_check_derive_and_the_launchers(machine, revision):
    config = a3_alloc.paths(machine, revision)[0]
    assert "Amendment 3.2" in " ".join(a3_alloc.check(machine, revision=revision))
    with pytest.raises(DecisionRecordError, match="Amendment 3.2"):
        CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config)))
    with pytest.raises(a3_alloc.AllocError, match="Amendment 3.2"):
        a3_alloc.derive(machine, revision=revision)


def test_a_slot_without_a_task_is_derived_only_once_its_units_are_not_run(world):
    value = copy.deepcopy(ledger(world))
    units = [u for u in value["units"] if u.startswith("U-Carrier-")]
    for order, unit in enumerate(units):  # as if 3.2 had left them on lab2
        entry = value["units"][unit]
        entry["history"][-1].update(state="assigned:lab2", order=100 + order)
        entry.update(state="assigned:lab2", order=100 + order)
    a3_ledger.save(value, world["ledger_path"])
    with pytest.raises(a3_alloc.AllocError, match="no task passed S-Carrier.*not_run"):
        a3_alloc.derive("lab2", **kwargs(world))
    a3_ledger.save(a3_ledger.mark(value, units, "not_run", "no task passed its gates"), world["ledger_path"])
    record = a3_alloc.derive("lab2", **kwargs(world))
    assert len(record["units"]) == 20 and all(u.startswith("U-Pusher-") for u in record["units"])


def _decision_archive(tmp_path, record):
    results = tmp_path / "results"
    write_json(results / "campaign/a3-msi/screens/S-Pusher/A3_SCREEN_DECISIONS.json", record)
    return a3_transfer.export_decisions("msi", tmp_path / "outbox", results)


def test_an_imported_screen_must_match_the_recorded_values(tmp_path, monkeypatch):
    recorded = copy.deepcopy(a3_units.recorded_screen("S-Pusher"))
    record = {"format": "evodevo-a3-screen-decisions-v1", "status": "FINAL", "label": "PRODUCTION",
              "screen_id": "S-Pusher", "primary": "Pusher-v0", "fallback": "Pusher-v1",
              "selected": {"Pusher-v0": "Pusher-v0"}, "machine": {"name": "msi"},
              "tasks": {"Pusher-v0": {**recorded["tasks"]["Pusher-v0"], "best_proxy_at_chosen_budget": 7.57771,
                                      "minimum_valid_episode_return": 4.8498e-12}}}
    docs = tmp_path / "docs"
    with pytest.raises(a3_transfer.TransferError, match=r"(?s)^STOP: .*sha256 .*recorded 8f766be40748\.\.\.2a084"):
        a3_transfer.import_decisions(_decision_archive(tmp_path / "a", record), docs, commit=False)
    assert not docs.exists()

    def accept(value):  # the sha256 of this synthetic file, so that only its values are compared
        data = (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
        digest = a3_transfer._sha(data)
        fixed = {**recorded, "decision_sha256": {"prefix": digest[:12], "suffix": digest[-5:]}}
        monkeypatch.setattr(a3_units, "recorded_screen", lambda screen_id, *a: fixed)
    accept(record)
    a3_transfer.import_decisions(_decision_archive(tmp_path / "b", record), docs, commit=False)
    assert (docs / "msi/S-Pusher.json").is_file()
    for number, (field, value) in enumerate((("ppo_timesteps", 1_000_000), ("ppo_seeds", 2), ("CEILING", True),
                                             ("best_random_at_chosen_budget", 6.1716),
                                             ("minimum_valid_episode_return", 4.9e-12))):
        changed = copy.deepcopy(record)
        changed["tasks"]["Pusher-v0"][field] = value
        accept(changed)
        with pytest.raises(a3_transfer.TransferError, match=f"STOP: .*\n.*{field}"):
            a3_transfer.import_decisions(_decision_archive(tmp_path / f"c{number}", changed), docs, commit=False)


# --- capacity -------------------------------------------------------------------------------------

def lab2(world):
    record = a3_alloc.write("lab2", **kwargs(world))
    return a3_alloc.plan_of(record["campaign_spec"])


def rate(world, pusher, machine="lab2", workers=18):
    world["local"].write_text(LOCAL.format(machine=machine, pusher=pusher))
    return a3_capacity.Rate("lab2", world["local"], workers)


def test_capacity_is_the_largest_multiple_of_15_that_fits(world):
    plan, start = lab2(world), epoch("2026-12-12T12:00:00+05:30")
    assert a3_capacity.compute(plan, rate(world, 1), start)["evaluations"] == 300
    previous = 300
    for pusher in (1500, 1700, 1900, 2100, 2300):
        measured = rate(world, pusher)
        value = a3_capacity.compute(plan, measured, start)
        count = value["evaluations"]
        assert count % 15 == 0 and 150 <= count <= previous
        previous = count
        pendings = plan.amendment3["design"]["pending_phases"]
        assert len(pendings) == 5 and all(len(p["arms"]) == 4 for p in pendings)

        def finish(n):
            return start + 3600 * a3_capacity._hours(measured, pendings, n, start, epoch(CORE))
        assert finish(count) <= epoch(CORE) and (count == 300 or finish(count + 15) > epoch(CORE))
        # A bench counts x 1.45; the CPU-time limit comes from the same measurement.
        seconds = pusher * 1.45 * 1.1
        assert value["inputs"]["seconds_per_training"] == pytest.approx(seconds)
        assert value["timeout_s"] == pytest.approx(4 * seconds * a3_alloc.E_OVER_P)
    assert previous < 300
    with pytest.raises(a3_capacity.BelowFloor, match="below the floor of 150.*screen only"):
        a3_capacity.compute(plan, rate(world, 9000), start)


def test_capacity_prefers_the_journal_and_needs_a_measurement(world):
    text = LOCAL.format(machine="lab2", pusher=1)
    world["local"].write_text(text.replace('"Pusher-v0|5": {mean: 1, sd: 0}', '"Pusher-v0|5": {mean: 1500, sd: 10, '
                              'source: journal, stage: main, workers: 18, trainings: 100, trainings_per_day: 500}'))
    cell, source = a3_capacity.Rate("lab2", world["local"], 18).cell("Pusher-v0", 5)
    assert cell["mean"] == 1500 and source == "imported journal"
    with pytest.raises(a3_capacity.CapacityError, match="no measured throughput for Carrier-v0"):
        a3_capacity.Rate("lab2", world["local"], 18).cell("Carrier-v0", 5)


@pytest.fixture
def locking(world, monkeypatch):
    """``amend3 capacity`` on this test's own lab2 config."""
    plan = lab2(world)
    monkeypatch.setattr(a3_capacity, "machine_plan", lambda *a, **k: (None, plan))

    def call(machine="lab2", **extra):
        lines = []
        code = a3_capacity.run(machine, output_root=world["tmp"] / "campaigns", local_config=world["local"],
                               workers=18, now=epoch("2026-12-12T12:00:00+05:30"), out=lines.append, **extra)
        return code, "\n".join(lines)
    return plan, call


def test_capacity_is_locked_once_and_never_below_the_floor(world, locking):
    plan, call = locking
    root = world["tmp"] / "campaigns/a3-lab2"
    with pytest.raises(a3_capacity.CapacityError, match="not 'lab'"):
        call("lab")  # this machine is lab2
    world["local"].write_text(LOCAL.format(machine="lab2", pusher=9000))
    assert call()[0] == 2 and "screen only" in call()[1] and not root.exists()
    world["local"].write_text(LOCAL.format(machine="lab2", pusher=2300))
    assert call(dry_run=True)[0] == 0 and not root.exists()
    code, text = call()
    assert code == 0 and "capacity locked" in text
    lock = json.loads((root / "capacity_lock.json").read_text())
    assert 150 <= lock["evaluations"] < 300 and lock["config_hash"] == plan.config_hash
    before = (root / "capacity_lock.json").read_bytes()
    world["local"].write_text(LOCAL.format(machine="lab2", pusher=1))  # a faster machine changes nothing now
    code, text = call()
    assert code == 0 and "already locked" in text and f"run: {lock['evaluations']} " in text
    assert (root / "capacity_lock.json").read_bytes() == before
    resolved = runtime.restore(plan, root)
    assert [p.key for p in resolved.phases] == [f"Pusher:g5:s{s}" for s in range(5)]
    for phase in resolved.phases:
        assert (phase.task, phase.ppo_timesteps, phase.ppo_seeds) == ("Pusher-v0", 1_100_000, 1)
        assert [r.arm for r in phase.runs] == ["nca", "rule_based", "direct", "direct_v"]
        assert {r.config["eval_budget"] for r in phase.runs} == {lock["evaluations"]}
        assert phase.timeout_s == pytest.approx(lock["timeout_s"])
    for change in ({"evaluations": 135}, {"evaluations": 160}, {"evaluations": 300}, {"timeout_s": 1.0},
                   {"config_hash": "x"}):
        (root / "capacity_lock.json").write_text(json.dumps({**lock, **change}))
        with pytest.raises(runtime.ScreenLockError):
            runtime.restore(plan, root)


def test_e3_does_not_start_without_its_capacity_lock(world, locking):
    plan, call = locking
    with pytest.raises(runtime.ScreenLockError, match="amend3 capacity --machine lab2"):
        scheduler(world, plan, "a3-lab2")


def test_check_only_names_the_capacity_command(tmp_path, monkeypatch, capsys):
    from evodevo.campaign import launch_checks
    from evodevo.preflight import dirty_check
    monkeypatch.setattr(a3_launch, "production_environment", lambda *a: ([], {}))
    monkeypatch.setattr(launch_checks, "launch_refusals", lambda *a, **k: ([], {"notifier": {}}))
    monkeypatch.setattr(dirty_check, "project_is_dirty", lambda *a: False)
    with pytest.raises(SystemExit):
        scheduler_module.cli_main(["--config", str(a3_alloc.paths("lab2")[0]), "--no-mirror", "--cpu-profile",
                                   "unpinned", "--check-only", "--campaign-id", "a3-lab2",
                                   "--output-root", str(tmp_path / "campaigns")])
    assert "amend3 capacity --machine lab2" in capsys.readouterr().err


def test_a_locked_e3_campaign_runs_seed_by_seed(world):
    record = a3_alloc.derive("lab2", **kwargs(world))
    spec = copy.deepcopy(record["campaign_spec"])
    spec["design"]["capacity"].update(floor=15, maximum=15)  # surrogate size
    plan = a3_alloc.plan_of(spec)
    resolved = runtime.capacity_plan(plan, 15, 100.0)
    write_json(world["tmp"] / "campaigns/a3-lab2/capacity_lock.json",
               {"format": runtime.CAPACITY_FORMAT, "config_hash": plan.config_hash, "evaluations": 15,
                "timeout_s": 100.0, "resolved_plan_hash": resolved.config_hash})
    sched = scheduler(world, plan, "a3-lab2", clock=lambda: epoch("2026-12-12T12:00:00+05:30"))
    sched.run()
    state = manifest(sched)
    assert state["status"] == "complete" and state["config_hash"] == plan.config_hash
    ends = [state["phase_status"][f"Pusher:g5:s{s}"] for s in range(5)]
    assert all(e["status"] == "complete" and e["projection"]["cutoff"] == CORE for e in ends)
    assert all(a["ended_at"] <= b["started_at"] for a, b in zip(ends, ends[1:]))
    finals = [json.loads(p.read_text()) for p in Path(sched.root).glob("runs/**/run_final.json")]
    assert len(finals) == 20 and all(f["complete"] and f["unit_id"].startswith("U-Pusher-") for f in finals)
    assert scheduler(world, plan, "a3-lab2").plan.config_hash == resolved.config_hash  # resume


# --- post-run stages and the start gate ---------------------------------------------------------------

def test_the_stages_run_after_their_runs_and_write_a2_format_records(world):
    record = a3_alloc.derive("lab", **kwargs(world))
    plan = a3_alloc.plan_of(tiny(record["campaign_spec"], evaluations=6))
    sched = scheduler(world, plan, "a3-lab", clock=lambda: epoch("2026-12-10T12:00:00+05:30"))
    sched.run()
    state = manifest(sched)
    assert state["status"] == "complete"
    status = state["phase_status"]
    sequence = plan.amendment3["design"]["sequence"]
    assert all(status[k]["status"] == "complete" for k in sequence)
    assert all(status[a]["ended_at"] <= status[b]["started_at"] for a, b in zip(sequence, sequence[1:]))
    rows = {kind: [json.loads(line) for line in (Path(sched.root) / f"{kind}.jsonl").read_text().splitlines()]
            for kind in ("reeval", "robustness")}
    for kind, base in (("reeval", 20261101), ("robustness", 20261201)):
        assert len(rows[kind]) == 15  # 10 UpStepper-v0 champions and 5 Walker-v0 ones, once each in this tiny plan
        assert {(r["task"], r["seed"]) for r in rows[kind]} == (
            {("UpStepper-v0", s) for s in range(10)} | {("Walker-v0", s) for s in range(5)})
        for row in rows[kind]:
            assert set(row) == A2_ROW_KEYS and row["kind"] == kind and row["arm"] == "direct_v"
            assert row["ppo_seed"] == base and row["k"] == 0 and row["source_kind"] == "campaign"
            factor = 2 if kind == "robustness" else 1
            assert row["budget"] == factor * {"UpStepper-v0": 1_200_000, "Walker-v0": 1_000_000}[row["task"]]


def test_an_invalid_champion_is_recorded_and_not_trained(tmp_path):
    from evodevo.campaign import amend2
    record = json.loads(a3_alloc.paths("lab")[1].read_text())
    plan = a3_alloc.plan_of(tiny(record["campaign_spec"], evaluations=6))
    stage = next(s for s in plan.stages if s.stage_id == "robustness:Walker-v0:g5:s0-4")
    phase = next(p for p in plan.phases if p.key == "Walker-v0:g5:s0-4")
    for run in phase.runs:
        rows = [{"eval_index": i, "fitness": -10.0, "valid": False, "body": [[0] * 5] * 5, "body_hash": "h",
                 "reason": "disconnected"} for i in range(6)]
        path = tmp_path / "runs" / run.run_key / "run_log.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    import dataclasses
    metrics = amend2.run_stage(tmp_path, "x", json.loads(json.dumps(plan.to_dict())),
                               json.loads(json.dumps(dataclasses.asdict(stage))), None, workers=1)
    rows = [json.loads(line) for line in (tmp_path / "robustness.jsonl").read_text().splitlines()]
    assert metrics["status"] == "complete" and len(rows) == 5
    for row in rows:
        assert set(row) == A2_ROW_KEYS and not row["training_attempted"] and not row["completed"]
        assert row["reason"].startswith("invalid_champion: ") and row["fitness"] == -10.0


def test_a_tier_decides_the_start_and_the_hard_stop_the_dispatch(world):
    record = a3_alloc.derive("lab", **kwargs(world))
    plan = a3_alloc.plan_of(tiny(record["campaign_spec"], evaluations=6))
    # After the core date, before the hard stop: core blocks are skipped, the extension starts.
    sched = scheduler(world, plan, "a3-lab", clock=lambda: epoch(CORE) + 3600)
    sched.run()
    status = manifest(sched)["phase_status"]
    assert status["UpStepper-v0:g5:s0-4"]["status"] == status["Walker-v0:g5:s0-4"]["status"] == "skipped"
    assert status["UpStepper-v0:g5:s0-4"]["cutoff"] == CORE
    assert status["robustness:Walker-v0:g5:s0-4"]["rule"] == "source_block_skipped"
    for key in ("UpStepper-v0:g5:s5-9", "reeval:UpStepper-v0:g5:s5-9", "robustness:UpStepper-v0:g5:s5-9"):
        assert status[key]["status"] == "complete"
    late = scheduler(world, plan, "a3-lab-late", clock=lambda: epoch(STOP) + 1)
    late.run()
    assert manifest(late)["status"] == amend3.DRAINED


def test_the_launcher_refuses_another_profile(tmp_path):
    from types import SimpleNamespace
    config = str(a3_alloc.paths("lab2")[0])
    status, text = a3_launch.check_config(SimpleNamespace(config=config, profile="linux"), "python")
    assert status == "FAIL" and "windows profile" in text
    assert a3_launch.launch_profile(tmp_path / "none.yaml") is None


# --- fallback (2h) --------------------------------------------------------------------------------

def test_the_pusher_fallback_puts_e3_on_lab_before_the_extension(world, monkeypatch):
    for machine in ("lab", "lab2"):
        a3_alloc.write(machine, **kwargs(world))
    value = ledger(world)
    pusher = [u for u, _ in a3_ledger.machine_queue(value, "lab2")]
    extension = [f"{x}-UpStepper-direct_v-s{s}" for x in "URB" for s in range(5, 10)]
    value = a3_ledger.release(value, pusher + extension, "AMENDMENT_3_2 h")
    derived = {("lab2", u): {"a3-lab2"} for u in pusher}
    with pytest.raises(a3_ledger.LedgerError, match="release-receipt"):
        a3_ledger.reassign(world["units"], value, pusher + extension, "lab", "AMENDMENT_3_2 h", derived=derived)
    value = a3_ledger.reassign(world["units"], value, pusher + extension, "lab", "AMENDMENT_3_2 h", derived=derived,
                               receipts={("lab2", u, "a3-lab2") for u in pusher})
    a3_ledger.save(value, world["ledger_path"])
    record = a3_alloc.write("lab", **kwargs(world))
    design = record["campaign_spec"]["design"]
    assert record["campaign_id"] == "a3-lab-r2" and a3_alloc.check("lab", **kwargs(world)) == []
    assert design["sequence"] == [f"Pusher:g5:s{s}" for s in range(5)] + [
        "UpStepper-v0:g5:s5-9", "reeval:UpStepper-v0:g5:s5-9", "robustness:UpStepper-v0:g5:s5-9"]
    plan = a3_alloc.plan_of(record["campaign_spec"])
    world["local"].write_text(LOCAL.format(machine="lab", pusher=1200))
    measured = a3_capacity.Rate("lab", world["local"])
    assert measured.pool == 18
    start = epoch("2026-12-18T12:00:00+05:30")
    count = a3_capacity.compute(plan, measured, start)["evaluations"]
    rows = a3_capacity.projection(plan, measured, start, count)
    assert [r["key"] for r in rows] == design["sequence"] and all(r["in_time"] for r in rows[:5])


def test_a_rehearsal_of_lab2_has_its_shape_without_a_capacity_lock(world, tmp_path, monkeypatch):
    from evodevo.extension import a3_derive
    from tests.extension.test_f7_rehearsal_v2 import SPEC
    monkeypatch.setattr(a3_derive, "REHEARSAL_BASE", tmp_path)
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(SPEC))
    record = a3_alloc.write("lab2", rehearsal=spec, **kwargs(world))
    design = record["campaign_spec"]["design"]
    assert record["label"] == "REHEARSAL" and "capacity" not in design and design["pending_phases"] == []
    assert [p["id"] for p in design["phases"]] == [f"Pusher:g5:s{s}" for s in range(5)]
    assert {(p["task"], p["eval_budget"], p["ppo_timesteps"]) for p in design["phases"]} == {("Pusher-v0", 10, 2000)}
