"""Deterministic, input-hashed Amendment 3 machine plans and verification."""
from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
import json
from pathlib import Path
import subprocess

import yaml

from evodevo.campaign import amend3
from evodevo.campaign.amend2 import SEED_BASE_REEVAL
from evodevo.campaign.plan import CampaignPlan, RunPlan
from evodevo.core.config import ExperimentConfig
from evodevo.evolution.samplers import arm_stream_entropy
from evodevo.experiments.benchmark import BenchmarkConfig, _resolved_arm_kwargs, check_fairness, resolve_configs
from evodevo.experiments.lock_hash import compute_lock_hash
from evodevo.platform import files as platform_files

from .a3_io import ROOT, posix, posix_key, sha256, write_json
from .a3_measure import DOCS, SCREEN, b18

FORMAT = "evodevo-a3-machine-decisions-v1"
MACHINES = ("lab", "msi", "mac", "i7")
STARTS = {"msi": "2026-11-28T12:00:00+05:30", "lab": "2026-12-05T18:00:00+05:30",
          "mac": "2026-11-29T12:00:00+05:30", "i7": "2026-12-01T12:00:00+05:30"}
STOP = "2026-12-18T18:00:00+05:30"
TASK_DEADLINE = "2026-12-16T18:00:00+05:30"
REEVAL_DEADLINE = "2026-12-14T18:00:00+05:30"
ARMS = ("nca", "rule_based", "direct", "direct_v")
I7_ARMS = ("nca", "rule_based", "direct_v", "direct")
DEFAULT_GRID = DOCS / "A3_GRID_DECISIONS.json"
DEFAULT_LAB = ROOT / "docs/campaign_prep/ext/final_estimate_a2.json"
I2 = DOCS / "reports/I2.md"
# Rehearsals (I7): tiny-budget plans from synthetic REHEARSAL-labelled inputs.
# They are written only under results/ (never under the registered config or
# decision names), carry label REHEARSAL, and launch only with --rehearsal.
REHEARSAL = "REHEARSAL"
REHEARSAL_FORMAT = "evodevo-a3-rehearsal-v1"
REHEARSAL_STAMP = "REHEARSAL - NOT A RESULT"
REHEARSAL_INSTANTS = ("plan_start", "stop_dispatch_at", "task_deadline", "reeval_deadline")
REHEARSAL_COUNTS = ("workers", "ppo_timesteps", "eval_budget", "population_size", "offspring_size", "seeds_per_block")
REHEARSAL_BASE = ROOT / "results"


def dump(value):
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def rel(path):
    path = Path(path).resolve()
    return posix(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else posix(path)


def resolve(path):
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def _load(path):
    return json.loads(resolve(path).read_text(encoding="utf-8"))


def _production(value, name, allow_test, rehearsal=None):
    if rehearsal is not None:
        if value.get("label") != REHEARSAL:
            raise ValueError(f"{name}: a rehearsal derives only from REHEARSAL-labelled inputs "
                             f"(not {value.get('label')!r})")
        return
    if value.get("label") != "PRODUCTION" and not allow_test:
        raise ValueError(f"{name}: production measurements required (not {value.get('label')!r})")


def load_rehearsal(path):
    """A rehearsal spec: the registered design's sequence and rules with tiny
    budgets, its own calendar and the first ``seeds_per_block`` seeds of
    every registered seed block."""
    spec = _load(path)
    if spec.get("format") != REHEARSAL_FORMAT or spec.get("label") != REHEARSAL:
        raise ValueError(f"{path}: not a {REHEARSAL_FORMAT} spec labelled {REHEARSAL}")
    expected = {"format", "label", *REHEARSAL_INSTANTS, *REHEARSAL_COUNTS}
    if set(spec) != expected:
        raise ValueError(f"{path}: rehearsal spec keys must be exactly {sorted(expected)}")
    for key in REHEARSAL_INSTANTS:
        amend3.parse_instant(spec[key])
    for key in REHEARSAL_COUNTS:
        if not isinstance(spec[key], int) or isinstance(spec[key], bool) or spec[key] < 1:
            raise ValueError(f"{path}: {key} must be a positive integer")
    if spec["eval_budget"] < spec["population_size"] or \
            (spec["eval_budget"] - spec["population_size"]) % spec["offspring_size"]:
        raise ValueError(f"{path}: eval_budget must be population_size plus whole offspring generations")
    return spec


def rehearsal_output_dir(output_root):
    """Rehearsal plans may only be written under results/ (git-ignored),
    so they can never replace or be committed as a registered config."""
    root = Path(output_root).resolve()
    if not root.is_relative_to(Path(REHEARSAL_BASE).resolve()):
        raise ValueError(f"rehearsal output {root} must be under {REHEARSAL_BASE}")
    return root


def is_rehearsal_config(benchmark):
    """True when the config's decision record is an A3 REHEARSAL record."""
    raw = getattr(benchmark, "decisions_path", None)
    if not raw:
        return False
    try:
        record = _load(raw)
    except (OSError, ValueError):
        return False
    # F7: also an Amendment 3.1 machine-shaped rehearsal (a3_alloc, evodevo-a3-machine-decisions-v2).
    return record.get("format") in (FORMAT, "evodevo-a3-machine-decisions-v2") and record.get("label") == REHEARSAL


def assignment(screen, mac_bench):
    selected = list(screen["selected"].values())
    if len(selected) != 2 or len(set(selected)) != 2 or any(not screen["tasks"][t]["passed"] for t in selected):
        raise ValueError("assignment requires two distinct tasks that passed screening")
    carrying, pushing = {"Carrier-v0", "BeamToppler-v0"}, {"Pusher-v0", "Pusher-v1"}
    if len(set(selected) & carrying) != 1 or len(set(selected) & pushing) != 1:
        raise ValueError("assignment requires one registered carrying task and one registered pushing task")
    costs = {t: mac_bench["cells"][f"{t}|5"]["protocol_seconds_mean"] * screen["tasks"][t]["ppo_seeds"]
             for t in selected}
    # Stable alphabetical tie-break; independent of input mapping order.
    ordered = sorted(selected, key=lambda t: (-costs[t], t))
    return {"mac": ordered[0], "lab": ordered[1], "cost_per_genome_on_mac": costs,
            "rule": "larger projected cost (protocol seconds x K; common run counts cancel) to mac; alphabetical tie-break"}


def collision_check(plans):
    seen = {}
    for machine, plan in plans.items():
        for phase in plan.phases:
            for run in phase.runs:
                if run.run_key in seen:
                    raise ValueError(f"run-key collision: {run.run_key}: {seen[run.run_key]} / {machine}")
                seen[run.run_key] = machine
    return len(seen)


def registered_collision_check():
    """All four namespaces, including every possible E3 fallback/assignment.

    I3's direct_v entropy helper is reused; PPO seeds intentionally remain
    shared across arms, and the A2 re-evaluation seed family is unchanged.
    """
    for carrying, pushing in itertools.product(("Carrier-v0", "BeamToppler-v0"), ("Pusher-v0", "Pusher-v1")):
        for mac_task, lab_task in ((carrying, pushing), (pushing, carrying)):
            keys = []
            for machine, seeds in (("msi", range(5)), ("lab", range(5, 10))):
                keys.extend((machine, f"direct_v/{t}/grid_5/seed_{s}")
                            for t in ("UpStepper-v0", "Walker-v0") for s in seeds)
            for machine, task in (("mac", mac_task), ("lab", lab_task), ("i7", "Walker-v0")):
                grid = 7 if machine == "i7" else 5
                keys.extend((machine, f"{a}/{task}/grid_{grid}/seed_{s}") for a in ARMS for s in range(5))
            if len({key for _, key in keys}) != len(keys):
                raise ValueError("registered four-machine run-key collision")
    entropy = [tuple(arm_stream_entropy(seed, "direct_v")) for seed in range(10)]
    assert len(set(entropy)) == 10 and all(len(words) >= 5 for words in entropy)
    return {"passed": True, "machines": list(MACHINES), "assignment_cases": 8,
            "seed_stream": "I3 arm_stream_entropy; PPO common seeds and A2 re-evaluation seeds are intentional"}


def _phase(task, arms, seeds, evaluations, budget, k, grid):
    return {"id": f"{task}:g{grid}:s{seeds[0]}-{seeds[-1]}", "task": task, "arms": list(arms),
            "seeds": list(seeds), "eval_budget": evaluations, "ppo_timesteps": budget, "ppo_seeds": k, "grid": grid}


def _stage(phase_ids, task, budget, n):
    return {"id": f"reeval:{task}:g5", "task": task, "n": n, "seed_base": SEED_BASE_REEVAL,
            "budget": budget, "sources": [{"phase": p} for p in phase_ids]}


def _seconds(task, grid, machine, bench, lab_estimate, assignment_bench):
    if machine == "lab":
        inputs = lab_estimate["inputs"]
        walker = float(inputs["busy_s_per_walker_training"])
        if task == "Walker-v0":
            ratio = 1.0
        elif task == "UpStepper-v0":
            ratio = float(inputs["cost_ratios"][task]["ratio"])
        else:
            ratio = assignment_bench["cells"][f"{task}|5"]["protocol_cost_ratio_to_walker5"]
        return walker * ratio, 0.0, float(inputs["walker_utilization"])
    if machine not in bench:
        raise ValueError(f"missing {machine} benchmark; pass --bench FILE (measured on that machine)")
    cell = bench[machine]["cells"][f"{task}|{grid}"]
    return float(cell["protocol_seconds_mean"]), float(cell.get("protocol_seconds_sd", 0.0)), 1.0


def _band(count, seconds, sd, workers, utilization, relative_error):
    if seconds <= 0 or workers < 1 or not 0 < utilization <= 1:
        raise ValueError("invalid throughput estimate")
    mean = (count * seconds / (workers * utilization) + 0.5 * seconds) / 3600
    half = max(0.1, abs(relative_error), 1.645 * sd / seconds)
    return {"p5": max(0.0, mean * (1 - half)), "mean": mean, "p95": mean * (1 + half)}


def projection(sequence, phases, stages, machine, workers, benches, estimate, mac_bench, *, start=None, stop=STOP):
    elapsed = {q: 0.0 for q in ("p5", "mean", "p95")}
    starts = amend3.parse_instant(start or STARTS[machine])
    phase_map, stage_map = {p["id"]: p for p in phases}, {s["id"]: s for s in stages}
    out = {}
    for key in sequence:
        phase = phase_map.get(key)
        item = phase or stage_map[key]
        grid = phase["grid"] if phase else 5
        seconds, sd, utilization = _seconds(item["task"], grid, machine, benches, estimate, mac_bench)
        if machine != "lab":
            expected_budget = phase["ppo_timesteps"] if phase else item["budget"]
            if benches[machine]["cells"][f"{item['task']}|{grid}"]["protocol_timesteps"] != expected_budget:
                raise ValueError("benchmark protocol budget differs from planned training budget")
        if phase:
            count = len(phase["arms"]) * len(phase["seeds"]) * phase["eval_budget"] * phase["ppo_seeds"]
        else:
            count = item["n"] * sum(len(phase_map[s["phase"]]["arms"]) * len(phase_map[s["phase"]]["seeds"])
                                     for s in item["sources"])
        band = _band(count, seconds, sd, workers, utilization, estimate["inputs"].get("backtest_relative_error", 0))
        finish = {}
        for q in elapsed:
            elapsed[q] += band[q]
            finish[q] = (starts + dt.timedelta(hours=elapsed[q])).isoformat()
        out[key] = {"duration_h": band, "finish": finish, "trainings_upper_bound": count,
                    "seconds_per_training": seconds, "utilization": utilization,
                    "seconds_per_training_sd": sd,
                    "projected_skip_at_hard_stop": amend3.parse_instant(finish["p95"]) > amend3.parse_instant(stop)}
    return out


def _run_configs(phase, grid_path, cache, population=15, offspring=15):
    base = BenchmarkConfig.from_yaml(str(ROOT / "evodevo/experiments/configs/benchmark.yaml"))
    base.encoders, base.tasks = phase["arms"], ["Walker-v0"]
    base.grid_size, base.grid_decisions_path = phase["grid"], str(grid_path)
    check_fairness(base)
    resolved = resolve_configs(base)
    runs = []
    for arm in base.resolved_arms():
        kwargs = _resolved_arm_kwargs(base, arm)
        for seed in phase["seeds"]:
            config = dataclasses.replace(resolved[(arm.arm_id, "Walker-v0")], seed=seed, task=phase["task"],
                                         population_size=population, offspring_size=offspring,
                                         eval_budget=phase["eval_budget"],
                                         ppo_timesteps=phase["ppo_timesteps"], ppo_seeds=phase["ppo_seeds"],
                                         ppo_seed_aggregation="max", cache_enabled=cache).to_dict()
            config["campaign_encoder_kwargs"] = kwargs
            runs.append(dataclasses.asdict(RunPlan(arm.arm_id, phase["task"], seed, config)))
    return runs


def plan_lock(phases):
    resolved = {}
    for phase in phases:
        for run in phase["runs"]:
            cfg = {k: v for k, v in run["config"].items() if k != "campaign_encoder_kwargs"}
            resolved[(run["arm"], RunPlan(**run).run_key)] = ExperimentConfig(**cfg)
    return compute_lock_hash(resolved)


def paths(machine, output_root=ROOT, rehearsal=False):
    root = Path(output_root)
    if rehearsal:
        return (root / f"campaign_a3_{machine}_{REHEARSAL}.yaml",
                root / f"A3_{machine.upper()}_{REHEARSAL}_DECISIONS.json")
    return (root / f"evodevo/experiments/configs/campaign_a3_{machine}.yaml",
            root / f"docs/campaign_prep/a3/A3_{machine.upper()}_DECISIONS.json")


def render_yaml(record, record_path):
    design = record["campaign_spec"]["design"]
    tasks = list(dict.fromkeys(p["task"] for p in design["phases"]))
    first_kwargs = design["phases"][0]["runs"][0]["config"]["campaign_encoder_kwargs"]
    payload = {"profile": "campaign", "encoders": list(dict.fromkeys(r["arm"] for p in design["phases"] for r in p["runs"])),
               "tasks": tasks, "seeds": sorted({r["seed"] for p in design["phases"] for r in p["runs"]}),
               "factors": {"dev_steps": first_kwargs["dev_steps"], "init_condition": first_kwargs["init_condition"]},
               "decisions_path": rel(record_path), "estimate_path": rel(record_path),
               "amendment3": record["campaign_spec"]}
    return "# GENERATED by amend3 derive; do not edit by hand.\n" + yaml.safe_dump(payload, sort_keys=True)


def render_md(record):
    lines = [f"# Amendment 3 {record['machine']} decisions", "", "GENERATED; do not edit by hand.", "",
             f"Campaign `{record['campaign_id']}`; start {record['plan_start']}; {record['workers']} workers.", "",
             f"Label: {record['label']}; commit: `{record['commit']}`; lock hash: `{record['lock_hash']}`.", "",
             "| Block | p5 finish | mean finish | p95 finish |",
             "|---|---|---|---|"]
    for key, block in record["blocks"].items():
        lines.append(f"| {key} | {block['finish']['p5']} | {block['finish']['mean']} | {block['finish']['p95']} |")
    lines += ["", "Rules:", ""] + [f"- {rule}" for rule in record["rules_applied"]]
    lines += ["", "Input sha256:", ""] + [f"- `{p}`: `{s}`" for p, s in record["inputs"].items()]
    return "\n".join(lines) + "\n"


def derive(machine, screen=None, grid=DEFAULT_GRID, bench=(), lab_estimate=DEFAULT_LAB,
           *, output_root=ROOT, commit=None, allow_test=False, rehearsal=None):
    if machine not in MACHINES:
        raise ValueError("unknown machine")
    spec = load_rehearsal(rehearsal) if rehearsal is not None else None
    start = spec["plan_start"] if spec else STARTS[machine]
    stop = spec["stop_dispatch_at"] if spec else STOP
    task_deadline = spec["task_deadline"] if spec else TASK_DEADLINE
    reeval_deadline = spec["reeval_deadline"] if spec else REEVAL_DEADLINE
    campaign_id = f"rehearsal-a3-{machine}" if spec else f"a3-{machine}"

    def budget(registered):
        return spec["ppo_timesteps"] if spec else registered

    def evaluations(registered):
        return spec["eval_budget"] if spec else registered

    def block(seeds):
        return list(seeds)[:spec["seeds_per_block"]] if spec else list(seeds)
    if not bench:
        bench = sorted((ROOT / "results/a3/bench").glob("*.json"))
    grid_path, estimate_path = resolve(grid), resolve(lab_estimate)
    estimate = _load(estimate_path)
    sources = [grid_path, estimate_path, I2]
    benches = {}
    for path in bench:
        value = _load(path)
        if value.get("format") != "evodevo-a3-bench-v1":
            raise ValueError(f"{path}: not an A3 benchmark")
        _production(value, str(path), allow_test, spec)
        name = value["machine"]["name"]
        if name in benches:
            raise ValueError(f"two benchmarks for {name}; select one explicitly")
        benches[name] = value
        sources.append(resolve(path))
    screen_path = resolve(screen or SCREEN)
    assignment_record, screen_record = None, None
    if machine in {"lab", "mac"}:
        screen_record = _load(screen_path)
        _production(screen_record, str(screen_path), allow_test, spec)
        if screen_record.get("status") != "FINAL":
            raise ValueError("screen decisions must be FINAL")
        if screen_record.get("label") == "PRODUCTION" and any(
            settings.get("ceiling_timesteps") != settings["ppo_timesteps"]
            for settings in screen_record["tasks"].values()
        ):
            raise ValueError("E3 screen must measure the CEILING gate at each task's chosen budget")
        if "mac" not in benches:
            raise ValueError("task assignment requires the mac benchmark")
        assignment_record = assignment(screen_record, benches["mac"])
        sources.append(screen_path)
        for task in screen_record["selected"].values():
            if benches["mac"]["cells"][f"{task}|5"]["protocol_timesteps"] != budget(screen_record["tasks"][task]["ppo_timesteps"]):
                raise ValueError("mac benchmark was extrapolated to a different screened budget")
    i2_text = I2.read_text(encoding="utf-8")
    cache = i2_text.startswith("STATUS: PASS") and "Cache equivalence" in i2_text
    if machine == "i7":
        if "i7" not in benches:
            raise ValueError("i7 derive requires the i7 benchmark")
        i7 = benches["i7"]
        decision = b18(i7["cells"]["Walker-v0|7"]["measured_seconds_mean"] /
                       i7["cells"]["Walker-v0|5"]["measured_seconds_mean"])
        workers = int(i7["physical_cores"]) - 2
        if workers < 1:
            raise ValueError("i7 needs at least three physical cores")
    else:
        workers = 18 if machine == "lab" else 8
        decision = None
    if spec:
        workers = spec["workers"]
    phases, stages, sequence, conditions = [], [], [], {}
    applied = ["Cache enabled iff I2 equivalence passed", "Invalid below valid; incomplete runs excluded",
               "Dispatch cutoff " + stop, "Block start: p95_finish_before_stop",
               (f"Population/offspring {spec['population_size']}/{spec['offspring_size']}; max over K" if spec
                else "Population/offspring 15; max over K"),
               "Projection assumes a distinct valid training in every evaluation slot (conservative upper workload)",
               "Duration: training_count * protocol_seconds / (workers * utilization) + half a training for tail",
               "p5/p95 band: +/- max(10%, absolute A2 backtest error, 1.645*training_SD/mean); p5 floored at zero"]
    def add(p):
        phases.append(p)
        sequence.append(p["id"])
    if machine in {"msi", "lab"}:
        seeds = block(range(5) if machine == "msi" else range(5, 10))
        up = _phase("UpStepper-v0", ["direct_v"], seeds, evaluations(300), budget(1_200_000), 2, 5)
        add(up)
        stage = _stage([up["id"]], "UpStepper-v0", budget(1_200_000), 10)
        stages.append(stage)
        sequence.append(stage["id"])
        add(_phase("Walker-v0", ["direct_v"], seeds, evaluations(200), budget(1_000_000), 1, 5))
        applied.append("E2 UpStepper 300/1.2M/K2 -> 10 re-evaluations/champion using A2 PPO seed base -> Walker 200/1M/K1")
    if machine in {"lab", "mac"}:
        task = assignment_record[machine]
        settings = screen_record["tasks"][task]
        for seeds in ([0, 1, 2], [3, 4]):
            add(_phase(task, ARMS, block(seeds), evaluations(300), budget(settings["ppo_timesteps"]),
                       settings["ppo_seeds"], 5))
        trial = projection(sequence, phases, stages, machine, workers, benches, estimate, benches["mac"],
                           start=start, stop=stop)
        last = phases[-1]["id"]
        if amend3.parse_instant(trial[last]["finish"]["p95"]) > amend3.parse_instant(task_deadline):
            removed = phases.pop()
            sequence.remove(removed["id"])
            applied.append(f"E3 full-task p95 {trial[last]['finish']['p95']} > {task_deadline}: keep block 1 only")
        elif spec:
            applied.append(f"E3 full-task p95 meets the rehearsal task deadline {task_deadline}: keep both blocks")
        else:
            applied.append("E3 full-task p95 meets December 16 deadline: keep both blocks")
        applied.append(assignment_record["rule"])
        if machine == "lab":
            applied.append("Lab throughput: committed A2 Walker pool-busy seconds and utilization, scaled by mac task protocol-cost ratio")
        if machine == "mac":
            source_ids = [p["id"] for p in phases]
            stage = _stage(source_ids, task, budget(settings["ppo_timesteps"]), 5)
            stages.append(stage)
            sequence.append(stage["id"])
            conditions[stage["id"]] = {"all_runs_finished_before": reeval_deadline, "phases": source_ids}
            applied.append("Mac re-evaluation: five/champion only if every planned run actually finished strictly before " + reeval_deadline)
    if machine == "i7":
        for seeds in ([0, 1, 2], [3, 4]):
            if all(s in decision["seeds"] for s in seeds):
                add(_phase("Walker-v0", I7_ARMS, block(seeds), evaluations(decision["eval_budget"]),
                           budget(1_000_000), 1, 7))
        applied += [decision["rule"], "7x7 T, mutation and generation-0 sampler only from passing M1 grid decisions"]
    blocks = projection(sequence, phases, stages, machine, workers, benches, estimate, benches.get("mac"),
                        start=start, stop=stop)
    if spec:
        applied.append(f"{REHEARSAL}: tiny budgets ({spec['ppo_timesteps']} PPO steps, {spec['eval_budget']} "
                       f"evaluations, first {spec['seeds_per_block']} seeds of each registered block) and the "
                       "rehearsal calendar; not a registered plan")
    for p in phases:
        p["runs"] = (_run_configs(p, grid_path, cache, spec["population_size"], spec["offspring_size"]) if spec
                     else _run_configs(p, grid_path, cache))
        block = blocks[p["id"]]
        p["timeout_s"] = 4 * (block["seconds_per_training"] + 1.645 * block["seconds_per_training_sd"]) * 2.3172
    for stage in stages:
        block = blocks[stage["id"]]
        stage["timeout_s"] = 4 * (block["seconds_per_training"] + 1.645 * block["seconds_per_training_sd"]) * 2.3172
    lock = plan_lock(phases)
    dependencies = {}
    previous = {}
    for phase in phases:
        family = (phase["task"], phase["grid"])
        if family in previous:
            dependencies[phase["id"]] = [previous[family]]
        previous[family] = phase["id"]
    design = {"machine": machine, "campaign_id": campaign_id, "workers": workers,
              "plan_start": start, "phases": phases, "stages": stages, "sequence": sequence,
              "stage_conditions": conditions, "block_p95_h": {k: b["duration_h"]["p95"] for k, b in blocks.items()},
              "phase_dependencies": dependencies,
              "lock_hash": lock, "ranking": "invalid_below_valid"}
    campaign_spec = {"cache_enabled": cache, "stop_dispatch_at": stop,
                     "block_start_rule": "p95_finish_before_stop", "design": design}
    # Include implementation and every base/config/calibration input used to
    # resolve runs, in addition to measurement records.
    sources += [ROOT / p for p in ("evodevo/extension/a3_derive.py", "evodevo/extension/a3_measure.py",
                                    "evodevo/campaign/amend3.py", "evodevo/campaign/plan.py",
                                    "evodevo/experiments/benchmark.py", "evodevo/experiments/grid_settings.py",
                                    "evodevo/experiments/configs/benchmark.yaml", "evodevo/experiments/configs/shared/base.yaml",
                                    "results/mutation/mutation_calibration_raw.json", "docs/campaign_prep/a3/AMENDMENT_3.md")]
    sources += [ROOT / f"evodevo/experiments/configs/{a}/walker.yaml" for a in ("direct", "nca", "rule_based")]
    sources += list((ROOT / "evodevo").rglob("*.py"))
    sources += [p for p in (ROOT / "scripts/campaign").iterdir() if p.suffix in {".py", ".sh"}]
    if spec:
        sources.append(resolve(rehearsal))
    test_input = any(v.get("label") != "PRODUCTION" for v in benches.values()) or (
        screen_record is not None and screen_record.get("label") != "PRODUCTION")
    label = REHEARSAL if spec else ("TEST" if test_input else "PRODUCTION")
    record = {"format": FORMAT, "status": "FINAL", "label": label,
              "machine": machine, "campaign_id": campaign_id, "workers": workers, "plan_start": start,
              "commit": commit or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "inputs": {rel(p): sha256(p) for p in sorted(set(sources), key=posix_key)},
              "arguments": {"screen": rel(screen_path) if screen_record else None, "grid": rel(grid_path),
                            "bench": sorted(rel(p) for p in bench), "lab_estimate": rel(estimate_path),
                            **({"rehearsal": rel(resolve(rehearsal))} if spec else {})},
              "assignment": assignment_record, "B18": decision, "blocks": blocks,
              "rules_applied": applied, "collision_check": registered_collision_check(),
              "lock_hash": lock, "campaign_spec": campaign_spec,
              "method": "Conservative distinct-valid workload, measured per-training throughput and half-training tail; recorded forecast bands",
              "guard": {"applies": False, "outcome": "registered per-block cutoff and E3 date rules"},
              "result": {"task_order": sequence, "phase_h": {k: v["duration_h"] for k, v in blocks.items()},
                         "total_h": {q: sum(b["duration_h"][q] for b in blocks.values()) for q in ("p5", "mean", "p95")}}}
    benchmark = BenchmarkConfig(encoders=[], tasks=[], seeds=[], profile="campaign", amendment3=campaign_spec)
    record["plan_hash"] = amend3.build_plan(benchmark).config_hash
    return record


def write(machine, **kwargs):
    rehearsal = kwargs.get("rehearsal") is not None
    if rehearsal:
        kwargs["output_root"] = rehearsal_output_dir(kwargs.get("output_root", ROOT))
    record = derive(machine, **kwargs)
    config_path, record_path = paths(machine, kwargs.get("output_root", ROOT), rehearsal)
    write_json(record_path, record)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    platform_files.atomic_write_text(config_path, render_yaml(record, record_path))
    platform_files.atomic_write_text(record_path.with_suffix(".md"), render_md(record))
    return record


def verify_record(benchmark, record, path, allow_test=False):
    if record.get("status") != "FINAL" or (record.get("label") != "PRODUCTION" and not allow_test):
        raise ValueError("A3 plan requires FINAL production decisions")
    if benchmark.amendment3 != record["campaign_spec"]:
        raise ValueError("A3 YAML differs from generated decision record")
    for p, digest in record["inputs"].items():
        if not resolve(p).is_file() or sha256(resolve(p)) != digest:
            raise ValueError(f"A3 input changed: {p}")
    fresh = derive(record["machine"], **record["arguments"],
                   commit=record["commit"], allow_test=allow_test)
    if fresh != record:
        raise ValueError(f"{path}: A3 decision record differs from canonical derivation")


def check(machine, *, output_root=ROOT, allow_test=False, rehearsal=False):
    config_path, record_path = paths(machine, output_root, rehearsal)
    try:
        record = _load(record_path)
        if rehearsal != (record.get("label") == REHEARSAL):
            raise ValueError(f"{record_path} is labelled {record.get('label')!r}")
        allow_test = allow_test or rehearsal
        fresh = derive(machine, **record["arguments"], output_root=output_root,
                       commit=record["commit"], allow_test=allow_test)
        expected = {record_path: dump(fresh), record_path.with_suffix(".md"): render_md(fresh),
                    config_path: render_yaml(fresh, record_path)}
        problems = [f"{p}: differs byte-for-byte from derivation (hand edit?)"
                    for p, text in expected.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
        plan = CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config_path)), allow_test_record=allow_test)
        if plan.config_hash != fresh["plan_hash"]:
            problems.append("A3 plan hash differs")
        return problems
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [f"A3 check failed: {exc}"]
