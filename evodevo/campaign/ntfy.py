"""ntfy delivery, standard library only.

:func:`publish` is one HTTP POST with ntfy's headers (Title, Priority, Tags,
optional bearer token); it raises :class:`NtfyError` unless the server answers
2xx. :class:`AsyncNotifier` is what the scheduler uses: a bounded queue drained
by one daemon thread that retries with exponential backoff, so a slow or
failing ntfy server can never block, slow or crash the caller. A message that
still fails, or that does not fit in the queue, is logged and dropped.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import queue
import re
import threading
import time
import urllib.error
import urllib.request

LOG = logging.getLogger("evodevo.campaign.ntfy")

PRIORITIES = {"min": 1, "low": 2, "default": 3, "high": 4, "urgent": 5}
TIMEOUT_S = 15.0


class NtfyError(RuntimeError):
    """The ntfy server did not accept the message."""


def _header(value: str) -> str:
    """HTTP headers are latin-1; ntfy accepts RFC 2047 for anything else."""
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


def publish(url: str, *, title: str, body: str, priority: str = "default", tags=(), token=None,
            timeout: float = TIMEOUT_S, opener=None) -> int:
    """POST one message; return the HTTP status, or raise NtfyError."""
    if priority not in PRIORITIES:
        raise ValueError(f"unknown ntfy priority {priority!r}")
    headers = {"Title": _header(title), "Priority": str(PRIORITIES[priority]),
               "Content-Type": "text/plain; charset=utf-8"}
    tags = [str(tag) for tag in tags if tag]
    if tags:
        headers["Tags"] = _header(",".join(tags))
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=body.encode("utf-8"), headers=headers, method="POST")
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
    except urllib.error.HTTPError as exc:
        raise NtfyError(f"ntfy returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise NtfyError(f"ntfy unreachable: {exc}") from exc
    if status is None or not 200 <= status < 300:
        raise NtfyError(f"ntfy returned HTTP {status}")
    return status


class AsyncNotifier:
    """Fire-and-forget delivery with a bounded queue, retries and backoff.

    ``send(message)`` is any callable that raises on failure (normally a
    :func:`publish` partial). ``on_result(message, ok, error, attempts)`` is
    called from the worker thread after each message settles; it must not
    raise (exceptions are swallowed and logged).
    """

    def __init__(self, send, *, maxsize: int = 256, attempts: int = 4, backoff_s: float = 2.0,
                 max_backoff_s: float = 60.0, on_result=None):
        self._send = send
        self._queue: queue.Queue = queue.Queue(maxsize=maxsize)
        self._attempts = max(1, int(attempts))
        self._backoff_s = float(backoff_s)
        self._max_backoff_s = float(max_backoff_s)
        self._on_result = on_result
        self._stop = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._lock = threading.Lock()
        self._pending = 0
        self._thread = None
        self.dropped = 0
        self.failed = 0
        self.delivered = 0

    def _ensure_thread(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="ntfy-notifier", daemon=True)
            self._thread.start()

    def submit(self, message) -> bool:
        """Queue a message; never blocks. False when it was dropped (queue full or closed)."""
        if self._stop.is_set():
            self._dropped(message, "notifier closed")
            return False
        with self._lock:
            try:
                self._queue.put_nowait(message)
            except queue.Full:
                self._dropped(message, "queue full")
                return False
            self._pending += 1
            self._idle.clear()
        self._ensure_thread()
        return True

    def _dropped(self, message, reason):
        self.dropped += 1
        LOG.warning("notification dropped (%s): %s", reason,
                    message.get("title") if isinstance(message, dict) else message)
        self._report(message, False, f"dropped: {reason}", 0)

    def _report(self, message, ok, error, attempts):
        if self._on_result is None:
            return
        try:
            self._on_result(message, ok, error, attempts)
        except Exception:  # noqa: BLE001 -- reporting must never kill the worker
            LOG.exception("notification result callback failed")

    def _run(self):
        while True:
            try:
                message = self._queue.get(timeout=0.5)
            except queue.Empty:
                if self._stop.is_set():
                    return
                continue
            ok, error, attempt = False, None, 0
            for attempt in range(1, self._attempts + 1):
                try:
                    self._send(message)
                    ok, error = True, None
                    break
                except Exception as exc:  # noqa: BLE001 -- any delivery failure is retried, then logged
                    error = f"{type(exc).__name__}: {exc}"
                if attempt == self._attempts or self._stop.is_set():
                    break  # closing: no further backoff waits
                self._stop.wait(min(self._max_backoff_s, self._backoff_s * (2 ** (attempt - 1))))
            if ok:
                self.delivered += 1
            else:
                self.failed += 1
                LOG.warning("notification failed after %d attempt(s): %s", attempt, error)
            self._report(message, ok, error, attempt)
            with self._lock:
                self._pending -= 1
                if self._pending == 0:
                    self._idle.set()

    def flush(self, timeout: float) -> bool:
        """Wait at most ``timeout`` s for every queued message to settle."""
        return self._idle.wait(max(0.0, timeout))

    def close(self, timeout: float = 10.0) -> bool:
        """Deliver what is queued within ``timeout`` s, then stop the worker."""
        done = self.flush(timeout)
        self._stop.set()
        return done


# --- F5: no identical alert twice within 30 minutes -------------------------------------------

DEDUP_WINDOW_S = 30 * 60


class Deduper:
    """Remembers when each notification was last sent; an identical one inside the window is suppressed.

    Two notifications are *identical* when their titles are equal and their
    bodies are equal once timestamps are removed (a body starts with its send
    time, and watchdog bodies say when they were checked). Every title starts
    ``[machine] campaign:`` and carries the event's own words and numbers.
    ``seed(rows)`` loads earlier sends (``events.jsonl`` rows, or the
    watchdog's saved ``sent`` map), so a process that restarts within the
    window does not repeat what its predecessor sent. Thread-safe."""

    _STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?( ?[A-Z]{2,5}|[+-]\d{2}:?\d{2}|Z)?")

    def __init__(self, window_s: float = DEDUP_WINDOW_S, *, sent=None):
        self.window_s = float(window_s)
        self.sent = dict(sent or {})   # identity key -> epoch of the last send
        self._lock = threading.Lock()

    @classmethod
    def key(cls, title: str, body=None) -> str:
        text = cls._STAMP.sub("<time>", str(body or ""))
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        return f"{title}\n{digest}"

    def seed(self, rows) -> "Deduper":
        """Earlier sends: rows with ``title``, ``body``, ``ts`` and a true ``notify`` (``events.jsonl`` shape)."""
        with self._lock:
            for row in rows or ():
                title, stamp = row.get("title"), row.get("ts")
                if not row.get("notify") or not title or not isinstance(stamp, (int, float)):
                    continue
                if row.get("delivery") == "failed":
                    continue  # ctl rows carry their own delivery result: a failed send is no send
                key = self.key(title, row.get("body"))
                if stamp > self.sent.get(key, float("-inf")):
                    self.sent[key] = float(stamp)
        return self

    def allow(self, title: str, now: float, body=None) -> bool:
        """True (and the send is recorded) unless an identical notification went out less than ``window_s`` ago."""
        key = self.key(title, body)
        with self._lock:
            last = self.sent.get(key)
            if last is not None and 0 <= now - last < self.window_s:
                return False
            self.sent[key] = float(now)
            if len(self.sent) > 512:
                horizon = now - self.window_s
                self.sent = {k: stamp for k, stamp in self.sent.items() if stamp >= horizon}
            return True

    def forget(self, title: str, body=None) -> None:
        """Withdraw a recorded send (it failed), so a retry is not suppressed."""
        with self._lock:
            self.sent.pop(self.key(title, body), None)

    def snapshot(self, now: float) -> dict:
        """The sends still inside the window (for a state file)."""
        with self._lock:
            return {k: stamp for k, stamp in self.sent.items() if now - stamp < self.window_s}


def tail_jsonl(path, max_bytes: int = 256 * 1024) -> list:
    """The JSON rows in the last ``max_bytes`` of a JSONL file (a partial first line is skipped)."""
    import json
    import os
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            start = max(0, size - max_bytes)
            handle.seek(start)
            data = handle.read()
    except OSError:
        return []
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]
    rows = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows
