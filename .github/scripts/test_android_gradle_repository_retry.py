"""Pin the Gradle repository retry window that outlasts a Maven Central throttle.

Run 47433285034 attempt 1 failed Android Emulator Acceptance while Gradle
resolved the Flutter tools plugin classpath from repo.maven.apache.org: two
consecutive builds died on HTTP 429 "Too Many Requests", and attempt 2 of the
same commit passed once the throttle expired. Gradle retries 429 per repository
with exponential backoff, so the only protection against a multi-minute
throttle is a budget at least as long as the throttle window — and the job
ceilings that read the shared properties must be long enough to hold two cold
attempts (the build and Flutter's own retry) plus the measured cold setup.
"""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
GRADLE_PROPERTIES = ROOT / "app/android/gradle.properties"
MOBILE_WORKFLOW = ROOT / ".github/workflows/mobile-app-checks.yml"

# The observed throttle outlived the old 75 s budget (5 attempts from 5 s) and
# was still active across Flutter's immediate retry, so the window must cover
# several minutes.
MIN_RETRY_WINDOW_SECONDS = 600
# Gradle's backoff sleeps on the resolving thread, so a longer window only
# bounds how long a throttled job can wait before it reports or recovers.
MAX_RETRY_WINDOW_SECONDS = 1200
# Measured cold path from the workflow's own comments: about 11 minutes of
# runner/Flutter setup before Gradle needs the plugin classpath.
COLD_SETUP_ALLOWANCE_SECONDS = 660
# A throttled build makes one Gradle attempt, then Flutter retries it once
# ("Retrying Gradle Build: #1"). Each attempt can spend the whole window in
# backoff before the next attempt starts.
COLD_ATTEMPTS = 2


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


def _android_gradle_job_ceilings(path: Path) -> list[int]:
    """Return timeout-minutes for every Android Gradle job in the workflow."""
    ceilings: list[int] = []
    job: list[str] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if re.match(r"^  [A-Za-z0-9_-]+:\s*$", line):
            if job is not None:
                ceilings.extend(_job_ceiling(job))
            job = []
        if job is not None:
            job.append(line)
    if job is not None:
        ceilings.extend(_job_ceiling(job))
    return ceilings


def _job_ceiling(lines: list[str]) -> list[int]:
    name = next((line for line in lines if line.strip().startswith("name: ")), "")
    if not name.strip().startswith("name: Android "):
        return []
    timeout = next(
        (line for line in lines if line.strip().startswith("timeout-minutes: ")),
        "",
    )
    return [int(timeout.split(":", 1)[1])] if timeout else []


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
            f"still reports promptly; got {window_seconds:.0f}s",
        )

    def test_android_gradle_job_ceilings_hold_two_cold_attempts(self) -> None:
        properties = _properties(GRADLE_PROPERTIES)
        attempts = int(properties["systemProp.org.gradle.internal.repository.max.tentatives"])
        initial_ms = int(properties["systemProp.org.gradle.internal.repository.initial.backoff"])
        window_seconds = initial_ms * (2 ** (attempts - 1) - 1) / 1000

        ceilings = _android_gradle_job_ceilings(MOBILE_WORKFLOW)
        self.assertTrue(ceilings, "mobile-app-checks.yml must define Android Gradle jobs")

        worst_case = COLD_SETUP_ALLOWANCE_SECONDS + COLD_ATTEMPTS * window_seconds
        shortest_ceiling = min(ceilings) * 60
        self.assertLessEqual(
            worst_case,
            shortest_ceiling,
            "A throttled cold Android job must recover inside the shortest job ceiling: "
            f"{COLD_SETUP_ALLOWANCE_SECONDS}s setup + {COLD_ATTEMPTS} x {window_seconds:.0f}s retry "
            f"= {worst_case:.0f}s, but the shortest timeout-minutes is "
            f"{shortest_ceiling / 60:.0f} min",
        )


if __name__ == "__main__":
    unittest.main()
