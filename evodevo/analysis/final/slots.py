"""Registered slots (experiment -> task -> arm -> seed) and the status of every pending campaign.

Pending campaigns are read from their own manifests. Until a campaign's manifest says ``complete``, every
run is complete and its journals hold 0 failures, it is inventoried only (counts, states, times) and no
fitness is read.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from .common import read_jsonl, sha256_file
from .integrity import dir_stats, iso, plan_hash, verify_against_mirror

FN = "evodevo/analysis/final/slots.py"
RECORDS = {"a3-lab": "A3_LAB_DECISIONS.json", "a3-lab-wx": "A3_LAB_WX_DECISIONS.json",
           "a3-lab2": "A3_LAB2_DECISIONS.json", "a3-lab2-post": "A3_LAB2_POST_DECISIONS.json"}
ROLE = {"a3-lab": "E2 UpStepper-v0 direct_v s0-9 (core s0-4 + extension s5-9) and Walker-v0 direct_v s0-4, "
                  "with re-evaluation and 2x robustness",
        "a3-lab-wx": "E2 Walker-v0 direct_v s5-9 with re-evaluation and 2x robustness (Amendment 3.3 a)",
        "a3-lab2": "E3 Pusher-v0, arms direct, direct_v, nca, rule_based, seeds 0-4",
        "a3-lab2-post": "E3 Pusher-v0 champion re-evaluation and 2x robustness (Amendment 3.3 b, EXPLORATORY)"}


def load_record(repo, cid):
    path = Path(repo) / "docs/campaign_prep/a3" / RECORDS[cid]
    return json.loads(path.read_text()), path


def expected_units(record):
    """[(unit_id, kind, key, arm, seed)] in queue order, from the derived record."""
    units = record["campaign_spec"]["design"]["units"]
    return [(uid, units[uid]["kind"], units[uid]["key"], units[uid]["arm"], units[uid]["seed"])
            for uid in record["units"]]


def expected_runs(record):
    """Run directories the campaign will write: {(task_or_label, arm, seed): dict}."""
    design = record["campaign_spec"]["design"]
    out = {}
    for phase in design.get("phases", []):
        for run in phase["runs"]:
            out[(phase["task"] if "task" in phase else run.get("task"), run["arm"], run["seed"])] = {
                "phase": phase["id"], "eval_budget": run["config"]["eval_budget"],
                "grid": run["config"].get("grid_size"), "task": run.get("task", phase.get("task"))}
    for phase in design.get("pending_phases", []):
        for arm in phase["arms"]:
            for seed in phase["seeds"]:
                out[(phase["primary"], arm, seed)] = {"phase": phase["id"], "eval_budget": phase["eval_budget"],
                                                      "grid": phase["grid"], "task": phase["primary"],
                                                      "fallback": phase.get("fallback")}
    return out


def expected_trainings(record):
    design = record["campaign_spec"]["design"]
    rows = []
    for stage in design.get("stages", []):
        n_champions = 0
        for src in stage["sources"]:
            if "phase" in src:
                n_champions += sum(len(p["runs"]) for p in design.get("phases", []) if p["id"] == src["phase"])
            else:
                n_champions += len(src.get("arms", [])) * len(src.get("seeds", []))
        rows.append({"stage": stage["id"], "task": stage["task"], "n_per_champion": stage["n"],
                     "budget": stage["budget"], "champions": n_champions, "trainings": n_champions * stage["n"],
                     "exploratory": stage["id"] in (design.get("exploratory") or [])})
    return rows


def _run_dir(campaign_dir, task, arm, seed, grid):
    base = Path(campaign_dir) / "runs" / arm / task
    return base / f"grid_{grid}" / f"seed_{seed}" if grid is not None else base / f"seed_{seed}"


def inventory(cid, campaign_dirs, repo, prov):
    """Counts, states and times only. Never reads a fitness value."""
    record, record_path = load_record(repo, cid)
    exp_runs = expected_runs(record)
    exp_train = expected_trainings(record)
    result = {"campaign_id": cid, "role": ROLE[cid],
              "record": record_path.name, "record_plan_hash": record["plan_hash"], "record_lock_hash": record["lock_hash"],
              "record_commit": record["commit"], "expected_runs": len(exp_runs),
              "expected_trainings": sum(r["trainings"] for r in exp_train), "units": len(record["units"]),
              "sequence": record["campaign_spec"]["design"]["sequence"],
              "cutoffs": sorted(set(record["campaign_spec"]["design"]["unit_cutoffs"].values())),
              "present": bool(campaign_dirs), "copies": [], "status": "PENDING", "checks": []}
    prov.put(f"PENDING/{cid}/expected_runs", len(exp_runs), files=[record_path], field="runs in the derived record",
             fn=FN + ":inventory")
    prov.put(f"PENDING/{cid}/expected_trainings", result["expected_trainings"], files=[record_path],
             field="post-run trainings in the derived record (champions x n)", fn=FN + ":inventory")
    prov.put(f"PENDING/{cid}/units", len(record["units"]), files=[record_path], field="units", fn=FN + ":inventory")
    if not campaign_dirs:
        result["runs"] = [{"task": k[0], "arm": k[1], "seed": k[2], "state": "PENDING", **v} for k, v in sorted(exp_runs.items())]
        result["trainings"] = [{**r, "settled": None, "state": "PENDING"} for r in exp_train]
        return result
    directory = Path(campaign_dirs[0])
    manifest = json.loads((directory / "manifest.json").read_text())
    count, size = dir_stats(directory)
    result.update({"path_label": prov.roots.label(directory), "files": count, "bytes": size,
                   "manifest_status": manifest.get("status"), "started": iso(manifest.get("started_at")),
                   "ended": iso(manifest.get("ended_at")), "config_hash": manifest.get("config_hash"),
                   "config_hash_recomputed": plan_hash(manifest["plan"]),
                   "stages": [{"unit": k, "status": v.get("status"), "started": iso(v.get("started_at")),
                               "ended": iso(v.get("ended_at"))} for k, v in manifest.get("phase_status", {}).items()]})
    checks = []
    checks.append(("manifest status is complete", manifest.get("status") == "complete"))
    checks.append(("plan hash recomputes to the manifest config_hash", result["config_hash"] == result["config_hash_recomputed"]))
    checks.append(("manifest config_hash equals the derived record's plan_hash (or its resolved lock)",
                   result["config_hash"] in (record["plan_hash"],) or bool(manifest.get("plan", {}).get("amendment3"))))
    runs = []
    all_complete = True
    for (task, arm, seed), spec in sorted(exp_runs.items()):
        grid = spec["grid"]
        rdir = _run_dir(directory, task, arm, seed, grid)
        if not rdir.exists() and spec.get("fallback"):
            alt = _run_dir(directory, spec["fallback"], arm, seed, grid)
            if alt.exists():
                rdir, task = alt, spec["fallback"]
        final = rdir / "run_final.json"
        log = rdir / "run_log.jsonl"
        n_rows = sum(1 for _ in open(log, "rb")) if log.is_file() else 0
        state = "MISSING"
        info = {}
        if final.is_file():
            fin = json.loads(final.read_text())
            # counts and states only: never read best_fitness here
            info = {k: fin.get(k) for k in ("complete", "status", "evaluations_used", "eval_budget",
                                            "written_at", "unit_id", "total_rejected_draws", "cpu_timeouts")}
            state = "COMPLETE" if fin.get("complete") else "INCOMPLETE"
        elif n_rows:
            state = "RUNNING_OR_STOPPED"
        all_complete &= state == "COMPLETE"
        runs.append({"task": task, "arm": arm, "seed": seed, "state": state, "log_rows": n_rows,
                     "eval_budget": spec["eval_budget"], **info})
    result["runs"] = runs
    checks.append(("every registered run has run_final.json complete=true", all_complete))
    trainings = []
    for kind, fname in (("reeval", "reeval.jsonl"), ("robustness", "robustness.jsonl")):
        path = directory / fname
        settled = {}
        if path.is_file():
            for row in read_jsonl(path):
                if row.get("completed") or str(row.get("reason") or "").startswith("invalid_champion"):
                    settled.setdefault(row.get("stage"), set()).add((row.get("arm"), row.get("seed"), row.get("k")))
        for r in exp_train:
            if r["stage"].startswith(kind):
                trainings.append({**r, "settled": len(settled.get(r["stage"], ())),
                                  "state": "COMPLETE" if len(settled.get(r["stage"], ())) >= r["trainings"] else "INCOMPLETE"})
    result["trainings"] = trainings
    if exp_train:
        checks.append(("every post-run stage has all trainings settled", all(t["state"] == "COMPLETE" for t in trainings)))
    journal = directory / "journal.jsonl"
    errors = rows = 0
    if journal.is_file():
        for rec in read_jsonl(journal):
            rows += 1
            res = rec.get("result") or {}
            errors += bool(res.get("error") or res.get("traceback") or not res.get("completed"))
    result["journal_rows"], result["journal_failures"] = rows, errors
    checks.append(("journal has 0 failed trainings", errors == 0))
    if cid == "a3-lab2-post":
        checks.append(("champions.lock.json present", (directory / "champions.lock.json").is_file()))
    if cid == "a3-lab2":
        cap = directory / "capacity_lock.json"
        checks.append(("capacity_lock.json present (E3 evaluations per run locked)", cap.is_file()))
        if cap.is_file():
            result["capacity_lock"] = {k: v for k, v in json.loads(cap.read_text()).items()
                                       if k in ("evaluations", "timeout_s", "format", "locked_at")}
    if (directory / "mirror_checksums.json").is_file():
        mirror = verify_against_mirror(directory)
        result["mirror"] = {k: (len(v) if isinstance(v, list) else v) for k, v in mirror.items()}
        checks.append(("every file matches mirror_checksums.json", not mirror["mismatched"] and not mirror["missing"]))
    result["checks"] = [{"check": c, "pass": bool(ok)} for c, ok in checks]
    complete = all(ok for _c, ok in checks)
    result["status"] = "COMPLETE" if complete else "PRESENT_INCOMPLETE"
    for k in ("files", "bytes", "journal_rows", "journal_failures"):
        prov.put(f"PENDING/{cid}/{k}", result[k], files=[directory / "manifest.json"], field=k, fn=FN + ":inventory")
    return result


def completeness(e1, pending, e5):
    """Rows of the completeness matrix (experiment, task, arm, seeds/expected/complete, status, source)."""
    rows = []
    for task in ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1"):
        for arm in ("direct", "nca", "rule_based"):
            seeds = e1.seeds(task, arm)
            complete = [s for s in seeds if len(e1.runs[(task, arm, s)]["frame"]) == 300]
            rows.append({"experiment": "E1", "task": task, "arm": arm, "seeds": "0-9", "expected": 10,
                         "complete": len(complete), "status": "COMPLETE" if len(complete) == 10 else "INCOMPLETE",
                         "source": "orig s0-4 + a2 s5-9" if task != "ObstacleTraverser-v1" else "a2 s0-9"})
    for task in ("Walker-v0", "UpStepper-v0"):
        seeds = e1.seeds(task, "rule_based_monotone", e1.mono)
        rows.append({"experiment": "E1 monotone", "task": task, "arm": "rule_based_monotone", "seeds": "0-4",
                     "expected": 5, "complete": sum(1 for s in seeds if len(e1.mono[(task, "rule_based_monotone", s)]["frame"]) == 300),
                     "status": "COMPLETE", "source": "original campaign"})
    for cid, inv in pending.items():
        by = {}
        for r in inv["runs"]:
            by.setdefault((r["task"], r["arm"]), []).append(r)
        exp = "E3" if cid == "a3-lab2" else "E2"
        for (task, arm), rs in sorted(by.items()):
            seeds = sorted(r["seed"] for r in rs)
            rows.append({"experiment": exp, "task": task, "arm": arm,
                         "seeds": f"{seeds[0]}-{seeds[-1]}" if seeds == list(range(seeds[0], seeds[-1] + 1)) else str(seeds),
                         "expected": len(rs), "complete": sum(1 for r in rs if r["state"] == "COMPLETE"),
                         "status": inv["status"] if inv["present"] else "PENDING", "source": cid})
        for t in inv.get("trainings", []):
            rows.append({"experiment": ("E3 post-run" if "Pusher" in t["task"] else "E2 post-run"), "task": t["task"],
                         "arm": "all in stage", "seeds": t["stage"], "expected": t["trainings"],
                         "complete": t["settled"] if t["settled"] is not None else 0,
                         "status": (t["state"] if inv["present"] else "PENDING") + (" (EXPLORATORY)" if t["exploratory"] else ""),
                         "source": cid})
    rows.append({"experiment": "E3", "task": "Carrier-v0 / BeamToppler-v0", "arm": "all", "seeds": "-", "expected": 0,
                 "complete": 0, "status": "NOT RUN (both failed the CEILING gate, Amendment 3.2 a)", "source": "-"})
    rows.append({"experiment": "E4", "task": "Walker-v0 7x7", "arm": "all", "seeds": "-", "expected": 0, "complete": 0,
                 "status": "WITHDRAWN (Amendment 3.2 e)", "source": "-"})
    if e5:
        for size, status in sorted(e5["decision_status"].items()):
            rows.append({"experiment": "E5", "task": f"grid {size}x{size}", "arm": "direct, direct_v, nca, rule_based",
                         "seeds": "seed 0", "expected": 4, "complete": sum(1 for r in e5["rows"] if r["grid"] == size),
                         "status": f"COMPLETE (calibration {status})", "source": "results/a3/grid_study"})
    return rows
