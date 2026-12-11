"""Drive the release binary against temporary Git repositories and a local HTTPS API."""

import http.server
import json
import os
import shlex
import socketserver
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "fixture-token"
OWNER = "fixture"
REPOSITORY = "project"
PULLS = f"/repos/{OWNER}/{REPOSITORY}/pulls"
HOST = "api.github.com"
API = f"https://{HOST}{PULLS}"


class GitHubFixture:
    def __init__(self, directory):
        self.directory = directory
        self.requests = []
        self.connect_hosts = []
        self.replies = {}

        self.openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key",
                     "-out", "ca.pem", "-subj", "/CN=create-release-pr tests", "-days", "1")
        self.openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key",
                     "-out", "leaf.csr", "-subj", f"/CN={HOST}")
        (directory / "extensions").write_text(f"subjectAltName=DNS:{HOST}\nextendedKeyUsage=serverAuth\n")
        self.openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
                     "-CAcreateserial", "-out", "leaf.pem", "-days", "1", "-extfile", "extensions")
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(directory / "leaf.pem", directory / "leaf.key")
        fixture = self

        class APIHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_api(self):
                url = urlsplit(self.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                fixture.requests.append(
                    (self.command, url.path, parse_qs(url.query), json.loads(raw) if raw else None)
                )
                if self.headers.get("Authorization", "").split()[-1:] != [TOKEN]:
                    status, payload = 401, {"message": "Invalid fixture token"}
                else:
                    status, payload = fixture.replies.get(
                        (self.command, url.path), (404, {"message": f"Unexpected request: {self.path}"})
                    )
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if status == 302:
                    self.send_header("Location", payload["location"])
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PATCH = do_PUT = handle_api

        class Proxy(socketserver.StreamRequestHandler):
            def handle(self):
                request = self.rfile.readline().split()
                if request[:1] == [b"CONNECT"]:
                    fixture.connect_hosts.append(request[1])
                while self.rfile.readline() not in (b"\r\n", b""):
                    pass
                if request[:2] != [b"CONNECT", f"{HOST}:443".encode()]:
                    self.wfile.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                    return
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                with tls.wrap_socket(self.request, server_side=True) as connection:
                    APIHandler(connection, self.client_address, self.server)

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Proxy)
        self.server.daemon_threads = True
        self.worker = threading.Thread(target=self.server.serve_forever)
        self.worker.start()

    def openssl(self, *args):
        subprocess.run(["openssl", *args], cwd=self.directory, check=True, capture_output=True)

    def environment(self):
        proxy = f"http://127.0.0.1:{self.server.server_address[1]}"
        return {
            "HTTPS_PROXY": proxy, "https_proxy": proxy, "NO_PROXY": "", "no_proxy": "",
            "SSL_CERT_FILE": str(self.directory / "ca.pem"), "GITHUB_TOKEN": TOKEN,
        }

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()


def pull_request(number, state="closed", merged=False, body=None):
    url_fields = (
        "avatar_url url html_url followers_url following_url gists_url starred_url "
        "subscriptions_url organizations_url repos_url events_url received_events_url"
    )
    return {
        "id": number, "number": number, "url": f"{API}/{number}", "state": state, "body": body,
        "html_url": f"https://github.com/{OWNER}/{REPOSITORY}/pull/{number}",
        "merged_at": "2025-01-04T12:00:00Z" if merged else None,
        "head": {"ref": "head", "sha": "head"}, "base": {"ref": "base", "sha": "base"},
        "user": {
            "id": number, "node_id": f"user-{number}", "login": f"user{number}",
            "gravatar_id": "", "site_admin": False, "type": "User",
            **{field: API for field in url_fields.split()},
        },
    }


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="create-release-pr-cli-")
        cls.addClassCleanup(tmp.cleanup)
        cls.directory = Path(tmp.name)
        cls.binary = Path(os.environ.get("CREATE_RELEASE_PR_BIN", ROOT / "target/release/create-release-pr")).resolve()
        if not cls.binary.is_file():
            raise RuntimeError("Build the CLI first with cargo build --locked --release")
        cls.api = GitHubFixture(cls.directory)
        cls.addClassCleanup(cls.api.close)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.directory)
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.origin = self.work / "origin.git"
        self.ssh_log = self.work / "ssh.log"
        self.fail_fetch = self.work / "fail-fetch"
        self.env = {
            **os.environ, **self.api.environment(), "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_SSH_VARIANT": "ssh",
            "GH_TOKEN": "fixture-secondary-token",
            "FIXTURE_ORIGIN": str(self.origin), "SSH_LOG": str(self.ssh_log),
            "FAIL_FETCH": str(self.fail_fetch),
        }
        shim = self.work / "ssh"
        shim.write_text(
            '#!/bin/sh\n'
            'if [ -n "${GITHUB_TOKEN+x}${GH_TOKEN+x}" ]; then exit 2; fi\n'
            'printf "%s\\n" "$*" >> "$SSH_LOG"\n'
            'if [ -f "$FAIL_FETCH" ]; then rm "$FAIL_FETCH"; exit 1; fi\n'
            'exec git-upload-pack "$FIXTURE_ORIGIN"\n'
        )
        shim.chmod(0o755)
        self.env["GIT_SSH_COMMAND"] = shlex.quote(str(shim))
        self.git("init", "-q")
        self.git("init", "--bare", "-q", str(self.origin))
        self.tree = self.git("write-tree")
        self.base = self.commit(1)
        first_feature = self.commit(2, self.base)
        self.child = self.commit(3, self.base)
        nested = self.commit(4, self.base, self.child)
        first_merge = self.commit(5, self.base, first_feature)
        self.head = self.commit(6, first_merge, nested)
        self.push_refs({
            "heads/base": self.base, "heads/head": self.head,
            "pull/1/head": first_feature, "pull/2/head": self.child,
            "pull/3/head": nested, "pull/4/head": self.child,
        })
        self.git("remote", "add", "origin", f"git@github.com:{OWNER}/{REPOSITORY}.git")
        self.tasks = {
            number: self.task(number, sha)
            for number, sha in [(1, first_merge), (2, nested), (3, self.head)]
        }
        self.api.requests.clear()
        self.api.connect_hosts.clear()
        self.api.replies = {
            ("GET", f"{PULLS}/1"): (200, pull_request(1, "open")),
            ("GET", f"{PULLS}/2"): (200, pull_request(2, merged=True)),
            ("GET", f"{PULLS}/3"): (200, pull_request(3, merged=True)),
            ("GET", f"{PULLS}/4"): (200, pull_request(4)),
            ("GET", PULLS): (200, []),
            ("POST", PULLS): (201, pull_request(9, "open")),
            ("PATCH", f"{PULLS}/9"): (200, pull_request(9, "open")),
        }

    def git(self, *args, env=None):
        return subprocess.run(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
             "-c", "commit.gpgsign=false", *args],
            cwd=self.work, env={**self.env, **(env or {})},
            capture_output=True, check=True, text=True, timeout=15,
        ).stdout.strip()

    def commit(self, day, *parents):
        date = f"2025-01-{day:02}T12:00:00Z"
        args = [item for parent in parents for item in ("-p", parent)]
        return self.git(
            "commit-tree", self.tree, *args, "-m", date,
            env={"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date},
        )

    def push_refs(self, refs):
        self.git("push", "-q", str(self.origin), *(f"+{sha}:refs/{ref}" for ref, sha in refs.items()))

    def expose_pr(self, number, head):
        self.push_refs({f"pull/{number}/head": head})
        self.api.replies[("GET", f"{PULLS}/{number}")] = (200, pull_request(number, merged=True))

    def task(self, number, merge):
        date = self.git("show", "-s", "--format=%cI", merge)
        return f"- [ ] #{number} @user{number} `{date}`\n"

    def invoke(self, *args, token=True):
        env = self.env.copy()
        if not token:
            env.pop("GITHUB_TOKEN", None)
        return subprocess.run([self.binary, *args], cwd=self.work, env=env,
                              capture_output=True, text=True, timeout=15)

    def drive(self, *flags, base="base", token=True):
        return self.invoke("--base", base, "--head", "head", *flags, token=token)

    def seed_tracking_refs(self):
        self.git("update-ref", "refs/remotes/origin/base", self.base)
        self.git("update-ref", "refs/remotes/origin/head", self.head)

    def writes(self):
        return [(method, path, body) for method, path, _, body in self.api.requests if method != "GET"]

    def success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_help_version_and_required_arguments(self):
        help_result = self.invoke("--help", token=False)
        self.success(help_result)
        for flag in ["--base", "--head", "--merge", "--merge-squash", "--merge-rebase", "--no-fetch"]:
            self.assertIn(flag, help_result.stdout)
        version = self.invoke("--version", token=False)
        self.success(version)
        self.assertRegex(version.stdout, r"^create-release-pr \d+\.\d+\.\d+")
        for args in [(), ("--base", "base"), ("--head", "head"), ("--bogus",)]:
            self.assertEqual(self.invoke(*args, token=False).returncode, 2)
        self.assertFalse(self.ssh_log.exists())
        self.assertEqual(self.api.requests, [])

    def test_create_fetches_and_filters_prs(self):
        self.success(self.invoke("-b", "base", "-H", "head"))
        self.assertEqual(len(self.ssh_log.read_text().splitlines()), 2)
        listing = next(query for method, path, query, _ in self.api.requests if path == PULLS)
        self.assertEqual(listing["head"], [f"{OWNER}:head"])
        self.assertEqual(listing["base"], ["base"])
        self.assertEqual(listing["state"], ["open"])
        expected = self.tasks[3] + "  " + self.tasks[2] + self.tasks[1]
        self.assertEqual(self.writes(), [
            ("POST", PULLS, {"title": "base from head", "head": "head", "base": "base", "body": expected})
        ])

    def test_octopus_merge_keeps_children_with_their_own_branch(self):
        left_feature = self.commit(7, self.base)
        left = self.commit(8, self.base, left_feature)
        right_feature = self.commit(9, self.base)
        right = self.commit(10, self.base, right_feature)
        octopus = self.commit(11, self.base, left, right)
        self.push_refs({"heads/head": octopus})
        for number, head in [(5, left_feature), (6, right_feature), (7, left), (8, right)]:
            self.expose_pr(number, head)

        self.success(self.drive())
        expected = self.task(7, octopus) + "  " + self.task(5, left)
        expected += self.task(8, octopus) + "  " + self.task(6, right)
        self.assertEqual(self.writes()[0][2]["body"], expected)

    def test_nested_octopus_merge_keeps_all_children(self):
        left = self.commit(7, self.base)
        right = self.commit(8, self.base)
        octopus = self.commit(9, self.base, left, right)
        merge = self.commit(10, self.base, octopus)
        self.push_refs({"heads/head": merge})
        for number, head in [(5, left), (6, right), (7, octopus)]:
            self.expose_pr(number, head)

        self.success(self.drive())
        expected = self.task(7, merge) + "  " + self.task(5, octopus) + "  " + self.task(6, octopus)
        self.assertEqual(self.writes()[0][2]["body"], expected)

    def test_pr_merged_into_two_branches_appears_once(self):
        shared = self.commit(7, self.base)
        left = self.commit(8, self.base, shared)
        right = self.commit(9, self.base, shared)
        first = self.commit(10, self.base, left)
        second = self.commit(11, first, right)
        self.push_refs({"heads/head": second})
        for number, head in [(5, shared), (6, left), (7, right)]:
            self.expose_pr(number, head)

        self.success(self.drive())
        body = self.writes()[0][2]["body"]
        self.assertIn(self.task(6, first), body)
        self.assertIn(self.task(7, second), body)
        self.assertEqual(body.count("#5 "), 1, body)
        self.assertEqual(sum(path == f"{PULLS}/5" for _, path, _, _ in self.api.requests), 1)

        previous_body = "  " + self.task(5, left).replace("[ ]", "[x]")
        self.api.replies[("GET", PULLS)] = (200, [pull_request(9, "open", body=previous_body)])
        self.api.requests.clear()
        self.success(self.drive("--no-fetch"))
        body = self.writes()[0][2]["body"]
        self.assertEqual(body.count("#5 "), 1, body)
        self.assertIn(self.task(5, right).replace("[ ]", "[x]"), body)

    def test_feature_already_reachable_from_base_is_excluded(self):
        self.push_refs({"heads/base": self.commit(7, self.base, self.child)})

        self.success(self.drive())
        self.assertEqual(self.writes()[0][2]["body"], self.tasks[3] + self.tasks[1])
        looked_up = {path for method, path, _, _ in self.api.requests if method == "GET"}
        self.assertTrue(looked_up.isdisjoint({f"{PULLS}/2", f"{PULLS}/4"}))

    def test_ssh_remote_preserves_repository_name_and_accepts_explicit_port(self):
        repository = "project.github.tools"
        pulls = f"/repos/{OWNER}/{repository}/pulls"
        self.git("remote", "set-url", "origin", f"ssh://git@ssh.github.com:443/{OWNER}/{repository}.git")
        self.api.replies = {
            (method, pulls + path[len(PULLS):]): reply
            for (method, path), reply in self.api.replies.items()
        }
        self.success(self.drive())
        self.assertEqual(self.writes()[0][:2], ("POST", pulls))

    def test_malformed_origin_fails_without_panic_or_api_access(self):
        self.git("remote", "set-url", "origin", "git@github.com:owner")
        result = self.drive()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GitHub origin URL", result.stderr)
        self.assertNotIn("panicked", result.stderr)
        self.assertFalse(self.ssh_log.exists())
        self.assertEqual(self.api.requests, [])

    def test_update_without_fetch_promotes_a_checked_child(self):
        self.seed_tracking_refs()
        checked = self.tasks[2].replace("[ ]", "[x]")
        self.api.replies[("GET", PULLS)] = (200, [pull_request(9, "open", body="  " + checked)])
        self.api.replies[("GET", f"{PULLS}/3")] = (200, pull_request(3))
        self.success(self.drive("--no-fetch"))
        self.assertEqual(len(self.ssh_log.read_text().splitlines()), 1)
        [(method, path, data)] = self.writes()
        self.assertEqual((method, path, data["body"]), ("PATCH", f"{PULLS}/9", checked + self.tasks[1]))

    def test_merge_modes(self):
        self.seed_tracking_refs()
        path = f"{PULLS}/9/merge"
        self.api.replies[("PUT", path)] = (200, {"merged": True})
        for flag, method in [((), "merge"), (("--merge-squash",), "squash"), (("--merge-rebase",), "rebase")]:
            with self.subTest(method=method):
                self.api.requests.clear()
                result = self.drive("--no-fetch", "--merge", *flag)
                self.success(result)
                writes = self.writes()
                self.assertEqual([request[0] for request in writes], ["POST", "PUT"])
                self.assertEqual(writes[1][1:], (path, {"merge_method": method}))

    def test_merge_method_without_merge_is_a_usage_error(self):
        self.seed_tracking_refs()
        for flags in [("--merge-squash",), ("--merge-rebase",), ("--merge", "--merge-squash", "--merge-rebase")]:
            with self.subTest(flags=flags):
                result = self.drive("--no-fetch", *flags)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(self.api.requests, [])

    def test_shallow_clone_fails_before_fetch_or_api_access(self):
        self.seed_tracking_refs()
        # Git records the cut-off commits of a shallow clone here, as `git fetch --depth` does.
        (self.work / ".git/shallow").write_text(self.base + "\n")
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository"), "true")
        result = self.drive()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("fetch-depth: 0", result.stderr)
        self.assertFalse(self.ssh_log.exists())
        self.assertEqual(self.api.requests, [])

    def test_fetch_failure_does_not_use_stale_refs(self):
        self.seed_tracking_refs()
        self.fail_fetch.touch()
        result = self.drive()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("git fetch", result.stderr)
        self.assertEqual(self.api.requests, [])

    def test_unrelated_remote_does_not_block_origin_fetch(self):
        self.git("remote", "add", "upstream", str(self.work / "missing-upstream"))
        self.success(self.drive())
        self.assertEqual(len(self.ssh_log.read_text().splitlines()), 2)

    def test_missing_ref_and_missing_token_fail_before_api_access(self):
        self.seed_tracking_refs()
        for result in [self.drive("--no-fetch", base="missing"), self.drive("--no-fetch", token=False)]:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("panicked", result.stderr)
        self.assertEqual(self.api.requests, [])

    def test_failed_reads_and_writes_do_not_merge(self):
        self.seed_tracking_refs()
        routes = [("GET", f"{PULLS}/2"), ("GET", PULLS), ("POST", PULLS)]
        for route in routes:
            with self.subTest(route=route):
                reply = self.api.replies[route]
                self.api.replies[route] = (403, {"message": "fixture denied the request"})
                self.api.requests.clear()
                self.assertNotEqual(self.drive("--no-fetch", "--merge").returncode, 0)
                self.api.replies[route] = reply
                self.assertEqual([item[0] for item in self.writes()], ["POST"] if route[0] == "POST" else [])

    def test_failed_edit_does_not_merge_existing_pr(self):
        self.seed_tracking_refs()
        self.api.replies[("GET", PULLS)] = (200, [pull_request(9, "open")])
        self.api.replies[("PATCH", f"{PULLS}/9")] = (403, {"message": "Update denied"})
        result = self.drive("--no-fetch", "--merge")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Update denied", result.stderr)
        self.assertEqual([(method, path) for method, path, _ in self.writes()], [("PATCH", f"{PULLS}/9")])

    def test_missing_origin_reports_git_error_before_api_access(self):
        self.git("remote", "remove", "origin")
        result = self.drive("--no-fetch")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("git remote get-url origin", result.stderr)
        self.assertNotIn("panicked", result.stderr)
        self.assertEqual(self.api.requests, [])

    def test_http_success_without_merge_is_an_error(self):
        self.seed_tracking_refs()
        self.api.replies[("PUT", f"{PULLS}/9/merge")] = (200, {"merged": False, "message": "Branch is blocked"})
        result = self.drive("--no-fetch", "--merge")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Branch is blocked", result.stderr)
        self.assertNotIn("successfully merged", result.stdout)

    def test_api_redirect_does_not_contact_another_host(self):
        self.seed_tracking_refs()
        self.api.replies[("GET", f"{PULLS}/3")] = (
            302, {"location": "https://redirect.invalid/sample"},
        )
        result = self.drive("--no-fetch", "--merge")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.api.connect_hosts, [b"api.github.com:443"])


if __name__ == "__main__":
    unittest.main()
