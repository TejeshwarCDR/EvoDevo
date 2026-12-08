"""F6: work units, ledger, offloading, allocation and automatic derive after a screen.

Everything runs on synthetic (surrogate) measurements in temporary
directories; nothing here trains a policy or touches a real campaign."""
import copy
import json
import platform
import zipfile
from pathlib import Path

import pytest

from evodevo.campaign import a3_units_runtime as runtime, localcfg
from evodevo.campaign.plan import CampaignPlan
from evodevo.campaign.scheduler import CampaignScheduler
from evodevo.extension import a3_alloc, a3_ledger, a3_transfer, a3_units
from evodevo.extension.a3_io import ROOT, write_json

NOW = "2026-11-26T12:00:00+05:30"
NTFY = "machine_id: lenovo\nntfy: {server: http://127.0.0.1:9, topic: f6-test}\n"
THROUGHPUT = """throughput:
  measured: "test"
  seconds_per_million_steps:
    "UpStepper-v0|5": {mean: 1, sd: 0}
    "Walker-v0|5": {mean: 1, sd: 0}
    "Carrier-v0|5": {mean: 1, sd: 0, cpu_mean: 1000}
    "BeamToppler-v0|5": {mean: 1, sd: 0}
    "Pusher-v0|5": {mean: 1, sd: 0}
"""


@pytest.fixture
def world(tmp_path):
    units_path, ledger_path = tmp_path / "A3_UNITS.json", tmp_path / "A3_LEDGER.json"
    a3_units.write(units_path)
    units = a3_units.load(units_path)
    a3_ledger.save(a3_ledger.assign(units, now=NOW), ledger_path)
    local = tmp_path / "campaign.local.yaml"
    local.write_text(NTFY + THROUGHPUT)
    return {"tmp": tmp_path, "units_path": units_path, "ledger_path": ledger_path, "units": units,
            "out": tmp_path / "generated", "imported": tmp_path / "imported", "local": local}


def derive_kwargs(world, **extra):
    return {"units_path": world["units_path"], "ledger_path": world["ledger_path"], "output_root": world["out"],
            "imported_root": world["imported"], "commit": "test-commit", **extra}


def ledger(world):
    return a3_ledger.load(world["ledger_path"], world["units"])


@pytest.fixture(autouse=True)
def quiet_milestones(monkeypatch):
    import evodevo.campaign.scheduler as scheduler_module
    monkeypatch.setattr(scheduler_module, "run_subprocess", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(runtime, "SURROGATE_OUTCOMES", {})


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Notifications that would go to ntfy (a local topic; nothing leaves the machine)."""
    from evodevo.campaign import ntfy
    calls = []
    monkeypatch.setattr(ntfy, "publish", lambda url, **kwargs: calls.append({"url": url, **kwargs}))
    return calls


def tiny(spec, evaluations=6, pending_evaluations=15):
    """A copy of a derived spec small enough for a surrogate campaign."""
    spec = copy.deepcopy(spec)
    design = spec["design"]
    for phase in design["phases"]:
        phase["eval_budget"] = evaluations
        for run in phase["runs"]:
            run["config"].update(population_size=2, offspring_size=2, eval_budget=evaluations)
    for stage in design["stages"]:
        stage["n"] = 1
    for pending in design["pending_phases"]:
        pending["eval_budget"] = pending_evaluations
    return spec


def scheduler(world, plan, campaign_id, **kwargs):
    return CampaignScheduler(plan, campaign_id, output_root=world["tmp"] / "campaigns", workers=1, mode="surrogate",
                             no_mirror=True, cpu_profile="unpinned", local_config=str(world["local"]), **kwargs)


def manifest(sched):
    return json.loads((Path(sched.root) / "manifest.json").read_text())


def events(sched):
    path = Path(sched.root) / "events.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.is_file() else []
    return [row for row in rows if "title" in row]  # events, not their delivery results


# --- 1. units ------------------------------------------------------------------------------------

def test_units_generation_is_deterministic_and_check_refuses_hand_edits(tmp_path):
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    a3_units.write(first)
    a3_units.write(second)
    assert first.read_bytes() == second.read_bytes()
    assert a3_units.check(first) == []
    units = a3_units.load(first)
    ids = [u["id"] for u in units["units"]]
    assert len(ids) == len(set(ids)) == 79
    by_kind = {}
    for u in units["units"]:
        by_kind.setdefault((u["experiment"], u["kind"]), []).append(u["id"])
    assert len(by_kind[("E2", "run")]) == 15 and len(by_kind[("E2", "reevaluation")]) == 10
    assert len(by_kind[("E3", "screen")]) == 2 and len(by_kind[("E3", "run")]) == 40
    assert len(by_kind[("E4", "run")]) == 12
    catalog = a3_units.by_id(units)
    up = catalog["U-UpStepper-direct_v-s3"]
    assert (up["evaluation_budget"], up["ppo"]["timesteps"], up["ppo"]["K"], up["priority"]["rank"]) == (300, 1_200_000, 2, 1)
    assert catalog["R-UpStepper-direct_v-s3"]["requires"] == ["U-UpStepper-direct_v-s3"]
    assert catalog["R-UpStepper-direct_v-s3"]["ppo"] == {"timesteps": 1_200_000, "trainings": 10, "seed_base": 20261101}
    assert [u for u in ids if u.startswith("U-Walker-")] == [f"U-Walker-direct_v-s{s}" for s in range(5)]
    carrier = catalog["U-Carrier-nca-s3"]
    assert carrier["ppo"] == "from screen S-Carrier" and carrier["block"] == "block_2"
    assert carrier["priority"] == {"rank": 5, "label": "Carrier block 2"}
    assert catalog["U-Pusher-direct_v-s0"]["priority"]["rank"] == 4
    assert catalog["U-Walker7x7-direct-s2"]["cutoff"] == "2026-12-19T18:00:00+05:30"
    assert catalog["U-Walker-direct_v-s0"]["cutoff"] == "2026-12-18T18:00:00+05:30"
    assert not any("U-Walker7x7" in u and u.endswith(("s3", "s4")) for u in ids)
    for edit in ("trailing newline", "value"):
        text = first.read_text()
        first.write_text(text + "\n" if edit == "trailing newline" else text.replace('"seed": 3', '"seed": 30', 1))
        assert a3_units.check(first)
        with pytest.raises(a3_units.UnitsError):
            a3_units.load(first)
        first.write_text(text)


def test_committed_units_file_matches_the_registration():
    assert a3_units.check() == []


# --- 2. ledger -----------------------------------------------------------------------------------

def test_initial_allocation_follows_amendment_3_1_section_4(world):
    value = ledger(world)
    queue = {m: [u for u, _ in a3_ledger.machine_queue(value, m)] for m in a3_units.EXECUTORS}
    assert queue["acer"] == [f"U-UpStepper-direct_v-s{s}" for s in range(4)] + [f"R-UpStepper-direct_v-s{s}" for s in range(4)]
    assert queue["msi"] == (["S-Pusher"] + [f"U-Walker-direct_v-s{s}" for s in range(5)]
                            + ["U-UpStepper-direct_v-s9", "R-UpStepper-direct_v-s9"])
    assert queue["lenovo"][0] == "S-Carrier" and len(queue["lenovo"]) == 21
    assert all(u.startswith("U-Carrier-") for u in queue["lenovo"][1:])
    assert queue["lab"][:5] == [f"U-UpStepper-direct_v-s{s}" for s in range(4, 9)]
    assert sum(u.startswith("U-Pusher-") for u in queue["lab"]) == 20 and queue["lab"][-1].startswith("U-Walker7x7-")
    assert not [u for u, e in value["units"].items() if e["state"] == "planned"]
    with pytest.raises(a3_ledger.LedgerError, match="initial allocation"):
        a3_ledger.assign(world["units"], value, now=NOW)


def test_ledger_transitions_history_and_replay(world):
    value = ledger(world)
    unit = "U-UpStepper-direct_v-s3"
    value = a3_ledger.mark(value, [unit], "running", "acer started it", now=NOW)
    assert value["units"][unit]["state"] == "running:acer"
    with pytest.raises(a3_ledger.LedgerError, match="release"):
        a3_ledger.reassign(world["units"], value, [unit, "R-UpStepper-direct_v-s3"], "msi", "move", now=NOW)
    value = a3_ledger.release(value, [unit, "R-UpStepper-direct_v-s3"], "acer is slow", now=NOW)
    assert value["units"][unit]["state"] == "released:acer"
    assert unit not in [u for u, _ in a3_ledger.machine_queue(value, "acer")]
    value = a3_ledger.reassign(world["units"], value, [unit, "R-UpStepper-direct_v-s3"], "msi", "msi is free", now=NOW)
    assert value["units"][unit]["state"] == "assigned:msi"
    assert [u for u, _ in a3_ledger.machine_queue(value, "msi")][-2:] == [unit, "R-UpStepper-direct_v-s3"]
    value = a3_ledger.mark(value, [unit], "running", "msi resumed it", now=NOW)
    value = a3_ledger.mark(value, [unit], "done", "finished", now=NOW)
    history = value["units"][unit]["history"]
    assert [h["state"] for h in history] == ["planned", "assigned:acer", "running:acer", "released:acer",
                                             "assigned:msi", "running:msi", "done:msi"]
    assert all(h["reason"] and "rev" in h for h in history) and history[1]["date"] == NOW
    # Replay: the state at every earlier revision is still known.
    assert a3_ledger.state_at(value, unit, 1)[0] == "assigned:acer"
    assert a3_ledger.state_at(value, unit, 3)[0] == "released:acer"
    assert unit in [u for u, _ in a3_ledger.machine_queue(value, "acer", 1)]
    for bad, kind in ((lambda v: a3_ledger.reassign(world["units"], v, [unit], "lab", "x", now=NOW), "done"),
                      (lambda v: a3_ledger.mark(v, ["U-Walker-direct_v-s0"], "done", "", now=NOW), "reason"),
                      (lambda v: a3_ledger.release(v, [unit], "again", now=NOW), "only an assigned")):
        with pytest.raises(a3_ledger.LedgerError, match=kind):
            bad(value)
    # released -> running directly is not a move the ledger allows.
    released = a3_ledger.release(ledger(world), ["U-Walker-direct_v-s0"], "x", now=NOW)
    with pytest.raises(a3_ledger.LedgerError, match="not an allowed move"):
        a3_ledger.mark(released, ["U-Walker-direct_v-s0"], "running", "x", now=NOW)
    # A tampered history does not validate.
    tampered = copy.deepcopy(value)
    tampered["units"][unit]["history"][2]["state"] = "done:acer"
    with pytest.raises(a3_ledger.LedgerError):
        a3_ledger.validate(tampered)


def test_reassign_refuses_moves_that_break_the_pooling_rules(world, monkeypatch):
    units, value = world["units"], ledger(world)

    def problems(ids, target, state=value):
        return " | ".join(a3_ledger.reassign_problems(units, state, ids, target))
    assert "not an executor" in problems(["U-Walker-direct_v-s0"], "mac")
    assert "unknown machine" in problems(["U-Walker-direct_v-s0"], "i7")
    assert "must run where its run unit" in problems(["U-UpStepper-direct_v-s3"], "lab")
    assert "must run where its run unit" in problems(["R-UpStepper-direct_v-s3"], "lab")
    assert problems(["U-UpStepper-direct_v-s3", "R-UpStepper-direct_v-s3"], "lab") == ""
    assert "block 2" in problems(["U-Carrier-nca-s3"], "lab")
    assert "all-or-nothing" in problems(["U-Walker7x7-nca-s0"], "msi")
    assert problems([u["id"] for u in units["units"] if u["experiment"] == "E4"], "msi") == ""
    assert "block 2" in problems(["U-Carrier-nca-s0"], "lab")
    carrier = [u["id"] for u in units["units"] if u["id"].startswith("U-Carrier-")]
    assert problems(carrier, "lab") == ""
    running = a3_ledger.mark(value, ["U-Walker-direct_v-s0"], "running", "x", now=NOW)
    assert "release" in problems(["U-Walker-direct_v-s0"], "lab", running)
    # Block 2 may go elsewhere once block 1 is done.
    block1 = [u["id"] for u in units["units"] if u["id"].startswith("U-Carrier-") and u["block"] == "block_1"]
    done = a3_ledger.mark(value, block1, "done", "finished", now=NOW)
    assert problems([u for u in a3_units.by_id(units) if u.startswith("U-Carrier-") and u.endswith(("s3", "s4"))],
                    "lab", done) == ""
    # An ARM executor (none exists under 3.1) may only take a whole task.
    monkeypatch.setitem(a3_units.MACHINES, "armbox", {"architecture": "arm64", "os": "macOS", "executor": True})
    walker = [u["id"] for u in units["units"] if u["id"].startswith("U-Walker-direct_v")]
    assert "whole task" in problems(walker[:2], "armbox")
    assert problems(walker, "armbox") == ""
    with pytest.raises(a3_ledger.LedgerError, match="reassign refused"):
        a3_ledger.reassign(units, value, ["U-Walker-direct_v-s0"], "mac", "no", now=NOW)


def test_only_the_mac_changes_the_ledger(monkeypatch, tmp_path):
    monkeypatch.setenv("EVODEVO_NOTIFY_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    with pytest.raises(a3_ledger.LedgerError, match="only the Mac"):
        a3_ledger.require_mac()
    a3_ledger.require_mac(force_local=True)
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    a3_ledger.require_mac()
    (tmp_path / "lab.yaml").write_text("machine_id: lab\n")
    monkeypatch.setenv("EVODEVO_NOTIFY_CONFIG", str(tmp_path / "lab.yaml"))
    with pytest.raises(a3_ledger.LedgerError):
        a3_ledger.require_mac()


# --- 3. derive from the ledger ------------------------------------------------------------------

@pytest.mark.parametrize("machine", ["acer", "msi", "lenovo"])
def test_initial_configs_build_and_pass_check(world, machine):
    first = a3_alloc.write(machine, **derive_kwargs(world))
    config, record = a3_alloc.paths(machine, 1, world["out"])
    original = {p: p.read_bytes() for p in (config, record, record.with_suffix(".md"))}
    assert a3_alloc.write(machine, **derive_kwargs(world)) == first
    assert all(p.read_bytes() == value for p, value in original.items())
    assert a3_alloc.check(machine, **derive_kwargs(world)) == []
    design = first["campaign_spec"]["design"]
    plan = a3_alloc.plan_of(first["campaign_spec"])
    assert plan.config_hash == first["plan_hash"] == a3_alloc.benchmark_hash(config)
    keys = [getattr(u, "key", getattr(u, "stage_id", None)) for u in plan.units()]
    assert keys == design["sequence"]
    from evodevo.campaign import units as unit_keys
    assert [u["key"] for u in unit_keys.plan_units(plan.to_dict())] == keys
    assert first["label"] == "PRODUCTION" and design["workers"] is None
    assert set(design["unit_cutoffs"].values()) == {"2026-12-18T18:00:00+05:30"}
    if machine == "acer":
        assert keys == ["UpStepper-v0:g5:s0-3", "reeval:UpStepper-v0:g5:s0-3"]
        phase = plan.phases[0]
        assert [(r.arm, r.seed) for r in phase.runs] == [("direct_v", s) for s in range(4)]
        assert (phase.ppo_timesteps, phase.ppo_seeds, phase.runs[0].config["eval_budget"]) == (1_200_000, 2, 300)
        assert plan.stages[0].n == 10 and plan.stages[0].seed_base == 20261101
        assert phase.timeout_s == pytest.approx(15119.187441965214)
    if machine == "msi":
        assert keys == ["S-Pusher", "Walker-v0:g5:s0-4", "UpStepper-v0:g5:s9", "reeval:UpStepper-v0:g5:s9"]
        assert design["pending_phases"] == []  # Pusher screen: decisions only
        assert plan.phases[0].runs[0].config["eval_budget"] == 200 and plan.phases[0].ppo_seeds == 1
    if machine == "lenovo":
        assert keys == ["S-Carrier", "Carrier:g5:s0-2", "Carrier:g5:s3-4"]
        assert [p["seeds"] for p in design["pending_phases"]] == [[0, 1, 2], [3, 4]]
        assert design["phase_dependencies"] == {"Carrier:g5:s3-4": ["Carrier:g5:s0-2"]}
        assert plan.phases == ()
    for target in (config, record, record.with_suffix(".md")):
        text = target.read_text()
        target.write_text(text + "\n")
        assert a3_alloc.check(machine, **derive_kwargs(world))
        target.write_text(text)
    assert a3_alloc.check(machine, **derive_kwargs(world)) == []


def test_a_move_gives_the_receiver_a_new_revision_and_old_configs_stay_valid(world):
    for machine in ("acer", "msi"):
        a3_alloc.write(machine, **derive_kwargs(world))
    moving = ["U-UpStepper-direct_v-s9", "R-UpStepper-direct_v-s9"]
    value = a3_ledger.reassign(world["units"], ledger(world), moving, "acer", "msi is busy", now=NOW)
    a3_ledger.save(value, world["ledger_path"])
    second = a3_alloc.write("acer", **derive_kwargs(world))
    assert second["revision"] == 2 and second["campaign_id"] == "a3-acer-r2" and second["units"] == moving
    assert second["campaign_spec"]["design"]["sequence"] == ["UpStepper-v0:g5:s9", "reeval:UpStepper-v0:g5:s9"]
    for machine in ("acer", "msi"):
        assert a3_alloc.check(machine, **derive_kwargs(world)) == []
    # Same run, same configuration, wherever it is derived.
    msi = json.loads(a3_alloc.paths("msi", 1, world["out"])[1].read_text())
    old = next(p for p in msi["campaign_spec"]["design"]["phases"] if p["id"] == "UpStepper-v0:g5:s9")
    new = second["campaign_spec"]["design"]["phases"][0]
    assert old["runs"] == new["runs"]


def test_production_derive_needs_imported_screen_decisions_and_uses_them(world):
    with pytest.raises(a3_alloc.AllocError, match="S-Pusher decisions are not imported"):
        a3_alloc.write("lab", **derive_kwargs(world))
    decisions = screen_record("S-Pusher", "msi", "Pusher-v0", "Pusher-v1", selected="Pusher-v1")
    write_json(world["imported"] / "msi" / "S-Pusher.json", decisions)
    with pytest.raises(a3_alloc.AllocError, match="production screen decisions"):
        a3_alloc.write("lab", **derive_kwargs(world))
    with pytest.raises(a3_alloc.AllocError, match="B18"):
        a3_alloc.write("lab", **derive_kwargs(world, allow_test=True))
    bench = world["tmp"] / "bench.json"
    write_json(bench, {"format": "evodevo-a3-bench-v1", "label": "TEST", "cells": {
        "Walker-v0|5": {"measured_seconds_mean": 10.0, "protocol_seconds_mean": 50.0, "protocol_seconds_sd": 1.0},
        "Walker-v0|7": {"measured_seconds_mean": 19.0, "protocol_seconds_mean": 95.0, "protocol_seconds_sd": 2.0}}})
    record = a3_alloc.write("lab", **derive_kwargs(world, allow_test=True, bench=bench))
    design = record["campaign_spec"]["design"]
    assert record["label"] == "TEST" and design["pending_phases"] == []
    pusher = [p for p in design["phases"] if p["id"].startswith("Pusher:")]
    assert [p["task"] for p in pusher] == ["Pusher-v1", "Pusher-v1"]
    assert {(p["ppo_timesteps"], p["ppo_seeds"]) for p in pusher} == {(700_000, 2)}
    e4 = next(p for p in design["phases"] if p["grid"] == 7)
    assert e4["eval_budget"] == 200 and e4["seeds"] == [0, 1, 2] and design["unit_cutoffs"][e4["id"]].startswith("2026-12-19")
    assert record["campaign_spec"]["stop_dispatch_at"] == "2026-12-19T18:00:00+05:30"
    assert a3_alloc.check("lab", **derive_kwargs(world, allow_test=True)) == []
    # The imported file is an input: changing it breaks the check.
    write_json(world["imported"] / "msi" / "S-Pusher.json", {**decisions, "note": "edited"})
    assert a3_alloc.check("lab", **derive_kwargs(world, allow_test=True))


def screen_record(screen_id, machine, primary, fallback, selected, label="TEST"):
    tasks = {}
    for task in (primary, fallback):
        passed = task == selected
        tasks[task] = {"task": task, "ppo_timesteps": 700_000, "ppo_seeds": 2, "passed": passed,
                       "measurements_complete": True, "FLOOR": not passed, "CEILING": False,
                       "training_seconds": {"n": 24, "mean": 1000.0, "sd": 50.0}}
        if passed:
            break
    return {"format": "evodevo-a3-screen-decisions-v1", "status": "FINAL", "label": label, "screen_id": screen_id,
            "primary": primary, "fallback": fallback, "selected": {primary: selected} if selected else {},
            "tasks": tasks, "machine": {"name": machine}}


# --- 4. automatic derive after a screen ---------------------------------------------------------

def lenovo_plan(world):
    record = a3_alloc.write("lenovo", **derive_kwargs(world))
    return a3_alloc.plan_of(tiny(record["campaign_spec"]))


def test_screen_applies_the_rules_locks_the_decisions_and_continues(world, sent):
    plan = lenovo_plan(world)
    sched = scheduler(world, plan, "lenovo")
    sched.run()
    state = manifest(sched)
    assert state["status"] == "complete"
    assert {k: v["status"] for k, v in state["phase_status"].items()} == {
        "S-Carrier": "complete", "Carrier:g5:s0-2": "complete", "Carrier:g5:s3-4": "complete"}
    record = json.loads((Path(sched.root) / "screens/S-Carrier/A3_SCREEN_DECISIONS.json").read_text())
    assert record["selected"] == {"Carrier-v0": "Carrier-v0"} and record["label"] == "SURROGATE"
    assert list(record["tasks"]) == ["Carrier-v0"]  # the fallback is screened only after a failure
    decision = record["tasks"]["Carrier-v0"]
    resolved = CampaignPlan.from_dict(state["plan"])
    assert state["config_hash"] == plan.config_hash
    assert state["unresolved_plan"] == json.loads(json.dumps(plan.to_dict()))
    assert {(p.task, p.ppo_timesteps, p.ppo_seeds) for p in resolved.phases} == {
        ("Carrier-v0", decision["ppo_timesteps"], decision["ppo_seeds"])}
    projection = state["phase_status"]["Carrier:g5:s0-2"]["projection"]
    assert projection["throughput_source"] == "bench x 1.45"  # OPS: a bench is optimistic by that factor
    assert projection["seconds_per_training"] == pytest.approx(1.45 * decision["ppo_timesteps"] / 1e6)
    assert projection["trainings_upper_bound"] == 12 * 15 * decision["ppo_seeds"]
    expected_cpu_s = 1000 * decision["ppo_timesteps"] / 1e6
    assert projection["cpu_headroom"] == {"cpu_s": expected_cpu_s, "cpu_limit_s": resolved.phases[0].timeout_s,
                                         "ratio": resolved.phases[0].timeout_s / expected_cpu_s}
    starts = [e for e in events(sched) if e["kind"] == "block_start"]
    assert starts[0]["details"]["throughput_source"] == "bench x 1.45"
    assert any(e["kind"] == "cpu_headroom" for e in events(sched))
    lock = json.loads((Path(sched.root) / "screen_lock.json").read_text())
    assert lock["resolved_plan_hash"] == resolved.config_hash
    for phase in resolved.phases:
        for run in phase.runs:
            final = json.loads((Path(sched.root) / "runs" / run.run_key / "run_final.json").read_text())
            assert final["status"] == "complete" and final["unit_id"] == f"U-Carrier-{run.arm}-s{run.seed}"
            assert final["machine"] == "lenovo" and final["os"] == platform.system()
    notices = [e for e in events(sched) if e["kind"] == "screen_decision"]
    assert len(notices) == 1 and notices[0]["notify"] is True
    text = json.dumps(notices[0])
    assert "Carrier-v0 holds the carrying slot" in text and "fitness values are in the decisions file only" in text
    for value in ("best_proxy_at_chosen_budget", "minimum_valid_episode_return", "best_random"):
        assert value not in text
    delivered = [c for c in sent if "S-Carrier" in c["title"]]
    assert delivered and "fitness" not in delivered[0]["body"].replace("fitness values are in the decisions file only", "")
    fitness_values = {str(decision[k]) for k in ("best_proxy_at_chosen_budget", "best_random_at_chosen_budget",
                                                 "minimum_valid_episode_return")}
    assert not any(value in delivered[0]["body"] for value in fitness_values)
    # The lock: resume with the same file gives the same plan; any change is refused.
    assert scheduler(world, plan, "lenovo").plan.config_hash == resolved.config_hash
    path = Path(sched.root) / "screens/S-Carrier/A3_SCREEN_DECISIONS.json"
    path.write_text(path.read_text().replace('"ppo_seeds": 1', '"ppo_seeds": 2'))
    with pytest.raises(runtime.ScreenLockError, match="changed after they were locked"):
        scheduler(world, plan, "lenovo")


def test_primary_failing_its_gates_screens_the_fallback(world, monkeypatch):
    monkeypatch.setitem(runtime.SURROGATE_OUTCOMES, "Carrier-v0", "floor")
    plan = lenovo_plan(world)
    sched = scheduler(world, plan, "lenovo-fallback")
    sched.run()
    assert manifest(sched)["status"] == "complete"
    record = json.loads((Path(sched.root) / "screens/S-Carrier/A3_SCREEN_DECISIONS.json").read_text())
    assert record["selected"] == {"Carrier-v0": "BeamToppler-v0"}
    assert record["tasks"]["Carrier-v0"]["FLOOR"] and record["tasks"]["BeamToppler-v0"]["passed"]
    resolved = CampaignPlan.from_dict(manifest(sched)["plan"])
    assert {p.task for p in resolved.phases} == {"BeamToppler-v0"}
    assert all((Path(sched.root) / "runs" / r.run_key / "run_final.json").is_file()
               for p in resolved.phases for r in p.runs)
    assert all("BeamToppler-v0" in r.run_key for p in resolved.phases for r in p.runs)


def test_both_candidates_failing_stops_with_a_high_alert(world, monkeypatch, sent):
    monkeypatch.setitem(runtime.SURROGATE_OUTCOMES, "Carrier-v0", "floor")
    monkeypatch.setitem(runtime.SURROGATE_OUTCOMES, "BeamToppler-v0", "ceiling")
    plan = lenovo_plan(world)
    sched = scheduler(world, plan, "lenovo-none")
    sched.run()
    state = manifest(sched)
    assert state["status"] == "stopped" and state["screen_failed"]["screen"] == "S-Carrier"
    assert not (Path(sched.root) / "runs").exists()
    high = [e for e in events(sched) if e["kind"] == "screen_failed"]
    assert high and high[0]["priority"] == "high" and high[0]["notify"]
    assert any(c["priority"] == "high" and "both failed" in c["title"] for c in sent)
    record = json.loads((Path(sched.root) / "screens/S-Carrier/A3_SCREEN_DECISIONS.json").read_text())
    assert record["selected"] == {} and record["tasks"]["BeamToppler-v0"]["CEILING"]
    # Resume: the decision stays locked (no re-screen) and the slot's phases are skipped.
    again = scheduler(world, plan, "lenovo-none")
    again.run()
    state = manifest(again)
    assert state["status"] == "complete"
    assert {k: v["status"] for k, v in state["phase_status"].items() if k != "S-Carrier"} == {
        "Carrier:g5:s0-2": "skipped", "Carrier:g5:s3-4": "skipped"}
    assert state["phase_status"]["Carrier:g5:s0-2"]["rule"] == "screen_failed"


def test_block_rule_uses_measured_throughput_and_missing_throughput_stops(world, sent):
    record = a3_alloc.write("acer", **derive_kwargs(world))
    plan = a3_alloc.plan_of(tiny(record["campaign_spec"]))
    from evodevo.campaign import amend3
    cutoff = amend3.parse_instant("2026-12-18T18:00:00+05:30").timestamp()
    world["local"].write_text(NTFY + THROUGHPUT.replace('"UpStepper-v0|5": {mean: 1, sd: 0}',
                                                 '"UpStepper-v0|5": {mean: 360000, sd: 0}'))
    sched = scheduler(world, plan, "acer-late", clock=lambda: cutoff - 3600)
    sched.run()
    state = manifest(sched)
    skipped = state["phase_status"]["UpStepper-v0:g5:s0-3"]
    assert skipped["status"] == "skipped" and skipped["rule"] == "p95_finish_before_cutoff"
    assert skipped["throughput_source"] == "bench x 1.45"
    assert any(e["kind"] == "block_skipped" and e["details"].get("throughput_source") == "bench x 1.45"
               for e in events(sched))
    assert state["phase_status"]["reeval:UpStepper-v0:g5:s0-3"]["rule"] == "source_block_skipped"
    world["local"].write_text(NTFY + "throughput:\n  seconds_per_million_steps: {}\n")
    stopped = scheduler(world, plan, "acer-blind")
    stopped.run()
    state = manifest(stopped)
    assert state["status"] == "stopped"
    assert state["phase_status"]["UpStepper-v0:g5:s0-3"]["rule"] == "throughput_missing"
    assert any(e["kind"] == "throughput_missing" and e["priority"] == "high" for e in events(stopped))


def test_screened_budget_and_k_scale_elapsed_projection_and_cpu_headroom(world, monkeypatch):
    from evodevo.campaign import a3_launch

    configured = lenovo_plan(world)
    decision = screen_record("S-Carrier", "lenovo", "Carrier-v0", "BeamToppler-v0", "Carrier-v0")
    resolved = runtime.resolved_plan(configured, {"S-Carrier": decision})
    sched = scheduler(world, resolved, "lenovo-k2")
    phase = resolved.phases[0]
    kind, projection = runtime.projection_skip(sched, phase, phase.key, sched.clock())
    assert kind == "start" and phase.ppo_timesteps == 700_000 and phase.ppo_seeds == 2
    expected_count = 12 * 15 * 2
    assert projection["trainings_upper_bound"] == expected_count
    assert projection["seconds_per_training"] == pytest.approx(0.7 * 1.45)
    assert projection["p95_h"] == pytest.approx((expected_count + 0.5) * 0.7 * 1.45 * 1.1 / 3600)
    assert projection["cpu_headroom"]["cpu_s"] == pytest.approx(700)

    # The Windows check on resume receives the concrete plan after restoring the screen lock.
    from types import SimpleNamespace
    monkeypatch.setattr(a3_launch, "_a3_plan_for_checks", lambda args: resolved)
    local = world["local"]
    local.write_text(local.read_text().replace("cpu_mean: 1000", f"cpu_mean: {phase.timeout_s / 0.7 / 1.5}"))
    status, text = a3_launch.check_cpu_headroom(SimpleNamespace(local_config=str(local)))
    assert status == "WARN" and "1.50" in text


def test_second_block_switches_to_campaign_median_after_six_completed_trainings(world, monkeypatch):
    from evodevo.campaign import amend3
    cutoff = amend3.parse_instant("2026-12-18T18:00:00+05:30").timestamp()
    sched = scheduler(world, lenovo_plan(world), "lenovo-measured", clock=lambda: cutoff - 3600)
    execute = sched._execute_unit

    def execute_with_timings(unit, pool, phase_status, outputs):
        ok = execute(unit, pool, phase_status, outputs)
        if unit.key == "Carrier:g5:s0-2":
            phase, second = sched.plan.phases
            run_key = phase.runs[0].run_key
            for index, elapsed in enumerate((100, 200, 300, 400, 500, 9000)):
                sched.journal.append({"run_key": run_key, "eval_index": index, "ppo_k": 0,
                                      "result": {"completed": False, "wall_clock_s": elapsed}})
                source = runtime.projection_skip(sched, second, second.key, sched.clock())[1]
                assert source["throughput_source"] == "bench x 1.45"
                sched.journal.append({"run_key": run_key, "eval_index": index, "ppo_k": 0,
                                      "result": {"completed": True, "wall_clock_s": elapsed}})
        return ok

    monkeypatch.setattr(sched, "_execute_unit", execute_with_timings)
    sched.run()
    key = "Carrier:g5:s3-4"
    skipped = manifest(sched)["phase_status"][key]
    assert skipped["status"] == "skipped"
    assert skipped["throughput_source"] == "measured" and skipped["throughput_samples"] == 6
    assert skipped["seconds_per_training"] == pytest.approx(350)
    event = next(e for e in events(sched) if e["kind"] == "block_skipped" and e["details"]["block"] == key)
    assert event["details"]["throughput_source"] == "measured"


def test_throughput_block_is_validated():
    assert localcfg.throughput_settings({}) is None
    value = localcfg.throughput_settings(localcfg.parse_yaml_subset(THROUGHPUT))
    assert value["seconds_per_million_steps"]["Walker-v0|5"] == {"mean": 1.0, "sd": 0.0}
    for bad in ({"throughput": {"speed": 1}}, {"throughput": {"utilization": 0}},
                {"throughput": {"seconds_per_million_steps": {"Walker-v0": {"mean": 1}}}},
                {"throughput": {"seconds_per_million_steps": {"Walker-v0|5": {"mean": -1}}}}):
        with pytest.raises(localcfg.LocalConfigError):
            localcfg.throughput_settings(bad)


# --- 5. export-run / import-run -----------------------------------------------------------------

def _final(sched, run_key):
    final = json.loads((Path(sched.root) / "runs" / run_key / "run_final.json").read_text())
    for key in ("written_at", "machine", "os", "os_release", "moved_from", "campaign_id", "config_hash", "campaign_started_at"):
        final.pop(key, None)
    return final


def _records(sched, run_key):
    from evodevo.campaign.checkpoint import latest_checkpoint
    state = latest_checkpoint(str(Path(sched.root) / "runs" / run_key / "checkpoint"))
    return [(r["eval_index"], r["genome_id"], r["fitness"], r["valid"]) for r in state["records"]], state["rng_state"]


def test_export_and_import_of_a_run_mid_campaign_matches_an_unmoved_run(world, monkeypatch):
    import evodevo.campaign.scheduler as scheduler_module
    acer = a3_alloc.write("acer", **derive_kwargs(world))
    acer_plan = a3_alloc.plan_of(tiny(acer["campaign_spec"], evaluations=10))
    unit, reeval = "U-UpStepper-direct_v-s3", "R-UpStepper-direct_v-s3"
    run_key = "direct_v/UpStepper-v0/grid_5/seed_3"
    # Unmoved surrogate: acer runs everything.
    reference = scheduler(world, acer_plan, "acer-reference")
    reference.run()
    assert manifest(reference)["status"] == "complete"
    # Moved: acer releases seed 3 after its second generation ...
    original = scheduler_module.write_checkpoint
    moved_root = world["tmp"] / "campaigns" / "acer-moving"

    def checkpoint_then_release(run, directory):
        path = original(run, directory)
        if run_key in directory and run.generation == 2:
            runtime.request_release(moved_root, {unit: run_key, reeval: None}, "acer is slow")
        return path
    monkeypatch.setattr(scheduler_module, "write_checkpoint", checkpoint_then_release)
    moving = scheduler(world, acer_plan, "acer-moving")
    moving.run()
    monkeypatch.setattr(scheduler_module, "write_checkpoint", original)
    state = manifest(moving)
    assert state["status"] == "complete"
    released = json.loads((moved_root / "runs" / run_key / "run_final.json").read_text())
    assert released["status"] == "released" and released["evaluations_used"] < 10
    receipt = runtime.receipts(moved_root)[unit]
    assert receipt["status"] == "released" and receipt["evaluations_used"] == released["evaluations_used"]
    assert released["campaign_id"] == receipt["campaign_id"] == "acer-moving"
    assert released["config_hash"] == acer_plan.config_hash
    assert released["label"] == "SURROGATE"
    assert released["ppo_timesteps"] == 1_200_000 and released["ppo_seeds"] == 2
    assert runtime.receipts(moved_root)[reeval]["status"] == "not_started"
    assert any(e["kind"] == "unit_released" for e in events(moving))
    reeval_rows = [json.loads(l) for l in (moved_root / "reeval.jsonl").read_text().splitlines() if l.strip()]
    assert sorted({r["seed"] for r in reeval_rows}) == [0, 1, 2]  # seed 3 is re-evaluated where it moves
    # ... the ledger moves it to msi, which gets a new revision ...
    value = a3_ledger.mark(ledger(world), [unit], "running", "acer started", now=NOW)
    value = a3_ledger.release(value, [unit, reeval], "acer is slow", now=NOW)
    derived = {("acer", unit): {"acer-moving"}, ("acer", reeval): {"acer-moving"}}
    with pytest.raises(a3_ledger.LedgerError, match="--release-receipt"):
        a3_ledger.reassign(world["units"], value, [unit, reeval], "msi", "msi is free", derived=derived, now=NOW)
    value = a3_ledger.reassign(world["units"], value, [unit, reeval], "msi", "msi is free", derived=derived,
                              receipts={("acer", unit, "acer-moving"), ("acer", reeval, "acer-moving")}, now=NOW)
    a3_ledger.save(value, world["ledger_path"])
    a3_alloc.write("msi", **derive_kwargs(world))  # revision 1 (its own units)
    msi2 = a3_alloc.write("msi", **derive_kwargs(world))
    assert msi2["revision"] == 1  # nothing new beyond revision 1: units moved before msi was derived
    msi_plan = a3_alloc.plan_of(tiny(msi2["campaign_spec"], evaluations=10))
    assert unit in msi_plan.amendment3["design"]["units"]
    # ... export at the generation boundary, import, resume on the new machine.
    archive = a3_transfer.export_run(moved_root, unit, world["tmp"] / "outbox")
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        manifest_json = json.loads(z.read("manifest.json"))
    assert "rng_state.json" in names and "journal.jsonl" in names and manifest_json["unit_id"] == unit
    assert set(manifest_json["files"]) == set(names) - {"manifest.json"}
    target = world["tmp"] / "campaigns" / "msi-receiving"
    result = a3_transfer.import_run(archive, target, msi_plan, machine="msi")
    assert result["evaluations_used"] == released["evaluations_used"]
    assert manifest_json["source"]["campaign_started_at"] == state["started_at"]
    with pytest.raises(a3_transfer.TransferError, match="already has progress"):
        a3_transfer.import_run(archive, target, msi_plan)
    receiving = scheduler(world, msi_plan, "msi-receiving")
    receiving.run()
    assert manifest(receiving)["status"] == "complete"
    projection = state["phase_status"]["UpStepper-v0:g5:s0-3"]["projection"]
    assert projection["throughput_sha256"] == moving.throughput_hash and projection["available_worker_hours"] > 0
    assert _final(receiving, run_key) == _final(reference, run_key)
    assert _records(receiving, run_key) == _records(reference, run_key)
    moved_final = json.loads((target / "runs" / run_key / "run_final.json").read_text())
    assert moved_final["machine"] == "msi" and [s["machine"] for s in moved_final["moved_from"]] == ["acer", "msi"]
    log = lambda s: [json.loads(l)["fitness"] for l in (Path(s.root) / "runs" / run_key / "run_log.jsonl").read_text().splitlines()]
    assert log(receiving) == log(reference)


def test_import_refuses_a_tampered_archive_or_a_different_run(world, tmp_path, monkeypatch):
    acer = a3_alloc.write("acer", **derive_kwargs(world))
    plan = a3_alloc.plan_of(tiny(acer["campaign_spec"], evaluations=10))
    import evodevo.campaign.scheduler as scheduler_module
    sched = scheduler(world, plan, "acer-source")
    unit, run_key = "U-UpStepper-direct_v-s0", "direct_v/UpStepper-v0/grid_5/seed_0"
    with pytest.raises(a3_transfer.TransferError, match="not released"):
        a3_transfer.export_run(Path(sched.root), unit, tmp_path / "out", plan=plan)
    original = scheduler_module.write_checkpoint

    def checkpoint_then_release(run, directory):
        path = original(run, directory)
        if run_key in directory and run.generation == 1:
            runtime.request_release(Path(sched.root), {unit: run_key}, "x")
        return path
    monkeypatch.setattr(scheduler_module, "write_checkpoint", checkpoint_then_release)
    sched.run()
    archive = a3_transfer.export_run(Path(sched.root), unit, tmp_path / "out")
    members = a3_transfer._read_zip(archive)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        for name, data in members.items():
            z.writestr(name, data + b" " if name == "rng_state.json" else data)
    with pytest.raises(a3_transfer.TransferError, match="sha256"):
        a3_transfer.import_run(bad, tmp_path / "target", plan)
    other = copy.deepcopy(tiny(acer["campaign_spec"], evaluations=12))
    with pytest.raises(a3_transfer.TransferError, match="configuration differs"):
        a3_transfer.import_run(archive, tmp_path / "target", a3_alloc.plan_of(other))


# --- 6. decisions -------------------------------------------------------------------------------

def test_export_and_import_decisions(world, tmp_path, monkeypatch):
    results = tmp_path / "results"
    record = screen_record("S-Pusher", "msi", "Pusher-v0", "Pusher-v1", selected="Pusher-v0", label="PRODUCTION")
    write_json(results / "campaign/a3-msi/screens/S-Pusher/A3_SCREEN_DECISIONS.json", record)
    write_json(results / "a3/bench/msi.json", {"format": "evodevo-a3-bench-v1", "label": "PRODUCTION",
                                                "machine": {"name": "msi"}, "cells": {}})
    from evodevo.campaign import ctl
    assert ctl.main(["export-decisions", "--machine", "msi", "--search-root", str(results),
                     "--out", str(tmp_path / "outbox")]) == 0
    archive = next((tmp_path / "outbox").glob("decisions_msi_*.zip"))
    assert archive.name == a3_transfer.export_decisions("msi", tmp_path / "outbox", results).name
    docs = tmp_path / "docs"
    written = a3_transfer.import_decisions(archive, docs, commit=False)
    assert (docs / "msi/S-Pusher.json").read_bytes() == json.dumps(record, indent=2, sort_keys=True,
                                                                   allow_nan=False).encode() + b"\n"
    assert (docs / "msi/bench/msi.json").is_file() and len(written) == 3
    assert a3_transfer.import_decisions(archive, docs, commit=False) == []
    changed = copy.deepcopy(record)
    changed["tasks"]["Pusher-v0"]["ppo_seeds"] = 1
    write_json(results / "campaign/a3-msi/screens/S-Pusher/A3_SCREEN_DECISIONS.json", changed)
    second = a3_transfer.export_decisions("msi", tmp_path / "outbox2", results)
    with pytest.raises(a3_transfer.TransferError, match="decisions are fixed"):
        a3_transfer.import_decisions(second, docs, commit=False)
    members = a3_transfer._read_zip(archive)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        for name, data in members.items():
            z.writestr(name, data.replace(b'"ppo_seeds": 2', b'"ppo_seeds": 1') if name.startswith("screens") else data)
    with pytest.raises(a3_transfer.TransferError, match="sha256"):
        a3_transfer.import_decisions(bad, tmp_path / "docs2", commit=False)
    surrogate = tmp_path / "s"
    write_json(surrogate / "campaign/x/screens/S-Pusher/A3_SCREEN_DECISIONS.json", {**record, "label": "SURROGATE"})
    with pytest.raises(a3_transfer.TransferError, match="PRODUCTION"):
        a3_transfer.import_decisions(a3_transfer.export_decisions("msi", tmp_path / "o3", surrogate),
                                     tmp_path / "docs3", commit=False)


def test_import_decisions_commits_only_its_files(tmp_path):
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.name", "Test"], ["config", "user.email", "t@example.invalid"],
                 ["commit", "-q", "--allow-empty", "-m", "root"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "unrelated.txt").write_text("staged elsewhere\n")
    subprocess.run(["git", "add", "unrelated.txt"], cwd=repo, check=True)
    results = tmp_path / "results"
    write_json(results / "campaign/a3-lenovo/screens/S-Carrier/A3_SCREEN_DECISIONS.json",
               screen_record("S-Carrier", "lenovo", "Carrier-v0", "BeamToppler-v0", "Carrier-v0", "PRODUCTION"))
    archive = a3_transfer.export_decisions("lenovo", tmp_path / "outbox", results)
    a3_transfer.import_decisions(archive, repo / "docs/machines", repo=repo)
    shown = subprocess.run(["git", "show", "--name-only", "--format=%s", "HEAD"], cwd=repo, check=True,
                           capture_output=True, text=True).stdout.split()
    assert "docs/machines/lenovo/S-Carrier.json" in shown and "unrelated.txt" not in shown
    assert "a3(decisions):" in shown[0]


# --- 7. the committed initial configs -----------------------------------------------------------

@pytest.mark.parametrize("machine", ["acer", "msi", "lenovo"])
def test_committed_initial_configs_pass_check(machine):
    assert a3_alloc.check(machine) == []
    plan = CampaignPlan.from_benchmark(__import__("evodevo.experiments.benchmark", fromlist=["BenchmarkConfig"])
                                       .BenchmarkConfig.from_yaml(str(a3_alloc.paths(machine)[0])))
    record = json.loads(a3_alloc.paths(machine)[1].read_text())
    assert plan.config_hash == record["plan_hash"] and record["label"] == "PRODUCTION"
    # F10: msi's revision 1 was re-derived at ledger revision 2 (queue order, AMENDMENT_3_1 section 2 priority).
    assert record["ledger_revision"] == (2 if machine == "msi" else 1) and record["campaign_id"] == f"a3-{machine}"
    assert record["revision"] == 1


def test_b1_production_cpu_timeout_leaves_the_seed_unsettled(world, monkeypatch):
    from evodevo.campaign import intent, scheduler as scheduler_module
    from tests.campaign.test_f8b_fixes import TIMEOUT_REASON, _result

    class TimeoutPool:
        worker_pids = ()

        def __init__(self, *args, **kwargs):
            self.tasks = []
            self.aborted = False

        def submit_ppo_task(self, task, timeout_s):
            self.tasks.append(task)

        def next_ppo_result(self, **kwargs):
            return self.tasks.pop(0), _result(TIMEOUT_REASON, completed=False)

        def abort_ppo(self):
            self.tasks.clear()
            self.aborted = True

        def shutdown(self, *, wait):
            assert not wait and self.aborted

    record = a3_alloc.write("acer", **derive_kwargs(world))
    sched = scheduler(world, a3_alloc.plan_of(tiny(record["campaign_spec"])), "a3-acer")
    sched.mode = "real"
    monkeypatch.setattr(scheduler_module, "EvaluationPool", TimeoutPool)
    monkeypatch.setattr(scheduler_module, "validate_body", lambda *a, **k: type("Valid", (), {"valid": True})())
    sched.run()
    assert manifest(sched)["status"] == "stopped"
    assert manifest(sched)["cpu_timeout"]["ppo_k"] in {0, 1}
    assert sched.journal.records() == []
    assert not list(Path(sched.root).rglob("run_final.json"))
    assert intent.read(sched.root)["intent"] == intent.STOPPED_BY_OWNER
    assert any(row["kind"] == "cpu_timeout" and row["priority"] == "high" for row in events(sched))


def test_b4_reassign_requires_receipts_for_each_source_campaign(world, monkeypatch, capsys):
    from evodevo.extension import a3_cli, amend3

    unit, reeval = "U-UpStepper-direct_v-s3", "R-UpStepper-direct_v-s3"
    args = ["--units", f"{unit},{reeval}", "--reason", "move", "--force-local"]
    monkeypatch.setattr(a3_ledger, "LEDGER_PATH", world["ledger_path"])
    monkeypatch.setattr(a3_cli, "_units", lambda: world["units"])
    source = a3_alloc.write("acer", **derive_kwargs(world))
    revisions = a3_alloc.existing_revisions
    monkeypatch.setattr(a3_alloc, "existing_revisions",
                        lambda machine, root, rehearsal: revisions(machine, world["out"], rehearsal))
    untouched = world["ledger_path"].read_bytes()
    with pytest.raises(SystemExit):
        amend3.main(["reassign", *args, "--to", "msi"])
    assert world["ledger_path"].read_bytes() == untouched
    assert "release-receipt" in capsys.readouterr().err
    output = world["tmp"] / "sources"
    config = a3_alloc.paths("acer", output_root=world["out"])[0]
    assert amend3.main(["release", *args, "--campaign-id", source["campaign_id"], "--config", str(config),
                        "--output-root", str(output)]) == 0
    receipt = output / source["campaign_id"] / runtime.RECEIPTS
    assert {entry["status"] for entry in runtime.receipts(receipt.parent).values()} == {"not_started"}
    with pytest.raises(SystemExit):
        amend3.main(["reassign", *args, "--to", "msi"])
    wrong = world["tmp"] / "wrong-receipt.json"
    bad = json.loads(receipt.read_text())
    for entry in bad["units"].values():
        entry["campaign_id"] = "a3-acer-r2"
    write_json(wrong, bad)
    with pytest.raises(SystemExit):
        amend3.main(["reassign", *args, "--to", "msi", "--release-receipt", str(wrong)])
    assert amend3.main(["reassign", *args, "--to", "msi", "--release-receipt", str(receipt)]) == 0
    assert {ledger(world)["units"][u]["state"] for u in (unit, reeval)} == {"assigned:msi"}


def test_b4_real_v2_check_only_refuses_a_second_campaign_id(world, monkeypatch, capsys):
    from evodevo.campaign import a3_launch, launch_checks, scheduler as scheduler_module
    from evodevo.preflight import dirty_check

    a3_alloc.write("acer", **derive_kwargs(world))
    config = a3_alloc.paths("acer", output_root=world["out"])[0]
    monkeypatch.setattr(a3_launch, "production_environment", lambda *a: ([], {}))
    monkeypatch.setattr(launch_checks, "launch_refusals", lambda *a, **k: ([], {"notifier": {}}))
    monkeypatch.setattr(dirty_check, "project_is_dirty", lambda *a: False)
    args = ["--config", str(config), "--no-mirror", "--cpu-profile", "unpinned", "--check-only",
            "--output-root", str(world["tmp"] / "campaigns")]
    with pytest.raises(SystemExit):
        scheduler_module.cli_main([*args, "--campaign-id", "a3-acer-b"])
    assert "a second campaign would run its units twice" in capsys.readouterr().err
    assert scheduler_module.cli_main([*args, "--campaign-id", "a3-acer"]) == 0
    assert not (world["tmp"] / "campaigns").exists()


def test_b4_check_runs_accepts_release_then_refuses_duplicate_and_nonproduction(tmp_path, capsys):
    from evodevo.extension.amend3 import main

    row = {"unit_id": "U-Walker-direct_v-s0", "campaign_id": "a3-acer", "machine": "acer",
           "campaign_started_at": 100, "label": "PRODUCTION", "plan_kind": "registered"}
    released = tmp_path / "a3-acer/runs/run_final.json"
    received = tmp_path / "a3-msi/runs/run_final.json"
    write_json(released, {**row, "status": "released"})
    write_json(received, {**row, "campaign_id": "a3-msi", "machine": "msi", "status": "complete"})
    assert main(["check-runs", str(tmp_path), str(received.parent)]) == 0  # overlapping roots
    write_json(released, {**row, "status": "complete"})
    assert main(["check-runs", str(tmp_path)]) == 1
    assert "2 final records" in capsys.readouterr().out
    new_start = tmp_path / "second-start/runs/run_final.json"
    write_json(new_start, {**row, "unit_id": "U-Walker-direct_v-s1", "status": "complete", "campaign_started_at": 200})
    assert main(["check-runs", str(tmp_path)]) == 1
    assert "multiple campaign starts" in capsys.readouterr().out
    for label in ("REHEARSAL", "SURROGATE"):
        write_json(new_start, {**row, "status": "complete", "label": label})
        assert main(["check-runs", str(tmp_path)]) == 1
        assert label in capsys.readouterr().out


def test_s4_entirely_released_first_phase_cannot_unlock_block_two(world):
    plan = lenovo_plan(world)
    root = world["tmp"] / "campaigns" / "lenovo-releasing"
    # Complete only the surrogate screen to obtain the two resolved phases.
    screen = scheduler(world, plan, "screen")
    screen.run()
    resolved = screen.plan
    first, second = (p for p in resolved.phases if p.task == "Carrier-v0")
    requests = {runtime.unit_of_run(resolved, r.run_key): r.run_key for r in first.runs}
    runtime.request_release(root, requests, "move block")
    sched = scheduler(world, resolved, "lenovo-releasing")
    sched.run()
    state = manifest(sched)["phase_status"]
    assert state[first.key]["status"] == "released"
    assert state[second.key]["rule"] == "required_block_not_complete"


def test_s7_decision_exports_select_production_and_record_campaign_starts(tmp_path):
    results = tmp_path / "results"
    record = screen_record("S-Pusher", "msi", "Pusher-v0", "Pusher-v1", "Pusher-v0", "PRODUCTION")
    record.update(campaign_id="a3-msi", campaign_started_at=100)
    dest = "screens/S-Pusher/A3_SCREEN_DECISIONS.json"
    write_json(results / "campaign/a3-msi" / dest, record)
    write_json(results / "campaign/surrogate" / dest, {**record, "label": "SURROGATE"})
    write_json(results / "a3/rehearsal/accidental-production" / dest, record)
    write_json(results / "a3/rehearsal/rehearsal-a3-msi" / dest, {**record, "label": "REHEARSAL"})
    archive = a3_transfer.export_decisions("msi", tmp_path / "out", results)
    members = a3_transfer._read_zip(archive)
    meta = json.loads(members["manifest.json"])
    assert meta["campaign_starts"] == {"a3-msi": 100}
    assert len(meta["skipped"]) == 3 and any("SURROGATE" in item for item in meta["skipped"])
    assert json.loads(members["screens/S-Pusher.json"]) == record
    docs = tmp_path / "docs"
    a3_transfer.import_decisions(archive, docs, commit=False)
    write_json(results / "campaign/a3-msi" / dest, {**record, "campaign_started_at": 200})
    restarted = a3_transfer.export_decisions("msi", tmp_path / "out", results)
    with pytest.raises(a3_transfer.TransferError, match="started_at differs"):
        a3_transfer.import_decisions(restarted, docs, commit=False)


def test_s1_screen_timeout_inputs_are_independent_of_wall_clock():
    rows = [{"fitness": 1, "completed": True, "cpu_s": 3, "wall_clock_s": 10},
            {"fitness": 2, "completed": True, "cpu_s": 5, "wall_clock_s": 60}]
    summary = runtime.training_seconds(rows)
    assert summary["mean"] == 4 and summary["sd"] == pytest.approx(2 ** 0.5)
    assert runtime.training_seconds([{**r, "wall_clock_s": 60000} for r in rows]) == summary
    old = runtime.training_seconds([{k: v for k, v in r.items() if k != "cpu_s"} for r in rows])
    assert old["mean"] == 35 and "upper bound" in old["source"]


def test_ra1_screen_only_plan_derives_checks_and_runs(world):
    """RA-1: S-Carrier moves to a machine that runs only the screen (its blocks are released)."""
    lenovo = a3_alloc.write("lenovo", **derive_kwargs(world))
    carrier = [u for u, _ in a3_ledger.machine_queue(ledger(world), "lenovo")]
    acer = [u for u, _ in a3_ledger.machine_queue(ledger(world), "acer")]
    value = a3_ledger.release(ledger(world), acer, "acer runs only S-Carrier", now=NOW)
    value = a3_ledger.release(value, carrier, "Carrier leaves lenovo", now=NOW)
    value = a3_ledger.reassign(world["units"], value, ["S-Carrier"], "acer", "S-Carrier runs on acer", now=NOW)
    a3_ledger.save(value, world["ledger_path"])
    a3_alloc.write("acer", **derive_kwargs(world, ledger_revision=1, revision=1))
    record = a3_alloc.write("acer", **derive_kwargs(world))
    assert record["revision"] == 2 and record["units"] == ["S-Carrier"] and record["ledger_revision"] == 4
    design = record["campaign_spec"]["design"]
    assert design["sequence"] == ["S-Carrier"] and design["phases"] == design["pending_phases"] == []
    assert design["screens"] == lenovo["campaign_spec"]["design"]["screens"]
    assert design["unit_cutoffs"] == {"S-Carrier": lenovo["campaign_spec"]["design"]["unit_cutoffs"]["S-Carrier"]}
    with pytest.raises(a3_alloc.AllocError, match="no units for lenovo"):
        a3_alloc.derive("lenovo", revision=2, **{k: v for k, v in derive_kwargs(world).items()})
    for machine in ("acer", "lenovo"):
        assert a3_alloc.check(machine, **derive_kwargs(world)) == []
    config = a3_alloc.paths("acer", 2, world["out"])[0]
    assert a3_alloc.benchmark_hash(config) == record["plan_hash"]
    lenovo_config = a3_alloc.paths("lenovo", 1, world["out"])[0]
    from evodevo.experiments.benchmark import BenchmarkConfig
    mine, theirs = BenchmarkConfig.from_yaml(str(config)), BenchmarkConfig.from_yaml(str(lenovo_config))
    assert mine.encoders == [] and mine.seeds == [] and mine.tasks == ["Carrier-v0"]
    assert mine.factors == theirs.factors
    plan = a3_alloc.plan_of(tiny(record["campaign_spec"]))
    sched = scheduler(world, plan, "acer-r2")
    sched.run()
    state = manifest(sched)
    assert state["status"] == "complete"
    assert {k: v["status"] for k, v in state["phase_status"].items()} == {"S-Carrier": "complete"}
    locked = json.loads((Path(sched.root) / "screens/S-Carrier/A3_SCREEN_DECISIONS.json").read_text())
    assert locked["selected"] == {"Carrier-v0": "Carrier-v0"}
