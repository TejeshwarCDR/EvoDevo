"""Amendment 3 (I5) scheduler event stream: per-machine ntfy notifications.

Standard library only. The scheduler calls the event methods below; each one
writes a line to ``events.jsonl`` in the campaign directory and, when an ntfy
target is configured (``localcfg.ntfy_target``), queues one notification on an
:class:`~evodevo.campaign.ntfy.AsyncNotifier`. Nothing here can raise into the
scheduler or block it: every public method is guarded, delivery happens on a
daemon thread with a bounded queue, retries and backoff, and a failure is only
logged (``events.jsonl`` row with ``delivery: failed``, plus a log warning).

Every title starts ``[machine_id] campaign_id``. Priorities: errors, stalls and
scheduler death ``high``; completion and drain ``default``; progress and summary
``low`` (routine start/end notices are ``low`` too).

A ticker thread (:meth:`start`) writes ``heartbeat.json`` every minute (the
watchdog's liveness signal) and runs the periodic checks: progress every
``progress_every_pct`` of each unit's real trainings (``progress.json``), ETA
shift, stall (no finished training for max(3 x p95 training time, 2 h) while
trainings are in flight), disk free and heat. A condition alert is sent when it starts,
again every 6 h while it lasts, and once when it clears.

F5: an identical notification (same title, same body apart from its
timestamps) is sent at most once per 30 min
(``ntfy.Deduper``, seeded from ``events.jsonl`` so a restarted scheduler does
not repeat its predecessor); a suppressed one is still journalled, with
``suppressed``. "campaign resumed" states the gap since the previous
scheduler's last heartbeat (first body line).

F3: the stall check counts *active* time only (``runcontrol.ActiveClock``):
time while the campaign is frozen does not count, and once the ticker runs, a
gap between two of its samples longer than 3 ticks (host sleep, lid closed)
does not count either. So sleep, lid-close and freezes never cause a stall
alert.

OPS: every message goes through ``ntfy.Courier`` (retries, delivery records in
``alerts.jsonl``, the outbox, the daily budget). ETAs are the measured ones of
``measure.campaign``; an ETA shift is reported only for the current unit, never
in a screen, when its measured p50 moved by at least ``eta_shift_alert_hours``
*and* 10% of the time that was left, at most once a day. A mirror failure is
reported at the second consecutive failure, then one recovery.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import logging
import os
import queue
import threading
import time
import uuid
from collections import deque

from evodevo.platform import files as platform_files
from evodevo.platform import process as platform_process

from . import heartbeat as heartbeat_mod
from . import localcfg, machine, measure, mirror, ntfy
from . import progress as progress_mod
from .runcontrol import ActiveClock

LOG = logging.getLogger("evodevo.campaign.events")

EVENTS_FILE = "events.jsonl"
HEARTBEAT_FILE = "heartbeat.json"
PROGRESS_FILE = "progress.json"
MIRROR_ALERT_FILE = "mirror_alert.json"

TICK_S = 60.0
PROGRESS_EVERY_S = 300.0
ETA_EVERY_S = 1800.0
PROBE_EVERY_S = 300.0
RENOTIFY_S = 6 * 3600.0
STALL_FACTOR = 3.0
STALL_MIN_S = 2 * 3600.0
STALL_UNKNOWN_S = 12 * 3600.0   # nothing measured and no prior: longer than any registered training
ETA_SHIFT_MIN_SHARE = 0.1       # ... of the time that was left
ETA_SHIFT_EVERY_S = 24 * 3600.0
MEASURE_MAX_AGE_S = 60.0
MIN_DURATION_SAMPLES = 5
INFRA_NOTIFY_PER_HOUR = 10
FLUSH_TIMEOUT_S = 20.0
NOTIFY_ATTEMPTS = ntfy.ATTEMPTS
NOTIFY_BACKOFF_S = ntfy.BACKOFF_S
EXIT_HEARTBEAT_TIMEOUT_S = 5.0  # F5: the last heartbeat at exit must not eat the flush budget

TAGS = {
    "campaign_start": ["rocket"], "phase_start": ["arrow_forward"], "phase_end": ["checkered_flag"],
    "block_start": ["arrow_forward"], "block_end": ["checkered_flag"],
    "reeval_start": ["repeat"], "reeval_end": ["checkered_flag"],
    "screen_start": ["microscope"], "screen_end": ["checkered_flag"],
    "run_complete": ["white_check_mark"], "progress": ["chart_with_upwards_trend"],
    "eta_shift": ["hourglass"], "infra_failure": ["warning"], "stall": ["rotating_light"],
    "control": ["joystick"], "freeze_ended": ["joystick"],
    "governor_freeze": ["snowflake"], "governor_thaw": ["sunny"], "overheat": ["fire", "rotating_light"],
    "no_temperature": ["thermometer", "warning"], "temperature_back": ["thermometer"],
    "disk_low": ["floppy_disk", "warning"], "heat": ["fire", "warning"],
    "cpu_headroom": ["warning"],
    "block_skipped": ["fast_forward"], "drained": ["octagonal_sign"], "complete": ["tada"],
    "milestone_failure": ["warning"], "mirror_failure": ["warning"],
    "mirror_recovered": ["ok"],
    "scheduler_exit": ["stop_button"], "scheduler_died": ["skull", "rotating_light"], "cleared": ["ok"],
    # F6: Amendment 3.1 screens and work units.
    "screen_decision": ["microscope"], "screen_failed": ["warning", "rotating_light"],
    "unit_released": ["outbox_tray"], "throughput_missing": ["warning"],
    "cpu_timeout": ["warning", "rotating_light"],
}


def _guarded(method):
    """Event methods never raise into the scheduler."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception:  # noqa: BLE001 -- notifications must never take down a campaign
            LOG.exception("campaign event %s failed (ignored)", method.__name__)
            return None
    return wrapper


def _hours(seconds):
    return "n/a" if seconds is None else f"{seconds / 3600:.1f} h"


class CampaignEvents:
    def __init__(self, root, campaign_id: str, config: dict | None = None, *, notifier="auto",
                 clock=None, heat_reader=None, disk_reader=None, measurement=None,
                 expected_training_s=None, plan: dict | None = None, throughput: dict | None = None):
        self.root = str(root)
        self.campaign_id = campaign_id
        self.config = localcfg.normalize(config or {})  # idempotent on an already-normalized dict
        self.machine = self.config["machine_id"]
        self.clock = clock or time.time
        self.heat_reader = heat_reader or machine.read_heat
        self.disk_reader = disk_reader or machine.disk_free_gb
        self.expected_training_s = expected_training_s
        self.plan = plan or {}
        try:
            self.zone = localcfg.zone(self.config)
        except localcfg.LocalConfigError:
            self.zone = dt.timezone.utc
        # OPS: what the campaign directory says (real trainings, measured ETAs); a callable() for tests.
        self._measure = measurement or (lambda: measure.campaign(self.root, self.clock(), zone=self.zone,
                                                                  throughput=throughput))
        self._measured = (None, None)  # (clock, measurement)
        self.target = localcfg.ntfy_target(self.config)
        if notifier == "auto":
            # One attempt here: the courier makes its own three, and keeps what still failed.
            notifier = (ntfy.AsyncNotifier(self._deliver, attempts=1, on_result=self._delivery_result)
                        if self.target else None)
        self.notifier = notifier
        self.courier = ntfy.Courier(lambda: self.target, self.root, source="scheduler", zone=self.zone,
                                    clock=self.clock, attempts=NOTIFY_ATTEMPTS, backoff_s=NOTIFY_BACKOFF_S,
                                    stop=getattr(notifier, "_stop", None))
        self._deliveries = {}   # event id -> ntfy.Delivery, until its result is recorded
        self.heartbeat_publish = None  # F5 tests: callable like ntfy.publish for the exit heartbeat
        # F5: no identical notification twice within 30 min, across scheduler restarts too.
        self.dedup = ntfy.Deduper().seed(ntfy.tail_jsonl(os.path.join(self.root, EVENTS_FILE)))
        # F5: the previous scheduler's last heartbeat, for the "resumed (gap ...)" notice.
        self._previous_beat = progress_mod.read_json(os.path.join(self.root, HEARTBEAT_FILE), None)
        self._lock = threading.RLock()
        self._file_lock = threading.Lock()
        self._stop = threading.Event()
        self._ticker = None
        self._event_worker = None
        self._pending = queue.Queue(maxsize=256)
        self._dropped_events = 0
        self._close_deadline = None
        self._started_at = self.clock()
        self._last_finish = None
        self._unit_started_at = self._started_at
        # F3: stall detection measures active time; ``paused`` is set by the
        # scheduler (True while frozen), gap detection is turned on by start().
        self._paused = lambda: False
        self._control_state = lambda: None
        self.active = ActiveClock(self.clock, max_step_s=float("inf"), paused=lambda: self._paused())
        self._last_finish_active = None
        self._unit_started_active = self.active.now()
        self._durations = deque(maxlen=200)
        self._inflight = 0
        self._unit_key = None
        self._conditions = {}      # name -> {"since", "notified_at"}
        self._infra_times = deque()
        self._infra_suppressed = 0
        self._progress_buckets = {}   # unit key -> the last 10% mark passed
        self._eta_baseline = None     # (unit key, p50 epoch, when it was measured)
        self._eta = None
        self._last_progress = None
        self._next_progress_at = 0.0
        self._next_eta_at = 0.0
        self._next_probe_at = 0.0
        self.last_alert = None
        self.exited = False

    # --- plumbing -----------------------------------------------------------------

    @property
    def notifying(self) -> bool:
        return self.notifier is not None

    def when(self, epoch) -> str:
        if epoch is None:
            return "n/a"
        return dt.datetime.fromtimestamp(float(epoch), self.zone).strftime("%Y-%m-%d %H:%M %Z")

    def title(self, text: str) -> str:
        return f"[{self.machine}] {self.campaign_id}: {text}"

    def set_run_control(self, paused, control_state=None):
        """F3: ``paused()`` is True while the campaign is frozen; ``control_state()`` goes into the heartbeat."""
        self._paused = paused
        if control_state is not None:
            self._control_state = control_state

    def _append(self, name, row):
        path = os.path.join(self.root, name)
        with self._file_lock:
            os.makedirs(self.root, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")

    def _write_json(self, name, data):
        path = os.path.join(self.root, name)
        os.makedirs(self.root, exist_ok=True)
        temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True, default=str)
            handle.flush()
            os.fsync(handle.fileno())  # F8b (S11): heartbeat/progress survive a power cut (A3 only)
        platform_files.replace(temporary, path)

    def emit(self, kind: str, text: str, lines=(), *, priority: str = "low", details=None, notify=True) -> dict:
        now = self.clock()
        body = "\n".join([f"{self.when(now)}", *[str(line) for line in lines if line is not None]])
        record = {"id": uuid.uuid4().hex, "ts": now, "kind": kind, "title": self.title(text), "body": body,
                  "priority": priority, "tags": TAGS.get(kind, []), "details": details or {},
                  "notify": bool(notify and self.notifier is not None)}
        if record["notify"] and not self.dedup.allow(record["title"], now, body):
            record["notify"] = False
            record["suppressed"] = f"identical notification sent less than {ntfy.DEDUP_WINDOW_S // 60} min ago"
        try:
            self._append(EVENTS_FILE, record)
        except OSError:
            LOG.exception("could not append to %s", EVENTS_FILE)
        if priority in ("high", "urgent"):
            self.last_alert = {"ts": now, "title": record["title"]}
        if record["notify"]:
            self.notifier.submit(record)
        return record

    def _deliver(self, record):
        delivery = self.courier.send(record["title"], record["body"], record["priority"], record["tags"],
                                     kind=record["kind"], message_id=record["id"])
        self._deliveries[record["id"]] = delivery
        if not delivery.ok:
            raise ntfy.NtfyError(delivery.error or f"not sent ({delivery.cause})", http_status=delivery.http_status,
                                 cause=delivery.cause)

    def _delivery_result(self, record, ok, error, attempts):
        delivery = self._deliveries.pop(record.get("id"), None)
        if delivery is None and not ok and record.get("title"):  # dropped before it was tried (queue full)
            delivery = ntfy.Delivery(False, cause="dropped", queued=self.courier.enqueue(record))
        row = {"ts": self.clock(), "event_id": record.get("id"), "kind": record.get("kind"),
               "delivery": "delivered" if ok else "failed", "attempts": delivery.attempts if delivery else attempts}
        if error:
            row["error"] = error
        if delivery is not None and not ok:
            row.update(cause=delivery.cause, queued=delivery.queued, folded=delivery.folded)
        if not ok and record.get("title") and not (delivery and delivery.handled):
            self.dedup.forget(record["title"], record.get("body"))  # a failed send does not block a later one
        try:
            self._append(EVENTS_FILE, row)
        except OSError:
            LOG.exception("could not record a delivery result")

    # --- scheduler events -------------------------------------------------------------

    @_guarded
    def campaign_start(self, *, config_hash, commit, workers, eta=None, resumed=False, cpu_profile=None):
        mean, p95 = (eta or (None, None))
        stop = self.stop_dispatch_at()
        lines = [f"config hash {config_hash}", f"commit {commit or 'unknown'}",
                 f"workers {workers}" + (f" ({cpu_profile})" if cpu_profile else ""),
                 f"ETA mean {self.when(mean)}, p95 {self.when(p95)}"]
        if stop:
            lines.append(f"stop_dispatch_at {self.when(stop)} (p95 margin {_hours(stop - p95 if p95 else None)})")
        lines.append(f"time zone {self.config['timezone']}")
        if eta and mean:
            self._eta = (mean, p95)
        text, gap = "campaign start", None
        if resumed:
            text = "campaign resumed"
            beat = self._previous_beat if isinstance(self._previous_beat, dict) else {}
            if isinstance(beat.get("ts"), (int, float)):
                gap = max(0.0, self.clock() - float(beat["ts"]))
                lines.insert(0, f"gap {_hours(gap)} since the previous scheduler's last heartbeat at "
                                f"{self.when(beat['ts'])} ({beat.get('state') or 'unknown'})")
            else:
                lines.insert(0, "gap unknown (no earlier heartbeat.json)")
        self.emit("campaign_start", text, lines, priority="default",
                  details={"config_hash": config_hash, "commit": commit, "workers": workers, "resumed": resumed,
                           "gap_s": gap})

    @_guarded
    def unit_start(self, key, kind, task, *, phase_starts=False, throughput_source=None):
        with self._lock:
            self._unit_key = key
            self._unit_started_at = self.clock()
            self._unit_started_active = self.active.now()
            self._last_finish = None
            self._last_finish_active = None
            self._durations.clear()  # a new block may have a different training time
        details = {"unit": key}
        if throughput_source is not None:
            details["throughput_source"] = throughput_source
        if kind == "phase":
            if key == task:
                return self.emit("phase_start", f"phase {task} start", priority="low", details=details)
            text = f"block {key} start" + (f" (phase {task} starts)" if phase_starts else "")
            return self.emit("block_start", text, priority="low", details={**details, "task": task})
        if kind == "screen":
            return self.emit("screen_start", f"screen {key} start", [f"primary {task}"], priority="low", details=details)
        label = "re-evaluation" if kind == "reeval" else kind
        return self.emit("reeval_start", f"{label} {key} start", priority="low", details=details)

    def measurement(self, max_age_s: float = MEASURE_MAX_AGE_S) -> dict | None:
        """``measure.campaign`` of this campaign, at most ``max_age_s`` old; None when it cannot be read."""
        stamp, data = self._measured
        now = self.clock()
        if stamp is None or not 0 <= now - stamp <= max_age_s:
            try:
                data = self._measure()
            except Exception:  # noqa: BLE001 -- a figure in a message, never a reason to fail
                LOG.exception("campaign measurement failed")
                data = None
            self._measured = (now, data)
        return data

    def unit_measurement(self, key=None, max_age_s: float = MEASURE_MAX_AGE_S) -> dict | None:
        data = self.measurement(max_age_s)
        key = key or self._unit_key or (data or {}).get("current")
        return next((u for u in (data or {}).get("units", ()) if u["key"] == key), None)

    def eta_line(self, unit) -> str:
        """The unit's ETA in one line: measured, or labelled as a prior."""
        if not unit or unit.get("eta_p50") is None:
            return "ETA not measured yet"
        margin = unit.get("margin_s")
        return (f"ETA p50 {self.when(unit['eta_p50'])}, p95 {self.when(unit['eta_p95'])} ({unit['eta_source']})"
                + (f"; margin to its cutoff {_hours(margin)}" if margin is not None else ""))

    @_guarded
    def unit_end(self, key, kind, task, *, phase_ends=False, duration_s=None):
        lines = [f"duration {_hours(duration_s)}"]
        data, unit = self.measurement(0), self.unit_measurement(key)
        if unit:
            lines.append(f"{unit['real_done']} trainings" +
                         (f", {unit['invalid']} invalid slots" if unit.get("invalid") else "") +
                         (f", {unit['cache_hits']} cache hits" if unit.get("cache_hits") else "") +
                         (f", {unit['excluded']} excluded" if unit.get("excluded") else ""))
        if data:
            lines.append(f"overall {data['real_pct']:.1f}% of the expected trainings")
        if kind == "phase":
            if key == task:
                return self.emit("phase_end", f"phase {task} end", lines, priority="low", details={"unit": key})
            text = f"block {key} end" + (f" (phase {task} ends)" if phase_ends else "")
            return self.emit("block_end", text, lines, priority="low", details={"unit": key, "task": task})
        if kind == "screen":
            return self.emit("screen_end", f"screen {key} end", lines, priority="low", details={"unit": key})
        label = "re-evaluation" if kind == "reeval" else kind
        return self.emit("reeval_end", f"{label} {key} end", lines, priority="low", details={"unit": key})

    @_guarded
    def run_complete(self, run_key, *, evaluations, budget, valid, duration_s, best_fitness=None):
        share = (valid / evaluations) if evaluations and valid is not None else None
        unit = self.unit_measurement(max_age_s=0)
        place = None
        if unit and unit.get("runs_total"):
            place = f"unit {unit['key']}: run {unit['runs_done']}/{unit['runs_total']}"
        elif self._unit_key:
            place = f"unit {self._unit_key}"
        lines = [place, self.eta_line(unit), f"evaluations {evaluations}/{budget}",
                 f"valid share {share:.1%}" if share is not None else "valid share n/a",
                 f"duration {_hours(duration_s)}"]
        details = {"run_key": run_key, "evaluations": evaluations, "valid": valid, "duration_s": duration_s,
                   "unit": self._unit_key}
        if self.config["summary_include_fitness"] and best_fitness is not None:
            lines.append(f"best fitness {best_fitness:.4f}")
            details["best_fitness"] = best_fitness
        self.emit("run_complete", f"run {run_key} complete", lines, priority="low", details=details)

    @_guarded
    def training_finished(self, duration_s=None):
        now = self.clock()
        active_now = self.active.now()
        with self._lock:
            self._last_finish = now
            self._last_finish_active = active_now
            if isinstance(duration_s, (int, float)) and duration_s > 0:
                self._durations.append(float(duration_s))
        self._condition("stall", False, "trainings finishing again")

    @_guarded
    def set_inflight(self, count):
        with self._lock:
            self._inflight = int(count or 0)

    @_guarded
    def infra_failure(self, run_key, eval_index, ppo_k=None, error=None):
        now = self.clock()
        summary = (str(error or "unknown").strip().splitlines() or ["unknown"])[-1][:300]
        details = {"run_key": run_key, "eval_index": eval_index, "ppo_k": ppo_k, "error": summary}
        with self._lock:
            while self._infra_times and self._infra_times[0] < now - 3600:
                self._infra_times.popleft()
            allowed = len(self._infra_times) < INFRA_NOTIFY_PER_HOUR
            if allowed:
                self._infra_times.append(now)
                suppressed, self._infra_suppressed = self._infra_suppressed, 0
            else:
                self._infra_suppressed += 1
        lines = [f"run {run_key}", f"evaluation index {eval_index}" + (f", PPO seed k={ppo_k}" if ppo_k is not None else ""),
                 f"error: {summary}"]
        if allowed and suppressed:
            lines.append(f"({suppressed} further infra failures were journalled without a notification)")
        self.emit("infra_failure", f"infra failure in {run_key}", lines, priority="high", details=details,
                  notify=allowed)

    @_guarded
    def block_skipped(self, key, details):
        lines = [f"rule {details.get('rule')}", f"projected p95 finish {details.get('projected_p95_finish', 'n/a')}",
                 f"stop_dispatch_at {details.get('stop_dispatch_at', 'n/a')}"]
        if details.get("skipped_sources"):
            lines.append(f"skipped sources {details['skipped_sources']}")
        self.emit("block_skipped", f"block {key} skipped", lines, priority="default", details=dict(details))

    @_guarded
    def drained(self, key, stop_dispatch_at):
        snapshot = self._progress_now()
        lines = [f"stop_dispatch_at {stop_dispatch_at} passed; in-flight trainings finished", f"unit {key}"]
        if snapshot:
            lines += [f"runs complete {snapshot['runs_complete']}/{snapshot['runs_total']}",
                      f"trainings {snapshot['trainings_done']}/{snapshot['trainings_planned']} "
                      f"({snapshot['progress_pct']:.1f}%)"]
        self.emit("drained", "campaign DRAINED", lines, priority="default",
                  details={"unit": key, "stop_dispatch_at": stop_dispatch_at})

    @_guarded
    def complete(self, *, wall_clock, evaluations, infra_failures, infra_failure_rate, trainings=None):
        lines = [f"total wall clock {wall_clock}", f"trainings {trainings}" if trainings is not None else None,
                 f"evaluations {evaluations}",
                 f"infra failures {infra_failures} ({infra_failure_rate:.2%})"]
        self.emit("complete", "campaign complete", lines, priority="default")

    @_guarded
    def milestone_failure(self, key, missing=None, error=None):
        lines = [f"package {key}", f"missing {missing}" if missing else None, f"error {error}" if error else None]
        self.emit("milestone_failure", f"milestone package {key} failed", lines, priority="high",
                  details={"unit": key, "missing": missing, "error": error})

    @_guarded
    def mirror_result(self, ok, error=None):
        """OPS: one mirror sync. HIGH at the second consecutive failure, then one "mirror recovered"."""
        state = progress_mod.read_json(os.path.join(self.root, MIRROR_ALERT_FILE), {}) or {}
        step = mirror.failure_step(state, bool(ok), self.clock())
        if step == "alert":
            self.emit("mirror_failure", f"mirror sync failed {state['failures']} times in a row",
                      [f"error {error}" if error else None,
                       "results have no verified second copy until a sync succeeds"], priority="high",
                      details={"error": error, "failures": state["failures"]})
        elif step == "recovered":
            self.emit("mirror_recovered", "mirror recovered", ["the last sync was verified"], priority="default")
        elif not ok:
            self.emit("mirror_failure", "mirror sync failed (first failure)", [f"error {error}" if error else None],
                      details={"error": error, "failures": state["failures"]}, notify=False)
        if not ok or step:
            self._write_json(MIRROR_ALERT_FILE, state)

    @_guarded
    def scheduler_exit(self, *, clean: bool, status=None, reason=None):
        with self._lock:
            if self.exited:
                return
            self.exited = True
        lines = [f"manifest status {status or 'unknown'}"]
        if reason:
            lines.append(f"reason: {reason}")
        if clean:
            self.emit("scheduler_exit", f"scheduler exit (clean, {status or 'unknown'})", lines, priority="default",
                      details={"clean": True, "status": status})
        else:
            self.emit("scheduler_died", "scheduler exit NOT clean", lines, priority="high",
                      details={"clean": False, "status": status, "reason": reason})
        self._heartbeat(state="exited_clean" if clean else "exited_error")
        self._exit_heartbeat()

    def _exit_heartbeat(self):
        """F5: the fleet sees the final intent (stopped, crashed, complete) even when the watchdog is already gone."""
        if localcfg.heartbeat_target(self.config) is None:
            return
        publish = self.heartbeat_publish or functools.partial(ntfy.publish, timeout=EXIT_HEARTBEAT_TIMEOUT_S)
        try:
            payload = heartbeat_mod.build(self.root, self.config, now=self.clock(), scheduler_alive=False,
                                          source="scheduler", scheduler_heartbeat_ts=self.clock())
            heartbeat_mod.post(self.config, payload, publish=publish, directory=self.root, attempts=1)
        except Exception:  # noqa: BLE001 -- a heartbeat never takes down the exit path
            LOG.warning("exit heartbeat not sent", exc_info=True)

    # --- periodic checks ----------------------------------------------------------------

    def stop_dispatch_at(self):
        text = (self.plan.get("amendment3") or {}).get("stop_dispatch_at")
        if not text:
            return None
        try:
            return dt.datetime.fromisoformat(text).timestamp()
        except ValueError:
            return None

    def _condition(self, name, active, text, lines=(), *, details=None, kind=None):
        """Notify when a condition starts, every 6 h while it lasts, and once when it clears.

        ``kind`` (3.2a): the event kind when it differs from the condition's name (one disk_low per watched path)."""
        now = self.clock()
        with self._lock:
            state = self._conditions.get(name)
            if active:
                if state is None:
                    state = self._conditions[name] = {"since": now, "notified_at": None}
                due = state["notified_at"] is None or now - state["notified_at"] >= RENOTIFY_S
                if due:
                    state["notified_at"] = now
            else:
                if state is None:
                    return None
                del self._conditions[name]
                due = state["notified_at"] is not None
        if active and due:
            return self.emit(kind or name, text, lines, priority="high", details=details)
        if not active and due:
            return self.emit("cleared", f"{kind or name} cleared: {text}", lines, priority="default", details=details)
        return None

    def expected_s(self):
        """(p95 training wall seconds, source) of the current unit: observed, recorded, or the estimate's prior."""
        with self._lock:
            samples = list(self._durations)
            key = self._unit_key
        if len(samples) >= MIN_DURATION_SAMPLES:
            return measure.quantile(samples, 0.95), "observed p95"
        unit = self.unit_measurement(key, PROGRESS_EVERY_S) if key else None
        if unit and unit.get("wall_p95_s") and unit["real_done"] >= MIN_DURATION_SAMPLES:
            return unit["wall_p95_s"], "recorded p95"
        if self.expected_training_s is not None:
            try:
                value = self.expected_training_s(key)
            except Exception:  # noqa: BLE001 -- a missing prior only disables the check
                value = None
            if value:
                return float(value), "estimate prior"
        return None, None

    @_guarded
    def check_stall(self):
        active_now = self.active.now()
        expected, source = self.expected_s()
        with self._lock:
            inflight = self._inflight
            reference = (self._last_finish_active if self._last_finish_active is not None
                         else self._unit_started_active)
        idle = active_now - reference  # active time only: not frozen, not asleep (F3)
        threshold = max(STALL_FACTOR * expected, STALL_MIN_S) if expected is not None else STALL_UNKNOWN_S
        rule = (f"max(3 x {_hours(expected)} p95 training time, {_hours(STALL_MIN_S)}); {source}"
                if expected is not None else "no training measured yet")
        stalled = inflight > 0 and idle > threshold
        if stalled:
            self._condition("stall", True, f"no finished training for {_hours(idle)}",
                            [f"threshold {_hours(threshold)} = {rule}; "
                             "active time only (frozen and sleeping time excluded)",
                             f"trainings in flight {inflight}", f"unit {self._unit_key}"],
                            details={"idle_s": idle, "threshold_s": threshold, "inflight": inflight})
        elif inflight > 0 and "stall" in self._conditions and idle <= threshold:
            self._condition("stall", False, "trainings finishing again")

    @_guarded
    def check_disk(self):
        limit = self.config["disk_free_alert_gb"]
        free = self.disk_reader(self.root)
        if free is not None:
            self._condition("disk_low", free < limit, f"disk free {free:.1f} GB (alert below {limit:g} GB)",
                            [f"path {self.root}"], details={"free_gb": free, "limit_gb": limit})
        # 3.2a: campaign.local.yaml disk_watch (lab2: the system drive C: besides the results drive D:).
        for path in self.config.get("disk_watch") or ():
            free = self.disk_reader(path)
            if free is not None:
                self._condition(f"disk_low {path}", free < limit,
                                f"disk free {free:.1f} GB on {path} (alert below {limit:g} GB)", [f"path {path}"],
                                details={"free_gb": free, "limit_gb": limit, "path": path}, kind="disk_low")

    @_guarded
    def check_heat(self):
        heat = self.heat_reader()
        if not heat or not heat.get("available"):
            return  # WSL and sensor-less machines: quietly nothing
        self._condition("heat", bool(heat.get("hot")), f"heat: {machine.heat_text(heat)}",
                        [f"source {heat.get('source')}"], details=dict(heat))

    def _progress_now(self):
        try:
            return progress_mod.compute(self.root, self.clock())
        except Exception:  # noqa: BLE001
            LOG.exception("progress computation failed")
            return None

    @_guarded
    def check_progress(self):
        snapshot = self._progress_now()
        if not snapshot or not snapshot["units"]:
            return
        self._last_progress = snapshot
        data = self.measurement()
        if data:
            self._eta = (data["eta"]["p50"], data["eta"]["p95"]) if data["eta"]["p50"] else self._eta
        self._write_progress(snapshot)
        step = self.config["progress_every_pct"]
        for unit in (data or {}).get("units", ()):
            if unit["status"] not in ("running", "complete") or not unit.get("real_expected"):
                continue
            pct = 100.0 * unit["real_done"] / unit["real_expected"]
            bucket = int(pct // step)
            last = self._progress_buckets.setdefault(unit["key"], bucket)
            # A (re)start does not re-announce marks already passed; 100% is the unit's end notice.
            if bucket <= last:
                continue
            self._progress_buckets[unit["key"]] = bucket
            if unit["status"] == "complete" or bucket * step >= 100:
                continue
            lines = [f"trainings {unit['real_done']} of {unit['real_expected']} expected"]
            if unit.get("evaluations_total"):
                lines += [f"evaluations {unit['evaluations_done']}/{unit['evaluations_total']}",
                          f"runs complete {unit['runs_done']}/{unit['runs_total']}"]
            lines += [self.eta_line(unit), f"campaign: {data['real_pct']:.1f}% of the expected trainings"]
            self.emit("progress", f"{unit['key']}: progress {bucket * step:g}%", lines, priority="low",
                      details={"unit": unit["key"], "progress_pct": pct})

    def _write_progress(self, snapshot):
        mean, p95 = self._eta or (None, None)
        expected, source = self.expected_s()
        data = {"updated_at": self.clock(), "progress": snapshot,
                "eta": {"mean_epoch": mean, "p95_epoch": p95},
                "expected_training_s": expected, "expected_training_source": source,
                "last_alert": self.last_alert, "machine_id": self.machine}
        try:
            self._write_json(PROGRESS_FILE, data)
        except OSError:
            LOG.exception("could not write %s", PROGRESS_FILE)

    @_guarded
    def check_eta(self):
        """Report a real ETA shift of the current unit (module docstring: OPS)."""
        data = self.measurement()
        if not data:
            return
        if data["eta"]["p50"] is not None:
            self._eta = (data["eta"]["p50"], data["eta"]["p95"])
        unit = self.unit_measurement(data.get("current"))
        if not unit or unit["kind"] == "screen" or unit.get("eta_p50") is None or unit.get("eta_source") != "measured":
            return
        now, p50 = self.clock(), float(unit["eta_p50"])
        if self._eta_baseline is None or self._eta_baseline[0] != unit["key"]:
            self._eta_baseline = (unit["key"], p50, now)
            return
        _key, was, since = self._eta_baseline
        shift = p50 - was
        if abs(shift) < self.config["eta_shift_alert_hours"] * 3600 or \
                abs(shift) < ETA_SHIFT_MIN_SHARE * max(0.0, was - since):
            return
        last = max((row["ts"] for row in ntfy.tail_jsonl(os.path.join(self.root, EVENTS_FILE), 1024 * 1024)
                    if row.get("kind") == "eta_shift" and row.get("title") and isinstance(row.get("ts"), (int, float))),
                   default=None)
        if last is not None and 0 <= now - last < ETA_SHIFT_EVERY_S:
            return
        lines = [f"unit {unit['key']}: measured p50 was {self.when(was)}, now {self.when(p50)} "
                 f"({shift / 3600:+.1f} h)", self.eta_line(unit)]
        self._eta_baseline = (unit["key"], p50, now)
        self.emit("eta_shift", f"{unit['key']}: ETA shift {shift / 3600:+.1f} h", lines, priority="default",
                  details={"unit": unit["key"], "shift_h": shift / 3600, "p50_epoch": p50, "p95_epoch": unit["eta_p95"]})

    def _heartbeat(self, state="running"):
        try:
            self._write_json(HEARTBEAT_FILE, {
                "ts": self.clock(), "pid": os.getpid(), "pgid": platform_process.process_group_id(), "state": state,
                "campaign_id": self.campaign_id, "machine_id": self.machine, "started_at": self._started_at,
                "unit": self._unit_key, "inflight": self._inflight,
                "last_training_finished_at": self._last_finish,
                **({"control": control} if (control := self._control_state()) else {})})
        except OSError:
            LOG.exception("could not write %s", HEARTBEAT_FILE)

    @_guarded
    def tick(self):
        """One round of periodic work; the ticker thread calls this every TICK_S."""
        now = self.clock()
        if self.exited:
            return
        self.active.advance()
        self._heartbeat()
        if now >= self._next_eta_at:
            self._next_eta_at = now + ETA_EVERY_S
            self.check_eta()
        if now >= self._next_progress_at:
            self._next_progress_at = now + PROGRESS_EVERY_S
            self.check_progress()
        if now >= self._next_probe_at:
            self._next_probe_at = now + PROBE_EVERY_S
            self.check_disk()
            self.check_heat()
        self.check_stall()

    def _run_ticker(self):
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(TICK_S)

    def enqueue(self, callback, *args, **kwargs):
        """Scheduler entry point. Callbacks do their I/O on the event worker."""
        if self._event_worker is None:
            return
        try:
            self._pending.put_nowait((callback, args, kwargs))
        except queue.Full:
            self._dropped_events += 1

    def _process_events(self):
        while not self._stop.is_set() or not self._pending.empty():
            try:
                callback, args, kwargs = self._pending.get(timeout=0.05)
            except queue.Empty:
                continue
            if self._dropped_events:
                count, self._dropped_events = self._dropped_events, 0
                LOG.warning("Dropped %s campaign event callbacks because the queue was full", count)
            try:
                callback(*args, **kwargs)
            except Exception:
                LOG.exception("Campaign event callback failed")
        if self.notifier is not None:
            self.notifier.close(max(0.0, self._close_deadline - time.monotonic()))

    def _spill(self):
        """What did not go out in time goes to the outbox: the watchdog sends it later."""
        for record in getattr(self.notifier, "take_unsent", list)():
            self.courier.enqueue(record)

    @_guarded
    def control(self, kind, text, lines=(), *, notify=False, details=None, priority="default"):
        """F3 run-control notices from the scheduler (freeze applied, freeze ended...).

        F4: governor freezes and thaws (kinds governor_freeze/governor_thaw,
        overheat, no_temperature, temperature_back) carry their own priority
        and their reason in ``details``."""
        return self.emit(kind if kind in TAGS else "control", text, lines, priority=priority,
                         details=details, notify=notify)

    @_guarded
    def start(self):
        if self._ticker is None:
            # The ticker samples the active clock every TICK_S; a longer gap
            # between samples means this process (or the host) was not running.
            self.active.max_step_s = 3 * TICK_S
            self._ticker = threading.Thread(target=self._run_ticker, name="campaign-events", daemon=True)
            self._ticker.start()
            self._event_worker = threading.Thread(target=self._process_events, name="campaign-event-queue", daemon=True)
            self._event_worker.start()

    @_guarded
    def close(self, timeout: float | None = None):
        """Stop the ticker and give queued notifications a bounded time to go out."""
        timeout = FLUSH_TIMEOUT_S if timeout is None else timeout
        self._close_deadline = time.monotonic() + timeout
        self._stop.set()
        if self._event_worker is not None:
            self._event_worker.join(max(0.0, self._close_deadline - time.monotonic()))
        elif self.notifier is not None:
            self.notifier.close(timeout)
        if self.notifier is not None:
            self._spill()
