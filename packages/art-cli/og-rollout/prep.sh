#!/usr/bin/env bash
# usage: prep.sh <clone> <live-url> <png> [alt]   (alt given => run transform.py)
set -uo pipefail
clone=$1; live=$2; png=$3; alt=${4:-}
. "$(dirname "$0")/wt.sh"
log_dir=${OG_LOG_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/og-rollout}; mkdir -p "$log_dir"
[ -f "$png" ] || { echo "FAIL card not found: $png"; exit 1; }
file -b "$png" | grep -q '^PNG image data, 1200 x 630,' || { echo "FAIL $png is not a 1200x630 PNG ($(file -b "$png" | cut -c1-40))"; exit 1; }
if ! wt_belongs; then
  git -C "$clone" fetch -q origin && git -C "$clone" worktree add -q "$wt" -b "$branch" origin/main || { echo "FAIL worktree"; exit 1; }
fi
# copy on every run, so a rerun after a fix still puts the card in place
mkdir -p "$wt/public" && cp "$png" "$wt/public/og.png" || { echo "FAIL copy card"; exit 1; }
if [ -n "$alt" ] && [ ! -f "$wt/lib/social-card.ts" ]; then
  python3 "$(dirname "$0")/transform.py" "$wt" "$alt" || { echo "FAIL transform (MANUAL: edit $wt by hand, then run check.sh)"; exit 1; }
fi
echo "prepared $wt (live $live)"
