#!/usr/bin/env bash
set -euo pipefail

version=0.23.0
case "$(uname -sm)" in
  'Linux x86_64')
    target=x86_64-unknown-linux-gnu
    digest=b77993532b253fcbf550996d7716465ec3d734d4e74e7f87bfb65a19add0fb59
    ;;
  'Linux aarch64')
    target=aarch64-unknown-linux-gnu
    digest=00eff3158429b9629abe8748e971f29f99ee53d4cff54a25072cbb15167bdda8
    ;;
  *)
    echo 'Use the Linux CI job to run the pinned dependency audit.' >&2
    exit 1
    ;;
esac

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
asset="cargo-audit-$target-v$version"
curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
  --connect-timeout 10 --max-time 120 --output "$tmp/audit.tgz" \
  "https://github.com/rustsec/rustsec/releases/download/cargo-audit/v$version/$asset.tgz"
printf '%s  %s\n' "$digest" "$tmp/audit.tgz" | sha256sum --check
tar -xOzf "$tmp/audit.tgz" "$asset/cargo-audit" > "$tmp/cargo-audit"
chmod 0700 "$tmp/cargo-audit"

exceptions=()
# 1.0.157 was published at 2026-12-07T03:08:15.108030Z.
if [[ "$(date -u +%Y-%m-%dT%H:%M:%SZ)" < 2026-12-14T03:08:16Z ]] &&
  python3 -c 'import sys, tomllib; from pathlib import Path; packages=tomllib.loads(Path("Cargo.lock").read_text())["package"]; sys.exit([p["version"] for p in packages if p["name"]=="serde_json"]!=["1.0.154"])'
then
  features=$(cargo tree --offline --locked --target all -i serde_json -e features)
  if [[ "$features" == *'serde_json feature "raw_value"'* ]]; then
    echo 'serde_json raw_value must stay disabled until the fixed version is eligible.' >&2
    exit 1
  fi
  echo 'Temporary serde_json exceptions through 2026-12-14T03:08:16Z. See SECURITY.md.'
  exceptions+=(--ignore RUSTSEC-2026-0649 --ignore RUSTSEC-2026-0650 --ignore RUSTSEC-2026-0659)
fi

"$tmp/cargo-audit" audit --db "$tmp/advisory-db" --deny warnings "${exceptions[@]}"
