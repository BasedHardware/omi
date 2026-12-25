"""Pin the Gradle repository retry window against both the throttle and the jobs.

Run 47433285034 attempt 1 failed Android Emulator Acceptance while Gradle
resolved the Flutter tools plugin classpath from repo.maven.apache.org: the
build and Flutter's own 100 ms retry both died on HTTP 429 "Too Many Requests",
and attempt 2 of the same commit passed once the throttle expired. Gradle
retries 429 per repository with exponential backoff, so the window must outlast
the throttle — but the same properties govern every Android Gradle job, and a
window longer than their ceilings can hold would turn a recoverable throttle
into a job timeout.
"""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
GRADLE_PROPERTIES = ROOT / "app/android/gradle.properties"
MOBILE_WORKFLOW = ROOT / ".github/workflows/mobile-app-checks.yml"

# The old 75 s budget failed; 300 s is the smallest window that gives a cold
# job a real chance across the build and Flutter's own retry.
MIN_RETRY_WINDOW_SECONDS = 300
# Measured cold path documented in mobile-app-checks.yml: about 11 minutes of
# runner/Flutter setup before Gradle can even start resolving the plugin
# classpath.
COLD_SETUP_ALLOWANCE_SECONDS = 660
# A cold Gradle home took 11-12 minutes in runs 40022514904/40025498700, and
# that build only starts after the retry windows finish. Omitting it would
# understate the worst case, so the ceiling must hold it too.
COLD_GRADLE_BUILD_ALLOWANCE_SECONDS = 720
# A throttled command makes one Gradle attempt, then Flutter retries it once
# ("Retrying Gradle Build: #1"). Model the worst case as two full windows.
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


def _android_job_ceilings(path: Path) -> list[int]:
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
    @staticmethod
    def _window_seconds() -> tuple[int, int, float]:
        properties = _properties(GRADLE_PROPERTIES)
        attempts_key = "systemProp.org.gradle.internal.repository.max.tentatives"
        backoff_key = "systemProp.org.gradle.internal.repository.initial.backoff"
        # systemProp.* is what carries the setting into the Flutter tools
        # included build, whose plugin classpath was the failing resolution.
        if attempts_key not in properties or backoff_key not in properties:
            raise AssertionError("repository retries and backoff need the systemProp form")
        attempts = int(properties[attempts_key])
        initial_ms = int(properties[backoff_key])
        # Gradle sleeps initial, 2*initial, ... before attempts 2..N.
        return attempts, initial_ms, initial_ms * (2 ** (attempts - 1) - 1) / 1000

    def test_retry_window_outlasts_the_old_budget(self) -> None:
        attempts, initial_ms, window_seconds = self._window_seconds()
        self.assertGreaterEqual(
            window_seconds,
            MIN_RETRY_WINDOW_SECONDS,
            f"Gradle retries must cover at least {MIN_RETRY_WINDOW_SECONDS}s of Maven Central "
            f"429 throttling; got {attempts} attempts from {initial_ms}ms ({window_seconds:.0f}s)",
        )

    def test_retry_window_fits_the_shortest_android_job_ceiling(self) -> None:
        attempts, initial_ms, window_seconds = self._window_seconds()
        ceilings = _android_job_ceilings(MOBILE_WORKFLOW)
        self.assertTrue(ceilings, "mobile-app-checks.yml must define Android Gradle jobs")

        shortest_ceiling_seconds = min(ceilings) * 60
        worst_case = (
            COLD_SETUP_ALLOWANCE_SECONDS
            + COLD_GRADLE_BUILD_ALLOWANCE_SECONDS
            + COLD_ATTEMPTS * window_seconds
        )
        self.assertLessEqual(
            worst_case,
            shortest_ceiling_seconds,
            "Two cold throttled attempts must still report inside the shortest Android job "
            f"ceiling: {COLD_SETUP_ALLOWANCE_SECONDS}s setup + "
            f"{COLD_GRADLE_BUILD_ALLOWANCE_SECONDS}s cold build + {COLD_ATTEMPTS} x "
            f"{window_seconds:.0f}s = {worst_case:.0f}s, but timeout-minutes is "
            f"{shortest_ceiling_seconds / 60:.0f} min ({attempts} attempts from {initial_ms}ms)",
        )


if __name__ == "__main__":
    unittest.main()
