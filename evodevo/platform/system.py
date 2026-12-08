"""Machine facts: free disk, physical cores, battery, free RAM, process list (Amendment 3, F2, F4). Stdlib only.

``disk_free_gb`` and the Linux/macOS branch of ``physical_cores`` are the I5
implementations from ``evodevo.campaign.machine``, moved here unchanged;
``machine`` re-exports them.
"""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess

from . import base, winapi


def disk_free_gb(path) -> float | None:
    """Free space at ``path`` (or its nearest existing ancestor), in GB (1e9 bytes)."""
    path = os.path.abspath(str(path))
    while not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    try:
        return shutil.disk_usage(path).free / 1e9
    except OSError:
        return None


def physical_cores(kind=None) -> int:
    """Physical core count (falls back to the logical count)."""
    kind = kind or base.kind()
    if kind == "windows":
        try:
            count = winapi.physical_core_count()
            if count > 0:
                return count
        except (OSError, base.PlatformError):
            pass
    if kind == "macos":
        try:
            return int(subprocess.run(["sysctl", "-n", "hw.physicalcpu"], capture_output=True,
                                      text=True, timeout=10).stdout.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if kind in ("linux", "wsl"):
        cores, physical, core = set(), None, None
        try:
            with open("/proc/cpuinfo", encoding="ascii", errors="replace") as handle:
                for line in handle:
                    if line.startswith("physical id"):
                        physical = line.split(":", 1)[1].strip()
                    elif line.startswith("core id"):
                        core = line.split(":", 1)[1].strip()
                    elif not line.strip():
                        if core is not None:
                            cores.add((physical, core))
                        physical = core = None
            if core is not None:
                cores.add((physical, core))
        except OSError:
            pass
        if cores:
            return len(cores)
    return os.cpu_count() or 1


# --- battery ----------------------------------------------------------------------------------

def _no_battery(source, reason="no battery"):
    return {"present": False, "percent": None, "plugged": None, "seconds_left": None,
            "source": source, "reason": reason}


def battery_from_windows(status: dict) -> dict:
    if status.get("battery_flag") in (128, 255) and status.get("percent") == 255:
        return _no_battery("GetSystemPowerStatus")
    percent = status.get("percent")
    ac_line = status.get("ac_line")
    return {"present": status.get("battery_flag") != 128,
            "percent": None if percent in (None, 255) else float(percent),
            "plugged": None if ac_line not in (0, 1) else bool(ac_line),
            "seconds_left": status.get("seconds_left"), "source": "GetSystemPowerStatus"}


def battery_from_sysfs(root="/sys/class/power_supply") -> dict:
    def read(path):
        try:
            with open(path, encoding="ascii", errors="replace") as handle:
                return handle.read().strip()
        except OSError:
            return None
    batteries = [d for d in sorted(glob.glob(os.path.join(root, "*")))
                 if read(os.path.join(d, "type")) == "Battery"]
    if not batteries:
        return _no_battery("sysfs")
    capacity = read(os.path.join(batteries[0], "capacity"))
    plugged = None
    for supply in sorted(glob.glob(os.path.join(root, "*"))):
        if read(os.path.join(supply, "type")) == "Mains":
            online = read(os.path.join(supply, "online"))
            if online in ("0", "1"):
                plugged = bool(plugged) or online == "1"
    if plugged is None:
        status = read(os.path.join(batteries[0], "status"))
        plugged = None if status is None else status in ("Charging", "Full", "Not charging")
    return {"present": True, "percent": float(capacity) if capacity and capacity.isdigit() else None,
            "plugged": plugged, "seconds_left": None, "source": "sysfs"}


def parse_pmset_batt(text: str) -> dict:
    if not text or "InternalBattery" not in text:
        return _no_battery("pmset -g batt")
    percent = re.search(r"(\d+)%", text)
    return {"present": True, "percent": float(percent.group(1)) if percent else None,
            "plugged": "AC Power" in text, "seconds_left": None, "source": "pmset -g batt"}


def battery(kind=None, *, runner=subprocess.run, sysfs_root="/sys/class/power_supply") -> dict:
    """{"present", "percent", "plugged", "seconds_left", "source"[, "reason"]}. Never raises."""
    kind = kind or base.kind()
    try:
        if kind == "windows":
            return battery_from_windows(winapi.power_status())
        if kind in ("linux", "wsl"):
            return battery_from_sysfs(sysfs_root)
        if kind == "macos":
            result = runner(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=10)
            return parse_pmset_batt(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError, base.PlatformError) as exc:
        return _no_battery(kind, f"{type(exc).__name__}: {exc}")
    return _no_battery(kind, f"unsupported platform {kind}")


# --- memory (F4) ------------------------------------------------------------------------------

def parse_meminfo(text: str) -> float | None:
    """GB available from /proc/meminfo: MemAvailable, else MemFree + Buffers + Cached."""
    values = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":") and parts[1].isdigit():
            values[parts[0][:-1]] = int(parts[1]) * 1024
    if "MemAvailable" in values:
        return values["MemAvailable"] / 1e9
    if "MemFree" in values:
        return (values["MemFree"] + values.get("Buffers", 0) + values.get("Cached", 0)) / 1e9
    return None


def parse_vm_stat(text: str) -> float | None:
    """GB available from macOS ``vm_stat``: free + inactive + speculative + purgeable pages."""
    size = re.search(r"page size of (\d+) bytes", text or "")
    if not size:
        return None
    pages = 0
    found = False
    for name in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
        match = re.search(rf"^{name}:\s+(\d+)\.?", text, re.MULTILINE)
        if match:
            pages += int(match.group(1))
            found = True
    return pages * int(size.group(1)) / 1e9 if found else None


def memory_available_gb(kind=None, *, runner=subprocess.run, meminfo="/proc/meminfo") -> float | None:
    """F4: physical memory available to new work, in GB (1e9 bytes); None when unknown. Never raises.

    Windows: GlobalMemoryStatusEx ``ullAvailPhys``. Linux: MemAvailable.
    macOS: free + inactive + speculative + purgeable pages from ``vm_stat``."""
    kind = kind or base.kind()
    try:
        if kind == "windows":
            return winapi.memory_status()["available"] / 1e9
        if kind in ("linux", "wsl"):
            with open(meminfo, encoding="ascii", errors="replace") as handle:
                return parse_meminfo(handle.read())
        if kind == "macos":
            result = runner(["vm_stat"], capture_output=True, text=True, timeout=10)
            return parse_vm_stat(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError, base.PlatformError):
        return None
    return None


# --- processes --------------------------------------------------------------------------------

def list_processes(*, runner=subprocess.run) -> list[tuple[int, str]] | None:
    """[(pid, command line)] of every process, or None when they cannot be listed.

    POSIX: ``ps -axo pid=,args=`` (as I5). Windows: psutil when installed, else
    PowerShell's Win32_Process (no bash, no ps)."""
    if not base.is_windows():
        try:
            output = runner(["ps", "-axwwo", "pid=,args="], capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        return _parse_pid_lines(output)
    try:
        import psutil  # noqa: PLC0415 -- optional
    except ImportError:
        psutil = None
    if psutil is not None:
        rows = []
        for process in psutil.process_iter(["pid", "cmdline"]):
            try:
                rows.append((int(process.info["pid"]), " ".join(process.info["cmdline"] or [])))
            except (psutil.Error, TypeError):
                continue
        return rows
    command = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }"]
    try:
        output = runner(command, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return _parse_pid_lines(output)


def list_process_table(*, runner=subprocess.run) -> list[dict] | None:
    """F3: [{pid, ppid, pgid, command}] of every process, or None when they cannot be listed.

    POSIX: ``ps -axwwo pid=,ppid=,pgid=,args=`` (``ww``: without a terminal, e.g. under cron, ps
    otherwise cuts each command at 80 columns and a running scheduler is not recognised). Windows: psutil, else
    PowerShell's Win32_Process; ``pgid`` is None there (the Job Object holds the tree)."""
    if not base.is_windows():
        try:
            output = runner(["ps", "-axwwo", "pid=,ppid=,pgid=,args="], capture_output=True, text=True,
                            timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        rows = []
        for line in (output or "").splitlines():
            parts = line.strip().split(None, 3)
            if len(parts) >= 3 and all(part.isdigit() for part in parts[:3]):
                rows.append({"pid": int(parts[0]), "ppid": int(parts[1]), "pgid": int(parts[2]),
                             "command": parts[3] if len(parts) > 3 else ""})
        return rows
    try:
        import psutil  # noqa: PLC0415 -- optional
    except ImportError:
        psutil = None
    if psutil is not None:
        rows = []
        for process in psutil.process_iter(["pid", "ppid", "cmdline"]):
            try:
                rows.append({"pid": int(process.info["pid"]), "ppid": int(process.info["ppid"] or 0), "pgid": None,
                             "command": " ".join(process.info["cmdline"] or [])})
            except (psutil.Error, TypeError):
                continue
        return rows
    command = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "Get-CimInstance Win32_Process | ForEach-Object "
               "{ \"$($_.ProcessId) $($_.ParentProcessId) $($_.CommandLine)\" }"]
    try:
        output = runner(command, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    rows = []
    for line in (output or "").splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            rows.append({"pid": int(parts[0]), "ppid": int(parts[1]), "pgid": None,
                         "command": parts[2] if len(parts) > 2 else ""})
    return rows


def boot_time(*, now=None, runner=subprocess.run) -> float | None:
    """F3: when this machine last booted (epoch seconds), or None when unknown.

    Linux: ``btime`` in /proc/stat. macOS: ``sysctl -n kern.boottime``.
    Windows: now minus GetTickCount64 (about a second of jitter)."""
    import time as _time
    now = _time.time() if now is None else now
    try:
        if base.is_windows():
            return now - winapi.uptime_seconds()
        if os.path.exists("/proc/stat"):
            with open("/proc/stat", encoding="ascii", errors="replace") as handle:
                for line in handle:
                    if line.startswith("btime "):
                        return float(line.split()[1])
            return None
        output = runner(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=10).stdout
        match = re.search(r"sec\s*=\s*(\d+)", output or "")
        return float(match.group(1)) if match else None
    except (OSError, ValueError, subprocess.SubprocessError, base.PlatformError):
        return None


def _parse_pid_lines(output: str) -> list[tuple[int, str]]:
    rows = []
    for line in (output or "").splitlines():
        parts = line.strip().split(None, 1)
        if parts and parts[0].isdigit():
            rows.append((int(parts[0]), parts[1] if len(parts) > 1 else ""))
    return rows
