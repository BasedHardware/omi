#!/usr/bin/env python3
"""Classifier and workflow-contract fixtures for the admin deploy scope gate."""

from __future__ import annotations

import base64
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

# Disposable repos must not inherit a pre-push hook's GIT_DIR or hooksPath.
GIT_ISOLATION = ("-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false")

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parents[1]
CLASSIFIER_PATH = SCRIPT_DIR / "check_admin_deploy_scope.py"
ADMISSION_PATH = SCRIPT_DIR / "check_admin_deploy_scope_admission.py"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


CLASSIFIER = load_module("check_admin_deploy_scope", CLASSIFIER_PATH)
ADMISSION = load_module("check_admin_deploy_scope_admission", ADMISSION_PATH)


class AdminDeployScopeClassifierTests(unittest.TestCase):
    def test_workflow_dispatch_always_applies(self) -> None:
        self.assertTrue(
            CLASSIFIER.admin_deploy_applies(
                ["web/admin/lib/services/omi-api/omiApi.generated.ts"],
                event_name="workflow_dispatch",
            )
        )

    def test_generated_client_only_skips(self) -> None:
        self.assertFalse(
            CLASSIFIER.admin_deploy_applies(
                ["web/admin/lib/services/omi-api/omiApi.generated.ts"],
                event_name="push",
            )
        )
        self.assertFalse(
            CLASSIFIER.admin_deploy_applies(
                [
                    "backend/routers/foo.py",
                    "web/admin/lib/services/omi-api/omiApi.generated.ts",
                    "desktop/macos/Desktop/Sources/Foo.swift",
                ],
                event_name="push",
            )
        )

    def test_real_admin_runtime_still_deploys(self) -> None:
        self.assertTrue(
            CLASSIFIER.admin_deploy_applies(
                ["web/admin/app/api/omi/stats/activation/route.ts"],
                event_name="push",
            )
        )
        self.assertTrue(
            CLASSIFIER.admin_deploy_applies(
                [
                    "web/admin/lib/services/omi-api/omiApi.generated.ts",
                    "web/admin/app/(protected)/dashboard/page.tsx",
                ],
                event_name="push",
            )
        )

    def test_workflow_and_public_build_inputs_still_deploy(self) -> None:
        for path in (
            ".github/workflows/gcp_admin.yml",
            ".github/scripts/check_admin_deploy_scope.py",
            ".github/scripts/check_admin_deploy_authorization.py",
            ".github/actions/deploy-public-build/action.yml",
            ".github/actions/prepare-public-build/action.yml",
            ".github/actions/public-build-candidate-promotion/action.yml",
            ".github/scripts/preflight_public_build_config.py",
            ".github/scripts/preflight_public_build_runtime.py",
            ".github/scripts/smoke_public_build_browser.py",
            "config/public-build-values.json",
            "config/public-build-contract.json",
        ):
            with self.subTest(path=path):
                self.assertTrue(CLASSIFIER.admin_deploy_applies([path], event_name="push"))

    def test_unrelated_backend_or_desktop_paths_skip(self) -> None:
        self.assertFalse(
            CLASSIFIER.admin_deploy_applies(
                ["backend/models/memory.py", "desktop/macos/AGENTS.md"],
                event_name="push",
            )
        )

    def test_uncertain_parent_or_missing_diff_deploys(self) -> None:
        self.assertTrue(
            CLASSIFIER.admin_deploy_applies(
                ["web/admin/lib/services/omi-api/omiApi.generated.ts"],
                event_name="push",
                parent_available=False,
            )
        )
        self.assertTrue(CLASSIFIER.admin_deploy_applies(None, event_name="push"))

    def test_generated_client_plus_public_build_helper_still_deploys(self) -> None:
        self.assertTrue(
            CLASSIFIER.admin_deploy_applies(
                [
                    "web/admin/lib/services/omi-api/omiApi.generated.ts",
                    ".github/actions/deploy-public-build/action.yml",
                ],
                event_name="push",
            )
        )


class AdminDeployPushRangeTests(unittest.TestCase):
    def git(self, repo: Path, *args: str) -> str:
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        completed = subprocess.run(
            [
                "git",
                "-c",
                "user.name=admin-scope-fixture",
                "-c",
                "user.email=admin-scope-fixture@example.com",
                *GIT_ISOLATION,
                *args,
            ],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return completed.stdout.strip()

    def write(self, repo: Path, relative: str, contents: str) -> None:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")

    def commit(self, repo: Path, message: str) -> str:
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-m", message)
        return self.git(repo, "rev-parse", "HEAD")

    def repo_with_push_range(self) -> tuple[Path, str, str, str]:
        temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, temp)
        self.git(temp, "init", "-b", "main")
        self.write(temp, "README.md", "base\n")
        before = self.commit(temp, "base")
        self.write(temp, "web/admin/app/api/omi/stats/activation/route.ts", "export const runtime = true;\n")
        runtime = self.commit(temp, "admin runtime")
        self.write(
            temp,
            "web/admin/lib/services/omi-api/omiApi.generated.ts",
            "export const generated = true;\n",
        )
        tip = self.commit(temp, "generated client only")
        return temp, before, runtime, tip

    def test_multi_commit_push_with_earlier_runtime_change_deploys(self) -> None:
        repo, before, _runtime, tip = self.repo_with_push_range()
        applies, reason = CLASSIFIER.decide_from_git(
            event_name="push",
            sha=tip,
            before=before,
            repo=repo,
        )
        self.assertTrue(applies)
        self.assertIn("push range", reason)

    def test_generated_only_tip_skips_when_range_is_also_generated_only(self) -> None:
        repo, before, runtime, tip = self.repo_with_push_range()
        applies, _reason = CLASSIFIER.decide_from_git(
            event_name="push",
            sha=tip,
            before=runtime,
            repo=repo,
        )
        self.assertFalse(applies)
        self.assertNotEqual(before, runtime)

    def test_missing_or_zero_before_deploys_fail_closed(self) -> None:
        repo, _before, _runtime, tip = self.repo_with_push_range()
        for before in (None, "", "0" * 40):
            with self.subTest(before=before):
                applies, reason = CLASSIFIER.decide_from_git(
                    event_name="push",
                    sha=tip,
                    before=before,
                    repo=repo,
                )
                self.assertTrue(applies)
                self.assertIn("fail-closed", reason)

    def test_workflow_dispatch_ignores_push_range(self) -> None:
        repo, before, _runtime, tip = self.repo_with_push_range()
        applies, reason = CLASSIFIER.decide_from_git(
            event_name="workflow_dispatch",
            sha=tip,
            before=before,
            repo=repo,
        )
        self.assertTrue(applies)
        self.assertIn("workflow_dispatch", reason)


class AdminDeployScopeAdmissionTests(unittest.TestCase):
    def fixture_root(self) -> Path:
        temp = Path(tempfile.mkdtemp())
        for relative in (ADMISSION.WORKFLOW_PATH, ADMISSION.CLASSIFIER_PATH, ADMISSION.AUTHORIZATION_PATH):
            destination = temp / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, destination)
        self.addCleanup(shutil.rmtree, temp)
        return temp

    def mutate(self, root: Path, old: str, new: str) -> None:
        path = root / ADMISSION.WORKFLOW_PATH
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_current_workflow_is_valid(self) -> None:
        self.assertEqual(ADMISSION.validate(), [])

    def test_rejects_scope_bypasses_or_cloud_access(self) -> None:
        cases = (
            (
                "production push",
                '    branches: ["development"]\n',
                '    branches: ["main", "development"]\n',
                "admin deploy must limit push triggers to development",
            ),
            (
                "unfiltered push",
                '    branches: ["development"]\n',
                "",
                "admin deploy must limit push triggers to development",
            ),
            (
                "additional trigger",
                "  workflow_dispatch:\n",
                "  schedule:\n    - cron: '0 0 * * *'\n  workflow_dispatch:\n",
                "admin deploy must use only push and workflow_dispatch triggers",
            ),
            (
                "scope dependency",
                "    needs: scope\n",
                "",
                "admin deploy job must depend on the scope decision",
            ),
            (
                "scope output predicate",
                "if: needs.scope.outputs.applies == 'true'",
                "if: needs.scope.outputs.applies == 'false'",
                "admin deploy job must take the environment slot only when scope applies",
            ),
            (
                "authorize reruns",
                " || github.run_attempt == '1'",
                " || always()",
                "admin deploy job must take the environment slot only when scope applies",
            ),
            (
                "tolerate denied production authorization",
                "        id: authorization\n",
                "        id: authorization\n        continue-on-error: true\n",
                "admin production authorization must run and fail closed",
            ),
            (
                "environment on scope",
                "    permissions:\n      contents: read\n",
                "    environment: prod\n    permissions:\n      contents: read\n",
                "admin scope decision must not receive a deployment environment",
            ),
            (
                "cloud authentication",
                "    runs-on: ubuntu-latest\n    outputs:",
                "    runs-on: ubuntu-latest\n    steps:\n      - uses: google-github-actions/auth@v3\n    outputs:",
                "admin scope decision must not authenticate to cloud services",
            ),
            (
                "cancel in progress",
                "cancel-in-progress: false",
                "cancel-in-progress: true",
                "admin deploy must keep cancel-in-progress: false",
            ),
            (
                "lock group",
                "group: deploy-cloud-run-omi-admin-dashboard-",
                "group: deploy-cloud-run-omi-admin-dashboard-other-",
                "admin deploy must keep the existing lock group",
            ),
            (
                "classifier",
                ".github/scripts/check_admin_deploy_scope.py --github-output",
                "echo applies=true >> \"$GITHUB_OUTPUT\"",
                "admin scope decision must use the shared admin deploy classifier",
            ),
            (
                "commented needs",
                "    needs: scope\n",
                "    # needs: scope\n",
                "admin deploy job must depend on the scope decision",
            ),
            (
                "commented if",
                f"    if: {ADMISSION.SCOPE_CONDITION}\n",
                f"    # if: {ADMISSION.SCOPE_CONDITION}\n",
                "admin deploy job must take the environment slot only when scope applies",
            ),
            (
                "commented environment",
                f"    environment: {ADMISSION.AUTHORIZED_ENVIRONMENT}\n",
                f"    # environment: {ADMISSION.AUTHORIZED_ENVIRONMENT}\n",
                "admin deploy job must use the authorized environment",
            ),
            (
                "scope step id",
                "        id: scope\n",
                "        id: classify\n",
                "admin scope classifier step must keep id: scope",
            ),
            (
                "scope job output",
                "      applies: ${{ steps.scope.outputs.applies }}\n",
                "      applies: 'true'\n",
                "admin scope job must export applies from steps.scope.outputs.applies",
            ),
            (
                "workflow_dispatch",
                "  workflow_dispatch:\n",
                "",
                "admin deploy must keep workflow_dispatch so manual recovery stays available",
            ),
            (
                "dispatch environment input",
                "      environment:\n",
                "      branch:\n",
                "admin deploy workflow_dispatch must expose the environment input",
            ),
            (
                "production dispatch default",
                "        default: 'development'\n",
                "        default: 'prod'\n",
                "admin deploy workflow_dispatch must default to development",
            ),
            (
                "optional authorization",
                "        required: true\n",
                "        required: false\n",
                "admin deploy workflow_dispatch must require authorization without a default",
            ),
            (
                "authorization with a default",
                "        required: true\n",
                "        required: true\n        default: development\n",
                "admin deploy workflow_dispatch must require authorization without a default",
            ),
        )
        for name, old, new, expected in cases:
            with self.subTest(name=name):
                root = self.fixture_root()
                self.mutate(root, old, new)
                self.assertTrue(any(error.startswith(expected) for error in ADMISSION.validate(root)))


class AdminProductionWorkflowAuthorizationTests(unittest.TestCase):
    WORKFLOW_REF = "BasedHardware/omi/.github/workflows/gcp_admin.yml@refs/heads/main"
    CANDIDATE = "b" * 40
    PRIOR_CANDIDATE = "a" * 40

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.key = self.root / "test-key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(self.key)], check=True)
        self.public_key = subprocess.check_output(
            ["openssl", "pkey", "-in", str(self.key), "-pubout"], text=True,
        )
        self.expires = int(time.time()) + 300
        workflow = (ROOT / ADMISSION.WORKFLOW_PATH).read_text(encoding="utf-8")
        self.assertEqual(ADMISSION.validate_workflow(workflow), [])
        scope = ADMISSION.mapping_block(workflow, "scope", 2)
        step = ADMISSION.named_step_block(scope, ADMISSION.AUTHORIZATION_STEP, 6)
        self.command = next(line.removeprefix("        run: ") for line in step.splitlines()
                            if line.startswith("        run: "))

    def authorization(self, sha, expires=None):
        expires = self.expires if expires is None else expires
        message = self.root / "message"
        message.write_text(f"omi-admin-deploy-v1\n{self.WORKFLOW_REF}\nprod\n{sha}\n{expires}\n", encoding="ascii")
        signature = subprocess.check_output(
            ["openssl", "pkeyutl", "-sign", "-inkey", str(self.key), "-rawin", "-in", str(message)],
        )
        return f"{expires}.{base64.b64encode(signature).decode('ascii')}"

    def run_step(self, authorization="", **overrides):
        output = self.root / "github-output"
        output.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", "-e", "-c", self.command], cwd=ROOT, capture_output=True, text=True,
            env={
                **os.environ, "GITHUB_OUTPUT": str(output), "GITHUB_SHA": self.CANDIDATE,
                "GITHUB_WORKFLOW_REF": self.WORKFLOW_REF, "GITHUB_EVENT_NAME": "workflow_dispatch",
                "GITHUB_RUN_ATTEMPT": "1", "ADMIN_DEPLOY_ENVIRONMENT": "prod",
                "ADMIN_DEPLOY_PUBLIC_KEY": self.public_key, "ADMIN_DEPLOY_AUTHORIZATION": authorization,
                **overrides,
            },
        )
        return result, output.read_text(encoding="utf-8") if output.exists() else ""

    def test_direct_prod_with_changed_reader_requires_exact_candidate_authorization(self):
        # The prior candidate's valid authorization cannot admit a new reader candidate.
        for token in ("", self.authorization(self.PRIOR_CANDIDATE)):
            with self.subTest(has_authorization=bool(token)):
                result, output = self.run_step(token)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(output, "")
        result, output = self.run_step(self.authorization(self.CANDIDATE))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output, "environment=prod\n")

    def test_prod_rejects_expired_authorization_and_missing_key(self):
        for token, overrides in (
            (self.authorization(self.CANDIDATE, self.expires - 600), {}),
            (self.authorization(self.CANDIDATE), {"ADMIN_DEPLOY_PUBLIC_KEY": ""}),
            (self.authorization(self.CANDIDATE), {"ADMIN_DEPLOY_PRODUCT_SOURCE": self.PRIOR_CANDIDATE}),
            (self.authorization(self.CANDIDATE), {"GITHUB_RUN_ATTEMPT": "2"}),
            (self.authorization(self.CANDIDATE), {"GITHUB_EVENT_NAME": "push"}),
        ):
            with self.subTest(overrides=overrides):
                result, output = self.run_step(token, **overrides)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(output, "")

    def test_prod_authorization_window_covers_a_hosted_runner_queue_wait(self):
        # A 30-minute token still admits after a ~20-minute runner queue; 1500s
        # remaining fails the old 600s ceiling and passes at 1800s.
        now = int(time.time())
        for remaining in (600, 1500, 1790):
            with self.subTest(remaining=remaining):
                result, output = self.run_step(self.authorization(self.CANDIDATE, now + remaining))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output, "environment=prod\n")
        # The ceiling still rejects a token minted beyond the approved window.
        for remaining in (1920, 3600):
            with self.subTest(remaining=remaining):
                result, output = self.run_step(self.authorization(self.CANDIDATE, now + remaining))
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(output, "")

    def history(self):
        """A disposable main: base -> product -> head, plus an unmerged side commit."""
        repo = self.root / "history"
        git = ["git", *GIT_ISOLATION, "-C", str(repo)]
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]

        def commit(message):
            subprocess.run([*git, *identity, "commit", "-q", "--allow-empty", "-m", message], check=True)
            return subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()

        commit("base")
        product = commit("product")
        head = commit("head")
        subprocess.run([*git, "checkout", "-q", "-b", "side", product], check=True)
        side = commit("side")
        return repo, product, head, side

    def test_prod_admits_signed_product_source_only_on_main_ancestry(self):
        repo, product, head, side = self.history()
        env = {"GIT_DIR": str(repo / ".git"), "GITHUB_SHA": head}
        result, output = self.run_step(self.authorization(product), ADMIN_DEPLOY_PRODUCT_SOURCE=product, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output, "environment=prod\n")
        for token, source in (
            (self.authorization(side), side),        # signed but not on main
            (self.authorization(head), product),     # signed for head, not for the product
            (self.authorization(product), head),     # signed for the product, asked for head
            (self.authorization("f" * 40), "f" * 40), # signed but unknown commit
        ):
            with self.subTest(source=source):
                result, output = self.run_step(token, ADMIN_DEPLOY_PRODUCT_SOURCE=source, **env)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(output, "")

    def test_development_admits_without_production_credentials(self):
        for event, supplied_value in (("workflow_dispatch", "development"), ("push", "")):
            with self.subTest(event=event):
                result, output = self.run_step(
                    supplied_value, GITHUB_EVENT_NAME=event,
                    GITHUB_WORKFLOW_REF=self.WORKFLOW_REF.replace("/main", "/development"),
                    ADMIN_DEPLOY_ENVIRONMENT="development", ADMIN_DEPLOY_PUBLIC_KEY="",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output, "environment=development\n")


if __name__ == "__main__":
    unittest.main()
