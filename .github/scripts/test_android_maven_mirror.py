#!/usr/bin/env python3
"""Pin the Maven Central mirror that keeps Android resolution off a throttled host.

Run 47433285034 attempt 1 failed Android Emulator Acceptance in
"Build minified AOT APK for emulator acceptance": Maven Central answered
HTTP 429 for kotlin-stdlib and kotlin-gradle-plugin POMs, after the checked-in
five-tentative Gradle retry budget (app/android/gradle.properties, added
2026-11-26) was exhausted. Attempt 2 of the same commit passed, so the failure
is throttling rather than a build defect.

Two resolution paths need the mirror:

* The application build (app/android): its own settings.gradle and
  build.gradle repository blocks must read Central through the mirror first.
* Flutter's included `:gradle` plugin build: it configures no pluginManagement
  repositories, so Gradle falls back to the Plugin Portal and Maven Central.
  The application build's repositories cannot change an included build, so
  every Android job installs .github/scripts/maven-central-mirror.init.gradle
  into GRADLE_USER_HOME/init.d before running Gradle.
"""

import re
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


def repository_blocks(text: str) -> list[str]:
    """Return the contents of every `repositories { ... }` block."""
    blocks: list[str] = []
    for match in re.finditer(r"repositories\s*\{", text):
        start = match.end() - 1
        depth = 0
        for index in range(start, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(text[start + 1 : index])
                    break
    return blocks


class AndroidMavenMirrorTests(unittest.TestCase):
    def assert_mirror_first(self, path: Path) -> None:
        blocks = repository_blocks(path.read_text(encoding="utf-8"))
        self.assertTrue(
            blocks,
            f"{path.relative_to(ROOT)}: no repositories block; the Maven Central "
            "mirror must stay declared",
        )
        for block in blocks:
            with self.subTest(path=path.name, block=block.strip().splitlines()[0]):
                self.assertIn(
                    MIRROR_URL,
                    block,
                    f"{path.relative_to(ROOT)}: Maven Central artifacts must resolve "
                    "through Google's mirror first; without it a 429 from "
                    "repo.maven.apache.org fails the job (run 47433285034 attempt 1)",
                )
                self.assertIn(
                    "mavenCentral()",
                    block,
                    f"{path.relative_to(ROOT)}: keep mavenCentral() as the fallback "
                    "for artifacts the mirror does not carry",
                )
                self.assertLess(
                    block.index(MIRROR_URL),
                    block.index("mavenCentral()"),
                    f"{path.relative_to(ROOT)}: the mirror must precede mavenCentral(); "
                    "Gradle does not fall through to a later repository after a "
                    "transport error",
                )

    def test_plugin_management_reads_central_through_the_mirror(self) -> None:
        self.assert_mirror_first(SETTINGS_GRADLE)

    def test_project_repositories_read_central_through_the_mirror(self) -> None:
        self.assert_mirror_first(BUILD_GRADLE)

    def test_init_script_reaches_included_builds_only(self) -> None:
        script = INIT_SCRIPT.read_text(encoding="utf-8")
        self.assertIn(MIRROR_URL, script)
        self.assertIn(
            "settings.gradle.parent == null",
            script,
            "the init script must leave the application build's own repository "
            "blocks in charge",
        )
        self.assertIn(
            "settings.pluginManagement.repositories",
            script,
            "Flutter's included build resolves its plugin classpath from "
            "pluginManagement repositories",
        )
        self.assertIn(
            "settings.dependencyResolutionManagement.repositories",
            script,
            "Flutter's included build resolves project dependencies from "
            "dependencyResolutionManagement repositories",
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
