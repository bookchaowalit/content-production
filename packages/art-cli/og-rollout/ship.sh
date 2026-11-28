#!/usr/bin/env bash
# usage: ship.sh <clone> <path>...   commits only the given paths in the -og worktree, merges into main, pushes
set -uo pipefail
clone=$1; shift; repo=$(basename "$clone"); wt=~/bookchaowalit-empire/worktrees/$repo-og
cd "$wt" || exit 1
git add -- "$@" || exit 1
extra=$(git status --porcelain | grep -v '^??' | grep -v '^[AM] ' ); [ -n "$extra" ] && { echo "FAIL unexpected changes: $extra"; exit 1; }
git commit -q -m "feat(seo): add a 1200x630 social card to every page

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" || { echo "FAIL commit"; exit 1; }
sha=$(git rev-parse --short HEAD)
br=$(git -C "$clone" branch --show-current)
[ "$br" = main ] || { echo "FAIL clone on $br, not main"; exit 1; }
[ -z "$(git -C "$clone" status --porcelain --untracked-files=no)" ] || { echo "FAIL clone dirty"; exit 1; }
git -C "$clone" fetch -q origin && git -C "$clone" merge -q --ff-only origin/main && git -C "$clone" merge -q --ff-only feat/og-image || { echo "FAIL merge"; exit 1; }
git -C "$clone" push -q origin main || { echo "FAIL push"; exit 1; }
cd "$clone"; git worktree remove --force "$wt" && git branch -q -d feat/og-image
echo "SHIPPED $repo $sha"
# Vercel rate-limits ~80-100 deploys/24 h: queue the repo so a local cron redeploys main when quota frees up.
q=${DEPLOY_QUEUE:-$HOME/.local/share/deploy-when-quota/deploy-pending.sh}
owner=$(git -C "$clone" remote get-url origin | sed -E 's#.*[:/]([^/]+)/[^/]+(\.git)?$#\1#')
[ -x "$q" ] && "$q" add "$owner/$repo" || true
