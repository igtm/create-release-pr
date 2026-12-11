---
name: verify-release
description: Check that release preparation tags the planned default-branch commit without pushing commits, and that publication only makes installable, attested archives public.
---

# Verify release preparation

Preparation plans the next version from the labels of PRs merged since the last version tag, then creates that tag on the checked-out default-branch commit through the GitHub API. It pushes no commit, so branch rules such as required signed commits do not apply, and a branch that advances meanwhile does not affect the tag. The build sets the Cargo version from the tag (`release.py set-version`).

```sh
python3 -B -m unittest discover -s scripts -v -k prepare
```

- `test_prepare_verify_and_set_version_in_git_repository`: planning leaves the worktree unchanged, `verify` accepts only a version tag on the default branch's history, a tag on another history is refused, and `set-version` changes only the local package version.
- `test_prepare_script_tags_the_planned_commit_through_the_api`: `scripts/prepare-release.sh` posts `refs/tags/<tag>` for the checked-out commit, writes the output only after the API accepts it, and does nothing for unlabeled PRs.

Before v0.0.6, preparation pushed a version commit and tag atomically, and `ReleasePush.tla` with `ReleaseRetry.lean` modeled its retry loop. Tagging through the API removed that loop, so those models were retired with it.

# Verify release publication

A public release must contain one installable archive per target, and each archive must carry a provenance attestation for its exact bytes.

```mermaid
flowchart LR
  A[Build and package each target] --> B[Check every archive]
  B -->|Any archive install.sh would refuse| F[Fail before upload]
  B -->|All installable| C[Attest archives]
  C --> D[Upload to draft]
  D -->|Partial upload| F
  F -->|Rerun from the default branch| A
  D -->|All uploaded| E[Publish]
```

## Run

`scripts/check_models.sh` downloads TLC 1.7.4 with a checked SHA-256, or uses `TLA2TOOLS_JAR`, and needs Java. It checks every publication configuration and fails if a fixed configuration finds a violation or an old configuration stops reproducing its bug. CI runs it in the `models` job.

```sh
bash scripts/check_models.sh
python3 -B -m unittest discover -s scripts -v -k Archive
```

`ReleasePublishOld.cfg` packages with plain macOS tar and has no archive check. TLC breaks `PublishedReleaseInstalls` in seven steps: the macOS build adds an AppleDouble `._create-release-pr` member, and the release is published with an archive that `install.sh` rejects. `ReleasePublish.cfg` sets `COPYFILE_DISABLE=1` and checks the archives, and `ReleasePublishCheckOnly.cfg` keeps plain tar but checks the archives. Both hold `TypeOK`, `PublishedReleaseInstalls`, and `PublishedAssetsAttested` across partial uploads and one rerun.

## Coverage

- `scripts/package-release.sh`: macOS packaging without extended attribute members.
- `scripts/release.py` `check-archives`: the five expected names, each with exactly one non-empty regular `create-release-pr` member.
- `.github/workflows/publish-release.yml`: build, check and attest, then upload to a draft and publish.
- `scripts/test_release.py` `ArchiveTests`: the AppleDouble case, damaged archives, and real packaging. On macOS the packaging test sets an extended attribute and fails if `COPYFILE_DISABLE=1` is removed.

The model abstracts archive bytes to installable or not, and assumes one publication run at a time, which the job's concurrency group enforces. It excludes GitHub API failures after publication and tampering with workflow artifacts between jobs, which `digest-mismatch: error` covers.
