#!/usr/bin/env bash
set -euo pipefail

branch_ref="refs/heads/$DEFAULT_BRANCH"
max_attempts=3
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'

for ((attempt = 1; attempt <= max_attempts; attempt++)); do
  snapshot=$(git rev-parse HEAD)
  tag=$(
    gh api --method GET --paginate "repos/$GITHUB_REPOSITORY/pulls" \
      -f state=closed -f base="$DEFAULT_BRANCH" -F per_page=100 --jq '.[] | @json' \
      | python3 scripts/release.py prepare
  )
  if [[ -z "$tag" ]]; then
    exit 0
  fi

  git add Cargo.toml Cargo.lock
  git commit -m "chore(release): $tag"
  git tag -a "$tag" -m "$tag"
  release_commit=$(git rev-parse HEAD)
  tag_ref="refs/tags/$tag"
  if git push --atomic origin "HEAD:$branch_ref" "$tag_ref"; then
    printf 'tag=%s\n' "$tag" >> "$GITHUB_OUTPUT"
    exit 0
  fi

  # Discard the local tag before fetching. The remote may already have this tag.
  git tag -d "$tag"
  git fetch --tags origin "$branch_ref"
  remote_head=$(git rev-parse FETCH_HEAD)
  remote_tag=$(git rev-parse --verify "${tag_ref}^{commit}" 2>/dev/null || true)
  if [[ "$remote_tag" == "$release_commit" ]] &&
    git merge-base --is-ancestor "$release_commit" "$remote_head"; then
    printf 'tag=%s\n' "$tag" >> "$GITHUB_OUTPUT"
    exit 0
  fi
  if [[ "$snapshot" == "$remote_head" || "$attempt" == "$max_attempts" ]]; then
    exit 1
  fi
  echo "The default branch advanced. Replanning the release from $remote_head."
  git checkout --detach "$remote_head"
done
