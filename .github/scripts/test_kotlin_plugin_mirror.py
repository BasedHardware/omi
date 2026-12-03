"""Keep Kotlin Gradle plugins off Maven Central's throttled runner egress."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class KotlinPluginMirrorTests(unittest.TestCase):
    def test_plugin_management_mirrors_only_kotlin_groups_before_central(self) -> None:
        settings = (ROOT / "app/android/settings.gradle").read_text(encoding="utf-8")
        plugin_management = settings.split("pluginManagement {", 1)[1].split("\nplugins {", 1)[0]

        self.assertIn('name = "KotlinPluginMirror"', plugin_management)
        self.assertIn(
            'url = uri("https://maven-central.storage-download.googleapis.com/maven2/")',
            plugin_management,
        )
        self.assertIn(
            'includeGroupByRegex("org\\\\.jetbrains\\\\.kotlin(\\\\..*)?")',
            plugin_management,
        )
        self.assertLess(plugin_management.index("KotlinPluginMirror"), plugin_management.index("mavenCentral()"))


if __name__ == "__main__":
    unittest.main()
