"""Portable machine probes (platform, heat, disk, cores, processes), standard library only.

Used by the scheduler's event stream and by the watchdog, which must not
import psutil, numpy or PyYAML.

Heat, per platform (Amendment 3 I5 item 3):

- Linux: CPU package temperature, alert at >= 95 C. Read from the kernel's
  hwmon files (the source ``sensors`` itself reads: coretemp "Package id 0",
  or AMD k10temp "Tctl"), falling back to ``sensors -j``.
- macOS: ``pmset -g therm``; hot when it reports a ``CPU_Speed_Limit`` below 100.
  Apple silicon exposes no package temperature without root.
- WSL: no sensors reach the guest; reported as "not available", never alerted.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys

HOT_C = 95.0


def platform_kind() -> str:
    """"macos", "wsl", "linux" or "other"."""
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        for path in ("/proc/sys/kernel/osrelease", "/proc/version"):
            try:
                with open(path, encoding="ascii", errors="replace") as handle:
                    if "microsoft" in handle.read().lower():
                        return "wsl"
            except OSError:
                continue
        return "linux"
    return "other"


def _hwmon_package_c(root="/sys/class/hwmon"):
    for directory in sorted(glob.glob(os.path.join(root, "hwmon*"))):
        try:
            with open(os.path.join(directory, "name"), encoding="ascii") as handle:
                name = handle.read().strip()
        except OSError:
            continue
        if name not in ("coretemp", "k10temp", "zenpower"):
            continue
        for label_path in sorted(glob.glob(os.path.join(directory, "temp*_label"))):
            try:
                with open(label_path, encoding="ascii") as handle:
                    label = handle.read().strip()
                if label.startswith("Package id") or label in ("Tctl", "Tdie"):
                    with open(label_path.replace("_label", "_input"), encoding="ascii") as handle:
                        return int(handle.read().strip()) / 1000.0, f"hwmon:{name}:{label}"
            except (OSError, ValueError):
                continue
    return None


def _sensors_package_c(runner=subprocess.run):
    if shutil.which("sensors") is None and runner is subprocess.run:
        return None
    try:
        result = runner(["sensors", "-j"], capture_output=True, text=True, timeout=10)
        data = json.loads(result.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    for chip, readings in sorted(data.items()):
        if not isinstance(readings, dict):
            continue
        for label, values in readings.items():
            if not isinstance(values, dict):
                continue
            if label.startswith("Package id") or label in ("Tctl", "Tdie"):
                for key, value in values.items():
                    if key.endswith("_input") and isinstance(value, (int, float)):
                        return float(value), f"sensors:{chip}:{label}"
    return None


def parse_pmset_therm(text: str):
    """CPU speed limit in percent from ``pmset -g therm`` (100 when none is recorded)."""
    match = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", text or "")
    return int(match.group(1)) if match else 100


def read_heat(kind=None, *, runner=subprocess.run, hwmon_root="/sys/class/hwmon") -> dict:
    """{"available", "hot", "temperature_c"?, "cpu_speed_limit"?, "source"?, "reason"?}. Never raises."""
    kind = kind or platform_kind()
    try:
        if kind == "wsl":
            return {"available": False, "hot": False, "reason": "not available (WSL)"}
        if kind == "macos":
            result = runner(["pmset", "-g", "therm"], capture_output=True, text=True, timeout=10)
            limit = parse_pmset_therm(result.stdout)
            return {"available": True, "hot": limit < 100, "cpu_speed_limit": limit, "source": "pmset -g therm"}
        if kind == "linux":
            found = _hwmon_package_c(hwmon_root) or _sensors_package_c(runner)
            if found is None:
                return {"available": False, "hot": False, "reason": "no package temperature sensor"}
            value, source = found
            return {"available": True, "hot": value >= HOT_C, "temperature_c": round(value, 1), "source": source}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"available": False, "hot": False, "reason": f"{type(exc).__name__}: {exc}"}
    return {"available": False, "hot": False, "reason": f"unsupported platform {kind}"}


def heat_text(heat: dict) -> str:
    if not heat.get("available"):
        return heat.get("reason") or "not available"
    if "temperature_c" in heat:
        return f"{heat['temperature_c']:.0f} °C package"
    if "cpu_speed_limit" in heat:
        return f"CPU speed limit {heat['cpu_speed_limit']}%"
    return "available"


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
    kind = kind or platform_kind()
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


def pid_alive(pid) -> bool | None:
    """True/False, or None when ``pid`` is not a usable number."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 1:
        return None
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
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
