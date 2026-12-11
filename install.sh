#!/bin/sh
exec python3 - "$@" <<'PY'
import argparse
import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = "igtm/create-release-pr"
BINARY = "create-release-pr"
VERSION = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
MAX_BYTES = 64 * 1024 * 1024


def target():
    system = platform.system()
    machine = platform.machine().lower()
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(machine)
    os_target = {"Linux": "unknown-linux-gnu", "Darwin": "apple-darwin", "Windows": "pc-windows-msvc"}.get(system)
    if arch is None or os_target is None or (system == "Windows" and arch != "x86_64"):
        raise ValueError(f"Unsupported platform: {system} {machine}")
    return f"{arch}-{os_target}", BINARY + (".exe" if system == "Windows" else "")


def api_token():
    # Unauthenticated API calls share a small per-IP limit, which busy CI runners exhaust.
    # GH_TOKEN wins, as in the GitHub CLI. A value with inner whitespace is not a token.
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        token = os.environ.get(name, "").strip()
        if token and not any(character.isspace() for character in token):
            return token
    return None


def download(url, destination, token=None):
    # The token goes to curl on stdin, so it never appears in the process list.
    header = ["--header", "@-"] if token else []
    subprocess.run(
        [
            "curl", "--disable", "--fail", "--silent", "--show-error", "--location",
            "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "10",
            "--max-time", "120", "--max-filesize", str(MAX_BYTES), *header,
            "--output", str(destination), url,
        ],
        input=f"Authorization: Bearer {token}\n".encode() if token else None,
        check=True,
    )


def verify_archive(path, expected_digest):
    digest = hashlib.sha256()
    with path.open("rb") as archive:
        for block in iter(lambda: archive.read(1024 * 1024), b""):
            digest.update(block)
    if not hmac.compare_digest(f"sha256:{digest.hexdigest()}", expected_digest):
        raise ValueError("Release archive SHA-256 does not match GitHub release metadata")


def install_binary(path, destination):
    with tarfile.open(path, "r:gz") as archive:
        member = archive.next()
        if (
            member is None or member.name != BINARY or not member.isreg()
            or not 0 < member.size <= MAX_BYTES or archive.next() is not None
        ):
            raise ValueError("Expected exactly one regular executable in the release archive")

        with archive.extractfile(member) as source, tempfile.NamedTemporaryFile(
            prefix=f".{BINARY}-", dir=destination.parent, delete=False
        ) as temporary:
            staging = Path(temporary.name)
            try:
                shutil.copyfileobj(source, temporary)
                temporary.close()
                staging.chmod(0o755)
                os.replace(staging, destination)
            finally:
                staging.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(prog="install.sh")
    parser.add_argument("-b", "--bin-dir", type=Path, default=Path("/usr/local/bin"))
    parser.add_argument("-v", "--version", help="Release tag, for example v0.0.5")
    args = parser.parse_args()
    if args.version and not VERSION.fullmatch(args.version):
        parser.error("expected a release tag in vMAJOR.MINOR.PATCH format")

    triple, executable = target()
    with tempfile.TemporaryDirectory(prefix=f"{BINARY}-") as temporary:
        workspace = Path(temporary)
        metadata = workspace / "release.json"
        query = f"tags/{args.version}" if args.version else "latest"
        api = f"https://api.github.com/repos/{REPO}/releases/{query}"
        token = api_token()
        try:
            download(api, metadata, token)
        except subprocess.CalledProcessError:
            if not token:
                raise
            # A stale token, or one for another GitHub host, must not break installs that work anonymously.
            print(f"{BINARY}: GitHub rejected the token in GH_TOKEN or GITHUB_TOKEN; retrying without it", file=sys.stderr)
            download(api, metadata)
        release = json.loads(metadata.read_text(encoding="utf-8"))
        tag = release.get("tag_name")
        if release.get("draft") or release.get("prerelease") or not isinstance(tag, str) or not VERSION.fullmatch(tag):
            raise ValueError("GitHub did not return a stable published release")
        if args.version and tag != args.version:
            raise ValueError("GitHub returned a different release tag")

        name = f"{BINARY}_{tag}_{triple}.tar.gz"
        matches = [asset for asset in release["assets"] if asset["name"] == name]
        digest = matches[0].get("digest", "") if len(matches) == 1 else ""
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError(f"No SHA-256 digest available for release asset {name}")
        archive = workspace / name
        download(f"https://github.com/{REPO}/releases/download/{tag}/{name}", archive)
        verify_archive(archive, digest)
        destination = args.bin_dir / executable
        install_binary(archive, destination)
    print(f"Installed {tag} to {destination}")


try:
    main()
except (OSError, ValueError, KeyError, subprocess.CalledProcessError, tarfile.TarError) as error:
    print(f"{BINARY}: {error}", file=sys.stderr)
    sys.exit(1)
PY
