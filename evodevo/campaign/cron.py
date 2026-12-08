"""OPS: ``ctl install-autoresume``, the Linux (and WSL) counterpart of the Windows "EvoDevo autoresume" task.

Two entries in the invoking user's crontab run ``ctl autoresume`` at boot and every
30 minutes; the decision to relaunch is ctl's own (an owner's stop, freeze or drain is
never undone). They stand between two marker lines: installing again replaces only
that block (so a second clone takes over from the first), ``--uninstall`` removes it, and
every other line of the crontab keeps its bytes. A crontab that cannot be read is never
written. No secret goes into the crontab: an ntfy token must be in campaign.local.yaml,
because cron does not see EVODEVO_NTFY_TOKEN.

Output goes to ``results/a3/logs/_machine/autoresume.log``.
"""
from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

BEGIN = "# BEGIN EvoDevo autoresume (written by: ctl install-autoresume; --uninstall removes it)"
END = "# END EvoDevo autoresume"
BOOT_DELAY_S = 120  # disks, network and the clock
PATH = "/usr/local/bin:/usr/bin:/bin"


class CronError(RuntimeError):
    """The crontab cannot be read, understood or written; it was left as it is."""


def read_crontab(run=subprocess.run) -> str:
    try:
        result = run(["crontab", "-l"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CronError(f"crontab is not available ({type(exc).__name__}: {exc}); install cron first") from exc
    if result.returncode == 0:
        return result.stdout
    if "no crontab for" in (result.stderr or "").lower():
        return ""
    raise CronError(f"crontab -l failed (exit {result.returncode}): {(result.stderr or '').strip()}")


def write_crontab(text: str, run=subprocess.run) -> None:
    result = run(["crontab", "-"], input=text, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise CronError(f"crontab refused the new table (exit {result.returncode}): {(result.stderr or '').strip()}")


def without_block(text: str) -> str:
    """``text`` without our block; every other line unchanged."""
    out, inside = [], False
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if stripped == BEGIN:
            if inside:
                raise CronError("the crontab has two BEGIN EvoDevo lines in a row; edit it by hand (crontab -e)")
            inside = True
        elif stripped == END and inside:
            inside = False
        elif not inside:
            out.append(line)
    if inside:
        raise CronError("the crontab has a BEGIN EvoDevo line without its END line; edit it by hand (crontab -e)")
    return "".join(out)


def command(repo, python, output_root, local_config, log) -> str:
    """The shell command of both entries."""
    argv = [str(python), "-m", "evodevo.campaign.ctl", "autoresume", "--cron", "--output-root", str(output_root)]
    if local_config:
        argv += ["--local-config", str(local_config)]
    text = f"cd {shlex.quote(str(repo))} && PATH={PATH} {shlex.join(argv)} >> {shlex.quote(str(log))} 2>&1"
    if "\n" in text or "\r" in text:
        raise CronError("a path with a line break cannot go into a crontab")
    return text.replace("%", "\\%")  # an unescaped % ends a cron command


def block(command_text: str) -> str:
    return "\n".join([BEGIN, f"@reboot sleep {BOOT_DELAY_S} && {command_text}", f"*/30 * * * * {command_text}", END]) + "\n"


def daemon_note(run=subprocess.run) -> str | None:
    """A warning when no cron daemon runs (a WSL distribution without systemd), else None."""
    for name in ("cron", "crond"):
        try:
            if run(["pgrep", "-x", name], capture_output=True, text=True, timeout=10).returncode == 0:
                return None
        except (OSError, subprocess.SubprocessError):
            return None  # cannot tell
    return ("WARNING: no cron daemon is running, so nothing will happen yet. Start it: sudo systemctl enable --now cron "
            "(under WSL first set [boot] systemd=true in /etc/wsl.conf and run wsl --shutdown)")


def install(*, repo, python, output_root, local_config=None, log, uninstall=False, out=print, run=subprocess.run) -> int:
    before = read_crontab(run)
    rest = without_block(before)
    if uninstall:
        if rest == before:
            out("auto-resume is not installed in this crontab; nothing changed")
        else:
            write_crontab(rest, run)
            out("removed the auto-resume entries from this user's crontab")
        return 0
    if rest and not rest.endswith("\n"):
        rest += "\n"
    wanted = rest + block(command(repo, python, output_root, local_config, log))
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    if wanted == before:
        out("auto-resume is already installed; nothing changed")
    else:
        write_crontab(wanted, run)
        if read_crontab(run) != wanted:
            raise CronError("the crontab does not read back as it was written; check it with crontab -l")
        out("installed auto-resume in this user's crontab (at boot and every 30 min):")
    out(block(command(repo, python, output_root, local_config, log)).rstrip("\n"))
    out(f"log: {log}")
    if os.environ.get("EVODEVO_NTFY_TOKEN"):
        out("note: cron does not see EVODEVO_NTFY_TOKEN; put the token into campaign.local.yaml (ntfy: {token: ...}) "
            "or auto-resume's messages go out without it")
    note = daemon_note(run)
    if note:
        out(note)
    return 0
