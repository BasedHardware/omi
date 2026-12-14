"""Keep every Android CI resolution off Maven Central's throttled runner egress.

Maven Central answers shared GitHub-hosted runner egress with HTTP 429. The
Android jobs have died on it twice with different artifacts and different
builds, each passing on a rerun of the same commit:

- Mobile PR Checks run 47567234494 job 145821981299 (PR #27485's base branch
  neighbour, SCA-7049): Flutter's included `:gradle` plugin build could not
  resolve org.jetbrains.kotlin artifacts, after the retry window added in
  #27429 spent 26 minutes retrying.
- Mobile PR Checks run 47689365217 job 146209601359 (PR #27485):
  `:app:testDevDebugUnitTest` could not download
  org.robolectric:nativeruntime-dist-compat:1.0.18 for the test runtime
  classpath, after the same retry window was exhausted.

Retrying the throttled host is therefore not durable: one cold build resolves
many artifacts, so the wait multiplies or the budget runs out. The Android jobs
install `.github/scripts/maven-central-mirror.init.gradle` into
$GRADLE_USER_HOME/init.d, and that init script (an init script is the only
repo-owned hook that reaches Flutter's included build) routes every Maven
Central repository through Google's hosted mirror.

This contract keeps the install step in every Android Gradle job and keeps the
rewrite complete, so a new Gradle job cannot silently reintroduce the flake.
"""

import re
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
INIT_SCRIPT = ROOT / ".github/scripts/maven-central-mirror.init.gradle"
MOBILE_WORKFLOW = ROOT / ".github/workflows/mobile-app-checks.yml"
MIRROR_URL = "https://maven-central.storage-download.googleapis.com/maven2/"
INSTALL_STEP = "Route Maven Central through its mirror"
# Every Android job that configures Gradle must install the init script. Pinned
# as an exact set: a new Android Gradle job fails this check until it installs
# the mirror, instead of silently going unmirrored.
EXPECTED_JOBS = frozenset(
    {
        "android-compile-smoke",
        "android-unit-tests",
        "android-emulator-checks",
        "android-compile-smoke-merge-group",
        "android-unit-tests-merge-group",
        "android-emulator-checks-merge-group",
    }
)
# Gradle can be invoked through the wrapper, the Flutter SDK, or the emulator
# probe's own `gradle` argument, so detect it by shape rather than one command.
# The lookbehind keeps a filename such as `maven-central-mirror.init.gradle`
# from counting as an invocation.
GRADLE_PATTERNS = (
    re.compile(r"\./gradlew\b"),
    re.compile(r"(?<![\w.])gradle\s"),
    re.compile(r"\bflutter\s+build\b"),
    re.compile(r"--gradle\b"),
)


def _step_text(step: dict) -> str:
    run = str(step.get("run", ""))
    with_ = step.get("with")
    script = str(with_.get("script", "")) if isinstance(with_, dict) else ""
    return f"{run}\n{script}"


class AndroidMavenMirrorTests(unittest.TestCase):
    def test_init_script_rewrites_every_central_surface(self) -> None:
        script = INIT_SCRIPT.read_text(encoding="utf-8")
        self.assertIn(MIRROR_URL, script)
        for host in ("repo.maven.apache.org", "repo1.maven.org"):
            with self.subTest(host=host):
                self.assertIn(host, script)
        self.assertIn("repository.url = mirrorUrl", script)
        self.assertIn("beforeSettings {", script)
        self.assertIn("beforeProject {", script)
        for surface in (
            "settings.pluginManagement.repositories",
            "settings.dependencyResolutionManagement.repositories",
            "project.buildscript.repositories",
            "project.repositories",
        ):
            with self.subTest(surface=surface):
                self.assertIn(
                    f"routeCentralToMirror({surface})",
                    script,
                    f"{surface} must be rewritten: the 429s came from plugin "
                    "classpath and test runtime classpath resolution, which use "
                    "different repository surfaces",
                )

    def test_init_script_gives_included_builds_the_mirror_before_the_portal(self) -> None:
        script = INIT_SCRIPT.read_text(encoding="utf-8")
        included_build_branch = script.split("if (settings.gradle.parent != null) {", 1)
        self.assertEqual(2, len(included_build_branch), "the included build must be detected by its parent Gradle")
        branch = included_build_branch[1].split("\n    }", 1)[0]
        self.assertIn("settings.pluginManagement.repositories.maven", branch)
        self.assertIn("name = 'mavenCentralMirror'", branch)
        self.assertLess(
            branch.index("mavenCentralMirror"),
            branch.index("gradlePluginPortal"),
            "Flutter's included build has no pluginManagement repositories, so the "
            "mirror must be declared before the portal that redirects to Central",
        )

    def test_every_android_gradle_job_installs_the_init_script_first(self) -> None:
        jobs = yaml.safe_load(MOBILE_WORKFLOW.read_text(encoding="utf-8"))["jobs"]
        selected = {
            job_id
            for job_id, job in jobs.items()
            if "NDK_VERSION" in (job.get("env") or {})
            or any(str(step.get("uses", "")).startswith("gradle/actions/setup-gradle") for step in job.get("steps", []))
        }
        self.assertEqual(
            EXPECTED_JOBS,
            selected,
            "the Android Gradle job set changed: add the Route Maven Central step to "
            "the new job, then update EXPECTED_JOBS",
        )
        for job_id in sorted(EXPECTED_JOBS):
            steps = jobs[job_id]["steps"]
            gradle_indexes = [
                index for index, step in enumerate(steps) if any(pattern.search(_step_text(step)) for pattern in GRADLE_PATTERNS)
            ]
            with self.subTest(job=job_id):
                self.assertTrue(gradle_indexes, f"{job_id}: expected a Gradle invocation")
                install_indexes = [
                    index for index, step in enumerate(steps) if step.get("name") == INSTALL_STEP
                ]
                self.assertEqual(
                    1,
                    len(install_indexes),
                    f"{job_id}: expected exactly one {INSTALL_STEP!r} step that "
                    "installs .github/scripts/maven-central-mirror.init.gradle",
                )
                install_command = str(steps[install_indexes[0]].get("run", ""))
                self.assertIn("init.d", install_command)
                self.assertIn("maven-central-mirror.init.gradle", install_command)
                self.assertLess(
                    install_indexes[0],
                    gradle_indexes[0],
                    f"{job_id}: the init script must be installed before the first "
                    "Gradle invocation",
                )


if __name__ == "__main__":
    unittest.main()
