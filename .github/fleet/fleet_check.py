#!/usr/bin/env python3
"""EvoDevo cloud fleet check (Amendment 3, F5). Standard library only; self-contained.

Runs in GitHub Actions (``.github/workflows/fleet-check.yml``):

- ``--mode summary`` (12:30 UTC = 18:00 IST daily): one message to FLEET_TOPIC
  with one line per machine (state, intent, progress, age of the last
  heartbeat, temperature), plus the alert checks below;
- ``--mode check`` (every 2 hours): the alert checks only; nothing is posted
  when every machine is fine.

For each machine it reads the newest heartbeat from the machine's heartbeat
topic: ``GET {server}/{topic}/json?poll=1&since=latest``, and when that is
not a valid heartbeat (or the server refuses ``latest``),
``since=3h``. A heartbeat is an ntfy message whose body is the JSON object
the machine's watchdog, ``ctl`` or screen posts (format
``evodevo-heartbeat-v1``; see ``evodevo/campaign/heartbeat.py``).

HIGH alerts, one message each, to FLEET_TOPIC:

- no heartbeat for over 2 h while the intent was RUNNING;
- STOPPED_BY_OWNER or STOPPED_OA for over 6 h;
- FROZEN for over 8 h;
- zero trainings in the last 24 h (a RUNNING, FROZEN or CRASHED campaign
  that has existed for 24 h; an owner's stop or drain and a finished
  campaign are not faults).

An alert that persists is repeated at most every 6 h; when it clears, one
default-priority "cleared" message goes out. The repeat times and the last
heartbeat seen per machine live in ``--state`` (restored and saved by the
workflow's cache), so a machine whose heartbeat has aged out of ntfy's
message cache (12 h on ntfy.sh) is still judged by its last known
heartbeat.

Topics come from the environment (repository secrets): HB_TOPIC_LAB,
HB_TOPIC_MSI, HB_TOPIC_ACER, HB_TOPIC_LENOVO and FLEET_TOPIC. A missing or
empty one means "machine not configured yet", never an error. Optional:
NTFY_SERVER (default https://ntfy.sh) and NTFY_TOKEN (bearer token for
reading and posting).

Exit status: 0, also when alerts were sent; 1 when a message to FLEET_TOPIC
could not be delivered (so the workflow run fails and GitHub tells the
repository owner); 2 on bad arguments.
"""
from __future__ import annotations

import argparse
import base64
import http.client
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

FORMAT = "evodevo-heartbeat-v1"
MACHINES = (("lab", "HB_TOPIC_LAB"), ("msi", "HB_TOPIC_MSI"), ("acer", "HB_TOPIC_ACER"),
            ("lenovo", "HB_TOPIC_LENOVO"))
FLEET_ENV = "FLEET_TOPIC"
DEFAULT_SERVER = "https://ntfy.sh"
SILENT_AFTER_S = 2 * 3600
STOPPED_AFTER_S = 6 * 3600
FROZEN_AFTER_S = 8 * 3600
ZERO_WINDOW_S = 24 * 3600
REALERT_S = 6 * 3600
TIMEOUT_S = 20.0
IST = dt.timezone(dt.timedelta(hours=5, minutes=30), "IST")
STOPS = ("STOPPED_BY_OWNER", "STOPPED_OA")
TERMINAL = ("COMPLETE", "DRAINED")
ZERO_CHECKED = ("RUNNING", "FROZEN", "CRASHED")
LAUNCHING_AFTER_S = 3600   # F8b (N5): a campaign whose scheduler never started, for more than this long
CAMPAIGN_KEEP_S = 24 * 3600  # F8b (S9): forget a finished campaign's last beat after this long
# F8b (N3): what one poll or post may raise; an IncompleteRead is an HTTPException, not an OSError.
NET_ERRORS = (OSError, ValueError, http.client.HTTPException)


# --- helpers ---------------------------------------------------------------------------------------

def ago(seconds) -> str:
    if seconds is None:
        return "n/a"
    seconds = max(0.0, float(seconds))
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    if seconds < 2 * 86400:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds / 86400:.1f} d"


def local(epoch) -> str:
    return dt.datetime.fromtimestamp(float(epoch), IST).strftime("%Y-%m-%d %H:%M IST")


def _header(value: str) -> str:
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


def topics_from_env(env) -> dict:
    """machine -> topic (None when its secret is missing or empty)."""
    return {name: ((env.get(var) or "").strip().strip("/") or None) for name, var in MACHINES}


# --- reading heartbeats ----------------------------------------------------------------------------

class Ntfy:
    def __init__(self, server=DEFAULT_SERVER, token=None, opener=None, timeout=TIMEOUT_S):
        self.server = (server or DEFAULT_SERVER).rstrip("/")
        self.token = token or None
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout

    def _headers(self):
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def poll(self, topic: str, since: str) -> list:
        """Messages of ``topic`` (``event == "message"``), oldest first. Raises OSError/ValueError."""
        query = urllib.parse.urlencode({"poll": "1", "since": since})
        url = f"{self.server}/{urllib.parse.quote(topic)}/json?{query}"
        request = urllib.request.Request(url, headers=self._headers(), method="GET")
        with self.opener(request, timeout=self.timeout) as response:
            text = response.read().decode("utf-8", "replace")
        messages = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if isinstance(row, dict) and row.get("event", "message") == "message":
                messages.append(row)
        messages.sort(key=lambda row: row.get("time") or 0)
        return messages

    def post(self, topic: str, *, title: str, body: str, priority: str = "default", tags=()) -> None:
        headers = {"Title": _header(title), "Priority": {"min": "1", "low": "2", "default": "3", "high": "4",
                                                          "urgent": "5"}[priority],
                   "Content-Type": "text/plain; charset=utf-8", **self._headers()}
        if tags:
            headers["Tags"] = ",".join(tags)
        request = urllib.request.Request(f"{self.server}/{urllib.parse.quote(topic)}", data=body.encode("utf-8"),
                                         headers=headers, method="POST")
        with self.opener(request, timeout=self.timeout) as response:
            status = getattr(response, "status", 200)
        if not 200 <= int(status) < 300:
            raise OSError(f"ntfy answered HTTP {status}")


def parse_heartbeat(message: dict):
    """The heartbeat payload of one ntfy message, or None when it is not one."""
    try:
        payload = json.loads(message.get("message") or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("format") != FORMAT or not payload.get("machine_id"):
        return None
    received = message.get("time")
    payload["_received"] = float(received) if isinstance(received, (int, float)) else payload.get("ts")
    return payload


def heartbeat_order(beat):
    return beat.get("_received") or 0, beat.get("ts") or 0


def merge_campaigns(known, beats):
    for beat in beats:
        if beat and (campaign := beat.get("campaign_id")):
            prior = known.get(campaign, {})
            if heartbeat_order(beat) >= heartbeat_order(prior):
                known[campaign] = {k: v for k, v in beat.items() if k != "_from_state"}


def fetch_heartbeats(client: Ntfy, topic: str):
    """Get the newest heartbeat and one recent beat per campaign on this machine."""
    notes, beats = [], []
    for since in ("latest", "3h"):
        try:
            found = [beat for msg in client.poll(topic, since) if (beat := parse_heartbeat(msg))]
            beats.extend(found)
            if not found:
                notes.append("the latest message is not a heartbeat" if since == "latest"
                             else "no heartbeat in the last 3 h")
        except NET_ERRORS as exc:
            notes.append(f"since={since} failed ({type(exc).__name__}: {exc})")
    campaigns = {}
    merge_campaigns(campaigns, beats)
    return max(beats, key=heartbeat_order, default=None), "; ".join(notes), campaigns


# --- judging ---------------------------------------------------------------------------------------

def conditions(machine: str, beat: dict | None, now: float) -> list:
    """Active alert conditions: [(kind, text)]."""
    if beat is None:
        return []
    found = []
    state = beat.get("state")
    intent = beat.get("intent")
    received = beat.get("_received") or beat.get("ts")
    age = now - float(received) if received is not None else None
    since = beat.get("state_since") or beat.get("intent_since")
    if age is not None and age > SILENT_AFTER_S and (intent == "RUNNING" or state == "LAUNCHING") \
            and state not in TERMINAL:
        found.append(("silent", f"no heartbeat for {ago(age)} while the intent was RUNNING "
                                f"(last {local(received)}, state {state})"))
    if state == "LAUNCHING" and since is not None and now - float(since) > LAUNCHING_AFTER_S:
        found.append(("launching", f"campaign {beat.get('campaign_id')} has not started for "
                                   f"{ago(now - float(since))}: no manifest or intent (since {local(since)})"))
    if state in STOPS and since is not None and now - float(since) > STOPPED_AFTER_S:
        found.append(("stopped", f"{state} for {ago(now - float(since))} (since {local(since)})"))
    if state == "FROZEN" and since is not None and now - float(since) > FROZEN_AFTER_S:
        why = ", ".join(beat.get("frozen_reasons") or ()) or "unknown reason"
        found.append(("frozen", f"FROZEN for {ago(now - float(since))} ({why}; since {local(since)})"))
    started = beat.get("campaign_started_at")
    as_of = float(beat.get("ts") or received or now)
    if (beat.get("trainings_24h") == 0 and state in ZERO_CHECKED and started is not None
            and as_of - float(started) >= ZERO_WINDOW_S):
        found.append(("zero", f"zero trainings in the 24 h before {local(as_of)} (state {state})"))
    return found


def machine_line(machine: str, topic, beat, note, now: float, var: str) -> str:
    if topic is None:
        return f"{machine}: not configured yet (no {var} secret)"
    if beat is None:
        return f"{machine}: no heartbeat seen" + (f" ({note})" if note else "")
    received = beat.get("_received") or beat.get("ts")
    pct = beat.get("progress_pct")
    progress = (f"{pct:.1f}%" if isinstance(pct, (int, float)) else "progress n/a")
    if beat.get("units_total"):
        progress += f" (units {beat.get('units_done')}/{beat.get('units_total')})"
    temp = beat.get("temperature_c")
    temperature = f"{temp:.0f} °C" if isinstance(temp, (int, float)) else (beat.get("temperature") or "temperature n/a")
    workers = ""
    if beat.get("workers"):
        workers = f" | workers {beat.get('workers_active')}/{beat.get('workers')}"
    stale = " (from the fleet check's record)" if beat.get("_from_state") else ""
    return (f"{machine}: {beat.get('state')} (intent {beat.get('intent')}) {beat.get('campaign_id') or ''} | "
            f"{progress} | heartbeat {ago(now - float(received)) if received else 'n/a'} ago{stale} | "
            f"{temperature} | trainings 24 h {beat.get('trainings_24h')}{workers}")


def load_state(path) -> dict:
    if not path:
        return {"machines": {}, "alerts": {}}
    try:
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    state.setdefault("machines", {})
    state.setdefault("alerts", {})
    return state


def save_state(path, state) -> None:
    if not path:
        return
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
    os.replace(temporary, path)


def run(mode: str, env, *, now=None, client=None, state_path=None, dry_run=False, out=print) -> int:
    now = time.time() if now is None else float(now)
    client = client or Ntfy(env.get("NTFY_SERVER") or DEFAULT_SERVER, env.get("NTFY_TOKEN"))
    topics = topics_from_env(env)
    fleet_topic = (env.get(FLEET_ENV) or "").strip().strip("/") or None
    state = load_state(state_path)
    outgoing = []   # (title, body, priority, tags, alert key or None)
    lines = []
    active_keys = set()
    for machine, var in MACHINES:
        topic = topics[machine]
        beat, note = (None, None)
        recent = {}
        if topic is not None:
            beat, note, recent = fetch_heartbeats(client, topic)
            record = state["machines"].get(machine) or {}
            known = record.get("heartbeat")
            if known:
                merge_campaigns(recent, [known])
            if beat is not None:
                if known and heartbeat_order(known) > heartbeat_order(beat):
                    beat = dict(known, _from_state=True)  # never go back to an older beat
                else:
                    state["machines"][machine] = {**record, "heartbeat": beat, "seen_at": now}
            elif known:
                beat = dict(known, _from_state=True)
        line = machine_line(machine, topic, beat, note, now, var)
        lines.append(line)
        out(line)
        judged = [(f"{machine}", beat)]
        if topic is not None:
            # F8b (S9): every other campaign on this machine's topic is judged by its own newest beat.
            record = state["machines"].setdefault(machine, {})
            campaigns = dict(record.get("campaigns") or {})
            merge_campaigns(campaigns, recent.values())
            campaigns = {cid: b for cid, b in campaigns.items()
                         if not (b.get("state") in TERMINAL and now - float(b.get("_received") or 0) > CAMPAIGN_KEEP_S)}
            record["campaigns"] = campaigns
            newest = beat.get("campaign_id") if beat else None
            for cid, other in sorted(campaigns.items()):
                if cid != newest:
                    judged.append((f"{machine}:{cid}", dict(other, _from_state=True)))
                    extra = f"  also {cid}: {other.get('state')} (intent {other.get('intent')}), heartbeat " \
                            f"{ago(now - float(other.get('_received') or now))} ago"
                    lines.append(extra)
                    out(extra)
        for prefix, judged_beat in judged:
            for kind, text in conditions(machine, judged_beat, now):
                key = f"{prefix}:{kind}"
                active_keys.add(key)
                alert = state["alerts"].get(key) or {"since": now, "notified_at": None, "text": text}
                alert["text"] = text
                if alert.get("notified_at") is None or now - float(alert["notified_at"]) >= REALERT_S:
                    outgoing.append((f"[fleet] {prefix}: {text.split(' (')[0]}",
                                     "\n".join([text, line, f"checked {local(now)}"]), "high",
                                     ("rotating_light",), key))
                    alert["previous_notified_at"] = alert.get("notified_at")
                    alert["notified_at"] = now
                state["alerts"][key] = alert
    for key in sorted(set(state["alerts"]) - active_keys):
        alert = state["alerts"].pop(key)
        if alert.get("notified_at") is not None:
            machine, kind = key.split(":", 1)
            outgoing.append((f"[fleet] {machine}: {kind} cleared",
                             "\n".join([f"was: {alert.get('text')}", f"checked {local(now)}"]), "default", ("ok",), None))
    if mode == "summary":
        active = [f"ALERT {key}: {state['alerts'][key]['text']}" for key in sorted(state["alerts"])]
        title = f"EvoDevo fleet {dt.datetime.fromtimestamp(now, IST).strftime('%Y-%m-%d')} (18:00 IST summary)"
        body = "\n".join([*lines, *(active or ["no alerts"]), f"as of {local(now)}"])
        outgoing.insert(0, (title, body, "default", ("bar_chart",), None))
    code = 0
    for title, body, priority, tags, key in outgoing:
        if fleet_topic is None or dry_run:
            out(f"{'DRY RUN' if dry_run else 'NOT POSTED (no FLEET_TOPIC secret)'} [{priority}] {title}\n  "
                + body.replace("\n", "\n  "))
            continue
        try:
            client.post(fleet_topic, title=title, body=body, priority=priority, tags=tags)
            out(f"posted [{priority}] {title}")
        except NET_ERRORS as exc:
            out(f"POST FAILED [{priority}] {title}: {type(exc).__name__}: {exc}")
            code = 1
            if key in state["alerts"]:  # not delivered: due again on the next run
                state["alerts"][key]["notified_at"] = state["alerts"][key].get("previous_notified_at")
    for alert in state["alerts"].values():
        alert.pop("previous_notified_at", None)
    if not outgoing:
        out("nothing to post: no alerts")
    state["last_run"] = {"at": now, "mode": mode, "posted": len(outgoing), "exit": code}
    if not dry_run:  # a dry run leaves the record as it was
        save_state(state_path, state)
    return code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("summary", "check"), required=True)
    parser.add_argument("--state", default=None, help="JSON state file (alert repeat times, last heartbeats)")
    parser.add_argument("--dry-run", action="store_true", help="print what would be posted; post nothing")
    parser.add_argument("--now", type=float, default=None, help="epoch seconds (tests)")
    args = parser.parse_args(argv)
    return run(args.mode, os.environ, now=args.now, state_path=args.state, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
