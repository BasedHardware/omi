#!/usr/bin/env python3
"""Static contract for the 2026-10-21 mobile CI infra flake guards.

Infrastructure failures on mobile-app-checks.yml:

* Hosted runner Java drift. Gradle 8.14.2 cannot run on Java 25.
  Pin Java 21 before Flutter setup in each Android Gradle job.
* Android NDK download corruption. Every Gradle-configuring mobile job
  auto-downloaded NDK 28.2 inside Gradle configure with no retry, and a
  truncated dl.google.com response failed the job before any app code ran
  ("Error on ZipFile unknown archive"; runs 39506049904, 39469917718,
  39626150998). The jobs must preinstall the pinned NDK through
  install_android_ndk.py, with the pin keyed once per job as NDK_VERSION
  (build.gradle resolves the same variable), equal to the ndkVersion
  fallback in app/android/app/build.gradle, and cached under one shared key
  with exactly one writer (android-emulator-checks, the only job that runs
  in every event the readers do and is not the compile-smoke wall).
* iOS Compile Check ceiling. The 40-minute timeout sat below the measured
  cold path — 39:25 of real steps plus the ~1 min post-job "Post Setup
  Flutter" cache save (run 39634604539 attempt 1) — cancelling a healthy
  job after every real step passed. 50 is the asserted budget: above that
  cold path with wedge headroom, while the CI budget check counts p50
  (19), not the ceiling.
* Dart Analyze & Tests ceiling. The analyzer ratchet plus the full Flutter
  suite plus the ~1 min far-timezone verification measured 32:48-39:26 on
  healthy 2026-12-02 runs, so the 40-minute cap sat at the observed maximum:
  four PR attempts were cancelled at 40:11-40:30 with "All tests passed!"
  already printed (46847539169 attempt 2), and Mobile Release Eligibility
  reported the healthy suite as failed until a rerun finished under the cap.
  50 is the asserted budget, above the measured path with wedge headroom;
  budget_p50 stays 17.
* PostHog Android SDK drift. posthog_flutter 5.28.0 compiles its Kotlin
  against the PostHog Android 3.x API, but both the plugin and app declared
  the closed range [3.51.0,4.0.0], which Gradle reads as including 4.0.0.
  posthog-android 4.0.0 (core 7.0.0) published 2026-11-20 and removed
  PostHogOnFeatureFlags, RRStyle and getFeatureFlagPayload, so
  :posthog_flutter:compileDebugKotlin failed on main (run 44867593537).
  The root build must force a 3.x release on every project, because the
  plugin resolves its own compile classpath.
* Flutter action ref. subosito/flutter-action deletes and re-creates its moving
  `v2` tag on every release, so a job that resolves actions while the tag is
  gone dies in "Prepare all required actions" with "unable to resolve action
  `subosito/flutter-action@v2`, unable to find version `v2`" before any step
  runs: 2026-12-13 Repo Checks/Formatting and Mobile PR Checks/Dart Analyze &
  Tests on PR 28462 (runs 49169047347 job 151255620999, 49169047549 job
  151256229721) failed on attempt 1 and passed on the same commit's attempt 2,
  minutes after the re-created tag was published. Every use must name a full
  commit SHA, which GitHub resolves without a moving ref.
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

import verify_mobile_release_admission as ADMISSION
from prepare_mobile_patch import RELEASE_TOOLING

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "mobile-app-checks.yml"
BUILD_GRADLE_PATH = REPO_ROOT / "app" / "android" / "app" / "build.gradle"
ROOT_BUILD_GRADLE_PATH = REPO_ROOT / "app" / "android" / "build.gradle"

POSTHOG_ANDROID_FORCE_RE = re.compile(
    r"force\s+'com\.posthog:posthog-android:([0-9][0-9.]*)'"
)
# Closed range: Gradle's `]` is inclusive, so this admits the 4.0.0 major.
POSTHOG_ANDROID_CLOSED_RANGE = "[3.51.0,4.0.0]"

# Jobs whose Gradle configure resolves ndkVersion and therefore must
# preinstall the pinned NDK instead of relying on AGP's unretried download.
NDK_JOBS = ("android-compile-smoke", "android-unit-tests", "android-emulator-checks")
NDK_CACHE_WRITER = "android-emulator-checks"
PR_ANDROID_CLAUSE = (
    " || (needs.changes.outputs.full_ci == 'true' && needs.changes.outputs.has_app_android_pr == 'true')"
)
NDK_CACHE_PATH = "/usr/local/lib/android/sdk/ndk/${{ env.NDK_VERSION }}"
NDK_CACHE_KEY = "${{ runner.os }}-android-ndk-${{ env.NDK_VERSION }}"
NDK_INSTALL_RUN = 'install_android_ndk.py --ndk-version "$NDK_VERSION"'
# Every job that reaches the Gradle wrapper must fetch its distribution first:
# the wrapper has no retry, and the 2026-12-16 504 (Mobile PR Checks run
# 49860479088 attempt 1, job 153651667084) ended a check before any test ran.
GRADLE_WRAPPER_INSTALL_RUN = "python3 .github/scripts/install_gradle_wrapper_distribution.py"
# Steps that make the wrapper install its distribution: a direct `./gradlew`
# call, or Flutter's build, which shells out to `./gradlew` itself.
GRADLE_WRAPPER_INVOCATION_RE = re.compile(r"\./gradlew|flutter build apk")
IOS_COLD_PATH_TIMEOUT_MINUTES = 50
ANALYZE_AND_TEST_TIMEOUT_MINUTES = 65

BUILD_GRADLE_NDK_PIN_RE = re.compile(
    r'ndkVersion\s+System\.getenv\(\)\["NDK_VERSION"\]\s*\?:\s*"([0-9][0-9.]*)"'
)

# subosito/flutter-action moves `v2` by deleting and re-creating the tag, so a
# use that names a version ref can fail at action setup on any repo workflow.
FLUTTER_ACTION_USE_RE = re.compile(r"uses:\s*subosito/flutter-action@([^\s#]+)")
IMMUTABLE_ACTION_SHA_RE = re.compile(r"\A[0-9a-f]{40}\Z")


def load_workflow() -> dict:
    doc = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    # PyYAML (YAML 1.1) parses the bare `on:` key as boolean True.
    if isinstance(doc, dict) and "on" not in doc and True in doc:
        doc["on"] = doc.pop(True)
    return doc


def build_gradle_ndk_pin() -> str:
    match = BUILD_GRADLE_NDK_PIN_RE.search(BUILD_GRADLE_PATH.read_text(encoding="utf-8"))
    if match is None:
        raise AssertionError(
            f"{BUILD_GRADLE_PATH.relative_to(REPO_ROOT)}: ndkVersion fallback pin not found; "
            "update NDK_VERSION in mobile-app-checks.yml and this pattern together"
        )
    return match.group(1)


class MobileCIInfraGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.doc = load_workflow()
        cls.jobs = cls.doc["jobs"]

    def test_mobile_aggregate_runs_on_main_push_and_uses_full_push_diff(self) -> None:
        # SCA-9202: no ruleset requires a mobile check, so the queue no longer
        # runs this workflow; main pushes mint exact-SHA release evidence.
        self.assertNotIn("merge_group", self.doc["on"])
        self.assertEqual(self.doc["on"]["push"], {"branches": "main"})
        action = (REPO_ROOT / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.merge_group.base_sha", action)
        self.assertIn("PUSH_BEFORE_SHA: ${{ github.event.before }}", action)
        self.assertIn("DIFF_BASE=\"$PUSH_BEFORE_SHA\"", action)
        self.assertIn("DIFF_BASE=\"$MERGE_GROUP_BASE_SHA\"", action)
        self.assertIn('DIFF_SPEC="$DIFF_BASE..HEAD"', action)
        self.assertIn('FILES=$(scripts/changed-files "$DIFF_SPEC")', action)
        self.assertEqual(
            self.jobs["mobile-release-eligibility"]["if"],
            "${{ always() && (github.event_name != 'pull_request' || !cancelled()) }}",
        )

    def test_merge_group_work_self_scopes_and_release_gate_fails_closed(self) -> None:
        variant_to_pr = {
            "generated-files-merge-group": "generated-files",
            "analyze-and-test-merge-group": "analyze-and-test",
            "journeys-hermetic-merge-group": "journeys-hermetic",
            "android-compile-smoke-merge-group": "android-compile-smoke",
            "android-unit-tests-merge-group": "android-unit-tests",
            "android-emulator-checks-merge-group": "android-emulator-checks",
            "ios-compile-check-merge-group": "ios-compile-check",
        }
        # Each lane's own detect-changes selector names the run_* output that
        # merge-group-scope publishes for it.
        lane_of_variant = {}
        for variant in variant_to_pr:
            scope_step = next(step for step in self.jobs[variant]["steps"] if step.get("id") == "merge_group_scope")
            lane_of_variant[variant] = "run_" + scope_step["with"]["selector"]
        self.assertEqual(
            set(lane_of_variant.values()),
            {"run_generated", "run_dart", "run_journeys", "run_android", "run_ios"},
        )
        for variant, pr_job in variant_to_pr.items():
            with self.subTest(job=variant):
                job = self.jobs[variant]
                lane = lane_of_variant[variant]
                # Skipped only on an explicit `false` from merge-group-scope; an
                # empty output (the probe failed) still runs the lane.
                self.assertEqual(
                    job["if"],
                    "${{ github.event_name == 'merge_group' && !cancelled() && "
                    f"needs.merge-group-scope.outputs.{lane} != 'false' }}}}",
                )
                self.assertEqual(job["needs"], "merge-group-scope")
                checkout = next(i for i, step in enumerate(job["steps"]) if step.get("uses") == "actions/checkout@v7")
                scope = next(i for i, step in enumerate(job["steps"]) if step.get("id") == "merge_group_scope")
                self.assertEqual(job["steps"][scope]["uses"], "./.github/actions/detect-changes")
                self.assertIn("selector", job["steps"][scope]["with"])
                self.assertEqual(scope, checkout + 1)
                self.assertIs(job["steps"][scope].get("continue-on-error"), True)
                self.assertTrue(all("selected != 'false'" in str(step.get("if", "")) for step in job["steps"][scope + 1:] if "selected" in str(step.get("if", ""))))
                self.assertEqual(self.jobs[pr_job]["needs"], "changes")
                self.assertIn("github.event_name != 'merge_group'", self.jobs[pr_job]["if"])

        probe = self.jobs["merge-group-scope"]
        self.assertEqual(probe["if"], "github.event_name == 'merge_group'")
        self.assertNotIn("needs", probe)
        probe_scope = next(step for step in probe["steps"] if step.get("id") == "scope")
        self.assertEqual(probe_scope["uses"], "./.github/actions/detect-changes")
        self.assertIs(probe_scope.get("continue-on-error"), True)
        for lane in set(lane_of_variant.values()):
            # Published only when detection succeeded; otherwise empty, so the
            # lane runs and self-scopes.
            self.assertEqual(
                probe["outputs"][lane],
                "${{ steps.scope.outcome == 'success' && steps.scope.outputs.diff_base != '' && "
                f"steps.scope.outputs.{lane} || '' }}}}",
            )
        base_fetch = next(step for step in probe["steps"] if step.get("name") == "Fetch merge-group base commit")
        self.assertIn("--depth=1", base_fetch["run"])
        self.assertLess(probe["steps"].index(base_fetch), probe["steps"].index(probe_scope))

        gate = self.jobs["mobile-release-eligibility"]
        self.assertTrue(set(variant_to_pr) | {"merge-group-scope"} <= set(gate["needs"]))
        source = (REPO_ROOT / ".github/workflows/mobile-app-checks.yml").read_text(encoding="utf-8")
        gate_source = source.split("  mobile-release-eligibility:\n", 1)[1].split("  post-merge-failure-issues:\n", 1)[0]
        self.assertIn('if [[ "$CHANGES_RESULT" != skipped ]]', gate_source)
        self.assertIn('if [[ "$lane_selected" == false ]]', gate_source)
        self.assertIn('if [[ "$result" != skipped ]]', gate_source)
        self.assertIn('if [[ "$scope_ready" != true ]]', gate_source)
        self.assertIn('if [[ "$selected" != true && "$selected" != false ]]', gate_source)
        self.assertIn('if [[ "$result" != success ]]', gate_source)

        scope_action = yaml.safe_load(
            (REPO_ROOT / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
        )
        selection = next(step for step in scope_action["runs"]["steps"] if step.get("id") == "selection")
        self.assertIn('echo "Merge-group CI tier is unknown', selection["run"])
        self.assertIn('echo "selected=$selected"', selection["run"])
        self.assertIn("exit 1", selection["run"])

        dart_steps = self.jobs["analyze-and-test-merge-group"]["steps"]
        wal_receipt_test = next(step for step in dart_steps if step["name"] == "Exercise live WAL receipt kill switch")
        self.assertEqual(
            wal_receipt_test.get("if"),
            "${{ github.event_name != 'merge_group' || steps.merge_group_scope.outputs.selected != 'false' }}",
        )

        ios_steps = self.jobs["ios-compile-check-merge-group"]["steps"]
        fetch_index = next(i for i, step in enumerate(ios_steps) if step.get("name") == "Fetch iOS manifest base history")
        manifest_index = next(
            i for i, step in enumerate(ios_steps) if step.get("name") == "Run macOS-scoped iOS manifest checks"
        )
        self.assertLess(fetch_index, manifest_index)
        self.assertIn("steps.merge_group_scope.outputs.selected != 'false'", ios_steps[fetch_index]["if"])
        self.assertIn("git fetch --unshallow --filter=blob:none", ios_steps[fetch_index]["run"])

    def test_mobile_merge_group_scope_resolves_from_a_depth_one_checkout(self) -> None:
        def git(cwd: Path, *args: str) -> str:
            return subprocess.check_output(["git", "-C", str(cwd), *args], text=True).strip()

        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            source = temp / "source"
            source.mkdir()
            git(source, "init", "-b", "main")
            identity = ("-c", "user.name=Mobile Scope Test", "-c", "user.email=mobile-scope@example.invalid")

            # Keep the real predictor inside the fixture repository. Its base
            # reader uses `git show`; running it from REPO_ROOT would ask a
            # partial clone to fetch this fixture's synthetic base SHA.
            for relative in (
                "scripts/changed-files",
                "scripts/pre_push_ci_prediction.py",
                ".github/scripts/plan-desktop-release.py",
                "desktop/macos/scripts/desktop_flow_contract.py",
            ):
                destination = source / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO_ROOT / relative, destination)
            (source / "scripts/changed-files").chmod(0o755)
            git(source, "add", ".")

            git(source, *identity, "commit", "--allow-empty", "-m", "base")
            base_sha = git(source, "rev-parse", "HEAD")
            git(source, "checkout", "-b", "change")
            changed = source / "app/lib/probe.dart"
            changed.parent.mkdir(parents=True)
            changed.write_text("void probe() {}\n", encoding="utf-8")
            git(source, "add", ".")
            git(source, *identity, "commit", "-m", "app change")
            git(source, "checkout", "-b", "merge", base_sha)
            git(source, *identity, "merge", "--no-ff", "change", "-m", "merge group")

            checkout = temp / "checkout"
            subprocess.run(
                ["git", "clone", "--no-local", "--depth=1", "--branch=merge", str(source), str(checkout)],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(git(checkout, "rev-parse", "--is-shallow-repository"), "true")

            detect_action = yaml.safe_load(
                (REPO_ROOT / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
            )
            detect = next(
                step["run"]
                for step in detect_action["runs"]["steps"]
                if step["name"] == "Get changed files"
            )
            selection = next(
                step["run"]
                for step in detect_action["runs"]["steps"]
                if step.get("id") == "selection"
            )
            output = temp / "github-output"
            env = dict(
                os.environ,
                EVENT_NAME="merge_group",
                MERGE_GROUP_BASE_SHA=base_sha,
                GITHUB_OUTPUT=str(output),
            )
            detect = detect.replace("${{ github.event_name }}", "merge_group")
            subprocess.run(["bash", "-e", "-c", detect], cwd=checkout, env=env, check=True, timeout=15)
            self.assertEqual(git(checkout, "rev-parse", "--is-shallow-repository"), "true")

            detected = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
            self.assertEqual(detected["diff_base"], base_sha)
            self.assertEqual(detected["has_app_dart"], "true")
            env.update(
                FULL_CI="true",
                HAS_FLUTTER_GENERATED=detected["has_flutter_generated"],
                HAS_APP_DART=detected["has_app_dart"],
                HAS_APP_JOURNEYS=detected["has_app_journeys_pr"],
                HAS_APP_ANDROID=detected["has_app_android_pr"],
                HAS_APP_IOS=detected["has_app_ios_compile"],
                SELECTOR="dart",
            )
            subprocess.run(["bash", "-e", "-c", selection], cwd=checkout, env=env, check=True, timeout=15)
            self.assertIn("selected=true", output.read_text(encoding="utf-8").splitlines())

    def test_gradle_jobs_pin_java_before_flutter_setup(self) -> None:
        for job_id in NDK_JOBS:
            with self.subTest(job=job_id):
                steps = self.jobs[job_id]["steps"]
                actions = [step.get("uses", "").split("@")[0] for step in steps]
                self.assertEqual(actions.count("actions/setup-java"), 1)
                java_index = actions.index("actions/setup-java")
                self.assertEqual(str(steps[java_index]["with"]["java-version"]), "21")
                self.assertLess(java_index, actions.index("subosito/flutter-action"))

    def test_every_flutter_action_use_is_pinned_to_a_commit_sha(self) -> None:
        # Resolving `v2` needs a live tag lookup in "Prepare all required
        # actions"; the moving tag is absent for a moment on each release and
        # the job fails before any step runs. A commit SHA needs no ref lookup.
        uses: dict[Path, set[str]] = {}
        workflows = REPO_ROOT / ".github" / "workflows"
        for path in sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")]):
            refs = FLUTTER_ACTION_USE_RE.findall(path.read_text(encoding="utf-8"))
            if refs:
                uses[path.relative_to(REPO_ROOT)] = set(refs)
        self.assertTrue(uses, "no subosito/flutter-action use found; this guard would cover nothing")
        for path, refs in uses.items():
            with self.subTest(workflow=str(path)):
                for ref in sorted(refs):
                    self.assertRegex(
                        ref,
                        IMMUTABLE_ACTION_SHA_RE,
                        f"{path}: subosito/flutter-action@{ref} must be a full commit SHA "
                        "(for example the commit a v2.x.y release tag points at), because the "
                        "moving v2 tag is briefly unresolvable on every flutter-action release "
                        "and the job fails before its first step",
                    )

    def test_ndk_pin_matches_build_gradle_fallback(self) -> None:
        expected = build_gradle_ndk_pin()
        for job_id in NDK_JOBS:
            with self.subTest(job=job_id):
                version = self.jobs[job_id].get("env", {}).get("NDK_VERSION")
                self.assertEqual(
                    expected,
                    version,
                    f"{job_id}: NDK_VERSION must equal app/android/app/build.gradle's "
                    "ndkVersion fallback; AGP would otherwise download a second NDK "
                    "inside Gradle configure despite the preinstall",
                )

    def test_gradle_jobs_preinstall_the_pinned_ndk(self) -> None:
        for job_id in NDK_JOBS:
            with self.subTest(job=job_id):
                steps = self.jobs[job_id]["steps"]
                cache_steps = [
                    step
                    for step in steps
                    if step.get("uses", "").split("@")[0] in ("actions/cache", "actions/cache/restore")
                    and step.get("with", {}).get("path") == NDK_CACHE_PATH
                ]
                self.assertEqual(
                    1,
                    len(cache_steps),
                    f"{job_id}: expected exactly one NDK cache step with path {NDK_CACHE_PATH}",
                )
                self.assertEqual(NDK_CACHE_KEY, cache_steps[0]["with"].get("key"), f"{job_id}: NDK cache key changed")
                install_steps = [
                    step for step in steps if NDK_INSTALL_RUN in str(step.get("run", ""))
                ]
                self.assertEqual(
                    1,
                    len(install_steps),
                    f"{job_id}: must preinstall the NDK via `python3 {NDK_INSTALL_RUN}` so a "
                    "corrupt download is purged and retried instead of failing Gradle configure",
                )

    def test_gradle_wrapper_distribution_is_fetched_before_gradle_runs(self) -> None:
        def invokes_wrapper(step: dict) -> bool:
            for line in str(step.get("run", "")).splitlines():
                # `flutter build apk --config-only` only writes gradlew,
                # gradle-wrapper.jar and local.properties; the wrapper's own
                # distribution fetch first happens in a step that builds. The
                # 2026-12-16 incident log shows the download inside
                # `./gradlew :app:testDevDebugUnitTest`, none before it.
                if "--config-only" in line:
                    continue
                if GRADLE_WRAPPER_INVOCATION_RE.search(line):
                    return True
            return False

        invoking = [
            job_id
            for job_id, job in self.jobs.items()
            if any(invokes_wrapper(step) for step in job.get("steps") or [])
        ]
        self.assertTrue(invoking, "no job invokes the Gradle wrapper; this guard would cover nothing")
        self.assertTrue(
            set(NDK_JOBS) <= set(invoking),
            f"Android Gradle jobs stopped invoking the wrapper: {sorted(set(NDK_JOBS) - set(invoking))}",
        )
        for job_id in invoking:
            with self.subTest(job=job_id):
                steps = self.jobs[job_id]["steps"]
                installs = [
                    index
                    for index, step in enumerate(steps)
                    if str(step.get("run", "")).strip() == GRADLE_WRAPPER_INSTALL_RUN
                ]
                self.assertEqual(
                    1,
                    len(installs),
                    f"{job_id}: must fetch the wrapper distribution via `{GRADLE_WRAPPER_INSTALL_RUN}` "
                    "exactly once; the wrapper's own download has no retry and a single transient "
                    "5xx from the gradle-distributions release ends the check before it runs",
                )
                first_gradle = next(
                    index for index, step in enumerate(steps) if invokes_wrapper(step)
                )
                self.assertLess(
                    installs[0],
                    first_gradle,
                    f"{job_id}: the distribution must be in place before the first Gradle invocation",
                )
                # A tolerated failure here would restore the unretried download
                # inside the check, and retrying the check is not the contract.
                self.assertIsNot(
                    True,
                    steps[installs[0]].get("continue-on-error"),
                    f"{job_id}: the distribution fetch is never optional",
                )
        # The merge-group variants share the same anchored step list, so a PR-lane
        # regression cannot leave an unguarded merge-queue lane behind.
        for pr_job, variant in (
            ("android-compile-smoke", "android-compile-smoke-merge-group"),
            ("android-unit-tests", "android-unit-tests-merge-group"),
            ("android-emulator-checks", "android-emulator-checks-merge-group"),
        ):
            with self.subTest(anchor=variant):
                self.assertIs(
                    self.jobs[pr_job]["steps"],
                    self.jobs[variant]["steps"],
                    f"{variant}: its steps must stay the anchored {pr_job} list, or it loses the "
                    "wrapper-distribution fetch",
                )

    def test_exactly_one_ndk_cache_writer_and_it_covers_every_reader_event(self) -> None:
        for job_id in NDK_JOBS:
            with self.subTest(job=job_id):
                ndk_cache_uses = [
                    step["uses"]
                    for step in self.jobs[job_id]["steps"]
                    if step.get("with", {}).get("path") == NDK_CACHE_PATH
                ]
                self.assertEqual(1, len(ndk_cache_uses), f"{job_id}: expected exactly one NDK cache step")
                expected = (
                    "actions/cache@v6" if job_id == NDK_CACHE_WRITER else "actions/cache/restore@v6"
                )
                self.assertEqual(
                    expected,
                    ndk_cache_uses[0],
                    f"{job_id}: only {NDK_CACHE_WRITER} may save the NDK cache (restore-only "
                    "elsewhere keeps post-job saves off the compile-smoke wall); a second "
                    "writer also races the shared key",
                )
        def selected_events(job_id):
            condition = str(self.jobs[job_id]["if"])
            prefix = "!cancelled() && needs.changes.result == 'success' && ("
            self.assertTrue(condition.startswith(prefix) and condition.endswith(")"), job_id)
            selected = condition[len(prefix):-1]
            group_guard = "github.event_name != 'merge_group' && ("
            if selected.startswith(group_guard):
                self.assertTrue(selected.endswith(")"), job_id)
                selected = selected[len(group_guard):-1]
            return selected

        writer_condition = selected_events(NDK_CACHE_WRITER)
        manual = "github.event_name == 'workflow_dispatch'"

        def without_manual(condition):
            if condition.startswith(manual + " || "):
                non_manual = condition.removeprefix(manual + " || ")
            else:
                non_manual = condition.replace(" || " + manual, "")
            # Workflow expressions may retain an extra pair around a lone
            # push-event term after merge_group and workflow_dispatch are
            # removed from the reader selector.
            return non_manual.replace("((github.event_name == 'push') &&", "(github.event_name == 'push' &&")

        for job_id in NDK_JOBS:
            if job_id == NDK_CACHE_WRITER:
                continue
            with self.subTest(reader=job_id):
                reader_condition = selected_events(job_id)
                # Manual re-mint always runs the writer. For the other events,
                # readers and the writer must use the same path selectors.
                self.assertTrue(writer_condition.startswith(manual + " || "))
                # Android Compile Smoke is the exception on pull requests: it
                # does not run there (SCA-9202), so it only lacks that clause.
                expected = without_manual(writer_condition)
                if job_id == "android-compile-smoke":
                    self.assertTrue(expected.endswith(PR_ANDROID_CLAUSE))
                    expected = expected.removesuffix(PR_ANDROID_CLAUSE)
                self.assertEqual(
                    without_manual(reader_condition),
                    expected,
                    f"{job_id}: its non-manual selectors differ from {NDK_CACHE_WRITER}'s",
                )

    def test_ios_compile_timeout_covers_the_measured_cold_path(self) -> None:
        timeout = self.jobs["ios-compile-check"]["timeout-minutes"]
        self.assertEqual(
            IOS_COLD_PATH_TIMEOUT_MINUTES,
            timeout,
            "iOS Compile Check's ceiling must stay above the measured cold path (39:25 real "
            "steps + ~1 min post-job cache save, run 39634604539 attempt 1) or a healthy "
            "cold job is cancelled after every real step passes; re-measure before changing",
        )

    def test_analyze_and_test_timeout_covers_the_measured_ceiling(self) -> None:
        for job in ("analyze-and-test", "analyze-and-test-merge-group"):
            timeout = self.jobs[job]["timeout-minutes"]
            self.assertEqual(
                ANALYZE_AND_TEST_TIMEOUT_MINUTES,
                timeout,
                "Dart Analyze & Tests' ceiling must stay above the measured path "
                "(34:39-49:39 whole job on 2026-12-19 main runs 50502156136, "
                "50494013606, 50506687855, 50494780449 and 50507302246; the "
                "50-minute cap cancelled PR #29292 attempt 1 at 50:14 with 14666 "
                "of 14679 tests run and none hung), or a healthy suite is reported "
                "as failed by Mobile Release Eligibility until a rerun comes in "
                "under the cap; re-measure before changing",
            )

    def test_posthog_android_sdk_is_forced_below_4(self) -> None:
        root_gradle = ROOT_BUILD_GRADLE_PATH.read_text(encoding="utf-8")
        match = POSTHOG_ANDROID_FORCE_RE.search(root_gradle)
        self.assertIsNotNone(
            match,
            "app/android/build.gradle must force com.posthog:posthog-android to a 3.x "
            "release: posthog_flutter 5.28.0 compiles against the 3.x API, and the "
            "plugin's own [3.51.0,4.0.0] range admits 4.0.0 (run 44867593537)",
        )
        self.assertEqual(
            "3",
            match.group(1).split(".")[0],
            "posthog-android 4.0.0 (core 7.0.0) removed PostHogOnFeatureFlags, RRStyle "
            "and getFeatureFlagPayload, which posthog_flutter 5.28.0 imports",
        )
        for path in (ROOT_BUILD_GRADLE_PATH, BUILD_GRADLE_PATH):
            code = "\n".join(
                line
                for line in path.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("//")
            )
            self.assertNotIn(
                POSTHOG_ANDROID_CLOSED_RANGE,
                code,
                f"{path.relative_to(REPO_ROOT)}: the closed range "
                f"{POSTHOG_ANDROID_CLOSED_RANGE} includes 4.0.0; use an exact 3.x pin",
            )


class MobileReleaseWorkflowContractTests(unittest.TestCase):
    """What release admission relies on in the workflow and its aggregate."""

    def test_workflow_publishes_the_documented_aggregate_contract(self) -> None:
        workflow = (REPO_ROOT / ".github/workflows/mobile-app-checks.yml").read_text(encoding="utf-8")
        self.assertIn("name: Mobile Release Eligibility", workflow)
        self.assertIn("if: ${{ always() && (github.event_name != 'pull_request' || !cancelled()) }}", workflow)
        self.assertIn("success|skipped", workflow)
        for job_id in (
            "changes",
            "generated-files",
            "analyze-and-test",
            "journeys-hermetic",
            "android-compile-smoke",
            "android-unit-tests",
            "android-emulator-checks",
            "ios-compile-check",
            "dart-tests-kiritimati",
            "dart-tests-pago-pago",
        ):
            self.assertIn(f"      - {job_id}", workflow)

        parsed = yaml.safe_load(workflow)
        queue_job = parsed["jobs"]["android-emulator-checks-merge-group"]
        self.assertEqual(queue_job["name"], ADMISSION.ANDROID_QUEUE_CHECK_NAME)
        self.assertEqual([step.get("name") for step in queue_job["steps"]].count(ADMISSION.ANDROID_EMULATOR_STEP), 1)
        # OTA candidates retain the base workflow and its trigger contract in test_main_push_ci_economy.py.
        for job_id in (
            "journeys-hermetic",
            "android-compile-smoke",
            "android-unit-tests",
            "dart-tests-kiritimati",
            "dart-tests-pago-pago",
        ):
            with self.subTest(job_id=job_id):
                condition = parsed["jobs"][job_id]["if"]
                self.assertIn("merge_group", condition)
                self.assertIn("workflow_dispatch", condition)
        aggregate_env = parsed["jobs"]["mobile-release-eligibility"]["steps"][0]["env"]
        for key in (
            "JOURNEYS_EXPECTED",
            "ANDROID_COMPILE_EXPECTED",
            "ANDROID_UNIT_EXPECTED",
            "DART_TIMEZONE_EXPECTED",
        ):
            with self.subTest(expected=key):
                self.assertIn("merge_group", aggregate_env[key])
                self.assertIn("workflow_dispatch", aggregate_env[key])
        for job_id in ("dart-tests-kiritimati", "dart-tests-pago-pago"):
            self.assertNotIn("github.event_name == 'push'", parsed["jobs"][job_id]["if"])
        self.assertIn("workflow_dispatch", parsed["jobs"]["android-emulator-checks"]["if"])
        self.assertIn("always()", parsed["jobs"]["mobile-release-eligibility"]["if"])
        self.assertIn("github.event_name == 'schedule'", parsed["jobs"]["post-merge-failure-issues"]["if"])
        self.assertNotIn("github.event_name == 'push'", parsed["jobs"]["post-merge-failure-issues"]["if"])

        detect_changes = (REPO_ROOT / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
        self.assertIn("MERGE_GROUP_BASE_SHA: ${{ github.event.merge_group.base_sha }}", detect_changes)
        self.assertIn('DIFF_BASE="$MERGE_GROUP_BASE_SHA"', detect_changes)
        self.assertIn('DIFF_SPEC="$DIFF_BASE..HEAD"', detect_changes)
        self.assertIn('FILES=$(scripts/changed-files "$DIFF_SPEC")', detect_changes)

    def test_job_selection_matches_what_the_aggregate_requires(self) -> None:
        jobs = yaml.safe_load((REPO_ROOT / ".github/workflows/mobile-app-checks.yml").read_text())["jobs"]
        expected = jobs["mobile-release-eligibility"]["steps"][0]["env"]

        def selected(condition: str, event: str, nightly: str = "", ref: str = "refs/heads/main") -> bool:
            # Every path selector is true: an app change that owns all the lanes.
            text = re.sub(r"needs\.changes\.outputs\.\w+", "'true'", condition.removeprefix("${{").removesuffix("}}"))
            for name, value in (
                ("needs.changes.result", "success"),
                ("inputs.nightly_main_sha", nightly),
                ("github.event_name", event),
                ("github.ref", ref),
            ):
                text = text.replace(name, repr(value))
            text = text.replace("!cancelled()", "True").replace("!startsWith(", "not startsWith(")
            text = text.replace("&&", " and ").replace("||", " or ")
            # A leftover name raises, so an unknown term fails the test.
            return bool(eval(" ".join(text.split()), {"__builtins__": {}, "startsWith": str.startswith}))

        everywhere = {"pull_request", "push", "schedule", "workflow_dispatch", "nightly"}
        lanes = {
            "android-compile-smoke": ("ANDROID_COMPILE_EXPECTED", everywhere - {"pull_request"}),
            "android-unit-tests": ("ANDROID_UNIT_EXPECTED", everywhere),
            "android-emulator-checks": ("EMULATOR_EXPECTED", everywhere),
            "journeys-hermetic": ("JOURNEYS_EXPECTED", everywhere),
            "dart-tests-kiritimati": ("DART_TIMEZONE_EXPECTED", everywhere - {"pull_request", "push"}),
            "dart-tests-pago-pago": ("DART_TIMEZONE_EXPECTED", everywhere - {"pull_request", "push"}),
        }
        for job_id, (key, events) in lanes.items():
            for event in sorted(everywhere):
                with self.subTest(job_id=job_id, event=event):
                    # The nightly workflow calls this one from its own schedule or a manual run.
                    names = ("schedule", "workflow_dispatch") if event == "nightly" else (event,)
                    for name in names:
                        args = (name, "a" * 40 if event == "nightly" else "")
                        self.assertEqual(selected(jobs[job_id]["if"], *args), event in events)
                        self.assertEqual(selected(expected[key], *args), event in events)

        # A manual run on a phone patch branch drops the far-timezone suites and
        # nothing else. Every other manual run, and a nightly call, keep them.
        patch_ref = "refs/heads/release/ota-6152be913da3-3dd19350e9bb"
        others = ("refs/heads/main", "refs/heads/release/ota", "refs/heads/x/release/ota-1", "refs/tags/release/ota-1")
        for job_id, (key, _) in lanes.items():
            for condition in (jobs[job_id]["if"], expected[key]):
                with self.subTest(job_id=job_id, condition=condition):
                    self.assertEqual(
                        selected(condition, "workflow_dispatch", ref=patch_ref), not job_id.startswith("dart-tests-")
                    )
                    self.assertTrue(selected(condition, "workflow_dispatch", "a" * 40, patch_ref))
                    for ref in others:
                        self.assertTrue(selected(condition, "workflow_dispatch", ref=ref), ref)
        self.assertTrue(selected(jobs["analyze-and-test"]["if"], "workflow_dispatch", ref=patch_ref))

    def test_emulator_action_script_cannot_mask_native_failure_with_passing_smoke(self):
        workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/mobile-app-checks.yml").read_text())
        step = next(
            step
            for step in workflow["jobs"]["android-emulator-checks"]["steps"]
            if "android-emulator-runner@" in step.get("uses", "")
        )
        script = step["with"]["script"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python = root / "python3"
            python.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$1" >> "$ACCEPTANCE_CALLS"\ncase "$1" in *android_fgs_probe.py) exit "$NATIVE_EXIT";; *) exit "$SMOKE_EXIT";; esac\n'
            )
            python.chmod(0o755)
            for native, smoke in ((5, 0), (0, 5), (0, 0)):
                calls = root / "calls"
                calls.unlink(missing_ok=True)
                env = dict(
                    os.environ,
                    PATH=str(root) + os.pathsep + os.environ["PATH"],
                    ANDROID_HOME="/fixture/sdk",
                    ACCEPTANCE_CALLS=str(calls),
                    NATIVE_EXIT=str(native),
                    SMOKE_EXIT=str(smoke),
                )
                result = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, native == smoke == 0, result.stderr)
                self.assertEqual(len(calls.read_text().splitlines()), 1 if native else 2)

    def test_selected_emulator_failure_or_skip_blocks_actual_aggregate_script(self) -> None:
        workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/mobile-app-checks.yml").read_text())
        script = workflow["jobs"]["mobile-release-eligibility"]["steps"][0]["run"]
        environment = dict(
            os.environ,
            EVENT_NAME="pull_request",
            CHANGES_RESULT="success",
            FULL_CI="true",
            EMULATOR_EXPECTED="true",
        )
        environment.update(
            GENERATED_EXPECTED="false",
            JOURNEYS_EXPECTED="false",
            ANDROID_COMPILE_EXPECTED="false",
            ANDROID_UNIT_EXPECTED="false",
            IOS_EXPECTED="false",
            DART_TIMEZONE_EXPECTED="false",
        )
        for name in (
            "GENERATED_FILES_RESULT",
            "ANALYZE_AND_TEST_RESULT",
            "JOURNEYS_RESULT",
            "ANDROID_COMPILE_RESULT",
            "ANDROID_UNIT_RESULT",
            "IOS_COMPILE_RESULT",
            "DART_TIMEZONE_KIRITIMATI_RESULT",
            "DART_TIMEZONE_PAGO_PAGO_RESULT",
        ):
            environment[name] = "success"
        environment["DART_TIMEZONE_EXPECTED"] = "false"
        for result in ("failure", "cancelled", "skipped", "", "success"):
            with self.subTest(result=result):
                environment["ANDROID_EMULATOR_RESULT"] = result
                command = subprocess.run(["bash", "-c", script], env=environment, capture_output=True, text=True)
                self.assertEqual(command.returncode == 0, result == "success", command.stderr)
        environment.update(EMULATOR_EXPECTED="false", ANDROID_EMULATOR_RESULT="skipped")
        self.assertEqual(subprocess.run(["bash", "-c", script], env=environment, capture_output=True).returncode, 0)

    def test_selected_mobile_jobs_cannot_be_skipped_or_fail_in_merge_group_aggregate(self):
        workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/mobile-app-checks.yml").read_text())
        script = workflow["jobs"]["mobile-release-eligibility"]["steps"][0]["run"]
        base = dict(
            os.environ,
            CHANGES_RESULT="success",
            FULL_CI="true",
            DART_EXPECTED="false",
            GENERATED_EXPECTED="false",
            JOURNEYS_EXPECTED="false",
            ANDROID_COMPILE_EXPECTED="false",
            ANDROID_UNIT_EXPECTED="false",
            EMULATOR_EXPECTED="false",
            IOS_EXPECTED="false",
            DART_TIMEZONE_EXPECTED="false",
        )
        result_names = (
            "GENERATED_FILES_RESULT",
            "ANALYZE_AND_TEST_RESULT",
            "JOURNEYS_RESULT",
            "ANDROID_COMPILE_RESULT",
            "ANDROID_UNIT_RESULT",
            "ANDROID_EMULATOR_RESULT",
            "IOS_COMPILE_RESULT",
            "DART_TIMEZONE_KIRITIMATI_RESULT",
            "DART_TIMEZONE_PAGO_PAGO_RESULT",
        )
        base.update({name: "success" for name in result_names})
        selections = (
            ("GENERATED_EXPECTED", "GENERATED_FILES_RESULT"),
            ("DART_EXPECTED", "ANALYZE_AND_TEST_RESULT"),
            ("JOURNEYS_EXPECTED", "JOURNEYS_RESULT"),
            ("ANDROID_COMPILE_EXPECTED", "ANDROID_COMPILE_RESULT"),
            ("ANDROID_UNIT_EXPECTED", "ANDROID_UNIT_RESULT"),
            ("EMULATOR_EXPECTED", "ANDROID_EMULATOR_RESULT"),
            ("IOS_EXPECTED", "IOS_COMPILE_RESULT"),
            ("DART_TIMEZONE_EXPECTED", "DART_TIMEZONE_KIRITIMATI_RESULT"),
            ("DART_TIMEZONE_EXPECTED", "DART_TIMEZONE_PAGO_PAGO_RESULT"),
        )
        for expected, result_name in selections:
            for result in ("failure", "skipped"):
                with self.subTest(expected=expected, result_name=result_name, result=result):
                    environment = dict(base, **{expected: "true", result_name: result})
                    command = subprocess.run(["bash", "-c", script], env=environment, capture_output=True, text=True)
                    self.assertNotEqual(command.returncode, 0, command.stdout)

    def test_files_copied_into_patch_candidates_never_read_this_workflow(self) -> None:
        # A candidate keeps its store build's mobile-app-checks.yml, so a copied
        # test that opens the workflow fails there once main's version moves on.
        for path in RELEASE_TOOLING:
            if path.endswith(".py"):
                with self.subTest(path=path):
                    source = (REPO_ROOT / path).read_text(encoding="utf-8")
                    self.assertNotIn('ROOT / ".github/workflows/mobile-app-checks.yml"', source)
        self.assertNotIn(str(Path(__file__).resolve().relative_to(REPO_ROOT)), RELEASE_TOOLING)


if __name__ == "__main__":
    unittest.main()
