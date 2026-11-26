"""Scheduler-side run control for Amendment 3 campaigns (F3). Standard library only.

The scheduler of an Amendment 3 plan starts one :class:`RunControl`. Its
thread reads ``intent.json`` (written by ``ctl``) about once a second and
applies it to the worker pool; the scheduler's main thread asks it, before
each dispatch, whether a new training may start (:meth:`RunControl.gate`).

- **FROZEN**: every worker process is suspended (SIGSTOP on POSIX, psutil
  suspend on Windows) and nothing is dispatched. A frozen training keeps its
  whole state in memory and continues unchanged when resumed, so no work is
  lost; it uses no CPU time while frozen, so its CPU-time timeout does not
  advance. An ``until`` that passes resumes the campaign (intent RUNNING).
- **worker cap** (``light``/``normal``): at most ``cap`` trainings run at
  once. Trainings above the cap are frozen, not killed; when a running one
  finishes, a frozen one is resumed before anything new is dispatched. Only
  a *busy* worker is ever suspended on its own: an idle worker waits for its
  next task inside the pool's shared call queue holding that queue's lock,
  and suspending it would block every other worker. (A full freeze suspends
  idle workers too, which is safe because all of them stop.)
- **DRAINED_BY_OWNER**: nothing new is dispatched; running trainings finish
  (no grace limit); every generation they complete is told and checkpointed;
  then the scheduler exits.
- **STOPPED_BY_OWNER / STOPPED_OA**: in-flight trainings are discarded at once
  (``EvaluationPool.abort_ppo``) and the scheduler exits. Nothing of a
  discarded training was journalled, so resume reruns it from its start with
  the same seeds (AMENDMENT_3_1 §6).

F4: an optional :class:`~evodevo.campaign.governor.Governor` adds limits of
its own (heat, rest, schedule, battery, ram). The owner's freeze is limit 0
and ``light`` is limit N, both with reason "owner"; the smallest limit of all
applies (0 = every worker frozen, as a freeze), and every change is reported
with its reason. A drain keeps the governor's limits (heat safety) but drops
the owner's; a stop or a stop signal releases everything, as before.

Which training runs when changes; what any training computes does not.

:class:`ActiveClock` measures *active* time: wall time while the campaign is
neither frozen nor asleep. Stall detection uses it (F3 item 5).
"""
from __future__ import annotations

import json
import os
import threading
import time

from evodevo.platform import files as platform_files
from evodevo.platform import process as platform_process

from . import intent as intent_mod

POLL_S = 1.0
# control_state.json is rewritten when what was applied changes, and at least
# this often while a governor runs (its readings change every few seconds).
GOVERNOR_PUBLISH_S = 15.0
# A wall-clock step longer than this between two samples is a gap (host sleep,
# lid closed, a suspended process): it counts as inactive.
MAX_ACTIVE_STEP_S = 180.0


class ActiveClock:
    """Seconds of active time: wall time while not paused, without gaps longer than ``max_step_s``.

    ``advance()`` must be called regularly (the event ticker does, every
    minute, and every event does). A step is attributed to the state seen at
    its end; a step longer than ``max_step_s`` is a sleep or suspension gap and
    adds nothing. ``gaps`` lists the gaps seen: ``(wall start, length s)``."""

    def __init__(self, clock=time.time, *, max_step_s: float = MAX_ACTIVE_STEP_S, paused=None):
        self.clock = clock
        self.max_step_s = float(max_step_s)
        self.paused = paused or (lambda: False)
        self._lock = threading.Lock()
        self._last = clock()
        self._active = 0.0
        self.paused_s = 0.0
        self.gaps = []

    def advance(self) -> float:
        with self._lock:
            now = self.clock()
            step = now - self._last
            self._last = max(self._last, now)
            if step <= 0:
                return self._active
            try:
                paused = bool(self.paused())
            except Exception:  # noqa: BLE001 -- an unknown state counts as active
                paused = False
            if step > self.max_step_s:
                self.gaps.append((now - step, step))
            elif paused:
                self.paused_s += step
            else:
                self._active += step
            return self._active

    def now(self) -> float:
        return self.advance()


class RunControl:
    def __init__(self, campaign_dir, *, workers: int, clock=time.time, poll_s: float = POLL_S,
                 suspend=None, resume=None, on_event=None, should_release=None, on_halt=None, pid=None,
                 governor=None):
        self.dir = os.fspath(campaign_dir)
        self.workers = int(workers)
        self.clock = clock
        self.poll_s = float(poll_s)
        self._suspend_pid = suspend or platform_process.suspend_pid
        self._resume_pid = resume or platform_process.resume_pid
        self.on_event = on_event or (lambda *args, **kwargs: None)
        self.should_release = should_release or (lambda: False)
        self.on_halt = on_halt or (lambda kind: None)
        self.pid = os.getpid() if pid is None else pid
        self.pool = None
        self.frozen = False
        self.cap = None
        self.drain = False
        self.abort = False
        self.released = False
        self.suspended = set()
        self.revision = None
        self.intent = None
        self.errors = []
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread = None
        self._last_state = None
        self._last_publish = None
        self._last_history = None  # F5: the last row written to control_history.jsonl
        # F4
        self.governor = governor
        self.limits = {}        # reason -> limit applied now (0 = all frozen)
        self.owner_cap = None   # the owner's worker cap (ctl light), kept while frozen

    # --- wiring -------------------------------------------------------------------

    def attach_pool(self, pool) -> None:
        with self._lock:
            self.pool = pool

    def start(self) -> "RunControl":
        self.apply_once()
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="evodevo-run-control", daemon=True)
            self._thread.start()
        return self

    def _loop(self):
        while not self._stop.wait(self.poll_s):
            try:
                self.apply_once()
            except Exception as exc:  # noqa: BLE001 -- the control thread must never die
                self.errors.append(f"{type(exc).__name__}: {exc}")
                del self.errors[:-20]

    def close(self) -> None:
        """Stop the control thread and resume every worker it suspended (before the pool shuts down)."""
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5.0)
        with self._lock:
            self._release_all()
            self.frozen = False
            self._wake.notify_all()
        self._history({"mode": "closed", "frozen": False, "cap": None, "reasons": [], "intent": self.intent})

    # --- main-thread questions ------------------------------------------------------

    @property
    def halting(self) -> bool:
        """True once a drain or stop by the owner has been seen (sticky for this scheduler run)."""
        return self.drain or self.abort

    def gate(self, inflight: int, should_stop=None) -> bool:
        """May one more training be dispatched now, with ``inflight`` already submitted?

        Blocks (re-checking every poll) while FROZEN and nothing is in flight:
        the main thread has nothing else to do then. Returns False at once
        while frozen with trainings in flight (the caller waits for results),
        at the worker cap, and after a drain or stop."""
        should_stop = should_stop or (lambda: False)
        while True:
            with self._lock:
                if self.abort or self.drain or should_stop():
                    return False
                if self.frozen:
                    if inflight > 0:
                        return False
                    self._wake.wait(self.poll_s)
                    continue
                if self.cap is not None and inflight >= self.cap:
                    return False
                return True

    def should_abort(self) -> bool:
        return self.abort

    # --- applying the intent ----------------------------------------------------------

    def apply_once(self) -> dict:
        """Read the intent and apply it once. Returns the applied state (control_state.json)."""
        record, readable = intent_mod.read_checked(self.dir)
        now = self.clock()
        if not readable:
            # F8b (S10): intent.json exists but is unreadable this poll. Keep what was applied (an owner's
            # freeze must not thaw for a second); the governor still runs on the last owner limit.
            self.errors.append("intent.json unreadable; kept the last applied intent")
            del self.errors[:-20]
            record = {"intent": self.intent or intent_mod.FROZEN, "revision": self.revision, "worker_cap": self.owner_cap,
                      "until": None}
        if intent_mod.frozen_expired(record, now):
            _before, after, changed = intent_mod.update(
                self.dir, intent=intent_mod.RUNNING, by=intent_mod.who("scheduler"), command="freeze expired",
                reason=f"freeze --for ended at {intent_mod.when(record['until'])}",
                expect_revision=record.get("revision"), now=now)
            if changed:
                frozen_by = record.get("set_by") or "unknown"
                record = after
                self.on_event("freeze_ended", "freeze ended; campaign resumed", [
                    f"the freeze set by {frozen_by} ran out at {intent_mod.when(_before.get('until'))}",
                    f"worker cap {after.get('worker_cap') or 'normal'}"], notify=True)
            else:
                latest, readable = intent_mod.read_checked(self.dir)
                if readable:
                    record = latest
        with self._lock:
            self.intent = (record or {}).get("intent") or intent_mod.RUNNING
            self.revision = (record or {}).get("revision", 0)
            halted = None
            if self.should_release() and not self.released:
                # A stop signal (SIGINT/TERM, Windows stop.request): its grace
                # period needs every worker running.
                self.released = True
            notes = []
            if self.intent in intent_mod.STOPS or self.abort:
                halted = None if self.abort else "stop"
                self.abort = True
                self.frozen = False
                self.limits = {}
                self._release_all()
            elif self.released:
                self.frozen = False
                self.limits = {}
                self._release_all()
            else:
                if self.intent == intent_mod.DRAINED_BY_OWNER and not self.drain:
                    halted = "drain"
                    self.drain = True
                self.owner_cap = (record or {}).get("worker_cap")
                owner = None
                if not self.halting:  # a drain under way is not undone, and drops the owner's limits
                    owner = 0 if self.intent == intent_mod.FROZEN else self.owner_cap
                notes = self._apply_limits(now, owner)
            state = self._state(now)
            self._wake.notify_all()
        if halted:
            self.on_halt(halted)
        for note in notes:
            self._notify(note, state)
        self._publish(state)
        return state

    # --- F4: limits -----------------------------------------------------------------------------

    def _running(self) -> int:
        return len([pid for pid, busy in self._activity() if busy and pid not in self.suspended])

    def _effective(self, limits):
        return min(limits.values()) if limits else None

    def _apply_limits(self, now, owner) -> list:
        """Combine the owner's limit with the governor's, apply the smallest; returns the governor's notes."""
        limits = {} if owner is None else {"owner": int(owner)}
        notes = []
        if self.governor is not None:
            try:
                notes = self.governor.update(running=self._running(), limit=self._effective(self.limits), now=now)
                limits.update(self.governor.limits)
            except Exception as exc:  # noqa: BLE001 -- a governor fault must not stop run control
                self.errors.append(f"governor: {type(exc).__name__}: {exc}")
                limits.update(getattr(self.governor, "limits", {}) or {})
        self.limits = limits
        effective = self._effective(limits)
        if effective == 0:
            self.frozen = True
            self.cap = None
            self._freeze_all()
        else:
            self.frozen = False
            self.cap = effective
            self._enforce_cap()
        return notes

    def binding_reasons(self) -> list:
        """The reasons whose limit is the one applied now."""
        effective = self._effective(self.limits)
        return [reason for reason, cap in self.limits.items() if cap == effective] if effective is not None else []

    def _limit_words(self, state) -> str:
        effective = self._effective(self.limits)
        if self.halting and effective is None:
            return "no limit (draining)" if self.drain and not self.abort else "released (stopping)"
        if effective is None:
            return f"no limit: all {self.workers} workers may run"
        if effective == 0:
            return f"all {self.workers} workers frozen ({', '.join(self.binding_reasons())})"
        return (f"at most {effective} of {self.workers} workers ({', '.join(self.binding_reasons())}); "
                f"{len(state.get('suspended_pids') or ())} suspended now")

    def _notify(self, note, state) -> None:
        reason, verb = note.get("reason"), note.get("verb")
        if verb in ("freeze", "thaw"):
            text = f"{verb} ({reason}): {note.get('text')}"
            others = {r: c for r, c in self.limits.items() if r != reason}
            lines = [f"applied: {self._limit_words(state)}",
                     ("other limits: " + ", ".join(f"{r} {('all frozen' if c == 0 else c)}"
                                                    for r, c in sorted(others.items()))) if others else None,
                     *(note.get("lines") or ()),
                     "no training is killed; frozen trainings continue unchanged"]
            if note.get("until"):
                lines.insert(1, f"until {intent_mod.when(note['until'], getattr(self.governor, 'zone', None))}")
        else:
            text, lines = note.get("text"), list(note.get("lines") or ())
        details = {"reason": reason, "verb": verb, "limits": dict(self.limits),
                   **({"old": note.get("old"), "new": note.get("new")} if "new" in note else {})}
        try:
            self.on_event(note.get("kind") or "governor", text, lines, notify=True,
                          priority=note.get("priority") or "default", details=details)
        except TypeError:  # an F3-style on_event without priority/details
            self.on_event(note.get("kind") or "governor", text, lines, notify=True)

    def _activity(self):
        pool = self.pool
        if pool is None or not hasattr(pool, "worker_activity"):
            return []
        try:
            return list(pool.worker_activity())
        except Exception:  # noqa: BLE001 -- an aborted pool has no workers
            return []

    def _do_suspend(self, pid) -> bool:
        try:
            if self._suspend_pid(pid):
                self.suspended.add(pid)
                return True
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"suspend {pid}: {type(exc).__name__}: {exc}")
        return False

    def _do_resume(self, pid) -> None:
        try:
            self._resume_pid(pid)
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"resume {pid}: {type(exc).__name__}: {exc}")
        self.suspended.discard(pid)

    def _release_all(self) -> None:
        for pid in sorted(self.suspended):
            self._do_resume(pid)

    def _freeze_all(self) -> None:
        for pid, _busy in self._activity():
            if pid not in self.suspended:
                self._do_suspend(pid)

    def _enforce_cap(self) -> None:
        activity = self._activity()
        live = {pid for pid, _busy in activity}
        busy = {pid for pid, is_busy in activity if is_busy}
        for pid in sorted(self.suspended - live):
            self._do_resume(pid)  # replaced by a pool rebuild, or gone
        for pid in sorted(pid for pid in self.suspended if pid not in busy):
            self._do_resume(pid)  # never keep an idle worker suspended (it may hold the queue lock)
        if self.cap is None:
            self._release_all()
            return
        running = sorted(pid for pid in busy if pid not in self.suspended)
        excess = len(running) - int(self.cap)
        if excess > 0:
            for pid in running[-excess:]:
                if self._do_suspend(pid):
                    # It may have finished between the read and the stop; an
                    # idle worker must not stay suspended.
                    now_busy = {p for p, is_busy in self._activity() if is_busy}
                    if pid not in now_busy:
                        self._do_resume(pid)
        elif excess < 0:
            waiting = sorted(pid for pid in self.suspended if pid in busy)
            for pid in waiting[:-excess]:
                self._do_resume(pid)

    def _state(self, now) -> dict:
        activity = self._activity()
        busy = sorted(pid for pid, is_busy in activity if is_busy)
        if self.abort:
            mode = "stopping"
        elif self.drain:
            mode = "draining"
        elif self.released:
            mode = "stopping (signal)"
        elif self.frozen:
            mode = "frozen"
        else:
            mode = "running"
        state = {"revision": self.revision, "intent": self.intent, "mode": mode,
                 "dispatch": "paused" if (self.frozen or self.halting or self.released) else
                 ("capped" if self.cap is not None else "open"),
                 "worker_cap": self.cap, "workers": self.workers, "worker_pids": [pid for pid, _ in activity],
                 "busy_pids": busy, "suspended_pids": sorted(self.suspended), "scheduler_pid": self.pid,
                 "errors": list(self.errors[-5:])}
        if self.governor is not None or self.limits:
            # F4: which limit applies, and why (owner, heat, rest, schedule, battery, ram).
            texts = getattr(self.governor, "texts", {}) or {}
            untils = getattr(self.governor, "until", {}) or {}
            state["owner_cap"] = self.owner_cap
            state["limits"] = {reason: {"cap": cap, "text": ("ctl freeze/light" if reason == "owner"
                                                            else texts.get(reason)),
                                        "until": untils.get(reason)} for reason, cap in self.limits.items()}
            state["reasons"] = self.binding_reasons()
            if self.governor is not None:
                try:
                    state["governor"] = self.governor.snapshot(now)
                except Exception as exc:  # noqa: BLE001
                    state["governor"] = {"error": f"{type(exc).__name__}: {exc}"}
        return state

    def _history(self, row: dict) -> None:
        """F5: append a row to control_history.jsonl when what is applied changes."""
        key = (row.get("mode"), row.get("frozen"), row.get("cap"), tuple(row.get("reasons") or ()), row.get("intent"))
        if key == self._last_history:
            return
        self._last_history = key
        record = {"ts": self.clock(), "workers": self.workers, "scheduler_pid": self.pid, **row}
        try:
            with open(os.path.join(self.dir, intent_mod.CONTROL_HISTORY_FILE), "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True) + "\n")
        except OSError as exc:
            self.errors.append(f"{intent_mod.CONTROL_HISTORY_FILE}: {exc}")

    def _publish(self, state: dict) -> None:
        self._history({"mode": state.get("mode"), "frozen": state.get("mode") == "frozen",
                       "cap": state.get("worker_cap"), "reasons": list(state.get("reasons") or ()),
                       "intent": state.get("intent")})
        comparable = {k: v for k, v in state.items() if k not in ("errors", "governor")}
        now = self.clock()
        if comparable == self._last_state and not (
                "governor" in state and (self._last_publish is None or now - self._last_publish >= GOVERNOR_PUBLISH_S)):
            return
        self._last_state = comparable
        self._last_publish = now
        record = {**state, "applied_at": now}
        try:
            platform_files.atomic_write_text(os.path.join(self.dir, intent_mod.CONTROL_STATE_FILE),
                                             json.dumps(record, indent=2, sort_keys=True) + "\n",
                                             fsync=True)  # F8b (S11)
        except OSError as exc:
            self.errors.append(f"control_state.json: {exc}")
