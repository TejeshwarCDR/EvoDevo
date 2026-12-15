"""F6 commands of ``python -m evodevo.extension amend3`` (units, ledger, moves, decisions)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import a3_alloc, a3_ledger, a3_transfer, a3_units
from .a3_io import ROOT


def _ids(text):
    return [part.strip() for part in text.split(",") if part.strip()]


def _root(path):
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def _ledger_writable(args) -> bool:
    try:
        a3_ledger.require_mac(getattr(args, "force_local", False))
        return True
    except a3_ledger.LedgerError:
        return False


def _derived_units(args) -> dict:
    """Campaign IDs that could still dispatch each unit, indexed by machine and unit."""
    if _ledger_path(args) != a3_ledger.LEDGER_PATH:
        if args.rehearsal_dir is None:
            return {}
        root = a3_alloc.rehearsal_input(_root(args.rehearsal_dir), "rehearsal plans directory")
        rehearsal = True
    else:
        root, rehearsal = a3_alloc.ROOT, False
    found = {}
    for machine in a3_alloc.MACHINES:
        for record in a3_alloc.existing_revisions(machine, root, rehearsal).values():
            for unit in record.get("units", []):
                found.setdefault((machine, unit), set()).add(record["campaign_id"])
    return found


def _release_evidence(paths) -> set:
    evidence = set()
    for path in paths:
        record = json.loads(_root(path).read_text(encoding="utf-8"))
        if record.get("format") != "evodevo-a3-release-receipts-v1":
            raise a3_ledger.LedgerError(f"{path}: expected a release_receipts.json file")
        for unit, receipt in record["units"].items():
            if receipt.get("status") in ("released", "not_started") and receipt.get("at"):
                evidence.add((receipt.get("machine"), unit, receipt.get("campaign_id")))
    return evidence


def _ledger_path(args) -> Path:
    """The registered ledger, or (F7 rehearsals, ``--ledger``) a copy that must live under results/."""
    given = getattr(args, "ledger", None)
    if given is None:
        return a3_ledger.LEDGER_PATH
    path = _root(given)
    if path.resolve() == a3_ledger.LEDGER_PATH.resolve():
        return a3_ledger.LEDGER_PATH
    return a3_alloc.rehearsal_input(path, "ledger")


def _save(ledger, args, what):
    path = _ledger_path(args)
    a3_ledger.save(ledger, path)
    note = " (--force-local: a local copy; commit it from the Mac)" if getattr(args, "force_local", False) else ""
    name = "A3_LEDGER.json" if path == a3_ledger.LEDGER_PATH else f"rehearsal ledger {path}"
    print(f"{name} revision {a3_ledger.revision(ledger)}: {what}{note}")


def run(args, parser) -> int:
    try:
        return _run(args, parser)
    except (a3_units.UnitsError, a3_ledger.LedgerError, a3_alloc.AllocError, a3_transfer.TransferError,
            OSError, ValueError, KeyError) as exc:  # LocalConfigError is a ValueError
        parser.error(str(exc))
    return 1


def _units():
    return a3_units.load()


def _run(args, parser) -> int:
    command = args.command
    if command == "units":
        if args.check:
            problems = a3_units.check()
            print("\n".join(problems) or "A3_UNITS.json: byte-for-byte check PASS")
            return 1 if problems else 0
        value = a3_units.write()
        print(f"A3_UNITS.json: {len(value['units'])} units")
        return 0
    if command == "check" and args.units:
        problems = a3_units.check()
        if args.machine:
            problems += a3_alloc.check(args.machine, revision=args.revision)
        print("\n".join(problems) or "byte-for-byte check PASS")
        return 1 if problems else 0
    if command == "derive" and getattr(args, "rehearsal", None) is not None:
        # F7: an Amendment 3.1 machine-shaped REHEARSAL plan (spec evodevo-a3-rehearsal-v2).
        if args.out is None:
            parser.error("--rehearsal and --out go together")
        extra = {"ledger_path": _ledger_path(args)}
        if args.imported is not None:
            extra["imported_root"] = a3_alloc.rehearsal_input(_root(args.imported), "imported-decisions directory")
        record = a3_alloc.write(args.machine, revision=args.revision, grid=args.grid, lab_estimate=args.lab_estimate,
                                bench=(args.bench[0] if args.bench else None), rehearsal=args.rehearsal,
                                output_root=_root(args.out), **extra)
        print(f"{record['campaign_id']}: revision {record['revision']} ledger r{record['ledger_revision']} "
              f"label={record['label']} lock={record['lock_hash']} plan={record['plan_hash']}")
        return 0
    if command == "check" and getattr(args, "rehearsal_dir", None):
        problems = a3_alloc.check(args.machine, revision=args.revision, output_root=_root(args.rehearsal_dir),
                                  rehearsal=True)
        print("\n".join(problems) or f"rehearsal-a3-{args.machine}: byte-for-byte check PASS")
        return 1 if problems else 0
    if command == "derive":
        extra = {}
        if getattr(args, "ledger_revision", None) is not None:
            if args.revision is None:
                parser.error("--ledger-revision needs --revision (the existing revision to re-derive)")
            extra["ledger_revision"] = args.ledger_revision
        record = a3_alloc.write(args.machine, revision=args.revision, grid=args.grid, lab_estimate=args.lab_estimate,
                                bench=(args.bench[0] if args.bench else None), **extra)
        print(f"{record['campaign_id']}: revision {record['revision']} ledger r{record['ledger_revision']} "
              f"label={record['label']} lock={record['lock_hash']} plan={record['plan_hash']}")
        return 0
    if command == "check":
        problems = a3_alloc.check(args.machine, revision=args.revision)
        print("\n".join(problems) or f"a3-{args.machine}: byte-for-byte check PASS")
        return 1 if problems else 0
    if command == "assign":
        a3_ledger.require_mac(args.force_local)
        units = _units()
        path = a3_ledger.LEDGER_PATH
        ledger = a3_ledger.load(path, units) if path.is_file() else a3_ledger.create(units)
        ledger["units_sha256"] = a3_transfer._sha(a3_units.UNITS_PATH.read_bytes())
        ledger = a3_ledger.assign(units, ledger)
        _save(ledger, args, "initial allocation")
        print("\n".join(a3_ledger.summary(ledger)))
        return 0
    if command == "reassign":
        a3_ledger.require_mac(args.force_local)
        units = _units()
        ledger = a3_ledger.load(_ledger_path(args), units=units)
        ledger = a3_ledger.reassign(units, ledger, _ids(args.units), args.to, args.reason, before=args.before,
                                    derived=_derived_units(args), receipts=_release_evidence(args.release_receipt))
        _save(ledger, args, f"{args.units} -> {args.to}")
        print(f"next: amend3 derive --machine {args.to} (a new revision when these units are new to it)")
        return 0
    if command == "ledger":
        units = _units()
        if args.action == "apply-3.2":
            a3_ledger.require_mac(args.force_local)
            if not args.reason:
                parser.error("ledger apply-3.2 needs --reason")
            # Not checked against A3_UNITS.json yet: this command adds the units that 3.2 added there.
            ledger = a3_ledger.apply_3_2(units, a3_ledger.load(_ledger_path(args)), args.reason,
                                         units_sha256=a3_transfer._sha(a3_units.UNITS_PATH.read_bytes()))
            _save(ledger, args, "Amendment 3.2")
            print("\n".join(a3_ledger.summary(ledger)))
            return 0
        if args.action == "apply-3.3":
            a3_ledger.require_mac(args.force_local)
            if not args.reason:
                parser.error("ledger apply-3.3 needs --reason")
            # Not checked against A3_UNITS.json yet: this command adds the units that 3.3 added there.
            ledger = a3_ledger.apply_3_3(units, a3_ledger.load(_ledger_path(args)), args.reason,
                                         units_sha256=a3_transfer._sha(a3_units.UNITS_PATH.read_bytes()))
            _save(ledger, args, "Amendment 3.3")
            print("\n".join(a3_ledger.summary(ledger)))
            return 0
        ledger = a3_ledger.load(_ledger_path(args), units=units)
        if args.action == "show":
            print("\n".join(a3_ledger.summary(ledger)))
            return 0
        a3_ledger.require_mac(args.force_local)
        if not (args.units and args.state and args.reason):
            parser.error("ledger mark needs --units, --state and --reason")
        ledger = a3_ledger.mark(ledger, _ids(args.units), args.state, args.reason, machine=args.machine)
        _save(ledger, args, f"{args.units} -> {args.state}")
        return 0
    if command == "release":
        return _release(args)
    if command == "export-run":
        path = a3_transfer.export_run(_root(args.output_root) / args.campaign_id, args.unit, _root(args.out))
        print(f"{args.unit}: exported to {path}")
        return 0
    if command == "import-run":
        from evodevo.campaign.plan import CampaignPlan
        from evodevo.experiments.benchmark import BenchmarkConfig
        from .a3_derive import is_rehearsal_config
        benchmark = BenchmarkConfig.from_yaml(str(_root(args.config)))
        # F7: a REHEARSAL receiver (amend3 derive --rehearsal) builds like the launcher's --rehearsal does.
        plan = CampaignPlan.from_benchmark(benchmark, allow_test_record=is_rehearsal_config(benchmark))
        machine = plan.amendment3["design"]["machine"]
        record = json.loads(a3_transfer._read_zip(args.archive)["manifest.json"])
        try:
            ledger = a3_ledger.load(_ledger_path(args), units=_units())
            state = ledger["units"][record["unit_id"]]["state"]
            if state != f"assigned:{machine}" and not args.force_local:
                parser.error(f"{record['unit_id']} is {state} in the ledger, not assigned:{machine}; "
                             "reassign it on the Mac first (or --force-local)")
        except a3_ledger.LedgerError:
            if not args.force_local:
                raise
        expected_campaign = plan.amendment3["design"]["campaign_id"]
        if args.campaign_id != expected_campaign:
            parser.error(f"this config belongs to campaign {expected_campaign!r}, got {args.campaign_id!r}")
        campaign_dir = _root(args.output_root) / args.campaign_id
        from evodevo.campaign import a3_units_runtime as runtime
        if (campaign_dir / "manifest.json").is_file():
            plan = runtime.restore(plan, campaign_dir)
        result = a3_transfer.import_run(args.archive, campaign_dir, plan, machine=machine)
        print(f"{result['unit_id']}: imported at generation {result['generation']} "
              f"({result['evaluations_used']} evaluations) into {result['run_dir']}")
        return 0
    if command == "export-decisions":
        rehearsal = bool(getattr(args, "rehearsal", False))
        path = a3_transfer.export_decisions(args.machine, _root(args.out), _root(args.search_root),
                                            rehearsal=rehearsal)
        record = json.loads(a3_transfer._read_zip(path)["manifest.json"])
        for skipped in record.get("skipped", []):
            print(f"skipped: {skipped}")
        print(f"decisions exported to {path}")
        return 0
    if command == "check-runs":
        from . import a3_runs
        rows = a3_runs.scan([_root(r) for r in args.roots])
        problems = a3_runs.problems(rows)
        print("\n".join(problems) or f"check-runs PASS: {len(rows)} final record(s), every unit counted once")
        return 1 if problems else 0
    if command == "import-decisions":
        a3_ledger.require_mac(args.force_local)
        if getattr(args, "rehearsal_dir", None) is not None:
            # F7: REHEARSAL decisions into a rehearsal directory; never the registered machines/ dir, never a commit.
            target = a3_alloc.rehearsal_input(_root(args.rehearsal_dir), "decisions directory") / "machines"
            written = a3_transfer.import_decisions(args.archive, target, rehearsal=True, commit=False)
            print("\n".join(str(p) for p in written) or "nothing new: every file was already imported")
            return 0
        written = a3_transfer.import_decisions(args.archive, allow_test=args.allow_test, commit=not args.no_commit)
        print("\n".join(str(p) for p in written) or "nothing new: every file was already imported")
        return 0
    if command in ("capacity", "project"):
        return _capacity(args)
    if command == "throughput":
        from evodevo.campaign import localcfg
        from . import a3_headroom
        journal = getattr(args, "from_journal", None)
        if (journal is None) == (args.bench is None):
            parser.error("give a bench result or --from-journal CAMPAIGN_DIR (one of the two)")
        bench, cells = {}, None
        if journal is not None:
            if not args.task or not args.workers:
                parser.error("--from-journal needs --task and --workers")
            try:
                cells = a3_headroom.journal_cells(_root(journal), args.task, args.stage, args.workers)
            except localcfg.LocalConfigError as exc:
                print(f"refused: {exc}")
                return 2
            source = f"journal of {_root(journal).resolve().name}, {args.task} {args.stage}"
        else:
            bench = json.loads(Path(args.bench).read_text(encoding="utf-8"))
            source = Path(args.bench).name
        print(a3_headroom.throughput_block(bench, measured=source, cells=cells), end="")
        if getattr(args, "write_local_throughput", False):
            path = localcfg.config_path(str(args.local_config) if args.local_config else None)
            settings = a3_headroom.write_local_throughput(bench, path, source=f"amend3 throughput {source}", cells=cells)
            print(f"wrote the throughput: block to {path} ({len(settings['seconds_per_million_steps'])} cell(s))")
        return 0
    parser.error(f"unknown command {command}")
    return 1


def _capacity(args) -> int:
    """Amendment 3.2: ``capacity`` locks E3's evaluations per run; ``project`` prints a plan's calendar."""
    from evodevo.campaign import amend3 as campaign_amend3
    from . import a3_capacity
    config = _root(args.config) if args.config else None
    if args.command == "capacity":
        return a3_capacity.run(args.machine, campaign_id=args.campaign_id, output_root=args.output_root,
                               local_config=args.local_config, workers=args.workers, start=args.start,
                               dry_run=args.dry_run, config=config)
    _config, plan = a3_capacity.machine_plan(args.machine, capacity=False, config=config)
    rate = a3_capacity.Rate(args.machine, args.local_config, args.workers, check_machine=False)
    start = time.time() if args.start is None else campaign_amend3.parse_instant(args.start).timestamp()
    evaluations = args.evaluations
    if evaluations is None and plan.amendment3["design"].get("capacity"):
        evaluations = a3_capacity.compute(plan, rate, start)["evaluations"]
    print("\n".join(a3_capacity.projection_lines(a3_capacity.projection(plan, rate, start, evaluations))))
    return 0


def _release(args) -> int:
    """Old machine: drain the units in its campaign. Mac (or --force-local): mark them released."""
    from evodevo.campaign import a3_units_runtime as runtime
    from evodevo.campaign.checkpoint import latest_checkpoint
    unit_ids = _ids(args.units)
    did = False
    pending_receipts = False
    if args.campaign_id:
        campaign_dir = _root(args.output_root) / args.campaign_id
        from evodevo.campaign.plan import CampaignPlan
        manifest_path = campaign_dir / "manifest.json"
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            plan = CampaignPlan.from_dict(manifest["plan"])
        elif args.config:
            from evodevo.experiments.benchmark import BenchmarkConfig
            from .a3_derive import is_rehearsal_config
            config = BenchmarkConfig.from_yaml(str(_root(args.config)))
            plan = CampaignPlan.from_benchmark(config, allow_test_record=is_rehearsal_config(config))
            manifest = {}
        else:
            raise a3_transfer.TransferError(f"{args.campaign_id} has not started; give its derived --config")
        design = plan.amendment3["design"]
        if args.campaign_id != design.get("campaign_id"):
            raise a3_transfer.TransferError(f"release requires the config for {args.campaign_id!r}")
        known = design.get("units") or {}
        missing = [u for u in unit_ids if u not in known]
        if missing:
            raise a3_transfer.TransferError(f"{missing} are not units of campaign {args.campaign_id}")
        # A re-evaluation or robustness unit goes where its run goes.
        catalog = a3_units.by_id(_units())
        for unit_id in list(unit_ids):
            for other, value in catalog.items():
                if value["kind"] in a3_units.CHAMPION_KINDS and value["requires"] == [unit_id] and other in known \
                        and other not in unit_ids:
                    unit_ids.append(other)
                    print(f"{other} goes with {unit_id}")
        requests = {}
        for unit_id in unit_ids:
            entry = known[unit_id]
            run_key = None
            if entry.get("kind") == "run":
                try:
                    run_key = a3_transfer.run_of_unit(plan, unit_id)[1].run_key
                except a3_transfer.TransferError:
                    run_key = None  # its screen has not been applied: nothing has started
            if entry.get("kind") in a3_units.CHAMPION_KINDS:
                stage_state = (manifest.get("phase_status") or {}).get(entry["key"], {}).get("status")
                if stage_state in {"running", "drained", "complete"}:
                    raise a3_transfer.TransferError(
                        f"{unit_id}: its stage {entry['key']} has started ({stage_state}); a re-evaluation is "
                        "released only before its stage starts")
            requests[unit_id] = run_key
        if any(run_key and (campaign_dir / "runs" / run_key / "run_final.json").is_file()
               and json.loads((campaign_dir / "runs" / run_key / "run_final.json").read_text()).get("status") == "complete"
               for run_key in requests.values()):
            raise a3_transfer.TransferError("a finished run does not move; leave it where it ran")
        runtime.request_release(campaign_dir, requests, args.reason)
        from evodevo.campaign.a3_launch import live_scheduler
        live = live_scheduler(str(_root(args.output_root)), args.campaign_id)
        if live:
            pending_receipts = True
            print(f"release requested: the running scheduler drains {', '.join(unit_ids)} at their next generation "
                  "boundary (see release_receipts.json), then export them with amend3 export-run")
        else:
            for unit_id, run_key in requests.items():
                run_dir = campaign_dir / "runs" / run_key if run_key else None
                state = latest_checkpoint(str(run_dir / "checkpoint")) if run_dir else None
                if run_dir and (final_path := run_dir / "run_final.json").is_file():
                    from evodevo.platform.files import atomic_write_text
                    final = json.loads(final_path.read_text(encoding="utf-8"))
                    final["status"] = "released"
                    atomic_write_text(final_path, json.dumps(final, indent=2, sort_keys=True) + "\n")
                runtime.write_receipt(campaign_dir, unit_id, run_key=run_key,
                                      campaign_id=args.campaign_id, machine=design.get("machine"),
                                      generation=None if state is None else int(state["generation"]),
                                      evaluations_used=None if state is None
                                      else int(state["counters"]["evaluations_used"]),
                                      status="released" if state else "not_started")
            print(f"released {', '.join(unit_ids)} (the campaign is not running)")
        did = True
    if not pending_receipts and _ledger_writable(args):
        ledger = a3_ledger.load(_ledger_path(args), units=_units())
        ledger = a3_ledger.release(ledger, unit_ids, args.reason, machine=args.machine)
        _save(ledger, args, f"{', '.join(unit_ids)} released")
        did = True
    elif args.campaign_id:
        print("When the source has acknowledged the release, copy release_receipts.json to the Mac, "
              f"mark {','.join(unit_ids)} released there and pass --release-receipt to reassign.")
    if not did:
        raise a3_ledger.LedgerError("nothing to do: give --campaign-id on the old machine, or run on the Mac")
    return 0
