# shared by prep.sh and ship.sh (source it): sets wt and checks that an existing worktree belongs to $clone
# and sits on feat/og-image, so two clones with the same basename (different owners) never share one.
owner=$(git -C "$clone" remote get-url origin | sed -E 's#.*[:/]([^/]+)/[^/]+(\.git)?$#\1#')
repo=$(basename "$clone")
wt=~/bookchaowalit-empire/worktrees/$owner-$repo-og
branch=feat/og-image
wt_belongs() {
  [ -d "$wt" ] || return 1
  local a b; a=$(cd "$(git -C "$clone" rev-parse --git-common-dir)" && pwd -P); b=$(cd "$(git -C "$wt" rev-parse --git-common-dir)" && pwd -P)
  [ "$a" = "$b" ] || { echo "FAIL $wt belongs to another clone ($b)"; exit 1; }
  [ "$(git -C "$wt" branch --show-current)" = "$branch" ] || { echo "FAIL $wt is not on $branch"; exit 1; }
}
