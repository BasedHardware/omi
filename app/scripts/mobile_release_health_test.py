#!/usr/bin/env python3
"""Offline unit tests for the unified mobile release health gate (no network)."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_SCRIPT_DIR))

_SPEC = importlib.util.spec_from_file_location("mobile_release_health", _SCRIPT_DIR / "mobile_release_health.py")
health = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = health
_SPEC.loader.exec_module(health)

import mobile_capture_health as cap  # noqa: E402


class FakePlayVitalsClient:
    def __init__(
        self,
        *,
        daily_crash_rows: list[dict] | None = None,
        daily_anr_rows: list[dict] | None = None,
        hourly_crash_rows: list[dict] | None = None,
        hourly_anr_rows: list[dict] | None = None,
        issues: list[health.VitalsErrorIssue] | None = None,
        error: Exception | None = None,
    ):
        self.daily_crash_rows = daily_crash_rows or []
        self.daily_anr_rows = daily_anr_rows or []
        self.hourly_crash_rows = hourly_crash_rows or []
        self.hourly_anr_rows = hourly_anr_rows or []
        self.issues = issues or []
        self.error = error
        self.issue_queries: list[str] = []

    def metric_set(self, name: str) -> dict:
        if self.error:
            raise self.error
        return {
            "name": f"apps/com.friend.ios/{name}",
            "freshnessInfo": {
                "freshnesses": [
                    {
                        "aggregationPeriod": "HOURLY",
                        "latestEndTime": {"year": 2026, "month": 12, "day": 4, "hours": 20, "timeZone": {"id": "UTC"}},
                    },
                    {
                        "aggregationPeriod": "DAILY",
                        "latestEndTime": {"year": 2026, "month": 12, "day": 4},
                    },
                ]
            },
        }

    def query_metric_set(self, name: str, body: dict) -> dict:
        if self.error:
            raise self.error
        period = body["timelineSpec"]["aggregationPeriod"]
        if name == "crashRateMetricSet":
            return {"rows": self.daily_crash_rows if period == "DAILY" else self.hourly_crash_rows}
        return {"rows": self.daily_anr_rows if period == "DAILY" else self.hourly_anr_rows}

    def search_error_issues(self, version_code: str, start_date: date, end_date: date, *, limit: int = 3):
        self.issue_queries.append(version_code)
        return self.issues[:limit]


def _vitals_row(vc: str, metric: str, rate: float, users: int) -> dict:
    return {
        "dimensions": [{"dimension": "versionCode", "stringValue": vc}],
        "metrics": [
            {"metric": metric, "decimalValue": {"value": f"{rate:.4f}"}},
            {"metric": "distinctUsers", "decimalValue": {"value": str(users)}},
        ],
    }


class FakePostHog:
    def __init__(self, pendant: list, wedges: list, error: Exception | None = None):
        self.pendant = pendant
        self.wedges = wedges
        self.error = error

    def __call__(self, hogql: str) -> list:
        if self.error:
            raise self.error
        return self.pendant if "Device Session Ended" in hogql else self.wedges


class PlayVitalsTests(unittest.TestCase):
    def test_1682_crash_regression_triggers_halt_with_top_issues(self):
        client = FakePlayVitalsClient(
            daily_crash_rows=[
                _vitals_row("1500", "userPerceivedCrashRate", 0.0074, 500),
                _vitals_row("1682", "userPerceivedCrashRate", 0.1471, 300),
            ],
            daily_anr_rows=[
                _vitals_row("1500", "userPerceivedAnrRate", 0.0055, 500),
                _vitals_row("1682", "userPerceivedAnrRate", 0.0235, 300),
            ],
            issues=[
                health.VitalsErrorIssue("CRASH", 225, 42, "SIGILL", "libonnxruntime.so"),
                health.VitalsErrorIssue("CRASH", 36, 24, "SIGABRT", "libwhisper.so"),
            ],
        )
        res = health.check_play_vitals("1682", stage="hop", client=client)
        self.assertEqual(res.action, "halt")
        self.assertIn("14.71%", res.reason)
        self.assertIn("libonnxruntime.so", res.reason)
        self.assertEqual(client.issue_queries, ["1682"])
        self.assertEqual(len(res.details["top_issues"]), 2)

    def test_hourly_vitals_catch_bad_canary_before_daily_closes(self):
        client = FakePlayVitalsClient(
            daily_crash_rows=[_vitals_row("1500", "userPerceivedCrashRate", 0.010, 500)],
            hourly_crash_rows=[_vitals_row("1700", "userPerceivedCrashRate", 0.095, 40)],
        )
        res = health.check_play_vitals("1700", stage="hop", client=client)
        self.assertEqual(res.action, "halt")
        self.assertIn("HOURLY", res.reason)
        self.assertIn("9.50%", res.reason)

    def test_healthy_android_build_proceeds(self):
        client = FakePlayVitalsClient(
            daily_crash_rows=[
                _vitals_row("1500", "userPerceivedCrashRate", 0.012, 500),
                _vitals_row("1701", "userPerceivedCrashRate", 0.011, 200),
            ],
            daily_anr_rows=[
                _vitals_row("1500", "userPerceivedAnrRate", 0.006, 500),
                _vitals_row("1701", "userPerceivedAnrRate", 0.005, 200),
            ],
        )
        res = health.check_play_vitals("1701", stage="hop", client=client)
        self.assertEqual(res.action, "proceed")
        self.assertIn("OK", res.reason)

    def test_thin_vitals_sample_admits_without_false_block(self):
        client = FakePlayVitalsClient(
            daily_crash_rows=[_vitals_row("1500", "userPerceivedCrashRate", 0.012, 500)],
        )
        res = health.check_play_vitals("1696", stage="admit", client=client)
        self.assertEqual(res.action, "proceed")
        self.assertIn("thin sample", res.reason)

    def test_vitals_api_error_holds_without_halting(self):
        client = FakePlayVitalsClient(error=health.ReleaseHealthError("Play Vitals HTTP 403"))
        res = health.check_play_vitals("1701", stage="hop", client=client)
        self.assertEqual(res.action, "hold")
        self.assertIn("403", res.reason)


class CaptureHealthThinSampleTests(unittest.TestCase):
    def test_admit_passes_with_zero_pendant_users(self):
        runner = FakePostHog(
            pendant=[["Android", "1500", "1.0.573", 500.0, 10]],
            wedges=[["Android", "1500", 50.0, 1]],
        )
        res = health.check_capture_health("android", "1696", stage="admit", runner=runner)
        self.assertEqual(res.action, "proceed")
        self.assertIn("thin-sample admitted", res.reason)

    def test_hop_holds_on_zero_pendant_users_without_halting(self):
        runner = FakePostHog(pendant=[], wedges=[])
        res = health.check_capture_health("ios", "1695", stage="hop", runner=runner)
        self.assertEqual(res.action, "hold")
        self.assertIn("no pendant sessions", res.reason)

    def test_single_2pct_sampled_user_does_not_false_trigger_50_day_cap(self):
        # 1 raw observed wedge user weighted x50 = 50 -> 25/day; even 2 raw users weighted x50 = 100
        # must not breach the 50/day cap when observed_wedge < 3!
        runner = FakePostHog(
            pendant=[
                ["Android", "1682", "1.0.603", 500.0, 10],
                ["Android", "1500", "1.0.573", 1000.0, 20],
            ],
            wedges=[
                ["Android", "1682", 150.0, 2],
                ["Android", "1500", 100.0, 2],
            ],
        )
        res = health.check_capture_health("android", "1682", stage="hop", runner=runner)
        self.assertEqual(res.action, "proceed")

    def test_real_capture_regression_with_sufficient_raw_users_triggers_halt(self):
        runner = FakePostHog(
            pendant=[
                ["iOS", "1700", "1.0.606", 600.0, 600],
                ["iOS", "1695", "1.0.605", 800.0, 800],
            ],
            wedges=[
                ["iOS", "1700", 40.0, 40],
                ["iOS", "1695", 8.0, 8],
            ],
        )
        res = health.check_capture_health("ios", "1700", stage="hop", runner=runner)
        self.assertEqual(res.action, "halt")
        self.assertIn("more than 2x baseline 1695", res.reason)

    def test_absolute_cap_does_not_halt_build_better_than_baseline(self):
        runner = FakePostHog(
            pendant=[
                ["Android", "1682", "1.0.603", 600.0, 12],
                ["Android", "1500", "1.0.573", 900.0, 18],
            ],
            wedges=[
                ["Android", "1682", 150.0, 3],  # 25% rate, 75/day
                ["Android", "1500", 450.0, 9],  # 50% baseline rate
            ],
        )
        res = health.check_capture_health("android", "1682", stage="hop", runner=runner)
        self.assertEqual(res.action, "proceed")


class EvaluateAndOverrideTests(unittest.TestCase):
    def test_override_converts_halt_to_proceed(self):
        client = FakePlayVitalsClient(
            daily_crash_rows=[
                _vitals_row("1500", "userPerceivedCrashRate", 0.01, 500),
                _vitals_row("1682", "userPerceivedCrashRate", 0.15, 300),
            ]
        )
        runner = FakePostHog(pendant=[], wedges=[])
        verdict = health.evaluate_build(
            "android",
            "1682",
            stage="hop",
            env={"TRAIN_HEALTH_OVERRIDE": "emergency override test"},
            vitals_client=client,
            posthog_runner=runner,
        )
        self.assertEqual(verdict.action, "proceed")
        self.assertTrue(verdict.overridden)
        self.assertIn("TRAIN_HEALTH_OVERRIDE", verdict.summary)

    def test_ios_admit_passes_when_crashlytics_not_enabled_and_beta_thin(self):
        runner = FakePostHog(pendant=[], wedges=[])
        verdict = health.evaluate_build("ios", "1695", stage="admit", env={}, posthog_runner=runner)
        self.assertEqual(verdict.action, "proceed")
        self.assertFalse(verdict.should_hold)


class PostHogCanarySyncTests(unittest.TestCase):
    def test_sync_patches_only_functions_with_canary_schema_and_changed_value(self):
        calls: list[tuple[str, str, dict | None]] = []

        def fake_http(method: str, url: str, body: dict | None = None) -> dict:
            calls.append((method, url, body))
            if method == "GET":
                if health.POSTHOG_CANARY_HOG_FUNCTIONS[0] in url:
                    return {
                        "inputs_schema": [{"key": "keep"}, {"key": "canaryBuilds"}],
                        "inputs": {
                            "keep": {"value": ["A"], "bytecode": ["x"]},
                            "canaryBuilds": {"value": "1690", "bytecode": ["y"]},
                        },
                    }
                if health.POSTHOG_CANARY_HOG_FUNCTIONS[1] in url:
                    return {
                        "inputs_schema": [{"key": "canaryBuilds"}],
                        "inputs": {"canaryBuilds": {"value": "1695,1696"}},
                    }
                return {"inputs_schema": [{"key": "percentage"}], "inputs": {"percentage": {"value": 2}}}
            return {"ok": True}

        ok, msg = health.sync_posthog_canary_builds(["1696", "1695", "invalid", "1695"], http_request=fake_http)
        self.assertTrue(ok)
        self.assertIn("updated=1", msg)
        self.assertIn("skipped_no_schema=1", msg)
        patches = [c for c in calls if c[0] == "PATCH"]
        self.assertEqual(len(patches), 1)
        patched_inputs = patches[0][2]["inputs"]
        self.assertEqual(patched_inputs["canaryBuilds"]["value"], "1695,1696")
        self.assertNotIn("bytecode", patched_inputs["canaryBuilds"])
        # Unchanged inputs are preserved intact
        self.assertEqual(patched_inputs["keep"]["value"], ["A"])

    def test_platform_scoped_sync_preserves_other_platform_entries(self):
        patched = []

        def fake_http(method: str, url: str, body: dict | None = None) -> dict:
            if method == "GET":
                return {
                    "inputs_schema": [{"key": "canaryBuilds"}],
                    "inputs": {"canaryBuilds": {"value": "android:1696,ios:1690"}},
                }
            patched.append(body["inputs"]["canaryBuilds"]["value"])
            return {"ok": True}

        ok, _ = health.sync_posthog_canary_builds(["1695"], platform="ios", http_request=fake_http)
        self.assertTrue(ok)
        self.assertEqual(patched[0], "android:1696,ios:1695")
        # Clearing android removes android:* while keeping ios:1695
        patched.clear()
        ok, _ = health.sync_posthog_canary_builds([], platform="android", http_request=fake_http)
        self.assertTrue(ok)
        self.assertEqual(patched[0], "ios:1690")


if __name__ == "__main__":
    unittest.main()
