"""Portable machine probes (platform, heat, disk, cores, processes), standard library only.

Used by the scheduler's event stream and by the watchdog, which must not
import psutil, numpy or PyYAML.

Heat, per platform (Amendment 3 I5 item 3):

- Linux: CPU package temperature, alert at >= 95 C. Read from the kernel's
  hwmon files (the source ``sensors`` itself reads: coretemp "Package id 0",
  or AMD k10temp "Tctl"), falling back to ``sensors -j``.
- macOS: ``pmset -g therm``; hot when it reports a ``CPU_Speed_Limit`` below 100.
  Apple silicon exposes no package temperature without root.
- WSL: no sensors reach the guest; reported as "not available", never alerted
  (unless ``governor.sensors_file`` names the Windows bridge's file).
- Windows (F4): the temperature bridge (``scripts/win/evodevo_sensors.ps1``, an
  elevated scheduled task running LibreHardwareMonitorLib on the PawnIO driver)
  writes ``%ProgramData%\\EvoDevo\\sensors.json`` every 5 s; :func:`read_sensors_file`
  reads it. A missing, "unavailable" or stale file is "not available".

Liveness, disk, cores and the platform kind live in :mod:`evodevo.platform`
(F2), which this module re-exports so the watchdog and the event stream keep
their imports; their Linux and macOS behaviour is unchanged.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import time

from evodevo.platform import base as _platform
from evodevo.platform.process import group_alive, pid_alive  # noqa: F401 (re-exported)
from evodevo.platform.system import disk_free_gb, physical_cores  # noqa: F401 (re-exported)

HOT_C = 95.0
SENSORS_FORMAT = "evodevo-sensors-v1"
SENSORS_MAX_AGE_S = 30.0


def platform_kind() -> str:
    """"windows", "macos", "wsl", "linux" or "other"."""
    return _platform.kind()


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


def default_sensors_file() -> str:
    """Where the Windows temperature bridge writes: %ProgramData%\\EvoDevo\\sensors.json."""
    return os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "EvoDevo", "sensors.json")


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:  # NaN
        return None
    return float(value)


def read_sensors_file(path=None, *, now=None, max_age_s=SENSORS_MAX_AGE_S) -> dict:
    """F4: the bridge's sensors.json as a heat reading. Never raises.

    Available only when the file parses, has format evodevo-sensors-v1, status
    "ok", a temperature, and a timestamp within ``max_age_s`` of now. The
    temperature is the CPU package sensor (Intel "CPU Package", AMD
    "Core (Tctl/Tdie)"), else the hottest core."""
    path = path or default_sensors_file()
    now = time.time() if now is None else now
    try:
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {"available": False, "hot": False, "reason": f"no reading: {path} does not exist "
                "(temperature bridge not running)"}
    except (OSError, ValueError) as exc:
        return {"available": False, "hot": False, "reason": f"no reading: {path} unreadable ({type(exc).__name__})"}
    if not isinstance(data, dict) or data.get("format") != SENSORS_FORMAT:
        return {"available": False, "hot": False, "reason": f"no reading: {path} is not {SENSORS_FORMAT}"}
    stamp = _number(data.get("ts"))
    if stamp is None:
        return {"available": False, "hot": False, "reason": "no reading: sensors.json has no timestamp"}
    age = now - stamp
    if data.get("status") != "ok":
        return {"available": False, "hot": False, "age_s": age,
                "reason": f"bridge reports unavailable: {data.get('reason') or 'no reason given'}"}
    if abs(age) > max_age_s:
        return {"available": False, "hot": False, "age_s": age,
                "reason": f"no reading: sensors.json is {age:.0f} s old (limit {max_age_s:g} s)"}
    package, core = _number(data.get("package_c")), _number(data.get("hottest_core_c"))
    value = package if package is not None else core
    if value is None:
        return {"available": False, "hot": False, "age_s": age, "reason": "no reading: sensors.json has no temperature"}
    sensor = data.get("package_sensor") if package is not None else data.get("hottest_core_sensor")
    result = {"available": True, "hot": value >= HOT_C, "temperature_c": round(value, 1),
              "source": f"sensors.json:{sensor or 'cpu'}", "age_s": age}
    if core is not None:
        result["hottest_core_c"] = round(core, 1)
    return result


def read_heat(kind=None, *, runner=subprocess.run, hwmon_root="/sys/class/hwmon", sensors_file=None) -> dict:
    """{"available", "hot", "temperature_c"?, "cpu_speed_limit"?, "source"?, "reason"?}. Never raises."""
    kind = kind or platform_kind()
    try:
        if kind == "wsl":
            if sensors_file:  # OPS: only a file the owner configured (a Windows-side bridge under /mnt/c)
                return read_sensors_file(sensors_file)
            return {"available": False, "hot": False, "reason": "not available (WSL)"}
        if kind == "windows":
            return read_sensors_file(sensors_file)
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
