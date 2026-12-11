# create-release-pr

PullRequest generation tool for Git Flow

![image](./docs/pr-example.png "image")

# Installation

### Install a GitHub release

The installer requires Python 3 and curl. Download and inspect the script before
running it. For a reproducible script download, replace `master` in the URL with a
reviewed commit SHA.

```sh
curl --proto '=https' --proto-redir '=https' --fail --location \
  --output install-create-release-pr.sh \
  https://raw.githubusercontent.com/igtm/create-release-pr/master/install.sh
mkdir -p "$HOME/.local/bin"
sh install-create-release-pr.sh -b="$HOME/.local/bin"
```

If `GH_TOKEN` or `GITHUB_TOKEN` is set, the installer sends it (`GH_TOKEN` first) to the GitHub
API release lookup only, to avoid the low unauthenticated rate limit on shared
CI runners. If GitHub rejects the token, it retries without one. Use
`-v=v0.0.6` to select a specific release. The installer verifies the archive
against GitHub's SHA-256 metadata before replacing the executable. Releases
without a published digest are rejected.

# Usage

Set `GITHUB_TOKEN` to a token with pull request access to the target repository.
Git fetch uses your configured Git credentials, such as SSH or a credential helper.
Run it in a clone with full history. A shallow clone, such as `actions/checkout`
without `fetch-depth: 0`, is rejected because it hides merged PRs.

```
Usage: create-release-pr [OPTIONS] --base <BASE> --head <HEAD>

Options:
  -b, --base <BASE>   base branch of pull request
  -H, --head <HEAD>   head branch of pull request
      --merge         merge a pull request
      --merge-squash  merge a pull request with squash (requires --merge)
      --merge-rebase  merge a pull request with rebase (requires --merge)
      --no-fetch      skip fetching origin before executing
  -h, --help          Print help information
  -V, --version       Print version information
```

# Useful tool for CI

- [igtm/create-release-pr-action](https://github.com/igtm/create-release-pr-action)

## Development checks

Rustup selects the Rust, rustfmt, and Clippy versions from `rust-toolchain.toml`.
Run the same checks locally as in CI.

```sh
cargo fmt --all -- --check
python3 -B scripts/check_dependency_age.py
cargo clippy --locked --all-targets --all-features -- -D warnings
cargo test --locked --release --all-features
cargo build --locked --release
python3 -B -m unittest discover -s tests -v
python3 -B -m unittest discover -s scripts
bash scripts/lint_workflows.sh   # Linux only: pinned actionlint and zizmor
bash scripts/check_models.sh     # needs Java: pinned TLC for the release models
```

The CLI integration tests use Git, OpenSSL, and a local HTTPS fixture. See the
[CLI verification guide](verification/cli/SKILL.md) for the covered commands and how to reproduce failures.
See [the security policy](SECURITY.md) for continuous dependency verification and repository rollout.

## Releasing

Create these labels in GitHub once. Apply one to each PR that should trigger a release when merged into the default branch.

| Label | Version bump |
| --- | --- |
| `release:major` | Breaking changes |
| `release:minor` | Backward-compatible features |
| `release:patch` | Backward-compatible fixes |

Leave changes that do not need a release unlabeled. If several labeled PRs are waiting for release, the highest bump wins. The **Prepare release** workflow runs on each push to `master` and creates the version tag on that commit through the GitHub API. It pushes no commit, so the default branch can require signed commits. The committed `Cargo.toml` version is not bumped; each release build sets it from the tag, so a build from source reports the last committed version. **Publish release** builds the five platform archives, checks that each one contains only the executable, attests their build provenance, and publishes the GitHub Release once all are ready. Linux archives are built on Ubuntu 22.04.

Verify a downloaded archive's provenance with the GitHub CLI:

```sh
gh attestation verify create-release-pr_v0.0.6_aarch64-apple-darwin.tar.gz --repo igtm/create-release-pr
```

The workflows request only the permissions each job needs. Tag rules must let GitHub Actions create `v*` tags. If the default branch is renamed, update the `push` branch in `prepare-release.yml`. The workflows use `GITHUB_TOKEN` and require no additional secret. Keep new tool versions pinned and verify their official release dates and signatures or checksums before updating them. Use releases that are at least seven days old.

If **Prepare release** fails, check whether its planned tag exists. If it does not, rerun **Prepare release** from the default branch. If it does, a rerun plans nothing, so run **Publish release** from the default branch with that tag instead. If the tag already exists and publication fails, run **Publish release** from the default branch and enter that tag. It resumes an existing draft or exits if the release is already public; a public release's assets are never replaced.

See [release verification](verification/skill/SKILL.md) for the release tests and the TLA+ publication model.
