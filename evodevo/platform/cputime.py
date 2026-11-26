"""CPU-time training timeouts (Amendment 3.1 change 6; F3). Standard library only.

A3 trainings are timed out on the CPU time their worker process has used,
never on wall-clock time. A frozen worker (SIGSTOP / NtSuspendProcess), a
machine that sleeps or has its lid closed, or a worker the OS gives little
CPU, uses no CPU time and is therefore never timed out for the time it was
not running.

:class:`CpuTimeout` is a watcher thread inside the worker. It reads the
process's own user+system CPU time (``os.times``, which is per process on
POSIX and on Windows) every ``interval_s`` seconds of wall time and, once the
task has used ``limit_s`` CPU seconds, raises :class:`CpuTimeLimitExceeded`
asynchronously in the training thread (``PyThreadState_SetAsyncExc``). The
exception surfaces the next time that thread runs Python bytecode, which is
also when a SIGALRM handler (the legacy wall-clock timeout) would have run.

The clock, the waiting and the raise are injectable, so the timing logic is
tested with a fake clock. Legacy plans keep ``signal.setitimer`` wall-clock
timeouts unchanged (worker_pool, ``timeout_clock="wall"``).
"""
from __future__ import annotations

import ctypes
import os
import threading


class CpuTimeLimitExceeded(TimeoutError):
    """Raised in the training thread when the task's CPU-time budget is used up."""


def process_cpu_seconds() -> float:
    times = os.times()
    return times.user + times.system


def raise_in_thread(thread_id: int, exc_type) -> int:
    """Schedule ``exc_type`` in thread ``thread_id`` (None clears a pending one). Returns the count."""
    return ctypes.pythonapi.PyThreadState_SetAsyncExc(
        ctypes.c_ulong(thread_id), ctypes.py_object(exc_type) if exc_type is not None else None)


class CpuTimeout:
    """Raise :class:`CpuTimeLimitExceeded` in a thread once the process has used ``limit_s`` CPU seconds.

    Use as a context manager around one training::

        with CpuTimeout(timeout_s) as watcher:
            result = train()
        # watcher.fired tells whether the limit was reached
    """

    def __init__(self, limit_s: float, *, cpu_clock=process_cpu_seconds, interval_s: float = 1.0,
                 thread_id: int | None = None, raiser=raise_in_thread, start_thread: bool = True):
        if limit_s is None or limit_s <= 0:
            raise ValueError(f"limit_s must be a positive number of CPU seconds, got {limit_s!r}")
        self.limit_s = float(limit_s)
        self.cpu_clock = cpu_clock
        self.interval_s = float(interval_s)
        self.thread_id = threading.get_ident() if thread_id is None else thread_id
        self.raiser = raiser
        self.start_thread = start_thread
        self.fired = False
        self.used_s = 0.0
        self._baseline = None
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._thread = None

    @property
    def message(self) -> str:
        return f"PPO task exceeded its CPU-time limit of {self.limit_s:g} s (CPU time, not wall-clock)"

    def start(self) -> "CpuTimeout":
        self._baseline = self.cpu_clock()
        if self.start_thread:
            self._thread = threading.Thread(target=self._run, name="evodevo-cpu-timeout", daemon=True)
            self._thread.start()
        return self

    def check(self) -> bool:
        """One look at the clock; True when the limit was reached (and the exception scheduled)."""
        with self._lock:
            if self._done.is_set() or self.fired:
                return self.fired
            self.used_s = self.cpu_clock() - self._baseline
            if self.used_s >= self.limit_s:
                self.fired = True
                self.raiser(self.thread_id, CpuTimeLimitExceeded)
        return self.fired

    def _run(self):
        while not self._done.wait(self.interval_s):
            if self.check():
                return

    def cancel(self) -> None:
        """Stop watching. A raise scheduled but not yet delivered is withdrawn.

        F8b: the first cancel also records in ``used_s`` the CPU seconds the task used."""
        with self._lock:
            if not self._done.is_set() and self._baseline is not None:
                try:
                    self.used_s = max(self.used_s, self.cpu_clock() - self._baseline)
                except Exception:  # noqa: BLE001 -- telemetry only
                    pass
            self._done.set()
            if self.fired:
                try:
                    self.raiser(self.thread_id, None)
                except Exception:  # noqa: BLE001 -- clearing is best effort
                    pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=max(1.0, 2 * self.interval_s))

    def __enter__(self) -> "CpuTimeout":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.cancel()
        return False
