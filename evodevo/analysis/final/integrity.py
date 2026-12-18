"""Inventory and integrity checks for complete campaigns (no fitness for pending ones)."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath, PureWindowsPath

from .common import dir_stats, read_jsonl, sha256_file

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SKIP = {".DS_Store"}


def iso(ts):
    """Return a UNIX timestamp as an ISO 8601 string in the campaign time zone, or None."""
    return dt.datetime.fromtimestamp(float(ts), IST).isoformat(timespec="seconds") if ts is not None else None


def plan_hash(plan):
    """Return the SHA-256 of a plan's canonical JSON (sorted keys, compact separators)."""
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def all_files(directory, *, ignore_finder=True):
    """Return every file path below ``directory``, relative and sorted."""
    return sorted(
        (Path(root) / name).relative_to(directory).as_posix()
        for root, _dirs, files in os.walk(directory)
        for name in files
        if not (ignore_finder and name in SKIP)
    )


def transfer_exclusions(directory):
    """A3.3a uses one campaign-relative file path per nonblank line."""
    file = directory / "TRANSFER_EXCLUDES.txt"
    if not file.is_file():
        return set()
    paths = set()
    for line in file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = PurePosixPath(line)
        if (
            parts.is_absolute()
            or PureWindowsPath(line).drive
            or ".." in parts.parts
            or parts.as_posix() == "."
            or "\\" in line
        ):
            raise ValueError("TRANSFER_EXCLUDES.txt must contain campaign-relative file paths")
        paths.add(parts.as_posix())
    return paths


def hash_tree(directory, files, workers=6):
    """{relpath: sha256}; read-only, parallel I/O."""
    directory = Path(directory)

    def one(rel):
        return rel, sha256_file(directory / rel)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(pool.map(one, files))


def verify_against_mirror(directory, exclusions=(), *, transferred=False):
    """Compare every file with the campaign's own shipped mirror_checksums.json."""
    path = Path(directory) / "mirror_checksums.json"
    if not path.is_file():
        return {"present": False}
    record = json.loads(path.read_text())
    exempt = {path.name, "TRANSFER_EXCLUDES.txt", *exclusions}
    expected = {name: digest for name, digest in record["checksums"].items() if name not in exempt}
    paths = set(all_files(directory, ignore_finder=not transferred)) - exempt
    if any(not (directory / name).resolve().is_relative_to(directory.resolve()) for name in paths):
        raise ValueError("Mirror contains a reference outside its campaign")
    local = hash_tree(directory, sorted(paths & expected.keys()))
    matched = sum(1 for k, v in expected.items() if local.get(k) == v)
    mismatched = sorted(k for k, v in expected.items() if k in local and local[k] != v)
    missing = sorted(k for k in expected if k not in local)
    extra = sorted(paths - expected.keys())
    return {
        "present": True,
        "entries": len(expected),
        "matched": matched,
        "mismatched": mismatched,
        "missing": missing,
        "extra_local": extra,
        "mirror_written_at": iso(record.get("timestamp")),
        "manifest_sha256": sha256_file(path),
    }


def manifest_summary(directory):
    """Return a campaign manifest and a summary of its status, timing and plan hash."""
    manifest = json.loads((Path(directory) / "manifest.json").read_text())
    stages = []
    for key, status in manifest.get("phase_status", {}).items():
        stages.append(
            {
                "unit": key,
                "status": status.get("status"),
                "started": iso(status.get("started_at")),
                "ended": iso(status.get("ended_at")),
                "hours": (status["ended_at"] - status["started_at"]) / 3600
                if status.get("ended_at") and status.get("started_at")
                else None,
            }
        )
    recomputed = plan_hash(manifest["plan"])
    return manifest, {
        "campaign_id": manifest.get("campaign_id"),
        "status": manifest.get("status"),
        "started": iso(manifest.get("started_at")),
        "ended": iso(manifest.get("ended_at")),
        "git_commit": manifest.get("git_commit"),
        "config_hash": manifest.get("config_hash"),
        "config_hash_recomputed": recomputed,
        "config_hash_matches": recomputed == manifest.get("config_hash"),
        "stages": stages,
    }


def journal_summary(directory):
    """Summarize a campaign journal: row, completion and error counts, or ``present: False``."""
    path = Path(directory) / "journal.jsonl"
    if not path.is_file():
        return {"present": False}
    rows = completed = errors = 0
    keys = Counter()
    reasons = Counter()
    wall = []
    for rec in read_jsonl(path):
        rows += 1
        res = rec.get("result") or {}
        completed += bool(res.get("completed"))
        if res.get("error") or res.get("traceback"):
            errors += 1
            reasons[str(res.get("reason"))] += 1
        keys[(rec["run_key"], rec["eval_index"], rec["ppo_k"])] += 1
        if res.get("wall_clock_s") is not None:
            wall.append(float(res["wall_clock_s"]))
    return {
        "present": True,
        "rows": rows,
        "completed": completed,
        "errors": errors,
        "error_reasons": dict(reasons),
        "duplicate_keys": sum(1 for v in keys.values() if v > 1),
        "retried_keys": sum(1 for v in keys.values() if v > 1),
    }


def run_budget_audit(frame, eval_budget):
    """Exact budget consumption of one EA run from its run log."""
    n = len(frame)
    idx = frame["eval_index"].tolist()
    contiguous = idx == list(range(n))
    invalid = int((~frame["valid"]).sum())
    sentinel = int((frame["fitness"] == -10.0).sum())
    invalid_not_sentinel = int(((~frame["valid"]) & (frame["fitness"] != -10.0)).sum())
    valid_at_or_below_sentinel = int((frame["valid"] & (frame["fitness"] <= -10.0)).sum())
    valid_below = int((frame["valid"] & (frame["fitness"] < -10.0)).sum())
    cache_hits = int(frame["cache_hit"].fillna(False).astype(bool).sum()) if "cache_hit" in frame else 0
    partial = 0
    if "per_seed_completed" in frame:
        for flags in frame["per_seed_completed"]:
            if isinstance(flags, list) and flags and not all(flags):
                partial += 1
    infra = int(frame["infra_failure_count"].fillna(0).sum()) if "infra_failure_count" in frame else 0
    min_valid = float(frame.loc[frame["valid"], "fitness"].min()) if frame["valid"].any() else None
    return {
        "evaluations": n,
        "eval_budget": int(eval_budget),
        "complete": n == int(eval_budget) and contiguous,
        "contiguous_eval_index": contiguous,
        "last_evals_spent": int(frame["evals_spent"].iloc[-1]) if n else 0,
        "valid": n - invalid,
        "invalid": invalid,
        "sentinel_fitness_rows": sentinel,
        "invalid_not_at_sentinel": invalid_not_sentinel,
        "valid_at_or_below_sentinel": valid_at_or_below_sentinel,
        "valid_below_minus10": valid_below,
        "min_valid_fitness": min_valid,
        "cache_hits": cache_hits,
        "partial_k_completions": partial,
        "infra_failure_count_sum": infra,
        "generations": int(frame["generation"].max()) + 1 if n else 0,
    }


def checkpoint_audit(run_dir):
    """Summarize a run's last generation checkpoint and its counters."""
    ck = Path(run_dir) / "checkpoint"
    gens = sorted(ck.glob("gen_*.json"), key=lambda p: int(p.stem.split("_")[1])) if ck.is_dir() else []
    if not gens:
        return {"present": False}
    last = json.loads(gens[-1].read_text())
    counters = last.get("counters", {})
    return {
        "present": True,
        "last_generation": last.get("generation"),
        "done": last.get("done"),
        "evaluations_used": counters.get("evaluations_used"),
        "evals_valid_cumulative": counters.get("evals_valid_cumulative"),
        "evals_invalid_cumulative": counters.get("evals_invalid_cumulative"),
        "checkpoint_file": gens[-1],
    }


def config_diff(a, b, ignore=("seed", "output_dir")):
    """Return the keys whose values differ between two configs, ignoring ``ignore``."""
    keys = sorted(set(a) | set(b))
    return [k for k in keys if k not in ignore and a.get(k) != b.get(k)]


def size_and_count(directory):
    """Return ``(file_count, total_bytes)`` below ``directory``."""
    return dir_stats(directory)
