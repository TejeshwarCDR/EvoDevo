"""Generation-barrier campaign scheduler.

The scheduler intentionally never lets a later generation enter dispatch
until its owning EvolutionRun has received every result from the prior one.
That is the determinism boundary: completion order affects throughput only.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import copy
import argparse
import hashlib
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from bisect import bisect_right
from collections import deque

from evodevo.core.config import ExperimentConfig
from evodevo.core.factors import extract_factors
from evodevo.encoders import get_encoder
from evodevo.evaluation.ppo_runner import (EvalResult, PPOTask, PPOTaskResult,
                                            aggregate_seed_results, evaluate_body_surrogate,
                                            evaluate_ppo_task, ppo_seed,
                                            validation_task_metadata)
from evodevo.evolution.ea import EvolutionRun
from evodevo.evolution.samplers import SamplerExhausted, base_encoder as sampler_base_encoder
from evodevo.evolution.logging import RunLogger
from evodevo.parallel.affinity import current_affinity, pin_current_process
from evodevo.parallel.topology import AffinityPlan, allocation_order, cpu_slots, detect_topology
from evodevo.parallel.worker_pool import EvaluationPool
from evodevo.platform import base as platform_base
from evodevo.platform import files as platform_files
from evodevo.platform import process as platform_process
from evodevo.morphology.metrics import body_hash as compute_body_hash
from evodevo.morphology.validate import validate_body, validation_kwargs

from .checkpoint import latest_checkpoint, write_checkpoint
from .dispatch import DispatchCore, DispatchItem
from .alerts import AlertManager
from .journal import ResultJournal
from .milestone import run_subprocess
from .mirror import sync
from . import amend2
from . import amend3
from . import a3_units_runtime as a3_units
from . import events as campaign_events
from . import intent as intent_mod
from . import localcfg
from .runcontrol import RunControl
from .governor import Governor, resolve_zone
from .plan import CampaignPlan, DecisionRecordError, PendingPhase, PhasePlan, ScreenPlan
from .production import PROFILE as PRODUCTION_CPU_PROFILE, WORKER_CPUS as PRODUCTION_WORKER_CPUS
from .production import contract as production_contract
from .production import placement as production_placement
from .status import CampaignStatus, status_footer


# `FINAL_SELECTION_20260930.md` validated this exact P8+E10 placement under
# RAPL/frequency controls.  The launcher separately fails closed unless those
# controls are attested; this constant only covers affinity.
DEFAULT_WORKERS = len(PRODUCTION_WORKER_CPUS)
DEFAULT_CPU_PROFILE = PRODUCTION_CPU_PROFILE
# Amendment 3 (I5) portable launcher: no CPU pinning at all. Every worker slot
# is the process's whole allowed CPU set and the scheduler is not pinned.
UNPINNED_CPU_PROFILE = "unpinned"
CPU_PROFILES = (PRODUCTION_CPU_PROFILE, "standard", "e-cores", UNPINNED_CPU_PROFILE)


def RunPlanKey(run: dict) -> str:
    """Run key of a run in its dict form (F6)."""
    from .plan import RunPlan
    return RunPlan(**run).run_key


def genome_hash(encoder, genome) -> str:
    payload = json.dumps(encoder.serialize_genome(genome), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def encoder_and_config_for(run_plan):
    """The exact (encoder, ExperimentConfig) a campaign run uses.

    Shared by the scheduler and by anything that must reproduce a campaign
    arm's genotype-to-body mapping outside a run (the extension preflight's
    random representative bodies), so the two can never drift apart.
    """
    cfg_dict = dict(run_plan.config)
    factor_kwargs = cfg_dict.pop("campaign_encoder_kwargs", cfg_dict.pop("campaign_factors", {}))
    cfg_dict["grid_shape"] = tuple(cfg_dict["grid_shape"])
    config = ExperimentConfig(**cfg_dict)
    factors, kwargs = extract_factors(factor_kwargs, seed=config.seed)
    encoder_name = "rule_based" if run_plan.arm.startswith("rule_based") else run_plan.arm
    # A sampler arm (Amendment 3: direct_v) is its base encoder, unchanged.
    encoder_name = sampler_base_encoder(run_plan.arm) or encoder_name
    if run_plan.arm == "rule_based_monotone":
        kwargs["action_monotonicity"] = "monotone"
    encoder = get_encoder(encoder_name, factors=factors, grid_shape=config.grid_shape, **kwargs)
    return encoder, config


def cpu_placement(topology, workers, cpu_profile=DEFAULT_CPU_PROFILE):
    """Return ``(worker AffinityPlan, scheduler CPUs)`` without pinning.

    ``thermal-validated`` is the exact selected P8+E10 placement, with
    E26--27 reserved for scheduler/control work. ``standard`` follows the
    topology allocation order. ``e-cores`` remains available for historical
    validation evidence.
    """
    if cpu_profile == PRODUCTION_CPU_PROFILE:
        return production_placement(topology, workers)
    if cpu_profile == UNPINNED_CPU_PROFILE:
        if workers < 1:
            raise ValueError(f"workers must be >= 1, got {workers}")
        allowed = tuple(current_affinity()) or tuple(sorted(core.logical_id for core in topology.cores))
        return AffinityPlan(n_workers=workers, slots=tuple(allowed for _ in range(workers)),
                            oversubscribed=workers > len(allowed),
                            allocation_order=tuple(allocation_order(topology))), []
    if cpu_profile == "standard":
        affinity_plan = cpu_slots(topology, workers)
        used = {cpu for slot in affinity_plan.slots for cpu in slot}
        return affinity_plan, [cpu for cpu in allocation_order(topology) if cpu not in used]
    if cpu_profile != "e-cores":
        raise ValueError(f"unknown CPU profile {cpu_profile!r}")
    if workers < 1:
        raise ValueError(f"workers must be >= 1, got {workers}")
    e_cpus = list(topology.e_core_ids)
    if not e_cpus:
        raise ValueError("the e-cores CPU profile requires detected E-cores")
    if workers >= len(e_cpus):
        raise ValueError(
            f"the e-cores CPU profile supports at most {len(e_cpus) - 1} workers; "
            "at least one E-core must remain for the scheduler"
        )
    worker_cpus = e_cpus[:workers]
    affinity_plan = AffinityPlan(
        n_workers=workers, slots=tuple((cpu,) for cpu in worker_cpus),
        oversubscribed=False, allocation_order=tuple(allocation_order(topology)),
    )
    return affinity_plan, e_cpus[workers:]


class CampaignScheduler:
    def __init__(self, plan, campaign_id: str, output_root="results/campaign", workers=DEFAULT_WORKERS,
                 mode="real", grace_s=120, mirror_dir=None, no_mirror=False,
                 allow_same_disk_mirror=False, prefetch=4, local_config=None,
                 cpu_profile="standard", clock=None, override_cutoff=False, worker_priority=None):
        self.plan, self.campaign_id, self.mode, self.grace_s = plan, campaign_id, mode, grace_s
        # F6: the plan as configured (its hash identifies the campaign). An
        # Amendment 3.1 plan with screens is replaced, as its screens are
        # applied, by the plan resolved from their locked decisions.
        self.config_plan = plan
        from .alerts import Notifier, load_local_config
        local = load_local_config(local_config)
        self.v2 = a3_units.is_v2(plan)
        # F6: measured throughput (campaign.local.yaml ``throughput:``) for the
        # block start rule of Amendment 3.1 plans; None for every other plan.
        self.throughput = localcfg.throughput_settings(local) if self.v2 else None
        self.throughput_hash = a3_units.throughput_sha256(local["throughput"]) if self.throughput else None
        # F4: the governor block of campaign.local.yaml (Amendment 3 plans only).
        # A malformed block refuses the launch rather than running ungoverned.
        self.governor_settings = localcfg.governor_settings(local) if plan.amendment3 is not None else None
        if worker_priority is None:
            # F4: Amendment 3 workers run at low priority (BELOW_NORMAL / nice 10)
            # unless governor.worker_priority says normal; every other plan, and
            # an explicit --worker-priority, is unchanged.
            worker_priority = (self.governor_settings["worker_priority"] if self.governor_settings is not None
                               else "normal")
        if worker_priority not in platform_process.PRIORITIES:
            raise ValueError(f"unknown worker priority {worker_priority!r}")
        # F2: "low" lowers each worker's priority (nice 10 on POSIX, BELOW_NORMAL
        # on Windows); "normal" (the default, and every earlier launcher) leaves
        # workers exactly as before.
        self.worker_priority = worker_priority
        self.allow_same_disk_mirror = allow_same_disk_mirror
        self.root = os.path.join(output_root, campaign_id)
        if self.v2:
            self.plan = a3_units.restore(plan, self.root)  # ScreenLockError on a changed decision file
        self.journal = ResultJournal(os.path.join(self.root, "journal.jsonl"))
        self.events = None
        if plan.amendment3 is not None:
            try:
                self.events = campaign_events.CampaignEvents(
                    self.root, campaign_id, localcfg.normalize(local), plan={"amendment3": plan.amendment3},
                    throughput=self.throughput, expected_training_s=self._expected_training_s)
            except Exception:
                campaign_events.LOG.exception("Campaign event initialization failed")
            local = {"shell_command": local["shell_command"]} if local.get("shell_command") else {}
        else:
            local = {key: local[key] for key in ("ntfy_topic_url", "shell_command") if key in local}
        self.alerts = AlertManager(os.path.join(self.root, "alerts.jsonl"), notifier=Notifier(local))
        self.mirror_dir, self.no_mirror = mirror_dir, no_mirror
        self.prefetch = prefetch
        topology = detect_topology()
        self.topology = topology
        self.cpu_profile = cpu_profile
        self.affinity_plan, self.scheduler_cpus = cpu_placement(topology, workers, cpu_profile)
        self.scheduler_affinity = pin_current_process(self.scheduler_cpus) if self.scheduler_cpus else None
        self.stop_requested = False
        # Amendment 3 dispatch cutoff. None for every plan without an
        # amendment3 block, and then no check below can change anything.
        self.clock = clock or time.time
        self.override_cutoff = bool(override_cutoff)
        self.cutoff = None if self.override_cutoff else amend3.cutoff_epoch(plan.amendment3)
        self.drained = False
        # F6: an Amendment 3.1 unit stopped the campaign (a screen whose every
        # candidate failed, missing throughput). Always False for other plans.
        self.unit_halt = False
        # F8b (S6): the block-start projection of every unit that started (v2), kept in phase_status.
        self._projections = {}
        self.started_at = None
        # F3 run control (freeze, worker cap, drain, stop): Amendment 3 plans
        # only. None for every other plan, and then nothing below changes.
        self._signal_stop = False
        self.control = None
        self.governor = None
        if plan.amendment3 is not None and self.governor_settings["enabled"]:
            # The raw file, not localcfg.normalize: a machine_id normalize does not know must not stop the governor.
            zone, zone_note = resolve_zone({"timezone": local.get("timezone")} if isinstance(local, dict) else {})
            # Wall time, as the control thread: rest, battery and heat windows are real seconds.
            self.governor = Governor(self.governor_settings, workers=self.affinity_plan.n_workers,
                                     clock=time.time, zone=zone, zone_note=zone_note)
        if plan.amendment3 is not None:
            # Wall time, not self.clock: a freeze's ``until`` is a wall-clock instant,
            # and the injectable dispatch-cutoff clock must not be read by this thread.
            self.control = RunControl(self.root, workers=self.affinity_plan.n_workers, clock=time.time,
                                      on_event=self._control_event, should_release=lambda: self._signal_stop,
                                      on_halt=self._control_halt, governor=self.governor)
            if self.events is not None:
                self.events.set_run_control(lambda: bool(self.control.frozen), self._control_summary)

    def _control_event(self, kind, text, lines=(), notify=False, priority="default", details=None):
        if self.events is not None:
            self.events.enqueue(self.events.control, kind, text, lines, notify=notify, priority=priority,
                                details=details)

    def _control_halt(self, kind):
        """The control thread saw ``ctl stop`` (discard in-flight, exit) or ``ctl drain``."""
        if kind == "stop":
            self.stop_requested = True

    def _control_summary(self):
        control = self.control
        if control is None:
            return None
        summary = {"intent": control.intent, "frozen": bool(control.frozen), "worker_cap": control.cap,
                   "draining": bool(control.drain), "stopping": bool(control.abort),
                   "suspended": len(control.suspended)}
        if control.limits or control.governor is not None:
            summary["limits"] = dict(control.limits)  # F4: reason -> limit
            summary["reasons"] = control.binding_reasons()
        return summary

    def _owner_halt(self) -> bool:
        """F3: a ``ctl drain`` or ``ctl stop`` is under way (False without run control)."""
        return self.control is not None and self.control.halting

    def _gate(self, inflight) -> bool:
        """F3: may one more training start now (freeze, worker cap, drain, stop)? True without run control."""
        return self.control is None or self.control.gate(inflight, should_stop=lambda: self.stop_requested)

    def _abort_kwargs(self) -> dict:
        return {"should_abort": self.control.should_abort} if self.control is not None else {}

    def _cutoff_reached(self) -> bool:
        """True once stop_dispatch_at has passed (sticky): nothing new is
        dispatched and no new generation is proposed from then on."""
        if not self.drained and self.cutoff is not None and self.clock() >= self.cutoff:
            self.drained = True
        return self.drained

    def _request_stop(self, _signum, _frame):
        self.stop_requested = True
        self._signal_stop = True

    def _manifest(self, **extra):
        os.makedirs(self.root, exist_ok=True)
        path = os.path.join(self.root, "manifest.json")
        previous = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                previous = json.load(handle)
            if previous.get("config_hash") != self.config_plan.config_hash:
                raise ValueError("campaign config-hash mismatch")
        if self.plan is not self.config_plan:
            # F6: the resolved plan is what readers see; the configured plan
            # (and its hash) is what a resume is checked against.
            extra = {"unresolved_plan": self.config_plan.to_dict(), "resolved_plan_hash": self.plan.config_hash,
                     **extra}
        current = {**previous, "campaign_id": self.campaign_id, "config_hash": self.config_plan.config_hash,
                   "plan": self.plan.to_dict(), "guard_outcome": self.plan.guard_outcome,
                   "scheduler_cpus": self.scheduler_cpus,
                   "topology": self.topology.to_dict(),
                   "cpu_profile": self.cpu_profile,
                   "production_contract": (production_contract()
                                           if self.cpu_profile == PRODUCTION_CPU_PROFILE else None),
                   "worker_slots": self.affinity_plan.to_dict(),
                   "scheduler_affinity": dataclasses.asdict(self.scheduler_affinity)
                   if dataclasses.is_dataclass(self.scheduler_affinity) else self.scheduler_affinity,
                   "mirror_dir": self.mirror_dir, "no_mirror": self.no_mirror,
                   "allow_same_disk_mirror": self.allow_same_disk_mirror,
                   "prefetch": self.prefetch, **extra}
        temporary = path + ".tmp"
        with open(temporary, "w") as handle:
            json.dump(current, handle, indent=2, sort_keys=True)
            if self.plan.amendment3 is not None:
                # F8b (S11): laptops lose power; a renamed but unflushed manifest can come back empty.
                handle.flush()
                os.fsync(handle.fileno())
        platform_files.replace(temporary, path)

    @staticmethod
    def _worker_rss_bytes(pids):
        total = 0
        for pid in pids:
            try:
                for line in open(f"/proc/{pid}/status", encoding="ascii", errors="replace"):
                    if line.startswith("VmRSS:"):
                        total += int(line.split()[1]) * 1024
                        break
            except (OSError, ValueError, IndexError):
                continue
        return total

    def _dispatch_status(self, running: int, queued: int, task=None, generations=None, worker_pids=()):
        self._event("set_inflight", running)
        path = os.path.join(self.root, "dispatch_status.json")
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump({"tasks_running": running, "tasks_queued": queued,
                       "task": task, "run_generations": generations or {},
                       "worker_pids": list(worker_pids),
                       "worker_rss_bytes": self._worker_rss_bytes(worker_pids),
                       "updated_at": time.time()}, handle)
        platform_files.replace(temporary, path)

    def _make_run(self, run_plan):
        encoder, config = encoder_and_config_for(run_plan)
        directory = os.path.join(self.root, "runs", run_plan.run_key)
        state = latest_checkpoint(os.path.join(directory, "checkpoint"))
        if os.path.isdir(directory):
            # A SIGKILL can land after tell() flushed its JSONL rows but
            # before its atomic checkpoint. Retain only checkpoint-covered
            # rows; durable PPO outcomes remain in the separate journal.
            limits = {"run_log.jsonl": state["counters"]["evaluations_used"] if state else 0,
                      "generation_log.jsonl": len(state.get("generation_records", [])) if state else 0}
            for name, count in limits.items():
                path = os.path.join(directory, name)
                if os.path.isfile(path):
                    with open(path, encoding="utf-8") as handle:
                        lines = handle.readlines()
                    if len(lines) > count:
                        temporary = path + ".reconcile.tmp"
                        with open(temporary, "w", encoding="utf-8") as handle:
                            handle.writelines(lines[:count])
                            handle.flush()
                            os.fsync(handle.fileno())
                        platform_files.replace(temporary, path)
        logger = RunLogger(directory, encoder=run_plan.arm, seed=run_plan.seed, append=state is not None)
        options = {"arm": run_plan.arm, "valid_first": self.plan.amendment3 is not None}
        run = (EvolutionRun.from_state(encoder, config, state, **options) if state is not None
               else EvolutionRun(encoder, config, **options))
        run.tracker.logger = logger
        return encoder, config, run, logger, directory

    def _run_phase(self, active, pool, phase, outputs, phase_started_at=None):
        """Continuously dispatch one D7 phase with per-run generation barriers."""
        phase_started_at = phase_started_at or time.time()
        scheduler_intervals = []
        task_intervals = []
        component_busy = {name: 0.0 for name in ("prepare", "finish", "journal", "refill")}
        prefetched_submissions = 0
        max_inflight = 0
        journaled = self.journal.indexed()
        core = DispatchCore(self.affinity_plan.n_workers, self.prefetch)
        core.begin_phase(phase.key, (ctx[0].run_key for ctx in active))
        by_run = {ctx[0].run_key: ctx for ctx in active}
        generations = {}
        barriers = deque()
        arm_order = {}
        for rp, *_rest in active:
            arm_order.setdefault(rp.arm, len(arm_order))

        def prepare(ctx):
            wall_started, measured_started = time.time(), time.perf_counter()
            rp, encoder, config, run, _logger, directory = ctx
            try:
                candidates = run.propose()
            except SamplerExhausted:
                amend3.write_run_final(directory, rp, run, "sampler_exhausted", extra=self._run_extra(rp))
                raise
            generations[rp.run_key] = {
                "generation": candidates[0].generation if candidates else run.generation,
                "candidates": candidates,
                "outcomes": {},
            }
            work = []
            for candidate in candidates:
                identity = (rp.run_key, candidate.eval_index)
                h = genome_hash(encoder, candidate.genome)
                entries = [row for key, row in journaled.items() if key[:2] == identity]
                if any(row["genome_hash"] != h for row in entries):
                    raise RuntimeError(f"genome-hash mismatch while resuming {rp.run_key} eval_index={candidate.eval_index}")
                if candidate.cached_result is not None or candidate.cache_source_eval_index is not None:
                    continue
                if self.mode == "surrogate":
                    result = evaluate_body_surrogate(candidate.body, task=config.task, seed=config.seed,
                                                     **validation_kwargs(config))
                    result.eval_index = candidate.eval_index
                    generations[rp.run_key]["outcomes"][identity] = result
                    continue
                validation = validate_body(candidate.body, **validation_kwargs(config))
                if not validation.valid:
                    generations[rp.run_key]["outcomes"][identity] = EvalResult(config.sentinel_fitness, False,
                        "; ".join(validation.reasons), 0.0, compute_body_hash(candidate.body),
                        eval_index=candidate.eval_index, per_seed_fitness=[], per_seed_completed=[],
                        aggregation=config.ppo_seed_aggregation, policy_paths=[], training_log_paths=[])
                    continue
                from evogym import get_full_connectivity
                connections = get_full_connectivity(candidate.body)
                for k in range(config.ppo_seeds):
                    task = PPOTask(rp.run_key, config.encoder, config.task, ppo_seed(config.seed, k),
                        candidate.generation, candidate.genome_id, candidate.eval_index, k,
                        candidate.body, connections, config.ppo_timesteps, config.ppo_eval_episodes, directory)
                    if self.mode == "validation":
                        surrogate = evaluate_body_surrogate(
                            candidate.body, task=config.task, seed=ppo_seed(config.seed, k),
                            **validation_kwargs(config))
                        validation_profile = {
                            **self.plan.validation_profile,
                            "e_core_ids": list(self.topology.e_core_ids),
                        }
                        task.validation_meta = validation_task_metadata(
                            validation_profile, run_key=rp.run_key, arm=rp.arm,
                            task=config.task, generation=candidate.generation,
                            eval_index=candidate.eval_index, ppo_k=k,
                            fitness=surrogate.fitness,
                        )
                    if (rp.run_key, candidate.eval_index, k) not in journaled:
                        work.append(DispatchItem(
                            task_id=(task.run_key, task.eval_index, task.ppo_k),
                            phase=phase.key, run_key=rp.run_key,
                            generation=candidate.generation,
                            tie_key=(arm_order[rp.arm], rp.seed, candidate.eval_index, k),
                            payload=(task, h),
                        ))
            barrier = core.report_ready(rp.run_key, generations[rp.run_key]["generation"], work)
            if barrier is not None:
                barriers.append(barrier)
            wall_finished = time.time()
            component_busy["prepare"] += time.perf_counter() - measured_started
            scheduler_intervals.append((wall_started, wall_finished, "prepare"))

        def finish_generation(barrier):
            wall_started, measured_started = time.time(), time.perf_counter()
            rp, encoder, config, run, _logger, directory = by_run[barrier.run_key]
            state = generations.pop(rp.run_key)
            if state["generation"] != barrier.generation:
                raise AssertionError("completed generation does not match scheduler state")
            by_index = {}
            results = []
            for candidate in state["candidates"]:
                identity = (rp.run_key, candidate.eval_index)
                if candidate.cached_result is not None:
                    result = candidate.cached_result
                elif candidate.cache_source_eval_index is not None:
                    result = by_index[candidate.cache_source_eval_index]
                elif identity in state["outcomes"]:
                    result = state["outcomes"][identity]
                else:
                    seeds = [PPOTaskResult(**journaled[(rp.run_key, candidate.eval_index, k)]["result"])
                             for k in range(config.ppo_seeds)]
                    fitness, completed, partial = aggregate_seed_results(seeds, config.ppo_seed_aggregation)
                    infra_failures = sum(str(seed.reason).startswith("infra_failure:") for seed in seeds)
                    result = EvalResult(fitness if completed else config.sentinel_fitness, completed,
                        "partial_completion" if completed and partial else
                        (None if completed else ("infra_failure" if infra_failures else "simulation_instability")),
                        sum(seed.wall_clock_s for seed in seeds), compute_body_hash(candidate.body),
                        per_seed_fitness=[seed.fitness for seed in seeds],
                        per_seed_completed=[seed.completed for seed in seeds],
                        aggregation=config.ppo_seed_aggregation,
                        policy_paths=[seed.policy_path for seed in seeds if seed.policy_path],
                        training_log_paths=[seed.training_log_path for seed in seeds if seed.training_log_path],
                        infra_failure_count=infra_failures)
                dispatched = copy.copy(result)
                dispatched.eval_index = candidate.eval_index
                by_index[candidate.eval_index] = result
                results.append(dispatched)
            run.tell(results)
            write_checkpoint(run, os.path.join(directory, "checkpoint"))
            wall_finished = time.time()
            component_busy["finish"] += time.perf_counter() - measured_started
            scheduler_intervals.append((wall_started, wall_finished, "finish"))
            if run.done:
                outputs[rp.run_key] = run.result()
                _logger.close()
                core.mark_run_complete(rp.run_key)
                self._event("run_complete", rp.run_key, evaluations=int(run.tracker.evaluations_used),
                            budget=int(run.budget), valid=run.tracker.evals_valid_cumulative,
                            duration_s=time.time() - phase_started_at, best_fitness=run.tracker.best_fitness)
                if self.plan.amendment3 is not None or run.sampler is not None:
                    amend3.write_run_final(directory, rp, run, "complete", extra=self._run_extra(rp))
            elif rp.run_key in self._released():
                release(by_run[rp.run_key])
            elif not self._cutoff_reached():
                prepare(by_run[rp.run_key])

        def refill():
            nonlocal prefetched_submissions, max_inflight
            wall_started, measured_started = time.time(), time.perf_counter()
            if pool is not None and not self.stop_requested and not self._cutoff_reached():
                allowed = ((lambda: not self._cutoff_reached() and not self.stop_requested
                            and self._gate(core.inflight_count)) if self.plan.amendment3 else None)
                while (dispatch_item := core.next_task(allowed)) is not None:
                    task, _hash = dispatch_item.payload
                    pool.submit_ppo_task(task, timeout_s=phase.timeout_s)
                    if core.inflight_count > self.affinity_plan.n_workers:
                        prefetched_submissions += 1
                    max_inflight = max(max_inflight, core.inflight_count)
            self._dispatch_status(core.inflight_count, core.ready_count, phase.key,
                                  {key: ctx[3].generation for key, ctx in by_run.items()
                                   if not ctx[3].done}, pool.worker_pids if pool is not None else ())
            wall_finished = time.time()
            component_busy["refill"] += time.perf_counter() - measured_started
            scheduler_intervals.append((wall_started, wall_finished, "refill"))

        def release(ctx):
            """F6 ``amend3 release``: stop this run at its generation boundary (its
            last checkpoint) so that ``amend3 export-run`` can move it."""
            rp, _encoder, _config, run, logger, directory = ctx
            logger.close()
            core.mark_run_complete(rp.run_key)
            amend3.write_run_final(directory, rp, run, "released", extra=self._run_extra(rp))
            unit_id = a3_units.unit_of_run(self.plan, rp.run_key)
            design = a3_units.design_of(self.plan)
            a3_units.write_receipt(self.root, unit_id, run_key=rp.run_key, generation=int(run.generation),
                                   campaign_id=self.campaign_id, machine=design.get("machine"),
                                   evaluations_used=int(run.tracker.evaluations_used), status="released")
            for other_id in a3_units.release_requests(self.root):
                entry = design.get("units", {}).get(other_id, {})
                if (entry.get("kind") in a3_units.CHAMPION_KINDS and (entry["arm"], entry["seed"]) == (rp.arm, rp.seed)
                        and entry["key"] in (f"reeval:{phase.key}", f"robustness:{phase.key}")):
                    a3_units.write_receipt(self.root, other_id, run_key=None, campaign_id=self.campaign_id,
                                           machine=design.get("machine"), status="not_started")
            self._control_event("unit_released", f"{unit_id} released at generation {run.generation}",
                                [f"run {rp.run_key}", f"{int(run.tracker.evaluations_used)} evaluations kept",
                                 "export it with amend3 export-run"], notify=True,
                                details={"unit": unit_id, "run_key": rp.run_key})

        released_at_start = self._released()
        for ctx in active:
            if ctx[3].done:
                outputs[ctx[0].run_key] = ctx[3].result()
                ctx[4].close()
                core.mark_run_complete(ctx[0].run_key)
                if self.plan.amendment3 is not None or ctx[3].sampler is not None:
                    amend3.write_run_final(ctx[5], ctx[0], ctx[3], "complete", extra=self._run_extra(ctx[0]))
            elif ctx[0].run_key in released_at_start:
                release(ctx)
            elif not self._cutoff_reached():
                prepare(ctx)
            refill()

        while not core.phase_complete:
            while barriers:
                # F3: a surrogate campaign has no workers to suspend; it is
                # frozen here instead (and halts here on a drain or stop).
                if pool is None and self.control is not None and not self._gate(0):
                    break
                finish_generation(barriers.popleft())
                # Surrogate generations have no pool work, so preparing the
                # next generation immediately produces another barrier.  Do
                # not recursively drain the entire phase without returning
                # to the outer loop's graceful-stop check.
                if self.stop_requested:
                    break
            refill()
            if core.phase_complete:
                break
            # F3 owner drain or stop: every running training has finished (or
            # was discarded) and nothing new is dispatched. Surrogate barriers
            # left untold are recomputed identically on resume.
            if self._owner_halt() and core.inflight_count == 0 and (not barriers or pool is None):
                break
            # Drained (Amendment 3 cutoff): in-flight trainings have finished
            # and every generation they completed has been told and
            # checkpointed; nothing new will be dispatched.
            if self.drained and core.inflight_count == 0 and not barriers:
                break
            if self.stop_requested and core.inflight_count == 0:
                break
            if pool is None:
                if not barriers:
                    raise RuntimeError("surrogate dispatch stalled before its phase barrier")
                continue
            completed = pool.next_ppo_result(should_stop=lambda: self.stop_requested,
                                             grace_s=self.grace_s, **self._abort_kwargs())
            if completed is None:
                break
            task, result = completed
            if self._stop_on_cpu_timeout(task, result):
                pool.abort_ppo()
                break
            if result.started_at is not None and result.finished_at is not None:
                task_intervals.append((result.started_at, result.finished_at,
                                       result.worker_slot, task.run_key,
                                       task.generation, task.eval_index, task.ppo_k))
            wall_started, measured_started = time.time(), time.perf_counter()
            identity = (task.run_key, task.eval_index, task.ppo_k)
            state = generations[task.run_key]
            candidate = next(c for c in state["candidates"] if c.eval_index == task.eval_index)
            h = genome_hash(by_run[task.run_key][1], candidate.genome)
            extra = self._journal_extra(result)
            if extra is None:
                self.journal.append_task(task, result, h)
            else:
                self.journal.append_task(task, result, h, extra=extra)
            journaled[identity] = {"genome_hash": h, "result": dataclasses.asdict(result)}
            self._event("training_finished", result.wall_clock_s)
            if str(result.reason or "").startswith("infra_failure:"):
                self._event("infra_failure", task.run_key, task.eval_index, task.ppo_k, result.error or result.reason)
                self._note_cpu_timeout(task, result)
            wall_finished = time.time()
            component_busy["journal"] += time.perf_counter() - measured_started
            scheduler_intervals.append((wall_started, wall_finished, "journal"))
            barrier = core.complete(identity)
            if barrier is not None:
                barriers.append(barrier)
            else:
                refill()
        phase_finished_at = time.time()
        makespan = max(0.0, phase_finished_at - phase_started_at)

        def overlap(interval, start, end):
            return max(0.0, min(interval[1], end) - max(interval[0], start))

        steady_start = phase_started_at + 0.05 * makespan
        steady_end = phase_started_at + 0.90 * makespan
        whole_busy = sum(overlap(row, phase_started_at, phase_finished_at)
                         for row in task_intervals)
        steady_busy = sum(overlap(row, steady_start, steady_end) for row in task_intervals)
        merged = []
        for start, end, _component in sorted(scheduler_intervals):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        merged_starts = [row[0] for row in merged]
        starts_during_busy = 0
        for row in task_intervals:
            index = bisect_right(merged_starts, row[0]) - 1
            starts_during_busy += int(index >= 0 and row[0] <= merged[index][1])
        worker_count = self.affinity_plan.n_workers
        steady_span = max(0.0, steady_end - steady_start)
        phase_metrics = {
            "task": phase.task,
            **({"phase_id": phase.phase_id} if phase.phase_id else {}),
            "status": "complete" if core.phase_complete else ("drained" if self.drained else "stopped"),
            "started_at": phase_started_at, "ended_at": phase_finished_at,
            "makespan_s": makespan, "worker_count": worker_count,
            "worker_busy_s": whole_busy,
            "worker_utilization": whole_busy / (worker_count * makespan) if makespan else 0.0,
            "steady_state_window": {"start": steady_start, "end": steady_end,
                                    "excluded_first_fraction": 0.05,
                                    "excluded_last_fraction": 0.10},
            "steady_state_worker_busy_s": steady_busy,
            "steady_state_worker_utilization": (
                steady_busy / (worker_count * steady_span) if steady_span else 0.0),
            "scheduler_busy_s": sum(component_busy.values()),
            "scheduler_busy_fraction": (sum(component_busy.values()) / makespan if makespan else 0.0),
            "scheduler_busy_by_component_s": component_busy,
            "completed_timed_tasks": len(task_intervals),
            "prefetch": self.prefetch,
            "max_inflight": max_inflight,
            "prefetched_submissions": prefetched_submissions,
            "tasks_started_while_scheduler_busy": starts_during_busy,
        }
        self._record_phase_metrics(phase.key, phase_metrics)
        return core.phase_complete

    def _record_phase_metrics(self, key, phase_metrics):
        metrics_path = os.path.join(self.root, "phase_metrics.json")
        all_metrics = {}
        if os.path.isfile(metrics_path):
            with open(metrics_path, encoding="utf-8") as handle:
                all_metrics = json.load(handle)
        all_metrics[key] = phase_metrics
        temporary = metrics_path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(all_metrics, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        platform_files.replace(temporary, metrics_path)

    def _core_kinds(self):
        return {core.logical_id: core.kind for core in self.topology.cores}

    def _run_stage(self, stage, pool, started_at):
        """One Amendment 2 re-training stage on the same pinned worker pool."""
        plan = self.plan.to_dict()
        stage_dict = dataclasses.asdict(stage)
        if self.v2:
            # F6: released run units (and released re-evaluation units) are
            # not re-evaluated here; they moved to another machine.
            released = self._released()
            requests = a3_units.release_requests(self.root)
            champions = a3_units.released_champions(self.plan, self.root, requests)
            design = a3_units.design_of(self.plan)
            for unit_id in requests:
                entry = design.get("units", {}).get(unit_id, {})
                if entry.get("kind") in a3_units.CHAMPION_KINDS and entry.get("key") == stage.stage_id:
                    a3_units.write_receipt(self.root, unit_id, run_key=None, campaign_id=self.campaign_id,
                                           machine=design.get("machine"), status="not_started")
            for phase in plan["phases"]:
                phase["runs"] = [r for r in phase["runs"] if RunPlanKey(r) not in released
                                 and (r["arm"], r["seed"], stage.stage_id) not in champions]
            for source in stage_dict["sources"]:
                if "source_campaign" in source:  # Amendment 3.3 (b): champions of another campaign
                    source["exclude"] = sorted([arm, seed] for arm, seed, key in champions if key == stage.stage_id)

        def progress(running, queued):
            self._event("training_finished")  # amend2.run_stage reports after each settled re-training
            self._dispatch_status(running, queued, stage.stage_id)

        metrics = amend2.run_stage(
            self.root, self.campaign_id, json.loads(json.dumps(plan)), json.loads(json.dumps(stage_dict)), pool,
            workers=self.affinity_plan.n_workers, prefetch=self.prefetch,
            stop_requested=lambda: self.stop_requested, grace_s=self.grace_s,
            core_kinds=self._core_kinds(), eval_episodes=self._eval_episodes(), on_progress=progress,
            dispatch_allowed=lambda: not self._cutoff_reached() and (
                self.control is None or self._gate(pool.inflight_count if pool is not None else 0)),
            **({"stop_on_result": self._stop_on_cpu_timeout} if self.v2 else {}),
            **self._abort_kwargs())
        metrics = {"task": stage.task, "stage_id": stage.stage_id, **metrics}
        self._record_phase_metrics(stage.stage_id, metrics)
        return metrics["status"] == "complete"

    def _eval_episodes(self):
        for phase in self.plan.phases:
            return int(phase.runs[0].config.get("ppo_eval_episodes", 1))
        return 1

    def _event(self, method, *args, **kwargs):
        if self.events is not None:
            self.events.enqueue(getattr(self.events, method), *args, **kwargs)

    def _alert(self, method, *args):
        callback = getattr(self.alerts, method)
        if self.plan.amendment3 is None:
            callback(*args)
        elif self.events is not None:
            self.events.enqueue(callback, *args)

    def _emit_exit(self, clean, reason):
        self.events.scheduler_exit(clean=clean, status=self._manifest_status(), reason=reason)

    def run(self):
        """Run the campaign; the event stream reports how the scheduler exits."""
        self._intent_at_start()
        if self.events is None:
            try:
                outputs = self._run()
            except BaseException as exc:
                self._intent_at_exit(exc)
                raise
            self._intent_at_exit(None)
            return outputs
        self.events.start()
        try:
            outputs = self._run()
        except BaseException as exc:
            self._intent_at_exit(exc)
            self.events.enqueue(self._emit_exit, False, f"{type(exc).__name__}: {exc}")
            self.events.close()
            raise
        self._intent_at_exit(None)
        self.events.enqueue(self._emit_exit, True, "stop requested" if self.stop_requested else None)
        self.events.close()
        return outputs

    def _intent_at_start(self):
        """F3: a starting scheduler means RUNNING, except that a freeze still in force is kept."""
        if self.control is None:
            return
        record, readable = intent_mod.read_checked(self.root)
        if not readable:
            # F8b (S10): intent.json exists but cannot be read now (a reader holds it on Windows): never
            # overwrite what may be an owner's freeze; the control thread applies it once readable.
            campaign_events.LOG.warning("intent.json unreadable at scheduler start; left as it is")
            return
        if record and record["intent"] == intent_mod.FROZEN and not intent_mod.frozen_expired(record, time.time()):
            return
        intent_mod.update(self.root, intent=intent_mod.RUNNING, by=intent_mod.who("scheduler"),
                          command="scheduler start", reason="resume" if record else "launch",
                          expect_revision=(record or {}).get("revision", 0))

    def _intent_at_exit(self, exc):
        """F3: CRASHED on an unexpected exception; STOPPED_BY_OWNER after a stop signal."""
        if self.control is None:
            return
        try:
            if exc is not None and not isinstance(exc, KeyboardInterrupt):
                intent_mod.update(self.root, intent=intent_mod.CRASHED, by=intent_mod.who("scheduler"),
                                  command="scheduler exit", reason=f"{type(exc).__name__}: {exc}"[:500],
                                  only_from=(None, intent_mod.RUNNING, intent_mod.FROZEN))
            elif self._signal_stop or isinstance(exc, KeyboardInterrupt):
                intent_mod.update(self.root, intent=intent_mod.STOPPED_BY_OWNER, by=intent_mod.who("scheduler"),
                                  command="stop signal", reason="SIGINT/SIGTERM or stop.request (graceful stop)",
                                  only_from=(None, intent_mod.RUNNING, intent_mod.FROZEN))
        except Exception:  # noqa: BLE001 -- the intent is operational; never mask the exit itself
            campaign_events.LOG.exception("could not record the scheduler's exit in intent.json")

    def _manifest_status(self):
        try:
            return self._read_manifest().get("status")
        except (OSError, ValueError):
            return None

    def _eta_epochs(self):
        """(p50, p95) campaign finish epochs as measured (``measure.campaign``), or None."""
        data = self.events.measurement(0) if self.events is not None else None
        if not data or data["eta"]["p50"] is None or data["eta"].get("partial"):
            return None
        return data["eta"]["p50"], data["eta"]["p95"]

    def _expected_training_s(self, key):
        """Stall-check prior until enough trainings are observed: the estimate's p95 E-core training time."""
        from . import estimate as estimates
        manifest = self._read_manifest()
        return estimates.unit_p95_ecore_s(estimates.load(estimates.estimate_path_for_manifest(manifest)), key)

    def _task_bounds(self):
        """{task: (first phase key, last phase key)} in plan order."""
        bounds = {}
        for unit in self.plan.units():
            if isinstance(unit, PhasePlan):
                first, _last = bounds.get(unit.task, (unit.key, None))
                bounds[unit.task] = (first, unit.key)
        return bounds

    def _emit_campaign_start(self, resumed):
        try:
            eta = self._eta_epochs()
        except Exception:  # noqa: BLE001 -- an ETA is informative only
            eta = None
        manifest = self._read_manifest()
        self.events.campaign_start(config_hash=self.plan.config_hash, commit=manifest.get("git_commit"),
                                   workers=self.affinity_plan.n_workers, eta=eta, resumed=resumed,
                                   cpu_profile=self.cpu_profile)

    def _run(self):
        prior = self._read_manifest() if os.path.isfile(os.path.join(self.root, "manifest.json")) else {}
        self.started_at = prior.get("started_at", time.time())
        self._manifest(status="running", started_at=self.started_at,
                       phase_status=prior.get("phase_status", {}),
                       **({"cpu_timeout_pending": False} if prior.get("cpu_timeout_pending") else {}))
        if not prior:
            if self.plan.amendment3 is None:
                self._alert("campaign_started", self._started_details())
            elif self.events is not None:
                self.events.enqueue(lambda: self.alerts.campaign_started(self._started_details()))
        # cli_main writes the manifest (commit, launch checks) before run(), so
        # a fresh launch already has one; only started_at marks an earlier run.
        if self.events is not None:
            self.events.enqueue(self._emit_campaign_start, resumed="started_at" in prior)
        outputs = {}
        phase_status = dict(prior.get("phase_status", {}))
        old_int, old_term = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGINT, self._request_stop)
        signal.signal(signal.SIGTERM, self._request_stop)
        pool_options = {"worker_priority": "low"} if self.worker_priority == "low" else {}
        if self.plan.amendment3 is not None:
            pool_options["timeout_clock"] = "cpu"  # F3: CPU-time training timeouts (AMENDMENT_3_1 §6)
        pool = (EvaluationPool(self.affinity_plan.n_workers, self.affinity_plan, "real", max_retries=2,
                               ignore_sigint=True, shutdown_empty_pool=self.plan.amendment3 is not None,
                               **pool_options) if self.mode in {"real", "validation"} else None)
        if self.control is not None:
            self.control.attach_pool(pool)
            self.control.start()
        try:
            index = 0
            # D7 barrier: no phase interleaving. F6: a screen may replace
            # self.plan by its resolved plan, which keeps the same sequence.
            while index < len(units := self.plan.units()):
                unit = units[index]
                index += 1
                if not self._execute_unit(unit, pool, phase_status, outputs):
                    if (self.v2 and self.drained and not self.stop_requested and not self._owner_halt()
                            and self._later_cutoff(units[index:])):
                        continue  # F6: a later unit has a later cutoff (E4)
                    break
            if not self.stop_requested and not self.drained and not self._owner_halt() and not self.unit_halt:
                self._manifest(status="complete", ended_at=time.time())
                if self.plan.amendment3 is None:
                    self._report_completion()
                elif self.events is not None:
                    self.events.enqueue(self._report_completion)
        finally:
            if self.control is not None:
                self.control.close()  # resumes every suspended worker before the pool shuts down
            if pool is not None:
                pool.shutdown(wait=not self.stop_requested)
            signal.signal(signal.SIGINT, old_int)
            signal.signal(signal.SIGTERM, old_term)
        return outputs

    def _report_completion(self):
        snapshot, status = self._notification_status()
        manifest = self._read_manifest()
        phase_status_final = manifest.get("phase_status", {})
        phase_durations = {task: (state.get("ended_at", time.time()) - state.get("started_at", time.time()))
                           for task, state in phase_status_final.items()}
        packages = [state.get("output") for state in manifest.get("milestone_status", {}).values()
                    if state.get("output")]
        failures = snapshot.get("infra_failure_count", 0)
        total = snapshot.get("completed_ppo", 0)
        marker = (f"Campaign {self.campaign_id} complete\n"
                  f"Total wall-clock: {status.elapsed}\n"
                  f"Per-phase actual duration seconds: {phase_durations}\n"
                  f"Total evaluations: {snapshot.get('completed_evaluations', 0)}\n"
                  f"Infrastructure failures: {failures} ({(failures / total if total else 0):.2%})\n"
                  f"Guard outcome: {self.plan.guard_outcome or 'none'}\n"
                  f"Milestone packages: {packages}\n")
        measured = self.events.measurement(0) if self.events is not None else None
        if measured:
            marker += completion_lines(measured)
        details = {"total_wall_clock": str(status.elapsed), "phase_durations_s": phase_durations,
                   "total_evaluations": snapshot.get("completed_evaluations", 0),
                   "infra_failures": failures, "infra_failure_rate": failures / total if total else 0,
                   "guard_outcome": self.plan.guard_outcome or "none", "milestone_packages": packages,
                   "marker_text": marker + status_footer(status)}
        self.alerts.campaign_complete(details, Path.cwd() / "CAMPAIGN_COMPLETE.txt")
        if self.events is not None:
            self.events.complete(wall_clock=str(status.elapsed),
                                 evaluations=snapshot.get("completed_evaluations", 0),
                                 infra_failures=failures,
                                 infra_failure_rate=failures / total if total else 0.0,
                                 trainings=measured["real_done"] if measured else None)

    def _execute_unit(self, unit, pool, phase_status, outputs) -> bool:
        """Run one phase or stage to completion; False when it was stopped."""
        is_phase = isinstance(unit, PhasePlan)
        key = unit.key if is_phase else unit.stage_id
        if phase_status.get(key, {}).get("status") in (("complete", "released") if self.v2 else ("complete",)):
            return True  # F8b (S4): a v2 phase whose runs were released moved; it is not rerun here
        if self._owner_halt():
            # F3: a drain or stop that arrived between units starts no further unit.
            self._manifest(status="stopped", stopped_at=time.time())
            return False
        if self.v2:
            self._enter_unit_cutoff(key)
            if isinstance(unit, PendingPhase):
                return self._pending_unit(unit, key, phase_status)
        if self.plan.amendment3 is not None:
            if self._cutoff_reached():
                started = phase_status.get(key, {}).get("status") in {"running", "drained"}
                if started and is_phase:
                    for rp in unit.runs:
                        directory = os.path.join(self.root, "runs", rp.run_key)
                        state = latest_checkpoint(os.path.join(directory, "checkpoint"))
                        encoder, config = encoder_and_config_for(rp)
                        options = {"arm": rp.arm, "valid_first": True}
                        run = (EvolutionRun.from_state(encoder, config, state, **options)
                               if state is not None else EvolutionRun(encoder, config, **options))
                        amend3.write_run_final(directory, rp, run, "complete" if run.done else "drained",
                                               extra=self._run_extra(rp))
                return self._drain(key, phase_status, started=started)
            skip = None if isinstance(unit, ScreenPlan) else self._block_skip(unit, key, is_phase, phase_status)
            if skip is not None and skip.get("rule") == "throughput_missing":
                phase_status[key] = {**phase_status.get(key, {}), "status": "waiting", **skip}
                self.unit_halt = True
                self._manifest(status="stopped", stopped_at=time.time(), phase_status=phase_status)
                self._control_event("throughput_missing", f"{key}: no measured throughput for {skip['task']}; stopped",
                                    [skip["problem"], "add it to campaign.local.yaml (throughput:) and resume"],
                                    notify=True, priority="high", details=skip)
                return False
            if skip is not None:
                phase_status[key] = {"status": "skipped", **skip}
                self._manifest(phase_status=phase_status)
                self._alert("block_skipped", key, skip)
                self._event("block_skipped", key, skip)
                return True
        phase_start = phase_status.get(key, {}).get("started_at", time.time())
        projection = self._projections.get(key) or phase_status.get(key, {}).get("projection")
        phase_status[key] = {"status": "running", "started_at": phase_start}
        if projection is not None:
            phase_status[key]["projection"] = projection  # F8b (S6), v2 plans only; kept across a resume
        self._manifest(phase=key, phase_status=phase_status)
        if self.plan.amendment3 is None:
            self._notification_status()
        self._alert("phase_started", key)
        if self.events is not None:
            unit_kind = "phase" if is_phase else unit.kind
            bounds = self._task_bounds().get(unit.task, (None, None))
            source = (projection or {}).get("throughput_source")
            self._event("unit_start", key, unit_kind, unit.task, phase_starts=is_phase and bounds[0] == key,
                        **({"throughput_source": source} if source is not None else {}))
        headroom = (self._projections.get(key) or {}).get("cpu_headroom")
        if headroom is not None:
            from evodevo.extension.a3_headroom import HEADROOM_WARN_BELOW
            if headroom["ratio"] < HEADROOM_WARN_BELOW:
                self._control_event("cpu_headroom", f"{key}: per-training CPU headroom is {headroom['ratio']:.2f}",
                                    [f"{headroom['cpu_s']:,.0f} s expected CPU vs {headroom['cpu_limit_s']:,.0f} s limit"],
                                    notify=True, details={"unit": key, **headroom})
        if isinstance(unit, ScreenPlan):
            return a3_units.run_screen_unit(self, unit, pool, phase_status)
        if is_phase:
            active = [(rp, *self._make_run(rp)) for rp in unit.runs]
            complete = self._run_phase(active, pool, unit, outputs, phase_started_at=phase_start)
            if not complete:
                for _rp, _encoder, _config, run, logger, _directory in active:
                    if not run.done:
                        logger.close()
        else:
            complete = self._run_stage(unit, pool, phase_start)
        if not complete and self.drained and (not self.v2 or not self.stop_requested):
            return self._drain(key, phase_status, started=True,
                               active=active if is_phase else ())
        if not complete:
            self._manifest(status="stopped", stopped_at=time.time())
            return False
        status = "complete"
        released = (self._released() & {rp.run_key for rp in unit.runs}) if (self.v2 and is_phase) else set()
        if released and len(released) == len(unit.runs):
            # F8b (S4): runs of this phase moved to another machine; a block that depends on this one
            # must wait for them there, so this phase is "released", never "complete".
            status = "released"
        phase_status[key] = {**({"projection": phase_status[key]["projection"]}
                                if "projection" in phase_status.get(key, {}) else {}),
                             "status": status, "started_at": phase_start, "ended_at": time.time(),
                             **({"released_runs": sorted(released)} if released else {})}
        self._manifest(status="running", phase=key, phase_status=phase_status)
        # Package generation is isolated in a subprocess.  A report bug
        # cannot roll back completed EvolutionRun checkpoints or logs.
        if self.plan.amendment3 is None:
            self._notification_status()
        self._alert("phase_complete", key)
        if self.events is not None:
            self._event("unit_end", key, unit_kind, unit.task, phase_ends=is_phase and bounds[1] == key,
                        duration_s=time.time() - phase_start)
        packages = [key]
        if not is_phase and unit.kind == "robustness" and unit.stage_id == self.plan.units()[-1].stage_id:
            packages.append("robustness:all")  # the final task-budget-versus-2x package
        downstream_alerts = self.alerts if self.plan.amendment3 is None else None
        for package in packages:
            milestone = run_subprocess(self.root, package, downstream_alerts)
            if not (milestone or {}).get("ok", True):
                self._event("milestone_failure", package, milestone.get("missing"), milestone.get("error"))
            self._manifest(milestone_status={**self._read_manifest().get("milestone_status", {}),
                                             package: milestone})
        if self.mirror_dir:
            for attempt in range(2 if self.plan.amendment3 is not None else 1):
                if attempt:
                    # OPS: A3 copies only at a unit's end, so a first failure is tried again at once; two
                    # consecutive failures alert (events.mirror_result), a passing glitch does not.
                    time.sleep(MIRROR_RETRY_S)
                result = sync(self.root, self.mirror_dir, alert_manager=downstream_alerts,
                              location_policy={"allow_same_disk": self.allow_same_disk_mirror})
                self._event("mirror_result", result["ok"], result.get("error") or result.get("warning"))
                if result["ok"]:
                    break
            if result["ok"]:
                self._manifest(last_mirror_success=result["timestamp"])
        return True

    def _block_skip(self, unit, key, is_phase, phase_status):
        """Amendment 3 block-start rule. A block that was skipped stays
        skipped (unless the cutoff is overridden); a stage whose source block
        was skipped is skipped with it. None means: start the unit."""
        previous = phase_status.get(key, {})
        if previous.get("status") == "skipped" and not self.override_cutoff:
            return {k: v for k, v in previous.items() if k != "status"}
        if previous.get("status") in {"running", "drained"}:
            return None  # already started: the cutoff alone governs it
        if self.override_cutoff:
            return None
        if is_phase:
            dependencies = ((self.plan.amendment3 or {}).get("design") or {}).get("phase_dependencies", {}).get(key, [])
            if any((phase_status.get(p, {}).get("status") != "complete"
                   or phase_status.get(p, {}).get("released_runs")) for p in dependencies):
                return {"block": key, "rule": "required_block_not_complete", "sources": dependencies}
            if self.v2:
                return self._projection_skip(unit, key)
            return amend3.block_skip_reason(self.plan.amendment3, key, self.clock())
        skipped = sorted(source.get("phase") for source in unit.sources
                         if phase_status.get(source.get("phase"), {}).get("status") == "skipped")
        if skipped:
            return {"block": key, "rule": "source_block_skipped", "skipped_sources": skipped}
        if self.v2:
            return self._projection_skip(unit, key)
        if (self.plan.amendment3 or {}).get("design"):
            return amend3.conditional_stage_skip(self.plan.amendment3, key, phase_status, self.clock())
        return None

    # --- F6: Amendment 3.1 work units -------------------------------------------------------------

    def _set_plan(self, plan):
        """A screen was applied: continue with the plan resolved from its locked decisions."""
        self.plan = plan
        self._manifest()

    def _enter_unit_cutoff(self, key):
        """Each unit's own cutoff (E4 2026-12-19, everything else 2026-12-18)."""
        if self.override_cutoff:
            return
        text = (a3_units.design_of(self.plan).get("unit_cutoffs") or {}).get(key)
        if text is None:
            return
        self.cutoff = amend3.parse_instant(text).timestamp()
        if self.drained and self.clock() < self.cutoff:
            self.drained = False

    def _later_cutoff(self, remaining) -> bool:
        cutoffs = a3_units.design_of(self.plan).get("unit_cutoffs") or {}
        keys = [getattr(u, "key", None) if isinstance(u, PhasePlan) else u.stage_id for u in remaining]
        return any(amend3.parse_instant(cutoffs[k]).timestamp() > self.clock() for k in keys if k in cutoffs)

    def _projection_skip(self, unit, key):
        kind, details = a3_units.projection_skip(self, unit, key, self.clock())
        if kind == "missing":
            return {**details, "rule": "throughput_missing"}
        if kind == "skip":
            return details
        if details is not None:
            self._projections[key] = details  # F8b (S6): recorded in phase_status when the unit starts
        return None

    def _pending_unit(self, unit, key, phase_status) -> bool:
        if unit.unrunnable:
            skip = {"block": key, "rule": "screen_failed", "screen": unit.screen, "reason": unit.unrunnable}
            phase_status[key] = {"status": "skipped", **skip}
            self._manifest(phase_status=phase_status)
            self._alert("block_skipped", key, skip)
            self._event("block_skipped", key, skip)
            return True
        self.unit_halt = True
        self._manifest(status="stopped", stopped_at=time.time())
        self._control_event("screen_failed", f"{key}: its screen {unit.screen} has no decisions; stopped",
                            ["a pending phase was reached before its screen was applied"], notify=True,
                            priority="high", details={"unit": key, "screen": unit.screen})
        return False

    def _run_extra(self, run_plan) -> dict | None:
        """F6: unit ID, machine and OS of an Amendment 3.1 run (in run_final.json)."""
        if not self.v2:
            return None
        design = a3_units.design_of(self.plan)
        moved = os.path.join(self.root, "runs", run_plan.run_key, "moved.json")
        import platform
        extra = {"unit_id": a3_units.unit_of_run(self.plan, run_plan.run_key), "machine": design.get("machine"),
                 "os": platform.system(), "os_release": platform.release()}
        if os.path.isfile(moved):
            with open(moved, encoding="utf-8") as handle:
                extra["moved_from"] = json.load(handle).get("segments", [])
        # F8b (B4): enough identity for ``amend3 check-runs`` to find a unit that ran twice, and to
        # keep rehearsal and surrogate runs (same unit IDs) out of the analysis. (B1): CPU timeouts.
        config = getattr(run_plan, "config", None) or {}
        label = ("REHEARSAL" if design.get("rehearsal") is not None
                 else "PRODUCTION" if self.mode == "real" else self.mode.upper())
        extra.update({"campaign_id": self.campaign_id, "config_hash": self.config_plan.config_hash,
                      "campaign_started_at": self.started_at, "label": label,
                      "plan_kind": ("rehearsal" if design.get("rehearsal") is not None else
                                    "registered" if label == "PRODUCTION" and self.mode == "real" else self.mode),
                      "ppo_timesteps": config.get("ppo_timesteps"), "ppo_seeds": config.get("ppo_seeds"),
                      "cpu_timeouts": self._cpu_timeouts_of(run_plan.run_key)})
        return extra

    def _cpu_timeouts_of(self, run_key) -> int:
        """Journalled trainings of ``run_key`` that hit their CPU-time limit (all segments, resumes too)."""
        count = 0
        for row in self.journal.records():
            if row.get("run_key") != run_key:
                continue
            result = row.get("result") or {}
            if "CPU-time limit" in f"{result.get('reason') or ''} {result.get('error') or ''}":
                count += 1
        return count

    def _journal_extra(self, result) -> dict | None:
        """F8b (B1), Amendment 3 plans only: the training's CPU seconds next to its journal row."""
        if self.plan.amendment3 is None:
            return None
        seconds = getattr(result, "cpu_seconds", None)
        if seconds is None:
            return None
        return {"cpu_s": round(float(seconds), 3), "cpu_limit_s": getattr(result, "cpu_limit_s", None)}

    def _stop_on_cpu_timeout(self, task, result) -> bool:
        """Halt a real v2 campaign before the timed-out seed can enter any result."""
        design = a3_units.design_of(self.plan)
        if (not self.v2 or self.mode != "real" or design.get("rehearsal") is not None
                or not (getattr(result, "cpu_timed_out", False)
                        or "CPU-time limit" in f"{result.reason or ''} {result.error or ''}")):
            return False
        details = {"run_key": task.run_key, "eval_index": task.eval_index, "ppo_k": task.ppo_k,
                   "cpu_s": getattr(result, "cpu_seconds", None),
                   "cpu_limit_s": getattr(result, "cpu_limit_s", None), "at": time.time()}
        self.stop_requested = True
        self._manifest(status="stopped", stopped_at=details["at"], cpu_timeout=details, cpu_timeout_pending=True)
        intent_mod.update(self.root, intent=intent_mod.STOPPED_BY_OWNER, by=intent_mod.who("scheduler"),
                          command="cpu timeout", reason="CPU-time limit: inspect host and resume explicitly",
                          only_from=(None, intent_mod.RUNNING, intent_mod.FROZEN))
        self._control_event("cpu_timeout", f"{task.run_key}: CPU-time limit reached; campaign stopped",
                            ["the timed-out training was discarded", "inspect the host before resuming"],
                            notify=True, priority="high", details=details)
        return True

    def _note_cpu_timeout(self, task, result) -> None:
        """F8b (B1): a CPU-time timeout changes the run's record (its genome scores a failure), so it is
        counted per run (run_final.json ``cpu_timeouts``) and raised as a HIGH alert for disclosure."""
        if self.plan.amendment3 is None:
            return
        text = f"{result.reason or ''} {result.error or ''}"
        if "CPU-time limit" not in text:
            return
        self._control_event("cpu_timeout", f"{task.run_key}: a training hit its CPU-time limit",
                            [f"evaluation {task.eval_index}, PPO seed {task.ppo_k}",
                             "the evaluation is recorded as an infrastructure failure; this run must be disclosed",
                             "check the timeout headroom of this machine (campaign.local.yaml throughput:)"],
                            notify=True, priority="high",
                            details={"run_key": task.run_key, "eval_index": task.eval_index, "ppo_k": task.ppo_k})

    def _released(self) -> set:
        return a3_units.released_run_keys(self.plan, self.root) if self.v2 else set()

    def _drain(self, key, phase_status, *, started, active=()):
        """Status DRAINED and event ``drained``; incomplete runs get a final
        record with complete=false."""
        if started:
            phase_status[key] = {**phase_status.get(key, {}), "status": "drained"}
        for rp, _encoder, _config, run, logger, directory in active:
            if not run.done:
                logger.close()
                amend3.write_run_final(directory, rp, run, "drained", extra=self._run_extra(rp))
        now = time.time()
        details = {"unit": key, "stop_dispatch_at": self.plan.amendment3.get("stop_dispatch_at"),
                   "drained_at": now}
        self._manifest(status=amend3.DRAINED, drained_at=now, phase=key, phase_status=phase_status)
        self._alert("drained", details)
        self._event("drained", key, details["stop_dispatch_at"])
        return False

    def _read_manifest(self):
        with open(os.path.join(self.root, "manifest.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def _notification_status(self):
        """Use the dashboard's already-defined snapshot arithmetic once per event."""
        from .dashboard import collect
        snapshot = collect(self.root)
        status = snapshot["campaign_status_object"]
        self.alerts.status = status
        return snapshot, status

    def _started_details(self):
        snapshot, status = self._notification_status()
        phases = self.plan.phases
        arms = sorted({run.arm for phase in phases for run in phase.runs})
        seeds = sorted({run.seed for phase in phases for run in phase.runs})
        plan = [{"task": phase.key, "K_per_task": phase.runs[0].config.get("eval_budget") if phase.runs else 0,
                 "ppo_timesteps": phase.ppo_timesteps} for phase in phases]
        low, mean, high = status.eta_range
        def calendar(value): return value.isoformat() if value else None
        if snapshot.get("phase") == "Walker-v0":
            phase_low, phase_high = snapshot.get("phase_eta_s", (None, None))
            walker_low = status.as_of + dt.timedelta(seconds=phase_low) if phase_low is not None else None
            walker_high = status.as_of + dt.timedelta(seconds=phase_high) if phase_high is not None else None
            walker_mean = (walker_low + (walker_high - walker_low) / 2
                           if walker_low and walker_high else None)
        else:
            reached = snapshot.get("walker_milestone_epoch")
            walker_low = walker_mean = walker_high = (dt.datetime.fromtimestamp(reached).astimezone()
                                                      if reached else None)
        first_heartbeat = self.alerts._next_heartbeat_at
        return {"arms": arms, "seeds": seeds, "tasks": plan,
                "guard_outcome": self.plan.guard_outcome or "none",
                "walker_milestone": {"mean": calendar(walker_mean),
                                     "range": [calendar(walker_low), calendar(walker_high)]},
                "campaign_end": {"mean": calendar(mean), "range": [calendar(low), calendar(high)]},
                "first_daily_heartbeat_local": dt.datetime.fromtimestamp(first_heartbeat).astimezone().isoformat()}


MIRROR_RETRY_S = 30.0


def completion_lines(measured) -> str:
    """OPS: what the campaign trained, per kind, for CAMPAIGN_COMPLETE.txt. A screen's trainings are not
    evaluations, so a screen-only campaign has "Total evaluations: 0" although it trained for days."""
    names = {"phase": "evolution", "reeval": "re-evaluation", "robustness": "robustness", "screen": "screen"}
    by_kind = {}
    for unit in measured["units"]:
        by_kind[unit["kind"]] = by_kind.get(unit["kind"], 0) + unit["real_done"]
    parts = ", ".join(f"{names.get(kind, kind)} {count}" for kind, count in by_kind.items() if count)
    text = f"PPO trainings completed: {measured['real_done']}" + (f" ({parts})" if parts else "") + "\n"
    if measured["real_done"] and not by_kind.get("phase"):
        text += ("Note: no evolution unit ran in this campaign, so its evaluation count is 0; "
                 f"its work is the {measured['real_done']} trainings above.\n")
    if measured["excluded"]:
        text += f"Slots excluded (champion without a valid body, nothing to train): {measured['excluded']}\n"
    for unit in measured["units"]:
        text += f"  {unit['key']} [{unit['status']}]: {unit['real_done']} trainings\n"
    return text


def resume_command(args, campaign_id):
    production = getattr(args, "cpu_profile", "standard") == PRODUCTION_CPU_PROFILE
    if production:
        command = ["scripts/campaign/run_production_campaign.sh", "--resume", campaign_id,
                   "--config", args.config, "--output-root", args.output_root,
                   "--grace-s", str(args.grace_s)]
    else:
        command = ["scripts/campaign/run_campaign.sh", "--resume", campaign_id,
                   "--config", args.config, "--output-root", args.output_root,
                   "--workers", str(args.workers), "--mode", args.mode,
                   "--grace-s", str(args.grace_s)]
    if not production and getattr(args, "cpu_profile", "standard") != "standard":
        command.extend(["--cpu-profile", args.cpu_profile])
    if getattr(args, "prefetch", 4) != 4:
        command.extend(["--prefetch", str(args.prefetch)])
    command.extend(["--no-mirror"] if args.no_mirror else ["--mirror-dir", args.mirror_dir])
    if getattr(args, "no_notify", False):
        command.append("--no-notify")
    if getattr(args, "allow_same_disk_mirror", False):
        command.append("--allow-same-disk-mirror")
    if getattr(args, "skip_config_equality_check", False):
        command.append("--skip-config-equality-check")
    if getattr(args, "stamp", None):
        command.extend(["--stamp", args.stamp])
    if getattr(args, "local_config", None):
        command.extend(["--local-config", args.local_config])
    return shlex.join(command)


LAUNCH_ENV_KEYS = ("EVODEVO_NOTIFY_CONFIG", "EVODEVO_SLEEP_INHIBITOR", "EVODEVO_LAUNCH_PROFILE",
                   "EVODEVO_TMUX_SOCKET", "EVODEVO_CAMPAIGN_PYTHON", "PATH")


def write_launch_context(root, campaign_id, argv, args):
    """F3: what ``ctl`` and the auto-resume task need to relaunch this campaign with resume.

    The scheduler records its own arguments (as a resume), the Python, the
    repository, and the launcher profile from EVODEVO_LAUNCH_PROFILE (set by
    run_a3_campaign.sh and the Windows launcher). Operational only."""
    from . import intent as intent_file
    argv = [str(item) for item in argv]
    resume_argv, skip = [], False
    for index, item in enumerate(argv):
        if skip:
            skip = False
            continue
        if item in ("--campaign-id", "--resume"):
            skip = True
            continue
        if item.startswith(("--campaign-id=", "--resume=")) or item in (
                "--check-only", "--dry-run", "--without-power-caps"):
            continue
        resume_argv.append(item)
    resume_argv += ["--resume", campaign_id]
    profile = os.environ.get("EVODEVO_LAUNCH_PROFILE") or ""
    record = {"campaign_id": campaign_id, "scheduler_argv": resume_argv, "python": sys.executable,
              "repo_root": os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")),
              "cwd": os.getcwd(), "profile": profile, "platform": platform_process.base.kind(),
              "output_root": args.output_root, "config": args.config, "local_config": args.local_config,
              "workers": args.workers, "grace_s": args.grace_s, "cpu_profile": args.cpu_profile,
              "mirror_dir": args.mirror_dir, "rehearsal": bool(args.rehearsal),
              "env": {key: os.environ[key] for key in LAUNCH_ENV_KEYS if key in os.environ},
              "recorded_at": time.time(), "scheduler_pid": os.getpid()}
    platform_files.atomic_write_text(os.path.join(root, intent_file.LAUNCH_CONTEXT_FILE),
                                     json.dumps(record, indent=2, sort_keys=True) + "\n")


def job_refusal(tree, plan):
    """F8b (S3), Windows: an Amendment 3 scheduler runs only inside its kill-on-close Job Object; without
    it, a crashed scheduler's workers outlive it, unseen by stop-oa. None means the start may proceed."""
    if plan.amendment3 is None or (tree or {}).get("applied"):
        return None
    return (f"the Job Object could not be applied ({(tree or {}).get('reason')}); workers would outlive a "
            "crashed scheduler")


def drained_resume_refusal(manifest: dict, plan, override_cutoff: bool, now: float):
    """Amendment 3: a DRAINED campaign is not resumed past its dispatch cutoff
    unless --override-cutoff is given. None means the resume may proceed."""
    if manifest.get("status") != amend3.DRAINED or override_cutoff:
        return None
    if a3_units.later_cutoff_pending(manifest, now):
        return None  # F8b (S12): a later unit (E4, cutoff 12-19) may still start
    cutoff = amend3.cutoff_epoch(plan.amendment3)
    if cutoff is None or now < cutoff:
        return None
    return (f"refusing to resume a DRAINED campaign past its dispatch cutoff "
            f"({plan.amendment3['stop_dispatch_at']}); pass --override-cutoff to dispatch anyway")


def _plan_from_config(parser, path, rehearsal=False):
    """The plan a config builds, or a clean launcher refusal naming why not
    (a superseded or inconsistent decision record, a missing estimate...).
    ``rehearsal`` (Amendment 3, I7) accepts exactly a REHEARSAL-labelled A3
    decision record and nothing else; without it such a record is refused."""
    from evodevo.experiments.benchmark import BenchmarkConfig
    try:
        benchmark = BenchmarkConfig.from_yaml(path)
        if rehearsal:
            from evodevo.extension.a3_derive import is_rehearsal_config
            if not is_rehearsal_config(benchmark):
                parser.error("refusing to start: --rehearsal accepts only a config whose Amendment 3 decision "
                             "record is labelled REHEARSAL (amend3 derive --rehearsal)")
        return CampaignPlan.from_benchmark(benchmark, allow_test_record=rehearsal)
    except DecisionRecordError as exc:
        parser.error(f"refusing to start: {exc}")


def cli_main(argv=None, prog="python -m evodevo.campaign"):
    """Scheduler CLI logic. Invoked ONLY via `python -m evodevo.campaign`
    (evodevo/campaign/__main__.py), which pins thread limits first."""
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("--campaign-id")
    parser.add_argument("--resume")
    parser.add_argument("--config", default="evodevo/experiments/configs/benchmark.yaml")
    parser.add_argument("--output-root", default="results/campaign")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--cpu-profile", choices=CPU_PROFILES,
                        default=DEFAULT_CPU_PROFILE,
                        help="worker CPU allocation (default: thermal-validated P8+E10 production profile)")
    parser.add_argument("--mode", choices=("real", "surrogate", "validation"), default="real")
    parser.add_argument("--mirror-dir")
    parser.add_argument("--no-mirror", action="store_true")
    parser.add_argument("--grace-s", type=float, default=120)
    parser.add_argument("--prefetch", type=int, default=4,
                        help="PPO tasks submitted beyond worker slots (default: 4)")
    parser.add_argument("--no-notify", action="store_true",
                        help="explicitly run a REAL campaign with no out-of-band notifier "
                             "(recorded in the manifest; permanent dashboard warning)")
    parser.add_argument("--local-config",
                        help="notifier config path (default: campaign.local.yaml; environment remains supported)")
    parser.add_argument("--allow-same-disk-mirror", action="store_true",
                        help="explicitly accept a mirror on the SAME physical disk as the results "
                             "(recorded in the manifest; permanent dashboard warning)")
    parser.add_argument("--production-power", action="store_true",
                        help=argparse.SUPPRESS)
    parser.add_argument("--without-power-caps", action="store_true",
                        help="OPS, auto-resume only: resume a real Amendment 3 campaign of the production CPU profile "
                             "although the power caps are off (needs a working heat governor; recorded in the "
                             "manifest; never result-affecting)")
    parser.add_argument("--stamp", help="label stamped on every artifact, e.g. 'VALIDATION - NOT A RESULT' "
                        "(manifest, STAMP.txt, milestone figures/report/tables); never result-affecting")
    parser.add_argument("--skip-config-equality-check", action="store_true",
                        help="Amendment 2 rehearsals only: skip the check that Walker-v0/UpStepper-v0 runs use "
                             "the original campaign's configs. Accepted only for a TEST-labelled config; "
                             "a PRODUCTION config refuses it")
    parser.add_argument("--rehearsal", action="store_true",
                        help="Amendment 3 rehearsals only: accept a config whose decision record is labelled "
                             "REHEARSAL (amend3 derive --rehearsal); every artifact is stamped "
                             "'REHEARSAL - NOT A RESULT'. Any other config refuses it")
    parser.add_argument("--override-cutoff", action="store_true",
                        help="Amendment 3: resume a DRAINED campaign and dispatch past its "
                             "stop_dispatch_at (recorded in the manifest)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the plan, calendar estimate, disk projection and every launch "
                             "check; write nothing, start nothing")
    parser.add_argument("--launch-at", help="dry-run calendar start, ISO local time "
                        "(e.g. 2026-10-01T00:00); default now")
    parser.add_argument("--check-only", action="store_true",
                        help="run every launch refusal check, print the result, start nothing")
    parser.add_argument("--worker-priority", choices=platform_process.PRIORITIES, default=None,
                        help="F2: 'low' runs workers at nice 10 (POSIX) or BELOW_NORMAL (Windows); "
                             "'normal' leaves them unchanged. Default: 'normal', except Amendment 3 "
                             "plans, which follow governor.worker_priority in campaign.local.yaml "
                             "(default low, F4). Never result-affecting")
    args = parser.parse_args(argv)
    # Direct invocation must not silently bypass the validated production
    # power contract.  The root production wrapper establishes these controls;
    # this check makes a missing wrapper fail closed before anything starts.
    if args.mode == "real" and args.cpu_profile == PRODUCTION_CPU_PROFILE:
        args.production_power = True
    if args.prefetch < 0:
        parser.error("--prefetch must be >= 0")
    if not args.mirror_dir and not args.no_mirror:
        parser.error("--mirror-dir is required unless --no-mirror is explicitly set")
    if args.mirror_dir and args.no_mirror:
        parser.error("--mirror-dir and --no-mirror are mutually exclusive")
    if args.allow_same_disk_mirror and args.no_mirror:
        parser.error("--allow-same-disk-mirror requires --mirror-dir")
    if args.resume and args.campaign_id:
        parser.error("--resume and --campaign-id are mutually exclusive")
    if args.rehearsal:
        from evodevo.extension.a3_derive import REHEARSAL_STAMP
        if args.stamp not in (None, REHEARSAL_STAMP):
            parser.error(f"--rehearsal stamps every artifact {REHEARSAL_STAMP!r}; --stamp {args.stamp!r} conflicts")
        args.stamp = REHEARSAL_STAMP
    try:
        cpu_placement(detect_topology(), args.workers, args.cpu_profile)
    except ValueError as exc:
        parser.error(str(exc))
    if args.dry_run:
        from evodevo.experiments.benchmark import BenchmarkConfig
        from .dry_run import render
        plan = _plan_from_config(parser, args.config, args.rehearsal)
        campaign_id = args.resume or args.campaign_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        print(render(args, plan, campaign_id), end="", flush=True)
        return 0
    from evodevo.preflight.dirty_check import project_is_dirty
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
    refusals = ["refusing a dirty working tree (commit first)"] if project_is_dirty(repo_root) else []
    campaign_id = args.resume or args.campaign_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    if campaign_id == "latest":
        root = args.output_root
        candidates = [d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "manifest.json"))]
        if not candidates:
            parser.error("no campaign to resume")
        campaign_id = max(candidates, key=lambda d: os.path.getmtime(os.path.join(root, d, "manifest.json")))
    manifest_path = os.path.join(args.output_root, campaign_id, "manifest.json")
    manifest = {}
    if args.resume:
        if not os.path.isfile(manifest_path):
            parser.error(f"no manifest for {campaign_id}")
        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)
        # F6: after a screen the manifest's plan is the resolved one; the
        # configured plan it was resolved from is kept as unresolved_plan.
        plan = CampaignPlan.from_dict(manifest.get("unresolved_plan") or manifest["plan"])
        from evodevo.experiments.benchmark import BenchmarkConfig
        current = _plan_from_config(parser, args.config, args.rehearsal)
        if current.config_hash != plan.config_hash or current.config_hash != manifest.get("config_hash"):
            parser.error("campaign config-hash mismatch")
        requested_slots, requested_scheduler_cpus = cpu_placement(
            detect_topology(), args.workers, args.cpu_profile)
        if manifest.get("worker_slots") != requested_slots.to_dict():
            parser.error("campaign worker-affinity mismatch on resume")
        if manifest.get("scheduler_cpus") != requested_scheduler_cpus:
            parser.error("campaign scheduler-affinity mismatch on resume")
        if manifest.get("cpu_profile", "standard") != args.cpu_profile:
            parser.error("campaign CPU-profile mismatch on resume")
        if args.cpu_profile == PRODUCTION_CPU_PROFILE and manifest.get("production_contract") != production_contract():
            parser.error("campaign production thermal configuration mismatch on resume")
        refusal = drained_resume_refusal(manifest, plan, args.override_cutoff, time.time())
        if refusal:
            parser.error(refusal)
    else:
        if os.path.isfile(manifest_path):
            parser.error(f"campaign {campaign_id} already exists; use --resume {campaign_id}")
        from evodevo.experiments.benchmark import BenchmarkConfig
        plan = _plan_from_config(parser, args.config, args.rehearsal)
    from .plan import VALIDATION_STAMP
    validation_plan = plan.validation_profile is not None
    if validation_plan != (args.mode == "validation"):
        parser.error("campaign_validation profile and --mode validation must be used together")
    effective_stamp = args.stamp or manifest.get("artifact_stamp")
    if validation_plan and effective_stamp != VALIDATION_STAMP:
        parser.error(f"validation runs require --stamp {VALIDATION_STAMP!r}")
    if args.without_power_caps and not (args.resume and plan.amendment3 is not None and args.production_power):
        parser.error("--without-power-caps is only for resuming a real Amendment 3 campaign of the production CPU profile")
    from .launch_checks import launch_refusals
    more, launch_record = launch_refusals(args, a3=True) if plan.amendment3 is not None else launch_refusals(args)
    refusals += more
    from evodevo.experiments.benchmark import BenchmarkConfig as _Benchmark
    more, a2_record = amend2.launch_problems(args, _Benchmark.from_yaml(args.config), plan)
    refusals += more
    if a2_record:
        launch_record["amendment2"] = a2_record
    if plan.amendment3 is not None:
        # F4: a malformed governor block in campaign.local.yaml refuses the launch.
        try:
            from .alerts import load_local_config
            localcfg.governor_settings(load_local_config(args.local_config))
        except localcfg.LocalConfigError as exc:
            refusals.append(f"campaign.local.yaml: {exc}")
        except Exception as exc:  # noqa: BLE001 -- unreadable YAML
            refusals.append(f"campaign.local.yaml unreadable: {type(exc).__name__}: {exc}")
    a3_design = (plan.amendment3 or {}).get("design")
    if plan.amendment3 is not None and args.mode == "real" and not a3_design:
        refusals.append("real A3 launches require a derived machine plan")
    if a3_design and args.mode == "real" and not args.rehearsal:
        from .a3_launch import production_environment
        more, environment = production_environment(a3_design, launch_record["notifier"])
        refusals += more
        launch_record["amendment3"] = {"environment": environment}
        if a3_design.get("workers") is not None and args.workers != a3_design["workers"]:
            refusals.append(f"A3 plan requires {a3_design['workers']} workers, got {args.workers}")
        if a3_design.get("format_version") == 2 and a3_design.get("campaign_id") \
                and campaign_id != a3_design["campaign_id"]:
            # F8b (B4): one registered machine config, one campaign: a second campaign ID would run
            # every unit of the config a second time.
            refusals.append(f"this config is campaign {a3_design['campaign_id']!r}; got --campaign-id/--resume "
                            f"{campaign_id!r} (a second campaign would run its units twice)")
    if (a3_design or {}).get("capacity"):
        # Amendment 3.2 (d): E3 never starts before amend3 capacity has locked its evaluations per run.
        try:
            a3_units.restore(plan, os.path.join(args.output_root, campaign_id))
        except a3_units.ScreenLockError as exc:
            refusals.append(str(exc))
    post_run_plan = bool((a3_design or {}).get("post_run_source") or (a3_design or {}).get("after_campaign"))
    if post_run_plan:
        # Amendment 3.3: a post-run campaign needs its finished source (and its start gate); a3-lab-wx needs a3-lab.
        from . import post_run
        more, record = post_run.launch_problems(args, plan, campaign_id)
        refusals += more
        launch_record["amendment3_3"] = record
    if refusals:
        parser.error("refusing to start:\n  - " + "\n  - ".join(refusals))
    if args.check_only:
        print(f"launch checks passed for {campaign_id}: {json.dumps(launch_record, sort_keys=True)}")
        return 0
    if (a3_design or {}).get("post_run_source"):
        # Amendment 3.3 (b): the champions are locked once, before anything is dispatched.
        try:
            post_run.ensure_lock(plan, os.path.join(args.output_root, campaign_id), campaign_id)
        except a3_units.ScreenLockError as exc:
            parser.error(f"refusing to start: {exc}")
    if platform_base.is_windows() and plan.amendment3 is not None:
        try:
            single = platform_process.winapi.claim_singleton(r"Global\EvoDevo-A3-Scheduler")
        except OSError as exc:
            parser.error(f"could not acquire the machine-wide scheduler lock: {exc}")
        if not single:
            parser.error("another Amendment 3 scheduler is running on this machine")
    try:
        scheduler = CampaignScheduler(plan, campaign_id, args.output_root, args.workers,
            args.mode, args.grace_s, args.mirror_dir, args.no_mirror,
            allow_same_disk_mirror=args.allow_same_disk_mirror, prefetch=args.prefetch,
            local_config=args.local_config, cpu_profile=args.cpu_profile,
            override_cutoff=args.override_cutoff, worker_priority=args.worker_priority)
    except (a3_units.ScreenLockError, localcfg.LocalConfigError) as exc:
        parser.error(f"refusing to start: {exc}")
    if args.override_cutoff:
        overrides = list(scheduler._read_manifest().get("cutoff_overrides", [])) if args.resume else []
        overrides.append({"at": time.time(), "stop_dispatch_at": (plan.amendment3 or {}).get("stop_dispatch_at")})
        scheduler._manifest(cutoff_overrides=overrides)
    from evodevo.experiments.benchmark import BenchmarkConfig
    from .plan import resolve_estimate_path
    # The dashboard and monitor read their priors from the estimate this
    # campaign's plan was built from. A resumed campaign keeps the path it
    # was launched with.
    estimate_path = manifest.get("estimate_path") or str(
        resolve_estimate_path(BenchmarkConfig.from_yaml(args.config)))
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_root, text=True).strip()
    # Resume used to overwrite git_commit, losing which commit ran earlier
    # segments. Keep an append-only history alongside the latest value.
    commit_history = list(scheduler._read_manifest().get("git_commit_history", [])) if args.resume else []
    segment = {"git_commit": head, "at": time.time(), "resume": bool(args.resume)}
    if "amendment3" in launch_record:
        segment["amendment3"] = launch_record["amendment3"]
    commit_history.append(segment)
    scheduler._manifest(git_commit=head, git_commit_history=commit_history, launch_checks=launch_record,
        no_notify=bool(args.no_notify), estimate_path=estimate_path,
        config_path=args.config)
    stamp = args.stamp or scheduler._read_manifest().get("artifact_stamp")
    if stamp:
        scheduler._manifest(artifact_stamp=stamp)
        with open(os.path.join(scheduler.root, "STAMP.txt"), "w", encoding="utf-8") as handle:
            handle.write(stamp + "\n")
    if scheduler.worker_priority != "normal":
        scheduler._manifest(worker_priority=scheduler.worker_priority)
    if platform_process.base.is_windows():
        # F2, Windows only: the scheduler and every worker it spawns live in one
        # kill-on-close Job Object; a stale stop request from an earlier segment
        # is cleared, a new one stops the run gracefully (there is no SIGINT for
        # a detached process); idle sleep is blocked while the scheduler runs.
        platform_process.clear_stop_request(scheduler.root)
        tree = platform_process.contain_process_tree(platform_process.job_name(campaign_id))
        scheduler._manifest(process_tree=tree, sleep_inhibitor_held=platform_process.keep_awake())
        refusal = job_refusal(tree, plan)
        if refusal:
            parser.error(f"refusing to start: {refusal}")
        platform_process.watch_stop_requests(scheduler.root, lambda: scheduler._request_stop(None, None))
    if plan.amendment3 is not None:
        write_launch_context(scheduler.root, campaign_id, argv if argv is not None else sys.argv[1:], args)
    platform_files.atomic_write_text(os.path.join(scheduler.root, "scheduler.pgid"),
                                     str(platform_process.process_group_id()) + "\n")
    scheduler.run()
    if scheduler.stop_requested or scheduler._owner_halt():
        if scheduler.control is not None:
            print(f"Stopped ({intent_mod.describe(intent_mod.read(scheduler.root))}). Resume: "
                  f"python -m evodevo.campaign.ctl resume --campaign-id {campaign_id} "
                  f"--output-root {args.output_root}", flush=True)
        else:
            print(f"Resume: {resume_command(args, campaign_id)}", flush=True)


if __name__ == "__main__":
    # Running this module as __main__ makes every spawned PPO worker re-import
    # it (as __mp_main__) before its initializer pins thread counts -- the
    # BrokenProcessPool bug fixed in the entry-point commit. Refuse outright.
    sys.exit("error: do not run `python -m evodevo.campaign.scheduler`; "
             "use `python -m evodevo.campaign` (evodevo/campaign/__main__.py).")
