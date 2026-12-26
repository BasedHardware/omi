from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
WORKFLOW = HERE.parent / "workflows" / "desktop_promote_prod.yml"
SPEC = importlib.util.spec_from_file_location("desktop_past_beta_proof", HERE / "desktop_past_beta_proof.py")
assert SPEC and SPEC.loader
PROOF = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROOF)

TAG = "v0.12.602+12602-macos"
NEWER = "v0.12.603+12603-macos"
MANIFEST = "desktop_release_manifests/v0.12.602%2B12602-macos"
POINTER = "desktop_update_channels/macos-beta"


def _document(tag: str, **fields: dict) -> dict:
    build = tag.partition("+")[2].partition("-")[0]
    return {"fields": {"release_id": {"stringValue": tag}, "build_number": {"integerValue": build}, **fields}}


class ProofTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest: object = {**_document(TAG), "createTime": "2026-12-26T10:59:45.019888123Z"}
        self.past: object = _document(TAG, generation={"integerValue": "426"})
        self.reads: list[tuple[str, dict]] = []

    def _fetch(self, path: str, query: dict[str, str]):
        self.reads.append((path, query))
        return {MANIFEST: self.manifest, POINTER: self.past}[path]

    def _refuses(self) -> None:
        with self.assertRaises(PROOF.NotProven):
            PROOF.beta_generation(TAG, fetch=self._fetch)

    def test_the_generation_comes_from_the_first_whole_minute_after_the_manifest(self) -> None:
        self.assertEqual(PROOF.beta_generation(TAG, fetch=self._fetch), 426)
        self.assertEqual(self.reads, [(MANIFEST, {}), (POINTER, {"readTime": "2026-12-26T11:00:00Z"})])
        self.manifest["createTime"] = "2026-12-31T23:59:59Z"
        PROOF.beta_generation(TAG, fetch=self._fetch)
        self.assertEqual(self.reads[-1][1], {"readTime": "2027-01-01T00:00:00Z"})

    def test_a_manifest_that_is_not_exactly_this_release_refuses(self) -> None:
        good = self.manifest
        for broken in (
            {},
            {"fields": None},
            {"error": {"message": "bad page"}},
            {**good, **_document(NEWER)},
            {**good, "fields": {**good["fields"], "build_number": {"integerValue": "1"}}},
            {**good, "createTime": None},
            {**good, "createTime": "2026-12-26"},
        ):
            self.manifest = broken
            with self.subTest(broken=broken):
                self._refuses()

    def test_a_beta_of_that_time_that_is_not_exactly_this_release_refuses(self) -> None:
        good = self.past["fields"]
        for broken in (
            {},
            {"fields": None},
            _document(NEWER, generation={"integerValue": "426"}),
            {"fields": {**good, "build_number": {"integerValue": "1"}}},
            {"fields": {**good, "release_id": {"stringValue": NEWER}}},
            _document(TAG),
            *(_document(TAG, generation=value) for value in (None, {}, {"integerValue": "0"}, {"stringValue": "426"})),
            _document(TAG, generation={"integerValue": 426}),
        ):
            self.past = broken
            with self.subTest(broken=broken):
                self._refuses()

    def test_the_command_prints_the_generation_only_and_fails_on_any_error(self) -> None:
        code = (
            "import importlib.util, sys; s = importlib.util.spec_from_file_location('p', sys.argv[1]);"
            "p = importlib.util.module_from_spec(s); s.loader.exec_module(p); case = sys.argv[2]\n"
            "def fail(*a, **k): raise OSError('HTTP Error 403: Forbidden')\n"
            "if case == 'ok': p.beta_generation = lambda tag, fetch: 426 if tag == 'the-tag' else 0\n"
            "else: p.urllib.request.urlopen = fail\n"
            "sys.argv = ['x', '--project', 'p', '--database', 'd', '--release-tag', 'the-tag']; sys.exit(p.main())"
        )
        for case, status, printed in (("ok", 0, "426\n"), ("error", 1, "")):
            result = subprocess.run(
                ["python3", "-c", code, str(HERE / "desktop_past_beta_proof.py"), case],
                env={**os.environ, "ACCESS_TOKEN": "token"},
                capture_output=True,
                text=True,
            )
            self.assertEqual((result.returncode, result.stdout), (status, printed), result.stderr)


class WorkflowTests(unittest.TestCase):
    """Run the two real workflow steps with stand-ins for gcloud, curl and the proof."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        self.inputs = self.workflow.get("on", self.workflow.get(True))["workflow_dispatch"]["inputs"]
        self.job_env: dict[str, str] = {}
        self.beta = NEWER
        self._program("bin/gcloud", 'echo "stand-in"')
        self._program(
            "bin/curl",
            'printf "%s\\n" "$*" >> curl.log\n'
            'case "$*" in *macos-beta*) cat beta.json;; *macos-stable*) cat stable.json;; *) echo "{}";; esac',
        )
        self._proof("print(426)")
        (self.tmp / "stable.json").write_text(
            json.dumps(_document("v0.12.585+12585-macos", generation={"integerValue": "34"}))
        )
        for name in ("desktop-backend-health.json", "api-backend-health.json"):
            (self.tmp / name).write_text("{}")

    def _program(self, name: str, body: str) -> None:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    def _proof(self, body: str) -> None:
        path = self.tmp / ".github/scripts/desktop_past_beta_proof.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"import json, sys\njson.dump(sys.argv[1:], open('proof.json', 'w'))\n{body}\n")

    def _step(self, name: str, past_beta: bool | None) -> subprocess.CompletedProcess:
        """``past_beta=None`` leaves the input alone, as someone who doesn't know it would."""
        chosen = self.inputs["past_beta"]["default"] if past_beta is None else past_beta
        values = {"inputs.release_tag": TAG, "inputs.past_beta": str(chosen).lower()}
        values |= {"vars.GCP_PROJECT_ID": "project", "vars.FIRESTORE_DATABASE_ID || 'omi-uc1'": "omi-uc1"}
        step = next(step for step in self.workflow["jobs"]["promote"]["steps"] if step["name"] == name)
        env = {key: re.sub(r"\$\{\{ (.+?) \}\}", lambda m: values[m[1]], value) for key, value in step["env"].items()}
        (self.tmp / "beta.json").write_text(json.dumps(_document(self.beta, generation={"integerValue": "427"})))
        github_env = self.tmp / "github.env"
        github_env.write_text("")
        result = subprocess.run(
            ["bash", "-e", "-c", step["run"].replace("/tmp/", f"{self.tmp}/")],
            cwd=self.tmp,
            env={
                "PATH": f"{self.tmp}/bin:{os.environ['PATH']}",
                "GITHUB_ENV": str(github_env),
                **self.job_env,
                **env,
            },
            capture_output=True,
            text=True,
        )
        self.job_env |= dict(line.split("=", 1) for line in github_env.read_text().splitlines())
        return result

    def _promote(self, past_beta: bool | None) -> dict | None:
        """The request the server gets, or None when the run stops before it."""
        read = self._step("Read current pointers and capture workflow-owned CAS inputs", past_beta)
        if read.returncode:
            return None
        sent = self._step("Advance explicit stable pointer", past_beta)
        calls = (self.tmp / "curl.log").read_text()
        self.assertEqual(sent.returncode == 0, "/v2/desktop/channels/promote" in calls, sent.stderr)
        return json.loads((self.tmp / "desktop-stable-pointer.json").read_text()) if sent.returncode == 0 else None

    def test_without_the_input_only_the_current_beta_is_accepted(self) -> None:
        for untouched in (None, False):
            self.beta = NEWER
            self.assertIsNone(self._promote(untouched))
            self.beta = TAG
            request = self._promote(untouched)
            self.assertEqual(request.pop("serving_backends")["api_backend"]["release_sha"], None)
            self.assertEqual(
                request,
                {
                    "platform": "macos",
                    "channel": "stable",
                    "release_id": TAG,
                    "expected_generation": 34,
                    "expected_current_release_id": "v0.12.585+12585-macos",
                },
            )
        self.assertFalse((self.tmp / "proof.json").exists())

    def test_an_earlier_beta_carries_its_proven_generation_to_the_server(self) -> None:
        request = self._promote(True)
        self.assertEqual((request["release_id"], request["past_beta_generation"]), (TAG, 426))
        self.assertEqual(
            json.loads((self.tmp / "proof.json").read_text()),
            ["--project", "project", "--database", "omi-uc1", "--release-tag", TAG],
        )

    def test_a_failed_or_silent_proof_never_reaches_the_server(self) -> None:
        for body in ("raise SystemExit('refused')", "print(426); raise SystemExit(1)", "pass", "print('unknown')"):
            with self.subTest(body=body):
                self.job_env = {}
                self._proof(body)
                self.assertIsNone(self._promote(True))
        self.job_env = {"EXPECTED_RELEASE_ID": "", "EXPECTED_GENERATION": "34"}
        self.assertNotEqual(self._step("Advance explicit stable pointer", True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
