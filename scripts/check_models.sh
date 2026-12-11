#!/usr/bin/env bash
# Model-check the release TLA+ specifications with a pinned TLC.
# Each fixed configuration must hold, and each old configuration must reproduce its bug.
set -euo pipefail

version=1.7.4
digest=936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88
root=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

jar=${TLA2TOOLS_JAR:-}
if [[ -z "$jar" ]]; then
  jar="$tmp/tla2tools.jar"
  curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --connect-timeout 10 --max-time 120 --output "$jar" \
    "https://github.com/tlaplus/tlaplus/releases/download/v$version/tla2tools.jar"
fi
if command -v sha256sum >/dev/null; then
  printf '%s  %s\n' "$digest" "$jar" | sha256sum --check --quiet
else
  printf '%s  %s\n' "$digest" "$jar" | shasum -a 256 --check --quiet
fi

# spec, config, expected result, invariant an old configuration must break
checks=(
  "ReleasePublish ReleasePublish pass"
  "ReleasePublish ReleasePublishCheckOnly pass"
  "ReleasePublish ReleasePublishOld fail PublishedReleaseInstalls"
)
status=0
for check in "${checks[@]}"; do
  read -r spec config expected invariant <<<"$check"
  work="$tmp/$config"
  mkdir "$work"
  cp "$root/verification/$spec.tla" "$root/verification/$config.cfg" "$work/"
  if (cd "$work" && java -XX:+UseParallelGC -cp "$jar" tlc2.TLC -deadlock -workers 1 \
    -metadir "$work/states" -config "$config.cfg" "$spec.tla") >"$work/tlc.log" 2>&1; then
    result=pass
  elif grep -q "Invariant ${invariant:-?} is violated" "$work/tlc.log"; then
    result=fail
  else
    result=error
  fi
  if [[ "$result" == "$expected" ]]; then
    echo "ok   $config: $result"
  else
    echo "FAIL $config: expected $expected, got $result" >&2
    cat "$work/tlc.log" >&2
    status=1
  fi
done
exit "$status"
