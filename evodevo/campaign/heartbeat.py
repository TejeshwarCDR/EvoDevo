"""F5 machine heartbeats for the cloud fleet check. Standard library only.

Every 30 minutes the watchdog posts one heartbeat to the machine's
``heartbeat_topic`` (``campaign.local.yaml``), a second ntfy topic that
nobody subscribes to: the fleet check (``.github/fleet/fleet_check.py``)
polls it. ``ctl`` posts one at once after every change of intent (stop-oa
ends the watchdog, so its heartbeat is the machine's last word before an
OA), and a running E3 screen posts its own.

The body is one JSON object (format ``evodevo-heartbeat-v1``)::

    machine_id, owner, campaign_id, intent, intent_since, state, state_since,
    status (manifest), workers_active, workers, units_done, units_total,
    units_skipped, progress_pct, trainings_done, trainings_planned,
    trainings_24h, temperature_c, temperature, frozen_reasons, last_event
    {ts, title, priority}, campaign_started_at, ts (epoch s), time
    (local, configured zone), source (watchdog | ctl | screen), legacy,
    and (F10, only where ``backup_dir`` is set) last_backup_ts, backup_status

``state`` is what the fleet check judges: the intent (RUNNING, FROZEN,
DRAINED_BY_OWNER, STOPPED_BY_OWNER, STOPPED_OA, CRASHED), FROZEN also when
the governor holds every worker frozen (``frozen_reasons`` says why), and
COMPLETE or DRAINED once the manifest says so. ``state_since`` is when that
state began. No fitness value is ever included.

:func:`frozen_time` reads ``control_history.jsonl`` (one row per change of
what the scheduler applies, written by ``runcontrol``) and gives the time
every worker was frozen, and the time a worker cap applied, per reason
(owner, heat, rest, schedule, battery, ram) in a window.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time

from . import intent as intent_mod
from . import localcfg, machine, ntfy
from . import progress as progress_mod

FORMAT = "evodevo-heartbeat-v1"
EVERY_S = 30 * 60
WINDOW_24H_S = 24 * 3600
TERMINAL = {"complete": "COMPLETE", "DRAINED": "DRAINED"}
STATES = (*intent_mod.INTENTS, "COMPLETE", "DRAINED")
MAX_TITLE = 160


def _when(epoch, zone) -> str | None:
    if epoch is None:
        return None
    return dt.datetime.fromtimestamp(float(epoch), zone).strftime("%Y-%m-%d %H:%M %Z")


# --- frozen time ---------------------------------------------------------------------------------

def history_rows(campaign_dir) -> list:
    rows = [row for row in progress_mod.iter_jsonl(os.path.join(str(campaign_dir), intent_mod.CONTROL_HISTORY_FILE))
            if isinstance(row.get("ts"), (int, float))]
    rows.sort(key=lambda row: row["ts"])
    return rows


def frozen_time(campaign_dir, now: float, window_s: float = WINDOW_24H_S, *, end=None, rows=None) -> dict:
    """Frozen and capped time per reason inside ``[now - window_s, now]``.

    Each row of ``control_history.jsonl`` holds until the next one. The last
    row holds until ``end`` (default ``now``): pass the scheduler's last
    heartbeat when the scheduler is not running, so a crash does not count
    as frozen afterwards. A "closed" row (the scheduler exited) holds nothing.

    -> {"frozen_s", "frozen_by": {reason: s}, "capped_by": {reason: s},
        "frozen_now": bool, "frozen_since": epoch | None, "frozen_reasons": [...]}"""
    rows = history_rows(campaign_dir) if rows is None else rows
    start = now - window_s
    end = now if end is None else min(float(end), now)
    frozen_s = 0.0
    frozen_by, capped_by = {}, {}
    frozen_since = None
    for index, row in enumerate(rows):
        until = rows[index + 1]["ts"] if index + 1 < len(rows) else end
        if row.get("frozen"):
            if frozen_since is None:
                frozen_since = row["ts"]
        else:
            frozen_since = None
        lo, hi = max(row["ts"], start), min(until, now)
        if row.get("mode") == "closed" or hi <= lo:
            continue
        span = hi - lo
        reasons = list(row.get("reasons") or ()) or (["owner"] if row.get("intent") == intent_mod.FROZEN else ["unknown"])
        if row.get("frozen"):
            frozen_s += span
            for reason in reasons:
                frozen_by[reason] = frozen_by.get(reason, 0.0) + span
        elif row.get("cap") is not None and row.get("mode") == "running":
            for reason in reasons:
                capped_by[reason] = capped_by.get(reason, 0.0) + span
    last = rows[-1] if rows else None
    frozen_now = bool(last and last.get("frozen") and last.get("mode") != "closed" and end >= now)
    return {"frozen_s": frozen_s, "frozen_by": frozen_by, "capped_by": capped_by, "frozen_now": frozen_now,
            "frozen_since": frozen_since if frozen_now else None,
            "frozen_reasons": list((last or {}).get("reasons") or ()) if frozen_now else []}


def hours(seconds) -> str:
    return "n/a" if seconds is None else f"{seconds / 3600:.1f}h"


def frozen_lines(info: dict) -> list:
    """Two summary lines: all-frozen time by reason, and worker-cap time by reason."""
    by = ", ".join(f"{reason} {hours(span)}" for reason, span in sorted(info["frozen_by"].items(),
                                                                         key=lambda item: -item[1]))
    caps = ", ".join(f"{reason} {hours(span)}" for reason, span in sorted(info["capped_by"].items(),
                                                                           key=lambda item: -item[1]))
    lines = [f"frozen (all workers) in the last 24 h: {hours(info['frozen_s'])}" + (f" - {by}" if by else "")]
    lines.append(f"worker cap in the last 24 h: {caps}" if caps else "worker cap in the last 24 h: none")
    return lines


# --- the payload -----------------------------------------------------------------------------------

def last_event(campaign_dir) -> dict | None:
    """The newest notification-shaped row of ``events.jsonl`` (not a delivery row)."""
    for row in reversed(ntfy.tail_jsonl(os.path.join(str(campaign_dir), "events.jsonl"), 64 * 1024)):
        if row.get("title") and isinstance(row.get("ts"), (int, float)):
            return {"ts": row["ts"], "title": str(row["title"])[:MAX_TITLE], "priority": row.get("priority")}
    return None


def _control_workers(campaign_dir):
    state = intent_mod.read_control_state(str(campaign_dir)) or {}
    busy = set(state.get("busy_pids") or ())
    suspended = set(state.get("suspended_pids") or ())
    return len(busy - suspended), state.get("workers")


def build(campaign_dir, config: dict, *, now: float | None = None, legacy: bool = False, heat=None,
          scheduler_alive=None, source: str = "watchdog", scheduler_heartbeat_ts=None) -> dict:
    """The heartbeat of the campaign in ``campaign_dir`` (read-only)."""
    now = time.time() if now is None else float(now)
    config = localcfg.normalize(config)
    try:
        zone = localcfg.zone(config)
    except localcfg.LocalConfigError:
        zone = dt.timezone.utc
    root = str(campaign_dir)
    snap = progress_mod.compute(root, now, include_journal=True)
    status = snap.get("status")
    record = None
    if not legacy:
        try:
            record = intent_mod.read(root)
        except (OSError, ValueError):
            record = None
    intent = (record or {}).get("intent")
    intent_since = (record or {}).get("set_at")
    if legacy:
        intent = intent_mod.RUNNING if status == "running" else None  # an a2 campaign has no intent file
        intent_since = snap.get("started_at")
    end = None if scheduler_alive is not False else scheduler_heartbeat_ts
    frozen = frozen_time(root, now, end=end) if not legacy else None
    state, state_since, reasons = intent, intent_since, []
    if status in TERMINAL:
        manifest = progress_mod.read_json(os.path.join(root, "manifest.json"), {}) or {}
        from .a3_units_runtime import later_cutoff_pending
        if not legacy and status == "DRAINED" and later_cutoff_pending(manifest, now):
            state, state_since = state or intent_mod.RUNNING, state_since or snap.get("started_at")
        else:
            state, state_since = TERMINAL[status], manifest.get("ended_at") or manifest.get("updated_at") or intent_since
    elif intent == intent_mod.FROZEN:
        reasons = ["owner"]
    elif intent in (intent_mod.RUNNING, None) and frozen and frozen["frozen_now"] and scheduler_alive is not False:
        state, state_since, reasons = intent_mod.FROZEN, frozen["frozen_since"], frozen["frozen_reasons"]
    if state is None and status:
        state = intent_mod.RUNNING if status == "running" else str(status).upper()
    if legacy or scheduler_alive is None:
        active, workers = snap.get("workers_busy"), snap.get("workers") or None
    elif scheduler_alive:
        active, workers = _control_workers(root)
        if workers is None:
            active, workers = snap.get("workers_busy"), snap.get("workers") or None
    else:
        active, workers = 0, snap.get("workers") or None
    units = snap.get("units") or []
    heat = machine.read_heat() if heat is None else heat
    payload = {
        "format": FORMAT,
        "machine_id": config["machine_id"],
        "owner": config.get("owner"),
        "campaign_id": snap.get("campaign_id"),
        "intent": intent,
        "intent_since": intent_since,
        "state": state,
        "state_since": state_since,
        "status": status,
        "workers_active": active,
        "workers": workers,
        "units_done": len([u for u in units if u.get("status") == "complete"]),
        "units_skipped": len([u for u in units if u.get("status") == "skipped"]),
        "units_total": len(units),
        "progress_pct": round(float(snap.get("progress_pct") or 0.0), 1),
        "trainings_done": snap.get("trainings_done"),
        "trainings_planned": snap.get("trainings_planned"),
        "trainings_24h": snap.get("trainings_finished_24h"),
        "temperature_c": heat.get("temperature_c") if heat.get("available") else None,
        "temperature": machine.heat_text(heat),
        "frozen_reasons": reasons,
        "last_event": last_event(root),
        "campaign_started_at": snap.get("started_at"),
        "ts": now,
        "time": _when(now, zone),
        "source": source,
        "legacy": bool(legacy),
    }
    from . import backup as backup_mod
    backup = backup_mod.status(config)
    if backup is not None:  # F10: only where backup_dir is set (the Windows laptops); the lab's beat is unchanged
        payload["last_backup_ts"] = backup["last_ok_ts"]
        payload["backup_status"] = backup["last_status"]
    return payload


def message(payload: dict) -> tuple[str, str]:
    """(title, body): the body is the compact JSON the fleet check parses."""
    title = f"[{payload.get('machine_id')}] heartbeat {payload.get('campaign_id') or '-'}: {payload.get('state')}"
    return title, json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def post(config: dict, payload: dict, *, publish=None, directory=None, prefix="", attempts=None) -> bool:
    """Send one heartbeat; False when no ``heartbeat_topic`` is configured. Raises NtfyError on failure.

    OPS: it goes through ``ntfy.Courier`` like every other message (retries, a delivery record in
    ``<directory>/alerts.jsonl``), but is never queued: the next heartbeat replaces it."""
    target = localcfg.heartbeat_target(config)
    if target is None:
        return False
    title, body = message(payload)
    courier = ntfy.Courier(lambda: target, directory, source=payload.get("source") or "", publish=publish, prefix=prefix)
    delivery = courier.send(title, body, "min", ["heartbeat"], kind="heartbeat", queue=False, attempts=attempts)
    if not delivery.ok:
        raise ntfy.NtfyError(delivery.error or f"not sent ({delivery.cause})", http_status=delivery.http_status,
                             cause=delivery.cause)
    return True


def post_quietly(config: dict, payload_fn, *, publish=None, out=None, directory=None, attempts=None) -> str:
    """Build and post, never raising: -> "sent" | "not configured" | "failed: ..." (ctl, screens)."""
    try:
        if localcfg.heartbeat_target(config) is None:
            return "not configured"
        post(config, payload_fn(), publish=publish, directory=directory, attempts=attempts)
        return "sent"
    except Exception as exc:  # noqa: BLE001 -- a heartbeat never fails the caller
        text = f"failed: {type(exc).__name__}: {exc}"
        if out is not None:
            out(f"(heartbeat NOT sent: {exc})")
        return text
