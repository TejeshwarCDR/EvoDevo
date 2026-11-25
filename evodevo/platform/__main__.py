"""python -m evodevo.platform stop|alive --campaign-dir DIR (Amendment 3, F2).

The platform-level stop primitives. F3's control CLI is meant to be the
operator's interface; until it exists these are the way to stop a Windows
campaign:

    stop --campaign-dir DIR [--wait-s N] [--kill-after]
        graceful: write stop.request; the scheduler lets in-flight trainings
        finish within its --grace-s and exits (as SIGINT does on POSIX).
        --wait-s waits for the scheduler to exit; --kill-after then kills the
        whole tree (Job Object on Windows, process group on POSIX) if it has not.
    stop --campaign-dir DIR --kill
        immediate: kill the whole tree now (in-flight trainings are lost and
        rerun from their start on resume; AMENDMENT_3_1 change 6).
    alive --campaign-dir DIR
        prints the scheduler pid from scheduler.pgid and whether it runs (exit 0 alive, 1 not).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from . import paths, process


def _scheduler_id(campaign_dir):
    try:
        with open(os.path.join(campaign_dir, paths.SCHEDULER_PGID), encoding="ascii") as handle:
            return int(handle.read().strip())
    except (OSError, ValueError):
        return None


def _kill(campaign_dir, ident):
    campaign_id = os.path.basename(os.path.normpath(campaign_dir))
    return process.terminate_tree(pid=ident, pgid=ident, job=process.job_name(campaign_id))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m evodevo.platform", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    stop = sub.add_parser("stop")
    stop.add_argument("--campaign-dir", required=True)
    stop.add_argument("--kill", action="store_true")
    stop.add_argument("--wait-s", type=float, default=0.0)
    stop.add_argument("--kill-after", action="store_true")
    alive = sub.add_parser("alive")
    alive.add_argument("--campaign-dir", required=True)
    args = parser.parse_args(argv)
    ident = _scheduler_id(args.campaign_dir)
    if args.command == "alive":
        state = process.group_alive(ident) if ident else None
        print(f"scheduler {ident if ident else 'unknown'}: {'running' if state else 'not running'}")
        return 0 if state else 1
    if args.kill:
        print("killed the process tree" if _kill(args.campaign_dir, ident) else "nothing to kill")
        return 0
    path = process.request_stop(args.campaign_dir, reason="python -m evodevo.platform stop")
    print(f"stop requested: {path}")
    deadline = time.monotonic() + max(0.0, args.wait_s)
    while ident and process.group_alive(ident) and time.monotonic() < deadline:
        time.sleep(1.0)
    if ident and process.group_alive(ident):
        if args.kill_after:
            print("scheduler still running; killing the process tree")
            _kill(args.campaign_dir, ident)
        elif args.wait_s:
            print("scheduler still running (stop request pending)")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
