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
    args = parser.parse_args(argv)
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
