"""F5 machine side: per-machine config (acer, lenovo, owner, heartbeat_topic), heartbeat
payloads, deduplication (no identical notification within 30 min), frozen time by
reason, the watchdog's 30-min heartbeats and summary additions, ctl's resume gaps
and heartbeats, and the E3 screen's notifications. Fake clocks and a fake ntfy
sink; no real network."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from evodevo.campaign import ctl, heartbeat, intent, localcfg, ntfy
from evodevo.campaign import events as events_mod
from evodevo.campaign.runcontrol import RunControl
from evodevo.campaign.screen_events import ScreenEvents, decision_text
from evodevo.campaign.watchdog import Watchdog
from tests.campaign.ntfy_sink import NtfySink
from tests.campaign.test_a3_watchdog import _fake_campaign, ist

REPO = Path(__file__).resolve().parents[2]
HEAVY = ("numpy", "torch", "yaml", "evogym", "psutil", "stable_baselines3", "gymnasium")
NOW = ist(2026, 11, 24, 18, 0)
H = 3600.0


class Clock:
    def __init__(self, now):
        self.now = float(now)

    def __call__(self):
        return self.now


# --- 1. campaign.local.yaml ---------------------------------------------------------------------

@pytest.mark.parametrize("machine", ["lab", "msi", "acer", "lenovo"])
def test_the_four_executors_are_valid_machine_ids(machine):
    assert localcfg.normalize({"machine_id": machine})["machine_id"] == machine


def test_owner_and_heartbeat_topic_are_read_and_validated():
    settings = localcfg.normalize({"machine_id": "acer", "owner": "Tejeshwar", "heartbeat_topic": "hb-acer-x1",
                                   "ntfy": {"server": "https://ntfy.example.org/", "topic": "alerts-acer",
                                            "token": "tk_1"}})
    assert settings["owner"] == "Tejeshwar" and settings["heartbeat_topic"] == "hb-acer-x1"
    assert localcfg.heartbeat_target(settings) == ("https://ntfy.example.org/hb-acer-x1", "tk_1")
    assert localcfg.ntfy_target(settings) == ("https://ntfy.example.org/alerts-acer", "tk_1")
    assert localcfg.normalize({})["owner"] is None and localcfg.heartbeat_target(localcfg.normalize({})) is None
    # the lab's legacy file: heartbeats go to the same server as its ntfy_topic_url
    lab = localcfg.normalize({"ntfy_topic_url": "https://ntfy.sh/lab-old-topic", "heartbeat_topic": "lab-hb"})
    assert lab["machine_id"] == "lab" and localcfg.heartbeat_target(lab) == ("https://ntfy.sh/lab-hb", None)
    assert localcfg.normalize(settings) == settings  # idempotent (the scheduler normalizes twice)


@pytest.mark.parametrize("raw, words", [
    ({"heartbeat_topic": "a/b"}, "bare ntfy topic"),
    ({"heartbeat_topic": "has space"}, "bare ntfy topic"),
    ({"heartbeat_topic": True}, "bare topic name"),
    ({"heartbeat_topic": "same", "ntfy": {"topic": "same"}}, "must differ"),
    ({"heartbeat_topic": "lab-old-topic", "ntfy_topic_url": "https://ntfy.sh/lab-old-topic"}, "must differ"),
    ({"owner": ["x"]}, "owner must be a name"),
    ({"machine_id": "dell"}, "machine_id must be one of"),
])
def test_bad_f5_keys_are_refused(raw, words):
    with pytest.raises(localcfg.LocalConfigError, match=words):
        localcfg.normalize(raw)


def test_both_yaml_readers_agree_on_the_f5_keys():
    import yaml
    text = "machine_id: lenovo\nowner: Tejeshwar\nheartbeat_topic: hb-len_2\nntfy: {topic: al-len}\n"
    assert localcfg.normalize(yaml.safe_load(text)) == localcfg.normalize(localcfg.parse_yaml_subset(text))
    example = (REPO / "campaign.local.yaml.example").read_text(encoding="utf-8")
    assert "# heartbeat_topic:" in example and "# owner:" in example and "acer | lenovo" in example


# --- 2. deduplication ---------------------------------------------------------------------------

def test_the_deduper_suppresses_identical_notifications_for_30_minutes():
    dedup = ntfy.Deduper()
    assert dedup.allow("[msi] c: stall", NOW, "2026-11-24 18:00 IST\nidle 3 h")
    assert not dedup.allow("[msi] c: stall", NOW + 60, "2026-11-24 18:01 IST\nidle 3 h")  # only the time differs
    assert dedup.allow("[msi] c: stall", NOW + 60, "2026-11-24 18:01 IST\nidle 4 h")      # a different body
    assert dedup.allow("[msi] c: other", NOW + 60, "x")
    assert not dedup.allow("[msi] c: stall", NOW + 29 * 60, "2026-11-24 18:29 IST\nidle 3 h")
    assert dedup.allow("[msi] c: stall", NOW + 30 * 60, "2026-11-24 18:30 IST\nidle 3 h")
    dedup.forget("[msi] c: other", "x")
    assert dedup.allow("[msi] c: other", NOW + 61, "x")  # a failed send is withdrawn
    seeded = ntfy.Deduper().seed([{"ts": NOW, "title": "t", "body": "b", "notify": True},
                                  {"ts": NOW, "title": "f", "body": "b", "notify": True, "delivery": "failed"},
                                  {"ts": NOW, "title": "j", "body": "b", "notify": False}])
    assert not seeded.allow("t", NOW + 10, "b") and seeded.allow("f", NOW + 10, "b") and seeded.allow("j", NOW + 10, "b")


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def submit(self, record):
        self.sent.append(record)
        return True


def test_the_scheduler_event_stream_never_repeats_an_identical_alert_within_30_minutes(tmp_path):
    clock = Clock(NOW)
    notifier = FakeNotifier()
    events = events_mod.CampaignEvents(tmp_path, "c", {"machine_id": "msi"}, notifier=notifier, clock=clock)
    events.emit("heat", "heat: 96 °C package", ["source x"], priority="high")
    clock.now += 600
    events.emit("heat", "heat: 96 °C package", ["source x"], priority="high")
    assert len(notifier.sent) == 1
    rows = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [row.get("suppressed") is not None for row in rows] == [False, True]
    assert rows[1]["notify"] is False and "30 min" in rows[1]["suppressed"]
    # a restarted scheduler (new event stream, same directory) does not repeat it either
    again = events_mod.CampaignEvents(tmp_path, "c", {"machine_id": "msi"}, notifier=notifier, clock=clock)
    clock.now += 600
    again.emit("heat", "heat: 96 °C package", ["source x"], priority="high")
    assert len(notifier.sent) == 1
    clock.now += 31 * 60
    again.emit("heat", "heat: 96 °C package", ["source x"], priority="high")
    assert len(notifier.sent) == 2
    # progress marks have their own titles: one message per 10 %
    for pct in (10, 20, 30):
        again.emit("progress", f"progress {pct}%", ["trainings ..."])
    assert [row["title"] for row in notifier.sent[-3:]] == ["[msi] c: progress 10%", "[msi] c: progress 20%",
                                                            "[msi] c: progress 30%"]


def test_a_resumed_campaign_states_the_gap_since_the_last_heartbeat(tmp_path):
    (tmp_path / "heartbeat.json").write_text(json.dumps({"ts": NOW - 3 * H, "state": "exited_clean"}))
    notifier = FakeNotifier()
    events = events_mod.CampaignEvents(tmp_path, "c", {"machine_id": "acer"}, notifier=notifier, clock=Clock(NOW))
    events.campaign_start(config_hash="h", commit="abc", workers=6, resumed=True)
    record = notifier.sent[-1]
    assert record["title"] == "[acer] c: campaign resumed" and record["details"]["gap_s"] == pytest.approx(3 * H)
    assert record["body"].splitlines()[1] == ("gap 3.0 h since the previous scheduler's last heartbeat at "
                                              "2026-11-24 15:00 IST (exited_clean)")


def test_the_scheduler_posts_a_last_heartbeat_with_the_final_intent_at_exit(tmp_path):
    """stop_a3_campaign.sh closes the watchdog before the scheduler stops: the scheduler's own
    exit heartbeat tells the fleet check it was stopped (not silent)."""
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW - 30, status="stopped")
    intent.update(root, intent=intent.STOPPED_BY_OWNER, by="scheduler", command="stop signal", now=NOW - 5)
    posted = []
    events = events_mod.CampaignEvents(root, "camp", {"machine_id": "msi", "heartbeat_topic": "hb-msi",
                                                      "ntfy": {"topic": "al-msi"}},
                                       notifier=FakeNotifier(), clock=Clock(NOW))
    events.heartbeat_publish = lambda url, **kw: posted.append((url, kw))
    events.scheduler_exit(clean=True, status="stopped", reason="stop requested")
    assert len(posted) == 1 and posted[0][0] == "https://ntfy.sh/hb-msi" and posted[0][1]["priority"] == "min"
    payload = json.loads(posted[0][1]["body"])
    assert payload["state"] == "STOPPED_BY_OWNER" and payload["source"] == "scheduler"
    assert payload["workers_active"] == 0
    # without heartbeat_topic nothing is posted
    quiet = events_mod.CampaignEvents(root, "camp", {"machine_id": "msi"}, notifier=FakeNotifier(), clock=Clock(NOW))
    quiet.heartbeat_publish = lambda url, **kw: posted.append((url, kw))
    quiet.scheduler_exit(clean=True, status="stopped")
    assert len(posted) == 1


def test_the_watchdog_keeps_its_sends_across_restarts(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW - 60)
    clock = Clock(NOW)
    sent = []
    make = lambda: Watchdog(root, {"machine_id": "lab"}, state_path=tmp_path / "state.json", clock=clock,
                            sender=lambda *a: sent.append(a) if "GONE" in a[0] else None,
                            heat_reader=lambda: {"available": False}, disk_reader=lambda p: 100.0,
                            out=lambda line: None)
    dog = make()
    assert dog.notify("x", "scheduler process GONE", ["manifest status running"]) and len(sent) == 1
    assert dog.notify("x", "scheduler process GONE", ["manifest status running"]) and len(sent) == 1
    dog.tick(NOW)  # persists the sends
    clock.now += 300
    dog = make()
    dog.notify("x", "scheduler process GONE", ["manifest status running"])
    assert len(sent) == 1
    clock.now += 30 * 60
    dog.notify("x", "scheduler process GONE", ["manifest status running"])
    assert len(sent) == 2


def test_ctl_does_not_repeat_an_identical_event_within_30_minutes(tmp_path):
    root = tmp_path / "campaigns" / "c1"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({"campaign_id": "c1", "status": "running"}))
    campaign = ctl.Campaign.at(root)
    sent, lines = [], []
    clock = Clock(NOW)
    report = ctl.Reporter({"machine_id": "msi", "ntfy": {"server": "http://127.0.0.1:9", "topic": "t"}},
                          out=lines.append, publish=lambda url, **kw: sent.append(kw), clock=clock)
    report.event(campaign, "stop-oa: STOPPED_OA, SAFE FOR OA", ["no EvoDevo processes running"])
    clock.now += 60
    row = report.event(campaign, "stop-oa: STOPPED_OA, SAFE FOR OA", ["no EvoDevo processes running"])
    assert len(sent) == 1 and row["notify"] is False and lines[-1].startswith("(notification not repeated")
    clock.now += 30 * 60
    report.event(campaign, "stop-oa: STOPPED_OA, SAFE FOR OA", ["no EvoDevo processes running"])
    assert len(sent) == 2


# --- frozen time ---------------------------------------------------------------------------------

def _history(path, rows):
    with open(path / intent.CONTROL_HISTORY_FILE, "w") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def test_frozen_time_by_reason_in_the_last_24_hours(tmp_path):
    t0 = NOW - 30 * H
    _history(tmp_path, [
        {"ts": t0, "mode": "running", "frozen": False, "cap": None, "reasons": []},
        {"ts": NOW - 26 * H, "mode": "frozen", "frozen": True, "cap": None, "reasons": ["heat"]},   # 2 h in window
        {"ts": NOW - 22 * H, "mode": "running", "frozen": False, "cap": 2, "reasons": ["schedule"]},
        {"ts": NOW - 10 * H, "mode": "frozen", "frozen": True, "cap": None, "reasons": ["owner", "battery"]},
        {"ts": NOW - 9.5 * H, "mode": "running", "frozen": False, "cap": None, "reasons": []},
        {"ts": NOW - 2 * H, "mode": "frozen", "frozen": True, "cap": None, "reasons": ["rest"]},
    ])
    info = heartbeat.frozen_time(tmp_path, NOW)
    assert info["frozen_by"] == pytest.approx({"heat": 2 * H, "owner": 0.5 * H, "battery": 0.5 * H, "rest": 2 * H})
    assert info["frozen_s"] == pytest.approx(4.5 * H)
    assert info["capped_by"] == pytest.approx({"schedule": 12 * H})
    assert info["frozen_now"] and info["frozen_since"] == NOW - 2 * H and info["frozen_reasons"] == ["rest"]
    # the scheduler died 1 h ago: its last row holds only until its last heartbeat
    dead = heartbeat.frozen_time(tmp_path, NOW, end=NOW - 1 * H)
    assert dead["frozen_by"]["rest"] == pytest.approx(1 * H) and not dead["frozen_now"]
    lines = heartbeat.frozen_lines(info)
    assert lines == ["frozen (all workers) in the last 24 h: 4.5h - heat 2.0h, rest 2.0h, owner 0.5h, battery 0.5h",
                     "worker cap in the last 24 h: schedule 12.0h"]


def test_run_control_writes_a_history_row_per_change(tmp_path):
    from tests.campaign.test_f3_control import FakePool, Signals
    clock = Clock(NOW)
    pool, signals = FakePool({11: True, 12: True}), Signals()
    control = RunControl(tmp_path, workers=2, suspend=signals.suspend, resume=signals.resume, clock=clock)
    control.attach_pool(pool)
    intent.update(tmp_path, intent=intent.RUNNING, by="t", command="start")
    control.apply_once()
    control.apply_once()  # nothing changed: no new row
    clock.now += 600
    intent.update(tmp_path, intent=intent.FROZEN, by="t", command="freeze")
    control.apply_once()
    clock.now += 1200
    intent.update(tmp_path, intent=intent.RUNNING, by="t", command="resume", worker_cap=1)
    control.apply_once()
    clock.now += 60
    control.close()
    rows = heartbeat.history_rows(tmp_path)
    assert [(r["mode"], r["frozen"], r["cap"], r["reasons"]) for r in rows] == [
        ("running", False, None, []), ("frozen", True, None, ["owner"]), ("running", False, 1, ["owner"]),
        ("closed", False, None, [])]
    info = heartbeat.frozen_time(tmp_path, clock.now)
    assert info["frozen_by"] == {"owner": 1200.0} and info["capped_by"] == {"owner": 60.0}


# --- 3. heartbeat payloads --------------------------------------------------------------------------

FIELDS = {"machine_id", "owner", "campaign_id", "intent", "workers_active", "units_done", "units_total",
          "trainings_24h", "temperature_c", "last_event", "ts"}


def test_the_heartbeat_payload_has_every_field_and_no_fitness(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW - 60)
    intent.update(root, intent=intent.RUNNING, by="scheduler", command="scheduler start", now=NOW - 5 * H)
    (root / "events.jsonl").write_text(json.dumps({"ts": NOW - 120, "kind": "run_complete", "priority": "low",
                                                   "title": "[msi] camp: run nca/Walker-v0/seed_0 complete"}) + "\n"
                                       + json.dumps({"ts": NOW - 100, "event_id": "x", "delivery": "delivered"}) + "\n")
    (root / intent.CONTROL_STATE_FILE).write_text(json.dumps({"busy_pids": [1, 2, 3], "suspended_pids": [3],
                                                              "workers": 3}))
    config = {"machine_id": "msi", "owner": "Tejeshwar", "summary_include_fitness": True}
    payload = heartbeat.build(root, config, now=NOW, heat={"available": True, "hot": False, "temperature_c": 81.5},
                              scheduler_alive=True)
    assert FIELDS <= set(payload) and payload["format"] == heartbeat.FORMAT
    assert payload["machine_id"] == "msi" and payload["owner"] == "Tejeshwar" and payload["campaign_id"] == "camp"
    assert payload["intent"] == payload["state"] == "RUNNING" and payload["intent_since"] == NOW - 5 * H
    assert payload["workers_active"] == 2 and payload["workers"] == 3
    assert (payload["units_done"], payload["units_total"]) == (0, 1)
    assert payload["trainings_24h"] == 3 and payload["temperature_c"] == 81.5
    assert payload["last_event"] == {"ts": NOW - 120, "title": "[msi] camp: run nca/Walker-v0/seed_0 complete",
                                     "priority": "low"}
    assert payload["ts"] == NOW and payload["time"] == "2026-11-24 18:00 IST"
    title, body = heartbeat.message(payload)
    assert title == "[msi] heartbeat camp: RUNNING" and json.loads(body) == json.loads(json.dumps(payload))
    assert "fitness" not in body and len(body.encode("utf-8")) < 4096  # ntfy.sh keeps bodies up to 4 KB inline


def test_heartbeat_states_frozen_stopped_complete_and_legacy(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW - 60)
    intent.update(root, intent=intent.RUNNING, by="scheduler", command="scheduler start", now=NOW - 5 * H)
    _history(root, [{"ts": NOW - 9 * H, "mode": "frozen", "frozen": True, "cap": None, "reasons": ["heat"]}])
    heat = {"available": False, "reason": "none"}
    beat = heartbeat.build(root, {"machine_id": "lenovo"}, now=NOW, heat=heat, scheduler_alive=True)
    assert beat["state"] == "FROZEN" and beat["state_since"] == NOW - 9 * H and beat["frozen_reasons"] == ["heat"]
    assert beat["intent"] == "RUNNING" and beat["temperature_c"] is None and beat["temperature"] == "none"
    intent.update(root, intent=intent.STOPPED_OA, by="ctl", command="stop-oa", now=NOW - 7 * H)
    beat = heartbeat.build(root, {"machine_id": "lenovo"}, now=NOW, heat=heat, scheduler_alive=False)
    assert (beat["state"], beat["state_since"], beat["workers_active"]) == ("STOPPED_OA", NOW - 7 * H, 0)
    intent.update(root, intent=intent.FROZEN, by="ctl", command="freeze", now=NOW - 1 * H)
    beat = heartbeat.build(root, {"machine_id": "lenovo"}, now=NOW, heat=heat, scheduler_alive=True)
    assert beat["state"] == "FROZEN" and beat["frozen_reasons"] == ["owner"] and beat["state_since"] == NOW - 1 * H
    manifest = json.loads((root / "manifest.json").read_text())
    (root / "manifest.json").write_text(json.dumps({**manifest, "status": "complete"}))
    assert heartbeat.build(root, {"machine_id": "lenovo"}, now=NOW, heat=heat)["state"] == "COMPLETE"
    legacy = _fake_campaign(tmp_path / "a2", heartbeat=None)
    beat = heartbeat.build(legacy, {"machine_id": "lab"}, now=NOW, heat=heat, legacy=True)
    assert beat["intent"] == beat["state"] == "RUNNING" and beat["legacy"] and beat["workers_active"] == 2


def test_heartbeat_and_screen_modules_are_standard_library_only():
    code = textwrap.dedent(f"""
        import sys
        for name in {HEAVY!r}:
            sys.modules[name] = None
        import evodevo.campaign.heartbeat, evodevo.campaign.screen_events, evodevo.campaign.watchdog
        import evodevo.campaign.ctl
        print("STDLIB ONLY")
    """)
    result = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=120,
                            env={**os.environ, "PYTHONPATH": str(REPO)})
    assert result.returncode == 0 and "STDLIB ONLY" in result.stdout, result.stdout + result.stderr


# --- 3 and 4. the watchdog's heartbeats and summary -----------------------------------------------------

def _beating_dog(tmp_path, clock, *, legacy=False, root=None, heat=None, fail=None):
    beats, sent = [], []

    def sender(config, payload):
        if fail and fail():
            raise ntfy.NtfyError("ntfy unreachable")
        beats.append(payload)

    dog = Watchdog(root or tmp_path / "camp", {"machine_id": "msi", "owner": "T", "heartbeat_topic": "hb-msi",
                                               "ntfy": {"topic": "al-msi"}},
                   legacy=legacy, state_path=tmp_path / "state.json", clock=clock,
                   sender=lambda *a: sent.append(a),
                   heat_reader=heat or (lambda: {"available": True, "hot": False, "temperature_c": 70.0}),
                   disk_reader=lambda p: 100.0, out=lambda line: None)
    dog.heartbeat_sender = sender
    return dog, beats, sent


def test_the_watchdog_posts_a_heartbeat_every_30_minutes_and_retries_after_5(tmp_path):
    _fake_campaign(tmp_path / "camp", heartbeat=NOW - 30)
    clock = Clock(NOW - 3 * 60)
    failing = {"on": False}
    dog, beats, _sent = _beating_dog(tmp_path, clock, fail=lambda: failing["on"])
    for minute in range(0, 61):
        clock.now = NOW - 3 * 60 + minute * 60
        dog.tick(clock.now)
    assert [round((b["ts"] - beats[0]["ts"]) / 60) for b in beats] == [0, 30, 60]
    assert beats[0]["source"] == "watchdog" and beats[0]["machine_id"] == "msi" and beats[0]["owner"] == "T"
    failing["on"] = True
    for minute in range(61, 95):
        clock.now = NOW - 3 * 60 + minute * 60
        dog.tick(clock.now)
    assert len(beats) == 3 and dog.state["last_heartbeat_error"]["error"].startswith("NtfyError")
    failing["on"] = False
    clock.now += 60
    dog.tick(clock.now)  # the next attempt after 5 min succeeds
    assert len(beats) == 4


def test_the_watchdog_beats_at_once_after_a_sleep_and_last_when_complete(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW - 30)
    clock = Clock(NOW)
    dog, beats, _sent = _beating_dog(tmp_path, clock)
    dog.detect_gaps = True
    for minute in range(11):
        clock.now = NOW + minute * 60
        dog.tick(clock.now)
    assert len(beats) == 1
    clock.now = NOW + 2 * H  # the lid was closed for almost 2 h: a heartbeat at once on wake-up
    dog.tick(clock.now)
    assert len(beats) == 2
    manifest = json.loads((root / "manifest.json").read_text())
    (root / "manifest.json").write_text(json.dumps({**manifest, "status": "complete"}))
    clock.now += 60
    assert dog.run(interval_s=60, sleep=lambda s: None) == 0
    assert beats[-1]["state"] == "COMPLETE" and dog.state["final_heartbeat_sent"]


def test_the_legacy_watchdog_posts_heartbeats_and_stays_read_only(tmp_path):
    root = _fake_campaign(tmp_path / "a2")
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*")}
    clock = Clock(NOW)
    dog, beats, _sent = _beating_dog(tmp_path, clock, legacy=True, root=root)
    dog.tick(NOW)
    clock.now += 31 * 60
    dog.tick(clock.now)
    dog.maybe_summary(clock.now)
    assert len(beats) == 2 and beats[0]["source"] == "watchdog-legacy" and beats[0]["legacy"]
    assert beats[0]["intent"] == "RUNNING" and beats[0]["trainings_24h"] == 3
    assert {p: p.stat().st_mtime_ns for p in root.rglob("*")} == before
    assert sorted(p.name for p in root.iterdir()) == sorted(p.name for p in before if p.parent == root)


def test_the_daily_summary_adds_intent_frozen_time_and_temperature_range(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW - 30)
    intent.update(root, intent=intent.RUNNING, by="scheduler", command="scheduler start", now=NOW - 20 * H)
    _history(root, [{"ts": NOW - 20 * H, "mode": "running", "frozen": False, "cap": None, "reasons": []},
                    {"ts": NOW - 3 * H, "mode": "frozen", "frozen": True, "cap": None, "reasons": ["heat"]},
                    {"ts": NOW - 2 * H, "mode": "running", "frozen": False, "cap": 2, "reasons": ["schedule"]}])
    readings = iter([60.0, 90.0, 75.0, 66.0])
    clock = Clock(NOW - 40 * 60)
    dog, _beats, sent = _beating_dog(tmp_path, clock, heat=lambda: {"available": True, "hot": False,
                                                                    "temperature_c": next(readings, 70.0)})
    dog.state["initialized_at"] = NOW - 2 * 86400
    dog.state["last_summary_date"] = "2026-11-23"
    for step in range(4):
        clock.now = NOW - 40 * 60 + step * 600
        dog.tick(clock.now)
    clock.now = NOW
    dog.tick(NOW)
    summary = next(body for title, body, _p, _t in sent if "daily summary" in title)
    assert "intent RUNNING (since 2026-11-23 22:00 IST)" in summary
    assert "temperature (24 h): min 60 °C, average 72 °C, max 90 °C (5 samples)" in summary
    assert "frozen (all workers) in the last 24 h: 1.0h - heat 1.0h" in summary
    assert "worker cap in the last 24 h: schedule 2.0h" in summary
    assert "temperature: 70 °C package" in summary


def test_heartbeat_now_from_the_command_line(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW - 30)
    with NtfySink() as sink:
        config = tmp_path / "local.yaml"
        config.write_text(sink.config_text(machine="acer", topic="al-acer", extra="heartbeat_topic: hb-acer\n"))
        result = subprocess.run([sys.executable, "-m", "evodevo.campaign.watchdog", "--campaign-dir", str(root),
                                 "--local-config", str(config), "--heartbeat-now",
                                 "--state-file", str(tmp_path / "w.json")],
                                cwd=REPO, capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stderr
        assert [r["path"] for r in sink.requests] == ["/hb-acer"]
        payload = json.loads(sink.requests[0]["body"])
        assert payload["machine_id"] == "acer" and sink.requests[0]["headers"]["Priority"] == "1"


# --- ctl: resume gaps and heartbeats after a change ---------------------------------------------------------

@pytest.fixture
def beat_config(tmp_path, monkeypatch):
    path = tmp_path / "local.yaml"
    path.write_text("machine_id: lenovo\nowner: T\nheartbeat_topic: hb-len\nntfy:\n  server: http://127.0.0.1:9\n"
                    "  topic: al-len\ntimezone: Asia/Kolkata\n")
    monkeypatch.setenv("EVODEVO_NOTIFY_CONFIG", str(path))
    return path


def _ctl(tmp_path, *argv, **options):
    lines, sent = [], []
    options.setdefault("publish", lambda url, **kw: sent.append({"url": url, **kw}))
    options.setdefault("sleep", lambda s: None)
    options.setdefault("relaunch_wait_s", 1.0)
    code = ctl.main([argv[0], "--output-root", str(tmp_path / "campaigns"), *argv[1:]], out=lines.append, **options)
    return code, lines, sent


def _a3_campaign(tmp_path, name="c1", status="running"):
    root = tmp_path / "campaigns" / name
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({"campaign_id": name, "status": status,
                                                    "worker_slots": {"n_workers": 4},
                                                    "plan": {"amendment3": {"cache_enabled": True}}}))
    (root / "launch_context.json").write_text(json.dumps({"campaign_id": name, "relaunch_argv": ["x"]}))
    return root


def test_ctl_resume_states_the_gap_and_every_change_posts_a_heartbeat(tmp_path, beat_config, monkeypatch):
    root = _a3_campaign(tmp_path, status="stopped")
    intent.update(root, intent=intent.STOPPED_BY_OWNER, by="ctl", command="stop", now=1_000.0)
    monkeypatch.setattr(ctl, "relaunch", lambda campaign, **kw: True)
    code, lines, sent = _ctl(tmp_path, "resume", clock=lambda: 1_000.0 + 3 * H + 120)
    assert code == 0
    alert = next(s for s in sent if s["url"].endswith("/al-len"))
    assert alert["title"] == "[lenovo] c1: resume: RUNNING (after 3 h 2 min)"
    assert "gap: stopped by the owner for 3 h 2 min" in alert["body"]
    beat = next(s for s in sent if s["url"].endswith("/hb-len"))
    payload = json.loads(beat["body"])
    assert payload["source"] == "ctl" and payload["intent"] == "RUNNING" and beat["priority"] == "min"
    # an unchanged repeat sends the (no change) notice but no heartbeat
    code, lines, sent = _ctl(tmp_path, "light", "--workers", "2")
    assert any(s["url"].endswith("/hb-len") for s in sent)
    code, lines, sent = _ctl(tmp_path, "light", "--workers", "2")
    assert not any(s["url"].endswith("/hb-len") for s in sent) and sent[-1]["title"].endswith("(no change)")


def test_stop_oa_posts_a_stopped_oa_heartbeat_as_the_last_word(tmp_path, beat_config):
    _a3_campaign(tmp_path)
    code, lines, sent = _ctl(tmp_path, "stop-oa", table=lambda: [])
    assert code == 0 and lines[-1] == "SAFE FOR OA: no EvoDevo processes running"
    beats = [json.loads(s["body"]) for s in sent if s["url"].endswith("/hb-len")]
    assert beats and beats[-1]["state"] == "STOPPED_OA" and beats[-1]["workers_active"] == 0
    assert sent[-1]["url"].endswith("/hb-len")  # posted after the SAFE FOR OA notice


def test_autoresume_states_the_gap(tmp_path, beat_config, monkeypatch):
    root = _a3_campaign(tmp_path)
    (root / "heartbeat.json").write_text(json.dumps({"ts": 1_000.0, "state": "running"}))
    intent.update(root, intent=intent.CRASHED, by="watchdog", command="scheduler gone", now=1_000.0 + 200)
    monkeypatch.setattr(ctl, "relaunch", lambda campaign, **kw: True)
    code, lines, sent = _ctl(tmp_path, "autoresume", clock=lambda: 1_000.0 + 2 * H)
    alert = next(s for s in sent if s["url"].endswith("/al-len"))
    assert alert["title"] == "[lenovo] c1: auto-resume: relaunched (after 1 h 56 min)"
    assert "gap: crashed for 1 h 56 min" in alert["body"]


# --- 2. the E3 screen -----------------------------------------------------------------------------------

DECISION = {"task": "Pusher-v0", "ppo_timesteps": 1_200_000, "ppo_seeds": 2, "D6": {"branch": "knee"},
            "D16": {"ppo_seeds": 2}, "FLOOR": False, "CEILING": False, "best_proxy_at_chosen_budget": 4.2817,
            "best_random_at_chosen_budget": 1.9375, "minimum_valid_episode_return": -0.6123,
            "measurements_complete": True, "passed": True}


def test_screen_decision_text_has_task_verdict_budget_and_k_but_no_fitness():
    text, lines = decision_text("Pusher-v0", DECISION)
    assert text == "screen decision Pusher-v0: PASS, budget 1,200,000 PPO steps, K 2"
    failed, _ = decision_text("Carrier-v0", {**DECISION, "passed": False, "CEILING": True})
    assert failed.startswith("screen decision Carrier-v0: FAIL (CEILING), budget 1,200,000")
    incomplete, _ = decision_text("X", {**DECISION, "measurements_complete": False, "passed": False})
    assert "FAIL (incomplete measurements)" in incomplete
    words = " ".join([text, *lines])
    for value in ("4.28", "1.93", "0.61", "4.2817"):
        assert value not in words


def _screen_config(tmp_path, sink):
    path = tmp_path / "local.yaml"
    path.write_text(sink.config_text(machine="lenovo", topic="al-len", extra="heartbeat_topic: hb-len\n"))
    return path


def test_the_screen_command_notifies_start_decisions_and_heartbeats(tmp_path, monkeypatch):
    from evodevo.extension import a3_measure, amend3
    record = {"selected": {"Carrier-v0": "BeamToppler-v0"},
              "tasks": {"Carrier-v0": {**DECISION, "task": "Carrier-v0", "passed": False, "FLOOR": True},
                        "BeamToppler-v0": {**DECISION, "task": "BeamToppler-v0", "ppo_seeds": 1}}}
    calls = []

    def fake_screen(tasks, fallbacks, workers, out, decisions):
        calls.append((tasks, fallbacks, workers))
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / "curves.jsonl").write_text('{"key": 1}\n{"key": 2}\n')
        return record

    monkeypatch.setattr(a3_measure, "screen", fake_screen)
    with NtfySink() as sink:
        config = _screen_config(tmp_path, sink)
        code = amend3.main(["screen", "--tasks", "Carrier-v0", "--fallbacks", "Carrier-v0:BeamToppler-v0",
                            "--workers", "6", "--out", str(tmp_path / "scr"), "--decisions", str(tmp_path / "d.json"),
                            "--local-config", str(config)])
    assert code == 0 and calls == [(["Carrier-v0"], {"Carrier-v0": "BeamToppler-v0"}, 6)]
    alerts = [r for r in sink.requests if r["path"] == "/al-len"]
    titles = [r["headers"]["Title"] for r in alerts]
    assert titles == ["[lenovo] screen-scr: screen started: Carrier-v0 (fallback BeamToppler-v0)",
                      "[lenovo] screen-scr: screen decision Carrier-v0: FAIL (FLOOR), budget 1,200,000 PPO steps, K 2",
                      "[lenovo] screen-scr: screen decision BeamToppler-v0: PASS, budget 1,200,000 PPO steps, K 1"]
    assert "not selected; its fallback BeamToppler-v0 was screened" in alerts[1]["body"]
    assert "selected for the Carrier-v0 slot" in alerts[2]["body"]
    assert not any(value in r["body"] for r in alerts for value in ("4.28", "1.93", "0.61"))
    beats = [json.loads(r["body"]) for r in sink.requests if r["path"] == "/hb-len"]
    assert [b["state"] for b in beats] == ["RUNNING", "COMPLETE"] and beats[-1]["trainings_done"] == 2
    assert beats[0]["campaign_id"] == "screen-scr" and beats[-1]["units_done"] == 2
    journal = [json.loads(line) for line in (tmp_path / "scr" / "events.jsonl").read_text().splitlines()]
    assert [row["kind"] for row in journal] == ["screen_start", "screen_decision", "screen_decision"]


def test_a_failed_screen_sends_a_high_alert_and_still_fails(tmp_path, monkeypatch):
    from evodevo.extension import a3_measure, amend3

    def broken(*args):
        raise ValueError("Pusher-v0: incomplete/failed screening measurements; no fallback gate inferred")

    monkeypatch.setattr(a3_measure, "screen", broken)
    with NtfySink() as sink:
        config = _screen_config(tmp_path, sink)
        with pytest.raises(SystemExit) as raised:
            amend3.main(["screen", "--tasks", "Pusher-v0", "--workers", "2", "--out", str(tmp_path / "scr"),
                         "--local-config", str(config)])
    assert raised.value.code == 2
    alerts = [r for r in sink.requests if r["path"] == "/al-len"]
    assert alerts[-1]["headers"]["Title"] == "[lenovo] screen-scr: screen FAILED: ValueError"
    assert alerts[-1]["headers"]["Priority"] == "4"
    beats = [json.loads(r["body"]) for r in sink.requests if r["path"] == "/hb-len"]
    assert beats[-1]["state"] == "CRASHED"


def test_a_screen_without_a_local_config_runs_silently(tmp_path, monkeypatch):
    monkeypatch.delenv("EVODEVO_NOTIFY_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    events = ScreenEvents.from_path(None, tasks=["Pusher-v0"], fallbacks={}, workers=2, out_dir=tmp_path / "o")
    with events:
        events.decisions({"selected": {"Pusher-v0": "Pusher-v0"}, "tasks": {"Pusher-v0": DECISION}})
    rows = [json.loads(line) for line in (tmp_path / "o" / "events.jsonl").read_text().splitlines()]
    assert all(row["delivery"] == "journal_only" for row in rows)
    with pytest.raises(localcfg.LocalConfigError, match="does not exist"):
        ScreenEvents.from_path(tmp_path / "missing.yaml", tasks=[], fallbacks={}, workers=1, out_dir=tmp_path)
