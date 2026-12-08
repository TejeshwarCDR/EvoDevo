#!/usr/bin/env bash
# Amendment 3 (I5) portable campaign launcher: one tmux session named after the
# campaign ID, with windows "scheduler", "watchdog" and "status" (refreshed
# every 30 s). Works with macOS bash 3.2.
#
# Profiles
#   lab    the production machine, exactly as run_production_campaign.sh: sudo,
#          the root-held power caps (turbo, P-cores 0-15 at 4200 MHz, PL1 125 W,
#          PL2 160 W), the thermal-validated P8+E10 pinning, 18 workers.
#   wsl    Ubuntu under WSL2 (detected; --profile may be left out or say linux): no power
#          caps, no sudo, never pinned (WSL does not show the real cores), one thread per
#          worker, workers from campaign.local.yaml (workers:), else logical CPUs minus 2.
#   linux  no power caps; pinning off unless --pin; one thread per worker.
#   macos  no pinning; the scheduler runs under `caffeinate -dimsu`.
# Every worker runs one thread: python -m evodevo.campaign pins thread limits to
# 1 before numpy/torch load (configure_threading), on every profile.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/campaign/run_a3_campaign.sh --profile lab|wsl|linux|macos --campaign-id ID
         --config YAML --local-config FILE [--workers N] [--mirror-dir DIR] [--dry-run]
         [--output-root DIR] [--pin] [--resume] [--grace-s SEC] [--rehearsal]

  --profile P      under WSL it may be left out
  --workers N      default: lab 18 (fixed); wsl: workers: in the local config, else logical CPUs
                   minus 2; others physical cores minus 2
  --mirror-dir DIR mirror copy after every unit (default: no mirror)
  --dry-run        print the launch checklist, ending in "LAUNCH CHECKS: PASS|FAIL";
                   starts nothing, writes nothing (sends one ntfy test message)
  --pin            linux only: pin workers (cpu profile "standard")
  --resume         resume campaign ID instead of starting it
  --rehearsal      tiny-budget rehearsal: the config must come from `amend3 derive --rehearsal`
                   (decision record labelled REHEARSAL); artifacts are stamped REHEARSAL - NOT A RESULT
  --without-power-caps
                   lab with --resume only, without sudo: what auto-resume uses when it has no root. The
                   scheduler refuses it unless the heat governor is on and reads a temperature
The lab profile must be run with sudo (as user ubuntu), like run_production_campaign.sh.
Stop: scripts/campaign/stop_a3_campaign.sh --campaign-id ID
Status: scripts/campaign/status_a3_campaign.sh --campaign-id ID
EOF
}

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
tm() {  # EVODEVO_TMUX_SOCKET selects a private tmux server (tests), as in run_campaign.sh
  if [[ -n "${EVODEVO_TMUX_SOCKET:-}" ]]; then tmux -L "$EVODEVO_TMUX_SOCKET" "$@"; else tmux "$@"; fi
}
cd "$REPO_ROOT"
ORIG_ARGS=("$@")
PROFILE=""
CAMPAIGN_ID=""
CONFIG=""
LOCAL_CONFIG=""
WORKERS=""
MIRROR_DIR=""
OUTPUT_ROOT="results/campaign"
GRACE_S=120
DRY_RUN=0
RESUME=0
REHEARSAL=0
PIN=0
NOCAPS=0
CAPPED=0
PY="${EVODEVO_CAMPAIGN_PYTHON:-.venv/bin/python}"

die() { echo "error: $*" >&2; exit 2; }
need() { [[ $# -ge 2 && -n "$2" ]] || die "$1 needs a value"; }
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --profile) need "$@"; PROFILE="$2"; shift 2 ;;
    --campaign-id) need "$@"; CAMPAIGN_ID="$2"; shift 2 ;;
    --config) need "$@"; CONFIG="$2"; shift 2 ;;
    --local-config) need "$@"; LOCAL_CONFIG="$2"; shift 2 ;;
    --workers) need "$@"; WORKERS="$2"; shift 2 ;;
    --mirror-dir) need "$@"; MIRROR_DIR="$2"; shift 2 ;;
    --output-root) need "$@"; OUTPUT_ROOT="$2"; shift 2 ;;
    --grace-s) need "$@"; GRACE_S="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --resume) RESUME=1; shift ;;
    --rehearsal) REHEARSAL=1; shift ;;
    --pin) PIN=1; shift ;;
    --without-power-caps) NOCAPS=1; shift ;;
    --_capped) CAPPED=1; shift ;;  # internal: the lab profile re-entered under the power-cap supervisor
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

# EVODEVO_OSRELEASE_FILE: tests only.
if grep -qi microsoft "${EVODEVO_OSRELEASE_FILE:-/proc/sys/kernel/osrelease}" 2>/dev/null; then
  case "$PROFILE" in
    ""|linux) echo "WSL detected: profile wsl." >&2; PROFILE=wsl ;;
    wsl) ;;
    *) die "this is WSL; use --profile wsl (or none), not $PROFILE" ;;
  esac
fi
case "$PROFILE" in lab|wsl|linux|macos) ;; *) die "--profile must be one of lab, wsl, linux, macos" ;; esac
[[ -n "$CAMPAIGN_ID" ]] || die "--campaign-id is required"
[[ "$CAMPAIGN_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "campaign ID may hold only letters, digits, '.', '_' and '-'"
[[ -n "$CONFIG" && -f "$CONFIG" ]] || die "--config FILE is required and must exist"
[[ -n "$LOCAL_CONFIG" && -f "$LOCAL_CONFIG" ]] || die "--local-config FILE is required and must exist"
[[ "$GRACE_S" =~ ^[0-9]+$ ]] || die "--grace-s must be a whole number of seconds"
LOCAL_CONFIG="$(cd "$(dirname "$LOCAL_CONFIG")" && pwd)/$(basename "$LOCAL_CONFIG")"

if [[ "$PROFILE" == lab ]]; then
  [[ -z "$WORKERS" || "$WORKERS" == 18 ]] || die "the lab profile runs exactly 18 workers (production contract)"
  [[ "$PIN" -eq 0 ]] || die "--pin is for linux; the lab profile always uses the thermal-validated pinning"
  if [[ "$NOCAPS" -eq 1 ]]; then
    [[ "$RESUME" -eq 1 ]] || die "--without-power-caps is only for --resume"
    (( EUID != 0 )) || die "--without-power-caps is for a resume without root; with root, leave it out"
  elif [[ "$CAPPED" -eq 0 ]]; then
    # Same gate and controls as run_production_campaign.sh.
    (( EUID == 0 )) || die "the lab profile needs root for the power caps; use sudo"
    [[ -n "${SUDO_USER:-}" ]] || die "invoke through sudo so the campaign runs as its owner"
    [[ "$SUDO_USER" == ubuntu ]] || die "the production campaign must run as ubuntu (sudo invoker is $SUDO_USER)"
    unset EVODEVO_POWER_CONTROL_TEST_ROOT EVODEVO_ALLOW_UNPRIVILEGED_POWER_TEST
    unset EVODEVO_POWER_CONTROL_TRACE EVODEVO_CAMPAIGN_PYTHON
    unset EVODEVO_SCHEDULER_START_TIMEOUT_S EVODEVO_TMUX_SOCKET TMUX TMUX_TMPDIR
    exec scripts/campaign/with_cpu_power_cap.sh \
      --turbo --p-max-mhz 4200 --p-cpus 0-15 --pl1-w 125 --pl2-w 160 \
      --run-as-user "$SUDO_USER" -- \
      env -u TMUX -u TMUX_TMPDIR -u EVODEVO_TMUX_SOCKET scripts/campaign/run_a3_campaign.sh --_capped "${ORIG_ARGS[@]}"
  fi
  WORKERS=18
  CPU_PROFILE=thermal-validated
else
  [[ "$CAPPED" -eq 0 ]] || die "--_capped is internal to the lab profile"
  [[ "$NOCAPS" -eq 0 ]] || die "--without-power-caps is for the lab profile"
  if [[ "$PROFILE" == macos && "$PIN" -eq 1 ]]; then die "macOS cannot pin CPUs"; fi
  if [[ "$PROFILE" == wsl && "$PIN" -eq 1 ]]; then die "--pin is for linux; WSL does not show the real cores"; fi
  CPU_PROFILE=unpinned
  if [[ "$PIN" -eq 1 ]]; then CPU_PROFILE=standard; fi
  if [[ -z "$WORKERS" ]]; then
    WORKERS="$("$PY" -m evodevo.campaign.a3_launch defaults --profile "$PROFILE" --local-config "$LOCAL_CONFIG")"
  fi
fi
[[ "$WORKERS" =~ ^[1-9][0-9]*$ ]] || die "--workers must be a positive integer"

if [[ "$DRY_RUN" -eq 1 ]]; then
  CHECK=(env PYTHONDONTWRITEBYTECODE=1 "$PY" -m evodevo.campaign.a3_launch checklist --profile "$PROFILE"
         --campaign-id "$CAMPAIGN_ID" --config "$CONFIG" --local-config "$LOCAL_CONFIG" --workers "$WORKERS"
         --cpu-profile "$CPU_PROFILE" --output-root "$OUTPUT_ROOT" --python "$PY")
  if [[ -n "$MIRROR_DIR" ]]; then CHECK+=(--mirror-dir "$MIRROR_DIR"); fi
  if [[ "$RESUME" -eq 1 ]]; then CHECK+=(--resume); fi
  if [[ "$REHEARSAL" -eq 1 ]]; then CHECK+=(--rehearsal); fi
  exec "${CHECK[@]}"
fi

if tm has-session -t "=$CAMPAIGN_ID" 2>/dev/null; then
  echo "A tmux session named $CAMPAIGN_ID already exists; nothing was started." >&2
  echo "Status: scripts/campaign/status_a3_campaign.sh --campaign-id $CAMPAIGN_ID" >&2
  exit 1
fi

SCHED=("$PY" -m evodevo.campaign --config "$CONFIG" --output-root "$OUTPUT_ROOT" --workers "$WORKERS"
       --cpu-profile "$CPU_PROFILE" --mode real --grace-s "$GRACE_S" --local-config "$LOCAL_CONFIG")
if [[ "$RESUME" -eq 1 ]]; then SCHED+=(--resume "$CAMPAIGN_ID"); else SCHED+=(--campaign-id "$CAMPAIGN_ID"); fi
if [[ -n "$MIRROR_DIR" ]]; then SCHED+=(--mirror-dir "$MIRROR_DIR"); else SCHED+=(--no-mirror); fi
if [[ "$REHEARSAL" -eq 1 ]]; then SCHED+=(--rehearsal); fi
if [[ "$NOCAPS" -eq 1 ]]; then SCHED+=(--without-power-caps); fi
# Every refusal (dirty tree, notifier, config hash on resume, power state on
# the lab) is decided in Python before any tmux session exists.
if ! env "EVODEVO_NOTIFY_CONFIG=$LOCAL_CONFIG" "${SCHED[@]}" --check-only; then
  echo "Launch refused; nothing was started." >&2
  exit 1
fi

RUN_DIR="$OUTPUT_ROOT/$CAMPAIGN_ID"
mkdir -p "$RUN_DIR"
RUN_DIR="$(cd "$RUN_DIR" && pwd)"
rm -f "$RUN_DIR/scheduler.pgid" "$RUN_DIR/control_guardian.pid"
ulimit -n 65535 2>/dev/null || ulimit -n "$(ulimit -Hn)" 2>/dev/null || true

WRAP=()
INHIBITOR=none
if [[ "$PROFILE" == macos ]]; then
  WRAP=(caffeinate -dimsu)
  INHIBITOR=caffeinate
elif command -v systemd-inhibit >/dev/null 2>&1 && \
     systemd-inhibit --what=sleep:idle:handle-lid-switch --why="EvoDevo probe" true >/dev/null 2>&1; then
  WRAP=(systemd-inhibit --what=sleep:idle:handle-lid-switch "--why=EvoDevo campaign $CAMPAIGN_ID" --mode=block)
  INHIBITOR=systemd-inhibit
else
  echo "WARNING: no sleep inhibitor available; the machine may sleep during the campaign." >&2
fi
if [[ "$PROFILE" == wsl ]]; then
  echo "NOTE: Linux cannot keep Windows awake: set Windows to never sleep, or the campaign pauses with it." >&2
fi
# F3: EVODEVO_LAUNCH_PROFILE (and a private tmux socket, if any) lets the scheduler
# record how to relaunch it (launch_context.json) for ctl resume and auto-resume.
LAUNCH_ENV=("EVODEVO_LAUNCH_PROFILE=$PROFILE")
if [[ -n "${EVODEVO_TMUX_SOCKET:-}" ]]; then LAUNCH_ENV+=("EVODEVO_TMUX_SOCKET=$EVODEVO_TMUX_SOCKET"); fi
SCHED_CMD=(${WRAP[@]+"${WRAP[@]}"} env "EVODEVO_NOTIFY_CONFIG=$LOCAL_CONFIG" "EVODEVO_SLEEP_INHIBITOR=$INHIBITOR"
           "${LAUNCH_ENV[@]}" "${SCHED[@]}")
printf -v SCHED_Q '%q ' "${SCHED_CMD[@]}"
printf -v TRANSCRIPT_Q '%q' "$RUN_DIR/transcript.log"
WATCH_CMD=("$PY" -m evodevo.campaign.watchdog --campaign-dir "$RUN_DIR" --local-config "$LOCAL_CONFIG")
printf -v WATCH_Q '%q ' "${WATCH_CMD[@]}"
STATUS_CMD=(scripts/campaign/status_a3_campaign.sh --campaign-id "$CAMPAIGN_ID" --output-root "$OUTPUT_ROOT" --watch 30)
printf -v STATUS_Q '%q ' "${STATUS_CMD[@]}"

# The scheduler pane is its own session and process group (tmux starts every
# pane with setsid); the scheduler records that group in scheduler.pgid for the
# stop script. The pane execs bash (whatever the user's login shell) with
# INT/TERM/HUP trapped, so a stop's
# group signal makes it wait for the scheduler instead of exiting: a session
# leader that exits early would make the kernel SIGHUP the scheduler mid-drain.
# tee -i ignores SIGINT, so the graceful-shutdown output reaches the transcript.
tm new-session -d -s "$CAMPAIGN_ID" -n scheduler -c "$REPO_ROOT"
tm set-environment -t "=$CAMPAIGN_ID" EVODEVO_CAMPAIGN_ID "$CAMPAIGN_ID"
tm set-window-option -t "=$CAMPAIGN_ID:scheduler" remain-on-exit on >/dev/null
PANE_SCRIPT="trap true INT TERM HUP; $SCHED_Q 2>&1 | tee -i -a $TRANSCRIPT_Q"
printf -v PANE_Q '%q' "$PANE_SCRIPT"
tm respawn-pane -k -t "=$CAMPAIGN_ID:scheduler" -c "$REPO_ROOT" "exec /bin/bash -c $PANE_Q"
tm new-window -d -t "=$CAMPAIGN_ID" -n watchdog -c "$REPO_ROOT" "$WATCH_Q"
tm set-window-option -t "=$CAMPAIGN_ID:watchdog" remain-on-exit on >/dev/null
tm new-window -d -t "=$CAMPAIGN_ID" -n status -c "$REPO_ROOT" "$STATUS_Q"

scheduler_alive() {
  local pgid_file="$RUN_DIR/scheduler.pgid" pgid
  [[ -f "$pgid_file" ]] || return 1
  pgid="$(<"$pgid_file")"
  [[ "$pgid" =~ ^[0-9]+$ ]] || return 1
  ps -eo pgid=,stat= | awk -v group="$pgid" '$1 == group && $2 !~ /^Z/ { found=1 } END { exit !found }'
}
scheduler_window_alive() {
  tm list-panes -t "=$CAMPAIGN_ID:scheduler" -F '#{pane_dead}' 2>/dev/null | grep -qx 0
}

if [[ "$CAPPED" -eq 1 ]]; then
  # As run_campaign.sh --wait-for-campaign: stay alive while the scheduler runs
  # so the root guardian keeps the power controls until it has stopped. The
  # watchdog and status windows outlive the scheduler (the watchdog reports an
  # unexpected exit).
  interrupted=0
  stop_and_return() {
    interrupted=1
    trap - INT TERM HUP
    scripts/campaign/stop_a3_campaign.sh --campaign-id "$CAMPAIGN_ID" --output-root "$OUTPUT_ROOT" --grace-s "$GRACE_S" || true
  }
  trap stop_and_return INT TERM
  trap '' HUP
  start_timeout="${EVODEVO_SCHEDULER_START_TIMEOUT_S:-120}"
  [[ "$start_timeout" =~ ^[1-9][0-9]*$ ]] || { echo "invalid scheduler startup timeout" >&2; exit 2; }
  deadline=$((SECONDS + start_timeout))
  while ! scheduler_alive; do
    if ! scheduler_window_alive; then
      echo "Scheduler failed before its lifecycle acknowledgement; controls will be restored." >&2
      interrupted=1
      break
    fi
    if ((SECONDS >= deadline)); then
      echo "Scheduler did not acknowledge startup within ${start_timeout}s; stopping it before restoring controls." >&2
      stop_and_return
      break
    fi
    sleep 0.1
  done
  if [[ "$interrupted" -eq 0 ]]; then
    guardian_pid="${EVODEVO_CONTROL_GUARDIAN_PID:-}"
    guardian_uid=0
    if [[ "${EVODEVO_ALLOW_UNPRIVILEGED_POWER_TEST:-}" == 1 ]]; then guardian_uid="$(id -u)"; fi
    if [[ ! "$guardian_pid" =~ ^[1-9][0-9]*$ ]] || \
       ! scripts/campaign/verify_control_guardian.py --pid "$guardian_pid" \
         --expected-uid "$guardian_uid" --descendant-pid "$$" \
         --expected-script "$REPO_ROOT/scripts/campaign/with_cpu_power_cap.sh"; then
      echo "Root control guardian failed liveness/identity verification; stopping the scheduler." >&2
      stop_and_return
    else
      printf '%s\n' "$guardian_pid" > "$RUN_DIR/control_guardian.pid"
      echo "Started campaign $CAMPAIGN_ID in tmux session $CAMPAIGN_ID; controls held by guardian $guardian_pid."
      while scheduler_alive; do sleep 1; done
    fi
  fi
  trap - INT TERM
  rm -f "$RUN_DIR/control_guardian.pid"
  if [[ "$interrupted" -eq 1 ]]; then exit 128; fi
  exit 0
fi

echo "Started campaign $CAMPAIGN_ID (profile $PROFILE, $WORKERS workers, cpu profile $CPU_PROFILE) in tmux session $CAMPAIGN_ID."
echo "Windows: scheduler, watchdog, status. Stop: scripts/campaign/stop_a3_campaign.sh --campaign-id $CAMPAIGN_ID"
if [[ -t 0 && -t 1 ]]; then tm attach-session -t "=$CAMPAIGN_ID"; fi
