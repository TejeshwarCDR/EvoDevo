"""F8b: every Amendment 3.1 run counts once (``amend3 check-runs``). Read-only.

A work unit may run on one machine only (AMENDMENT_3_1 change 7). A unit can
still end up with two final records: a move whose old machine kept running it,
or the same config launched under a second campaign ID. This check scans
``run_final.json`` files and refuses, before any analysis, when

- two final records of one unit are not ``released`` (a released run moved and
  continues elsewhere, so it is not a result of its own);
- a record is not from a registered PRODUCTION plan (REHEARSAL or SURROGATE runs
  share unit IDs with production);
- a v2 record lacks its unit ID or campaign ID (written before F8b).

Results stay read-only (R7): nothing is moved or edited.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

RUN_FINAL = "run_final.json"
NOT_A_RESULT = ("released",)


def scan(roots) -> list:
    """Every v2 run_final.json under ``roots`` (those that carry a unit ID or were written by a v2 plan)."""
    rows, seen = [], set()
    for root in roots:
        for path in sorted(Path(root).rglob(RUN_FINAL)):
            path = path.resolve()
            if path in seen:
                continue
            seen.add(path)
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                rows.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
                continue
            if isinstance(record, dict) and ("unit_id" in record or "machine" in record):
                rows.append({**record, "path": str(path)})
    return rows


def problems(rows) -> list:
    found = []
    by_unit = defaultdict(list)
    starts = defaultdict(set)
    for row in rows:
        if "error" in row:
            found.append(f"{row['path']}: unreadable ({row['error']})")
            continue
        if not row.get("unit_id") or not row.get("campaign_id"):
            found.append(f"{row['path']}: no unit_id/campaign_id (written before F8b; re-check by hand)")
            continue
        if row.get("label") != "PRODUCTION" or row.get("plan_kind") != "registered":
            found.append(f"{row['path']}: {row['unit_id']} has label {row.get('label')!r} "
                         f"and kind {row.get('plan_kind')!r}; a registered PRODUCTION run is required")
            continue
        if row.get("campaign_started_at") is not None:
            starts[(row.get("machine"), row["campaign_id"])].add(row["campaign_started_at"])
        if row.get("cpu_timeouts"):
            found.append(f"{row['path']}: {row['unit_id']} has {row['cpu_timeouts']} scored CPU timeout(s)")
        if row.get("status") in NOT_A_RESULT:
            continue
        by_unit[row["unit_id"]].append(row)
    for unit_id, entries in sorted(by_unit.items()):
        if len(entries) > 1:
            where = "; ".join(f"{e.get('campaign_id')} on {e.get('machine')} ({e.get('status')}, {e['path']})"
                              for e in entries)
            found.append(f"{unit_id} has {len(entries)} final records that are not released: {where}")
    for (machine, campaign), epochs in sorted(starts.items(), key=lambda item: str(item[0])):
        if len(epochs) > 1:
            found.append(f"{campaign} on {machine} has multiple campaign starts: {sorted(epochs)}")
    return found
