"""The owner's intent for an Amendment 3 campaign (F3). Standard library only.

``<campaign dir>/intent.json`` says what should be happening to the campaign:

    RUNNING            training (possibly with a lower worker cap: ``worker_cap``)
    FROZEN             every worker suspended, nothing dispatched; ``until`` (optional) ends it
    DRAINED_BY_OWNER   ``ctl drain``: no new training, running ones finish, then exit
    STOPPED_BY_OWNER   ``ctl stop`` (or a stop signal): exit now, in-flight trainings rerun on resume
    STOPPED_OA         ``ctl stop-oa``: stopped, and every EvoDevo process ended, for an online assessment
    CRASHED            the scheduler died without being asked to stop

``ctl`` writes it, the scheduler applies it (and writes RUNNING when it starts,
CRASHED when it fails, STOPPED_BY_OWNER on a stop signal), the watchdog marks
CRASHED when the scheduler vanishes while the intent is RUNNING, and the
auto-resume task reads it. Every write is a compare-and-set under a lock with
an increasing ``revision``, and appends one row to ``control.jsonl``: who
(user@host and the tool), when, why, the command, and the old and new state.

What the scheduler actually applied is in ``control_state.json`` (written only
by the scheduler). Neither file is a result; both are operational, like
heartbeat.json, and leave nothing in any training's inputs.

These operations change only when a training runs, never its result
(AMENDMENT_3_1 §6).
"""
from __future__ import annotations

import getpass
import json
import os
import socket
import time

from evodevo.platform import files as platform_files

RUNNING = "RUNNING"
FROZEN = "FROZEN"
DRAINED_BY_OWNER = "DRAINED_BY_OWNER"
STOPPED_BY_OWNER = "STOPPED_BY_OWNER"
STOPPED_OA = "STOPPED_OA"
CRASHED = "CRASHED"
INTENTS = (RUNNING, FROZEN, DRAINED_BY_OWNER, STOPPED_BY_OWNER, STOPPED_OA, CRASHED)
OWNER_HALTS = (DRAINED_BY_OWNER, STOPPED_BY_OWNER, STOPPED_OA)
STOPS = (STOPPED_BY_OWNER, STOPPED_OA)

INTENT_FILE = "intent.json"
LOCK_FILE = "intent.lock"
CONTROL_STATE_FILE = "control_state.json"
CONTROL_LOG = "control.jsonl"
LAUNCH_CONTEXT_FILE = "launch_context.json"
# F5: one row each time what the scheduler applies changes (mode, freeze, cap, reasons);
# the watchdog's daily summary and the heartbeat read frozen time from it.
CONTROL_HISTORY_FILE = "control_history.jsonl"
# Operational files of F3, excluded from the mirror like I5's live files.
LIVE_FILES = (INTENT_FILE, LOCK_FILE, CONTROL_STATE_FILE)

PLAIN = {
    RUNNING: "running",
    FROZEN: "frozen",
    DRAINED_BY_OWNER: "drained by the owner",
    STOPPED_BY_OWNER: "stopped by the owner",
    STOPPED_OA: "stopped for an online assessment",
    CRASHED: "crashed",
}


def who(via: str) -> str:
    """``user@host (via)``: who made a change, for the control log."""
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 -- no login name (service accounts)
        user = os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"
    return f"{user}@{socket.gethostname()} ({via})"


def path(campaign_dir) -> str:
    return os.path.join(os.fspath(campaign_dir), INTENT_FILE)


def read(campaign_dir) -> dict | None:
    """The current intent record, or None when the campaign has none yet."""
    data = platform_files.read_json(path(campaign_dir), None)
    return data if isinstance(data, dict) and data.get("intent") in INTENTS else None


def read_checked(campaign_dir) -> tuple:
    """F8b (S10): (record or None, readable). ``readable`` is False when ``intent.json`` exists but could
    not be read or parsed now (on Windows a reader can hold it for a moment); None then means "unknown",
    not "no intent", and a caller must keep what it last applied."""
    file = path(campaign_dir)
    try:
        data = json.loads(platform_files.read_text(file))
    except FileNotFoundError:
        return None, True
    except (OSError, ValueError):
        return None, False
    if isinstance(data, dict) and data.get("intent") in INTENTS:
        return data, True
    return None, False


def read_control_state(campaign_dir) -> dict | None:
    data = platform_files.read_json(os.path.join(os.fspath(campaign_dir), CONTROL_STATE_FILE), None)
    return data if isinstance(data, dict) else None


def frozen_expired(record: dict | None, now: float) -> bool:
    return bool(record and record.get("intent") == FROZEN and record.get("until") is not None
                and now >= float(record["until"]))


def _append_log(campaign_dir, row: dict) -> None:
    line = json.dumps(row, sort_keys=True, default=str) + "\n"
    with open(os.path.join(os.fspath(campaign_dir), CONTROL_LOG), "a", encoding="utf-8") as handle:
        handle.write(line)


def read_log(campaign_dir, last: int | None = None) -> list:
    rows = []
    try:
        with open(os.path.join(os.fspath(campaign_dir), CONTROL_LOG), encoding="utf-8") as handle:
            for line in handle:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue  # a torn last line
    except OSError:
        return []
    return rows[-last:] if last else rows


def update(campaign_dir, *, intent: str | None = None, until="keep", worker_cap="keep", by: str,
           command: str, reason: str | None = None, expect_revision: int | None = None,
           only_from: tuple | None = None, now: float | None = None, extra: dict | None = None):
    """Compare-and-set the intent. Returns ``(before, after, changed)``.

    ``intent`` None keeps the current one. ``until`` / ``worker_cap`` "keep"
    keep theirs. ``expect_revision`` (watchdog, scheduler) and ``only_from``
    make the write conditional; when the condition fails nothing is written
    and ``changed`` is False. An unconditional write that changes nothing is
    still logged (``changed: false``) and returns the record unchanged."""
    now = time.time() if now is None else now
    directory = os.fspath(campaign_dir)
    os.makedirs(directory, exist_ok=True)
    lock_path = os.path.join(directory, LOCK_FILE)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        with platform_files.locked(fd, sidecar=lock_path):
            before, readable = read_checked(directory)
            if not readable:
                if expect_revision is not None or only_from is not None:
                    return None, None, False
                raise OSError(f"cannot update unreadable {path(directory)}")
            current = dict(before or {"intent": None, "revision": 0, "until": None, "worker_cap": None})
            conditional = expect_revision is not None or only_from is not None
            if expect_revision is not None and int(current.get("revision", 0)) != int(expect_revision):
                return before, before, False
            if only_from is not None and current.get("intent") not in only_from:
                return before, before, False
            proposed = dict(current)
            if intent is not None:
                if intent not in INTENTS:
                    raise ValueError(f"unknown intent {intent!r}")
                proposed["intent"] = intent
                if intent != FROZEN:
                    proposed["until"] = None
            if until != "keep":
                proposed["until"] = until
            if worker_cap != "keep":
                proposed["worker_cap"] = worker_cap
            keys = ("intent", "until", "worker_cap")
            changed = any(proposed.get(key) != current.get(key) for key in keys)
            row = {"ts": now, "by": by, "command": command, "reason": reason, "changed": changed,
                   "from": current.get("intent"), "to": proposed.get("intent"), "until": proposed.get("until"),
                   "worker_cap": proposed.get("worker_cap"), **(extra or {})}
            if not changed:
                row["revision"] = int(current.get("revision", 0))
                if not conditional:
                    _append_log(directory, row)
                return before, before, False
            after = {**proposed, "revision": int(current.get("revision", 0)) + 1, "set_by": by, "set_at": now,
                     "command": command, "reason": reason, "previous": current.get("intent")}
            platform_files.atomic_write_text(path(directory), json.dumps(after, indent=2, sort_keys=True) + "\n",
                                             fsync=True)
            row["revision"] = after["revision"]
            _append_log(directory, row)
            return before, after, True
    finally:
        os.close(fd)


def describe(record: dict | None, zone=None) -> str:
    """The intent in plain words, e.g. "FROZEN until 2026-11-25 14:30 IST (worker cap 4)"."""
    if not record:
        return "no intent recorded (campaign predates F3 run control, or never launched)"
    text = record["intent"]
    if record.get("intent") == FROZEN:
        text += f" until {when(record['until'], zone)}" if record.get("until") is not None else " (no end set)"
    if record.get("worker_cap") is not None:
        text += f" (worker cap {record['worker_cap']})"
    return text


def when(epoch, zone=None) -> str:
    import datetime as dt
    if epoch is None:
        return "n/a"
    moment = dt.datetime.fromtimestamp(float(epoch), zone) if zone else dt.datetime.fromtimestamp(float(epoch))
    return moment.strftime("%Y-%m-%d %H:%M:%S %Z").strip()
