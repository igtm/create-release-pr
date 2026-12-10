# create-release-pr

PullRequest generation tool for Git Flow

![image](./docs/pr-example.png "image")

# Installation

### curl

```sh
sudo curl -sfL https://raw.githubusercontent.com/igtm/create-release-pr/master/install.sh | sudo sh -s -- -b=/usr/local/bin
```

if you want to download old version, pass `-v` argument.

```sh
sudo curl -sfL https://raw.githubusercontent.com/igtm/create-release-pr/master/install.sh | sudo sh -s -- -b=/usr/local/bin -v=v0.0.2
```

# Usage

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
cargo clippy --locked --all-targets --all-features -- -D warnings
cargo test --locked --release --all-features
cargo build --locked --release
python3 -B -m unittest discover -s tests -v
python3 -B -m unittest discover -s scripts
```

The CLI integration tests use Git, OpenSSL, and a local HTTPS fixture. See the
[CLI verification guide](verification/cli/SKILL.md) for the covered commands and how to reproduce failures.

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
