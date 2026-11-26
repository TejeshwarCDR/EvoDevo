"""F5: the cloud fleet check against recorded fake ntfy responses.

The fixtures in tests/fixtures/f5_ntfy are poll responses in ntfy.sh's shape
(one JSON object per line). A local fake ntfy server serves them for
``GET /<topic>/json?poll=1&since=...`` and records every POST to the fleet
topic. No real network is used.
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import os
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "fleet" / "fleet_check.py"
WORKFLOW = ROOT / ".github" / "workflows" / "fleet-check.yml"
FIXTURES = ROOT / "tests" / "fixtures" / "f5_ntfy"
NOW = 1796473800.0  # 2026-12-05 12:30 UTC = 18:00 IST (the fixtures' clock)
H = 3600.0


def _load():
    spec = importlib.util.spec_from_file_location("fleet_check_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fleet = _load()


class FakeNtfy:
    """GET /<topic>/json?poll=1&since=X -> routes[(topic, X)] (a fixture name, or an int HTTP status);
    POST /<topic> is recorded (and answered with ``post_status``)."""

    def __init__(self, routes, post_status=200):
        self.routes = dict(routes)
        self.post_status = post_status
        self.gets, self.posts = [], []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                parts = urllib.parse.urlsplit(self.path)
                topic = parts.path.strip("/").split("/")[0]
                query = dict(urllib.parse.parse_qsl(parts.query))
                server.gets.append((topic, query.get("since"), query.get("poll")))
                route = server.routes.get((topic, query.get("since")), "empty.json")
                if isinstance(route, int):
                    self.send_response(route)
                    self.end_headers()
                    return
                data = (FIXTURES / route).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)).decode("utf-8")
                server.posts.append({"topic": self.path.strip("/"), "title": _decode(self.headers.get("Title")),
                                     "priority": self.headers.get("Priority"), "body": body})
                self.send_response(server.post_status)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    def titles(self, priority=None):
        return [p["title"] for p in self.posts if priority is None or p["priority"] == priority]


def _decode(value):
    if value and value.startswith("=?UTF-8?B?"):
        import base64
        return base64.b64decode(value[10:-2]).decode("utf-8")
    return value


ALL_SECRETS = {"HB_TOPIC_LAB": "hb-lab", "HB_TOPIC_MSI": "hb-msi", "HB_TOPIC_ACER": "hb-acer",
               "HB_TOPIC_LENOVO": "hb-lenovo", "FLEET_TOPIC": "fleet-x"}
HEALTHY = {("hb-lab", "latest"): "healthy_lab.latest.json", ("hb-msi", "latest"): "healthy_msi.latest.json",
           ("hb-acer", "latest"): "healthy_acer.latest.json", ("hb-lenovo", "latest"): "healthy_lenovo.latest.json"}


def _run(sink, mode="summary", env=None, now=NOW, state=None, out=None):
    env = dict(ALL_SECRETS if env is None else env)
    env["NTFY_SERVER"] = sink.url
    lines = [] if out is None else out
    code = fleet.run(mode, env, now=now, state_path=state, out=lines.append)
    return code, lines


# --- the four recorded scenarios -------------------------------------------------------------------

def test_healthy_fleet_summary_has_one_line_per_machine_and_no_alert(tmp_path):
    with FakeNtfy(HEALTHY) as sink:
        code, _ = _run(sink, state=str(tmp_path / "s.json"))
    assert code == 0
    assert len(sink.posts) == 1 and sink.posts[0]["topic"] == "fleet-x"
    post = sink.posts[0]
    assert post["title"] == "EvoDevo fleet 2026-12-05 (18:00 IST summary)" and post["priority"] == "3"
    lines = post["body"].splitlines()
    assert [line.split(":")[0] for line in lines[:4]] == ["lab", "msi", "acer", "lenovo"]
    assert lines[0].startswith("lab: RUNNING (intent RUNNING) a3-lab | 42.5% (units 2/6) | heartbeat 12 min ago")
    assert "64 °C" in lines[0] and "workers 18/18" in lines[0] and "trainings 24 h 40" in lines[0]
    assert "heartbeat 25 min ago" in lines[1] and "82 °C" in lines[1]
    assert "screen-carrier" in lines[3] and "not available" in lines[3]  # lenovo has no temperature reading
    assert "no alerts" in lines and lines[-1] == "as of 2026-12-05 18:00 IST"
    assert sorted((topic, since) for topic, since, _ in sink.gets) == sorted(
        (topic, since) for topic in ("hb-acer", "hb-lab", "hb-lenovo", "hb-msi") for since in ("latest", "3h"))
    assert {get[1] for get in sink.gets} == {"latest", "3h"} and {get[2] for get in sink.gets} == {"1"}


def test_healthy_fleet_check_mode_posts_nothing(tmp_path):
    with FakeNtfy(HEALTHY) as sink:
        code, lines = _run(sink, mode="check", state=str(tmp_path / "s.json"))
    assert code == 0 and sink.posts == []
    assert lines[-1] == "nothing to post: no alerts"


def test_silent_machine_raises_one_high_alert(tmp_path):
    routes = {**HEALTHY, ("hb-msi", "latest"): "silent_msi.latest.json"}
    with FakeNtfy(routes) as sink:
        code, _ = _run(sink, mode="check", state=str(tmp_path / "s.json"))
    assert code == 0
    assert sink.titles("4") == ["[fleet] msi: no heartbeat for 3.5 h while the intent was RUNNING"]
    body = sink.posts[0]["body"]
    assert "last 2026-12-05 14:30 IST, state RUNNING" in body and body.splitlines()[1].startswith("msi: RUNNING")


def test_stopped_machine_raises_a_stop_alert_but_no_silence_or_zero_alert(tmp_path):
    routes = {**HEALTHY, ("hb-acer", "latest"): "stopped_acer.latest.json"}
    with FakeNtfy(routes) as sink:
        code, _ = _run(sink, mode="summary", state=str(tmp_path / "s.json"))
    assert code == 0
    assert sink.titles("4") == ["[fleet] acer: STOPPED_OA for 7.0 h"]
    summary = sink.posts[0]["body"]
    assert "acer: STOPPED_OA (intent STOPPED_OA)" in summary and "heartbeat 7.0 h ago" in summary
    assert "ALERT acer:stopped: STOPPED_OA for 7.0 h" in summary


def test_frozen_machine_with_no_trainings_raises_two_alerts(tmp_path):
    routes = {**HEALTHY, ("hb-lenovo", "latest"): "frozen_lenovo.latest.json"}
    with FakeNtfy(routes) as sink:
        _run(sink, mode="check", state=str(tmp_path / "s.json"))
    assert sorted(sink.titles("4")) == ["[fleet] lenovo: FROZEN for 9.0 h",
                                        "[fleet] lenovo: zero trainings in the 24 h before 2026-12-05 17:50 IST"]
    frozen = next(p for p in sink.posts if "FROZEN" in p["title"])
    assert "(heat; since 2026-12-05 09:00 IST)" in frozen["body"]


def test_missing_secrets_mean_not_configured_and_no_fleet_topic_posts_nothing(tmp_path):
    env = {"HB_TOPIC_MSI": "hb-msi", "HB_TOPIC_LAB": " ", "FLEET_TOPIC": ""}
    with FakeNtfy({("hb-msi", "latest"): "silent_msi.latest.json"}) as sink:
        code, lines = _run(sink, mode="summary", env=env, state=str(tmp_path / "s.json"))
    assert code == 0 and sink.posts == []
    assert [get[0] for get in sink.gets] == ["hb-msi", "hb-msi"]  # unconfigured machines are never polled
    assert "lab: not configured yet (no HB_TOPIC_LAB secret)" in lines
    assert "acer: not configured yet (no HB_TOPIC_ACER secret)" in lines
    assert "lenovo: not configured yet (no HB_TOPIC_LENOVO secret)" in lines
    printed = "\n".join(lines)
    assert "NOT POSTED (no FLEET_TOPIC secret) [high] [fleet] msi: no heartbeat for 3.5 h" in printed
    assert "NOT POSTED (no FLEET_TOPIC secret) [default] EvoDevo fleet 2026-12-05" in printed


def test_a_configured_machine_without_any_heartbeat_is_reported_but_not_alerted(tmp_path):
    env = {**ALL_SECRETS}
    with FakeNtfy({}) as sink:
        _run(sink, mode="summary", env=env, state=str(tmp_path / "s.json"))
    assert sink.titles("4") == []
    body = sink.posts[0]["body"]
    assert "msi: no heartbeat seen (the latest message is not a heartbeat; no heartbeat in the last 3 h)" in body
    # since=latest gave nothing, so since=3h was asked for each machine
    assert sorted(get[1] for get in sink.gets) == ["3h"] * 4 + ["latest"] * 4


# --- fallback, state and delivery ------------------------------------------------------------------

def test_since_3h_fallback_when_the_latest_message_is_not_a_heartbeat(tmp_path):
    routes = {**HEALTHY, ("hb-lab", "latest"): "mixed_lab.latest.json", ("hb-lab", "3h"): "mixed_lab.3h.json"}
    with FakeNtfy(routes) as sink:
        _run(sink, mode="summary", state=str(tmp_path / "s.json"))
    assert ("hb-lab", "3h", "1") in sink.gets
    assert "lab: RUNNING (intent RUNNING) a3-lab" in sink.posts[0]["body"]
    assert "heartbeat 40 min ago" in sink.posts[0]["body"]  # the newer of the two heartbeats
    assert sink.titles("4") == []


def test_since_latest_refused_falls_back_to_3h(tmp_path):
    routes = {**HEALTHY, ("hb-lab", "latest"): 400, ("hb-lab", "3h"): "mixed_lab.3h.json"}
    with FakeNtfy(routes) as sink:
        _run(sink, mode="summary", state=str(tmp_path / "s.json"))
    assert "lab: RUNNING" in sink.posts[0]["body"] and "heartbeat 40 min ago" in sink.posts[0]["body"]


def test_alerts_repeat_every_6_h_and_clear_once(tmp_path):
    state = str(tmp_path / "s.json")
    only_msi = {"HB_TOPIC_MSI": "hb-msi", "FLEET_TOPIC": "fleet-x"}
    with FakeNtfy({("hb-msi", "latest"): "silent_msi.latest.json"}) as sink:
        _run(sink, mode="check", env=only_msi, state=state, now=NOW)
        _run(sink, mode="check", env=only_msi, state=state, now=NOW + 2 * H)   # still silent: no repeat yet
        _run(sink, mode="check", env=only_msi, state=state, now=NOW + 6 * H)   # 6 h after the first: repeated
    assert sink.titles("4") == ["[fleet] msi: no heartbeat for 3.5 h while the intent was RUNNING",
                                "[fleet] msi: no heartbeat for 9.5 h while the intent was RUNNING"]
    with FakeNtfy({("hb-msi", "latest"): "healthy_msi.latest.json"}) as sink:
        # the machine is back (its heartbeat is newer than the recorded one)
        _run(sink, mode="check", env=only_msi, state=state, now=NOW + 0.1)
        _run(sink, mode="check", env=only_msi, state=state, now=NOW + 0.2)
    assert sink.titles() == ["[fleet] msi: silent cleared"]
    assert sink.posts[0]["priority"] == "3"


def test_a_heartbeat_aged_out_of_ntfys_cache_is_judged_from_the_state_file(tmp_path):
    state = str(tmp_path / "s.json")
    with FakeNtfy(HEALTHY) as sink:
        _run(sink, mode="check", state=state, now=NOW)
    assert sink.posts == []
    with FakeNtfy({}) as sink:  # 13 h later ntfy.sh has forgotten every message
        _run(sink, mode="summary", state=state, now=NOW + 13 * H)
    assert sorted(sink.titles("4")) == [f"[fleet] {m}: no heartbeat for {age} while the intent was RUNNING"
                                        for m, age in (("acer", "13.1 h"), ("lab", "13.2 h"), ("lenovo", "13.5 h"),
                                                       ("msi", "13.4 h"))]
    assert "(from the fleet check's record)" in sink.posts[0]["body"]


def test_an_older_poll_result_never_replaces_a_newer_recorded_heartbeat(tmp_path):
    state = str(tmp_path / "s.json")
    with FakeNtfy(HEALTHY) as sink:
        _run(sink, mode="check", state=state)
    with FakeNtfy({**HEALTHY, ("hb-msi", "latest"): "silent_msi.latest.json"}) as sink:
        _run(sink, mode="check", state=state, now=NOW + 60)
    assert sink.titles("4") == []
    recorded = json.loads(Path(state).read_text())["machines"]["msi"]["heartbeat"]
    assert recorded["ts"] == NOW - 25 * 60


def test_a_failed_post_exits_1_and_the_alert_is_due_again(tmp_path):
    state = str(tmp_path / "s.json")
    routes = {**HEALTHY, ("hb-msi", "latest"): "silent_msi.latest.json"}
    with FakeNtfy(routes, post_status=500) as sink:
        code, lines = _run(sink, mode="check", state=state)
    assert code == 1 and any(line.startswith("POST FAILED [high]") for line in lines)
    with FakeNtfy(routes) as sink:
        code, _ = _run(sink, mode="check", state=state, now=NOW + 120)
    assert code == 0 and len(sink.titles("4")) == 1


def test_dry_run_posts_nothing_and_keeps_the_state(tmp_path):
    state = tmp_path / "s.json"
    with FakeNtfy({**HEALTHY, ("hb-msi", "latest"): "silent_msi.latest.json"}) as sink:
        env = {**ALL_SECRETS, "NTFY_SERVER": sink.url}
        lines = []
        assert fleet.run("summary", env, now=NOW, state_path=str(state), dry_run=True, out=lines.append) == 0
    assert sink.posts == [] and not state.exists()
    assert any(line.startswith("DRY RUN [high] [fleet] msi") for line in lines)


def test_a_heartbeat_from_the_real_builder_parses(tmp_path):
    """The fleet check reads exactly what evodevo.campaign.heartbeat posts."""
    from evodevo.campaign import heartbeat
    campaign = tmp_path / "c"
    campaign.mkdir()
    (campaign / "manifest.json").write_text(json.dumps({"campaign_id": "c", "status": "running",
                                                        "started_at": NOW - 2 * 86400}))
    payload = heartbeat.build(campaign, {"machine_id": "acer", "owner": "T"}, now=NOW - 60,
                              heat={"available": True, "hot": False, "temperature_c": 70.0}, scheduler_alive=None)
    _title, body = heartbeat.message(payload)
    parsed = fleet.parse_heartbeat({"time": int(NOW - 59), "message": body})
    assert parsed["machine_id"] == "acer" and parsed["state"] == "RUNNING" and parsed["_received"] == int(NOW - 59)
    assert fleet.FORMAT == heartbeat.FORMAT
    line = fleet.machine_line("acer", "t", parsed, None, NOW, "HB_TOPIC_ACER")
    assert line.startswith("acer: RUNNING (intent None) c | 0.0% | heartbeat 1 min ago | 70 °C")


# --- the script and the workflow -------------------------------------------------------------------

def test_the_script_runs_isolated_on_the_standard_library(tmp_path):
    with FakeNtfy({**HEALTHY, ("hb-acer", "latest"): "stopped_acer.latest.json"}) as sink:
        env = {"PATH": os.environ.get("PATH", ""), **ALL_SECRETS, "NTFY_SERVER": sink.url}
        result = subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), "--mode", "check", "--state",
                                 str(tmp_path / "st" / "state.json"), "--now", str(NOW)],
                                env=env, capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "posted [high] [fleet] acer: STOPPED_OA for 7.0 h" in result.stdout
    assert (tmp_path / "st" / "state.json").is_file()
    source = SCRIPT.read_text(encoding="utf-8")
    imports = {line.split()[1].split(".")[0] for line in source.splitlines()
               if line.startswith(("import ", "from ")) and "__future__" not in line}
    assert imports <= {"argparse", "base64", "datetime", "http", "json", "os", "sys", "time", "urllib"}


def test_the_workflow_schedules_secrets_and_modes():
    import yaml
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = data[True]  # YAML 1.1 reads the key "on" as True
    assert [entry["cron"] for entry in triggers["schedule"]] == ["30 12 * * *", "0 */2 * * *"]
    assert "workflow_dispatch" in triggers
    steps = data["jobs"]["fleet-check"]["steps"]
    run = next(step for step in steps if step.get("name") == "Run the fleet check")
    assert set(run["env"]) >= {"HB_TOPIC_MSI", "HB_TOPIC_ACER", "HB_TOPIC_LENOVO", "HB_TOPIC_LAB", "FLEET_TOPIC"}
    for name in ("HB_TOPIC_MSI", "HB_TOPIC_ACER", "HB_TOPIC_LENOVO", "HB_TOPIC_LAB", "FLEET_TOPIC"):
        assert run["env"][name] == "${{ secrets.%s }}" % name
    assert "github.event.schedule == '30 12 * * *' && 'summary' || 'check'" in run["env"]["MODE"]
    assert ".github/fleet/fleet_check.py --mode \"$MODE\"" in run["run"]
    assert data["permissions"] == {"contents": "read"}
    uses = [step.get("uses", "") for step in steps]
    assert any(u.startswith("actions/cache/restore@") for u in uses) and any(u.startswith("actions/cache/save@") for u in uses)
    assert not any("pip" in str(step.get("run", "")) for step in steps)  # standard library only


@pytest.mark.parametrize("mode", ["summary", "check"])
def test_bad_or_missing_heartbeat_bodies_are_ignored(mode):
    assert fleet.parse_heartbeat({"message": "not json"}) is None
    assert fleet.parse_heartbeat({"message": json.dumps({"format": "other", "machine_id": "msi"})}) is None
    assert fleet.parse_heartbeat({"message": json.dumps({"format": fleet.FORMAT})}) is None
    assert fleet.conditions("msi", None, NOW) == []
