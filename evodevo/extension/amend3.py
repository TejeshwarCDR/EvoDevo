"""Fitness-blind grid study and original-campaign PPO replay (Amendment 3)."""
from __future__ import annotations

import argparse
from pathlib import Path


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
    bench.add_argument("--machine", choices=("lab", "msi", "mac", "i7"))
    bench.add_argument("--screen", type=Path, default=Path("docs/campaign_prep/a3/A3_SCREEN_DECISIONS.json"))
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
        derive = commands.add_parser(command)
        derive.add_argument("--machine", choices=("lab", "msi", "mac", "i7"), required=True)
        if command == "derive":
            derive.add_argument("--screen", type=Path)
            derive.add_argument("--grid", type=Path, default=Path("docs/campaign_prep/a3/A3_GRID_DECISIONS.json"))
            derive.add_argument("--bench", type=Path, nargs="+", action="extend", default=[])
            derive.add_argument("--lab-estimate", type=Path, default=Path("docs/campaign_prep/ext/final_estimate_a2.json"))
            derive.add_argument("--rehearsal", type=Path,
                                help="rehearsal spec (evodevo-a3-rehearsal-v1); needs --out under results/ and "
                                     "REHEARSAL-labelled inputs; writes a REHEARSAL plan, never a registered config")
            derive.add_argument("--out", type=Path, help="rehearsal output directory (with --rehearsal only)")
        else:
            derive.add_argument("--rehearsal-dir", type=Path, help="check a rehearsal plan written by derive --rehearsal")
    args = parser.parse_args(argv)
    if args.command in {"bench", "screen", "derive", "check"}:
        try:
            if args.command == "bench":
                from .a3_measure import bench
                bench(args.tasks.split(","), [int(n) for n in args.grid.split(",")], args.workers,
                      args.trainings, args.out, args.screen, args.machine)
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
