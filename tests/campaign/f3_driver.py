"""F3 test driver: one Amendment 3 test-world campaign in a process of its own.

    python tests/campaign/f3_driver.py -m evodevo.campaign --campaign-id NAME --world DIR
        [--mode surrogate|real] [--workers N] [--sleep S] [--kill-at-eval K] [--timeout-s T]

The ``-m evodevo.campaign`` arguments are only there so the command line looks
like a scheduler's to ``ctl`` (scheduler_pid, stop-oa); this file is run as a
script. It builds the I2 test world (a2_helpers + an amendment3 block) under
``--world`` (the same world for every run, so plans are identical), runs the
real CampaignScheduler on it, and records launch_context.json and
scheduler.pgid as the CLI does.

``--mode real`` uses the real EvaluationPool (spawned workers, CPU-time
timeouts, suspend/resume) with deterministic debug trainings instead of PPO:
each task sleeps ``--sleep`` seconds in its worker and returns the surrogate
fitness of its body and PPO seed. ``--kill-at-eval K`` SIGKILLs this process
when the K-th evaluation row is logged, i.e. in the middle of a generation.

Only standard-library imports at module level: spawned workers re-import this
file as __mp_main__ before their initializer pins thread counts.
"""
import os
import sys


def main(argv):
    import argparse
    import json
    import signal
    import time
    from pathlib import Path
    from types import SimpleNamespace

    repo = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo))
    parser = argparse.ArgumentParser()
    parser.add_argument("-m", dest="module")
    parser.add_argument("--campaign-id", required=True)
    parser.add_argument("--world", required=True)
    parser.add_argument("--mode", default="surrogate", choices=("surrogate", "real"))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--sleep", type=float, default=0.05)
    parser.add_argument("--kill-at-eval", type=int, default=0)
    parser.add_argument("--timeout-s", type=float, default=120.0)
    parser.add_argument("--no-stages", action="store_true")
    parser.add_argument("--phases", type=int, default=0, help="keep only the first N phases (0 = all)")
    args = parser.parse_args(argv)

    import dataclasses
    import numpy as np

    import evodevo.campaign.scheduler as scheduler_module
    from evodevo.campaign.plan import CampaignPlan
    from evodevo.campaign.scheduler import CampaignScheduler
    from evodevo.evaluation.ppo_runner import evaluate_body_surrogate
    from evodevo.parallel.worker_pool import EvaluationPool
    from tests.campaign.a2_helpers import make_original, make_plan

    world = Path(args.world)
    original = world / "orig"
    if not (original / "manifest.json").is_file():
        make_original(original)
    plan = make_plan(original, timeout=args.timeout_s)
    if args.phases:
        plan = dataclasses.replace(plan, phases=plan.phases[:args.phases])
    if args.no_stages or args.phases:
        kept = {phase.key for phase in plan.phases}
        sequence = [key for key in plan.amendment2["sequence"] if key in kept]
        plan = dataclasses.replace(plan, stages=(), amendment2={**plan.amendment2, "sequence": sequence})
    spec = {"cache_enabled": True, "stop_dispatch_at": "2099-01-01T00:00:00+05:30", "block_start_rule": None}
    estimate = {"format": "evodevo-estimate-v2",
                "result": {"phase_h": {p.key: {"p95": 1.0} for p in plan.phases}}}
    plan = CampaignPlan._with_amendment3(plan, SimpleNamespace(amendment3=spec), estimate, "estimate.json")
    scheduler_module.run_subprocess = lambda root, key, alerts=None, **kw: {"ok": True}

    if args.mode == "real":
        original_submit = EvaluationPool.submit_ppo_task

        def submit(self, task, timeout_s=None):
            fitness = evaluate_body_surrogate(np.asarray(task.body), task=task.task, seed=task.seed).fitness
            task.debug_meta = {"sleep_s": args.sleep, "fitness": float(fitness)}
            return original_submit(self, task, timeout_s=timeout_s)
        EvaluationPool.submit_ppo_task = submit

    if args.kill_at_eval:
        from evodevo.evolution.logging import RunLogger
        seen = [0]
        original_log = RunLogger.log

        def log(self, *a, **k):
            result = original_log(self, *a, **k)
            seen[0] += 1
            if seen[0] >= args.kill_at_eval:
                os.kill(os.getpid(), signal.SIGKILL)
            return result
        RunLogger.log = log

    output_root = world / "campaigns"
    root = output_root / args.campaign_id
    root.mkdir(parents=True, exist_ok=True)
    # F4: this pre-governor test world runs with the governor off unless its
    # campaign.local.yaml has a governor block (the F4 tests write one).
    from evodevo.campaign import localcfg
    localcfg.GOVERNOR_DEFAULTS["enabled"] = False
    local_config = world / "campaign.local.yaml"
    scheduler = CampaignScheduler(plan, args.campaign_id, output_root=str(output_root), workers=args.workers,
                                  mode=args.mode, no_mirror=True, local_config=str(local_config),
                                  cpu_profile="unpinned", grace_s=30)
    relaunch = [sys.executable, str(Path(__file__).resolve()), "-m", "evodevo.campaign",
                "--campaign-id", args.campaign_id, "--world", str(world), "--mode", args.mode,
                "--workers", str(args.workers), "--sleep", str(args.sleep), "--timeout-s", str(args.timeout_s)]
    relaunch += ["--no-stages"] if args.no_stages else []
    relaunch += ["--phases", str(args.phases)] if args.phases else []
    (root / "launch_context.json").write_text(json.dumps({
        "campaign_id": args.campaign_id, "scheduler_argv": relaunch[2:], "relaunch_argv": relaunch,
        "python": sys.executable, "repo_root": str(world), "profile": "", "output_root": str(output_root),
        "local_config": str(local_config), "workers": args.workers, "scheduler_pid": os.getpid(),
        "recorded_at": time.time(), "env": {"PYTHONPATH": str(repo)}}))
    (root / "scheduler.pgid").write_text(f"{os.getpgrp()}\n")
    scheduler.run()
    print(f"driver exit: stop_requested={scheduler.stop_requested}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
