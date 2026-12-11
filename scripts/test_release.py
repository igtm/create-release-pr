import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from release import TARGETS, check_archives, release_bump


ROOT = Path(__file__).resolve().parents[1]


def pr(sha, *labels, merged=True):
    return {
        "number": 42,
        "merge_commit_sha": sha,
        "merged_at": "2026-07-01T00:00:00Z" if merged else None,
        "labels": [{"name": label} for label in labels],
    }


class ReleaseTests(unittest.TestCase):
    def test_highest_pending_label(self):
        pull_requests = [
            pr("old", "release:major"), pr("patch", "release:patch"),
            pr("minor", "release:minor"), pr("closed", "release:major", merged=False),
        ]
        self.assertEqual(release_bump(pull_requests, {"patch", "minor", "closed"}), 1)
        self.assertIsNone(release_bump(pull_requests, set()))

    def test_conflicting_labels_fail(self):
        with self.assertRaisesRegex(ValueError, "PR #42"):
            release_bump([pr("merge", "release:patch", "release:minor")], {"merge"})

    def test_prepare_verify_and_set_version_in_git_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            output = repo / "output"

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

            def script(*args, pull_requests=()):
                return subprocess.run(
                    [sys.executable, "-B", str(ROOT / "scripts/release.py"), *args],
                    cwd=repo,
                    env={**os.environ, "GITHUB_OUTPUT": str(output)},
                    input="\n".join(map(json.dumps, pull_requests)),
                    text=True,
                    capture_output=True,
                )

            git("init", "--quiet")
            git("config", "user.name", "Release Tests")
            git("config", "user.email", "tests@example.com")
            git("config", "commit.gpgsign", "false")
            git("config", "tag.gpgsign", "false")
            manifest = '[package]\nname = "create-release-pr"\nversion = "0.0.4"\nrust-version = "1.80"\n'
            lockfile = (
                'version = 3\n\n[[package]]\nname = "create-release-pr"\nversion = "0.0.4"\n'
                '\n[[package]]\nname = "dependency"\nversion = "0.0.4"\nsource = "registry+test"\n'
            )
            (repo / "Cargo.toml").write_text(manifest)
            (repo / "Cargo.lock").write_text(lockfile)
            (repo / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "1.94.0"\n')
            git("add", "--all")
            git("commit", "--quiet", "-m", "Baseline")
            old = git("rev-parse", "HEAD")
            git("tag", "v0.0.9")
            git("tag", "v0.0.10")
            git("commit", "--quiet", "--allow-empty", "-m", "Merge feature")
            new = git("rev-parse", "HEAD")

            pending = [pr(old, "release:major"), pr(new, "release:minor")]
            no_release = script("prepare", pull_requests=[pr(new, "documentation")])
            self.assertEqual((no_release.returncode, no_release.stdout), (0, ""), no_release.stderr)

            # Planning only prints the tag. The manifest and lock stay as committed.
            result = script("prepare", pull_requests=pending)
            self.assertEqual((result.returncode, result.stdout), (0, "v0.1.0\n"), result.stderr)
            self.assertEqual(git("status", "--porcelain"), "")
            self.assertFalse(output.exists())

            git("tag", "v0.1.0")
            verified = script("verify", "v0.1.0")
            self.assertEqual(verified.returncode, 0, verified.stderr)
            self.assertIn(f"sha={new}\n", output.read_text())
            self.assertIn("rust=1.94.0\n", output.read_text())
            for invalid in ["v0.1.9", "v0.1.0^{tree}", "0.1.0"]:
                self.assertNotEqual(script("verify", invalid).returncode, 0, invalid)
            git("switch", "--quiet", "--detach", old)
            self.assertNotEqual(script("verify", "v0.1.0").returncode, 0)
            git("switch", "--quiet", "-")

            again = script("prepare", pull_requests=pending)
            self.assertEqual((again.returncode, again.stdout), (0, ""), again.stderr)

            # A tag on another history must not be reused for this one.
            side = git("commit-tree", "-p", old, "-m", "side", f"{old}^{{tree}}")
            git("tag", "v0.1.1", side)
            git("commit", "--quiet", "--allow-empty", "-m", "Merge fix")
            clash = script("prepare", pull_requests=[pr(git("rev-parse", "HEAD"), "release:patch")])
            self.assertNotEqual(clash.returncode, 0)
            self.assertIn("already exists", clash.stderr)

            stamped = script("set-version", "v0.1.0")
            self.assertEqual(stamped.returncode, 0, stamped.stderr)
            self.assertEqual(
                (repo / "Cargo.toml").read_text(),
                manifest.replace('version = "0.0.4"', 'version = "0.1.0"'),
            )
            self.assertIn('name = "create-release-pr"\nversion = "0.1.0"', (repo / "Cargo.lock").read_text())
            self.assertIn('name = "dependency"\nversion = "0.0.4"', (repo / "Cargo.lock").read_text())
            self.assertNotEqual(script("set-version", "latest").returncode, 0)

            # Build runners on Ubuntu 22.04 and Windows have Python without tomllib.
            without_tomllib = subprocess.run(
                [sys.executable, "-B", "-c",
                 "import runpy, sys; sys.modules['tomllib'] = None; "
                 "sys.argv = ['release.py', 'set-version', 'v0.2.0']; "
                 f"runpy.run_path({str(ROOT / 'scripts/release.py')!r}, run_name='__main__')"],
                cwd=repo, capture_output=True, text=True,
            )
            self.assertEqual(without_tomllib.returncode, 0, without_tomllib.stderr)
            self.assertIn('version = "0.2.0"', (repo / "Cargo.toml").read_text())

    @unittest.skipUnless(os.name == "posix", "requires Bash")
    def test_prepare_script_tags_the_planned_commit_through_the_api(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "repo"
            calls = root / "calls"
            output = root / "output"

            def git(*args):
                return subprocess.run(
                    ["git", "-c", "user.name=Tests", "-c", "user.email=tests@example.com",
                     "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                    cwd=repo, check=True, text=True, capture_output=True,
                ).stdout.strip()

            repo.mkdir()
            git("init", "--quiet")
            (repo / "scripts").mkdir()
            (repo / "scripts/release.py").write_bytes((ROOT / "scripts/release.py").read_bytes())
            (repo / "Cargo.toml").write_text('[package]\nname = "create-release-pr"\nversion = "0.0.5"\n')
            (repo / "Cargo.lock").write_text('version = 3\n[[package]]\nname = "create-release-pr"\nversion = "0.0.5"\n')
            git("add", ".")
            git("commit", "--quiet", "-m", "Merge labeled PR")
            merged = git("rev-parse", "HEAD")

            # The fake gh lists the PRs for GET and records every write.
            fake_gh = root / "gh"
            fake_gh.write_text(
                '#!/bin/sh\n'
                'printf "%s\\n" "$*" >> "$CALLS"\n'
                'case "$*" in *"--method GET"*) printf "%s\\n" "$PR_JSON"; exit 0;; esac\n'
                'exit "${GH_EXIT:-0}"\n'
            )
            fake_gh.chmod(0o755)
            env = {
                **os.environ,
                "PATH": f'{root}{os.pathsep}{os.environ["PATH"]}',
                "DEFAULT_BRANCH": "master",
                "GITHUB_REPOSITORY": "test/repo",
                "GITHUB_OUTPUT": str(output),
                "CALLS": str(calls),
                "PR_JSON": json.dumps(pr(merged, "release:patch")),
            }

            def run(**extra):
                return subprocess.run(
                    ["bash", str(ROOT / "scripts/prepare-release.sh")],
                    cwd=repo, env={**env, **extra}, capture_output=True, text=True,
                )

            result = run()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(output.read_text(), "tag=v0.0.6\n")
            post = calls.read_text().splitlines()[-1]
            self.assertIn("--method POST repos/test/repo/git/refs", post)
            self.assertIn(f"ref=refs/tags/v0.0.6 -f sha={merged}", post)
            self.assertEqual(git("status", "--porcelain"), "")
            self.assertEqual(git("rev-parse", "HEAD"), merged)

            output.unlink()
            calls.unlink()
            unlabeled = run(PR_JSON=json.dumps(pr(merged, "documentation")))
            self.assertEqual(unlabeled.returncode, 0, unlabeled.stderr)
            self.assertFalse(output.exists())
            self.assertNotIn("POST", calls.read_text())

            # When the API refuses the tag (for example, it already exists), nothing is published.
            refused = run(GH_EXIT="1")
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("--method POST", calls.read_text())
            self.assertFalse(output.exists())


def write_archive(path, *members):
    with tarfile.open(path, "w:gz") as archive:
        for name, contents in members:
            member = tarfile.TarInfo(name)
            member.size = len(contents)
            archive.addfile(member, io.BytesIO(contents))


class ArchiveTests(unittest.TestCase):
    tag = "v1.2.3"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dist = self.root / "dist"
        self.dist.mkdir()

    def archive(self, target):
        return self.dist / f"create-release-pr_{self.tag}_{target}.tar.gz"

    def oversized(self, path):
        with tarfile.open(path, "w:gz") as archive:
            member = tarfile.TarInfo("create-release-pr")
            member.size = 64 * 1024 * 1024 + 1
            archive.addfile(member, io.BytesIO(bytes(member.size)))

    def write_release(self):
        for target in TARGETS:
            write_archive(self.archive(target), ("create-release-pr", b"binary"))

    def test_release_with_one_executable_per_target_passes(self):
        self.write_release()
        check_archives(self.dist, self.tag)

    def test_apple_double_member_is_rejected(self):
        self.write_release()
        write_archive(
            self.archive("aarch64-apple-darwin"),
            ("._create-release-pr", b"metadata"), ("create-release-pr", b"binary"),
        )
        with self.assertRaisesRegex(ValueError, "aarch64-apple-darwin.*only the create-release-pr"):
            check_archives(self.dist, self.tag)

    def test_missing_extra_empty_or_corrupt_archives_are_rejected(self):
        first = TARGETS[0]
        cases = {
            "missing": (lambda: self.archive(first).unlink(), "Missing: create-release-pr_v1.2.3_" + first),
            "extra": (lambda: write_archive(self.dist / "notes.tar.gz", ("create-release-pr", b"x")),
                      "Unexpected: notes.tar.gz"),
            "other tag": (lambda: self.archive(first).rename(self.dist / f"create-release-pr_v9.9.9_{first}.tar.gz"),
                          "Unexpected: create-release-pr_v9.9.9_"),
            "empty": (lambda: write_archive(self.archive(first), ("create-release-pr", b"")), "of 0 bytes"),
            "too large": (lambda: self.oversized(self.archive(first)), f"of {64 * 1024 * 1024 + 1} bytes"),
            "large download": (lambda: self.archive(first).write_bytes(bytes(64 * 1024 * 1024 + 1)),
                               "larger than"),
            "renamed": (lambda: write_archive(self.archive(first), ("bin/create-release-pr", b"x")),
                        "found ['bin/create-release-pr']"),
            "corrupt": (lambda: self.archive(first).write_bytes(b"not gzip"), "not a readable gzip tar"),
        }
        for name, (damage, message) in cases.items():
            with self.subTest(name):
                for path in self.dist.iterdir():
                    path.unlink()
                self.write_release()
                damage()
                with self.assertRaises(ValueError) as caught:
                    check_archives(self.dist, self.tag)
                self.assertIn(message, str(caught.exception))
        with self.assertRaisesRegex(ValueError, "does not exist"):
            check_archives(self.root / "missing", self.tag)

    def test_command_line_reports_failure(self):
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/release.py"), "check-archives", str(self.dist), self.tag],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Missing", result.stderr)

    @unittest.skipUnless(shutil.which("bash") and shutil.which("tar"), "requires Bash and tar")
    def test_packaging_produces_an_installable_archive(self):
        binary = self.root / "built"
        binary.write_bytes(b"binary")
        if platform.system() == "Darwin":
            # Reproduce the extended attribute that made macOS tar add an AppleDouble member.
            subprocess.run(["xattr", "-w", "com.example.provenance", "1", str(binary)], check=True)
        env = {name: value for name, value in os.environ.items() if name != "COPYFILE_DISABLE"}
        for target in TARGETS:
            subprocess.run(
                ["bash", str(ROOT / "scripts/package-release.sh"), str(binary), self.tag, target, str(self.dist)],
                check=True, env=env,
            )
        check_archives(self.dist, self.tag)
        with tarfile.open(self.archive(TARGETS[0])) as archive:
            self.assertEqual(archive.extractfile("create-release-pr").read(), b"binary")

    def test_release_workflow_builds_every_checked_target(self):
        workflow = (ROOT / ".github/workflows/publish-release.yml").read_text()
        self.assertEqual(tuple(re.findall(r"target: ([\w-]+)\}", workflow)), TARGETS)


if __name__ == "__main__":
    unittest.main()
