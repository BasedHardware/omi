#!/usr/bin/env python3
"""Behavior tests for .github/scripts/install_gradle_wrapper_distribution.py.

Mobile PR Checks run 49860479088 attempt 1 (job 153651667084) failed "Android
JVM Unit Tests" before any test ran: the wrapper fetched gradle-8.14.2-all.zip,
services.gradle.org redirected to the gradle/gradle-distributions GitHub
release, and that download answered HTTP 504 —

    Exception in thread "main" java.io.IOException: Server returned HTTP
    response code: 504 for URL: https://github.com/gradle/gradle-distributions/
    releases/download/v8.14.2/gradle-8.14.2-all.zip

— while attempt 2 of the same commit passed. `org.gradle.wrapper.Download` has
no retry, so a transient 5xx there is terminal.

The script puts the zip where the wrapper looks for it and retries only that
fetch, never the check that follows. These tests drive the real module: the
retry/classification policy through a patched fetch, and the download,
verification and placement through real `file://` transfers, so nothing here
needs the network.
"""

from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / ".github" / "scripts" / "install_gradle_wrapper_distribution.py"
WRAPPER_PROPERTIES = REPO_ROOT / "app/android/gradle/wrapper/gradle-wrapper.properties"

# Gradle's own PathAssembler directory for this repository's distribution URL,
# read from a machine where Gradle 8.14.2 installed it itself
# (`~/.gradle/wrapper/dists/gradle-8.14.2-all/<hash>/`). A drift here makes the
# installer a silent no-op, which is safe but useless, so it fails loudly here.
GRADLE_8_14_2_DIST_HASH = "dr11dm7xlo0xvn0pss07yt6r1"
DISTRIBUTION_URL = "https://services.gradle.org/distributions/gradle-8.14.2-all.zip"


def _load_script():
    spec = importlib.util.spec_from_file_location("install_gradle_wrapper_distribution", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _zip_bytes(root: str = "gradle-8.14.2/", payload: bytes = b"launcher") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(root + "lib/gradle-launcher-8.14.2.jar", payload)
    return buffer.getvalue()


class WrapperPropertiesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = _load_script()

    def test_escaped_url_is_unescaped(self):
        values = self.script.read_properties(WRAPPER_PROPERTIES)
        self.assertEqual(values["distributionUrl"], DISTRIBUTION_URL)
        self.assertEqual(values["distributionBase"], "GRADLE_USER_HOME")
        self.assertEqual(values["zipStorePath"], "wrapper/dists")

    def test_hash_matches_gradles_own_directory(self):
        with tempfile.TemporaryDirectory() as home:
            distribution = self.script.resolve_distribution(
                self.script.read_properties(WRAPPER_PROPERTIES), Path(home)
            )
            store = Path("wrapper/dists/gradle-8.14.2-all") / GRADLE_8_14_2_DIST_HASH
            self.assertEqual(distribution.name, "gradle-8.14.2-all")
            self.assertEqual(
                distribution.zip_path.relative_to(Path(home)),
                store / "gradle-8.14.2-all.zip",
            )
            self.assertEqual(
                distribution.marker_path.relative_to(Path(home)),
                store / "gradle-8.14.2-all.zip.ok",
            )

    def test_project_base_is_rejected(self):
        properties = self.script.read_properties(WRAPPER_PROPERTIES)
        properties["distributionBase"] = "PROJECT"
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaises(self.script.PermanentFetchError):
                self.script.resolve_distribution(properties, Path(home))


class RetryPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = _load_script()

    def _distribution(self, home: Path):
        return self.script.resolve_distribution(
            self.script.read_properties(WRAPPER_PROPERTIES), home
        )

    def test_transient_failure_is_retried_until_it_succeeds(self):
        with tempfile.TemporaryDirectory() as home:
            distribution = self._distribution(Path(home))
            outcomes = [
                self.script.TransientFetchError("HTTP 504"),
                self.script.TransientFetchError("timed out"),
                None,
            ]

            def fake_fetch(dist, stall_timeout, attempt_timeout):
                outcome = outcomes.pop(0)
                if outcome is not None:
                    raise outcome
                dist.zip_path.parent.mkdir(parents=True, exist_ok=True)
                dist.zip_path.write_bytes(b"zip")

            with patch.object(self.script, "fetch_once", fake_fetch):
                status = self.script.install(
                    distribution, attempts=3, stall_timeout=1, attempt_timeout=0, backoff=0
                )
            self.assertEqual(status, 0)
            self.assertEqual(outcomes, [])
            self.assertTrue(distribution.zip_path.is_file())
            # The zip is the wrapper's marker to extract; only it may write `.ok`.
            self.assertFalse(distribution.marker_path.exists())

    def test_exhausted_attempts_fail_without_leaving_a_zip(self):
        with tempfile.TemporaryDirectory() as home:
            distribution = self._distribution(Path(home))
            calls: list[int] = []

            def always_transient(dist, stall_timeout, attempt_timeout):
                calls.append(1)
                raise self.script.TransientFetchError("HTTP 503")

            with patch.object(self.script, "fetch_once", always_transient):
                status = self.script.install(
                    distribution, attempts=3, stall_timeout=1, attempt_timeout=0, backoff=0
                )
            self.assertEqual(status, 1)
            self.assertEqual(len(calls), 3)
            self.assertFalse(distribution.zip_path.exists())

    def test_deterministic_failure_is_not_retried(self):
        with tempfile.TemporaryDirectory() as home:
            distribution = self._distribution(Path(home))
            calls: list[int] = []

            def missing(dist, stall_timeout, attempt_timeout):
                calls.append(1)
                raise self.script.PermanentFetchError("HTTP 404")

            with patch.object(self.script, "fetch_once", missing), patch.object(
                sys, "stderr", io.StringIO()
            ):
                status = self.script.install(
                    distribution, attempts=3, stall_timeout=1, attempt_timeout=0, backoff=0
                )
            self.assertEqual(status, 1)
            self.assertEqual(len(calls), 1)

    def test_installed_distribution_makes_no_request(self):
        with tempfile.TemporaryDirectory() as home:
            distribution = self._distribution(Path(home))
            distribution.marker_path.parent.mkdir(parents=True, exist_ok=True)
            distribution.marker_path.write_bytes(b"")
            properties = Path(home) / "gradle-wrapper.properties"
            properties.write_text(
                f"distributionBase=GRADLE_USER_HOME\n"
                f"distributionPath=wrapper/dists\n"
                f"distributionUrl={DISTRIBUTION_URL}\n"
                f"zipStoreBase=GRADLE_USER_HOME\n"
                f"zipStorePath=wrapper/dists\n",
                encoding="utf-8",
            )

            def fail(*_args, **_kwargs):
                raise AssertionError("the installer must not fetch an installed distribution")

            with patch.object(self.script, "fetch_once", fail):
                status = self.script.main(
                    [
                        "--wrapper-properties",
                        str(properties),
                        "--gradle-user-home",
                        home,
                    ]
                )
            self.assertEqual(status, 0)

    def test_missing_properties_file_is_a_usage_error(self):
        with tempfile.TemporaryDirectory() as home:
            status = self.script.main(
                ["--wrapper-properties", str(Path(home) / "absent.properties"),
                 "--gradle-user-home", home]
            )
            self.assertEqual(status, 2)


class DownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = _load_script()

    def _fetch(self, home: Path, source: Path):
        properties = self.script.read_properties(WRAPPER_PROPERTIES)
        properties["distributionUrl"] = source.as_uri()
        distribution = self.script.resolve_distribution(properties, home)
        self.script.fetch_once(distribution, stall_timeout=5, attempt_timeout=0)
        return distribution

    def test_verified_zip_is_placed_where_the_wrapper_expects_it(self):
        with tempfile.TemporaryDirectory() as home:
            source = Path(home) / "gradle-8.14.2-all.zip"
            source.write_bytes(_zip_bytes())
            distribution = self._fetch(Path(home) / "gradle-home", source)
            self.assertEqual(distribution.zip_path.read_bytes(), _zip_bytes())
            self.assertFalse(distribution.zip_path.with_name(
                distribution.zip_path.name + ".part"
            ).exists())

    def test_truncated_body_never_becomes_the_wrapper_zip(self):
        with tempfile.TemporaryDirectory() as home:
            source = Path(home) / "gradle-8.14.2-all.zip"
            body = _zip_bytes()
            source.write_bytes(body[: len(body) // 2])
            with self.assertRaises(self.script.TransientFetchError):
                self._fetch(Path(home) / "gradle-home", source)

    def test_archive_without_the_gradle_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as home:
            source = Path(home) / "gradle-8.14.2-all.zip"
            source.write_bytes(_zip_bytes(root="not-gradle/"))
            with self.assertRaises(self.script.TransientFetchError):
                self._fetch(Path(home) / "gradle-home", source)

    def test_stale_partial_state_is_discarded_before_the_attempt(self):
        with tempfile.TemporaryDirectory() as home:
            source = Path(home) / "gradle-8.14.2-all.zip"
            source.write_bytes(_zip_bytes())
            gradle_home = Path(home) / "gradle-home"
            properties = self.script.read_properties(WRAPPER_PROPERTIES)
            properties["distributionUrl"] = source.as_uri()
            distribution = self.script.resolve_distribution(properties, gradle_home)
            distribution.zip_path.parent.mkdir(parents=True, exist_ok=True)
            distribution.zip_path.write_bytes(b"not a zip")
            distribution.zip_path.with_name(
                distribution.zip_path.name + ".part"
            ).write_bytes(b"half")
            self.script.fetch_once(distribution, stall_timeout=5, attempt_timeout=0)
            self.assertTrue(zipfile.is_zipfile(distribution.zip_path))
            self.assertFalse(
                distribution.zip_path.with_name(distribution.zip_path.name + ".part").exists()
            )

    def test_missing_source_is_transient(self):
        with tempfile.TemporaryDirectory() as home:
            absent = Path(home) / "gradle-8.14.2-all.zip"
            with self.assertRaises(self.script.TransientFetchError):
                self._fetch(Path(home) / "gradle-home", absent)


if __name__ == "__main__":
    unittest.main()
