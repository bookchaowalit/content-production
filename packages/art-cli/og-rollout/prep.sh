#!/usr/bin/env bash
# usage: prep.sh <clone> <live-url> <png> [alt]   (alt given => run standard transform)
set -uo pipefail
clone=$1; live=$2; png=$3; alt=${4:-}
repo=$(basename "$clone"); wt=~/bookchaowalit-empire/worktrees/$repo-og
log_dir=${OG_LOG_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/og-rollout}; mkdir -p "$log_dir"; log=$log_dir/$repo.log
if [ ! -d "$wt" ]; then
  git -C "$clone" fetch -q origin && git -C "$clone" worktree add -q "$wt" -b feat/og-image origin/main || { echo "FAIL worktree"; exit 1; }
  cp "$png" "$wt/public/og.png"
  if [ -n "$alt" ]; then python3 "$(dirname "$0")/transform.py" "$wt" "$alt" || { echo "FAIL transform (MANUAL: edit $wt by hand, then run check.sh)"; exit 1; }; fi
fi
echo "prepared $wt"
