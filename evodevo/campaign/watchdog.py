"""Independent campaign watchdog: daily summary and liveness alerts over ntfy.

    python3 -m evodevo.campaign.watchdog --campaign-dir DIR --local-config FILE
                                         [--legacy] [--summary-now]

STANDARD LIBRARY ONLY (guarded by tests/campaign/test_a3_watchdog.py): it must
keep working when the scheduler's environment is broken, so it never imports
numpy, torch, PyYAML, psutil or evogym, directly or through a package
``__init__``. ``campaign.local.yaml`` is read with ``localcfg``'s own parser.

It only reads the campaign directory (manifest, heartbeat, progress, journal,
run logs, alerts); its own state lives next to it in
``<output root>/.watchdog/<campaign id>.json``.

- **Daily summary** at ``daily_summary_time`` in the configured ``timezone``
  (not the system zone). The state file records the last summarised local
  date, so there is one summary per day across restarts; a summary missed
  while the machine slept goes out on wake, marked "late". Due times before
  the watchdog's first ever start are not caught up.
- **Liveness**: an alert when the scheduler heartbeat is older than
  ``heartbeat_stale_minutes`` or the scheduler process is gone while the
  campaign is neither complete nor drained (again every 6 h while it lasts,
  and once when it clears).
- ``--legacy`` watches an a2-style directory, which has no ``heartbeat.json``:
  the heartbeat is the newest of the scheduler-written files instead.
- ``--summary-now`` sends one summary immediately and exits (0 = delivered).

When the campaign completes or drains, the watchdog sends a final summary and exits.

F3 additions:

- **Sleep and reboot.** A gap between two of its own ticks longer than
  ``max(SLEEP_GAP_MIN_S, 3 x interval)`` means the machine slept (lid
  closed): "resumed after sleep (gap ...)". A watchdog that starts after a
  reboot (the boot time is later than its last recorded tick) sends "resumed
  after reboot (gap ...)". For ``heartbeat_stale_minutes`` after either, a
  stale heartbeat is measured from the wake-up, not from before the sleep, so
  a sleep never causes a stale-heartbeat alert.
- **Intent** (``intent.json``, F3 run control). When the intent is RUNNING and
  the scheduler process is gone, the watchdog marks it CRASHED (a
  compare-and-set; the auto-resume task then relaunches). This and the
  control log row it appends are the only writes the watchdog makes in the
  campaign directory, and only when ``intent.json`` exists. A campaign that
  the owner drained or stopped is not reported as dead or stale.

F5 additions:

- **Heartbeats** every 30 min (``heartbeat.EVERY_S``) to ``heartbeat_topic``,
  for the cloud fleet check; one more right after a sleep or reboot, and a
  last one when the campaign completes or drains. ``--legacy`` (the lab's
  L0 watch of its a2 campaign) posts them too, still read-only.
- **No identical notification twice within 30 min** (``ntfy.Deduper``; the
  sends are kept in the state file, so a restart does not repeat them).
- **Temperature** is sampled every tick into 10-minute buckets in the state
  file; the daily summary gives the last 24 h's min, average and max.
- The daily summary also gives the **intent** and the **frozen time in the
  last 24 h by reason** (``control_history.jsonl``, see ``heartbeat.frozen_time``).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path
import time

from evodevo.platform import files as platform_files
from evodevo.platform import system as platform_system

from . import heartbeat as heartbeat_mod
from . import intent as intent_mod
from . import localcfg, machine, ntfy
from . import progress as progress_mod

TERMINAL = ("complete", "DRAINED")
LATE_AFTER_S = 15 * 60
RENOTIFY_S = 6 * 3600
INTERVAL_S = 60.0
PROGRESS_FRESH_S = 3 * 3600
SLEEP_GAP_MIN_S = 300.0
BOOT_TOLERANCE_S = 120.0
RELAUNCH_GRACE_S = 180.0  # an intent set this recently is not marked CRASHED (relaunch window)
TEMPERATURE_BUCKET_S = 600.0   # F5: temperature samples are kept as 10-min min/sum/count/max buckets
HEARTBEAT_RETRY_S = 300.0      # F5: a failed heartbeat is retried after this long
HEARTBEAT_POST_TIMEOUT_S = 30.0  # F8b (N4): a hanging post (DNS) never stalls the watchdog's other checks
LAUNCHING_AFTER_S = 600.0        # F8b (N5): no manifest or intent this long after start -> state LAUNCHING
ORPHAN_NAME = re.compile(r"^tmp[a-z0-9_]{8}$")  # tempfile's names for the atomic state writes
ORPHAN_MIN_AGE_S = 600.0
REPO_ROOT = Path(__file__).resolve().parents[2]
LEGACY_HEARTBEAT_FILES = ("dispatch_status.json", "journal.jsonl", "reeval.jsonl", "robustness.jsonl",
                          "manifest.json", "phase_metrics.json")
INFORMATIONAL_ALERTS = ("daily_heartbeat", "campaign_started", "campaign_complete", "drained",
                        "phase_started:", "phase_complete:", "block_skipped:")


def summary_due(now: float, state: dict, zone, at: str, late_after_s: float = LATE_AFTER_S):
    """The summary owed at ``now``, or None.

    -> {"date": local date it is for, "due_epoch", "late": bool}. The most
    recent due instant is today's ``at`` if it has passed, else yesterday's;
    it is owed unless that date was already summarised or it lies before the
    watchdog's first start (``state["initialized_at"]``).
    """
    hour, minute = (int(part) for part in at.split(":"))
    local = dt.datetime.fromtimestamp(now, zone)
    today = dt.datetime.combine(local.date(), dt.time(hour, minute), tzinfo=zone)
    due = today if local >= today else dt.datetime.combine(local.date() - dt.timedelta(days=1),
                                                           dt.time(hour, minute), tzinfo=zone)
    date = due.date().isoformat()
    floor = state.get("initialized_at")
    if floor is not None and due.timestamp() < floor:
        return None
    last = state.get("last_summary_date")
    if last is not None and last >= date:
        return None
    return {"date": date, "due_epoch": due.timestamp(), "late": now - due.timestamp() > late_after_s}


def _duration(seconds) -> str:
    if seconds is None:
        return "n/a"
    seconds = max(0.0, float(seconds))
    days, rest = divmod(seconds, 86400)
    return f"{int(days)}d {rest / 3600:.1f}h" if days else f"{rest / 3600:.1f}h"


def _hours_signed(seconds) -> str:
    return "n/a" if seconds is None else f"{seconds / 3600:+.1f} h"


def default_state_path(campaign_dir) -> str:
    campaign_dir = os.path.abspath(str(campaign_dir))
    return os.path.join(os.path.dirname(campaign_dir), ".watchdog", os.path.basename(campaign_dir) + ".json")


class Watchdog:
    def __init__(self, campaign_dir, config: dict, *, legacy=False, state_path=None, clock=None, sender=None,
                 heat_reader=None, disk_reader=None, out=None, boot_reader=None, interval_s=INTERVAL_S):
        self.dir = str(Path(campaign_dir).resolve())
        self.config = localcfg.normalize(config)
        self.zone = localcfg.zone(self.config)
        self.machine = self.config["machine_id"]
        self.legacy = bool(legacy)
        self.clock = clock or time.time
        self.heat_reader = heat_reader or machine.read_heat
        self.disk_reader = disk_reader or machine.disk_free_gb
        self.out = out or (lambda line: print(line, flush=True))
        self.target = localcfg.ntfy_target(self.config)
        self.sender = sender or self._publish
        self.state_path = self._outside_campaign(state_path or default_state_path(self.dir))
        self.summary_path = self._outside_campaign(default_state_path(self.dir) + ".daily")
        self.summary_lock = self._outside_campaign(self.summary_path + ".lock")
        if self.state_path in (self.summary_path, self.summary_lock):
            raise ValueError("watchdog state file overlaps daily-summary bookkeeping")
        self.started_at = self.clock()
        self.boot_reader = boot_reader or platform_system.boot_time
        self.interval_s = float(interval_s)
        self._previous_tick = None   # this process's previous tick (sleep detection)
        # Gap detection needs ticks at a regular interval: run() turns it on.
        # (Tests that call tick() with clock jumps leave it off, or set it.)
        self.detect_gaps = False
        self._awake_since = None     # last wake-up seen (sleep, reboot or restart after a gap)
        self._clean_orphans()
        self.state = self._load_state()
        self.dedup = ntfy.Deduper(sent=self.state.get("sent"))
        self.heartbeat_sender = None  # tests: callable(config, payload); default heartbeat.post
        self._heat = None             # this tick's reading
        self._force_heartbeat = False  # set by a wake-up: heartbeat at once

    # --- state and delivery -------------------------------------------------------------

    def _outside_campaign(self, path):
        resolved = Path(path).resolve()
        if resolved.is_relative_to(self.dir) or resolved in Path(self.dir).parents:
            raise ValueError("watchdog state must be outside the campaign directory")
        return str(resolved)

    def _clean_orphans(self):
        """Remove temporary state files that an earlier watchdog left behind (on Windows every state
        write used to fail and leave one). Only our own ``tmpXXXXXXXX`` names, only files older than
        ORPHAN_MIN_AGE_S, so another campaign's watchdog is never robbed of the file it is writing."""
        removed = 0
        for directory in sorted({os.path.dirname(self.state_path), os.path.dirname(self.summary_path)}):
            try:
                entries = list(os.scandir(directory))
            except OSError:
                continue
            for entry in entries:
                try:
                    if (ORPHAN_NAME.match(entry.name) and entry.is_file(follow_symlinks=False)
                            and time.time() - entry.stat(follow_symlinks=False).st_mtime > ORPHAN_MIN_AGE_S):
                        os.unlink(entry.path)
                        removed += 1
                except OSError:
                    continue
        if removed:
            self.out(f"watchdog removed {removed} orphaned temporary state file(s)")

    def _load_state(self) -> dict:
        state = progress_mod.read_json(self.state_path, None)
        if not isinstance(state, dict):
            state = {"initialized_at": self.clock(), "conditions": {}}
            try:
                self._save_state(state)
            except OSError as exc:
                self.out(f"watchdog could not initialize state: {exc}")
        state.setdefault("conditions", {})
        return state

    def _save_state(self, state=None):
        state = self.state if state is None else state
        self._write_state(self.state_path, state)

    def _write_state(self, path, state):
        path = self._outside_campaign(path)
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as handle:
                temporary = handle.name
                json.dump(state, handle, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            platform_files.replace(temporary, path)
        finally:
            if temporary is not None and os.path.exists(temporary):
                os.unlink(temporary)

    @property
    def campaign_id(self) -> str:
        manifest = progress_mod.read_json(os.path.join(self.dir, "manifest.json"), {}) or {}
        return manifest.get("campaign_id") or os.path.basename(self.dir)

    def when(self, epoch) -> str:
        if epoch is None:
            return "n/a"
        return dt.datetime.fromtimestamp(float(epoch), self.zone).strftime("%Y-%m-%d %H:%M %Z")

    def title(self, text) -> str:
        return f"[{self.machine}] {self.campaign_id}: {text}"

    def _publish(self, title, body, priority, tags):
        if self.target is None:
            raise ntfy.NtfyError("no ntfy target configured (ntfy block or ntfy_topic_url)")
        url, token = self.target
        ntfy.publish(url, title=title, body=body, priority=priority, tags=tags, token=token)

    def notify(self, kind, text, lines, *, priority="high", tags=()) -> bool:
        title = self.title(text)
        body = "\n".join(str(line) for line in lines if line is not None)
        now = self.clock()
        if not self.dedup.allow(title, now, body):
            self.out(f"{self.when(now)} suppressed [{priority}] {title} (identical notification sent less than "
                     f"{ntfy.DEDUP_WINDOW_S // 60} min ago)")
            return True
        try:
            self.sender(title, body, priority, list(tags))
            ok, error = True, None
        except Exception as exc:  # noqa: BLE001 -- retried on the next tick; never fatal
            ok, error = False, f"{type(exc).__name__}: {exc}"
        self.out(f"{self.when(now)} {'sent' if ok else 'NOT SENT'} [{priority}] {title}" + (f" ({error})" if error else ""))
        if ok and priority in ("high", "urgent"):
            self.state["last_alert"] = {"ts": now, "title": title}
        if not ok:
            self.dedup.forget(title, body)
            self.state["last_delivery_error"] = {"ts": now, "title": title, "error": error}
        return ok

    # --- F5: temperature samples and heartbeats ---------------------------------------------------

    def read_heat(self):
        if self._heat is None:
            try:
                self._heat = self.heat_reader()
            except Exception as exc:  # noqa: BLE001 -- a sensor fault is "not available"
                self._heat = {"available": False, "hot": False, "reason": f"{type(exc).__name__}: {exc}"}
        return self._heat

    def sample_temperature(self, now):
        heat = self.read_heat()
        value = heat.get("temperature_c") if heat.get("available") else None
        buckets = self.state.setdefault("temperature", {})
        if isinstance(value, (int, float)):
            key = str(int(now // TEMPERATURE_BUCKET_S * TEMPERATURE_BUCKET_S))
            low, total, count, high = buckets.get(key) or (value, 0.0, 0, value)
            buckets[key] = [min(low, value), total + value, count + 1, max(high, value)]
        horizon = now - heartbeat_mod.WINDOW_24H_S - TEMPERATURE_BUCKET_S
        for key in [key for key in buckets if float(key) < horizon]:
            del buckets[key]

    def temperature_stats(self, now, window_s=heartbeat_mod.WINDOW_24H_S):
        """(min, average, max, samples) of the sampled temperatures in the window, or None."""
        start = now - window_s
        low, high, total, count = None, None, 0.0, 0
        for key, (b_low, b_total, b_count, b_high) in (self.state.get("temperature") or {}).items():
            if float(key) + TEMPERATURE_BUCKET_S <= start or not b_count:
                continue
            low = b_low if low is None else min(low, b_low)
            high = b_high if high is None else max(high, b_high)
            total += b_total
            count += b_count
        return None if not count else (low, total / count, high, count)

    def temperature_line(self, now) -> str:
        stats = self.temperature_stats(now)
        if stats is None:
            return f"temperature (24 h): no readings ({machine.heat_text(self.read_heat())})"
        low, mean, high, count = stats
        return f"temperature (24 h): min {low:.0f} °C, average {mean:.0f} °C, max {high:.0f} °C ({count} samples)"

    def heartbeat_payload(self, now):
        alive = None if self.legacy else self.scheduler_alive()
        beat = None if self.legacy else progress_mod.read_json(os.path.join(self.dir, "heartbeat.json"), None)
        return heartbeat_mod.build(self.dir, self.config, now=now, legacy=self.legacy, heat=self.read_heat(),
                                   scheduler_alive=alive, source="watchdog-legacy" if self.legacy else "watchdog",
                                   scheduler_heartbeat_ts=(beat or {}).get("ts") if isinstance(beat, dict) else None)

    def maybe_heartbeat(self, now, *, force=False) -> bool:
        """Post the 30-min heartbeat when due (or now, with ``force``). True when one was sent."""
        if localcfg.heartbeat_target(self.config) is None:
            return False
        last = self.state.get("last_heartbeat_at")
        attempt = self.state.get("last_heartbeat_attempt")
        due = last is None or now - last >= heartbeat_mod.EVERY_S
        if not (force or due):
            return False
        if not force and attempt is not None and (last is None or attempt > last) and now - attempt < HEARTBEAT_RETRY_S:
            return False
        try:
            payload = self.heartbeat_payload(now)
        except Exception as exc:  # noqa: BLE001 -- retried later; never fatal
            self.state["last_heartbeat_attempt"] = now
            self.state["last_heartbeat_error"] = {"ts": now, "error": f"{type(exc).__name__}: {exc}"}
            self.out(f"{self.when(now)} heartbeat NOT sent ({type(exc).__name__}: {exc})")
            return False
        if payload.get("state") is None and not force:
            # F7: the scheduler has written neither its manifest nor its intent yet (a watchdog started
            # with the launch). A stateless beat would hide a machine that dies before the next one from
            # the fleet check's silence rule, which needs RUNNING; wait for the next tick instead.
            first = self.state.setdefault("stateless_since", now)
            if now - first < LAUNCHING_AFTER_S:
                return False
            # F8b (N5): a scheduler that never writes its manifest must not stay invisible to the fleet
            # check: say LAUNCHING (it alerts when that lasts over an hour).
            payload = {**payload, "campaign_id": payload.get("campaign_id") or Path(self.dir).name,
                       "state": "LAUNCHING", "state_since": first}
        else:
            self.state.pop("stateless_since", None)
        self.state["last_heartbeat_attempt"] = now
        try:
            send = (lambda: self.heartbeat_sender(self.config, payload)) if self.heartbeat_sender is not None \
                else (lambda: heartbeat_mod.post(self.config, payload))
            _call_with_timeout(send, HEARTBEAT_POST_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 -- retried later; never fatal
            self.state["last_heartbeat_error"] = {"ts": now, "error": f"{type(exc).__name__}: {exc}"}
            self.out(f"{self.when(now)} heartbeat NOT sent ({type(exc).__name__}: {exc})")
            return False
        self.state["last_heartbeat_at"] = now
        self.state["last_heartbeat"] = {"state": payload.get("state"), "ts": now}
        return True

    def _condition(self, name, active, text, lines=(), *, priority="high", tags=("rotating_light",)):
        now = self.clock()
        conditions = self.state["conditions"]
        current = conditions.get(name)
        if active:
            if current is None:
                current = conditions[name] = {"since": now, "notified_at": None}
            if current["notified_at"] is None or now - current["notified_at"] >= RENOTIFY_S:
                if self.notify(name, text, lines, priority=priority, tags=tags):
                    current["notified_at"] = now
        elif current is not None:
            if current.get("notified_at") is None or self.notify(f"{name}_cleared", f"{name} cleared: {text}",
                                                                 lines, priority="default", tags=("ok",)):
                conditions.pop(name, None)

    # --- liveness -----------------------------------------------------------------------

    def heartbeat(self, now):
        """(age seconds, source)."""
        if not self.legacy:
            beat = progress_mod.read_json(os.path.join(self.dir, "heartbeat.json"), None)
            if isinstance(beat, dict) and isinstance(beat.get("ts"), (int, float)):
                return now - beat["ts"], "heartbeat.json"
            return now - self.started_at, "no heartbeat.json yet (age since watchdog start)"
        stamps = []
        for name in LEGACY_HEARTBEAT_FILES:
            try:
                stamps.append(os.stat(os.path.join(self.dir, name)).st_mtime)
            except OSError:
                continue
        dispatch = progress_mod.read_json(os.path.join(self.dir, "dispatch_status.json"), {}) or {}
        if isinstance(dispatch.get("updated_at"), (int, float)):
            stamps.append(dispatch["updated_at"])
        if not stamps:
            return now - self.started_at, "no scheduler files yet (age since watchdog start)"
        return now - max(stamps), "newest scheduler-written file (legacy)"

    def scheduler_alive(self):
        """True, False, or None when there is nothing to check.

        The group in ``scheduler.pgid`` decides, except that a "running"
        heartbeat written by that same group whose pid is dead also means
        gone: after a kill of the scheduler alone, its orphaned workers (and
        the pane's shell and tee) keep the group alive (I7 rehearsal). A
        heartbeat from an earlier group (a resume starting up) is ignored."""
        beat = None if self.legacy else progress_mod.read_json(os.path.join(self.dir, "heartbeat.json"), None)
        running = isinstance(beat, dict) and beat.get("state") == "running"
        try:
            with open(os.path.join(self.dir, "scheduler.pgid"), encoding="ascii") as handle:
                pgid = handle.read().strip()
        except OSError:
            pgid = None
        if pgid is not None:
            alive = machine.group_alive(pgid)
            if alive and running and str(beat.get("pgid")) == pgid and machine.pid_alive(beat.get("pid")) is False:
                return False
            return alive
        if running:
            return machine.pid_alive(beat.get("pid"))
        return None

    # --- F3: sleep, reboot, intent ---------------------------------------------------------

    def check_gap(self, now):
        """Notice a sleep (gap between this process's ticks) or a reboot (since the last recorded tick)."""
        if not self.detect_gaps:
            return None
        threshold = max(SLEEP_GAP_MIN_S, 3 * self.interval_s)
        in_process = self._previous_tick is not None
        last = self._previous_tick if in_process else self.state.get("last_tick")
        self._previous_tick = now
        if self.legacy and (last is None or now - last < threshold):
            return None
        boot = None if in_process else self.boot_reader()
        previous_boot = None if self.legacy else self.state.get("boot_time")
        if boot is not None and not self.legacy:
            self.state["boot_time"] = boot
        rebooted = boot is not None and (
            boot > previous_boot + BOOT_TOLERANCE_S if previous_boot is not None
            else last is not None and boot > last + BOOT_TOLERANCE_S)
        if last is None or (now - last < threshold and not rebooted):
            return None
        gap = now - last
        if not in_process and not rebooted:
            # This watchdog was not running (stopped, or restarted by a relaunch): no sleep was observed.
            self.out(f"{self.when(now)} watchdog (re)started {_duration(gap)} after its last tick")
            return None
        self._awake_since = now
        kind = "reboot" if rebooted else "sleep"
        record = self._intent()
        lines = [f"gap {_duration(gap)}: from {self.when(last)} to {self.when(now)}",
                 *( [f"machine booted {self.when(boot)}"] if rebooted else []),
                 f"intent {intent_mod.describe(record, self.zone)}" if record else None,
                 f"scheduler {'running' if self.scheduler_alive() else 'not running'}"]
        self.notify(f"resumed_after_{kind}", f"resumed after {kind} (gap {_duration(gap)})", lines,
                    priority="default", tags=("zzz",) if kind == "sleep" else ("arrows_counterclockwise",))
        self.state.setdefault("gaps", []).append({"kind": kind, "from": last, "to": now, "gap_s": gap})
        del self.state["gaps"][:-20]
        self._force_heartbeat = True  # F5: the fleet sees the machine back at once
        return {"kind": kind, "gap_s": gap}

    def _intent(self):
        if self.legacy:
            return None
        try:
            return intent_mod.read(self.dir)
        except (OSError, ValueError):
            return None

    def _mark_crashed(self, record, now):
        """RUNNING and the scheduler is gone: CRASHED (compare-and-set against what was read)."""
        if record is None or record.get("intent") != intent_mod.RUNNING:
            return False
        if now - float(record.get("set_at") or 0) < RELAUNCH_GRACE_S:
            return False  # just set (a relaunch is starting the scheduler): not a crash yet
        try:
            _before, _after, changed = intent_mod.update(
                self.dir, intent=intent_mod.CRASHED, by=intent_mod.who("watchdog"), command="scheduler gone",
                reason="the scheduler process is gone while the intent was RUNNING",
                expect_revision=record.get("revision"), now=now)
        except OSError as exc:
            self.out(f"watchdog could not mark the intent CRASHED: {exc}")
            return False
        return changed

    def check_liveness(self, now, status):
        if status in TERMINAL:
            for name in list(self.state["conditions"]):
                self._condition(name, False, f"campaign {status}")
            return
        record = self._intent()
        if record is not None and record.get("intent") in intent_mod.OWNER_HALTS:
            # ctl drain/stop/stop-oa: the scheduler is meant to be gone; ctl already notified.
            for name in list(self.state["conditions"]):
                self._condition(name, False, f"campaign {intent_mod.PLAIN[record['intent']]}")
            return
        age, source = self.heartbeat(now)
        if self._awake_since is not None and now - self._awake_since < age:
            age, source = now - self._awake_since, f"{source}; measured from the wake-up at {self.when(self._awake_since)}"
        limit = self.config["heartbeat_stale_minutes"] * 60
        self._condition("heartbeat_stale", age > limit,
                        f"scheduler heartbeat {age / 60:.0f} min old" if age > limit else "heartbeat fresh",
                        [f"source: {source}", f"limit {limit / 60:.0f} min", f"manifest status {status}",
                         f"checked {self.when(now)}"])
        alive = self.scheduler_alive()
        if alive is False and self._mark_crashed(record, now):
            self.out(f"{self.when(now)} intent RUNNING -> CRASHED (scheduler gone)")
        stopped = status == "stopped"
        self._condition("scheduler_gone", alive is False,
                        ("scheduler not running (campaign stopped)" if stopped else "scheduler process GONE")
                        if alive is False else "scheduler process running",
                        [f"manifest status {status}", f"checked {self.when(now)}",
                         "resume it with the launcher's --resume" if stopped else
                         "the campaign is neither complete nor drained"],
                        priority="default" if stopped else "high", tags=("skull", "rotating_light"))

    # --- summary ------------------------------------------------------------------------

    def _last_alert(self):
        candidates = []
        own = self.state.get("last_alert")
        if own:
            candidates.append((own["ts"], f"{own['title']} (watchdog)"))
        for row in progress_mod.iter_jsonl(os.path.join(self.dir, "events.jsonl")):
            if row.get("priority") in ("high", "urgent") and isinstance(row.get("ts"), (int, float)):
                candidates.append((row["ts"], row.get("title", row.get("kind"))))
        for row in progress_mod.iter_jsonl(os.path.join(self.dir, "alerts.jsonl")):
            name = str(row.get("condition") or "")
            if row.get("status") == "active" and row.get("message") and \
                    not any(name == tag or (tag.endswith(":") and name.startswith(tag)) for tag in INFORMATIONAL_ALERTS):
                candidates.append((row.get("timestamp", 0), f"{name} (alerts.jsonl)"))
        if not candidates:
            return "none"
        stamp, text = max(candidates, key=lambda item: item[0])
        return f"{text} at {self.when(stamp)}"

    def _eta(self, snapshot, now):
        """(mean epoch, p95 epoch, source)."""
        if not self.legacy:
            data = progress_mod.read_json(os.path.join(self.dir, "progress.json"), {}) or {}
            eta = data.get("eta") or {}
            if eta.get("mean_epoch") and now - float(data.get("updated_at", 0)) <= PROGRESS_FRESH_S:
                return eta["mean_epoch"], eta.get("p95_epoch"), "scheduler (dashboard model)"
        planned, done = snapshot.get("trainings_planned") or 0, snapshot.get("trainings_done") or 0
        rate = (snapshot.get("trainings_finished_24h") or 0) / 86400.0
        if planned and done < planned and rate > 0:
            return now + (planned - done) / rate, None, "last-24 h throughput (upper bound)"
        return None, None, "not enough data"

    def summary(self, now, *, late=False, final=False, for_date=None):
        """(title, body) of the daily summary."""
        snap = progress_mod.compute(self.dir, now, include_journal=True,
                                    include_fitness=self.config["summary_include_fitness"])
        status = snap.get("status") or "unknown"
        label = "final summary" if final else "daily summary"
        title = f"{label} {for_date or dt.datetime.fromtimestamp(now, self.zone).date().isoformat()}"
        if late:
            title += " (late)"
        lines = [f"machine {self.machine} ({machine.platform_kind()}), campaign {snap['campaign_id']}, "
                 f"status {status}" + (" [legacy watch]" if self.legacy else "")]
        record = self._intent()
        if record:
            lines.append(f"intent {intent_mod.describe(record, self.zone)} (since {self.when(record.get('set_at'))})")
        else:
            lines.append("intent n/a (legacy campaign: no intent file)" if self.legacy else "intent n/a (no intent.json)")
        started = snap.get("started_at")
        beat = progress_mod.read_json(os.path.join(self.dir, "heartbeat.json"), None) if not self.legacy else None
        uptime = f"uptime: campaign {_duration(now - started if started else None)} (started {self.when(started)})"
        if isinstance(beat, dict) and beat.get("started_at"):
            uptime += f"; scheduler process {_duration(now - beat['started_at'])}"
        lines.append(uptime)
        lines.append(f"progress {snap['progress_pct']:.1f}% of planned trainings "
                     f"({snap['trainings_done']}/{snap['trainings_planned']})")
        # Per phase (task), then per block (a seed block of a task, or a stage).
        # A legacy plan's unit is the whole task, so it has no block line.
        tasks = {}
        for unit in snap["units"]:
            if "evaluations_total" in unit:
                agg = tasks.setdefault(unit["task"], {"rc": 0, "rt": 0, "ed": 0, "et": 0, "status": []})
                agg["rc"] += unit["runs_complete"]
                agg["rt"] += unit["runs_total"]
                agg["ed"] += unit["evaluations_done"]
                agg["et"] += unit["evaluations_total"]
                agg["status"].append(unit["status"])
        for task, agg in tasks.items():
            state = agg["status"][0] if len(set(agg["status"])) == 1 else "partly " + "/".join(sorted(set(agg["status"])))
            lines.append(f"phase {task} [{state}]: runs {agg['rc']}/{agg['rt']}, evaluations {agg['ed']}/{agg['et']}")
        for unit in snap["units"]:
            if "evaluations_total" not in unit:
                lines.append(f"  {unit['kind']} {unit['key']} [{unit['status']}]: re-trainings "
                             f"{unit['trainings_done']}/{unit['trainings_total']}")
            elif unit["key"] != unit["task"]:
                lines.append(f"  block {unit['key']} [{unit['status']}]: runs {unit['runs_complete']}/"
                             f"{unit['runs_total']}, evaluations {unit['evaluations_done']}/{unit['evaluations_total']}")
        lines.append(f"runs complete {snap['runs_complete']}/{snap['runs_total']}; evaluations "
                     f"{snap['evaluations_done']}/{snap['evaluations_total']}")
        shares = ", ".join(f"{arm} {share:.1%}" if share is not None else f"{arm} n/a"
                           for arm, share in snap["valid_share"].items())
        lines.append(f"valid share per arm: {shares or 'n/a'}")
        if self.config["summary_include_fitness"] and snap.get("best_fitness"):
            lines.append("best fitness per arm: " + ", ".join(f"{arm} {value:.4f}"
                                                              for arm, value in snap["best_fitness"].items()))
        lines.append(f"workers busy {snap['workers_busy']}/{snap['workers'] or '?'}")
        lines.append(f"trainings finished in the last 24 h: {snap['trainings_finished_24h']}")
        mean, p95, source = self._eta(snap, now) if status not in TERMINAL else (None, None, f"campaign {status}")
        stop = snap.get("stop_dispatch_at")
        stop_epoch = None
        if stop:
            try:
                stop_epoch = dt.datetime.fromisoformat(stop).timestamp()
            except ValueError:
                stop_epoch = None
        eta = f"ETA mean {self.when(mean)}, p95 {self.when(p95)} ({source})"
        if stop_epoch:
            reference = p95 if p95 is not None else mean
            eta += (f"; stop_dispatch_at {self.when(stop_epoch)}, margin "
                    f"{_hours_signed(stop_epoch - reference if reference else None)}"
                    + (" to p95" if p95 is not None else " to mean"))
        else:
            eta += "; no stop_dispatch_at"
        lines.append(eta)
        lines.append(f"infra failures {snap['infra_failures']}")
        free = self.disk_reader(self.dir)
        lines.append(f"disk free {free:.1f} GB" if free is not None else "disk free n/a")
        lines.append(f"temperature: {machine.heat_text(self.read_heat())}")
        lines.append(self.temperature_line(now))
        if not self.legacy:
            alive = self.scheduler_alive()
            beat = progress_mod.read_json(os.path.join(self.dir, "heartbeat.json"), None)
            end = (beat or {}).get("ts") if alive is False and isinstance(beat, dict) else None
            lines.extend(heartbeat_mod.frozen_lines(heartbeat_mod.frozen_time(self.dir, now, end=end)))
        from . import backup as backup_mod
        backup_line = backup_mod.summary_line(backup_mod.status(self.config), self.when)
        if backup_line:  # F10: only where backup_dir is set (the Windows laptops)
            lines.append(backup_line)
        lines.append(f"last alert: {self._last_alert()}")
        lines.append(f"next milestone: {progress_mod.next_milestone(snap, self.config['progress_every_pct'])}")
        lines.append(f"as of {self.when(now)}")
        return self.title(title), "\n".join(lines)

    def send_summary(self, now, *, late=False, final=False, for_date=None) -> bool:
        title, body = self.summary(now, late=late, final=final, for_date=for_date)
        text = title.split(": ", 1)[1] if ": " in title else title
        return self.notify("summary", text, [body], priority="low", tags=("bar_chart",))

    def maybe_summary(self, now) -> bool:
        lock = self._outside_campaign(self.summary_lock)
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        fd = os.open(lock, os.O_WRONLY | os.O_CREAT | platform_files.O_NOFOLLOW, 0o600)
        try:
            if not platform_files.try_lock_exclusive(fd):
                return False
            state = progress_mod.read_json(self._outside_campaign(self.summary_path), {}) or {}
            due = summary_due(now, {**self.state, **state}, self.zone, self.config["daily_summary_time"])
            if due is None:
                return False
            claim = {"last_summary_date": due["date"], "last_summary_at": now}
            # A crash after the claim can miss a send but cannot duplicate it.
            # A reported delivery failure releases the claim for the next tick.
            self._write_state(self.summary_path, claim)
            if self.send_summary(now, late=due["late"], for_date=due["date"]):
                self.state.update(claim)
                return True
            self._write_state(self.summary_path, state)
            return False
        finally:
            os.close(fd)

    # --- loop ---------------------------------------------------------------------------

    def tick(self, now=None):
        """One round; returns the manifest status."""
        now = self.clock() if now is None else now
        manifest = progress_mod.read_json(os.path.join(self.dir, "manifest.json"), {}) or {}
        status = manifest.get("status")
        self._heat = None
        self._force_heartbeat = False
        try:
            self.check_gap(now)
            self.sample_temperature(now)
            self.check_liveness(now, status)
            self.maybe_summary(now)
            if status in TERMINAL and not self.state.get("final_sent"):
                if self.send_summary(now, final=True):
                    self.state["final_sent"] = True
            final_beat = status in TERMINAL and not self.state.get("final_heartbeat_sent")
            if self.maybe_heartbeat(now, force=self._force_heartbeat or final_beat) and final_beat:
                self.state["final_heartbeat_sent"] = True
        except Exception as exc:  # noqa: BLE001 -- the watchdog must outlive bad input
            self.out(f"{self.when(now)} watchdog tick failed: {type(exc).__name__}: {exc}")
        finally:
            self.state["last_tick"] = now
            self.state["sent"] = self.dedup.snapshot(now)
            try:
                self._save_state()
            except (OSError, ValueError) as exc:
                self.out(f"watchdog could not persist state: {exc}")
        return status

    def _heartbeat_gave_up(self) -> bool:
        """The final heartbeat has failed for 30 min: exit anyway (the fleet check sees a stale beat)."""
        error = self.state.get("last_heartbeat_error") or {}
        first = self.state.setdefault("final_heartbeat_first_try", self.clock())
        return bool(error) and self.clock() - first >= heartbeat_mod.EVERY_S

    def run(self, interval_s=INTERVAL_S, sleep=time.sleep):
        self.interval_s = float(interval_s)
        self.detect_gaps = True
        self.out(f"watchdog for {self.campaign_id} on {self.machine}: summary daily at "
                 f"{self.config['daily_summary_time']} {self.config['timezone']}, heartbeat limit "
                 f"{self.config['heartbeat_stale_minutes']:g} min{' (legacy)' if self.legacy else ''}; "
                 f"state {self.state_path}")
        while True:
            status = self.tick()
            beat_done = self.state.get("final_heartbeat_sent") or localcfg.heartbeat_target(self.config) is None
            if status in TERMINAL and self.state.get("final_sent") and (beat_done or self._heartbeat_gave_up()):
                self.out(f"campaign {status}; final summary sent; watchdog exits")
                return 0
            sleep(interval_s)


def _call_with_timeout(call, timeout_s):
    """F8b (N4): ``call()`` in a daemon thread; TimeoutError when it has not returned within ``timeout_s``.

    urllib's timeout does not bound a hanging name lookup, which would otherwise stall the watchdog loop."""
    import threading
    box = {}

    def target():
        try:
            box["value"] = call()
        except BaseException as exc:  # noqa: BLE001 -- re-raised in the caller
            box["error"] = exc

    thread = threading.Thread(target=target, name="watchdog-heartbeat-post", daemon=True)
    thread.start()
    thread.join(timeout_s)
    if thread.is_alive():
        raise TimeoutError(f"heartbeat post did not return within {timeout_s:.0f} s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def legacy_same_checkout(campaign_dir, repo_root=None) -> bool:
    """F8b (S13): is the watched (a2) campaign inside this watchdog's own checkout?

    Then the a2 scheduler runs from this working tree too, and anything that changes it (a branch
    switch to amend3, a pull) changes the code a2's freshly spawned workers import from disk."""
    directory = Path(campaign_dir).resolve()
    checkout = Path(repo_root or REPO_ROOT).resolve()
    if directory.is_relative_to(checkout):
        return True
    manifest = platform_files.read_json(directory / "manifest.json", {}) or {}
    launch = platform_files.read_json(directory / "launch_context.json", {}) or {}
    return any(Path(root).resolve() == checkout
               for root in (launch.get("repo_root"), manifest.get("repo_root"), manifest.get("repository"))
               if isinstance(root, str) and Path(root).is_absolute())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--campaign-dir", required=True)
    parser.add_argument("--local-config", required=True)
    parser.add_argument("--legacy", action="store_true", help="watch an already-running a2-style campaign directory")
    parser.add_argument("--summary-now", action="store_true", help="send one summary now and exit")
    parser.add_argument("--heartbeat-now", action="store_true",
                        help="F5: post one heartbeat to heartbeat_topic now and exit (0 = sent)")
    parser.add_argument("--state-file", help="default: <output root>/.watchdog/<campaign id>.json")
    parser.add_argument("--interval-s", type=float, default=INTERVAL_S)
    args = parser.parse_args(argv)
    if not os.path.isfile(args.local_config):
        parser.error(f"--local-config {args.local_config} does not exist")
    if args.legacy and legacy_same_checkout(args.campaign_dir):
        parser.error(f"--legacy: {args.campaign_dir} is inside this checkout ({REPO_ROOT}); run the legacy watch "
                     "from a separate clone of the amend3 branch, so a2's working tree is never switched (F8b S13)")
    try:
        config = localcfg.load(args.local_config)
        localcfg.zone(config)
    except localcfg.LocalConfigError as exc:
        parser.error(str(exc))
    if localcfg.ntfy_target(config) is None:
        print("NO NTFY TARGET: set ntfy: {server, topic} (or ntfy_topic_url) in the local config", file=sys.stderr)
        return 2
    if not os.path.isfile(os.path.join(args.campaign_dir, "manifest.json")) and not args.summary_now:
        print(f"note: {args.campaign_dir} has no manifest.json yet; waiting for the scheduler", flush=True)
    watchdog = Watchdog(args.campaign_dir, config, legacy=args.legacy, state_path=args.state_file)
    if args.heartbeat_now:
        ok = watchdog.maybe_heartbeat(watchdog.clock(), force=True)
        watchdog._save_state()
        if not ok:
            print("heartbeat NOT sent" + ("" if localcfg.heartbeat_target(config) else
                                         ": no heartbeat_topic in the local config"), file=sys.stderr)
        return 0 if ok else 1
    if args.summary_now:
        ok = watchdog.send_summary(watchdog.clock())
        watchdog._save_state()
        return 0 if ok else 1
    try:
        return watchdog.run(args.interval_s)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
