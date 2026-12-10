---
name: verify-release-push
description: Check release preparation when the default branch advances during planning or when Git rejects the atomic push.
---

# Verify release preparation

The release must be replanned if its default-branch snapshot goes stale. The publish job must receive a tag only after the release commit and tag are confirmed on the remote.

```mermaid
flowchart LR
  A[Plan from branch snapshot] --> B[Push commit and tag atomically]
  B -->|Branch advanced| C[Fetch current branch and tags]
  C -->|Attempts remain| A
  B -->|Confirmed| D[Pass tag to publisher]
  C -->|No attempts remain| E[Fail and leave publication idle]
```

## Run

From the repository root, use the installed TLA+ tools distribution 1.7.4 (TLC 2.19) and Lean 4.34.1. The pstack `/statechart` skill reads the TLC report and draws its shortest violation path. The old config should exit 1, the fixed config and proof should exit 0.

```sh
pstack-statechart verification/ReleasePush.tla --config verification/ReleasePushOld.cfg --out "$(mktemp -d)"
pstack-statechart verification/ReleasePush.tla --config verification/ReleasePush.cfg --out "$(mktemp -d)"
pstack-statechart verification/ReleaseRetry.lean retryBudgetCoversBranchAdvances --out "$(mktemp -d)"
python3 -B -m unittest discover -s scripts -v
```

The old model breaks `NoStrandedRelease` in three steps. The workflow plans a release, another commit advances the default branch, and Git rejects the stale push. The fixed model explores 33 distinct states and checks `NoStrandedRelease` and `PublishRequiresPush`. The chart omits self-loops at terminal states. Lean proves the retry bound for arbitrary attempt counts and lists of stale rejections. The real Git test replays the counterexample and checks that an atomic rejection leaves Git's refs and the workflow output untouched.

## Coverage

- `scripts/prepare-release.sh`: branch snapshot, atomic push, fetch-and-replan loop, and tag output.
- `scripts/release.py` `prepare`: version planning from the checked-out history and current PR metadata on each attempt.
- `.github/workflows/prepare-release.yml`: ordering between preparation and publication.
- `scripts/test_release.py` `test_release_replans_after_remote_branch_advances`: Git regression.

The TLC model assumes one release preparation, one pending release, at most two fast-forward advances, three attempts, and Git's all-or-nothing push. It excludes GitHub API failures, ambiguous transport failures, competing tag writers, and publication after the tag is emitted. The Lean theorem is about the retry calculation, independently of the shell and Git.

Last confirmed against `d0fe51775935dbb60719eca72d7b56341e68bde9`. If a covered path changes, compare the model actions with the implementation before interpreting the result. Replay the regression with one attempt and with an unconfirmed tag emitted before the push. Both mutations must fail. Discard them and rerun the checks before updating the confirmed commit. Use pstack `/maintain-formal-verification-skill` when the implementation and model diverge.
