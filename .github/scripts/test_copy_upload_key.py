#!/usr/bin/env python3
"""Tests for the one-time upload key copy: a local fake of the Codemagic API, throwaway keys, real Java tools."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import copy_upload_key as copier  # noqa: E402
import resign_codemagic_bundle as resign  # noqa: E402
from test_resign_codemagic_bundle import JAVA  # noqa: E402

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/android_upload_key_copy.yml"
TOKEN = "codemagic-token-value"
VALUES = {"FIRST": "first-value", "SECOND": "second-value"}


class FakeCodemagic(BaseHTTPRequestHandler):
    """Variable groups as the real v3 API answered on 2026-12-25."""

    def log_message(self, *_args):
        pass

    def _answer(self):
        server = self.server
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        path, _, query = self.path.partition("?")
        server.requests.append((self.command, path, dict(self.headers), body))
        status = server.fail.get((self.command, path.rsplit("/", 1)[-1]))
        if status:
            self.send_response(status)
            self.send_header("Location", f"http://127.0.0.1:{server.server_port}/elsewhere")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        page = int(re.search(r"\bpage=(\d+)", query).group(1)) if query else 1
        payload, status = None, 200
        if path.endswith("/variable-groups") and self.command == "GET":
            groups = list(server.groups.items())
            payload = {
                "data": [{"id": key, "name": name} for key, name in groups[page - 1 : page]],
                "current_page": page, "page_size": 1, "total_pages": len(groups),
            }
        elif path.endswith("/variable-groups"):
            server.groups["new-id"] = json.loads(body)["name"]
            payload, status = {"data": {"id": "new-id", "name": server.groups["new-id"]}}, 201
        elif path.endswith("/variables") and self.command == "POST":
            sent = json.loads(body)
            server.variables = [{"id": item["name"], "secure": sent["secure"], **item} for item in sent["variables"]]
            status = 201
        elif path.endswith("/variables"):
            shown = [{**item, "value": None if item["secure"] else item["value"]} for item in server.variables]
            payload = {"data": server.stored(shown), "current_page": 1, "page_size": 100, "total_pages": 1}
        elif self.command == "DELETE":
            del server.groups[path.rsplit("/", 1)[-1]]
            status = 204
        answer = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    do_GET = do_POST = do_DELETE = do_PATCH = do_PUT = _answer


class CodemagicCase(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeCodemagic)
        self.server.requests, self.server.variables, self.server.fail = [], [], {}
        self.server.groups = {"a": "app_env", "b": "firebase", "c": "google_play"}
        self.server.stored = lambda items: items
        self.existing = dict(self.server.groups)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        api = patch.object(copier, "API", f"http://127.0.0.1:{self.server.server_port}")
        api.start()
        self.addCleanup(api.stop)

    def writes(self):
        return [(method, path) for method, path, _, _ in self.server.requests if method != "GET"]


class GroupTests(CodemagicCase):
    def write(self):
        return copier.write_group("app", copier.GROUP, VALUES, TOKEN)

    def test_writes_one_new_secure_group_and_reads_it_back(self):
        self.assertEqual(self.write(), "new-id")
        self.assertEqual(
            self.writes(), [("POST", "/apps/app/variable-groups"), ("POST", "/variable-groups/new-id/variables")]
        )
        self.assertEqual(self.server.groups, {**self.existing, "new-id": copier.GROUP})
        self.assertEqual({item["name"]: item["value"] for item in self.server.variables}, VALUES)
        self.assertEqual({item["secure"] for item in self.server.variables}, {True})
        for _, _, headers, _ in self.server.requests:
            self.assertEqual({key.lower(): value for key, value in headers.items()}["x-auth-token"], TOKEN)

    def test_an_existing_group_stops_before_any_write(self):
        # On the last page: the fake shows one group a page.
        self.server.groups["d"] = copier.GROUP
        with self.assertRaisesRegex(copier.CopyError, "already exists, nothing was written"):
            self.write()
        self.assertEqual(self.writes(), [])

    def test_a_group_that_was_not_finished_is_deleted_and_nothing_else(self):
        broken = {
            "refused": lambda: self.server.fail.update({("POST", "variables"): 400}),
            "not secure": lambda: setattr(self.server, "stored", lambda items: [{**i, "secure": False} for i in items]),
            "readable": lambda: setattr(self.server, "stored", lambda items: [{**i, "value": "x"} for i in items]),
            "one lost": lambda: setattr(self.server, "stored", lambda items: items[1:]),
            "one more": lambda: setattr(self.server, "stored", lambda items: [*items, items[0]]),
            "other shape": lambda: setattr(self.server, "stored", lambda items: [{"name": "FIRST"}]),
        }
        for name, break_it in broken.items():
            self.server.fail.clear()
            self.server.stored = lambda items: items
            break_it()
            with self.subTest(name), self.assertRaisesRegex(copier.CopyError, "the new group was deleted"):
                self.write()
            self.assertEqual(self.writes()[-1], ("DELETE", "/variable-groups/new-id"))
            self.assertEqual(self.server.groups, self.existing)

    def test_a_failed_cleanup_names_the_group(self):
        self.server.fail = {("POST", "variables"): 500, ("DELETE", "new-id"): 503}
        with self.assertRaisesRegex(copier.CopyError, "answered 500 .*delete group new-id by hand: .*503"):
            self.write()

    def test_no_answer_is_followed_elsewhere_or_printed(self):
        # The fake repeats the request in every refusal, as an API may.
        for status in (301, 302, 307, 308, 400, 401, 403, 429, 500):
            self.server.requests.clear()
            self.server.fail = {("POST", "variables"): status}
            with self.subTest(status), self.assertRaises(copier.CopyError) as caught:
                self.write()
            self.assertIn(f"answered {status} to POST", str(caught.exception))
            for secret in (*VALUES.values(), TOKEN):
                self.assertNotIn(secret, str(caught.exception))
            self.assertNotIn("/elsewhere", [path for _, path, _, _ in self.server.requests])

    def test_codemagic_out_of_reach_is_one_plain_error(self):
        with patch.object(copier, "API", "http://127.0.0.1:1"), self.assertRaisesRegex(
            copier.CopyError, "^Codemagic GET .* failed: URLError$"
        ):
            self.write()


@unittest.skipUnless(JAVA, "needs keytool and jarsigner")
class CopyTests(CodemagicCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        keystore = Path(cls.directory.name) / "key"
        passwords = {"CM_KEYSTORE_PASSWORD": "store pass$word", "CM_KEY_PASSWORD": "store pass$word"}
        subprocess.run(
            ["keytool", "-genkeypair", "-keystore", str(keystore), "-storepass:env", "CM_KEYSTORE_PASSWORD",
             "-keypass:env", "CM_KEY_PASSWORD", "-alias", "throwaway-alias", "-dname", "CN=Test", "-keyalg", "RSA",
             "-validity", "30"],
            env={**os.environ, **passwords}, check=True, capture_output=True,
        )
        listing = subprocess.run(
            ["keytool", "-list", "-v", "-keystore", str(keystore), "-storepass:env", "CM_KEYSTORE_PASSWORD"],
            env={**os.environ, **passwords, "LC_ALL": "C"}, check=True, capture_output=True, text=True,
        ).stdout
        cls.sha1 = re.search(r"SHA1: (\S+)", listing).group(1)
        cls.keystore = keystore.read_bytes()
        cls.settings = {
            # Wrapped, as `base64` on Linux writes it.
            "ANDROID_UPLOAD_KEYSTORE_BASE64": base64.encodebytes(cls.keystore).decode(),
            "CM_KEY_ALIAS": "throwaway-alias",
            "CODEMAGIC_API_TOKEN": TOKEN,
            "PLAY_UPLOAD_CERT_SHA1": cls.sha1,
            **passwords,
        }

    def setUp(self):
        super().setUp()
        runner_temp = tempfile.TemporaryDirectory()
        self.addCleanup(runner_temp.cleanup)
        self.runner_temp = Path(runner_temp.name)

    def run_main(self, **changes):
        output = io.StringIO()
        summary = self.runner_temp / "summary"
        settings = {**self.settings, "RUNNER_TEMP": str(self.runner_temp), "GITHUB_STEP_SUMMARY": str(summary)}
        with patch.dict(os.environ, {**settings, **changes}), redirect_stdout(output), redirect_stderr(output):
            code = copier.main()
        shown = output.getvalue() + (summary.read_text() if summary.exists() else "")
        for name in (*resign.KEY_SETTINGS, "CODEMAGIC_API_TOKEN"):
            for line in {**self.settings, **changes}[name].splitlines():
                self.assertNotIn(line, shown, name)
        self.assertEqual([path.name for path in self.runner_temp.iterdir() if path.name != "summary"], [])
        return code, shown

    def test_the_proven_key_arrives_unchanged(self):
        code, shown = self.run_main()
        self.assertEqual(code, 0, shown)
        self.assertIn(f"upload_key_copy group=android_upload_key id=new-id secure_variables=4 sha1={self.sha1}", shown)
        stored = {item["name"]: item["value"] for item in self.server.variables}
        self.assertEqual(sorted(stored), sorted(resign.KEY_SETTINGS))
        encoded = stored.pop("ANDROID_UPLOAD_KEYSTORE_BASE64")
        self.assertNotIn("\n", encoded)
        self.assertEqual(base64.b64decode(encoded, validate=True), self.keystore)
        self.assertEqual(stored, {name: self.settings[name] for name in stored})

    def test_nothing_is_sent_before_the_key_is_proven(self):
        for changes in (
            {"PLAY_UPLOAD_CERT_SHA1": self.sha1[:-2] + ("00" if self.sha1[-2:] != "00" else "11")},
            {"PLAY_UPLOAD_CERT_SHA1": self.sha1[:29]},
            {"PLAY_UPLOAD_CERT_SHA1": ""},
            {"CM_KEYSTORE_PASSWORD": "wrong-password"},
            {"CM_KEY_ALIAS": "wrong-alias"},
            {"ANDROID_UPLOAD_KEYSTORE_BASE64": "bm90LWEta2V5"},
        ):
            with self.subTest(changes):
                code, shown = self.run_main(**changes)
                self.assertEqual(code, 1)
                self.assertIn("FAIL: ", shown)
                self.assertEqual(self.server.requests, [])


class WorkflowTests(unittest.TestCase):
    text = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    approve, copy = workflow["jobs"]["approve"], workflow["jobs"]["copy"]

    def test_only_a_person_can_start_it_and_only_from_main(self):
        self.assertEqual(self.workflow[True], {"workflow_dispatch": None})
        self.assertEqual(list(self.workflow["jobs"]), ["approve", "copy"])
        for job in (self.approve, self.copy):
            self.assertEqual(job["if"], "github.repository == 'BasedHardware/omi' && github.ref == 'refs/heads/main'")
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})

    def test_the_key_waits_for_the_production_approval(self):
        self.assertEqual(self.approve["environment"], "prod")
        self.assertNotIn("secrets.", json.dumps(self.approve))
        self.assertEqual(self.copy["needs"], "approve")
        self.assertEqual(self.copy["environment"], "release")

    def test_every_action_is_pinned_to_a_commit(self):
        uses = re.findall(r"uses: (\S+)", self.text)
        self.assertEqual(len(uses), 1)
        for action in uses:
            self.assertRegex(action, r"^actions/checkout@[0-9a-f]{40}$")

    def test_secrets_reach_one_step_and_only_as_variables(self):
        holders = [step for step in self.copy["steps"] if "secrets." in json.dumps(step)]
        self.assertEqual([step["name"] for step in holders], ["Check the key and copy it"])
        self.assertEqual(
            set(holders[0]["env"]), {*resign.KEY_SETTINGS, "CODEMAGIC_API_TOKEN", "PLAY_UPLOAD_CERT_SHA1"}
        )
        self.assertRegex(holders[0]["env"]["PLAY_UPLOAD_CERT_SHA1"], r"^(?:[0-9A-F]{2}:){19}[0-9A-F]{2}$")
        for step in (*self.approve["steps"], *self.copy["steps"]):
            self.assertNotIn("${{", step.get("run", ""))
            self.assertNotIn("continue-on-error", step)

    def test_nothing_is_kept_and_the_key_is_always_erased(self):
        self.assertNotRegex(self.text, r"upload-artifact|actions/cache|set -x")
        erase = self.copy["steps"][-1]
        self.assertEqual((erase["if"], erase["run"]), ("always()", 'rm -rf "$RUNNER_TEMP"/upload-key.*'))


if __name__ == "__main__":
    unittest.main()
