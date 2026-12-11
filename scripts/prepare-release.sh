#!/usr/bin/env bash
# Tag the checked-out default-branch commit with the next release version.
# The tag is created through the API, so no commit is pushed and branch rules
# such as required commit signatures are not involved.
set -euo pipefail

sha=$(git rev-parse HEAD)
tag=$(
  gh api --method GET --paginate "repos/$GITHUB_REPOSITORY/pulls" \
    -f state=closed -f base="$DEFAULT_BRANCH" -F per_page=100 --jq '.[] | @json' \
    | python3 -B scripts/release.py prepare
)
if [[ -z "$tag" ]]; then
  exit 0
fi

# Creating the ref fails if the tag already exists, so a tag is never moved.
gh api --method POST "repos/$GITHUB_REPOSITORY/git/refs" \
  -f ref="refs/tags/$tag" -f sha="$sha" --silent
echo "Tagged $sha as $tag."
printf 'tag=%s\n' "$tag" >> "$GITHUB_OUTPUT"
