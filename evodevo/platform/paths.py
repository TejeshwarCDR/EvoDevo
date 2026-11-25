"""Where a campaign's state, heartbeat and log files live (Amendment 3, F2). Stdlib only.

The names are the ones the scheduler, the event stream and the watchdog
already use; this module only gathers them in one place. Launcher logs (the
scheduler's and the watchdog's console output when they run detached, as on
Windows) go under ``results/a3/logs/<campaign id>/`` in the repository,
whatever the current directory.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MANIFEST = "manifest.json"
HEARTBEAT = "heartbeat.json"
PROGRESS = "progress.json"
EVENTS = "events.jsonl"
ALERTS = "alerts.jsonl"
DISPATCH_STATUS = "dispatch_status.json"
JOURNAL = "journal.jsonl"
SCHEDULER_PGID = "scheduler.pgid"
STOP_REQUEST = "stop.request"
TRANSCRIPT = "transcript.log"

REPO_ROOT = Path(__file__).resolve().parents[2]
LOG_ROOT = Path("results") / "a3" / "logs"


@dataclass(frozen=True)
class CampaignFiles:
    root: Path

    @classmethod
    def at(cls, output_root, campaign_id: str) -> "CampaignFiles":
        return cls(Path(output_root) / campaign_id)

    @property
    def manifest(self) -> Path:
        return self.root / MANIFEST

    @property
    def heartbeat(self) -> Path:
        return self.root / HEARTBEAT

    @property
    def progress(self) -> Path:
        return self.root / PROGRESS

    @property
    def events(self) -> Path:
        return self.root / EVENTS

    @property
    def dispatch_status(self) -> Path:
        return self.root / DISPATCH_STATUS

    @property
    def scheduler_pgid(self) -> Path:
        return self.root / SCHEDULER_PGID

    @property
    def stop_request(self) -> Path:
        return self.root / STOP_REQUEST


def log_dir(campaign_id: str, repo_root=None) -> Path:
    return Path(REPO_ROOT if repo_root is None else repo_root) / LOG_ROOT / campaign_id


def scheduler_log(campaign_id: str, repo_root=None) -> Path:
    return log_dir(campaign_id, repo_root) / "scheduler.log"


def watchdog_log(campaign_id: str, repo_root=None) -> Path:
    return log_dir(campaign_id, repo_root) / "watchdog.log"


def launch_record(campaign_id: str, repo_root=None) -> Path:
    return log_dir(campaign_id, repo_root) / "launch.json"
