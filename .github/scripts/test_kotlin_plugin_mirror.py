"""Keep Kotlin Gradle plugins off Maven Central's throttled runner egress."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class KotlinPluginMirrorTests(unittest.TestCase):
    def assert_filtered_mirror_before_central(self, repository_block: str, name: str) -> None:
        self.assertIn(f'name = "{name}"', repository_block)
        self.assertIn(
            'url = uri("https://maven-central.storage-download.googleapis.com/maven2/")',
            repository_block,
        )
        self.assertIn(
            'includeGroupByRegex("org\\\\.jetbrains\\\\.kotlin(\\\\..*)?")',
            repository_block,
        )
        self.assertLess(repository_block.index(name), repository_block.index("mavenCentral()"))

    def test_app_plugin_management_mirrors_only_kotlin_groups_before_central(self) -> None:
        settings = (ROOT / "app/android/settings.gradle").read_text(encoding="utf-8")
        plugin_management = settings.split("pluginManagement {", 1)[1].split("\nplugins {", 1)[0]
        self.assert_filtered_mirror_before_central(plugin_management, "KotlinPluginMirror")

    def test_app_project_dependencies_mirror_only_kotlin_groups_before_central(self) -> None:
        build = (ROOT / "app/android/build.gradle").read_text(encoding="utf-8")
        repositories = build.split("allprojects {", 1)[1].split("subprojects {", 1)[0]
        self.assert_filtered_mirror_before_central(repositories, "KotlinDependencyMirror")

    def test_probe_plugin_and_project_repositories_mirror_kotlin_groups(self) -> None:
        settings = (ROOT / "app/integration_test/android_fgs_probe/settings.gradle").read_text(encoding="utf-8")
        plugin_management = settings.split("pluginManagement {", 1)[1].split(
            "\ndependencyResolutionManagement {", 1
        )[0]
        dependency_resolution = settings.split("dependencyResolutionManagement {", 1)[1].split(
            "\nrootProject.name", 1
        )[0]
        self.assert_filtered_mirror_before_central(plugin_management, "KotlinPluginMirror")
        self.assert_filtered_mirror_before_central(dependency_resolution, "KotlinDependencyMirror")

    def test_manifest_triggers_cover_all_resolution_surfaces(self) -> None:
        manifest = (ROOT / ".github/checks-manifest.yaml").read_text(encoding="utf-8")
        mirror_check = manifest.split("- id: kotlin-plugin-mirror-contract", 1)[1].split("\n\n", 1)[0]
        for path in (
            "app/android/settings.gradle",
            "app/android/build.gradle",
            "app/integration_test/android_fgs_probe/settings.gradle",
            "app/integration_test/android_fgs_probe/build.gradle",
        ):
            with self.subTest(path=path):
                self.assertIn(f'"{path}"', mirror_check)


if __name__ == "__main__":
    unittest.main()
