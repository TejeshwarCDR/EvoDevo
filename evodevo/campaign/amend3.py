"""Amendment 3 campaign settings (docs/campaign_prep/a3/AMENDMENT_3.md section 4).

A benchmark YAML opts in with an ``amendment3`` block. Without one, nothing in
this module is reached and every earlier plan hashes and runs exactly as before.

Declared settings (all keys must be present; unknown keys are refused):

- ``cache_enabled`` (bool): the evaluation cache for every run of the campaign.
  It is written into each run's ExperimentConfig, so it is identical across arms.
- ``stop_dispatch_at`` (ISO 8601 with a UTC offset, or null): after this instant
  no new PPO training is dispatched; in-flight trainings finish, completed
  generations are checkpointed, and the campaign is marked DRAINED.
- ``block_start_rule`` (``"p95_finish_before_stop"`` or null): a run block
  (phase) is started only if now + its projected p95 duration is not later than
  ``stop_dispatch_at``; otherwise it is skipped (``block_skipped``).

``spec_hash`` is the hash an ``amend3 derive`` record must carry; the plan's
``amendment3`` block (declared settings plus the derived per-block p95 hours and
this hash) is part of ``CampaignPlan.config_hash``. Every field added to
``FIELDS`` later (the direct_v sampler block, grid size) is covered by both
hashes by construction, because both hash the whole normalized block.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import time

from evodevo.platform import files as platform_files

FIELDS = ("cache_enabled", "stop_dispatch_at", "block_start_rule")
BLOCK_START_RULES = frozenset({"p95_finish_before_stop"})
DRAINED = "DRAINED"
RUN_FINAL = "run_final.json"


class Amendment3Error(ValueError):
    """An ``amendment3`` block that is incomplete, unknown or inconsistent."""


def parse_instant(text: str) -> dt.datetime:
    """An ISO 8601 instant that carries its UTC offset (naive times are refused)."""
    if not isinstance(text, str):
        raise Amendment3Error(f"stop_dispatch_at must be an ISO 8601 string, got {text!r}")
    try:
        value = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise Amendment3Error(f"stop_dispatch_at {text!r} is not ISO 8601: {exc}") from exc
    if value.tzinfo is None or value.utcoffset() is None:
        raise Amendment3Error(f"stop_dispatch_at {text!r} has no UTC offset (write e.g. 2026-12-18T18:00:00+05:30)")
    return value


def normalize_spec(spec: dict) -> dict:
    """The declared settings, validated, with exactly the keys in ``FIELDS``."""
    if not isinstance(spec, dict):
        raise Amendment3Error(f"amendment3 must be a mapping, got {type(spec).__name__}")
    unknown = sorted(set(spec) - set(FIELDS) - {"design"})
    if unknown:
        raise Amendment3Error(f"amendment3 has unknown key(s) {unknown}; known: {list(FIELDS)}")
    missing = [key for key in FIELDS if key not in spec]
    if missing:
        raise Amendment3Error(f"amendment3 must declare {missing} explicitly (null where unused)")
    if not isinstance(spec["cache_enabled"], bool):
        raise Amendment3Error(f"amendment3.cache_enabled must be true or false, got {spec['cache_enabled']!r}")
    stop = spec["stop_dispatch_at"]
    if stop is not None:
        parse_instant(stop)
    rule = spec["block_start_rule"]
    if rule is not None:
        if rule not in BLOCK_START_RULES:
            raise Amendment3Error(f"unknown block_start_rule {rule!r}; known: {sorted(BLOCK_START_RULES)}")
        if stop is None:
            raise Amendment3Error("block_start_rule needs stop_dispatch_at")
    normalized = {key: spec[key] for key in FIELDS}
    if "design" in spec:
        if not isinstance(spec["design"], dict):
            raise Amendment3Error("amendment3.design must be a mapping")
        normalized["design"] = spec["design"]
    return normalized


def spec_hash(spec: dict) -> str:
    """sha256 of the normalized declared settings (the amend3 derive hash)."""
    payload = json.dumps(normalize_spec(spec), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def plan_block(spec: dict, block_p95_h: dict) -> dict:
    """The ``amendment3`` dict stored in (and hashed with) the CampaignPlan."""
    normalized = normalize_spec(spec)
    return {**normalized, "block_p95_h": {key: float(value) for key, value in sorted(block_p95_h.items())},
            "spec_hash": spec_hash(normalized)}


def cutoff_epoch(block: dict | None) -> float | None:
    if not block or block.get("stop_dispatch_at") is None:
        return None
    return parse_instant(block["stop_dispatch_at"]).timestamp()


def block_skip_reason(block: dict | None, key: str, now: float) -> dict | None:
    """Why a run block must not start under ``p95_finish_before_stop``, or None."""
    if not block or block.get("block_start_rule") != "p95_finish_before_stop":
        return None
    cutoff = cutoff_epoch(block)
    p95_h = block.get("block_p95_h", {}).get(key)
    if p95_h is None:
        return None
    projected = now + float(p95_h) * 3600.0
    if projected <= cutoff:
        return None
    return {"block": key, "rule": "p95_finish_before_stop", "p95_h": float(p95_h),
            "projected_p95_finish": _iso(projected), "stop_dispatch_at": block["stop_dispatch_at"]}


def _iso(epoch: float) -> str:
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat()


def write_run_final(directory: str, run_plan, run, status: str, now: float | None = None,
                    extra: dict | None = None) -> dict:
    """Each Amendment 3 run's final record: ``complete`` is true only if the run
    used its full evaluation budget."""
    used = int(run.tracker.evaluations_used)
    budget = int(run.budget)
    valid_fitness = [r["fitness"] for r in run.tracker.records if r["valid"]]
    record = {"run_key": run_plan.run_key, "arm": run_plan.arm, "task": run_plan.task, "seed": run_plan.seed,
              "eval_budget": budget, "evaluations_used": used, "complete": used >= budget,
              "status": status, "best_fitness": max(valid_fitness, default=None),
              "evals_valid_cumulative": int(run.tracker.evals_valid_cumulative),
              "evals_cache_hit_cumulative": int(run.tracker.evals_cache_hit_cumulative),
              "written_at": _iso(time.time() if now is None else now)}
    if getattr(run, "sampler", None) is not None:
        # direct_v: discarded draws are never evaluations; report them per run.
        from evodevo.evolution.samplers import sampler_summary
        record["sampler"] = dict(run.config.sampler)
        record.update(sampler_summary(run.tracker.records) or {})
    if extra:
        # F6 (Amendment 3.1 plans only): unit ID, machine, OS and any move.
        record.update(extra)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, RUN_FINAL)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    platform_files.replace(temporary, path)
    return record


def build_plan(benchmark):
    """I6b's explicitly opted-in design; earlier plans never enter here."""
    from .plan import CampaignPlan, PhasePlan, RunPlan, StagePlan
    from evodevo.experiments.fairness import assert_comparable
    from evodevo.evolution.samplers import base_encoder, registered_sampler_problems
    from evodevo.core.config import ExperimentConfig
    spec = normalize_spec(benchmark.amendment3)
    design = spec["design"]
    phases = []
    keys = set()
    for phase in design["phases"]:
        runs = tuple(RunPlan(**r) for r in phase["runs"])
        sample = None
        for run in runs:
            raw = {k: v for k, v in run.config.items() if k != "campaign_encoder_kwargs"}
            cfg = ExperimentConfig(**raw)
            expected_encoder = base_encoder(run.arm) or run.arm
            problems = registered_sampler_problems(run.arm, cfg.sampler)
            if problems or cfg.encoder != expected_encoder:
                raise Amendment3Error(f"invalid A3 arm {run.arm}: {problems or cfg.encoder}")
            if (cfg.grid_size != phase["grid"] or cfg.task != run.task or run.task != phase["task"]
                    or cfg.seed != run.seed or cfg.cache_enabled != spec["cache_enabled"]
                    or cfg.eval_budget != phase["eval_budget"] or cfg.ppo_timesteps != phase["ppo_timesteps"]
                    or cfg.ppo_seeds != phase["ppo_seeds"]):
                raise Amendment3Error("A3 run metadata differs from its phase or cache policy")
            if run.run_key in keys:
                raise Amendment3Error(f"duplicate run key: {run.run_key}")
            keys.add(run.run_key)
            if sample is not None:
                assert_comparable(sample, cfg, arm_a=sample_arm, arm_b=run.arm)
            sample, sample_arm = cfg, run.arm
        if sample is None:
            raise Amendment3Error("empty phase")
        phases.append(PhasePlan(phase["task"], runs, sample.ppo_timesteps, sample.ppo_seeds,
                                sample.ppo_seed_aggregation, phase["timeout_s"], phase["id"]))
    stages = tuple(StagePlan(s["id"], s.get("kind", "reeval"), s["task"], s["n"], s["seed_base"], s["budget"],
                             tuple(s["sources"]), s["timeout_s"]) for s in design["stages"])
    known = [p.key for p in phases] + [s.stage_id for s in stages]
    # F6 (Amendment 3.1 designs): screens and phases still waiting for their screen.
    known += [s["id"] for s in design.get("screens", ())] + [p["id"] for p in design.get("pending_phases", ())]
    if len(set(known)) != len(known) or sorted(design["sequence"]) != sorted(known):
        raise Amendment3Error("A3 sequence must list every phase and stage once")
    return CampaignPlan(tuple(phases), guard_outcome="Amendment 3 registered machine plan", stages=stages,
                        amendment3=plan_block(spec, design["block_p95_h"]))


def conditional_stage_skip(block, key, phase_status, now):
    """Mac's timing-only condition, with strict completion-before semantics."""
    design = (block or {}).get("design", {})
    condition = design.get("stage_conditions", {}).get(key)
    if condition:
        cutoff = parse_instant(condition["all_runs_finished_before"]).timestamp()
        sources = condition["phases"]
        if any(phase_status.get(p, {}).get("status") != "complete" or
               phase_status.get(p, {}).get("ended_at", float("inf")) >= cutoff for p in sources):
            return {"block": key, "rule": "all_runs_finished_before", "deadline": condition["all_runs_finished_before"]}
    return block_skip_reason(block, key, now)
