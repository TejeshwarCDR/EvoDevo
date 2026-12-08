"""Heat governor, rest breaks, day and night workers, battery pause, RAM guard (Amendment 3, F4).

Standard library only. The scheduler's :class:`~evodevo.campaign.runcontrol.RunControl`
asks :meth:`Governor.update` about once a second how many trainings may run
right now, and why. The answer is a set of *limits*, one per reason::

    {"heat": 3, "schedule": 2}      # at most min(...) = 2 trainings run
    {"rest": 0}                     # 0 = every worker frozen

RunControl adds the owner's own limit (``ctl freeze`` = 0, ``ctl light`` = N),
applies the smallest, and freezes (suspends) or thaws (resumes) workers to
match. Nothing here ever kills a training: a frozen training keeps its whole
state in memory, uses no CPU time (so its CPU-time timeout does not advance),
and continues unchanged when thawed (AMENDMENT_3_1 §6). Which training runs
when changes; what any training computes does not. That is why all of these
settings live in the git-ignored ``campaign.local.yaml`` (``governor`` block,
:func:`evodevo.campaign.localcfg.governor_settings`) and never in a hash-locked
config.

Reasons (each freeze and thaw carries one, in the ntfy event and the status view):

- **heat**: above ``heat_half_c`` (90 °C) for ``heat_half_for_s`` (30 s), half
  the running workers are frozen (and half again after each further 30 s that
  stays above 90 °C, down to one); above ``heat_all_c`` (95 °C) for
  ``heat_all_for_s`` (10 s), all are frozen and a HIGH "overheat" alert goes out;
  after ``heat_thaw_after_s`` (2 min) below ``heat_thaw_below_c`` (80 °C) one
  worker is thawed, then one more per further 2 min, until the limit is gone.
  A single hot sample (a spike) does nothing: each rule needs every sample of
  its window above the threshold, and a missing sample restarts the window.
  With no reading for ``no_reading_minutes`` (5 min), one alert is sent and
  the governor falls back to duty cycling: ``duty_on_minutes`` (40) of compute,
  then ``duty_off_minutes`` (10) all frozen, with at most ``workers_day``
  workers, day or night. A reading that comes back ends the fallback.
- **rest**: after ``rest_every_minutes`` (120) of active compute (time with at
  least one training running, sleep gaps excluded), all workers are frozen for
  ``rest_minutes`` (10). Any stretch of ``rest_minutes`` with nothing running
  (an owner freeze, a battery pause) counts as the rest and restarts the count.
- **schedule**: ``workers_day`` (2) between ``day_start`` and ``day_end``
  (09:00-23:00 in the configured time zone), ``workers_night`` (physical cores
  minus 2) otherwise. A window with ``day_start`` after ``day_end`` wraps midnight.
- **battery**: on battery for more than ``battery_pause_after_s`` (2 min), all
  workers are frozen; plugging in thaws them.
- **ram**: while free RAM is below ``ram_free_min_gb`` (2 GB), one more running
  worker is frozen every ``ram_step_s`` (60 s); once at least ``ram_thaw_gb``
  (3 GB) is free for ``ram_thaw_after_s`` (2 min), one is thawed, and so on.
  A frozen worker keeps its memory (the OS may page it out); freezing stops
  the campaign's demand from growing while the owner needs the machine.

Temperature sources: Windows reads the temperature bridge's ``sensors.json``
(:func:`evodevo.campaign.machine.read_sensors_file`); Linux reads the package
sensor through hwmon / ``sensors``; macOS has no package temperature, so a
``pmset -g therm`` CPU speed limit below 100 % counts as "above heat_half_c"
and an unthrottled CPU as "below heat_thaw_below_c" (there is no 95 °C rule).
"""
from __future__ import annotations

import datetime as dt
import math
import time

from evodevo.platform import base as platform_base
from evodevo.platform import system as platform_system

from . import localcfg, machine

REASONS = ("owner", "heat", "rest", "schedule", "battery", "ram")
BATTERY_SAMPLE_S = 10.0
RAM_SAMPLE_S = 10.0
# A step between two updates longer than this is a gap (host sleep, a
# suspended scheduler): it adds no compute time (as runcontrol.ActiveClock).
MAX_COMPUTE_STEP_S = 180.0

# Event priorities (ntfy): only the overheat and the lost-sensor alert are HIGH.
PRIORITY = {("heat", "freeze"): "default", ("heat", "thaw"): "default", ("battery", "freeze"): "default",
            ("battery", "thaw"): "default", ("ram", "freeze"): "default", ("ram", "thaw"): "low",
            ("rest", "freeze"): "low", ("rest", "thaw"): "low",
            ("schedule", "freeze"): "low", ("schedule", "thaw"): "low"}


def default_heat_reader(settings: dict, kind=None):
    """The platform's temperature reading (see the module docstring)."""
    kind = kind or platform_base.kind()
    if kind == "windows":
        path = settings.get("sensors_file")
        max_age = settings.get("sensor_max_age_s", machine.SENSORS_MAX_AGE_S)
        return lambda: machine.read_sensors_file(path, max_age_s=max_age)
    if settings.get("sensors_file"):
        # Any platform may read a sensors.json writer instead (tests, an external bridge).
        path, max_age = settings["sensors_file"], settings.get("sensor_max_age_s", machine.SENSORS_MAX_AGE_S)
        return lambda: machine.read_sensors_file(path, max_age_s=max_age)
    return lambda: machine.read_heat(kind)


def default_night_workers(physical_cores=None) -> int:
    cores = physical_cores if physical_cores is not None else platform_system.physical_cores()
    return max(1, int(cores) - 2)


def resolve_zone(config: dict | None):
    """(tzinfo, note): the configured zone, else the system's local zone with a note saying so.

    Windows has no system time-zone database; without the ``tzdata`` package
    ZoneInfo("Asia/Kolkata") fails there. Day and night then follow the
    machine's own clock zone (the laptops are set to the owner's zone), and the
    status view says so instead of silently using UTC."""
    try:
        return localcfg.zone(config or {}), None
    except localcfg.LocalConfigError as exc:
        local = dt.datetime.now().astimezone().tzinfo
        return local, f"{exc}; day and night follow the system zone {dt.datetime.now(local).strftime('%z')}"


def _minutes(text: str) -> int:
    hours, minutes = text.split(":")
    return int(hours) * 60 + int(minutes)


def in_day(local: dt.datetime, day_start: str, day_end: str) -> bool:
    """Is ``local`` (a zone-aware time) inside [day_start, day_end)? Wraps midnight when start > end."""
    now = local.hour * 60 + local.minute
    start, end = _minutes(day_start), _minutes(day_end)
    if start < end:
        return start <= now < end
    return now >= start or now < end


def _fmt_min(seconds) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{seconds:.0f} s"
    return f"{seconds / 60:.0f} min"


class Governor:
    """When may how many trainings run? (see the module docstring). One instance per scheduler run.

    ``update(running=..., limit=...)`` takes the number of trainings running
    now (busy, not suspended) and the effective running limit RunControl
    applied last (``None`` = every worker). It returns the transitions it made,
    each ``{"reason", "verb": freeze|thaw, "kind", "text", "lines", "priority"}``;
    :attr:`limits` holds the current limit per reason and :meth:`snapshot` the
    status view."""

    def __init__(self, settings: dict, *, workers: int, physical_cores=None, clock=time.time, zone=None,
                 zone_note=None, read_heat=None, read_battery=None, read_ram=None, kind=None):
        self.settings = dict(settings)
        self.workers = max(1, int(workers))
        self.clock = clock
        self.kind = kind or platform_base.kind()
        self.zone = zone or dt.timezone.utc
        self.zone_note = zone_note
        self.read_heat = read_heat or default_heat_reader(self.settings, self.kind)
        self.read_battery = read_battery or (lambda: platform_system.battery(self.kind))
        self.read_ram = read_ram or (lambda: platform_system.memory_available_gb(self.kind))
        s = self.settings
        self.night_workers = (int(s["workers_night"]) if s.get("workers_night") is not None
                              else default_night_workers(physical_cores))
        now = clock()
        self.started_at = now
        self._last_update = None
        self.limits: dict = {}      # reason -> cap (0 = all frozen)
        self.texts: dict = {}       # reason -> why, in words
        self.since: dict = {}       # reason -> when the current limit started
        self.until: dict = {}       # reason -> planned end (rest, duty off)
        # heat
        self.heat = None            # the last reading
        self._next_heat_at = now
        self.last_reading_at = now  # the grace before "no reading" counts from the start
        self._hot_half_since = self._hot_all_since = self._cool_since = None
        self._last_half_step = self._last_thaw_step = None
        self.heat_cap = None
        self.heat_all = False
        self._heat_text = "temperature normal"
        self.sensorless = False
        self.sensorless_alerts = 0
        self.duty_on_s = 0.0
        self.duty_off_until = None
        # rest
        self.compute_s = 0.0
        self.idle_since = None
        self.rest_until = None
        # battery
        self.battery = None
        self._next_battery_at = now
        self.on_battery_since = None
        self.battery_paused = False
        # ram
        self.ram_gb = None
        self._next_ram_at = now
        self.ram_cap = None
        self._last_ram_step = None
        self._ram_ok_since = None
        self.day = None

    # --- the decision ---------------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("enabled", True))

    def update(self, *, running: int, limit=None, now=None) -> list:
        """One governor step. Returns the freeze/thaw transitions it made (possibly none)."""
        if not self.enabled:
            return []
        now = self.clock() if now is None else now
        step = 0.0 if self._last_update is None else now - self._last_update
        self._last_update = now if self._last_update is None else max(self._last_update, now)
        running = max(0, int(running))
        limit = self.workers if limit is None else max(0, min(int(limit), self.workers))
        before = dict(self.limits), dict(self.texts)
        notes = []
        self._account(now, step, running)
        self._sample(now, notes)
        self._heat_rules(now, running, limit, notes)
        self._rest_rules(now)
        self._schedule_rules(now)
        self._battery_rules(now)
        self._ram_rules(now, running, limit)
        return notes + self._transitions(before, now)

    def _set(self, reason, cap, text, now, until=None):
        if cap is None or cap >= self.workers:
            if reason in self.limits:
                del self.limits[reason]
                self.since.pop(reason, None)
            self.until.pop(reason, None)
            self.texts[reason] = text
            return
        if self.limits.get(reason) != cap:
            self.since[reason] = now
        self.limits[reason] = int(cap)
        self.texts[reason] = text
        if until is None:
            self.until.pop(reason, None)
        else:
            self.until[reason] = until

    def _account(self, now, step, running):
        """Active compute (rest, duty cycle) and idle stretches."""
        if 0 < step <= MAX_COMPUTE_STEP_S and running > 0:
            self.compute_s += step
            if self.sensorless and self.duty_off_until is None:
                self.duty_on_s += step
        if running > 0:
            self.idle_since = None
        elif self.idle_since is None:
            self.idle_since = now

    def _sample(self, now, notes):
        if now >= self._next_heat_at:
            self._next_heat_at = now + self.settings["sensor_sample_s"]
            try:
                reading = self.read_heat() or {}
            except Exception as exc:  # noqa: BLE001 -- a broken reader is "no reading"
                reading = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
            self.heat = {**reading, "at": now}
            self._heat_sample(now, reading, notes)
        if now >= self._next_battery_at:
            self._next_battery_at = now + BATTERY_SAMPLE_S
            try:
                self.battery = {**(self.read_battery() or {}), "at": now}
            except Exception as exc:  # noqa: BLE001
                self.battery = {"present": False, "plugged": None, "reason": f"{type(exc).__name__}: {exc}", "at": now}
            plugged = self.battery.get("plugged")
            if self.battery.get("present") and plugged is False:
                if self.on_battery_since is None:
                    self.on_battery_since = now
            elif plugged is True or not self.battery.get("present"):
                self.on_battery_since = None
        if now >= self._next_ram_at:
            self._next_ram_at = now + RAM_SAMPLE_S
            try:
                value = self.read_ram()
            except Exception:  # noqa: BLE001
                value = None
            self.ram_gb = None if value is None else float(value)

    # --- heat -------------------------------------------------------------------------------------

    def _level(self, reading):
        """("half"|"all"|"cool"|"mid", text) for an available reading."""
        s = self.settings
        if "temperature_c" in reading:
            value = float(reading["temperature_c"])
            text = f"{value:.0f} °C"
            if value > s["heat_all_c"]:
                return "all", text
            if value > s["heat_half_c"]:
                return "half", text
            if value < s["heat_thaw_below_c"]:
                return "cool", text
            return "mid", text
        limit = reading.get("cpu_speed_limit")
        if limit is not None:  # macOS: throttling is the only heat signal
            return ("half" if int(limit) < 100 else "cool"), f"CPU speed limit {int(limit)}%"
        return None, None

    def _heat_sample(self, now, reading, notes):
        level, _text = (self._level(reading) if reading.get("available") else (None, None))
        if level is None:
            # A missing sample restarts every sustained window.
            self._hot_half_since = self._hot_all_since = self._cool_since = None
            limit_s = self.settings["no_reading_minutes"] * 60
            if not self.sensorless and now - self.last_reading_at >= limit_s:
                self.sensorless = True
                self.sensorless_alerts += 1
                self.duty_on_s, self.duty_off_until = 0.0, None
                self.heat_cap, self.heat_all = None, False
                if self.settings.get("heat_fallback") == "alert_only":
                    if self.sensorless_alerts == 1:
                        notes.append({
                            "reason": "heat", "verb": "alert", "kind": "no_temperature", "priority": "high",
                            "text": f"no temperature reading for {_fmt_min(now - self.last_reading_at)}: "
                                    "running on without one",
                            "lines": [f"last problem: {reading.get('reason') or 'no reading'}",
                                      "heat_fallback is alert_only: nothing is slowed down, and this is said once"]})
                    return
                notes.append({
                    "reason": "heat", "verb": "alert", "kind": "no_temperature",
                    "priority": "high" if self.sensorless_alerts == 1 else "low",
                    "text": f"no temperature reading for {_fmt_min(now - self.last_reading_at)}: duty cycling",
                    "lines": [f"last problem: {reading.get('reason') or 'no reading'}",
                              f"fallback: {self.settings['duty_on_minutes']:g} min on, "
                              f"{self.settings['duty_off_minutes']:g} min all frozen, at most "
                              f"{self._day_workers()} worker(s) (the day count), day and night",
                              "ends by itself when readings come back"]})
            return
        self.last_reading_at = now
        if self.sensorless:
            self.sensorless = False
            self.duty_on_s, self.duty_off_until = 0.0, None
            if self.settings.get("heat_fallback") == "alert_only":
                self._heat_text = "temperature normal"
                return self._heat_windows(now, level)
            self._heat_text = f"temperature readings back ({self._level(reading)[1]}): duty cycling ended"
            notes.append({"reason": "heat", "verb": "alert", "kind": "temperature_back", "priority": "default",
                          "text": f"temperature readings back ({self._level(reading)[1]}): duty cycling ended",
                          "lines": [f"source {reading.get('source')}"]})
        self._heat_windows(now, level)

    def _heat_windows(self, now, level):
        self._hot_all_since = (self._hot_all_since or now) if level == "all" else None
        self._hot_half_since = (self._hot_half_since or now) if level in ("half", "all") else None
        self._cool_since = (self._cool_since or now) if level == "cool" else None

    def _heat_rules(self, now, running, limit, notes):
        s = self.settings
        reading_text = self._level(self.heat)[1] if (self.heat or {}).get("available") else None
        if self.sensorless and s.get("heat_fallback") == "alert_only":
            self._set("heat", None, "no temperature reading: alert only", now)
            return
        if self.sensorless:
            on_s, off_s = s["duty_on_minutes"] * 60, s["duty_off_minutes"] * 60
            if self.duty_off_until is not None and now >= self.duty_off_until:
                self.duty_off_until, self.duty_on_s = None, 0.0
            if self.duty_off_until is None and self.duty_on_s >= on_s:
                self.duty_off_until, self.duty_on_s = now + off_s, 0.0
            if self.duty_off_until is None and self.idle_since is not None and now - self.idle_since >= off_s:
                self.duty_on_s = 0.0  # nothing ran for a whole off period: that was the pause
            if self.duty_off_until is not None:
                self._set("heat", 0, f"no temperature reading: duty cycle off for {s['duty_off_minutes']:g} min",
                          now, until=self.duty_off_until)
            else:
                self._set("heat", self._day_workers(),
                          f"no temperature reading: duty cycle on ({s['duty_on_minutes']:g} min), "
                          "at most the day worker count", now)
            return
        if self._hot_all_since is not None and now - self._hot_all_since >= s["heat_all_for_s"]:
            if not self.heat_all:
                self.heat_all = True
                self._last_thaw_step = None
                self._heat_text = (f"OVERHEAT {reading_text} (above {s['heat_all_c']:g} °C for "
                                   f"{s['heat_all_for_s']:g} s): all workers frozen; thaw one worker per "
                                   f"{_fmt_min(s['heat_thaw_after_s'])} below {s['heat_thaw_below_c']:g} °C")
        elif not self.heat_all and self._hot_half_since is not None:
            reference = max(self._hot_half_since, self._last_half_step or self._hot_half_since)
            if now - reference >= s["heat_half_for_s"]:
                active = running if running > 0 else limit
                if self.heat_cap is not None:
                    active = min(active, self.heat_cap)
                keep = max(1, math.ceil(active / 2))
                self._last_half_step = now
                self._last_thaw_step = None
                if self.heat_cap is None or keep < self.heat_cap:
                    self.heat_cap = keep
                    self._heat_text = (f"{reading_text} (above {s['heat_half_c']:g} °C for {s['heat_half_for_s']:g} s): "
                                       f"half the running workers frozen, {keep} may run")
        elif self._cool_since is not None and (self.heat_all or self.heat_cap is not None):
            reference = max(self._cool_since, self._last_thaw_step or self._cool_since)
            if now - reference >= s["heat_thaw_after_s"]:
                self._last_thaw_step = now
                self._last_half_step = None
                if self.heat_all:
                    self.heat_all, self.heat_cap = False, 1
                else:
                    self.heat_cap += 1
                if self.heat_cap >= self.workers:
                    self.heat_cap = None
                self._heat_text = (f"{reading_text} (below {s['heat_thaw_below_c']:g} °C for "
                                   f"{_fmt_min(s['heat_thaw_after_s'])}): one worker thawed")
        self._set("heat", 0 if self.heat_all else self.heat_cap, self._heat_text, now)

    # --- rest, schedule, battery, ram ---------------------------------------------------------------

    def _rest_rules(self, now):
        s = self.settings
        every, length = s["rest_every_minutes"] * 60, s["rest_minutes"] * 60
        if every <= 0:
            self._set("rest", None, "rest breaks off", now)
            return
        if self.rest_until is not None and now >= self.rest_until:
            self.rest_until = None
            self.compute_s = 0.0
            self._set("rest", None, f"rest of {s['rest_minutes']:g} min over", now)
        if self.rest_until is None and self.idle_since is not None and now - self.idle_since >= length:
            self.compute_s = 0.0  # nothing ran for a whole rest period: that was the rest
        if self.rest_until is None and self.compute_s >= every:
            self.rest_until = now + length
            self._set("rest", 0, f"rest break: {s['rest_every_minutes']:g} min of compute, "
                      f"all frozen for {s['rest_minutes']:g} min", now, until=self.rest_until)

    def _day_workers(self) -> int:
        return min(int(self.settings["workers_day"]), self.workers)

    def _schedule_rules(self, now):
        s = self.settings
        local = dt.datetime.fromtimestamp(now, self.zone)
        day = in_day(local, s["day_start"], s["day_end"])
        self.day = day
        hours = f"{s['day_start']}-{s['day_end']}"
        if day:
            self._set("schedule", self._day_workers(), f"day hours ({hours}): {self._day_workers()} worker(s)", now)
        else:
            self._set("schedule", min(self.night_workers, self.workers),
                      f"night hours (outside {hours}): {min(self.night_workers, self.workers)} worker(s)", now)

    def _battery_rules(self, now):
        after = self.settings["battery_pause_after_s"]
        if after is None:
            self._set("battery", None, "battery pause off", now)
            return
        if self.on_battery_since is not None and now - self.on_battery_since > after:
            if not self.battery_paused:
                self.battery_paused = True
                percent = (self.battery or {}).get("percent")
                self._set("battery", 0, f"on battery for more than {_fmt_min(after)}"
                          + (f" ({percent:.0f}%)" if percent is not None else "") + ": all frozen", now)
        elif self.battery_paused and (self.battery or {}).get("plugged") is True:
            self.battery_paused = False
            self._set("battery", None, "plugged in", now)
        elif self.battery_paused and not (self.battery or {}).get("present"):
            self.battery_paused = False
            self._set("battery", None, "no battery reported any more", now)

    def _ram_rules(self, now, running, limit):
        s = self.settings
        if s["ram_free_min_gb"] <= 0 or self.ram_gb is None:
            return
        free = self.ram_gb
        if free < s["ram_free_min_gb"]:
            self._ram_ok_since = None
            if self._last_ram_step is None or now - self._last_ram_step >= s["ram_step_s"]:
                base = min(running, self.ram_cap if self.ram_cap is not None else running)
                if base > 0:
                    self._last_ram_step = now
                    self.ram_cap = base - 1
                    self._set("ram", self.ram_cap, f"free RAM {free:.1f} GB (below {s['ram_free_min_gb']:g} GB): "
                              "one worker frozen", now)
            return
        if self.ram_cap is None:
            return
        if free >= s["ram_thaw_gb"]:
            if self._ram_ok_since is None:
                self._ram_ok_since = now
            reference = max(self._ram_ok_since, self._last_ram_step or self._ram_ok_since)
            if now - reference >= s["ram_thaw_after_s"]:
                self._last_ram_step = now
                self.ram_cap += 1
                if self.ram_cap >= self.workers:
                    self.ram_cap = None
                self._set("ram", self.ram_cap, f"free RAM {free:.1f} GB (at least {s['ram_thaw_gb']:g} GB for "
                          f"{_fmt_min(s['ram_thaw_after_s'])}): one worker thawed", now)
        else:
            self._ram_ok_since = None

    # --- reporting ----------------------------------------------------------------------------------

    def _transitions(self, before, now):
        old_limits, _old_texts = before
        notes = []
        for reason in REASONS:
            old, new = old_limits.get(reason), self.limits.get(reason)
            if old == new:
                continue
            old_n = self.workers if old is None else old
            new_n = self.workers if new is None else new
            verb = "freeze" if new_n < old_n else "thaw"
            kind = "overheat" if (reason == "heat" and new == 0 and self.heat_all) else f"governor_{verb}"
            notes.append({"reason": reason, "verb": verb, "kind": kind,
                          "priority": "high" if kind == "overheat" else PRIORITY.get((reason, verb), "default"),
                          "text": self.texts.get(reason, ""), "old": old, "new": new,
                          "until": self.until.get(reason)})
        return notes

    def snapshot(self, now=None) -> dict:
        """The governor's state for control_state.json and the status view."""
        now = self.clock() if now is None else now
        s = self.settings
        heat = dict(self.heat or {})
        heat.pop("at", None)
        out = {
            "enabled": self.enabled,
            "limits": {reason: {"cap": cap, "text": self.texts.get(reason), "since": self.since.get(reason),
                                "until": self.until.get(reason)} for reason, cap in self.limits.items()},
            "heat": {"reading": heat or None, "sensorless": self.sensorless,
                     "fallback": s.get("heat_fallback", "duty_cycle"),
                     "last_reading_age_s": now - self.last_reading_at,
                     "heat_cap": self.heat_cap, "overheat": self.heat_all,
                     "duty_on_s": self.duty_on_s if self.sensorless else None,
                     "duty_off_until": self.duty_off_until},
            "rest": {"compute_s": self.compute_s, "every_s": s["rest_every_minutes"] * 60,
                     "rest_until": self.rest_until},
            "schedule": {"day": self.day, "day_start": s["day_start"], "day_end": s["day_end"],
                         "workers_day": self._day_workers(), "workers_night": min(self.night_workers, self.workers),
                         "zone": str(self.zone), "zone_note": self.zone_note},
            "battery": {k: v for k, v in (self.battery or {}).items() if k in ("present", "plugged", "percent")},
            "on_battery_since": self.on_battery_since,
            "ram_free_gb": self.ram_gb, "ram_cap": self.ram_cap,
            "workers": self.workers,
        }
        return out


def describe_limits(limits: dict, workers: int, *, when=None) -> list[str]:
    """Plain-words lines, one per reason, for a status view: "heat: 3 of 6 (92 °C for 30 s ...)"."""
    lines = []
    for reason in REASONS:
        entry = (limits or {}).get(reason)
        if entry is None:
            continue
        cap = entry.get("cap")
        amount = "all frozen" if cap == 0 else f"at most {cap} of {workers}"
        until = entry.get("until")
        tail = f"; until {when(until)}" if (until and when) else ""
        lines.append(f"{reason}: {amount} ({entry.get('text') or 'no detail'}{tail})")
    return lines


def summary_line(snapshot: dict | None, *, when=None) -> str:
    """One status line for the governor's sensors and counters."""
    if not snapshot:
        return "governor: not reported"
    if not snapshot.get("enabled", True):
        return "governor: off (governor.enabled: false)"
    heat = snapshot.get("heat") or {}
    reading = heat.get("reading") or {}
    if reading.get("available"):
        if "temperature_c" in reading:
            temp = f"{reading['temperature_c']:.0f} °C ({reading.get('source')})"
        else:
            temp = f"CPU speed limit {reading.get('cpu_speed_limit')}% ({reading.get('source')})"
    else:
        temp = f"no reading ({reading.get('reason') or 'none yet'})"
    if heat.get("sensorless"):
        temp += ", alert only" if heat.get("fallback") == "alert_only" else ", duty cycling"
    rest = snapshot.get("rest") or {}
    rest_text = ("rest off" if not rest.get("every_s") else
                 f"compute {rest.get('compute_s', 0) / 60:.0f} of {rest['every_s'] / 60:.0f} min before a rest")
    schedule = snapshot.get("schedule") or {}
    period = "day" if schedule.get("day") else "night"
    battery = snapshot.get("battery") or {}
    if not battery.get("present"):
        power = "no battery"
    else:
        power = "plugged in" if battery.get("plugged") else (
            "ON BATTERY" if battery.get("plugged") is False else "power unknown")
        if battery.get("percent") is not None:
            power += f" {battery['percent']:.0f}%"
    ram = snapshot.get("ram_free_gb")
    ram_text = "RAM free unknown" if ram is None else f"RAM free {ram:.1f} GB"
    return (f"governor: {temp}; {period} ({schedule.get('workers_day')} day / {schedule.get('workers_night')} night "
            f"workers, {schedule.get('day_start')}-{schedule.get('day_end')} {schedule.get('zone')}); {rest_text}; "
            f"{power}; {ram_text}")
