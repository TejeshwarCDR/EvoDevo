"""Atomic, Windows-safe file writes and retrying reads (Amendment 3, F2 item 2). Stdlib only.

Writes go to a temporary sibling and are moved into place with ``os.replace``.
On POSIX that rename is atomic and never fails because a reader has the file
open, so :func:`replace` is exactly one ``os.replace`` call there.

On Windows, ``os.replace`` raises ``PermissionError`` while another process
holds the destination open (Python opens files without FILE_SHARE_DELETE),
for example the watchdog or the status view reading ``heartbeat.json``. There
:func:`replace` retries with a short backoff for up to ``timeout_s``, and
:func:`read_bytes` retries a ``PermissionError`` the same way (a reader can
meet the file between the two halves of a replace).

Text is written as UTF-8 bytes with "\\n" line endings on every platform: no
newline translation, no locale encoding.
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time

from . import base

REPLACE_TIMEOUT_S = 10.0
READ_TIMEOUT_S = 2.0
O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _retrying(call, timeout_s, sleep):
    deadline = time.monotonic() + timeout_s
    delay = 0.005
    while True:
        try:
            return call()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            sleep(delay)
            delay = min(delay * 2, 0.2)


def replace(source, destination, *, timeout_s: float = REPLACE_TIMEOUT_S, sleep=time.sleep) -> None:
    """``os.replace``; on Windows retried while another process holds ``destination``."""
    if not base.is_windows():
        os.replace(source, destination)
        return
    _retrying(lambda: os.replace(source, destination), timeout_s, sleep)


def default_temporary(path) -> str:
    return f"{os.fspath(path)}.{os.getpid()}.{threading.get_ident()}.tmp"


def atomic_write_bytes(path, data: bytes, *, fsync: bool = False, temporary=None) -> None:
    path = os.fspath(path)
    temporary = os.fspath(temporary) if temporary is not None else default_temporary(path)
    try:
        with open(temporary, "wb") as handle:
            handle.write(data)
            if fsync:
                handle.flush()
                os.fsync(handle.fileno())
        replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def atomic_write_text(path, text: str, *, encoding: str = "utf-8", fsync: bool = False, temporary=None) -> None:
    atomic_write_bytes(path, text.encode(encoding), fsync=fsync, temporary=temporary)


def read_bytes(path, *, timeout_s: float = READ_TIMEOUT_S, sleep=time.sleep) -> bytes:
    def read():
        with open(path, "rb") as handle:
            return handle.read()
    if not base.is_windows():
        return read()
    return _retrying(read, timeout_s, sleep)


def read_text(path, *, encoding: str = "utf-8", **kwargs) -> str:
    """The file's text, CRLF kept as is (callers that compare text normalise themselves)."""
    return read_bytes(path, **kwargs).decode(encoding)


def read_json(path, default=None, **kwargs):
    try:
        return json.loads(read_text(path, **kwargs))
    except (OSError, ValueError):
        return default


def try_lock_exclusive(fd) -> bool:
    """Non-blocking exclusive lock on an open descriptor; False when another process holds it.

    POSIX: ``flock``. Windows: ``msvcrt.locking`` on the first byte. Either is
    released when the descriptor is closed."""
    if base.is_windows():
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextlib.contextmanager
def locked(fd, *, sidecar, poll_s: float = 0.05):
    """Blocking exclusive lock for the duration of the ``with`` block.

    POSIX: ``flock(fd)`` / ``flock(fd, LOCK_UN)``, exactly as before F2.
    Windows: ``msvcrt.locking`` locks a byte range from the current position,
    which for a file opened in append mode is its moving end, so the lock is
    taken on byte 0 of the separate file ``sidecar`` instead (``fd`` is not touched)."""
    if not base.is_windows():
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
        return
    import msvcrt
    lock_fd = os.open(os.fspath(sidecar), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        while True:
            try:
                os.lseek(lock_fd, 0, os.SEEK_SET)
                msvcrt.locking(lock_fd, msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(poll_s)
        try:
            yield
        finally:
            os.lseek(lock_fd, 0, os.SEEK_SET)
            msvcrt.locking(lock_fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(lock_fd)
