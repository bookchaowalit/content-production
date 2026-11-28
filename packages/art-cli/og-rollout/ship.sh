#!/usr/bin/env bash
# usage: ship.sh <clone> <path>...   commits exactly the given paths in the -og worktree, fast-forwards main, pushes
set -uo pipefail
clone=$1; shift; repo=$(basename "$clone"); wt=~/bookchaowalit-empire/worktrees/$repo-og
cd "$wt" || exit 1
git add -- "$@" || exit 1
# the index must hold only the requested paths, and no other tracked file may be modified
allowed=$(git ls-files --full-name -- "$@" | sort -u)
staged=$(git diff --cached --name-only | sort -u)
stray=$(comm -23 <(printf '%s\n' "$staged") <(printf '%s\n' "$allowed") | grep -v '^$')
[ -z "$stray" ] || { echo "FAIL staged paths you did not name: $stray"; exit 1; }
dirty=$(git diff --name-only); [ -z "$dirty" ] || { echo "FAIL unstaged tracked changes: $dirty"; exit 1; }
git commit -q -m "feat(seo): add a 1200x630 social card to every page

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" || { echo "FAIL commit"; exit 1; }
sha=$(git rev-parse --short HEAD); br=$(git branch --show-current)
[ "$(git -C "$clone" branch --show-current)" = main ] || { echo "FAIL clone not on main"; exit 1; }
[ -z "$(git -C "$clone" status --porcelain --untracked-files=no)" ] || { echo "FAIL clone dirty"; exit 1; }
git -C "$clone" fetch -q origin && git -C "$clone" merge -q --ff-only origin/main && git -C "$clone" merge -q --ff-only "$br" || { echo "FAIL merge"; exit 1; }
git -C "$clone" push -q origin main || { echo "FAIL push"; exit 1; }
echo "SHIPPED $repo $sha"
# keep the worktree when anything is left in it (drafts, source art): never --force
left=$(git status --porcelain --ignored=no)
if [ -z "$left" ]; then cd "$clone" && git worktree remove "$wt" && git branch -q -d "$br"
else echo "KEPT $wt (uncommitted files):"; echo "$left"; fi
# Vercel rate-limits ~80-100 deploys/24 h: queue the repo so a local cron redeploys main when quota frees up.
q=${DEPLOY_QUEUE:-$HOME/.local/share/deploy-when-quota/deploy-pending.sh}
owner=$(git -C "$clone" remote get-url origin | sed -E 's#.*[:/]([^/]+)/[^/]+(\.git)?$#\1#')
[ -x "$q" ] && "$q" add "$owner/$repo" || true
