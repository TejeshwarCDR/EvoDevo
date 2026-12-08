"""F6: moving work between machines (AMENDMENT_3_1 change 7).

- ``export-run`` / ``import-run``: a run in progress moves at a generation
  boundary. The archive holds the run directory as of its last checkpoint
  (checkpoints, which carry the RNG state; the run and generation logs cut to
  what the checkpoint covers; policies and training logs), the journal rows of
  its completed evaluations, and a sha256 manifest. The import refuses an
  archive whose files, unit, run key or run configuration differ from the
  target plan, and a target that already has progress for the run.
- ``export-decisions`` / ``import-decisions``: a machine's screen and bench
  decision files travel to the Mac, which verifies them and commits them under
  ``docs/campaign_prep/a3/machines/<machine>/``.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import time
import zipfile
from pathlib import Path

from .a3_io import ROOT, posix
from . import a3_units

RUN_FORMAT = "evodevo-a3-run-transfer-v1"
DECISIONS_FORMAT = "evodevo-a3-decisions-transfer-v1"
OUTBOX = ROOT / "results/a3/outbox"
ZIP_TIME = (1980, 1, 1, 0, 0, 0)


class TransferError(ValueError):
    """An archive that does not verify, or a move that would change what a unit is."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_config_sha(config: dict) -> str:
    return _sha(json.dumps(config, sort_keys=True, separators=(",", ":")).encode())


def _zip(path: Path, members: dict) -> Path:
    """Deterministic zip: sorted names, fixed timestamps."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, members[name])
    os.replace(temporary, path)
    return path


def _read_zip(path) -> dict:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if any(name.startswith("/") or ".." in Path(name).parts for name in names):
            raise TransferError(f"{path}: unsafe member names")
        return {name: archive.read(name) for name in names}


def _verified(members: dict, fmt: str, path) -> dict:
    if "manifest.json" not in members:
        raise TransferError(f"{path}: no manifest.json")
    manifest = json.loads(members["manifest.json"])
    if manifest.get("format") != fmt:
        raise TransferError(f"{path}: not a {fmt} archive")
    files = manifest["files"]
    extra = set(members) - set(files) - {"manifest.json"}
    if extra or set(files) - set(members):
        raise TransferError(f"{path}: archive members differ from its manifest")
    for name, digest in files.items():
        if _sha(members[name]) != digest:
            raise TransferError(f"{path}: {name} does not match its sha256 in the manifest")
    return manifest


# --- runs -------------------------------------------------------------------------------------------

def run_of_unit(plan, unit_id):
    """(phase, RunPlan) of a run unit in a resolved plan."""
    design = ((plan.amendment3 or {}).get("design") or {})
    entry = (design.get("units") or {}).get(unit_id)
    if entry is None or entry.get("kind") != "run":
        raise TransferError(f"{unit_id} is not a run unit of this plan")
    phase = next((p for p in plan.phases if p.key == entry["key"]), None)
    if phase is None:
        raise TransferError(f"{unit_id}: its phase {entry['key']} is not resolved in this plan (screen not applied?)")
    run = next((r for r in phase.runs if r.arm == entry["arm"] and r.seed == entry["seed"]), None)
    if run is None:
        raise TransferError(f"{unit_id}: no run in phase {phase.key}")
    return phase, run


def _plan_from_manifest(campaign_dir):
    from evodevo.campaign.plan import CampaignPlan
    manifest = json.loads((Path(campaign_dir) / "manifest.json").read_text(encoding="utf-8"))
    return CampaignPlan.from_dict(manifest["plan"]), manifest


def export_run(campaign_dir, unit_id, out_dir=OUTBOX, *, plan=None, machine=None, now=None) -> Path:
    """Archive a released run at its last checkpoint (results/a3/outbox/run_<unit>_<generation>.zip)."""
    from evodevo.campaign import a3_units_runtime as runtime
    from evodevo.campaign.checkpoint import latest_checkpoint
    campaign_dir = Path(campaign_dir)
    manifest = {}
    if plan is None:
        plan, manifest = _plan_from_manifest(campaign_dir)
    receipt = runtime.receipts(campaign_dir).get(unit_id)
    if receipt is None:
        raise TransferError(f"{unit_id}: not released in {campaign_dir} (run amend3 release first)")
    _phase, run_plan = run_of_unit(plan, unit_id)
    run_dir = campaign_dir / "runs" / run_plan.run_key
    state = latest_checkpoint(str(run_dir / "checkpoint"))
    if state is None:
        raise TransferError(f"{unit_id}: no checkpoint in {run_dir}; nothing to move (the target starts it fresh)")
    used = int(state["counters"]["evaluations_used"])
    if receipt.get("evaluations_used") not in (None, used):
        raise TransferError(f"{unit_id}: the run advanced after its release receipt; release again")
    members = {}
    limits = {"run_log.jsonl": used, "generation_log.jsonl": len(state.get("generation_records", []))}
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file() or path.name.endswith(".tmp") or path.name in {"run_final.json", "moved.json"}:
            continue
        name = "run/" + posix(path.relative_to(run_dir))
        data = path.read_bytes()
        if path.relative_to(run_dir).as_posix() in limits:
            lines = data.decode("utf-8").splitlines(keepends=True)
            data = "".join(lines[:limits[path.name]]).encode("utf-8")
        members[name] = data
    journal_rows = []
    journal = campaign_dir / "journal.jsonl"
    if journal.is_file():
        for line in journal.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("run_key") == run_plan.run_key and int(row.get("eval_index", -1)) < used:
                journal_rows.append(line + "\n")
    members["journal.jsonl"] = "".join(journal_rows).encode("utf-8")
    rng = json.dumps(state["rng_state"], sort_keys=True).encode("utf-8")
    members["rng_state.json"] = rng
    moved = []
    previous_moves = run_dir / "moved.json"
    if previous_moves.is_file():
        moved = json.loads(previous_moves.read_text(encoding="utf-8")).get("segments", [])
    design = (plan.amendment3 or {}).get("design") or {}
    import platform
    source = {"machine": machine or design.get("machine"), "campaign_id": manifest.get("campaign_id", campaign_dir.name),
              "campaign_started_at": manifest.get("started_at"),
              "os": platform.system(), "generation": int(state["generation"]), "evaluations_used": used}
    record = {"format": RUN_FORMAT, "unit_id": unit_id, "run_key": run_plan.run_key, "arm": run_plan.arm,
              "task": run_plan.task, "seed": run_plan.seed, "config_sha256": canonical_config_sha(run_plan.config),
              "generation": int(state["generation"]), "evaluations_used": used, "done": bool(state.get("done")),
              "rng_state_sha256": _sha(rng), "source": source, "segments": moved + [source],
              "exported_at": now or time.time(),
              "files": {name: _sha(data) for name, data in members.items()}}
    members["manifest.json"] = json.dumps(record, indent=2, sort_keys=True).encode("utf-8")
    name = f"run_{unit_id}_g{int(state['generation'])}.zip"
    return _zip(Path(out_dir) / name, members)


def import_run(archive, campaign_dir, plan, *, machine=None) -> dict:
    """Place an exported run into ``campaign_dir`` so its campaign resumes it at the checkpoint."""
    from evodevo.campaign.checkpoint import latest_checkpoint
    members = _read_zip(archive)
    record = _verified(members, RUN_FORMAT, archive)
    _phase, run_plan = run_of_unit(plan, record["unit_id"])
    if run_plan.run_key != record["run_key"]:
        raise TransferError(f"{record['unit_id']}: run key {record['run_key']} differs from the target plan's "
                            f"{run_plan.run_key}")
    if canonical_config_sha(run_plan.config) != record["config_sha256"]:
        raise TransferError(f"{record['unit_id']}: the target plan's run configuration differs from the exported "
                            "run's; a move never changes what a unit is (AMENDMENT_3_1 change 7)")
    rng = members["rng_state.json"]
    if _sha(rng) != record["rng_state_sha256"]:
        raise TransferError("RNG state does not match its recorded hash")
    campaign_dir = Path(campaign_dir)
    run_dir = campaign_dir / "runs" / run_plan.run_key
    if latest_checkpoint(str(run_dir / "checkpoint")) is not None or (run_dir / "run_log.jsonl").is_file():
        raise TransferError(f"{run_dir} already has progress for {record['unit_id']}; refusing to overwrite it")
    for name, data in members.items():
        if not name.startswith("run/"):
            continue
        target = run_dir / name[len("run/"):]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    state = latest_checkpoint(str(run_dir / "checkpoint"))
    if state is None or json.dumps(state["rng_state"], sort_keys=True).encode("utf-8") != rng:
        raise TransferError("the imported checkpoint does not carry the exported RNG state")
    journal = campaign_dir / "journal.jsonl"
    rows = members.get("journal.jsonl", b"")
    if rows:
        with open(journal, "ab") as handle:
            handle.write(rows)
            handle.flush()
            os.fsync(handle.fileno())
    design = (plan.amendment3 or {}).get("design") or {}
    import platform
    target_manifest = campaign_dir / "manifest.json"
    target_start = (json.loads(target_manifest.read_text(encoding="utf-8")).get("started_at")
                    if target_manifest.is_file() else None)
    segments = record["segments"] + [{"machine": machine or design.get("machine"), "os": platform.system(),
                                      "campaign_id": design.get("campaign_id") or campaign_dir.name,
                                      "campaign_started_at": target_start, "imported_at": time.time(),
                                      "generation": record["generation"]}]
    (run_dir / "moved.json").write_text(json.dumps({"unit_id": record["unit_id"], "segments": segments},
                                                   indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"unit_id": record["unit_id"], "run_key": run_plan.run_key, "generation": record["generation"],
            "evaluations_used": record["evaluations_used"], "run_dir": str(run_dir)}


# --- decisions --------------------------------------------------------------------------------------

def _in_rehearsal_area(path: Path) -> bool:
    return "rehearsal" in {part.lower() for part in path.parts} or any(
        part.lower().startswith("rehearsal-") for part in path.parts)


def find_decisions(search_root=ROOT / "results", *, machine=None, rehearsal=False, skipped=None) -> dict:
    """{archive name: path} of this machine's screen decisions and bench records.

    F8b (S7): only PRODUCTION decisions outside any rehearsal area (``results/a3/rehearsal``, a
    ``rehearsal-...`` campaign), or with ``rehearsal`` only REHEARSAL ones. Everything passed over is
    appended to ``skipped`` with the reason."""
    out = {}
    root = Path(search_root)
    wanted = "REHEARSAL" if rehearsal else "PRODUCTION"
    skipped = [] if skipped is None else skipped
    for path in sorted(root.glob("**/screens/S-*/A3_SCREEN_DECISIONS.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        label = record.get("label")
        relative = path.relative_to(root)
        campaign_dir = path.parents[2]
        campaign_id = record.get("campaign_id")
        manifest_path = campaign_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        if label != wanted:
            reason = f"label {label!r}"
        elif not rehearsal and _in_rehearsal_area(path.resolve()):
            reason = "in a rehearsal area"
        elif machine and (record.get("machine") or {}).get("name") not in (machine, None):
            reason = "from another machine"
        elif not rehearsal and manifest and (
                manifest.get("mode") not in (None, "real")
                or (campaign_id and campaign_id != manifest.get("campaign_id"))
                or not (manifest.get("plan") or {}).get("amendment3")):
            reason = "campaign manifest does not identify a production A3 run"
        else:
            reason = None
        if reason:
            skipped.append(f"{posix(relative)}: {reason}")
            continue
        name = f"screens/{record.get('screen_id', path.parent.name)}.json"
        if name in out and out[name].read_bytes() != path.read_bytes():
            raise TransferError(f"two different decision files for {name}: {out[name]} and {path}")
        out[name] = path
    for path in sorted((root / "a3/bench").glob("*.json")) if (root / "a3/bench").is_dir() else []:
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("format") == "evodevo-a3-bench-v1":
            if record.get("label") != wanted or (machine and
                    (record.get("machine") or {}).get("name") not in (machine, None)):
                skipped.append(f"{posix(path.relative_to(root))}: bench label {record.get('label')!r}")
                continue
            out[f"bench/{path.name}"] = path
    return out


def local_machine(local_config=None):
    from evodevo.campaign import localcfg
    try:
        return localcfg.read_raw(local_config).get("machine_id")
    except Exception:  # noqa: BLE001 -- an unreadable file names no machine
        return None


def export_decisions(machine=None, out_dir=OUTBOX, search_root=ROOT / "results", now=None, *,
                     rehearsal=False) -> Path:
    machine = machine or local_machine()
    if machine not in a3_units.MACHINES:
        raise TransferError(f"machine {machine!r} unknown; set machine_id in campaign.local.yaml or pass --machine")
    skipped = []
    found = find_decisions(search_root, machine=machine, rehearsal=rehearsal, skipped=skipped)
    if not found:
        raise TransferError(f"no {'REHEARSAL' if rehearsal else 'PRODUCTION'} screen or bench decision files "
                            f"under {search_root}" + (f" ({len(skipped)} other file(s) skipped)" if skipped else ""))
    members = {name: path.read_bytes() for name, path in found.items()}
    campaign_starts = {}
    for name, path in found.items():
        if name.startswith("screens/"):
            screen = json.loads(members[name])
            campaign_id = screen.get("campaign_id")
            started_at = screen.get("campaign_started_at")
            manifest = path.parents[2] / "manifest.json"
            if started_at is None and manifest.is_file():
                started_at = json.loads(manifest.read_text(encoding="utf-8")).get("started_at")
            if campaign_id and started_at is not None:
                if campaign_starts.setdefault(campaign_id, started_at) != started_at:
                    raise TransferError(f"{campaign_id}: decisions came from multiple starts")
    record = {"format": DECISIONS_FORMAT, "machine": machine, "exported_at": now or time.time(),
              "sources": {name: posix(path.resolve().relative_to(ROOT)) if path.resolve().is_relative_to(ROOT) else posix(path)
                          for name, path in found.items()},
              "files": {name: _sha(data) for name, data in members.items()},
              "label": "REHEARSAL" if rehearsal else "PRODUCTION", "skipped": skipped,
              "campaign_starts": campaign_starts}
    members["manifest.json"] = json.dumps(record, indent=2, sort_keys=True).encode("utf-8")
    digest = _sha(b"".join(members[n] for n in sorted(record["files"])))[:12]
    return _zip(Path(out_dir) / f"decisions_{machine}_{digest}.zip", members)


def _close(value, recorded) -> bool:
    """``value`` rounds to ``recorded`` at the precision the screen report printed."""
    from decimal import Decimal
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    exact = Decimal(repr(recorded))
    half = Decimal(1).scaleb(exact.as_tuple().exponent) / 2
    return abs(Decimal(repr(float(value))) - exact) <= half


def recorded_screen_problems(screen_id: str, value: dict, data: bytes) -> list:
    """Amendment 3.2 (a): how an imported decision file differs from the registration's recorded values."""
    recorded = a3_units.recorded_screen(screen_id)
    if recorded is None:
        return []
    problems = []
    digest, wanted = _sha(data), recorded["decision_sha256"]
    if not (digest.startswith(wanted["prefix"]) and digest.endswith(wanted["suffix"])):
        problems.append(f"sha256 {digest}, recorded {wanted['prefix']}...{wanted['suffix']}")
    if (value.get("selected") or {}) != recorded["selected"]:
        problems.append(f"selected {value.get('selected')}, recorded {recorded['selected']}")
    tasks = value.get("tasks") or {}
    if set(tasks) != set(recorded["tasks"]):
        problems.append(f"screened tasks {sorted(tasks)}, recorded {sorted(recorded['tasks'])}")
    for task, fields in recorded["tasks"].items():
        for field, expected in fields.items():
            found = (tasks.get(task) or {}).get(field)
            same = _close(found, expected) if isinstance(expected, float) else found == expected
            if not same:
                problems.append(f"{task} {field} {found!r}, recorded {expected!r}")
    return problems


def import_decisions(archive, docs_root=a3_units.DOCS / "machines", *, allow_test=False, commit=True,
                     repo=ROOT, rehearsal=False) -> list:
    """Verify an exported decisions archive and place (and commit) its files.

    A decision file already present with different content is refused:
    screen decisions are fixed for every machine (AMENDMENT_3_1 change 8)."""
    members = _read_zip(archive)
    record = _verified(members, DECISIONS_FORMAT, archive)
    machine = record["machine"]
    if machine not in a3_units.EXECUTORS:
        raise TransferError(f"{archive}: decisions from {machine!r}, which is not an executor")
    target_dir = Path(docs_root) / machine
    starts = record.get("campaign_starts", {})
    for prior in target_dir.glob("import_decisions_*.json"):
        previous = json.loads(prior.read_text(encoding="utf-8")).get("campaign_starts", {})
        for campaign_id in starts.keys() & previous.keys():
            if starts[campaign_id] != previous[campaign_id]:
                raise TransferError(f"{campaign_id}: started_at differs from the earlier import {prior.name}")
    planned = []
    for name in sorted(record["files"]):
        data = members[name]
        value = json.loads(data)
        if name.startswith("screens/"):
            if value.get("format") != "evodevo-a3-screen-decisions-v1" or value.get("status") != "FINAL":
                raise TransferError(f"{name}: not FINAL screen decisions")
            if value.get("machine", {}).get("name") not in (machine, None):
                raise TransferError(f"{name}: decisions from {value['machine'].get('name')}, archive says {machine}")
            if not rehearsal and (found := recorded_screen_problems(Path(name).stem, value, data)):
                raise TransferError(f"STOP: {name} differs from the values recorded in Amendment 3.2 (a); nothing "
                                    "was imported:\n  - " + "\n  - ".join(found))
        elif name.startswith("bench/"):
            if value.get("format") != "evodevo-a3-bench-v1":
                raise TransferError(f"{name}: not an A3 benchmark record")
        else:
            raise TransferError(f"{name}: unexpected member")
        if rehearsal:
            # F7: a rehearsal directory takes REHEARSAL decisions only, and nothing else ever does.
            if value.get("label") != "REHEARSAL":
                raise TransferError(f"{name}: labelled {value.get('label')!r}; a rehearsal import takes only REHEARSAL")
        elif value.get("label") == "REHEARSAL":
            raise TransferError(f"{name}: REHEARSAL decisions never go into the registered machines directory")
        elif value.get("label") != "PRODUCTION" and not allow_test:
            raise TransferError(f"{name}: labelled {value.get('label')!r}, not PRODUCTION")
        target = target_dir / (Path(name).name if name.startswith("screens/") else name)
        if target.is_file():
            if target.read_bytes() != data:
                raise TransferError(f"{target} exists with different content; decisions are fixed once imported")
            continue
        planned.append((target, data))
    for target, data in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    written = [target for target, _ in planned]
    if written or (starts and not (target_dir / f"import_{Path(archive).stem}.json").is_file()):
        manifest_path = target_dir / f"import_{Path(archive).stem}.json"
        manifest_path.write_bytes(members["manifest.json"])
        written.append(manifest_path)
    if commit and written:
        paths = [str(Path(p).resolve().relative_to(Path(repo).resolve())) for p in written]
        subprocess.run(["git", "add", "--", *paths], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-m", f"a3(decisions): import {machine} screen/bench decisions", "--", *paths],
                       cwd=repo, check=True, capture_output=True, text=True)
    return written
