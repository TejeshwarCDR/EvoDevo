"""ntfy delivery, standard library only: the one path every Amendment 3 notification takes (OPS).

- :func:`publish`: one HTTP POST with ntfy's headers (Title, Priority, Tags,
  optional bearer token), 10 s at most (a hanging name lookup included). It
  raises :class:`NtfyError` (``http_status``, ``cause``, ``retry_after``)
  unless the server answers 2xx.
- :class:`Courier`: what the scheduler's events, the watchdog, ``ctl`` and the
  screens send through. Three attempts with exponential backoff and jitter
  (on HTTP 429 the server's Retry-After), one delivery record per message in
  ``alerts.jsonl`` (``record: "delivery"``: ok, http_status, cause, attempts,
  topic_tail), a durable outbox for what still failed (retried every 5 min for
  24 h, then listed in the daily summary; never heartbeats, whose latest
  wins), and a daily budget per topic: above 150 messages, min, low and
  default messages fold into the next daily summary; high always goes out.
  It never raises.
- :class:`AsyncNotifier`: the scheduler's bounded queue and daemon thread in
  front of it, so a slow or failing server can never block the caller.

The bearer token never reaches a log, a record or an error (:func:`redact`).
"""
from __future__ import annotations

import base64
import contextlib
import dataclasses
import datetime as dt
import email.utils
import hashlib
import json
import logging
import os
import queue
import random
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid

from evodevo.platform import files as platform_files

LOG = logging.getLogger("evodevo.campaign.ntfy")

PRIORITIES = {"min": 1, "low": 2, "default": 3, "high": 4, "urgent": 5}
TIMEOUT_S = 10.0
ATTEMPTS = 3
BACKOFF_S = 1.0
MAX_BACKOFF_S = 30.0
OUTBOX_RETRY_S = 300.0
OUTBOX_MAX_AGE_S = 24 * 3600.0
OUTBOX_MAX_PENDING = 500
DAILY_BUDGET = 150
TOKEN_ENV = "EVODEVO_NTFY_TOKEN"
_TOKEN_SHAPES = re.compile(r"(?i)(bearer\s+)[^\s\"',;]+|\btk_[A-Za-z0-9]{8,}")


class NtfyError(RuntimeError):
    """The ntfy server did not accept the message.

    ``http_status`` (None when there was no answer), ``cause`` (http, timeout,
    dns, refused, network, or the caller's word) and ``retry_after`` seconds."""

    def __init__(self, message, *, http_status=None, cause="error", retry_after=None):
        super().__init__(message)
        self.http_status = http_status
        self.cause = cause
        self.retry_after = retry_after


def redact(text, token=None) -> str:
    """``text`` without the bearer token: the given one, the environment's, or anything shaped like one."""
    text = str(text)
    for secret in (token, os.environ.get(TOKEN_ENV)):
        if secret:
            text = text.replace(str(secret), "<redacted>")
    return _TOKEN_SHAPES.sub(lambda m: (m.group(1) or "") + "<redacted>", text)


def topic_tail(url) -> str:
    """The last four characters of a topic: enough to tell topics apart, not enough to subscribe to one."""
    return "..." + str(url or "").rstrip("/").rsplit("/", 1)[-1][-4:]


def retry_after_s(value, now=None):
    """Seconds of a Retry-After header (delta-seconds or an HTTP date), or None."""
    if value is None:
        return None
    text = str(value).strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    try:
        when = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return max(0.0, when.timestamp() - (time.time() if now is None else now))


def _failure_cause(exc) -> str:
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason):
        return "timeout"
    if isinstance(reason, socket.gaierror):
        return "dns"
    if isinstance(reason, ConnectionRefusedError):
        return "refused"
    return "network"


def call_with_timeout(call, timeout_s, name="ntfy-post"):
    """``call()`` in a daemon thread; TimeoutError when it has not returned within ``timeout_s``.

    urllib's own timeout does not bound a hanging name lookup."""
    box = {}

    def target():
        try:
            box["value"] = call()
        except BaseException as exc:  # noqa: BLE001 -- re-raised in the caller
            box["error"] = exc

    thread = threading.Thread(target=target, name=name, daemon=True)
    thread.start()
    thread.join(timeout_s)
    if thread.is_alive():
        raise TimeoutError(f"no answer within {timeout_s:.0f} s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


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

    def post():
        with open_url(request, timeout=timeout) as response:
            return getattr(response, "status", None)
    try:
        status = call_with_timeout(post, timeout)
    except urllib.error.HTTPError as exc:
        raise NtfyError(f"ntfy returned HTTP {exc.code}", http_status=exc.code, cause="http",
                        retry_after=retry_after_s((exc.headers or {}).get("Retry-After"))) from None
    except (urllib.error.URLError, OSError) as exc:
        raise NtfyError(redact(f"ntfy unreachable: {exc}", token), cause=_failure_cause(exc)) from None
    except Exception as exc:  # noqa: BLE001 -- e.g. http.client.RemoteDisconnected, a bad header or URL
        raise NtfyError(redact(f"ntfy unreachable: {type(exc).__name__}: {exc}", token), cause="network") from None
    if status is None or not 200 <= status < 300:
        raise NtfyError(f"ntfy returned HTTP {status}", http_status=status, cause="http")
    return status


# --- OPS: the one delivery path ---------------------------------------------------------------------------

ALERTS_FILE = "alerts.jsonl"
OUTBOX_FILE = "ntfy_outbox.json"
BUDGET_FILE = "ntfy_budget.json"
FOLDABLE = ("min", "low", "default")


@dataclasses.dataclass
class Delivery:
    """What happened to one message. ``handled``: delivered, or safely kept (outbox, next summary)."""

    ok: bool
    http_status: int | None = None
    cause: str | None = None
    attempts: int = 0
    topic_tail: str = ""
    error: str | None = None
    queued: bool = False
    folded: bool = False

    @property
    def handled(self) -> bool:
        return self.ok or self.queued or self.folded


def attempt(send, *, attempts=ATTEMPTS, backoff_s=BACKOFF_S, sleep=time.sleep, stop=None, jitter=random.random,
            max_wait_s=MAX_BACKOFF_S, token=None, on_attempt=None) -> Delivery:
    """``send()`` up to ``attempts`` times. Waits ``backoff_s`` x 2^n, plus up to half of it at random, or the
    server's Retry-After on a 429. A Retry-After beyond ``max_wait_s`` ends the attempts (the outbox goes on)."""
    result = Delivery(False)
    for number in range(1, max(1, int(attempts)) + 1):
        result.attempts = number
        if on_attempt is not None:
            on_attempt(number)
        retry_after = None
        try:
            status = send()
            return Delivery(True, http_status=status if isinstance(status, int) else 200, attempts=number)
        except Exception as exc:  # noqa: BLE001 -- every failure is retried, then reported
            result.http_status = getattr(exc, "http_status", None)
            result.cause = getattr(exc, "cause", None) or _failure_cause(exc)
            result.error = redact(f"{type(exc).__name__}: {exc}", token)
            if result.http_status == 429:
                result.cause, retry_after = "rate_limited", getattr(exc, "retry_after", None)
            elif result.http_status is not None and 400 <= result.http_status < 500 and result.http_status != 408:
                break  # a bad token or topic does not get better within seconds
        if number >= attempts or (stop is not None and stop.is_set()):
            break
        wait = backoff_s * (2 ** (number - 1))
        wait = retry_after if retry_after is not None else min(max_wait_s, wait * (1 + 0.5 * jitter()))
        if wait > max_wait_s:
            result.error = f"{result.error} (Retry-After {wait:.0f} s)"
            break
        sleep(wait)
    return result


class Courier:
    """Sends one campaign's (or screen's) messages; see the module docstring. Thread- and process-safe.

    ``target()`` returns the current ``(url, token)`` or None. ``directory`` holds ``alerts.jsonl`` and the
    outbox (the campaign directory; beside the state file for a legacy watch, which never writes into the
    campaign). ``shared`` holds the per-topic budget, so campaigns on one topic share it."""

    def __init__(self, target, directory, *, shared=None, source="", zone=None, publish=None, clock=time.time,
                 sleep=time.sleep, attempts=ATTEMPTS, backoff_s=BACKOFF_S, budget=DAILY_BUDGET, stop=None,
                 prefix="", jitter=random.random):
        self._target = target if callable(target) else (lambda: target)
        # None: nothing is recorded or kept (a one-off test message outside any campaign).
        self.directory = str(directory) if directory is not None else None
        self.shared = str(shared) if shared else (
            os.path.join(os.path.dirname(os.path.abspath(self.directory)), ".ntfy") if self.directory else None)
        self.source, self.zone = source, zone or dt.timezone.utc
        self.publish = publish
        self.clock, self.sleep, self.jitter = clock, sleep, jitter
        self.attempts, self.backoff_s, self.budget, self.stop = attempts, backoff_s, int(budget), stop
        self.alerts_path = os.path.join(self.directory, prefix + ALERTS_FILE) if self.directory else None
        self.outbox_path = os.path.join(self.directory, prefix + OUTBOX_FILE) if self.directory else None
        self._lock = threading.RLock()

    # --- files ------------------------------------------------------------------------------------

    @contextlib.contextmanager
    def _edit(self, path, fsync=False):
        """Read-modify-write of a small JSON file under a lock shared with the other processes."""
        with self._lock:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
            try:
                with platform_files.locked(fd, sidecar=path + ".lock"):
                    data = self._read(path)
                    before = json.dumps(data, sort_keys=True)
                    yield data
                    if json.dumps(data, sort_keys=True) != before:
                        platform_files.atomic_write_text(path, json.dumps(data, sort_keys=True) + "\n", fsync=fsync)
            finally:
                os.close(fd)

    @staticmethod
    def _read(path) -> dict:
        if path is None:
            return {}
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def record(self, delivery: Delivery, *, title, priority, kind, **extra) -> dict:
        """One delivery row in alerts.jsonl. It has no ``condition``, so no alert logic ever reads it as one."""
        row = {"record": "delivery", "ts": self.clock(), "source": self.source, "kind": kind, "title": title,
               "priority": priority, "ok": delivery.ok, "http_status": delivery.http_status,
               "cause": delivery.cause, "attempts": delivery.attempts, "topic_tail": delivery.topic_tail,
               **({"error": delivery.error} if delivery.error else {}),
               **({"queued": True} if delivery.queued else {}), **({"folded": True} if delivery.folded else {}),
               **extra}
        if self.alerts_path is None:
            return row
        try:
            os.makedirs(self.directory, exist_ok=True)
            with self._lock, open(self.alerts_path, "a", encoding="utf-8") as handle, \
                    platform_files.locked(handle.fileno(), sidecar=self.alerts_path + ".lock"):
                handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")
                handle.flush()
        except OSError:
            LOG.warning("could not record a delivery in %s", self.alerts_path, exc_info=True)
        return row

    # --- the daily budget ---------------------------------------------------------------------------

    def _budget_key(self, url):
        day = dt.datetime.fromtimestamp(self.clock(), self.zone).date().isoformat()
        return day, hashlib.sha256(str(url).encode("utf-8")).hexdigest()[:16]

    def sent_today(self, url) -> int:
        if self.shared is None:
            return 0
        day, topic = self._budget_key(url)
        return int((self._read(os.path.join(self.shared, BUDGET_FILE)).get(day) or {}).get(topic, 0))

    def _count(self, url):
        if self.shared is None:
            return
        day, topic = self._budget_key(url)
        try:
            with self._edit(os.path.join(self.shared, BUDGET_FILE)) as data:
                for old in [key for key in data if key != day]:
                    del data[old]
                counts = data.setdefault(day, {})
                counts[topic] = int(counts.get(topic, 0)) + 1
        except OSError:
            LOG.warning("could not count a sent message", exc_info=True)

    # --- sending --------------------------------------------------------------------------------------

    def _post(self, url, token, message, *, attempts=None) -> Delivery:
        send = self.publish or publish
        outcome = attempt(lambda: send(url, title=message["title"], body=message["body"], priority=message["priority"],
                                       tags=list(message.get("tags") or ()), token=token),
                          attempts=self.attempts if attempts is None else attempts, backoff_s=self.backoff_s,
                          sleep=self._wait, stop=self.stop, jitter=self.jitter, token=token)
        outcome.topic_tail = topic_tail(url)
        return outcome

    def _wait(self, seconds):
        if self.stop is not None:
            self.stop.wait(seconds)
        else:
            self.sleep(seconds)

    def send(self, title, body, priority="default", tags=(), *, kind="event", queue=True, fold=True,
             message_id=None, target=None, attempts=None) -> Delivery:
        """Deliver one message. ``queue`` False: a heartbeat (no outbox, no budget). ``fold`` False: exempt
        from the daily budget (the daily summary itself). Never raises."""
        message = {"id": message_id or uuid.uuid4().hex, "title": title, "body": body, "priority": priority,
                   "tags": list(tags), "kind": kind, "first_tried_at": self.clock()}
        try:
            url, token = target or self._target() or (None, None)
        except Exception:  # noqa: BLE001 -- an unusable config is "no target"
            url, token = None, None
        if url is None:
            return Delivery(False, cause="no_target", error="no ntfy target configured")
        try:
            if fold and queue and priority in FOLDABLE and self.sent_today(url) >= self.budget:
                delivery = Delivery(False, cause="daily_budget", topic_tail=topic_tail(url), folded=True)
                self._keep("folded", message)
            else:
                delivery = self._post(url, token, message, attempts=attempts)
                if delivery.ok:
                    self.discard(message["id"])
                    if queue:
                        self._count(url)
                elif queue:
                    delivery.queued = self._enqueue(message, delivery)
        except Exception as exc:  # noqa: BLE001 -- a notification never takes down its caller
            LOG.exception("notification failed")
            delivery = Delivery(False, cause="internal", error=redact(f"{type(exc).__name__}: {exc}", token))
        self.record(delivery, title=title, priority=priority, kind=kind)
        return delivery

    # --- the outbox -------------------------------------------------------------------------------------

    def _keep(self, name, message):
        if self.outbox_path is None:
            return
        with self._edit(self.outbox_path) as data:
            rows = data.setdefault(name, [])
            rows.append({key: message.get(key) for key in ("id", "title", "priority", "kind", "first_tried_at")})
            del rows[:-OUTBOX_MAX_PENDING]

    def _enqueue(self, message, delivery=None) -> bool:
        if self.outbox_path is None:
            return False
        try:
            with self._edit(self.outbox_path, fsync=True) as data:
                pending = data.setdefault("pending", [])
                if any(row["id"] == message["id"] for row in pending):
                    return True
                pending.append({**message, "next_try_at": self.clock() + OUTBOX_RETRY_S, "tries": 1,
                                "cause": delivery.cause if delivery else None,
                                "http_status": delivery.http_status if delivery else None})
                overflow = pending[:-OUTBOX_MAX_PENDING]
                del pending[:-OUTBOX_MAX_PENDING]
                data.setdefault("undelivered", []).extend(
                    {key: row.get(key) for key in ("id", "title", "priority", "kind", "first_tried_at", "cause")}
                    for row in overflow)
            return True
        except OSError:
            LOG.warning("could not keep an undelivered notification", exc_info=True)
            return False

    def enqueue(self, message) -> bool:
        """Keep a message that was never tried (the scheduler is exiting) for the next flush."""
        full = {"id": message.get("id") or uuid.uuid4().hex, "title": message["title"], "body": message["body"],
                "priority": message.get("priority", "default"), "tags": list(message.get("tags") or ()),
                "kind": message.get("kind", "event"), "first_tried_at": message.get("ts") or self.clock()}
        return self._enqueue(full, Delivery(False, cause="exiting"))

    def discard(self, message_id):
        """The message got through after all: forget it."""
        if not any(row.get("id") == message_id for row in self._read(self.outbox_path).get("pending") or ()):
            return
        with self._edit(self.outbox_path) as data:
            data["pending"] = [row for row in data.get("pending") or () if row["id"] != message_id]

    def outbox(self) -> dict:
        """{"pending", "undelivered", "folded"}: lists of kept messages (no topic, no token)."""
        data = self._read(self.outbox_path)
        return {name: list(data.get(name) or ()) for name in ("pending", "undelivered", "folded")}

    def forget_listed(self, listed: dict):
        """A daily summary that listed these undelivered and folded messages went out."""
        with self._edit(self.outbox_path) as data:
            for name in ("undelivered", "folded"):
                ids = {row["id"] for row in listed.get(name) or ()}
                data[name] = [row for row in data.get(name) or () if row["id"] not in ids]

    def flush(self, *, limit=20) -> list:
        """Retry what is due, oldest first, one attempt each; stop at the first failure (the server is down).

        Each message is leased (its next try moved 5 min on) before the post, so two processes
        flushing at once never send it twice."""
        results = []
        for _ in range(limit):
            now, message = self.clock(), None
            if not any(row.get("next_try_at", 0) <= now for row in self._read(self.outbox_path).get("pending") or ()):
                break
            target = self._target()
            with self._edit(self.outbox_path, fsync=True) as data:
                pending = data.get("pending") or []
                expired = [row for row in pending if now - row.get("first_tried_at", now) >= OUTBOX_MAX_AGE_S]
                if expired:
                    data.setdefault("undelivered", []).extend(
                        {key: row.get(key) for key in ("id", "title", "priority", "kind", "first_tried_at", "cause")}
                        for row in expired)
                    gone = {row["id"] for row in expired}
                    data["pending"] = pending = [row for row in pending if row["id"] not in gone]
                due = next((row for row in pending if row.get("next_try_at", 0) <= now), None)
                if due is not None and target is not None:
                    due["next_try_at"] = now + OUTBOX_RETRY_S
                    due["tries"] = int(due.get("tries", 0)) + 1
                    message = dict(due)
            if message is None:
                break
            url, token = target
            late = now - message["first_tried_at"]
            shown = dict(message, body=f"(delayed {late / 60:.0f} min: first tried "
                         f"{dt.datetime.fromtimestamp(message['first_tried_at'], self.zone):%Y-%m-%d %H:%M %Z})\n"
                         + message["body"])
            if message["kind"] == "daily_summary" and "(late)" not in message["title"]:
                shown["title"] = message["title"] + " (late)"
            delivery = self._post(url, token, shown, attempts=1)
            if delivery.ok:
                self.discard(message["id"])
                self._count(url)
            else:
                delivery.queued = True
                with self._edit(self.outbox_path) as data:
                    for row in data.get("pending") or ():
                        if row["id"] == message["id"]:
                            row["cause"], row["http_status"] = delivery.cause, delivery.http_status
            self.record(delivery, title=shown["title"], priority=message["priority"], kind=message["kind"],
                        outbox=True, tries=message["tries"])
            results.append((message, delivery))
            if not delivery.ok:
                break
        return results


def last_delivery(directory, prefix="") -> dict | None:
    """The newest delivery record of a campaign that was not a heartbeat (for the status view)."""
    for row in reversed(tail_jsonl(os.path.join(str(directory), prefix + ALERTS_FILE))):
        if row.get("record") == "delivery" and row.get("kind") != "heartbeat":
            return row
    return None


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
        self._current = None   # the message being sent now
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
            self._current = message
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
                LOG.warning("notification failed after %d attempt(s): %s", attempt, redact(error))
            self._current = None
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

    def take_unsent(self) -> list:
        """After :meth:`close`: the messages still queued or in the middle of a send (for the outbox)."""
        unsent = [message for message in (self._current,) if message is not None]
        while True:
            try:
                unsent.append(self._queue.get_nowait())
            except queue.Empty:
                return unsent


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
