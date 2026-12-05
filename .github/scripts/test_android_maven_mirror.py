#!/usr/bin/env python3
"""Pin the CI-only Maven Central mirror that keeps Android resolution off a throttled host.

Run 47433285034 attempt 1 failed Android Emulator Acceptance in
"Build minified AOT APK for emulator acceptance": Maven Central answered
HTTP 429 for kotlin-stdlib and kotlin-gradle-plugin POMs, after the checked-in
five-tentative Gradle retry budget (app/android/gradle.properties, added
2026-11-26) was exhausted. Attempt 2 of the same commit passed, so the failure
is throttling rather than a build defect.

Flutter's included `:gradle` plugin build declares no pluginManagement
repositories, so Gradle falls back to the Plugin Portal and Maven Central; the
application build's repository blocks cannot reach an included build. The
Android jobs therefore install .github/scripts/maven-central-mirror.init.gradle
into GRADLE_USER_HOME/init.d, and that init script prepends the mirror for both
the application build and included builds.

The mirror stays out of the checked-in app build files so local and Codemagic
builds keep the canonical order and acquire no hard dependency on Google Cloud
Storage; this test also guards against that regression.
"""

import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
SETTINGS_GRADLE = ROOT / "app/android/settings.gradle"
BUILD_GRADLE = ROOT / "app/android/build.gradle"
INIT_SCRIPT = ROOT / ".github/scripts/maven-central-mirror.init.gradle"
WORKFLOW = ROOT / ".github/workflows/mobile-app-checks.yml"
MIRROR_URL = "https://maven-central.storage-download.googleapis.com/maven2/"
INSTALL_STEP = "Route Maven Central through its mirror"
ANDROID_JOBS = (
    "android-compile-smoke",
    "android-unit-tests",
    "android-emulator-checks",
)


class AndroidMavenMirrorTests(unittest.TestCase):
    def test_init_script_prepends_the_mirror_for_every_build(self) -> None:
        script = INIT_SCRIPT.read_text(encoding="utf-8")
        self.assertIn(MIRROR_URL, script)
        self.assertIn(
            "beforeSettings {",
            script,
            "plugin resolution happens while settings are evaluated, so the "
            "mirror must be registered before that",
        )
        self.assertIn(
            "settings.pluginManagement.repositories.maven",
            script,
            "both the application build and Flutter's included build resolve "
            "their plugin classpath from pluginManagement repositories",
        )
        self.assertIn(
            "settings.dependencyResolutionManagement.repositories.maven",
            script,
            "Flutter's included build keeps its project repositories in "
            "dependencyResolutionManagement",
        )
        self.assertIn(
            "beforeProject {",
            script,
            "the application build declares its project repositories per project "
            "in app/android/build.gradle",
        )

    def test_mirror_stays_out_of_checked_in_build_files(self) -> None:
        for path in (SETTINGS_GRADLE, BUILD_GRADLE):
            with self.subTest(path=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn(
                    MIRROR_URL,
                    text,
                    f"{path.relative_to(ROOT)}: the mirror is CI-only; pinning it "
                    "here makes every local and Codemagic build depend on Google "
                    "Cloud Storage, and Gradle does not fall through after a "
                    "transport error (review: F2 on PR #27450)",
                )

    def test_every_android_job_installs_the_init_script_before_gradle(self) -> None:
        jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
        for job_id in ANDROID_JOBS:
            with self.subTest(job=job_id):
                steps = jobs[job_id]["steps"]
                install_indexes = [
                    index
                    for index, step in enumerate(steps)
                    if step.get("name") == INSTALL_STEP
                ]
                self.assertEqual(
                    1,
                    len(install_indexes),
                    f"{job_id}: expected exactly one {INSTALL_STEP!r} step that "
                    "installs .github/scripts/maven-central-mirror.init.gradle",
                )
                install_index = install_indexes[0]
                install_command = str(steps[install_index].get("run", ""))
                self.assertIn("init.d", install_command)
                self.assertIn("maven-central-mirror.init.gradle", install_command)
                gradle_indexes = [
                    index
                    for index, step in enumerate(steps)
                    if "flutter build apk" in str(step.get("run", ""))
                    or "./gradlew" in str(step.get("run", ""))
                ]
                self.assertTrue(gradle_indexes, f"{job_id}: no Gradle build step found")
                self.assertLess(
                    install_index,
                    min(gradle_indexes),
                    f"{job_id}: the init script must be installed before the first "
                    "Gradle invocation, or the included build still hits Maven Central",
                )


if __name__ == "__main__":
    unittest.main()
