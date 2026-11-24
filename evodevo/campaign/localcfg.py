"""Per-machine notification settings (``campaign.local.yaml``), standard library only.

The file is git-ignored; ``campaign.local.yaml.example`` is the template.
Keys (all optional; unknown keys are ignored, as before):

    machine_id: lab | msi | i7 | mac        (default "lab")
    ntfy: {server: https://ntfy.sh, topic: ..., token: optional}
    timezone: Asia/Kolkata                  (summary and message times; not the system zone)
    daily_summary_time: "18:00"
    progress_every_pct: 10
    eta_shift_alert_hours: 12
    heartbeat_stale_minutes: 45
    disk_free_alert_gb: 10
    summary_include_fitness: false          (keeps outcome values out of routine messages)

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

MACHINES = ("lab", "msi", "i7", "mac")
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
    fitness = raw.get("summary_include_fitness", DEFAULTS["summary_include_fitness"])
    if fitness is None:
        fitness = False
    if not isinstance(fitness, bool):
        raise LocalConfigError(f"summary_include_fitness must be true or false, got {fitness!r}")
    return {
        "machine_id": machine,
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
        return f"{server}/{str(block['topic']).strip('/')}", (block.get("token") or None)
    url = config.get("ntfy_topic_url")
    if url:
        return str(url), None
    return None


def zone(config: dict):
    """The configured ZoneInfo; raises LocalConfigError if the name does not resolve."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    name = (config or {}).get("timezone") or DEFAULTS["timezone"]
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise LocalConfigError(f"timezone {name!r} does not resolve: {exc}") from exc
