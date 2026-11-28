#!/usr/bin/env bash
# usage: claims.sh <repo-dir> [spec.yaml]   Flags absolute data/privacy claims to verify against the code
# before they go on a card. Every live site ships scrubbed Sentry error reports, and the Web Speech API
# may recognise audio on the browser vendor's servers, so "nothing leaves" style wording is usually false.
dir=$1; spec=${2:-}
pat='nothing (leaves|is sent|is uploaded|stored)|never (leaves|sent|uploaded)|leaves (this|the|your) (browser|device|tab)|no network|no data|fully (private|offline)|100% (private|local)|offline only|SpeechRecognition'
grep -rnoiE "[^.\"]{0,60}($pat)[^.\"]{0,40}" "$dir"/app "$dir"/lib "$dir"/components "$dir"/src 2>/dev/null | grep -v -e node_modules -e '\.test\.' | sed "s#^$dir/##"
[ -n "$spec" ] && grep -niE "$pat" "$spec" | sed 's/^/spec:/'
exit 0
