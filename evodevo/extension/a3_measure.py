"""Amendment 3 benchmarks and E3 screening on the existing PPO pool."""
from __future__ import annotations

from collections import defaultdict
import dataclasses
import json
import math
from pathlib import Path
import platform
import signal
import statistics

import numpy as np

from . import preflight, rules, spec
from evodevo.platform import files as platform_files

from .a3_io import ROOT, posix_key, sha256, write_json
from .replay_check import machine_info

DOCS = ROOT / "docs/campaign_prep/a3"
SCREEN = DOCS / "A3_SCREEN_DECISIONS.json"
REFERENCE = ROOT / "results/campaign/20260930T044002Z"
BENCH_STEPS = 200_000


def b18(multiplier):
    if not math.isfinite(multiplier) or multiplier <= 0:
        raise ValueError("B18 requires a finite positive 7x7/5x5 multiplier")
    return {"multiplier": multiplier, "eval_budget": 300 if multiplier <= 1.8 else 200,
            "seeds": list(range(3 if multiplier > 2.8 else 5)),
            "rule": "B18: <=1.8:300/s0-4; <=2.8:200/s0-4; >2.8:200/s0-2"}


def _complete(row):
    return bool(row.get("completed")) and row.get("fitness") is not None and math.isfinite(row["fitness"])


def run_items(pool, items, path):
    """Durable, resumable task rows; failures are retained and never hidden."""
    previous = {r["key"]: r for r in preflight._rows(path)}
    done = {key for key, _, task in items if key in previous and _complete(previous[key])
            and previous[key].get("timesteps") == task.timesteps and previous[key].get("seed") == task.seed}
    todo = [(key, meta, task) for key, meta, task in items if key not in done]
    metadata = {key: meta for key, meta, _ in todo}
    for key, _meta, task in todo:
        task.run_key = key
        pool.submit_ppo_task(task, timeout_s=spec.CURVE_TIMEOUT_S)
    for _ in todo:
        completed = pool.next_ppo_result(should_stop=lambda: preflight.STOP["requested"], grace_s=30)
        if completed is None:
            raise InterruptedError("screen/bench interrupted; same command resumes recorded tasks")
        task, result = completed
        row = {"key": task.run_key, **metadata[task.run_key], "seed": task.seed, "timesteps": task.timesteps,
               "fitness": result.fitness, "completed": result.completed, "reason": result.reason,
               "curve": result.curve, "wall_clock_s": result.wall_clock_s,
               "worker_slot": result.worker_slot, "worker_pid": result.worker_pid, "cpu_ids": result.cpu_ids}
        if getattr(result, "cpu_seconds", None) is not None:  # F10: CPU-clocked (bench) pools only
            row["cpu_seconds"] = result.cpu_seconds
        # OPS: when it ran and its limit, as the campaign's own screen rows.
        row.update(started_at=getattr(result, "started_at", None), finished_at=getattr(result, "finished_at", None),
                   cpu_limit_s=getattr(result, "cpu_limit_s", None) or spec.CURVE_TIMEOUT_S)
        preflight._append(path, row)
        print(f"{task.run_key}: {'complete' if _complete(row) else 'FAILED'}", flush=True)
    expected = {key for key, _, _ in items}
    latest = {r["key"]: r for r in preflight._rows(path)}
    return [latest[key] for key in sorted(expected)]


def _open_pool(workers, timeout_clock="wall"):
    if workers < 1:
        raise ValueError("workers must be positive")
    # Same worker initializer, single-thread limits, PPO task evaluator and
    # resume machinery as the extension preflight; portable standard slots.
    # F10: the bench uses the CPU clock (as every Amendment 3.1 campaign pool does), so each
    # training also reports its worker CPU seconds; screens keep the wall clock.
    return preflight.make_pool(workers, "standard", timeout_clock=timeout_clock)


def _close_pool(pool):
    if preflight.STOP["requested"]:
        preflight._terminate_pool(pool)
    else:
        pool.shutdown(wait=True)


def _guard_resume(out, design):
    path = out / "measurement_design.json"
    if path.exists() and json.loads(path.read_text(encoding="utf-8")) != design:
        raise ValueError(f"{out}: measurement inputs changed; use a new output directory")
    write_json(path, design)


def _measurement_identity():
    return {"hostname": platform.node(), "machine": machine_info(),
            "source_sha256": {Path(p).as_posix(): sha256(p) for p in (Path(__file__), Path(preflight.__file__), Path(rules.__file__))}}


def _with_signals(work):
    old = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    preflight.STOP["requested"] = False
    for s in old:
        signal.signal(s, preflight._request_stop)
    try:
        return work()
    finally:
        for s, handler in old.items():
            signal.signal(s, handler)


def fixed_proxies(out, reference=REFERENCE):
    out.mkdir(parents=True, exist_ok=True)
    return preflight.build_bodies(out, Path(reference))


def _budget(task, screen, screened_tasks):
    known = {"Walker-v0": 1_000_000, "UpStepper-v0": 1_200_000}
    if task in known:
        return known[task]
    if screen is None:
        if task in screened_tasks:
            return None
        screen = SCREEN  # Preserve the screen requirement for any other task.
    record = json.loads(Path(screen).read_text(encoding="utf-8"))
    if record.get("label") != "PRODUCTION" or record.get("status") != "FINAL":
        raise ValueError("bench needs completed production screen decisions for new tasks")
    return int(record["tasks"][task]["ppo_timesteps"])


def summarize_bench(rows, budgets, machine, workers, physical_cores):
    groups = defaultdict(list)
    for row in rows:
        if not _complete(row) or row["wall_clock_s"] <= 0:
            raise ValueError("bench contains failed or untimed trainings; no cost decision can be made")
        groups[(row["task"], row["grid"])].append(row)
    baseline = statistics.fmean(r["wall_clock_s"] for r in groups[("Walker-v0", 5)])
    cells = {}
    for (task, grid), data in sorted(groups.items()):
        seconds = [r["wall_clock_s"] for r in data]
        mean = statistics.fmean(seconds)
        budget = budgets[task]
        sd = statistics.stdev(seconds) if len(seconds) > 1 else 0.0
        scale = budget / BENCH_STEPS if budget is not None else None
        by_worker = defaultdict(list)
        for row in data:
            by_worker[str(row["worker_slot"])].append(row["wall_clock_s"])
        cpu = [r["cpu_seconds"] for r in data if r.get("cpu_seconds") is not None]
        cpu_fields = {}
        if cpu and len(cpu) == len(data):  # F10: worker CPU seconds (CPU-clocked bench pools)
            cpu_fields = {"measured_cpu_seconds_mean": statistics.fmean(cpu),
                          "protocol_cpu_seconds_mean": statistics.fmean(cpu) * scale if scale is not None else None}
        cells[f"{task}|{grid}"] = {
            **cpu_fields,
            "task": task, "grid": grid, "trainings": len(data), "measured_timesteps": BENCH_STEPS,
            "protocol_timesteps": budget, "measured_seconds_mean": mean,
            "measured_seconds_sd": sd,
            "protocol_seconds_mean": mean * scale if scale is not None else None,
            "protocol_seconds_sd": sd * scale if scale is not None else None,
            "raw_step_cost_ratio_to_walker5": mean / baseline,
            "protocol_cost_ratio_to_walker5": mean / baseline * budget / 1_000_000 if budget is not None else None,
            "seconds_per_training_per_worker": {k: {"samples": v, "mean": statistics.fmean(v)} for k, v in by_worker.items()}}
    scaling = {task: b18(cells[f"{task}|7"]["measured_seconds_mean"] / cells[f"{task}|5"]["measured_seconds_mean"])
               for task in budgets if f"{task}|7" in cells}
    return {"format": "evodevo-a3-bench-v1", "label": "PRODUCTION", "machine": machine,
            "workers": workers, "physical_cores": physical_cores, "cells": cells, "B18": scaling,
            "method": "Fixed proxy bodies; mean elapsed PPO+evaluation seconds at 200k multiplied by task_budget/200k. "
                      "Protocol fields are null when the budget is still from screen. "
                      "No nonlinear learning/throughput correction. Task ratios use equal 200k budgets; protocol ratios also scale budgets.",
            "raw": rows}


def bench(tasks, grids, workers, trainings, out, screen=None, machine=None):
    out = Path(out)
    if trainings < 1 or not grids or any(n not in (5, 7) for n in grids):
        raise ValueError("bench requires positive trainings and grids 5 and/or 7")
    tasks = list(dict.fromkeys(["Walker-v0", *tasks]))
    grids = sorted(set([5, *grids]))
    from . import a3_units
    screened_tasks = set()
    if screen is None:
        screened_tasks = {task for unit in a3_units.generate()["units"] if unit["kind"] == "screen"
                          for task in (unit["task"], unit["fallback"])}
        if SCREEN.is_file():
            screen = SCREEN
    budgets = {t: _budget(t, screen, screened_tasks) for t in tasks}
    work = out.parent / (out.stem + "_raw")
    work.mkdir(parents=True, exist_ok=True)
    bodies = fixed_proxies(work)
    design = {"tasks": tasks, "grids": grids, "workers": workers, "trainings": trainings,
              "budgets": budgets, "identity": _measurement_identity(), "bodies_sha256": sha256(work / "bodies.json")}
    _guard_resume(work, design)
    from evodevo.morphology.validate import validate_body
    items = []
    labels = list(bodies["bodies"])
    for task in tasks:
        for grid in grids:
            for i in range(trainings):
                label = labels[i % len(labels)]
                body = np.asarray(bodies["bodies"][label]["body"], dtype=int)
                if grid == 7:
                    # Paired physical scaling, not empty padding: repeat
                    # source rows/columns by nearest-neighbour resampling.
                    idx = np.arange(7) * 5 // 7
                    body = body[np.ix_(idx, idx)]
                if not validate_body(body, grid_shape=(grid, grid)).valid:
                    raise ValueError("invalid fixed proxy")
                key = f"bench|{task}|g{grid}|{i}"
                items.append((key, {"task": task, "grid": grid, "proxy": label, "body": body.tolist()},
                              preflight._ppo_task(key, task, body, 20261126 + i, BENCH_STEPS)))
    def execute():
        pool, topology, _ = _open_pool(workers, timeout_clock="cpu")
        try:
            rows = run_items(pool, items, work / "trainings.jsonl")
        finally:
            _close_pool(pool)
        info = machine_info()
        info["name"] = machine or ("mac" if platform.system() == "Darwin" else platform.node())
        result = summarize_bench(rows, budgets, info, workers, topology.physical_count)
        result["proxy_method"] = "Extension's six original Walker evolved/random proxies; 7x7 uses nearest-neighbour 5-to-7 physical scaling. Repeats cycle these fixed proxies."
        sources = [work / "bodies.json", work / "measurement_design.json", work / "trainings.jsonl"]
        if screen is not None and any(t not in {"Walker-v0", "UpStepper-v0"} for t in tasks):
            sources.append(Path(screen))
        if None in budgets.values():
            sources.append(a3_units.REGISTRATION)
        result["provenance"] = input_provenance(sources + measurement_sources(bodies))
        write_json(out, result)
        return result
    return _with_signals(execute)


def input_provenance(paths):
    import subprocess
    return {"commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "inputs": {Path(p).resolve().as_posix(): sha256(p) for p in sorted(map(Path, paths), key=posix_key)}}


def measurement_sources(bodies):
    paths = [Path(b["source"]) for b in bodies["bodies"].values() if "source" in b]
    paths += [ROOT / p for p in ("evodevo/extension/a3_measure.py", "evodevo/extension/preflight.py",
                                 "evodevo/extension/rules.py", "evodevo/extension/spec.py",
                                 "evodevo/experiments/configs/benchmark.yaml",
                                 "results/mutation/mutation_calibration_raw.json")]
    return paths


def random_screen_bodies():
    from .grid_study import make_encoder
    from evodevo.morphology.metrics import body_label
    from evodevo.morphology.validate import validate_body
    bodies = {}
    for index, arm in enumerate(("rule_based", "nca", "direct_v")):
        encoder = make_encoder(arm, 5)
        found = 0
        for attempt in range(100_000):
            entropy = [20261125, index, attempt]
            genome = encoder.random_genome(np.random.default_rng(entropy))
            body = encoder.decode(genome)
            if validate_body(body).valid:
                label = f"{arm}:ceiling:{found}"
                bodies[label] = {"arm": arm, "body": body.tolist(), "genome": encoder.serialize_genome(genome),
                                 "rng_seed": entropy, "body_hash": body_label(body)}
                found += 1
                if found == 4:
                    break
        if found != 4:
            raise ValueError(f"could not sample four valid {arm} ceiling bodies")
    return bodies


def screen_decision(task, curves, noise, random_rows):
    valid_curves = {r["body"]: r["curve"] for r in curves if _complete(r) and r.get("curve")}
    budget = dataclasses.asdict(rules.decide_budget(task, valid_curves))
    repeats = defaultdict(list)
    for row in noise:
        if _complete(row):
            repeats[row["body"]].append(row["fitness"])
    seeds = dataclasses.asdict(rules.decide_seeds(task, repeats))
    chosen = budget["ppo_timesteps"]
    proxy_values = [rules.fitness_at(c, chosen) for c in valid_curves.values() if len(c) >= 20]
    random_values = [r["fitness"] for r in random_rows if _complete(r) and r.get("timesteps") == chosen]
    best_proxy = max(proxy_values) if proxy_values else None
    best_random = max(random_values) if random_values else None
    floor = budget["branch"] == "non_learning"
    ceiling = best_proxy is not None and best_random is not None and best_random >= 0.9 * best_proxy
    # An interrupted/failed measurement is not evidence of a biological gate.
    complete = (len(valid_curves) == 6 and all(len(c) >= 20 for c in valid_curves.values())
                and len(noise) == 24 and all(_complete(r) for r in noise)
                and len(random_rows) == 12 and len(random_values) == 12)
    returns = [v for c in valid_curves.values() for _, v in c] + random_values
    returns += [r["fitness"] for r in noise if _complete(r)]
    return {"task": task, "ppo_timesteps": chosen, "ppo_seeds": seeds["ppo_seeds"],
            "D6": budget, "D16": seeds, "FLOOR": floor, "CEILING": ceiling,
            "best_proxy_at_chosen_budget": best_proxy, "best_random_at_chosen_budget": best_random,
            "ceiling_timesteps": chosen,
            "minimum_valid_episode_return": min(returns) if returns else None,
            "measurements_complete": complete, "passed": complete and not floor and not ceiling,
            "ceiling_method": "12 random bodies and best proxy checkpoint at the same chosen D6 budget"}


def screen(tasks, fallbacks, workers, out, decisions=SCREEN):
    out, decisions = Path(out), Path(decisions)
    if len(set(tasks)) != len(tasks) or not tasks:
        raise ValueError("screen tasks must be distinct")
    out.mkdir(parents=True, exist_ok=True)
    bodies = fixed_proxies(out)
    random_path = out / "random_bodies.json"
    if not random_path.exists():
        write_json(random_path, random_screen_bodies())
    random_bodies = json.loads(random_path.read_text(encoding="utf-8"))
    _guard_resume(out, {"tasks": tasks, "fallbacks": fallbacks, "workers": workers,
                        "identity": _measurement_identity(), "bodies_sha256": sha256(out / "bodies.json"),
                        "random_bodies_sha256": sha256(random_path)})
    def execute():
        pool, _, _ = _open_pool(workers)
        measured, selected = {}, {}
        try:
            for primary in tasks:
                for task in [primary, *([fallbacks[primary]] if primary in fallbacks else [])]:
                    curves = [(f"curve|{task}|{label}", {"task": task, "body": label},
                               preflight._ppo_task("", task, b["body"], spec.CURVE_SEED, 2_000_000, 100_000))
                              for label, b in bodies["bodies"].items()]
                    curve_rows = run_items(pool, curves, out / "curves.jsonl")
                    budget = rules.decide_budget(task, {r["body"]: r["curve"] for r in curve_rows if _complete(r)})
                    from evodevo.evaluation.ppo_runner import ppo_seed
                    noise = [(f"noise|{task}|{label}|{rep}", {"task": task, "body": label, "rep": rep},
                              preflight._ppo_task("", task, b["body"], ppo_seed(spec.NOISE_SEED_BASE, rep), budget.ppo_timesteps))
                             for rep in range(4) for label, b in bodies["bodies"].items()]
                    random = [(f"random|{task}|{label}|{budget.ppo_timesteps}", {"task": task, "body": label, "arm": b["arm"]},
                               preflight._ppo_task("", task, b["body"], 20261127, budget.ppo_timesteps))
                              for label, b in random_bodies.items()]
                    noise_rows = run_items(pool, noise, out / "noise.jsonl")
                    random_rows = run_items(pool, random, out / "random.jsonl")
                    decision = screen_decision(task, curve_rows, noise_rows, random_rows)
                    measured[task] = decision
                    if not decision["measurements_complete"]:
                        raise ValueError(f"{task}: incomplete/failed screening measurements; no fallback gate inferred")
                    if decision["passed"]:
                        selected[primary] = task
                        break
        finally:
            _close_pool(pool)
        record = {"format": "evodevo-a3-screen-decisions-v1", "status": "FINAL", "label": "PRODUCTION",
                  "selected": selected, "tasks": measured, "machine": machine_info(),
                  "rules": ["D6 registered knee/85%-ordering fallback, cap 1.5M", "D16 unbiased max-of-2, four repeats",
                            "FLOOR non_learning", "CEILING best_random_at_chosen_budget >= 0.9*best_proxy_at_chosen_budget",
                            "Fallback only after primary fails a gate"],
                  "provenance": input_provenance([out / name for name in ("bodies.json", "random_bodies.json",
                                                                          "curves.jsonl", "noise.jsonl", "random.jsonl",
                                                                          "measurement_design.json")] + measurement_sources(bodies))}
        write_json(decisions, record)
        platform_files.atomic_write_text(decisions.with_suffix(".md"), "# Amendment 3 screen decisions\n\nGENERATED; do not edit.\n\n" +
                                               "```json\n" + json.dumps(record, indent=2, sort_keys=True) + "\n```\n")
        return record
    return _with_signals(execute)
