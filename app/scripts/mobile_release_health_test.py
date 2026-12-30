#!/usr/bin/env python3
"""Offline unit tests for the unified mobile release health gate (no network)."""

from __future__ import annotations

import importlib.util
import io
from contextlib import redirect_stdout
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from datetime import date
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_SCRIPT_DIR))

_SPEC = importlib.util.spec_from_file_location("mobile_release_health", _SCRIPT_DIR / "mobile_release_health.py")
health = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = health
_SPEC.loader.exec_module(health)

import mobile_daily_train as train  # noqa: E402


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
        older: dict | None = None,
    ):
        self.older = older or {}  # version code -> its issues, or the error of that search
        self.queries: list[dict] = []
        self.daily_crash_rows = daily_crash_rows or []
        self.daily_anr_rows = daily_anr_rows or []
        self.hourly_crash_rows = hourly_crash_rows or []
        self.hourly_anr_rows = hourly_anr_rows or []
        self.issues = issues or []
        self.error = error
        self.issue_queries: list[str] = []
        self.issue_days: list[int] = []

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
        self.queries.append(body)
        period = body["timelineSpec"]["aggregationPeriod"]
        if name == "crashRateMetricSet":
            return {"rows": self.daily_crash_rows if period == "DAILY" else self.hourly_crash_rows}
        return {"rows": self.daily_anr_rows if period == "DAILY" else self.hourly_anr_rows}

    def search_error_issues(self, version_code: str, start_date: date, end_date: date):
        self.issue_queries.append(version_code)
        self.issue_days.append((end_date - start_date).days)
        found = self.older.get(version_code, self.issues)
        if isinstance(found, Exception):
            raise found
        return found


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

    def test_hourly_breach_halts_even_when_daily_average_looks_calm(self):
        client = FakePlayVitalsClient(
            daily_crash_rows=[
                _vitals_row("1500", "userPerceivedCrashRate", 0.010, 500),
                _vitals_row("1700", "userPerceivedCrashRate", 0.012, 200),
            ],
            hourly_crash_rows=[
                _vitals_row("1700", "userPerceivedCrashRate", 0.250, 100),
            ],
        )
        res = health.check_play_vitals("1700", stage="hop", client=client)
        self.assertEqual(res.action, "halt")
        self.assertIn("HOURLY crash 25.00%", res.reason)

    def test_observed_wedges_with_zero_ended_sessions_holds_even_on_admit(self):
        runner = FakePostHog(
            pendant=[],
            wedges=[["iOS", "1705", 20.0, 20]],
        )
        res = health.check_capture_health("ios", "1705", stage="admit", runner=runner)
        self.assertEqual(res.action, "hold")
        self.assertIn("20 observed capture-wedge users with 0 ended pendant sessions", res.reason)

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

    def test_thin_vitals_sample_admits_clean_but_halts_crashing_and_holds_on_hop(self):
        clean_client = FakePlayVitalsClient(
            daily_crash_rows=[_vitals_row("1500", "userPerceivedCrashRate", 0.012, 500)],
            hourly_crash_rows=[_vitals_row("1696", "userPerceivedCrashRate", 0.010, 12)],
        )
        admit_clean = health.check_play_vitals("1696", stage="admit", client=clean_client)
        self.assertEqual(admit_clean.action, "proceed")
        self.assertIn("admitted for initial rollout", admit_clean.reason)
        # Thin sample ALREADY crashing above floor must HALT even on stage="admit" (F10)!
        bad_client = FakePlayVitalsClient(
            daily_crash_rows=[_vitals_row("1500", "userPerceivedCrashRate", 0.012, 500)],
            hourly_crash_rows=[_vitals_row("1696", "userPerceivedCrashRate", 0.79, 19)],
        )
        admit_bad = health.check_play_vitals("1696", stage="admit", client=bad_client)
        self.assertEqual(admit_bad.action, "halt")
        self.assertIn("thin-sample BREACH", admit_bad.reason)
        # On stage="hop", <20 users MUST hold rather than wave a build through!
        hop_res = health.check_play_vitals("1696", stage="hop", client=bad_client)
        self.assertEqual(hop_res.action, "hold")
        self.assertIn("holding hop", hop_res.reason)
        self.assertIn("79.0%", hop_res.reason)
        self.assertFalse(hop_res.details["thin_only"])
        self.assertTrue(health.check_play_vitals("1696", stage="hop", client=clean_client).details["thin_only"])

    def test_thin_calm_daily_row_cannot_mask_breaching_hourly_row(self):
        masked_client = FakePlayVitalsClient(
            daily_crash_rows=[_vitals_row("1696", "userPerceivedCrashRate", 0.005, 15)],
            hourly_crash_rows=[_vitals_row("1696", "userPerceivedCrashRate", 0.30, 18)],
        )
        admit = health.check_play_vitals("1696", stage="admit", client=masked_client)
        self.assertEqual(admit.action, "halt")
        self.assertIn("thin-sample BREACH", admit.reason)
        self.assertIn("HOURLY observed crash=30.0%", admit.reason)
        hop = health.check_play_vitals("1696", stage="hop", client=masked_client)
        self.assertEqual(hop.action, "hold")
        self.assertIn("30.0%", hop.reason)

    def test_eligible_calm_daily_row_cannot_mask_thin_breaching_hourly_row(self):
        client = FakePlayVitalsClient(
            daily_crash_rows=[_vitals_row("1696", "userPerceivedCrashRate", 0.004, 400)],
            hourly_crash_rows=[_vitals_row("1696", "userPerceivedCrashRate", 0.25, 12)],
        )
        admit = health.check_play_vitals("1696", stage="admit", client=client)
        self.assertEqual(admit.action, "halt")
        self.assertIn("thin-sample BREACH (HOURLY thin window (12 users): crash 25.0% > floor 2.5%", admit.reason)
        self.assertNotIn("ANR", admit.reason.split("thin-sample BREACH", 1)[1])
        hop = health.check_play_vitals("1696", stage="hop", client=client)
        self.assertEqual(hop.action, "hold")
        calm = FakePlayVitalsClient(
            daily_crash_rows=[_vitals_row("1696", "userPerceivedCrashRate", 0.004, 400)],
            hourly_crash_rows=[_vitals_row("1696", "userPerceivedCrashRate", 0.01, 12)],
        )
        self.assertEqual(health.check_play_vitals("1696", stage="hop", client=calm).action, "proceed")

    def test_parse_vitals_rows_weights_multi_day_and_paginates(self):
        pages = [
            {"rows": [_vitals_row("1500", "userPerceivedCrashRate", 0.01, 100)], "nextPageToken": "p2"},
            {"rows": [_vitals_row("1500", "userPerceivedCrashRate", 0.03, 300)]},
        ]

        class PaginatedClient(FakePlayVitalsClient):
            def query_metric_set(self, name: str, body: dict) -> dict:
                if name == "crashRateMetricSet" and body["timelineSpec"]["aggregationPeriod"] == "DAILY":
                    return pages[1] if body.get("pageToken") == "p2" else pages[0]
                return {"rows": []}

        daily, _, latest = health.fetch_play_vitals_stats(PaginatedClient())
        self.assertEqual(latest, date(2026, 12, 4))
        # User-weighted mean: (0.01*100 + 0.03*300) / 400 = 0.025
        self.assertAlmostEqual(daily["1500"].crash_rate, 0.025, places=6)
        self.assertEqual(daily["1500"].distinct_users, 300)

    def test_vitals_api_error_holds_without_halting(self):
        client = FakePlayVitalsClient(error=health.ReleaseHealthError("Play Vitals HTTP 403"))
        res = health.check_play_vitals("1701", stage="hop", client=client)
        self.assertEqual(res.action, "hold")
        self.assertIn("403", res.reason)


class CaptureHealthThinSampleTests(unittest.TestCase):
    def test_evaluate_build_warns_for_sampled_canary_on_admit_and_hop(self):
        runner = FakePostHog(
            pendant=[["iOS", "1695", "1.0.606", 125, 27, 2]],
            wedges=[["iOS", "1695", 50.0, 1, 1]],
        )
        for stage in ("admit", "hop"):
            with self.subTest(stage=stage), self.assertLogs(health.LOGGER, level="WARNING") as logs:
                verdict = health.evaluate_build("ios", "1695", stage=stage, env={}, posthog_runner=runner)
                capture = next(check for check in verdict.checks if check.name == "capture_health")
                self.assertEqual(capture.action, "proceed")
                self.assertEqual(capture.details["sampled_events"], 3)
                warning = capture.details["warning"]
                self.assertIn(f"CANARY_SAMPLING_DRIFT iOS build 1695 ({stage})", warning)
                self.assertIn(warning, logs.output[0])

    def test_sampled_wedge_warns_even_without_a_pendant_denominator(self):
        runner = FakePostHog(pendant=[], wedges=[["iOS", "1695", 50.0, 1, 1]])
        with self.assertLogs(health.LOGGER, level="WARNING"):
            result = health.check_capture_health("ios", "1695", stage="hop", runner=runner)
        self.assertEqual(result.action, "proceed")
        self.assertEqual(result.details["sampled_events"], 1)
        self.assertIn("CANARY_SAMPLING_DRIFT", result.details["warning"])

    def test_sampled_baseline_and_other_platform_do_not_warn_for_unsampled_canary(self):
        runner = FakePostHog(
            pendant=[
                ["iOS", "1695", "1.0.606", 30, 30, 0],
                ["iOS", "1690", "1.0.605", 1000, 20, 20],
                ["Android", "1695", "1.0.606", 50, 1, 1],
            ],
            wedges=[["iOS", "1695", 1.0, 1, 0]],
        )
        with self.assertNoLogs(health.LOGGER, level="WARNING"):
            verdict = health.evaluate_build("ios", "1695", stage="admit", env={}, posthog_runner=runner)
        capture = next(check for check in verdict.checks if check.name == "capture_health")
        self.assertEqual(capture.details["sampled_events"], 0)
        self.assertNotIn("warning", capture.details)

    def test_admit_passes_with_zero_pendant_users(self):
        runner = FakePostHog(
            pendant=[["Android", "1500", "1.0.573", 500.0, 10]],
            wedges=[["Android", "1500", 50.0, 1]],
        )
        res = health.check_capture_health("android", "1696", stage="admit", runner=runner)
        self.assertEqual(res.action, "proceed")
        self.assertIn("thin-sample admitted", res.reason)

    def test_hop_allows_zero_pendant_users(self):
        runner = FakePostHog(pendant=[], wedges=[])
        res = health.check_capture_health("ios", "1695", stage="hop", runner=runner)
        self.assertEqual(res.action, "proceed")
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
        res = health.check_capture_health("android", "1682", stage="admit", runner=runner)
        self.assertEqual(res.action, "proceed")
        hop_res = health.check_capture_health("android", "1682", stage="hop", runner=runner)
        self.assertEqual(hop_res.action, "proceed")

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
                ["Android", "1500", "1.0.573", 1250.0, 25],
            ],
            wedges=[
                ["Android", "1682", 150.0, 3],  # 25% rate, 75/day
                ["Android", "1500", 625.0, 12],  # 50% baseline rate
            ],
        )
        res = health.check_capture_health("android", "1682", stage="admit", runner=runner)
        self.assertEqual(res.action, "proceed")
        hop_res = health.check_capture_health("android", "1682", stage="hop", runner=runner)
        self.assertEqual(hop_res.action, "proceed")


def firebase_row(build="1700", **kwargs):
    return dict({"build": build, "installs": 100, "native_fatals": 0, "fatal_installs": 0,
                 "anr_installs": 0, "age_minutes": 5, "session_age_minutes": 5, "unattributed_errors": 0}, **kwargs)


class AndroidNativeTests(unittest.TestCase):
    def evaluate(self, client, *, build="1783", stage="hop", rows=None):
        return health.evaluate_build(
            "android", build, stage=stage, env={"TRAIN_HEALTH_OVERRIDE": "must not bypass"},
            vitals_client=client, posthog_runner=FakePostHog([], []),
            bq_query=lambda *_: [firebase_row(build)] if rows is None else rows,
        )

    def test_thin_play_hop_needs_twenty_clean_firebase_installs(self):
        thin = FakePlayVitalsClient(hourly_crash_rows=[_vitals_row("1901", "userPerceivedCrashRate", 0.0, 10)])
        covered = self.evaluate(thin, build="1901", rows=[firebase_row("1901", installs=35)])
        self.assertEqual(covered.action, "proceed")
        self.assertFalse(covered.overridden)
        self.assertIn("minimum met by 35 Firebase installs", covered.summary)
        for row in (firebase_row("1901", installs=19), firebase_row("1901", installs=400, anr_installs=1)):
            held = self.evaluate(thin, build="1901", rows=[row])
            self.assertEqual(held.action, "hold")
            self.assertTrue(train.hop_held(held, 48))
        unreadable = self.evaluate(FakePlayVitalsClient(error=RuntimeError("503")), build="1901",
                                   rows=[firebase_row("1901", installs=35)])
        self.assertTrue(train.hop_held(unreadable, 48))

    def test_quiet_thin_vitals_can_use_fresh_clean_installs_for_one_hop(self):
        for users in (0, 10, 19):
            rows = [_vitals_row("1783", "userPerceivedCrashRate", 0, users)] if users else []
            client = FakePlayVitalsClient(hourly_crash_rows=rows)
            with self.subTest(users=users):
                verdict = self.evaluate(client, rows=[firebase_row("1783", installs=20, age_minutes=120, session_age_minutes=120)])
                self.assertEqual(verdict.action, "proceed")
                self.assertFalse(verdict.overridden)
                self.assertIn(f"{users} users", verdict.summary)
                self.assertIn("minimum met by 20 Firebase installs", verdict.summary)
                self.assertNotIn("minimum met by", self.evaluate(client, stage="admit").summary)

    def test_thin_vitals_needs_independent_clean_firebase_evidence(self):
        for sample in (dict(installs=19), dict(age_minutes=121), dict(session_age_minutes=121),
                       dict(session_age_minutes=-1), dict(session_age_minutes=None),
                       dict(anr_installs=1), dict(fatal_installs=1), dict(unattributed_errors=1)):
            with self.subTest(sample=sample):
                rows = [firebase_row("1783", **sample), firebase_row("1727")]
                verdict = self.evaluate(FakePlayVitalsClient(), rows=rows)
                self.assertTrue(verdict.should_hold)
                self.assertTrue(train.hop_held(verdict, 48))
        self.assertTrue(self.evaluate(FakePlayVitalsClient(), rows=[firebase_row("1783", native_fatals=1)]).should_halt)

    def test_clean_firebase_cannot_replace_incomplete_play_reads(self):
        client = FakePlayVitalsClient()
        with patch.object(client, "metric_set", return_value={}):
            self.assertTrue(self.evaluate(client).should_hold)
        with patch.object(client, "query_metric_set", return_value={"nextPageToken": "more"}):
            self.assertTrue(self.evaluate(client).should_hold)

    def test_clean_firebase_never_masks_thin_play_errors(self):
        for client in (
            FakePlayVitalsClient(hourly_anr_rows=[_vitals_row("1783", "userPerceivedAnrRate", .001, 10)]),
            FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1783", "userPerceivedCrashRate", .1, 5)]),
            FakePlayVitalsClient(issues=[health.VitalsErrorIssue("CRASH", 1, 1, "", "Java")]),
        ):
            self.assertTrue(self.evaluate(client).should_hold)
        signal = health.VitalsErrorIssue("CRASH", 1, 1, "", "SIGILL")
        self.assertTrue(self.evaluate(FakePlayVitalsClient(issues=[signal])).should_halt)

    def sherpa_verdict(self, *, build="1795", stage="hop", client=None, sample=None, proof=None):
        incident = dict(installs="1", accounts="1", prior_accounts="1", prior_matches="173",
                        anchors="2", events="2", other_fatals="0")
        row = firebase_row(build, installs=4, fatal_installs=1, native_fatals=2)
        row.update(sample or {})

        def read(project, sql):
            if "native_fatals" in sql:
                return [row]
            if isinstance(proof, Exception):
                raise proof
            return [{**incident, **(proof or {})}]

        return health.evaluate_build(
            "android", build, stage=stage, env={"TRAIN_HEALTH_OVERRIDE": "no bypass"},
            vitals_client=client or FakePlayVitalsClient(), posthog_runner=FakePostHog([], []), bq_query=read,
        )

    def test_1795_known_install_still_counts_towards_rates(self):
        verdict = self.sherpa_verdict()
        self.assertEqual(verdict.action, "hold")
        self.assertTrue(train.hop_held(verdict, 48))
        self.assertIn("fatal_installs=1/4", verdict.summary)
        self.assertIn("Sherpa", verdict.summary)
        self.assertFalse(verdict.overridden)
        self.assertTrue(self.sherpa_verdict(sample={"installs": 20}).should_halt)
        self.assertTrue(self.sherpa_verdict(sample={"installs": 100, "anr_installs": 10}).should_halt)
        self.assertEqual(self.sherpa_verdict(sample={"installs": 100}).action, "hold")
        clear = FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1795", "userPerceivedCrashRate", 0, 20)])
        self.assertEqual(self.sherpa_verdict(client=clear, sample={"installs": 100}).action, "proceed")

    def test_1795_exception_needs_original_incident_and_no_spread(self):
        for case in (
            dict(build="1796"), dict(stage="admit"), dict(sample={"fatal_installs": 2}),
            dict(proof={"installs": "2"}), dict(proof={"accounts": "2"}), dict(proof={"accounts": "0"}),
            dict(proof={"other_fatals": "1"}), dict(proof={"anchors": "1"}), dict(proof={"prior_matches": "0"}),
            dict(proof={"prior_accounts": "0"}), dict(proof={"events": "1"}), dict(proof={"anchors": None}),
            dict(proof=RuntimeError("query failed")),
        ):
            with self.subTest(case=case):
                self.assertTrue(self.sherpa_verdict(**case).should_halt)

    def test_1795_any_play_issue_or_nonzero_rate_restores_native_halt(self):
        for client in (
            FakePlayVitalsClient(issues=[health.VitalsErrorIssue("CRASH", 1, 1, "", "SIGABRT")]),
            FakePlayVitalsClient(issues=[health.VitalsErrorIssue("CRASH", 1, 1, "", "Java")]),
            FakePlayVitalsClient(hourly_anr_rows=[_vitals_row("1795", "userPerceivedAnrRate", .001, 3)]),
            FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1795", "userPerceivedCrashRate", .001, 30)]),
            FakePlayVitalsClient(error=RuntimeError("API unavailable")),
        ):
            with self.subTest(client=client):
                self.assertTrue(self.sherpa_verdict(client=client).should_halt)

    def test_native_issues_beat_calm_and_missing_vitals_at_every_stage(self):
        for stage in ("admit", "hop"):
            for issue_id, cause, location in [
                (health.SHERPA_DECODE_ISSUE, "", ""),
                ("new", "libsherpa-onnx-c-api.so", ""),
                ("new", "", "SherpaOnnxDecodeOfflineStream"),
                ("new", "SIGABRT", "other"),
            ]:
                with self.subTest(stage=stage, signature=(issue_id, cause, location)):
                    client = FakePlayVitalsClient(
                        issues=[health.VitalsErrorIssue("CRASH", 2, 1, location, cause, issue_id)],
                        daily_crash_rows=[_vitals_row("1783", "userPerceivedCrashRate", 0, 400)] if stage == "hop" else [],
                    )
                    verdict = self.evaluate(client, stage=stage)
                    self.assertTrue(verdict.should_halt)
                    self.assertFalse(verdict.overridden)
                    self.assertEqual(client.issue_queries, ["1783"])

    def test_transient_vitals_read_recovers_without_repeating_the_rollout(self):
        client = health.PlayVitalsClient("unused")
        for code in (502, 503, 504):
            error = health.urllib.error.HTTPError("reporting", code, "busy", {}, io.BytesIO())
            with self.subTest(code=code), patch.object(health.time, "sleep") as pause, patch.object(
                health.urllib.request, "urlopen", side_effect=[error, io.BytesIO(b'{"rows": []}')]
            ) as call:
                self.assertEqual(client.query_metric_set("anrRateMetricSet", {"pageToken": "next"}), {"rows": []})
                pause.assert_called_once_with(2)
                self.assertEqual(call.call_count, 2)
                self.assertEqual(call.call_args_list[0], call.call_args_list[1])

    def test_vitals_retry_never_repeats_a_write(self):
        client = health.PlayVitalsClient("unused")
        error = health.urllib.error.HTTPError("reporting", 503, "busy", {}, io.BytesIO())
        with patch.object(health.urllib.request, "urlopen", side_effect=error) as call:
            with self.assertRaises(health.ReleaseHealthError):
                client._request("POST", "/not-a-query", {})
            call.assert_called_once()

    def test_failed_vitals_read_still_holds_and_retry_after_is_respected(self):
        for code, headers, attempts in [(503, {}, 2), (503, {"Retry-After": "60"}, 1), (403, {}, 1)]:
            errors = [health.urllib.error.HTTPError("reporting", code, "error", headers, io.BytesIO()) for _ in range(3)]
            client = health.PlayVitalsClient("unused")
            with self.subTest(code=code, headers=headers), patch.object(health.time, "sleep") as pause, patch.object(
                health.urllib.request, "urlopen", side_effect=errors
            ) as call, patch.object(client, "search_error_issues", return_value=[]):
                verdict = self.evaluate(client)
                self.assertTrue(verdict.should_hold)
                self.assertTrue(train.hop_held(verdict, 48))
                self.assertEqual(call.call_count, attempts)
                self.assertEqual(pause.call_count, attempts - 1)

    def test_play_pagination_uses_exact_version_even_when_daily_data_lags(self):
        client = health.PlayVitalsClient("unused")
        row = dict(name="apps/example/" + health.SHERPA_DECODE_ISSUE, type="CRASH",
                   errorReportCount="2", distinctUsers="1", location="SIGABRT")
        with patch.object(client, "_request", side_effect=[
            {"errorIssues": [dict(row, name="apps/example/other", location="Java")], "nextPageToken": "more"},
            {"errorIssues": [row]},
        ]) as call:
            issues = client.search_error_issues("1776", date(2026, 12, 9), date(2026, 12, 16))
            self.assertEqual([i.native_crash for i in issues], [False, True])
            params = parse_qs(urlsplit(call.call_args.args[1]).query)
            self.assertEqual(params["pageToken"], ["more"])
            self.assertEqual(params["filter"], ["versionCode = 1776"])
            self.assertEqual(params["interval.endTime.timeZone.id"], ["UTC"])

    def test_incomplete_issue_search_never_expires(self):
        client = health.PlayVitalsClient("unused")
        for payload in ({"errorIssues": [{}]}, {"nextPageToken": "more", "errorIssues": []}):
            with patch.object(client, "_request", return_value=payload), patch.object(
                health, "fetch_play_vitals_stats", return_value=({}, {}, date.today())
            ):
                verdict = self.evaluate(client)
                self.assertEqual(verdict.action, "hold")
                self.assertTrue(train.hop_held(verdict, 48))

    def test_rate_and_native_sources_cannot_mask_each_other(self):
        client = FakePlayVitalsClient(daily_anr_rows=[_vitals_row("1783", "userPerceivedAnrRate", .12, 100)])
        with patch.object(client, "search_error_issues", side_effect=RuntimeError("503")):
            self.assertTrue(self.evaluate(client).should_halt)
        crash = health.VitalsErrorIssue("CRASH", 1, 1, "SIGABRT", "")
        self.assertTrue(self.evaluate(FakePlayVitalsClient(issues=[crash], error=RuntimeError("503"))).should_halt)

    def test_firebase_freshness_uses_both_receipts_separately_from_incident_time(self):
        def read(project, sql):
            sql = " ".join(sql.split())
            for dataset in ("firebase_sessions", "firebase_crashlytics"):
                table = f"`{project}.{dataset}.com_friend_ios_ANDROID_REALTIME`"
                self.assertIn(f"SELECT MAX(received_timestamp) FROM {table}", sql)
                self.assertIn(f"FROM {table} WHERE event_timestamp >=", sql)
            self.assertIn("OR instance_id IS NULL, NULL, event_timestamp)) AS latest_install", sql)
            self.assertIn("TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), latest_install, MINUTE) AS session_age_minutes", sql)
            self.assertIn("LEAST(", sql)
            return [firebase_row("1783", age_minutes=120)]

        for stage in ("admit", "hop"):
            result = health.check_android_crashlytics("1783", stage=stage, baseline_build=None, env={}, bq_query=read)
            self.assertEqual(result.action, "proceed", result.reason)
            for age in (None, -1, 121):
                with self.subTest(stage=stage, age=age):
                    result = health.check_android_crashlytics(
                        "1783", stage=stage, baseline_build=None, env={},
                        bq_query=lambda *_: [firebase_row("1783", age_minutes=age)],
                    )
                    self.assertEqual(result.action, "hold")

    def test_firebase_ndk_and_anr_are_independent_vetoes(self):
        client = FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1783", "userPerceivedCrashRate", 0, 200)])
        for row in (firebase_row("1783", native_fatals=1, installs=0), firebase_row("1783", anr_installs=4)):
            for stage in ("admit", "hop"):
                verdict = self.evaluate(client, stage=stage, rows=[row, firebase_row("1727", anr_installs=1)])
                self.assertTrue(verdict.should_halt)
        for rows in ([], [firebase_row("1727")], [firebase_row("1783", age_minutes=180)]):
            verdict = self.evaluate(client, rows=rows)
            self.assertTrue(train.hop_held(verdict, 48))
        self.assertEqual(self.evaluate(client).action, "proceed")
        self.assertTrue(self.evaluate(client, build="1771", stage="admit").should_halt)

    def test_credential_error_does_not_look_like_zero_crashes(self):
        client = FakePlayVitalsClient()
        verdict = health.evaluate_build("android", "1783", stage="admit", env={"TRAIN_HEALTH_OVERRIDE": "reason"},
                                        vitals_client=client, posthog_runner=FakePostHog([], []))
        self.assertEqual(verdict.action, "hold")
        self.assertFalse(verdict.overridden)


class AndroidOnePhoneTests(unittest.TestCase):
    """Rule for builds after 1927: one phone pauses, two phones with one new cause halt."""

    BUILD, CALM = "1950", [_vitals_row("1950", "userPerceivedCrashRate", 0, 400)]

    def evaluate(self, *, day=None, life=(), issues=(), client=None, stage="hop", decision="", build=BUILD, installs=400, days=(400, 9000, 900, 899, 9000)):
        def read(_, sql):
            if "GROUPING SETS" not in sql:
                return [firebase_row(build, **{"installs": installs, **(day or {})}), firebase_row("1877", installs=9000)]
            if isinstance(life, Exception):
                raise life
            rows = [*life, self.seen("none", "session", installs, build), self.seen("none", "session", 9000, "1877"),
                    self.seen("none", "session", 90, "1841"), self.seen("none", "session", 50, "1851"),
                    self.seen("none", "session", 90, "1835")]
            totals = {}
            for row in rows:
                key = (row["build"], row["kind"])
                totals[key] = totals.get(key, 0) + row["phones"]
            used = dict(zip((build, "1877", "1841", "1851", "1835"), days))
            shown = [self.seen(None, k, n, b, phone_days=used.get(b, n) if k == "session" else n) for (b, k), n in totals.items()]
            return [*(row for row in rows if row["kind"] != "session"), *shown[::-1]]

        client = client or FakePlayVitalsClient(daily_crash_rows=self.CALM, issues=list(issues))
        return health.evaluate_build(
            "android", build, stage=stage, env={"ANDROID_HOLD_DECISION": decision, "TRAIN_HEALTH_OVERRIDE": "no bypass"},
            vitals_client=client, posthog_runner=FakePostHog([], []), bq_query=read,
        )

    @staticmethod
    def seen(issue="aaa", kind="anr", phones=1, build=BUILD, all_phones=None, phone_days=0):
        return dict(build=build, kind=kind, one_issue=issue, phones=phones, phone_days=phone_days,
                    all_phones=phones if all_phones is None else all_phones)

    @staticmethod
    def play(issue="p1", users=1, kind="CRASH", cause="Java"):
        return health.VitalsErrorIssue(kind, 3, users, "", cause, issue)

    def assert_paused(self, verdict, *issues):
        self.assertEqual(verdict.action, "hold", verdict.summary)
        self.assertFalse(verdict.overridden)
        self.assertTrue(train.hop_held(verdict, 1000) if verdict.stage == "hop" else True)
        self.assertTrue(verdict.summary.endswith(f"ANDROID_HOLD_DECISION to 1950:{','.join(issues)}"), verdict.summary)

    def test_one_phone_pauses_at_any_size_and_age(self):
        for stage in ("admit", "hop"):
            for kind in ("anr", "fatal"):
                for installs in (1, 30, 50_000):
                    with self.subTest(stage=stage, kind=kind, installs=installs):
                        self.assert_paused(self.evaluate(life=[self.seen(kind=kind)], stage=stage, installs=installs), "aaa")
            for issue in (self.play(), self.play(kind="APPLICATION_NOT_RESPONDING"), self.play(cause="SIGABRT")):
                with self.subTest(stage=stage, issue=issue):
                    self.assert_paused(self.evaluate(issues=[issue], stage=stage), "p1")
        # Neither a missing install id nor a test device hides a native crash.
        native = self.evaluate(day={"native_fatals": 1}, life=[self.seen(kind="fatal", phones=0)])
        self.assert_paused(native, "aaa")
        self.assertEqual(self.evaluate(issues=[self.play(kind="NON_FATAL")]).action, "proceed")
        self.assertEqual(self.evaluate().action, "proceed")

    def test_old_crash_is_not_forgotten_without_fresh_sessions(self):
        self.assert_paused(self.evaluate(life=[self.seen()], stage="admit", installs=0), "aaa")

    def test_two_phones_with_one_cause_halt_even_after_a_decision(self):
        for decision in ("", "1950:aaa,p1"):
            for case in (dict(life=[self.seen(phones=2)]), dict(life=[self.seen(kind="fatal", phones=2)]),
                         dict(issues=[self.play(users=2)]), dict(issues=[self.play("p2", users=2)], life=[self.seen()])):
                with self.subTest(decision=decision, case=case):
                    verdict = self.evaluate(installs=50_000, decision=decision, **case)
                    self.assertTrue(verdict.should_halt)
                    self.assertNotIn("ANDROID_HOLD_DECISION", verdict.summary)

    def test_share_grows_only_beyond_chance(self):
        for phones, use, old_phones, old_use, grew in (
            (2, 300, 4, 9000, False), (2, 300, 3, 9000, True), (2, 40, 1, 690, True), (2, 45, 1, 690, False),
            (3, 60, 1, 690, True), (8, 900, 8, 900, False), (18, 900, 6, 900, False), (19, 900, 6, 900, True),
            (2, 0, 10, 9000, True), (2, 300, 10, 0, True), (2, 5000, 0, 9000, False),
        ):
            with self.subTest(phones=phones, use=use, old_phones=old_phones, old_use=old_use):
                self.assertEqual(health._share_grew(phones, use, old_phones, old_use), grew)

    def test_old_firebase_cause_pauses_until_its_share_grows(self):
        def case(phones, new=300, issue="aaa", days=(9000, 900, 899, 9000), decision="", **old):
            # The counts since this build started must not matter, only the whole history.
            rows = [self.seen(issue, phones=0, build=b[1:], all_phones=n) for b, n in old.items()]
            return self.evaluate(life=[self.seen(issue, phones=phones), *rows], days=(new, *days), decision=decision)
        verdict = case(2, b1877=7, b1841=3)
        self.assert_paused(verdict, "aaa-repeated")
        self.assertIn("aaa-repeated (2 in 300 phone-days, 3 in 900 on 1841, 7 in 9000 on 1877)", verdict.summary)
        # Growth is against the newest version, however bad or good the one before it was.
        self.assertTrue(case(2, b1877=2, b1841=500).should_halt)
        self.assert_paused(case(3, b1877=100), "aaa-repeated")
        # The version before it still shows that a rare cause is not new.
        self.assert_paused(case(2, 1500, b1841=1), "aaa-repeated")
        self.assertTrue(case(2, 900, b1841=1).should_halt)
        # The decision about the first phone does not cover the second one.
        self.assert_paused(case(2, b1877=11, decision="1950:aaa"), "aaa", "aaa-repeated")
        self.assertEqual(case(2, b1877=11, decision="1950:aaa-repeated").action, "proceed")
        # Neither a version before the last two nor one with little use makes a cause old.
        for old in ({"b1835": 90}, {"b1851": 90}, {}, {"b1877": 90, "issue": "unknown"}):
            with self.subTest(old=old):
                self.assertTrue(case(2, 5000, decision="1950:aaa,aaa-repeated,unknown", **old).should_halt)
        # 1851 was halted, so its use does not help either. 1877 with a tenth of the use of 1835 still counts.
        self.assertTrue(case(2, 5000, days=(9000, 900, 9000, 9000), b1851=90).should_halt)
        self.assert_paused(case(2, 100, days=(900, 0, 0, 9000), b1877=11), "aaa-repeated")
        self.assertTrue(case(2, 100, days=(899, 0, 0, 9000), b1877=11).should_halt)
        # An old cause does not cover a new one, and one phone needs no comparison.
        rows = [self.seen(phones=2), self.seen(phones=40, build="1877")]
        self.assertTrue(self.evaluate(life=[*rows, self.seen("bbb", phones=2)]).should_halt)
        self.assertTrue(self.evaluate(life=[rows[0], self.seen("bbb", phones=40, build="1877")]).should_halt)
        one = case(1, b1877=40)
        self.assert_paused(one, "aaa")
        self.assertNotIn("phone-days", one.summary)
        # In the first hours the build may have no use yet: an old cause pauses, a new one still halts.
        self.assert_paused(case(2, 0, b1877=40), "aaa-repeated")
        self.assertTrue(self.evaluate(life=[*rows, self.seen("bbb", phones=2)], days=(0, 9000, 900, 899, 9000)).should_halt)
        self.assertTrue(case(2, days=(0, 0, 0, 0), b1877=40).should_halt)

    def test_old_play_cause_pauses_until_its_share_grows(self):
        def case(users, old, decision="", new=300, more=()):
            hours = (("1950", new - 100), ("1950", 100), ("1877", 9000), ("1841", 900), ("1927", 9000), ("1835", 9000), ("1951", 99_999))
            client = FakePlayVitalsClient(
                hourly_anr_rows=[_vitals_row(vc, "userPerceivedAnrRate", 0, n) for vc, n in hours if new or vc != "1950"],
                issues=[self.play(users=users), *more],
                older={"1877": [], "1841": [], "1927": [self.play(users=90)], "1835": [self.play(users=90)], **old})
            return client, self.evaluate(client=client, decision=decision)
        def old(users):
            return {"1877": [self.play(users=users)], "1841": [self.play(users=1)]}
        client, verdict = case(2, old(7))
        self.assert_paused(verdict, "p1-repeated")
        self.assertIn("p1-repeated (2 in 300 phone-hours, 1 in 900 on 1841, 7 in 9000 on 1877)", verdict.summary)
        self.assertEqual((client.issue_queries, client.issue_days), (["1950", "1841", "1877"], [29] * 3))
        query = client.queries[-1]
        self.assertEqual((query["dimensions"], query["metrics"]), (["versionCode"], ["distinctUsers"]))
        start, end = (query["timelineSpec"][key] for key in ("startTime", "endTime"))
        self.assertEqual(end, {"year": 2026, "month": 12, "day": 4, "hours": 20, "timeZone": {"id": "UTC"}})
        self.assertIn((date.today() - date(start["year"], start["month"], start["day"])).days, (27, 28, 29))
        self.assert_paused(case(2, old(7), "1950:p1")[1], "p1", "p1-repeated")
        self.assertEqual(case(2, old(7), "1950:p1-repeated")[1].action, "proceed")
        for users, issues, new in ((2, old(2), 300), (5, old(20), 300), (2, {}, 5000)):
            with self.subTest(users=users, issues=issues, new=new):
                self.assertTrue(case(users, issues, "1950:p1,p1-repeated", new=new)[1].should_halt)
        # Play shows no hours of a build with under five users.
        self.assert_paused(case(2, old(7), new=0)[1], "p1-repeated")
        self.assertTrue(case(2, old(7), new=0, more=[self.play("p2", users=9)])[1].should_halt)
        self.assertEqual(len(case(1, old(40))[0].issue_queries), 1)

    def test_unreadable_earlier_versions_hold(self):
        def case(error, **kwargs):
            client = FakePlayVitalsClient(
                hourly_anr_rows=[_vitals_row(vc, "userPerceivedAnrRate", 0, n) for vc, n in (("1950", 5000), ("1877", 9000))],
                issues=[self.play(users=2), self.play("p2")], older={"1877": error})
            return self.evaluate(client=client, **kwargs)
        for error in (RuntimeError("503"), health.IssueSearchError("503", [self.play(users=10)])):
            verdict = case(error, decision="1950:p1,p1-repeated,p2")
            self.assertEqual(verdict.action, "hold")
            self.assertIn("Android 1950: p1 on several phones, earlier versions unreadable", verdict.summary)
            self.assert_paused(case(error), "p2")
        with patch.object(health, "_freshness_end", return_value=None):
            undated = case([self.play(users=10)], decision="1950:p1,p1-repeated,p2")
        self.assertEqual(undated.action, "hold")
        self.assertIn("p1 on several phones, earlier versions unreadable", undated.summary)
        # Everything else is still judged.
        self.assertTrue(case(RuntimeError("503"), life=[self.seen(phones=2)]).should_halt)

    def test_share_limit_leaves_room_for_small_numbers(self):
        life = [self.seen(str(n)) for n in range(2)]
        usual = [self.seen(str(n), build="1877") for n in range(60)]
        ids = "1950:0,1"
        # 2 of 110 against 60 of 9000 can be chance, 2 of 20 can not.
        self.assertEqual(self.evaluate(life=life + usual, installs=110, decision=ids).action, "proceed")
        self.assertTrue(self.evaluate(life=life + usual, installs=20, decision=ids).should_halt)
        self.assertTrue(self.evaluate(life=life, installs=110, decision=ids).should_halt)
        def play(users, *base):
            return self.vitals([(round(2 / users, 4), users)], metric="Anr", extra=base,
                               issues=[self.play(n, kind="APPLICATION_NOT_RESPONDING") for n in "01"])
        for base, action in (((.0067, 9000), "proceed"), ((.0001, 9000), "halt"), ((), "halt")):
            with self.subTest(base=base):
                self.assertEqual(self.evaluate(client=play(90, *base), decision=ids).action, action)
        # Seven calm-looking days add up, on either side.
        for new, base in (([(.02, 100)] * 7, [(.009, 9000)]), ([(.0444, 90)], [(.003, 150)] * 7)):
            client = self.vitals(new, metric="Anr", issues=[self.play(n, kind="APPLICATION_NOT_RESPONDING") for n in "0123"])
            client.daily_anr_rows += [_vitals_row("1877", "userPerceivedAnrRate", *row) for row in base]
            self.assertTrue(self.evaluate(client=client, decision="1950:0,1,2,3").should_halt)
            client.daily_anr_rows = [_vitals_row("1950", "userPerceivedAnrRate", *new[0]), _vitals_row("1877", "userPerceivedAnrRate", *base[0])]
            self.assertEqual(self.evaluate(client=client, decision="1950:0,1,2,3").action, "proceed")

    def test_share_is_compared_with_the_most_used_version(self):
        def case(installs, build="1945"):
            rows = [firebase_row("1950", installs=30), firebase_row("1877", installs=900), firebase_row(build, installs=installs)]
            return health.check_android_crashlytics("1950", stage="hop", baseline_build=None, env={},
                                                    bq_query=lambda _, sql: [] if "GROUPING SETS" in sql else rows)
        self.assertEqual([case(n).details["baseline"] for n in (899, 900)], ["1877", "1945"])
        self.assertEqual(case(9000, "1927").details["baseline"], "1877")
        client = self.vitals([(.05, 200)], issues=[self.play(str(n)) for n in range(10)], extra=(.007, 8000))
        client.daily_crash_rows.append(_vitals_row("1927", "userPerceivedCrashRate", .03, 9000))
        self.assertTrue(self.evaluate(client=client, decision="1950:" + ",".join("0123456789")).should_halt)

    def test_share_below_twice_the_previous_one_is_no_breach(self):
        life = [self.seen(str(n)) for n in range(23)]
        ids = "1950:" + ",".join(str(n) for n in range(23))
        usual = [self.seen("aaa", phones=270, build="1877")]
        self.assertTrue(health._share_grew(23, 400, 270, 9000))
        self.assertEqual(self.evaluate(life=life + usual, decision=ids).action, "proceed")
        self.assertTrue(self.evaluate(life=life, decision=ids).should_halt)
        for base, action in ((.03, "hold"), (.02, "halt")):
            client = self.vitals([(.05, 9000)], issues=[self.play()], extra=(base, 9000))
            self.assertEqual(self.evaluate(client=client).action, action)

    def test_many_phones_do_not_overflow(self):
        self.assertFalse(health._share_grew(2000, 9000, 2000, 9000))
        self.assertTrue(health._share_grew(2300, 9000, 2000, 9000))

    def test_crashes_without_an_issue_id_halt_in_any_row_order(self):
        rows = [self.seen("unknown", "anr", 2), self.seen("unknown", "fatal", 1)]
        for life in (rows, rows[::-1]):
            self.assertTrue(self.evaluate(life=life, installs=5000).should_halt)

    def test_different_causes_halt_only_above_the_previous_share(self):
        life = [self.seen("aaa"), self.seen("bbb")]
        self.assert_paused(self.evaluate(life=life, installs=400), "aaa", "bbb")
        self.assertTrue(self.evaluate(life=life, installs=100, decision="1950:aaa,bbb").should_halt)
        self.assertTrue(self.evaluate(life=life, installs=19, decision="1950:aaa,bbb").should_halt)
        play = FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1950", "userPerceivedCrashRate", .05, 100)],
                                    issues=[self.play(str(n)) for n in range(5)])
        self.assertTrue(self.evaluate(client=play).should_halt)
        play.daily_crash_rows.append(_vitals_row("1877", "userPerceivedCrashRate", .03, 400))
        self.assertEqual(self.evaluate(client=play).action, "hold")
        worse = [self.seen(str(n)) for n in range(5)]
        self.assertTrue(self.evaluate(life=worse, installs=300).should_halt)
        usual = [self.seen(str(n), build="1877") for n in range(90)]
        self.assertEqual(self.evaluate(life=worse + usual, installs=300).action, "hold")
        # The last 24 hours are judged on their own, so a long calm life cannot hide a bad day.
        self.assertTrue(self.evaluate(day={"anr_installs": 7}, life=RuntimeError("quota")).should_halt)
        self.assertTrue(self.evaluate(day={"anr_installs": 5, "installs": 100}, life=worse, installs=5000).should_halt)

    def test_one_phone_in_a_small_sample_is_not_a_share_breach(self):
        rows = [_vitals_row("1950", "userPerceivedCrashRate", .05, 20)]
        for client in (FakePlayVitalsClient(daily_crash_rows=rows, issues=[self.play()]),
                       FakePlayVitalsClient(hourly_crash_rows=rows, issues=[self.play()])):
            self.assert_paused(self.evaluate(client=client, day={"fatal_installs": 1}, installs=20), "p1")
        two = FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1950", "userPerceivedCrashRate", .1, 20)],
                                   issues=[self.play("p1"), self.play("p2")])
        self.assertTrue(self.evaluate(client=two).should_halt)
        # One phone can have two issues.
        both = FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1950", "userPerceivedCrashRate", .0357, 30)],
                                    issues=[self.play("p1"), self.play("p2")])
        for stage in ("admit", "hop"):
            self.assert_paused(self.evaluate(client=both, stage=stage), "p1", "p2")
            self.assertEqual(self.evaluate(client=both, stage=stage, decision="1950:p1,p2").action, "proceed")
        spread = FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1950", "userPerceivedCrashRate", .1, 200)],
                                      issues=[self.play()])
        self.assertTrue(self.evaluate(client=spread).should_halt)

    def test_only_a_decision_for_this_build_and_issue_ends_the_pause(self):
        both = dict(life=[self.seen()], issues=[self.play()])
        self.assertEqual(self.evaluate(decision="1950: aaa, p1", **both).action, "proceed")
        for decision in ("1950:p1", "1950:", "1950", "1951:aaa,p1", "aaa,p1", ":aaa,p1", "1950:aaa1,p1"):
            with self.subTest(decision=decision):
                self.assertEqual(self.evaluate(decision=decision, **both).action, "hold")
        self.assert_paused(self.evaluate(decision="1950:p1", **both), "aaa", "p1")

    def test_decided_crash_still_allows_a_hop_on_firebase_installs(self):
        def thin(rate=0.0, users=10):
            return FakePlayVitalsClient(hourly_crash_rows=[_vitals_row("1950", "userPerceivedCrashRate", rate, users)],
                                        issues=[self.play()])
        case = dict(life=[self.seen()], day={"anr_installs": 1})
        for client in (thin(), thin(.1)):
            verdict = self.evaluate(client=client, decision="1950:aaa,p1", **case)
            self.assertEqual(verdict.action, "proceed", verdict.summary)
            self.assertIn("minimum met by 400 Firebase installs", verdict.summary)
        self.assertEqual(self.evaluate(client=thin(), decision="1950:aaa,p1", installs=19, **case).action, "hold")
        self.assertEqual(self.evaluate(client=thin(), decision="1950:p1", **case).action, "hold")
        two = thin(.1)
        two.issues = [self.play("p1"), self.play("p2")]
        self.assertEqual(self.evaluate(client=two, decision="1950:aaa,p1,p2", **case).action, "proceed")
        self.assert_paused(self.evaluate(client=two, decision="1950:aaa,p1", **case), "aaa", "p1", "p2")

    def test_unreadable_evidence_holds(self):
        for verdict in (
            self.evaluate(life=RuntimeError("quota")),
            self.evaluate(life=[self.seen()], day={"age_minutes": 121}),
            self.evaluate(client=FakePlayVitalsClient(error=RuntimeError("503"), issues=[self.play()]), decision="1950:p1"),
        ):
            self.assertEqual(verdict.action, "hold", verdict.summary)
            self.assertTrue(train.hop_held(verdict, 1000))
        self.assertTrue(self.evaluate(life=[self.seen(phones=2)], day={"age_minutes": 121}).should_halt)
        for users in (10, 400):
            calm = self.vitals([(0, users)])
            self.assertEqual(self.evaluate(client=calm).action, "proceed")
            with patch.object(calm, "search_error_issues", side_effect=RuntimeError("503")):
                self.assertEqual(self.evaluate(client=calm).action, "hold")
        undated = FakePlayVitalsClient(issues=[self.play()])
        with patch.object(undated, "metric_set", return_value={}):
            self.assertEqual(self.evaluate(client=undated, decision="1950:p1").action, "hold")

    def test_play_issues_stay_visible_for_four_weeks(self):
        client = FakePlayVitalsClient(daily_crash_rows=self.CALM)
        with patch.object(client, "search_error_issues", return_value=[]) as search:
            self.evaluate(client=client)
            _, start, end = search.call_args.args
            self.assertEqual((end - start).days, 29)

    def vitals(self, daily=(), hourly=(), metric="Crash", extra=(), **kwargs):
        rows = {f"{period}_{metric.lower()}_rows": [_vitals_row("1950", f"userPerceived{metric}Rate", *row) for row in data]
                for period, data in (("daily", daily), ("hourly", hourly))}
        if extra:
            rows[f"daily_{metric.lower()}_rows"].append(_vitals_row("1877", f"userPerceived{metric}Rate", *extra))
        return FakePlayVitalsClient(**rows, **kwargs)

    def test_play_rate_of_several_phones_beats_a_late_issue_list(self):
        for stage, daily, hourly, action in (
            ("hop", (.05, 20), (.1, 40), "halt"), ("admit", (0, 400), (.32, 19), "halt"),
            ("admit", (.06, 17), (.5, 16), "halt"), ("hop", (0, 5), (.47, 19), "hold"),
        ):
            for decision in ("", "1950:p1"):
                with self.subTest(stage=stage, daily=daily, hourly=hourly, decision=decision):
                    client = self.vitals([daily], [hourly], issues=[self.play()])
                    self.assertEqual(self.evaluate(client=client, stage=stage, decision=decision).action, action)
        # One phone crashing in a quiet hour and again in a busy one is still one phone.
        repeats = self.vitals(hourly=[(1, 1)] * 9 + [(.025, 40)], issues=[self.play()])
        self.assert_paused(self.evaluate(client=repeats), "p1")

    def test_play_rate_without_a_listed_issue_pauses(self):
        for metric, issue in (("Crash", "play-unlisted-crash-1"), ("Anr", "play-unlisted-anr-1")):
            for row in ((.05, 20), (.0025, 400)):
                client = self.vitals(hourly=[row], metric=metric)
                self.assert_paused(self.evaluate(client=client), issue)
                self.assertEqual(self.evaluate(client=client, decision=f"1950:{issue}").action, "proceed")
        self.assertTrue(self.evaluate(client=self.vitals(hourly=[(.1, 40)])).should_halt)
        # More phones than the list explains need their own decision, and a higher count needs a new one.
        three = self.vitals([(.0075, 400)], issues=[self.play()])
        self.assert_paused(self.evaluate(client=three, decision="1950:p1,play-unlisted-crash-1"),
                           "p1", "play-unlisted-crash-1", "play-unlisted-crash-2")
        past = self.vitals(hourly=[(.1, 40), (0, 400)], issues=[self.play()])
        self.assert_paused(self.evaluate(client=past), "p1", "play-unlisted-crash-3")
        with patch.object(three, "search_error_issues", side_effect=RuntimeError("503")):
            self.assertEqual(self.evaluate(client=three, decision="1950:play-unlisted-crash-3").action, "hold")

    def test_play_rounding_never_turns_one_phone_into_two(self):
        # Play rounds users to tens below 100 and to hundreds above, and rates to four decimals.
        shown = lambda real: int(real / 10 + .5) * 10 if real < 100 else int(real / 100 + .5) * 100
        for real in range(5, 1000):
            self.assertEqual(health._fewest_phones(round(1 / real, 4), shown(real)), 1, real)
            if real >= 15:
                self.assertGreaterEqual(health._fewest_phones(round(2 / real, 4), shown(real)), 1 + (real % 100 < 50 or real < 100))
        self.assertEqual(health._fewest_phones(0, 400), 0)
        for stage in ("admit", "hop"):
            client = self.vitals([(.0455, 20)], [(.2, 10)], issues=[self.play()])
            self.assert_paused(self.evaluate(client=client, stage=stage), "p1")
            self.assertEqual(self.evaluate(client=client, stage=stage, decision="1950:p1").action, "proceed")

    def test_decision_ends_a_pause_on_a_small_bad_hour(self):
        client = self.vitals([(.0025, 400)], [(.1, 10)], issues=[self.play()])
        self.assert_paused(self.evaluate(client=client), "p1")
        self.assertEqual(self.evaluate(client=client, decision="1950:p1").action, "proceed")

    def test_pause_marker_stays_on_the_health_line(self):
        error = health.ReleaseHealthError('Play Vitals HTTP 400 on /anrRateMetricSet:query: {\n  "error": {\n')
        verdict = self.evaluate(client=FakePlayVitalsClient(error=error), life=[self.seen()])
        self.assert_paused(verdict, "aaa")
        self.assertNotIn("\n", verdict.summary)

    def test_play_issue_without_a_cause_can_be_decided(self):
        client = health.PlayVitalsClient("unused")
        rows = [dict(name="apps/x/p1", type="CRASH", errorReportCount="1", distinctUsers="1"),
                dict(name="apps/x/p2", type="NON_FATAL", errorReportCount="1", distinctUsers="9")]
        with patch.object(client, "_request", return_value={"errorIssues": rows}), patch.object(
            health, "fetch_play_vitals_stats", return_value=({}, {"1950": health.VitalsMetrics(0, 0, 400, "HOURLY")}, date.today())
        ):
            self.assert_paused(self.evaluate(client=client), "p1")
            self.assertEqual(self.evaluate(client=client, decision="1950:p1").action, "proceed")

    def test_failed_issue_search_keeps_what_it_read(self):
        def row(issue, users, cause="Java", kind="APPLICATION_NOT_RESPONDING"):
            return dict(name=f"apps/x/{issue}", type=kind, errorReportCount="9", distinctUsers=str(users), cause=cause)
        native = row("p1", 1, "SIGABRT", "CRASH")
        broken = health.ReleaseHealthError("503")
        for users, action in ((5, "halt"), (1, "hold")):
            for pages in ([{"errorIssues": [row("p2", users)], "nextPageToken": "n"}, broken],
                          [{"errorIssues": [native], "nextPageToken": "n"}, {"errorIssues": [row("p2", users)]}],
                          [{"errorIssues": [row("p2", users), row("p3", 1, "")]}],
                          [{"errorIssues": [row("p3", 1, ""), row("p2", users)]}]):
                client = health.PlayVitalsClient("unused")
                with self.subTest(users=users, pages=pages), patch.object(client, "_request", side_effect=pages), patch.object(
                    health, "fetch_play_vitals_stats", return_value=({}, {}, date.today())
                ), patch.object(health, "_old_play_issues", return_value={}):
                    self.assertEqual(self.evaluate(client=client, stage="admit", decision="1950:p1").action, action)

    def test_stale_or_absent_sessions_neither_halt_on_share_nor_hide_the_pause(self):
        two = [self.seen("aaa"), self.seen("bbb")]
        for stage in ("admit", "hop"):
            stale = dict(life=two, stage=stage, installs=30, day={"age_minutes": 600, "anr_installs": 2})
            self.assertEqual(self.evaluate(decision="1950:aaa,bbb", **stale).action, "hold")
            self.assert_paused(self.evaluate(**stale), "aaa", "bbb")
            self.assert_paused(self.evaluate(life=[self.seen()], stage=stage, installs=0, day={"anr_installs": 1}), "aaa")
            self.assertEqual(self.evaluate(life=two, stage=stage, installs=0, decision="1950:aaa,bbb").action, "hold")
        decided = dict(life=[self.seen()], installs=0, day={"anr_installs": 1}, decision="1950:aaa")
        self.assertEqual(self.evaluate(stage="admit", **decided).action, "proceed")
        self.assertEqual(self.evaluate(stage="hop", **decided).action, "hold")
        self.assertIn("unreadable", self.evaluate(life=RuntimeError("quota")).summary)

    def test_history_query_counts_phones_over_the_whole_life(self):
        queries = []
        health.check_android_crashlytics("1950", stage="hop", baseline_build="1877", env={},
                                         bq_query=lambda _, sql: queries.append(" ".join(sql.split())) or [])
        for text in ("firebase_sessions.com_friend_ios_ANDROID_REALTIME`", "firebase_crashlytics.com_friend_ios_ANDROID_REALTIME`",
                     "INTERVAL 28 DAY) AND SAFE_CAST(application.build_version AS INT64) <= 1950", "COUNT(DISTINCT IF(seen >= life.start, install, NULL)) AS phones, "
                     "COUNT(DISTINCT install) AS all_phones, "
                     "COUNT(DISTINCT CONCAT(install, CAST(DATE(seen) AS STRING))) AS phone_days",
                     "FROM events WHERE build='1950' ) life",
                     "LEAST(MIN(seen), TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR))",
                     "IF(error_type='ANR', 'anr', 'fatal'), IFNULL(NULLIF(issue_id, ''), 'unknown'), installation_uuid,",
                     "STARTS_WITH(t.signal_name, 'SIG')) ) OR (NOT IFNULL((device.model",
                     "AND (is_fatal OR error_type IN ('FATAL', 'ANR'))))",
                     "AS INT64) <= 1950 AND NOT IFNULL((device.model",
                     # BigQuery groups by an output name before a column, so the output must not be called `issue`.
                     "SELECT build, kind, issue AS one_issue,"):
            self.assertIn(text, queries[1])

    def test_released_builds_keep_their_rule(self):
        verdict = self.evaluate(build="1927", issues=[self.play(cause="")])
        self.assertEqual(verdict.action, "hold")
        self.assertIn("Play errorIssues unreadable (IssueSearchError)", verdict.summary)
        rows = [firebase_row("1927", installs=30), firebase_row("1877", installs=900), firebase_row("1901", installs=60)]
        check = health.check_android_crashlytics("1927", stage="hop", baseline_build=None, env={}, bq_query=lambda *_: rows)
        self.assertEqual(check.details["baseline"], "1901")
        self.assertTrue(self.evaluate(build="1927", day={"native_fatals": 1}, decision="1927:aaa").should_halt)
        self.assertTrue(self.evaluate(build="1927", issues=[self.play(cause="SIGABRT")], decision="1927:p1").should_halt)


def healthy_store(platform):
    if platform == "android":
        return {"env": {}}
    return dict(
        env={"CRASHLYTICS_BQ_PROJECT": "test"},
        bq_query=lambda *_: [{"build_version": "1700", "total_installs": 40, "crashed_installs": 0}],
    )


class EvaluateAndOverrideTests(unittest.TestCase):
    def setUp(self):
        reader = patch.object(health, "_query_crashlytics", return_value=[firebase_row()])
        reader.start()
        self.addCleanup(reader.stop)

    def test_neither_override_bypasses_android_crash_halt(self):
        client = FakePlayVitalsClient(
            daily_crash_rows=[
                _vitals_row("1500", "userPerceivedCrashRate", 0.01, 500),
                _vitals_row("1682", "userPerceivedCrashRate", 0.15, 300),
            ]
        )
        runner = FakePostHog(pendant=[], wedges=[])
        # Capture-only override must NOT bypass a Play Vitals crash halt!
        still_halt = health.evaluate_build(
            "android",
            "1682",
            stage="hop",
            env={"TRAIN_CAPTURE_HEALTH_OVERRIDE": "posthog down"},
            vitals_client=client,
            posthog_runner=runner,
        )
        self.assertEqual(still_halt.action, "halt")
        # Even the unified override must preserve a confirmed Android crash halt.
        verdict = health.evaluate_build(
            "android",
            "1682",
            stage="hop",
            env={"TRAIN_HEALTH_OVERRIDE": "emergency override test"},
            vitals_client=client,
            posthog_runner=runner,
        )
        self.assertTrue(verdict.should_halt)
        self.assertFalse(verdict.overridden)

    def test_capture_outage_waits_until_shared_deadline_and_warns_on_both_platforms(self):
        client = FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1700", "userPerceivedCrashRate", 0.01, 200)])
        for platform in ("ios", "android"):
            for runner in (None, FakePostHog([], [], error=RuntimeError("503"))):
                with self.subTest(platform=platform, runner=runner), redirect_stdout(io.StringIO()) as output:
                    admit = health.evaluate_build(platform, "1700", stage="admit", vitals_client=client, posthog_runner=runner, **healthy_store(platform))
                    hop = health.evaluate_build(platform, "1700", stage="hop", vitals_client=client, posthog_runner=runner, **healthy_store(platform))
                    self.assertTrue(train.hop_held(admit, 24))
                    self.assertEqual(hop.action, "hold")
                    self.assertTrue(train.hop_held(hop, 11.99))
                    self.assertEqual(output.getvalue(), "")
                    self.assertFalse(train.hop_held(hop, 12))
                    self.assertIn(f"TRAIN SUMMARY: {platform} 1700 CAPTURE HEALTH UNREADABLE", output.getvalue())
                    self.assertIn("after 12h", output.getvalue())

    def test_expired_capture_outage_never_expires_store_holds(self):
        for client in (FakePlayVitalsClient(error=RuntimeError("503")), FakePlayVitalsClient(
            daily_crash_rows=[_vitals_row("1700", "userPerceivedCrashRate", 0.35, 10)]
        )):
            verdict = health.evaluate_build("android", "1700", env={}, vitals_client=client)
            with redirect_stdout(io.StringIO()) as output:
                self.assertTrue(train.hop_held(verdict, 48))
                self.assertEqual(output.getvalue(), "")
        for installs in (19, 100):
            both = health.evaluate_build("android", "1700", env={}, vitals_client=FakePlayVitalsClient(),
                                         bq_query=lambda *_: [firebase_row(installs=installs)])
            with redirect_stdout(io.StringIO()) as output:
                self.assertTrue(train.hop_held(both, 12))
                self.assertEqual(output.getvalue(), "")

    def test_capture_breach_halts_both_platforms_even_after_deadline_and_thin_data_passes(self):
        client = FakePlayVitalsClient(daily_crash_rows=[_vitals_row("1700", "userPerceivedCrashRate", 0.01, 200)])
        for platform, os_name in (("ios", "iOS"), ("android", "Android")):
            runner = FakePostHog(
                pendant=[[os_name, "1700", "1.0.606", 600.0, 600], [os_name, "1695", "1.0.605", 800.0, 800]],
                wedges=[[os_name, "1700", 40.0, 40], [os_name, "1695", 8.0, 8]],
            )
            with self.subTest(platform=platform):
                admit = health.evaluate_build(platform, "1700", stage="admit", env={}, posthog_runner=runner, vitals_client=client)
                hop = health.evaluate_build(platform, "1700", stage="hop", env={"TRAIN_CAPTURE_HEALTH_OVERRIDE": "retry"},
                                            posthog_runner=runner, vitals_client=client)
                self.assertEqual(admit.action, "halt")
                self.assertEqual(hop.action, "halt")
                self.assertTrue(train.hop_held(hop, 24))
                thin = FakePostHog([[os_name, "1700", "1.0.606", 2, 2]], [])
                clean = health.evaluate_build(platform, "1700", posthog_runner=thin, vitals_client=client, **healthy_store(platform))
                self.assertEqual(clean.action, "proceed")
                self.assertFalse(train.hop_held(clean, 6))

    def test_ios_jump_requires_comparable_regression_and_uses_nearest_older_build(self):
        def judge(rows):
            return health.evaluate_build("ios", "1700", stage="hop", env={"CRASHLYTICS_BQ_PROJECT": "test"},
                                         posthog_runner=FakePostHog([], []), bq_query=lambda *_: rows)
        candidate = {"build_version": "1700", "total_installs": 100, "crashed_installs": 10}
        self.assertEqual(judge([]).action, "hold")
        self.assertEqual(judge([candidate]).action, "proceed")
        older = {"build_version": "1600", "total_installs": 1000, "crashed_installs": 100}
        previous = {"build_version": "1699", "total_installs": 100, "crashed_installs": 1}
        self.assertEqual(judge([older, previous, candidate]).action, "halt")

    def test_crashlytics_bq_evaluates_real_metrics_and_holds_when_unavailable(self):
        # An unconfigured reader cannot prove a release healthy.
        off = health.check_crashlytics_bq("ios", "1695", env={})
        self.assertEqual(off.action, "hold")
        self.assertFalse(off.details["enabled"])
        # Enabled + query error -> hold (never false proceed)
        err = health.check_crashlytics_bq(
            "ios",
            "1695",
            env={"CRASHLYTICS_BQ_PROJECT": "based-hardware-prod"},
            bq_query=lambda _p, _s: (_ for _ in ()).throw(health.ReleaseHealthError("BigQuery HTTP 404")),
        )
        self.assertEqual(err.action, "hold")
        # Enabled + crash regression -> halt
        bad = health.check_crashlytics_bq(
            "ios",
            "1695",
            stage="hop",
            env={"CRASHLYTICS_BQ_PROJECT": "based-hardware-prod"},
            bq_query=lambda _p, _s: [
                {"build_version": "1690", "total_installs": 200, "crashed_installs": 2},
                {"build_version": "1695", "total_installs": 100, "crashed_installs": 10},
            ],
        )
        self.assertEqual(bad.action, "halt")
        self.assertIn("BREACH", bad.reason)
        # Enabled + healthy -> proceed (and verify documented firebase_sessions schema columns)
        seen_sql: list[str] = []

        def good_bq(_p, sql):
            seen_sql.append(sql)
            return [
                {"build_version": "1690", "total_installs": 200, "crashed_installs": 2},
                {"build_version": "1695", "total_installs": 100, "crashed_installs": 1},
            ]

        good = health.check_crashlytics_bq(
            "ios",
            "1695",
            stage="hop",
            env={"CRASHLYTICS_BQ_PROJECT": "based-hardware-prod"},
            bq_query=good_bq,
        )
        self.assertEqual(good.action, "proceed")
        self.assertIn("OK", good.reason)
        self.assertIn("application.build_version", seen_sql[0])
        self.assertIn("instance_id", seen_sql[0])
        self.assertIn("firebase_sessions.com_friend_app_with_wearable_ios12_IOS_REALTIME", seen_sql[0])
        self.assertIn("firebase_crashlytics.com_friend_app_with_wearable_ios12_IOS_REALTIME", seen_sql[0])

    def test_weighted_pendant_count_alone_never_satisfies_raw_sample_floor(self):
        # 10 raw observed pendant users at 2% = 500 weighted, which must NOT trigger ratio comparison!
        runner = FakePostHog(
            pendant=[
                ["iOS", "1700", "1.0.606", 500.0, 10],
                ["iOS", "1695", "1.0.605", 1000.0, 20],
            ],
            wedges=[
                ["iOS", "1700", 150.0, 3],
                ["iOS", "1695", 0.0, 0],
            ],
        )
        res = health.check_capture_health("ios", "1700", stage="hop", runner=runner)
        # Rate comparison skipped because observed=10 < 20; still checks absolute cap (75/day > 50 with prev_rate=0)
        self.assertNotIn("more than 2x baseline", res.reason)

    def test_sync_posthog_canary_builds_returns_false_on_http_error(self):
        def boom(method, url, body=None):
            raise RuntimeError("HTTP 500")

        ok, msg = health.sync_posthog_canary_builds(["1695"], platform="ios", http_request=boom)
        self.assertFalse(ok)
        self.assertIn("failed syncing", msg)

    def test_ios_missing_crash_data_holds_both_stages_even_after_capture_deadline(self):
        for stage in ("admit", "hop"):
            for project, rows in (
                ("", []), ("test", []),
                ("test", [{"build_version": "1690", "total_installs": 50, "crashed_installs": 0}]),
                ("test", [{"build_version": "1695", "total_installs": 0, "crashed_installs": 0}]),
                ("test", [{"build_version": "1695", "total_installs": 50}]),
            ):
                with self.subTest(stage=stage, project=project, rows=rows):
                    verdict = health.evaluate_build(
                        "ios", "1695", stage=stage, env={"CRASHLYTICS_BQ_PROJECT": project},
                        posthog_runner=FakePostHog([], []), bq_query=lambda *_: rows,
                    )
                    self.assertTrue(verdict.should_hold)
                    self.assertTrue(train.hop_held(verdict, 48))

    def test_ios_admission_reports_crash_counts_on_thin_sample(self):
        for stage, expected in (("admit", "hold"), ("hop", "proceed")):
            result = health.check_crashlytics_bq(
                "ios", "1695", stage=stage, env={"CRASHLYTICS_BQ_PROJECT": "test"},
                bq_query=lambda *_: [{"build_version": "1695", "total_installs": 15, "crashed_installs": 0}],
            )
            self.assertEqual(result.action, expected)
            self.assertEqual(result.details["total_installs"], 15)
            self.assertEqual(result.details["crashed_installs"], 0)


class PostHogCanarySyncTests(unittest.TestCase):
    def setUp(self):
        self.inputs = {
            fid: {
                "keep": {"value": ["A"], "bytecode": ["x"]},
                "canaryBuilds": {"value": "android:1696,ios:1690", "bytecode": ["y"]},
            }
            for fid in health.POSTHOG_CANARY_HOG_FUNCTIONS
        }
        self.patches = []
        self.unwritable = None
        self.missing_schema = None

    def request(self, method, url, body=None):
        fid = url.rstrip("/").split("/")[-1]
        if method == "GET":
            schema = [{"key": key} for key in self.inputs[fid] if key != "canaryBuilds" or fid != self.missing_schema]
            return {"inputs_schema": schema, "inputs": self.inputs[fid]}
        self.patches.append(body["inputs"])
        if fid != self.unwritable:
            self.inputs[fid] = body["inputs"]
        return {"ok": True}

    def test_missing_credentials_holds(self):
        ok, reason = health.sync_posthog_canary_builds(["1695"], platform="ios", env={})
        self.assertFalse(ok)
        self.assertIn("POSTHOG_PERSONAL_API_KEY", reason)

    def test_missing_schema_holds_without_writing(self):
        self.missing_schema = health.POSTHOG_CANARY_HOG_FUNCTIONS[-1]
        ok, reason = health.sync_posthog_canary_builds(["1695"], platform="ios", http_request=self.request)
        self.assertFalse(ok)
        self.assertIn("missing from schema", reason)
        self.assertEqual(len(self.patches), len(health.POSTHOG_CANARY_HOG_FUNCTIONS) - 1)

    def test_patch_success_with_partial_readback_holds(self):
        self.unwritable = health.POSTHOG_CANARY_HOG_FUNCTIONS[-1]
        ok, reason = health.sync_posthog_canary_builds(["1695"], platform="ios", http_request=self.request)
        self.assertFalse(ok)
        self.assertIn("readback differs", reason)
        self.assertEqual(len(self.patches), len(health.POSTHOG_CANARY_HOG_FUNCTIONS))

    def test_verified_sync_preserves_other_platform_and_unrelated_inputs(self):
        kwargs = {"platform": "ios", "http_request": self.request}
        ok, _ = health.sync_posthog_canary_builds(["1695", "invalid", "1695"], **kwargs)
        self.assertTrue(ok)
        for inputs in self.patches:
            self.assertEqual(inputs["canaryBuilds"], {"value": "android:1696,ios:1695"})
            self.assertEqual(inputs["keep"], {"value": ["A"], "bytecode": ["x"]})
        self.assertEqual(len(self.patches), len(health.POSTHOG_CANARY_HOG_FUNCTIONS))
        self.patches.clear()
        ok, _ = health.sync_posthog_canary_builds(["1695"], **kwargs)
        self.assertTrue(ok)
        self.assertEqual(self.patches, [])

    def test_dry_run_reports_a_missing_exact_build_as_a_planned_add_without_writing(self):
        for inputs in self.inputs.values():
            inputs["canaryBuilds"]["value"] = "android:1695,ios:16950"
        ok, msg = health.sync_posthog_canary_builds(["1695"], platform="ios", read_only=True, http_request=self.request)
        self.assertTrue(ok)
        self.assertIn("dry run would add ios:1695", msg)
        self.assertEqual(self.patches, [])
        for inputs in self.inputs.values():
            inputs["canaryBuilds"]["value"] = 7
        ok, _ = health.sync_posthog_canary_builds(["1695"], platform="ios", read_only=True, http_request=self.request)
        self.assertFalse(ok)
        self.assertEqual(self.patches, [])

    def test_only_the_keep_list_function_gets_canary_builds(self):
        self.assertEqual(health.POSTHOG_CANARY_HOG_FUNCTIONS, ("01a147fe-0748-0000-6dd2-c23e39cf9a3a",))

    def test_preserve_existing_still_keeps_only_the_two_highest_builds_per_platform(self):
        ios = {f"ios:{build}" for build in range(1690, 1696)}
        android = {f"android:{build}" for build in range(1690, 1696)}
        for inputs in self.inputs.values():
            inputs["canaryBuilds"]["value"] = ",".join(sorted(ios | android | {"1301", "web:5", "ios:abc"}))
        kwargs = {"platform": "ios", "http_request": self.request}
        ok, _ = health.sync_posthog_canary_builds(["1696"], preserve_existing=True, **kwargs)
        self.assertTrue(ok)
        for inputs in self.inputs.values():
            self.assertEqual(inputs["canaryBuilds"]["value"], "android:1694,android:1695,ios:1695,ios:1696")
        ok, _ = health.sync_posthog_canary_builds(["1696"], **kwargs)
        self.assertTrue(ok)
        for inputs in self.inputs.values():
            self.assertEqual(inputs["canaryBuilds"]["value"], "android:1694,android:1695,ios:1696")

    def test_more_active_builds_than_the_cap_keeps_the_highest(self):
        ok, _ = health.sync_posthog_canary_builds(
            ["1690", "1700", "1695"], platform="ios", http_request=self.request
        )
        self.assertTrue(ok)
        for inputs in self.inputs.values():
            self.assertEqual(inputs["canaryBuilds"]["value"], "android:1696,ios:1695,ios:1700")

    def test_dry_run_plans_the_capped_list_without_writing(self):
        for inputs in self.inputs.values():
            inputs["canaryBuilds"]["value"] = ",".join(f"ios:{build}" for build in range(1690, 1696))
        ok, msg = health.sync_posthog_canary_builds(
            ["1696"], platform="ios", preserve_existing=True, read_only=True, http_request=self.request
        )
        self.assertTrue(ok)
        self.assertIn("dry run would add ios:1696", msg)
        self.assertEqual(self.patches, [])

    def test_unknown_platform_holds_without_reading(self):
        ok, msg = health.sync_posthog_canary_builds(["1696"], http_request=self.request)
        self.assertFalse(ok)
        self.assertIn("platform must be one of", msg)
        self.assertEqual(self.patches, [])

if __name__ == "__main__":
    unittest.main()
