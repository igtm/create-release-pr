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

Use `-v=v0.0.5` to select a specific release. The installer verifies the archive
against GitHub's SHA-256 metadata before replacing the executable. Releases
without a published digest are rejected.

# Usage

Set `GITHUB_TOKEN` to a token with pull request access to the target repository.
Git fetch uses your configured Git credentials, such as SSH or a credential helper.

```
Usage: create-release-pr [OPTIONS] --base <BASE> --head <HEAD>

Options:
  -b, --base <BASE>   base branch of pull request
  -H, --head <HEAD>   head branch of pull request
      --merge         merge a pull request
      --merge-squash  merge a pull request with squash
      --merge-rebase  merge a pull request with rebase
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

Leave changes that do not need a release unlabeled. If several labeled PRs are waiting for release, the highest bump wins. The **Prepare release** workflow updates `Cargo.toml` and `Cargo.lock`, then pushes the version commit and tag together. **Publish release** builds the five platform archives and publishes the GitHub Release once all are ready. Linux archives are built on Ubuntu 22.04.

The repository's Actions token needs write access to contents, and branch and tag rules must allow the release commit and tag to be pushed. The workflows use `GITHUB_TOKEN` and require no additional secret. Keep new tool versions pinned and verify their official release dates and signatures or checksums before updating them. Use releases that are at least seven days old.

If the default branch advances during preparation, the workflow refreshes the branch and replans, up to three push attempts. If preparation still fails, rerun **Prepare release** from the default branch. If the tag already exists and publication fails, run **Publish release** from the default branch and enter that tag. It resumes an existing draft or exits if the release is already public.

See [release push verification](verification/skill/SKILL.md) for the TLA+ model, Lean 4 proof, and Git regression test.
