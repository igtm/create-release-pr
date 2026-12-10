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
            self.assertEqual(no_release.stdout, "")
            self.assertFalse(output.exists())

            result = script("prepare", pull_requests=pending)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "v0.1.0\n")
            self.assertIn('name = "dependency"\nversion = "0.0.4"', (repo / "Cargo.lock").read_text())
            git("commit", "--quiet", "-am", "Release v0.1.0")
            git("tag", "v0.1.0")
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
            self.assertEqual(again.stdout, "")
            self.assertFalse(output.exists())

    @unittest.skipUnless(os.name == "posix", "requires Bash and Git hooks")
    def test_release_replans_after_remote_branch_advances(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            origin = root / "origin.git"
            checkout = root / "release"
            incoming = root / "incoming"
            output = root / "output"

            def run(cwd, *args, env=None):
                return subprocess.run(
                    args, cwd=cwd, env=env, check=True, text=True, capture_output=True
                ).stdout.strip()

            def git(cwd, *args):
                return run(cwd, "git", "-c", "commit.gpgsign=false", *args)

            git(root, "init", "--bare", "--initial-branch=master", str(origin))
            git(root, "clone", str(origin), str(checkout))
            (checkout / "scripts").mkdir()
            (checkout / "scripts/release.py").write_bytes((ROOT / "scripts/release.py").read_bytes())
            (checkout / "Cargo.toml").write_text('[package]\nname = "create-release-pr"\nversion = "0.0.4"\n')
            (checkout / "Cargo.lock").write_text('version = 3\n[[package]]\nname = "create-release-pr"\nversion = "0.0.4"\n')
            git(checkout, "add", ".")
            git(checkout, "-c", "user.name=Tests", "-c", "user.email=tests@example.com", "commit", "-m", "Merge labeled PR")
            merged_sha = git(checkout, "rev-parse", "HEAD")
            git(checkout, "push", "origin", "HEAD:master")
            git(root, "clone", str(origin), str(incoming))
            git(incoming, "-c", "user.name=Tests", "-c", "user.email=tests@example.com", "commit", "--allow-empty", "-m", "Advance master")
            incoming_sha = git(incoming, "rev-parse", "HEAD")

            fake_gh = root / "gh"
            fake_gh.write_text(
                '#!/bin/sh\nset -e\n'
                'if [ ! -f "$ADVANCED" ]; then\n'
                '  git -C "$INCOMING" push origin HEAD:master\n'
                '  touch "$ADVANCED"\n'
                'fi\n'
                'printf "%s\\n" "$PR_JSON"\n'
            )
            fake_gh.chmod(0o755)
            env = {
                **os.environ,
                "PATH": f'{root}{os.pathsep}{os.environ["PATH"]}',
                "DEFAULT_BRANCH": "master",
                "GITHUB_REPOSITORY": "test/repo",
                "GITHUB_OUTPUT": str(output),
                "ADVANCED": str(root / "advanced"),
                "INCOMING": str(incoming),
                "PR_JSON": json.dumps(pr(merged_sha, "release:patch")),
            }
            command = ["bash", str(ROOT / "scripts/prepare-release.sh")]
            reject_tag = origin / "hooks/update"
            reject_tag.write_text('#!/bin/sh\ncase "$1" in refs/tags/*) exit 1;; esac\n')
            reject_tag.chmod(0o755)
            (root / "advanced").touch()
            rejected = subprocess.run(command, cwd=checkout, env=env, capture_output=True, text=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertFalse(output.exists())
            self.assertEqual(git(origin, "rev-parse", "master"), merged_sha)
            self.assertEqual(git(origin, "tag", "--list"), "")
            reject_tag.unlink()
            (root / "advanced").unlink()
            git(checkout, "checkout", "--detach", "origin/master")

            retried = subprocess.run(command, cwd=checkout, env=env, capture_output=True, text=True)
            self.assertEqual(retried.returncode, 0, retried.stdout + retried.stderr)
            git(incoming, "fetch", "--tags", "origin")
            self.assertEqual(output.read_text(), "tag=v0.0.5\n")
            self.assertEqual(git(incoming, "rev-parse", "v0.0.5^"), incoming_sha)
            self.assertEqual(
                git(incoming, "rev-parse", "v0.0.5^{commit}"),
                git(incoming, "rev-parse", "origin/master"),
            )


if __name__ == "__main__":
    unittest.main()
