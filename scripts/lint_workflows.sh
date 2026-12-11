#!/usr/bin/env bash
# Lint the GitHub workflows and Dependabot settings with actionlint and zizmor, both pinned by version and SHA-256.
set -euo pipefail

actionlint_version=1.7.12
zizmor_version=1.33.1
case "$(uname -sm)" in
  'Linux x86_64')
    actionlint_asset=actionlint_${actionlint_version}_linux_amd64.tar.gz
    actionlint_digest=8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8
    zizmor_asset=zizmor-x86_64-unknown-linux-gnu.tar.gz
    zizmor_digest=3e6a301c7a820a2501915f5a9de8c0486da82bdec7965f068477538a98743d43
    ;;
  'Linux aarch64')
    actionlint_asset=actionlint_${actionlint_version}_linux_arm64.tar.gz
    actionlint_digest=325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6
    zizmor_asset=zizmor-aarch64-unknown-linux-gnu.tar.gz
    zizmor_digest=aa487c792a7cbbe86e4f8dccd3b66de33b3b51813c090aaa0842d7ea08a3fc35
    ;;
  *)
    echo 'Run the pinned workflow lint on Linux, for example in the CI job.' >&2
    exit 1
    ;;
esac

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

fetch() {
  curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --connect-timeout 10 --max-time 120 --output "$tmp/$1" "$2"
  printf '%s  %s\n' "$3" "$tmp/$1" | sha256sum --check --quiet
}

fetch actionlint.tgz \
  "https://github.com/rhysd/actionlint/releases/download/v$actionlint_version/$actionlint_asset" \
  "$actionlint_digest"
fetch zizmor.tgz \
  "https://github.com/zizmorcore/zizmor/releases/download/v$zizmor_version/$zizmor_asset" \
  "$zizmor_digest"
tar -xzf "$tmp/actionlint.tgz" -C "$tmp" actionlint
tar -xzf "$tmp/zizmor.tgz" -C "$tmp" zizmor

# actionlint 1.7.12 predates GitHub's self-repository syntax (uses: $/...), which zizmor requires.
"$tmp/actionlint" -color -ignore 'reusable workflow call "\$/'
"$tmp/zizmor" --offline --persona=regular --no-progress .github
