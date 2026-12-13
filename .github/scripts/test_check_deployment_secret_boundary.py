#!/usr/bin/env python3
"""Unit fixtures for the name-only deployment setting boundary ratchet."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER_PATH = REPO_ROOT / ".github" / "scripts" / "check_deployment_secret_boundary.py"
SPEC = importlib.util.spec_from_file_location("deployment_secret_boundary", CHECKER_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"cannot load {CHECKER_PATH}")
CHECKER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = CHECKER
SPEC.loader.exec_module(CHECKER)

POLICY = {
    "kinds": {
        "secret": ["FAKE_SERVER_SECRET"],
        "config": ["FAKE_RUNTIME_CONFIG"],
        "public_build": ["FAKE_PUBLIC_BUILD"],
    },
    "exceptions": {},
}


def git_environment() -> dict[str, str]:
    """Temporary fixture repositories must not inherit the hook's Git paths."""
    return {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}


class DeploymentSecretBoundaryFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="omi-deployment-boundary-")
        self.root = Path(self.temp_dir.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, env=git_environment())
        subprocess.run(
            ["git", "config", "user.email", "test@example.invalid"], cwd=self.root, check=True, env=git_environment()
        )
        subprocess.run(
            ["git", "config", "user.name", "Boundary Test"], cwd=self.root, check=True, env=git_environment()
        )
        self.write("config/deployment-setting-classification.json", json.dumps(POLICY))
        self.write(".github/workflows/deploy.yml", "name: test\n# utf-8 guard: \u2603\n")
        self.commit("baseline")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write(self, relative_path: str, contents: str) -> None:
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")

    def commit(self, message: str) -> None:
        subprocess.run(["git", "add", "."], cwd=self.root, check=True, env=git_environment())
        subprocess.run(["git", "commit", "-qm", message], cwd=self.root, check=True, env=git_environment())

    def errors(self) -> list[str]:
        policy = CHECKER.load_policy(self.root / "config/deployment-setting-classification.json")
        return CHECKER.validate_policy(policy) + CHECKER.validate_bindings(
            policy,
            CHECKER.extract_current_bindings(self.root),
            CHECKER.extract_base_bindings(self.root, "HEAD"),
        )

    def test_accepts_correct_secret_and_variable_bindings(self) -> None:
        self.write(
            ".github/workflows/deploy.yml",
            """name: deploy
jobs:
  deploy:
    env:
      CONFIG: ${{ vars.FAKE_RUNTIME_CONFIG }}
      TOKEN: ${{ secrets.FAKE_SERVER_SECRET }}
      BUILD: ${{ vars.FAKE_PUBLIC_BUILD }}
""",
        )

        self.assertEqual(self.errors(), [])

    def test_dynamic_runtime_secret_keeps_credential_and_reference_classifications_separate(self) -> None:
        path = "backend/deploy/runtime_env.yaml"
        for reference in ("FAKE_RUNTIME_CONFIG", "'FAKE_RUNTIME_CONFIG'", '\"FAKE_RUNTIME_CONFIG\"'):
            with self.subTest(reference=reference):
                self.write(
                    path,
                    f"""environments:
  dev:
    desktop_backend:
      secrets:
        FAKE_SERVER_SECRET:
          env_var: {reference}
          default: ''
          version: latest
      env:
        FAKE_RUNTIME_CONFIG:
          value: harmless
""",
                )
                bindings = CHECKER.extract_current_bindings(self.root)
                self.assertIn(CHECKER.Binding(path, "cloud_run_secret", "FAKE_SERVER_SECRET"), bindings)
                self.assertIn(CHECKER.Binding(path, "secret_reference", "FAKE_RUNTIME_CONFIG"), bindings)
                self.assertNotIn(CHECKER.Binding(path, "normal_env", "FAKE_SERVER_SECRET"), bindings)
                self.assertEqual(self.errors(), [])

    def test_dynamic_secret_target_under_normal_env_is_still_rejected(self) -> None:
        self.write(
            "backend/deploy/runtime_env.yaml",
            """desktop_backend:
  secrets:
    FAKE_SERVER_SECRET:
      env_var: FAKE_RUNTIME_CONFIG
      default: ''
  env:
    FAKE_SERVER_SECRET:
      env_var: FAKE_RUNTIME_CONFIG
      default: ''
""",
        )
        self.assertIn(
            "normal_env binding FAKE_SERVER_SECRET is secret; expected config or public_build",
            "\n".join(self.errors()),
        )

    def test_dynamic_non_secret_target_in_secret_section_is_rejected(self) -> None:
        for target in ("FAKE_RUNTIME_CONFIG", "FAKE_PUBLIC_BUILD"):
            with self.subTest(target=target):
                self.write(
                    "backend/deploy/runtime_env.yaml",
                    f"""desktop_backend:
  secrets:
    {target}:
      env_var: FAKE_RUNTIME_CONFIG
      default: ''
""",
                )
                self.assertIn(f"cloud_run_secret binding {target} is ", "\n".join(self.errors()))
                self.assertIn("expected secret", "\n".join(self.errors()))

    def test_dynamic_secret_reference_must_be_config_not_credential_or_public_build(self) -> None:
        for reference, kind in (("FAKE_SERVER_SECRET", "secret"), ("FAKE_PUBLIC_BUILD", "public_build")):
            with self.subTest(reference=reference):
                self.write(
                    "backend/deploy/runtime_env.yaml",
                    f"""desktop_backend:
  secrets:
    FAKE_SERVER_SECRET:
      env_var: {reference}
      default: ''
""",
                )
                self.assertIn(
                    f"secret_reference binding {reference} is {kind}; expected config",
                    "\n".join(self.errors()),
                )

    def test_dynamic_secret_descriptor_does_not_exempt_workflow_env(self) -> None:
        self.write(
            ".github/workflows/deploy.yml",
            """secrets:
  FAKE_SERVER_SECRET:
    env_var: FAKE_RUNTIME_CONFIG
    default: ''
""",
        )
        self.assertIn("normal_env binding FAKE_SERVER_SECRET is secret", "\n".join(self.errors()))

    def test_literal_value_in_runtime_secret_section_is_not_a_secret_reference(self) -> None:
        self.write(
            "backend/deploy/runtime_env.yaml",
            """desktop_backend:
  secrets:
    FAKE_SERVER_SECRET:
      value: harmless-fixture
""",
        )
        self.assertIn("normal_env binding FAKE_SERVER_SECRET is secret", "\n".join(self.errors()))

    def test_rejects_public_build_setting_from_github_secret(self) -> None:
        self.write(".github/workflows/deploy.yml", "BUILD: ${{ secrets.FAKE_PUBLIC_BUILD }}\n")

        self.assertIn(
            "public_build setting FAKE_PUBLIC_BUILD must use vars.FAKE_PUBLIC_BUILD", "\n".join(self.errors())
        )

    def test_rejects_config_external_secret_mapping(self) -> None:
        self.write(
            "backend/charts/backend-secrets/dev_omi_backend_secrets_values.yaml",
            """externalSecret:
  secretKeys:
    - secretKey: FAKE_RUNTIME_CONFIG
      remoteKey: FAKE_RUNTIME_CONFIG
""",
        )

        self.assertIn(
            "external_secret binding FAKE_RUNTIME_CONFIG is config; expected secret", "\n".join(self.errors())
        )

    def test_rejects_secret_from_github_variable(self) -> None:
        self.write(".github/workflows/deploy.yml", "TOKEN: ${{ vars.FAKE_SERVER_SECRET }}\n")

        self.assertIn(
            "github_vars binding FAKE_SERVER_SECRET is secret; expected config or public_build",
            "\n".join(self.errors()),
        )

    def test_rejects_config_loaded_from_secret_manager(self) -> None:
        self.write(
            ".github/workflows/deploy.yml",
            'echo "FAKE_RUNTIME_CONFIG=$(gcloud secrets versions access latest --secret=FAKE_SERVER_SECRET)"\n',
        )

        self.assertIn("secret_manager binding FAKE_RUNTIME_CONFIG is config; expected secret", "\n".join(self.errors()))

    def test_rejects_new_unclassified_binding_but_allows_legacy_baseline(self) -> None:
        self.write(".github/workflows/deploy.yml", "TOKEN: ${{ secrets.FAKE_LEGACY_NAME }}\n")
        self.commit("legacy binding")
        self.assertEqual(self.errors(), [])

        self.write(
            ".github/workflows/other.yml",
            "TOKEN: ${{ secrets.FAKE_LEGACY_NAME }}\n",
        )
        self.assertIn("github_secrets binding FAKE_LEGACY_NAME is unclassified", "\n".join(self.errors()))

    def test_rejects_malformed_exception_metadata(self) -> None:
        policy = dict(POLICY)
        policy["exceptions"] = {"FAKE_RUNTIME_CONFIG": {"owner": "platform"}}
        self.write("config/deployment-setting-classification.json", json.dumps(policy))

        errors = CHECKER.validate_policy(
            CHECKER.load_policy(self.root / "config/deployment-setting-classification.json")
        )

        self.assertIn("exception FAKE_RUNTIME_CONFIG is missing reason", errors)
        self.assertIn("exception FAKE_RUNTIME_CONFIG is missing expires", errors)
        self.assertIn("exception FAKE_RUNTIME_CONFIG is missing allowed_sources", errors)

    def test_exception_expiry_uses_the_injected_day(self) -> None:
        policy = json.loads(json.dumps(POLICY))
        policy["kinds"]["config"] = [*policy["kinds"]["config"], "FAKE_EXPIRING_CONFIG"]
        policy["exceptions"] = {
            "FAKE_EXPIRING_CONFIG": {
                "owner": "platform",
                "reason": "fixture",
                "expires": "2026-12-12",
                "allowed_sources": ["github_secrets"],
            }
        }

        self.assertEqual(CHECKER.validate_policy(policy, today=CHECKER.dt.date(2026, 12, 12)), [])
        self.assertEqual(
            CHECKER.validate_policy(policy, today=CHECKER.dt.date(2026, 12, 13)),
            ["exception FAKE_EXPIRING_CONFIG expired on 2026-12-12"],
        )

    def test_current_tree_paths_use_git_posix_separators(self) -> None:
        windows_path = PureWindowsPath(r"C:\repo\.github\workflows\deploy.yml")
        windows_root = PureWindowsPath(r"C:\repo")
        posix_path = PurePosixPath("/repo/.github/workflows/deploy.yml")
        posix_root = PurePosixPath("/repo")

        self.assertEqual(CHECKER.repository_relative_path(windows_path, windows_root), ".github/workflows/deploy.yml")
        self.assertEqual(
            CHECKER.repository_relative_path(windows_path, windows_root),
            CHECKER.repository_relative_path(posix_path, posix_root),
        )

    @mock.patch.object(CHECKER.subprocess, "run")
    def test_base_git_reads_decode_utf8_explicitly(self, run: mock.Mock) -> None:
        run.side_effect = [
            subprocess.CompletedProcess([], 0, stdout=".github/workflows/deploy.yml\n"),
            subprocess.CompletedProcess([], 0, stdout="# utf-8 guard: \u2603\n"),
        ]

        self.assertEqual(CHECKER._base_paths(self.root, "HEAD"), {".github/workflows/deploy.yml"})
        self.assertEqual(
            CHECKER._read_base_file(self.root, "HEAD", ".github/workflows/deploy.yml"),
            "# utf-8 guard: \u2603\n",
        )
        self.assertEqual(len(run.call_args_list), 2)
        for call in run.call_args_list:
            self.assertEqual(call.kwargs["encoding"], "utf-8")


if __name__ == "__main__":
    unittest.main()
