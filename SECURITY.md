# Security policy

Report suspected vulnerabilities through GitHub's private vulnerability reporting when enabled. Avoid including credentials, private repository data, or reproduction artifacts in a public report.

## Dependency verification

The repository pins Rust in `rust-toolchain.toml` and crates in `Cargo.lock`.
Cargo rejects newly resolved versions published less than seven days ago.
Before building, CI also checks each locked crate's official checksum, release
timestamp, and yank status. The scheduled Dependency security workflow runs
RustSec's `cargo-audit` from a versioned archive with a checked SHA-256.

```sh
python3 -B scripts/check_dependency_age.py
cargo fetch --locked
bash scripts/audit_dependencies.sh
```

### Open serde_json advisories

The lock contains `serde_json 1.0.154`. RustSec flags RUSTSEC-2026-0649,
RUSTSEC-2026-0650, and RUSTSEC-2026-0659. The first two need the `raw_value`
feature, which the audit checks is disabled across the dependency tree. The
third concerns deserializing boolean map keys. The CLI uses Octocrab's fixed
GitHub response types and string-keyed JSON maps. It does not deserialize
boolean map keys from a remote response.

The fix covering all three is `1.0.157`, published December 7, 2026 at
03:08:15.108 UTC. The exceptions apply only to the audited lock version and
expire at December 14, 2026 at 03:08:16 UTC, after the seven-day minimum.
Update the lock to the eligible fixed version, rerun the checks, and remove
the exceptions once the upgrade is verified.

## GitHub repository rollout

Repository administrators control these settings separately from PR contents:

- Enable Dependency graph, Dependabot alerts, and security updates. The
  committed configuration limits Dependabot to security updates.
- Enable Secret Scanning, Push Protection, and private vulnerability reporting.
- Enable immutable releases for future artifacts and tags. The installer
  checks the published SHA-256 before replacing a local executable.
- Protect the default branch with PR review and the test and dependency audit
  checks. Configure and test the release automation's narrowly scoped ability
  to push its version commit and tag before enforcing a rule that blocks those
  operations. A release prepared with a rejected atomic push leaves neither
  the branch update nor the tag applied.

Use a least-privilege token for the CLI. Git child processes run without
`GITHUB_TOKEN` or `GH_TOKEN` and use their own configured credentials.
