"""Plan releases from merged PR labels and verify release tags."""

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

PACKAGE = "create-release-pr"
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
RELEASE_LABELS = {"release:major": 0, "release:minor": 1, "release:patch": 2}


def git(*args):
    return subprocess.run(["git", *args], check=True, text=True, stdout=subprocess.PIPE).stdout


def version_parts(version):
    match = VERSION.fullmatch(version)
    if not match:
        raise ValueError(f"Expected a stable version, got {version!r}")
    return tuple(map(int, match.groups()))


def release_bump(pull_requests, commits):
    bumps = []
    for pr in pull_requests:
        if not pr["merged_at"] or pr["merge_commit_sha"] not in commits:
            continue
        labels = RELEASE_LABELS.keys() & {label["name"] for label in pr["labels"]}
        if len(labels) > 1:
            raise ValueError(f"PR #{pr['number']} must have at most one release label")
        bumps.extend(RELEASE_LABELS[label] for label in labels)
    return min(bumps, default=None)


def cargo_version(manifest, lockfile):
    package = tomllib.loads(manifest)["package"]
    lock_packages = [
        item for item in tomllib.loads(lockfile)["package"]
        if item["name"] == PACKAGE and "source" not in item
    ]
    if package["name"] != PACKAGE or [item["version"] for item in lock_packages] != [package["version"]]:
        raise ValueError("Cargo.toml and Cargo.lock must agree on the local package version")
    return package["version"]


def update_version(text, table, version):
    sections = re.split(r"(?m)(?=^\[)", text)
    for index, section in enumerate(sections):
        if section.partition("\n")[0].strip() != table:
            continue
        package = tomllib.loads(section)["package"]
        if isinstance(package, list):
            package = package[0]
        if package["name"] != PACKAGE or "source" in package:
            continue
        sections[index], count = re.subn(
            r'(?m)^([ \t]*version[ \t]*=[ \t]*)"[^"\n]+"',
            lambda match: f'{match[1]}"{version}"',
            section,
        )
        if count == 1:
            return "".join(sections)
        break
    raise ValueError(f"Could not update the {PACKAGE} version in {table}")


def prepare(pull_requests):
    tags = [
        (version_parts(tag[1:]), tag)
        for tag in git("tag", "--merged", "HEAD", "--list", "v*").splitlines()
        if VERSION.fullmatch(tag[1:])
    ]
    last_version, last_tag = max(tags, default=((0, 0, 0), None))
    revision = f"{last_tag}..HEAD" if last_tag else "HEAD"
    commits = set(git("rev-list", revision).splitlines())
    bump = release_bump(pull_requests, commits)
    if bump is None:
        print("No merged PRs since the last version tag require a release.", file=sys.stderr)
        return

    manifest_path = Path("Cargo.toml")
    lock_path = Path("Cargo.lock")
    manifest = manifest_path.read_text(encoding="utf-8")
    lockfile = lock_path.read_text(encoding="utf-8")
    current = max(last_version, version_parts(cargo_version(manifest, lockfile)))
    bumped = (*current[:bump], current[bump] + 1, *([0] * (2 - bump)))
    next_version = ".".join(map(str, bumped))
    tag = f"v{next_version}"
    if git("tag", "--list", tag).strip():
        raise ValueError(f"Release tag {tag} already exists on another history")

    manifest = update_version(manifest, "[package]", next_version)
    lockfile = update_version(lockfile, "[[package]]", next_version)
    if cargo_version(manifest, lockfile) != next_version:
        raise ValueError("Updated Cargo version does not match the release tag")
    manifest_path.write_text(manifest, encoding="utf-8")
    lock_path.write_text(lockfile, encoding="utf-8")
    print(tag)


def verify(tag):
    if not tag.startswith("v"):
        raise ValueError("Expected a tag starting with v")
    version_parts(tag[1:])
    commit = git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}").strip()
    git("merge-base", "--is-ancestor", commit, "HEAD")
    if cargo_version(git("show", f"{commit}:Cargo.toml"), git("show", f"{commit}:Cargo.lock")) != tag[1:]:
        raise ValueError("Tagged Cargo version does not match the release tag")
    rust_version = tomllib.loads(Path("rust-toolchain.toml").read_text(encoding="utf-8"))["toolchain"]["channel"]
    version_parts(rust_version)
    output("sha", commit)
    output("rust", rust_version)


def output(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        print(f"{name}={value}", file=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare")
    commands.add_parser("verify").add_argument("tag")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(json.loads(line) for line in sys.stdin)
        else:
            verify(args.tag)
    except (ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
