"""Run the two real steps of desktop_promote_prod.yml that decide what the server is asked for."""

from __future__ import annotations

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

TAG = "v0.12.602+12602-macos"
NEWER = "v0.12.603+12603-macos"


def _document(tag: str, **fields: dict) -> dict:
    build = tag.partition("+")[2].partition("-")[0]
    return {"fields": {"release_id": {"stringValue": tag}, "build_number": {"integerValue": build}, **fields}}


class WorkflowTests(unittest.TestCase):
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

    def test_an_earlier_beta_is_named_as_one_and_only_with_the_input(self) -> None:
        request = self._promote(True)
        self.assertEqual((request["release_id"], request["past_beta"]), (TAG, True))


if __name__ == "__main__":
    unittest.main()
