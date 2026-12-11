"""Processes: workers, liveness, process trees, suspend/resume, priority, CPU time (Amendment 3, F2).

Standard library only at import time (psutil is imported lazily, only by
suspend/resume and as an optional CPU-time source), so the watchdog and the
worker bootstrap can use this module.

POSIX behaviour is the I5/I7 behaviour, moved here unchanged:

- workers start with ``multiprocessing`` *spawn* (as worker_pool always did);
- the scheduler's process group (``os.getpgrp``) is what ``scheduler.pgid``
  holds and what stop_campaign.sh signals;
- liveness is ``os.kill(pid, 0)`` / ``os.killpg(pgid, 0)``.

Windows (native, no WSL):

- **Process tree.** The scheduler puts itself into a Job Object with
  KILL_ON_JOB_CLOSE (:func:`contain_process_tree`). Every worker it spawns
  is born inside that job, so when the scheduler exits or is killed, Windows
  kills the whole tree; :func:`terminate_tree` kills the job by name.
  ``scheduler.pgid`` holds the scheduler's pid: with the job, "the
  scheduler is alive" is the same question as "the group is alive".
- **Liveness** is OpenProcess + GetExitCodeProcess. ``os.kill(pid, 0)``
  would send CTRL_C_EVENT (signal 0) on Windows.
- **Graceful stop.** Windows has no SIGINT for a detached process, so a stop
  is a ``stop.request`` file in the campaign directory, polled by the
  scheduler (:func:`watch_stop_requests`), which then takes the same path as
  SIGINT on POSIX (finish in-flight trainings within ``--grace-s``).
- **Priority** BELOW_NORMAL; **pinning** off (the launcher uses the
  ``unpinned`` CPU profile; ``sched_setaffinity`` does not exist there).
"""
from __future__ import annotations

import json
import multiprocessing
import os
import signal
import subprocess
import sys
import threading
import time

from . import base, files, paths, winapi

PRIORITIES = ("normal", "low")
POSIX_LOW_NICE = 10


def spawn_context():
    """The only start method the worker pool uses, on every platform (see worker_pool.py)."""
    return multiprocessing.get_context("spawn")


def process_group_id() -> int:
    """What ``scheduler.pgid`` and the heartbeat's ``pgid`` hold."""
    if base.is_windows():
        return os.getpid()
    return os.getpgrp()


def pid_alive(pid) -> bool | None:
    """True/False, or None when ``pid`` is not a usable number."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 1:
        return None
    if base.is_windows():
        return winapi.pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def group_alive(pgid) -> bool | None:
    try:
        pgid = int(pgid)
    except (TypeError, ValueError):
        return None
    if pgid <= 1:
        return None
    if base.is_windows():
        return winapi.pid_alive(pgid)
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return not _only_zombies(pgid)


def _only_zombies(pgid: int) -> bool:
    """OPS, Linux: every member of the group has exited and only waits to be reaped. tmux sometimes leaves a
    dead pane's shell like that, and the group of a scheduler that is gone would look alive. False elsewhere."""
    found = False
    try:
        pids = [name for name in os.listdir("/proc") if name.isdigit()]
    except OSError:
        return False
    for pid in pids:
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as handle:
                state, _ppid, group = handle.read().rpartition(")")[2].split()[:3]
        except (OSError, ValueError):
            continue
        if int(group) == pgid:
            if state not in ("Z", "X"):
                return False
            found = True
    return found


# --- process trees ------------------------------------------------------------------------------

_JOBS: list = []  # handles kept open for the life of the process (closing one kills the tree)


def job_name(campaign_id: str) -> str:
    return f"Local\\evodevo-campaign-{campaign_id}"


def contain_process_tree(name: str | None):
    """Windows: put this process into a new kill-on-close Job Object (children inherit it).

    Returns a record for the manifest, or None on POSIX, where nothing is done
    (the process group already holds the tree)."""
    if not base.is_windows():
        return None
    try:
        job = winapi.create_kill_on_close_job(name)
        winapi.assign_current_process(job)
    except (OSError, base.PlatformError) as exc:
        return {"kind": "job_object", "name": name, "applied": False, "reason": f"{type(exc).__name__}: {exc}"}
    _JOBS.append(job)
    return {"kind": "job_object", "name": name, "applied": True, "kill_on_close": True}


def terminate_tree(*, pid=None, pgid=None, job=None, sig=None) -> bool:
    """Kill a whole process tree at once. True when something was signalled.

    Windows: the named job (every process in it), else ``pid`` (its job, if
    any, then kills the rest). POSIX: ``sig`` (default SIGKILL) to ``pgid``."""
    if base.is_windows():
        if job and winapi.terminate_job(job):
            return True
        return bool(pid) and winapi.terminate_pid(int(pid))
    if pgid is None:
        return False
    try:
        os.killpg(int(pgid), signal.SIGKILL if sig is None else sig)
    except ProcessLookupError:
        return False
    return True


def _psutil():
    try:
        import psutil  # noqa: PLC0415 -- optional dependency, only for suspend/resume
    except ImportError:
        return None
    return psutil


def _tree(pid):
    psutil = _psutil()
    if psutil is None:
        raise base.PlatformError("suspend/resume needs psutil (pip install psutil==7.2.2)")
    root = psutil.Process(int(pid))
    return psutil, root, root.children(recursive=True)


def suspend_tree(pid) -> list[int]:
    """Suspend ``pid`` and all its descendants (psutil: SIGSTOP on POSIX, NtSuspendProcess on Windows).

    The parent is suspended first so it cannot start new children meanwhile."""
    psutil, root, children = _tree(pid)
    done = []
    for process in [root, *children]:
        try:
            process.suspend()
            done.append(process.pid)
        except psutil.NoSuchProcess:
            continue
    return done


def resume_tree(pid) -> list[int]:
    """Resume ``pid`` and its descendants (children first, then the parent)."""
    psutil, root, children = _tree(pid)
    done = []
    for process in [*children, root]:
        try:
            process.resume()
            done.append(process.pid)
        except psutil.NoSuchProcess:
            continue
    return done


# --- F3: suspend and resume single processes (freeze, worker cap) -------------------------------

def suspend_pid(pid) -> bool:
    """Suspend one process. True when it was suspended, False when it no longer exists.

    POSIX: SIGSTOP (no psutil needed; the kernel stops every thread, and the
    process accrues no CPU time while stopped). Windows: psutil's suspend
    (NtSuspendProcess), which F2's windows runtime check requires."""
    pid = int(pid)
    if base.is_windows():
        psutil = _psutil()
        if psutil is None:
            raise base.PlatformError("suspending a process on Windows needs psutil (pip install psutil==7.2.2)")
        try:
            psutil.Process(pid).suspend()
        except psutil.NoSuchProcess:
            return False
        return True
    try:
        os.kill(pid, signal.SIGSTOP)
    except ProcessLookupError:
        return False
    return True


def resume_pid(pid) -> bool:
    """Resume one suspended process (SIGCONT / psutil resume). False when it no longer exists."""
    pid = int(pid)
    if base.is_windows():
        psutil = _psutil()
        if psutil is None:
            raise base.PlatformError("resuming a process on Windows needs psutil (pip install psutil==7.2.2)")
        try:
            psutil.Process(pid).resume()
        except psutil.NoSuchProcess:
            return False
        return True
    try:
        os.kill(pid, signal.SIGCONT)
    except ProcessLookupError:
        return False
    return True


def process_state(pid, *, runner=subprocess.run) -> str | None:
    """"stopped", "running" (anything else alive) or None (gone or unreadable). POSIX only.

    Linux: /proc/PID/stat; macOS: ``ps -o stat=``. Used by tests and ``ctl status``."""
    try:
        pid = int(pid)
        stat = f"/proc/{pid}/stat"
        if os.path.exists(stat):
            with open(stat, encoding="ascii", errors="replace") as handle:
                code = handle.read().rsplit(")", 1)[1].split()[0]
        elif base.is_windows():
            return None
        else:
            code = runner(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True,
                          timeout=10).stdout.strip()[:1]
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    if not code or code == "Z":
        return None
    return "stopped" if code in ("T", "t") else "running"


# --- priority and CPU time ----------------------------------------------------------------------

def power_throttling_off(pid=None) -> str:
    """Windows (3.2a, LAB2-W2): opt a process (default: this one) out of power throttling (EcoQoS).

    Never raises: "off", "failed: ..." or "n/a" (not Windows). Timing only, never what a process computes."""
    if not base.is_windows():
        return "n/a"
    try:
        winapi.disable_power_throttling(pid)
        return "off"
    except Exception as exc:  # noqa: BLE001 -- best effort; never stops a worker or a launch
        return f"failed: {exc}"


def apply_priority(level: str) -> dict:
    """Lower this process's priority. "low": BELOW_NORMAL on Windows, nice 10 on POSIX.

    Never raises; the record says what happened. A process already niced
    beyond 10 is left alone."""
    if level not in PRIORITIES:
        raise ValueError(f"priority must be one of {PRIORITIES}, got {level!r}")
    if level == "normal":
        return {"level": "normal", "applied": False}
    try:
        if base.is_windows():
            winapi.set_current_priority_below_normal()
            power_throttling_off()  # 3.2a (LAB2-W2): else Windows 11 throttles a low-priority worker to ~0.4 core
            return {"level": "low", "applied": True, "windows_priority_class": "BELOW_NORMAL"}
        current = os.getpriority(os.PRIO_PROCESS, 0)
        if current < POSIX_LOW_NICE:
            os.setpriority(os.PRIO_PROCESS, 0, POSIX_LOW_NICE)
        return {"level": "low", "applied": True, "nice": max(current, POSIX_LOW_NICE)}
    except (OSError, base.PlatformError) as exc:
        return {"level": "low", "applied": False, "reason": f"{type(exc).__name__}: {exc}"}


def cpu_seconds(pid=None, *, runner=subprocess.run) -> float | None:
    """User plus system CPU seconds of ``pid`` (default: this process). None when unreadable.

    This process: ``os.times``. Another one: Windows GetProcessTimes; Linux
    /proc/PID/stat; otherwise psutil, then ``ps -o time=``."""
    if pid is None or int(pid) == os.getpid():
        times = os.times()
        return times.user + times.system
    pid = int(pid)
    try:
        if base.is_windows():
            return winapi.process_cpu_seconds(pid)
        stat = f"/proc/{pid}/stat"
        if os.path.exists(stat):
            with open(stat, encoding="ascii", errors="replace") as handle:
                fields = handle.read().rsplit(")", 1)[1].split()
            return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
        psutil = _psutil()
        if psutil is not None:
            try:
                times = psutil.Process(pid).cpu_times()
            except psutil.Error:
                return None
            return times.user + times.system
        text = runner(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True, timeout=10).stdout
        return parse_ps_time(text)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError, base.PlatformError):
        return None


def parse_ps_time(text: str) -> float | None:
    """``ps -o time=`` ([[dd-]hh:]mm:ss[.cc]) -> seconds."""
    text = (text or "").strip()
    if not text:
        return None
    days = 0
    if "-" in text:
        day_text, text = text.split("-", 1)
        days = int(day_text)
    seconds = 0.0
    for part in text.split(":"):
        seconds = seconds * 60 + float(part)
    return days * 86400 + seconds


def keep_awake() -> str | None:
    """Windows: block idle sleep while this process runs (SetThreadExecutionState). POSIX: None.

    (The POSIX launchers hold caffeinate or systemd-inhibit around the scheduler instead.)"""
    if not base.is_windows():
        return None
    try:
        winapi.keep_system_awake()
    except (OSError, base.PlatformError):
        return None
    return "SetThreadExecutionState"


# --- detached processes -------------------------------------------------------------------------

def windows_creation_flags(priority: str = "normal", *, breakaway: bool = True) -> int:
    flags = winapi.CREATE_NEW_PROCESS_GROUP | winapi.CREATE_NO_WINDOW
    if breakaway:
        flags |= winapi.CREATE_BREAKAWAY_FROM_JOB
    if priority == "low":
        flags |= winapi.BELOW_NORMAL_PRIORITY_CLASS
    return flags


def start_detached(argv, *, cwd, env=None, log_path, priority: str = "normal", popen=subprocess.Popen) -> int:
    """Start ``argv`` in the background, not tied to this console, output appended to ``log_path``.

    Windows: a new process group with a console of its own that has no window
    (CREATE_NO_WINDOW; the workers it spawns share that hidden console, so no
    window pops up), out of the caller's job when the job allows breakaway,
    so closing the terminal does not end it. POSIX: a new session. Returns the pid."""
    if priority not in PRIORITIES:
        raise ValueError(f"priority must be one of {PRIORITIES}, got {priority!r}")
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    with open(log_path, "ab") as log:
        kwargs = dict(cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                      close_fds=True)
        if base.is_windows():
            try:
                process = popen(list(argv), creationflags=windows_creation_flags(priority), **kwargs)
            except OSError as exc:
                if getattr(exc, "winerror", None) != winapi.ERROR_ACCESS_DENIED:
                    raise
                # The caller's job forbids breakaway; the child then stays in that job.
                process = popen(list(argv), creationflags=windows_creation_flags(priority, breakaway=False),
                                **kwargs)
            if priority == "low" and popen is subprocess.Popen:  # 3.2a (LAB2-W2): scheduler, watchdog (a real start)
                power_throttling_off(process.pid)
        else:
            process = popen(list(argv), start_new_session=True, **kwargs)
    return process.pid


# --- graceful stop requests (Windows) -----------------------------------------------------------

def request_stop(campaign_dir, *, reason: str = "") -> str:
    """Ask the scheduler of ``campaign_dir`` to stop gracefully (its SIGINT path). Returns the file."""
    path = os.path.join(os.fspath(campaign_dir), paths.STOP_REQUEST)
    files.atomic_write_text(path, json.dumps({"requested_at": time.time(), "by_pid": os.getpid(),
                                              "reason": reason}, sort_keys=True) + "\n")
    return path


def clear_stop_request(campaign_dir) -> bool:
    try:
        os.unlink(os.path.join(os.fspath(campaign_dir), paths.STOP_REQUEST))
    except FileNotFoundError:
        return False
    return True


def watch_stop_requests(campaign_dir, callback, *, interval_s: float = 2.0, enabled: bool | None = None):
    """Poll for ``stop.request`` and call ``callback()`` once it appears (the file is consumed).

    Started only on Windows by default (POSIX stops use signals); returns the
    daemon thread, or None when not enabled."""
    enabled = base.is_windows() if enabled is None else enabled
    if not enabled:
        return None
    path = os.path.join(os.fspath(campaign_dir), paths.STOP_REQUEST)

    def loop():
        while True:
            if os.path.exists(path):
                try:
                    os.replace(path, f"{path}.handled")
                except OSError:
                    pass
                try:
                    callback()
                except Exception:  # noqa: BLE001 -- the watcher must never die silently mid-campaign
                    print("stop request handler failed", file=sys.stderr, flush=True)
            time.sleep(interval_s)

    thread = threading.Thread(target=loop, name="evodevo-stop-request", daemon=True)
    thread.start()
    return thread
