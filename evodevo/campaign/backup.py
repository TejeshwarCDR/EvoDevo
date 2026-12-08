"""F10: results backup on the Windows laptops. Standard library only.

    python -m evodevo.campaign.ctl backup [--local-config FILE] [--reason TEXT]
    (scripts\\win\\backup.ps1; the "EvoDevo backup" task every day at 19:00;
     the "EvoDevo Backup now" desktop shortcut)

What it copies, into ``<backup_dir>\\EvoDevo-<machine_id>\\`` (``backup_dir`` in
campaign.local.yaml: the owner's OneDrive folder or a USB drive), keeping the
repository-relative layout:

- ``results\\a3\\`` (logs, outbox, machine reports, bench results);
- every Amendment 3 campaign directory ``results\\campaign\\a3-*\\`` (the runs:
  manifest, journal, checkpoints, run_final.json).

robocopy copies only new and changed files (incremental). It only reads the
laptop's files and never deletes anything, on the laptop or in the backup: no
``/MIR``, ``/PURGE``, ``/MOV`` or ``/MOVE``. So a file deleted by mistake on the
laptop is still in the backup. Lock files are skipped. A run that robocopy
reports as failed (exit code 8 or more) is retried once.

Every run appends to ``results\\a3\\logs\\backup.log``, records its outcome in
``results\\a3\\logs\\_machine\\backup_state.json`` (read by the watchdog's
heartbeat and 18:00 summary) and sends one ntfy notification: ``backup OK`` or,
on a failure, a HIGH ``backup FAILED``. When ``backup_dir`` is not set or cannot
be reached (USB drive unplugged, OneDrive folder missing) the HIGH alert is sent
at most once per day; the backup never touches, pauses or stops a campaign.

Exit status: 0 copied, 1 failed or unreachable, 2 refused (not Windows, or
another backup is running). Linux and the lab are unchanged: nothing runs this
there, and without ``backup_dir`` the heartbeat and summary say nothing about
backups.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from evodevo.platform import base as platform_base
from evodevo.platform import files as platform_files
from evodevo.platform import paths as platform_paths

from . import localcfg, ntfy

REPO_ROOT = platform_paths.REPO_ROOT
SOURCES_A3 = Path("results") / "a3"
CAMPAIGN_ROOT = Path("results") / "campaign"
CAMPAIGN_PREFIX = "a3-"
LOG = Path("results") / "a3" / "logs" / "backup.log"
STATE = Path("results") / "a3" / "logs" / "_machine" / "backup_state.json"
LOCK = Path("results") / "a3" / "logs" / "_machine" / "backup.lock"
DEST_PREFIX = "EvoDevo-"
# /E: subfolders, including empty ones; never /MIR, /PURGE, /MOV or /MOVE (nothing is ever deleted).
# /COPY:DAT and /DCOPY:T: data, attributes and times; /FFT: 2-second times (FAT/exFAT USB drives);
# /XJ: no junctions; /R:2 /W:5: a file another process holds open is retried briefly.
ROBOCOPY_FLAGS = ("/E", "/COPY:DAT", "/DCOPY:T", "/FFT", "/XJ", "/R:2", "/W:5", "/NP", "/NDL", "/NFL", "/BYTES",
                  "/XF", "*.lock", "*.tmp")
FORBIDDEN_FLAGS = ("/MIR", "/PURGE", "/MOV", "/MOVE")
FAILED_AT = 8          # robocopy: 0-7 success (with or without copies), 8 and above a failure
RETRY_DELAY_S = 30.0
LOG_TAIL_LINES = 14


class BackupError(Exception):
    """The backup cannot run (not configured, unreachable, misconfigured)."""


def robocopy_exe() -> str | None:
    if not platform_base.is_windows():
        return None
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    path = os.path.join(root, "System32", "robocopy.exe")
    return path if os.path.isfile(path) else "robocopy.exe"


def destination_root(config: dict) -> Path:
    """``<backup_dir>\\EvoDevo-<machine>``; raises BackupError when unset or unreachable."""
    raw = config.get("backup_dir")
    if not raw:
        raise BackupError("backup_dir is not set in campaign.local.yaml")
    folder = Path(os.path.expanduser(os.path.expandvars(str(raw))))
    if not folder.is_dir():
        raise BackupError(f"backup folder {folder} cannot be reached (USB drive unplugged? OneDrive folder moved?)")
    return folder / f"{DEST_PREFIX}{config.get('machine_id') or 'unknown'}"


def sources(repo_root) -> list[Path]:
    """Repository-relative directories to copy: results/a3 and each results/campaign/a3-* that exists."""
    repo_root = Path(repo_root)
    found = [SOURCES_A3] if (repo_root / SOURCES_A3).is_dir() else []
    campaigns = repo_root / CAMPAIGN_ROOT
    if campaigns.is_dir():
        found += sorted(CAMPAIGN_ROOT / p.name for p in campaigns.iterdir()
                        if p.is_dir() and p.name.startswith(CAMPAIGN_PREFIX))
    return found


def robocopy_command(exe, source: Path, destination: Path) -> list:
    command = [str(exe), str(source), str(destination), *ROBOCOPY_FLAGS]
    if set(FORBIDDEN_FLAGS) & {part.upper() for part in command[3:]}:
        raise BackupError("refusing a robocopy command that could delete files")
    return command


def read_state(repo_root=None) -> dict:
    path = Path(repo_root or REPO_ROOT) / STATE
    value = platform_files.read_json(path, {}) if path.is_file() else {}
    return value if isinstance(value, dict) else {}


def write_state(repo_root, state: dict) -> None:
    path = Path(repo_root) / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    platform_files.atomic_write_text(path, json.dumps(state, indent=2, sort_keys=True) + "\n")


def status(config: dict, repo_root=None) -> dict | None:
    """What the heartbeat and the daily summary show; None when ``backup_dir`` is not set (the lab)."""
    if not (config or {}).get("backup_dir"):
        return None
    state = read_state(repo_root)
    return {"last_ok_ts": state.get("last_ok_ts"), "last_status": state.get("last_status"),
            "last_attempt_ts": state.get("last_attempt_ts"), "last_error": state.get("last_error")}


def summary_line(info: dict | None, when) -> str | None:
    """One line for the 18:00 summary, or None (no backup configured)."""
    if info is None:
        return None
    last_ok = f"last backup {when(info['last_ok_ts'])}" if info.get("last_ok_ts") else "no backup yet"
    if info.get("last_status") in ("failed", "unreachable"):
        return (f"backup: {last_ok}; the last attempt ({when(info.get('last_attempt_ts'))}) FAILED: "
                f"{info.get('last_error') or 'see results/a3/logs/backup.log'}")
    return f"backup: {last_ok}"


def _local_date(config, epoch) -> str:
    try:
        zone = localcfg.zone(config)
    except localcfg.LocalConfigError:
        zone = dt.timezone.utc
    return dt.datetime.fromtimestamp(epoch, zone).date().isoformat()


def _when(config, epoch) -> str:
    try:
        zone = localcfg.zone(config)
    except localcfg.LocalConfigError:
        zone = dt.timezone.utc
    return dt.datetime.fromtimestamp(epoch, zone).strftime("%Y-%m-%d %H:%M %Z")


def _notify(config, title, body, priority, publish, out, repo_root=None) -> str:
    target = localcfg.ntfy_target(config)
    if target is None:
        return "journal only (no ntfy target)"
    # OPS: the shared delivery path; its record and outbox are next to the backup log.
    directory = (Path(repo_root or REPO_ROOT) / LOG).parent
    courier = ntfy.Courier(lambda: target, directory, source="backup", publish=publish)
    delivery = courier.send(title, body, priority, ["floppy_disk"], kind="backup")
    if delivery.ok:
        try:
            courier.flush()  # what an earlier backup could not send
        except Exception:  # noqa: BLE001 -- a notification failure never fails the backup
            pass
        return "sent"
    out(f"(notification NOT sent: {delivery.error or delivery.cause})")
    return f"failed: {delivery.cause}"


def _append_log(repo_root, lines) -> None:
    path = Path(repo_root) / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def run_backup(config: dict, *, repo_root=None, now=None, runner=None, robocopy=None, publish=None,
               sleep=time.sleep, out=print, reason=None) -> int:
    """One backup run (see the module docstring). Returns the exit status."""
    repo_root = Path(repo_root or REPO_ROOT)
    now = time.time() if now is None else float(now)
    runner = runner or (lambda command: subprocess.run(command, capture_output=True, text=True, errors="replace"))
    exe = robocopy or robocopy_exe()
    machine_id = config.get("machine_id", "?")
    state = read_state(repo_root)
    state["last_attempt_ts"] = now
    header = f"=== backup {_when(config, now)} machine {machine_id}" + (f" ({reason})" if reason else "")
    if exe is None:
        out("backup: robocopy is a Windows tool; this command runs only on the Windows laptops. Nothing done.")
        return 2
    try:
        destination = destination_root(config)
        if destination.resolve().is_relative_to(repo_root.resolve()):
            raise BackupError(f"backup_dir {config.get('backup_dir')} is inside the repository; choose a folder "
                              "outside it (OneDrive or a USB drive)")
        destination.mkdir(parents=True, exist_ok=True)
    except (BackupError, OSError) as exc:
        problem = str(exc)
        state.update(last_status="unreachable", last_error=problem)
        today = _local_date(config, now)
        lines = [header, f"NOT DONE: {problem}", "the campaign is not affected; it keeps running"]
        if state.get("unreachable_alert_date") != today:
            state["unreachable_alert_date"] = today
            title = f"[{machine_id}] backup FAILED: backup folder not reachable"
            body = "\n".join([_when(config, now), problem, "The campaign keeps running. Plug in the drive or fix "
                              "backup_dir, then press 'EvoDevo Backup now'. (Sent at most once a day.)"])
            lines.append("alert: " + _notify(config, title, body, "high", publish, out, repo_root))
        else:
            lines.append("alert: not repeated (already sent today)")
        _append_log(repo_root, lines)
        write_state(repo_root, state)
        out("\n".join(lines[1:]))
        return 1
    copied, failures, log_lines = [], [], [header, f"to {destination}"]
    for source in sources(repo_root):
        command = robocopy_command(exe, repo_root / source, destination / source)
        result = None
        for attempt in (1, 2):
            result = runner(command)
            log_lines.append(f"{' '.join(command)} -> exit {result.returncode}" + (" (retry)" if attempt == 2 else ""))
            tail = [line.rstrip() for line in (result.stdout or "").splitlines() if line.strip()][-LOG_TAIL_LINES:]
            log_lines.extend("    " + line for line in tail)
            if result.returncode < FAILED_AT:
                break
            if attempt == 1:
                sleep(RETRY_DELAY_S)
        if result.returncode >= FAILED_AT:
            failures.append(f"{source.as_posix()}: robocopy exit {result.returncode}")
        else:
            copied.append(source.as_posix())
    if failures:
        problem = "; ".join(failures)
        state.update(last_status="failed", last_error=problem)
        title = f"[{machine_id}] backup FAILED"
        body = "\n".join([_when(config, now), problem, f"copied: {', '.join(copied) or 'nothing'}",
                          "The campaign is not affected. Details: results/a3/logs/backup.log"])
        log_lines.append("FAILED: " + problem)
        log_lines.append("alert: " + _notify(config, title, body, "high", publish, out, repo_root))
        code = 1
    else:
        state.update(last_status="ok", last_error=None, last_ok_ts=now, last_destination=str(destination),
                     last_sources=copied)
        title = f"[{machine_id}] backup OK"
        body = "\n".join([_when(config, now), f"{len(copied)} folder(s) copied to {destination}",
                          *(f"  {name}" for name in copied)])
        log_lines.append(f"OK: {len(copied)} folder(s)")
        log_lines.append("notification: " + _notify(config, title, body, "default", publish, out, repo_root))
        code = 0
    _append_log(repo_root, log_lines)
    write_state(repo_root, state)
    out("\n".join(log_lines[1:]))
    return code


def main(argv=None, **options) -> int:
    parser = argparse.ArgumentParser(prog="python -m evodevo.campaign.ctl backup", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--local-config", help="campaign.local.yaml (default: $EVODEVO_NOTIFY_CONFIG or "
                                               "./campaign.local.yaml)")
    parser.add_argument("--reason", help="why (written to the log), e.g. 'EvoDevo Backup now shortcut'")
    parser.add_argument("--robocopy", help=argparse.SUPPRESS)  # tests: a stand-in for robocopy.exe
    parser.add_argument("--repo-root", help=argparse.SUPPRESS)  # backup.ps1: the repository it lives in
    args = parser.parse_args(argv)
    repo_root = Path(options.pop("repo_root", None) or args.repo_root or REPO_ROOT)
    local = args.local_config or (str(repo_root / localcfg.DEFAULT_CONFIG) if args.repo_root and
                                  not os.environ.get(localcfg.CONFIG_ENV) else None)
    try:
        config = localcfg.load(local)
    except localcfg.LocalConfigError as exc:
        print(f"backup: campaign.local.yaml is not usable: {exc}", file=sys.stderr)
        return 1
    lock = repo_root / LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if not platform_files.try_lock_exclusive(fd):
            print("backup: another backup is running; nothing done")
            return 2
        return run_backup(config, repo_root=repo_root, robocopy=args.robocopy, reason=args.reason, **options)
    finally:
        os.close(fd)
