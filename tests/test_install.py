import hashlib
import io
import json
import os
import platform
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "v0.0.5"


class InstallerTests(unittest.TestCase):
    def setUp(self):
        if platform.system() != "Linux":
            self.skipTest("installer fixture uses Linux release asset names")
        tmp = tempfile.TemporaryDirectory(prefix="create-release-pr-install-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.destination = self.root / "bin"
        self.destination.mkdir()
        self.binary = self.destination / "create-release-pr"
        self.binary.write_bytes(b"existing binary")
        machine = {"arm64": "aarch64", "amd64": "x86_64"}.get(platform.machine(), platform.machine())
        self.asset = f"create-release-pr_{VERSION}_{machine}-unknown-linux-gnu.tar.gz"
        self.archive = self.root / self.asset
        self.metadata = self.root / "release.json"
        self.calls = self.root / "calls.log"
        mocked = self.root / "mock"
        mocked.mkdir()
        curl = mocked / "curl"
        curl.write_text(
            '#!/bin/sh\n'
            'set -eu\n'
            'all="$*"\n'
            'case "$all" in *Bearer*|*fixture-token*) echo "token in argv" >> "$CALLS.auth"; exit 4;; esac\n'
            'while [ "$1" != "--output" ]; do shift; done\n'
            'printf "%s\\n" "$3" >> "$CALLS"\n'
            'case "$all" in *"--header @-"*)\n'
            '  case "$3" in https://api.github.com/*) cat >> "$CALLS.auth";; *) exit 5;; esac\n'
            '  if [ -n "${REJECT_TOKEN:-}" ]; then exit 22; fi;;\n'
            'esac\n'
            'case "$3" in\n'
            '  https://api.github.com/repos/igtm/create-release-pr/releases/*) cp "$METADATA" "$2";;\n'
            '  https://github.com/igtm/create-release-pr/releases/download/*) cp "$ARCHIVE" "$2";;\n'
            '  *) exit 3;;\n'
            'esac\n'
        )
        curl.chmod(0o755)
        self.env = {
            **{name: value for name, value in os.environ.items() if name not in ("GITHUB_TOKEN", "GH_TOKEN")},
            "PATH": f'{mocked}{os.pathsep}{os.environ["PATH"]}',
            "CALLS": str(self.calls),
            "METADATA": str(self.metadata),
            "ARCHIVE": str(self.archive),
        }

    def fixture(self, *, invalid_digest=False, extra_file=False, no_digest=False):
        contents = b"replacement binary"
        with tarfile.open(self.archive, "w:gz") as tar:
            files = ["create-release-pr", "unexpected"] if extra_file else ["create-release-pr"]
            for name in files:
                member = tarfile.TarInfo(name=name)
                member.size = len(contents)
                tar.addfile(member, io.BytesIO(contents))
        digest = "0" * 64 if invalid_digest else hashlib.sha256(self.archive.read_bytes()).hexdigest()
        asset = {"name": self.asset}
        if not no_digest:
            asset["digest"] = f"sha256:{digest}"
        self.metadata.write_text(json.dumps({"tag_name": VERSION, "assets": [asset]}))

    def install(self, *args):
        return subprocess.run(
            ["sh", str(ROOT / "install.sh"), "-b", self.destination, *args],
            env=self.env, check=False, capture_output=True, text=True, timeout=10,
        )

    def test_verified_release_replaces_only_executable(self):
        self.fixture()
        result = self.install("-v", VERSION)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.binary.read_bytes(), b"replacement binary")
        self.assertEqual(self.binary.stat().st_mode & 0o777, 0o755)
        self.assertEqual(list(self.destination.iterdir()), [self.binary])
        self.assertIn(f"/releases/tags/{VERSION}", self.calls.read_text())

    def test_checksum_mismatch_preserves_existing_installation(self):
        self.fixture(invalid_digest=True)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SHA-256", result.stderr)
        self.assertEqual(self.binary.read_bytes(), b"existing binary")

    def test_archive_with_additional_member_is_rejected(self):
        self.fixture(extra_file=True)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exactly one", result.stderr)
        self.assertEqual(list(self.destination.iterdir()), [self.binary])
        self.assertEqual(self.binary.read_bytes(), b"existing binary")

    def test_no_checksum_stops_before_archive_download(self):
        self.fixture(no_digest=True)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No SHA-256 digest", result.stderr)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_token_authenticates_only_the_api_request_through_stdin(self):
        self.fixture()
        self.env["GITHUB_TOKEN"] = "fixture-token"
        result = self.install("-v", VERSION)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "calls.log.auth").read_text(), "Authorization: Bearer fixture-token\n")

    def test_gh_token_wins_and_whitespace_values_are_ignored(self):
        self.fixture()
        self.env.update(GH_TOKEN="gh-value", GITHUB_TOKEN="github-value")
        self.assertEqual(self.install("-v", VERSION).returncode, 0)
        self.assertEqual((self.root / "calls.log.auth").read_text(), "Authorization: Bearer gh-value\n")
        (self.root / "calls.log.auth").unlink()
        self.env.update(GH_TOKEN="two\nlines", GITHUB_TOKEN="has space")
        self.assertEqual(self.install("-v", VERSION).returncode, 0)
        self.assertFalse((self.root / "calls.log.auth").exists())

    def test_rejected_token_falls_back_to_anonymous_lookup(self):
        self.fixture()
        self.env.update(GITHUB_TOKEN="stale-value", REJECT_TOKEN="1")
        result = self.install("-v", VERSION)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("retrying without it", result.stderr)
        self.assertEqual(self.binary.read_bytes(), b"replacement binary")
        self.assertEqual(self.calls.read_text().count("api.github.com"), 2)

    def test_no_token_sends_no_authorization(self):
        self.fixture()
        self.env.pop("GITHUB_TOKEN", None)
        self.env.pop("GH_TOKEN", None)
        result = self.install("-v", VERSION)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "calls.log.auth").exists())

    def test_invalid_tag_is_rejected_before_download(self):
        result = self.install("-v", "master")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls.exists())
