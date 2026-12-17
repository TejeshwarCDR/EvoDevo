#!/usr/bin/env bash
set -euo pipefail

repo=$(cd "$(dirname "$0")/../.." && pwd)
out=${1:-"$(dirname "$repo")/release_artifacts"}
bundle="$out/evodevo-local-backup-branches.bundle"
refs=(
  refs/heads/backup/pre-rewrite-local
  refs/heads/backup/dropped-stash-smoke-test
  refs/heads/backup/dropped-stash-wip
  refs/heads/worktree-agent-a0a83c152ec67c94c
)

for ref in "${refs[@]}"; do
  git -C "$repo" show-ref --verify --quiet "$ref"
done
mkdir -p "$out"
if [[ -e "$bundle" || -L "$bundle" ]]; then
  printf '%s\n' 'Bundle already exists. Choose a new output directory.' >&2
  exit 1
fi
stage=$(mktemp -d "$out/.bundle.XXXXXXXX")
trap 'rm -f -- "$stage/backup.bundle"; rmdir -- "$stage"' EXIT
git -C "$repo" bundle create "$stage/backup.bundle" "${refs[@]}"
git -C "$repo" bundle verify "$stage/backup.bundle"
ln "$stage/backup.bundle" "$bundle"
printf 'Archived and verified %s local refs.\n' "${#refs[@]}"
