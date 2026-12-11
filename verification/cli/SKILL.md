---
name: verify-create-release-pr
description: Build and drive the create-release-pr CLI with real Git history and a local GitHub API fixture. Use when its options, branch lookup, PR body, or GitHub requests change.
---

# Verify create-release-pr

## Launch

Run `cargo build --locked --release` from the repository root. Each test launches the resulting binary in its own temporary Git repository.

## Doctor

Run `target/release/create-release-pr --version`. Check that Python 3, Git, and OpenSSL are available. The harness creates an ephemeral certificate, uses an unused loopback port, and supplies a fixture token.

## Drive

```sh
evidence=$(mktemp -d /tmp/create-release-pr-evidence.XXXXXX)
python3 -B -m unittest discover -s tests -v >"$evidence/cli.log" 2>&1
result=$?
cat "$evidence/cli.log"
printf 'Evidence: %s\n' "$evidence/cli.log"
test "$result" -eq 0
```

| CLI behavior | Evidence |
| --- | --- |
| Help, version, and required flags | Exit status and output, with no GitHub requests |
| Create from `--base` and `--head` | Only origin is fetched, then the GitHub query and checklist are verified |
| Update using `--no-fetch` | No fetch, the existing PR's PATCH, and checked child moved to the correct level |
| Merge history with several branch parents or shared features | Each branch keeps its own child PRs, shared PRs appear once, and an existing check follows its PR number |
| A feature already reachable from the release base | The checklist and GitHub detail requests omit that PR |
| Merge, squash, or rebase | The merge request body and successful result, or a nonzero exit when the merge fails |
| `--merge-squash` or `--merge-rebase` without `--merge`, or both together | Usage error with exit status 2 and no GitHub requests |
| Shallow clone | Nonzero exit naming `fetch-depth: 0`, before any fetch or GitHub request |
| Invalid origin, stale refs, missing token, and API failures | Nonzero exit and no later GitHub side effects |

## Evidence

Keep the test transcript outside the fixture directories. Reports verify the process exit status and relevant request payloads. Local Git repos exercise the CLI's history inspection. GitHub responses and the SSH transport are fixtures, so hosted authentication and branch protection require separate evidence.

## Cleanup

The harness shuts down its HTTPS fixture and removes temporary Git repos, certificates, and keys. Its caller owns the evidence directory.

## Helpers

`cargo test --locked --release random` builds 60 seeded random merge histories in a temporary repository. It checks the PR checklist against a reachability model computed without Git: each merged, unreleased PR appears exactly once, and each nested row belongs to the branch above it. A failure prints the seed and the parent lists.

Use `python3 -B -m unittest discover -s tests -v -k fetch_failure` for a single flow. Set `CREATE_RELEASE_PR_BIN` to an absolute path to test a different build. Keep the command and request assertions aligned with user-visible behavior when updating these tests.
