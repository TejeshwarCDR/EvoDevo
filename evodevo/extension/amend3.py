"""Fitness-blind grid study and original-campaign PPO replay (Amendment 3)."""
from __future__ import annotations

import argparse
from pathlib import Path


MACHINE_CHOICES = ("lab", "lab2", "msi", "mac", "i7", "acer", "lenovo")
F6_MACHINES = ("acer", "msi", "lenovo", "lab", "lab2")
F6_COMMANDS = ("units", "assign", "reassign", "release", "ledger", "export-run", "import-run",
               "export-decisions", "import-decisions", "throughput", "check-runs", "capacity", "project")


def f7_rehearsal(args) -> bool:
    """F7: derive/check of an Amendment 3.1 machine-shaped rehearsal (spec format evodevo-a3-rehearsal-v2)."""
    import json
    if args.command == "derive" and getattr(args, "rehearsal", None) is not None:
        try:
            return json.loads(Path(args.rehearsal).read_text(encoding="utf-8")).get("format") == \
                "evodevo-a3-rehearsal-v2"
        except (OSError, ValueError):
            return False
    if args.command == "check" and getattr(args, "rehearsal_dir", None) and args.machine in F6_MACHINES:
        record = Path(args.rehearsal_dir) / f"A3_{args.machine.upper()}_REHEARSAL_DECISIONS.json"
        try:
            return json.loads(record.read_text(encoding="utf-8")).get("format") == "evodevo-a3-machine-decisions-v2"
        except (OSError, ValueError):
            return False
    return False


def _f6_parsers(commands):
    """F6 work units, ledger, offloading and decision transfer (AMENDMENT_3_1 change 7)."""
    def force(command):
        command.add_argument("--force-local", action="store_true",
                             help="change the ledger on a machine other than the Mac (recorded)")

    def ledger_option(command):
        command.add_argument("--ledger", type=Path, help="F7 rehearsals: a ledger copy under results/ "
                                                         "(default docs/campaign_prep/a3/A3_LEDGER.json)")
    units = commands.add_parser("units", help="write docs/campaign_prep/a3/A3_UNITS.json from the registration")
    units.add_argument("--check", action="store_true")
    assign = commands.add_parser("assign", help="initial allocation (AMENDMENT_3_1 section 4) into A3_LEDGER.json")
    force(assign)
    reassign = commands.add_parser("reassign", help="move units to another machine (logged with a reason)")
    reassign.add_argument("--units", required=True, help="comma-separated unit IDs")
    reassign.add_argument("--to", required=True, dest="to")
    reassign.add_argument("--reason", required=True)
    reassign.add_argument("--before", help="place them before this unit in the target's queue")
    reassign.add_argument("--rehearsal-dir", type=Path,
                          help="F8b, with --ledger COPY: the rehearsal plans derived from that copy (their units "
                               "move only once released)")
    reassign.add_argument("--release-receipt", action="append", type=Path, default=[],
                          help="acknowledged release_receipts.json copied from a source campaign (repeatable)")
    force(reassign)
    ledger_option(reassign)
    release = commands.add_parser("release", help="drain units at their next generation boundary and give them up")
    release.add_argument("--units", required=True)
    release.add_argument("--reason", default="released for reassignment")
    release.add_argument("--campaign-id", help="the campaign that runs them (on the old machine)")
    release.add_argument("--config", type=Path, help="the source config if the campaign has not started")
    release.add_argument("--output-root", default="results/campaign")
    release.add_argument("--machine", help="the machine giving them up (default: the ledger owner)")
    force(release)
    ledger_option(release)
    ledger = commands.add_parser("ledger", help="show the ledger, mark units, or apply Amendment 3.2 or 3.3 (Mac)")
    ledger.add_argument("action", choices=("show", "mark", "apply-3.2", "apply-3.3"))
    ledger.add_argument("--units")
    ledger.add_argument("--state", choices=("running", "done", "not_run", "withdrawn"))
    ledger.add_argument("--machine")
    ledger.add_argument("--reason")
    force(ledger)
    ledger_option(ledger)
    export_run = commands.add_parser("export-run", help="archive a released run at its last checkpoint")
    export_run.add_argument("--unit", required=True)
    export_run.add_argument("--campaign-id", required=True)
    export_run.add_argument("--output-root", default="results/campaign")
    export_run.add_argument("--out", type=Path, default=Path("results/a3/outbox"))
    import_run = commands.add_parser("import-run", help="place an exported run into this machine's campaign")
    import_run.add_argument("archive", type=Path)
    import_run.add_argument("--campaign-id", required=True)
    import_run.add_argument("--config", type=Path, required=True, help="this machine's derived config")
    import_run.add_argument("--output-root", default="results/campaign")
    force(import_run)
    ledger_option(import_run)
    export_decisions = commands.add_parser("export-decisions",
                                           help="zip this machine's screen and bench decisions into results/a3/outbox/")
    export_decisions.add_argument("--machine")
    export_decisions.add_argument("--out", type=Path, default=Path("results/a3/outbox"))
    export_decisions.add_argument("--search-root", type=Path, default=Path("results"))
    export_decisions.add_argument("--rehearsal", action="store_true",
                                  help="F8b: export REHEARSAL decisions (from results/a3/rehearsal) instead of PRODUCTION")
    import_decisions = commands.add_parser("import-decisions", help="Mac: verify and commit a decisions archive")
    import_decisions.add_argument("archive", type=Path)
    import_decisions.add_argument("--no-commit", action="store_true")
    import_decisions.add_argument("--allow-test", action="store_true")
    import_decisions.add_argument("--rehearsal-dir", type=Path,
                                  help="F7: place REHEARSAL decisions under DIR/machines/ (inside results/), never commit")
    force(import_decisions)
    throughput = commands.add_parser("throughput", help="print the campaign.local.yaml throughput block of a bench, "
                                                             "or (OPS) of a campaign's own journal")
    throughput.add_argument("bench", type=Path, nargs="?")
    throughput.add_argument("--from-journal", type=Path, metavar="CAMPAIGN_DIR",
                            help="OPS: measure it from this campaign's journal (only read), with --task and --workers")
    throughput.add_argument("--task", help="with --from-journal: the task, such as Walker-v0")
    throughput.add_argument("--stage", choices=("main", "reeval", "robustness"), default="main")
    throughput.add_argument("--workers", type=int, help="with --from-journal: the worker count the campaign ran")
    throughput.add_argument("--write-local-throughput", action="store_true",
                            help="F10: also write it into campaign.local.yaml (untracked)")
    throughput.add_argument("--local-config", type=Path, default=None)
    capacity = commands.add_parser("capacity", help="Amendment 3.2 d: compute E3's evaluations per run on this machine "
                                                    "and lock them in the run state (once, at E3 launch)")
    project = commands.add_parser("project", help="print when each unit of a machine's plan would start and finish")
    for command in (capacity, project):
        command.add_argument("--machine", required=True, choices=("lab", "lab2"))
        command.add_argument("--config", type=Path, help="default: the machine's latest derived config")
        command.add_argument("--local-config", type=Path, help="default: campaign.local.yaml")
        command.add_argument("--workers", type=int, help="default: the launcher's")
        command.add_argument("--start", help="ISO time with its UTC offset (default: now)")
    capacity.add_argument("--campaign-id")
    capacity.add_argument("--output-root", default="results/campaign")
    capacity.add_argument("--dry-run", action="store_true", help="print the result; write nothing")
    project.add_argument("--evaluations", type=int, help="E3 evaluations per run (default: by the capacity rule)")
    check_runs = commands.add_parser("check-runs", help="F8b: refuse a unit with two final records, or a rehearsal/"
                                                        "surrogate run, under the given result directories")
    check_runs.add_argument("roots", nargs="+", type=Path)


def bench_report(result: dict, args, out=print) -> int:
    """F10: after a bench, print each task's CPU seconds per training on this machine against the plan's
    CPU-time limit (ratio below 2 is flagged), and with --write-local-throughput write the throughput block."""
    from evodevo.campaign import localcfg
    from evodevo.campaign.plan import CampaignPlan
    from evodevo.experiments.benchmark import BenchmarkConfig
    from . import a3_headroom
    local_path = localcfg.config_path(str(args.local_config) if args.local_config else None)
    machine = args.machine
    if machine is None:
        try:
            machine = localcfg.load(local_path)["machine_id"] if Path(local_path).is_file() else None
        except localcfg.LocalConfigError:
            machine = None
    config = args.config or (a3_headroom.machine_config(machine) if machine in F6_MACHINES else None)
    cells = a3_headroom.bench_cells(result)
    out("CPU seconds per training on this machine (bench), per 1M PPO steps:")
    for cell, value in cells.items():
        cpu = value.get("cpu_mean")
        out(f"  {cell}: elapsed {value['mean']:,.0f} s, CPU {f'{cpu:,.0f} s' if cpu else 'n/a'}")
    if config is None:
        out("CPU-time limits: no derived config for this machine (give --config or --machine acer|msi|lenovo|lab)")
    else:
        plan = CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config)))
        out(f"CPU-time headroom against {config} (ratio = limit / CPU seconds per training; warned below "
            f"{a3_headroom.HEADROOM_WARN_BELOW:g}):")
        for line in a3_headroom.headroom_lines(a3_headroom.headroom(a3_headroom.plan_limits(plan), cells)):
            out(line)
    if args.write_local_throughput:
        settings = a3_headroom.write_local_throughput(result, local_path, source=f"amend3 bench {Path(args.out).name}")
        out(f"wrote the throughput: block to {local_path} ({len(settings['seconds_per_million_steps'])} cell(s))")
    else:
        out("(not written: add --write-local-throughput to put the throughput: block into campaign.local.yaml)")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    grid = commands.add_parser("grid-study", help="no physics; n<10000 is a scaled smoke, never deployable")
    grid.add_argument("--sizes", default="5,7,9,11")
    grid.add_argument("--n", type=int, default=10000)
    grid.add_argument("--seed", type=int, default=0)
    grid.add_argument("--out", type=Path, required=True)
    grid.add_argument("--workers", type=int, default=1)
    grid.add_argument("--decisions", type=Path,
                      default=Path("docs/campaign_prep/a3/A3_GRID_DECISIONS.json"))
    replay = commands.add_parser("replay-check", help="retrain the frozen fixture, single-threaded")
    replay.add_argument("--subset", choices=("walker", "all"), default="all")
    replay.add_argument("--out", type=Path, required=True)
    replay.add_argument("--fixture", type=Path, default=None)
    bench = commands.add_parser("bench", help="fixed-proxy 200k timing benchmark")
    bench.add_argument("--tasks", required=True)
    bench.add_argument("--grid", default="5")
    bench.add_argument("--workers", type=int, required=True)
    bench.add_argument("--trainings", type=int, required=True)
    bench.add_argument("--out", type=Path, required=True)
    bench.add_argument("--machine", choices=MACHINE_CHOICES)
    bench.add_argument("--screen", type=Path,
                       help="FINAL screen decisions for protocol-budget estimates; pending candidates can be "
                            "benched per 1M steps before screening")
    bench.add_argument("--write-local-throughput", action="store_true",
                       help="F10: write the measured throughput: block into campaign.local.yaml (untracked; "
                            "cells measured earlier and not measured again are kept)")
    bench.add_argument("--local-config", type=Path, default=None,
                       help="F10: the campaign.local.yaml to write (default: $EVODEVO_NOTIFY_CONFIG, else "
                            "./campaign.local.yaml)")
    bench.add_argument("--config", type=Path, default=None,
                       help="F10: the derived config whose CPU-time limits the headroom table uses (default: "
                            "the latest campaign_a3_<machine>.yaml of --machine, else of campaign.local.yaml's "
                            "machine_id)")
    screen = commands.add_parser("screen", help="E3 proxy curves, repeats and random-body gates")
    screen.add_argument("--tasks", required=True)
    screen.add_argument("--fallbacks", default="")
    screen.add_argument("--workers", type=int, required=True)
    screen.add_argument("--out", type=Path, required=True)
    screen.add_argument("--decisions", type=Path, default=Path("docs/campaign_prep/a3/A3_SCREEN_DECISIONS.json"))
    screen.add_argument("--local-config", type=Path, default=None,
                        help="F5: campaign.local.yaml for notifications and heartbeats (default: "
                             "$EVODEVO_NOTIFY_CONFIG, else ./campaign.local.yaml if present; none = no notifications)")
    for command in ("derive", "check"):
        derive = commands.add_parser(command, help=(
            "F6: acer|msi|lenovo|lab|lab2 from A3_LEDGER.json; lab|msi|mac|i7 with --rehearsal (3.0 plans)"
            if command == "derive" else "byte-for-byte check of derived configs (or --units)"))
        derive.add_argument("--machine", choices=MACHINE_CHOICES, required=command == "derive")
        derive.add_argument("--revision", type=int, help="F6: config revision (default: next/latest)")
        if command == "check":
            derive.add_argument("--units", action="store_true", help="F6: check A3_UNITS.json")
        if command == "derive":
            derive.add_argument("--screen", type=Path)
            derive.add_argument("--grid", type=Path, default=Path("docs/campaign_prep/a3/A3_GRID_DECISIONS.json"))
            derive.add_argument("--bench", type=Path, nargs="+", action="extend", default=[],
                                help="3.0 rehearsal benchmarks; F6 lab: the B18 benchmark for E4")
            derive.add_argument("--lab-estimate", type=Path, default=Path("docs/campaign_prep/ext/final_estimate_a2.json"))
            derive.add_argument("--rehearsal", type=Path,
                                help="rehearsal spec (evodevo-a3-rehearsal-v1); needs --out under results/ and "
                                     "REHEARSAL-labelled inputs; writes a REHEARSAL plan, never a registered config")
            derive.add_argument("--out", type=Path, help="rehearsal output directory (with --rehearsal only)")
            derive.add_argument("--ledger", type=Path, help="F7 rehearsal (v2 spec): a ledger copy under results/")
            derive.add_argument("--imported", type=Path,
                                help="F7 rehearsal (v2 spec): imported-decisions directory under results/")
            derive.add_argument("--ledger-revision", type=int,
                                help="F10, with --revision R: re-derive existing revision R at this later ledger "
                                     "revision; only a reorder of the same units is allowed (a machine that has "
                                     "not started)")
        else:
            derive.add_argument("--rehearsal-dir", type=Path, help="check a rehearsal plan written by derive --rehearsal")
    _f6_parsers(commands)
    args = parser.parse_args(argv)
    if f7_rehearsal(args):
        from . import a3_cli
        return a3_cli.run(args, parser)
    if args.command in F6_COMMANDS or (args.command == "derive" and args.machine in F6_MACHINES
                                       and args.rehearsal is None) or (
            args.command == "check" and (args.units or (args.machine in F6_MACHINES and not args.rehearsal_dir))):
        from . import a3_cli
        return a3_cli.run(args, parser)
    if args.command == "check" and args.machine is None:
        parser.error("check needs --machine or --units")
    if args.command == "derive" and args.rehearsal is None and args.machine in {"mac", "i7"}:
        parser.error("mac and i7 derive only REHEARSAL plans (--rehearsal): under Amendment 3.1 the Mac runs no "
                     "experiments and i7 is not an executor")
    if args.command in {"bench", "screen", "derive", "check"}:
        try:
            if args.command == "bench":
                from .a3_measure import bench
                result = bench(args.tasks.split(","), [int(n) for n in args.grid.split(",")], args.workers,
                               args.trainings, args.out, args.screen, args.machine)
                return bench_report(result, args)
            elif args.command == "screen":
                from .a3_measure import screen
                from evodevo.campaign.localcfg import LocalConfigError
                from evodevo.campaign.screen_events import ScreenEvents
                fallbacks = dict(pair.split(":") for pair in args.fallbacks.split(",") if pair)
                tasks = args.tasks.split(",")
                try:
                    events = ScreenEvents.from_path(args.local_config, tasks=tasks, fallbacks=fallbacks,
                                                    workers=args.workers, out_dir=args.out)
                except LocalConfigError as exc:
                    parser.error(f"local config: {exc}")
                with events:
                    record = screen(tasks, fallbacks, args.workers, args.out, args.decisions)
                    events.decisions(record)
            elif args.command == "derive":
                from .a3_derive import write
                if (args.rehearsal is None) != (args.out is None):
                    parser.error("--rehearsal and --out go together")
                extra = {"rehearsal": args.rehearsal, "output_root": args.out} if args.rehearsal else {}
                record = write(args.machine, screen=args.screen, grid=args.grid, bench=args.bench,
                               lab_estimate=args.lab_estimate, **extra)
                if args.rehearsal:
                    print(f"{record['campaign_id']}: label={record['label']} lock={record['lock_hash']} "
                          f"plan={record['plan_hash']}")
                else:
                    print(f"a3-{args.machine}: lock={record['lock_hash']} plan={record['plan_hash']}")
            else:
                from .a3_derive import check
                if args.rehearsal_dir:
                    problems = check(args.machine, output_root=args.rehearsal_dir, rehearsal=True)
                else:
                    problems = check(args.machine)
                if problems:
                    print("\n".join(problems))
                    return 1
                print(f"{'rehearsal-' if args.rehearsal_dir else ''}a3-{args.machine}: byte-for-byte check PASS")
        except (OSError, ValueError, KeyError, InterruptedError) as exc:
            parser.error(str(exc))
        return 0
    if args.command == "grid-study":
        from evodevo.extension.grid_study import run_study
        try:
            sizes = [int(s) for s in args.sizes.split(",")]
            run_study(sizes, args.n, args.seed, args.out, args.decisions, args.workers)
        except ValueError as exc:
            parser.error(str(exc))
        return 0
    from evodevo.extension.replay_check import replay_check
    return replay_check(args.out, args.subset, args.fixture)
