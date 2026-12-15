"""Amendment 3.3 (b): a stand-alone post-run campaign.

A config derived with ``design.post_run_source`` (``{campaign_id, campaign_root, task, arms, seeds}``) has no runs
of its own. Its re-evaluation and robustness stages re-train the champions of another, finished campaign (the
source: ``a3-lab2`` for ``a3-lab2-post``) with a2-production's stage rules, through the existing stage
machinery, dispatcher, notifications and status.

At launch (``launch_problems``, part of the scheduler's refusals, so ``--check-only`` and the Windows launcher
run it too) the campaign is refused unless:

- the source manifest says ``complete``, every listed run is complete (its phase, its ``run_final.json`` and
  its full run log) and the source journals hold 0 infra failures;
- every champion resolves (the milestone definition under the 3.0 section 4 ranking rule: invalid below valid,
  ties to the lowest evaluation index); an invalid champion is kept and not trained, as in a2-production;
- on a first launch, the p95 finish projected from measured throughput (the source campaign's own journal,
  else campaign.local.yaml) is before the start-by date (2026-12-29 18:00 IST);
- on a resume, ``champions.lock.json`` still matches the source records.

Then ``ensure_lock`` writes ``champions.lock.json`` once: the source records' sha256, each champion's genome and
body hashes and evaluation index, and the stage CPU-time limits (the source run phase's limit times the stage's
budget multiple, as in a2-production). It never holds a fitness. ``restore`` applies the lock's limits to the
plan, as ``capacity_lock.json`` does for E3.

Paths are pathlib throughout and relative to the repository root, so the same code runs under the Windows
launcher.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import statistics
import time
from pathlib import Path

from .a3_units_runtime import ScreenLockError, design_of

FORMAT = "evodevo-a3-champions-lock-v1"
LOCK = "champions.lock.json"
REPO_ROOT = Path(__file__).resolve().parents[2]
MIN_SAMPLES = 6  # as the start gate's own-journal rule (a3_units_runtime._journal_throughput)


class PostRunError(ScreenLockError):
    """A post-run campaign that must not start: its source is not finished, or its champions changed."""


# --- the source ------------------------------------------------------------------------------------

def source_of(plan) -> dict | None:
    return design_of(plan).get("post_run_source")


def after_of(plan) -> dict | None:
    return design_of(plan).get("after_campaign")


def campaign_dir(entry: dict, repo_root=None) -> Path:
    """``<campaign_root>/<campaign_id>``; a relative root is read from the repository root."""
    root = Path(entry["campaign_root"])
    if not root.is_absolute():
        root = Path(repo_root or REPO_ROOT) / root
    return root / entry["campaign_id"]


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file_sha256(path) -> str:
    from evodevo.platform.hashing import file_sha256
    return file_sha256(path)


def source_manifest(source: dict, repo_root=None) -> dict:
    manifest = _json(campaign_dir(source, repo_root) / "manifest.json")
    if manifest is None:
        raise PostRunError(f"post-run source {source['campaign_id']}: no readable manifest at "
                           f"{campaign_dir(source, repo_root) / 'manifest.json'}")
    return manifest


def source_runs(source: dict, manifest: dict) -> list:
    """[(phase dict, run dict)] of every listed run (arm order, then seed), from the source's resolved plan."""
    from .units import phase_key
    found = {}
    for phase in (manifest.get("plan") or {}).get("phases", ()):
        if phase.get("task") != source["task"]:
            continue
        for run in phase["runs"]:
            key = (run["arm"], int(run["seed"]))
            if key in found:
                raise PostRunError(f"post-run source {source['campaign_id']}: {run['arm']}/{source['task']}/seed_"
                                   f"{run['seed']} is in two phases ({phase_key(found[key][0])}, {phase_key(phase)})")
            found[key] = (phase, run)
    out, missing = [], []
    for arm in source["arms"]:
        for seed in source["seeds"]:
            if (arm, int(seed)) in found:
                out.append(found[(arm, int(seed))])
            else:
                missing.append(f"{arm}/{source['task']}/seed_{seed}")
    if missing:
        raise PostRunError(f"post-run source {source['campaign_id']}: its plan has no run {', '.join(missing)}")
    return out


def _run_key(run: dict) -> str:
    from .plan import RunPlan
    return RunPlan(**run).run_key


def source_problems(source: dict, repo_root=None) -> list:
    """Why the source cannot feed a post-run campaign ([] when it can): it must be complete, with every listed
    run complete and 0 infra failures."""
    from .amend3 import RUN_FINAL
    from .progress import journal_figures
    from .units import phase_key
    directory = campaign_dir(source, repo_root)
    try:
        manifest = source_manifest(source, repo_root)
    except PostRunError as exc:
        return [str(exc)]
    name = f"post-run source {source['campaign_id']}"
    problems = []
    if manifest.get("campaign_id") != source["campaign_id"]:
        problems.append(f"{name}: its manifest is campaign {manifest.get('campaign_id')!r}")
    if manifest.get("status") != "complete":
        problems.append(f"{name}: status {manifest.get('status')!r}, not complete")
    try:
        runs = source_runs(source, manifest)
    except PostRunError as exc:
        return problems + [str(exc)]
    phase_status = manifest.get("phase_status") or {}
    for phase, run in runs:
        key, run_key = phase_key(phase), _run_key(run)
        status = (phase_status.get(key) or {}).get("status")
        if status != "complete":
            problems.append(f"{name}: phase {key} is {status!r}, not complete")
        final = _json(directory / "runs" / run_key / RUN_FINAL)
        if not final or final.get("complete") is not True or final.get("status") != "complete":
            problems.append(f"{name}: run {run_key} is not complete ({RUN_FINAL}: "
                            f"{'missing' if not final else final.get('status')})")
    failures = journal_figures(str(directory), time.time())["infra_failures"]
    if failures:
        problems.append(f"{name}: {failures} infra failure(s) in its journals; 0 are required")
    return list(dict.fromkeys(problems))


# --- champions -------------------------------------------------------------------------------------

def champions(source: dict, repo_root=None) -> list:
    """Every listed run's champion (amend2.Champion), in arm order then seed: the milestone definition under
    the section 4 ranking rule (invalid below valid, ties to the lowest evaluation index)."""
    from . import amend2
    from .units import phase_key
    manifest = source_manifest(source, repo_root)
    directory = campaign_dir(source, repo_root)
    commit = manifest.get("git_commit", "unknown")
    out = []
    for phase, run in source_runs(source, manifest):
        config = run["config"]
        out.append(amend2._champion_from_run(
            directory / "runs" / _run_key(run), source["task"], run["arm"], int(run["seed"]),
            int(config["eval_budget"]), source["campaign_id"], commit, "campaign", phase_key(phase),
            config.get("grid_size"), valid_first=True))
    return out


def _champion_entry(champion, row: dict) -> dict:
    body = [[int(v) for v in line] for line in row["body"]]
    return {"arm": champion.arm, "seed": champion.seed, "run_key": champion.run_key, "phase": champion.phase_id,
            "eval_index": champion.eval_index, "valid": champion.valid, "trained": champion.valid,
            "invalid_reason": champion.invalid_reason,
            "genome_sha256": _sha256_text(json.dumps(row.get("genome"), sort_keys=True, separators=(",", ":"))),
            "body_sha256": _sha256_text(json.dumps(body, separators=(",", ":"))),
            "body_hash": champion.body_hash}


def stage_timeouts(plan, manifest: dict, source: dict) -> dict:
    """{stage id: CPU seconds}: the source run phase's limit times the stage's budget multiple (a2-production:
    re-evaluation x1 at the task budget, robustness x2 at twice it)."""
    phases = {id(phase): phase for phase, _run in source_runs(source, manifest)}.values()
    limits = {phase.get("timeout_s") for phase in phases}
    steps = {int(phase["ppo_timesteps"]) for phase in phases}
    if len(limits) != 1 or None in limits or len(steps) != 1:
        raise PostRunError(f"post-run source {source['campaign_id']}: its {source['task']} phases have no single "
                           f"CPU-time limit and PPO budget ({sorted(map(str, limits))}, {sorted(steps)})")
    limit, step = float(limits.pop()), steps.pop()
    out = {}
    for stage in design_of(plan).get("stages", ()):
        if not any("source_campaign" in s for s in stage["sources"]):
            continue
        multiple, rest = divmod(int(stage["budget"]), step)
        if rest or multiple < 1:
            raise PostRunError(f"{stage['id']}: budget {stage['budget']} is not a whole multiple of the source "
                               f"budget {step}")
        out[stage["id"]] = limit * multiple
    return out


def lock_payload(plan, campaign_id: str, repo_root=None) -> dict:
    """What ``champions.lock.json`` holds: hashes and indices, never a fitness."""
    from . import amend2
    source = source_of(plan)
    directory = campaign_dir(source, repo_root)
    manifest = source_manifest(source, repo_root)
    from .amend3 import RUN_FINAL
    records, entries = {}, []
    for champion in champions(source, repo_root):
        run_dir = directory / "runs" / champion.run_key
        rows = amend2.read_jsonl(run_dir / "run_log.jsonl")
        row = next(r for r in rows if int(r["eval_index"]) == champion.eval_index)
        entries.append(_champion_entry(champion, row))
        for name in ("run_log.jsonl", RUN_FINAL):
            records[f"runs/{champion.run_key}/{name}"] = _file_sha256(run_dir / name)
    return {"format": FORMAT, "campaign_id": campaign_id, "config_hash": plan.config_hash, "source": dict(source),
            "source_config_hash": manifest.get("config_hash"), "source_git_commit": manifest.get("git_commit"),
            "source_manifest_sha256_at_lock": _file_sha256(directory / "manifest.json"),
            "source_records_sha256": records, "champions": entries,
            "stage_timeouts_s": stage_timeouts(plan, manifest, source),
            "rule": "champion = the milestone definition under the 3.0 section 4 ranking rule; an invalid champion is "
                    "recorded with training_attempted false and not trained (AMENDMENT_3_3 b)"}


_STABLE = ("format", "campaign_id", "config_hash", "source", "source_config_hash", "source_records_sha256", "champions",
           "stage_timeouts_s")


def lock_problems(lock: dict, plan, campaign_id: str, repo_root=None) -> list:
    """[] when ``lock`` is what the source records give now; else why a resume is refused."""
    if lock.get("format") != FORMAT:
        return [f"{LOCK}: not a {FORMAT} file"]
    if lock.get("config_hash") != plan.config_hash or lock.get("campaign_id") != campaign_id:
        return [f"{LOCK} belongs to a different campaign config; start refused"]
    try:
        fresh = lock_payload(plan, campaign_id, repo_root)
    except Exception as exc:  # noqa: BLE001 -- a source that no longer resolves refuses the resume
        return [f"{LOCK}: the source no longer resolves its champions: {exc}"]
    changed = [key for key in _STABLE if lock.get(key) != fresh.get(key)]
    return [f"{LOCK}: {', '.join(changed)} changed since the lock was written (source records changed?); "
            "start refused"] if changed else []


def ensure_lock(plan, root, campaign_id: str, repo_root=None) -> dict:
    """Write ``champions.lock.json`` once (the first launch); on any later launch it is only verified."""
    path = Path(root) / LOCK
    if path.is_file():
        lock = _json(path) or {}
        problems = lock_problems(lock, plan, campaign_id, repo_root)
        if problems:
            raise PostRunError("; ".join(problems))
        return lock
    payload = {**lock_payload(plan, campaign_id, repo_root),
               "written_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8") as handle:  # exclusive: never a second lock
        handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return payload


def restore(plan, root):
    """``plan`` with the CPU-time limits of its post-run stages taken from the lock."""
    from evodevo.extension import a3_alloc
    path = Path(root) / LOCK
    lock = _json(path)
    if lock is None:
        raise PostRunError(f"the post-run champions are not locked (no {LOCK}); launch with python -m evodevo.campaign, "
                           "which writes it once its source checks pass")
    if lock.get("format") != FORMAT or lock.get("config_hash") != plan.config_hash:
        raise PostRunError(f"{path} belongs to a different campaign config; start refused")
    spec = {k: v for k, v in plan.amendment3.items() if k in ("cache_enabled", "stop_dispatch_at", "block_start_rule",
                                                              "design")}
    return a3_alloc.plan_of(a3_alloc.resolve_post_run(spec, lock["stage_timeouts_s"]))


def locked_champions(root) -> dict:
    """{(arm, seed): lock entry} of a locked post-run campaign ({} without a lock)."""
    lock = _json(Path(root) / LOCK) or {}
    return {(entry["arm"], int(entry["seed"])): entry for entry in lock.get("champions", ())}


def stage_champions(stage: dict, source_entry: dict, plan: dict, root, repo_root=None) -> list:
    """Champions of one post-run stage source, checked against the lock; ``source_entry["exclude"]`` lists the
    [arm, seed] pairs released before the stage."""
    design = ((plan.get("amendment3") or {}).get("design") or {})
    source = design["post_run_source"]
    if source_entry["source_campaign"] != source["campaign_id"]:
        raise PostRunError(f"{stage['stage_id']}: source {source_entry['source_campaign']} is not the plan's "
                           f"{source['campaign_id']}")
    locked = locked_champions(root)
    exclude = {(arm, int(seed)) for arm, seed in source_entry.get("exclude", ())}
    wanted = {(arm, int(seed)) for arm in source_entry["arms"] for seed in source_entry["seeds"]}
    out = []
    for champion in champions(source, repo_root):
        key = (champion.arm, champion.seed)
        if key not in wanted or key in exclude:
            continue
        entry = locked.get(key)
        if entry is None or (entry["eval_index"], entry["body_hash"], entry["valid"]) != (
                champion.eval_index, champion.body_hash, champion.valid):
            raise PostRunError(f"{champion.run_key}: champion differs from {LOCK}; stage refused")
        out.append(champion)
    return out


# --- the start gate -----------------------------------------------------------------------------------

def source_throughput(source: dict, repo_root=None) -> dict | None:
    """Median and SD of the source campaign's completed training seconds per million PPO steps for its listed runs
    (at least MIN_SAMPLES), or None: the same measurement as the start gate's own-journal rule."""
    from .progress import iter_jsonl
    try:
        manifest = source_manifest(source, repo_root)
        runs = source_runs(source, manifest)
    except PostRunError:
        return None
    budgets = {_run_key(run): int(phase["ppo_timesteps"]) for phase, run in runs}
    latest = {}
    for row in iter_jsonl(campaign_dir(source, repo_root) / "journal.jsonl"):
        if row.get("run_key") in budgets:
            latest[(row["run_key"], row.get("eval_index"), row.get("ppo_k"))] = row
    samples = []
    for (run_key, _index, _k), row in latest.items():
        result = row.get("result") or {}
        elapsed = result.get("wall_clock_s")
        if result.get("completed") and isinstance(elapsed, (int, float)) and math.isfinite(elapsed) and elapsed > 0:
            samples.append(elapsed * 1e6 / budgets[run_key])
    if len(samples) < MIN_SAMPLES:
        return None
    return {"mean": statistics.median(samples), "sd": statistics.stdev(samples), "samples": len(samples)}


def projection(plan, trained: int, throughput: dict, workers: float, now: float, repo_root=None) -> dict:
    """The p95 finish of every post-run training, stage after stage, from measured throughput: the source's own
    journal, else campaign.local.yaml (imported journal, else bench x 1.45). ``trained``: valid champions."""
    from evodevo.extension.a3_derive import _band
    from .a3_units_runtime import start_gate_cell
    source = source_of(plan)
    grid = next(s.get("grid", 5) for st in design_of(plan)["stages"] for s in st["sources"] if "source_campaign" in s)
    cell, origin = start_gate_cell(source_throughput(source, repo_root), throughput or {}, source["task"], grid)
    if cell is None:
        return {"problem": f"no measured throughput for {source['task']}|{grid} (source journal or campaign.local.yaml)"}
    utilization = float((throughput or {}).get("utilization", 1.0))
    relative = float((throughput or {}).get("relative_error", 0.1))
    hours, rows = 0.0, []
    for stage in design_of(plan)["stages"]:
        seconds = float(cell["mean"]) * int(stage["budget"]) / 1e6
        sd = float(cell.get("sd", 0.0)) * int(stage["budget"]) / 1e6
        count = int(stage["n"]) * trained
        band = _band(count, seconds, sd, max(1, workers), utilization * min(1, workers), relative) if count else \
            {"p95": 0.0}
        hours += band["p95"]
        rows.append({"stage": stage["id"], "trainings": count, "p95_h": band["p95"]})
    by = min(amend3_instant(design_of(plan)["unit_start_by"][s["id"]]) for s in design_of(plan)["stages"])
    finish = now + hours * 3600
    return {"throughput_source": "source journal" if origin == "measured" else origin,
            **({"throughput_samples": cell["samples"]} if "samples" in cell else {}),
            "workers": workers, "stages": rows, "p95_h": hours, "p95_finish": _iso(finish),
            "start_by": _iso(by), "in_time": finish <= by}


def amend3_instant(text) -> float:
    from .amend3 import parse_instant
    return parse_instant(text).timestamp()


def _iso(epoch: float) -> str:
    return dt.datetime.fromtimestamp(epoch, dt.timezone(dt.timedelta(hours=5, minutes=30))).isoformat(
        timespec="seconds")


def _workers(args, local) -> float:
    """``throughput.effective_workers``, else the fewest workers the governor allows (by day or by night, less its
    rest breaks), else the pool: never more than the scheduler's start gate would count."""
    from . import localcfg
    from .governor import default_night_workers
    throughput = localcfg.throughput_settings(local) or {}
    if throughput.get("effective_workers"):
        return float(throughput["effective_workers"])
    workers = float(int(args.workers))
    try:
        governor = localcfg.governor_settings(local)
    except localcfg.LocalConfigError:
        governor = None
    if governor and governor.get("enabled"):
        night = governor["workers_night"] if governor.get("workers_night") is not None else default_night_workers()
        workers = float(min(int(args.workers), int(governor["workers_day"]), int(night)))
        every, rest = float(governor.get("rest_every_minutes") or 0), float(governor.get("rest_minutes") or 0)
        if every > 0 and rest > 0:
            workers *= every / (every + rest)
    return max(1.0, workers)


# --- launch --------------------------------------------------------------------------------------------

def launch_problems(args, plan, campaign_id: str, *, repo_root=None, now=None) -> tuple:
    """(refusals, launch record) of a post-run or after-campaign config; ([], {}) for every other plan."""
    problems, record = [], {}
    after = after_of(plan)
    if after is not None:
        manifest = _json(campaign_dir(after, repo_root) / "manifest.json") or {}
        if manifest.get("status") != "complete":
            problems.append(f"this config launches only after campaign {after['campaign_id']} is complete "
                            f"(AMENDMENT_3_3 a); its status is {manifest.get('status')!r}")
        record["after_campaign"] = {"campaign_id": after["campaign_id"], "status": manifest.get("status")}
    source = source_of(plan)
    if source is None:
        return problems, record
    more = source_problems(source, repo_root)
    record["post_run"] = {"source": source["campaign_id"], "source_checks": "passed" if not more else "refused"}
    if more:
        return problems + more, record
    from .amend2 import ChampionError
    try:
        found = champions(source, repo_root)
    except (ChampionError, PostRunError, OSError, ValueError, KeyError) as exc:
        return problems + [f"post-run champions: {exc}"], record
    trained = sum(1 for c in found if c.valid)
    record["post_run"].update(champions=len(found), trained=trained, invalid=len(found) - trained)
    root = Path(args.output_root) / campaign_id
    if (root / LOCK).is_file():
        problems += lock_problems(_json(root / LOCK) or {}, plan, campaign_id, repo_root)
        record["post_run"]["lock"] = "verified"
    elif not args.resume:
        from . import localcfg
        from .alerts import load_local_config
        try:
            local = load_local_config(args.local_config)
        except Exception:  # noqa: BLE001 -- the A3 launch refuses an unreadable campaign.local.yaml elsewhere
            local = {}
        gate = projection(plan, trained, localcfg.throughput_settings(local) or {}, _workers(args, local),
                          time.time() if now is None else now, repo_root)
        record["post_run"]["gate"] = gate
        if "problem" in gate:
            problems.append(f"post-run start gate: {gate['problem']}")
        elif not gate["in_time"]:
            problems.append(f"post-run start gate: p95 finish {gate['p95_finish']} is after {gate['start_by']} "
                            "(AMENDMENT_3_3 b); not started")
    else:
        problems.append(f"post-run resume without {LOCK}; start refused")
    return problems, record
