#!/usr/bin/env bash
# Stop an Amendment 3 campaign started by run_a3_campaign.sh. The scheduler is
# stopped by the existing stop_campaign.sh (SIGINT to its process group, grace
# period, TERM, KILL, leftover-process check); this wrapper also closes the
# campaign's own tmux session. The status and watchdog windows go first: the
# stop is deliberate, so the watchdog must not report it as a death.
set -euo pipefail

usage() {
  echo "Usage: scripts/campaign/stop_a3_campaign.sh --campaign-id ID [--output-root DIR] [--grace-s SEC]"
}

CAMPAIGN_ID=""
OUTPUT_ROOT="results/campaign"
GRACE_S=120
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --campaign-id|--campaign) CAMPAIGN_ID="${2:-}"; shift 2 ;;
    --output-root) OUTPUT_ROOT="${2:-}"; shift 2 ;;
    --grace-s) GRACE_S="${2:-}"; shift 2 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done
[[ "$CAMPAIGN_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { usage >&2; exit 2; }

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
tm() {  # EVODEVO_TMUX_SOCKET selects a private tmux server (tests), as in run_campaign.sh
  if [[ -n "${EVODEVO_TMUX_SOCKET:-}" ]]; then tmux -L "$EVODEVO_TMUX_SOCKET" "$@"; else tmux "$@"; fi
}
cd "$REPO_ROOT"

session_owned() {
  tm has-session -t "=$CAMPAIGN_ID" 2>/dev/null || return 1
  [[ "$(tm show-environment -t "=$CAMPAIGN_ID" EVODEVO_CAMPAIGN_ID 2>/dev/null || true)" == "EVODEVO_CAMPAIGN_ID=$CAMPAIGN_ID" ]]
}

if session_owned; then
  tm kill-window -t "=$CAMPAIGN_ID:status" 2>/dev/null || true
  tm kill-window -t "=$CAMPAIGN_ID:watchdog" 2>/dev/null || true
elif tm has-session -t "=$CAMPAIGN_ID" 2>/dev/null; then
  echo "Leaving tmux session $CAMPAIGN_ID intact: it was not started by run_a3_campaign.sh for this campaign" >&2
fi

status=0
scripts/campaign/stop_campaign.sh --campaign "$CAMPAIGN_ID" --output-root "$OUTPUT_ROOT" --grace-s "$GRACE_S" || status=$?

if session_owned; then
  tm kill-session -t "=$CAMPAIGN_ID"
fi
exit "$status"
