"""The platform layer of the campaign runtime (Amendment 3, F2).

One place for everything that differs between Linux, macOS and native Windows:

- :mod:`.process`: worker start method (spawn), process groups and Windows Job
  Objects, liveness, killing a whole tree, suspend/resume (psutil), priority
  (BELOW_NORMAL on Windows, nice 10 for low-priority POSIX workers), CPU time,
  detached start, graceful stop requests.
- :mod:`.files`: atomic, Windows-safe writes (temp file + ``os.replace`` with
  retries) and retrying reads; a portable non-blocking file lock.
- :mod:`.hashing`: content hashes with CRLF normalised to LF.
- :mod:`.system`: free disk, physical cores, battery state, process list.
- :mod:`.paths`: names of the state, heartbeat and log files.
- :mod:`.winapi`: the kernel32 calls (ctypes), loaded only on Windows.

Standard library only, so the watchdog (which must not import psutil, numpy
or PyYAML) and the worker bootstrap (which must not import numpy before
``configure_threading``) can use it. On Linux and macOS every function keeps
the behaviour the I5/I7 code had; the Windows branches are new.
"""
from __future__ import annotations

from .base import PlatformError, is_windows, kind

__all__ = ["PlatformError", "is_windows", "kind"]
