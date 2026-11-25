"""Which platform this process runs on (Amendment 3, F2). Standard library only.

Every other module of :mod:`evodevo.platform` asks :func:`is_windows` at call
time, never at import time, so tests can exercise the Windows branches on
Linux or macOS by monkeypatching this one function (and the ctypes calls in
:mod:`evodevo.platform.winapi`).
"""
from __future__ import annotations

import os
import sys


class PlatformError(RuntimeError):
    """An operation that this platform (or this installation) cannot perform."""


def is_windows() -> bool:
    return os.name == "nt"


def kind() -> str:
    """"windows", "macos", "wsl", "linux" or "other"."""
    if is_windows():
        return "windows"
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
