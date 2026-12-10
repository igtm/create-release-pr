"""Verify Cargo.lock against the official crates.io index before fetching crates."""

import argparse
import json
import re
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
AGENT = "create-release-pr dependency verification"


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": AGENT}), timeout=15) as response:
        return response.read()


def registry_record(name, version):
    if len(name) <= 2:
        path = f"{len(name)}/{name}"
    elif len(name) == 3:
        path = f"3/{name[0]}/{name}"
    else:
        path = f"{name[:2]}/{name[2:4]}/{name}"
    for line in fetch(f"https://index.crates.io/{path}").splitlines():
        record = json.loads(line)
        if record["vers"] == version:
            return record
    raise ValueError(f"version missing from official index: {version}")


def verify(package, cutoff):
    name, version = package["name"], package["version"]
    if package["source"] != REGISTRY or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("expected a crates.io registry package")
    record = registry_record(name.lower(), version)
    if record["cksum"] != package.get("checksum"):
        raise ValueError("checksum differs from the official index")
    if record["yanked"]:
        raise ValueError("version has been yanked")
    published = record.get("pubtime")
    if not published:
        metadata = json.loads(fetch(f"https://crates.io/api/v1/crates/{name}/{version}"))
        published = metadata["version"]["created_at"]
    if datetime.fromisoformat(published.replace("Z", "+00:00")) > cutoff:
        raise ValueError(f"version was released less than seven days ago ({published})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lockfile", nargs="?", default="Cargo.lock", help="path, or - for stdin")
    args = parser.parse_args()
    text = sys.stdin.read() if args.lockfile == "-" else Path(args.lockfile).read_text(encoding="utf-8")
    packages = [package for package in tomllib.loads(text)["package"] if "source" in package]
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)

    def check(package):
        try:
            verify(package, cutoff)
        except (OSError, ValueError, KeyError) as error:
            return f"{package['name']} {package['version']}: {error}"
        return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        failures = [error for error in pool.map(check, packages) if error]
    if failures:
        sys.exit("\n".join(failures))
    print(f"Verified the checksums, release age, and yank status of {len(packages)} locked crates.")


if __name__ == "__main__":
    main()
