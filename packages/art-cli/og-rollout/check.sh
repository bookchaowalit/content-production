#!/usr/bin/env bash
# usage: check.sh <worktree> <live-url> <port>
set -uo pipefail
wt=$1; live=${2%/}; port=$3; repo=$(basename "$wt")
log_dir=${OG_LOG_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/og-rollout}; mkdir -p "$log_dir"; log=$log_dir/$repo.log
cd "$wt" || exit 1
step() { echo "== $1" >>$log; shift; "$@" >>$log 2>&1; rc=$?; [ $rc -eq 0 ] || { echo "FAIL $repo at: $*" ; tail -30 $log; exit 1; }; }
[ -d node_modules ] || step "npm ci" npm ci --no-audit --no-fund --prefer-offline
export NEXT_PUBLIC_SITE_URL=$live
for s in test lint typecheck; do step "$s" npm run -s --if-present $s; done
step build npm run -s build
curl -s -o /dev/null -m 2 127.0.0.1:$port && { echo "FAIL port $port is already serving something; pick a free port"; exit 1; }
setsid npx next start -H 127.0.0.1 -p $port >>$log 2>&1 & pid=$!  # own process group: npx keeps a child alive
trap 'kill -- -$pid 2>/dev/null' EXIT INT TERM  # never leave the server holding the port, even on Ctrl-C
for i in $(seq 1 30); do curl -s -m 2 -o /dev/null 127.0.0.1:$port && break; sleep 1; done
kill -0 $pid 2>/dev/null || { echo "FAIL next start exited (see $log)"; exit 1; }
# every sitemap URL (dynamic routes appear there) plus every static page.tsx
smf=$(mktemp); smc=$(curl -s -m 30 -o "$smf" -w '%{http_code}' 127.0.0.1:$port/sitemap.xml)
case $smc in 200|404) ;; *) echo "FAIL sitemap.xml answered $smc"; kill -- -$pid 2>/dev/null; exit 1;; esac
# a namespace-aware XML read: a 200 that is HTML, or a sitemap with prefixed tags (<sm:loc>), must not pass
# with an empty page list. Prints the root kind (urlset/sitemapindex) on line 1, then every <loc>.
sitemap() { python3 -I - "$1" <<'PY'
import sys, xml.etree.ElementTree as ET
try:
    root = ET.parse(sys.argv[1]).getroot()
except ET.ParseError:
    sys.exit(1)
kind = root.tag.rsplit("}", 1)[-1]
if kind not in ("urlset", "sitemapindex"):
    sys.exit(1)
print(kind)
ns = root.tag[: root.tag.index("}") + 1] if root.tag.startswith("{") else ""
entry = "url" if kind == "urlset" else "sitemap"
# only <url>/<loc> (or <sitemap>/<loc>) in the sitemap namespace: not <image:loc> and other extensions
for el in root.findall(f"{ns}{entry}/{ns}loc"):
    if (el.text or "").strip():
        print(el.text.strip())
PY
}
urls=""
if [ "$smc" = 200 ]; then
  sm=$(sitemap "$smf") || { echo "FAIL sitemap.xml is not a readable urlset or sitemapindex"; kill -- -$pid 2>/dev/null; exit 1; }
  urls=$(tail -n +2 <<<"$sm")
  if [ "$(head -1 <<<"$sm")" = sitemapindex ]; then  # an index lists child sitemaps: read their pages instead
    kids=$urls; urls=""
    for k in $kids; do
      kf=$(mktemp); kc=$(curl -s -m 30 -o "$kf" -w '%{http_code}' "127.0.0.1:$port${k#$live}")
      # a child sitemap that fails or is not a urlset would silently drop its pages from the check
      ks=$([ "$kc" = 200 ] && sitemap "$kf"); rm -f "$kf"
      [ "$(head -1 <<<"$ks")" = urlset ] || { echo "FAIL child sitemap ${k#$live} answered $kc or is not a urlset"; kill -- -$pid 2>/dev/null; exit 1; }
      urls="$urls $(tail -n +2 <<<"$ks")"
    done
  fi
fi
appdir=app; [ -d src/app ] && appdir=src/app
# private folders (_x) and parallel-route slots (@x) are not URLs
static=$(find $appdir \( -name 'page.tsx' -o -name 'page.ts' -o -name 'page.jsx' -o -name 'page.js' -o -name 'page.mdx' \) | grep -v '\[' | grep -vE '/[_@][^/]*/' | sed -E "s#^$appdir##; s#/page\.(tsx|ts|jsx|js|mdx)\$##; s#/\([^)]*\)##g" | sed "s#^#$live#")
urls=$(printf '%s\n' $urls $live/ $static | sed -E 's#/$##' | sort -u)
bad=0; n=0
for u in $urls; do
  path=${u#$live}; path=${path:-/}
  body=$(mktemp); read -r code loc < <(curl -s -m 30 -o "$body" -w '%{http_code} %{redirect_url}' "127.0.0.1:$port${path:-/}")
  # follow redirects only while they stay on this server: a canonical-host redirect would check the live site
  hops=0; while [[ $code == 3?? && $loc == http://127.0.0.1:$port/* && $hops -lt 5 ]]; do
    read -r code loc < <(curl -s -m 30 -o "$body" -w '%{http_code} %{redirect_url}' "$loc"); hops=$((hops+1)); done
  html=$(cat "$body"); rm -f "$body"
  case $code in 2??) ;; *) n=$((n+1)); bad=$((bad+1)); echo "HTTP $code on ${path:-/}"; continue;; esac
  n=$((n+1))
  # here-strings, not pipes: with pipefail, grep -q exiting early on a long page would fail the echo
  grep -q "property=\"og:image\" content=\"$live/og.png\"" <<<"$html" && grep -q 'name="twitter:card" content="summary_large_image"' <<<"$html" && grep -q "name=\"twitter:image\" content=\"$live/og.png\"" <<<"$html" || { bad=$((bad+1)); echo "MISSING og on ${path:-/}"; }
  ogt=$(grep -oE 'property="og:title" content="[^"]*"' <<<"$html" | head -1 | sed 's/.*content="//; s/"$//')
  twt=$(grep -oE 'name="twitter:title" content="[^"]*"' <<<"$html" | head -1 | sed 's/.*content="//; s/"$//')
  # og:title must be there; X falls back to it when the page sets no twitter:title
  [ -n "$ogt" ] || { bad=$((bad+1)); echo "NO og:title on ${path:-/}"; continue; }
  [ -z "$twt" ] || [ "$twt" = "$ogt" ] || { bad=$((bad+1)); echo "X title differs from og:title on ${path:-/}: '$twt' vs '$ogt'"; }
done
ct=$(curl -s -m 30 -o /dev/null -w '%{http_code} %{content_type}' 127.0.0.1:$port/og.png)
kill -- -$pid 2>/dev/null; wait $pid 2>/dev/null
echo "CHECK $repo pages=$n bad=$bad og.png=$ct"
[ $bad -eq 0 ] && [[ $ct == "200 image/png" ]]
