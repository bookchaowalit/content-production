#!/usr/bin/env bash
# usage: ship.sh <clone> <path>...   commits exactly the given paths in the -og worktree, fast-forwards main, pushes
set -uo pipefail
clone=$1; shift
[ $# -gt 0 ] || { echo "usage: ship.sh <clone> <path>... (name the paths to commit)"; exit 2; }
. "$(dirname "$0")/wt.sh"
wt_belongs || { echo "FAIL no worktree $wt (run prep.sh)"; exit 1; }
export GIT_LITERAL_PATHSPECS=1  # app/repos/[id]/page.tsx is a file name, not a glob that also matches app/repos/i/
cd "$wt" || exit 1
git add -- "$@" || exit 1
# the index must hold only the requested paths, and no other tracked file may be modified
allowed=$(git diff --cached --no-renames --name-only -- "$@" | sort -u)  # includes deletions of named paths
staged=$(git diff --cached --no-renames --name-only | sort -u)
stray=$(comm -23 <(printf '%s\n' "$staged") <(printf '%s\n' "$allowed") | grep -v '^$')
[ -z "$stray" ] || { echo "FAIL staged paths you did not name: $stray"; exit 1; }
dirty=$(git diff --name-only); [ -z "$dirty" ] || { echo "FAIL unstaged tracked changes: $dirty"; exit 1; }
if [ -n "$staged" ]; then
  git commit -q -m "feat(seo): add a 1200x630 social card to every page

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" || { echo "FAIL commit"; exit 1; }
else
  # resume after a failed push: the earlier commit must touch only the named paths
  git fetch -q origin main
  made=$(git diff --no-renames --name-only origin/main..HEAD | sort -u)
  named=$(git diff --no-renames --name-only origin/main..HEAD -- "$@" | sort -u)
  [ -n "$made" ] && [ "$made" = "$named" ] || { echo "FAIL nothing staged, and the existing commit is not the named paths ($made)"; exit 1; }
  echo "nothing new to commit: shipping the commit made by an earlier run"
fi
sha=$(git rev-parse --short HEAD); br=$branch
git fetch -q origin main
ahead=$(git rev-list --count origin/main..HEAD)
[ "$ahead" = 1 ] || { echo "FAIL $wt holds $ahead commits ahead of origin/main, expected only this one; push by hand after review"; exit 1; }
[ "$(git -C "$clone" branch --show-current)" = main ] || { echo "FAIL clone not on main"; exit 1; }
[ -z "$(git -C "$clone" status --porcelain --untracked-files=no)" ] || { echo "FAIL clone dirty"; exit 1; }
git -C "$clone" fetch -q origin && git -C "$clone" merge -q --ff-only origin/main && git -C "$clone" merge -q --ff-only "$br" || { echo "FAIL merge"; exit 1; }
# push exactly this one commit: local main may not carry anything else (e.g. commits made after a failed push)
full=$(git rev-parse HEAD)
[ "$(git -C "$clone" rev-parse main)" = "$full" ] && [ "$(git -C "$clone" rev-list --count origin/main.."$full")" = 1 ] \
  || { echo "FAIL local main is not exactly origin/main + this commit; push by hand after review"; exit 1; }
# push the checked SHA, not the name main: another session may move local main between check and push
git -C "$clone" push -q origin "$full:refs/heads/main" || { echo "FAIL push"; exit 1; }
echo "SHIPPED $repo $sha"
# keep the worktree when anything is left in it (drafts, source art, ignored files other than build output)
left=$(git status --porcelain --ignored | grep -vE '^!! (node_modules/|\.next/|next-env\.d\.ts$|tsconfig\.tsbuildinfo$|coverage/|\.vercel/)')
if [ -z "$left" ]; then cd "$clone" && git worktree remove --force "$wt" && git branch -q -d "$br"  # only build output is left
else echo "KEPT $wt (uncommitted files):"; echo "$left"; fi
# Vercel rate-limits ~80-100 deploys/24 h: queue the repo so a local cron redeploys main when quota frees up.
q=${DEPLOY_QUEUE:-$HOME/.local/share/deploy-when-quota/deploy-pending.sh}
if [ -x "$q" ]; then
  "$q" add "$owner/$repo" || { echo "WARN pushed, but queueing the deploy failed: run $q add $owner/$repo"; exit 3; }
fi
