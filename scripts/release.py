"""Plan releases from merged PR labels, verify release tags, and check release archives.

A release is a tag on a default-branch commit. The repository's Cargo version is
not committed per release: the build sets it from the tag with set-version.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

PACKAGE = "create-release-pr"
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
RELEASE_LABELS = {"release:major": 0, "release:minor": 1, "release:patch": 2}
MAX_BYTES = 64 * 1024 * 1024  # install.sh refuses larger executables
TARGETS = (
    "x86_64-unknown-linux-gnu",
    "aarch64-unknown-linux-gnu",
    "x86_64-pc-windows-msvc",
    "x86_64-apple-darwin",
    "aarch64-apple-darwin",
)


def toml(text):
    # Imported here so that set-version also runs on Python 3.9 and 3.10, which the
    # Ubuntu 22.04 and Windows build runners provide.
    import tomllib

    return tomllib.loads(text)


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
    package = toml(manifest)["package"]
    lock_packages = [
        item for item in toml(lockfile)["package"]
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
        package = toml(section)["package"]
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
    """Print the next tag for HEAD, or nothing when no labeled PR is waiting for release."""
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

    # Releases before v0.0.6 committed the version, so the manifest can still be the newest.
    manifest = Path("Cargo.toml").read_text(encoding="utf-8")
    lockfile = Path("Cargo.lock").read_text(encoding="utf-8")
    current = max(last_version, version_parts(cargo_version(manifest, lockfile)))
    bumped = (*current[:bump], current[bump] + 1, *([0] * (2 - bump)))
    tag = "v" + ".".join(map(str, bumped))
    if git("tag", "--list", tag).strip():
        raise ValueError(f"Release tag {tag} already exists on another history")
    print(tag)


def set_version(tag):
    """Write the tag's version into Cargo.toml and Cargo.lock of the checkout being built.

    This runs on the build runners, so it uses only text edits that Python 3.9 supports.
    """
    if not tag.startswith("v"):
        raise ValueError("Expected a tag starting with v")
    version = tag[1:]
    version_parts(version)
    manifest_path, lock_path = Path("Cargo.toml"), Path("Cargo.lock")
    manifest = manifest_path.read_text(encoding="utf-8")
    sections = re.split(r"(?m)(?=^\[)", manifest)
    packages = [index for index, section in enumerate(sections) if section.partition("\n")[0].strip() == "[package]"]
    if len(packages) != 1 or not re.search(rf'(?m)^name[ \t]*=[ \t]*"{PACKAGE}"', sections[packages[0]]):
        raise ValueError(f"Cargo.toml must have one [package] named {PACKAGE}")
    sections[packages[0]], count = re.subn(
        r'(?m)^(version[ \t]*=[ \t]*)"[^"\n]+"', rf'\g<1>"{version}"', sections[packages[0]]
    )
    if count != 1:
        raise ValueError("Cargo.toml [package] must have one version")
    # The local package is the only lock entry with this name and no source line.
    lockfile, count = re.subn(
        rf'(?m)^(\[\[package\]\]\nname = "{PACKAGE}"\nversion = )"[^"\n]+"(\n(?!source = ))',
        rf'\g<1>"{version}"\g<2>',
        lock_path.read_text(encoding="utf-8"),
    )
    if count != 1:
        raise ValueError(f"Cargo.lock must have one local {PACKAGE} package")
    manifest_path.write_text("".join(sections), encoding="utf-8")
    lock_path.write_text(lockfile, encoding="utf-8")


def verify(tag):
    """Check that a release tag names a default-branch commit, and output that commit."""
    if not tag.startswith("v"):
        raise ValueError("Expected a tag starting with v")
    version_parts(tag[1:])
    commit = git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}").strip()
    git("merge-base", "--is-ancestor", commit, "HEAD")
    rust_version = toml(Path("rust-toolchain.toml").read_text(encoding="utf-8"))["toolchain"]["channel"]
    version_parts(rust_version)
    output("sha", commit)
    output("rust", rust_version)


def check_archives(directory, tag):
    """Reject a release whose archives install.sh would refuse, before anything is published."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError(f"Release archive directory {directory} does not exist")
    expected = {f"{PACKAGE}_{tag}_{target}.tar.gz" for target in TARGETS}
    found = {path.name for path in directory.iterdir()}
    if found != expected:
        missing = ", ".join(sorted(expected - found)) or "none"
        unexpected = ", ".join(sorted(found - expected)) or "none"
        raise ValueError(f"Release archives differ. Missing: {missing}. Unexpected: {unexpected}")
    for name in sorted(expected):
        if (directory / name).stat().st_size > MAX_BYTES:
            raise ValueError(f"{name} is larger than the {MAX_BYTES} bytes install.sh downloads")
        try:
            with tarfile.open(directory / name, "r:gz") as archive:
                members = archive.getmembers()
        except tarfile.TarError as error:
            raise ValueError(f"{name} is not a readable gzip tar archive: {error}") from error
        if len(members) != 1 or members[0].name != PACKAGE or not members[0].isreg():
            names = [member.name for member in members]
            raise ValueError(f"{name} must contain only the {PACKAGE} executable, found {names}")
        if not 0 < members[0].size <= MAX_BYTES:
            raise ValueError(f"{name} contains a {PACKAGE} executable of {members[0].size} bytes, outside 1..{MAX_BYTES}")


def output(name, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        raise ValueError("GITHUB_OUTPUT must name the file that receives step outputs")
    with open(path, "a", encoding="utf-8") as out:
        print(f"{name}={value}", file=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare")
    commands.add_parser("verify").add_argument("tag")
    commands.add_parser("set-version").add_argument("tag")
    archives = commands.add_parser("check-archives")
    archives.add_argument("directory")
    archives.add_argument("tag")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(json.loads(line) for line in sys.stdin)
        elif args.command == "verify":
            verify(args.tag)
        elif args.command == "set-version":
            set_version(args.tag)
        else:
            check_archives(args.directory, args.tag)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
