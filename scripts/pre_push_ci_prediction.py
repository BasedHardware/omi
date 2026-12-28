#!/usr/bin/env python3
"""Resolve CI impact from a changed-file list without non-stdlib dependencies.

The pre-push hook consumes the bounded local phases while GitHub Actions
consumes the same plan for component and expensive macOS phases.  The executor
chooses its own budget; path ownership lives here.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

LOCAL_CHECK_ORDER = (
    "app-dart-format",
    "flutter-l10n",
    "flutter-codegen",
    "desktop-flow-lint",
    "windows-kgworker-native-closure",
    "app-ci-only",
    "desktop-ci-only",
)

PHASE_ORDER = (
    *LOCAL_CHECK_ORDER,
    "app-analysis-tests",
    "app-journeys-hermetic",
    "app-journeys-pr",
    "app-compile-smoke",
    "app-android-pr",
    "app-ios-compile",
    "desktop-agent-runtime",
    "desktop-swift-tests",
    "desktop-swift-test-compile",
    "desktop-siri-advisory",
    "desktop-swift-release-compile",
    "desktop-swift-release-test-compile",
    "desktop-swift-notification-release-regression",
)

CODEGEN_CONFIG_INPUTS = {
    "app/build.yaml",
    "app/pubspec.yaml",
    "app/pubspec.lock",
    "app/lib/pigeon_interfaces.dart",
}

CODEGEN_MARKERS = (
    "@JsonSerializable",
    "@freezed",
    "@Freezed",
    "@HiveType",
    "@Riverpod",
    "@riverpod",
    "@Envied",
    "@Pigeon",
    "part '",
    'part "',
)

WINDOWS_KGWORKER_NATIVE_CLOSURE_INPUTS = {
    "desktop/windows/scripts/kgworker-native-closure.mjs",
    "desktop/windows/scripts/kgworker-native-closure.test.mjs",
    "desktop/windows/electron-builder.config.mjs",
    "desktop/windows/package.json",
    "desktop/windows/pnpm-lock.yaml",
}

# Every value a caller may pass to `--event`. "local" is the pre-push hook; the rest
# are GitHub event names, and each one is a trigger some workflow that reaches this
# script actually declares.
#
# This is a hard-failure surface, not a hint: argparse rejects an unlisted value and
# exits 2, so the calling step dies before it writes a single detect-changes output and
# every job gated on those outputs is skipped. `desktop-swift-ci.yml` declares
# `workflow_dispatch` and forwards `${{ github.event_name }}` straight through, so every
# manual run of it failed at "Detect changed paths" — including the recovery hatch that
# workflow's own `on:` comment documents as the only way to re-mint exact-SHA release
# evidence for a commit already on main.
# `test_every_declared_workflow_trigger_is_an_accepted_event` derives the required set
# from the workflows' own `on:` blocks, so adding a trigger without adding it here fails
# that test instead of failing the first manual run.
ACCEPTED_EVENTS = (
    "local",
    "pull_request",
    "merge_group",
    "push",
    "schedule",
    "workflow_dispatch",
)
PR_LIKE_EVENTS = {"pull_request", "merge_group"}

# These events ask whether the current default-branch SHA is healthy, not whether its
# final commit happened to touch a Desktop Swift path.  A path-filtered main push can
# only establish evidence for its own diff; it cannot keep an older compiler verdict
# current after unrelated commits land (#12275).
FULL_DESKTOP_HEALTH_EVENTS = frozenset({"schedule", "workflow_dispatch"})

SHARED_ROUTING_INPUTS = {
    ".github/checks-manifest.yaml",
    ".github/scripts/run_checks.py",
    ".github/scripts/test_run_checks.py",
    "scripts/pre_push_ci_prediction.py",
    ".github/scripts/test_pre_push_ci_prediction.py",
}

DESKTOP_ROUTING_INPUTS = {
    ".github/scripts/test_desktop_manifest_routes.py",
    ".github/scripts/test_desktop_swift_ci_contract.py",
    ".github/workflows/desktop-swift-ci.yml",
}

MOBILE_WORKFLOW = ".github/workflows/mobile-app-checks.yml"

# These decide what the mobile lanes run, so an edit runs them.
MOBILE_ROUTING_INPUTS = {
    MOBILE_WORKFLOW,
    ".github/actions/restore-flutter-cache/action.yml",
    ".github/scripts/select_dart_tests.py",
}

FLUTTER_GENERATION_DEFINITION_PREFIXES = (".github/actions/detect-changes/",)

DESKTOP_SWIFT_TEST_INPUTS = {
    "desktop/macos/Desktop/Package.swift",
    "desktop/macos/Desktop/Package.resolved",
    "desktop/macos/test.sh",
    "desktop/macos/scripts/run-swift-ci.sh",
    "desktop/macos/tests/test-run-swift-ci.sh",
    "desktop/macos/scripts/swift-test-suites.sh",
    "desktop/macos/scripts/swift-test-skips.json",
    "desktop/macos/scripts/swift-test-slow-suites.json",
    "desktop/macos/scripts/swift-test-skip-ratchet.py",
    "desktop/macos/scripts/check_desktop_test_quality.py",
    "desktop/macos/scripts/check-main-actor-xctest-hooks.py",
}

DESKTOP_NOTIFICATION_REGRESSION_INPUTS = {
    "desktop/macos/Desktop/Sources/AppState/AppState+Permissions.swift",
    "desktop/macos/Desktop/Sources/OmiApp.swift",
    "desktop/macos/Desktop/Sources/Providers/ChatToolExecutor.swift",
    "desktop/macos/Desktop/Sources/Providers/DeviceProvider.swift",
}

DESKTOP_SIRI_ADVISORY_INPUTS = {
    "desktop/macos/Desktop/Tests/SiriIntentServiceTests.swift",
    "desktop/macos/Desktop/Package.swift",
    "desktop/macos/Desktop/Package.resolved",
    "desktop/macos/ci/xcode-pin.json",
    "desktop/macos/scripts/embed-app-intents-metadata.sh",
    ".github/workflows/desktop-swift-ci.yml",
    "scripts/pre_push_ci_prediction.py",
}

DESKTOP_RELEASE_PR_INPUTS = {
    "desktop/macos/Desktop/Package.swift",
    "desktop/macos/Desktop/Package.resolved",
    "desktop/macos/ci/xcode-pin.json",
    "desktop/macos/scripts/run-swift-ci.sh",
    "codemagic.yaml",
    ".github/workflows/desktop-swift-ci.yml",
    ".github/workflows/desktop_auto_release.yml",
    ".github/scripts/plan-desktop-release.py",
    ".github/scripts/desktop-release-source-identity.py",
    ".github/scripts/publish-desktop-candidate-tag.py",
}

DESKTOP_RELEASE_SCRIPT_MARKERS = ("release", "bundle", "artifact", "notar", "sign", "packag")

DESKTOP_AGENT_RUNTIME_INPUTS = {
    "desktop/macos/run.sh",
    "desktop/macos/scripts/audit-desktop-bundle-deps.sh",
    "desktop/macos/scripts/prepare-agent-runtime.sh",
    "desktop/macos/scripts/prepare-desktop-bundle-native-deps.sh",
    "desktop/macos/scripts/test-tool-surfaces.sh",
    "desktop/macos/scripts/agent-logic-harness.sh",
    "codemagic.yaml",
    "scripts/pre-push",
}


def _load_desktop_flow_lint_inputs() -> frozenset[str]:
    """Load the lint's own source inventory without importing PyYAML."""
    path = REPO_ROOT / "desktop/macos/scripts/desktop_flow_contract.py"
    spec = importlib.util.spec_from_file_location("desktop_flow_contract", path)
    if spec is None or spec.loader is None:  # pragma: no cover - repository corruption
        raise RuntimeError(f"cannot load desktop flow contract from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return frozenset(module.FLOW_LINT_INPUTS)


DESKTOP_FLOW_LINT_INPUTS = _load_desktop_flow_lint_inputs()


def _load_desktop_release_pathspecs() -> tuple[str, ...]:
    """Load the planner's releasable pathspecs so exact-SHA CI stays aligned."""
    path = REPO_ROOT / ".github/scripts/plan-desktop-release.py"
    spec = importlib.util.spec_from_file_location("plan_desktop_release_for_ci", path)
    if spec is None or spec.loader is None:  # pragma: no cover - repository corruption
        raise RuntimeError(f"cannot load desktop release planner from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(module.DESKTOP_RELEASE_PATHS)


DESKTOP_RELEASE_PATHSPECS = _load_desktop_release_pathspecs()


def _default_read_text(path: str) -> str | None:
    try:
        return (REPO_ROOT / path).read_text(encoding="utf-8")
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
        return None


def read_text_at_revision(revision: str, root: Path = REPO_ROOT) -> Callable[[str], str | None]:
    """Return a stdlib-only reader for paths as they existed at *revision*."""

    def read(path: str) -> str | None:
        result = subprocess.run(
            ["git", "show", f"{revision}:{path}"],
            cwd=root,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            return None
        try:
            return result.stdout.decode("utf-8")
        except UnicodeDecodeError:
            return None

    return read


def _is_sparse_checkout(root: Path) -> bool:
    result = subprocess.run(
        ["git", "config", "--bool", "core.sparseCheckout"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() == "true"


def current_text_reader(root: Path = REPO_ROOT) -> Callable[[str], str | None]:
    """Read changed files as committed at HEAD when the worktree is sparse.

    CI detect jobs check out only the scripts they run (SCA-6656), so a changed
    app file is absent from the worktree. Reading it from HEAD keeps content
    classification identical to a full checkout; a missing worktree file must
    not read as "deleted".
    """
    if _is_sparse_checkout(root):
        return read_text_at_revision("HEAD", root)
    return _default_read_text


def _is_generated_dart(path: str) -> bool:
    return path.endswith((".g.dart", ".gen.dart", ".freezed.dart")) or path.startswith("app/lib/l10n/app_localizations")


def _contains_codegen_marker(source: str | None) -> bool:
    return source is not None and any(marker in source for marker in CODEGEN_MARKERS)


def _is_codegen_input(
    path: str,
    read_text: Callable[[str], str | None],
    read_base_text: Callable[[str], str | None],
) -> bool:
    if path in CODEGEN_CONFIG_INPUTS or path.startswith("app/assets/"):
        return True
    if not path.startswith("app/lib/") or not path.endswith(".dart") or _is_generated_dart(path):
        return False

    source = read_text(path)
    base_source = read_base_text(path)
    # A deleted library or a removed final generator marker has no post-change
    # annotation to inspect. The base revision is the ownership proof.
    return (
        source is None
        or base_source is None
        or _contains_codegen_marker(source)
        or _contains_codegen_marker(base_source)
    )


def _is_app_l10n_input(path: str) -> bool:
    return (path.startswith("app/lib/l10n/") and path.endswith(".arb")) or path == "app/l10n.yaml"


def _defines_flutter_generation(
    path: str,
    read_text: Callable[[str], str | None],
    read_base_text: Callable[[str], str | None],
) -> bool:
    # Routing metadata cannot make a committed generated file stale, but the
    # files that define the regeneration commands or forward their outputs can:
    # they must keep waking the regeneration lanes they own.
    if path == MOBILE_WORKFLOW:
        return True
    if not path.startswith(FLUTTER_GENERATION_DEFINITION_PREFIXES):
        return False
    source = read_text(path)
    base_source = read_base_text(path)
    if source is None or base_source is None:
        return True

    # detect-changes also routes web/admin, backend, and other unrelated work.
    # Only edits to its Dart/ARB change classification can affect Flutter
    # generated-output selection; an admin path-filter edit must not run l10n.
    flutter_routing_lines = re.compile(r"\b(?:has_dart|has_arb)\b")
    current = tuple(line.strip() for line in source.splitlines() if flutter_routing_lines.search(line))
    base = tuple(line.strip() for line in base_source.splitlines() if flutter_routing_lines.search(line))
    return current != base


ARM64_CHECK_INPUTS = {
    "app/scripts/check_arm64_bundle.py",
    "app/scripts/arm64_dispatch.json",
    "app/scripts/test_arm64_bundle.py",
}


def _is_app_compile_smoke_input(path: str) -> bool:
    if path.startswith("app/lib/l10n/app_") and (path.endswith(".arb") or path.endswith(".dart")):
        return False
    return path.startswith(
        (
            "app/lib/",
            "app/android/",
            "app/ios/",
            "app/setup/prebuilt/",
            "app/setup/scripts/",
            "app/config/",
            "app/assets/",
            "app/integration_test/android_fgs_probe/",
        )
    ) or path in {
        "app/pubspec.yaml",
        "app/pubspec.lock",
        "app/build.yaml",
        "app/analysis_options.yaml",
        "app/l10n.yaml",
        "app/flavorizr.yaml",
        "app/scripts/android_emulator.py",
        "app/scripts/android_startup_smoke.py",
        "app/scripts/android_fgs_probe.py",
        *ARM64_CHECK_INPUTS,
    }


def _is_app_android_pr_input(path: str) -> bool:
    """Inputs that can change Android's build graph or native interface on a PR."""
    return path.startswith(
        (
            "app/android/",
            "app/setup/prebuilt/",
            "app/setup/scripts/",
            "app/integration_test/android_fgs_probe/",
            "app/lib/startup/",
            "app/lib/services/wals/",
            "app/lib/services/capture/",
        )
    ) or path in {
        "app/lib/pigeon_interfaces.dart",
        "app/lib/phone_mic_interface.dart",
        "app/lib/main.dart",
        "app/lib/startup_auth.dart",
        "app/lib/startup_firebase.dart",
        "app/lib/startup_routing.dart",
        "app/lib/flavors.dart",
        "app/scripts/android_emulator.py",
        "app/scripts/android_startup_smoke.py",
        "app/scripts/android_fgs_probe.py",
        *ARM64_CHECK_INPUTS,
        "app/pubspec.yaml",
        "app/pubspec.lock",
        "app/build.yaml",
        ".github/workflows/mobile-app-checks.yml",
    }


def _is_app_journeys_pr_input(path: str) -> bool:
    """Journey definitions, their harness, and direct capture/dev-control inputs."""
    return path.startswith(
        (
            "app/integration_test/journeys/",
            "app/test/support/capture/",
            "app/lib/services/dev_controls/",
            "app/lib/services/capture/",
        )
    ) or path in {
        "contracts/session/session-evidence-v1.schema.json",
        "scripts/dev-harness/mobile-verify.sh",
        "scripts/dev-harness/dev_harness/mobile_verify.py",
        ".github/workflows/mobile-app-checks.yml",
    }


IOS_PIGEON_DEFINITIONS = {
    "app/lib/pigeon_interfaces.dart",
    "app/lib/phone_mic_interface.dart",
}


def _is_app_ios_compile_input(path: str) -> bool:
    """Wake the iOS simulator compile on native iOS, Pigeon, pubspec, or this job.

    Generated Pigeon Swift lives under ``app/ios/``, so it is covered by that
    prefix. Ordinary Dart under ``app/lib/`` stays on Android compile smoke.
    Editing this workflow (or detect-changes) must wake the job so a change
    to the compile check actually runs the compile check.
    """
    return (
        path.startswith("app/ios/")
        or path.startswith(".github/actions/detect-changes/")
        or path in IOS_PIGEON_DEFINITIONS
        or path
        in {
            "app/pubspec.yaml",
            "app/pubspec.lock",
            ".github/workflows/mobile-app-checks.yml",
        }
    )


def _is_app_journey_input(path: str) -> bool:
    """Wake the hermetic seeded-journey lane (SCA-490).

    Journey definitions and their support, the C3 replay world, the dev
    controls harness, and non-generated app/lib production Dart (which runs
    the full small suite as its conservative fallback) all select the lane.
    Generated Dart and l10n template files stay owned by the codegen/l10n
    lanes; native Android/iOS trees stay owned by the compile smoke.
    """
    if path.startswith("app/lib/l10n/app_") and (path.endswith(".arb") or path.endswith(".dart")):
        return False
    if _is_generated_dart(path):
        return False
    if path.startswith("app/lib/") and path.endswith(".dart"):
        return True
    return path.startswith(
        ("app/integration_test/journeys/", "app/test/support/capture/", "app/lib/services/dev_controls/")
    ) or path in {
        "contracts/session/session-evidence-v1.schema.json",
        "scripts/dev-harness/mobile-verify.sh",
        "scripts/dev-harness/dev_harness/mobile_verify.py",
    }


def _matches_desktop_release_pathspec(path: str, pathspec: str) -> bool:
    """Match a changed file against one planner git pathspec."""
    if path == pathspec:
        return True
    # Planner directory pathspecs (for example desktop/macos) have no suffix.
    if Path(pathspec).suffix:
        return False
    prefix = pathspec.rstrip("/") + "/"
    return path.startswith(prefix)


def _is_releasable_desktop_path(path: str) -> bool:
    if path.startswith("desktop/macos/changelog/"):
        return False
    if path in {"desktop/macos/CHANGELOG.json", "desktop/macos/AGENTS.md"}:
        return False
    return any(_matches_desktop_release_pathspec(path, pathspec) for pathspec in DESKTOP_RELEASE_PATHSPECS)


def _is_generated_desktop_swift_client(path: str) -> bool:
    return path.startswith("desktop/macos/Desktop/Sources/Generated/") and path.endswith(".generated.swift")


def _is_desktop_swift_test_input(path: str) -> bool:
    return (
        path in DESKTOP_SWIFT_TEST_INPUTS
        or (
            path.startswith(("desktop/macos/Desktop/Sources/", "desktop/macos/Desktop/Tests/"))
            and path.endswith(".swift")
        )
        or (path.startswith("desktop/macos/tests/") and path.endswith(".sh"))
    )


def _is_desktop_release_test_input(path: str) -> bool:
    # Own the whole package tree, including native targets/resources and future
    # target directories; a new target must not need a second selector edit.
    return path in DESKTOP_SWIFT_TEST_INPUTS or path.startswith("desktop/macos/Desktop/")


def _is_desktop_notification_input(path: str) -> bool:
    return (
        path in DESKTOP_NOTIFICATION_REGRESSION_INPUTS
        or (path.startswith("desktop/macos/Desktop/Sources/") and path.endswith(".swift") and "Notification" in path)
        or (path.startswith("desktop/macos/Desktop/Tests/") and path.endswith(".swift") and "Notification" in path)
    )


def _is_desktop_release_pr_input(path: str) -> bool:
    if path in DESKTOP_RELEASE_PR_INPUTS or _is_desktop_notification_input(path):
        return True
    if not path.startswith("desktop/macos/"):
        return False
    if path.endswith((".entitlements", ".xcconfig", ".pbxproj")) or Path(path).name == "Info.plist":
        return True
    return path.startswith("desktop/macos/scripts/") and (
        any(marker in Path(path).name for marker in DESKTOP_RELEASE_SCRIPT_MARKERS)
        or Path(path).name == "embed-app-intents-metadata.sh"
    )


def _is_desktop_agent_runtime_input(path: str) -> bool:
    return path in DESKTOP_AGENT_RUNTIME_INPUTS or path.startswith(
        ("desktop/macos/agent/", "desktop/macos/pi-mono-extension/")
    )


@dataclass(frozen=True)
class ImpactPlan:
    """Selected phase IDs in stable display order."""

    phases: frozenset[str]

    def includes(self, phase: str) -> bool:
        return phase in self.phases

    def ordered(self) -> list[str]:
        return [phase for phase in PHASE_ORDER if phase in self.phases]


def resolve_impact(
    paths: Iterable[str],
    *,
    read_text: Callable[[str], str | None] = _default_read_text,
    read_base_text: Callable[[str], str | None] | None = None,
    event: str = "local",
) -> ImpactPlan:
    """Resolve component and expensive CI phases for a changed path set."""
    # Callers that only need the current-tree behavior (for example a focused
    # unit fixture) can omit the base reader. Diff callers pass one so deleted
    # inputs and marker removals remain conservative.
    read_base_text = read_base_text or read_text
    selected: set[str] = set()
    normalized_paths = [raw_path.strip() for raw_path in paths if raw_path.strip()]
    shared_routing = any(
        path in SHARED_ROUTING_INPUTS or path.startswith(".github/actions/detect-changes/") for path in normalized_paths
    )
    desktop_routing = shared_routing or not DESKTOP_ROUTING_INPUTS.isdisjoint(normalized_paths)
    mobile_routing = shared_routing or not MOBILE_ROUTING_INPUTS.isdisjoint(normalized_paths)
    if event not in PR_LIKE_EVENTS:
        # Preserve full main, nightly, manual and local routing evidence.
        desktop_routing = mobile_routing = desktop_routing or mobile_routing

    desktop_paths = [path for path in normalized_paths if path.startswith("desktop/macos/")]
    # Selection edits must exercise the existing full lane too.
    generated_only_pr = (
        event in PR_LIKE_EVENTS
        and bool(desktop_paths)
        and not desktop_routing
        and all(_is_generated_desktop_swift_client(path) for path in desktop_paths)
    )

    for path in normalized_paths:
        if _is_app_android_pr_input(path):
            selected.add("app-android-pr")
        if _is_app_journeys_pr_input(path):
            selected.add("app-journeys-pr")
        # The hermetic journey lane owns inputs beyond app/ (the evidence
        # contract and the verify entrypoint), so it is resolved per path
        # before the component blocks.
        if _is_app_journey_input(path):
            selected.add("app-journeys-hermetic")
        # These files have their own documentation and release checks. Keep a
        # conservative fallback for unknown app inputs, including changelog tools.
        if event in PR_LIKE_EVENTS and (
            path in {"app/AGENTS.md", "app/README.md", "app/changelog/README.md"}
            or re.fullmatch(r"app/changelog/(?:unreleased|releases)/[^/]+\.json", path)
        ):
            continue
        if path.startswith("app/"):
            # Unknown paths within a component remain conservative: they wake
            # its normal analyzer/test lane rather than silently doing nothing.
            selected.update({"app-ci-only", "app-analysis-tests"})
            if _is_app_compile_smoke_input(path):
                selected.add("app-compile-smoke")
            if _is_app_ios_compile_input(path):
                selected.add("app-ios-compile")
            if path.endswith(".dart") and not _is_generated_dart(path):
                selected.add("app-dart-format")
            if _is_app_l10n_input(path):
                selected.add("flutter-l10n")
            if _is_codegen_input(path, read_text, read_base_text):
                selected.add("flutter-codegen")

        if path.startswith("desktop/macos/"):
            if _is_releasable_desktop_path(path):
                selected.add("desktop-ci-only")
            if _is_desktop_swift_test_input(path):
                selected.add("desktop-swift-tests")
            # The full main/health lane compiles the complete release test
            # target. PRs reserve that build for release-specific inputs.
            if (
                not generated_only_pr
                and _is_desktop_release_test_input(path)
                and (event not in PR_LIKE_EVENTS or _is_desktop_release_pr_input(path))
            ):
                selected.add("desktop-swift-release-test-compile")
            if not generated_only_pr and _is_desktop_notification_input(path):
                selected.add("desktop-swift-notification-release-regression")
            if _is_desktop_agent_runtime_input(path):
                selected.add("desktop-agent-runtime")
            if path.startswith("desktop/macos/e2e/") or path in DESKTOP_FLOW_LINT_INPUTS:
                selected.add("desktop-flow-lint")

        if path in WINDOWS_KGWORKER_NATIVE_CLOSURE_INPUTS:
            selected.add("windows-kgworker-native-closure")

    if any(_defines_flutter_generation(path, read_text, read_base_text) for path in normalized_paths):
        selected.update({"flutter-codegen", "flutter-l10n"})

    if mobile_routing:
        # The selector is the boundary. A change to it conservatively wakes each
        # component lane it can influence. It deliberately excludes the
        # generated-artifact regeneration lanes (flutter-codegen, flutter-l10n):
        # editing routing metadata cannot make a committed generated file stale,
        # and waking build_runner from a manifest-only diff costs ~17 minutes at
        # push time. Those lanes stay owned by their real generator inputs.
        selected.update(
            {
                "app-ci-only",
                "app-analysis-tests",
                "app-journeys-hermetic",
                "app-journeys-pr",
                "app-compile-smoke",
                "app-android-pr",
                "app-ios-compile",
            }
        )
    if desktop_routing:
        selected.update({"desktop-ci-only", "desktop-flow-lint", "desktop-swift-tests"})
        if event not in PR_LIKE_EVENTS or ".github/workflows/desktop-swift-ci.yml" in normalized_paths:
            selected.add("desktop-swift-release-test-compile")

    if event in FULL_DESKTOP_HEALTH_EVENTS:
        # Manual dispatch is the exact-SHA recovery hatch and the scheduled run
        # is the default-branch health pulse. Both must exercise debug tests and
        # release compilation even when HEAD's final diff is backend/docs only.
        selected.update(
            {
                "desktop-ci-only",
                "desktop-swift-tests",
                "desktop-swift-release-compile",
                "desktop-swift-release-test-compile",
            }
        )

    releasable_desktop = any(_is_releasable_desktop_path(path) for path in normalized_paths) or desktop_routing
    release_pr_input = any(
        _is_desktop_release_pr_input(path) and not (generated_only_pr and _is_generated_desktop_swift_client(path))
        for path in normalized_paths
    )
    if releasable_desktop:
        selected.add("desktop-ci-only")
    # Ordinary source/test PRs use the debug lane; release settings, packaging,
    # package manifests, notification regression inputs, and this workflow
    # retain the release compile on PRs. Main keeps full release evidence.
    if event in PR_LIKE_EVENTS and release_pr_input:
        selected.add("desktop-swift-release-compile")
    if event == "push" and releasable_desktop:
        selected.add("desktop-swift-release-compile")

    if generated_only_pr:
        # Wire shapes still compile against every app and test consumer, but
        # never wake suite execution (even if a DTO name contains Notification).
        selected.discard("desktop-swift-tests")
        selected.add("desktop-swift-test-compile")
    if event in PR_LIKE_EVENTS:
        if any(
            path in DESKTOP_SIRI_ADVISORY_INPUTS
            or path.startswith("desktop/macos/Desktop/Sources/SiriIntegration/")
            for path in normalized_paths
        ):
            selected.add("desktop-siri-advisory")

    return ImpactPlan(frozenset(selected))


def select_checks(
    paths: Iterable[str],
    read_text: Callable[[str], str | None] = _default_read_text,
    read_base_text: Callable[[str], str | None] | None = None,
) -> list[str]:
    """Return the bounded local subset in stable, agent-readable order."""
    plan = resolve_impact(paths, read_text=read_text, read_base_text=read_base_text)
    return [phase for phase in LOCAL_CHECK_ORDER if plan.includes(phase)]


def github_outputs(plan: ImpactPlan) -> dict[str, str]:
    """Map shared phases to the established detect-changes action contract."""
    return {
        "has_app_codegen": str(plan.includes("flutter-codegen")).lower(),
        "has_app_l10n": str(plan.includes("flutter-l10n")).lower(),
        "has_flutter_generated": str(plan.includes("flutter-codegen") or plan.includes("flutter-l10n")).lower(),
        "has_app_compile_smoke": str(plan.includes("app-compile-smoke")).lower(),
        "has_app_android_pr": str(plan.includes("app-android-pr")).lower(),
        "has_app_ios_compile": str(plan.includes("app-ios-compile")).lower(),
        "has_app_dart": str(plan.includes("app-analysis-tests")).lower(),
        "has_app_journeys": str(plan.includes("app-journeys-hermetic")).lower(),
        "has_app_journeys_pr": str(plan.includes("app-journeys-pr")).lower(),
        "has_desktop_agent_runtime": str(plan.includes("desktop-agent-runtime")).lower(),
        "should_run": str(plan.includes("desktop-ci-only")).lower(),
        "should_run_tests": str(plan.includes("desktop-swift-tests")).lower(),
        "should_test_compile": str(plan.includes("desktop-swift-test-compile")).lower(),
        "should_siri_advisory": str(plan.includes("desktop-siri-advisory")).lower(),
        "should_release_compile": str(plan.includes("desktop-swift-release-compile")).lower(),
        "should_release_test_compile": str(plan.includes("desktop-swift-release-test-compile")).lower(),
        "should_notification_release_regression": str(
            plan.includes("desktop-swift-notification-release-regression")
        ).lower(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--changed-files", type=Path, required=True)
    parser.add_argument("--base", help="Optional Git revision used to detect deleted inputs and marker removals.")
    parser.add_argument("--event", choices=ACCEPTED_EVENTS, default="local")
    parser.add_argument("--github-output", type=Path, help="Append established detect-changes outputs to this file.")
    parser.add_argument("--output", choices=("lines", "json"), default="lines")
    args = parser.parse_args()

    try:
        paths = args.changed_files.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        parser.error(f"changed-files list not found: {args.changed_files}")

    plan = resolve_impact(
        paths,
        read_text=current_text_reader(),
        read_base_text=read_text_at_revision(args.base) if args.base else None,
        event=args.event,
    )
    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as output:
            for name, value in github_outputs(plan).items():
                output.write(f"{name}={value}\n")

    if args.output == "json":
        print(json.dumps({"phases": plan.ordered(), "github_outputs": github_outputs(plan)}, sort_keys=True))
    else:
        print("\n".join(plan.ordered()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
