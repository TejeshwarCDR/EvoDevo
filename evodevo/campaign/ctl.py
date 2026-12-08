"""Run control for Amendment 3 campaigns (F3): freeze, drain, stop, OA mode, auto-resume.

    python -m evodevo.campaign.ctl COMMAND [--campaign-id ID] [--output-root DIR]
                                           [--local-config FILE] [--reason TEXT]
    (Windows: scripts\\win\\evodevo.ps1 ctl COMMAND ...)

Commands (each is idempotent: repeating it changes nothing more):

    status                       intent, what the scheduler applied, processes, heartbeat
    freeze [--for DURATION]      suspend every worker, dispatch nothing; no work is lost.
                                 --for 90m / 2h / 1h30m / 1d resumes by itself afterwards
    resume                       end a freeze; relaunch with resume when the scheduler is not running
    drain                        dispatch nothing new, let running trainings finish, checkpoint, exit
    stop                         checkpoint now and exit within 60 s; in-flight trainings are
                                 discarded and rerun from their start on resume (deterministic)
    stop-oa                      stop, end the watchdog loops and the temperature bridge, check
                                 that no EvoDevo process is left (kill any leftover); prints
                                 "SAFE FOR OA: no EvoDevo processes running"
    resume-after-oa              start the temperature bridge and relaunch with resume
    light [--workers N]          lower the active worker cap now (default: half the workers);
                                 trainings above the cap are frozen, not killed
    normal                       back to every worker
    autoresume                   what the "EvoDevo autoresume" task runs at logon and every
                                 30 min: relaunch a RUNNING campaign whose scheduler is gone or
                                 a CRASHED one, end an expired freeze; never touch a campaign
                                 the owner stopped or drained
    backup                       F10 (Windows laptops): copy results\\a3\\ and the A3 campaign
                                 folders to campaign.local.yaml backup_dir (robocopy, never
                                 deletes); see evodevo.campaign.backup

Every changing command prints the new state in plain words, appends who
(user@host), when and why (``--reason``) to ``control.jsonl`` and sends one
ntfy notification (``[machine] campaign: ...``) when an ntfy target is
configured. Exit status: 0 done (or nothing to do), 1 failed (e.g. a process
survived stop-oa), 2 refused (the command does not apply in this state).

F5: an identical notification (same title) is not sent again within 30 min
(the campaign's ``events.jsonl`` holds the earlier sends); every change also
posts a heartbeat to ``heartbeat_topic`` at once, and resume, resume-after-oa
and auto-resume state the gap (how long the campaign was stopped, frozen or
down).

Standard library only (like the watchdog), so it works when the scheduler's
environment does not. These operations change only when trainings run,
never their results (AMENDMENT_3_1 §6).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from evodevo.platform import base as platform_base
from evodevo.platform import files as platform_files
from evodevo.platform import paths as platform_paths
from evodevo.platform import process as platform_process
from evodevo.platform import system as platform_system

from . import heartbeat as heartbeat_mod
from . import intent as intent_mod
from . import governor as governor_mod
from . import localcfg, ntfy

REPO_ROOT = platform_paths.REPO_ROOT
TERMINAL = ("complete", "DRAINED")
STOP_BUDGET_S = 60.0          # ``stop`` must end the scheduler within this
STOP_GRACEFUL_S = 40.0        # then the tree is killed (in-flight trainings are discarded either way)
APPLY_WAIT_S = 20.0           # how long a command waits for the scheduler to apply a change
RELAUNCH_WAIT_S = 180.0
AUTORESUME_MAX_ATTEMPTS = 3   # relaunches within AUTORESUME_WINDOW_S before auto-resume gives up
AUTORESUME_WINDOW_S = 2 * 3600.0
AUTORESUME_FILE = "autoresume.json"
BRIDGE_KEY = "temperature_bridge_command"
# F4: on Windows the bridge is the elevated scheduled task F7 installs (scripts/win/evodevo_sensors.ps1).
BRIDGE_TASK = "EvoDevo sensors"
OUR_COMMAND = re.compile(r"(^|[\s\"'])-m\s+evodevo\.|evodevo\.ps1|(run|stop|status)_a3_campaign\.sh|"
                         r"(run|stop|status)_campaign\.sh|with_cpu_power_cap\.sh|evodevo[._]temperature_bridge|"
                         r"evodevo_sensors\.ps1")
MP_CHILD = re.compile(r"multiprocessing\.(spawn|resource_tracker|forkserver)|--multiprocessing-fork")
# F8b (S3): a Windows spawn worker names its parent on its command line (spawn_main(parent_pid=N, ...)).
PARENT_PID = re.compile(r"parent_pid=(\d+)")
# F8b (B2): a campaign scheduler (python -m evodevo.campaign) and the pre-Amendment-3 launchers. stop-oa
# never ends one that is not an Amendment 3 campaign's own (the lab's a2-production, for example).
SCHEDULER_COMMAND = re.compile(r"(^|[\s\"'])-m\s+evodevo\.campaign(\.scheduler)?(\s|[\"']|$)")
LEGACY_LAUNCHER = re.compile(r"(^|[/\\\s\"'])(run|stop|status)_campaign\.sh")
WATCHDOG = re.compile(r"-m\s+evodevo\.campaign\.watchdog")
TRANSCRIPT_TEE = re.compile(r"(^|/)tee\s.*transcript\.log")
DURATION = re.compile(r"^\s*(?:(\d+(?:\.\d+)?)\s*d)?\s*(?:(\d+(?:\.\d+)?)\s*h)?\s*(?:(\d+(?:\.\d+)?)\s*m)?"
                      r"\s*(?:(\d+(?:\.\d+)?)\s*s)?\s*$", re.IGNORECASE)


class CtlError(Exception):
    """A refusal: printed, exit 2."""


def parse_duration(text: str) -> float:
    """"90m", "2h", "1h30m", "1d", "45s" or plain minutes ("30") -> seconds."""
    text = (text or "").strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text) * 60.0
    match = DURATION.match(text)
    if not text or not match or not any(match.groups()):
        raise CtlError(f"cannot read the duration {text!r} (use e.g. 90m, 2h, 1h30m, 1d)")
    days, hours, minutes, seconds = (float(part) if part else 0.0 for part in match.groups())
    total = days * 86400 + hours * 3600 + minutes * 60 + seconds
    if total <= 0:
        raise CtlError("the duration must be longer than zero")
    return total


def plain_duration(seconds) -> str:
    seconds = max(0, int(round(float(seconds))))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{days} d" if days else "", f"{hours} h" if hours else "", f"{minutes} min" if minutes else ""]
    text = " ".join(part for part in parts if part)
    return text or f"{secs} s"


# --- the campaign ---------------------------------------------------------------------------------

@dataclass
class Campaign:
    dir: Path
    manifest: dict = field(default_factory=dict)
    launch: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        return self.manifest.get("campaign_id") or self.dir.name

    @property
    def status(self):
        return self.manifest.get("status")

    @property
    def a3(self) -> bool:
        return (self.manifest.get("plan") or {}).get("amendment3") is not None

    @property
    def workers(self) -> int | None:
        workers = self.launch.get("workers")
        if workers is None:
            workers = (self.manifest.get("worker_slots") or {}).get("n_workers")
        return int(workers) if workers else None

    def reload(self) -> "Campaign":
        self.manifest = platform_files.read_json(self.dir / platform_paths.MANIFEST, {}) or {}
        self.launch = platform_files.read_json(self.dir / intent_mod.LAUNCH_CONTEXT_FILE, {}) or {}
        return self

    @classmethod
    def at(cls, directory) -> "Campaign":
        return cls(Path(directory).resolve()).reload()


def output_root(text) -> Path:
    path = Path(text)
    return path if path.is_absolute() else REPO_ROOT / path


def a3_campaigns(root: Path) -> list[Campaign]:
    found = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if (entry / platform_paths.MANIFEST).is_file():
            campaign = Campaign.at(entry)
            if campaign.a3:
                found.append(campaign)
    return found


def resolve_campaign(args) -> Campaign:
    root = output_root(args.output_root)
    if args.campaign_id:
        campaign = Campaign.at(root / args.campaign_id)
        if not campaign.manifest:
            raise CtlError(f"no campaign {args.campaign_id} under {root} (no manifest.json)")
        if not campaign.a3:
            raise CtlError(f"campaign {args.campaign_id} has no Amendment 3 plan; F3 run control applies "
                           "only to Amendment 3 campaigns (use stop_campaign.sh for older ones)")
        return campaign
    candidates = [c for c in a3_campaigns(root) if c.status not in TERMINAL]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise CtlError(f"no unfinished Amendment 3 campaign under {root}; give --campaign-id")
    raise CtlError("several unfinished campaigns; give --campaign-id: " + ", ".join(c.id for c in candidates))


# --- processes ------------------------------------------------------------------------------------

def _pid_file(campaign: Campaign):
    try:
        return int((campaign.dir / platform_paths.SCHEDULER_PGID).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def scheduler_pid(campaign: Campaign, *, table=None):
    """The live scheduler's pid, or None. Checked by pid and command line, not by a pid file alone."""
    candidates = []
    pid = campaign.launch.get("scheduler_pid")
    if pid:
        candidates.append(int(pid))
    beat = platform_files.read_json(campaign.dir / platform_paths.HEARTBEAT, {}) or {}
    if beat.get("pid") and beat.get("state") == "running":
        candidates.append(int(beat["pid"]))
    rows = table if table is not None else platform_system.list_process_table()
    target = re.compile(r"(--resume|--campaign-id)[=\s]+[\"']?" + re.escape(campaign.id) + r"(?=[\s\"']|$)")
    for pid in dict.fromkeys(candidates):
        if not running(pid):
            continue
        if rows is None:
            return pid  # cannot list processes: trust liveness
        if any(row["pid"] == pid and SCHEDULER_COMMAND.search(row["command"]) and target.search(row["command"])
               for row in rows):
            return pid
    if not candidates:
        ident = _pid_file(campaign)
        if ident and platform_process.group_alive(ident):
            if rows is None:
                return ident
            for row in rows:
                if (ident in (row["pid"], row.get("pgid")) and SCHEDULER_COMMAND.search(row["command"])
                        and target.search(row["command"])):
                    return row["pid"]
    return None


def running(pid) -> bool:
    """Alive and not a zombie (a zombie still answers kill(pid, 0) until its parent reaps it)."""
    if not pid or not platform_process.pid_alive(pid):
        return False
    if platform_base.is_windows():
        return True
    return platform_process.process_state(pid) is not None


def wait_until(predicate, timeout_s, *, poll_s=0.25, sleep=time.sleep, monotonic=time.monotonic):
    deadline = monotonic() + timeout_s
    while True:
        value = predicate()
        if value or monotonic() >= deadline:
            return value
        sleep(poll_s)


def kill_scheduler_tree(campaign: Campaign, pid) -> bool:
    """Kill the scheduler and its workers at once (Job Object on Windows, process group on POSIX)."""
    if platform_base.is_windows():
        return platform_process.terminate_tree(pid=pid, job=platform_process.job_name(campaign.id))
    ident = _pid_file(campaign)
    done = False
    for group in dict.fromkeys(g for g in (ident,) if g and g > 1):
        try:
            os.killpg(group, signal.SIGCONT)
        except OSError:
            pass
        done = platform_process.terminate_tree(pgid=group) or done
    if pid:
        try:
            os.kill(int(pid), signal.SIGKILL)
            done = True
        except OSError:
            pass
    return done


def dead_group_leftovers(campaign: Campaign, table=None):
    """POSIX: the pids still in the recorded scheduler group, once its scheduler is gone.

    A scheduler killed on its own leaves its workers (and the tmux pane's
    shell and tee) alive in its process group (I7, F3 rehearsal). They are
    ended before a relaunch. Returns [] when there is nothing to end, and None
    when the group holds anything that is not recognisably ours (the group
    number may have been reused): then nothing is touched."""
    if platform_base.is_windows():
        return []  # the Job Object ends every worker with the scheduler
    group = _pid_file(campaign)
    if not group or group <= 1:
        return []
    table = platform_system.list_process_table() if table is None else table
    if table is None:
        return None
    members = [row for row in table if row.get("pgid") == group and row["pid"] != os.getpid()]
    if not all(OUR_COMMAND.search(row["command"]) or MP_CHILD.search(row["command"])
               or TRANSCRIPT_TEE.search(row["command"]) for row in members):
        return None
    return sorted(row["pid"] for row in members)


def end_dead_group(campaign: Campaign, *, out=print, end=None, table=None) -> None:
    leftovers = dead_group_leftovers(campaign, table)
    if leftovers is None:
        out(f"note: process group {_pid_file(campaign)} holds processes that are not EvoDevo's; left alone")
    elif leftovers:
        (end or end_processes)(leftovers)
        out(f"ended {len(leftovers)} leftover process(es) of the dead scheduler's group {_pid_file(campaign)}")


def foreign_campaign_processes(table, a3_schedulers, a3_groups, *, exclude=(), scope=None, alive=None) -> list:
    """F8b (B2): [(pid, command)] of campaign schedulers and legacy launchers that are not an Amendment 3
    campaign's own. stop-oa refuses while any exists: ending them would stop, for example, the lab's
    a2-production campaign. ``a3_schedulers``: live A3 scheduler pids; ``a3_groups``: their recorded
    process groups (POSIX)."""
    exclude = set(exclude)
    rows = [row for row in table or () if row["pid"] not in exclude and (scope is None or scope(row))
            and (alive is None or alive(row["pid"]))]
    a3_schedulers = set(a3_schedulers)
    if platform_base.is_windows():
        # A Windows venv launcher may wait above the actual Python scheduler.
        # Recognize only its verified parent chain with identical module args.
        by_pid = {row["pid"]: row for row in rows}
        for pid in tuple(a3_schedulers):
            child = by_pid.get(pid)
            seen = set()
            while child and child["pid"] not in seen:
                seen.add(child["pid"])
                parent = by_pid.get(child["ppid"])
                own_match = SCHEDULER_COMMAND.search(child["command"])
                parent_match = SCHEDULER_COMMAND.search(parent["command"]) if parent else None
                if not own_match or not parent_match or \
                        child["command"][own_match.start():].strip() != parent["command"][parent_match.start():].strip():
                    break
                a3_schedulers.add(parent["pid"])
                child = parent
    foreign = []
    for row in rows:
        command = row["command"]
        if LEGACY_LAUNCHER.search(command):
            foreign.append((row["pid"], command))
        elif SCHEDULER_COMMAND.search(command) and row["pid"] not in a3_schedulers \
                and (row.get("pgid") not in a3_groups or re.search(r"a2[-_]|20260930T044002Z", command, re.I)):
            foreign.append((row["pid"], command))
    return foreign


def process_ancestors(table, pid) -> set:
    parents = {row["pid"]: row["ppid"] for row in table or ()}
    seen = set()
    while pid and pid not in seen:
        seen.add(pid)
        pid = parents.get(pid)
    return seen


def our_processes(table, *, exclude=(), groups=(), extra_pids=(), scope=None, campaigns=None) -> dict:
    """{pid: (command, why)} of every EvoDevo process in ``table``.

    Ours: a command running an evodevo module (``-m evodevo.``), the
    launchers and their PowerShell front end, a multiprocessing child (a
    worker, the resource tracker) whose process group is a recorded scheduler
    group (orphaned workers), ``extra_pids`` (the temperature bridge), and
    every descendant of those. ``exclude`` (this process and its ancestors)
    is never included. ``scope`` (tests) filters the result."""
    exclude = set(exclude)
    groups = {int(g) for g in groups if g and int(g) > 1}
    rows = {row["pid"]: row for row in table or ()}
    ours = {}
    for pid, row in rows.items():
        command = row["command"]
        if pid in exclude:
            continue
        if campaigns is None:
            command_matches = OUR_COMMAND.search(command)
        else:
            command_matches = (SCHEDULER_COMMAND.search(command) and (pid in groups or row.get("pgid") in groups)
                               or WATCHDOG.search(command) and "--legacy" not in command
                               and any(str(c.dir) in command for c in campaigns))
        if command_matches:
            ours[pid] = (command, "evodevo command")
        elif row.get("pgid") in groups and MP_CHILD.search(command):
            ours[pid] = (command, f"worker of scheduler group {row['pgid']}")
        elif MP_CHILD.search(command) and (parent := PARENT_PID.search(command)) and int(parent.group(1)) in groups:
            # F8b (S3), Windows: no process groups there; an orphaned worker still names its dead scheduler.
            ours[pid] = (command, f"worker of scheduler {parent.group(1)}")
        elif pid in extra_pids:
            ours[pid] = (command, "temperature bridge")
    children = {}
    for pid, row in rows.items():
        children.setdefault(row["ppid"], []).append(pid)
    queue = list(ours)
    while queue:
        for child in children.get(queue.pop(), ()):
            if child not in ours and child not in exclude:
                ours[child] = (rows[child]["command"], "child of an evodevo process")
                queue.append(child)
    if scope is not None:
        ours = {pid: value for pid, value in ours.items() if scope(rows[pid])}
    return ours


def end_processes(pids, *, grace_s=3.0, sleep=time.sleep) -> None:
    pids = [int(pid) for pid in pids]
    if platform_base.is_windows():
        for pid in pids:
            try:
                platform_process.winapi.terminate_pid(pid)
            except (OSError, platform_base.PlatformError):
                pass
        return
    for pid in pids:
        for sig in (signal.SIGCONT, signal.SIGTERM):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline and any(running(pid) for pid in pids):
        sleep(0.1)
    for pid in pids:
        if running(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


# --- notifications and the record -------------------------------------------------------------------

def local_config_path(args, campaign: Campaign | None):
    return (getattr(args, "local_config", None) or (campaign.launch.get("local_config") if campaign else None)
            or (campaign.launch.get("env", {}).get("EVODEVO_NOTIFY_CONFIG") if campaign else None)
            or localcfg.config_path())


def load_config(path) -> dict:
    try:
        return localcfg.load(path)
    except localcfg.LocalConfigError as exc:
        print(f"note: local config {path} is not usable ({exc}); no notification will be sent", file=sys.stderr)
        return localcfg.normalize({})


class Reporter:
    """Prints the plain-words result, and journals and sends the ntfy event."""

    def __init__(self, config: dict, *, out=print, publish=None, clock=time.time, machine_dir=None):
        self.config = config
        self.machine_dir = machine_dir
        self.out = out
        self.publish = publish
        self.clock = clock
        try:
            self.zone = localcfg.zone(config)
        except localcfg.LocalConfigError:
            self.zone = None

    def when(self, epoch) -> str:
        return intent_mod.when(epoch, self.zone)

    def event(self, campaign: Campaign | None, text: str, lines=(), *, priority="default", by="", reason=None):
        machine = self.config.get("machine_id", "?")
        name = campaign.id if campaign else "all campaigns"
        title = f"[{machine}] {name}: {text}"
        body = "\n".join([self.when(self.clock()), *[str(line) for line in lines if line],
                          *( [f"by {by}"] if by else []), *( [f"why: {reason}"] if reason else [])])
        target = localcfg.ntfy_target(self.config)
        row = {"ts": self.clock(), "kind": "control", "title": title, "body": body, "priority": priority,
               "tags": ["joystick"], "notify": target is not None, "source": "ctl"}
        delivered, error = None, None
        if target is not None and campaign is not None:
            dedup = ntfy.Deduper().seed(ntfy.tail_jsonl(campaign.dir / platform_paths.EVENTS))
            if not dedup.allow(title, row["ts"], body):
                target = None
                row["notify"] = False
                row["suppressed"] = f"identical notification sent less than {ntfy.DEDUP_WINDOW_S // 60} min ago"
        if target is not None:
            # OPS: the shared delivery path; what fails waits in the campaign's outbox for the watchdog.
            courier = ntfy.Courier(lambda: target, self.delivery_dir(campaign), source="ctl", shared=self.machine_dir,
                                   zone=self.zone, publish=self.publish, clock=self.clock)
            delivery = courier.send(title, body, priority, ["joystick"], kind="control", fold=False)
            delivered, error = delivery.ok, delivery.error
            if not delivered:
                row.update(cause=delivery.cause, queued=delivery.queued)
        row["delivery"] = "delivered" if delivered else ("failed" if delivered is False else "journal_only")
        if error:
            row["error"] = error
        if campaign is not None:
            try:
                with open(campaign.dir / platform_paths.EVENTS, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, sort_keys=True) + "\n")
            except OSError:
                pass
        if delivered is False:
            self.out(f"(notification NOT sent: {error})" + (" (the watchdog will retry it)" if row.get("queued") else ""))
        elif row.get("suppressed"):
            self.out(f"(notification not repeated: {row['suppressed']})")
        elif delivered is None:
            self.out("(no ntfy target configured: the event is only journalled)")
        return row

    def delivery_dir(self, campaign: Campaign | None):
        """Where a message's delivery record goes: the campaign's directory, else ``<output root>/.ntfy``."""
        return campaign.dir if campaign is not None else self.machine_dir

    def heartbeat(self, campaign: Campaign | None, *, alive=None) -> str:
        """F5: post the campaign's heartbeat now (after a change of intent). Never raises."""
        if campaign is None:
            return "no campaign"
        if alive is None:
            alive = bool(scheduler_pid(campaign))
        beat = platform_files.read_json(campaign.dir / platform_paths.HEARTBEAT, {}) or {}
        return heartbeat_mod.post_quietly(
            self.config, lambda: heartbeat_mod.build(campaign.dir, self.config, now=self.clock(), source="ctl",
                                                     scheduler_alive=alive, scheduler_heartbeat_ts=beat.get("ts")),
            publish=self.publish, out=self.out, directory=campaign.dir)


def resume_gap(campaign: Campaign, before: dict | None, now: float):
    """F5: (seconds, words) of the pause a resume ends, or (None, words) when unknown.

    After an owner's freeze, drain or stop (or a crash), the gap is the time
    since that intent was set; otherwise the time since the scheduler's last
    heartbeat (it was not running)."""
    record = before or {}
    if record.get("intent") and record["intent"] != intent_mod.RUNNING and record.get("set_at"):
        gap = max(0.0, now - float(record["set_at"]))
        return gap, f"{intent_mod.PLAIN.get(record['intent'], record['intent'])} for {plain_duration(gap)}"
    beat = platform_files.read_json(campaign.dir / platform_paths.HEARTBEAT, {}) or {}
    if isinstance(beat.get("ts"), (int, float)):
        gap = max(0.0, now - float(beat["ts"]))
        return gap, f"scheduler down for {plain_duration(gap)} (since its last heartbeat)"
    return None, "gap unknown"


# --- applying an intent -----------------------------------------------------------------------------

def set_intent(campaign: Campaign, command: str, args, **changes):
    return intent_mod.update(campaign.dir, by=intent_mod.who("ctl"), command=command,
                             reason=getattr(args, "reason", None), **changes)


def wait_applied(campaign: Campaign, revision, timeout_s=APPLY_WAIT_S, *, sleep=time.sleep):
    """The scheduler's control_state.json once it has applied ``revision`` (or None on timeout)."""
    def applied():
        state = intent_mod.read_control_state(campaign.dir)
        return state if state and int(state.get("revision") or 0) >= int(revision) else None
    return wait_until(applied, timeout_s, sleep=sleep)


def applied_words(state: dict | None) -> str:
    if not state:
        return "the scheduler has not confirmed it yet (it applies the intent within a few seconds)"
    workers = state.get("workers") or len(state.get("worker_pids") or ())
    suspended = len(state.get("suspended_pids") or ())
    busy = len(state.get("busy_pids") or ())
    mode = state.get("mode")
    reasons = state.get("reasons") or []
    why = f" (reason: {', '.join(reasons)})" if reasons else ""
    if mode == "frozen":
        return f"dispatch paused; {suspended} of {workers} worker processes suspended{why}"
    if mode == "draining":
        return f"dispatching nothing new; {busy} training(s) finishing"
    if mode == "stopping":
        return "stopping: in-flight trainings are being discarded"
    cap = state.get("worker_cap")
    if cap is not None:
        return (f"running with a worker cap of {cap} of {workers}{why}; {busy - suspended} training(s) running"
                + (f", {suspended} frozen until a running one finishes" if suspended else ""))
    return f"running on all {workers} workers ({busy} busy)"


# --- relaunch ---------------------------------------------------------------------------------------

# The lab profile's power caps, as run_a3_campaign.sh sets them.
POWER_CAPS = ("--turbo", "--p-max-mhz", "4200", "--p-cpus", "0-15", "--pl1-w", "125", "--pl2-w", "160")


def needs_root(launch: dict) -> bool:
    """Whether relaunching this campaign needs root (the lab profile: its power caps)."""
    return not launch.get("relaunch_argv") and launch.get("profile") == "lab"


def root_available(launch: dict, run=subprocess.run) -> bool:
    """Whether the lab launcher may run as root without a password (a NOPASSWD rule, or we are root)."""
    script = Path(launch.get("repo_root") or REPO_ROOT) / "scripts/campaign/run_a3_campaign.sh"
    try:
        return run(["sudo", "-n", "bash", str(script), "--help"], capture_output=True, text=True,
                   timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def caps_command(launch: dict, pid) -> str:
    """The command that puts the power caps on for as long as scheduler ``pid`` runs. It interrupts nothing."""
    repo = str(launch.get("repo_root") or REPO_ROOT)
    script = str(Path(repo) / "scripts/campaign/with_cpu_power_cap.sh")
    return shlex.join(["sudo", script, *POWER_CAPS, "--", "tail", f"--pid={pid}", "-f", "/dev/null"])


def relaunch_command(launch: dict, *, without_caps: bool = False) -> tuple[list, dict]:
    """(argv, environment) that restarts the campaign with resume through its own launcher.

    ``without_caps`` (auto-resume on the lab without root): the same launch, uncapped. A launcher may record its own ``relaunch_argv``; it is used verbatim."""
    if launch.get("relaunch_argv"):
        return [str(item) for item in launch["relaunch_argv"]], {**os.environ, **launch.get("env", {})}
    if not launch.get("scheduler_argv"):
        raise CtlError("no launch_context.json for this campaign (launched before F3?): relaunch it with its "
                       "launcher and --resume")
    python = launch.get("env", {}).get("EVODEVO_CAMPAIGN_PYTHON") or launch.get("python") or sys.executable
    env = {**os.environ, **launch.get("env", {})}
    profile = launch.get("profile") or ""
    campaign_id = launch["campaign_id"]
    common = ["--campaign-id", campaign_id, "--config", str(launch["config"]),
              "--local-config", str(launch["local_config"]), "--output-root", str(launch["output_root"]),
              "--grace-s", str(int(float(launch.get("grace_s") or 120))), "--resume"]
    if profile == "windows":
        argv = [python, "-m", "evodevo.campaign.a3_launch", "launch-windows", *common,
                "--workers", str(launch["workers"]), "--python", python]
    elif profile in ("lab", "wsl", "linux", "macos"):
        argv = ["bash", str(Path(launch.get("repo_root") or REPO_ROOT) / "scripts/campaign/run_a3_campaign.sh"),
                "--profile", profile, *common, "--workers", str(launch["workers"])]
        if launch.get("cpu_profile") == "standard" and profile in ("wsl", "linux"):
            argv.append("--pin")
        if launch.get("mirror_dir"):
            argv += ["--mirror-dir", str(launch["mirror_dir"])]
        if profile == "lab" and without_caps:
            argv.append("--without-power-caps")
        elif profile == "lab":
            argv = ["sudo", "-n", *argv]  # the lab profile needs root for its power caps (NOPASSWD rule)
    else:
        # Started without one of the A3 launchers (tests, a manual run): the scheduler itself, detached.
        argv = [python, "-m", "evodevo.campaign", *launch["scheduler_argv"]]
        return argv, env
    if launch.get("rehearsal"):
        argv.append("--rehearsal")
    return argv, env


def tmux_cleanup(launch: dict, campaign_id: str, *, run=subprocess.run) -> None:
    """POSIX launchers: remove the dead campaign's tmux session, so the launcher can start a new one."""
    if (launch.get("profile") or "") not in ("lab", "wsl", "linux", "macos"):
        return
    socket_name = launch.get("env", {}).get("EVODEVO_TMUX_SOCKET")
    base = ["tmux", *(["-L", socket_name] if socket_name else [])]
    try:
        shown = run(base + ["show-environment", "-t", f"={campaign_id}", "EVODEVO_CAMPAIGN_ID"],
                    capture_output=True, text=True, timeout=10)
        if shown.returncode == 0 and shown.stdout.strip() == f"EVODEVO_CAMPAIGN_ID={campaign_id}":
            run(base + ["kill-session", "-t", f"={campaign_id}"], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def relaunch(campaign: Campaign, *, out=print, start=None, wait_s=RELAUNCH_WAIT_S, run=subprocess.run,
             without_caps: bool = False) -> bool:
    """Relaunch with resume through the campaign's launcher; True once a new scheduler runs."""
    start = start or platform_process.start_detached
    argv, env = relaunch_command(campaign.launch, without_caps=without_caps)
    old = campaign.launch.get("scheduler_pid")
    if not scheduler_pid(campaign):
        end_dead_group(campaign, out=out)
    tmux_cleanup(campaign.launch, campaign.id, run=run)
    log = platform_paths.log_dir(campaign.id, campaign.launch.get("repo_root")) / "relaunch.log"
    out(f"relaunching with resume: {shlex.join(argv)}")
    launcher = start(argv, cwd=campaign.launch.get("repo_root") or REPO_ROOT, env=env, log_path=log)

    def started():
        campaign.reload()
        pid = scheduler_pid(campaign)
        return pid if pid and pid != old else None
    pid = wait_until(started, wait_s, poll_s=1.0)
    if pid:
        out(f"scheduler running again (pid {pid}); launcher log {log}")
        return True
    out(f"the relaunched scheduler did not start within {wait_s:.0f} s (launcher pid {launcher}); see {log}")
    return False


# --- temperature bridge -----------------------------------------------------------------------------

def bridge_record_path() -> Path:
    return platform_paths.log_dir("_machine") / "temperature_bridge.json"


def bridge_command(config_path) -> list | None:
    try:
        raw = localcfg.read_raw(config_path)
    except localcfg.LocalConfigError:
        return None
    value = raw.get(BRIDGE_KEY)
    if not value:
        return None
    return [str(part) for part in value] if isinstance(value, list) else shlex.split(str(value))


def bridge_pid() -> int | None:
    record = platform_files.read_json(bridge_record_path(), {}) or {}
    pid = record.get("pid")
    return int(pid) if pid and platform_process.pid_alive(pid) else None


def bridge_task(action: str, *, run=subprocess.run, windows=None) -> str | None:
    """F4, Windows: run or end the elevated "EvoDevo sensors" scheduled task.

    Returns a line for the output, or None when this is not Windows or the task
    does not exist (F7 installs it). A non-elevated user may run and end a task
    its owner registered; the task itself holds the elevation."""
    windows = platform_base.is_windows() if windows is None else windows
    if not windows:
        return None
    try:
        query = run(["schtasks", "/Query", "/TN", BRIDGE_TASK], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if query.returncode != 0:
        return None
    flag = {"run": "/Run", "end": "/End"}[action]
    try:
        result = run(["schtasks", flag, "/TN", BRIDGE_TASK], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"temperature bridge: scheduled task '{BRIDGE_TASK}' {action} FAILED ({type(exc).__name__}: {exc})"
    verb = {"run": "started", "end": "stopped"}[action]
    if result.returncode == 0:
        return f"temperature bridge: scheduled task '{BRIDGE_TASK}' {verb}"
    detail = (result.stderr or result.stdout or "").strip().splitlines()
    return (f"temperature bridge: scheduled task '{BRIDGE_TASK}' {action} FAILED"
            + (f" ({detail[-1]})" if detail else f" (exit {result.returncode})"))


def bridge_task_running(*, run=subprocess.run, sleep=time.sleep, windows=None, wait_s: float = 10.0) -> bool:
    """F8b (S2), Windows: True when the "EvoDevo sensors" task is still Running after ``wait_s`` seconds.

    Asks the Task Scheduler (Get-ScheduledTask ... .State, whose value is not localised); an unreadable
    state counts as running, so SAFE FOR OA is never claimed on a guess."""
    windows = platform_base.is_windows() if windows is None else windows
    if not windows:
        return False
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
               "$ErrorActionPreference = 'Stop'; "
               f"$task = Get-ScheduledTask -TaskPath ([string][char]92) | Where-Object TaskName -eq '{BRIDGE_TASK}'; "
               "if ($task) { $task.State } else { 'Absent' }"]
    deadline = time.monotonic() + wait_s
    while True:
        try:
            result = run(command, capture_output=True, text=True, timeout=30)
            state = (result.stdout or "").strip().splitlines()[-1].strip() if result.returncode == 0 and \
                (result.stdout or "").strip() else None
        except (OSError, subprocess.SubprocessError, IndexError):
            state = None
        if state in {"Ready", "Disabled", "Absent"}:
            return False
        if time.monotonic() >= deadline:
            return True
        sleep(1.0)


def start_bridge(config_path, *, start=None, run=subprocess.run) -> str:
    command = bridge_command(config_path)
    if not command:
        task = bridge_task("run", run=run)
        if task:
            return task
        return f"temperature bridge: not configured on this machine ({BRIDGE_KEY} absent), nothing to start"
    running = bridge_pid()
    if running:
        return f"temperature bridge: already running (pid {running})"
    start = start or platform_process.start_detached
    log = platform_paths.log_dir("_machine") / "temperature_bridge.log"
    pid = start(command, cwd=REPO_ROOT, env=dict(os.environ), log_path=log, priority="low")
    platform_files.atomic_write_text(bridge_record_path(), json.dumps(
        {"pid": pid, "argv": command, "started_at": time.time()}, indent=2) + "\n")
    return f"temperature bridge: started (pid {pid})"


# --- commands ---------------------------------------------------------------------------------------

class Controller:
    def __init__(self, args, *, out=print, publish=None, start=None, sleep=time.sleep, table=None,
                 kill_tree=None, end=None, scope=None, clock=time.time, relaunch_wait_s=RELAUNCH_WAIT_S,
                 run=subprocess.run):
        self.args = args
        self.run = run  # F4: schtasks for the Windows temperature bridge
        self.out = out
        self.publish = publish
        self.start = start
        self.sleep = sleep
        self.table = table or platform_system.list_process_table
        self.kill_tree = kill_tree or kill_scheduler_tree
        self.end = end or end_processes
        self.scope = scope
        self.clock = clock
        self.relaunch_wait_s = relaunch_wait_s

    def reporter(self, campaign):
        return Reporter(load_config(local_config_path(self.args, campaign)), out=self.out,
                        publish=self.publish, clock=self.clock,
                        machine_dir=os.path.join(self.args.output_root, ".ntfy"))

    def _refuse_if_terminal(self, campaign, verb):
        if campaign.status in TERMINAL and not later_work(campaign, self.clock()):
            raise CtlError(f"campaign {campaign.id} is {campaign.status}; there is nothing to {verb}")

    def _finish(self, campaign, report, verb, before, after, changed, words, lines=(), suffix=""):
        record = after or before
        state = intent_mod.describe(record, report.zone)
        self.out(f"{campaign.id}: {state}" + ("" if changed else " (unchanged)") + f" - {words}")
        report.event(campaign, f"{verb}: {record['intent'] if record else '?'}" + ("" if changed else " (no change)")
                     + suffix, [f"state: {state}", words, *lines, "reason: owner"], by=intent_mod.who("ctl"),
                     reason=getattr(self.args, "reason", None))
        if changed:
            report.heartbeat(campaign)
        return 0

    def _gap(self, campaign, before):
        gap, words = resume_gap(campaign, before, self.clock())
        return (f" (after {plain_duration(gap)})" if gap is not None else ""), f"gap: {words}"

    # status ---------------------------------------------------------------------------------------

    def status(self, campaign) -> int:
        report = self.reporter(campaign)
        record = intent_mod.read(campaign.dir)
        pid = scheduler_pid(campaign)
        state = intent_mod.read_control_state(campaign.dir)
        beat = platform_files.read_json(campaign.dir / platform_paths.HEARTBEAT, {}) or {}
        now = self.clock()
        self.out(f"Campaign {campaign.id} (machine {report.config.get('machine_id')}): {campaign.dir}")
        self.out(f"Manifest: {campaign.status or 'unknown'}"
                 + (f", unit {campaign.manifest.get('phase')}" if campaign.manifest.get("phase") else ""))
        if record:
            self.out(f"Intent: {intent_mod.describe(record, report.zone)}; set {report.when(record.get('set_at'))} "
                     f"by {record.get('set_by')} via '{record.get('command')}'"
                     + (f" (why: {record['reason']})" if record.get("reason") else ""))
        else:
            self.out(f"Intent: {intent_mod.describe(None)}")
        self.out(f"Scheduler: {'running, pid ' + str(pid) if pid else 'not running'}")
        if pid:
            self.out(f"Applied: {applied_words(state)}"
                     + (f" (revision {state.get('revision')})" if state else ""))
            if state and state.get("limits"):
                self.out("Limits (the smallest applies):")
                for line in governor_mod.describe_limits(state["limits"], state.get("workers") or 0,
                                                         when=report.when):
                    self.out(f"  {line}")
            if state and "governor" in state:
                self.out(governor_mod.summary_line(state["governor"]).replace("governor:", "Governor:", 1))
                note = ((state["governor"] or {}).get("schedule") or {}).get("zone_note")
                if note:
                    self.out(f"  time zone: {note}")
        if beat.get("ts"):
            self.out(f"Heartbeat: {now - float(beat['ts']):.0f} s ago ({beat.get('state')}, in flight "
                     f"{beat.get('inflight')})")
        watchdogs = [row["pid"] for row in (self.table() or ()) if WATCHDOG.search(row["command"])
                     and str(campaign.dir) in row["command"]]
        self.out(f"Watchdog: {'running, pid ' + ', '.join(map(str, watchdogs)) if watchdogs else 'not running'}")
        action, why = autoresume_decision(record, campaign.status, bool(pid), now,
                                          recent_attempts(campaign, now))
        self.out(f"Auto-resume would: {action} ({why})")
        for row in intent_mod.read_log(campaign.dir, last=3):
            self.out(f"  {report.when(row.get('ts'))} {row.get('command')}: {row.get('from')} -> {row.get('to')}"
                     f"{'' if row.get('changed') else ' (no change)'} by {row.get('by')}"
                     + (f" ({row['reason']})" if row.get("reason") else ""))
        return 0

    # freeze / resume --------------------------------------------------------------------------------

    def _halting(self, campaign, pid):
        state = intent_mod.read_control_state(campaign.dir) if pid else None
        return state and state.get("mode") in ("draining", "stopping", "stopping (signal)")

    def freeze(self, campaign) -> int:
        self._refuse_if_terminal(campaign, "freeze")
        record = intent_mod.read(campaign.dir)
        pid = scheduler_pid(campaign)
        if record and record["intent"] in intent_mod.OWNER_HALTS and not pid:
            raise CtlError(f"campaign {campaign.id} is {intent_mod.PLAIN[record['intent']]}; nothing to freeze")
        if self._halting(campaign, pid):
            raise CtlError(f"campaign {campaign.id} is already draining or stopping; nothing to freeze")
        until = None
        if self.args.for_:
            until = self.clock() + parse_duration(self.args.for_)
        report = self.reporter(campaign)
        before, after, changed = set_intent(campaign, "freeze", self.args, intent=intent_mod.FROZEN, until=until)
        words = applied_words(wait_applied(campaign, (after or before)["revision"], sleep=self.sleep)) if pid \
            else "the scheduler is not running; the freeze applies when it starts, and auto-resume waits for it"
        lines = [f"resumes by itself at {report.when(until)} (after {plain_duration(until - self.clock())})"] \
            if until else ["until 'ctl resume'"]
        return self._finish(campaign, report, "freeze", before, after, changed, words, lines)

    def resume(self, campaign) -> int:
        self._refuse_if_terminal(campaign, "resume")
        pid = scheduler_pid(campaign)
        if self._halting(campaign, pid):
            raise CtlError(f"the scheduler of {campaign.id} is draining or stopping and will exit; "
                           "run 'ctl resume' again once it has exited")
        report = self.reporter(campaign)
        suffix, gap = self._gap(campaign, intent_mod.read(campaign.dir))
        before, after, changed = set_intent(campaign, "resume", self.args, intent=intent_mod.RUNNING)
        if pid:
            words = applied_words(wait_applied(campaign, (after or before)["revision"], sleep=self.sleep))
            return self._finish(campaign, report, "resume", before, after, changed, words,
                                [gap] if changed else (), suffix if changed else "")
        ok = relaunch(campaign, out=self.out, start=self.start, wait_s=self.relaunch_wait_s)
        words = "relaunched with resume" if ok else "relaunch FAILED (see the launcher log)"
        self._finish(campaign, report, "resume", before, after, True if ok else changed, words, [gap], suffix)
        return 0 if ok else 1

    # light / normal ---------------------------------------------------------------------------------

    def light(self, campaign) -> int:
        self._refuse_if_terminal(campaign, "change")
        workers = campaign.workers
        cap = self.args.workers if self.args.workers is not None else max(1, (workers or 2) // 2)
        if cap < 1 or (workers and cap > workers):
            raise CtlError(f"--workers must be between 1 and {workers or 'the worker count'}, got {cap}")
        return self._cap(campaign, "light", cap)

    def normal(self, campaign) -> int:
        self._refuse_if_terminal(campaign, "change")
        return self._cap(campaign, "normal", None)

    def _cap(self, campaign, verb, cap) -> int:
        report = self.reporter(campaign)
        pid = scheduler_pid(campaign)
        before, after, changed = set_intent(campaign, verb, self.args, worker_cap=cap)
        record = after or before
        if pid and record["intent"] in (intent_mod.RUNNING, intent_mod.CRASHED):
            words = applied_words(wait_applied(campaign, record["revision"], sleep=self.sleep))
        elif pid:
            words = f"recorded; applies when the campaign is running again ({record['intent']})"
        else:
            words = "recorded; applies when the scheduler starts"
        return self._finish(campaign, report, verb, before, after, changed, words)

    # drain / stop -----------------------------------------------------------------------------------

    def drain(self, campaign) -> int:
        record = intent_mod.read(campaign.dir)
        report = self.reporter(campaign)
        if campaign.status in TERMINAL or (record and record["intent"] in intent_mod.STOPS):
            self.out(f"{campaign.id}: {campaign.status if campaign.status in TERMINAL else record['intent']} "
                     "(unchanged) - nothing is running, so there is nothing to drain")
            return 0
        pid = scheduler_pid(campaign)
        before, after, changed = set_intent(campaign, "drain", self.args, intent=intent_mod.DRAINED_BY_OWNER)
        if not pid:
            return self._finish(campaign, report, "drain", before, after, changed,
                                "the scheduler is not running; nothing to drain (auto-resume will leave it)")
        state = wait_applied(campaign, (after or before)["revision"], sleep=self.sleep)
        words = applied_words(state) + "; the scheduler checkpoints and exits when they are done"
        if self.args.wait:
            gone = wait_until(lambda: not scheduler_pid(campaign), self.args.wait, poll_s=1.0, sleep=self.sleep)
            words += "; it has exited" if gone else f"; still running after {self.args.wait:.0f} s"
        return self._finish(campaign, report, "drain", before, after, changed, words)

    def _stop_one(self, campaign, intent_value, command) -> tuple[int, str, tuple]:
        """Set the intent and make sure the scheduler is gone within STOP_BUDGET_S. -> (exit, words, change)."""
        started = time.monotonic()
        record = intent_mod.read(campaign.dir)
        if record and record["intent"] == intent_mod.STOPPED_OA and intent_value == intent_mod.STOPPED_BY_OWNER:
            intent_value = intent_mod.STOPPED_OA  # stop after stop-oa keeps the stronger intent
        change = set_intent(campaign, command, self.args, intent=intent_value)
        pid = scheduler_pid(campaign)
        if not pid:
            return 0, "the scheduler was not running", change
        beat = platform_files.read_json(campaign.dir / platform_paths.HEARTBEAT, {}) or {}
        inflight = beat.get("inflight")
        gone = wait_until(lambda: not running(pid), STOP_GRACEFUL_S, sleep=self.sleep)
        how = "exited cleanly"
        if not gone:
            self.kill_tree(campaign, pid)
            gone = wait_until(lambda: not running(pid),
                              max(1.0, STOP_BUDGET_S - (time.monotonic() - started)), sleep=self.sleep)
            how = "was killed (it did not exit within 40 s)"
        took = time.monotonic() - started
        if not gone:
            return 1, f"the scheduler (pid {pid}) is STILL RUNNING after {took:.0f} s", change
        end_dead_group(campaign, out=self.out, end=self.end)  # workers left in the group after a kill
        return 0, (f"the scheduler {how} after {took:.1f} s; in-flight trainings discarded"
                   + (f" ({inflight})" if inflight is not None else "")
                   + ": they rerun from their start on resume"), change

    def stop(self, campaign) -> int:
        report = self.reporter(campaign)
        code, words, (before, after, changed) = self._stop_one(campaign, intent_mod.STOPPED_BY_OWNER, "stop")
        self._finish(campaign, report, "stop", before, after, changed, words)
        return code

    # OA mode ----------------------------------------------------------------------------------------

    def stop_oa(self, campaigns) -> int:
        report = self.reporter(campaigns[0] if campaigns else None)
        code = 0
        config_path = local_config_path(self.args, campaigns[0] if campaigns else None)
        try:
            machine = localcfg.read_raw(config_path).get("machine_id")
        except Exception:  # noqa: BLE001 -- an unreadable file names no machine
            machine = None
        if machine == "lab":
            # F8b (B2): OA mode is for the laptops. On the lab it would end every EvoDevo process,
            # the a2-production campaign included.
            self.out("REFUSED: stop-oa is for the laptops; the lab never needs OA mode (it would end the lab's "
                     "other campaigns). Use ctl stop --campaign-id ID for one Amendment 3 campaign.")
            return 2
        initial = self.table()
        if initial is None:
            self.out("NOT SAFE FOR OA: the process list cannot be read")
            return 1
        everything = list({c.dir: c for c in [*a3_campaigns(output_root(self.args.output_root)), *campaigns]}.values())
        campaigns = [c for c in everything if c.status not in TERMINAL or scheduler_pid(c, table=initial)]
        live = [c for c in everything if scheduler_pid(c, table=initial)]
        foreign = foreign_campaign_processes(
            initial, {scheduler_pid(c, table=initial) for c in live}, {g for g in (_pid_file(c) for c in live) if g},
            exclude=process_ancestors(initial, os.getpid()), scope=self.scope, alive=running)
        if foreign:
            listing = "; ".join(f"{pid} {command[:100]}" for pid, command in foreign)
            self.out(f"REFUSED: a campaign that is not an Amendment 3 campaign of this machine is running "
                     f"({listing}). stop-oa ends nothing while it runs; stop it with its own launcher first.")
            report.event(None, "stop-oa: REFUSED (another campaign is running)", [listing], priority="high",
                         by=intent_mod.who("ctl"), reason=getattr(self.args, "reason", None))
            return 2
        groups = [g for g in (_pid_file(c) for c in everything) if g]
        initial_ours = our_processes(initial, exclude=process_ancestors(initial, os.getpid()),
                                    groups=groups, scope=self.scope, campaigns=everything)
        watchdog_count = len([pid for pid, (command, _w) in initial_ours.items() if WATCHDOG.search(command)])
        for campaign in campaigns:
            one, words, (before, after, changed) = self._stop_one(campaign, intent_mod.STOPPED_OA, "stop-oa")
            code = max(code, one)
            self.out(f"{campaign.id}: {intent_mod.describe(after or before)} - {words}")
        # Every A3 campaign's own tmux session (POSIX launchers), finished ones too: its
        # watchdog and status windows are EvoDevo loops.
        sessions = {c.dir: c for c in [*a3_campaigns(output_root(self.args.output_root)), *campaigns]}
        for campaign in sessions.values():
            tmux_cleanup(campaign.launch, campaign.id)
        extra = [pid for pid in (bridge_pid(),) if pid]
        table = self.table()
        if table is None:
            self.out("NOT SAFE FOR OA: the process list cannot be read")
            report.event(None, "stop-oa: NOT SAFE (process list unreadable)", priority="high")
            return 1
        mine = process_ancestors(table, os.getpid())
        found = our_processes(table, exclude=mine, groups=groups, extra_pids=extra, scope=self.scope, campaigns=everything)
        self.out(f"watchdog loops: {watchdog_count} stopped" if watchdog_count else "watchdog loops: none running")
        task = bridge_task("end", run=self.run) if not extra else None
        self.out(task or f"temperature bridge: {'stopped (pid ' + str(extra[0]) + ')' if extra else 'not running'}")
        # F8b (S2): the bridge task runs as SYSTEM, whose command line a non-elevated process list cannot
        # see; ask the Task Scheduler whether it is still running instead of trusting /End.
        bridge_still = bridge_task_running(run=self.run, sleep=self.sleep)
        if found:
            self.out(f"ending {len(found)} EvoDevo process(es): "
                     + "; ".join(f"{pid} ({why})" for pid, (_c, why) in sorted(found.items())))
            self.end(sorted(found))
        table = self.table()
        if table is None:
            self.out("NOT SAFE FOR OA: the final process list cannot be read")
            return 1
        left = our_processes(table, exclude=process_ancestors(table, os.getpid()), groups=groups,
                             extra_pids=extra, scope=self.scope, campaigns=everything)
        left = {pid: value for pid, value in left.items() if running(pid)}
        if bridge_still:
            left[0] = (f"scheduled task '{BRIDGE_TASK}' (temperature bridge, runs as SYSTEM)",
                       "the task is still running")
        if left:
            listing = "; ".join(f"{pid} {command[:80]}" for pid, (command, _w) in sorted(left.items()))
            self.out(f"NOT SAFE FOR OA: {len(left)} EvoDevo process(es) still running: {listing}")
            report.event(None, "stop-oa: NOT SAFE", [listing], priority="high", by=intent_mod.who("ctl"),
                         reason=getattr(self.args, "reason", None))
            return 1
        self.out("SAFE FOR OA: no EvoDevo processes running")
        for campaign in campaigns:
            report.event(campaign, "stop-oa: STOPPED_OA, SAFE FOR OA", ["no EvoDevo processes running",
                         "resume with: ctl resume-after-oa"], by=intent_mod.who("ctl"),
                         reason=getattr(self.args, "reason", None))
            # The watchdog is gone now: this heartbeat is the fleet check's last word until resume-after-oa.
            report.heartbeat(campaign, alive=False)
        if not campaigns:
            report.event(None, "stop-oa: SAFE FOR OA (no campaign was running)")
        return code

    def resume_after_oa(self, campaigns) -> int:
        code = 0
        for campaign in campaigns:
            record = intent_mod.read(campaign.dir)
            if campaign.status in TERMINAL and not later_work(campaign):
                self.out(f"{campaign.id}: {campaign.status}; not relaunched")
                continue
            if campaign.manifest.get("cpu_timeout_pending"):
                self.out(f"{campaign.id}: CPU-time limit reached; inspect the host and resume explicitly")
                continue
            if scheduler_pid(campaign):
                self.out(f"{campaign.id}: scheduler already running (unchanged)")
                continue
            if record and record["intent"] not in (intent_mod.STOPPED_OA,) and not self.args.campaign_id:
                self.out(f"{campaign.id}: intent {record['intent']}, not stopped for an OA; left alone "
                         "(name it with --campaign-id to relaunch it anyway)")
                continue
            report = self.reporter(campaign)
            suffix, gap = self._gap(campaign, record)
            before, after, changed = set_intent(campaign, "resume-after-oa", self.args, intent=intent_mod.RUNNING)
            ok = relaunch(campaign, out=self.out, start=self.start, wait_s=self.relaunch_wait_s)
            if ok and not platform_base.is_windows():
                self.out(start_bridge(local_config_path(self.args, campaign), start=self.start, run=self.run))
            code = max(code, 0 if ok else 1)
            self._finish(campaign, report, "resume-after-oa", before, after, changed,
                         "relaunched with resume" if ok else "relaunch FAILED (see the launcher log)", [gap], suffix)
        return code

    # auto-resume ------------------------------------------------------------------------------------

    def autoresume(self, campaigns) -> int:
        now = self.clock()
        code = 0
        for campaign in campaigns:
            record, readable = intent_mod.read_checked(campaign.dir)
            if not readable:
                self.out(f"{campaign.id}: intent is unreadable; try again on the next scheduled check")
                continue
            if campaign.manifest.get("cpu_timeout_pending"):
                self.out(f"{campaign.id}: CPU-time limit reached; inspect the host and resume explicitly")
                continue
            pid = scheduler_pid(campaign)
            attempts = recent_attempts(campaign, now)
            # F8b (S12): DRAINED at one cutoff with a later unit (E4) still to start is not finished.
            status = "running" if campaign.status == "DRAINED" and later_work(campaign, now) else campaign.status
            action, why = autoresume_decision(record, status, bool(pid), now, attempts)
            self.out(f"{campaign.id}: {action} ({why})")
            if action in ("nothing", "report"):
                continue
            report = self.reporter(campaign)
            if action == "gave_up":
                if not (platform_files.read_json(campaign.dir / AUTORESUME_FILE, {}) or {}).get("gave_up_at"):
                    note_attempt(campaign, now, gave_up=True)
                    report.event(campaign, "auto-resume GAVE UP", [why, "fix the cause, then: ctl resume"],
                                 priority="high", by=intent_mod.who("autoresume"))
                continue
            if action == "unfreeze":
                before, after, changed = intent_mod.update(
                    campaign.dir, intent=intent_mod.RUNNING, by=intent_mod.who("autoresume"), command="autoresume",
                    reason=why, only_from=(intent_mod.FROZEN,))
                report.event(campaign, "auto-resume: freeze ended, RUNNING", [why], by=intent_mod.who("autoresume"))
                report.heartbeat(campaign)
                continue
            note_attempt(campaign, now)
            gap_s, gap_words = resume_gap(campaign, record, now)
            intent_mod.update(campaign.dir, intent=intent_mod.RUNNING, by=intent_mod.who("autoresume"),
                              command="autoresume", reason=why,
                              only_from=(intent_mod.RUNNING, intent_mod.CRASHED, intent_mod.FROZEN))
            # OPS: the lab's power caps need root. Without it the campaign still resumes, uncapped (the heat
            # governor watches it), and a HIGH alert names the command that puts the caps back.
            launch = dict(campaign.launch)
            uncapped = needs_root(launch) and not root_available(launch, self.run)
            try:
                ok = relaunch(campaign, out=self.out, start=self.start, wait_s=self.relaunch_wait_s,
                              without_caps=uncapped)
            except CtlError as exc:
                ok = False
                self.out(str(exc))
            code = max(code, 0 if ok else 1)
            caps = []
            if uncapped and ok:
                caps = ["the CPU runs without its power caps (they need root). To put them on now, without "
                        "interrupting anything, run:", caps_command(launch, scheduler_pid(campaign))]
            elif uncapped:
                capped, _env = relaunch_command(launch)
                caps = ["no root for the power caps. To relaunch it by hand, run:",
                        f"cd {shlex.quote(str(launch.get('repo_root') or REPO_ROOT))} && "
                        + shlex.join(["sudo", *capped[2:]])]
            for line in caps:
                self.out(line)
            report.event(campaign, ("auto-resume: relaunched" if ok else "auto-resume: relaunch FAILED")
                         + (" WITHOUT POWER CAPS" if ok and uncapped else "")
                         + (f" (after {plain_duration(gap_s)})" if ok and gap_s is not None else ""),
                         [*caps, why, f"gap: {gap_words}", f"attempt {attempts + 1} of {AUTORESUME_MAX_ATTEMPTS} within "
                               f"{plain_duration(AUTORESUME_WINDOW_S)}"],
                         priority="default" if ok and not uncapped else "high", by=intent_mod.who("autoresume"))
            report.heartbeat(campaign)
        return code


    def flush_outboxes(self, campaigns) -> None:
        """OPS: retry messages that no watchdog will (ctl's own, and those of a campaign that is not running)."""
        places = [(output_root(self.args.output_root) / ".ntfy", None)]
        places += [(campaign.dir, campaign) for campaign in campaigns if not scheduler_pid(campaign)]
        for directory, campaign in places:
            if not (directory / ntfy.OUTBOX_FILE).is_file():
                continue
            config = load_config(local_config_path(self.args, campaign))
            courier = ntfy.Courier(lambda: localcfg.ntfy_target(config), directory, source="ctl",
                                   shared=output_root(self.args.output_root) / ".ntfy", publish=self.publish,
                                   clock=self.clock)
            for message, delivery in courier.flush():
                self.out(f"outbox: {message['title']}: " + ("delivered" if delivery.ok else f"failed ({delivery.cause})"))


def later_work(campaign: Campaign, now: float | None = None) -> bool:
    """F8b (S12): a DRAINED v2 campaign whose later unit (lab E4, cutoff 12-19) may still start."""
    if campaign.status != "DRAINED":
        return False
    from .a3_units_runtime import later_cutoff_pending
    return later_cutoff_pending(campaign.manifest, time.time() if now is None else now)


def recent_attempts(campaign: Campaign, now: float) -> int:
    record = platform_files.read_json(campaign.dir / AUTORESUME_FILE, {}) or {}
    return len([t for t in record.get("attempts", []) if now - float(t) < AUTORESUME_WINDOW_S])


def note_attempt(campaign: Campaign, now: float, gave_up=False) -> None:
    path = campaign.dir / AUTORESUME_FILE
    record = platform_files.read_json(path, {}) or {}
    attempts = [t for t in record.get("attempts", []) if now - float(t) < AUTORESUME_WINDOW_S]
    if not gave_up:
        attempts.append(now)
    record = {"attempts": attempts, "last_at": now, **({"gave_up_at": now} if gave_up else {})}
    platform_files.atomic_write_text(path, json.dumps(record, indent=2, sort_keys=True) + "\n")


def autoresume_decision(record, manifest_status, alive: bool, now: float, recent: int = 0):
    """What the auto-resume task does for one campaign -> (action, why).

    action: "nothing", "relaunch", "unfreeze" (scheduler running, freeze
    expired), or "gave_up" (AUTORESUME_MAX_ATTEMPTS relaunches within
    AUTORESUME_WINDOW_S did not keep it running)."""
    if manifest_status in TERMINAL:
        return "nothing", f"campaign {manifest_status}"
    current = (record or {}).get("intent")
    if current is None:
        return "nothing", "no intent recorded (not launched with F3 run control)"
    if current in intent_mod.STOPS:
        return "nothing", f"{current}: {intent_mod.PLAIN[current]}; the fleet check reports it"
    if current == intent_mod.DRAINED_BY_OWNER:
        return "nothing", "DRAINED_BY_OWNER: drained by the owner; the fleet check reports it"
    if current == intent_mod.FROZEN:
        if not intent_mod.frozen_expired(record, now):
            return "nothing", ("frozen until " + intent_mod.when(record["until"]) if record.get("until") is not None
                               else "frozen with no end set (ctl resume ends it)")
        if alive:
            return "unfreeze", "the freeze ran out; the running scheduler resumes"
        action, why = "relaunch", "the freeze ran out and the scheduler is not running"
    elif current == intent_mod.CRASHED:
        if alive:
            return "nothing", "CRASHED recorded, but a scheduler is running"
        action, why = "relaunch", "the scheduler crashed"
    else:  # RUNNING
        if alive:
            return "nothing", "running"
        action, why = "relaunch", "intent RUNNING but the scheduler is gone"
    if recent >= AUTORESUME_MAX_ATTEMPTS:
        return "gave_up", (f"{why}; already relaunched {recent} times in the last "
                           f"{plain_duration(AUTORESUME_WINDOW_S)}")
    return action, why


# --- CLI ----------------------------------------------------------------------------------------------

COMMANDS = ("status", "freeze", "resume", "drain", "stop", "stop-oa", "resume-after-oa", "light", "normal",
            "autoresume")
# F6: handled before parsing (see main); listed for the help text. F10: backup (evodevo.campaign.backup).
PASS_THROUGH = ("export-decisions", "backup")


def build_parser():
    parser = argparse.ArgumentParser(prog="python -m evodevo.campaign.ctl", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        command = sub.add_parser(name)
        command.add_argument("--campaign-id")
        command.add_argument("--output-root", default="results/campaign",
                             help="relative to the repository (default results/campaign)")
        command.add_argument("--local-config", help="default: the one the campaign was launched with")
        command.add_argument("--reason", help="why (recorded and sent with the notification)")
        if name == "freeze":
            command.add_argument("--for", dest="for_", metavar="DURATION",
                                 help="resume by itself after this long (90m, 2h, 1h30m, 1d)")
        if name == "light":
            command.add_argument("--workers", type=int, help="active worker cap (default: half the workers)")
        if name == "drain":
            command.add_argument("--wait", type=float, default=0.0, metavar="SEC",
                                 help="wait up to SEC seconds for the scheduler to exit")
        if name == "autoresume":
            command.add_argument("--cron", action="store_true",
                                 help="run by cron (ctl install-autoresume): date each run in the log, and retry "
                                      "undelivered messages")
    install = sub.add_parser("install-autoresume", help="OPS, Linux and WSL: run autoresume from this user's crontab, "
                                                        "at boot and every 30 min")
    install.add_argument("--uninstall", action="store_true", help="remove those entries")
    install.add_argument("--output-root", default="results/campaign")
    install.add_argument("--local-config", help="default: the one each campaign was launched with")
    return parser


def install_autoresume(args, *, run=subprocess.run, kind=None, python=None) -> int:
    from . import cron
    kind = kind or platform_base.kind()
    if kind not in ("linux", "wsl"):
        print("refused: install-autoresume is for Linux and WSL"
              + (" (on Windows scripts\\win\\install.ps1 registers the 'EvoDevo autoresume' task)"
                 if kind == "windows" else ""), file=sys.stderr)
        return 2
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("refused: run it as the user who runs the campaigns, not as root", file=sys.stderr)
        return 2
    root = output_root(args.output_root)
    local = os.path.abspath(args.local_config) if args.local_config else None
    try:
        return cron.install(repo=REPO_ROOT, python=python or sys.executable, output_root=root, local_config=local,
                            log=platform_paths.log_dir("_machine") / "autoresume.log", uninstall=args.uninstall, run=run)
    except cron.CronError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


def main(argv=None, **controller_options) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] == ["backup"]:
        # F10: `ctl backup` (scripts\win\backup.ps1, the "EvoDevo backup" task, the "Backup now" shortcut).
        from . import backup
        return backup.main(raw[1:])
    if raw[:1] == ["export-decisions"]:
        # F6: `ctl export-decisions` (and `evodevo.ps1 ctl export-decisions`) is
        # `python -m evodevo.extension amend3 export-decisions`.
        from evodevo.extension.amend3 import main as amend3_main
        return amend3_main(raw)
    args = build_parser().parse_args(argv)
    if args.command == "install-autoresume":
        return install_autoresume(args, run=controller_options.get("run", subprocess.run))
    for name in ("for_", "workers", "wait"):
        if not hasattr(args, name):
            setattr(args, name, None if name != "wait" else 0.0)
    controller = Controller(args, **controller_options)
    try:
        if args.command in ("stop-oa", "resume-after-oa", "autoresume"):
            root = output_root(args.output_root)
            if args.campaign_id:
                campaigns = [resolve_campaign(args)]
            elif args.command == "stop-oa":
                campaigns = a3_campaigns(root)
            else:
                campaigns = [c for c in a3_campaigns(root) if c.status not in TERMINAL or later_work(c)]
            if args.command != "autoresume":
                return {"stop-oa": controller.stop_oa,
                        "resume-after-oa": controller.resume_after_oa}[args.command](campaigns)
            root.mkdir(parents=True, exist_ok=True)
            lock = root / ".ctl-autoresume.lock"
            fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                if not platform_files.try_lock_exclusive(fd):
                    print("another auto-resume run holds the lock; nothing done")
                    return 0
                if not args.cron:
                    return controller.autoresume(campaigns)
                print(f"--- {time.strftime('%Y-%m-%d %H:%M:%S %z')} auto-resume, {len(campaigns)} unfinished campaign(s)",
                      flush=True)
                try:
                    return controller.autoresume(campaigns)
                finally:
                    try:
                        controller.flush_outboxes(campaigns)
                    except Exception as exc:  # noqa: BLE001 -- never the reason auto-resume fails
                        print(f"outbox not retried: {type(exc).__name__}: {exc}")
            finally:
                os.close(fd)
        campaign = resolve_campaign(args)
        return getattr(controller, args.command.replace("-", "_"))(campaign)
    except CtlError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
