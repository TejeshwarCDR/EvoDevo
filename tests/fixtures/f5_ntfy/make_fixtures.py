"""Writes the F5 fleet-check fixtures: ntfy poll responses (one JSON object per line), in the shape ntfy.sh returns.

Run: .venv/bin/python tests/fixtures/f5_ntfy/make_fixtures.py tests/fixtures/f5_ntfy
"""
import json, sys
from pathlib import Path
NOW = 1796473800.0   # 2026-12-05 12:30 UTC = 18:00 IST
H = 3600.0
out = Path(sys.argv[1])

def beat(machine, *, ts, state="RUNNING", intent="RUNNING", since=None, t24=40, temp=71.0, started=NOW - 5 * 86400,
         campaign=None, pct=42.5, frozen=(), workers=(6, 8)):
    return {"format": "evodevo-heartbeat-v1", "machine_id": machine, "owner": "Tejeshwar",
            "campaign_id": campaign or f"a3-{machine}", "intent": intent, "intent_since": since or NOW - 3 * 86400,
            "state": state, "state_since": since or NOW - 3 * 86400, "status": "running",
            "workers_active": workers[0], "workers": workers[1], "units_done": 2, "units_skipped": 0, "units_total": 6,
            "progress_pct": pct, "trainings_done": 812, "trainings_planned": 1910, "trainings_24h": t24,
            "temperature_c": temp, "temperature": f"{temp:.0f} °C package" if temp is not None else "not available",
            "frozen_reasons": list(frozen), "last_event": {"ts": ts - 600, "title": f"[{machine}] a3-{machine}: run x complete",
                                                           "priority": "low"},
            "campaign_started_at": started, "ts": ts, "time": "", "source": "watchdog", "legacy": False}

def message(topic, payload, *, mid):
    received = payload["ts"] + 1.0
    return {"id": mid, "time": int(received), "expires": int(received + 12 * H), "event": "message",
            "topic": topic, "title": f"[{payload['machine_id']}] heartbeat {payload['campaign_id']}: {payload['state']}",
            "message": json.dumps(payload, sort_keys=True, separators=(",", ":")), "priority": 1, "tags": ["heartbeat"]}

def write(name, rows):
    (out / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

# healthy: fresh heartbeats from every machine
write("healthy_lab.latest.json", [message("hb-lab", beat("lab", ts=NOW - 12 * 60, temp=64.0, workers=(18, 18)), mid="aaLab1")])
write("healthy_msi.latest.json", [message("hb-msi", beat("msi", ts=NOW - 25 * 60, temp=82.0), mid="aaMsi1")])
write("healthy_acer.latest.json", [message("hb-acer", beat("acer", ts=NOW - 5 * 60, temp=77.0, pct=10.0), mid="aaAcer1")])
write("healthy_lenovo.latest.json", [message("hb-lenovo", beat("lenovo", ts=NOW - 28 * 60, temp=None,
                                                                campaign="screen-carrier"), mid="aaLen1")])
# silent: msi's newest heartbeat is 3.5 h old and said RUNNING; since=latest still returns it
write("silent_msi.latest.json", [message("hb-msi", beat("msi", ts=NOW - 3.5 * H), mid="bbMsi1")])
# stopped: acer was stopped for an OA 7 h ago; its last word was that heartbeat (the watchdog is gone)
write("stopped_acer.latest.json", [message("hb-acer", beat("acer", ts=NOW - 7 * H, state="STOPPED_OA", intent="STOPPED_OA",
                                                             since=NOW - 7 * H, t24=0, workers=(0, 8)), mid="ccAcer1")])
# frozen: lenovo frozen by heat for 9 h, zero trainings in 24 h, heartbeats still fresh
write("frozen_lenovo.latest.json", [message("hb-lenovo", beat("lenovo", ts=NOW - 10 * 60, state="FROZEN", intent="RUNNING",
                                                                since=NOW - 9 * H, t24=0, frozen=("heat",), workers=(0, 8)),
                                            mid="ddLen1")])
# the latest message on lab's topic is not a heartbeat (someone posted a test); since=3h has one
write("mixed_lab.latest.json", [{"id": "eeLab9", "time": int(NOW - 300), "expires": int(NOW + 11 * H), "event": "message",
                                 "topic": "hb-lab", "title": "test", "message": "hello", "priority": 3}])
write("mixed_lab.3h.json", [
    {"id": "eeLab0", "time": int(NOW - 2.9 * H), "event": "open", "topic": "hb-lab"},
    message("hb-lab", beat("lab", ts=NOW - 2.5 * H, workers=(18, 18)), mid="eeLab1"),
    message("hb-lab", beat("lab", ts=NOW - 40 * 60, workers=(18, 18)), mid="eeLab2"),
    {"id": "eeLab9", "time": int(NOW - 300), "expires": int(NOW + 11 * H), "event": "message", "topic": "hb-lab",
     "title": "test", "message": "hello", "priority": 3}])
# empty topic (nothing within ntfy's cache)
write("empty.json", [])
print("written", sorted(p.name for p in out.iterdir()))
