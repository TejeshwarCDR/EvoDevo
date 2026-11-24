"""Amendment 3 (I5): campaign.local.yaml keys, the stdlib YAML-subset reader
(must agree with PyYAML on every shape these files use) and legacy files."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from evodevo.campaign import localcfg
from evodevo.campaign.alerts import Notifier, load_local_config

REPO = Path(__file__).resolve().parents[2]

SHAPES = [
    "ntfy_topic_url: https://ntfy.sh/evodevo-lab-7f3a\n",
    "shell_command: [sh, -c, 'printf \"%s\\n\" \"$0\" >> /tmp/received.log']\n",
    "shell_command: 'true'\n",
    "ntfy_topic_url: ''\n",
    "# only a comment\n\n",
    "machine_id: msi   # the laptop\nntfy: {server: \"https://ntfy.sh\", topic: abc-123, token: null}\n",
    "ntfy:\n  server: https://ntfy.example.org/\n  topic: t1\n  token: tk_abc\nmachine_id: i7\n",
    "shell_command:\n  - /bin/echo\n  - 'two words'\n  - \"q\\\"x\"\n",
    "daily_summary_time: 18:00\ntimezone: Asia/Kolkata\n",
    "daily_summary_time: \"18:00\"\n",
    "summary_include_fitness: yes\nprogress_every_pct: 5\ndisk_free_alert_gb: 12.5\nheartbeat_stale_minutes: 45\n",
    "eta_shift_alert_hours: 1_2\nx: ~\ny:\nz: null\n",
    "url: http://host/path#fragment  # trailing comment\nname: it's\n",
    "nested: {a: [1, 2, {b: c}], d: 'it''s'}\n",
    "---\nmachine_id: mac\n",
]


@pytest.mark.parametrize("text", SHAPES)
def test_the_subset_reader_agrees_with_pyyaml(text):
    assert localcfg.parse_yaml_subset(text) == (yaml.safe_load(text) or {})


def test_the_example_file_agrees_with_pyyaml_when_every_line_is_uncommented():
    lines = []
    for line in (REPO / "campaign.local.yaml.example").read_text().splitlines():
        match = re.match(r"^#( |   )([a-z_]+:.*)$", line)  # "# key: v" or "#   sub: v"
        if match:
            lines.append(" " * (len(match.group(1)) - 1) + match.group(2))
    text = "\n".join(lines) + "\n"
    assert "machine_id: msi" in text and "  topic: " in text
    parsed = localcfg.parse_yaml_subset(text)
    assert parsed == yaml.safe_load(text)
    settings = localcfg.normalize(parsed)
    assert settings["machine_id"] == "msi" and settings["ntfy"]["topic"]
    assert settings["daily_summary_time"] == "18:00" and settings["timezone"] == "Asia/Kolkata"
    assert settings["summary_include_fitness"] is False


@pytest.mark.parametrize("text, message", [
    ("a: &anchor 1\n", "unsupported"),
    ("a: |\n  block\n", "unsupported"),
    ("- 1\n- 2\n", "top level"),
    ("a: 1\na: 2\n", "duplicate"),
    ("a: 'open\n", "unterminated"),
    ("a:\n  - b: 1\n", "block lists"),
    ("a: 1\n---\nb: 2\n", "one YAML document"),
])
def test_unsupported_yaml_is_refused_not_guessed(text, message):
    with pytest.raises(localcfg.LocalConfigError, match=message):
        localcfg.parse_yaml_subset(text)


def test_the_labs_current_file_still_loads_unchanged(tmp_path):
    """The lab's file has only ntfy_topic_url: no machine_id, no ntfy block."""
    path = tmp_path / "campaign.local.yaml"
    path.write_text("ntfy_topic_url: https://ntfy.sh/evodevo-lab-topic\n")
    settings = localcfg.load(path)
    assert settings["machine_id"] == "lab"
    assert settings["ntfy"] is None and settings["ntfy_topic_url"] == "https://ntfy.sh/evodevo-lab-topic"
    assert localcfg.ntfy_target(settings) == ("https://ntfy.sh/evodevo-lab-topic", None)
    assert settings["timezone"] == "Asia/Kolkata" and settings["daily_summary_time"] == "18:00"
    # the PyYAML path (scheduler, monitor, alerts --test) reads it exactly as before
    raw = load_local_config(str(path))
    assert raw == {"ntfy_topic_url": "https://ntfy.sh/evodevo-lab-topic"}
    assert Notifier(raw).channels == ["ntfy_topic_url"]
    assert localcfg.normalize(raw) == settings


def test_new_keys_and_defaults(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("machine_id: i7\nntfy:\n  topic: evodevo-i7\n  token: tk_x\n"
                    "daily_summary_time: 18:00\nprogress_every_pct: 5\n")
    settings = localcfg.load(path)
    assert settings["machine_id"] == "i7"
    assert settings["ntfy"] == {"server": "https://ntfy.sh", "topic": "evodevo-i7", "token": "tk_x"}
    assert localcfg.ntfy_target(settings) == ("https://ntfy.sh/evodevo-i7", "tk_x")
    assert settings["daily_summary_time"] == "18:00"  # unquoted 18:00 is base-60 1080 in YAML 1.1
    assert settings["progress_every_pct"] == 5 and settings["eta_shift_alert_hours"] == 12
    assert settings["heartbeat_stale_minutes"] == 45 and settings["disk_free_alert_gb"] == 10
    assert Notifier(load_local_config(str(path))).channels == ["ntfy"]
    both = {"ntfy": {"topic": "new"}, "ntfy_topic_url": "https://ntfy.sh/old", "shell_command": "true"}
    assert Notifier(both).channels == ["ntfy", "shell_command"]  # the block replaces the legacy URL
    assert localcfg.ntfy_target(both) == ("https://ntfy.sh/new", None)


@pytest.mark.parametrize("raw, message", [
    ({"machine_id": "laptop"}, "machine_id"),
    ({"ntfy": "https://ntfy.sh/x"}, "mapping"),
    ({"ntfy": {"topic": "a/b"}}, "bare topic"),
    ({"ntfy": {"topic": "a", "priority": 5}}, "unknown"),
    ({"ntfy": {"topic": "a", "server": "ntfy.sh"}}, "http"),
    ({"daily_summary_time": "6pm"}, "HH:MM"),
    ({"daily_summary_time": 1500}, "HH:MM"),
    ({"progress_every_pct": 0}, "at least"),
    ({"summary_include_fitness": "no thanks"}, "true or false"),
])
def test_invalid_values_are_refused(raw, message):
    with pytest.raises(localcfg.LocalConfigError, match=message):
        localcfg.normalize(raw)


def test_the_time_zone_comes_from_the_config_not_the_system(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    assert localcfg.zone(localcfg.normalize({})).key == "Asia/Kolkata"
    with pytest.raises(localcfg.LocalConfigError, match="does not resolve"):
        localcfg.zone({"timezone": "Mars/Olympus_Mons"})
