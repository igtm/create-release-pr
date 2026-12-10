import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from release import release_bump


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

    def test_prepare_and_verify_in_git_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            output = repo / "output"

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

            def script(*args, pull_requests=()):
                return subprocess.run(
                    [sys.executable, str(ROOT / "scripts/release.py"), *args],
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
            (repo / "Cargo.toml").write_text('[package]\nname = "create-release-pr"\nversion = "0.0.4"\n')
            (repo / "Cargo.lock").write_text(
                'version = 3\n\n[[package]]\nname = "create-release-pr"\nversion = "0.0.4"\n'
                '\n[[package]]\nname = "dependency"\nversion = "0.0.4"\nsource = "registry+test"\n'
            )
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
            self.assertEqual(no_release.returncode, 0, no_release.stderr)
            self.assertFalse(output.exists())

            result = script("prepare", pull_requests=pending)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_text(), "tag=v0.1.0\n")
            self.assertIn('name = "dependency"\nversion = "0.0.4"', (repo / "Cargo.lock").read_text())
            git("commit", "--quiet", "-am", "Release v0.1.0")
            git("tag", "v0.1.0")
            output.unlink()

            verified = script("verify", "v0.1.0")
            self.assertEqual(verified.returncode, 0, verified.stderr)
            self.assertIn(f"sha={git('rev-parse', 'HEAD')}\n", output.read_text())
            self.assertIn("rust=", output.read_text())
            self.assertNotEqual(script("verify", "v0.0.10").returncode, 0)
            self.assertNotEqual(script("verify", "v0.1.0^{tree}").returncode, 0)
            self.assertNotEqual(script("verify", "v0.1.9").returncode, 0)
            git("switch", "--quiet", "--detach", old)
            self.assertNotEqual(script("verify", "v0.1.0").returncode, 0)
            git("switch", "--quiet", "-")
            output.unlink()

            again = script("prepare", pull_requests=pending)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
