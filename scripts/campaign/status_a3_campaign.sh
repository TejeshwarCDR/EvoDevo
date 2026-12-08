#!/usr/bin/env bash
# Status of an Amendment 3 campaign: the existing dashboard (status_campaign.sh)
# plus the scheduler heartbeat and the latest notification events. --watch SEC
# refreshes until interrupted (the launcher's "status" window uses 30 s).
set -euo pipefail

usage() {
  echo "Usage: scripts/campaign/status_a3_campaign.sh --campaign-id ID [--output-root DIR] [--watch SEC] [--json]"
}

CAMPAIGN_ID=""
OUTPUT_ROOT="results/campaign"
WATCH=0
JSON=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --campaign-id|--campaign) CAMPAIGN_ID="${2:-}"; shift 2 ;;
    --output-root) OUTPUT_ROOT="${2:-}"; shift 2 ;;
    --watch) WATCH="${2:-}"; shift 2 ;;
    --json) JSON=1; shift ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done
[[ "$CAMPAIGN_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { usage >&2; exit 2; }
[[ "$WATCH" =~ ^[0-9]+$ ]] || { echo "--watch needs whole seconds" >&2; exit 2; }

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"
PY="${EVODEVO_CAMPAIGN_PYTHON:-.venv/bin/python}"
RUN_DIR="$OUTPUT_ROOT/$CAMPAIGN_ID"

if [[ "$JSON" -eq 1 ]]; then
  exec "$PY" -m evodevo.campaign.a3_launch status --json --campaign-id "$CAMPAIGN_ID" --output-root "$OUTPUT_ROOT"
fi

show() {
  if [[ ! -f "$RUN_DIR/manifest.json" ]]; then
    echo "Campaign $CAMPAIGN_ID: no manifest yet in $RUN_DIR (scheduler starting?)"
    return 0
  fi
  scripts/campaign/status_campaign.sh --campaign "$CAMPAIGN_ID" --output-root "$OUTPUT_ROOT" || true
  "$PY" - "$RUN_DIR" <<'EOF' || true
import json, os, sys, time
root = sys.argv[1]
try:
    beat = json.load(open(os.path.join(root, "heartbeat.json")))
    print(f"Heartbeat: {time.time() - beat['ts']:.0f} s ago ({beat.get('state')}, machine {beat.get('machine_id')}, "
          f"pid {beat.get('pid')}, in flight {beat.get('inflight')})")
except (OSError, ValueError, KeyError):
    print("Heartbeat: none yet")
rows = []
try:
    with open(os.path.join(root, "events.jsonl"), encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip() and '"title"' in line][-5:]
except (OSError, ValueError):
    pass
for row in rows:
    print(f"  {time.strftime('%m-%d %H:%M', time.localtime(row['ts']))} [{row['priority']}] {row['title']}")
EOF
}

if [[ "$WATCH" -eq 0 ]]; then
  show
  exit 0
fi
while true; do
  if [[ -t 1 ]]; then printf '\033[H\033[J'; fi
  show
  sleep "$WATCH"
done
