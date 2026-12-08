"""Launch refusal checks shared by `python -m evodevo.campaign` and
scripts/campaign/run_campaign.sh (which runs them via --check-only before it
creates the tmux session, so a refusal is printed where the operator sees
it, not inside a detached window).

Each check returns human-readable refusal reasons plus a record that the
scheduler writes into the manifest (`launch_checks`).
"""
from __future__ import annotations

import os

from . import localcfg
from .alerts import NO_NOTIFIER_MESSAGE, Notifier, load_local_config, notify_config_path
from .idle_gate import check_machine_idle
from .production import PROFILE as PRODUCTION_CPU_PROFILE, WORKER_CPUS, power_refusals


def notifier_status(config_path=None, *, a3=False) -> dict:
    path = notify_config_path(config_path)
    config = load_local_config(path)
    legacy = {key: config[key] for key in ("ntfy_topic_url", "shell_command") if key in config}
    notifier = Notifier(config if a3 else legacy)
    status = {"config_path": path, "configured": notifier.configured, "channels": notifier.channels}
    if not a3:
        return status
    try:
        settings = localcfg.normalize(config)
        localcfg.zone(settings)
        status.update({"machine_id": settings["machine_id"], "timezone": settings["timezone"]})
    except localcfg.LocalConfigError as exc:
        status["invalid"] = str(exc)
    return status


def notifier_refusals(args, status: dict) -> list:
    if status.get("invalid"):
        return [f"{status['config_path']}: {status['invalid']}"]
    if args.mode != "real" or status["configured"] or args.no_notify:
        return []
    channels = ("none of ntfy (server/topic), ntfy_topic_url or shell_command" if "machine_id" in status
                else "neither ntfy_topic_url nor shell_command")
    return [f"{NO_NOTIFIER_MESSAGE}: {status['config_path']} configures {channels}. "
            "Configure one (and prove delivery with `python -m evodevo.campaign.alerts "
            "--test`), or pass --no-notify explicitly."]


def mirror_check(args) -> tuple:
    if args.no_mirror:
        return [], {"no_mirror": True}
    from .mirror import check_mirror_location
    return check_mirror_location(args.output_root, args.mirror_dir,
                                 allow_same_disk=bool(getattr(args, "allow_same_disk_mirror", False)))


def uncapped_refusals(local_config, read_heat=None) -> list[str]:
    """OPS: why a campaign may not run without its power caps ([]: the heat governor can protect it)."""
    from . import localcfg
    from .alerts import load_local_config
    from .governor import default_heat_reader
    try:
        settings = localcfg.governor_settings(load_local_config(local_config))
    except Exception as exc:  # noqa: BLE001 -- unreadable: no governor to rely on
        return [f"without power caps the heat governor is needed; campaign.local.yaml: {type(exc).__name__}: {exc}"]
    if not settings["enabled"]:
        return ["without power caps the heat governor must be on (governor.enabled is false)"]
    reading = (read_heat or default_heat_reader(settings))() or {}
    if not reading.get("available") or reading.get("temperature_c") is None:
        return [f"without power caps a CPU temperature is needed ({reading.get('reason') or 'no reading'})"]
    return []


def launch_refusals(args, *, a3=False):
    """-> (refusals, record). Empty refusals means the launch may proceed."""
    # Keep the no-argument call shape for existing integrations while an
    # explicit CLI selection routes to the requested local config.
    local_config = getattr(args, "local_config", None)
    if a3:
        notifier = notifier_status(local_config, a3=True)
    else:
        notifier = notifier_status(local_config) if local_config else notifier_status()
    refusals = notifier_refusals(args, notifier)
    mirror_refusals, mirror_record = mirror_check(args)
    refusals += mirror_refusals
    if args.mode == "validation":
        idle_refusals, idle_record = check_machine_idle()
        refusals += idle_refusals
    else:
        idle_record = {"required": False}
    power_record = {"required": bool(getattr(args, "production_power", False))}
    if power_record["required"]:
        if getattr(args, "cpu_profile", None) != PRODUCTION_CPU_PROFILE:
            refusals.append(f"production launch requires CPU profile {PRODUCTION_CPU_PROFILE!r}")
        if getattr(args, "workers", None) != len(WORKER_CPUS):
            refusals.append(f"production launch requires exactly {len(WORKER_CPUS)} workers")
        power_more, observed_power = power_refusals()
        if power_more and getattr(args, "without_power_caps", False):
            # OPS: auto-resume without root (scheduler.main allows the option only there). The heat governor
            # is then the only protection, so it must be on and must have a temperature.
            power_record["waived"] = power_more
            power_more = uncapped_refusals(local_config)
        refusals += power_more
        power_record.update(observed_power)
    record = {"notifier": notifier, "no_notify": bool(args.no_notify), "mode": args.mode,
              "mirror": mirror_record,
              "machine_idle": idle_record,
              "production_power": power_record,
              # set by run_campaign.sh: "systemd-inhibit" when the sleep/idle/lid lock is held
              "sleep_inhibitor": os.environ.get("EVODEVO_SLEEP_INHIBITOR", "none")}
    return refusals, record
