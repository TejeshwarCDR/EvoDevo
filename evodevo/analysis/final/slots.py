"""Registered slots (experiment -> task -> arm -> seed) and the status of every pending campaign.

Pending campaigns are read from their own manifests. Until a campaign's manifest says ``complete``, every
run is complete and its journals hold 0 failures, it is inventoried only (counts, states, times) and no
fitness is read.
"""

from __future__ import annotations

import json
from pathlib import Path

from .common import read_jsonl
from .integrity import plan_hash, transfer_exclusions, verify_against_mirror

FN = "evodevo/analysis/final/slots.py"
RECORDS = {
    "a3-lab": "A3_LAB_DECISIONS.json",
    "a3-lab-wx": "A3_LAB_WX_DECISIONS.json",
    "a3-lab2": "A3_LAB2_DECISIONS.json",
    "a3-lab2-post": "A3_LAB2_POST_DECISIONS.json",
}
ROLE = {
    "a3-lab": "E2 UpStepper-v0 direct_v s0-9 (core s0-4 + extension s5-9) and Walker-v0 direct_v s0-4, "
    "with re-evaluation and 2x robustness",
    "a3-lab-wx": "E2 Walker-v0 direct_v s5-9 with re-evaluation and 2x robustness (Amendment 3.3 a)",
    "a3-lab2": "E3 Pusher-v0, arms direct, direct_v, nca, rule_based, seeds 0-4",
    "a3-lab2-post": "E3 Pusher-v0 champion re-evaluation and 2x robustness (Amendment 3.3 b, EXPLORATORY)",
}


def load_record(repo, cid):
    """Return an Amendment 3 decision record and its path for a campaign ID."""
    path = Path(repo) / "docs/campaign_prep/a3" / RECORDS[cid]
    return json.loads(path.read_text()), path


def expected_units(record):
    """[(unit_id, kind, key, arm, seed)] in queue order, from the derived record."""
    units = record["campaign_spec"]["design"]["units"]
    return [
        (uid, units[uid]["kind"], units[uid]["key"], units[uid]["arm"], units[uid]["seed"]) for uid in record["units"]
    ]


def expected_runs(record):
    """Run directories the campaign will write: {(task_or_label, arm, seed): dict}."""
    design = record["campaign_spec"]["design"]
    out = {}
    for phase in design.get("phases", []):
        for run in phase["runs"]:
            out[(phase["task"] if "task" in phase else run.get("task"), run["arm"], run["seed"])] = {
                "phase": phase["id"],
                "eval_budget": run["config"]["eval_budget"],
                "grid": run["config"].get("grid_size"),
                "task": run.get("task", phase.get("task")),
            }
    for phase in design.get("pending_phases", []):
        for arm in phase["arms"]:
            for seed in phase["seeds"]:
                out[(phase["primary"], arm, seed)] = {
                    "phase": phase["id"],
                    "eval_budget": phase["eval_budget"],
                    "grid": phase["grid"],
                    "task": phase["primary"],
                    "fallback": phase.get("fallback"),
                }
    return out


def expected_trainings(record):
    """Return the expected number of trainings per registered stage of a record."""
    design = record["campaign_spec"]["design"]
    rows = []
    for stage in design.get("stages", []):
        n_champions = 0
        for src in stage["sources"]:
            if "phase" in src:
                n_champions += sum(len(p["runs"]) for p in design.get("phases", []) if p["id"] == src["phase"])
            else:
                n_champions += len(src.get("arms", [])) * len(src.get("seeds", []))
        rows.append(
            {
                "stage": stage["id"],
                "task": stage["task"],
                "n_per_champion": stage["n"],
                "budget": stage["budget"],
                "champions": n_champions,
                "trainings": n_champions * stage["n"],
                "exploratory": stage["id"] in (design.get("exploratory") or []),
            }
        )
    return rows


def _run_dir(campaign_dir, task, arm, seed, grid):
    base = Path(campaign_dir) / "runs" / arm / task
    return base / f"grid_{grid}" / f"seed_{seed}" if grid is not None else base / f"seed_{seed}"


def inventory(cid, campaign_dirs, repo, prov):
    """Select the first admitted copy. A3.3a arrival checks precede reading fitness."""
    record, record_path = load_record(repo, cid)
    exp_runs = expected_runs(record)
    exp_train = expected_trainings(record)
    result = {
        "campaign_id": cid,
        "role": ROLE[cid],
        "record": record_path.name,
        "expected_runs": len(exp_runs),
        "expected_trainings": sum(r["trainings"] for r in exp_train),
        "units": len(record["units"]),
        "present": bool(campaign_dirs),
        "status": "PENDING",
        "checks": [],
        "excluded": [],
        "runs": [
            {"task": k[0], "arm": k[1], "seed": k[2], "state": "PENDING", **v} for k, v in sorted(exp_runs.items())
        ],
        "trainings": [{**r, "settled": None, "state": "PENDING"} for r in exp_train],
    }
    for key in ("expected_runs", "expected_trainings", "units"):
        prov.put(f"PENDING/{cid}/{key}", result[key], files=[record_path], field=key, fn=FN + ":inventory")

    first = None
    for directory in campaign_dirs:
        directory = Path(directory)
        try:
            inspected = _arrival(cid, directory, exp_runs, exp_train)
        except (OSError, ValueError, KeyError, TypeError):
            inspected = {
                "status": "PRESENT_INCOMPLETE",
                "checks": [{"check": "Required transfer records are readable and well formed", "pass": False}],
            }
        if first is None or inspected["status"] == "COMPLETE":
            first = {**inspected, "directory": directory}
        if inspected["status"] == "COMPLETE":
            break
    if first is not None:
        result.update(first)
        directory = result["directory"]
        result["path_label"] = prov.roots.label(directory)
        for name in ("manifest.json", "journal.jsonl", "mirror_checksums.json", "TRANSFER_EXCLUDES.txt"):
            if (directory / name).is_file():
                prov.file(directory / name)
        if result.get("journal_failures") is not None:
            prov.put(
                f"PENDING/{cid}/journal_failures",
                result["journal_failures"],
                files=[directory / "journal.jsonl"],
                field="failed trainings",
                fn=FN + ":_arrival",
            )
    return result


def _arrival(cid, directory, exp_runs, exp_train):
    """Apply ANALYSIS_NOTE_A3_3a.md, “Arrival checks for transferred campaigns”."""
    manifest = json.loads((directory / "manifest.json").read_text())
    excluded = transfer_exclusions(directory)
    checks = [
        ("Manifest is complete", manifest.get("status") == "complete"),
        (
            "Plan re-hashes to manifest config_hash",
            bool(manifest.get("plan")) and manifest.get("config_hash") == plan_hash(manifest["plan"]),
        ),
    ]
    capacity = directory / "capacity_lock.json"
    locked_budget = None
    if cid == "a3-lab2":
        checks.append(("Capacity lock is present", capacity.is_file()))
        if capacity.is_file():
            locked_budget = json.loads(capacity.read_text()).get("evaluations")
    if cid == "a3-lab2-post":
        checks.append(("Champions lock is present", (directory / "champions.lock.json").is_file()))

    runs = []
    for (task, arm, seed), spec in sorted(exp_runs.items()):
        if spec.get("fallback") and locked_budget and not _run_dir(directory, task, arm, seed, spec["grid"]).is_dir():
            task = spec["fallback"]
        run_path = _run_dir(directory, task, arm, seed, spec["grid"])
        final, log = run_path / "run_final.json", run_path / "run_log.jsonl"
        status = "MISSING"
        budget = locked_budget if spec["eval_budget"] == "from capacity" else spec["eval_budget"]
        details = {}
        if final.is_file():
            record = json.loads(final.read_text())
            details = {key: record.get(key) for key in ("evaluations_used", "total_rejected_draws", "cpu_timeouts")}
            used = record.get("evaluations_used")
            complete = (
                record.get("complete") is True
                and log.is_file()
                and (used == budget if isinstance(budget, int) else used == record.get("eval_budget"))
            )
            status = "COMPLETE" if complete else "INCOMPLETE"
        elif log.is_file():
            status = "RUNNING_OR_STOPPED"
        runs.append({"task": task, "arm": arm, "seed": seed, "eval_budget": budget, "state": status, **details})
    checks.append(("Every registered run is complete", all(r["state"] == "COMPLETE" for r in runs)))

    trainings = []
    for kind in ("reeval", "robustness"):
        path = directory / f"{kind}.jsonl"
        settled = {}
        if path.is_file():
            for row in read_jsonl(path):
                if row.get("completed") is True or str(row.get("reason") or "").startswith("invalid_champion:"):
                    settled.setdefault(row.get("stage"), set()).add((row.get("arm"), row.get("seed"), row.get("k")))
        for stage in exp_train:
            if stage["stage"].startswith(kind):
                count = len(settled.get(stage["stage"], ()))
                trainings.append(
                    {**stage, "settled": count, "state": "COMPLETE" if count == stage["trainings"] else "INCOMPLETE"}
                )
    checks.append(
        (
            "Every registered post-run training is settled",
            len(trainings) == len(exp_train) and all(r["state"] == "COMPLETE" for r in trainings),
        )
    )

    journal = directory / "journal.jsonl"
    failures = None
    if journal.is_file():
        failures = 0
        for row in read_jsonl(journal):
            result = row.get("result") or {}
            skipped = str(result.get("reason") or "").startswith("invalid_champion:")
            failures += bool(result.get("error") or result.get("traceback") or not (result.get("completed") or skipped))
    checks.append(("Journal records zero failed trainings", failures == 0))

    mirror = verify_against_mirror(directory, excluded, transferred=True)
    if mirror["present"]:
        checks.append(
            (
                "Every non-excluded file matches the shipped mirror",
                not any(mirror[key] for key in ("mismatched", "missing", "extra_local")),
            )
        )
    return {
        "status": "COMPLETE" if all(passed for _, passed in checks) else "PRESENT_INCOMPLETE",
        "checks": [{"check": label, "pass": passed} for label, passed in checks],
        "runs": runs,
        "trainings": trainings,
        "journal_failures": failures,
        "excluded": sorted(
            name
            if not any(part.startswith("campaign.local") for part in Path(name).parts)
            else "[private configuration]"
            for name in excluded
        ),
    }


def completeness(e1, pending, e5):
    """Rows of the completeness matrix (experiment, task, arm, seeds/expected/complete, status, source)."""
    rows = []
    for task in ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1"):
        for arm in ("direct", "nca", "rule_based"):
            seeds = e1.seeds(task, arm)
            complete = [s for s in seeds if len(e1.runs[(task, arm, s)]["frame"]) == 300]
            rows.append(
                {
                    "experiment": "E1",
                    "task": task,
                    "arm": arm,
                    "seeds": "0-9",
                    "expected": 10,
                    "complete": len(complete),
                    "status": "COMPLETE" if len(complete) == 10 else "INCOMPLETE",
                    "source": "orig s0-4 + a2 s5-9" if task != "ObstacleTraverser-v1" else "a2 s0-9",
                }
            )
    for task in ("Walker-v0", "UpStepper-v0"):
        seeds = e1.seeds(task, "rule_based_monotone", e1.mono)
        rows.append(
            {
                "experiment": "E1 monotone",
                "task": task,
                "arm": "rule_based_monotone",
                "seeds": "0-4",
                "expected": 5,
                "complete": sum(1 for s in seeds if len(e1.mono[(task, "rule_based_monotone", s)]["frame"]) == 300),
                "status": "COMPLETE",
                "source": "original campaign",
            }
        )
    for cid, inv in pending.items():
        by = {}
        for r in inv["runs"]:
            by.setdefault((r["task"], r["arm"]), []).append(r)
        exp = "E3" if cid == "a3-lab2" else "E2"
        for (task, arm), rs in sorted(by.items()):
            seeds = sorted(r["seed"] for r in rs)
            rows.append(
                {
                    "experiment": exp,
                    "task": task,
                    "arm": arm,
                    "seeds": f"{seeds[0]}-{seeds[-1]}" if seeds == list(range(seeds[0], seeds[-1] + 1)) else str(seeds),
                    "expected": len(rs),
                    "complete": sum(1 for r in rs if r["state"] == "COMPLETE"),
                    "status": inv["status"] if inv["present"] else "PENDING",
                    "source": cid,
                }
            )
        for t in inv.get("trainings", []):
            rows.append(
                {
                    "experiment": ("E3 post-run" if "Pusher" in t["task"] else "E2 post-run"),
                    "task": t["task"],
                    "arm": "all in stage",
                    "seeds": t["stage"],
                    "expected": t["trainings"],
                    "complete": t["settled"] if t["settled"] is not None else 0,
                    "status": (t["state"] if inv["present"] else "PENDING")
                    + (" (EXPLORATORY)" if t["exploratory"] else ""),
                    "source": cid,
                }
            )
    rows.append(
        {
            "experiment": "E3",
            "task": "Carrier-v0 / BeamToppler-v0",
            "arm": "all",
            "seeds": "-",
            "expected": 0,
            "complete": 0,
            "status": "NOT RUN (both failed the CEILING gate, Amendment 3.2 a)",
            "source": "-",
        }
    )
    rows.append(
        {
            "experiment": "E4",
            "task": "Walker-v0 7x7",
            "arm": "all",
            "seeds": "-",
            "expected": 0,
            "complete": 0,
            "status": "WITHDRAWN (Amendment 3.2 e)",
            "source": "-",
        }
    )
    if e5:
        for size, status in sorted(e5["decision_status"].items()):
            rows.append(
                {
                    "experiment": "E5",
                    "task": f"grid {size}x{size}",
                    "arm": "direct, direct_v, nca, rule_based",
                    "seeds": "seed 0",
                    "expected": 4,
                    "complete": sum(1 for r in e5["rows"] if r["grid"] == size),
                    "status": f"COMPLETE (calibration {status})",
                    "source": "results/a3/grid_study",
                }
            )
    return rows
