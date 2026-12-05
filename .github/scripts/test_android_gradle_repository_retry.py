"""Pin the Gradle repository retry window that outlasts a Maven Central throttle.

Run 47433285034 attempt 1 failed Android Emulator Acceptance while Gradle
resolved the Flutter tools plugin classpath from repo.maven.apache.org: two
consecutive builds died on HTTP 429 "Too Many Requests", and attempt 2 of the
same commit passed once the throttle expired. Gradle retries 429 per repository
with exponential backoff, so the only protection against a multi-minute
throttle is a budget at least as long as the throttle window.
"""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
GRADLE_PROPERTIES = ROOT / "app/android/gradle.properties"

# The observed throttle outlived the old 75 s budget (5 attempts from 5 s) and
# was still active across Flutter's immediate retry, so the window must cover
# several minutes. Keep it well under the Android Emulator Acceptance job's
# 35-minute ceiling so a permanent failure still reports instead of timing out.
MIN_RETRY_WINDOW_SECONDS = 600
MAX_RETRY_WINDOW_SECONDS = 1200


def _properties(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "!")):
            continue
        match = re.match(r"^([^=:\s]+)\s*[=:]\s*(.*)$", stripped)
        if match:
            values[match.group(1)] = match.group(2).strip()
    return values


class AndroidGradleRepositoryRetryTests(unittest.TestCase):
    def test_gradle_retry_window_outlasts_the_observed_maven_throttle(self) -> None:
        properties = _properties(GRADLE_PROPERTIES)

        attempts_key = "systemProp.org.gradle.internal.repository.max.tentatives"
        backoff_key = "systemProp.org.gradle.internal.repository.initial.backoff"
        # systemProp.* is what carries the setting into the Flutter tools
        # included build, whose plugin classpath was the failing resolution.
        self.assertIn(attempts_key, properties, "repository retries need the systemProp form")
        self.assertIn(backoff_key, properties, "repository backoff needs the systemProp form")

        attempts = int(properties[attempts_key])
        initial_ms = int(properties[backoff_key])
        # Gradle sleeps initial, 2*initial, ... before attempts 2..N.
        window_seconds = initial_ms * (2 ** (attempts - 1) - 1) / 1000

        self.assertGreaterEqual(
            window_seconds,
            MIN_RETRY_WINDOW_SECONDS,
            f"Gradle retries must cover at least {MIN_RETRY_WINDOW_SECONDS}s of Maven Central "
            f"429 throttling; got {attempts} attempts from {initial_ms}ms ({window_seconds:.0f}s)",
        )
        self.assertLessEqual(
            window_seconds,
            MAX_RETRY_WINDOW_SECONDS,
            f"Gradle retries must stay under {MAX_RETRY_WINDOW_SECONDS}s so a permanent failure "
            f"still reports before the job timeout; got {window_seconds:.0f}s",
        )


if __name__ == "__main__":
    unittest.main()
