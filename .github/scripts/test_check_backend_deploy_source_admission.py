#!/usr/bin/env python3
"""Adversarial fixtures for backend deployment source admission."""

from __future__ import annotations

import base64
import gzip
import hashlib
import importlib.util
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parents[1]
CHECKER_PATH = SCRIPT_DIR / "check_backend_deploy_source_admission.py"
VERIFIER_PATH = SCRIPT_DIR / "verify_backend_release_admission.py"
AUTO_VERIFIER_PATH = SCRIPT_DIR / "verify_auto_backend_release_admission.py"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


CHECKER = load_module("check_backend_deploy_source_admission", CHECKER_PATH)
VERIFIER = load_module("verify_backend_release_admission", VERIFIER_PATH)
AUTO_VERIFIER = load_module("verify_auto_backend_release_admission", AUTO_VERIFIER_PATH)

SHA = "a" * 40
REPOSITORY = "BasedHardware/omi"


def admitted_run(**overrides: object) -> dict[str, object]:
    run: dict[str, object] = {
        "name": "Release Eligibility",
        "path": ".github/workflows/release-eligibility.yml",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "run_attempt": 1,
        "head_branch": "main",
        "head_sha": SHA,
        "head_repository": {"full_name": REPOSITORY},
    }
    run.update(overrides)
    return run


class ReleaseAdmissionVerifierTests(unittest.TestCase):
    def payload(self, **overrides: object) -> dict[str, object]:
        return {"workflow_runs": [admitted_run(**overrides)]}

    def test_accepts_exact_successful_main_proof(self) -> None:
        VERIFIER.validate_admission(self.payload(), sha=SHA, repository=REPOSITORY)

    def test_accepts_githubs_main_qualified_workflow_path(self) -> None:
        VERIFIER.validate_admission(
            self.payload(path=".github/workflows/release-eligibility.yml@main"),
            sha=SHA,
            repository=REPOSITORY,
        )

    def test_backend_default_accepts_successful_rerun(self) -> None:
        VERIFIER.validate_admission(self.payload(run_attempt=2), sha=SHA, repository=REPOSITORY)

    def test_gateway_first_attempt_mode_rejects_rerun(self) -> None:
        with self.assertRaisesRegex(VERIFIER.ReleaseAdmissionError, "no successful main"):
            VERIFIER.validate_admission(
                self.payload(run_attempt=2),
                sha=SHA,
                repository=REPOSITORY,
                require_first_attempt=True,
            )

    def test_rejects_ambiguous_release_sha(self) -> None:
        for value in ("main", "a" * 7, "A" * 40, "0" * 40):
            with self.subTest(value=value), self.assertRaisesRegex(VERIFIER.ReleaseAdmissionError, "release SHA"):
                VERIFIER.validate_admission(self.payload(), sha=value, repository=REPOSITORY)

    def test_rejects_wrong_proof_identity_or_result(self) -> None:
        cases = (
            ("workflow", {"name": "Build"}),
            ("workflow path", {"path": ".github/workflows/build.yml"}),
            ("event", {"event": "pull_request"}),
            ("status", {"status": "in_progress"}),
            ("conclusion", {"conclusion": "failure"}),
            ("branch", {"head_branch": "release"}),
            ("sha", {"head_sha": "b" * 40}),
            ("repository", {"head_repository": {"full_name": "fork/omi"}}),
        )
        for name, overrides in cases:
            with self.subTest(name=name), self.assertRaisesRegex(VERIFIER.ReleaseAdmissionError, "no successful main"):
                VERIFIER.validate_admission(self.payload(**overrides), sha=SHA, repository=REPOSITORY)

    def test_accepts_the_merge_queue_run_of_the_same_commit(self) -> None:
        queue = admitted_run(event="merge_group", head_branch=f"gh-readonly-queue/main/pr-29553-{'c' * 40}")
        unfinished = admitted_run(status="in_progress", conclusion=None)
        cancelled = admitted_run(conclusion="cancelled")
        for runs in ([queue], [unfinished, queue], [cancelled, queue], [queue, admitted_run()]):
            VERIFIER.validate_admission(
                {"workflow_runs": runs}, sha=SHA, repository=REPOSITORY, require_first_attempt=True
            )

    def test_rejects_a_merge_queue_run_that_does_not_prove_main(self) -> None:
        branch = f"gh-readonly-queue/main/pr-29553-{'c' * 40}"
        for name, overrides in (
            ("other base", {"head_branch": f"gh-readonly-queue/release/pr-1-{'c' * 40}"}),
            ("ordinary branch", {"head_branch": "main"}),
            ("suffix", {"head_branch": branch + "/x"}),
            ("sha", {"head_sha": "b" * 40}),
            ("conclusion", {"conclusion": "failure"}),
            ("fork", {"head_repository": {"full_name": "fork/omi"}}),
        ):
            run = admitted_run(**{"event": "merge_group", "head_branch": branch, **overrides})
            with self.subTest(name=name), self.assertRaisesRegex(VERIFIER.ReleaseAdmissionError, "no successful main"):
                VERIFIER.validate_admission({"workflow_runs": [run]}, sha=SHA, repository=REPOSITORY)

    def test_a_later_failed_push_run_keeps_a_serving_commit_installable(self) -> None:
        queue = admitted_run(event="merge_group", head_branch=f"gh-readonly-queue/main/pr-29553-{'c' * 40}")
        failed = admitted_run(conclusion="failure")
        VERIFIER.validate_admission({"workflow_runs": [failed, queue]}, sha=SHA, repository=REPOSITORY)
        with self.assertRaisesRegex(VERIFIER.ReleaseAdmissionError, "no successful main"):
            VERIFIER.validate_admission({"workflow_runs": [failed]}, sha=SHA, repository=REPOSITORY)

    def test_rejects_missing_or_malformed_workflow_runs(self) -> None:
        for payload in ({}, {"workflow_runs": {}}, {"workflow_runs": ["not-a-run"]}):
            with self.subTest(payload=payload), self.assertRaises(VERIFIER.ReleaseAdmissionError):
                VERIFIER.validate_admission(payload, sha=SHA, repository=REPOSITORY)


class ReleaseBranchWorkflowTests(unittest.TestCase):
    branch = "release/listen-hotfix"
    proof_path = Path(".github/workflows/release-eligibility.yml")

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Release fixture")
        self.git("config", "user.email", "release-fixture@example.com")
        self.git("config", "commit.gpgsign", "false")
        self.git("remote", "add", "origin", ".")
        for path in (
            self.proof_path,
            Path(".github/scripts/verify_backend_release_admission.py"),
            Path(".github/scripts/verify_backend_release_floor.py"),
        ):
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, self.repo / path)
        self.git("add", ".")
        self.base = self.commit("Serving base")
        floor = self.repo / "backend/deploy/release_floor.json"
        floor.parent.mkdir(parents=True)
        floor.write_text(json.dumps({"floor": self.base, "reason": "fixture", "since": "2026-01-01"}))
        self.git("add", str(floor))
        self.main_head = self.commit("Main advanced")
        self.git("switch", "-q", "-c", self.branch, self.base)
        self.commit("First carrier change")
        self.head = self.commit("Second carrier change")

    def git(self, *args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def commit(self, message: str) -> str:
        self.git("commit", "-qm", message, "--allow-empty")
        return self.git("rev-parse", "HEAD")

    def step(self, workflow: Path, job: str, step_id: str) -> str:
        job_steps = yaml.safe_load((ROOT / workflow).read_text())["jobs"][job]["steps"]
        return next(step["run"] for step in job_steps if step.get("id") == step_id)

    def run_bash(self, script: str, **env: str) -> tuple[subprocess.CompletedProcess[str], str]:
        output = self.repo / "step-output"
        output.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", "-c", script],
            cwd=self.repo,
            capture_output=True,
            text=True,
            env={**os.environ, "GITHUB_OUTPUT": str(output), "RUNNER_TEMP": str(self.repo), **env},
        )
        return result, output.read_text() if output.exists() else ""

    def test_proof_uses_exact_branch_head_and_the_full_fork_range(self) -> None:
        script = self.step(self.proof_path, "release-eligibility", "range")
        script = script.replace("${{ github.event_name }}", "workflow_dispatch")
        context = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": f"refs/heads/{self.branch}"}
        result, output = self.run_bash(script, **context, GITHUB_SHA=self.head)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output, f"before={self.base}\nafter={self.head}\nproof_ref=refs/heads/ci-evidence/{self.head}\n")
        stale, output = self.run_bash(script, **context, GITHUB_SHA=self.base)
        self.assertNotEqual(stale.returncode, 0)
        self.assertEqual(output, "")

        controls = self.repo / ".github/checks-manifest.yaml"
        controls.write_text("changed")
        self.git("add", str(controls))
        modified_head = self.commit("Modified check controls")
        modified, output = self.run_bash(script, **context, GITHUB_SHA=modified_head)
        self.assertNotEqual(modified.returncode, 0)
        self.assertEqual(output, "")

    def test_build_admits_only_exact_green_release_branch_proof(self) -> None:
        self.git("switch", "-q", "main")
        script = self.step(CHECKER.MANUAL_WORKFLOW_PATH, "firestore_readiness", "admitted_source")
        # Substitute only transport. The checked-in shell, Git and verifier run normally.
        gh_fixture = """gh() {
  if [[ -n "$RELEASE_BRANCH" ]]; then
    [[ "$*" == *"event=workflow_dispatch -f branch=$RELEASE_BRANCH -f status=completed -f head_sha=$DEPLOY_SHA"* ]] || return 1
  else
    [[ "$*" == *"runs?status=completed&head_sha=$DEPLOY_SHA"* ]] || return 1
  fi
  printf '%s' "$PROOF"
}
"""
        cases = (
            ("release branch", {}, {}, True),
            ("branch-qualified path", {"path": f"{self.proof_path}@{self.branch}"}, {}, True),
            (
                "main path",
                {"event": "push", "head_branch": "main", "head_sha": self.main_head},
                {"RELEASE_BRANCH": "", "DEPLOY_SHA": self.main_head},
                True,
            ),
            ("missing proof", None, {}, False),
            ("stale proof", {"head_sha": self.base}, {}, False),
            ("stale request despite exact old proof", {"head_sha": self.base}, {"DEPLOY_SHA": self.base}, False),
            ("different branch", {"head_branch": "release/other"}, {}, False),
            ("main proof replay", {"event": "push", "head_branch": "main"}, {}, False),
            ("push proof on release branch", {"event": "push"}, {}, False),
            ("red proof", {"conclusion": "failure"}, {}, False),
            ("proof still running", {"status": "in_progress"}, {}, False),
            ("different repo", {"head_repository": {"full_name": "fork/omi"}}, {}, False),
            ("different workflow path", {"path": f"{self.proof_path}@main"}, {}, False),
            ("missing release branch", {"head_branch": "release/missing"}, {"RELEASE_BRANCH": "release/missing"}, False),
            ("break glass", {}, {"SKIP_PROOF": "true"}, False),
            ("deploy mode", {}, {"WORKFLOW_MODE": "deploy"}, False),
            ("unqualified source branch", {}, {"RELEASE_BRANCH": "main"}, False),
        )
        for name, proof, overrides, accepted in cases:
            with self.subTest(name=name):
                run = admitted_run(event="workflow_dispatch", head_branch=self.branch, head_sha=self.head)
                run.update(proof or {})
                env = {
                    "DEPLOY_SHA": self.head,
                    "RELEASE_BRANCH": self.branch,
                    "WORKFLOW_MODE": "build-only",
                    "GITHUB_REPOSITORY": REPOSITORY,
                    "SKIP_PROOF": "false",
                    "PROOF": json.dumps({"workflow_runs": [run] if proof is not None else []}),
                    **overrides,
                }
                result, output = self.run_bash(gh_fixture + script, **env)
                self.assertEqual(result.returncode == 0, accepted, result.stderr)
                expected = f"break_glass=false\nadmitted_sha={env['DEPLOY_SHA']}\n" if accepted else ""
                self.assertEqual(output, expected)

        self.git("switch", "-q", self.branch)
        workflow = self.repo / self.proof_path
        workflow.write_text("name: Release Eligibility\n")
        self.git("add", str(workflow))
        modified_head = self.commit("Modified proof workflow")
        self.git("switch", "-q", "main")
        result, output = self.run_bash(
            script, DEPLOY_SHA=modified_head, RELEASE_BRANCH=self.branch, WORKFLOW_MODE="build-only"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reviewed Release Eligibility workflow", result.stderr)
        self.assertEqual(output, "")


class AutomaticReleaseAdmissionVerifierTests(unittest.TestCase):
    def identity(self, **overrides):
        values = {
            "sha": SHA,
            "trigger_sha": SHA,
            "main_sha": SHA,
            "run_attempt": "1",
            "sha_is_ancestor_of_main": True,
            "trigger_is_ancestor_of_sha": True,
        }
        values.update(overrides)
        return AUTO_VERIFIER.AutomaticReleaseIdentity(**values)

    def test_accepts_first_attempt_for_exact_current_main(self) -> None:
        AUTO_VERIFIER.validate(self.identity())

    def test_accepts_a_merged_sha_that_main_has_moved_past(self) -> None:
        """Tip-equality rejected merged commits whenever main moved mid-proof."""
        AUTO_VERIFIER.validate(self.identity(main_sha="b" * 40))

    def test_rejects_reruns_or_stale_current_main(self) -> None:
        for name, overrides, expected in (
            ("rerun", {"run_attempt": "2"}, "first run attempt"),
            ("noncanonical attempt", {"run_attempt": "01"}, "first run attempt"),
            ("unmerged release sha", {"sha_is_ancestor_of_main": False}, "merged into current main"),
            (
                "target older than its trigger",
                {"trigger_is_ancestor_of_sha": False},
                "older than the triggering release SHA",
            ),
        ):
            with self.subTest(name=name), self.assertRaisesRegex(
                AUTO_VERIFIER.AutomaticReleaseAdmissionError, expected
            ):
                AUTO_VERIFIER.validate(self.identity(**overrides))

    def test_rejects_ambiguous_automatic_release_identity(self) -> None:
        for field in ("sha", "trigger_sha", "main_sha"):
            with self.subTest(field=field), self.assertRaisesRegex(
                AUTO_VERIFIER.AutomaticReleaseAdmissionError, "full 40-character"
            ):
                AUTO_VERIFIER.validate(self.identity(**{field: "main"}))


class WorkflowContractTests(unittest.TestCase):
    def test_pushd_service_isolation(self):
        jobs = yaml.safe_load((ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text())["jobs"]
        job = jobs["pushd-helm"]
        script = job["steps"][-1]["run"]
        # Execute the actual preflight. Stop at the first mutation.
        stubs = """
        helm() {
          case "$1" in
            template) echo "$DEPLOYMENT" ;;
            upgrade) echo MUTATION; exit 0 ;;
            *) exit 42 ;;
          esac
        }
        kubectl() {
          case "$3 $4" in
            "create --dry-run=client") cat ;;
            "get pods") echo "$PODS" ;;
            "get services") echo "$SERVICES" ;;
            *) exit 42 ;;
          esac
        }
        """
        labels = {"service_name": "pushd", "app.kubernetes.io/instance": "prod-omi-pushd"}
        deployment = {"spec": {"template": {"metadata": {"labels": labels}}}}
        for name, selector, allowed in (
            ("prod-omi-pushd", {}, False),
            ("pushd-mirror", {"service_name": "pushd"}, False),
            ("mirror", labels, False),
            ("hash-only", {"pod-template-hash": "future"}, False),
            ("hash-match", {"service_name": "pushd", "pod-template-hash": "future"}, False),
            ("hash-other", {"service_name": "pusher", "pod-template-hash": "future"}, True),
            ("live-label", {"track": "existing"}, False),
            ("mirror", {**labels, "track": "other"}, True),
            ("other", {"service_name": "pusher"}, True),
            ("other", {}, True),
        ):
            services = {"items": [{"metadata": {"name": name}, "spec": {"selector": selector}}]}
            with self.subTest(name=name, selector=selector):
                env = {**os.environ, **job["env"], "MODE": "pushd-install",
                       "PODS": json.dumps({"items": [{"metadata": {"labels": {**labels, "track": "existing"}}}]}),
                       "DEPLOYMENT": json.dumps(deployment), "SERVICES": json.dumps(services)}
                result = subprocess.run(["bash", "-c", stubs + script], env=env, capture_output=True)
                self.assertEqual(result.returncode == 0, allowed, result.stderr)
                self.assertEqual(b"MUTATION" in result.stdout, allowed)
                if not allowed:
                    self.assertIn(name.encode(), result.stderr)

        # Only the mirror lane can admit this release-owned ClusterIP. Rollback
        # must tolerate it before Helm runs and require its absence afterwards.
        selector = {"app.kubernetes.io/name": "pushd", "app.kubernetes.io/instance": job["env"]["RELEASE"],
                    "pushd-mirror": "true"}
        metadata = {"name": job["env"]["RELEASE"], "annotations": {
            "meta.helm.sh/release-name": job["env"]["RELEASE"],
            "meta.helm.sh/release-namespace": job["env"]["NAMESPACE"],
        }}
        spec = {"type": "ClusterIP", "selector": selector,
                "ports": [{"port": 8080, "targetPort": "http", "protocol": "TCP"}]}
        approved = {"metadata": metadata, "spec": spec}
        deployment["spec"]["template"]["metadata"]["labels"] = {**selector, "service_name": "pushd"}
        deployment["spec"]["replicas"] = 1
        mirror_env = {"PUSHD_MODE": "mirror", "PUSHD_SETTINGS": "live", "PUSHD_CUSTODY": "off",
                      "PUSHD_APP_INTEGRATIONS": "off", "PUSHD_MAX_SESSIONS": "13", "FIRESTORE_DATABASE_ID": "omi-uc1"}
        deployment["spec"]["template"]["spec"] = {"containers": [{
            "command": ["/pushd"], "image": "gcr.io/based-hardware/workerd@" + job["env"]["PUSHD_DIGEST"],
            "env": [{"name": k, "value": v} for k, v in mirror_env.items()] + [
                {"name": "PUSHER_SHARED_SECRET", "valueFrom": {"secretKeyRef": {
                    "name": "prod-omi-backend-secrets", "key": "PUSHER_SHARED_SECRET"}}}],
        }]}
        pod = deployment["spec"]["template"]["spec"]
        pod.update(serviceAccountName="prod-omi-pushd-mirror", automountServiceAccountToken=False)
        isolation = script.split('helm template', 1)[0]
        for override in ({"serviceAccountName": "prod-omi-pushd"}, {"automountServiceAccountToken": True}):
            with self.subTest(override=override):
                template = deployment["spec"]["template"]
                wrong = {"spec": {"replicas": 1, "template": {**template, "spec": {**pod, **override}}}}
                env = {**os.environ, **job["env"], "MODE": "pushd-mirror", "PODS": '{"items":[]}',
                       "DEPLOYMENT": json.dumps(wrong), "SERVICES": '{"items":[]}'}
                result = subprocess.run(["bash", "-c", stubs + script], env=env, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(b"MUTATION", result.stdout)
        for mode, phase, services, allowed in (
            ("pushd-install", "before", [approved], False),
            ("pushd-rollback", "before", [approved], False),
            ("pushd-mirror", "before", [], True),
            ("pushd-mirror", "after", [], False),
            ("pushd-mirror", "after", [approved], True),
            ("pushd-mirror-stop", "before", [approved], True),
            ("pushd-mirror-stop", "after", [approved], False),
            ("pushd-mirror-stop", "after", [], True),
            ("pushd-mirror", "before", [approved, {"metadata": {"name": "extra"}, "spec": spec}], False),
            ("pushd-mirror", "before", [{**approved, "spec": {**spec, "selector": labels}}], False),
            ("pushd-mirror", "before", [{**approved, "spec": {**spec, "type": "NodePort"}}], False),
            ("pushd-mirror", "before", [{**approved, "spec": {**spec, "externalIPs": ["192.0.2.1"]}}], False),
            ("pushd-mirror", "before", [{**approved, "metadata": {"name": metadata["name"]}}], False),
        ):
            with self.subTest(mode=mode, phase=phase, services=services):
                env = {**os.environ, **job["env"], "MODE": mode, "PODS": '{"items":[]}',
                       "DEPLOYMENT": json.dumps(deployment), "SERVICES": json.dumps({"items": services})}
                result = subprocess.run(["bash", "-c", stubs + isolation + 'echo "$DEPLOYMENT" | check_isolation ' + phase],
                                        env=env, capture_output=True)
                self.assertEqual(result.returncode == 0, allowed, result.stderr)

    def test_pushd_exact_image_proof(self):
        jobs = yaml.safe_load((ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text())["jobs"]
        job = jobs["pushd-helm"]
        self.assertEqual(job["needs"], ["validate-production-boundary", "firestore_readiness"])
        self.assertEqual(job["environment"], "prod")
        self.assertIn("needs.firestore_readiness.outputs.break_glass == 'false'", job["if"])
        steps = job["steps"]
        proof = next(step for step in steps if step["name"].startswith("Bind the workerd digest"))
        self.assertLess(steps.index(proof), next(i for i, s in enumerate(steps) if "helm upgrade" in s.get("run", "")))
        digest = "sha256:" + "1" * 64
        tree = "b" * 40
        # Simulate a tree-tag reuse with an older revision, including the
        # otherwise tempting case where the tree is exactly right.
        stubs = """
        git() { if [[ "$2" == HEAD ]]; then echo "$SOURCE"; else echo "$TREE"; fi; }
        docker() {
          [[ "$*" == "buildx imagetools inspect gcr.io/based-hardware/workerd@$PUSHD_DIGEST "* ]] || return 1
          echo "$LABELS"
        }
        """
        for pin, revision, image_tree, accepted in (
            (digest, SHA, tree, True),
            (digest, "c" * 40, tree, False),
            (digest, None, tree, False),
            (digest, SHA, None, False),
            ("latest", SHA, tree, False),
        ):
            labels = {"org.opencontainers.image.revision": revision, "omi.workerd.backend-go-tree": image_tree}
            with self.subTest(pin=pin, labels=labels):
                result = subprocess.run(
                    ["bash", "-c", stubs + proof["run"]],
                    env=dict(os.environ, SOURCE=SHA, REQUESTED_SHA=SHA, TREE=tree, LABELS=json.dumps(labels),
                             PUSHD_DIGEST=pin, GITHUB_STEP_SUMMARY=os.devnull),
                    capture_output=True,
                )
                self.assertEqual(result.returncode == 0, accepted, result.stderr)

    def fixture_root(self) -> Path:
        temp = Path(tempfile.mkdtemp())
        for relative in (
            CHECKER.AUTO_WORKFLOW_PATH,
            CHECKER.MANUAL_WORKFLOW_PATH,
            CHECKER.ADMISSION_VERIFIER_PATH,
            CHECKER.AUTO_ADMISSION_VERIFIER_PATH,
            CHECKER.DEPLOY_BACKEND_STACK_ACTION,
            CHECKER.FIRESTORE_READINESS_ACTION,
        ):
            source = ROOT / relative
            destination = temp / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        self.addCleanup(shutil.rmtree, temp)
        return temp

    def mutate(self, root: Path, relative: Path, old: str, new: str) -> None:
        path = root / relative
        text = path.read_text(encoding="utf-8")
        if old in text:
            path.write_text(text.replace(old, new, 1), encoding="utf-8")
            return
        composite = root / CHECKER.DEPLOY_BACKEND_STACK_ACTION
        composite_text = composite.read_text(encoding="utf-8")
        self.assertIn(old, composite_text)
        composite.write_text(composite_text.replace(old, new, 1), encoding="utf-8")

    @staticmethod
    def _step_end(text: str, start: int) -> int:
        boundary = re.search(r"\n(?:      - |  \S)", text[start + 1 :])
        if boundary is None:
            return len(text)
        return start + 1 + boundary.start() + 1

    def move_step_before(self, root: Path, relative: Path, name: str, before_name: str) -> None:
        path = root / relative
        text = path.read_text(encoding="utf-8")
        marker = f"      - name: {name}"
        before_marker = f"      - name: {before_name}"
        start = text.index(marker)
        end = self._step_end(text, start)
        step = text[start:end]
        text = text[:start] + text[end:]
        before = text.index(before_marker)
        path.write_text(text[:before] + step + text[before:], encoding="utf-8")

    def test_listend_publish_rejects_other_refs_and_serving_commands(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "github.ref == 'refs/heads/main' &&\n      inputs.mode == 'listend-image-only' &&",
            "inputs.mode == 'listend-image-only' &&",
        )
        self.assertIn(
            "listend publish must run only for the normal admitted main-ref production image-only mode",
            CHECKER.validate(root),
        )
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            '          repository="gcr.io/based-hardware/listend"',
            '          kubectl rollout restart deployment/listend\n'
            '          repository="gcr.io/based-hardware/listend"',
        )
        self.assertIn("listend publish must not touch a serving surface: kubectl", CHECKER.validate(root))

    def test_workerd_publish_requires_production_admission_and_is_image_only(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "inputs.mode == 'workerd-image-only' &&",
            "(inputs.mode == 'workerd-image-only' || inputs.mode == 'deploy') &&",
        )
        self.assertIn(
            "workerd publish must run only for the normal admitted main-ref production image-only mode",
            CHECKER.validate(root),
        )
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            '          repository="gcr.io/based-hardware/workerd"',
            '          kubectl rollout restart deployment/workerd\n'
            '          repository="gcr.io/based-hardware/workerd"',
        )
        self.assertIn("workerd publish must not touch a serving surface: kubectl", CHECKER.validate(root))

    def test_workerd_publish_keys_images_by_backend_go_tree(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            '--label "omi.workerd.backend-go-tree=$tree"',
            '--label "omi.workerd.unused=$tree"',
        )
        self.assertIn(
            'workerd publish must retain --label "omi.workerd.backend-go-tree=$tree"',
            CHECKER.validate(root),
        )
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            'tree_image="$repository:tree-$recipe-${tree:0:20}"',
            'tree_image="$image"',
        )
        self.assertIn(
            'workerd publish must retain tree_image="$repository:tree-$recipe-${tree:0:20}"',
            CHECKER.validate(root),
        )

    def test_workerd_helm_requires_admission_and_identity_binding(self) -> None:
        cases = (
            (
                "(inputs.mode == 'workerd-install' || inputs.mode == 'workerd-rollback' ||",
                "(inputs.mode == 'workerd-install' || inputs.mode == 'deploy' ||",
                "workerd helm must run only for normal admitted main-ref production install or rollback",
            ),
            (
                'if [[ "$identity" != "$EXPECTED_IDENTITY" ]]; then',
                'if false; then',
                'workerd helm must retain if [[ "$identity" != "$EXPECTED_IDENTITY" ]]; then',
            ),
            (
                '--verify-image "$REPOSITORY" --check-worktree)"',
                ')"',
                'workerd helm must retain --verify-image "$REPOSITORY" --check-worktree)"',
            ),
            (
                '--ref "$ADMITTED_SHA" --chart "$CHART" --release "$RELEASE" ${values[@]+"${values[@]}"} \\',
                '--ref "$ADMITTED_SHA" \\',
                'workerd helm must retain --ref "$ADMITTED_SHA" --chart "$CHART" --release "$RELEASE" ${values[@]+"${values[@]}"} \\',
            ),
            (
                "RELEASE: ${{ endsWith(inputs.mode, '-batchshadow') && 'prod-omi-batchshadow' || 'prod-omi-workerd' }}",
                "RELEASE: ${{ inputs.release }}",
                "workerd helm must retain RELEASE: ${{ endsWith(inputs.mode, '-batchshadow') && 'prod-omi-batchshadow' || 'prod-omi-workerd' }}",
            ),
            (
                'check-intake-transition.sh "$ACTION" "$INTAKE_ROLLBACK_DISARMED" "$live_values" "$target_values"',
                "continuing.",
                'workerd helm must retain check-intake-transition.sh "$ACTION" '
                '"$INTAKE_ROLLBACK_DISARMED" "$live_values" "$target_values"',
            ),
            (
                'kubectl -n "$NAMESPACE" wait --for=condition=complete "job/$job" --timeout=150s',
                "true",
                'workerd helm must retain kubectl -n "$NAMESPACE" wait --for=condition=complete "job/$job" --timeout=150s',
            ),
            (
                'jq -e --arg sha "$manifest_sha" \'.manifest_sha256 | test("^[0-9a-f]{64}$") and . == $sha\' <<< "$RECEIPT"',
                "true",
                'workerd helm must retain jq -e --arg sha "$manifest_sha" '
                '\'.manifest_sha256 | test("^[0-9a-f]{64}$") and . == $sha\' <<< "$RECEIPT"',
            ),
            (
                'if [[ "$REVISION" == 0 ]]; then',
                "if false; then",
                'workerd helm must retain if [[ "$REVISION" == 0 ]]; then',
            ),
            (
                'check-intake-transition.sh restore "" "$install_values" "$prior_values"',
                "continuing.",
                'workerd helm must retain check-intake-transition.sh restore "" "$install_values" "$prior_values"',
            ),
            (
                'if [[ "$ACTION" == install && "$image" != "$REPOSITORY@$WORKERD_DIGEST" ]]; then',
                "if false; then",
                'workerd helm must retain if [[ "$ACTION" == install && "$image" != "$REPOSITORY@$WORKERD_DIGEST" ]]; then',
            ),
            (
                "printf 'enabled: true\\n' > \"$RUNNER_TEMP/release-values.yaml\"",
                "true",
                "workerd helm must retain printf 'enabled: true\\n' > \"$RUNNER_TEMP/release-values.yaml\"",
            ),
            (
                'render templates/migration-serviceaccount.yaml | kubectl -n "$NAMESPACE" apply -f -',
                "true",
                'workerd helm must retain render templates/migration-serviceaccount.yaml | kubectl -n "$NAMESPACE" apply -f -',
            ),
            (
                "      - name: Install chart\n        id: install\n        if: env.ACTION == 'install'\n",
                "      - name: Install chart\n        id: install\n        if: env.ACTION == 'install'\n        env:\n          RELEASE: ${{ inputs.workerd_identity }}\n",
                "workerd helm must set RELEASE exactly once, in the job env",
            ),
            (
                'if [[ -f "$CHART/templates/migration-serviceaccount.yaml" ]]; then',
                "if true; then",
                'workerd helm must retain if [[ -f "$CHART/templates/migration-serviceaccount.yaml" ]]; then',
            ),
            (
                'if [[ "$RELEASE" == prod-omi-batchshadow && "$REVISION" == 0 ]]; then',
                'if [[ "$REVISION" == 0 ]]; then',
                'workerd helm must retain if [[ "$RELEASE" == prod-omi-batchshadow && "$REVISION" == 0 ]]; then',
            ),
            (
                '[[ -z "$left" ]] || { echo "::error::$RELEASE pods remain after uninstall: $left" >&2; exit 1; }',
                "true",
                'workerd helm must retain [[ -z "$left" ]] || { echo "::error::$RELEASE pods remain after uninstall: $left" >&2; exit 1; }',
            ),
            (
                'if status_err="$(helm -n "$NAMESPACE" status "$RELEASE" 2>&1 >/dev/null)" || [[ "$status_err" != *"release: not found"* ]]; then',
                "if false; then",
                'workerd helm must retain if status_err="$(helm -n "$NAMESPACE" status "$RELEASE" 2>&1 >/dev/null)" || [[ "$status_err" != *"release: not found"* ]]; then',
            ),
            (
                '[[ -z "$RELEASE_VALUES" ]] || values+=(-f "$RELEASE_VALUES")\n          helm upgrade --install "$RELEASE" "$CHART"',
                'helm upgrade --install "$RELEASE" "$CHART"',
                'workerd helm must retain [[ -z "$RELEASE_VALUES" ]] || values+=(-f "$RELEASE_VALUES")\n          helm upgrade --install "$RELEASE" "$CHART"',
            ),
            (
                '[[ "$RELEASE" == prod-omi-batchshadow && "$REQUESTED_REVISION" == 0 && "$ACTION" == rollback ]] ||',
                'true ||',
                'workerd helm must retain [[ "$RELEASE" == prod-omi-batchshadow && "$REQUESTED_REVISION" == 0 && "$ACTION" == rollback ]] ||',
            ),
            (
                "version: v4.2.4",
                "version: latest",
                "workerd helm must retain version: v4.2.4",
            ),
            (
                "if: failure() && env.ACTION == 'install' && steps.install.outcome != 'skipped'",
                "if: false",
                "workerd helm must retain if: failure() && env.ACTION == 'install' && steps.install.outcome != 'skipped'",
            ),
        )
        for old, new, error in cases:
            with self.subTest(error=error):
                root = self.fixture_root()
                self.mutate(root, CHECKER.MANUAL_WORKFLOW_PATH, old, new)
                self.assertIn(error, CHECKER.validate(root))

    def test_workerd_ledger_boundary(self) -> None:
        job = yaml.safe_load((ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text())["jobs"]["workerd-helm"]
        steps = {step["name"]: step for step in job["steps"]}
        self.assertEqual(job["environment"], "prod")
        self.assertIn("startsWith(inputs.release_version, 'ledger-') && 'ledger'", job["env"]["ACTION"])
        self.assertEqual(steps["Checkout ledger reader"]["with"]["ref"], "${{ github.workflow_sha }}")
        self.assertEqual(steps["Compare workerd ledgers"]["if"], "env.ACTION == 'ledger'")
        for name in ("Record current release", "Verify rollout and readiness"):
            self.assertIn("env.ACTION != 'ledger'", steps[name]["if"])
        for name in ("Admit approved migrations", "Compare ledgers after approved migrations"):
            self.assertNotIn("ledger", steps[name]["if"])
        for name in ("Run migration Job", "Install chart", "Admit isolated claims", "Verify runtime schema",
                     "Roll back to requested revision", "Restore prior revision after a failed install"):
            self.assertNotIn("ledger", steps[name]["if"])
            self.assertRegex(steps[name]["if"], r"env.ACTION == '(install|migrate|rollback)'")

        rendered = "b" * 64
        identity = json.dumps({"rendered_sha256": rendered})
        env = dict(os.environ, ACTION="ledger", MODE="workerd-install", RELEASE="prod-omi-workerd",
                   ADMITTED_SHA=SHA, GITHUB_RUN_ATTEMPT="1",
                   IDENTITY=identity, EXPECTED_IDENTITY=identity, WORKERD_DIGEST="sha256:" + "a" * 64,
                   RELEASE_VALUES="", CHART="chart", REPOSITORY="repo", GITHUB_STEP_SUMMARY=os.devnull,
                   MIGRATION_ADMISSION="ledger-before:" + rendered)
        for changes, ok in (
            ({}, True), ({"MIGRATION_ADMISSION": "ledger-after:" + rendered}, True),
            ({"MIGRATION_ADMISSION": "ledger-other:" + rendered}, False),
            ({"MIGRATION_ADMISSION": "ledger-before:" + "f" * 64}, False),
            ({"MODE": "workerd-rollback"}, False), ({"RELEASE": "prod-omi-batchshadow"}, False),
            ({"GITHUB_RUN_ATTEMPT": "2"}, False), ({"EXPECTED_IDENTITY": "different"}, False),
            ({"IDENTITY": "{}", "EXPECTED_IDENTITY": "{}"}, False),
        ):
            with self.subTest(changes=changes):
                result = subprocess.run(
                    ["bash", "-c", 'bash() { echo "$IDENTITY"; }\n' + steps["Verify release identity"]["run"]],
                    capture_output=True, text=True, env=env | changes,
                )
                self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_workerd_ledger_evidence(self) -> None:
        reader = load_module("workerd_ledger", SCRIPT_DIR / "workerd_ledger.py")
        utc = "2026-12-22T06:30:00Z"
        names = {"queue": [f"{i:03}.sql" for i in range(1, 7)],
                 "session": [f"{i:03}.sql" for i in (*range(1, 19), 20)]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for ledger, path in (("queue", "queue"), ("session", "adapters/sessionstore")):
                (root / path / "migrations").mkdir(parents=True)
                with self.assertRaises(ValueError):
                    reader.inventory(root)
                for name in names[ledger]:
                    (root / path / "migrations" / name).write_text(f"-- {ledger} {name}\n")
            expected = reader.inventory(root)
        self.assertEqual(sorted(expected), sorted((ledger, name) for ledger in names for name in names[ledger]))

        after = [(ledger, name, sha) for (ledger, name), sha in expected.items()]
        before = [row for row in after if row[:2] != ("session", "018.sql")]
        sha = expected["session", "018.sql"]
        drifted = [("session", "018.sql", "d" * 64)]
        extra = [("session", "019.sql", "a" * 64)]
        for phase, rows, ok, evidence in (
            ("ledger-before", before, True, "missing files: session/018.sql\nmatches queue=6/6 session=18/19"),
            ("ledger-after", after, True, "missing files: none\nmatches queue=6/6 session=19/19"),
            ("ledger-after", after, True, f'"018.sql" match recorded={sha} pinned={sha}'),
            ("ledger-after", before, False, "missing files: session/018.sql"),
            ("ledger-before", after, False, "missing files: none"),
            ("ledger-before", before + extra, False, '"019.sql" unexpected'),
            ("ledger-after", after + extra, False, '"019.sql" unexpected'),
            ("ledger-before", before[1:] + [(*before[0][:2], "d" * 64)], False, "drift recorded=" + "d" * 64),
            ("ledger-after", before + drifted, False, "drift recorded=" + "d" * 64),
            ("ledger-after", before + [("session", "018.sql", "bad")], False, "drift recorded=invalid"),
        ):
            with self.subTest(phase=phase, evidence=evidence):
                passed, report, _ = reader.compare(phase, expected, [utc, rows])
                self.assertEqual(passed, ok)
                self.assertIn(utc, report)
                self.assertIn(evidence, report)
        # A second pending file passes before, so the report has to name it.
        passed, report, _ = reader.compare("ledger-before", expected, [utc, before[1:]])
        self.assertTrue(passed)
        self.assertIn(f"missing files: {before[0][0]}/{before[0][1]}, session/018.sql", report)
        for rows in (None, after + drifted):
            with self.assertRaises(ValueError):
                reader.compare("ledger-after", expected, [utc, rows])

    def test_workerd_applies_only_the_approved_sql(self) -> None:
        from unittest.mock import patch

        reader = load_module("workerd_ledger", SCRIPT_DIR / "workerd_ledger.py")
        utc = "2026-12-22T06:30:00Z"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            internal = root / "backend-go/internal"
            for path in ("queue", "adapters/sessionstore", "adapters/sessionprivacy"):
                (internal / path / "migrations").mkdir(parents=True)
                for name in ("001.sql", "002.sql"):
                    (internal / path / "migrations" / name).write_text(f"-- {path} {name}\n")
            sha = {
                (path, name): hashlib.sha256((internal / path / "migrations" / name).read_bytes()).hexdigest()
                for path in ("queue", "adapters/sessionstore", "adapters/sessionprivacy")
                for name in ("001.sql", "002.sql")
            }
            privacy = [sha["adapters/sessionprivacy", name] for name in ("001.sql", "002.sql")]
            both = ",".join([sha["queue", "002.sql"], sha["adapters/sessionstore", "002.sql"], *privacy])
            full = [(ledger, name, digest) for (ledger, name), digest in reader.inventory(internal).items()]
            one = [row for row in full if row[:2] != ("session", "002.sql")]
            two = [row for row in one if row[:2] != ("queue", "002.sql")]
            drift = [row for row in one if row[:2] != ("queue", "001.sql")] + [("queue", "001.sql", "d" * 64)]
            for label, rows, approved, ok in (
                ("both pending", two, both, True),
                ("one already applied by hand", one, both, True),
                ("a retry after the ledgers committed", full, both, True),
                ("pending file not approved", two, ",".join([sha["queue", "002.sql"], *privacy]), False),
                ("privacy file not approved", full, privacy[0], False),
                ("drift", drift, both, False),
                ("unexpected row", [*one, ("session", "009.sql", "a" * 64)], both, False),
            ):
                with self.subTest(label), patch.object(reader, "Path", lambda path: root / path), patch.dict(
                    os.environ, {"GITHUB_STEP_SUMMARY": os.devnull}
                ), patch.object(reader, "observe", return_value=[utc, rows]):
                    if ok:
                        reader.main("apply-approved", approved)
                    else:
                        with self.assertRaisesRegex(SystemExit, "Hold migration"):
                            reader.main("apply-approved", approved)
        for arguments in (("apply-approved",), ("apply-approved", "short"), ("ledger-after", "e" * 64)):
            with self.assertRaisesRegex(SystemExit, "Invalid"):
                reader.main(*arguments)

    def test_workerd_approved_install_is_bound_and_first_attempt(self) -> None:
        job = yaml.safe_load((ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text())["jobs"]["workerd-helm"]
        script = next(step["run"] for step in job["steps"] if step["name"] == "Verify release identity")
        rendered, approved = "a" * 64, "c" * 64
        identity = json.dumps({"rendered_sha256": rendered})
        for admission, attempt, release, ok in (
            (f"apply-approved:{rendered}:{approved}", "1", "prod-omi-workerd", True),
            (f"apply-approved:{rendered}:{approved},{approved}", "1", "prod-omi-workerd", True),
            (f"apply-approved:{rendered}:{approved},", "1", "prod-omi-workerd", False),
            (f"apply-approved:{rendered}:{approved}", "2", "prod-omi-workerd", False),
            (f"apply-approved:{'b' * 64}:{approved}", "1", "prod-omi-workerd", False),
            (f"apply-approved:{rendered}:", "1", "prod-omi-workerd", False),
            (f"apply-approved:{rendered}:{approved}0", "1", "prod-omi-workerd", False),
            ("", "2", "prod-omi-workerd", True),
        ):
            with self.subTest(admission=admission, attempt=attempt):
                result = subprocess.run(
                    ["bash", "-c", 'bash() { echo "$IDENTITY"; }\n' + script], capture_output=True, text=True,
                    env=dict(os.environ, ACTION="install", IDENTITY=identity, EXPECTED_IDENTITY=identity,
                             MIGRATION_ADMISSION=admission, WORKERD_DIGEST="sha256:" + "1" * 64, MODE="workerd-install",
                             GITHUB_RUN_ATTEMPT=attempt, RELEASE=release, RELEASE_VALUES="", CHART="chart",
                             ADMITTED_SHA=SHA, REPOSITORY="repo", GITHUB_STEP_SUMMARY=os.devnull),
                )
                self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_workerd_ledger_reader(self) -> None:
        from unittest.mock import patch

        reader = load_module("workerd_ledger", SCRIPT_DIR / "workerd_ledger.py")
        spec = reader.job("fixture")["spec"]
        self.assertEqual(spec["backoffLimit"], 0)
        self.assertEqual(spec["ttlSecondsAfterFinished"], 600)
        pod = spec["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        client, = pod["containers"]
        self.assertEqual(client["env"], [{"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": {
            "name": "prod-omi-workerd-runtime", "key": "DATABASE_URL"}}}])
        self.assertIn("ON_ERROR_STOP=1", client["args"][0])
        self.assertIn("REPEATABLE READ READ ONLY", reader.SQL)
        self.assertEqual(re.findall(r"FROM public\.(\w+)", reader.SQL), ["queue_schema", "schema_sessionstore"])
        with patch.object(reader, "inventory", return_value={}), patch.object(
            reader, "observe", side_effect=subprocess.CalledProcessError(1, "private")
        ), self.assertRaisesRegex(SystemExit, "unreadable"):
            reader.main("ledger-before")
        with tempfile.TemporaryDirectory() as empty, patch.object(reader, "Path", lambda _: Path(empty)), patch.object(
            reader, "observe"
        ) as observe, self.assertRaisesRegex(SystemExit, "unreadable"):
            reader.main("ledger-after")
        observe.assert_not_called()

    def test_workerd_migration_is_a_separate_admission(self) -> None:
        job = yaml.safe_load((ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text())["jobs"]["workerd-helm"]
        steps = {step["name"]: step for step in job["steps"]}
        self.assertEqual(steps["Run migration Job"]["if"], "env.ACTION == 'migrate' || env.ACTION == 'install'")
        self.assertEqual(steps["Install chart"]["if"], "env.ACTION == 'install'")
        self.assertIn("--set migration.enabled=false --no-hooks", steps["Install chart"]["run"])
        self.assertIn("env.ACTION != 'migrate'", steps["Verify rollout and readiness"]["if"])
        script = steps["Verify release identity"]["run"]
        identity = json.dumps({"digest": "sha256:" + "1" * 64, "rendered_sha256": "a" * 64})
        approval = "migrate-only:" + "a" * 64
        for request, admission, attempt, ok in (
            ("wrong identity", approval, "1", False),
            (identity, "", "1", False),
            (identity, "migrate-only:" + "b" * 64, "1", False),
            (identity, approval, "2", False),
            (identity, approval, "1", True),
        ):
            with self.subTest(request=request, admission=admission, attempt=attempt):
                result = subprocess.run(
                    ["bash", "-c", 'bash() { echo "$IDENTITY"; }\n' + script],
                    capture_output=True, text=True,
                    env=dict(os.environ, ACTION="migrate", IDENTITY=identity, EXPECTED_IDENTITY=request,
                             MIGRATION_ADMISSION=admission, WORKERD_DIGEST="sha256:" + "1" * 64,
                             GITHUB_RUN_ATTEMPT=attempt, RELEASE="prod-omi-workerd", RELEASE_VALUES="",
                             CHART="chart", ADMITTED_SHA=SHA, REPOSITORY="repo", GITHUB_STEP_SUMMARY=os.devnull),
                )
                self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_workerd_install_migration_job(self) -> None:
        job = yaml.safe_load((ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text())["jobs"]["workerd-helm"]
        script = next(step["run"] for step in job["steps"] if step["name"] == "Run migration Job")
        stubs = r"""
        helm() { cat "$RUNNER_TEMP/template"; }
        kubectl() {
          case "$*" in
            'create --dry-run=client'*' -o json') cat "$RUNNER_TEMP/migration.yaml" ;;
            'create --dry-run=client'*' -o jsonpath='*) echo prod-omi-workerd-migrate ;;
            *'get job/'*) return 1 ;;
            *'create -f -') cat > "$RUNNER_TEMP/probe" ;;
            *'create -f '*) cp "$RUNNER_TEMP/migration.yaml" "$RUNNER_TEMP/applied" ;;
            *'wait --for=condition=complete job/workerd-plan-'*) return "$PROBE" ;;
            *'wait --for=condition=complete job/prod-omi-workerd-migrate '*) return "$WAIT" ;;
            *'logs job/workerd-plan-'*) echo "$PLAN" ;;
            *) return 1 ;;
          esac
        }
        """
        digest = "sha256:" + "a" * 64
        container = {"image": "repo@" + digest, "args": ["migrate"], "env": [
            {"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": {"name": "prod-omi-workerd-migrator", "key": "DATABASE_URL"}}}]}
        template = {"metadata": {"name": "prod-omi-workerd-migrate"}, "spec": {
            "activeDeadlineSeconds": 120, "template": {"spec": {"containers": [container]}}}}
        for action, plan, probe, wait, applied, ok, *approved in (
            ("install", "current", 0, 0, False, True),
            ("install", "pending", 0, 0, True, True),
            ("install", "pending", 0, 1, True, False),
            ("install", "pending", 1, 0, False, False),
            ("install", "unknown", 0, 0, False, False),
            ("migrate", "", 1, 0, True, True),
            # Admitted pending SQL takes the full migration; nothing pending keeps the ordinary additive plan.
            ("install", "", 1, 0, True, True, "true"),
            ("install", "", 1, 1, True, False, "true"),
            ("install", "current", 0, 0, False, True, "false"),
        ):
            full = action == "migrate" or approved == ["true"]
            with self.subTest(action=action, plan=plan, probe=probe, wait=wait, approved=approved), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "template").write_text(json.dumps(template))
                result = subprocess.run(["bash", "-c", stubs + script], capture_output=True, text=True,
                    env=dict(os.environ, ACTION=action, CHART="chart", RELEASE="prod-omi-workerd", RELEASE_VALUES="",
                             WORKERD_DIGEST=digest, NAMESPACE="test", REPOSITORY="repo", RUNNER_TEMP=tmp,
                             GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1", GITHUB_STEP_SUMMARY=os.devnull,
                             PLAN=plan, PROBE=str(probe), WAIT=str(wait),
                             APPROVED="".join(approved)))
                self.assertEqual(result.returncode == 0, ok, result.stderr)
                self.assertEqual((root / "applied").exists(), applied)
                self.assertEqual((root / "probe").exists(), not full)
                for path, arg, account in (("probe", "migration-plan", "runtime"),
                                           ("applied", "migrate" if full else "migrate-additive", "migrator")):
                    if (root / path).exists():
                        spec = json.loads((root / path).read_text())["spec"]
                        self.assertEqual(spec["activeDeadlineSeconds"], 120)
                        worker = spec["template"]["spec"]["containers"][0]
                        self.assertEqual(worker["args"], [arg])
                        self.assertEqual(worker["env"][0]["valueFrom"]["secretKeyRef"]["name"], "prod-omi-workerd-" + account)

    def test_workerd_prewrite_fences_claims_schema_and_rollback(self) -> None:
        job = yaml.safe_load((ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text())["jobs"]["workerd-helm"]
        steps = {step["name"]: step for step in job["steps"]}
        preflight = next(step for step in job["steps"] if step.get("id") == "preflight")
        recheck = steps["Recheck the rollback target immediately before install"]
        self.assertEqual(preflight["if"], "inputs.mode == 'workerd-install' && env.ACTION == 'install'")
        self.assertEqual(recheck["if"], preflight["if"])
        self.assertEqual(steps["Verify runtime schema"]["if"], preflight["if"])
        preflight["run"] += "\n" + steps["Verify runtime schema"]["run"]
        # Only local fixtures. Execute the workflow's own shell and jq, including the generated Job.
        stubs = r"""
        helm() {
          case "$*" in
            template*) cat "$RUNNER_TEMP/target" ;;
            *history*) echo "$HISTORY" ;;
            *'get manifest'*) cat "$RUNNER_TEMP/manifest" ;;
            *'get values'*) echo "$VALUES" ;;
            *) return 1 ;;
          esac
        }
        kubectl() {
          case "$*" in
            'create --dry-run=client'*) cat ;;
            *'get deployment/'*) cat "$RUNNER_TEMP/live" ;;
            *'get -f '*) cat "$RUNNER_TEMP/objects" ;;
            *'wait --for=condition=Ready externalsecret/prod-omi-backend-external-secret'*) return "$WAIT" ;;
            *'get secret prod-omi-backend-secrets -o json'*) cat "$RUNNER_TEMP/keys" ;;
            *'create -f -'*) cat > "$RUNNER_TEMP/job" ;;
            *'wait --for=condition=complete'*) return "$WAIT" ;;
            *) return 1 ;;
          esac
        }
        """
        release, namespace = "prod-omi-workerd", "prod-omi-backend"
        repository = "gcr.io/based-hardware/workerd"
        digest, target = "sha256:" + "a" * 64, "sha256:" + "b" * 64
        identity = json.dumps({"digest": target, "rendered_sha256": "c" * 64})
        worker = {"name": "workerd", "image": repository + "@" + digest, "env": [
            {"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": {"name": "prod-omi-workerd-runtime", "key": "DATABASE_URL"}}},
            {"name": "WORKERS", "value": "4"},
        ]}
        live = {
            "metadata": {"name": release, "namespace": namespace, "uid": "uid1", "generation": 2,
                         "annotations": {"meta.helm.sh/release-name": release, "meta.helm.sh/release-namespace": namespace}},
            "spec": {"replicas": 2, "template": {"spec": {"serviceAccountName": release, "containers": [worker]}}},
        }

        def history(*statuses):
            return json.dumps([{"revision": 7 + i, "chart": "workerd-0.1.0", "status": s} for i, s in enumerate(statuses)])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = dict(os.environ, RUNNER_TEMP=tmp, GITHUB_OUTPUT=str(root / "output"), GITHUB_STEP_SUMMARY=str(root / "summary"),
                       RELEASE=release, NAMESPACE=namespace, REPOSITORY=repository, WORKERD_DIGEST=target, REVISION="7",
                       CHART="chart", RELEASE_VALUES="values", GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1",
                       EXPECTED_IDENTITY=identity, LISTENER_ADMISSION="", WAIT="0", ACTION="install",
                       SERVING_REVISION=job["env"]["SERVING_REVISION"], HISTORY=history("deployed"),
                       VALUES=json.dumps({"image": {"digest": digest}}))
            (root / "live").write_text(json.dumps(live))
            (root / "target").write_text(json.dumps(live).replace(digest, target))
            (root / "manifest").write_text("kind: Deployment\n")

            def run(step, **extra):
                return subprocess.run(["bash", "-c", stubs + step["run"]], cwd=ROOT, capture_output=True, text=True, env={**env, **extra})

            for extra in ({"REVISION": "6"}, {"VALUES": env["VALUES"].replace(digest, target)}):
                self.assertNotEqual(run(preflight, **extra).returncode, 0)
            for change in ({"envFrom": [{"secretRef": {"name": "other"}}]}, {"args": ["migrate"]},
                           {"env": worker["env"] + [{"name": "ALLOWLIST", "value": "*"}]}):
                changed = json.loads(json.dumps(live))
                changed["spec"]["template"]["spec"]["containers"][0].update(change)
                (root / "live").write_text(json.dumps(changed))
                self.assertNotEqual(run(preflight).returncode, 0)
            self.assertFalse((root / "job").exists())
            (root / "live").write_text(json.dumps(live))
            result = run(preflight)
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = (root / "output").read_text().strip().removeprefix("rollback=")
            self.assertEqual(json.loads(receipt)["revision"], 7)
            self.assertNotIn("DATABASE_URL", receipt)
            container = json.loads((root / "job").read_text())["spec"]["template"]["spec"]["containers"][0]
            self.assertEqual(container["args"], ["preflight"])
            self.assertEqual(container["image"], repository + "@" + target)
            self.assertEqual(run(recheck, RECEIPT=receipt).returncode, 0)
            original = receipt
            # A failed install and its failed restore leave revision 7 serving. It stays the rollback target.
            before = steps["Record current release"]["run"]
            revision = {"run": before[before.index('if [[ "$ACTION" == install'):before.index("# A first batchshadow")]
                        + '\necho "$revision"'}
            service = {"kind": "Service", "metadata": {"name": "intake"}, "spec": {"ports": [{"port": 443}], "selector": {"app": "a"}}}
            plain = (root / "manifest").read_text()
            deployed = {"kind": "Deployment", "metadata": {"name": release}, "spec": live["spec"]}
            (root / "manifest").write_text(yaml.safe_dump_all([service, deployed]))

            def objects(edit=lambda service, container: None):
                found = json.loads(json.dumps([service, {**live, "kind": "Deployment"}]))
                found[0]["spec"]["clusterIP"] = "10.0.0.1"  # The cluster fills in fields of its own.
                found[0]["spec"]["ports"][0]["protocol"] = "TCP"
                container = found[1]["spec"]["template"]["spec"]["containers"][0]
                container["env"].append({"name": "HAND_SET", "value": "off"})
                edit(found[0], container)
                (root / "objects").write_text(json.dumps({"kind": "List", "items": found}))

            objects()
            serving = run(preflight)
            self.assertEqual(serving.returncode, 0, serving.stderr)
            receipt = (root / "output").read_text().strip().splitlines()[-1].removeprefix("rollback=")
            for statuses, allowed in ((("deployed", "failed"), True), (("deployed", "failed", "failed"), True),
                                      (("deployed", "superseded", "failed"), True), (("superseded", "deployed"), False),
                                      (("deployed", "pending-upgrade"), False), (("deployed", "failed", "pending-rollback"), False),
                                      (("superseded", "failed"), False), (("failed",), False)):
                with self.subTest(statuses=statuses):
                    state = {"HISTORY": history(*statuses)}
                    self.assertEqual(run(preflight, **state).returncode == 0, allowed)
                    self.assertEqual(run(recheck, RECEIPT=receipt, **state).returncode == 0, allowed)
                    self.assertEqual(run(revision, **state).stdout.strip() == "7", allowed)
            # A failed install that did reach the Deployment still refuses: the live image is not revision 7's.
            (root / "live").write_text(json.dumps(live).replace(digest, target))
            self.assertNotEqual(run(preflight, HISTORY=history("deployed", "failed")).returncode, 0)
            (root / "live").write_text(json.dumps(live))
            # So does one that changed anything else the serving revision set, whatever image is live.
            for edit in (lambda service, container: service["spec"]["selector"].update(app="b"),
                         lambda service, container: service["spec"]["ports"].append({"port": 80}),
                         lambda service, container: container.update(resources={}, name="other"),
                         lambda service, container: service["metadata"].update(name="gone")):
                objects(edit)
                result = run(preflight, HISTORY=history("deployed", "failed"))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("A failed install left this changed", result.stderr)
                self.assertEqual(run(preflight).returncode, 0)
            (root / "manifest").write_text(plain)
            receipt = original
            self.assertNotEqual(run(preflight, WAIT="1").returncode, 0)
            # SCA-10741: the audio saver's key may appear on a running worker, but only from its own Secret.
            key = "GO_BATCH_AUDIO_SAVER_KEY"
            for source, ok in (
                ({"valueFrom": {"secretKeyRef": {"name": "go-playback-saver", "key": key}}}, True),
                ({"valueFrom": {"secretKeyRef": {"name": "prod-omi-backend-secrets", "key": key}}}, False),
                ({"value": "plain"}, False),
            ):
                changed = json.loads(json.dumps(live).replace(digest, target))
                changed["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": key, **source})
                (root / "target").write_text(json.dumps(changed))
                result = run(preflight)
                self.assertEqual(result.returncode == 0, ok, result.stderr)
            # SCA-11601: fixed production retained-record buckets and recording controls may appear on a running worker.
            for env_entry, ok in (
                ({"name": "BUCKET_PRIVATE_CLOUD_SYNC", "value": "omi-private-cloud-sync"}, True),
                ({"name": "BUCKET_AUDIO_CANONICAL_REGIONAL", "value": "omi-audio-canonical-uc1"}, True),
                ({"name": "BUCKET_AUDIO_DERIVED", "value": "omi-audio-derived-uc1"}, True),
                ({"name": "BUCKET_AUDIO_DERIVED", "value": "other-bucket"}, False),
                ({"name": "GO_RECORDING_SHADOW", "value": "false"}, True),
                ({"name": "SYNC_PART_CUSTODY", "value": "false"}, True),
                ({"name": "SYNC_PART_TRANSCRIBE", "value": "false"}, True),
                ({"name": "SYNC_PART_UNKNOWN", "value": "false"}, False),
                ({"name": "GO_RECORDING_STATE_READS", "value": "false"}, True),
                ({"name": "GO_OWNER_RETRY", "value": "false"}, True),
                ({"name": "GO_OWNER_RETRY_DAILY_HOURS", "value": "1"}, True),
                ({"name": "GO_OWNER_RETRY_UNKNOWN", "value": "1"}, False),
                ({"name": "GO_ALLOWANCE_COLDLINE_COPY_ENABLED", "value": "false"}, True),
                ({"name": "GO_RECORD_SEAL", "value": "false"}, True),
                ({"name": "GO_RECORD_SEAL", "value": "true"}, False),
            ):
                changed = json.loads(json.dumps(live).replace(digest, target))
                changed["spec"]["template"]["spec"]["containers"][0]["env"].append(env_entry)
                (root / "target").write_text(json.dumps(changed))
                result = run(preflight)
                self.assertEqual(result.returncode == 0, ok, result.stderr)
            # Rollback from live GO_RECORD_SEAL=true to target GO_RECORD_SEAL=false is admitted.
            live_seal = json.loads(json.dumps(live))
            live_seal["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": "GO_RECORD_SEAL", "value": "true"})
            target_unseal = json.loads(json.dumps(live).replace(digest, target))
            target_unseal["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": "GO_RECORD_SEAL", "value": "false"})
            (root / "live").write_text(json.dumps(live_seal))
            (root / "target").write_text(json.dumps(target_unseal))
            self.assertEqual(run(preflight).returncode, 0)
            (root / "live").write_text(json.dumps(live))
            for port in ("ERASE_PORT", "INTAKE_PORT"):
                changed = json.loads(json.dumps(live).replace(digest, target))
                changed["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": port, "value": "9443"})
                (root / "target").write_text(json.dumps(changed))
                if port == "INTAKE_PORT":
                    self.assertNotEqual(run(preflight).returncode, 0)
                    self.assertEqual(run(preflight, LISTENER_ADMISSION="enable-intake:" + "c" * 64).returncode, 0)
                else:
                    self.assertEqual(run(preflight).returncode, 0)
            # A running intake can gain the exact receipt bindings, without changing queue inputs.
            current = json.loads(json.dumps(changed).replace(target, digest))
            (root / "live").write_text(json.dumps(current))
            bindings = [
                {"name": "REDIS_DB_HOST", "valueFrom": {"configMapKeyRef": {"name": "prod-omi-backend-config", "key": "REDIS_DB_HOST"}}},
                {"name": "REDIS_DB_PORT", "value": "13151"},
                {"name": "REDIS_DB_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "prod-omi-backend-secrets", "key": "REDIS_DB_PASSWORD"}}},
                {"name": "OMI_FLAGS_FIRESTORE_PROJECT", "value": "based-hardware"},
                {"name": "OMI_FLAGS_FIRESTORE_DATABASE", "value": "omi-flags"},
            ]
            values = yaml.safe_load((ROOT / "backend/charts/backend-secrets/prod_omi_backend_secrets_values.yaml").read_text())
            keys = {entry["secretKey"]: "" for entry in values["externalSecret"]["secretKeys"]}
            (root / "keys").write_text(json.dumps({"data": keys}))
            inputs = changed["spec"]["template"]["spec"]["containers"][0]["env"]
            inputs.extend(bindings)
            candidate = json.dumps(changed)
            (root / "target").write_text(candidate)
            result = run(preflight)
            self.assertEqual(result.returncode, 0, result.stderr)
            for invalid in (candidate.replace("prod-omi-backend-secrets", "other"), candidate.replace("13151", "6379"),
                            candidate.replace("omi-flags", "other"), candidate.replace("prod-omi-backend-config", "other")):
                (root / "target").write_text(invalid)
                self.assertNotEqual(run(preflight).returncode, 0)
            inputs.append(bindings[0])
            (root / "target").write_text(json.dumps(changed))
            self.assertNotEqual(run(preflight).returncode, 0)
            inputs.pop()
            inputs.pop()
            (root / "target").write_text(json.dumps(changed))
            self.assertNotEqual(run(preflight).returncode, 0)
            (root / "target").write_text(candidate)
            (root / "live").write_text(json.dumps(live))
            self.assertNotEqual(run(preflight).returncode, 0)
            self.assertEqual(run(preflight, LISTENER_ADMISSION="enable-intake:" + "c" * 64).returncode, 0)
            (root / "live").write_text(candidate.replace(target, digest))
            self.assertEqual(run(preflight).returncode, 0)
            del keys["REDIS_DB_PASSWORD"]
            (root / "keys").write_text(json.dumps({"data": keys}))
            self.assertNotEqual(run(preflight).returncode, 0)
            # The stored rollback manifest is re-hashed right before install (WORKERD_PREWRITE manifest_sha256).
            (root / "live").write_text(json.dumps(live))
            self.assertEqual(run(recheck, RECEIPT=receipt).returncode, 0)
            for manifest in ("kind: Deployment\nmetadata: {name: changed}\n", ""):
                (root / "manifest").write_text(manifest)
                result = run(recheck, RECEIPT=receipt)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Rollback manifest for revision 7", result.stderr)
            (root / "manifest").write_text("kind: Deployment\n")
            no_sha = json.loads(receipt)
            no_sha["manifest_sha256"] = ""
            self.assertNotEqual(run(recheck, RECEIPT=json.dumps(no_sha)).returncode, 0)
            (root / "live").write_text(json.dumps(live).replace("uid1", "uid2"))
            self.assertNotEqual(run(recheck, RECEIPT=receipt).returncode, 0)

    def test_workerd_return_keeps_only_settings_changed_outside_helm(self) -> None:
        text = (ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text()
        job = yaml.safe_load(text)["jobs"]["workerd-helm"]
        steps = {step["name"]: step for step in job["steps"]}
        ways = [steps[name]["run"] for name in ("Restore prior revision after a failed install", "Roll back to requested revision")]
        chart, release, namespace = ROOT / "backend-go/deploy/workerd", "prod-omi-workerd", "prod-omi-backend"
        listener = {"enabled": True, "loadBalancerIP": "172.16.160.90", "tlsSecret": "tls", "edgeSecret": "edge",
                    "bucket": "based-hardware-batch-pipeline-staging", "namespace": "batch_pipeline_prod",
                    "computeAudience": "https://fixture.internal", "computeSubject": "123456", "privacySubject": "654321",
                    "summaryQueue": "projects/based-hardware/locations/us-central1/queues/enrichment",
                    "summaryHandler": "https://fixture.run.app/v2/enrichment/run",
                    "summaryInvoker": "fixture@based-hardware.iam.gserviceaccount.com"}
        config = yaml.safe_load((chart / "values-prod.yaml").read_text())
        config["image"] = {"digest": "sha256:" + "a" * 64}
        config["intake"] = {**config["intake"], **listener, "chunkRecovery": "off", "saveSessionAudio": ""}
        manifest = subprocess.run(["helm", "template", release, str(chart), "--namespace", namespace, "-f", "-"],
                                  input=json.dumps(config), capture_output=True, text=True, check=True).stdout

        def stored(manifest, extra=()):
            body = json.dumps({"manifest": manifest, "config": config, "chart": {
                "metadata": yaml.safe_load((chart / "Chart.yaml").read_text()),
                "values": yaml.safe_load((chart / "values.yaml").read_text()),
                "templates": [{"name": f"templates/{path.name}", "data": base64.b64encode(path.read_bytes()).decode()}
                              for path in sorted((chart / "templates").iterdir())] + list(extra)}}).encode()
            return json.dumps({"data": {"release": base64.b64encode(base64.b64encode(gzip.compress(body))).decode()}})

        def deployment(changes, owned):
            live = next(doc for doc in yaml.safe_load_all(manifest) if doc and doc["kind"] == "Deployment")
            worker = live["spec"]["template"]["spec"]["containers"][0]
            env = {entry["name"]: entry for entry in worker["env"]}
            env.update({name: change and {"name": name, **({"value": change} if isinstance(change, str) else change)}
                        for name, change in changes.items()})
            worker["env"] = [entry for entry in env.values() if entry]
            fields = lambda names: {"f:spec": {"f:template": {"f:spec": {"f:containers": {'k:{"name":"worker"}': {
                "f:env": {".": {}, **{f"k:{json.dumps({'name': name})}": {"f:value": {}} for name in names}}}}}}}}
            live["metadata"]["managedFields"] = [
                {"manager": "helm", "operation": "Apply", "fieldsV1": fields(env)},
                {"manager": "kubectl-set", "operation": "Update", "fieldsV1": fields(owned)},
                {"manager": "kube-controller-manager", "operation": "Update", "subresource": "status", "fieldsV1": {"f:status": {}}}]
            return json.dumps(live)

        stubs = {
            "git": """
                case "$*" in
                  "show origin/main:backend/deploy/release_floor.json") echo "$POLICY" ;;
                  "cat-file -t $LABEL") echo commit ;;
                  "merge-base --is-ancestor $LABEL $LABEL") ;;
                  *) exit 1 ;;
                esac""",
            "docker": 'echo "$LABEL"',
            "kubectl": """
                case "$*" in
                  *"get secret/sh.helm.release.v1.prod-omi-workerd.v53 "*) cat "$RUNNER_TEMP/secret" ;;
                  *"get deployment/prod-omi-workerd "*" --show-managed-fields") cat "$RUNNER_TEMP/live" ;;
                  *"apply --server-side --dry-run=server --field-manager=helm -f -") cat >/dev/null; exit "$CONFLICT" ;;
                  *"rollout status "*) ;;
                  *) exit 1 ;;
                esac""",
            "helm": """
                case "$*" in
                  template*) exec "$REAL_HELM" "$@" ;;
                  *"get values "*) cat "$RUNNER_TEMP/values" ;;
                  *"get manifest $RELEASE --revision 53") sed "s/prod-omi-workerd/$RELEASE/g" "$RUNNER_TEMP/manifest" ;;
                  *" history prod-omi-workerd -o json") echo "$HISTORY" ;;
                  *" upgrade "*|*" rollback "*) echo "$*" >> "$RUNNER_TEMP/writes" ;;
                  *) exit 1 ;;
                esac""",
        }
        recovery, secret_ref = "GO_BATCH_CHUNK_RECOVERY", {"valueFrom": {"secretKeyRef": {"name": "other", "key": "k"}}}
        rollback = f"-n {namespace} rollback {release} 53 --wait --timeout 5m\n"
        pending = json.dumps([{"revision": 53, "status": "deployed"}, {"revision": 54, "status": "pending-upgrade"}])
        extra_doc = manifest + "\n---\n{kind: ConfigMap, metadata: {name: other}}\n"
        cases = (
            ("nothing changed", {}, [], {}, "rollback"),
            ("an equal value is no conflict", {recovery: "off"}, [recovery], {}, "rollback"),
            ("a setting the revision does not render", {"GO_BATCH_SAVE_SESSION_AUDIO": "off"}, ["GO_BATCH_SAVE_SESSION_AUDIO"], {}, "rollback"),
            ("a change by the failed install itself", {recovery: "count"}, [], {}, "rollback"),
            ("a setting deleted by hand", {recovery: None}, [], {"notes": f"has no {recovery}; revision 53 sets it again"}, "rollback"),
            ("an unfinished operation and nothing kept", {}, [], {"HISTORY": pending}, "rollback"),
            ("batchshadow", {recovery: "4321"}, [recovery], {"RELEASE": "prod-omi-batchshadow"}, "shadow"),
            ("one kept setting", {recovery: "4321"}, [recovery], {}, {"chunkRecovery": "4321"}),
            ("two kept settings", {recovery: "count", "GO_BATCH_VENDOR_CONCURRENCY": "9+9"}, [recovery, "GO_BATCH_VENDOR_CONCURRENCY"], {},
             {"chunkRecovery": "count", "vendorConcurrency": "9+9"}),
            ("a claim input", {recovery: "count", "WORKERS": "4321"}, [recovery, "WORKERS"], {}, None),
            ("a secret reference", {recovery: secret_ref}, [recovery], {}, None),
            ("a value the chart refuses", {recovery: "4321x"}, [recovery], {}, None),
            ("the revision is not what its chart renders", {recovery: "count"}, [recovery], {"manifest": extra_doc}, None),
            ("another conflict", {recovery: "count"}, [recovery], {"CONFLICT": "1"}, None),
            ("an unfinished operation", {recovery: "count"}, [recovery], {
                "HISTORY": pending, "notes": f"delete secret sh.helm.release.v1.{release}.v54"}, None),
            ("a template outside the chart", {recovery: "count"}, [recovery], {
                "templates": [{"name": "../../escaped", "data": ""}], "notes": "a template outside its directory"}, None),
        )
        for way, (name, changes, owned, extra, want) in itertools.product(ways, cases):
            with self.subTest(name, way=ways.index(way)), tempfile.TemporaryDirectory() as tmp:
                root, extra = Path(tmp), dict(extra)
                templates, notes = extra.pop("templates", ()), extra.pop("notes", "")
                for tool, body in stubs.items():
                    (root / "bin").mkdir(exist_ok=True)
                    (root / "bin" / tool).write_text("#!/usr/bin/env bash\n" + body)
                    (root / "bin" / tool).chmod(0o755)
                (root / "ledger-control").symlink_to(ROOT)
                (root / "backend-go").symlink_to(ROOT / "backend-go")
                (root / "secret").write_text(stored(extra.pop("manifest", manifest), templates))
                (root / "manifest").write_text(manifest)
                (root / "live").write_text(deployment(changes, owned))
                (root / "values").write_text(json.dumps({"intake": listener}))
                result = subprocess.run(["bash", "-c", way], cwd=root, capture_output=True, text=True, env={
                    **os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}", "REAL_HELM": shutil.which("helm"), "RUNNER_TEMP": tmp,
                    "LABEL": SHA, "POLICY": json.dumps({"workerd": {"floor": SHA, "reason": "test", "since": "2026-12-27"}}),
                    "NAMESPACE": namespace, "RELEASE": release, "REVISION": "53", "RELEASE_VALUES": str(root / "values"),
                    "GITHUB_STEP_SUMMARY": str(root / "summary"), "CONFLICT": "0",
                    "HISTORY": '[{"revision": 53, "status": "superseded"}, {"revision": 54, "status": "failed"}]', **extra})
                writes = (root / "writes").read_text() if (root / "writes").exists() else ""
                self.assertNotIn("4321", result.stdout + result.stderr)
                self.assertIn(notes, result.stdout + result.stderr)
                self.assertFalse((root / "escaped").exists())
                if want is None:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Restore refused, nothing changed", result.stderr)
                    self.assertEqual(writes, "")
                    continue
                self.assertEqual(result.returncode, 0, result.stderr)
                if isinstance(want, str):
                    self.assertEqual(writes, rollback if want == "rollback" else rollback.replace(release, "prod-omi-batchshadow"))
                    continue
                self.assertRegex(writes, rf"\A-n {namespace} upgrade {release} \S+/restore/chart -f \S+/values.json "
                                         r"-f \S+/kept.json --no-hooks --wait --timeout 5m\n\Z")
                self.assertEqual(json.loads((root / "restore/kept.json").read_text()), {"intake": want})
                self.assertEqual(json.loads((root / "restore/values.json").read_text()), config)
                self.assertIn(f"live value of {recovery}, set by kubectl-set", (root / "summary").read_text())

        # A worker revision is deployed, and so a later restore target, only once it is ready.
        for name, waits in ((release, True), ("prod-omi-batchshadow", False)):
            result = subprocess.run(["bash", "-c", 'helm() { echo "$*"; }\n' + steps["Install chart"]["run"]], capture_output=True, text=True,
                                    check=True, env={**os.environ, "CHART": "chart", "RELEASE": name, "NAMESPACE": namespace,
                                                     "RELEASE_VALUES": "", "WORKERD_DIGEST": "sha256:0"})
            self.assertEqual("--wait --timeout 5m" in result.stdout, waits)

        fixture = self.fixture_root()
        path = fixture / CHECKER.MANUAL_WORKFLOW_PATH
        path.write_text(path.read_text().replace('rollback "$RELEASE" "$REVISION" --wait', 'rollback "$RELEASE" "$REVISION" --force-conflicts --wait'))
        self.assertIn("workerd helm must not force over another field manager", CHECKER.validate(fixture))

    def test_workerd_helm_checks_identity_before_mutation(self) -> None:
        root = self.fixture_root()
        path = root / CHECKER.MANUAL_WORKFLOW_PATH
        text = path.read_text(encoding="utf-8")
        start = text.index("      - name: Install chart\n")
        end = self._step_end(text, start)
        step = text[start:end]
        text = text[:start] + text[end:]
        before = text.index("      - name: Run migration Job\n")
        path.write_text(text[:before] + step + text[before:], encoding="utf-8")
        self.assertIn(
            "workerd helm must verify identity before migration or preflight and recheck before install",
            CHECKER.validate(root),
        )

    def test_current_workflows_are_valid(self) -> None:
        self.assertEqual(CHECKER.validate(), [])

    def test_missing_firestore_readiness_action_fails_closed(self) -> None:
        root = self.fixture_root()
        (root / CHECKER.FIRESTORE_READINESS_ACTION).unlink()
        self.assertIn(
            "backend source-admission contract is missing: .github/actions/firestore-readiness/action.yml",
            CHECKER.validate(root),
        )

    def test_action_only_edit_still_selects_source_admission_check(self) -> None:
        manifest = yaml.safe_load((ROOT / ".github/checks-manifest.yaml").read_text(encoding="utf-8"))
        check = next(item for item in manifest["checks"] if item["id"] == "backend-deploy-source-admission")
        self.assertIn(".github/actions/firestore-readiness/**", check["triggers"])

    def test_auto_workflow_rejects_wrong_trigger_or_proof_workflow(self) -> None:
        root = self.fixture_root()
        self.mutate(root, CHECKER.AUTO_WORKFLOW_PATH, "  workflow_run:\n", "  push:\n")
        self.assertIn("auto backend deploy must trigger only from workflow_run", CHECKER.validate(root))

        root = self.fixture_root()
        self.mutate(root, CHECKER.AUTO_WORKFLOW_PATH, 'workflows: ["Release Eligibility"]', 'workflows: ["Build"]')
        self.assertIn(
            "auto backend deploy must consume completed Release Eligibility runs on main", CHECKER.validate(root)
        )

    def test_auto_workflow_rejects_wrong_event_conclusion_branch_or_repository(self) -> None:
        cases = (
            ("event", "workflow_run.event == 'push'", "workflow_run.event == 'pull_request'", "push-originated"),
            (
                "conclusion",
                "workflow_run.conclusion == 'success'",
                "workflow_run.conclusion == 'failure'",
                "successful Release Eligibility",
            ),
            ("rerun", "workflow_run.run_attempt == 1", "workflow_run.run_attempt == 2", "first run attempt"),
            (
                "branch",
                "workflow_run.head_branch == 'main'",
                "workflow_run.head_branch == 'release'",
                "main Release Eligibility",
            ),
            (
                "repository",
                "workflow_run.head_repository.full_name == github.repository",
                "workflow_run.repository.full_name == github.repository",
                "proof source repository",
            ),
        )
        for name, old, new, expected in cases:
            with self.subTest(name=name):
                root = self.fixture_root()
                self.mutate(root, CHECKER.AUTO_WORKFLOW_PATH, old, new)
                self.assertTrue(
                    any(
                        expected in error or "exactly the fail-closed Release Eligibility predicate" in error
                        for error in CHECKER.validate(root)
                    )
                )

    def test_auto_workflow_rejects_scope_bypasses_or_cloud_access(self) -> None:
        cases = (
            (
                "readiness scope dependency",
                "    needs: scope\n",
                "",
                "auto source-admission job must depend on the scope decision",
            ),
            (
                "scope output predicate",
                "(needs.scope.outputs.applies == 'true' || needs.scope.outputs.workerd == 'true') &&",
                "(needs.scope.outputs.applies == 'false' || needs.scope.outputs.workerd == 'true') &&",
                "auto source-admission job must use exactly the fail-closed Release Eligibility predicate",
            ),
            (
                "triggering SHA checkout",
                "ref: ${{ github.event.workflow_run.head_sha }}\n          # The parent diff is the only local scope proof required here. Current\n          # main/supersession proof below is bounded to read-only GitHub API calls.\n          fetch-depth: 2",
                "ref: main\n          # The parent diff is the only local scope proof required here. Current\n          # main/supersession proof below is bounded to read-only GitHub API calls.\n          fetch-depth: 2",
                "auto backend scope decision must inspect the triggering SHA",
            ),
            (
                "full-history checkout",
                "fetch-depth: 2",
                "fetch-depth: 0",
                "auto backend scope decision must shallow-fetch only the triggering parent diff",
            ),
            (
                "parent diff",
                'git diff --name-only "$parent_sha" "$RELEASE_SHA"',
                'git diff --name-only "$parent_sha" HEAD',
                "auto backend scope decision must diff the triggering SHA against its parent",
            ),
            (
                "cloud authentication",
                "    runs-on: ubuntu-latest\n    outputs:",
                "    runs-on: ubuntu-latest\n    steps:\n      - uses: google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77 # v3\n    outputs:",
                "auto backend scope decision must not authenticate to cloud services",
            ),
        )
        for name, old, new, expected in cases:
            with self.subTest(name=name):
                root = self.fixture_root()
                self.mutate(root, CHECKER.AUTO_WORKFLOW_PATH, old, new)
                self.assertIn(expected, CHECKER.validate(root))

    def test_auto_workflow_rejects_reintroduced_scope_supersession(self) -> None:
        """Scope must never strand a behind triggering SHA.

        Deciding supersession here loses backend changes: the behind commit
        no-ops for being behind, and the newer commit no-ops because its own
        diff is unrelated, so nothing deploys. Admission resolves the newest
        proven commit instead, which subsumes supersession without that hole.
        """
        anchor = 'git diff --name-only "$parent_sha" "$RELEASE_SHA"'
        cases = (
            (
                "compare-based supersession",
                'compare_url="$api_base/repos/$GITHUB_REPOSITORY/compare/$RELEASE_SHA...$main_sha"\n          '
                + anchor,
                "auto backend scope decision must not decide supersession",
            ),
            (
                "behind status no-op",
                'if [[ "$comparison" == "behind" ]]; then :; fi\n          ' + anchor,
                "auto backend scope decision must not strand a behind triggering SHA",
            ),
            (
                "superseded summary",
                'echo "Backend development deploy superseded no-op"\n          ' + anchor,
                "auto backend scope decision must not publish a superseded no-op",
            ),
            (
                "local ancestry proof",
                'git merge-base --is-ancestor "$RELEASE_SHA" "$main_sha"\n          ' + anchor,
                "auto backend scope decision must not compute local ancestry",
            ),
            (
                "local main history fetch",
                "git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main\n          " + anchor,
                "auto backend scope decision must not fetch local main history",
            ),
        )
        for name, replacement, expected in cases:
            with self.subTest(name=name):
                root = self.fixture_root()
                self.mutate(root, CHECKER.AUTO_WORKFLOW_PATH, anchor, replacement)
                self.assertIn(expected, CHECKER.validate(root))

    def test_auto_workflow_rejects_stale_or_unverified_source_admission(self) -> None:
        cases = (
            (
                "unbound run attempt",
                "RELEASE_RUN_ATTEMPT: ${{ github.event.workflow_run.run_attempt }}",
                "RELEASE_RUN_ATTEMPT: 2",
                "automatic source admission must bind the proof run attempt",
            ),
            (
                "untrusted initial checkout",
                "      - name: Checkout current main for automatic source admission\n        uses: actions/checkout@v7\n        with:\n          ref: main",
                "      - name: Checkout current main for automatic source admission\n        uses: actions/checkout@v7\n        with:\n          ref: ${{ github.event.workflow_run.head_sha }}",
                "automatic source admission must check out current main",
            ),
            (
                "stale main fetch",
                "RELEASE_RUN_ATTEMPT: ${{ github.event.workflow_run.run_attempt }}\n        run: |\n          set -euo pipefail\n          git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main",
                "RELEASE_RUN_ATTEMPT: ${{ github.event.workflow_run.run_attempt }}\n        run: |\n          set -euo pipefail\n          git fetch --no-tags origin +refs/heads/release:refs/remotes/origin/main",
                "automatic source admission must refresh current main",
            ),
            (
                "stale main comparison",
                "--main-sha \"$main_sha\"",
                "--main-sha \"$RELEASE_SHA\"",
                "automatic source admission must verify current main",
            ),
            (
                "target resolved from an unproven listing",
                "actions/workflows/release-eligibility.yml/runs?event=push&branch=main&status=success",
                "actions/workflows/release-eligibility.yml/runs?event=push&branch=main&status=completed",
                "automatic source admission must resolve the newest successful main Release Eligibility proof",
            ),
            (
                "candidate not required to be merged",
                'git merge-base --is-ancestor "$candidate_sha" "$main_sha"',
                'git merge-base --is-ancestor "$candidate_sha" "$candidate_sha"',
                "automatic source admission must only admit a candidate reachable from current main",
            ),
            (
                "target allowed to be older than its trigger",
                '--trigger-is-ancestor-of-sha "$trigger_is_ancestor_of_sha"',
                '--trigger-is-ancestor-of-sha true',
                "automatic source admission must refuse a target older than its trigger",
            ),
            (
                "unreadable proof listing tolerated",
                "curl --silent --show-error --fail",
                "curl --silent --show-error",
                "automatic source admission must refuse to deploy on an unreadable proof listing",
            ),
            (
                "guard tolerance",
                "        id: admitted_source\n        env:",
                "        id: admitted_source\n        continue-on-error: true\n        env:",
                "automatic release-proof freshness validation must not be conditionally skipped or tolerated",
            ),
            (
                "guard fail open",
                "--run-attempt \"$RELEASE_RUN_ATTEMPT\"",
                "--run-attempt \"$RELEASE_RUN_ATTEMPT\" || true",
                "automatic release-proof freshness validation must not contain a shell fail-open path",
            ),
            (
                "old SHA checked out for deployment",
                "ref: ${{ inputs.admitted_sha }}",
                "ref: ${{ github.event.workflow_run.head_sha }}",
                "auto backend deploy must check out the verified SHA before deployment",
            ),
        )
        for name, old, new, expected in cases:
            with self.subTest(name=name):
                root = self.fixture_root()
                self.mutate(root, CHECKER.AUTO_WORKFLOW_PATH, old, new)
                self.assertIn(expected, CHECKER.validate(root))

    def test_auto_workflow_rejects_fail_open_conditions_or_dependency_bypasses(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.AUTO_WORKFLOW_PATH,
            "github.event.workflow_run.head_repository.full_name == github.repository",
            "github.event.workflow_run.head_repository.full_name == github.repository || true",
        )
        self.assertIn(
            "auto source-admission job must use exactly the fail-closed Release Eligibility predicate",
            CHECKER.validate(root),
        )

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.AUTO_WORKFLOW_PATH,
            "  deploy:\n    needs: [scope, firestore_readiness]\n    if: needs.scope.outputs.applies == 'true'\n",
            "  deploy:\n    needs: [scope, firestore_readiness]\n    if: always()\n",
        )
        self.assertIn("auto backend deploy must run only for backend changes", CHECKER.validate(root))

    def test_workerd_scope_keeps_workflow_validation_out_of_backend_deploy(self) -> None:
        workflow = yaml.safe_load((ROOT / CHECKER.AUTO_WORKFLOW_PATH).read_text())
        scope_script = workflow["jobs"]["scope"]["steps"][1]["run"]
        git_fixture = """git() {
  case "$1" in
    cat-file) return 0 ;;
    rev-parse) printf 'parent\n' ;;
    diff) printf '%s\n' "$CHANGED_FILES" ;;
    *) return 1 ;;
  esac
}
"""
        workerd_changes = (
            "backend-go/cmd/workerd/main.go\n"
            ".github/workflows/gcp_backend_auto_dev.yml\n"
            "backend/scripts/runtime_env_validation/workflows.py\n"
            "backend/tests/unit/test_workflow_contracts.py"
        )
        for changed_files, expected in (
            (workerd_changes, "workerd=true\napplies=false\n"),
            (workerd_changes + "\nbackend/main.py", "workerd=true\napplies=true\n"),
            ("backend/tests/unit/test_workflow_contracts.py", "workerd=false\napplies=true\n"),
        ):
            with self.subTest(changed_files=changed_files), tempfile.TemporaryDirectory() as temp:
                output = Path(temp) / "output"
                subprocess.run(
                    ["bash", "-c", git_fixture + scope_script],
                    check=True,
                    capture_output=True,
                    env={
                        **os.environ,
                        "RELEASE_SHA": SHA,
                        "CHANGED_FILES": changed_files,
                        "GITHUB_OUTPUT": str(output),
                        "GITHUB_STEP_SUMMARY": str(Path(temp) / "summary"),
                    },
                )
                self.assertEqual(output.read_text(), expected)

    def test_workerd_publish_is_admitted_dev_only_and_never_deploys(self) -> None:
        cases = (
            (
                "mutable source checkout",
                "name: Checkout admitted workerd source\n        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7\n"
                "        with:\n          ref: ${{ needs.admit_source.outputs.admitted_sha }}",
                "name: Checkout admitted workerd source\n        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7\n"
                "        with:\n          ref: main",
                "workerd publishing must check out the admitted source SHA",
            ),
            (
                "wrong scope",
                "if: needs.scope.outputs.workerd == 'true'",
                "if: always()",
                "workerd publishing must run only for workerd changes",
            ),
            (
                "deployment added",
                "docker push \"$image\"",
                "docker push \"$image\"\n          gcloud run deploy workerd",
                "workerd image publishing must not deploy development services (gcloud run)",
            ),
        )
        for name, old, new, expected in cases:
            with self.subTest(name=name):
                root = self.fixture_root()
                self.mutate(root, CHECKER.AUTO_WORKFLOW_PATH, old, new)
                self.assertIn(expected, CHECKER.validate(root))

    def test_manual_indexes_exempt_only_the_route_stop(self) -> None:
        for guard in ("", "        if: inputs.mode != 'pushd-serve'", "        continue-on-error: true"):
            with self.subTest(guard=guard):
                root = self.fixture_root()
                self.mutate(root, CHECKER.MANUAL_WORKFLOW_PATH, "        if: inputs.mode != 'pushd-python'", guard)
                self.assertIn("manual Firestore readiness may exclude only pushd-python", CHECKER.validate(root))

    def test_auto_workflow_rejects_steps_outside_the_source_admission_sequence(self) -> None:
        cases = (
            (
                "Firestore readiness gate before admitted source checkout",
                "Verify serving Firestore indexes",
                "Checkout admitted Firestore source",
                "admitted-source checkout must run before the Firestore readiness gate",
            ),
        )
        for name, moved_step, before_step, expected in cases:
            with self.subTest(name=name):
                root = self.fixture_root()
                self.move_step_before(
                    root,
                    CHECKER.AUTO_WORKFLOW_PATH,
                    moved_step,
                    before_step,
                )
                self.assertIn(expected, CHECKER.validate(root))

    def test_auto_workflow_rejects_duplicate_admission_steps(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.AUTO_WORKFLOW_PATH,
            "      - name: Resolve and verify the newest proven main source\n        id: admitted_source\n",
            "      - name: Resolve and verify the newest proven main source\n        run: true\n\n      - name: Resolve and verify the newest proven main source\n        id: admitted_source\n",
        )
        self.assertIn(
            "backend source admission must contain exactly one automatic release-proof freshness validation step",
            CHECKER.validate(root),
        )

    def test_readiness_gate_and_control_checkout_reject_fail_open_conditions(self) -> None:
        for relative in (CHECKER.AUTO_WORKFLOW_PATH, CHECKER.MANUAL_WORKFLOW_PATH):
            for step_name in (
                "Checkout immutable Firestore gate controls",
                "Verify serving Firestore indexes",
            ):
                for condition_line in ("        if: 'false'", "        continue-on-error: true"):
                    root = self.fixture_root()
                    self.mutate(
                        root,
                        relative,
                        f"      - name: {step_name}\n",
                        f"      - name: {step_name}\n{condition_line}\n",
                    )
                    self.assertTrue(
                        CHECKER.validate(root),
                        f"{relative} accepted {condition_line.strip()} on {step_name}",
                    )

    def test_manual_workflow_rejects_fail_open_ref_or_mode_conditions(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "    if: >-\n      github.ref == 'refs/heads/main' &&\n      github.event.inputs.mode == 'repair-traffic-only'\n",
            "    if: >-\n      github.ref == 'refs/heads/main' &&\n      github.event.inputs.mode == 'repair-traffic-only' || true\n",
        )
        self.assertIn("traffic-only repair must use exactly the main-ref recovery condition", CHECKER.validate(root))

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "    if: >-\n      github.ref == 'refs/heads/main' &&\n      (github.event.inputs.mode == 'deploy' || github.event.inputs.mode == 'build-only' || github.event.inputs.mode == 'listend-image-only' || github.event.inputs.mode == 'workerd-image-only' || github.event.inputs.mode == 'workerd-install' || github.event.inputs.mode == 'workerd-rollback' || github.event.inputs.mode == 'workerd-install-batchshadow' || github.event.inputs.mode == 'workerd-rollback-batchshadow' || github.event.inputs.mode == 'apid-image-only' || github.event.inputs.mode == 'apid-install' || github.event.inputs.mode == 'apid-rollback' || github.event.inputs.mode == 'pushd-install' || github.event.inputs.mode == 'pushd-rollback' || github.event.inputs.mode == 'pushd-mirror' || github.event.inputs.mode == 'pushd-mirror-stop' || github.event.inputs.mode == 'pushd-serve' || github.event.inputs.mode == 'pushd-python')\n",
            "    if: >-\n      github.ref == 'refs/heads/main' &&\n      (github.event.inputs.mode == 'deploy' || github.event.inputs.mode == 'build-only' || github.event.inputs.mode == 'listend-image-only' || github.event.inputs.mode == 'workerd-image-only' || github.event.inputs.mode == 'workerd-install' || github.event.inputs.mode == 'workerd-rollback' || github.event.inputs.mode == 'workerd-install-batchshadow' || github.event.inputs.mode == 'workerd-rollback-batchshadow' || github.event.inputs.mode == 'apid-image-only' || github.event.inputs.mode == 'apid-install' || github.event.inputs.mode == 'apid-rollback' || github.event.inputs.mode == 'pushd-install' || github.event.inputs.mode == 'pushd-rollback' || github.event.inputs.mode == 'pushd-mirror' || github.event.inputs.mode == 'pushd-mirror-stop' || github.event.inputs.mode == 'pushd-serve' || github.event.inputs.mode == 'pushd-python') || true\n",
        )
        self.assertIn("manual source admission must use exactly the main-ref deploy condition", CHECKER.validate(root))

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "  deploy:\n    needs: [validate-production-boundary, firestore_readiness, record_break_glass]\n    if: >-\n      always() &&\n      github.ref == 'refs/heads/main' &&\n      github.event.inputs.mode == 'deploy' &&\n      needs.validate-production-boundary.result == 'success' &&\n      needs.firestore_readiness.result == 'success' &&\n      (needs.record_break_glass.result == 'success' || needs.record_break_glass.result == 'skipped')\n",
            "  deploy:\n    needs: [validate-production-boundary, firestore_readiness, record_break_glass]\n    if: >-\n      always() &&\n      github.ref == 'refs/heads/main' &&\n      github.event.inputs.mode == 'deploy' &&\n      needs.validate-production-boundary.result == 'success' &&\n      needs.firestore_readiness.result == 'success' &&\n      true\n",
        )
        self.assertIn(
            "manual deployment must gate break-glass deploys on a successful audit record", CHECKER.validate(root)
        )

    def test_manual_workflow_rejects_boundary_dependency_bypasses(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "    name: Build and publish apid production image\n    needs: [validate-production-boundary, firestore_readiness]\n",
            "    name: Build and publish apid production image\n    needs:\n      - firestore_readiness\n",
        )
        self.assertIn(
            "publish-apid must wait for production-boundary validation as well as source admission",
            CHECKER.validate(root),
        )

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "  deploy:\n    needs: [validate-production-boundary, firestore_readiness, record_break_glass]",
            "  deploy:\n    needs: firestore_readiness",
        )
        self.assertIn(
            "manual deployment must depend on production-boundary validation, source admission, and break-glass audit",
            CHECKER.validate(root),
        )

    def test_build_only_requires_the_shared_admission_and_audit(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "  build-image:\n    needs: [validate-production-boundary, firestore_readiness, record_break_glass]",
            "  build-image:\n    needs: [validate-production-boundary, firestore_readiness]",
        )
        self.assertIn(
            "build-only must depend on production-boundary validation, source admission, and break-glass audit",
            CHECKER.validate(root),
        )

        for old, new in (
            (
                "      github.event.inputs.mode == 'build-only' &&\n      needs.validate-production-boundary.result == 'success' &&\n      needs.firestore_readiness.result == 'success' &&\n      (needs.record_break_glass.result == 'success' || needs.record_break_glass.result == 'skipped')\n",
                "      github.event.inputs.mode == 'build-only' &&\n      needs.validate-production-boundary.result == 'success' &&\n      (needs.record_break_glass.result == 'success' || needs.record_break_glass.result == 'skipped')\n",
            ),
            (
                "      github.event.inputs.mode == 'build-only' &&\n      needs.validate-production-boundary.result == 'success' &&",
                "      github.event.inputs.mode == 'build-only' || true &&\n      needs.validate-production-boundary.result == 'success' &&",
            ),
        ):
            root = self.fixture_root()
            self.mutate(root, CHECKER.MANUAL_WORKFLOW_PATH, old, new)
            self.assertIn(
                "build-only must use exactly the admitted, audited main-ref build condition", CHECKER.validate(root)
            )

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "          ref: ${{ needs.firestore_readiness.outputs.admitted_sha }}\n",
            "          ref: ${{ github.event.inputs.release_sha }}\n",
        )
        errors = CHECKER.validate(root)
        self.assertIn("build-only must check out exactly the admitted SHA", errors)
        self.assertIn("build-only must build the admitted SHA, never the raw release_sha input", errors)

    def test_build_only_keeps_admitted_smoked_and_uncancelled_publication(self) -> None:
        cases = (
            (
                "    if: >-\n      always() && !cancelled() &&\n      github.ref == 'refs/heads/main' &&\n      github.event.inputs.mode == 'build-only' &&",
                "    if: >-\n      always() &&\n      github.ref == 'refs/heads/main' &&\n      github.event.inputs.mode == 'build-only' &&",
                "build-only must use exactly the admitted, audited main-ref build condition",
            ),
            (
                'if [[ -z "$ADMITTED_SHA" || "$head_sha" != "$ADMITTED_SHA" ]]; then',
                'if [[ -z "$ADMITTED_SHA" ]]; then',
                "build-only must verify the checked-out HEAD is the admitted SHA",
            ),
            (
                "      - name: Google Auth (WIF)\n        uses: google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77 # v3\n        with:\n          workload_identity_provider: ${{ github.event.inputs.environment == 'prod' && 'projects/208440318997",
                "      - name: Replace admitted tree\n        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7\n\n"
                "      - name: Google Auth (WIF)\n        uses: google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77 # v3\n        with:\n          workload_identity_provider: ${{ github.event.inputs.environment == 'prod' && 'projects/208440318997",
                "build-only must check out exactly one root source tree",
            ),
            (
                "          path: .deploy-control\n",
                "          path: ./\n",
                "build-only must check out exactly one root source tree",
            ),
            (
                "          python3 .deploy-control/backend/scripts/runtime_image_contracts.py smoke --dockerfile backend/Dockerfile --image \"$IMAGE\"\n",
                "          docker push \"$IMAGE\"\n          python3 .deploy-control/backend/scripts/runtime_image_contracts.py smoke --dockerfile backend/Dockerfile --image \"$IMAGE\"\n",
                "build-only must smoke the built image before pushing its exact tag",
            ),
        )
        for old, new, message in cases:
            root = self.fixture_root()
            self.mutate(root, CHECKER.MANUAL_WORKFLOW_PATH, old, new)
            self.assertIn(message, CHECKER.validate(root))

    def test_build_only_never_reaches_a_serving_surface(self) -> None:
        for injected in (
            "uses: ./.github/actions/deploy-backend-stack",
            "gcloud run services update-traffic backend --to-latest",
            "uses: google-github-actions/get-gke-credentials@3da1e46a907576cefaa90c484278bb5b259dd395",
            "helm upgrade --install backend-listen",
            "docker push gcr.io/p/backend:latest",
            "echo cache-to: type=registry",
            "python3 .github/scripts/ensure_backend_route_5xx_alert.py",
        ):
            root = self.fixture_root()
            self.mutate(
                root,
                CHECKER.MANUAL_WORKFLOW_PATH,
                "      - name: Push verified runtime image\n        if: steps.image-tag.outputs.exists == 'false'\n",
                f"      - name: Injected\n        run: {injected}\n\n"
                "      - name: Push verified runtime image\n        if: steps.image-tag.outputs.exists == 'false'\n",
            )
            errors = CHECKER.validate(root)
            self.assertTrue(
                any(error.startswith("build-only must not touch a serving surface") for error in errors),
                (injected, errors),
            )

    def test_auto_workflow_rejects_github_sha_or_incomplete_source_binding(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.DEPLOY_BACKEND_STACK_ACTION,
            "ref: ${{ inputs.admitted_sha }}",
            "ref: ${{ github.sha }}",
        )
        errors = CHECKER.validate(root)
        self.assertIn("auto backend deploy must not use github.sha after workflow_run admission", errors)
        self.assertIn("auto backend deploy must check out the verified SHA before deployment", errors)

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.DEPLOY_BACKEND_STACK_ACTION,
            '--commit-sha "${{ inputs.admitted_sha }}"',
            '--commit-sha "${{ github.sha }}"',
        )
        errors = CHECKER.validate(root)
        self.assertIn("auto backend deploy must not use github.sha after workflow_run admission", errors)
        self.assertIn("auto backend deploy must bind every release vector to the verified SHA", errors)

    def test_manual_workflow_rejects_arbitrary_branch_or_missing_proof_query(self) -> None:
        root = self.fixture_root()
        self.mutate(root, CHECKER.MANUAL_WORKFLOW_PATH, "      release_sha:\n", "      branch:\n")
        self.assertIn(
            "manual backend deploy must keep release_sha optional for traffic-only repair", CHECKER.validate(root)
        )

        root = self.fixture_root()
        self.mutate(root, CHECKER.MANUAL_WORKFLOW_PATH, "        required: false", "        required: true")
        self.assertIn(
            "manual backend deploy must keep release_sha optional for traffic-only repair", CHECKER.validate(root)
        )

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "github.event.inputs.release_sha",
            "github.event.inputs.branch",
        )
        self.assertIn("manual backend deploy must not accept an arbitrary branch or ref", CHECKER.validate(root))

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "head_sha=${DEPLOY_SHA}",
            "head_sha=${GITHUB_SHA}",
        )
        self.assertIn(
            "manual source admission must query the canonical main Release Eligibility workflow for the exact SHA",
            CHECKER.validate(root),
        )

    def test_manual_workflow_rejects_unadmitted_checkout_or_release_vector(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "admitted_sha: ${{ needs.firestore_readiness.outputs.admitted_sha }}",
            "admitted_sha: ${{ github.event.inputs.release_sha }}",
        )
        self.assertIn(
            "manual deployment must pass the admitted SHA to the deploy composite action", CHECKER.validate(root)
        )

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.DEPLOY_BACKEND_STACK_ACTION,
            '--commit-sha "${{ inputs.admitted_sha }}"',
            '--commit-sha "${{ github.event.inputs.release_sha }}"',
        )
        self.assertIn("manual deployment must bind every release vector to the admitted SHA", CHECKER.validate(root))

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.DEPLOY_BACKEND_STACK_ACTION,
            "ref: ${{ github.sha }}",
            "ref: ${{ github.event.inputs.release_sha }}",
        )
        self.assertIn(
            "manual backend deploy must stage workflow-owned control scripts from github.sha",
            CHECKER.validate(root),
        )

    def test_commented_composite_reference_does_not_expand_contract(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "        uses: ./.github/actions/deploy-backend-stack",
            "        # uses: ./.github/actions/deploy-backend-stack",
        )
        self.mutate(
            root,
            CHECKER.DEPLOY_BACKEND_STACK_ACTION,
            '--commit-sha "${{ inputs.admitted_sha }}"',
            '--commit-sha "${{ github.sha }}"',
        )
        errors = CHECKER.validate(root)
        self.assertIn("manual deployment must bind every release vector to the admitted SHA", errors)

    def test_traffic_only_repair_remains_separate_from_source_admission(self) -> None:
        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "github.event.inputs.mode == 'repair-traffic-only'",
            "github.event.inputs.mode == 'deploy'",
        )
        self.assertIn("traffic-only repair must use exactly the main-ref recovery condition", CHECKER.validate(root))

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "github.ref == 'refs/heads/main' &&\n      github.event.inputs.mode == 'repair-traffic-only'",
            "github.ref == 'refs/heads/release' &&\n      github.event.inputs.mode == 'repair-traffic-only'",
        )
        self.assertIn("traffic-only repair must use exactly the main-ref recovery condition", CHECKER.validate(root))

        root = self.fixture_root()
        self.mutate(
            root,
            CHECKER.MANUAL_WORKFLOW_PATH,
            "          ref: main",
            "          ref: ${{ github.event.inputs.release_sha }}",
        )
        self.assertIn("traffic-only repair must not require a release-source admission", CHECKER.validate(root))


class BreakGlassContractTests(unittest.TestCase):
    """Static contract for the eligibility-proof break-glass hatch.

    These read the workflow source rather than executing it -- GitHub Actions
    cannot be driven from a unit test -- so they are tripwires, not behavioral
    coverage. They pin the properties the hatch must never lose.
    """

    def workflow(self) -> str:
        return (ROOT / CHECKER.MANUAL_WORKFLOW_PATH).read_text(encoding="utf-8")

    def test_break_glass_requires_an_explicit_confirm_string_and_reason(self) -> None:
        text = self.workflow()
        self.assertIn('!= "deploy-without-proof"', text)
        self.assertIn("requires a non-empty break_glass_reason", text)

    def test_merged_main_ancestry_is_enforced_outside_the_break_glass_branch(self) -> None:
        # The hatch may skip the eligibility proof, never the ancestry check:
        # unreviewed code must not reach production by any path.
        text = self.workflow()
        ancestor = text.index("git merge-base --is-ancestor")
        skip_branch = text.index('if [[ "${SKIP_PROOF:-false}" == "true" ]]')
        self.assertLess(
            ancestor,
            skip_branch,
            "ancestry check must run before (and outside) the break-glass branch",
        )

    def test_break_glass_use_is_recorded_as_an_issue(self) -> None:
        text = self.workflow()
        self.assertIn("release-gate-failure", text)
        self.assertIn("Record that the eligibility proof was bypassed", text)


if __name__ == "__main__":
    unittest.main()
