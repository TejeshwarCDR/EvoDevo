"""F7: what the six desktop shortcuts and the "EvoDevo autoresume" task run.

    python scripts/win/evodevo_actions.py ACTION [--output-root DIR] [--log FILE] [--watch SEC]

Actions (each applies to every unfinished Amendment 3 campaign on this machine,
so the owner never has to know a campaign ID):

    status            plain-English state of every campaign, then the ctl details;
                      --watch SEC refreshes it (the "EvoDevo Status" shortcut uses 30)
    freeze            "EvoDevo Freeze": pause every training (nothing is lost) until Resume
    resume            "EvoDevo Resume": end a freeze and light mode; relaunch a campaign
                      that is not running; after "Stop for OA" it does what
                      resume-after-oa does
    light             "EvoDevo Light mode": half the workers until Resume
    stop-oa           "EvoDevo Stop for OA or shutdown": stop everything, end the sensor
                      task, print "SAFE FOR OA" only when no EvoDevo process is left
    resume-after-oa   "EvoDevo Resume after OA": start the sensor task, relaunch
    autoresume        the scheduled task (at logon and every 30 min): python -m
                      evodevo.campaign.ctl autoresume; with --log, all output goes to
                      that file (the task runs pythonw.exe, which has no console)
    backup            F10: "EvoDevo Backup now" and the "EvoDevo backup" task (daily
                      19:00): python -m evodevo.campaign.ctl backup (copies the results
                      to campaign.local.yaml backup_dir; never deletes; never touches a
                      campaign)
    check-env         compare `pip list --format=freeze` with scripts/win/requirements-windows.txt
                      plus torch and evogym from evodevo.campaign.amend2.RECORDED_VERSIONS

Exit status: 0 done (or nothing to do), 1 something failed, 2 refused (the
words above say why). Standard library only, like ctl: it imports nothing that
can change a result, and every change goes through ctl, which records who,
when and why (AMENDMENT_3_1 section 6).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

MANIFEST = REPO_ROOT / "scripts" / "win" / "requirements-windows.txt"
LOG_LIMIT_BYTES = 1_000_000
ACTIONS = ("status", "freeze", "resume", "light", "stop-oa", "resume-after-oa", "autoresume", "backup", "check-env")
BACKUP_REASON = {"task": "EvoDevo backup task (daily 19:00)", "shortcut": "EvoDevo Backup now shortcut"}
SHORTCUT_REASON = {"freeze": "EvoDevo Freeze shortcut", "resume": "EvoDevo Resume shortcut",
                   "light": "EvoDevo Light mode shortcut", "stop-oa": "EvoDevo Stop for OA or shutdown shortcut",
                   "resume-after-oa": "EvoDevo Resume after OA shortcut"}

PLAIN_STATE = {
    "RUNNING": "RUNNING - working normally",
    "FROZEN": "PAUSED (Freeze) - nothing is lost; press 'EvoDevo Resume' to continue",
    "DRAINED_BY_OWNER": "FINISHING (drain) - it stops by itself when the running trainings are done",
    "STOPPED_BY_OWNER": "STOPPED - press 'EvoDevo Resume' to start it again",
    "STOPPED_OA": "STOPPED FOR OA - press 'EvoDevo Resume after OA' when you are done",
    "CRASHED": "CRASHED - it restarts by itself within 30 minutes (or press 'EvoDevo Resume')",
}


# --- campaigns ----------------------------------------------------------------------------------------

def _ctl():
    from evodevo.campaign import ctl
    return ctl


def unfinished(output_root: str):
    ctl = _ctl()
    return [c for c in ctl.a3_campaigns(ctl.output_root(output_root)) if c.status not in ctl.TERMINAL or ctl.later_work(c)]


def plain_line(campaign) -> str:
    from evodevo.campaign import intent as intent_mod
    ctl = _ctl()
    record = intent_mod.read(campaign.dir)
    intent = (record or {}).get("intent") or "RUNNING"
    pid = ctl.scheduler_pid(campaign)
    words = PLAIN_STATE.get(intent, intent)
    if intent in ("RUNNING", "FROZEN") and not pid:
        words += " (its program is not running right now; it restarts by itself within 30 minutes)"
    if record and record.get("worker_cap") and intent == "RUNNING":
        words += f"; LIGHT MODE ({record['worker_cap']} worker(s))"
    state = intent_mod.read_control_state(campaign.dir) or {}
    reasons = [r for r in (state.get("reasons") or ()) if r != "owner"]
    if pid and reasons:
        words += "; paused or slowed by itself for: " + ", ".join(reasons)
    return f"{campaign.id}: {words}"


def run_ctl(argv) -> int:
    ctl = _ctl()
    print(f"> ctl {' '.join(argv)}", flush=True)
    code = ctl.main(list(argv))
    sys.stdout.flush()
    return code


def _common(args, campaign=None, reason=True):
    out = ["--output-root", args.output_root]
    if campaign is not None:
        out += ["--campaign-id", campaign.id]
    if reason and args.action in SHORTCUT_REASON:
        out += ["--reason", SHORTCUT_REASON[args.action]]
    return out


def each(args, verb, extra=(), campaigns=None) -> int:
    campaigns = unfinished(args.output_root) if campaigns is None else campaigns
    if not campaigns:
        print("Nothing to do: no unfinished EvoDevo campaign on this laptop.")
        return 0
    code = 0
    for campaign in campaigns:
        result = run_ctl([verb, *_common(args, campaign), *extra])
        code = max(code, result)
    return code


# --- actions --------------------------------------------------------------------------------------------

def action_status(args) -> int:
    while True:
        campaigns = unfinished(args.output_root)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"EvoDevo status at {stamp}")
        print("=" * 72)
        if not campaigns:
            print("No unfinished EvoDevo campaign on this laptop.")
        for campaign in campaigns:
            print(plain_line(campaign))
        print("=" * 72)
        for campaign in campaigns:
            print()
            run_ctl(["status", *_common(args, campaign, reason=False)])
        if not args.watch:
            return 0
        print(f"\n(refreshes every {args.watch} s; close this window when you are done - closing it changes nothing)")
        sys.stdout.flush()
        time.sleep(args.watch)
        print("\n" * 2)


def action_freeze(args) -> int:
    return each(args, "freeze")


def action_light(args) -> int:
    return each(args, "light")


def owner_can_resume(record, campaign, args) -> bool:
    from evodevo.campaign import intent as intent_mod
    ctl = _ctl()
    local = intent_mod.who("ctl").rsplit(" (", 1)[0].casefold()
    actor = str(record.get("set_by") or "")
    owner = ctl.load_config(ctl.local_config_path(args, campaign)).get("owner")
    if actor.casefold() == intent_mod.who("autoresume").casefold():
        return True
    if actor.rsplit(" (", 1)[0].casefold() != local or not actor.endswith(" (ctl)"):
        return False
    return (record.get("reason") in SHORTCUT_REASON.values()
            or bool(owner and local.split("@", 1)[0] == str(owner).casefold()))


def action_resume(args) -> int:
    """Back to normal: after Stop for OA it is resume-after-oa; otherwise resume, then normal."""
    from evodevo.campaign import intent as intent_mod
    campaigns = unfinished(args.output_root)
    if not campaigns:
        print("Nothing to do: no unfinished EvoDevo campaign on this laptop.")
        return 0
    stopped_oa = [c for c in campaigns if not c.manifest.get("cpu_timeout_pending")
                  and (intent_mod.read(c.dir) or {}).get("intent") == intent_mod.STOPPED_OA]
    code = 0
    if stopped_oa:
        print("A campaign was stopped for an OA: doing what 'EvoDevo Resume after OA' does.")
        code = run_ctl(["resume-after-oa", *_common(args)])
    for campaign in campaigns:
        if campaign in stopped_oa:
            continue
        record = intent_mod.read(campaign.dir) or {}
        if record.get("intent") in (intent_mod.RUNNING, None) and record.get("worker_cap") is None \
                and _ctl().scheduler_pid(campaign):
            # Already running normally: say so, and send no "(no change)" notification.
            print(f"{campaign.id}: already running normally; nothing to do.")
            continue
        if record.get("intent") == intent_mod.DRAINED_BY_OWNER:
            print(f"{campaign.id}: it was told to finish and stop (drain); left alone. "
                  "Ask Tejeshwar before starting it again.")
            continue
        if campaign.manifest.get("cpu_timeout_pending"):
            print(f"{campaign.id}: stopped at a CPU-time limit. Ask Tejeshwar before starting it again.")
            continue
        if record.get("intent") == intent_mod.STOPPED_BY_OWNER and not owner_can_resume(record, campaign, args):
            # F8b (S14): a stop made with ctl (Tejeshwar, or a stop signal) had a reason; one click must not undo it.
            print(f"{campaign.id}: it was stopped by {record.get('set_by') or 'someone'} "
                  f"({record.get('reason') or 'no reason given'}); left alone. Ask Tejeshwar before starting it again.")
            continue
        result = run_ctl(["resume", *_common(args, campaign)])
        code = max(code, result)
        if result == 0 and record.get("worker_cap") is not None:
            code = max(code, run_ctl(["normal", *_common(args, campaign)]))
    return code


def action_stop_oa(args) -> int:
    code = run_ctl(["stop-oa", *_common(args)])
    print()
    if code == 0:
        print("*" * 60)
        print("*  SAFE FOR OA: no EvoDevo program is running.            *")
        print("*  You may start the OA or shut down the laptop.          *")
        print("*  Afterwards press 'EvoDevo Resume after OA'.            *")
        print("*" * 60)
    else:
        print("!" * 60)
        print("!  NOT SAFE FOR OA: something is still running.            !")
        print("!  Press this shortcut once more. If it still says NOT     !")
        print("!  SAFE, restart the laptop, then press 'EvoDevo Stop for   !")
        print("!  OA or shutdown' once more, and call Tejeshwar.          !")
        print("!" * 60)
    return code


def action_resume_after_oa(args) -> int:
    return run_ctl(["resume-after-oa", *_common(args)])


def action_autoresume(args) -> int:
    print(f"--- autoresume at {time.strftime('%Y-%m-%d %H:%M:%S')} (pid {os.getpid()})", flush=True)
    return run_ctl(["autoresume", "--output-root", args.output_root])


def action_backup(args) -> int:
    """F10: copy the results to backup_dir. The task passes --log (pythonw has no console)."""
    print(f"--- backup at {time.strftime('%Y-%m-%d %H:%M:%S')} (pid {os.getpid()})", flush=True)
    reason = BACKUP_REASON["task" if args.log else "shortcut"]
    code = run_ctl(["backup", "--reason", reason])
    print()
    if code == 0:
        print("BACKUP DONE: the results are copied to the backup folder.")
    elif code == 2:
        print("BACKUP NOT RUN: the lines above say why. The campaign is not affected.")
    else:
        print("BACKUP FAILED: the lines above say why. The campaign is not affected; it keeps running.")
    return code


# --- environment check ------------------------------------------------------------------------------

def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_manifest(path=MANIFEST) -> dict:
    """{normalized name: (name, version)} of the pinned list plus torch and evogym (RECORDED_VERSIONS)."""
    wanted = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        name, _, version = line.partition("==")
        if not version:
            raise ValueError(f"{path}: {raw!r} is not an exact pin")
        wanted[_norm(name)] = (name, version)
    from evodevo.campaign.amend2 import RECORDED_VERSIONS
    for name in ("torch", "evogym"):
        wanted[_norm(name)] = (name, RECORDED_VERSIONS[name])
    return wanted


def parse_freeze(text: str) -> dict:
    found = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "==" in line:
            name, _, version = line.partition("==")
        elif " @ " in line:
            name, version = line.split(" @ ", 1)[0], "(direct reference)"
        else:
            name, version = line, "?"
        found[_norm(name)] = (name.strip(), version.strip())
    return found


def compare(wanted: dict, found: dict) -> list:
    problems = []
    for key, (name, version) in sorted(wanted.items()):
        if key not in found:
            problems.append(f"missing: {name}=={version}")
        elif found[key][1] != version:
            problems.append(f"wrong version: {name} is {found[key][1]}, the lab has {version}")
    for key, (name, version) in sorted(found.items()):
        if key not in wanted:
            problems.append(f"not in the lab manifest: {name}=={version}")
    return problems


def action_check_env(args) -> int:
    python = args.python or sys.executable
    result = subprocess.run([python, "-m", "pip", "list", "--format=freeze", "--disable-pip-version-check"],
                            capture_output=True, text=True)
    if result.returncode != 0:
        print(f"check-env: pip list failed: {result.stderr.strip()}")
        return 1
    wanted = read_manifest(args.manifest)
    problems = compare(wanted, parse_freeze(result.stdout))
    if problems:
        print(f"check-env: FAIL - {len(problems)} difference(s) from {Path(args.manifest).name} + RECORDED_VERSIONS:")
        for line in problems:
            print(f"  {line}")
        return 1
    print(f"check-env: PASS - {len(wanted)} packages exactly as the lab manifest")
    return 0


# --- logging for pythonw (no console) --------------------------------------------------------------

@contextlib.contextmanager
def logged(path):
    if not path:
        yield
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_size > LOG_LIMIT_BYTES:
            os.replace(path, path.with_suffix(path.suffix + ".1"))
    except OSError:
        pass
    with open(path, "a", encoding="utf-8") as handle:
        old = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = handle
        try:
            yield
        except BaseException as exc:  # noqa: BLE001 -- the task has no console: record everything
            import traceback
            traceback.print_exc(file=handle)
            raise SystemExit(1) from exc
        finally:
            sys.stdout, sys.stderr = old


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="evodevo_actions.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("--output-root", default="results/campaign")
    parser.add_argument("--log", help="append all output to this file (the scheduled task)")
    parser.add_argument("--watch", type=int, default=0, help="status: refresh every SEC seconds")
    parser.add_argument("--manifest", default=str(MANIFEST), help="check-env: the pinned list")
    parser.add_argument("--python", help="check-env: the Python to check (default: this one)")
    args = parser.parse_args(argv)
    os.chdir(REPO_ROOT)
    handler = globals()["action_" + args.action.replace("-", "_")]
    with logged(args.log):
        if sys.stdout is None:  # pythonw without --log: keep print() harmless
            sys.stdout = sys.stderr = io.StringIO()
        return handler(args)


if __name__ == "__main__":
    sys.exit(main())
