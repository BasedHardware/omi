#!/usr/bin/env python3
"""Hermetic fixtures for mobile release admission.

prepare_mobile_patch.py copies this file into phone patch candidates, whose
mobile-app-checks.yml comes from an older store build. Tests of that workflow
belong in test_mobile_ci_infra_guards.py, which is not copied.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
import os
import subprocess
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / ".github/scripts/verify_mobile_release_admission.py"
SPEC = importlib.util.spec_from_file_location("verify_mobile_release_admission", MODULE_PATH)
assert SPEC and SPEC.loader
GUARD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = GUARD
SPEC.loader.exec_module(GUARD)

SHA = "a" * 40
CURRENT_MAIN = "b" * 40
BASE = "e" * 40
REPOSITORY = "BasedHardware/omi"


def proof(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "schema_version": 1,
        "repository": REPOSITORY,
        "source_sha": SHA,
        "current_main": {
            "branch": "main",
            "sha": CURRENT_MAIN,
            "source_sha_is_ancestor_of_current_main": True,
        },
        "release_eligibility": {
            "workflow_name": "Release Eligibility",
            "workflow_path": ".github/workflows/release-eligibility.yml",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "head_branch": "main",
            "head_sha": SHA,
            "repository": REPOSITORY,
        },
        "mobile_aggregate": {
            "check_name": "Mobile Release Eligibility",
            "workflow_name": "Mobile App Checks",
            "workflow_path": ".github/workflows/mobile-app-checks.yml",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "head_branch": "main",
            "head_sha": SHA,
            "repository": REPOSITORY,
        },
    }
    value.update(overrides)
    return value


def with_nested(value: dict[str, object], section: str, **overrides: object) -> dict[str, object]:
    updated = dict(value)
    updated[section] = {**value[section], **overrides}  # type: ignore[arg-type]
    return updated


class MobileReleaseAdmissionTests(unittest.TestCase):
    def assert_admitted(self, value: object = ..., *, sha: str = SHA, repository: str = REPOSITORY) -> None:
        GUARD.validate_admission(proof() if value is ... else value, sha=sha, repository=repository)

    def test_accepts_exact_success_with_current_main_advanced(self) -> None:
        self.assert_admitted()

    def test_accepts_first_attempt_main_merge_group_and_manual_mobile_proofs(self) -> None:
        aggregate = {
            **proof()["mobile_aggregate"],
            "event": "merge_group",
            "head_branch": "gh-readonly-queue/main/pr-123-" + SHA,
            "head_repository": REPOSITORY,
        }
        self.assert_admitted(with_nested(proof(), "mobile_aggregate", **aggregate))
        self.assert_admitted(with_nested(proof(), "mobile_aggregate", event="workflow_dispatch"))

    def test_rejects_untrusted_merge_group_identity_or_outcome(self) -> None:
        aggregate = {
            **proof()["mobile_aggregate"],
            "event": "merge_group",
            "head_branch": "gh-readonly-queue/main/pr-123-" + SHA,
            "head_repository": REPOSITORY,
        }
        cases = (
            ("different SHA", {"head_sha": "c" * 40}),
            ("rerun", {"run_attempt": 2}),
            ("failed", {"conclusion": "failure"}),
            ("skipped", {"conclusion": "skipped"}),
            ("other queue target", {"head_branch": "gh-readonly-queue/release/pr-123-" + SHA}),
            ("ordinary branch", {"head_branch": "feature"}),
            ("fork", {"head_repository": "fork/omi"}),
        )
        for name, overrides in cases:
            with self.subTest(name=name), self.assertRaises(GUARD.MobileReleaseAdmissionError):
                self.assert_admitted(with_nested(proof(), "mobile_aggregate", **(aggregate | overrides)))

    def test_android_requires_positive_emulator_proof_even_if_aggregate_passes(self):
        value = proof()
        with self.assertRaises(GUARD.MobileReleaseAdmissionError):
            GUARD.validate_admission(value, sha=SHA, repository=REPOSITORY, platform="android")
        acceptance = {**value["mobile_aggregate"], "check_name": "Android Emulator Acceptance"}
        for event in ("push", "workflow_dispatch"):
            GUARD.validate_admission(
                {**value, "android_acceptance": {**acceptance, "event": event}},
                sha=SHA,
                repository=REPOSITORY,
                platform="android",
            )
        merge_group_acceptance = {
            **acceptance,
            "event": "merge_group",
            "head_branch": "gh-readonly-queue/main/pr-123-" + SHA,
            "head_repository": REPOSITORY,
        }
        GUARD.validate_admission(
            {**value, "android_acceptance": merge_group_acceptance},
            sha=SHA,
            repository=REPOSITORY,
            platform="android",
        )
        for key, replacement in (
            ("conclusion", "skipped"),
            ("conclusion", "cancelled"),
            ("head_sha", "c" * 40),
            ("event", "pull_request"),
            ("run_attempt", 2),
            ("head_branch", "feature"),
        ):
            with self.subTest(key=key, replacement=replacement), self.assertRaises(GUARD.MobileReleaseAdmissionError):
                GUARD.validate_admission(
                    {**value, "android_acceptance": {**acceptance, key: replacement}},
                    sha=SHA,
                    repository=REPOSITORY,
                    platform="android",
                )
        for key, replacement in (
            ("head_sha", "c" * 40),
            ("run_attempt", 2),
            ("head_branch", "gh-readonly-queue/release/pr-123-" + SHA),
            ("head_repository", "fork/omi"),
        ):
            with self.subTest(android_merge_group=key), self.assertRaises(GUARD.MobileReleaseAdmissionError):
                GUARD.validate_admission(
                    {
                        **value,
                        "android_acceptance": {**merge_group_acceptance, key: replacement},
                    },
                    sha=SHA,
                    repository=REPOSITORY,
                    platform="android",
                )

    def test_accepts_exact_current_main_tip(self) -> None:
        self.assert_admitted(
            proof(
                current_main={
                    "branch": "main",
                    "sha": SHA,
                    "source_sha_is_ancestor_of_current_main": True,
                }
            )
        )

    def test_rejects_wrong_source_sha(self) -> None:
        with self.assertRaisesRegex(GUARD.MobileReleaseAdmissionError, "requested source SHA"):
            self.assert_admitted(with_nested(proof(), "release_eligibility", head_sha="c" * 40))
        with self.assertRaisesRegex(GUARD.MobileReleaseAdmissionError, "requested source SHA"):
            self.assert_admitted(sha="c" * 40)

    def test_rejects_source_that_is_not_current_main_ancestor(self) -> None:
        with self.assertRaisesRegex(GUARD.MobileReleaseAdmissionError, "ancestor"):
            self.assert_admitted(
                proof(
                    current_main={
                        "branch": "main",
                        "sha": CURRENT_MAIN,
                        "source_sha_is_ancestor_of_current_main": False,
                    }
                )
            )

    def test_rejects_wrong_repository_event_or_workflow_identity(self) -> None:
        cases = (
            ("top-level repository", proof(repository="fork/omi")),
            ("release repository", with_nested(proof(), "release_eligibility", repository="fork/omi")),
            ("release event", with_nested(proof(), "release_eligibility", event="pull_request")),
            ("release workflow", with_nested(proof(), "release_eligibility", workflow_name="Build")),
            ("aggregate workflow", with_nested(proof(), "mobile_aggregate", workflow_name="Build")),
            ("aggregate check", with_nested(proof(), "mobile_aggregate", check_name="Dart Analyze & Tests")),
            ("malformed aggregate event", with_nested(proof(), "mobile_aggregate", event=[])),
        )
        for name, value in cases:
            with self.subTest(name=name), self.assertRaises(GUARD.MobileReleaseAdmissionError):
                self.assert_admitted(value)

    def test_rejects_rerun_or_non_first_attempt(self) -> None:
        for attempt in (2, "1", True, 0):
            with self.subTest(attempt=attempt), self.assertRaisesRegex(
                GUARD.MobileReleaseAdmissionError, "first attempt"
            ):
                self.assert_admitted(with_nested(proof(), "release_eligibility", run_attempt=attempt))

    def test_rejects_missing_pending_or_cancelled_release_proof(self) -> None:
        for name, value in (
            ("missing", {**proof(), "release_eligibility": None}),
            ("pending", with_nested(proof(), "release_eligibility", status="in_progress")),
            ("cancelled", with_nested(proof(), "release_eligibility", conclusion="cancelled")),
        ):
            with self.subTest(name=name), self.assertRaises(GUARD.MobileReleaseAdmissionError):
                self.assert_admitted(value)

    def test_rejects_malformed_proof_and_shas(self) -> None:
        malformed = (
            None,
            [],
            {},
            {**proof(), "schema_version": "1"},
            {**proof(), "source_sha": "main"},
            {**proof(), "current_main": {"branch": "main"}},
        )
        for value in malformed:
            with self.subTest(value=value), self.assertRaises(GUARD.MobileReleaseAdmissionError):
                self.assert_admitted(value)

    def test_rejects_failed_pending_cancelled_or_wrong_sha_aggregate(self) -> None:
        cases = (
            ("failure", {"conclusion": "failure"}),
            ("pending", {"status": "in_progress"}),
            ("cancelled", {"conclusion": "cancelled"}),
            ("wrong sha", {"head_sha": "c" * 40}),
            ("skipped", {"conclusion": "skipped"}),
        )
        for name, overrides in cases:
            with self.subTest(name=name), self.assertRaises(GUARD.MobileReleaseAdmissionError):
                self.assert_admitted(with_nested(proof(), "mobile_aggregate", **overrides))

    def test_accepts_legitimate_inapplicable_jobs_as_skipped(self) -> None:
        results = {
            "changes": "success",
            "generated-files": "skipped",
            "analyze-and-test": "skipped",
            "journeys-hermetic": "skipped",
            "android-compile-smoke": "success",
            "android-unit-tests": "success",
            "android-emulator-checks": "success",
            "ios-compile-check": "skipped",
            "dart-tests-kiritimati": "skipped",
            "dart-tests-pago-pago": "skipped",
        }
        GUARD.validate_mobile_job_results(results)
        self.assert_admitted(with_nested(proof(), "mobile_aggregate", job_results=results))

    def test_rejects_failed_job_even_when_aggregate_shape_is_present(self) -> None:
        results = {
            "changes": "success",
            "generated-files": "skipped",
            "analyze-and-test": "failure",
            "journeys-hermetic": "skipped",
            "android-compile-smoke": "skipped",
            "android-unit-tests": "skipped",
            "android-emulator-checks": "skipped",
            "ios-compile-check": "skipped",
            "dart-tests-kiritimati": "skipped",
            "dart-tests-pago-pago": "skipped",
        }
        with self.assertRaisesRegex(GUARD.MobileReleaseAdmissionError, "failed"):
            self.assert_admitted(with_nested(proof(), "mobile_aggregate", job_results=results))

    def test_rejects_skipped_change_detection(self) -> None:
        results = {
            "changes": "skipped",
            "generated-files": "skipped",
            "analyze-and-test": "skipped",
            "journeys-hermetic": "skipped",
            "android-compile-smoke": "skipped",
            "android-unit-tests": "skipped",
            "android-emulator-checks": "skipped",
            "ios-compile-check": "skipped",
            "dart-tests-kiritimati": "skipped",
            "dart-tests-pago-pago": "skipped",
        }
        with self.assertRaisesRegex(GUARD.MobileReleaseAdmissionError, "changes"):
            self.assert_admitted(with_nested(proof(), "mobile_aggregate", job_results=results))

    def test_cli_rejects_malformed_json_without_network_or_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "proof.json"
            path.write_text("not json", encoding="utf-8")
            with self.assertRaises(GUARD.MobileReleaseAdmissionError):
                GUARD._read_proof(path)

    def test_cli_accepts_explicit_valid_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "proof.json"
            path.write_text(json.dumps(proof()), encoding="utf-8")
            with patch.object(
                sys,
                "argv",
                [
                    "verify_mobile_release_admission.py",
                    "--sha",
                    SHA,
                    "--repository",
                    REPOSITORY,
                    "--proof",
                    str(path),
                ],
            ):
                self.assertEqual(GUARD.main(), 0)

    def hotfix_proof(self, platform: str = "ios") -> dict[str, object]:
        dispatch = {"event": "workflow_dispatch", "head_branch": "release/ota-3.44.9", "head_repository": REPOSITORY}
        value = proof(
            current_main={"branch": "main", "sha": CURRENT_MAIN, "source_sha_is_ancestor_of_current_main": False},
            patch_base={"sha": BASE, "is_ancestor_of_current_main": True, "is_ancestor_of_source": True},
        )
        del value["release_eligibility"]
        value = with_nested(value, "mobile_aggregate", **dispatch)
        if platform == "android":
            value["android_acceptance"] = {
                **value["mobile_aggregate"],
                "check_name": "Android Emulator Acceptance",
            }
        return value

    def test_patch_base_admits_a_release_ota_hotfix(self) -> None:
        for platform in ("ios", "android"):
            with self.subTest(platform=platform):
                GUARD.validate_admission(
                    self.hotfix_proof(platform), sha=SHA, repository=REPOSITORY, platform=platform, patch_base=BASE
                )

    def test_a_hotfix_aggregate_may_skip_the_far_timezone_suites(self) -> None:
        results = dict.fromkeys(
            ("changes", "analyze-and-test", "journeys-hermetic", "android-compile-smoke", "android-unit-tests",
             "android-emulator-checks"),
            "success",
        ) | dict.fromkeys(
            ("generated-files", "ios-compile-check", "dart-tests-kiritimati", "dart-tests-pago-pago"), "skipped"
        )
        for suite, admitted in (("success", True), ("failure", False), ("cancelled", False)):
            with self.subTest(suite=suite):
                value = with_nested(
                    self.hotfix_proof(), "mobile_aggregate", job_results={**results, "analyze-and-test": suite}
                )
                if admitted:
                    GUARD.validate_admission(value, sha=SHA, repository=REPOSITORY, patch_base=BASE)
                else:
                    with self.assertRaises(GUARD.MobileReleaseAdmissionError):
                        GUARD.validate_admission(value, sha=SHA, repository=REPOSITORY, patch_base=BASE)

    def test_patch_base_keeps_the_main_proof_for_main_sources(self) -> None:
        # A main source is admitted exactly as before, release proof included.
        GUARD.validate_admission(proof(), sha=SHA, repository=REPOSITORY, patch_base=BASE)
        without_release = proof()
        del without_release["release_eligibility"]
        with self.assertRaises(GUARD.MobileReleaseAdmissionError):
            GUARD.validate_admission(without_release, sha=SHA, repository=REPOSITORY, patch_base=BASE)

    def test_hotfix_proof_is_refused_without_patch_base(self) -> None:
        # Store releases never pass --patch-base, so they stay main-only.
        for platform in ("ios", "android"):
            with self.subTest(platform=platform), self.assertRaises(GUARD.MobileReleaseAdmissionError):
                GUARD.validate_admission(self.hotfix_proof(platform), sha=SHA, repository=REPOSITORY, platform=platform)

    def test_hotfix_fails_closed(self) -> None:
        patch_base = {"sha": BASE, "is_ancestor_of_current_main": True, "is_ancestor_of_source": True}
        cases = (
            ("other base", {"patch_base": {**patch_base, "sha": "d" * 40}}, None),
            ("base off main", {"patch_base": {**patch_base, "is_ancestor_of_current_main": False}}, None),
            ("base not under source", {"patch_base": {**patch_base, "is_ancestor_of_source": None}}, None),
            ("no base proof", {"patch_base": None}, None),
            ("push event", {}, {"event": "push"}),
            ("merge group", {}, {"event": "merge_group"}),
            ("main branch", {}, {"head_branch": "main"}),
            ("other branch", {}, {"head_branch": "feature/ota-3.44.9"}),
            ("empty suffix", {}, {"head_branch": "release/ota-"}),
            ("fork", {}, {"head_repository": "fork/omi"}),
            ("unknown head repository", {}, {"head_repository": None}),
            ("rerun", {}, {"run_attempt": 2}),
            ("failed", {}, {"conclusion": "failure"}),
            ("other source", {}, {"head_sha": "c" * 40}),
        )
        for platform in ("ios", "android"):
            sections = ["mobile_aggregate"] + (["android_acceptance"] if platform == "android" else [])
            for name, top, run in cases:
                for section in sections if run is not None else sections[:1]:
                    with self.subTest(platform=platform, name=name, section=section):
                        value = {**self.hotfix_proof(platform), **top}
                        if run is not None:
                            value = with_nested(value, section, **run)
                        with self.assertRaises(GUARD.MobileReleaseAdmissionError):
                            GUARD.validate_admission(
                                value, sha=SHA, repository=REPOSITORY, platform=platform, patch_base=BASE
                            )
        queue = with_nested(
            self.hotfix_proof("android"), "android_acceptance", check_name="Android Emulator Acceptance (merge group)"
        )
        with self.assertRaises(GUARD.MobileReleaseAdmissionError):
            GUARD.validate_admission(queue, sha=SHA, repository=REPOSITORY, platform="android", patch_base=BASE)
        with self.assertRaises(GUARD.MobileReleaseAdmissionError):
            GUARD.validate_admission(
                self.hotfix_proof(), sha=SHA, repository=REPOSITORY, patch_base="not-a-sha"
            )

    def test_patch_workflows_pass_the_tag_base_to_admission(self):
        import yaml

        workflows = yaml.safe_load((ROOT / "codemagic.yaml").read_text())["workflows"]
        for platform in ("ios", "android"):
            with self.subTest(platform=platform):
                workflow = workflows[f"{platform}-prod-patch"]
                script = next(step["script"] for step in workflow["scripts"] if "shorebird patch" in step["script"])
                base = f'BASE_SHA="$(bash scripts/shorebird_patch_args.sh {platform} --print-base-sha)"'
                self.assertIn(base, script)
                if platform == "ios":
                    for tool in ("collect_mobile_release_admission.py", "verify_mobile_release_admission.py"):
                        call = script[script.index(tool) : script.index(tool) + 400]
                        self.assertIn('--patch-base "$BASE_SHA"', call.split("python3")[0])
                else:
                    self.assertIn('admit_android_source.sh "$CHECKED_OUT_SHA" "$BASE_SHA"', script)
                first_admission = "collect_mobile_release_admission.py" if platform == "ios" else "admit_android_source"
                self.assertLess(script.index(base), script.index(first_admission))
                self.assertTrue(workflow["publishing"]["email"]["notify"]["failure"])
        # Store releases never opt into the hotfix path.
        for name in ("ios-prod-testflight", "android-prod-internal"):
            with self.subTest(name=name):
                text = yaml.safe_dump(workflows[name])
                self.assertNotIn("--patch-base", text)
                self.assertNotIn("print-base-sha", text)

    def test_android_full_release_and_patch_use_the_shared_admission_boundary(self):
        import yaml

        workflows = yaml.safe_load((ROOT / "codemagic.yaml").read_text())["workflows"]
        for name, publish in (
            ("android-prod-internal", "flutter build appbundle"),
            ("android-prod-patch", "shorebird patch android"),
        ):
            with self.subTest(name=name):
                workflow = workflows[name]
                self.assertIn("mobile_release_admission", workflow["environment"]["groups"])
                script = next(step["script"] for step in workflow["scripts"] if publish in step["script"])
                self.assertLess(script.index("bash scripts/admit_android_source.sh"), script.index(publish))

    def test_ios_shorebird_releases_use_the_store_base_wrapper(self):
        import yaml

        workflows = yaml.safe_load((ROOT / "codemagic.yaml").read_text())["workflows"]
        for name in ("ios-internal-auto", "ios-prod-testflight"):
            with self.subTest(name=name):
                steps = workflows[name]["scripts"]
                build = next(step["script"] for step in steps if step["name"] == "Flutter build ipa")
                self.assertIn(
                    'bash scripts/shorebird_release.sh ios "$BUILD_NAME" "$BUILD_NUMBER" $PROVENANCE_ARGS', build
                )

    def test_shorebird_patch_identity_and_staging(self):
        import yaml

        subprocess.run(["bash", "scripts/shorebird_patch_args_test.sh"], cwd=ROOT / "app", check=True)
        workflows = yaml.safe_load((ROOT / "codemagic.yaml").read_text())["workflows"]
        for platform in ("ios", "android"):
            with self.subTest(platform=platform):
                workflow = workflows[f"{platform}-prod-patch"]
                publish = f"shorebird patch {platform}"
                script = next(step["script"] for step in workflow["scripts"] if publish in step["script"])
                self.assertIn("mobile_release_admission", workflow["environment"]["groups"])
                self.assertLess(script.index(f"shorebird_patch_args.sh {platform}"), script.index(publish))
                self.assertIn(f"{publish} --flavor prod --track staging $PATCH_ARGS", script)
                self.assertNotIn("--allow-", script)
                if platform == "ios":
                    self.assertLess(script.index("verify_mobile_release_admission.py"), script.index(publish))

    def test_failed_android_admission_cannot_publish_a_production_patch(self):
        import yaml

        workflow = yaml.safe_load((ROOT / "codemagic.yaml").read_text())["workflows"]["android-prod-patch"]
        script = next(step["script"] for step in workflow["scripts"] if "shorebird patch android" in step["script"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # All git reads return one exact fixture source, including the tag,
            # whose annotation names that same source as the store build.
            base_line = (
                f"Omi OTA base android 1.0.554+1555 --dart-define=OMI_GIT_SHA={SHA} "
                "--dart-define=OMI_GIT_DIRTY=false --dart-define=OMI_BUILD_NUMBER=1555"
            )
            git = root / "git"
            git.write_text(
                "#!/bin/sh\n"
                'case "$1 $2" in\n'
                '  "cat-file -t") echo tag ;;\n'
                '  "cat-file -e"|"merge-base --is-ancestor"|"diff --quiet") exit 0 ;;\n'
                f'  "for-each-ref "*) echo "{base_line}" ;;\n'
                f'  *) echo "{SHA}" ;;\n'
                "esac\n"
            )
            python = root / "python3"
            python.write_text('#!/bin/sh\nexit 5\n')
            shorebird = root / "shorebird"
            published = root / "published"
            shorebird.write_text('#!/bin/sh\ntouch "$PATCH_PUBLISHED"\n')
            for executable in (git, python, shorebird):
                executable.chmod(0o755)
            env = dict(
                os.environ,
                PATH=str(root) + os.pathsep + os.environ["PATH"],
                CM_TAG="v1.0.554+1555-r1-android-patch-cm",
                GITHUB_TOKEN="",
                PATCH_PUBLISHED=str(published),
            )
            result = subprocess.run(["bash", "-c", script], cwd=ROOT / "app", env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 5, result.stderr)
            self.assertFalse(published.exists())



if __name__ == "__main__":
    unittest.main()
