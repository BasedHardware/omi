#!/usr/bin/env python3
"""Regression tests for the bounded local CI-prediction selection."""

from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from pre_push_ci_prediction import (  # noqa: E402
    ACCEPTED_EVENTS,
    DESKTOP_FLOW_LINT_INPUTS,
    DESKTOP_RELEASE_PATHSPECS,
    LOCAL_CHECK_ORDER,
    github_outputs,
    resolve_impact,
    select_checks,
)

WORKFLOWS_DIR = REPO_ROOT / ".github/workflows"
# Both call sites forward `${{ github.event_name }}` verbatim, so a workflow reaching
# either one can hand this script any trigger it declares. The direct pattern is
# anchored on the script name rather than on `--event` alone: other workflows forward
# `github.event_name` to unrelated scripts with their own `--event` flag, and matching
# those would fail this test for a script it does not govern.
_PREDICTOR_INVOCATION = "pre_push_ci_prediction.py"
_EVENT_NAME_FORWARD = re.compile(r"--event\s+\"\$\{\{\s*github\.event_name\s*\}\}\"")
_USES_DETECT_CHANGES = re.compile(r"uses:\s*\./\.github/actions/detect-changes")
# A shell invocation continues across backslash-newlines; the flag always lands within
# a few lines of the script name.
_INVOCATION_TAIL_LINES = 12


def _forwards_event_name_to_the_predictor(text: str) -> bool:
    """True if some `pre_push_ci_prediction.py` call passes `${{ github.event_name }}`."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if _PREDICTOR_INVOCATION not in line:
            continue
        tail = "\n".join(lines[index : index + _INVOCATION_TAIL_LINES])
        if _EVENT_NAME_FORWARD.search(tail):
            return True
    return False


def _declared_triggers(workflow_text: str) -> list[str]:
    """Trigger names from a workflow's top-level `on:` block, both YAML spellings."""
    block = re.search(r"^on:[ \t]*(.*)\n((?:(?:[ \t].*)?\n)*?)(?=^\S)", workflow_text, re.MULTILINE)
    if not block:
        return []
    inline = block.group(1).strip()
    if inline.startswith("["):
        return [name.strip().strip("'\"") for name in inline.strip("[]").split(",") if name.strip()]
    if inline:
        return [inline.strip("'\"")]
    return re.findall(r"^  ([A-Za-z_]+):", block.group(2), re.MULTILINE)


def _workflows_reaching_the_predictor() -> dict[str, list[str]]:
    """-> {workflow filename: declared triggers} for every caller of this script."""
    reaching = {}
    for path in sorted(WORKFLOWS_DIR.glob("*.yml")) + sorted(WORKFLOWS_DIR.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        if _forwards_event_name_to_the_predictor(text) or _USES_DETECT_CHANGES.search(text):
            reaching[path.name] = _declared_triggers(text)
    return reaching


_PLANNER_SPEC = importlib.util.spec_from_file_location(
    "plan_desktop_release_pre_push_contract",
    REPO_ROOT / ".github/scripts/plan-desktop-release.py",
)
assert _PLANNER_SPEC and _PLANNER_SPEC.loader
planner = importlib.util.module_from_spec(_PLANNER_SPEC)
_PLANNER_SPEC.loader.exec_module(planner)


class PrePushCiPredictionTests(unittest.TestCase):
    def select(
        self,
        paths: list[str],
        contents: dict[str, str | None] | None = None,
        base_contents: dict[str, str | None] | None = None,
    ) -> list[str]:
        source_contents = contents or {}
        base_source_contents = base_contents if base_contents is not None else source_contents
        return select_checks(
            paths,
            read_text=lambda path: source_contents.get(path),
            read_base_text=lambda path: base_source_contents.get(path),
        )

    def plan(
        self,
        paths: list[str],
        contents: dict[str, str | None] | None = None,
        base_contents: dict[str, str | None] | None = None,
        event: str = "local",
    ):
        source_contents = contents or {}
        base_source_contents = base_contents if base_contents is not None else source_contents
        return resolve_impact(
            paths,
            read_text=lambda path: source_contents.get(path),
            read_base_text=lambda path: base_source_contents.get(path),
            event=event,
        )

    def test_generation_routing_reads_no_blobs_for_unrelated_changes(self) -> None:
        def unexpected_read(path):
            self.fail(f"Unexpected content read for {path}")

        resolve_impact(
            ["backend/router.py", "docs/doc/intro.mdx", "app/changelog/unreleased/notes.json"],
            read_text=unexpected_read,
            read_base_text=unexpected_read,
            event="pull_request",
        )

    def test_platform_workflow_changes_run_their_own_checks_on_prs_and_merge_groups(self) -> None:
        desktop = [".github/workflows/desktop-swift-ci.yml", ".github/scripts/test_desktop_swift_ci_contract.py"]
        mobile = [".github/workflows/mobile-app-checks.yml"]
        for event in ("pull_request", "merge_group"):
            with self.subTest(event=event):
                desktop_plan = self.plan(desktop, event=event)
                self.assertTrue(desktop_plan.includes("desktop-swift-tests"))
                self.assertFalse(any(phase.startswith("app-") for phase in desktop_plan.ordered()))
                mobile_plan = self.plan(mobile, event=event)
                self.assertTrue(mobile_plan.includes("app-analysis-tests"))
                self.assertFalse(mobile_plan.includes("desktop-swift-tests"))
                for paths in (
                    [*desktop, *mobile],
                    ["scripts/pre_push_ci_prediction.py"],
                    [*desktop, "app/lib/main.dart"],
                ):
                    plan = self.plan(paths, event=event)
                    self.assertTrue(plan.includes("app-analysis-tests"))
                    self.assertTrue(plan.includes("desktop-swift-tests"))
        self.assertTrue(self.plan(desktop, event="push").includes("app-analysis-tests"))
        self.assertTrue(self.plan(mobile, event="push").includes("desktop-swift-tests"))

    def test_mobile_release_text_and_docs_only_skip_dart_on_prs_and_in_the_queue(self) -> None:
        notes = ["app/changelog/unreleased/example.json", "app/changelog/releases/1.2.3.json", "app/README.md"]
        for event in ("pull_request", "merge_group"):
            with self.subTest(event=event):
                self.assertFalse(self.plan(notes, event=event).includes("app-analysis-tests"))
                for path in ("app/lib/main.dart", "app/changelog/tool.py", "app/assets/README.md"):
                    self.assertTrue(self.plan([*notes, path], event=event).includes("app-analysis-tests"))
        self.assertTrue(self.plan(notes, event="push").includes("app-analysis-tests"))

    def test_regular_app_dart_change_does_not_start_build_runner(self) -> None:
        self.assertEqual(
            self.select(
                ["app/lib/utils/date_formats.dart"], {"app/lib/utils/date_formats.dart": "class DateFormats {}"}
            ),
            ["app-dart-format", "app-ci-only"],
        )

    def test_codegen_annotation_selects_build_runner_check(self) -> None:
        self.assertEqual(
            self.select(
                ["app/lib/models/task.dart"],
                {"app/lib/models/task.dart": "@JsonSerializable()\nclass Task {}"},
            ),
            ["app-dart-format", "flutter-codegen", "app-ci-only"],
        )

    def test_deleted_dart_generator_input_is_conservative(self) -> None:
        self.assertEqual(
            self.select(["app/lib/models/obsolete.dart"]),
            ["app-dart-format", "flutter-codegen", "app-ci-only"],
        )

    def test_removing_last_generator_marker_selects_build_runner(self) -> None:
        path = "app/lib/models/task.dart"
        self.assertIn(
            "flutter-codegen",
            self.select(
                [path],
                {path: "class Task {}"},
                {path: "@JsonSerializable()\nclass Task {}"},
            ),
        )

    def test_asset_change_is_an_explicit_codegen_input(self) -> None:
        plan = self.plan(["app/assets/icons/omi.png"])
        self.assertTrue(plan.includes("flutter-codegen"))
        self.assertEqual(github_outputs(plan)["has_app_codegen"], "true")

    def test_l10n_and_generated_dart_have_the_right_local_contracts(self) -> None:
        self.assertEqual(
            self.select(["app/lib/l10n/app_en.arb", "app/lib/l10n/app_localizations.dart"]),
            ["flutter-l10n", "app-ci-only"],
        )

    def test_desktop_flow_contract_sources_select_flow_lint_only(self) -> None:
        self.assertEqual(
            self.select(["desktop/macos/e2e/flows/new-flow.yaml"]),
            ["desktop-flow-lint", "desktop-ci-only"],
        )

    def test_every_desktop_flow_reader_input_selects_flow_lint(self) -> None:
        for path in DESKTOP_FLOW_LINT_INPUTS:
            with self.subTest(path=path):
                self.assertTrue(self.plan([path]).includes("desktop-flow-lint"))

    def test_canonical_swift_driver_selects_the_expensive_test_phase(self) -> None:
        plan = self.plan(["desktop/macos/scripts/run-swift-ci.sh"])
        self.assertTrue(plan.includes("desktop-swift-tests"))
        self.assertEqual(github_outputs(plan)["should_run_tests"], "true")

    def test_swift_skip_policy_change_selects_the_expensive_test_phase(self) -> None:
        plan = self.plan(["desktop/macos/scripts/swift-test-skips.json"])
        self.assertTrue(plan.includes("desktop-swift-tests"))
        self.assertEqual(github_outputs(plan)["should_run_tests"], "true")

    def test_app_dart_production_change_wakes_hermetic_journeys(self) -> None:
        plan = self.plan(
            ["app/lib/utils/date_formats.dart"], {"app/lib/utils/date_formats.dart": "class DateFormats {}"}
        )
        self.assertTrue(plan.includes("app-journeys-hermetic"))
        self.assertEqual(github_outputs(plan)["has_app_journeys"], "true")

    def test_generic_dart_keeps_fast_pr_lanes_off_but_full_main_selection_on(self) -> None:
        plan = self.plan(["app/lib/utils/date_formats.dart"])
        outputs = github_outputs(plan)
        self.assertEqual(outputs["has_app_android_pr"], "false")
        self.assertEqual(outputs["has_app_journeys_pr"], "false")
        self.assertEqual(outputs["has_app_compile_smoke"], "true")
        self.assertEqual(outputs["has_app_journeys"], "true")

    def test_native_and_journey_owner_inputs_keep_pr_coverage(self) -> None:
        for path in ("app/android/app/build.gradle", "app/lib/pigeon_interfaces.dart", "app/pubspec.lock"):
            with self.subTest(path=path):
                self.assertEqual(github_outputs(self.plan([path]))["has_app_android_pr"], "true")
        for path in (
            "app/integration_test/journeys/j2_chat_send_assistant_reply_test.dart",
            "app/lib/services/capture/capture_service.dart",
        ):
            with self.subTest(path=path):
                self.assertEqual(github_outputs(self.plan([path]))["has_app_journeys_pr"], "true")

    def test_startup_wal_and_emulator_owner_inputs_select_android_acceptance(self):
        for path in (
            "app/lib/main.dart",
            "app/lib/startup/startup_controller.dart",
            "app/lib/services/wals/local_wal_sync.dart",
            "app/lib/services/capture/capture_controller.dart",
            "app/scripts/android_emulator.py",
            "app/scripts/android_startup_smoke.py",
            "app/scripts/android_fgs_probe.py",
            "app/scripts/check_arm64_bundle.py",
            "app/scripts/arm64_dispatch.json",
            "app/scripts/test_arm64_bundle.py",
            "app/integration_test/android_fgs_probe/build.gradle",
            ".github/workflows/mobile-app-checks.yml",
        ):
            with self.subTest(path=path):
                outputs = github_outputs(self.plan([path]))
                self.assertEqual(outputs["has_app_android_pr"], "true")
                self.assertEqual(outputs["has_app_compile_smoke"], "true")

    def test_generated_dart_and_l10n_do_not_wake_journeys(self) -> None:
        plan = self.plan(["app/lib/models/task.g.dart", "app/lib/l10n/app_fr.arb"])
        self.assertFalse(plan.includes("app-journeys-hermetic"))
        self.assertEqual(github_outputs(plan)["has_app_journeys"], "false")

    def test_journey_harness_and_replay_inputs_wake_journeys(self) -> None:
        for path in (
            "app/integration_test/journeys/j2_chat_send_assistant_reply_test.dart",
            "app/integration_test/journeys/support/hermetic_boot.dart",
            "app/test/support/capture/capture_replay_world.dart",
            "app/lib/services/dev_controls/semantic_controls.dart",
            "contracts/session/session-evidence-v1.schema.json",
            "scripts/dev-harness/mobile-verify.sh",
            "scripts/dev-harness/dev_harness/mobile_verify.py",
        ):
            with self.subTest(path=path):
                plan = self.plan([path])
                self.assertTrue(plan.includes("app-journeys-hermetic"), path)
                self.assertEqual(github_outputs(plan)["has_app_journeys"], "true")

    def test_non_journey_inputs_stay_off_the_journey_lane(self) -> None:
        for path in (
            "backend/routers/auth.py",
            "scripts/dev-harness/dev_harness/mobile_session.py",
            "app/android/app/src/main/AndroidManifest.xml",
        ):
            with self.subTest(path=path):
                plan = self.plan([path])
                self.assertFalse(plan.includes("app-journeys-hermetic"), path)

    def test_selector_change_wakes_journeys(self) -> None:
        plan = self.plan([".github/workflows/mobile-app-checks.yml"])
        self.assertTrue(plan.includes("app-journeys-hermetic"))
        self.assertEqual(github_outputs(plan)["has_app_journeys"], "true")

    def test_journey_lane_stays_out_of_the_bounded_local_push_gate(self) -> None:
        """SCA-490: hermetic journeys are CI + on-demand; never a pre-push phase."""
        self.assertNotIn("app-journeys-hermetic", LOCAL_CHECK_ORDER)
        selection = self.select(["app/lib/pages/chat/page.dart"], {"app/lib/pages/chat/page.dart": "class ChatPage {}"})
        self.assertNotIn("app-journeys-hermetic", selection)

    def test_unknown_component_paths_select_the_normal_component_lane(self) -> None:
        app = self.plan(["app/tooling/unknown-input.txt"])
        desktop = self.plan(["desktop/macos/Resources/unknown-input.txt"])
        self.assertTrue(app.includes("app-analysis-tests"))
        self.assertTrue(desktop.includes("desktop-ci-only"))

    def test_selector_change_exercises_broad_resolver_fixtures(self) -> None:
        plan = self.plan(["scripts/pre_push_ci_prediction.py"])
        for phase in (
            "desktop-flow-lint",
            "desktop-swift-tests",
            "app-analysis-tests",
            "app-compile-smoke",
            "app-ios-compile",
        ):
            with self.subTest(phase=phase):
                self.assertTrue(plan.includes(phase))

    def test_routing_only_diff_does_not_wake_flutter_regeneration(self) -> None:
        for path in (".github/checks-manifest.yaml", "scripts/pre_push_ci_prediction.py"):
            with self.subTest(path=path):
                plan = self.plan([path])
                self.assertFalse(plan.includes("flutter-codegen"))
                self.assertFalse(plan.includes("flutter-l10n"))
                self.assertEqual(github_outputs(plan)["has_flutter_generated"], "false")

    def test_manifest_only_diff_still_skips_flutter_regeneration(self) -> None:
        plan = self.plan([".github/checks-manifest.yaml"])

        self.assertFalse(plan.includes("flutter-codegen"))
        self.assertFalse(plan.includes("flutter-l10n"))
        self.assertEqual(github_outputs(plan)["has_flutter_generated"], "false")

    def test_mobile_workflow_change_wakes_flutter_regeneration(self) -> None:
        plan = self.plan([".github/workflows/mobile-app-checks.yml"])

        self.assertTrue(plan.includes("flutter-codegen"))
        self.assertTrue(plan.includes("flutter-l10n"))
        outputs = github_outputs(plan)
        self.assertEqual(outputs["has_flutter_generated"], "true")
        self.assertEqual(outputs["has_app_codegen"], "true")
        self.assertEqual(outputs["has_app_l10n"], "true")

    def test_detect_changes_action_change_wakes_flutter_regeneration(self) -> None:
        plan = self.plan([".github/actions/detect-changes/action.yml"])

        self.assertTrue(plan.includes("flutter-codegen"))
        self.assertTrue(plan.includes("flutter-l10n"))
        outputs = github_outputs(plan)
        self.assertEqual(outputs["has_flutter_generated"], "true")
        self.assertEqual(outputs["has_app_codegen"], "true")
        self.assertEqual(outputs["has_app_l10n"], "true")

    def test_unrelated_detect_changes_routing_does_not_wake_flutter_regeneration(self) -> None:
        path = ".github/actions/detect-changes/action.yml"
        base = "has_admin=$(echo $FILES | grep -q '^web/admin/' && echo true)\nhas_dart=$FILES\nhas_arb=$FILES\n"
        current = base.replace("^web/admin/", "^web/admin/|^firestore.indexes.json$")

        plan = self.plan([path], contents={path: current}, base_contents={path: base})

        self.assertFalse(plan.includes("flutter-codegen"))
        self.assertFalse(plan.includes("flutter-l10n"))

    def test_flutter_routing_definition_change_wakes_flutter_regeneration(self) -> None:
        path = ".github/actions/detect-changes/action.yml"
        base = "has_dart=$(echo $FILES | grep -q '\\.dart$')\nhas_arb=$FILES\n"
        current = base.replace("\\.dart$", "\\.(dart|g.dart)$")

        plan = self.plan([path], contents={path: current}, base_contents={path: base})

        self.assertTrue(plan.includes("flutter-codegen"))
        self.assertTrue(plan.includes("flutter-l10n"))

    def test_real_generator_inputs_still_wake_flutter_regeneration(self) -> None:
        codegen = self.plan(["app/build.yaml"])
        self.assertTrue(codegen.includes("flutter-codegen"))
        annotated = self.plan(
            ["app/lib/models/thing.dart"],
            {"app/lib/models/thing.dart": "@JsonSerializable()\nclass Thing {}"},
        )
        self.assertTrue(annotated.includes("flutter-codegen"))
        l10n = self.plan(["app/lib/l10n/app_en.arb"])
        self.assertTrue(l10n.includes("flutter-l10n"))
        self.assertEqual(github_outputs(l10n)["has_flutter_generated"], "true")

    def test_generated_only_prs_compile_app_and_tests_without_executing_suites(self) -> None:
        generated = "desktop/macos/Desktop/Sources/Generated/OmiApi.generated.swift"
        for paths in (
            [generated],
            ["desktop/macos/Desktop/Sources/Generated/Notification.generated.swift"],
            [generated, "backend/routers/dream.py", "docs/api-reference/app-client-openapi.json"],
            [generated, "desktop/macos/Desktop/Sources/Generated/nested/Other.generated.swift"],
        ):
            with self.subTest(paths=paths):
                outputs = github_outputs(self.plan(paths, event="pull_request"))
                self.assertEqual(outputs["should_run"], "true")
                self.assertEqual(outputs["should_run_tests"], "false")
                self.assertEqual(outputs["should_test_compile"], "true")
                self.assertEqual(outputs["should_release_compile"], "false")
                self.assertEqual(outputs["should_notification_release_regression"], "false")
                self.assertEqual(outputs["should_siri_advisory"], "false")

    def test_any_other_desktop_path_or_selector_edit_restores_full_generated_pr_lane(self) -> None:
        generated = "desktop/macos/Desktop/Sources/Generated/OmiApi.generated.swift"
        for extra in (
            "desktop/macos/Desktop/Sources/Chat/ChatProvider.swift",
            "desktop/macos/Desktop/Tests/ProbeTests.swift",
            "desktop/macos/Desktop/Sources/Generated/README.md",
            "desktop/macos/Desktop/Sources/Generated/Handwritten.swift",
            "desktop/macos/AGENTS.md",
            "desktop/macos/Resources/probe.json",
            "desktop/macos/Desktop/Package.swift",
            "scripts/pre_push_ci_prediction.py",
            ".github/workflows/desktop-swift-ci.yml",
        ):
            with self.subTest(extra=extra):
                outputs = github_outputs(self.plan([generated, extra], event="pull_request"))
                self.assertEqual(outputs["should_run_tests"], "true")
                self.assertEqual(outputs["should_test_compile"], "false")

    def test_generated_shortcut_never_applies_to_non_pr_events(self) -> None:
        for event in ("local", "push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                outputs = github_outputs(self.plan(
                    ["desktop/macos/Desktop/Sources/Generated/OmiApi.generated.swift"], event=event
                ))
                self.assertEqual(outputs["should_run_tests"], "true")
                self.assertEqual(outputs["should_test_compile"], "false")
                if event != "local":
                    self.assertEqual(outputs["should_release_compile"], "true")
                    self.assertEqual(outputs["should_release_test_compile"], "true")
        self.assertFalse(self.plan(["backend/routers/dream.py"], event="pull_request").includes(
            "desktop-swift-test-compile"
        ))

    def test_generated_shortcut_applies_to_merge_group_like_a_pull_request(self) -> None:
        generated = "desktop/macos/Desktop/Sources/Generated/OmiApi.generated.swift"
        outputs = github_outputs(self.plan([generated], event="merge_group"))
        self.assertEqual(outputs["should_run"], "true")
        self.assertEqual(outputs["should_run_tests"], "false")
        self.assertEqual(outputs["should_test_compile"], "true")
        self.assertEqual(outputs["should_release_compile"], "false")

    def test_siri_advisory_pr_selector_owns_siri_and_compiler_inputs(self) -> None:
        for path in (
            "desktop/macos/Desktop/Sources/SiriIntegration/SiriIntents.swift",
            "desktop/macos/Desktop/Sources/SiriIntegration/future/Intent.swift",
            "desktop/macos/Desktop/Tests/SiriIntentServiceTests.swift",
            "desktop/macos/scripts/embed-app-intents-metadata.sh",
            "desktop/macos/Desktop/Package.swift",
            "desktop/macos/Desktop/Package.resolved",
            "desktop/macos/ci/xcode-pin.json",
            ".github/workflows/desktop-swift-ci.yml",
            "scripts/pre_push_ci_prediction.py",
        ):
            with self.subTest(path=path):
                self.assertEqual(github_outputs(self.plan([path], event="pull_request"))["should_siri_advisory"], "true")
        for path in (
            "backend/routers/dream.py",
            "desktop/macos/Desktop/Sources/Chat/ChatProvider.swift",
            "desktop/macos/Desktop/Tests/ProbeTests.swift",
            ".github/workflows/mobile-app-checks.yml",
        ):
            with self.subTest(path=path):
                self.assertEqual(github_outputs(self.plan([path], event="pull_request"))["should_siri_advisory"], "false")

    def test_release_compile_preserves_pr_and_main_asymmetry(self) -> None:
        """Ordinary desktop PRs keep one hosted Mac; release inputs and pushes compile release.

        The release compile lane holds a second scarce macOS runner for ~25 min,
        so the PR lane reserves it for release-specific changes, while every main push still
        produces exact-SHA release evidence for the release planner.
        """
        paths = ["desktop/macos/Resources/Info.plist"]
        self.assertTrue(self.plan(paths, event="pull_request").includes("desktop-swift-release-compile"))
        self.assertTrue(self.plan(paths, event="push").includes("desktop-swift-release-compile"))
        self.assertFalse(
            self.plan(["desktop/macos/Desktop/Sources/Chat/ChatProvider.swift"], event="pull_request").includes(
                "desktop-swift-release-compile"
            )
        )
        self.assertTrue(
            self.plan(["desktop/macos/Desktop/Sources/Chat/ChatProvider.swift"], event="push").includes(
                "desktop-swift-release-compile"
            )
        )
        self.assertTrue(
            self.plan(["desktop/macos/Desktop/Package.resolved"], event="pull_request").includes(
                "desktop-swift-release-compile"
            )
        )
        self.assertTrue(
            self.plan(["desktop/macos/Desktop/Package.swift"], event="pull_request").includes(
                "desktop-swift-release-compile"
            )
        )
        self.assertFalse(
            self.plan(["backend/routers/updates.py"], event="pull_request").includes("desktop-swift-release-compile")
        )

    def test_release_specific_pr_inputs_select_release_compile(self) -> None:
        for path in (
            "desktop/macos/Desktop/Info.plist",
            "desktop/macos/Desktop/Omi-Release.entitlements",
            "desktop/macos/ci/xcode-pin.json",
            "desktop/macos/scripts/notarize-desktop-artifacts.sh",
            "desktop/macos/scripts/prepare-desktop-bundle-native-deps.sh",
            "codemagic.yaml",
            ".github/workflows/desktop-swift-ci.yml",
        ):
            with self.subTest(path=path):
                self.assertTrue(self.plan([path], event="pull_request").includes("desktop-swift-release-compile"))

    def test_ordinary_source_and_test_prs_defer_release_test_compile(self) -> None:
        for path in (
            "desktop/macos/Desktop/Sources/Chat/ChatProvider.swift",
            "desktop/macos/Desktop/Tests/RealtimeTurnEvidenceTests.swift",
            "desktop/macos/Desktop/CWebP/module.modulemap",
        ):
            with self.subTest(path=path):
                self.assertFalse(self.plan([path], event="pull_request").includes("desktop-swift-release-compile"))
                self.assertFalse(self.plan([path], event="pull_request").includes("desktop-swift-release-test-compile"))
                self.assertTrue(self.plan([path], event="push").includes("desktop-swift-release-test-compile"))

    def test_notification_regression_still_wakes_release_lane_on_prs(self) -> None:
        """The release-mode UserNotifications regression keeps its PR trigger."""
        plan = self.plan(["desktop/macos/Desktop/Sources/NotificationProbe.swift"], event="pull_request")
        self.assertTrue(plan.includes("desktop-swift-notification-release-regression"))
        self.assertTrue(plan.includes("desktop-swift-release-compile"))
        self.assertTrue(plan.includes("desktop-swift-release-test-compile"))
        self.assertEqual(github_outputs(plan)["should_notification_release_regression"], "true")

    def test_release_tests_cover_entire_target_on_pushes(self) -> None:
        """#13123/#13467: main compiles non-Notification tests with release settings."""
        for path in (
            "desktop/macos/Desktop/Tests/RealtimeTurnEvidenceTests.swift",
            "desktop/macos/Desktop/Tests/ChatStreamingRenderBudgetTests.swift",
            "desktop/macos/Desktop/Sources/Chat/ChatStreamingRenderBudget.swift",
            "desktop/macos/Desktop/Sources/OmiSupport/Probe.swift",
            "desktop/macos/Desktop/ObjCExceptionCatcher/include/Probe.h",
            "desktop/macos/Desktop/CWebP/module.modulemap",
            "desktop/macos/Desktop/FutureTarget/Probe.swift",
            "desktop/macos/Desktop/Sources/Resources/probe.json",
            "desktop/macos/Desktop/Package.swift",
            "desktop/macos/Desktop/Package.resolved",
            "desktop/macos/scripts/run-swift-ci.sh",
            ".github/workflows/desktop-swift-ci.yml",
        ):
            with self.subTest(path=path):
                plan = self.plan([path], event="push")
                self.assertTrue(plan.includes("desktop-swift-release-test-compile"))
                self.assertEqual(github_outputs(plan)["should_release_test_compile"], "true")

    def test_unrelated_inputs_do_not_compile_release_tests(self) -> None:
        for path in ("backend/database/users.py", "desktop/macos/AGENTS.md", "desktop/macos/Resources/Info.plist"):
            for event in ("local", "pull_request", "push"):
                with self.subTest(path=path, event=event):
                    self.assertFalse(self.plan([path], event=event).includes("desktop-swift-release-test-compile"))

    def test_ci_producer_pathspecs_cover_every_planner_desktop_release_path(self) -> None:
        """Planner release inputs must wake exact-SHA desktop CI, with no silent drift."""
        self.assertEqual(DESKTOP_RELEASE_PATHSPECS, planner.DESKTOP_RELEASE_PATHS)
        for pathspec in planner.DESKTOP_RELEASE_PATHS:
            probe = pathspec if Path(pathspec).suffix else f"{pathspec.rstrip('/')}/Resources/Info.plist"
            with self.subTest(pathspec=pathspec, probe=probe):
                plan = self.plan([probe], event="push")
                self.assertTrue(plan.includes("desktop-ci-only"), probe)
                self.assertTrue(plan.includes("desktop-swift-release-compile"), probe)
                outputs = github_outputs(plan)
                self.assertEqual(outputs["should_run"], "true", probe)
                self.assertEqual(outputs["should_release_compile"], "true", probe)

    def test_changelog_and_agents_docs_are_not_releasable_ci_inputs(self) -> None:
        for path in (
            "desktop/macos/CHANGELOG.json",
            "desktop/macos/AGENTS.md",
            "desktop/macos/changelog/unreleased/example.json",
        ):
            with self.subTest(path=path):
                plan = self.plan([path], event="push")
                self.assertFalse(plan.includes("desktop-ci-only"), path)
                self.assertFalse(plan.includes("desktop-swift-release-compile"), path)

    def test_windows_kgworker_closure_inputs_select_only_the_targeted_test(self) -> None:
        for path in (
            "desktop/windows/scripts/kgworker-native-closure.mjs",
            "desktop/windows/scripts/kgworker-native-closure.test.mjs",
            "desktop/windows/electron-builder.config.mjs",
            "desktop/windows/package.json",
            "desktop/windows/pnpm-lock.yaml",
        ):
            self.assertEqual(self.select([path]), ["windows-kgworker-native-closure"])

    def test_unrelated_windows_changes_do_not_select_kgworker_closure_test(self) -> None:
        self.assertEqual(self.select(["desktop/windows/src/renderer/src/pages/Tasks.tsx"]), [])

    def test_every_declared_workflow_trigger_is_an_accepted_event(self) -> None:
        """A trigger this script rejects kills change detection before it writes an output.

        `--event` is validated by argparse, so an unlisted value exits 2 and the calling
        step fails outright — no outputs, every dependent job skipped. `desktop-swift-ci.yml`
        declared `workflow_dispatch` while the choices were push/pull_request only, so its
        documented recovery hatch failed on every manual run. Deriving the requirement from
        the workflows' own `on:` blocks makes the next added trigger fail here instead.
        """
        reaching = _workflows_reaching_the_predictor()
        self.assertIn("desktop-swift-ci.yml", reaching, "predictor call sites moved; update the discovery patterns")
        for workflow, triggers in reaching.items():
            self.assertTrue(triggers, f"{workflow}: no triggers parsed out of its `on:` block")
            for trigger in triggers:
                # Reusable workflows inherit the caller's event_name; GitHub
                # never forwards the declaration 'workflow_call' to --event.
                if trigger == "workflow_call":
                    continue
                with self.subTest(workflow=workflow, trigger=trigger):
                    self.assertIn(trigger, ACCEPTED_EVENTS, f"{workflow} declares {trigger}, which --event rejects")

    def test_accepted_events_keep_the_local_hook_value(self) -> None:
        """`scripts/pre-push` relies on the default; dropping it would break the hook."""
        self.assertIn("local", ACCEPTED_EVENTS)
        self.assertIn("merge_group", ACCEPTED_EVENTS)

    def test_merge_group_uses_its_base_sha_for_required_mobile_scope(self) -> None:
        action = (REPO_ROOT / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
        self.assertIn("MERGE_GROUP_BASE_SHA: ${{ github.event.merge_group.base_sha }}", action)
        self.assertIn("merge_group)", action)
        self.assertIn('git fetch --no-tags origin "$MERGE_GROUP_BASE_SHA"', action)
        self.assertIn('DIFF_BASE="$MERGE_GROUP_BASE_SHA"', action)
        self.assertIn('DIFF_SPEC="$DIFF_BASE..HEAD"', action)
        self.assertIn('DIFF_SPEC="$DIFF_BASE...HEAD"', action)
        self.assertTrue(self.plan(["app/lib/pages/chat/page.dart"], event="merge_group").includes("app-analysis-tests"))

    def test_path_filtered_events_keep_unrelated_changes_off_macos(self) -> None:
        """Ordinary local, PR, and push routing must retain the hosted-macOS saving."""
        for event in ("local", "pull_request", "merge_group", "push"):
            with self.subTest(event=event):
                plan = self.plan(["backend/database/users.py"], event=event)
                self.assertFalse(plan.includes("desktop-ci-only"))
                self.assertFalse(plan.includes("desktop-swift-tests"))
                self.assertFalse(plan.includes("desktop-swift-release-compile"))
                self.assertFalse(plan.includes("app-ios-compile"))

    def test_ios_compile_wakes_on_native_pigeon_and_pubspec_only(self) -> None:
        """Ordinary Dart stays off the hosted Mac; iOS/Pigeon/pubspec wake it."""
        self.assertNotIn("app-ios-compile", LOCAL_CHECK_ORDER)
        dart = self.plan(["app/lib/pages/chat/page.dart"], {"app/lib/pages/chat/page.dart": "class ChatPage {}"})
        self.assertFalse(dart.includes("app-ios-compile"))
        self.assertEqual(github_outputs(dart)["has_app_ios_compile"], "false")
        self.assertTrue(dart.includes("app-compile-smoke"))

        android = self.plan(["app/android/app/src/main/AndroidManifest.xml"])
        self.assertFalse(android.includes("app-ios-compile"))

        for path in (
            "app/ios/Runner/AppDelegate.swift",
            "app/ios/Runner/PigeonCommunicator.g.swift",
            "app/ios/Runner/PhoneMic/PhoneMicPigeon.g.swift",
            "app/lib/pigeon_interfaces.dart",
            "app/lib/phone_mic_interface.dart",
            "app/pubspec.yaml",
            "app/pubspec.lock",
            ".github/workflows/mobile-app-checks.yml",
            ".github/actions/detect-changes/action.yml",
        ):
            with self.subTest(path=path):
                plan = self.plan([path])
                self.assertTrue(plan.includes("app-ios-compile"), path)
                self.assertEqual(github_outputs(plan)["has_app_ios_compile"], "true")

        selector = self.plan([".github/workflows/mobile-app-checks.yml"])
        self.assertTrue(selector.includes("app-ios-compile"))
        self.assertEqual(github_outputs(selector)["has_app_ios_compile"], "true")

    def test_authoritative_main_health_events_ignore_changed_paths(self) -> None:
        """#12275: recovery/health runs must compile the current main SHA itself."""
        for event in ("workflow_dispatch", "schedule"):
            with self.subTest(event=event):
                plan = self.plan(["backend/database/users.py"], event=event)
                self.assertTrue(plan.includes("desktop-ci-only"))
                self.assertTrue(plan.includes("desktop-swift-tests"))
                self.assertTrue(plan.includes("desktop-swift-release-compile"))
                self.assertTrue(plan.includes("desktop-swift-release-test-compile"))


if __name__ == "__main__":
    unittest.main()
