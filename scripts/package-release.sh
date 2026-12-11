#!/usr/bin/env bash
# Package one release binary as the single-member archive that install.sh accepts.
set -euo pipefail

if [[ $# -ne 4 ]]; then
  echo "usage: $0 BINARY TAG TARGET OUTPUT_DIR" >&2
  exit 2
fi
binary=$1
tag=$2
target=$3
output=$4

staging=$(mktemp -d)
trap 'rm -rf -- "$staging"' EXIT
cp "$binary" "$staging/create-release-pr"
mkdir -p "$output"
# Without COPYFILE_DISABLE, macOS tar stores extended attributes such as
# com.apple.provenance as a second "._create-release-pr" member.
COPYFILE_DISABLE=1 tar -czf "$output/create-release-pr_${tag}_${target}.tar.gz" \
  -C "$staging" create-release-pr
