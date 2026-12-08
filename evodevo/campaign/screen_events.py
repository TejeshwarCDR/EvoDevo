"""F5 notifications and heartbeats of an E3 screen (``python -m evodevo.extension amend3 screen``).

Standard library only. A screen does not run under the campaign scheduler,
so it has no event stream of its own; the screen command wraps its work in
:class:`ScreenEvents`, which sends to the machine's alert topic:

- ``screen started`` (default priority): tasks, fallbacks, workers;
- one ``screen decision`` per measured task (default): PASS or FAIL with the
  gate (FLOOR, CEILING, incomplete measurements), the D6 PPO budget and the
  D16 K (PPO seeds). **No fitness**: the proxy, random-body and minimum
  return values stay in the decisions file;
- ``screen interrupted`` (default) or ``screen FAILED`` (high).

While the screen runs, a daemon thread posts a heartbeat every 30 min to
``heartbeat_topic`` (state RUNNING, trainings counted from the measurement
files), and a last one at the end, so the fleet check sees a silent screen
machine as it would a silent campaign. Nothing here can fail the screen:
every send is guarded, and the measurement files are only read.

Every row is journalled in ``<screen out>/events.jsonl``; identical titles
are not sent twice within 30 min (``ntfy.Deduper``).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
import uuid

from . import heartbeat as heartbeat_mod
from . import localcfg, machine, ntfy

MEASUREMENT_FILES = ("curves.jsonl", "noise.jsonl", "random.jsonl")


def _count_rows(path) -> int:
    try:
        with open(path, "rb") as handle:
            return sum(1 for line in handle if line.strip())
    except OSError:
        return 0


def decision_text(task: str, decision: dict) -> tuple[str, list]:
    """(title text, lines) for one task's screen decision; never a fitness value."""
    if not decision.get("measurements_complete"):
        verdict, gate = "FAIL", "incomplete measurements"
    elif decision.get("passed"):
        verdict, gate = "PASS", None
    else:
        gates = [name for name in ("FLOOR", "CEILING") if decision.get(name)]
        verdict, gate = "FAIL", "+".join(gates) or "gate"
    budget = decision.get("ppo_timesteps")
    seeds = decision.get("ppo_seeds")
    budget_words = f"{budget:,} PPO steps" if isinstance(budget, int) else f"{budget} PPO steps"
    text = f"screen decision {task}: {verdict}" + (f" ({gate})" if gate else "") + f", budget {budget_words}, K {seeds}"
    lines = [f"task {task}: {verdict}" + (f" - {gate}" if gate else ""),
             f"D6 budget {budget_words}" + (f" (branch {decision['D6'].get('branch')})"
                                            if isinstance(decision.get("D6"), dict) and decision["D6"].get("branch")
                                            else ""),
             f"D16 K = {seeds} PPO seed(s)",
             f"FLOOR {'yes' if decision.get('FLOOR') else 'no'}, CEILING {'yes' if decision.get('CEILING') else 'no'}",
             "fitness values are in the decisions file only"]
    return text, lines


class ScreenEvents:
    def __init__(self, config: dict | None, *, tasks, fallbacks, workers, out_dir, publish=None, clock=time.time,
                 heat_reader=None, heartbeat_every_s: float = heartbeat_mod.EVERY_S, out=None):
        self.config = localcfg.normalize(config) if config is not None else None
        self.tasks = list(tasks)
        self.fallbacks = dict(fallbacks or {})
        self.workers = workers
        self.out_dir = str(out_dir)
        self.publish = publish
        self.clock = clock
        self.heat_reader = heat_reader or machine.read_heat
        self.every_s = float(heartbeat_every_s)
        self.out = out or (lambda line: print(line, flush=True))
        self.screen_id = "screen-" + (os.path.basename(os.path.abspath(self.out_dir)) or "e3")
        self.started_at = self.clock()
        self.state = "RUNNING"
        self.decided = 0
        self._samples = []  # (ts, trainings done) of this process, for "trainings in the last 24 h"
        self._stop = threading.Event()
        self._thread = None
        self.dedup = ntfy.Deduper().seed(ntfy.tail_jsonl(os.path.join(self.out_dir, "events.jsonl")))
        if self.config is not None:
            try:
                self.zone = localcfg.zone(self.config)
            except localcfg.LocalConfigError:
                self.zone = dt.timezone.utc
        else:
            self.zone = dt.timezone.utc
        # OPS: the shared delivery path; no watchdog runs beside a screen, so its heartbeat thread retries.
        self.courier = ntfy.Courier(lambda: localcfg.ntfy_target(self.config) if self.config is not None else None,
                                    self.out_dir, source="screen", zone=self.zone, publish=publish, clock=clock)

    @classmethod
    def from_path(cls, path, **kwargs) -> "ScreenEvents":
        """Load ``campaign.local.yaml`` (explicit path, else $EVODEVO_NOTIFY_CONFIG, else ./campaign.local.yaml).

        A missing file means no notifications; a malformed one is an error (as for a launch)."""
        resolved = localcfg.config_path(path)
        if not os.path.isfile(resolved):
            if path:
                raise localcfg.LocalConfigError(f"--local-config {path} does not exist")
            return cls(None, **kwargs)
        return cls(localcfg.load(resolved), **kwargs)

    # --- sending ------------------------------------------------------------------------------------

    @property
    def machine(self) -> str:
        return (self.config or {}).get("machine_id", "?")

    def when(self, epoch) -> str:
        return dt.datetime.fromtimestamp(float(epoch), self.zone).strftime("%Y-%m-%d %H:%M %Z")

    def emit(self, kind, text, lines=(), *, priority="default", tags=("microscope",)) -> dict:
        now = self.clock()
        title = f"[{self.machine}] {self.screen_id}: {text}"
        body = "\n".join([self.when(now), *[str(line) for line in lines if line]])
        target = localcfg.ntfy_target(self.config) if self.config is not None else None
        row = {"id": uuid.uuid4().hex, "ts": now, "kind": kind, "title": title, "body": body, "priority": priority,
               "tags": list(tags), "notify": target is not None, "source": "screen"}
        if target is not None and not self.dedup.allow(title, now, body):
            target, row["notify"] = None, False
            row["suppressed"] = f"identical notification sent less than {ntfy.DEDUP_WINDOW_S // 60} min ago"
        if target is not None:
            delivery = self.courier.send(title, body, priority, list(tags), kind=kind, message_id=row["id"],
                                         target=target)
            row["delivery"] = "delivered" if delivery.ok else "failed"
            if not delivery.ok:
                row.update(error=delivery.error, cause=delivery.cause, queued=delivery.queued)
                if not delivery.handled:
                    self.dedup.forget(title, body)
                self.out(f"(screen notification NOT sent: {delivery.error})")
        else:
            row["delivery"] = "journal_only"
        try:
            os.makedirs(self.out_dir, exist_ok=True)
            with open(os.path.join(self.out_dir, "events.jsonl"), "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, sort_keys=True) + "\n")
        except OSError:
            pass
        return row

    # --- events -------------------------------------------------------------------------------------

    def started(self) -> dict:
        plan = ", ".join(f"{task}" + (f" (fallback {self.fallbacks[task]})" if task in self.fallbacks else "")
                         for task in self.tasks)
        row = self.emit("screen_start", f"screen started: {plan}",
                        [f"workers {self.workers}", f"output {self.out_dir}",
                         "decisions are sent per task when the screen ends; no fitness values"])
        self.beat()
        return row

    def decisions(self, record: dict) -> list:
        rows = []
        measured = record.get("tasks") or {}
        selected = record.get("selected") or {}
        for task, decision in measured.items():
            text, lines = decision_text(task, decision)
            slot = next((primary for primary, chosen in selected.items() if chosen == task), None)
            if slot is not None:
                lines.append(f"selected for the {slot} slot" if slot != task else "selected (primary)")
            else:
                fallback = self.fallbacks.get(task)
                lines.append(f"not selected; its fallback {fallback} was screened" if fallback and fallback in measured
                             else "not selected")
            rows.append(self.emit("screen_decision", text, lines))
            self.decided += 1
        missing = [task for task in self.tasks if task not in selected]
        if missing:
            rows.append(self.emit("screen_decision", f"screen: no task selected for {', '.join(missing)}",
                                  ["every candidate of this slot failed a gate"], priority="high", tags=("warning",)))
        self.state = "COMPLETE"
        return rows

    def failed(self, exc: BaseException) -> dict:
        interrupted = isinstance(exc, (InterruptedError, KeyboardInterrupt))
        self.state = "STOPPED_BY_OWNER" if interrupted else "CRASHED"
        error = (str(exc).strip().splitlines() or [type(exc).__name__])[-1][:300]
        if interrupted:
            return self.emit("screen_interrupted", "screen interrupted",
                             [error, "the same command resumes the recorded measurements"], tags=("octagonal_sign",))
        return self.emit("screen_failed", f"screen FAILED: {type(exc).__name__}",
                         [error, "the same command resumes the recorded measurements"], priority="high",
                         tags=("warning", "rotating_light"))

    # --- heartbeats ---------------------------------------------------------------------------------

    def trainings_done(self) -> int:
        return sum(_count_rows(os.path.join(self.out_dir, name)) for name in MEASUREMENT_FILES)

    def payload(self) -> dict:
        now = self.clock()
        done = self.trainings_done()
        self._samples.append((now, done))
        self._samples = [(ts, count) for ts, count in self._samples if now - ts <= heartbeat_mod.WINDOW_24H_S]
        heat = self.heat_reader()
        return {
            "format": heartbeat_mod.FORMAT, "machine_id": self.machine, "owner": (self.config or {}).get("owner"),
            "campaign_id": self.screen_id, "intent": "RUNNING" if self.state == "RUNNING" else self.state,
            "intent_since": self.started_at, "state": self.state, "state_since": self.started_at,
            "status": "running" if self.state == "RUNNING" else self.state.lower(),
            "workers_active": self.workers if self.state == "RUNNING" else 0, "workers": self.workers,
            "units_done": self.decided, "units_skipped": 0, "units_total": len(self.tasks),
            "progress_pct": None, "trainings_done": done, "trainings_planned": None,
            "trainings_24h": done - self._samples[0][1] if self._samples else 0,
            "temperature_c": heat.get("temperature_c") if heat.get("available") else None,
            "temperature": machine.heat_text(heat), "frozen_reasons": [],
            "last_event": heartbeat_mod.last_event(self.out_dir), "campaign_started_at": self.started_at,
            "ts": now, "time": self.when(now), "source": "screen", "legacy": False,
        }

    def beat(self) -> str:
        if self.config is None:
            return "not configured"
        return heartbeat_mod.post_quietly(self.config, self.payload, publish=self.publish, out=self.out,
                                          directory=self.out_dir)

    def flush_outbox(self):
        try:
            self.courier.flush()
        except Exception:  # noqa: BLE001 -- a notification never fails the screen
            pass

    def _loop(self):
        next_beat = time.monotonic() + self.every_s
        while not self._stop.wait(max(0.0, min(ntfy.OUTBOX_RETRY_S, next_beat - time.monotonic()))):
            self.flush_outbox()
            if time.monotonic() >= next_beat:
                next_beat = time.monotonic() + self.every_s
                self.beat()

    def __enter__(self) -> "ScreenEvents":
        self.started()
        if self.config is not None and self._thread is None and (
                localcfg.heartbeat_target(self.config) is not None or localcfg.ntfy_target(self.config) is not None):
            self._thread = threading.Thread(target=self._loop, name="screen-heartbeat", daemon=True)
            self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._stop.set()
        if exc is not None:
            try:
                self.failed(exc)
            except Exception:  # noqa: BLE001
                pass
        self.flush_outbox()
        self.beat()
        return False
