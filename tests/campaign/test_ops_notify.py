"""OPS: the one notification path (retries, Retry-After, delivery records, the outbox, the daily
budget, the token), the mirror rule, the event policy, the watchdog's steps and its daily summary.
A fake ntfy server and fake clocks; no real network."""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
from pathlib import Path

import pytest

from evodevo.campaign import ctl, heartbeat, localcfg, measure, mirror, ntfy
from evodevo.campaign import watchdog as watchdog_mod
from evodevo.campaign.events import CampaignEvents
from evodevo.campaign.screen_events import ScreenEvents
from evodevo.campaign.watchdog import Watchdog
from tests.campaign.ntfy_sink import NtfySink
from tests.campaign.test_a3_watchdog import IST, _fake_campaign, ist

REPO = Path(__file__).resolve().parents[2]
NOW = ist(2026, 12, 10, 12, 0)
TOKEN = "tk_secrettoken123456"
H = 3600.0


class Clock:
    def __init__(self, now=NOW):
        self.now = float(now)

    def __call__(self):
        return self.now


def rows(path):
    path = Path(path)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def courier(tmp_path, url, *, clock=None, token=None, sleeps=None, **kwargs):
    sleeps = [] if sleeps is None else sleeps
    return ntfy.Courier(lambda: (url, token), tmp_path / "camp", clock=clock or Clock(), zone=IST,
                        sleep=sleeps.append, jitter=lambda: 0.0, **kwargs)


# --- retries, Retry-After, causes -----------------------------------------------------------------

def test_a_delivered_message_is_recorded(tmp_path):
    with NtfySink() as sink:
        delivery = courier(tmp_path, f"{sink.url}/evodevo-abcd").send("t", "b", "high", ["x"], kind="stall")
    assert delivery.ok and delivery.http_status == 200 and delivery.attempts == 1
    row, = rows(tmp_path / "camp" / "alerts.jsonl")
    assert {k: row[k] for k in ("record", "ok", "http_status", "cause", "attempts", "topic_tail", "kind")} == {
        "record": "delivery", "ok": True, "http_status": 200, "cause": None, "attempts": 1, "topic_tail": "...abcd",
        "kind": "stall"}
    assert "condition" not in row and "evodevo-abcd" not in json.dumps(row)


def test_three_attempts_with_exponential_backoff_then_the_outbox(tmp_path):
    sleeps = []
    with NtfySink(status=503) as sink:
        post = courier(tmp_path, f"{sink.url}/t", sleeps=sleeps)
        delivery = post.send("t", "b")
        assert len(sink.requests) == 3
    assert not delivery.ok and delivery.queued and delivery.handled and delivery.http_status == 503
    assert sleeps == [1.0, 2.0]  # jitter 0; with jitter each wait grows by up to half
    waits = []
    ntfy.attempt(lambda: 1 / 0, backoff_s=1.0, sleep=waits.append, jitter=lambda: 1.0)
    assert waits == [1.5, 3.0]
    assert [m["title"] for m in post.outbox()["pending"]] == ["t"]


def test_a_429_waits_for_retry_after(tmp_path):
    sleeps = []
    with NtfySink(script=[(429, {"Retry-After": "7"}), 200]) as sink:
        delivery = courier(tmp_path, f"{sink.url}/t", sleeps=sleeps).send("t", "b")
    assert delivery.ok and delivery.attempts == 2 and sleeps == [7.0]
    with NtfySink(status=429, script=[(429, {"Retry-After": "3600"})]) as sink:
        delivery = courier(tmp_path, f"{sink.url}/t", sleeps=sleeps).send("t2", "b")
        assert len(sink.requests) == 1  # an hour is the outbox's business
    assert delivery.queued and delivery.cause == "rate_limited" and delivery.http_status == 429
    when = dt.datetime(2026, 12, 10, 6, 30, 30, tzinfo=dt.timezone.utc)
    assert ntfy.retry_after_s("Thu, 10 Dec 2026 06:31:00 GMT", when.timestamp()) == 30.0
    assert ntfy.retry_after_s("soon") is None


def test_a_bad_token_is_not_retried_but_kept(tmp_path):
    with NtfySink(status=403) as sink:
        delivery = courier(tmp_path, f"{sink.url}/t").send("t", "b")
        assert len(sink.requests) == 1
    assert delivery.cause == "http" and delivery.http_status == 403 and delivery.queued


def test_timeout_dns_and_refused_are_told_apart(tmp_path, monkeypatch):
    with NtfySink(delay=5.0) as sink:
        started = time.monotonic()
        with pytest.raises(ntfy.NtfyError) as info:
            ntfy.publish(f"{sink.url}/t", title="t", body="b", timeout=0.3)
        assert info.value.cause == "timeout" and time.monotonic() - started < 3

    def no_dns(request, timeout):
        raise urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution"))
    with pytest.raises(ntfy.NtfyError) as info:
        ntfy.publish("http://ntfy.invalid/t", title="t", body="b", opener=no_dns)
    assert info.value.cause == "dns"

    def hanging_dns(request, timeout):
        time.sleep(5)
    with pytest.raises(ntfy.NtfyError) as info:
        ntfy.publish("http://ntfy.invalid/t", title="t", body="b", opener=hanging_dns, timeout=0.2)
    assert info.value.cause == "timeout"  # urllib's own timeout does not bound a name lookup
    with pytest.raises(ntfy.NtfyError) as info:
        ntfy.publish("http://127.0.0.1:9/t", title="t", body="b", timeout=2)
    assert info.value.cause == "refused"
    monkeypatch.setattr(ntfy, "publish", lambda *a, **k: (_ for _ in ()).throw(ntfy.NtfyError("x", cause="dns")))
    assert courier(tmp_path, "http://ntfy.invalid/t").send("t", "b").cause == "dns"
    assert ntfy.TIMEOUT_S == 10.0 and ntfy.ATTEMPTS == 3


# --- the outbox ------------------------------------------------------------------------------------

def test_the_outbox_retries_every_5_minutes_for_24_hours_then_lists(tmp_path):
    clock = Clock()
    with NtfySink(status=500) as sink:
        post = courier(tmp_path, f"{sink.url}/t", clock=clock)
        post.send("[msi] c: stall", "body", "high", kind="stall")
        before = len(sink.requests)
        assert post.flush() == [] and len(sink.requests) == before   # not due yet
        clock.now += 301
        again = courier(tmp_path, f"{sink.url}/t", clock=clock)       # durable: another process
        (message, delivery), = again.flush()
        assert not delivery.ok and len(sink.requests) == before + 1 and message["tries"] == 2
        sink.status = 200
        clock.now += 301
        (message, delivery), = again.flush()
        assert delivery.ok and again.outbox()["pending"] == []
        sent = sink.requests[-1]
        assert sent["body"].startswith("(delayed 10 min: first tried 2026-12-10 12:00 IST)\nbody")
        sink.status = 500
        again.send("[msi] c: lost", "body")
        clock.now += 24 * H
        again.flush()
    box = again.outbox()
    assert box["pending"] == [] and [m["title"] for m in box["undelivered"]] == ["[msi] c: lost"]
    again.forget_listed(box)
    assert again.outbox()["undelivered"] == []


def test_heartbeats_are_not_queued_and_not_counted(tmp_path):
    with NtfySink(status=500) as sink:
        config = {"machine_id": "msi", "heartbeat_topic": "hb", "ntfy": {"server": sink.url, "topic": "al"}}
        with pytest.raises(ntfy.NtfyError, match="500"):
            heartbeat.post(config, {"machine_id": "msi", "state": "RUNNING"}, directory=tmp_path / "camp", attempts=1)
        sink.status = 200
        heartbeat.post(config, {"machine_id": "msi", "state": "RUNNING"}, directory=tmp_path / "camp")
    post = courier(tmp_path, f"{sink.url}/hb")
    assert post.outbox()["pending"] == [] and post.sent_today(f"{sink.url}/hb") == 0
    assert [(r["kind"], r["ok"]) for r in rows(tmp_path / "camp" / "alerts.jsonl")] == [("heartbeat", False),
                                                                                        ("heartbeat", True)]
    assert ntfy.last_delivery(tmp_path / "camp") is None  # the status view's last notification is never a heartbeat


def test_a_crash_between_two_flushers_never_sends_a_message_twice(tmp_path):
    clock = Clock()
    sent = []
    post = courier(tmp_path, "http://x/t", clock=clock, publish=lambda url, **kw: sent.append(kw["title"]))
    post.enqueue({"id": "1", "title": "a", "body": "b"})
    clock.now += 301
    other = courier(tmp_path, "http://x/t", clock=clock, publish=lambda url, **kw: sent.append(kw["title"]))
    post.publish = lambda url, **kw: (sent.append(kw["title"]), other.flush())  # the other process flushes meanwhile
    post.flush()
    assert sent == ["a"]


# --- the daily budget ------------------------------------------------------------------------------

def test_above_150_messages_low_and_default_fold_and_high_still_sends(tmp_path):
    clock, sent = Clock(), []
    post = courier(tmp_path, "http://x/t", clock=clock, publish=lambda url, **kw: sent.append(kw["title"]))
    for number in range(150):
        assert post.send(f"m{number}", "b", "low").ok
    assert post.sent_today("http://x/t") == 150
    folded = post.send("[a] c: run complete", "b", "low", kind="run_complete")
    assert folded.folded and folded.handled and not folded.ok and folded.cause == "daily_budget"
    assert post.send("default too", "b", "default").folded
    assert post.send("overheat", "b", "high").ok and post.send("urgent", "b", "urgent").ok
    assert post.send("daily summary", "b", "low", fold=False).ok
    assert len(sent) == 153 and [m["title"] for m in post.outbox()["folded"]] == ["[a] c: run complete", "default too"]
    # another campaign on the same topic shares the budget, another topic does not
    other = ntfy.Courier(lambda: ("http://x/t", None), tmp_path / "camp2", clock=clock, zone=IST,
                         publish=lambda url, **kw: None)
    assert other.send("x", "b", "low").folded and other.send("x", "b", "low", target=("http://x/u", None)).ok
    clock.now += 12 * H  # past midnight in the configured zone
    assert post.send("tomorrow", "b", "low").ok


# --- the token -------------------------------------------------------------------------------------

def test_the_token_comes_from_the_config_or_the_environment_and_is_redacted(tmp_path, monkeypatch):
    config = {"machine_id": "msi", "ntfy": {"topic": "al"}, "heartbeat_topic": "hb"}
    monkeypatch.delenv("EVODEVO_NTFY_TOKEN", raising=False)
    assert localcfg.ntfy_target(config)[1] is None
    monkeypatch.setenv("EVODEVO_NTFY_TOKEN", TOKEN)
    assert localcfg.ntfy_target(config)[1] == TOKEN == localcfg.heartbeat_target(config)[1]
    config["ntfy"]["token"] = "tk_fromthefile0001"
    assert localcfg.ntfy_target(config)[1] == "tk_fromthefile0001"

    def leak(url, token=None, **kw):
        raise ValueError(f"Invalid header value b'Bearer {token}'")
    post = courier(tmp_path, "http://x/t", token="not-shaped-like-a-token", publish=leak)
    delivery = post.send("t", "b")
    text = (tmp_path / "camp" / "alerts.jsonl").read_text() + json.dumps(post.outbox()) + delivery.error
    assert "not-shaped-like-a-token" not in text and "<redacted>" in text
    assert TOKEN not in ntfy.redact(f"Bearer {TOKEN} and {TOKEN}")
    assert ntfy.topic_tail("https://ntfy.sh/evodevo-lab-9f3k") == "...9f3k"


# --- the senders -----------------------------------------------------------------------------------

def _config(sink, machine="msi"):
    return {"machine_id": machine, "ntfy": {"server": sink.url, "topic": "al"}, "timezone": "Asia/Kolkata"}


def test_the_scheduler_sends_through_the_courier_and_spills_its_queue_at_exit(tmp_path, monkeypatch):
    from evodevo.campaign import events as events_mod
    monkeypatch.setattr(events_mod, "NOTIFY_BACKOFF_S", 0.01)

    def disk_free_gb(_path):
        return 100.0

    with NtfySink() as sink:
        events = CampaignEvents(tmp_path / "camp", "camp", _config(sink), disk_reader=disk_free_gb)
        events.start()
        events.enqueue(events.emit, "stall", "no finished training", priority="high")
        events.close(5)
        assert [r["headers"]["Title"] for r in sink.requests] == ["[msi] camp: no finished training"]
    assert rows(tmp_path / "camp" / "alerts.jsonl")[0]["source"] == "scheduler"
    with NtfySink(delay=3.0) as sink:
        events = CampaignEvents(tmp_path / "slow", "slow", _config(sink), disk_reader=disk_free_gb)
        events.start()
        for number in range(5):
            events.enqueue(events.emit, "run_complete", f"run {number} complete")
        events.close(0.5)
        pending = [m["title"] for m in events.courier.outbox()["pending"]]
    assert pending == [f"[msi] slow: run {number} complete" for number in range(5)]  # nothing is lost


def test_the_watchdog_delivers_what_the_scheduler_could_not(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    clock = Clock()
    with NtfySink(status=500) as sink:
        dog = Watchdog(root, _config(sink), clock=clock, heat_reader=lambda: {"available": False},
                       disk_reader=lambda p: 100.0, out=lambda line: None)
        dog.courier.sleep = lambda s: None
        dog.courier.enqueue({"id": "e1", "title": "[msi] camp: cpu timeout", "body": "b", "priority": "high"})
        sink.status = 200
        clock.now += 360
        dog.tick()
        assert "[msi] camp: cpu timeout" in sink.titles()
    assert dog.courier.outbox()["pending"] == []


def test_ctl_and_a_screen_record_and_queue_their_messages(tmp_path):
    root = tmp_path / "campaigns" / "c1"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({"campaign_id": "c1", "status": "running"}))

    def down(url, **kw):
        raise ntfy.NtfyError("ntfy returned HTTP 403", http_status=403, cause="http")
    lines = []
    report = ctl.Reporter({"machine_id": "msi", "ntfy": {"topic": "t"}}, out=lines.append, publish=down, clock=Clock())
    row = report.event(ctl.Campaign.at(root), "freeze: FROZEN")
    assert row["delivery"] == "failed" and row["queued"] and "the watchdog will retry it" in lines[-1]
    assert [r["source"] for r in rows(root / "alerts.jsonl")] == ["ctl"]
    screen = ScreenEvents({"machine_id": "msi", "ntfy": {"topic": "t"}}, tasks=["A-v0"], fallbacks={}, workers=2,
                          out_dir=tmp_path / "scr", publish=down, clock=Clock(), out=lambda line: None)
    screen.started()
    assert [m["kind"] for m in screen.courier.outbox()["pending"]] == ["screen_start"]
    assert [(r["source"], r["http_status"]) for r in rows(tmp_path / "scr" / "alerts.jsonl")] == [("screen", 403)]


def test_no_a3_module_posts_on_its_own():
    """Only ntfy.py talks HTTP (alerts.py keeps the legacy plain POST of a pre-Amendment-3 campaign)."""
    allowed = {"ntfy.py", "alerts.py"}
    for path in (REPO / "evodevo" / "campaign").glob("*.py"):
        if path.name not in allowed:
            text = path.read_text(encoding="utf-8")
            assert "urlopen(" not in text, path.name
            assert "ntfy.publish(" not in text, path.name


# --- the mirror rule -------------------------------------------------------------------------------

def test_a_mirror_failure_alerts_at_the_second_in_a_row_and_recovers_once(tmp_path):
    def stream():
        return CampaignEvents(tmp_path / "camp", "camp", {"machine_id": "lab"}, notifier=None, clock=Clock())

    def sent():
        return [(r["kind"], r["priority"], "first failure" in r["title"]) for r in rows(tmp_path / "camp" / "events.jsonl")]
    stream().mirror_result(False, "disk gone")
    assert sent() == [("mirror_failure", "low", True)]  # journalled only
    events = stream()                                   # a restart does not forget the first failure
    events.mirror_result(False, "disk gone")
    events.mirror_result(False, "disk gone")
    assert sent()[1:2] == [("mirror_failure", "high", False)]
    assert [k for k, p, _f in sent() if p == "high"] == ["mirror_failure"]
    events.mirror_result(True)
    events.mirror_result(True)
    assert [k for k, _p, _f in sent()].count("mirror_recovered") == 1
    state = {}
    assert [mirror.failure_step(state, ok, 0) for ok in (False, True, False, True)] == [None] * 4


def test_the_watchdog_watches_the_mirror_disk(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    manifest = json.loads((root / "manifest.json").read_text())
    (root / "manifest.json").write_text(json.dumps({**manifest, "mirror_dir": "/mnt/backup", "last_mirror_success": NOW}))
    clock, sent, state = Clock(), [], [(False, "not mounted")]
    dog = Watchdog(root, {"machine_id": "lab"}, clock=clock, sender=lambda *a: sent.append(a),
                   heat_reader=lambda: {"available": False}, disk_reader=lambda p: 1.0, out=lambda line: None,
                   mirror_reader=lambda target, directory: state[0])
    for _ in range(4):
        (root / "heartbeat.json").write_text(json.dumps({"ts": clock.now, "pid": os.getpid(), "state": "running"}))
        dog.tick()
        clock.now += 150
    assert len([s for s in sent if "mirror not reachable" in s[0] and s[2] == "high"]) == 1
    state[0] = (True, None)
    clock.now += 300
    dog.check_mirror(clock.now)
    clock.now += 300
    dog.check_mirror(clock.now)
    assert len([s for s in sent if "mirror recovered" in s[0]]) == 1
    assert watchdog_mod.mirror_reachable(str(tmp_path / "absent"), str(root)) == (False, "the directory does not exist")


# --- the event policy ------------------------------------------------------------------------------

def test_run_complete_names_its_unit_its_place_and_the_measured_eta(tmp_path):
    unit = {"key": "Walker-v0:s0", "kind": "phase", "runs_done": 3, "runs_total": 12, "eta_p50": NOW + 10 * H,
            "eta_p95": NOW + 12 * H, "eta_source": "measured", "margin_s": 30 * H, "real_done": 40}
    events = CampaignEvents(tmp_path / "camp", "camp", {"machine_id": "lab"}, notifier=None, clock=Clock(),
                            measurement=lambda: {"units": [unit], "current": "Walker-v0:s0", "real_pct": 25.0,
                                                 "eta": {"p50": None, "p95": None}})
    events.unit_start("Walker-v0:s0", "phase", "Walker-v0")
    events.run_complete("nca/Walker-v0/seed_0", evaluations=300, budget=300, valid=200, duration_s=H)
    body = rows(tmp_path / "camp" / "events.jsonl")[-1]["body"].splitlines()
    assert body[1] == "unit Walker-v0:s0: run 3/12"
    assert body[2] == ("ETA p50 2026-12-10 22:00 IST, p95 2026-12-11 00:00 IST (measured); "
                       "margin to its cutoff 30.0 h")
    events.unit_start("S-Carrier", "screen", "Carrier-v0")
    events.unit_end("S-Carrier", "screen", "Carrier-v0", duration_s=H)
    kinds = [(r["kind"], r["title"]) for r in rows(tmp_path / "camp" / "events.jsonl")][-2:]
    assert kinds == [("screen_start", "[lab] camp: screen S-Carrier start"), ("screen_end", "[lab] camp: screen S-Carrier end")]


def test_a_stage_without_any_measured_training_still_has_a_stall_limit(tmp_path):
    clock = Clock()
    events = CampaignEvents(tmp_path / "camp", "camp", {"machine_id": "lab"}, notifier=None, clock=clock)
    events.unit_start("reeval:x", "reeval", "Walker-v0")
    events.set_inflight(3)
    clock.now += 11.9 * H
    events.check_stall()
    assert not [r for r in rows(tmp_path / "camp" / "events.jsonl") if r["kind"] == "stall"]
    clock.now += 0.2 * H
    events.check_stall()
    assert [r["priority"] for r in rows(tmp_path / "camp" / "events.jsonl") if r["kind"] == "stall"] == ["high"]


# --- the watchdog's steps ----------------------------------------------------------------------------

def _dog(root, clock, sent=None, out=None, **kwargs):
    sent = [] if sent is None else sent
    return Watchdog(root, {"machine_id": "lab"}, clock=clock, sender=lambda *a: sent.append(a),
                    heat_reader=lambda: {"available": False}, disk_reader=lambda p: 10.0,
                    out=out or (lambda line: None), **kwargs)


@pytest.mark.parametrize("broken", ["check_gap", "sample_temperature", "check_liveness", "check_mirror",
                                    "flush_outbox", "maybe_heartbeat"])
def test_one_failing_step_never_skips_the_summary_or_the_state(tmp_path, broken):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    clock, sent, lines = Clock(ist(2026, 12, 10, 17, 0)), [], []
    dog = _dog(root, clock, sent, lines.append)

    def explode(*_a, **_k):
        raise RuntimeError("boom")
    setattr(dog, broken, explode)
    for minute in range(121):
        clock.now = ist(2026, 12, 10, 17, 0) + 60 * minute
        dog.tick()
    assert len([s for s in sent if "daily summary 2026-12-10" in s[0]]) == 1
    assert json.loads(Path(dog.state_path).read_text())["last_tick"] == clock.now
    failures = [line for line in lines if "watchdog step failed" in line]
    assert len(failures) == 3 and "RuntimeError: boom" in failures[0]  # at 17:00, 18:00 and 19:00, not 121 times
    assert "(60 times since the last report)" in failures[1]


def test_a_failing_summary_or_state_write_never_skips_the_heartbeat(tmp_path, monkeypatch):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    clock, beats = Clock(), []
    dog = Watchdog(root, {"machine_id": "lab", "heartbeat_topic": "hb", "ntfy": {"topic": "al"}}, clock=clock,
                   sender=lambda *a: None, heat_reader=lambda: {"available": False}, disk_reader=lambda p: 1.0,
                   out=lambda line: None)
    dog.heartbeat_sender = lambda config, payload: beats.append(payload)
    monkeypatch.setattr(dog, "maybe_summary", lambda now: 1 / 0)
    monkeypatch.setattr(dog, "_save_state", lambda: (_ for _ in ()).throw(OSError("read-only")))
    dog.tick()
    assert len(beats) == 1


# --- the daily summary -------------------------------------------------------------------------------

def test_a_summary_that_cannot_be_sent_waits_in_the_outbox_and_goes_out_late_once(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    clock = Clock(ist(2026, 12, 10, 9, 0))
    with NtfySink(status=500) as sink:
        dog = Watchdog(root, _config(sink, "lab"), clock=clock, heat_reader=lambda: {"available": False},
                       disk_reader=lambda p: 1.0, out=lambda line: None)
        dog.courier.sleep = lambda s: None
        clock.now = ist(2026, 12, 10, 18, 0, 20)
        (root / "heartbeat.json").write_text(json.dumps({"ts": clock.now, "pid": os.getpid(), "state": "running"}))
        dog.tick()
        assert dog.state["last_summary_date"] == "2026-12-10"
        sink.status = 200
        for _ in range(12):
            clock.now += 60
            dog.tick()
        titles = [t for t in sink.titles()]
    assert titles.count("[lab] camp: daily summary 2026-12-10 (late)") == 1
    records = [r for r in rows(root / "alerts.jsonl") if r["kind"] == "daily_summary"]
    assert [(r["ok"], r.get("outbox", False)) for r in records] == [(False, False), (True, True)]


def test_the_summary_is_at_the_configured_time_whatever_the_host_zone(tmp_path):
    """18:00 Asia/Kolkata on a host whose zone is elsewhere."""
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    code = (
        "import sys, time\n"
        "from evodevo.campaign.watchdog import Watchdog\n"
        "now = [float(sys.argv[2])]\n"
        "sent = []\n"
        "dog = Watchdog(sys.argv[1], {'machine_id': 'lab'}, clock=lambda: now[0], sender=lambda *a: sent.append(a[0]),\n"
        "               heat_reader=lambda: {'available': False}, disk_reader=lambda p: 1.0, out=lambda line: None)\n"
        "now[0] += 3600 * 9 - 60; dog.tick(); before = [t for t in sent if 'summary' in t]\n"
        "now[0] += 60; dog.tick(); print(len(before), [t for t in sent if 'summary' in t], time.tzname[0])\n")
    result = subprocess.run([sys.executable, "-c", code, str(root), str(ist(2026, 12, 10, 9, 0))], cwd=REPO, text=True,
                            capture_output=True, timeout=60, env={**os.environ, "PYTHONPATH": str(REPO),
                                                                  "TZ": "America/Los_Angeles"})
    assert result.stdout.split() == ["0", "['[lab]", "camp:", "daily", "summary", "2026-12-10']", "PST"], result


def test_the_summary_lists_undelivered_and_folded_messages_once(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    dog = _dog(root, Clock())
    with dog.courier._edit(dog.courier.outbox_path) as data:
        data["undelivered"] = [{"id": "1", "title": "[lab] camp: disk low", "kind": "disk_low", "priority": "high"}]
        data["folded"] = [{"id": "2", "title": "[lab] camp: run x complete", "kind": "run_complete", "priority": "low"}]
        data["pending"] = [{"id": "3", "title": "[lab] camp: stall", "body": "b", "next_try_at": NOW + 1e6}]
    _title, body = dog.summary(NOW)
    assert "undelivered messages: 1 given up after 24 h, 1 waiting for a retry\n  given up: disk low" in body
    assert "over the daily limit of 150, not sent one by one (1): run x complete" in body
    assert dog.send_summary(NOW)
    box = dog.courier.outbox()
    assert box["undelivered"] == box["folded"] == [] and len(box["pending"]) == 1


def test_a_finished_campaign_gets_one_final_summary_and_frozen_clocks(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    manifest = json.loads((root / "manifest.json").read_text())
    started = manifest["started_at"]
    manifest["phase_status"]["Walker-v0:s0-1"].update(status="complete", ended_at=started + 50 * H)
    (root / "manifest.json").write_text(json.dumps({**manifest, "status": "complete", "ended_at": started + 50 * H}))
    clock, sent = Clock(ist(2026, 12, 10, 9, 0)), []
    dog = _dog(root, clock, sent)
    clock.now = ist(2026, 12, 10, 18, 30)  # a daily summary would be due too
    assert dog.run(interval_s=0, sleep=lambda s: None) == 0
    clock.now += 86400
    assert _dog(root, clock, sent).run(interval_s=0, sleep=lambda s: None) == 0
    assert [s[0] for s in sent] == ["[lab] camp: final summary 2026-12-10"]
    assert "uptime: campaign 2d 2.0h" in sent[0][1] and "workers: none (campaign complete)" in sent[0][1]
    assert "next milestone: none (campaign finished)" in sent[0][1] and "fitness" not in sent[0][1]


def test_a_long_plan_stays_under_ntfys_inline_limit(tmp_path):
    root = _fake_campaign(tmp_path / "camp", heartbeat=NOW)
    manifest = json.loads((root / "manifest.json").read_text())
    phase = manifest["plan"]["phases"][0]
    manifest["plan"]["phases"] = [{**phase, "phase_id": f"ObstacleTraverser-v1:grid_{n}:s{n}-{n + 4}"} for n in range(60)]
    manifest["phase_status"] = {f"ObstacleTraverser-v1:grid_{n}:s{n}-{n + 4}": {"status": "running"} for n in range(60)}
    (root / "manifest.json").write_text(json.dumps(manifest))
    _title, body = _dog(root, Clock()).summary(NOW)
    assert len(body.encode()) < 4096 and "(more units: see the status view)" in body and "as of " in body


def test_the_legacy_watch_keeps_every_file_out_of_the_campaign(tmp_path):
    root = _fake_campaign(tmp_path / "a2")
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*")}
    with NtfySink() as sink:
        config = {"machine_id": "lab", "ntfy_topic_url": f"{sink.url}/lab", "heartbeat_topic": "hb"}
        dog = Watchdog(root, config, legacy=True, clock=Clock(), heat_reader=lambda: {"available": False},
                       disk_reader=lambda p: 1.0, out=lambda line: None)
        assert dog.send_summary(NOW) and dog.maybe_heartbeat(NOW, force=True)
        dog.tick()
        assert {r["path"] for r in sink.requests} == {"/lab", "/hb"}
    assert {p: p.stat().st_mtime_ns for p in root.rglob("*")} == before
    recorded = rows(tmp_path / ".watchdog" / "a2.alerts.jsonl")
    assert {r["kind"] for r in recorded} >= {"daily_summary", "heartbeat"}
