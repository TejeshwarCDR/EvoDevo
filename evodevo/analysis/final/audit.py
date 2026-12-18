"""Step 1: inventory and integrity audit of the complete campaigns (original 20260930T044002Z, a2-production)."""

from __future__ import annotations

import json
from pathlib import Path

from . import integrity as I
from .common import dir_stats

FN = "evodevo/analysis/final/audit.py"


def campaign_inventory(P, cid, directory):
    """Record a campaign directory's file count, size and manifest summary as provenance."""
    directory = Path(directory)
    _, summ = I.manifest_summary(directory)
    count, size = dir_stats(directory)
    mpath = directory / "manifest.json"
    out = {"campaign_id": cid, "path": P.roots.label(directory), "files": count, "bytes": size, **summ}
    for k in ("files", "bytes"):
        P.put(
            f"INV/{cid}/{k}",
            out[k],
            files=[mpath],
            field=f"{k} under the campaign directory (excluding .DS_Store)",
            fn=FN + ":campaign_inventory",
        )
    P.put(
        f"INV/{cid}/config_hash_matches",
        summ["config_hash_matches"],
        files=[mpath],
        field="sha256(compact sorted JSON of manifest.plan) == manifest.config_hash",
        fn=FN + " -> integrity.plan_hash",
    )
    for st in summ["stages"]:
        if st["hours"] is not None:
            P.put(
                f"INV/{cid}/stage/{st['unit']}/hours",
                st["hours"],
                files=[mpath],
                field=f"phase_status[{st['unit']}] ended_at - started_at",
                fn=FN,
            )
    out["journal"] = I.journal_summary(directory)
    for k in ("rows", "completed", "errors", "duplicate_keys"):
        P.put(
            f"INV/{cid}/journal/{k}",
            out["journal"][k],
            files=[directory / "journal.jsonl"],
            field=f"journal.jsonl {k}",
            fn=FN + " -> integrity.journal_summary",
        )
    mirror = I.verify_against_mirror(directory)
    out["mirror"] = mirror
    if mirror["present"]:
        for key in ("entries", "matched", "mismatched", "missing", "extra_local"):
            value = mirror[key]
            P.put(
                f"INV/{cid}/mirror/{key}",
                len(value) if isinstance(value, list) else value,
                files=[directory / "mirror_checksums.json"],
                field=key,
                fn=FN + " -> integrity.verify_against_mirror",
            )
    return out


def run_audit(e1, P):
    """Per-run budget consumption, sentinel scan, checkpoint agreement, config-vs-lock, exclusions."""
    rows = []
    a2m = e1.manifest
    orig = json.loads(e1.original_manifest_path.read_text())
    cfg = {}
    for man, label in ((a2m, "a2-production"), (orig, "original")):
        for ph in man["plan"]["phases"]:
            for run in ph["runs"]:
                cfg[(label, run["arm"], run["task"] if "task" in run else ph["task"], run["seed"])] = run["config"]
    pools = list(e1.runs.items()) + [(k, v) for k, v in e1.mono.items() if k[1] == "rule_based_monotone"]
    for (task, arm, seed), run in pools:
        label = "original" if "original" in run["label"] else "a2-production"
        config = cfg.get((label, arm, task, seed))
        budget = config["eval_budget"] if config else 300
        b = I.run_budget_audit(run["frame"], budget)
        ck = I.checkpoint_audit(run["dir"])
        diff = None
        if label == "a2-production" and task != "ObstacleTraverser-v1":
            ref = cfg.get(("original", arm, task, 0))
            diff = I.config_diff(config, ref) if ref else ["no reference"]
        row = {
            "task": task,
            "arm": arm,
            "seed": seed,
            "source": label,
            **b,
            "checkpoint_last_generation": ck.get("last_generation"),
            "checkpoint_done": ck.get("done"),
            "checkpoint_evaluations_used": ck.get("evaluations_used"),
            "checkpoint_agrees": ck.get("evaluations_used") == b["evaluations"]
            and ck.get("evals_valid_cumulative") == b["valid"],
            "config_fields_differing_from_original_s0": diff,
            "ppo_timesteps": config and config.get("ppo_timesteps"),
            "ppo_seeds": config and config.get("ppo_seeds"),
        }
        rows.append(row)
        base = f"AUD/{task}/{arm}/s{seed}"
        for k in (
            "evaluations",
            "valid",
            "invalid",
            "sentinel_fitness_rows",
            "valid_below_minus10",
            "valid_at_or_below_sentinel",
            "partial_k_completions",
            "infra_failure_count_sum",
            "cache_hits",
        ):
            P.put(
                f"{base}/{k}", row[k], files=[run["log"]], field=k, fn=FN + ":run_audit -> integrity.run_budget_audit"
            )
    # totals
    tot = {
        k: sum(r[k] for r in rows)
        for k in (
            "evaluations",
            "valid",
            "invalid",
            "sentinel_fitness_rows",
            "valid_below_minus10",
            "valid_at_or_below_sentinel",
            "invalid_not_at_sentinel",
            "partial_k_completions",
            "infra_failure_count_sum",
            "cache_hits",
        )
    }
    tot["runs"] = len(rows)
    tot["runs_complete"] = sum(1 for r in rows if r["complete"])
    tot["runs_checkpoint_agrees"] = sum(1 for r in rows if r["checkpoint_agrees"])
    tot["runs_without_valid"] = sum(1 for r in rows if r["valid"] == 0)
    tot["a2_seed59_runs_config_differs"] = sum(1 for r in rows if r["config_fields_differing_from_original_s0"])
    logs = [run["log"] for _k, run in pools]
    for k, v in tot.items():
        P.put(
            f"AUD/total/{k}", v, files=logs, field=f"sum over the {len(rows)} E1 + monotone runs", fn=FN + ":run_audit"
        )
    for task in ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1"):
        for arm in ("direct", "nca", "rule_based"):
            sel = [r for r in rows if r["task"] == task and r["arm"] == arm]
            inv = sum(r["invalid"] for r in sel)
            ev = sum(r["evaluations"] for r in sel)
            P.put(
                f"AUD/{task}/{arm}/invalid_share",
                inv / ev,
                files=[run["log"] for (t, a, s), run in pools if t == task and a == arm],
                field="invalid evaluations / evaluations over the arm's 10 runs",
                fn=FN,
            )
            sel04 = [r for r in sel if r["seed"] <= 4]
            P.put(
                f"AUD/{task}/{arm}/invalid_share_s0_4",
                sum(r["invalid"] for r in sel04) / sum(r["evaluations"] for r in sel04),
                files=[run["log"] for (t, a, s), run in pools if t == task and a == arm and s <= 4],
                field="invalid / evaluations over seeds 0-4",
                fn=FN,
            )
            P.put(
                f"AUD/{task}/{arm}/runs_without_valid",
                sum(1 for r in sel if r["valid"] == 0),
                files=[run["log"] for (t, a, s), run in pools if t == task and a == arm],
                field="runs with zero valid evaluations",
                fn=FN,
            )
    # independence across tasks: generation 0 (same arm, same seed) and whole trajectories
    shared = {}
    for arm in ("direct", "nca", "rule_based"):
        same = 0
        for seed in range(10):
            seqs = {
                t: tuple(e1.runs[(t, arm, seed)]["frame"].query("generation == 0")["body_hash"])
                for t in ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1")
                if (t, arm, seed) in e1.runs
            }
            same += len(set(seqs.values())) == 1
        shared[arm] = same
        P.put(
            f"AUD/gen0_identical_across_tasks/{arm}",
            same,
            files=logs,
            field="seeds (of 10) whose generation-0 body_hash sequence is identical on all 3 tasks",
            fn=FN + ":run_audit",
        )
    identical_runs = []
    for arm in ("direct", "nca", "rule_based"):
        for seed in range(10):
            seqs = {
                t: tuple(e1.runs[(t, arm, seed)]["frame"]["body_hash"])
                for t in ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1")
                if (t, arm, seed) in e1.runs
            }
            if len(seqs) == 3 and len(set(seqs.values())) == 1:
                identical_runs.append(f"{arm}/s{seed}")
    P.put(
        "AUD/identical_full_trajectories_across_tasks",
        ", ".join(identical_runs) or "none",
        files=logs,
        field="arm/seed whose full 300-evaluation body sequence is identical on all 3 tasks",
        fn=FN + ":run_audit",
    )
    # repeated bodies within a run: does a re-trained body return the same fitness?
    rep = diff = 0
    per = {}
    for (task, arm, _seed), run in pools:
        fr = run["frame"][run["frame"]["valid"]]
        first = {}
        r_n = d_n = 0
        for h, f in zip(fr["body_hash"], fr["fitness"], strict=True):
            if h in first:
                r_n += 1
                d_n += f != first[h]
            else:
                first[h] = f
        rep += r_n
        diff += d_n
        per[(task, arm)] = per.get((task, arm), 0) + r_n
    P.put(
        "AUD/repeat_evaluations",
        rep,
        files=logs,
        field="valid evaluations of a body already evaluated in the same run",
        fn=FN + ":run_audit",
    )
    P.put(
        "AUD/repeat_evaluations_with_different_fitness",
        diff,
        files=logs,
        field="repeats whose fitness differs from the body's first evaluation in that run",
        fn=FN + ":run_audit",
    )
    for (task, arm), v in per.items():
        P.put(f"AUD/{task}/{arm}/repeat_evaluations", v, files=logs, field="repeats summed over the arm's runs", fn=FN)
    tot["gen0_identical_across_tasks"] = shared
    tot["identical_full_trajectories"] = identical_runs
    tot["repeat_evaluations"] = rep
    tot["repeat_evaluations_with_different_fitness"] = diff
    return rows, tot
