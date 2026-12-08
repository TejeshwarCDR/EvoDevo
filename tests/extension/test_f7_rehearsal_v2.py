"""F7: Amendment 3.1 machine-shaped REHEARSAL plans (amend3 derive --machine M --rehearsal SPEC-v2).

Same units, queue, phases, screens and blocks as the registered machine config, tiny budgets from the
spec, one rehearsal cutoff, a rehearsal ledger copy and imported-decisions directory that are never
the registered ones, REHEARSAL labels end to end. Production derives are unchanged (F6's tests and the
committed-config checks cover them); these tests also pin that no rehearsal key leaks into them."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from evodevo.campaign import a3_units_runtime as runtime
from evodevo.experiments.benchmark import BenchmarkConfig
from evodevo.extension import a3_alloc, a3_derive, a3_ledger, a3_transfer
from evodevo.extension.a3_io import write_json
from tests.extension.test_a3_f6 import derive_kwargs, screen_record, world  # noqa: F401 (fixture)

# Amendment 3.2 changed the registered units and machines; the 3.1 mechanics tested here are still in the code.
pytestmark = pytest.mark.usefixtures("registration_3_1")
SPEC = {"format": "evodevo-a3-rehearsal-v2", "label": "REHEARSAL", "ppo_timesteps": 2000, "eval_budget": 10,
        "population_size": 5, "offspring_size": 5, "reeval_trainings": 2, "timeout_s": 900,
        "cutoff": "2026-11-27T06:00:00+05:30",
        "screen_outcomes": {"Carrier-v0": "pass", "Pusher-v0": "floor", "Pusher-v1": "pass"}}


@pytest.fixture
def rehearsal(world, tmp_path, monkeypatch):  # noqa: F811
    """REHEARSAL_BASE is the test's tmp dir (results/ in the repository)."""
    monkeypatch.setattr(a3_derive, "REHEARSAL_BASE", tmp_path)
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(SPEC))
    return SimpleNamespace(world=world, spec=spec, out=tmp_path / "plans", tmp=tmp_path)


def _kwargs(r, **extra):
    kwargs = derive_kwargs(r.world, rehearsal=r.spec, **extra)
    kwargs["output_root"] = r.out
    return kwargs


def test_the_spec_is_validated(rehearsal):
    assert a3_alloc.load_rehearsal(rehearsal.spec)["ppo_timesteps"] == 2000
    for change, match in (({"extra": 1}, "keys must be exactly"), ({"eval_budget": 12}, "whole offspring"),
                          ({"screen_outcomes": {"Carrier-v0": "maybe"}}, "screen_outcomes"),
                          ({"timeout_s": 0}, "positive integer"), ({"label": "PRODUCTION"}, "labelled REHEARSAL"),
                          ({"format": "evodevo-a3-rehearsal-v1"}, "not a evodevo-a3-rehearsal-v2")):
        bad = rehearsal.tmp / "bad.json"
        bad.write_text(json.dumps({**SPEC, **change}))
        with pytest.raises(a3_alloc.AllocError, match=match):
            a3_alloc.load_rehearsal(bad)


@pytest.mark.parametrize("machine", ["acer", "msi", "lenovo"])
def test_a_rehearsal_has_the_machines_shape_with_tiny_budgets(rehearsal, machine):
    production = a3_alloc.derive(machine, **derive_kwargs(rehearsal.world))
    record = a3_alloc.write(machine, **_kwargs(rehearsal))
    design, prod = record["campaign_spec"]["design"], production["campaign_spec"]["design"]
    assert record["label"] == "REHEARSAL" and record["campaign_id"] == design["campaign_id"] == f"rehearsal-a3-{machine}"
    assert design["sequence"] == prod["sequence"] and record["units"] == production["units"]
    assert [p["id"] for p in design["pending_phases"]] == [p["id"] for p in prod["pending_phases"]]
    assert design["rehearsal"] == {k: SPEC[k] for k in (*a3_alloc.REHEARSAL_COUNTS, "screen_outcomes")}
    assert set(design["unit_cutoffs"].values()) == {SPEC["cutoff"]}
    for phase in design["phases"]:
        assert phase["eval_budget"] == 10 and phase["ppo_timesteps"] == 2000 and phase["timeout_s"] == 900.0
        assert all(r["config"]["population_size"] == 5 and r["config"]["offspring_size"] == 5 for r in phase["runs"])
    for stage in design["stages"]:
        assert (stage["n"], stage["budget"], stage["timeout_s"]) == (2, 2000, 900.0)
    for pending in design["pending_phases"]:
        assert (pending["eval_budget"], pending["population_size"], pending["offspring_size"]) == (10, 5, 5)
    assert record["arguments"]["rehearsal"] and record["arguments"]["output_root"]
    assert any(path.endswith("spec.json") for path in record["inputs"])
    assert a3_alloc.check(machine, output_root=rehearsal.out, rehearsal=True) == []
    config, path = a3_alloc.paths(machine, 1, rehearsal.out, rehearsal=True)
    assert config.name == f"campaign_a3_{machine}_REHEARSAL.yaml" and path.is_file()
    assert a3_derive.is_rehearsal_config(BenchmarkConfig.from_yaml(str(config)))
    # The production record carries nothing of the rehearsal.
    assert "rehearsal" not in prod and not {"rehearsal", "imported_root", "output_root"} & set(production["arguments"])
    assert production["label"] in ("PRODUCTION", "TEST") and production["campaign_id"] == f"a3-{machine}"


def test_rehearsal_plans_and_copies_stay_under_results(rehearsal, tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    with pytest.raises(ValueError, match="must be under"):
        a3_alloc.write("acer", **{**_kwargs(rehearsal), "output_root": outside})
    with pytest.raises(a3_alloc.AllocError, match="ledger must be under"):
        a3_alloc.derive("acer", **{**_kwargs(rehearsal), "ledger_path": outside / "A3_LEDGER.json"})
    with pytest.raises(a3_alloc.AllocError, match="imported-decisions directory must be under"):
        a3_alloc.derive("acer", **{**_kwargs(rehearsal), "imported_root": outside})


def test_a_rehearsal_move_gives_the_receiver_revision_2_and_both_check(rehearsal):
    world = rehearsal.world
    a3_alloc.write("acer", **_kwargs(rehearsal))
    a3_alloc.write("msi", **_kwargs(rehearsal))
    units = world["units"]
    ledger = a3_ledger.load(world["ledger_path"], units)
    ledger = a3_ledger.release(ledger, ["U-UpStepper-direct_v-s3", "R-UpStepper-direct_v-s3"], "move")
    ledger = a3_ledger.reassign(units, ledger, ["U-UpStepper-direct_v-s3", "R-UpStepper-direct_v-s3"], "msi", "move")
    a3_ledger.save(ledger, world["ledger_path"])
    second = a3_alloc.write("msi", **_kwargs(rehearsal))
    assert second["revision"] == 2 and second["campaign_id"] == "rehearsal-a3-msi-r2"
    assert second["units"] == ["U-UpStepper-direct_v-s3", "R-UpStepper-direct_v-s3"]
    assert a3_alloc.check("msi", output_root=rehearsal.out, rehearsal=True) == []
    config, path = a3_alloc.paths("msi", 2, rehearsal.out, rehearsal=True)
    benchmark = BenchmarkConfig.from_yaml(str(config))
    a3_alloc.verify_record(benchmark, json.loads(path.read_text()), path, allow_test=True)  # the launch check


def test_imported_rehearsal_decisions_feed_a_lab_rehearsal_and_nothing_else(rehearsal):
    imported = rehearsal.tmp / "decisions" / "machines"
    record = screen_record("S-Pusher", "msi", "Pusher-v0", "Pusher-v1", selected="Pusher-v1", label="REHEARSAL")
    write_json(imported / "msi" / "S-Pusher.json", record)
    lab = a3_alloc.derive("lab", **_kwargs(rehearsal, imported_root=imported))
    pushers = [p for p in lab["campaign_spec"]["design"]["phases"] if p["id"].startswith("Pusher:")]
    assert [p["task"] for p in pushers] == ["Pusher-v1", "Pusher-v1"]
    assert all(p["ppo_timesteps"] == 2000 and p["ppo_seeds"] == 2 and p["timeout_s"] == 900.0 for p in pushers)
    e4 = [p for p in lab["campaign_spec"]["design"]["phases"] if p["grid"] == 7]
    assert e4 and all(p["eval_budget"] == 10 for p in e4)  # B18 needs no benchmark in a rehearsal
    write_json(imported / "msi" / "S-Pusher.json", {**record, "label": "PRODUCTION"})
    with pytest.raises(a3_alloc.AllocError, match="only from REHEARSAL screen decisions"):
        a3_alloc.derive("lab", **_kwargs(rehearsal, imported_root=imported))


def test_a_rehearsal_screen_judges_synthetic_measurements_on_a_real_pool(tmp_path):
    design = {"format_version": 2, "machine": "msi", "rehearsal": {"screen_outcomes": {"Pusher-v0": "floor"}}}
    scheduler = SimpleNamespace(plan=SimpleNamespace(amendment3={"design": design}), root=tmp_path,
                                campaign_id="rehearsal-a3-msi")
    screen = SimpleNamespace(key="S-Pusher", slot="pushing", primary="Pusher-v0", fallback="Pusher-v1")
    runner = runtime.ScreenRunner(scheduler, screen, pool=object())
    assert runner.surrogate and runner.rehearsal is not None
    assert runner._record({}, {})["label"] == "REHEARSAL"
    items = [("curve|Pusher-v0|b0", {"task": "Pusher-v0", "body": "b0"}, {"seed": 1, "timesteps": 2_000_000})]
    assert runtime.surrogate_rows("Pusher-v0", items, "curves", {"Pusher-v0": "floor"})[0]["fitness"] == -1
    assert runtime.surrogate_rows("Pusher-v0", items, "curves", {})[0]["fitness"] == 10
    production = runtime.ScreenRunner(SimpleNamespace(plan=SimpleNamespace(amendment3={"design": {
        "format_version": 2}}), root=tmp_path, campaign_id="a3-msi"), screen, pool=object())
    assert not production.surrogate and production.rehearsal is None


def test_rehearsal_decisions_never_enter_the_registered_machines_directory(tmp_path):
    results = tmp_path / "results"
    record = screen_record("S-Pusher", "msi", "Pusher-v0", "Pusher-v1", selected="Pusher-v1", label="REHEARSAL")
    write_json(results / "campaigns/rehearsal-a3-msi/screens/S-Pusher/A3_SCREEN_DECISIONS.json", record)
    archive = a3_transfer.export_decisions("msi", tmp_path / "outbox", results, rehearsal=True)
    with pytest.raises(a3_transfer.TransferError, match="never go into the registered"):
        a3_transfer.import_decisions(archive, tmp_path / "docs", allow_test=True, commit=False)
    written = a3_transfer.import_decisions(archive, tmp_path / "rehearsal" / "machines", rehearsal=True, commit=False)
    assert [p.name for p in written][0] == "S-Pusher.json"
    production = tmp_path / "prod"
    write_json(production / "campaign/a3-msi/screens/S-Pusher/A3_SCREEN_DECISIONS.json", {**record, "label": "PRODUCTION"})
    with pytest.raises(a3_transfer.TransferError, match="takes only REHEARSAL"):
        a3_transfer.import_decisions(a3_transfer.export_decisions("msi", tmp_path / "o2", production),
                                     tmp_path / "rehearsal2" / "machines", rehearsal=True, commit=False)


def test_the_cli_routes_v2_specs_and_ledger_copies_never_touch_the_registered_ledger(rehearsal, capsys, monkeypatch):
    from evodevo.extension import a3_units
    from evodevo.extension.amend3 import main
    from evodevo.extension.a3_ledger import LEDGER_PATH
    monkeypatch.setattr(a3_units, "REGISTRATION", a3_units.DOCS / "a3_registration.json")  # the CLI's units file
    registered = LEDGER_PATH.read_bytes()
    ledger = rehearsal.tmp / "ledger.json"  # the CLI reads the registered units file: copy the real ledger
    ledger.write_bytes(registered)
    # Amendment 3.2: lab runs E2 and lab2 runs E3; the laptops run no production units.
    assert main(["derive", "--machine", "lab", "--rehearsal", str(rehearsal.spec), "--out", str(rehearsal.out),
                 "--ledger", str(ledger)]) == 0
    assert "rehearsal-a3-lab: revision 1" in capsys.readouterr().out
    assert main(["check", "--machine", "lab", "--rehearsal-dir", str(rehearsal.out)]) == 0
    assert "rehearsal-a3-lab: byte-for-byte check PASS" in capsys.readouterr().out
    assert main(["reassign", "--units", "U-UpStepper-direct_v-s3,R-UpStepper-direct_v-s3,B-UpStepper-direct_v-s3", "--to", "lab2",
                 "--reason", "F7 test", "--ledger", str(ledger), "--force-local"]) == 0  # also off the Mac
    assert "rehearsal ledger" in capsys.readouterr().out
    assert a3_ledger.revision(json.loads(ledger.read_text())) == a3_ledger.revision(json.loads(registered)) + 1
    assert LEDGER_PATH.read_bytes() == registered
    with pytest.raises(SystemExit):
        main(["reassign", "--units", "U-UpStepper-direct_v-s3", "--to", "lab2", "--reason", "x",
              "--ledger", str(rehearsal.tmp.parent / "elsewhere.json")])
    assert LEDGER_PATH.read_bytes() == registered
