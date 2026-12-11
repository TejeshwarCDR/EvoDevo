"""Per-machine notification settings (``campaign.local.yaml``), standard library only.

The file is git-ignored; ``campaign.local.yaml.example`` is the template.
Keys (all optional; unknown keys are ignored, as before):

    machine_id: lab | lab2 | msi | acer | lenovo | i7 | mac   (default "lab"; F5 added acer and lenovo,
                                             OPS lab2)
    workers: 14                             (OPS, wsl profile: the worker count; default logical CPUs - 2)
    owner: Tejeshwar                        (F5: who looks after this machine; in heartbeats)
    ntfy: {server: https://ntfy.sh, topic: ..., token: optional}
    heartbeat_topic: ...                    (F5: a second topic on the same server that nobody
                                             subscribes to; the fleet check reads it)
    timezone: Asia/Kolkata                  (summary and message times; not the system zone)
    daily_summary_time: "18:00"
    progress_every_pct: 10
    eta_shift_alert_hours: 12
    heartbeat_stale_minutes: 45
    disk_free_alert_gb: 10
    disk_watch: ['C:\\', 'D:\\']            (3.2a: more folders or drives whose free space is watched with
                                             the same threshold, besides the campaign's own; default none)
    summary_include_fitness: false          (keeps outcome values out of routine messages)
    backup_dir: 'C:\\Users\\me\\OneDrive\\EvoDevo-backup'
                                            (F10, Windows laptops: where ``ctl backup`` copies the
                                             results; %VARIABLES% and ~ are expanded when it runs)

and the two keys that existed before Amendment 3, which still work unchanged:

    ntfy_topic_url: https://ntfy.sh/<topic> (POST target; used when there is no ``ntfy`` block)
    shell_command: [...]                    (legacy alert channel; not used by the event stream)

This module never imports PyYAML: the watchdog (``evodevo.campaign.watchdog``)
must run on the standard library alone, so :func:`parse_yaml_subset` reads the
small subset of YAML these files use (block mappings, block lists, flow lists
and mappings, quoted and plain scalars, comments). Anything else (anchors,
tags, block scalars, several documents) is refused with :class:`LocalConfigError`
rather than guessed. The scheduler, which has PyYAML, loads the file with
``alerts.load_local_config`` as before and passes the dict to :func:`normalize`,
so both readers share one interpretation of the keys.
"""
from __future__ import annotations

import os
import re

MACHINES = ("lab", "lab2", "msi", "acer", "lenovo", "i7", "mac")
DEFAULT_MACHINE = "lab"
DEFAULTS = {
    "timezone": "Asia/Kolkata",
    "daily_summary_time": "18:00",
    "progress_every_pct": 10,
    "eta_shift_alert_hours": 12,
    "heartbeat_stale_minutes": 45,
    "disk_free_alert_gb": 10,
    "summary_include_fitness": False,
}
DEFAULT_NTFY_SERVER = "https://ntfy.sh"
DEFAULT_CONFIG = "campaign.local.yaml"
CONFIG_ENV = "EVODEVO_NOTIFY_CONFIG"
TOKEN_ENV = "EVODEVO_NTFY_TOKEN"


class LocalConfigError(ValueError):
    """campaign.local.yaml is malformed or holds an invalid value."""


# --- the YAML subset -------------------------------------------------------------

_BOOL = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False}
_INT = re.compile(r"^[-+]?(0|[1-9][0-9_]*)$")
_FLOAT = re.compile(r"^[-+]?([0-9][0-9_]*)?\.[0-9_]+([eE][-+]?[0-9]+)?$|^[-+]?[0-9][0-9_]*[eE][-+]?[0-9]+$")
_SEXAGESIMAL = re.compile(r"^[-+]?[1-9][0-9_]*(:[0-5]?[0-9])+$")


def _strip_comment(line: str) -> str:
    """Remove a trailing comment that is not inside quotes."""
    quote = None
    for index, char in enumerate(line):
        if quote:
            if char == quote:
                quote = None
            continue
        if char in "'\"":
            quote = char
        elif char == "#" and (index == 0 or line[index - 1] in " \t"):
            return line[:index].rstrip()
    return line.rstrip()


def _scalar(text: str, where: str):
    text = text.strip()
    if text == "" or text in ("~", "null", "Null", "NULL"):
        return None
    if text[0] in "'\"":
        return _quoted(text, where)
    if text[0] in "&*!|>%@`":
        raise LocalConfigError(f"{where}: unsupported YAML ({text!r}); use a plain or quoted value")
    lowered = text.lower()
    if lowered in _BOOL:
        return _BOOL[lowered]
    if _INT.match(text):
        return int(text.replace("_", ""))
    if _FLOAT.match(text):
        return float(text.replace("_", ""))
    if _SEXAGESIMAL.match(text):
        # PyYAML (YAML 1.1) reads an unquoted 18:00 as the base-60 integer
        # 1080; do the same so both readers agree. normalize() maps it back.
        sign = -1 if text.startswith("-") else 1
        value = 0
        for part in text.lstrip("+-").split(":"):
            value = value * 60 + int(part.replace("_", ""))
        return sign * value
    return text


def _quoted(text: str, where: str):
    quote = text[0]
    if len(text) < 2 or text[-1] != quote:
        raise LocalConfigError(f"{where}: unterminated quoted value {text!r}")
    body = text[1:-1]
    if quote == "'":
        return body.replace("''", "'")
    escapes = {"\\": "\\", '"': '"', "n": "\n", "t": "\t", "/": "/", "0": "\0"}
    out, index = [], 0
    while index < len(body):
        char = body[index]
        if char == "\\" and index + 1 < len(body):
            nxt = body[index + 1]
            if nxt not in escapes:
                raise LocalConfigError(f"{where}: unsupported escape \\{nxt}")
            out.append(escapes[nxt])
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _flow(text: str, where: str):
    """A flow list ``[a, b]`` or mapping ``{k: v}``, nested, or a scalar."""
    text = text.strip()
    if text[:1] not in ("[", "{", "'", '"'):
        return _scalar(text, where)  # a block-context plain scalar may contain commas
    value, rest = _flow_value(text, where)
    if rest.strip():
        raise LocalConfigError(f"{where}: unexpected text after a value: {rest.strip()!r}")
    return value


def _flow_value(text: str, where: str):
    text = text.lstrip()
    if text.startswith("["):
        items, text = [], text[1:].lstrip()
        if text.startswith("]"):
            return items, text[1:]
        while True:
            item, text = _flow_value(text, where)
            items.append(item)
            text = text.lstrip()
            if text.startswith(","):
                text = text[1:]
                continue
            if text.startswith("]"):
                return items, text[1:]
            raise LocalConfigError(f"{where}: malformed flow list")
    if text.startswith("{"):
        mapping, text = {}, text[1:].lstrip()
        if text.startswith("}"):
            return mapping, text[1:]
        while True:
            key, text = _flow_token(text, where, stop=":")
            text = text.lstrip()
            if not text.startswith(":"):
                raise LocalConfigError(f"{where}: flow mapping entry without ':'")
            value, text = _flow_value(text[1:], where)
            mapping[_scalar(key, where)] = value
            text = text.lstrip()
            if text.startswith(","):
                text = text[1:]
                continue
            if text.startswith("}"):
                return mapping, text[1:]
            raise LocalConfigError(f"{where}: malformed flow mapping")
    token, rest = _flow_token(text, where, stop=",]}")
    return _scalar(token, where), rest


def _flow_token(text: str, where: str, stop: str):
    text = text.lstrip()
    if text[:1] in ("'", '"'):
        quote, index = text[0], 1
        while index < len(text):
            if text[index] == quote:
                if quote == "'" and text[index + 1:index + 2] == "'":
                    index += 2
                    continue
                if quote == '"' and text[index - 1] == "\\":
                    index += 1
                    continue
                return text[:index + 1], text[index + 1:]
            index += 1
        raise LocalConfigError(f"{where}: unterminated quoted value")
    index = 0
    while index < len(text):
        char = text[index]
        if char in stop and (char != ":" or text[index + 1:index + 2] in (" ", "")):
            break
        index += 1
    return text[:index].strip(), text[index:]


def _split_key(content: str, where: str):
    """``key: value`` -> (key, value text); the colon must be followed by a space or the end."""
    if content[:1] in ("'", '"'):
        token, rest = _flow_token(content, where, stop=":")
        key = _scalar(token, where)
    else:
        match = re.match(r"^([^:#]+?)\s*:(\s|$)", content)
        if not match:
            raise LocalConfigError(f"{where}: expected 'key: value', got {content!r}")
        key, rest = match.group(1), content[match.end(1):]
    rest = rest.lstrip()
    if not rest.startswith(":"):
        raise LocalConfigError(f"{where}: expected 'key: value', got {content!r}")
    return str(key), rest[1:].strip()


def parse_yaml_subset(text: str, source: str = "<config>"):
    """The mapping a small YAML document describes (see the module docstring)."""
    lines = []
    for number, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[:len(raw) - len(raw.lstrip())]:
            raise LocalConfigError(f"{source}:{number}: tab indentation is not allowed in YAML")
        stripped = _strip_comment(raw)
        if not stripped.strip():
            continue
        if stripped.strip() in ("---", "..."):
            if lines:
                raise LocalConfigError(f"{source}:{number}: only one YAML document is supported")
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append((number, indent, stripped.strip()))
    if not lines:
        return {}
    value, index = _block(lines, 0, lines[0][1], source)
    if index != len(lines):
        number = lines[index][0]
        raise LocalConfigError(f"{source}:{number}: unexpected indentation")
    if not isinstance(value, dict):
        raise LocalConfigError(f"{source}: the top level must be a mapping")
    return value


def _block(lines, index, indent, source):
    number, _, content = lines[index]
    if content.startswith("- ") or content == "-":
        return _block_list(lines, index, indent, source)
    if content[0] in "[{" or ": " not in content + " " and not content.endswith(":"):
        if index == 0:
            raise LocalConfigError(f"{source}:{number}: the top level must be a mapping")
        return _flow(content, f"{source}:{number}"), index + 1
    return _block_map(lines, index, indent, source)


def _block_map(lines, index, indent, source):
    mapping = {}
    while index < len(lines):
        number, current, content = lines[index]
        if current < indent:
            break
        if current > indent:
            raise LocalConfigError(f"{source}:{number}: unexpected indentation")
        if content.startswith("- "):
            break
        where = f"{source}:{number}"
        key, rest = _split_key(content, where)
        if key in mapping:
            raise LocalConfigError(f"{where}: duplicate key {key!r}")
        index += 1
        if rest:
            mapping[key] = _flow(rest, where)
        elif index < len(lines) and (lines[index][1] > indent or
                                     (lines[index][1] == indent and lines[index][2].startswith("- "))):
            mapping[key], index = _block(lines, index, lines[index][1], source)
        else:
            mapping[key] = None
    return mapping, index


def _block_list(lines, index, indent, source):
    items = []
    while index < len(lines):
        number, current, content = lines[index]
        if current != indent or not (content.startswith("- ") or content == "-"):
            break
        rest = content[1:].strip()
        where = f"{source}:{number}"
        if ": " in rest or rest.endswith(":"):
            raise LocalConfigError(f"{where}: mappings inside block lists are not supported; use a flow list")
        items.append(_flow(rest, where))
        index += 1
    return items, index


# --- interpretation ---------------------------------------------------------------

def config_path(path=None) -> str:
    """Explicit path, else $EVODEVO_NOTIFY_CONFIG, else ./campaign.local.yaml (as alerts.py)."""
    return path or os.environ.get(CONFIG_ENV) or DEFAULT_CONFIG


def read_raw(path=None) -> dict:
    """The file's mapping, parsed without PyYAML; a missing file is {} (as before)."""
    resolved = config_path(path)
    try:
        with open(resolved, encoding="utf-8") as handle:
            text = handle.read()
    except FileNotFoundError:
        return {}
    return parse_yaml_subset(text, resolved)


def load(path=None) -> dict:
    """Read and :func:`normalize` a campaign.local.yaml without PyYAML."""
    return normalize(read_raw(path))


def _summary_time(value) -> str:
    if isinstance(value, bool):
        raise LocalConfigError(f"daily_summary_time must be HH:MM, got {value!r}")
    if isinstance(value, int):  # PyYAML's base-60 reading of an unquoted 18:00
        if not 0 <= value < 24 * 60:
            raise LocalConfigError(f"daily_summary_time must be HH:MM, got {value!r}")
        return f"{value // 60:02d}:{value % 60:02d}"
    match = re.match(r"^([01]?[0-9]|2[0-3]):([0-5][0-9])$", str(value).strip())
    if not match:
        raise LocalConfigError(f"daily_summary_time must be HH:MM (24 h), got {value!r}")
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def _number(raw: dict, key: str, kind, minimum):
    value = raw.get(key, DEFAULTS[key])
    if value is None:
        value = DEFAULTS[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LocalConfigError(f"{key} must be a number, got {value!r}")
    if value < minimum:
        raise LocalConfigError(f"{key} must be at least {minimum}, got {value!r}")
    return kind(value)


def normalize(raw: dict | None) -> dict:
    """Validated settings with defaults filled in. Legacy keys are kept as given."""
    raw = dict(raw or {})
    machine = raw.get("machine_id") or DEFAULT_MACHINE
    if machine not in MACHINES:
        raise LocalConfigError(f"machine_id must be one of {list(MACHINES)}, got {machine!r}")
    ntfy = raw.get("ntfy")
    if ntfy is not None:
        if not isinstance(ntfy, dict):
            raise LocalConfigError("ntfy must be a mapping {server, topic, token}")
        unknown = sorted(set(ntfy) - {"server", "topic", "token"})
        if unknown:
            raise LocalConfigError(f"ntfy has unknown key(s) {unknown}; known: server, topic, token")
        topic = str(ntfy.get("topic") or "").strip().strip("/")
        if "/" in topic:
            raise LocalConfigError(f"ntfy.topic must be a bare topic name, got {topic!r}")
        ntfy = {"server": str(ntfy.get("server") or DEFAULT_NTFY_SERVER).rstrip("/"),
                "topic": topic or None,
                "token": str(ntfy["token"]) if ntfy.get("token") else None}
        if not ntfy["server"].startswith(("http://", "https://")):
            raise LocalConfigError(f"ntfy.server must be an http(s) URL, got {ntfy['server']!r}")
    timezone = raw.get("timezone") or DEFAULTS["timezone"]
    if not isinstance(timezone, str):
        raise LocalConfigError(f"timezone must be an IANA name such as Asia/Kolkata, got {timezone!r}")
    owner = raw.get("owner")
    if owner is not None:
        if isinstance(owner, bool) or not isinstance(owner, (str, int)):
            raise LocalConfigError(f"owner must be a name, got {owner!r}")
        owner = str(owner).strip() or None
    heartbeat_topic = raw.get("heartbeat_topic")
    if heartbeat_topic is not None:
        if not isinstance(heartbeat_topic, (str, int)) or isinstance(heartbeat_topic, bool):
            raise LocalConfigError(f"heartbeat_topic must be a bare topic name, got {heartbeat_topic!r}")
        heartbeat_topic = str(heartbeat_topic).strip().strip("/") or None
        if heartbeat_topic and ("/" in heartbeat_topic or not re.match(r"^[-_A-Za-z0-9]{1,64}$", heartbeat_topic)):
            raise LocalConfigError("heartbeat_topic must be a bare ntfy topic name (letters, digits, - and _), "
                                   f"got {heartbeat_topic!r}")
        alert_topic = (ntfy or {}).get("topic") or _url_topic(raw.get("ntfy_topic_url"))
        if heartbeat_topic and heartbeat_topic == alert_topic:
            raise LocalConfigError("heartbeat_topic must differ from the alert topic: nobody subscribes to it")
    fitness = raw.get("summary_include_fitness", DEFAULTS["summary_include_fitness"])
    if fitness is None:
        fitness = False
    if not isinstance(fitness, bool):
        raise LocalConfigError(f"summary_include_fitness must be true or false, got {fitness!r}")
    backup_dir = raw.get("backup_dir")
    if backup_dir is not None:
        if isinstance(backup_dir, bool) or not isinstance(backup_dir, str):
            raise LocalConfigError(f"backup_dir must be a folder path (in single quotes on Windows), "
                                   f"got {backup_dir!r}")
        backup_dir = backup_dir.strip() or None
    disk_watch = raw.get("disk_watch")
    if disk_watch is None:
        disk_watch = []
    if not isinstance(disk_watch, list) or not all(isinstance(p, str) and p.strip() for p in disk_watch):
        raise LocalConfigError(f"disk_watch must be a list of folder paths (in single quotes on Windows), "
                               f"got {disk_watch!r}")
    return {
        "machine_id": machine,
        "owner": owner,
        "heartbeat_topic": heartbeat_topic,
        "ntfy": ntfy,
        "ntfy_topic_url": raw.get("ntfy_topic_url") or None,
        "shell_command": raw.get("shell_command") or None,
        "timezone": timezone,
        "daily_summary_time": _summary_time(raw.get("daily_summary_time") or DEFAULTS["daily_summary_time"]),
        "progress_every_pct": _number(raw, "progress_every_pct", float, 1),
        "eta_shift_alert_hours": _number(raw, "eta_shift_alert_hours", float, 0),
        "heartbeat_stale_minutes": _number(raw, "heartbeat_stale_minutes", float, 1),
        "disk_free_alert_gb": _number(raw, "disk_free_alert_gb", float, 0),
        "summary_include_fitness": fitness,
        "backup_dir": backup_dir,
        "disk_watch": [p.strip() for p in disk_watch],
    }


def ntfy_target(config: dict):
    """(url, token) for the event stream, or None when no ntfy channel is set.

    The ``ntfy`` block wins; otherwise the legacy ``ntfy_topic_url`` (the lab's
    existing topic) is the target. Accepts a raw or a normalized mapping.
    """
    config = config or {}
    block = config.get("ntfy")
    if isinstance(block, dict) and block.get("topic"):
        server = str(block.get("server") or DEFAULT_NTFY_SERVER).rstrip("/")
        return f"{server}/{str(block['topic']).strip('/')}", (block.get("token") or env_token())
    url = config.get("ntfy_topic_url")
    if url:
        return str(url), env_token()
    return None


def env_token():
    """OPS: the bearer token of ``EVODEVO_NTFY_TOKEN``; campaign.local.yaml's own token wins over it."""
    return os.environ.get(TOKEN_ENV) or None


def _url_topic(url):
    """The last path segment of an ntfy topic URL (``https://ntfy.sh/abc`` -> ``abc``)."""
    if not url:
        return None
    from urllib.parse import urlsplit
    return urlsplit(str(url)).path.strip("/").split("/")[-1] or None


def _url_server(url):
    if not url:
        return None
    from urllib.parse import urlsplit
    parts = urlsplit(str(url))
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def heartbeat_target(config: dict):
    """F5: (url, token) of the heartbeat topic, or None when ``heartbeat_topic`` is not set.

    The server is the ``ntfy`` block's (with its token); without a block, the
    server of the legacy ``ntfy_topic_url`` (the lab's file); else ntfy.sh."""
    config = config or {}
    topic = config.get("heartbeat_topic")
    if not topic:
        return None
    block = config.get("ntfy") if isinstance(config.get("ntfy"), dict) else None
    if block:
        server = str(block.get("server") or DEFAULT_NTFY_SERVER).rstrip("/")
        token = block.get("token") or env_token()
    else:
        server = _url_server(config.get("ntfy_topic_url")) or DEFAULT_NTFY_SERVER
        token = env_token()
    return f"{server}/{str(topic).strip('/')}", token


def zone(config: dict):
    """The configured ZoneInfo; raises LocalConfigError if the name does not resolve."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    name = (config or {}).get("timezone") or DEFAULTS["timezone"]
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise LocalConfigError(f"timezone {name!r} does not resolve: {exc}") from exc


# --- F4: heat governor, rest breaks, day and night, battery, owner comfort -----------------

GOVERNOR_KEY = "governor"
GOVERNOR_DEFAULTS = {
    "enabled": True,
    # heat (°C, seconds): above heat_half_c for heat_half_for_s -> freeze half the
    # active workers; above heat_all_c for heat_all_for_s -> freeze all and a HIGH
    # "overheat" alert; one worker thawed per heat_thaw_after_s below heat_thaw_below_c.
    "heat_half_c": 90.0, "heat_half_for_s": 30.0,
    "heat_all_c": 95.0, "heat_all_for_s": 10.0,
    "heat_thaw_below_c": 80.0, "heat_thaw_after_s": 120.0,
    "sensor_sample_s": 5.0,          # how often the temperature is read
    "sensor_max_age_s": 30.0,        # an older sensors.json reading counts as no reading (Windows)
    "sensors_file": None,            # Windows default: %ProgramData%\EvoDevo\sensors.json
    # no reading for no_reading_minutes -> one alert, then duty cycling at most workers_day
    "no_reading_minutes": 5.0, "duty_on_minutes": 40.0, "duty_off_minutes": 10.0,
    # ... or, with heat_fallback: alert_only (OPS; a desktop without a sensor), one alert and no limit
    "heat_fallback": "duty_cycle",
    # rest breaks: after rest_every_minutes of active compute, freeze all for rest_minutes (0 = off)
    "rest_every_minutes": 120.0, "rest_minutes": 10.0,
    # day and night (in the top-level timezone)
    "workers_day": 2, "workers_night": None,  # None: physical cores - 2
    "day_start": "09:00", "day_end": "23:00",
    # battery: freeze all after this long on battery (None = never); thaw when plugged in
    "battery_pause_after_s": 120.0,
    # RAM guard: below ram_free_min_gb free, freeze one more worker every ram_step_s (0 = off);
    # thaw one per ram_thaw_after_s once at least ram_thaw_gb is free
    "ram_free_min_gb": 2.0, "ram_step_s": 60.0, "ram_thaw_gb": 3.0, "ram_thaw_after_s": 120.0,
    # worker process priority for Amendment 3 campaigns: low = BELOW_NORMAL (Windows), nice 10 (POSIX)
    "worker_priority": "low",
}
HEAT_FALLBACKS = ("duty_cycle", "alert_only")
_GOVERNOR_POSITIVE = ("heat_half_for_s", "heat_all_for_s", "heat_thaw_after_s", "sensor_sample_s",
                      "sensor_max_age_s", "no_reading_minutes", "duty_on_minutes", "duty_off_minutes",
                      "ram_step_s", "ram_thaw_after_s")
_GOVERNOR_NONNEGATIVE = ("rest_every_minutes", "rest_minutes", "ram_free_min_gb", "ram_thaw_gb")


def _clock_time(key: str, value) -> str:
    """HH:MM (24 h); an unquoted 09:00 that PyYAML read as base-60 minutes is accepted."""
    if isinstance(value, bool):
        raise LocalConfigError(f"governor.{key} must be HH:MM, got {value!r}")
    if isinstance(value, int):
        if not 0 <= value < 24 * 60:
            raise LocalConfigError(f"governor.{key} must be HH:MM, got {value!r}")
        return f"{value // 60:02d}:{value % 60:02d}"
    match = re.match(r"^([01]?[0-9]|2[0-3]):([0-5][0-9])$", str(value).strip())
    if not match:
        raise LocalConfigError(f"governor.{key} must be HH:MM (24 h), got {value!r}")
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def governor_settings(raw: dict | None) -> dict:
    """F4: the validated ``governor`` block of campaign.local.yaml with defaults filled in.

    These settings decide only *when* trainings run, never what they compute
    (AMENDMENT_3_1 §6), so they live in this git-ignored per-machine file and
    never in a hash-locked campaign config. Unknown keys are refused, so a typo
    cannot silently leave a default in force."""
    block = (raw or {}).get(GOVERNOR_KEY)
    if block is None:
        block = {}
    if not isinstance(block, dict):
        raise LocalConfigError("governor must be a mapping of settings (see campaign.local.yaml.example)")
    unknown = sorted(set(block) - set(GOVERNOR_DEFAULTS))
    if unknown:
        raise LocalConfigError(f"governor has unknown key(s) {unknown}; known: {sorted(GOVERNOR_DEFAULTS)}")
    settings = dict(GOVERNOR_DEFAULTS)
    if (raw or {}).get("heat_fallback") is not None:
        settings["heat_fallback"] = raw["heat_fallback"]  # also accepted at the top level
    for key, value in block.items():
        if value is not None or key in ("workers_night", "sensors_file", "battery_pause_after_s"):
            settings[key] = value
    if not isinstance(settings["enabled"], bool):
        raise LocalConfigError(f"governor.enabled must be true or false, got {settings['enabled']!r}")
    for key in ("heat_half_c", "heat_all_c", "heat_thaw_below_c", *_GOVERNOR_POSITIVE, *_GOVERNOR_NONNEGATIVE):
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise LocalConfigError(f"governor.{key} must be a number, got {value!r}")
        if key in _GOVERNOR_POSITIVE and value <= 0:
            raise LocalConfigError(f"governor.{key} must be greater than 0, got {value!r}")
        if key in _GOVERNOR_NONNEGATIVE and value < 0:
            raise LocalConfigError(f"governor.{key} must be at least 0, got {value!r}")
        settings[key] = float(value)
    if not settings["heat_thaw_below_c"] < settings["heat_half_c"] <= settings["heat_all_c"]:
        raise LocalConfigError("governor heat thresholds must satisfy heat_thaw_below_c < heat_half_c <= heat_all_c, "
                               f"got {settings['heat_thaw_below_c']:g} / {settings['heat_half_c']:g} / "
                               f"{settings['heat_all_c']:g}")
    if settings["rest_every_minutes"] > 0 and settings["rest_minutes"] <= 0:
        raise LocalConfigError("governor.rest_minutes must be greater than 0 while rest_every_minutes is set")
    if settings["ram_free_min_gb"] > 0 and settings["ram_thaw_gb"] < settings["ram_free_min_gb"]:
        raise LocalConfigError("governor.ram_thaw_gb must be at least ram_free_min_gb")
    for key in ("workers_day", "workers_night"):
        value = settings[key]
        if value is None and key == "workers_night":
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise LocalConfigError(f"governor.{key} must be a whole number of workers (at least 1), got {value!r}")
    settings["day_start"] = _clock_time("day_start", settings["day_start"])
    settings["day_end"] = _clock_time("day_end", settings["day_end"])
    if settings["day_start"] == settings["day_end"]:
        raise LocalConfigError("governor.day_start and day_end must differ")
    battery = settings["battery_pause_after_s"]
    if battery is not None and (isinstance(battery, bool) or not isinstance(battery, (int, float)) or battery < 0):
        raise LocalConfigError(f"governor.battery_pause_after_s must be seconds (>= 0) or null, got {battery!r}")
    settings["battery_pause_after_s"] = None if battery is None else float(battery)
    if settings["worker_priority"] not in ("low", "normal"):
        raise LocalConfigError(f"governor.worker_priority must be low or normal, got {settings['worker_priority']!r}")
    if settings["heat_fallback"] not in HEAT_FALLBACKS:
        raise LocalConfigError(f"heat_fallback must be one of {list(HEAT_FALLBACKS)}, got {settings['heat_fallback']!r}")
    if settings["sensors_file"] is not None and not isinstance(settings["sensors_file"], str):
        raise LocalConfigError(f"governor.sensors_file must be a path, got {settings['sensors_file']!r}")
    return settings


# --- F6: measured throughput -------------------------------------------------------------------

THROUGHPUT_KEY = "throughput"
JOURNAL_CELL_NUMBERS = ("workers", "trainings", "trainings_per_day", "steps",
                        "wall_p50_s", "wall_p90_s", "wall_p95_s", "wall_max_s")
CORE_CELL_NUMBERS = ("trainings", "wall_mean_s", "wall_p50_s", "wall_p95_s")
CELL_KEYS = {"mean", "sd", "cpu_mean", "source", "stage", *JOURNAL_CELL_NUMBERS, "p_core", "e_core"}
THROUGHPUT_KEYS = ("measured", "utilization", "effective_workers", "relative_error", "seconds_per_million_steps")


def throughput_settings(raw: dict | None) -> dict | None:
    """F6: the validated ``throughput`` block (written in S3), or None when absent.

    The block start and cutoff rules of an Amendment 3.1 plan project each
    block's p95 finish from it until the campaign has its own measurements::

        throughput:
          measured: "S3 bench, 2026-11-29"      # free text, for the record
          utilization: 0.95                      # optional (default 1.0)
          effective_workers: 8                   # optional (default: the scheduler's workers)
          relative_error: 0.1                    # optional (default 0.1)
          seconds_per_million_steps:             # one training, per 1M PPO steps, by "task|grid"
            "Walker-v0|5": {mean: 2600, sd: 120, cpu_mean: 2550}

    ``mean`` and ``sd`` are elapsed seconds and ``cpu_mean`` is optional worker
    CPU seconds, all per million steps, including cells written before a
    screen. CPU headroom compares the scaled ``cpu_mean`` with the per-training
    CPU-time limit once the budget is known. ``amend3 bench
    --write-local-throughput`` writes this block.

    A cell from ``amend3 throughput --from-journal`` (OPS) also has ``source:
    journal`` and what was measured (:data:`JOURNAL_CELL_NUMBERS`, ``stage``,
    ``p_core``/``e_core``). A cell without ``source: journal`` is a bench, which
    the start gate multiplies by measure.BENCH_REAL_FACTOR.

    Like the governor, it only decides *when* work starts, never what it
    computes, so it lives in this git-ignored file. Unknown keys are refused."""
    block = (raw or {}).get(THROUGHPUT_KEY)
    if block is None:
        return None
    if not isinstance(block, dict):
        raise LocalConfigError("throughput must be a mapping (see campaign.local.yaml.example)")
    unknown = sorted(set(block) - set(THROUGHPUT_KEYS))
    if unknown:
        raise LocalConfigError(f"throughput has unknown key(s) {unknown}; known: {list(THROUGHPUT_KEYS)}")
    out = {"measured": block.get("measured"), "utilization": 1.0, "effective_workers": None,
           "relative_error": 0.1, "seconds_per_million_steps": {}}
    for key, low, high in (("utilization", 0.0, 1.0), ("relative_error", 0.0, None)):
        value = block.get(key, out[key])
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < low or \
                (high is not None and value > high) or (key == "utilization" and value <= 0):
            raise LocalConfigError(f"throughput.{key} must be a number in range, got {value!r}")
        out[key] = float(value)
    workers = block.get("effective_workers")
    if workers is not None and (isinstance(workers, bool) or not isinstance(workers, int) or workers < 1):
        raise LocalConfigError(f"throughput.effective_workers must be a whole number >= 1, got {workers!r}")
    out["effective_workers"] = workers
    cells = block.get("seconds_per_million_steps") or {}
    if not isinstance(cells, dict):
        raise LocalConfigError("throughput.seconds_per_million_steps must map 'task|grid' to {mean, sd}")
    for cell, value in cells.items():
        task, _, grid = str(cell).partition("|")
        if not task or not grid.isdigit():
            raise LocalConfigError(f"throughput.seconds_per_million_steps key {cell!r} must be 'Task-v0|5'")
        if not isinstance(value, dict) or set(value) - CELL_KEYS or "mean" not in value:
            raise LocalConfigError(f"throughput.seconds_per_million_steps[{cell!r}] must be {{mean, sd[, cpu_mean]}} "
                                   "(or as `amend3 throughput --from-journal` writes it)")
        mean, sd = value["mean"], value.get("sd", 0.0)
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (mean, sd)) or mean <= 0 or sd < 0:
            raise LocalConfigError(f"throughput.seconds_per_million_steps[{cell!r}] needs mean > 0 and sd >= 0")
        entry = {"mean": float(mean), "sd": float(sd)}
        cpu = value.get("cpu_mean")
        if cpu is not None:
            if isinstance(cpu, bool) or not isinstance(cpu, (int, float)) or cpu <= 0:
                raise LocalConfigError(f"throughput.seconds_per_million_steps[{cell!r}].cpu_mean must be > 0")
            entry["cpu_mean"] = float(cpu)
        entry.update(_journal_cell(cell, value))
        out["seconds_per_million_steps"][f"{task}|{int(grid)}"] = entry
    return out


def workers_setting(raw: dict | None) -> int | None:
    """OPS: the top-level ``workers`` of campaign.local.yaml (wsl profile), or None."""
    value = (raw or {}).get("workers")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise LocalConfigError(f"workers must be a whole number >= 1, got {value!r}")
    return value


def _journal_cell(cell: str, value: dict) -> dict:
    """OPS: the validated extra keys of a ``source: journal`` cell ({} for a bench cell)."""
    where = f"throughput.seconds_per_million_steps[{cell!r}]"

    def number(name, item):
        if isinstance(item, bool) or not isinstance(item, (int, float)) or item <= 0:
            raise LocalConfigError(f"{where}.{name} must be a number > 0, got {item!r}")
        return item
    source = value.get("source")
    if source not in (None, "bench", "journal"):
        raise LocalConfigError(f"{where}.source must be bench or journal, got {source!r}")
    if source != "journal":
        extra = sorted(set(value) - {"mean", "sd", "cpu_mean", "source"})
        if extra:
            raise LocalConfigError(f"{where} has {extra}, which only a 'source: journal' cell may have")
        return {}
    out = {"source": "journal"}
    for name in JOURNAL_CELL_NUMBERS:
        if value.get(name) is not None:
            out[name] = number(name, value[name])
    if value.get("stage") is not None:
        out["stage"] = str(value["stage"])
    for kind in ("p_core", "e_core"):
        item = value.get(kind)
        if item is None:
            continue
        if not isinstance(item, dict) or set(item) - set(CORE_CELL_NUMBERS):
            raise LocalConfigError(f"{where}.{kind} may hold only {list(CORE_CELL_NUMBERS)}")
        out[kind] = {name: number(f"{kind}.{name}", entry) for name, entry in item.items()}
    return out


def replace_top_level_block(text: str, key: str, block: str) -> str:
    """F10: ``text`` with its top-level ``key:`` block replaced by ``block`` (or ``block`` appended).

    Only that block changes: every other line, comment and key keeps its bytes.
    The block is the ``key:`` line and the indented (or blank) lines under it;
    a commented-out example (``# key:``) is not a block and stays."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if re.match(rf"^{re.escape(key)}\s*:(\s|$)", line)), None)
    new = block.rstrip("\n").splitlines()
    if start is None:
        while lines and not lines[-1].strip():
            lines.pop()
        out = [*lines, *([""] if lines else []), *new]
    else:
        end = start + 1
        while end < len(lines) and (not lines[end].strip() or lines[end][:1] in (" ", "\t")):
            end += 1
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1  # trailing blank lines belong to what follows
        out = [*lines[:start], *new, *lines[end:]]
    return "\n".join(out) + "\n"
