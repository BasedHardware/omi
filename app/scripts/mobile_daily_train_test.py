#!/usr/bin/env python3
"""Offline contract tests for the daily mobile release train.

Normal iOS review overlaps soak. Only the approved build passes admission.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urlsplit

_SPEC = importlib.util.spec_from_file_location("mobile_daily_train", Path(__file__).with_name("mobile_daily_train.py"))
train = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = train
_SPEC.loader.exec_module(train)
promote = train.promote


# Rollout hops call the read-only PostHog capture-health check, which fails
# closed offline. Every test runs with it green unless it patches its own;
# CaptureHealthWiringTests and mobile_capture_health_test.py cover it.
def _green_health(platform: str, *, build: str | None, stage: str = "hop"):
    return train.release_health.HealthVerdict(platform, str(build or ""), stage, "proceed", "ok", ())


_RELEASE_HEALTH_GREEN = patch.object(train, "evaluate_rollout_health", side_effect=_green_health)
_BETA_SOAK_IMPLEMENTATION = train.ios_build_beta_soak_ready
_BETA_SOAK_STATUS_IMPLEMENTATION = train.ios_build_beta_soak
_BETA_SOAK_READY = patch.object(train, "ios_build_beta_soak_ready", return_value=(True, "soaked 24h"))
# Candidate selection reads the soak status; by default the newest build has soaked.
_BETA_SOAK_STATUS = patch.object(train, "ios_build_beta_soak", return_value=(train.SOAK_READY, "soaked 24h"))
_CANARY_SYNC_NOOP = patch.object(train, "_sync_canary_builds", return_value=True)
_APPROVED_BUILD = patch.object(train, "ios_version_build", return_value={"id": "b1334", "attributes": {"version": "1334"}})
_STORE_BUILD_LOOKUP = patch.object(train, "ios_version_build_number", return_value="1")
_ANDROID_INSTALLS = patch.object(train, "_android_installs", return_value=({}, 1000))
_LEGACY_PLAY = patch.dict(train.os.environ, {"TRAIN_ANDROID_AUTO_SUBMIT": "false"})
_SUBMISSION_HOLD = promote.submission_hold
# The Android tests submit many builds; the allowed-build tests restore the real check.
_SUBMIT_ALLOWED = patch.object(promote, "submission_hold", return_value=None)
_PAYWALL_LOOKUP = train.ios_paywall_hidden
_PAYWALL_CLEAR = patch.object(train, "ios_paywall_hidden", return_value=False)


def setUpModule():
    _PAYWALL_CLEAR.start()
    _RELEASE_HEALTH_GREEN.start()
    _BETA_SOAK_READY.start()
    _BETA_SOAK_STATUS.start()
    _CANARY_SYNC_NOOP.start()
    _STORE_BUILD_LOOKUP.start()
    _LEGACY_PLAY.start()
    _SUBMIT_ALLOWED.start()
    _ANDROID_INSTALLS.start()


def tearDownModule():
    _PAYWALL_CLEAR.stop()
    _SUBMIT_ALLOWED.stop()
    _LEGACY_PLAY.stop()
    _ANDROID_INSTALLS.stop()
    _STORE_BUILD_LOOKUP.stop()
    _CANARY_SYNC_NOOP.stop()
    _BETA_SOAK_STATUS.stop()
    _BETA_SOAK_READY.stop()
    _RELEASE_HEALTH_GREEN.stop()

CREDENTIALS = {
    "APP_STORE_CONNECT_ISSUER_ID": "issuer",
    "APP_STORE_CONNECT_KEY_IDENTIFIER": "key",
    "APP_STORE_CONNECT_PRIVATE_KEY": "secret",
}

# A staged release whose observation window closed long ago: the ladder may hop it.
STALE_RECEIPT_NAME = "1.0.554 (gate 2026-10-06-1015)"


def version(id_: str, number: str, state: str) -> dict:
    return {"id": id_, "attributes": {"versionString": number, "appStoreState": state, "appVersionState": state}}


def build(id_: str, number: str, state: str = "VALID", expired: bool = False) -> dict:
    return {"id": id_, "attributes": {"version": number, "processingState": state, "expired": expired}}


class FakeASC:
    """Scripted JSON:API responses keyed by HTTP method and resource path."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        parsed = urlsplit(path)
        key = (method, parsed.path)
        if key not in self.responses:
            raise AssertionError(f"unexpected App Store Connect call: {method} {path}")
        value = self.responses[key]
        if callable(value):
            value = value(parse_qs(parsed.query))
        return value if isinstance(value, tuple) else (200, {"data": value})

    def mutations(self):
        return [c for c in self.calls if c[0] != "GET"]


VERSIONS_PATH = f"/v1/apps/{train.APP_ID}/appStoreVersions"


def live_responses(**overrides: object) -> dict[tuple[str, ...], object]:
    def versions_by_state(query):
        state = query["filter[appStoreState]"][0]
        return {
            "READY_FOR_SALE": [version("live", "1.0.553", "READY_FOR_SALE"), version("old", "1.0.552", "READY_FOR_SALE")],
            **overrides.get("states", {}),
        }.get(state, [])

    def builds_by_version(query):
        pre = query["filter[preReleaseVersion.version]"][0]
        return overrides.get("builds", {"1.0.554": [build("b1334", "1334"), build("b1333", "1333")]}).get(pre, [])

    responses = {
        ("GET", VERSIONS_PATH): versions_by_state,
        ("GET", "/v1/preReleaseVersions"): [
            {"id": "p1", "attributes": {"platform": "IOS", "version": "1.0.554"}},
            {"id": "p2", "attributes": {"platform": "IOS", "version": "1.0.553"}},
            {"id": "p3", "attributes": {"platform": "IOS", "version": "1.0.555"}},
        ],
        ("GET", "/v1/builds"): builds_by_version,
        ("GET", "/v1/appStoreVersions/live/appStoreVersionLocalizations"): [
            {"id": "l1", "attributes": {"locale": "en-US"}},
            {"id": "l2", "attributes": {"locale": "fr-FR"}},
        ],
        ("GET", "/v1/builds/b1334/appStoreVersion"): None,
        ("GET", "/v1/builds/b1335/appStoreVersion"): None,
        ("GET", "/v1/builds/b1340/appStoreVersion"): None,
    }
    responses.update(overrides.get("extra", {}))
    return responses


class PlanTests(unittest.TestCase):
    live = "1.0.553"
    candidate = train.IOSCandidate("b1334", "1.0.554", 1334)

    def state(self, **kwargs) -> train.IOSState:
        base = dict(live_version=self.live, in_flight=(), pending=(), candidate=self.candidate, candidate_version_id=None)
        base.update(kwargs)
        return train.IOSState(**base)

    def test_in_flight_submission_holds_everything(self):
        plan = train.plan_ios(self.state(in_flight=(train.IOSVersion("v", "1.0.554", "WAITING_FOR_REVIEW"),)))
        self.assertEqual(plan.action, "hold")
        self.assertIsNone(plan.submit)

    def test_no_newer_build_does_nothing(self):
        self.assertEqual(train.plan_ios(self.state(candidate=None)).action, "nothing")

    def test_pending_with_newest_build_is_left_for_a_human(self):
        pending = train.IOSVersion("pend", "1.0.554", "PENDING_DEVELOPER_RELEASE")
        plan = train.plan_ios(self.state(pending=(pending,), candidate_version_id="pend"))
        self.assertEqual(plan.action, "leave")
        self.assertIsNone(plan.submit)

    def test_pending_with_older_build_blocks_for_a_human(self):
        # Apple 409s a cancel of the approved version's COMPLETE submission and
        # has no developer-reject API, so the train must stop, not replace.
        pending = train.IOSVersion("pend", "1.0.554", "PENDING_DEVELOPER_RELEASE")
        plan = train.plan_ios(self.state(pending=(pending,), candidate_version_id=None))
        self.assertEqual(plan.action, "blocked")
        self.assertIsNone(plan.submit)
        self.assertIn("release approved 1.0.554 after admission", plan.reason)

    def test_pending_newer_than_testflight_is_never_offered_for_rejection(self):
        pending = train.IOSVersion("pend", "1.0.560", "PENDING_DEVELOPER_RELEASE")
        with self.assertRaisesRegex(train.TrainError, "never reject it"):
            train.plan_ios(self.state(pending=(pending,)))

    def test_two_pending_versions_need_a_human(self):
        pending = (
            train.IOSVersion("a", "1.0.554", "PENDING_DEVELOPER_RELEASE"),
            train.IOSVersion("b", "1.0.555", "PENDING_DEVELOPER_RELEASE"),
        )
        with self.assertRaises(train.TrainError):
            train.plan_ios(self.state(pending=pending))

    def test_clear_track_submits(self):
        plan = train.plan_ios(self.state())
        self.assertEqual(plan.action, "submit")
        self.assertEqual(plan.submit, self.candidate)


class StateFetchTests(unittest.TestCase):
    def test_candidate_is_highest_version_with_a_processed_build_and_its_highest_build(self):
        asc = FakeASC(live_responses(builds={"1.0.555": [build("x", "1340", "PROCESSING")], "1.0.554": [build("b1334", "1334"), build("b1333", "1333")]}))
        candidate = train.ios_candidate(asc, "1.0.553")
        self.assertEqual(candidate, train.IOSCandidate("b1334", "1.0.554", 1334))
        listed = [parse_qs(urlsplit(c[1]).query) for c in asc.calls if urlsplit(c[1]).path == "/v1/builds"]
        self.assertEqual([c["filter[preReleaseVersion.version]"][0] for c in listed], ["1.0.555", "1.0.554"])
        self.assertTrue(all(c["filter[expired]"] == ["false"] and c["filter[processingState]"] == ["VALID"] for c in listed))

    WAITING = (train.SOAK_WAITING, "exact build is absent from the external beta group")
    YOUNG = (train.SOAK_WAITING, "ASC beta age 3.0h / 20h")
    READY = (train.SOAK_READY, "ASC beta age 23.0h / 20h")

    def production_asc(self, attached=()):
        """Builds 1336..1333 of 1.0.554; `attached` maps an App Store version id to its build number."""
        builds = [build("b1336", "1336"), build("b1335", "1335"), build("b1334", "1334"), build("b1333", "1333")]
        responses = live_responses(builds={"1.0.554": builds})
        by_state = responses[("GET", VERSIONS_PATH)]

        def versions(query):
            if "filter[versionString]" in query:
                return [version(id_, "1.0.554", "REJECTED") for id_ in dict(attached)]
            return by_state(query)

        responses[("GET", VERSIONS_PATH)] = versions
        for id_, number in dict(attached).items():
            responses[("GET", f"/v1/appStoreVersions/{id_}/build")] = None if number is None else build(f"b{number}", number)
        return FakeASC(responses)

    def production_candidate(self, soak, attached=()):
        asc = self.production_asc(attached)
        with patch.object(train, "ios_build_beta_soak", side_effect=lambda build_id: soak[build_id]) as status:
            candidate = train.ios_production_candidate(asc, "1.0.553")
        return candidate, [call.args[0] for call in status.call_args_list]

    def test_production_candidate_is_the_newest_beta_soaked_build(self):
        candidate, read = self.production_candidate({"b1336": self.WAITING, "b1335": self.YOUNG, "b1334": self.READY})
        self.assertEqual(candidate, train.IOSCandidate("b1334", "1.0.554", 1334))
        self.assertEqual(read, ["b1336", "b1335", "b1334"])

    def test_production_candidate_stays_the_newest_build_when_none_has_soaked(self):
        candidate, read = self.production_candidate({b: self.YOUNG for b in ("b1336", "b1335", "b1334", "b1333")})
        self.assertEqual(candidate, train.IOSCandidate("b1336", "1.0.554", 1336))
        self.assertEqual(len(read), 4)

    def test_production_candidate_never_skips_a_build_whose_soak_is_unreadable(self):
        for reason in ("beta soak evidence unavailable: HTTP 503", "missing or unreadable ASC uploadedDate"):
            with self.subTest(reason=reason):
                soak = {"b1336": self.WAITING, "b1335": (train.SOAK_UNREADABLE, reason), "b1334": self.READY}
                candidate, read = self.production_candidate(soak)
                self.assertEqual(candidate, train.IOSCandidate("b1336", "1.0.554", 1336))
                self.assertEqual(read, ["b1336", "b1335"])

    def test_production_candidate_never_goes_behind_a_build_the_store_version_already_carries(self):
        # 1335 replaced 1334 on the App Store version once (a rejected binary, a blocking fix):
        # the soaked 1334 must not be submitted again.
        soak = {"b1336": self.WAITING, "b1335": self.YOUNG, "b1334": self.READY}
        candidate, _ = self.production_candidate(soak, attached={"v554": "1335"})
        self.assertEqual(candidate, train.IOSCandidate("b1336", "1.0.554", 1336))
        for attached in ({"v554": "1334"}, {"v554": "1333"}, {"v554": None}, {}):
            with self.subTest(attached=attached):
                candidate, _ = self.production_candidate(soak, attached=attached)
                self.assertEqual(candidate, train.IOSCandidate("b1334", "1.0.554", 1334))

    def test_production_candidate_keeps_the_newest_build_when_the_attached_build_is_unreadable(self):
        asc = self.production_asc(attached={"v554": "1334"})
        asc.responses[("GET", "/v1/appStoreVersions/v554/build")] = (503, {})
        soak = {"b1336": self.WAITING, "b1335": self.READY}
        with patch.object(train, "ios_build_beta_soak", side_effect=lambda build_id: soak[build_id]):
            candidate = train.ios_production_candidate(asc, "1.0.553")
        self.assertEqual(candidate, train.IOSCandidate("b1336", "1.0.554", 1336))

    def test_production_candidate_reads_only_the_newest_builds(self):
        for oldest_build in (1300, 1301):
            with self.subTest(oldest_build=oldest_build):
                builds = [build(f"b{number}", str(number)) for number in range(oldest_build, 1331)]
                asc = FakeASC(live_responses(builds={"1.0.555": builds}))
                soak = {"b1300": self.READY}
                with (
                    patch.object(
                        train, "ios_build_beta_soak", side_effect=lambda build_id: soak.get(build_id, self.WAITING)
                    ) as status,
                    patch.object(train, "log") as log,
                ):
                    candidate = train.ios_production_candidate(asc, "1.0.553")
                self.assertEqual(candidate, train.IOSCandidate("b1330", "1.0.555", 1330))
                self.assertEqual(
                    [call.args[0] for call in status.call_args_list], [f"b{number}" for number in range(1330, 1300, -1)]
                )
                if oldest_build == 1300:
                    log.assert_called_once_with(
                        "iOS 1.0.555: no beta-soaked build among the newest 30 builds "
                        "(oldest scanned: 1301). Older builds were not checked."
                    )
                else:
                    log.assert_not_called()

    def test_fetched_state_carries_the_soaked_candidate_and_the_watch_keeps_the_newest(self):
        soak = {"b1336": self.WAITING, "b1335": self.YOUNG, "b1334": self.READY}
        with patch.object(train, "ios_build_beta_soak", side_effect=lambda build_id: soak[build_id]) as status:
            state = train.fetch_ios_state(self.production_asc())
            self.assertEqual(state.candidate, train.IOSCandidate("b1334", "1.0.554", 1334))
            status.reset_mock()
            watch = train.fetch_ios_state(self.production_asc(), soaked_candidate=False)
        self.assertEqual(watch.candidate, train.IOSCandidate("b1336", "1.0.554", 1336))
        status.assert_not_called()

    def test_versions_are_read_per_state_because_the_unfiltered_listing_hides_them(self):
        asc = FakeASC(live_responses())
        state = train.fetch_ios_state(asc)
        states = {parse_qs(urlsplit(c[1]).query)["filter[appStoreState]"][0] for c in asc.calls if urlsplit(c[1]).path == VERSIONS_PATH}
        self.assertEqual(states, {train.LIVE_STATE, train.PENDING_STATE, *train.IN_FLIGHT_STATES})
        self.assertEqual(state.live_version, "1.0.553")
        self.assertEqual(state.candidate.build_number, 1334)

    def test_missing_live_version_fails_closed(self):
        asc = FakeASC(live_responses(states={"READY_FOR_SALE": []}))
        with self.assertRaisesRegex(train.TrainError, "no live"):
            train.fetch_ios_state(asc)


class DirectReviewReceiptTests(unittest.TestCase):
    def test_rejects_endpoints_outside_the_trusted_origin(self):
        for endpoint in (
            "https://example.com/submissions",
            "http://api.omi.me/submissions",
            "https://api.omi.me.example.com/submissions",
            "https://api.omi.me@example.com/submissions",
            "https://[invalid",
        ):
            with self.subTest(endpoint=endpoint), patch.dict(
                os.environ, {"APP_REVIEW_CONFIG_ENDPOINT": endpoint}
            ), patch.object(train.review_config, "post_receipts") as post:
                self.assertEqual(train.post_direct_review_receipts(Path("receipt.json")), 0)
            post.assert_not_called()

    def test_default_and_trusted_endpoint_use_a_redirect_blocking_opener(self):
        for endpoint in ("", "https://api.omi.me/v2/internal/app-review-config/submissions"):
            with self.subTest(endpoint=endpoint), patch.dict(
                os.environ, {"APP_REVIEW_CONFIG_ENDPOINT": endpoint}
            ), patch.object(train.review_config, "post_receipts", return_value=0) as post:
                self.assertEqual(train.post_direct_review_receipts(Path("receipt.json")), 0)
            self.assertEqual(post.call_args.kwargs["endpoint"], endpoint or train.review_config.DEFAULT_ENDPOINT)
            opener = post.call_args.kwargs["opener"].__self__
            redirect = next(h for h in opener.handlers if isinstance(h, train.urllib.request.HTTPRedirectHandler))
            self.assertIsNone(redirect.redirect_request(None, None, 302, "", {}, "https://example.com"))


class IOSBetaSoakTests(unittest.TestCase):
    build_id = "build-1334"
    group_id = "everyone"
    now = datetime(2026, 12, 5, 13, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.build = {
            "id": self.build_id,
            "attributes": {"processingState": "VALID", "expired": False, "uploadedDate": "2026-12-04T00:00:00Z"},
            "relationships": {
                "betaGroups": {"data": [{"id": self.group_id}]},
                "buildBetaDetail": {"data": {"id": "exact"}},
            },
        }
        self.detail = {"externalBuildState": "IN_BETA_TESTING"}
        self.asc = FakeASC({
            ("GET", "/v1/betaGroups"): [{"id": self.group_id, "attributes": {"name": "Everyone", "isInternalGroup": False}}],
            ("GET", f"/v1/builds/{self.build_id}"): (200, {
                "data": self.build,
                "included": [
                    {"type": "buildBetaDetails", "id": "other", "attributes": {"externalBuildState": "IN_BETA_TESTING"}},
                    {"type": "buildBetaDetails", "id": "exact", "attributes": self.detail},
                ],
            }),
            ("GET", f"/v1/builds/{self.build_id}/betaAppReviewSubmission"): (404, {}),
        })
        rest = patch.object(train, "_asc_rest_json", self.asc)
        rest.start()
        self.addCleanup(rest.stop)

    def ready(self):
        with patch.object(train, "ios_build_beta_soak", _BETA_SOAK_STATUS_IMPLEMENTATION):
            ready, reason = _BETA_SOAK_IMPLEMENTATION(self.build_id, now=self.now)
        self.assertEqual(self.asc.mutations(), [])
        return ready, reason

    def test_uses_upload_age_when_there_is_no_beta_review(self):
        self.assertTrue(self.ready()[0])
        self.build["attributes"]["uploadedDate"] = "2026-12-05T08:00:00Z"
        self.assertFalse(self.ready()[0])

    def test_uses_later_review_submission_timestamp_and_exact_boundary(self):
        path = ("GET", f"/v1/builds/{self.build_id}/betaAppReviewSubmission")
        for timestamp, ready in (("2026-12-04T17:30:01Z", False), ("2026-12-04T18:30:00+01:00", True)):
            with self.subTest(timestamp=timestamp):
                self.asc.responses[path] = {"attributes": {"submittedDate": timestamp}}
                self.assertEqual(self.ready()[0], ready)

    def test_approval_carried_over_without_a_submission_uses_upload_age(self):
        # Apple's answer for a later build of a version already approved for beta.
        path = ("GET", f"/v1/builds/{self.build_id}/betaAppReviewSubmission")
        self.asc.responses[path] = {"attributes": {"betaReviewState": "APPROVED", "submittedDate": None}}
        self.assertTrue(self.ready()[0])
        self.build["attributes"]["uploadedDate"] = "2026-12-05T08:00:00Z"
        self.assertFalse(self.ready()[0])
        for state in ("WAITING_FOR_REVIEW", "IN_REVIEW", "REJECTED", None):
            with self.subTest(state=state):
                self.build["attributes"]["uploadedDate"] = "2026-12-04T00:00:00Z"
                self.asc.responses[path] = {"attributes": {"betaReviewState": state, "submittedDate": None}}
                self.assertIn("submittedDate", self.ready()[1])

    def test_status_separates_not_there_yet_from_unreadable(self):
        def status():
            return _BETA_SOAK_STATUS_IMPLEMENTATION(self.build_id, now=self.now)[0]

        self.assertEqual(status(), train.SOAK_READY)
        self.build["attributes"]["uploadedDate"] = "2026-12-05T08:00:00Z"
        self.assertEqual(status(), train.SOAK_WAITING)
        self.build["attributes"]["uploadedDate"] = None
        self.assertEqual(status(), train.SOAK_UNREADABLE)
        self.build["attributes"]["uploadedDate"] = "2026-12-04T00:00:00Z"
        self.build["relationships"]["betaGroups"]["data"].clear()
        self.assertEqual(status(), train.SOAK_WAITING)
        self.asc.responses[("GET", f"/v1/builds/{self.build_id}")] = (503, {})
        self.assertEqual(status(), train.SOAK_UNREADABLE)

    def test_status_is_unreadable_for_a_future_upload_or_a_malformed_review_date(self):
        self.build["attributes"]["uploadedDate"] = "2027-01-01T00:00:00+00:00"
        self.assertEqual(_BETA_SOAK_STATUS_IMPLEMENTATION(self.build_id, now=self.now)[0], train.SOAK_UNREADABLE)
        self.build["attributes"]["uploadedDate"] = "2026-12-04T00:00:00Z"
        path = ("GET", f"/v1/builds/{self.build_id}/betaAppReviewSubmission")
        self.asc.responses[path] = {"attributes": {"betaReviewState": "IN_REVIEW", "submittedDate": "garbage"}}
        self.assertEqual(_BETA_SOAK_STATUS_IMPLEMENTATION(self.build_id, now=self.now)[0], train.SOAK_UNREADABLE)

    def test_requires_current_exact_group_installability(self):
        self.detail["externalBuildState"] = "BETA_APPROVED"
        self.assertIn("not installable", self.ready()[1])
        self.detail["externalBuildState"] = "IN_BETA_TESTING"
        self.build["relationships"]["betaGroups"]["data"].clear()
        self.assertIn("absent", self.ready()[1])

    def test_bad_upload_timestamps_fail_closed(self):
        for timestamp in (None, "2026-12-04T00:00:00", "2027-01-01T00:00:00+00:00", "malformed"):
            with self.subTest(timestamp=timestamp):
                self.build["attributes"]["uploadedDate"] = timestamp
                self.assertFalse(self.ready()[0])

    def test_failed_review_lookup_or_missing_submission_timestamp_holds(self):
        path = ("GET", f"/v1/builds/{self.build_id}/betaAppReviewSubmission")
        for response, reason in (((503, {}), "HTTP 503"), ({"attributes": {}}, "submittedDate")):
            with self.subTest(response=response):
                self.asc.responses[path] = response
                ready, why = self.ready()
                self.assertFalse(ready)
                self.assertIn(reason, why)


class RunIOSTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.release = Path(self.tmp.name) / "1.0.554.json"
        self.release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["New thing"]}))
        self.notes_patch = patch.object(train, "ensure_release_notes", return_value=self.release)
        self.notes_patch.start()
        self.env = patch.dict(train.os.environ, CREDENTIALS)
        self.env.start()

    def tearDown(self):
        self.notes_patch.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_rollback_pinned_candidate_holds_without_current_soak_evidence(self):
        with patch.dict(os.environ, {"TRAIN_PIN_IOS": "1.0.554/1334", "IOS_SUBMIT_IMMEDIATELY": "false"}), patch.object(
            train, "ios_phased_release_action", return_value=("none", "no phased release")
        ), patch.object(train, "ios_phased_release_paused", return_value=False), patch.object(
            train, "ios_build_beta_soak_ready", return_value=(False, "missing receipt")
        ) as soak, patch.object(train, "_sampling_ready") as sampling, patch.object(train, "submit_ios_candidate") as submit:
            result = train.run_ios(dry_run=False, release_date="2026-10-06", asc=FakeASC(live_responses()))
        self.assertIn("waiting-beta-soak", result)
        soak.assert_called_once_with("b1334")
        sampling.assert_not_called()
        submit.assert_not_called()

    @patch.dict(os.environ, {"IOS_SUBMIT_IMMEDIATELY": "false"})
    def test_unverified_sampling_holds_before_thin_sample_health_evaluation(self):
        with patch.object(
            train, "ios_phased_release_action", return_value=("none", "no phased release")
        ), patch.object(train, "ios_phased_release_paused", return_value=False), patch.object(
            train, "_sync_canary_builds", return_value=False
        ) as sampling, patch.object(train, "evaluate_rollout_health") as health, patch.object(train, "submit_ios_candidate") as submit:
            result = train.run_ios(dry_run=False, release_date="2026-10-06", asc=FakeASC(live_responses()))
        self.assertIn("unverified PostHog sampling", result)
        sampling.assert_called_once_with(["1334"], platform="ios", dry_run=False, preserve_existing=True)
        health.assert_not_called()
        submit.assert_not_called()

    def test_watch_leaves_ios_active_on_hold_and_completes_after_health_recovers(self):
        phased = {"attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        verdict = train.release_health.HealthVerdict("ios", "1333", "hop", "hold", "thin sample", ())

        with patch.object(train, "ios_phased_release", return_value=phased), patch.object(
            train, "evaluate_rollout_health", return_value=verdict
        ) as health, patch.object(train, "_pause_phased_release") as pause, patch.object(
            train, "_complete_phased_release"
        ) as complete:
            result = train.run_ios(dry_run=False, release_date="2026-10-06", advance_only=True, asc=FakeASC(live_responses()))
            self.assertIn("ios=hold", result)
            self.assertIn("thin sample", result)
            pause.assert_not_called()
            complete.assert_not_called()

            health.return_value = _green_health("ios", build="1333")
            result = train.run_ios(dry_run=False, release_date="2026-10-06", advance_only=True, asc=FakeASC(live_responses()))
        self.assertIn("released to everyone", result)
        pause.assert_not_called()
        complete.assert_called_once_with("live")

    def test_live_phase_hold_blocks_even_a_new_daily_candidate(self):
        with patch.object(train, "ios_phased_release_action", return_value=("hold", "thin sample")), patch.object(
            train, "ios_phased_release_paused", return_value=False
        ), patch.object(train, "ios_build_beta_soak_ready", return_value=(False, "missing receipt")) as soak:
            result = train.run_ios(dry_run=False, release_date="2026-10-06", asc=FakeASC(live_responses()))
        self.assertIn("ios=hold", result)
        soak.assert_not_called()

    def test_active_phase_blocks_review_until_six_hours(self):
        phase = {"attributes": {"phasedReleaseState": "ACTIVE", "startDate": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}}
        with patch.object(train, "ios_phased_release", return_value=phase), patch.object(train, "submit_ios_candidate") as submit:
            result = train.run_ios(dry_run=False, release_date="2026-10-06", asc=FakeASC(live_responses()))
        self.assertIn("observation window", result)
        submit.assert_not_called()

    def test_urgent_pin_expedites_review_but_requires_manual_release(self):
        env = {"TRAIN_IOS_URGENT": "customer-blocking", "TRAIN_PLATFORM": "ios", "TRAIN_PIN_IOS": "1.0.554/1334"}
        with patch.dict(os.environ, env), patch.object(train, "ios_phased_release_action") as phase, patch.object(
            train, "check_ios_replacement"
        ), patch.object(train, "submit_ios_candidate", return_value="draft") as submit, patch.object(
            train, "wait_for_version_state"
        ), patch.object(train, "ios_build_beta_soak_ready") as soak, redirect_stdout(io.StringIO()) as output:
            result = train.run_ios(dry_run=False, scoped_daily=True, release_date="2026-10-06", asc=FakeASC(live_responses()))
        self.assertIn("MANUAL", result)
        self.assertIn("request expedited review at https://", output.getvalue())
        self.assertTrue(submit.call_args.kwargs["urgent"])
        phase.assert_not_called()
        soak.assert_not_called()

    @patch.object(promote, "submission_hold", _SUBMISSION_HOLD)
    def test_only_the_allowed_build_is_submitted_on_every_route(self):
        scoped = {"TRAIN_PLATFORM": "ios", "TRAIN_PIN_IOS": "1.0.554/1334"}
        routes = {
            "regular": {"IOS_SUBMIT_IMMEDIATELY": "false"},
            "cycle": {"TRAIN_MODE": "ios-cycle", "IOS_SUBMIT_IMMEDIATELY": "true"},
            "pinned": {**scoped, "IOS_SUBMIT_IMMEDIATELY": "false"},
            "urgent": {**scoped, "TRAIN_IOS_URGENT": "customer-blocking"},
        }
        values = {
            "": False, "  ": False, "unset": False, "1.0.554": False, "1.0.554/1333": False, "1.0.555/1334": False,
            "1.0.554 / 1334": False, "1.0.554/1334,1.0.554/1333": False, "1.0.554/1334": True, " 1.0.554/1334\n": True,
        }
        for route, env in routes.items():
            for value, allowed in values.items():
                with self.subTest(route=route, value=value), patch.dict(
                    os.environ, {**env, "IOS_SUBMIT_ALLOWED_BUILD": value}
                ), patch.object(train, "ios_phased_release", return_value=None), patch.object(
                    train, "check_ios_replacement"
                ), patch.object(train, "submit_ios_candidate", return_value="draft") as submit, patch.object(
                    train, "wait_for_version_state"
                ), patch.object(train, "promote_ios_beta", return_value="ios-beta=ok"), patch.object(
                    train, "run_ios_canary"
                ), patch.object(promote, "record_review_submission") as receipt, redirect_stdout(io.StringIO()):
                    result = train.run_ios(
                        dry_run=False, scoped_daily="TRAIN_PLATFORM" in env, release_date="2026-10-06",
                        asc=FakeASC(live_responses()),
                    )
                    self.assertEqual((submit.call_count, receipt.call_count), (1, 1) if allowed else (0, 0))
                    if allowed:
                        self.assertEqual(result, "ios=submit 1.0.554 (1334) WAITING_FOR_REVIEW (MANUAL)")
                    else:
                        self.assertRegex(result, r"^ios=hold \(IOS_SUBMIT_ALLOWED_BUILD is .*, not 1\.0\.554/1334; nothing submitted\)$")

    @patch.object(promote, "submission_hold", _SUBMISSION_HOLD)
    def test_a_missing_allowed_build_ends_a_pinned_run_green_and_does_not_block_a_release(self):
        env = {
            "IOS_SUBMIT_ALLOWED_BUILD": "", "IOS_SUBMIT_IMMEDIATELY": "false", "TRAIN_PLATFORM": "ios",
            "TRAIN_PIN_IOS": "1.0.554/1334",
        }
        state = train.fetch_ios_state(FakeASC(live_responses()))
        with patch.dict(os.environ, env), patch.object(train, "fetch_ios_state", return_value=state), patch.object(
            train, "_live_version_id", return_value="live"
        ), patch.object(train, "ios_phased_release", return_value=None), patch.object(
            train, "submit_ios_candidate"
        ) as submit, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(train.main(["--platform", "both"]), 0)
        self.assertIn("ios=hold (IOS_SUBMIT_ALLOWED_BUILD is not set, not 1.0.554/1334; nothing submitted)", output.getvalue())
        submit.assert_not_called()
        with patch.dict(os.environ, {"IOS_SUBMIT_ALLOWED_BUILD": ""}), _APPROVED_BUILD, patch.object(
            train, "ios_phased_release", return_value=None
        ), patch.object(train, "_attach_phased_release"), patch.object(train, "_release_approved_version") as release:
            train.run_ios(dry_run=False, release_date="2026-10-06", asc=self._pending_asc())
        release.assert_called_once_with("pend", "1.0.554")

    def test_a_build_on_a_cancelled_or_rejected_version_needs_a_pin_and_a_reason(self):
        # Written out, so that a state dropped from the train's own list fails here.
        refused_states = {
            "PREPARE_FOR_SUBMISSION": False, "DEVELOPER_REJECTED": True, "REJECTED": True,
            "METADATA_REJECTED": True, "INVALID_BINARY": True,
        }
        self.assertEqual(set(refused_states), set(train.EDITABLE_IOS_STATES))
        cycle = {"TRAIN_PLATFORM": "", "TRAIN_PIN_IOS": "", "TRAIN_MODE": "ios-cycle", "IOS_SUBMIT_IMMEDIATELY": "true"}
        for state, refused_state in refused_states.items():
            # The candidate is on this version, on another one, or on none.
            for attached in ({"id": "draft"}, {"id": "other"}, None):
                for scoped, reason in ((True, None), (True, "  "), (True, "SCA-1: finish it"), (False, "SCA-1: finish it")):
                    asc = FakeASC(live_responses(
                        states={state: [version("draft", "1.0.554", state)]},
                        extra={("GET", "/v1/builds/b1334/appStoreVersion"): attached},
                    ))
                    env = {"IOS_SUBMIT_DURING_PHASE": None, "TRAIN_IOS_REPLACEMENT_REASON": reason, **({} if scoped else cycle)}
                    held = refused_state and attached == {"id": "draft"} and not (scoped and (reason or "").strip())
                    with self.subTest(state=state, attached=attached, scoped=scoped, reason=reason):
                        summary, _, calls = self._during_phase(
                            asc=asc, state="COMPLETE", scoped=scoped, env=env, promote_ios_beta=lambda **_: "ios-beta=ok"
                        )
                        self.assertEqual(calls, [] if held else ["submit"])
                        self.assertEqual("1.0.554/1334 is attached to a cancelled or rejected version" in summary, held)

    @patch.object(promote, "submission_hold", _SUBMISSION_HOLD)
    def test_an_automatic_pause_needs_no_allowed_build(self):
        unscoped = {"TRAIN_PLATFORM": "", "TRAIN_PIN_IOS": ""}
        for scoped, env in ((True, {}), (False, unscoped)):
            with self.subTest(scoped=scoped):
                summary, _, calls = self._during_phase(
                    verdict="halt", scoped=scoped, env={"IOS_SUBMIT_ALLOWED_BUILD": None, **env}
                )
                self.assertIn("AUTO_PAUSED: ios 1.0.553", summary)
                self.assertEqual(calls, ["pause"])

    def test_urgent_hide_holds_before_submission(self):
        env = {"TRAIN_IOS_URGENT": "customer-blocking", "TRAIN_PLATFORM": "ios", "TRAIN_PIN_IOS": "1.0.554/1334"}
        with patch.dict(os.environ, env), patch.object(train, "ios_paywall_hidden", side_effect=[False, True]), patch.object(
            train, "submit_ios_candidate"
        ) as submit:
            result = train.run_ios(dry_run=False, scoped_daily=True, release_date="2026-10-06", asc=FakeASC(live_responses()))
        self.assertIn("paywall hidden for 1.0.554/1334", result)
        submit.assert_not_called()

    def test_cycle_retries_beta_for_reviewed_binary_when_newer_build_exists(self):
        reviewed = version("review", "1.0.554", "IN_REVIEW")
        asc = FakeASC(live_responses(states={"IN_REVIEW": [reviewed]}))
        with patch.dict(os.environ, {"TRAIN_MODE": "ios-cycle"}), patch.object(train, "ios_phased_release", return_value=None), patch.object(
            train, "ios_version_build", return_value=build("b1333", "1333")
        ), patch.object(train, "ios_build_beta_soak", return_value=(train.SOAK_WAITING, "young")), patch.object(
            train, "promote_ios_beta", return_value="ios-beta=waiting-review"
        ) as beta:
            result = train.run_ios(dry_run=True, release_date="2026-10-06", asc=asc)
        self.assertIn("ios=hold", result)
        beta.assert_called_once_with(dry_run=True, exact=train.IOSCandidate("b1333", "1.0.554", 1333))
        self.assertEqual(asc.mutations(), [])

    def test_approved_build_waits_for_its_own_soak(self):
        with _APPROVED_BUILD, patch.object(train, "ios_phased_release", return_value=None), patch.object(
            train, "ios_build_beta_soak_ready", return_value=(False, "young")
        ) as soak, patch.object(train, "_release_approved_version") as release:
            result = train.run_ios(dry_run=False, release_date="2026-10-06", asc=self._pending_asc())
        self.assertIn("waiting-beta-soak", result)
        soak.assert_called_once_with("b1334")
        release.assert_not_called()

    def test_dry_run_reads_everything_and_mutates_nothing(self):
        asc = FakeASC(live_responses())
        with patch.object(train, "ios_phased_release_action", return_value=("none", "no phased release")), patch.object(
            train, "ios_phased_release_paused", return_value=False
        ), patch.object(promote.subprocess, "run") as run:
            summary = train.run_ios(dry_run=True, release_date="2026-10-06", asc=asc)
        self.assertIn("dry-run:submit 1.0.554 (1334)", summary)
        self.assertEqual(asc.mutations(), [])
        run.assert_not_called()

    def test_hold_never_touches_notes_or_stores(self):
        asc = FakeASC(live_responses(states={"IN_REVIEW": [version("v", "1.0.554", "IN_REVIEW")]}))
        with patch.object(train, "ios_phased_release_action", return_value=("none", "no phased release")), patch.object(
            promote.subprocess, "run"
        ) as run:
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        self.assertTrue(summary.startswith("ios=hold"))
        run.assert_not_called()
        self.assertEqual(asc.mutations(), [])

    def test_paused_phased_release_holds_the_train(self):
        asc = FakeASC(live_responses())
        with patch.object(train, "_asc_rest_token", return_value="faketoken"), patch.object(
            train, "ios_phased_release_action", return_value=("none", "phased rollout is PAUSED — the operator brake")
        ), patch.object(
            train, "ios_phased_release_paused", return_value=True
        ) as paused, patch.object(promote.subprocess, "run") as run:
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        self.assertTrue(summary.startswith("ios=hold"))
        self.assertIn("PAUSED", summary)
        paused.assert_called_once()
        run.assert_not_called()
        self.assertEqual(asc.mutations(), [])

    def test_phased_release_lookup_reads_the_rest_resource(self):
        def rest_lookup(url, timeout=60):
            class Response:
                status = 200

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def read(self):
                    return json.dumps(
                        {"data": {"type": "appStoreVersionPhasedReleases", "id": "pr1", "attributes": {"phasedReleaseState": "PAUSED"}}}
                    ).encode()

            return Response()

        with patch.object(train.urllib.request, "urlopen", side_effect=rest_lookup), patch.object(
            train, "_asc_rest_token", return_value="faketoken"
        ):
            self.assertTrue(train.ios_phased_release_paused("live-version-id"))

    def test_phased_release_absent_404_is_not_a_pause(self):
        import email.message
        import urllib.error as urlerror

        def rest_lookup(url, timeout=60):
            raise urlerror.HTTPError(url, 404, "Not Found", email.message.Message(), None)

        with patch.object(train.urllib.request, "urlopen", side_effect=rest_lookup), patch.object(
            train, "_asc_rest_token", return_value="faketoken"
        ):
            self.assertFalse(train.ios_phased_release_paused("live-version-id"))

    def test_phased_release_null_data_is_not_a_pause(self):
        # Apple's live answer for a version released without a phased rollout.
        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"data": None, "links": {"self": "https://example"}}).encode()

        with patch.object(train.urllib.request, "urlopen", return_value=Response()), patch.object(
            train, "_asc_rest_token", return_value="faketoken"
        ):
            self.assertFalse(train.ios_phased_release_paused("live-version-id"))

    def test_phased_release_without_data_still_fails_closed(self):
        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"errors": []}).encode()

        with patch.object(train.urllib.request, "urlopen", return_value=Response()), patch.object(
            train, "_asc_rest_token", return_value="faketoken"
        ):
            with self.assertRaisesRegex(train.TrainError, "phased-release lookup failed"):
                train.ios_phased_release_paused("live-version-id")

    def test_phased_release_lookup_failure_fails_closed(self):
        import email.message
        import urllib.error as urlerror

        def rest_lookup(url, timeout=60):
            raise urlerror.HTTPError(url, 500, "Server Error", email.message.Message(), None)

        with patch.object(train.urllib.request, "urlopen", side_effect=rest_lookup), patch.object(
            train, "_asc_rest_token", return_value="faketoken"
        ):
            with self.assertRaisesRegex(train.TrainError, "phased-release lookup failed"):
                train.ios_phased_release_paused("live-version-id")

    def test_submission_attaches_exact_build_localizes_and_defers_phase(self):
        def versions_for_candidate(query):
            if "filter[versionString]" in query:
                self.assertEqual(query["filter[versionString]"], ["1.0.554"])
                return []
            return live_responses()[("GET", VERSIONS_PATH)](query)

        asc = FakeASC(live_responses(extra={
            ("GET", VERSIONS_PATH): versions_for_candidate,
            ("POST", "/v1/appStoreVersions"): (201, {"data": {"id": "new-version"}}),
            ("GET", "/v1/appStoreVersions/new-version/appStoreVersionLocalizations"): [],
            ("POST", "/v1/appStoreVersionLocalizations"): (201, {}),
            ("GET", "/v1/appStoreVersions/new-version/appStoreVersionPhasedRelease"): None,
            ("POST", "/v1/appStoreVersionPhasedReleases"): (201, {}),
            ("GET", f"/v1/apps/{train.APP_ID}/reviewSubmissions"): [],
            ("POST", "/v1/reviewSubmissions"): (201, {"data": {"id": "submission"}}),
            ("GET", "/v1/reviewSubmissions/submission/items"): [],
            ("POST", "/v1/reviewSubmissionItems"): (201, {}),
            ("GET", "/v1/builds/b1334/appStoreVersion"): {"id": "new-version"},
            ("PATCH", "/v1/reviewSubmissions/submission"): (200, {}),
            ("GET", "/v1/appStoreVersions/new-version"): version("new-version", "1.0.554", "WAITING_FOR_REVIEW"),
        }))
        with patch.object(train, "ios_phased_release_action", return_value=("none", "no phased release")), patch.object(
            train, "ios_phased_release_paused", return_value=False
        ), patch.object(promote, "require_notes", return_value="- New thing"), patch.object(
            train.subprocess, "run"
        ) as process:
            result = train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        process.assert_not_called()
        self.assertIn("WAITING_FOR_REVIEW (MANUAL)", result)
        writes = [(method, path, payload["data"]) for method, path, payload in asc.mutations()]
        self.assertEqual([path for _, path, _ in writes], [
            "/v1/appStoreVersions", "/v1/appStoreVersionLocalizations", "/v1/appStoreVersionLocalizations",
            "/v1/reviewSubmissions", "/v1/reviewSubmissionItems",
            "/v1/reviewSubmissions/submission",
        ])
        self.assertEqual(writes[0][2]["attributes"]["releaseType"], "MANUAL")
        self.assertEqual(writes[0][2]["relationships"]["build"]["data"]["id"], "b1334")
        self.assertEqual([write[2]["attributes"] for write in writes[1:3]], [
            {"locale": "en-US", "whatsNew": "- New thing"}, {"locale": "fr-FR", "whatsNew": "- New thing"},
        ])
        self.assertEqual(writes[-1][2]["attributes"], {"submitted": True})

    def test_cycle_resumes_editable_draft_without_pinned_replacement_check(self):
        def versions(query):
            if "filter[versionString]" in query:
                return [version("draft", "1.0.554", "PREPARE_FOR_SUBMISSION")]
            return live_responses()[("GET", VERSIONS_PATH)](query)

        asc = FakeASC(live_responses(extra={
            ("GET", VERSIONS_PATH): versions,
            ("GET", "/v1/appStoreVersions/draft/build"): build("old", "1333"),
            ("PATCH", "/v1/appStoreVersions/draft"): (200, {}),
            ("GET", "/v1/appStoreVersions/draft/appStoreVersionLocalizations"): [],
            ("POST", "/v1/appStoreVersionLocalizations"): (201, {}),
            ("GET", f"/v1/apps/{train.APP_ID}/reviewSubmissions"): [],
            ("POST", "/v1/reviewSubmissions"): (201, {"data": {"id": "submission"}}),
            ("GET", "/v1/reviewSubmissions/submission/items"): [],
            ("POST", "/v1/reviewSubmissionItems"): (201, {}),
            ("GET", "/v1/builds/b1334/appStoreVersion"): {"id": "draft"},
            ("PATCH", "/v1/reviewSubmissions/submission"): (200, {}),
            ("GET", "/v1/appStoreVersions/draft"): version("draft", "1.0.554", "WAITING_FOR_REVIEW"),
        }))
        with patch.dict(os.environ, {"TRAIN_MODE": "ios-cycle"}), patch.object(
            train, "ios_phased_release", return_value=None
        ), patch.object(train, "promote_ios_beta", return_value="already promoted"), patch.object(
            train, "_testflight_request", side_effect=AssertionError("unexpected pinned replacement check")
        ):
            result = train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        self.assertIn("WAITING_FOR_REVIEW (MANUAL)", result)
        self.assertEqual(asc.mutations()[0][2]["data"]["relationships"]["build"]["data"]["id"], "b1334")

    def test_submission_updates_an_older_editable_draft(self):
        def find_version(query):
            if "filter[versionString]" in query:
                return []
            self.assertIn("PREPARE_FOR_SUBMISSION", query["filter[appStoreState]"][0])
            return [version("draft", "1.0.554", "PREPARE_FOR_SUBMISSION")]

        asc = FakeASC({
            ("GET", VERSIONS_PATH): find_version,
            ("GET", "/v1/appStoreVersions/draft/build"): build("old", "1334"),
            ("PATCH", "/v1/appStoreVersions/draft"): (200, {}),
            ("GET", "/v1/appStoreVersions/draft/appStoreVersionLocalizations"): [],
            ("POST", "/v1/appStoreVersionLocalizations"): (201, {}),
            ("GET", "/v1/appStoreVersions/draft/appStoreVersionPhasedRelease"): None,
            ("POST", "/v1/appStoreVersionPhasedReleases"): (201, {}),
            ("GET", f"/v1/apps/{train.APP_ID}/reviewSubmissions"): [],
            ("POST", "/v1/reviewSubmissions"): (201, {"data": {"id": "submission"}}),
            ("GET", "/v1/reviewSubmissions/submission/items"): [],
            ("POST", "/v1/reviewSubmissionItems"): (201, {}),
            ("GET", "/v1/builds/b1335/appStoreVersion"): {"id": "draft"},
            ("PATCH", "/v1/reviewSubmissions/submission"): (200, {}),
        })
        candidate = train.IOSCandidate("b1335", "1.0.555", 1335)

        self.assertEqual(train.submit_ios_candidate(asc, candidate, "Changes", ["en-US"]), "draft")

        method, path, patch_body = asc.mutations()[0]
        self.assertEqual((method, path), ("PATCH", "/v1/appStoreVersions/draft"))
        self.assertEqual(patch_body["data"]["attributes"]["versionString"], "1.0.555")
        self.assertEqual(patch_body["data"]["relationships"]["build"]["data"]["id"], "b1335")

    def test_submission_retry_reuses_exact_review_item_and_does_not_send_unrelated_items(self):
        editable = version("new-version", "1.0.554", "PREPARE_FOR_SUBMISSION")
        editable["attributes"]["releaseType"] = "MANUAL"
        item = {"relationships": {"appStoreVersion": train.testflight.relationship("appStoreVersions", "new-version")}}
        asc = FakeASC({
            ("GET", VERSIONS_PATH): [editable],
            ("GET", "/v1/appStoreVersions/new-version/build"): build("b1334", "1334"),
            ("GET", "/v1/appStoreVersions/new-version/appStoreVersionLocalizations"): [
                {"id": "locale", "attributes": {"locale": "en-US", "whatsNew": "Changes"}},
            ],
            ("GET", "/v1/appStoreVersions/new-version/appStoreVersionPhasedRelease"): {
                "id": "phased", "attributes": {"phasedReleaseState": "INACTIVE"},
            },
            ("GET", f"/v1/apps/{train.APP_ID}/reviewSubmissions"): [{"id": "submission"}],
            ("GET", "/v1/reviewSubmissions/submission/items"): [item],
            ("GET", "/v1/builds/b1334/appStoreVersion"): editable,
            ("PATCH", "/v1/reviewSubmissions/submission"): (200, {}),
        })
        candidate = train.IOSCandidate("b1334", "1.0.554", 1334)
        self.assertEqual(train.submit_ios_candidate(asc, candidate, "Changes", ["en-US"]), "new-version")
        self.assertEqual([call[:2] for call in asc.mutations()], [("PATCH", "/v1/reviewSubmissions/submission")])
        asc.calls.clear()
        asc.responses[("GET", "/v1/reviewSubmissions/submission/items")].append({"relationships": {}})
        with self.assertRaisesRegex(train.TrainError, "unrelated items"):
            train.submit_ios_candidate(asc, candidate, "Changes", ["en-US"])
        self.assertEqual(asc.mutations(), [])

    def test_manual_release_type_and_no_phased_flag_stay_available(self):
        # The queue-for-human posture must remain one constant away: MANUAL +
        # --no-phased-release must still be expressible and correctly wired.
        build = promote.IOSBuild("b1", "1.0.554", "1334")
        captured = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            return Mock(returncode=0)

        with patch.object(promote.subprocess, "run", side_effect=fake_run):
            promote.submit_ios(build, "- n", locales=["en-US"], release_type="MANUAL", phased=False)
        command = captured["command"]
        self.assertEqual(command[command.index("--release-type") + 1], "MANUAL")
        self.assertIn("--no-phased-release", command)
        self.assertNotIn("--phased-release", command)

    def test_phased_requires_after_approval(self):
        build = promote.IOSBuild("b1", "1.0.554", "1334")
        with self.assertRaisesRegex(promote.PromotionError, "AFTER_APPROVAL"):
            promote.submit_ios(build, "- n", locales=["en-US"], release_type="MANUAL", phased=True)
        with self.assertRaisesRegex(promote.PromotionError, "MANUAL or AFTER_APPROVAL"):
            promote.submit_ios(build, "- n", locales=["en-US"], release_type="WHENEVER")

    def test_paused_brake_holds_instead_of_asking_for_a_release(self):
        pending = version("pend", "1.0.554", "PENDING_DEVELOPER_RELEASE")
        asc = FakeASC(
            live_responses(
                states={"PENDING_DEVELOPER_RELEASE": [pending]},
                builds={"1.0.554": [build("b1335", "1335"), build("b1334", "1334")]},
                extra={("GET", "/v1/builds/b1334/appStoreVersion"): None},
            )
        )
        with patch.object(promote.subprocess, "run") as run, patch.object(
            train, "ios_phased_release_action", return_value=("none", "phased rollout is PAUSED — the operator brake")
        ), patch.object(train, "ios_phased_release_paused", return_value=True):
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        run.assert_not_called()
        self.assertTrue(summary.startswith("ios=hold (live 1.0.553 phased rollout is PAUSED"))

    def test_blocked_pending_version_is_released_with_the_phased_rollout_attached(self):
        # Apple refuses to cancel a COMPLETE review submission (409) but does
        # honor POST appStoreVersionReleaseRequests (verified live 2026-10-17
        # on 1.0.564): the train attaches the phased rollout first so the
        # release starts at 1% with the pause brake available, then releases.
        pending = version("pend", "1.0.554", "PENDING_DEVELOPER_RELEASE")
        asc = FakeASC(
            live_responses(
                states={"PENDING_DEVELOPER_RELEASE": [pending]},
                builds={"1.0.554": [build("b1335", "1335"), build("b1334", "1334")]},
                extra={("GET", "/v1/builds/b1334/appStoreVersion"): None},
            )
        )
        with _APPROVED_BUILD, patch.object(promote.subprocess, "run") as run, patch.object(
            train, "ios_phased_release_action", return_value=("none", "no phased release")
        ), patch.object(train, "ios_phased_release_paused", return_value=False), patch.object(
            train, "_attach_phased_release"
        ) as attach, patch.object(train, "_release_approved_version") as release:
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        run.assert_not_called()
        attach.assert_called_once_with("pend")
        release.assert_called_once_with("pend", "1.0.554")
        self.assertEqual(summary, "ios=blocked: released approved 1.0.554 (phased rollout attached)")
        self.assertEqual([c for c in asc.mutations() if (c[2] or {}).get("data", {}).get("attributes", {}).get("canceled")], [])

    def _pending_asc(self):
        pending = version("pend", "1.0.554", "PENDING_DEVELOPER_RELEASE")
        return FakeASC(
            live_responses(
                states={"PENDING_DEVELOPER_RELEASE": [pending]},
                builds={"1.0.554": [build("b1335", "1335"), build("b1334", "1334")]},
                extra={("GET", "/v1/builds/b1334/appStoreVersion"): None},
            )
        )

    def test_pending_hold_matches_only_the_approved_pair_and_keeps_android_running(self):
        pending = train.IOSVersion("pend", "1.0.621", train.PENDING_STATE)
        state = train.IOSState("1.0.619", (), (pending,), train.IOSCandidate("new", "1.0.622", 1936), None)
        for hold in ("1.0.621/1926", "", "1.0.621/1928", "1.0.622/1926", "1.0.622/1936"):
            with self.subTest(hold=hold), patch.dict(os.environ, {"IOS_PENDING_RELEASE_HOLD": hold}), patch.object(
                train, "fetch_ios_state", return_value=state
            ), patch.object(train, "_live_version_id", return_value="live"), patch.object(
                train, "ios_version_build", return_value=build("approved", "1926")
            ), patch.object(train, "ios_phased_release", return_value=None), patch.object(
                train, "_attach_phased_release"
            ) as attach, patch.object(train, "_release_approved_version") as release, patch.object(
                train, "run_android", return_value="android=ok"
            ) as android, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(train.main(["--date", "2026-12-24"]), 0)
                android.assert_called_once_with(dry_run=False, release_date="2026-12-24", advance_only=False, scoped_daily=False)
                if hold == "1.0.621/1926":
                    self.assertIn("ios=hold (operator hold on approved 1.0.621/1926)", output.getvalue())
                    attach.assert_not_called()
                    release.assert_not_called()
                else:
                    attach.assert_called_once_with("pend")
                    release.assert_called_once_with("pend", "1.0.621")

    def _during_phase(self, *, value="1.0.553/1>1.0.554", env=None, scoped=True, age_hours=30, state="ACTIVE",
                      verdict="proceed", dry_run=False, asc=None, approved_build="1334", **patches):
        """Run the train against a live 1.0.553 (1) rollout under the 168h window; return (summary, log, store calls)."""
        started = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        phase = {"id": "phase", "attributes": {"phasedReleaseState": state, "startDate": started}}
        health = lambda platform, *, build, stage="hop": train.release_health.HealthVerdict(
            platform, build, stage, verdict if stage == "hop" else "proceed", f"live health {verdict}", ()
        )
        environ = {
            "IOS_SUBMIT_DURING_PHASE": value, "IOS_SUBMIT_IMMEDIATELY": "false", "TRAIN_PLATFORM": "ios",
            "TRAIN_PIN_IOS": "1.0.554/1334", **(env or {}),
        }
        store = Mock()
        store.submit.return_value = "new-version"
        replaced = {
            "IOS_PHASED_JUMP_HOURS": 168, "ios_phased_release": lambda _: phase, "evaluate_rollout_health": health,
            "submit_ios_candidate": store.submit, "_complete_phased_release": store.complete,
            "_pause_phased_release": store.pause, "_attach_phased_release": store.attach,
            "_release_approved_version": store.release, "wait_for_version_state": Mock(), "run_ios_canary": Mock(),
            "check_ios_replacement": Mock(), **patches,
        }
        with patch.dict(os.environ, {k: v for k, v in environ.items() if v is not None}), patch.multiple(
            train, **replaced
        ), patch.object(promote, "require_notes", return_value="- New thing"), patch.object(
            promote, "record_review_submission"
        ), patch.object(
            train, "ios_version_build", return_value=build("approved", approved_build)
        ), redirect_stdout(io.StringIO()) as output:
            for name in [k for k, v in environ.items() if v is None]:
                os.environ.pop(name, None)
            try:
                summary = train.run_ios(
                    dry_run=dry_run, release_date="2026-10-06", scoped_daily=scoped, asc=asc or FakeASC(live_responses())
                )
            except train.TrainError as exc:
                summary = str(exc)
        if state == "PAUSED":
            store.complete.assert_not_called()
            store.pause.assert_not_called()
            if store.attach.called:
                store.attach.assert_called_once_with("pend")
        return summary, output.getvalue(), [name for name, _, _ in store.mock_calls]

    def test_the_named_pair_is_submitted_for_manual_release_during_the_phase(self):
        summary, _, calls = self._during_phase()
        self.assertEqual(summary, "ios=submit 1.0.554 (1334) WAITING_FOR_REVIEW (MANUAL)")
        self.assertEqual(calls, ["submit"])
        summary, output, calls = self._during_phase(dry_run=True)
        self.assertEqual(summary, "ios=dry-run:submit 1.0.554 (1334)")
        self.assertIn("[leave] phased rollout is 30.0h old", output)
        self.assertEqual(calls, [])

    def test_only_the_exact_pair_with_an_exact_scoped_pin_may_submit_during_the_phase(self):
        for value in ("", "1.0.553/2>1.0.554", "1.0.552/1>1.0.554", "1.0.553/1>1.0.555"):
            with self.subTest(value=value):
                summary, _, calls = self._during_phase(value=value)
                self.assertRegex(summary, "^ios=hold .phased rollout is 30.0h old")
                self.assertEqual(calls, [])
        for value in ("1.0.553/1", "1.0.553>1.0.554", "1.0.553/1>1.0.554/1334", "true", "1.0.553/1>1.0.554,1.0.555"):
            with self.subTest(value=value):
                summary, output, calls = self._during_phase(value=value)
                self.assertIn("ios=hold (phased rollout is 30.0h old", summary)
                self.assertIn("IOS_SUBMIT_DURING_PHASE must be X.Y.Z/build>X.Y.Z", output)
                self.assertEqual(calls, [])
        # Scheduled runs have neither a scope nor a pin. A pin without its scope does not qualify either.
        for env in ({"TRAIN_PLATFORM": "", "TRAIN_PIN_IOS": ""}, {"TRAIN_PLATFORM": ""},
                    {"TRAIN_PLATFORM": "", "TRAIN_PIN_IOS": "", "TRAIN_MODE": "ios-cycle", "IOS_SUBMIT_IMMEDIATELY": "true"}):
            with self.subTest(env=env):
                summary, _, calls = self._during_phase(env=env, scoped=False)
                self.assertIn("ios=hold (phased rollout is 30.0h old", summary)
                self.assertEqual(calls, [])
        summary, _, calls = self._during_phase(ios_version_build_number=lambda _: None)
        self.assertIn("ios=hold", summary)
        self.assertEqual(calls, [])

    def _assert_exception_ignored_without_the_soak(self, immediate):
        for soaked in (True, False):
            with self.subTest(soaked=soaked):
                summary, _, calls = self._during_phase(
                    env={"IOS_SUBMIT_IMMEDIATELY": immediate}, ios_build_beta_soak_ready=lambda _: (soaked, "2h")
                )
                self.assertIn("ios=hold (phased rollout is 30.0h old", summary)
                self.assertIn("IOS_SUBMIT_DURING_PHASE ignored because IOS_SUBMIT_IMMEDIATELY is not false", summary)
                self.assertEqual(calls, [])

    def test_submission_exception_is_ignored_when_immediate_submission_is_unset(self):
        self._assert_exception_ignored_without_the_soak(None)

    def test_submission_exception_is_ignored_when_immediate_submission_is_true(self):
        self._assert_exception_ignored_without_the_soak("true")

    def test_every_other_hold_survives_the_submission_exception(self):
        unreadable = Mock(side_effect=train.TrainError("phase lookup failed"))
        cases = (
            ("INACTIVE", {"state": "INACTIVE"}, []),
            ("phase lookup failed", {"ios_phased_release": unreadable}, []),
            ("AUTO_PAUSED", {"verdict": "halt"}, ["pause"]),
            ("live health hold", {"verdict": "hold"}, []),
            ("phased jump held", {"verdict": "hold", "age_hours": 169}, []),
            ("operator brake", {"ios_phased_release_paused": lambda _: True}, []),
            ("paywall hidden", {"ios_paywall_hidden": lambda *_: True}, []),
            ("waiting-beta-soak", {"ios_build_beta_soak_ready": lambda _: (False, "2h")}, []),
            ("unverified PostHog sampling", {"_sampling_ready": lambda *_, **__: False}, []),
        )
        for reason, options, expected in cases:
            with self.subTest(reason=reason):
                summary, _, calls = self._during_phase(**options)
                self.assertIn(reason, summary)
                self.assertEqual(calls, expected)

    def _pending_successor(self, attached=True):
        return FakeASC(live_responses(
            states={train.PENDING_STATE: [version("pend", "1.0.554", train.PENDING_STATE)]},
            extra={("GET", "/v1/builds/b1334/appStoreVersion"): {"id": "pend"} if attached else None},
        ))

    def test_paused_replacement_checks_only_candidate_health_and_leaves_live_phase_alone(self):
        for asc in (None, self._pending_successor(), self._pending_successor(attached=False)):
            with self.subTest(approved=asc is not None):
                health = Mock(return_value=train.release_health.HealthVerdict("ios", "1334", "admit", "proceed", "ok", ()))
                summary, _, calls = self._during_phase(state="PAUSED", asc=asc, evaluate_rollout_health=health)
                health.assert_called_once_with("ios", build="1334", stage="admit")
                if asc is None:
                    self.assertIn("WAITING_FOR_REVIEW (MANUAL)", summary)
                    self.assertEqual(calls, ["submit"])
                else:
                    self.assertIn("released approved 1.0.554", summary)
                    self.assertEqual(calls, ["attach", "release"])

    def test_paused_replacement_requires_scoped_pair_soak_and_candidate_health(self):
        for options in (
            {"scoped": False, "env": {"TRAIN_PIN_IOS": "", "TRAIN_PLATFORM": ""}},
            {"scoped": False},
            {"value": None},
            {"value": "1.0.553/2>1.0.554"},
            {"value": "1.0.553/1>1.0.555"},
            {"env": {"IOS_SUBMIT_IMMEDIATELY": "true"}},
            {"ios_phased_release_paused": lambda _: False},
            {"evaluate_rollout_health": Mock(return_value=train.release_health.HealthVerdict(
                "ios", "1334", "admit", "hold", "thin sample", ()
            ))},
        ):
            for asc in (None, self._pending_successor()):
                with self.subTest(options=options, approved=asc is not None):
                    summary, _, calls = self._during_phase(state="PAUSED", asc=asc, **options)
                    self.assertTrue(summary.startswith(("ios=hold", "ios=held-health")), summary)
                    self.assertEqual(calls, [])

    def test_paused_replacement_uses_approved_pin_after_newer_testflight_upload(self):
        for approved_build, expected in (("1334", ["attach", "release"]), ("1333", [])):
            asc = FakeASC(live_responses(
                states={train.PENDING_STATE: [version("pend", "1.0.554", train.PENDING_STATE)]},
                builds={"1.0.555": [build("b1340", "1340")]},
            ))
            summary, _, calls = self._during_phase(state="PAUSED", asc=asc, approved_build=approved_build)
            self.assertEqual(calls, expected, summary)
            self.assertIn("released approved 1.0.554" if expected else "does not match TRAIN_PIN_IOS", summary)

    def test_paused_replacement_respects_approved_build_pin_and_operator_hold(self):
        for options, reason in (
            ({"approved_build": "1333"}, "does not match TRAIN_PIN_IOS"),
            ({"env": {"IOS_PENDING_RELEASE_HOLD": "1.0.554/1334"}}, "operator hold"),
        ):
            summary, _, calls = self._during_phase(state="PAUSED", asc=self._pending_successor(), **options)
            self.assertIn(reason, summary)
            self.assertEqual(calls, [])

    def test_an_approved_successor_is_never_released_while_the_phase_is_active(self):
        for hold in ("", "1.0.554/1334"):
            for scoped in (True, False):
                env = {"IOS_PENDING_RELEASE_HOLD": hold}
                if not scoped:
                    env |= {"TRAIN_PLATFORM": "", "TRAIN_PIN_IOS": ""}
                approved = {
                    "asc": self._pending_successor(),
                    "env": env, "scoped": scoped,
                }
                with self.subTest(hold=hold, scoped=scoped):
                    summary, _, calls = self._during_phase(**approved)
                    self.assertIn("ios=hold (phased rollout is 30.0h old", summary)
                    self.assertEqual(calls, [])
                    # Once the window or Apple ends the rollout, only the operator hold keeps the successor back.
                    released = [] if hold else ["attach", "release"]
                    self.assertEqual(self._during_phase(**approved, age_hours=169)[2], ["complete", *released])
                    self.assertEqual(self._during_phase(**approved, state="COMPLETE")[2], released)

    def test_approved_visibility_before_attach_and_again_before_release(self):
        for answers, dry in [([False, True], False), ([False, None], True), ([False, False, True], False)]:
            with self.subTest(answers=answers), _APPROVED_BUILD, patch.object(
                train, "ios_phased_release", return_value=None
            ), patch.object(train, "ios_paywall_hidden", side_effect=answers) as check, patch.object(
                train, "_attach_phased_release"
            ) as attach, patch.object(train, "_release_approved_version") as release:
                result = train.run_ios(dry_run=dry, release_date="2026-10-06", asc=self._pending_asc())
                self.assertIn("ios=hold", result)
                self.assertIn("1.0.554/1334 ASC PENDING_DEVELOPER_RELEASE pend", result)
                check.assert_called_with("1.0.554", "1334")
                self.assertEqual(attach.call_count, len(answers) - 2)
                release.assert_not_called()

    def test_first_live_hide_holds_jump_and_allows_android(self):
        with patch.object(train, "fetch_ios_state", return_value=train.fetch_ios_state(FakeASC(live_responses()))), patch.object(
            train, "_live_version_id", return_value="live"
        ), patch.object(train, "ios_paywall_hidden", return_value=True) as check, patch.object(
            train, "ios_phased_release_action", return_value=("complete", "green")
        ), patch.object(train, "_complete_phased_release") as complete, patch.object(
            train, "run_android", return_value="android=ok"
        ) as android, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(train.main(["--advance-rollouts"]), 0)
        check.assert_called_once_with("1.0.553", "1")
        self.assertIn("Release:", output.getvalue())
        self.assertIn("1.0.553/1 ASC READY_FOR_SALE live", output.getvalue())
        complete.assert_not_called()
        android.assert_called_once()

    def test_unverified_live_does_not_prevent_health_pause(self):
        with patch.object(train, "ios_paywall_hidden", return_value=None), patch.object(
            train, "ios_phased_release_action", return_value=("pause", "regression")
        ), patch.object(train, "_pause_phased_release") as pause, self.assertRaises(train.TrainError):
            train.run_ios(dry_run=False, release_date="2026-10-06", asc=FakeASC(live_responses()))
        pause.assert_called_once_with("live")

    def test_visibility_requires_authenticated_boolean(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(train.urllib.request, "build_opener") as opener:
            self.assertIsNone(_PAYWALL_LOOKUP("1.0.619", "42"))
            opener.assert_not_called()
            os.environ["APP_REVIEW_CONFIG_SUBMISSION_TOKEN"] = "test"
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.side_effect = [b'{"hidden":false}', b'{"hidden":"false"}', TimeoutError()]
            self.assertIs(_PAYWALL_LOOKUP("1.0.619", "42"), False)
            self.assertIsNone(_PAYWALL_LOOKUP("1.0.619", "42"))
            self.assertIsNone(_PAYWALL_LOOKUP("1.0.619", "42"))

    def test_an_already_attached_phased_rollout_still_releases_the_approved_version(self):
        # The train's own submit attaches the phased rollout, so Apple rejects
        # the re-attach as a duplicate; the read-back proves it is there.
        asc = self._pending_asc()
        with _APPROVED_BUILD, patch.object(promote.subprocess, "run"), patch.object(
            train, "ios_phased_release_action", return_value=("none", "no phased release")
        ), patch.object(train, "ios_phased_release_paused", return_value=False), patch.object(
            train, "_attach_phased_release", side_effect=train.TrainError("HTTP 409 duplicate")
        ), patch.object(
            train, "ios_phased_release", return_value={"id": "ph1", "attributes": {"phasedReleaseState": "INACTIVE"}}
        ) as read_back, patch.object(train, "_release_approved_version") as release:
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        read_back.assert_called_once_with("pend")
        release.assert_called_once_with("pend", "1.0.554")
        self.assertEqual(summary, "ios=blocked: released approved 1.0.554 (phased rollout attached)")

    def test_a_failed_attach_without_a_phased_rollout_never_releases(self):
        asc = self._pending_asc()
        with _APPROVED_BUILD, patch.object(promote.subprocess, "run"), patch.object(
            train, "ios_phased_release_action", return_value=("none", "no phased release")
        ), patch.object(train, "ios_phased_release_paused", return_value=False), patch.object(
            train, "_attach_phased_release", side_effect=train.TrainError("HTTP 500")
        ), patch.object(train, "ios_phased_release", return_value=None), patch.object(
            train, "_release_approved_version"
        ) as release:
            with self.assertRaisesRegex(train.TrainError, "not attached to approved 1.0.554"):
                train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        release.assert_not_called()

    def test_a_paused_brake_defers_releasing_the_approved_version(self):
        pending = version("pend", "1.0.554", "PENDING_DEVELOPER_RELEASE")
        asc = FakeASC(
            live_responses(
                states={"PENDING_DEVELOPER_RELEASE": [pending]},
                builds={"1.0.554": [build("b1335", "1335"), build("b1334", "1334")]},
                extra={("GET", "/v1/builds/b1334/appStoreVersion"): None},
            )
        )
        with patch.object(promote.subprocess, "run") as run, patch.object(
            train, "ios_phased_release_action", return_value=("none", "phased rollout is PAUSED — the operator brake")
        ), patch.object(train, "ios_phased_release_paused", return_value=True), patch.object(
            train, "_attach_phased_release"
        ) as attach, patch.object(train, "_release_approved_version") as release:
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        run.assert_not_called()
        attach.assert_not_called()
        release.assert_not_called()
        self.assertTrue(summary.startswith("ios=hold (live 1.0.553 phased rollout is PAUSED"))
        self.assertIn("deferred", summary)

    def test_advance_mode_only_checks_the_phase_window(self):
        asc = FakeASC(live_responses())
        with patch.object(train, "ios_phased_release_action", return_value=("none", "phased rollout is 5.0h old (< 12h observation window)")) as check:
            with patch.object(train, "ios_build_beta_soak") as soak:
                summary = train.run_ios(dry_run=False, release_date="2026-10-06", advance_only=True, asc=asc)
            soak.assert_not_called()  # the watch never selects a candidate to submit
        self.assertEqual(summary, "ios=advance (phased rollout is 5.0h old (< 12h observation window))")
        check.assert_called_once()
        self.assertEqual(asc.mutations(), [])

    def test_advance_mode_jumps_when_the_window_has_passed(self):
        asc = FakeASC(live_responses())
        with patch.object(train, "ios_phased_release_action", return_value=("complete", "phased rollout is 12.5h old; releasing to everyone")), patch.object(
            train, "_complete_phased_release"
        ) as complete:
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", advance_only=True, asc=asc)
        complete.assert_called_once_with("live")
        self.assertEqual(summary, "ios=advance (released to everyone (jump to 100%))")

    def test_the_phased_jump_never_fires_while_paused(self):
        # The operator pause is the brake: even weeks old, a PAUSED rollout is
        # never "complete" by the decision helper.
        phased = {"attributes": {"phasedReleaseState": "PAUSED", "startDate": "2026-01-01T00:00:00Z"}}
        with patch.object(train, "ios_phased_release", return_value=phased):
            action, reason = train.ios_phased_release_action(
                "x", now=datetime(2026, 1, 20, tzinfo=timezone.utc)
            )
        self.assertNotEqual(action, "complete")
        self.assertIn("PAUSED", reason)

    def test_the_phased_jump_fires_after_the_observation_window(self):
        phased = {"attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        with patch.object(train, "ios_phased_release", return_value=phased):
            action, reason = train.ios_phased_release_action(
                "x", now=datetime(2026, 1, 1, 13, tzinfo=timezone.utc)
            )
        self.assertEqual(action, "complete")
        self.assertIn("13.0h", reason)

    def test_the_phased_jump_waits_inside_the_observation_window(self):
        phased = {"attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        with patch.object(train, "ios_phased_release", return_value=phased):
            action, reason = train.ios_phased_release_action(
                "x", now=datetime(2026, 1, 1, 5, 59, tzinfo=timezone.utc)
            )
        self.assertNotEqual(action, "complete")
        self.assertIn("6.0h", reason)

    def test_the_phased_jump_holds_for_any_state_but_active(self):
        # Apple's states are ACTIVE, PAUSED, COMPLETE and INACTIVE; only ACTIVE is
        # a live rollout to advance. A finished (COMPLETE) one must not be touched.
        for state in ("COMPLETE", "INACTIVE", "SOMETHING_NEW"):
            phased = {"attributes": {"phasedReleaseState": state, "startDate": "2026-01-01T00:00:00Z"}}
            with patch.object(train, "ios_phased_release", return_value=phased):
                action, reason = train.ios_phased_release_action(
                    "x", now=datetime(2026, 1, 20, tzinfo=timezone.utc)
                )
            self.assertEqual(action, "none" if state == "COMPLETE" else "hold", state)
            self.assertIn(state, reason)

    def _phased_response(self, state):
        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps(
                    {"data": {"type": "appStoreVersionPhasedReleases", "id": "pr-1", "attributes": {"phasedReleaseState": state}}}
                ).encode()

        return Response()

    def test_the_jump_patches_the_phased_release_resource_to_complete(self):
        phased = {"id": "pr-1", "attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        with patch.object(train, "ios_phased_release", return_value=phased), patch.object(
            train, "_asc_rest_token", return_value="faketoken"
        ), patch.object(train.urllib.request, "urlopen", return_value=self._phased_response("COMPLETE")) as urlopen:
            train._complete_phased_release("live")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "PATCH")
        self.assertEqual(request.full_url, "https://api.appstoreconnect.apple.com/v1/appStoreVersionPhasedReleases/pr-1")
        self.assertEqual(
            json.loads(request.data)["data"],
            {"type": "appStoreVersionPhasedReleases", "id": "pr-1", "attributes": {"phasedReleaseState": "COMPLETE"}},
        )

    def test_the_jump_fails_when_the_state_does_not_read_back_complete(self):
        phased = {"id": "pr-1", "attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        with patch.object(train, "ios_phased_release", return_value=phased), patch.object(
            train, "_asc_rest_token", return_value="faketoken"
        ), patch.object(train.urllib.request, "urlopen", return_value=self._phased_response("ACTIVE")):
            with self.assertRaises(train.TrainError):
                train._complete_phased_release("live")

    def test_phased_jump_decision_fails_closed_on_lookup_errors(self):
        with patch.object(train, "ios_phased_release", side_effect=train.TrainError("HTTP 500")):
            action, reason = train.ios_phased_release_action("x")
        self.assertNotEqual(action, "complete")
        self.assertIn("HTTP 500", reason)

    def test_missing_credentials_fail_before_any_store_call(self):
        asc = FakeASC({})
        with patch.dict(train.os.environ, {"APP_STORE_CONNECT_PRIVATE_KEY": ""}):
            with self.assertRaisesRegex(train.TrainError, "APP_STORE_CONNECT_PRIVATE_KEY"):
                train.run_ios(dry_run=True, release_date="2026-10-06", asc=asc)
        self.assertEqual(asc.calls, [])


class ReleaseNotesTests(unittest.TestCase):
    def test_no_release_file_and_no_fragments_blocks_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Mock()
            fake.RELEASES_DIR = Path(tmp)
            fake.unreleased_fragment_paths.return_value = []
            fake.ChangelogError = ValueError
            fake.collect.side_effect = ValueError("no unreleased fragments and no release file")
            with patch.object(train, "spec_from_file_location") as spec, patch.object(train, "module_from_spec", return_value=fake):
                spec.return_value = Mock(loader=Mock())
                with self.assertRaisesRegex(train.TrainError, "no release notes"):
                    train.ensure_release_notes("1.0.554", "2026-10-06", write=False)
                with self.assertRaisesRegex(train.TrainError, "unavailable"):
                    train.ensure_release_notes("1.0.554", "2026-10-06", write=True)

    def test_dry_run_never_writes_release_files(self):
        fake = Mock()
        fake.RELEASES_DIR = Path("/nonexistent")
        fake.unreleased_fragment_paths.return_value = [Path("fragment.json")]
        fake.ChangelogError = ValueError
        with patch.object(train, "spec_from_file_location") as spec, patch.object(train, "module_from_spec", return_value=fake):
            spec.return_value = Mock(loader=Mock())
            train.ensure_release_notes("1.0.554", "2026-10-06", write=False)
        fake.collect.assert_not_called()


class StoreNotesSinceLiveTests(unittest.TestCase):
    """Detailed notes require immutable source bounds, independently for each store.

    Review resubmissions and rollout observations can move long after a binary
    and its notes were fixed. Unknown provenance must not repeat old items or
    advertise fragments from a newer checkout.
    """

    SUBMISSIONS = f"/v1/apps/{train.APP_ID}/reviewSubmissions"

    @staticmethod
    def submission(sid, submitted):
        return {"id": sid, "type": "reviewSubmissions", "attributes": {"submittedDate": submitted}}

    @staticmethod
    def items(version_id):
        return [{"id": f"i-{version_id}", "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": version_id}}}}]

    def test_ios_resubmission_date_does_not_move_the_source_boundary(self):
        source = datetime(2026, 12, 9, 8, 30, tzinfo=timezone.utc)
        asc = FakeASC({
            ("GET", "/v1/appStoreVersions/live/build"): {"id": "build", "attributes": {"version": "1340"}},
            ("GET", self.SUBMISSIONS): [self.submission("resubmit", "2026-12-11T08:30:00Z")],
        })
        fake = Mock()
        fake.source_commit_for_build.return_value = "a" * 40
        fake.source_commit_time.return_value = source
        with patch.object(train, "spec_from_file_location", return_value=Mock(loader=Mock())), patch.object(
            train, "module_from_spec", return_value=fake
        ):
            self.assertEqual(train.ios_live_notes_set_at(asc, "live", "1.0.554"), source)
        fake.source_commit_for_build.assert_called_once_with("1.0.554", "1340", "ios")
        self.assertEqual(len(asc.calls), 1)  # Mutable review dates are never consulted.

    def test_ios_boundary_is_unknown_without_live_build_provenance(self):
        asc = FakeASC({("GET", "/v1/appStoreVersions/live/build"): {"id": "build", "attributes": {"version": "1340"}}})
        fake = Mock()
        fake.source_commit_for_build.return_value = None
        fake.source_commit_time.return_value = None
        with patch.object(train, "spec_from_file_location", return_value=Mock(loader=Mock())), patch.object(
            train, "module_from_spec", return_value=fake
        ):
            self.assertIsNone(train.ios_live_notes_set_at(asc, "live", "1.0.554"))
        fake.source_commit_time.assert_called_once_with(None)

    def test_play_boundary_is_the_immutable_source_of_the_live_release(self):
        source = datetime(2026, 12, 9, 13, 30, 5, tzinfo=timezone.utc)
        name = train._staged_name_with_receipt("1.0.553", notes_source=source, observed=True)
        production = {"track": "production", "releases": [
            {"name": "1.0.552 (gate 2026-12-01-0900)", "versionCodes": ["1246"], "status": "completed"},
            {"name": name, "versionCodes": ["1250"], "status": "inProgress"},
        ]}
        self.assertEqual(train.play_live_notes_set_at(production), source)
        self.assertNotEqual(train._gate_receipt_dt(name), source)
        production["releases"][-1]["status"] = "completed"
        self.assertEqual(train.play_live_notes_set_at(production), source)

    def test_legacy_gate_cannot_be_reused_as_a_notes_boundary(self):
        production = {"track": "production", "releases": [{"name": "1.0.553 (gate 2026-12-11-1330)",
                                   "versionCodes": ["1250"], "status": "completed"}]}
        self.assertIsNone(train.play_live_notes_set_at(production))

    def test_play_boundary_is_unknown_for_a_release_the_train_did_not_stage(self):
        production = {"track": "production", "releases": [{"name": "1.0.552 (1246)", "versionCodes": ["1246"], "status": "completed"}]}
        self.assertIsNone(train.play_live_notes_set_at(production))

    def _collect_with(self, since):
        fake = Mock()
        fake.RELEASES_DIR = Path("/nonexistent")
        fake.unreleased_fragment_paths.return_value = [Path("a.json")]
        fake.ChangelogError = ValueError
        fake.source_commit_for_build.return_value = "a" * 40
        fake.release_since.return_value = {"version": "1.0.608", "date": "2026-12-12", "changes": []}
        with patch.object(train, "spec_from_file_location") as spec, patch.object(train, "module_from_spec", return_value=fake):
            spec.return_value = Mock(loader=Mock())
            train.ensure_release_notes("1.0.608", "2026-12-12", write=True, since=since, store="ios", build="1700")
        fake.source_commit_for_build.assert_called_once_with("1.0.608", "1700", "ios")
        fake.collect.assert_not_called()
        return fake.release_since

    def test_collect_folds_only_fragments_after_the_live_notes(self):
        boundary = datetime(2026, 12, 9, 8, 30, tzinfo=timezone.utc)
        collect = self._collect_with(lambda: boundary)
        collect.assert_called_once_with("1.0.608", "2026-12-12", boundary, source_commit="a" * 40)

    def test_unknown_boundary_folds_nothing_so_old_items_never_repeat(self):
        collect = self._collect_with(lambda: None)
        self.assertIsNone(collect.call_args.args[2])

    def test_android_run_reads_the_boundary_from_the_live_release(self):
        held_off = patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", False)
        held_off.start()
        self.addCleanup(held_off.stop)
        client = Mock()
        tracks = {
            "internal": {"track": "internal", "releases": [{"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "completed"}]},
            "alpha": {"track": "alpha", "releases": []},
            "production": {"track": "production", "releases": [
                {"name": f"1.0.552 (g:6ad00000,n:{int(datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc).timestamp()):08x}00)", "versionCodes": ["1246"], "status": "completed"}]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-12-12", "changes": []}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release) as ensure_notes, patch.object(
                promote, "require_notes", return_value="Bug fixes and improvements"
            ):
                train.run_android(dry_run=False, release_date="2026-12-12")
        since = ensure_notes.call_args.kwargs["since"]
        self.assertEqual(since(), datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc))


class ReleaseExposureTests(unittest.TestCase):
    def test_android_starts_at_ten_percent_and_takes_two_four_hour_hops(self):
        self.assertEqual(train.STAGED_ROLLOUT_FRACTION, 0.10)
        self.assertEqual(train.STAGED_ROLLOUT_LADDER, (0.10, 0.50, 1.0))
        self.assertEqual(train.ROLLOUT_HOP_MIN_HOURS, 4)
        self.assertEqual(train.IOS_PHASED_JUMP_HOURS, 6)


class AndroidTests(unittest.TestCase):
    def setUp(self):
        # Ladder-mechanics tests pin held-changes mode off so they exercise
        # automatic hop mechanics; the dedicated held-mode tests below patch
        # promote.CHANGES_NOT_SENT_FOR_REVIEW to True explicitly.
        held_off = patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", False)
        held_off.start()
        self.addCleanup(held_off.stop)
        self.production = {
            "track": "production",
            "releases": [{"name": "1.0.552 (g:6a961580,n:-00)", "versionCodes": ["1246"], "status": "completed"}],
        }
        self.internal = {
            "track": "internal",
            "releases": [
                {"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "completed"},
                {"name": "1.0.554 (1339)", "versionCodes": ["1339"], "status": "completed"},
            ],
        }
        self.alpha = {"track": "alpha", "releases": [{"name": "1.0.553", "versionCodes": ["1320"], "status": "completed"}]}

    def test_notes_origin_survives_every_rollout_hop(self):
        source = datetime(2026, 12, 9, 10, tzinfo=timezone.utc)
        source_hex = f"{int(source.timestamp()):08x}"
        staged = {"name": f"1.0.554 (g:{source_hex},n:{source_hex})", "versionCodes": ["1340"],
                  "status": "inProgress", "userFraction": 0.10,
                  "releaseNotes": [{"language": "en-US", "text": "Original notes"}]}
        production = {"track": "production", "releases": [staged]}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": production}
        for day, expected_status, expected_fraction in ((10, "inProgress", 0.50), (11, "completed", None)):
            client = Mock()
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "datetime", wraps=datetime) as clock:
                clock.now.return_value = datetime(2026, 12, day, 10, tzinfo=timezone.utc)
                train.run_android(dry_run=False, release_date=f"2026-12-{day}")
            staged = client.edits().tracks().update.call_args.kwargs["body"]["releases"][0]
            production["releases"] = [staged]
            self.assertEqual(staged["status"], expected_status)
            self.assertEqual(staged.get("userFraction"), expected_fraction)
            self.assertEqual(staged["releaseNotes"], [{"language": "en-US", "text": "Original notes"}])
            self.assertEqual(train.play_live_notes_set_at(production), source)
            self.assertEqual(train._gate_receipt_dt(staged["name"]), datetime(2026, 12, day, 10, tzinfo=timezone.utc))

    def test_publication_observation_preserves_notes_origin(self):
        source = datetime(2026, 12, 9, 10, tzinfo=timezone.utc)
        name = train._staged_name_with_receipt("1.0.554", notes_source=source) + train.ANDROID_AUTO_REVIEW
        staged = {"name": name, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.10}
        with patch.object(promote, "play_release_lifecycle", return_value=train.PLAY_PUBLISHED), patch.object(
            promote, "open_play_edit", return_value="edit"
        ), patch.object(promote, "play_track", return_value={"track": "production", "releases": [staged]}), patch.object(promote, "submit_android") as submit:
            train._observe_android_publication(Mock(), name, ["1340"], 0.10, "1.0.554", "Original notes")
        observed = submit.call_args.kwargs["release_name"]
        self.assertTrue(observed.endswith(train.ANDROID_AUTO_ROLLOUT))
        self.assertEqual(train._notes_receipt_dt(observed), source)
        self.assertLessEqual(len(observed), 50)
        self.assertEqual(submit.call_args.args[4], "Original notes")

    def test_newest_code_newer_than_live_wins_across_tracks(self):
        candidate = train.pick_play_candidate({"internal": self.internal, "alpha": self.alpha}, self.production)
        self.assertEqual(candidate, train.PlayCandidate("internal", "1.0.554", "1340"))

    def test_live_or_older_versions_and_drafts_are_ignored(self):
        self.internal["releases"].append({"name": "1.0.555 (1350)", "versionCodes": ["1350"], "status": "draft"})
        for live_name in ("1.0.554 (1340)", "1340 (1.0.554)"):
            with self.subTest(live_name=live_name):
                self.production["releases"][0].update(name=live_name, versionCodes=["1340"])
                self.assertIsNone(
                    train.pick_play_candidate({"internal": self.internal, "alpha": self.alpha}, self.production)
                )

    def test_staged_rollout_written_from_the_source_track_and_haltable(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release), patch.object(
                promote, "require_notes", return_value="Faster sync"
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, f"android=staged 1.0.554 (1340) @{train.STAGED_ROLLOUT_FRACTION:.0%}")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["status"], "inProgress")
        self.assertEqual(body["releases"][0]["userFraction"], train.STAGED_ROLLOUT_FRACTION)
        self.assertEqual(body["releases"][0]["versionCodes"], ["1340"])
        self.assertRegex(body["releases"][0]["name"], r"^1\.0\.554 \(g:[0-9a-f]{8},n:-\)$")
        self.assertEqual(body["releases"][0]["releaseNotes"], [{"language": "en-US", "text": "Faster sync"}])
        client.edits().commit.assert_called_once()

    def test_draft_posture_still_available_when_staged_rollout_disabled(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release), patch.object(
                promote, "require_notes", return_value="Faster sync"
            ), patch.object(train, "STAGED_ROLLOUT_FRACTION", None):
                summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=draft 1.0.554 (1340)")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["status"], "draft")
        self.assertNotIn("userFraction", body["releases"][0])
        client.edits().commit.assert_called_once()

    def test_user_fraction_requires_staged_status(self):
        with self.assertRaisesRegex(promote.PromotionError, "inProgress"):
            promote.submit_android(Mock(), "edit", "1.0.554", "1340", "n", status="completed", user_fraction=0.05)
        with self.assertRaisesRegex(promote.PromotionError, "strictly between"):
            promote.submit_android(Mock(), "edit", "1.0.554", "1340", "n", status="inProgress", user_fraction=1.0)

    def test_held_changes_mode_parks_the_ladder_instead_of_hopping(self):
        client = Mock()
        staged = {"name": STALE_RECEIPT_NAME, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.05}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]):
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=staged 1.0.554 1340 @5% parked (held-changes mode; manual review submission)")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_advance_only_reads_the_play_default_name_and_parks_at_the_current_fraction(self):
        client = Mock()
        staged = {"name": "1605 (1.0.595)", "versionCodes": ["1605"], "status": "inProgress", "userFraction": 0.01}
        tracks = {
            "internal": self.internal,
            "alpha": self.alpha,
            "production": {"track": "production", "releases": [staged]},
        }
        with (
            patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True),
            patch.object(promote, "play_edit", return_value=(client, "edit")),
            patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]),
        ):
            summary = train.run_android(dry_run=False, release_date="2026-11-22", advance_only=True)
            staged["versionCodes"] = ["1604"]
            with self.assertRaisesRegex(train.TrainError, "no readable identity"):
                train.run_android(dry_run=False, release_date="2026-11-22", advance_only=True)
        self.assertEqual(summary, "android=staged 1.0.595 1605 @1% parked (held-changes mode; manual review submission)")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_held_changes_mode_still_stages_but_names_the_send_for_review_step(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release), patch.object(
                promote, "require_notes", return_value="Faster sync"
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(
            summary,
            f"android=staged 1.0.554 (1340) @{train.STAGED_ROLLOUT_FRACTION:.0%} "
            f"(held; send for review in Play Console)",
        )
        client.edits().commit.assert_called_once_with(
            packageName="com.friend.ios", editId="edit", changesNotSentForReview=True
        )

    def test_held_mode_supersedes_a_stale_held_staged_release_with_the_pinned_build(self):
        # 2026-10-28: held 1.0.578/1522 was staged before the Play currency-policy
        # fix, the fixed 1.0.579/1527 sat on internal, and the parked train could
        # never move production to it. Supersede replaces the held commit with the
        # pinned build at the SAME fraction — one held commit, still sent for
        # review by a human, exposure never rises.
        client = Mock()
        base_source = datetime(2026, 10, 20, 10, tzinfo=timezone.utc)
        base_name = f"1.0.577 (g:{int(base_source.timestamp()):08x},n:{int(base_source.timestamp()):08x}00)"
        held_source = datetime(2026, 10, 27, 9, tzinfo=timezone.utc)
        staged = {
            "name": f"1.0.578 (g:{int(held_source.timestamp()):08x},n:{int(held_source.timestamp()):08x}00)",
            "versionCodes": ["1522"],
            "status": "inProgress",
            "userFraction": 0.01,
            "releaseNotes": [{"language": "en-US", "text": "Pre-fix notes"}],
        }
        production = {
            "track": "production",
            "releases": [
                {
                    "name": base_name,
                    "versionCodes": ["1500"],
                    "status": "completed",
                    "releaseNotes": [{"language": "en-US", "text": "Base release notes"}],
                },
                staged,
            ],
        }
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.579.json"
            release.write_text(json.dumps({"version": "1.0.579", "date": "2026-10-28", "changes": ["Currency fix"], "notes_source_time": "2026-10-28T08:00:00Z"}))
            with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
                promote, "play_edit", return_value=(client, "edit")
            ), patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]), patch.object(
                train, "ensure_release_notes", return_value=release
            ) as ensure_notes, patch.object(promote, "require_notes", return_value="Currency fix"), patch.dict(
                train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-28")
        self.assertEqual(
            summary,
            "android=staged-superseded 1.0.578 1522 -> 1.0.579 1527 @1% (held; send for review in Console)",
        )
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["track"], "production")
        # tracks.update replaces the whole releases list: the completed base
        # release must ride along unchanged or the ~99% of users on it lose
        # their release — exactly one inProgress candidate remains.
        self.assertEqual(len(body["releases"]), 2)
        superseding, base = body["releases"]
        self.assertEqual(
            base,
            {
                "name": base_name,
                "versionCodes": ["1500"],
                "status": "completed",
                "releaseNotes": [{"language": "en-US", "text": "Base release notes"}],
            },
        )
        self.assertEqual(superseding["status"], "inProgress")
        self.assertEqual(superseding["versionCodes"], ["1527"])
        self.assertEqual(train._notes_receipt_dt(superseding["name"]), datetime(2026, 10, 28, 8, tzinfo=timezone.utc))
        self.assertEqual(ensure_notes.call_args.kwargs["since"](), base_source)
        # The candidate ships its own What's New; the stale held release's text
        # must not survive the replacement.
        self.assertEqual(superseding["releaseNotes"], [{"language": "en-US", "text": "Currency fix"}])
        self.assertEqual([r for r in body["releases"] if r["status"] == "inProgress"], [superseding])
        client.edits().commit.assert_called_once_with(
            packageName="com.friend.ios", editId="edit", changesNotSentForReview=True
        )

    def test_held_mode_supersede_waits_for_the_weekly_limit(self):
        client = Mock()
        self.production["releases"].append({
            "name": train._staged_name_with_receipt("1.0.553"), "versionCodes": ["1300"],
            "status": "inProgress", "userFraction": 0.10,
        })
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]), patch.dict(
            train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.554/1340"}
        ):
            summary = train.run_android(dry_run=False, release_date="2026-12-25")
        self.assertIn("android=hold (1.0.554 (1340): weekly limit: unknown when 1.0.553 (1300) passed a 5% share", summary)
        client.edits().tracks().update.assert_not_called()

    @patch.object(promote, "submission_hold", _SUBMISSION_HOLD)
    def test_held_mode_supersede_needs_the_exact_allowed_build(self):
        client = Mock()
        self.production["releases"].append({
            "name": train._staged_name_with_receipt("1.0.553"), "versionCodes": ["1300"],
            "status": "inProgress", "userFraction": 0.10,
        })
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]), patch.object(
            train, "android_weekly_hold", return_value=None
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.554/1340", "ANDROID_SUBMIT_ALLOWED_BUILD": "1.0.554/1339"}):
            summary = train.run_android(dry_run=False, release_date="2026-12-25")
        self.assertIn("ANDROID_SUBMIT_ALLOWED_BUILD is '1.0.554/1339', not 1.0.554/1340; nothing submitted", summary)
        client.edits().tracks().update.assert_not_called()

    def test_held_mode_supersede_retains_a_multi_code_completed_base(self):
        # A multi-APK base release keeps every version code through the
        # supersede; dropping a variant would strand its devices.
        client = Mock()
        staged = {
            "name": "1.0.578 (gate 2026-10-27-0900)",
            "versionCodes": ["1522"],
            "status": "inProgress",
            "userFraction": 0.01,
        }
        base = {
            "name": "1.0.577 (g:6a94c400,n:-00)",
            "versionCodes": ["1500", "1499"],
            "status": "completed",
            "releaseNotes": [{"language": "en-US", "text": "Base release notes"}],
            "inAppUpdatePriority": 3,
        }
        production = {"track": "production", "releases": [base, staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.579.json"
            release.write_text(json.dumps({"version": "1.0.579", "date": "2026-10-28", "changes": ["Currency fix"]}))
            with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
                promote, "play_edit", return_value=(client, "edit")
            ), patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]), patch.object(
                train, "ensure_release_notes", return_value=release
            ), patch.object(promote, "require_notes", return_value="Currency fix"), patch.dict(
                train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-28")
        self.assertEqual(
            summary,
            "android=staged-superseded 1.0.578 1522 -> 1.0.579 1527 @1% (held; send for review in Console)",
        )
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(len(body["releases"]), 2)
        superseding, base_in_put = body["releases"]
        self.assertEqual(base_in_put, base)
        self.assertEqual(base_in_put["versionCodes"], ["1500", "1499"])
        self.assertEqual(superseding["status"], "inProgress")
        self.assertEqual(superseding["versionCodes"], ["1527"])
        self.assertEqual(superseding["userFraction"], 0.01)

    def test_held_mode_supersede_keeps_the_fraction_exactly(self):
        # A mid-ladder held fraction (10%) is preserved as 10% — the supersede
        # never restarts at STAGED_ROLLOUT_FRACTION and never raises exposure.
        client = Mock()
        staged = {
            "name": "1.0.578 (g:6a94c400,n:-00)",
            "versionCodes": ["1522"],
            "status": "inProgress",
            "userFraction": 0.10,
        }
        production = {"track": "production", "releases": [staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.579.json"
            release.write_text(json.dumps({"version": "1.0.579", "date": "2026-10-28", "changes": ["Currency fix"]}))
            with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
                promote, "play_edit", return_value=(client, "edit")
            ), patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]), patch.object(
                train, "ensure_release_notes", return_value=release
            ), patch.object(promote, "require_notes", return_value="Currency fix"), patch.dict(
                train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-28")
        self.assertEqual(
            summary,
            "android=staged-superseded 1.0.578 1522 -> 1.0.579 1527 @10% (held; send for review in Console)",
        )
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["userFraction"], 0.10)

    def test_held_mode_does_not_supersede_when_the_candidate_is_not_newer(self):
        # A pinned candidate whose code does not beat the staged code is not a
        # supersede; the rollout stays parked for the operator.
        client = Mock()
        staged = {
            "name": "1.0.578 (gate 2026-10-27-0900)",
            "versionCodes": ["1530"],
            "status": "inProgress",
            "userFraction": 0.01,
        }
        production = {"track": "production", "releases": [staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}):
            summary = train.run_android(dry_run=False, release_date="2026-10-28")
        self.assertEqual(summary, "android=staged 1.0.578 1530 @1% parked (held-changes mode; manual review submission)")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_held_mode_pin_mismatch_refuses_an_unaudited_build(self):
        # The gate pinned the staged (old) version instead of the fix: the store's
        # candidate no longer matches the audited verdict, so refuse exactly like
        # the selection path — never supersede onto an unaudited build.
        client = Mock()
        staged = {
            "name": "1.0.578 (gate 2026-10-27-0900)",
            "versionCodes": ["1522"],
            "status": "inProgress",
            "userFraction": 0.01,
        }
        production = {"track": "production", "releases": [staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.578/1522"}):
            with self.assertRaisesRegex(train.TrainError, "refusing to release an unaudited build"):
                train.run_android(dry_run=False, release_date="2026-10-28")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_held_mode_still_parks_a_halted_rollout_even_with_a_pinned_newer_build(self):
        client = Mock()
        halted = {
            "name": "1.0.578 (gate 2026-10-27-0900)",
            "versionCodes": ["1522"],
            "status": "halted",
            "userFraction": 0.01,
        }
        production = {"track": "production", "releases": [halted]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}):
            summary = train.run_android(dry_run=False, release_date="2026-10-28")
        self.assertEqual(summary, "android=staged-halted 1.0.578 1522")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_held_mode_never_supersedes_a_release_without_a_gate_receipt(self):
        # No receipt in the name means no proof the train wrote it (renamed in
        # Play Console, or older than receipts): a human owns that release.
        client = Mock()
        staged = {"name": "1.0.578 (1522)", "versionCodes": ["1522"], "status": "inProgress", "userFraction": 0.01}
        production = {"track": "production", "releases": [staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}):
            summary = train.run_android(dry_run=False, release_date="2026-10-28")
        self.assertEqual(summary, "android=staged 1.0.578 1522 @1% parked (held-changes mode; manual review submission)")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_held_mode_without_a_pin_keeps_parking(self):
        # An unpinned dispatch (the watch, or a gate run without a pin) must not
        # replace the held rollout: nothing proves the candidate was audited.
        client = Mock()
        staged = {
            "name": "1.0.578 (gate 2026-10-27-0900)",
            "versionCodes": ["1522"],
            "status": "inProgress",
            "userFraction": 0.01,
        }
        production = {"track": "production", "releases": [staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]):
            summary = train.run_android(dry_run=False, release_date="2026-10-28")
        self.assertEqual(summary, "android=staged 1.0.578 1522 @1% parked (held-changes mode; manual review submission)")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_held_mode_supersede_dry_run_writes_nothing(self):
        client = Mock()
        staged = {
            "name": "1.0.578 (gate 2026-10-27-0900)",
            "versionCodes": ["1522"],
            "status": "inProgress",
            "userFraction": 0.01,
        }
        production = {"track": "production", "releases": [staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(promote, "play_track", side_effect=lambda c, e, name: tracks[name]), patch.object(
            train, "ensure_release_notes", return_value=Path("unused")
        ) as ensure_notes, patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}):
            summary = train.run_android(dry_run=True, release_date="2026-10-28")
        self.assertEqual(
            summary,
            "android=dry-run:staged-superseded 1.0.578 1522 -> 1.0.579 1527 @1% (held; would supersede)",
        )
        ensure_notes.assert_called_once_with("1.0.579", "2026-10-28", write=False, since=unittest.mock.ANY, store="android", build="1527")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_held_mode_advance_only_never_supersedes_even_with_a_pin(self):
        # The rollout watch runs advance-only and must never write a candidate,
        # pinned or not.
        client = Mock()
        staged = {
            "name": "1.0.578 (gate 2026-10-27-0900)",
            "versionCodes": ["1522"],
            "status": "inProgress",
            "userFraction": 0.01,
        }
        production = {"track": "production", "releases": [staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", True), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}):
            summary = train.run_android(dry_run=False, release_date="2026-10-28", advance_only=True)
        self.assertEqual(summary, "android=staged 1.0.578 1522 @1% parked (held-changes mode; manual review submission)")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_non_held_mode_keeps_hopping_instead_of_superseding(self):
        # With Play accepting automated review submission again, the ladder is
        # the only path: the staged rollout hops, the newer pinned candidate
        # waits for it to complete, and no supersede fires.
        client = Mock()
        staged = {
            "name": "1.0.578 (gate 2026-10-06-1015)",
            "versionCodes": ["1522"],
            "status": "inProgress",
            "userFraction": 0.05,
            "releaseNotes": [{"language": "en-US", "text": "Shipped text"}],
        }
        production = {"track": "production", "releases": [staged]}
        internal = {
            "track": "internal",
            "releases": [{"name": "1.0.579 (1527)", "versionCodes": ["1527"], "status": "completed"}],
        }
        tracks = {"internal": internal, "alpha": {"track": "alpha", "releases": []}, "production": production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.579/1527"}):
            summary = train.run_android(dry_run=False, release_date="2026-10-28")
        self.assertEqual(summary, "android=staged 1.0.578 1522 @10%")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["versionCodes"], ["1522"])
        self.assertEqual(body["releases"][0]["userFraction"], 0.10)
        client.edits().commit.assert_called_once()

    def test_ladder_promotes_staged_release_one_hop_per_green_day(self):
        client = Mock()
        staged = {"name": STALE_RECEIPT_NAME, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.05}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release), patch.object(
                promote, "require_notes", return_value="Faster sync"
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=staged 1.0.554 1340 @10%")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["status"], "inProgress")
        self.assertEqual(body["releases"][0]["userFraction"], 0.10)
        client.edits().commit.assert_called_once()

    def test_ladder_completes_at_the_top(self):
        client = Mock()
        staged = {"name": STALE_RECEIPT_NAME, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.50}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release), patch.object(
                promote, "require_notes", return_value="Faster sync"
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=completed 1.0.554 1340 100%")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["status"], "completed")
        self.assertNotIn("userFraction", body["releases"][0])
        client.edits().commit.assert_called_once()

    def test_ladder_completion_reports_an_unverified_posthog_prune(self):
        client = Mock()
        staged = {
            "name": STALE_RECEIPT_NAME,
            "versionCodes": ["1340"],
            "status": "inProgress",
            "userFraction": 0.50,
        }
        tracks = {
            "internal": self.internal,
            "alpha": self.alpha,
            "production": {"track": "production", "releases": [staged]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release), patch.object(
                promote, "require_notes", return_value="Faster sync"
            ), patch.object(train, "_sync_canary_builds", return_value=False) as sync:
                with self.assertRaisesRegex(train.TrainError, "completed-build canary prune"):
                    train.run_android(dry_run=False, release_date="2026-10-06")
        sync.assert_has_calls([
            call(["1340"], platform="android", dry_run=False, preserve_existing=False),
            call([], platform="android", dry_run=False),
        ])
        client.edits().tracks().update.assert_called_once()
        client.edits().commit.assert_called_once()

    def test_ladder_leaves_halted_staged_releases_to_a_human(self):
        client = Mock()
        halted = {"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "halted", "userFraction": 0.05}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [halted]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "_sync_canary_builds", return_value=True) as sync:
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        sync.assert_called_once_with(["1340"], platform="android", dry_run=False, preserve_existing=False)
        self.assertEqual(summary, "android=staged-halted 1.0.554 1340")
        client.edits().tracks().update.assert_not_called()

    def test_fractionless_inprogress_is_also_the_halted_shape(self):
        client = Mock()
        halted = {"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "inProgress"}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [halted]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ):
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=staged-halted 1.0.554 1340")
        client.edits().tracks().update.assert_not_called()

    def test_ladder_keeps_hopping_while_a_newer_candidate_waits(self):
        client = Mock()
        staged = {"name": STALE_RECEIPT_NAME, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.05}
        newer_internal = {
            "track": "internal",
            "releases": [{"name": "1.0.555 (1350)", "versionCodes": ["1350"], "status": "completed"}],
        }
        tracks = {"internal": newer_internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release) as ensure_notes, patch.object(
                promote, "require_notes", return_value="Faster sync"
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=staged 1.0.554 1340 @10%")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["versionCodes"], ["1340"])
        self.assertEqual(body["releases"][0]["userFraction"], 0.10)
        client.edits().commit.assert_called_once()

    def test_ladder_hop_reuses_the_notes_play_already_holds(self):
        client = Mock()
        staged = {
            "name": STALE_RECEIPT_NAME,
            "versionCodes": ["1340"],
            "status": "inProgress",
            "userFraction": 0.05,
            "releaseNotes": [{"language": "en-US", "text": "Shipped text"}],
        }
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "ensure_release_notes") as ensure_notes:
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=staged 1.0.554 1340 @10%")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["releaseNotes"], [{"language": "en-US", "text": "Shipped text"}])
        ensure_notes.assert_not_called()

    def test_disabled_staged_rollout_parks_an_in_flight_rollout(self):
        client = Mock()
        staged = {"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.05}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "STAGED_ROLLOUT_FRACTION", None):
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=staged 1.0.554 1340 @5% parked (staged disabled)")
        client.edits().tracks().update.assert_not_called()

    def test_a_fresh_gate_receipt_holds_position_inside_the_observation_window(self):
        client = Mock()
        receipt = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d-%H%M")
        staged = {"name": f"1.0.554 (gate {receipt})", "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.05}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ):
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertIn("android=staged 1.0.554 1340 @5%", summary)
        self.assertTrue(summary.endswith("window 4h)"))
        client.edits().tracks().update.assert_not_called()

    def test_a_dry_run_also_holds_position_after_a_gate_receipt(self):
        client = Mock()
        receipt = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d-%H%M")
        staged = {"name": f"1.0.554 (gate {receipt})", "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.25}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ):
            summary = train.run_android(dry_run=True, release_date="2026-10-06")
        self.assertIn("android=staged 1.0.554 1340 @25%", summary)
        self.assertTrue(summary.endswith("window 4h)"))
        client.edits().tracks().update.assert_not_called()

    def test_a_stale_receipt_hops_again(self):
        client = Mock()
        staged = {
            "name": "1.0.554 (gate 2026-10-06-1015)",
            "versionCodes": ["1340"],
            "status": "inProgress",
            "userFraction": 0.05,
            "releaseNotes": [{"language": "en-US", "text": "Shipped text"}],
        }
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "ensure_release_notes") as ensure_notes:
            summary = train.run_android(dry_run=False, release_date="2026-10-07")
        self.assertEqual(summary, "android=staged 1.0.554 1340 @10%")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertRegex(body["releases"][0]["name"], r"^1\.0\.554 \(g:[0-9a-f]{8},n:-\)$")
        self.assertEqual(body["releases"][0]["userFraction"], 0.10)
        client.edits().commit.assert_called_once()

    def test_a_receipt_free_name_is_stamped_and_held_not_hopped(self):
        # A rollout renamed in Play Console, or one in flight from before
        # receipts existed, has no proof of when it reached its fraction. It
        # gets a receipt at the same fraction and waits out the window.
        for advance_only in (False, True):
            with self.subTest(advance_only=advance_only):
                client = Mock()
                staged = {
                    "name": "1.0.554 (1340)",
                    "versionCodes": ["1340"],
                    "status": "inProgress",
                    "userFraction": 0.05,
                    "releaseNotes": [{"language": "en-US", "text": "Shipped text"}],
                }
                tracks = {
                    "internal": self.internal,
                    "alpha": self.alpha,
                    "production": {"track": "production", "releases": [staged]},
                }
                with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                    promote, "play_track", side_effect=lambda c, e, name: tracks[name]
                ), patch.object(train, "ensure_release_notes") as ensure_notes:
                    summary = train.run_android(dry_run=False, release_date="2026-10-06", advance_only=advance_only)
                self.assertEqual(summary, "android=staged 1.0.554 1340 @5% (no gate receipt; stamped, holding 4h)")
                body = client.edits().tracks().update.call_args.kwargs["body"]
                self.assertEqual(body["releases"][0]["status"], "inProgress")
                self.assertEqual(body["releases"][0]["userFraction"], 0.05)
                self.assertRegex(body["releases"][0]["name"], r"^1\.0\.554 \(g:[0-9a-f]{8},n:-\)$")
                self.assertEqual(body["releases"][0]["releaseNotes"], [{"language": "en-US", "text": "Shipped text"}])
                ensure_notes.assert_not_called()

    def test_the_stamp_holds_the_next_run(self):
        # The stamped name is what Play hands back next time: inside the window it holds.
        client = Mock()
        staged = {"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.05,
                  "releaseNotes": [{"language": "en-US", "text": "Shipped text"}]}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ):
            train.run_android(dry_run=False, release_date="2026-10-06")
            staged["name"] = client.edits().tracks().update.call_args.kwargs["body"]["releases"][0]["name"]
            client.reset_mock()
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertTrue(summary.endswith("window 4h)"), summary)
        client.edits().tracks().update.assert_not_called()

    def test_a_receipt_free_dry_run_reports_the_stamp_without_writing(self):
        client = Mock()
        staged = {"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.10,
                  "releaseNotes": [{"language": "en-US", "text": "Shipped text"}]}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ):
            summary = train.run_android(dry_run=True, release_date="2026-10-06")
        self.assertEqual(summary, "android=dry-run:staged-stamp 1.0.554 1340 @10% (no gate receipt; would stamp and hold)")
        client.edits().tracks().update.assert_not_called()

    def test_ladder_parks_a_rollout_with_multiple_apk_codes(self):
        client = Mock()
        staged = {
            "name": STALE_RECEIPT_NAME,
            "versionCodes": ["1340", "1339"],
            "status": "inProgress",
            "userFraction": 0.05,
            "releaseNotes": [{"language": "en-US", "text": "Shipped text"}],
        }
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "ensure_release_notes") as ensure_notes:
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertIn("codes ['1340', '1339'] at 5.00%; ambiguous version codes", summary)
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()
        ensure_notes.assert_not_called()

    def test_ladder_dry_run_validates_the_notes_fallback(self):
        client = Mock()
        staged = {"name": STALE_RECEIPT_NAME, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.05}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "ensure_release_notes", side_effect=train.TrainError("no release notes for 1.0.554")):
            with self.assertRaisesRegex(train.TrainError, "no release notes"):
                train.run_android(dry_run=True, release_date="2026-10-06")
        client.edits().tracks().update.assert_not_called()

    def test_missing_staged_release_file_reports_a_failed_platform_not_a_traceback(self):
        # A staged release with no Play notes and no durable releases/<v>.json:
        # require_notes raises PromotionError, which main() does not catch —
        # the ladder path must convert it so TRAIN SUMMARY reports the failure.
        client = Mock()
        staged = {"name": STALE_RECEIPT_NAME, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.05}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": {"track": "production", "releases": [staged]}}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "ensure_release_notes", return_value=Path("/nonexistent/1.0.554.json")):
            with self.assertRaisesRegex(train.TrainError, "no usable What's-New text"):
                train.run_android(dry_run=False, release_date="2026-10-06")
        client.edits().tracks().update.assert_not_called()

    def test_existing_draft_with_the_same_code_is_idempotent(self):
        self.production["releases"].append({"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "draft"})
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "STAGED_ROLLOUT_FRACTION", None):
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=leave draft 1.0.554 (1340)")
        client.edits().tracks().update.assert_not_called()

    def test_legacy_draft_converts_into_a_staged_rollout(self):
        self.production["releases"].append({"name": "1.0.554 (1340)", "versionCodes": ["1340"], "status": "draft"})
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release), patch.object(
                promote, "require_notes", return_value="Faster sync"
            ):
                summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, f"android=staged 1.0.554 (1340) @{train.STAGED_ROLLOUT_FRACTION:.0%}")
        body = client.edits().tracks().update.call_args.kwargs["body"]
        self.assertEqual(body["releases"][0]["status"], "inProgress")
        self.assertEqual(body["releases"][0]["userFraction"], train.STAGED_ROLLOUT_FRACTION)
        client.edits().commit.assert_called_once()

    def test_dry_run_does_not_write_the_track(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "ensure_release_notes", return_value=Path("unused")):
            summary = train.run_android(dry_run=True, release_date="2026-10-06")
        self.assertEqual(summary, f"android=dry-run:staged 1.0.554 (1340) @{train.STAGED_ROLLOUT_FRACTION:.0%}")
        client.edits().tracks().update.assert_not_called()

    def test_dry_run_reports_a_draft_when_staged_rollouts_are_disabled(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "ensure_release_notes", return_value=Path("unused")), patch.object(
            train, "STAGED_ROLLOUT_FRACTION", None
        ):
            summary = train.run_android(dry_run=True, release_date="2026-10-06")
        self.assertEqual(summary, "android=dry-run:draft 1.0.554 (1340)")
        client.edits().tracks().update.assert_not_called()

    def test_a_matching_android_pin_still_stages_the_candidate(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp) / "1.0.554.json"
            release.write_text(json.dumps({"version": "1.0.554", "date": "2026-10-06", "changes": ["Faster sync"]}))
            with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "ensure_release_notes", return_value=release), patch.object(
                promote, "require_notes", return_value="Faster sync"
            ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.554/1340"}):
                summary = train.run_android(dry_run=False, release_date="2026-10-06", scoped_daily=True)
        self.assertEqual(summary, f"android=staged 1.0.554 (1340) @{train.STAGED_ROLLOUT_FRACTION:.0%}")
        client.edits().commit.assert_called_once()

    def test_advance_mode_never_stages_a_candidate(self):
        # The watch runs advance-only with no pin; with no rollout in flight and a
        # newer internal build it must not start a production rollout.
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "ensure_release_notes") as notes, patch.object(promote, "submit_android") as submit:
            summary = train.run_android(dry_run=False, release_date="2026-10-06", advance_only=True)
        self.assertEqual(summary, "android=advance (no staged rollout in flight; candidate 1.0.554 (1340) waits for the gate)")
        submit.assert_not_called()
        notes.assert_not_called()
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_advance_mode_retries_completed_android_canary_prune_without_a_staged_rollout(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "_sync_canary_builds", return_value=False) as sync:
            with self.assertRaisesRegex(train.TrainError, "pruning completed Android builds"):
                train.run_android(dry_run=False, release_date="2026-10-06", advance_only=True)
        sync.assert_called_once_with([], platform="android", dry_run=False)
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_a_drifted_android_pin_fails_closed_before_any_write(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.553/1320"}):
            with self.assertRaisesRegex(train.TrainError, "TRAIN_PIN_ANDROID"):
                train.run_android(dry_run=False, release_date="2026-10-06")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_scoped_android_drift_parks_before_hopping_a_staged_rollout(self):
        client = Mock()
        staged = {
            "name": "1.0.553 (gate 2026-10-06-1015)",
            "versionCodes": ["1320"],
            "status": "inProgress",
            "userFraction": 0.05,
            "releaseNotes": [{"language": "en-US", "text": "Shipped text"}],
        }
        production = {"track": "production", "releases": self.production["releases"] + [staged]}
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.554/1339"}):
            with self.assertRaisesRegex(train.TrainError, "does not match 1.0.554/1340"):
                train.run_android(dry_run=False, release_date="2026-10-06", scoped_daily=True)
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_a_drifted_android_pin_fails_closed_even_in_dry_run(self):
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "9.9.9/9999"}):
            with self.assertRaisesRegex(train.TrainError, "unaudited"):
                train.run_android(dry_run=True, release_date="2026-10-06")
        client.edits().tracks().update.assert_not_called()

    def test_a_none_pin_over_a_fresh_candidate_fails_closed(self):
        # The gate audited "no Android candidate exists"; a build that appeared
        # in the audit->dispatch gap is unaudited and must not be released.
        client = Mock()
        tracks = {"internal": self.internal, "alpha": self.alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "none"}):
            with self.assertRaisesRegex(train.TrainError, "unaudited"):
                train.run_android(dry_run=False, release_date="2026-10-06")
        client.edits().tracks().update.assert_not_called()

    def test_a_none_pin_with_no_candidate_is_an_audited_no_op(self):
        # Nothing newer than live anywhere: the none verdict matches, android=nothing.
        client = Mock()
        stale = {
            "track": "internal",
            "releases": [{"name": "1.0.552 (1200)", "versionCodes": ["1200"], "status": "completed"}],
        }
        stale_alpha = {"track": "alpha", "releases": [{"name": "1.0.551 (1190)", "versionCodes": ["1190"], "status": "completed"}]}
        tracks = {"internal": stale, "alpha": stale_alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "none"}):
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=nothing (live 1.0.552)")
        client.edits().tracks().update.assert_not_called()

    def test_a_pinned_candidate_that_vanished_fails_closed(self):
        # The gate pinned an audited build the store no longer offers.
        client = Mock()
        stale = {
            "track": "internal",
            "releases": [{"name": "1.0.552 (1200)", "versionCodes": ["1200"], "status": "completed"}],
        }
        stale_alpha = {"track": "alpha", "releases": [{"name": "1.0.551 (1190)", "versionCodes": ["1190"], "status": "completed"}]}
        tracks = {"internal": stale, "alpha": stale_alpha, "production": self.production}
        with patch.object(promote, "play_edit", return_value=(client, "edit")), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.554/1340"}):
            with self.assertRaisesRegex(train.TrainError, "no internal/alpha build is newer"):
                train.run_android(dry_run=False, release_date="2026-10-06")
        client.edits().tracks().update.assert_not_called()


class PinTests(unittest.TestCase):
    def test_store_pin_parses_the_gate_identifier(self):
        with patch.dict(train.os.environ, {"TRAIN_PIN_IOS": "1.0.554/1334"}):
            self.assertEqual(train.store_pin("TRAIN_PIN_IOS"), train.StorePin("1.0.554", "1334"))
        with patch.dict(train.os.environ, {"TRAIN_PIN_IOS": " 1.0.554 / 1334 "}):
            self.assertEqual(train.store_pin("TRAIN_PIN_IOS"), train.StorePin("1.0.554", "1334"))
        with patch.dict(train.os.environ, {"TRAIN_PIN_IOS": ""}):
            self.assertIsNone(train.store_pin("TRAIN_PIN_IOS"))

    def test_store_pin_none_encodes_an_audited_no_candidate(self):
        for raw in ("none", "NONE", " none "):
            with patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": raw}):
                pin = train.store_pin("TRAIN_PIN_ANDROID")
                self.assertTrue(pin.is_none)
                self.assertFalse(pin.matches("1.0.554", "1340"))

    def test_store_pin_malformed_fails_closed(self):
        for bad in ("1.0.554", "1334", "1.0.554/13x4", "v1.0.554/1334", "null", "n/a"):
            with patch.dict(train.os.environ, {"TRAIN_PIN_IOS": bad}):
                with self.assertRaisesRegex(train.TrainError, "X.Y.Z/build or none"):
                    train.store_pin("TRAIN_PIN_IOS")

    def test_slow_external_beta_review_still_submits_the_exact_store_pin(self):
        asc = FakeASC(
            live_responses(
                extra={
                    ("GET", "/v1/builds/b1334/appStoreVersion"): {"id": "new-version", "attributes": {"appStoreState": "WAITING_FOR_REVIEW"}},
                    ("GET", "/v1/appStoreVersions/new-version"): {"id": "new-version", "attributes": {"appStoreState": "WAITING_FOR_REVIEW"}},
                }
            )
        )

        def beta_request(path, *args):
            if "versionString" in path:
                return {"data": []}
            if path.startswith("apps/"):
                version_row = version("new-version", "1.0.554", "WAITING_FOR_REVIEW")
                version_row["relationships"] = {"build": {"data": {"id": "b1334"}}}
                return {"data": [version_row], "included": [
                    build("b1334", "1334") | {"type": "builds"},
                ]}
            if path.startswith("builds/b1334?"):
                return beta_snapshot("WAITING_FOR_BETA_REVIEW")
            self.fail(f"unexpected beta request {path} {args}")

        output = io.StringIO()
        with patch.dict(train.os.environ, CREDENTIALS | {"TRAIN_PIN_IOS": "1.0.554/1334"}), patch.object(
            train, "_asc_rest_token", return_value="faketoken"
        ), patch.object(train, "_testflight_request", side_effect=beta_request), patch.object(
            train, "ios_phased_release_action", return_value=("none", "no phased release")
        ), patch.object(train, "ios_phased_release_paused", return_value=False), patch.object(
            train, "_attach_phased_release"
        ), patch.object(train, "submit_ios_candidate", return_value="new-version") as submit, patch.object(
            promote, "require_notes", return_value="- New thing"
        ), patch.object(train, "ensure_release_notes"), redirect_stdout(output):
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", scoped_daily=True, asc=asc)
        self.assertTrue(summary.startswith("ios=submit"))
        self.assertEqual(submit.call_args.args[1], train.IOSCandidate("b1334", "1.0.554", 1334))
        receipt = json.loads(output.getvalue().split("IOS_TESTFLIGHT_CANARY ", 1)[1].splitlines()[0])
        self.assertEqual(receipt["outcome"], "waiting")
        self.assertEqual(receipt["pin"], "1.0.554/1334")
        self.assertFalse(receipt["member"])
        self.assertFalse(receipt["explicit_email_sent"])

    def test_concrete_operator_brake_holds_candidate_even_if_beta_could_proceed(self):
        asc = FakeASC(live_responses())
        with patch.dict(train.os.environ, CREDENTIALS | {"TRAIN_PIN_IOS": "1.0.554/1334"}), patch.object(
            train, "ios_phased_release_action", return_value=("none", "paused")
        ), patch.object(train, "ios_phased_release_paused", return_value=True), patch.object(
            train, "run_ios_canary"
        ) as canary, patch.object(train, "submit_ios_candidate") as submit:
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", scoped_daily=True, asc=asc)
        self.assertIn("PAUSED", summary)
        submit.assert_not_called()
        canary.assert_not_called()

    def test_concrete_capture_regression_holds_testflight_retry(self):
        output = io.StringIO()
        with patch.object(train, "_asc_rest_token", return_value="faketoken"), patch.object(
            train, "evaluate_rollout_health", return_value=train.release_health.HealthVerdict(
                "ios", "1334", "hop", "halt", "56 wedge users/day, over the 50/day cap", ()
            )
        ) as health, patch.object(train, "_testflight_request") as request, redirect_stdout(output):
            train.run_ios_canary(train.StorePin("1.0.554", "1334"), retry=True)
        request.assert_not_called()
        health.assert_called_once_with("ios", build="1334", stage="admit", allow_override=False)
        self.assertIn('"outcome": "hold"', output.getvalue())
        self.assertIn("56 wedge users/day", output.getvalue())

    def test_canary_only_run_never_invokes_store_exposure_ladders(self):
        env = {
            "TRAIN_PLATFORM": "ios",
            "TRAIN_IOS_CANARY_ONLY": "true",
            "TRAIN_IOS_CANARY_PIN": "1.0.554/1334",
            "TRAIN_PIN_IOS": "skip",
        }
        with patch.dict(train.os.environ, env), patch.object(train, "run_ios") as ios, patch.object(
            train, "run_android"
        ) as android, patch.object(train, "run_ios_canary") as canary:
            self.assertEqual(train.main(["--advance-rollouts"]), 0)
        canary.assert_called_once_with(train.StorePin("1.0.554", "1334"), retry=True)
        ios.assert_not_called()
        android.assert_not_called()

    def test_replacing_attached_binary_requires_and_records_specific_reason(self):
        candidate = train.IOSCandidate("b1340", "1.0.554", 1340)
        previous = {"id": "b1334", "attributes": {"version": "1334"}}
        with patch.object(train, "_asc_rest_token", return_value="faketoken"), patch.object(
            train.testflight, "versions", return_value=[({}, previous)]
        ), patch.dict(train.os.environ, {"TRAIN_IOS_REPLACEMENT_REASON": ""}):
            with self.assertRaisesRegex(train.TrainError, "1.0.554/1334 is already attached"):
                train.check_ios_replacement(candidate)
            with patch.dict(train.os.environ, {"TRAIN_IOS_REPLACEMENT_REASON": "SCA-1: recording stops"}), redirect_stdout(io.StringIO()) as output:
                train.check_ios_replacement(candidate)
        self.assertIn('"previous": "1.0.554/1334"', output.getvalue())
        self.assertIn('"replacement": "1.0.554/1340"', output.getvalue())
        self.assertIn("SCA-1: recording stops", output.getvalue())

    def test_a_drifted_ios_pin_fails_closed_before_any_mutation(self):
        asc = FakeASC(live_responses())
        with patch.dict(train.os.environ, CREDENTIALS | {"TRAIN_PIN_IOS": "1.0.555/1400"}), patch.object(
            train, "ios_phased_release_action", return_value=("none", "no phased release")
        ), patch.object(train, "ios_phased_release_paused", return_value=False), patch.object(
            promote.subprocess, "run"
        ) as run:
            with self.assertRaisesRegex(train.TrainError, "unaudited"):
                train.run_ios(dry_run=False, release_date="2026-10-06", asc=asc)
        run.assert_not_called()
        self.assertEqual(asc.mutations(), [])

    def test_scoped_ios_drift_parks_before_completing_the_live_rollout(self):
        with patch.dict(train.os.environ, CREDENTIALS | {"TRAIN_PIN_IOS": "1.0.554/1333"}), patch.object(
            train, "ios_phased_release_action", return_value=("complete", "ready")
        ), patch.object(train, "_complete_phased_release") as complete:
            with self.assertRaisesRegex(train.TrainError, "does not match 1.0.554/1334"):
                train.run_ios(dry_run=False, release_date="2026-10-06", scoped_daily=True, asc=FakeASC(live_responses()))
        complete.assert_not_called()

    def test_scoped_ios_parks_an_older_approved_build_outside_the_pin(self):
        pending = version("pending", "1.0.554", train.PENDING_STATE)
        asc = FakeASC(live_responses(states={train.PENDING_STATE: [pending]}, builds={"1.0.555": [build("b1340", "1340")]}))
        with patch.dict(train.os.environ, CREDENTIALS | {"TRAIN_PIN_IOS": "1.0.555/1340"}), patch.object(
            train, "ios_phased_release_action", return_value=("complete", "ready")
        ), patch.object(train, "_complete_phased_release") as complete, patch.object(
            train, "_attach_phased_release"
        ) as attach, patch.object(train, "_release_approved_version") as release:
            summary = train.run_ios(dry_run=False, release_date="2026-10-06", scoped_daily=True, asc=asc)
        self.assertIn("ios=hold", summary)
        complete.assert_not_called()
        attach.assert_not_called()
        release.assert_not_called()

    def test_scoped_missing_or_no_candidate_pin_stops_before_either_store(self):
        for raw in ("", "none", "skip"):
            with self.subTest(pin=raw), patch.dict(
                train.os.environ, CREDENTIALS | {"TRAIN_PIN_IOS": raw, "TRAIN_PIN_ANDROID": raw}
            ), patch.object(train, "fetch_ios_state") as asc, patch.object(promote, "play_edit") as play:
                for run in (train.run_ios, train.run_android):
                    with self.assertRaises(train.TrainError):
                        run(dry_run=False, release_date="2026-10-06", scoped_daily=True)
                asc.assert_not_called()
                play.assert_not_called()

    def test_skip_defense_fails_closed_even_with_legacy_scope(self):
        with patch.dict(train.os.environ, CREDENTIALS | {"TRAIN_PIN_IOS": "skip", "TRAIN_PIN_ANDROID": "skip"}), patch.object(
            train, "fetch_ios_state"
        ) as asc, patch.object(promote, "play_edit") as play, redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(train.main(["--platform", "both", "--date", "2026-10-06"]), 1)
        self.assertIn("ios=FAILED android=FAILED", stdout.getvalue())
        asc.assert_not_called()
        play.assert_not_called()


class MainTests(unittest.TestCase):
    def test_summary_line_and_exit_code(self):
        with patch.object(train, "run_ios", return_value="ios=nothing"), patch.object(
            train, "run_android", side_effect=train.TrainError("Play down")
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                code = train.main(["--platform", "both", "--date", "2026-10-06"])
        self.assertEqual(code, 1)
        self.assertIn("TRAIN SUMMARY: ios=nothing android=FAILED", out.getvalue())
        self.assertIn("FAIL android: Play down", out.getvalue())

    def test_promote_beta_hold_is_reported_as_a_failed_run(self):
        out = io.StringIO()
        with patch.object(
            train, "promote_ios_beta", return_value="ios-beta=hold (PostHog readback failed)"
        ), redirect_stdout(out):
            code = train.main(["--promote-beta"])
        self.assertEqual(code, 1)
        self.assertIn("FAIL ios-beta=hold (PostHog readback failed)", out.getvalue())
        self.assertIn("TRAIN SUMMARY: ios-beta=FAILED", out.getvalue())

    def test_platform_selection(self):
        with patch.object(train, "run_ios", return_value="ios=nothing") as ios, patch.object(train, "run_android") as android:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(train.main(["--platform", "ios", "--date", "2026-10-06"]), 0)
        ios.assert_called_once()
        android.assert_not_called()

    def test_scoped_selection_never_invokes_excluded_platform(self):
        for selected in ("ios", "android"):
            with self.subTest(selected=selected), patch.object(train, "run_ios", return_value="ios=submit") as ios, patch.object(
                train, "run_android", return_value="android=staged"
            ) as android, redirect_stdout(io.StringIO()):
                with patch.dict(os.environ, {"TRAIN_PLATFORM": selected, "TRAIN_ADVANCE_ROLLOUTS": "false"}):
                    self.assertEqual(train.main(["--platform", "both", "--date", "2026-10-06"]), 0)
                for platform, runner in (("ios", ios), ("android", android)):
                    if platform == selected:
                        runner.assert_called_once_with(dry_run=False, release_date="2026-10-06", advance_only=False, scoped_daily=True)
                    else:
                        runner.assert_not_called()

    def test_a_scoped_drift_does_not_stop_the_other_admitted_platform(self):
        for failed in ("ios", "android"):
            with self.subTest(failed=failed), patch.object(train, "run_ios", return_value="ios=submit") as ios, patch.object(
                train, "run_android", return_value="android=staged"
            ) as android, redirect_stdout(io.StringIO()) as stdout:
                runner = ios if failed == "ios" else android
                runner.side_effect = train.TrainError("audit pin drift")
                with patch.dict(os.environ, {"TRAIN_PLATFORM": "both", "TRAIN_ADVANCE_ROLLOUTS": "false"}):
                    self.assertEqual(train.main(["--platform", "both", "--date", "2026-10-06"]), 1)
                ios.assert_called_once()
                android.assert_called_once()
                self.assertIn(f"{failed}=FAILED", stdout.getvalue())

    def test_invalid_or_conflicting_scope_never_calls_either_runner(self):
        for scope in ("invalid", "android", "both"):
            with self.subTest(scope=scope), patch.dict(os.environ, {"TRAIN_PLATFORM": scope}), patch.object(
                train, "run_ios"
            ) as ios, patch.object(train, "run_android") as android, self.assertRaises(SystemExit):
                train.main(["--platform", "ios"])
            ios.assert_not_called()
            android.assert_not_called()

    def test_cycle_selects_only_ios_and_honors_rollback(self):
        with patch.dict(os.environ, {"TRAIN_MODE": "ios-cycle", "TRAIN_PIN_ANDROID": "skip"}), patch.object(
            train, "run_ios", return_value="ios=hold"
        ) as ios, patch.object(train, "run_android") as android:
            self.assertEqual(train.main(["--dry-run"]), 0)
            self.assertFalse(ios.call_args.kwargs["scoped_daily"])
            with patch.dict(os.environ, {"IOS_SUBMIT_IMMEDIATELY": "false"}):
                self.assertEqual(train.main([]), 0)
        ios.assert_called_once()
        android.assert_not_called()

    def test_watch_scope_uses_only_the_selected_runner_without_a_candidate_pin(self):
        with patch.dict(os.environ, {"TRAIN_PLATFORM": "android", "TRAIN_ADVANCE_ROLLOUTS": "true"}), patch.object(
            train, "run_ios"
        ) as ios, patch.object(train, "run_android", return_value="android=advance") as android:
            self.assertEqual(train.main(["--platform", "both", "--date", "2026-10-06"]), 0)
        ios.assert_not_called()
        android.assert_called_once_with(dry_run=False, release_date="2026-10-06", advance_only=True, scoped_daily=False)


class CaptureHealthWiringTests(unittest.TestCase):
    """Verify store health decisions on exposure-expanding hops."""

    def test_real_ios_gate_waits_at_six_hours_and_warns_at_twelve_when_key_is_missing(self):
        phased = {"attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        _RELEASE_HEALTH_GREEN.stop()
        self.addCleanup(_RELEASE_HEALTH_GREEN.start)
        rows = [{"build_version": "1", "total_installs": 100, "crashed_installs": 0}]
        with patch.dict(os.environ, {"CRASHLYTICS_BQ_PROJECT": "test"}, clear=True), patch.object(
            train.release_health, "_query_crashlytics", return_value=rows
        ), patch.object(train, "ios_phased_release", return_value=phased), redirect_stdout(io.StringIO()) as output:
            for hour in (6, 11):
                action, _ = train.ios_phased_release_action("live", now=datetime(2026, 1, 1, hour, tzinfo=timezone.utc))
                self.assertEqual(action, "hold")
            self.assertNotIn("CAPTURE HEALTH UNREADABLE", output.getvalue())
            action, _ = train.ios_phased_release_action("live", now=datetime(2026, 1, 1, 12, tzinfo=timezone.utc))
            self.assertEqual(action, "complete")
            self.assertIn("CAPTURE HEALTH UNREADABLE", output.getvalue())

    def test_the_ios_jump_queries_unified_health_once_for_the_exact_build(self):
        phased = {"attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        verdict = train.release_health.HealthVerdict("ios", "1360", "hop", "hold", "Crashlytics unavailable", ())
        with patch.object(train, "ios_phased_release", return_value=phased), patch.object(
            train, "ios_version_build_number", return_value="1360"
        ) as lookup, patch.object(train, "evaluate_rollout_health", return_value=verdict) as evaluate:
            action, reason = train.ios_phased_release_action(
                "live-id", now=datetime(2026, 1, 1, 13, tzinfo=timezone.utc)
            )
        self.assertEqual(action, "hold")
        self.assertIn("Crashlytics unavailable", reason)
        lookup.assert_called_once_with("live-id")
        evaluate.assert_called_once_with("ios", build="1360", stage="hop")

    def test_the_store_build_lookup_reads_the_version_build_relationship(self):
        _STORE_BUILD_LOOKUP.stop()
        self.addCleanup(_STORE_BUILD_LOOKUP.start)
        response = io.BytesIO(json.dumps({"data": {"type": "builds", "id": "b", "attributes": {"version": "1417"}}}).encode())
        response.status = 200
        with patch.object(train, "_asc_rest_token", return_value="jwt"), patch.object(
            train.urllib.request, "urlopen", return_value=response
        ) as urlopen:
            self.assertEqual(train.ios_version_build_number("v-1"), "1417")
        self.assertTrue(urlopen.call_args.args[0].full_url.endswith("/v1/appStoreVersions/v-1/build"))
        with patch.object(train, "_asc_rest_token", side_effect=train.TrainError("no key")), redirect_stdout(io.StringIO()):
            self.assertIsNone(train.ios_version_build_number("v-1"))
        for body in ({"data": {"type": "builds", "id": "b"}}, {"data": {"attributes": "x"}}, {"data": None}, ["x"]):
            response = io.BytesIO(json.dumps(body).encode())
            with patch.object(train, "_asc_rest_token", return_value="jwt"), patch.object(
                train.urllib.request, "urlopen", return_value=response
            ), redirect_stdout(io.StringIO()):
                self.assertIsNone(train.ios_version_build_number("v-1"), body)

    def test_an_android_hop_holds_in_place_on_release_health_hold(self):
        client = Mock()
        staged = {"name": STALE_RECEIPT_NAME, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.10}
        tracks = {
            "internal": {"track": "internal", "releases": []},
            "alpha": {"track": "alpha", "releases": []},
            "production": {"track": "production", "releases": [staged]},
        }
        hold_verdict = train.release_health.HealthVerdict("android", "1340", "hop", "hold", "Play Vitals HTTP 503", ())
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", False), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "evaluate_rollout_health", return_value=hold_verdict) as check:
            summary = train.run_android(dry_run=False, release_date="2026-10-06")
        self.assertEqual(summary, "android=staged 1.0.554 1340 @10% held on release health (Play Vitals HTTP 503)")
        check.assert_called_once_with("android", build="1340", stage="hop")
        client.edits().tracks().update.assert_not_called()
        client.edits().commit.assert_not_called()

    def test_only_unreadable_capture_can_expire_on_an_android_hop(self):
        health = train.release_health
        capture = health.CheckResult("capture_health", "hold", "unreadable", {"unreadable": True})
        thin = health.judge_play_vitals({}, {}, "1340", stage="hop")
        for checks, held in [((capture,), False), ((thin,), True), ((thin, capture), True)]:
            verdict = health.HealthVerdict("android", "1340", "hop", "hold", "waiting", checks)
            with self.subTest(checks=checks):
                self.assertTrue(train.hop_held(verdict, train.ANDROID_THIN_LIMIT_HOURS - 1))
                self.assertEqual(train.hop_held(verdict, train.ANDROID_THIN_LIMIT_HOURS), held)
                self.assertEqual(train.hop_held(verdict, 72), held)

    @patch.object(promote, "submission_hold", _SUBMISSION_HOLD)
    @patch.dict(os.environ, {"ANDROID_SUBMIT_ALLOWED_BUILD": ""})
    def test_an_android_rollout_auto_halts_on_confirmed_health_breach_even_inside_window(self):
        # Runs with the real submission check and no allowed build: a halt never needs one.
        client = Mock()
        fresh_name = f"1.0.554 (gate {datetime.now(timezone.utc):%Y-%m-%d-%H%M})"
        staged = {"name": fresh_name, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.01}
        tracks = {
            "internal": {"track": "internal", "releases": []},
            "alpha": {"track": "alpha", "releases": []},
            "production": {"track": "production", "releases": [staged]},
        }
        halt_verdict = train.release_health.HealthVerdict(
            "android", "1340", "hop", "halt", "Play Vitals crash 14.71% > 2.50%", ()
        )
        with patch.object(promote, "CHANGES_NOT_SENT_FOR_REVIEW", False), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(train, "evaluate_rollout_health", return_value=halt_verdict):
            with self.assertRaisesRegex(train.TrainError, "AUTO_HALTED"):
                train.run_android(dry_run=False, release_date="2026-10-06")
        written = client.edits().tracks().update.call_args.kwargs["body"]["releases"][0]
        self.assertEqual(written["status"], "halted")
        self.assertEqual(written["userFraction"], 0.01)

    def test_ios_phased_rollout_auto_pauses_on_confirmed_health_breach_even_inside_window(self):
        phased = {"attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        halt_verdict = train.release_health.HealthVerdict("ios", "1360", "hop", "halt", "crash rate 3x baseline", ())
        with patch.object(train, "ios_phased_release", return_value=phased), patch.object(
            train, "ios_version_build_number", return_value="1360"
        ), patch.object(train, "evaluate_rollout_health", return_value=halt_verdict):
            action, reason = train.ios_phased_release_action(
                "live-id", now=datetime(2026, 1, 1, 2, tzinfo=timezone.utc)
            )
        self.assertEqual(action, "pause")
        self.assertIn("AUTO-PAUSE", reason)

    def test_ios_phased_rollout_holds_on_unavailable_metrics_at_six_hours(self):
        phased = {"attributes": {"phasedReleaseState": "ACTIVE", "startDate": "2026-01-01T00:00:00Z"}}
        hold_verdict = train.release_health.HealthVerdict("ios", "1360", "hop", "hold", "Crashlytics HTTP 503", ())
        with patch.object(train, "ios_phased_release", return_value=phased), patch.object(
            train, "ios_version_build_number", return_value="1360"
        ), patch.object(train, "evaluate_rollout_health", return_value=hold_verdict):
            before, _ = train.ios_phased_release_action("live-id", now=datetime(2026, 1, 1, 5, 59, tzinfo=timezone.utc))
            action, reason = train.ios_phased_release_action("live-id", now=datetime(2026, 1, 1, 6, tzinfo=timezone.utc))
        self.assertEqual(before, "hold")
        self.assertEqual(action, "hold")
        self.assertIn("Crashlytics HTTP 503", reason)

    def test_promote_ios_beta_assigns_newest_build_and_is_idempotent(self):
        def fake_asc(method, path):
            self.assertEqual(method, "GET")
            path = urlsplit(path).path
            if path == VERSIONS_PATH:
                return [version("live-604", "1.0.604", "READY_FOR_SALE")]
            if path == "/v1/preReleaseVersions":
                return [
                    {"attributes": {"platform": "IOS", "version": "1.0.605"}},
                    {"attributes": {"platform": "IOS", "version": "1.0.604"}},
                ]
            return [{"id": "build-1695", "attributes": {"version": "1695", "processingState": "VALID", "expired": False}}]

        asc = Mock(side_effect=lambda *args: (200, {"data": fake_asc(*args)}))
        rest_calls = []

        def fake_rest(method, path, body=None):
            rest_calls.append((method, path, body))
            if method == "GET" and path.startswith("/v1/betaGroups?"):
                return 200, {"data": [{"id": "grp-discord", "attributes": {"name": "Everyone", "isInternalGroup": False}}]}
            if method == "GET" and path.startswith("/v1/betaGroups/grp-discord/builds?"):
                return 200, {"data": []}
            if method == "POST" and path == "/v1/betaBuildLocalizations":
                return 201, {"data": {"id": "loc-1"}}
            if method == "POST" and path == "/v1/betaGroups/grp-discord/relationships/builds":
                return 204, {}
            if method == "POST" and path == "/v1/betaAppReviewSubmissions":
                return 409, {"errors": [{"detail": "already submitted"}]}
            raise AssertionError(f"unexpected REST call {method} {path}")

        with patch.dict(os.environ, CREDENTIALS), patch.object(train, "ios_review_sampling_builds", return_value=[]), patch.object(
            train, "ios_phased_release", return_value=None
        ), patch.object(
            train, "ios_beta_readback", side_effect=[(False, False, "not assigned", None), (True, False, "awaiting review", None)]
        ):
            result = train.promote_ios_beta(dry_run=False, asc=asc, rest_call=fake_rest)
        successful_rest_calls = rest_calls.copy()
        rest_calls.clear()
        with patch.dict(os.environ, CREDENTIALS), patch.object(
            train, "ios_beta_readback", return_value=(False, False, "not assigned", None)
        ), patch.object(train, "ios_review_sampling_builds", return_value=[]), patch.object(
            train, "ios_phased_release", return_value=None
        ), patch.object(train, "_sync_canary_builds", return_value=False):
            held = train.promote_ios_beta(dry_run=False, asc=asc, rest_call=fake_rest)
        self.assertIn("unverified PostHog sampling", held)
        self.assertTrue(all(method == "GET" for method, _, _ in rest_calls))
        self.assertIn("ios-beta=promoted 1.0.605 (1695) -> Everyone", result)
        self.assertIn("already in/past Beta App Review", result)
        self.assertTrue(any(p == "/v1/betaGroups/grp-discord/relationships/builds" for _, p, _ in successful_rest_calls))

        # Second run sees the build already assigned -> retries Beta App Review (409 OK), does not re-add to group
        def fake_rest_already(method, path, body=None):
            if method == "GET" and path.startswith("/v1/betaGroups?"):
                return 200, {"data": [{"id": "grp-discord", "attributes": {"name": "Everyone", "isInternalGroup": False}}]}
            if method == "GET" and path.startswith("/v1/betaGroups/grp-discord/builds?"):
                return 200, {"data": []}
            if method == "POST" and path == "/v1/betaAppReviewSubmissions":
                return 409, {"errors": [{"detail": "already submitted"}]}
            raise AssertionError(f"should not re-add when already assigned: {method} {path}")

        with patch.dict(os.environ, CREDENTIALS), patch.object(train, "ios_review_sampling_builds", return_value=[]), patch.object(
            train, "ios_phased_release", return_value=None
        ), patch.object(
            train, "ios_beta_readback", return_value=(True, False, "awaiting review", None)
        ):
            result2 = train.promote_ios_beta(dry_run=False, asc=asc, rest_call=fake_rest_already)
        self.assertEqual(result2, "ios-beta=already-assigned 1.0.605 (1695) -> Everyone")

    def test_another_build_in_beta_review_is_a_wait_not_a_failure(self):
        def fake_asc(method, path):
            self.assertEqual(method, "GET")
            path = urlsplit(path).path
            if path == VERSIONS_PATH:
                return [version("live-604", "1.0.604", "READY_FOR_SALE")]
            if path == "/v1/preReleaseVersions":
                return [{"attributes": {"platform": "IOS", "version": "1.0.606"}}]
            return [{"id": "build-1703", "attributes": {"version": "1703", "processingState": "VALID", "expired": False}}]

        busy = {"errors": [{"status": "422", "code": "ENTITY_UNPROCESSABLE.ANOTHER_BUILD_IN_REVIEW",
                            "title": "Another build is in review."}]}
        calls = []

        def fake_rest(method, path, body=None):
            calls.append((method, path))
            if method == "GET" and path.startswith("/v1/betaGroups?"):
                return 200, {"data": [{"id": "grp-discord", "attributes": {"name": "Everyone", "isInternalGroup": False}}]}
            if method == "GET" and path.startswith("/v1/betaGroups/grp-discord/builds?"):
                return 200, {"data": []}
            if method == "POST" and path == "/v1/betaBuildLocalizations":
                return 409, {}
            if method == "POST" and path == "/v1/betaGroups/grp-discord/relationships/builds":
                return 204, {}
            if method == "GET" and path == "/v1/builds/build-1703/buildBetaDetail":
                return 200, {"data": {"attributes": {"externalBuildState": "READY_FOR_BETA_SUBMISSION"}}}
            if method == "POST" and path == "/v1/betaAppReviewSubmissions":
                return 422, busy
            raise AssertionError(f"unexpected REST call {method} {path}")

        for already in (False, True):
            with self.subTest(already=already), patch.dict(os.environ, CREDENTIALS), patch.object(
                train, "ios_review_sampling_builds", return_value=[]
            ), patch.object(train, "ios_phased_release", return_value=None), patch.object(
                train, "ios_beta_readback", return_value=(already, False, "awaiting review", None)
            ), patch.object(train, "_sync_canary_builds", return_value=True):
                result = train.promote_ios_beta(dry_run=False, asc=Mock(side_effect=lambda *args: (200, {"data": fake_asc(*args)})), rest_call=fake_rest)
            self.assertTrue(result.startswith("ios-beta=waiting-review 1.0.606 (1703) -> Everyone"), result)
            self.assertIn(("POST", "/v1/betaAppReviewSubmissions"), calls)
            calls.clear()

        # Any other 422 is still a failure, on both paths.
        busy["errors"][0]["code"] = "ENTITY_UNPROCESSABLE"
        for already in (False, True):
            with self.subTest(other_422_already=already), patch.dict(os.environ, CREDENTIALS), patch.object(
                train, "ios_review_sampling_builds", return_value=[]
            ), patch.object(train, "ios_phased_release", return_value=None), patch.object(
                train, "ios_beta_readback", return_value=(already, False, "x", None)
            ), patch.object(train, "_sync_canary_builds", return_value=True):
                with self.assertRaisesRegex(train.TrainError, "HTTP 422"):
                    train.promote_ios_beta(dry_run=False, asc=Mock(side_effect=lambda *args: (200, {"data": fake_asc(*args)})), rest_call=fake_rest)

    def test_submission_422_for_an_already_installable_build_is_success(self):
        def fake_asc(method, path):
            self.assertEqual(method, "GET")
            path = urlsplit(path).path
            if path == VERSIONS_PATH:
                return [version("live-605", "1.0.605", "READY_FOR_SALE")]
            if path == "/v1/preReleaseVersions":
                return [{"attributes": {"platform": "IOS", "version": "1.0.606"}}]
            return [{"id": "build-1710", "attributes": {"version": "1710", "processingState": "VALID", "expired": False}}]

        state = {"value": "IN_BETA_TESTING"}

        def fake_rest(method, path, body=None):
            if method == "GET" and path.startswith("/v1/betaGroups?"):
                return 200, {"data": [{"id": "grp-discord", "attributes": {"name": "Everyone", "isInternalGroup": False}}]}
            if method == "GET" and path.startswith("/v1/betaGroups/grp-discord/builds?"):
                return 200, {"data": []}
            if method == "GET" and path == "/v1/builds/build-1710/buildBetaDetail":
                return 200, {"data": {"attributes": {"externalBuildState": state["value"]}}}
            if method == "POST" and path == "/v1/betaBuildLocalizations":
                return 409, {}
            if method == "POST" and path == "/v1/betaGroups/grp-discord/relationships/builds":
                return 204, {}
            if method == "POST" and path == "/v1/betaAppReviewSubmissions":
                return 422, {"errors": [{"status": "422", "code": "ENTITY_UNPROCESSABLE.INVALID_QC_STATE"}]}
            raise AssertionError(f"unexpected REST call {method} {path}")

        def run(already):
            with patch.dict(os.environ, CREDENTIALS), patch.object(train, "ios_review_sampling_builds", return_value=[]), patch.object(
                train, "ios_phased_release", return_value=None
            ), patch.object(train, "ios_beta_readback", return_value=(already, False, "awaiting review", None)), patch.object(
                train, "_sync_canary_builds", return_value=True
            ):
                return train.promote_ios_beta(dry_run=False, asc=Mock(side_effect=lambda *args: (200, {"data": fake_asc(*args)})), rest_call=fake_rest)

        for settled in ("WAITING_FOR_BETA_REVIEW", "IN_BETA_REVIEW", "BETA_APPROVED", "READY_FOR_BETA_TESTING", "IN_BETA_TESTING"):
            with self.subTest(settled=settled):
                state["value"] = settled
                self.assertEqual(run(False), "ios-beta=promoted 1.0.606 (1710) -> Everyone (already in/past Beta App Review)")
                self.assertEqual(run(True), "ios-beta=already-assigned 1.0.606 (1710) -> Everyone")
        # A 422 for a build that is not in a settled beta state still fails.
        state["value"] = "READY_FOR_BETA_SUBMISSION"
        for already in (False, True):
            with self.subTest(unsettled_already=already), self.assertRaisesRegex(train.TrainError, "HTTP 422"):
                run(already)

    def test_promote_ios_beta_skips_live_build_and_prunes_canary_list(self):
        def fake_asc(method, path):
            self.assertEqual(method, "GET")
            path = urlsplit(path).path
            if path == VERSIONS_PATH:
                return [version("live-605", "1.0.605", "READY_FOR_SALE")]
            if path == "/v1/preReleaseVersions":
                return [{"attributes": {"platform": "IOS", "version": "1.0.605"}}]
            return []

        with patch.dict(os.environ, CREDENTIALS), patch.object(
            train, "ios_phased_release", return_value=None
        ), patch.object(train, "ios_review_sampling_builds", return_value=[]), patch.object(
            train, "ios_external_beta_group", return_value="grp-discord"
        ), patch.object(train, "ios_beta_group_sampling_builds", return_value=[]), patch.object(
            train, "_sync_canary_builds", return_value=True
        ) as sync:
            result = train.promote_ios_beta(dry_run=False, asc=Mock(side_effect=lambda *args: (200, {"data": fake_asc(*args)})))
        self.assertIn("ios-beta=nothing", result)
        sync.assert_called_once_with([], platform="ios", dry_run=False)

    def test_promoting_newer_beta_never_samples_beta_group_builds_at_100_percent(self):
        def fake_asc(method, path):
            self.assertEqual(method, "GET")
            path = urlsplit(path).path
            if path == VERSIONS_PATH:
                return [version("live-604", "1.0.604", "READY_FOR_SALE")]
            if path == "/v1/preReleaseVersions":
                return [{"attributes": {"platform": "IOS", "version": "1.0.605"}}]
            return [{"id": "build-1695", "attributes": {"version": "1695", "processingState": "VALID", "expired": False}}]

        group_builds = {"data": [
            {"id": "b-1690", "attributes": {"version": "1690", "processingState": "VALID", "expired": False}},
            {"id": "b-1600", "attributes": {"version": "1600", "processingState": "VALID", "expired": True}},
        ]}

        def fake_rest(method, path, body=None):
            if method == "GET" and path.startswith("/v1/betaGroups?"):
                return 200, {"data": [{"id": "grp-discord", "attributes": {"name": "Everyone", "isInternalGroup": False}}]}
            if method == "GET" and path.startswith("/v1/betaGroups/grp-discord/builds?"):
                return 200, group_builds
            raise AssertionError(f"unexpected REST call {method} {path}")

        with patch.dict(os.environ, CREDENTIALS), patch.object(train, "ios_review_sampling_builds", return_value=["1680"]), patch.object(
            train, "ios_phased_release", return_value=None
        ), patch.object(train, "ios_beta_readback", return_value=(False, False, "not assigned", None)), patch.object(
            train, "_sync_canary_builds", return_value=True
        ) as sync:
            result = train.promote_ios_beta(dry_run=True, asc=Mock(side_effect=lambda *args: (200, {"data": fake_asc(*args)})), rest_call=fake_rest)
        self.assertIn("ios-beta=dry-run:promote 1.0.605 (1695)", result)
        # Installable beta group build 1690 stays at 2% (SCA-3665).
        sync.assert_called_once_with(["1680", "1695"], platform="ios", dry_run=True)
        self.assertEqual(train.ios_beta_group_sampling_builds(fake_rest, "grp-discord"), ["1690"])

        # A paginated listing (expired builds stay in the group) is followed.
        page2 = {"data": [{"id": "b-1692", "attributes": {"version": "1692", "processingState": "VALID", "expired": False}}]}
        pages = {"/v1/betaGroups/grp-discord/builds?": group_builds, "https://api.appstoreconnect.apple.com/v1/next": page2}
        group_builds["links"] = {"next": "https://api.appstoreconnect.apple.com/v1/next"}

        def paged_rest(method, path, body=None):
            if path.startswith("/v1/betaGroups?"):
                return fake_rest(method, path, body)
            for prefix, payload in pages.items():
                if path.startswith(prefix):
                    return 200, payload
            raise AssertionError(f"unexpected REST call {method} {path}")

        self.assertEqual(train.ios_beta_group_sampling_builds(paged_rest, "grp-discord"), ["1690", "1692"])

        # An endless listing (beyond the page cap) fails closed.
        page2["links"] = {"next": "https://api.appstoreconnect.apple.com/v1/next"}
        with self.assertRaisesRegex(train.TrainError, "exceeds"):
            train.ios_beta_group_sampling_builds(paged_rest, "grp-discord")

    def test_held_changes_auto_halt_is_reported_as_queued_and_missing_notes_do_not_block_it(self):
        client = Mock()
        staged_name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
        staged = {"name": staged_name, "versionCodes": ["1698"], "status": "inProgress", "userFraction": 0.05}
        tracks = {
            "internal": {"track": "internal", "releases": []},
            "alpha": {"track": "alpha", "releases": []},
            "production": {
                "track": "production",
                "releases": [{"name": "1.0.603", "versionCodes": ["1682"], "status": "completed"}, staged],
            },
        }
        halt_verdict = train.release_health.HealthVerdict(
            "android", "1698", "hop", "halt", "Play Vitals crash 14.71% > 2.50%", ()
        )
        with patch.dict(train.os.environ, {"TRAIN_ANDROID_AUTO_SUBMIT": "false"}), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(
            promote, "play_release_lifecycle", return_value=train.PLAY_PUBLISHED
        ), patch.object(train, "evaluate_rollout_health", return_value=halt_verdict), patch.object(
            train, "_staged_release_notes", return_value=None
        ), patch.object(
            train, "ensure_release_notes", side_effect=train.TrainError("no changelog for 1.0.604")
        ), patch.object(promote, "submit_android", return_value=True) as submit:
            with self.assertRaisesRegex(train.TrainError, "AUTO_HALT_QUEUED.*Send for review"):
                train.run_android(dry_run=False, release_date="2026-12-05", advance_only=True)
        self.assertEqual(submit.call_args.kwargs["status"], "halted")
        self.assertEqual(submit.call_args.args[4], "Bug fixes and improvements.")

    def test_android_rollout_at_one_percent_auto_halts_on_health_breach(self):
        client = Mock()
        staged_name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
        staged = {"name": staged_name, "versionCodes": ["1698"], "status": "inProgress", "userFraction": 0.01}
        tracks = {
            "internal": {"track": "internal", "releases": []},
            "alpha": {"track": "alpha", "releases": []},
            "production": {
                "track": "production",
                "releases": [
                    {"name": "1.0.603", "versionCodes": ["1682"], "status": "completed"},
                    staged,
                ],
            },
        }
        halt_verdict = train.release_health.HealthVerdict(
            "android", "1698", "hop", "halt", "Play Vitals crash 14.71% > 2.50%", ()
        )
        with patch.dict(train.os.environ, {"TRAIN_ANDROID_AUTO_SUBMIT": "true"}), patch.object(
            promote, "play_edit", return_value=(client, "edit")
        ), patch.object(
            promote, "play_track", side_effect=lambda c, e, name: tracks[name]
        ), patch.object(
            promote, "play_release_lifecycle", return_value=train.PLAY_PUBLISHED
        ), patch.object(train, "evaluate_rollout_health", return_value=halt_verdict):
            with self.assertRaisesRegex(train.TrainError, "AUTO_HALTED"):
                train.run_android(dry_run=False, release_date="2026-12-05", advance_only=True)
        written = client.edits().tracks().update.call_args.kwargs["body"]["releases"][0]
        self.assertEqual(written["status"], "halted")
        self.assertEqual(written["versionCodes"], ["1698"])

    def test_parked_train_halts_for_real_under_both_play_review_modes(self):
        """Build 1927, 2026-12-24: the park sent the emergency halt held and Play refused it."""
        base = {"name": "1.0.618", "versionCodes": ["1877"], "status": "completed"}
        staged = {
            "name": "1.0.621 (daily rollout)", "versionCodes": ["1927"], "status": "inProgress", "userFraction": 0.10,
        }
        tracks = {
            "internal": {"track": "internal", "releases": []},
            "alpha": {"track": "alpha", "releases": []},
            "production": {"track": "production", "releases": [staged, base]},
        }
        verdict = train.release_health.HealthVerdict("android", "1927", "hop", "halt", "anr_installs=1/28", ())
        refusals = {
            False: "Changes are sent for review automatically. The query parameter changesNotSentForReview "
            "must not be set.",
            True: "Changes cannot be sent for review automatically. Please set the query parameter "
            "changesNotSentForReview to true.",
        }
        for play_requires_held, outcome, commits in ((False, "^AUTO_HALTED:", 1), (True, "^AUTO_HALT_QUEUED:", 2)):

            def commit(**kwargs):
                request = Mock()
                if kwargs.get("changesNotSentForReview", False) is not play_requires_held:
                    error = RuntimeError(refusals[play_requires_held])
                    error.resp = Mock(status=400)
                    request.execute.side_effect = error
                return request

            client = Mock()
            client.edits.return_value.commit.side_effect = commit
            with self.subTest(play_requires_held=play_requires_held), patch.dict(
                train.os.environ, {"TRAIN_ANDROID_AUTO_SUBMIT": "false"}
            ), patch.object(promote, "play_edit", return_value=(client, "edit")) as play_edit, patch.object(
                promote, "play_track", side_effect=lambda c, e, name: tracks[name]
            ), patch.object(train, "evaluate_rollout_health", return_value=verdict):
                with self.assertRaisesRegex(train.TrainError, outcome):
                    train.run_android(dry_run=False, release_date="2026-12-24", advance_only=True)
                play_edit.assert_called_once_with(release_lifecycle=True)
                self.assertEqual(client.edits().commit.call_count, commits)
                client.edits().tracks().update.assert_called_once()
                halted, retained = client.edits().tracks().update.call_args.kwargs["body"]["releases"]
                self.assertEqual((halted["status"], halted["versionCodes"]), ("halted", ["1927"]))
                self.assertEqual(halted["userFraction"], 0.10)
                self.assertEqual(retained, base)


class AscKeyNormalizationTest(unittest.TestCase):
    """The REST signer must read the integration key in every shape CI stores it in.

    Live 2026-10-15: on the Codemagic train both cryptography and `openssl dgst`
    rejected the key text the same machine's publishing CLI accepts, so the
    iOS REST surface (phased-release brake reads) failed closed.
    """

    @classmethod
    def setUpClass(cls):
        # Apple's .p8 is PKCS#8 ("BEGIN PRIVATE KEY") on P-256.
        cls.pem = subprocess.run(
            ["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256"],
            capture_output=True,
            check=True,
            text=True,
        ).stdout

    def _signs_with_openssl(self, pem: str) -> bool:
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as key_file:
            key_file.write(pem)
        try:
            result = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", key_file.name], input=b"payload", capture_output=True
            )
            return result.returncode == 0 and len(result.stdout) > 8
        finally:
            Path(key_file.name).unlink()

    def test_every_stored_shape_signs(self):
        import base64

        body = "".join(line for line in self.pem.splitlines() if "-----" not in line)
        shapes = {
            "as-is": self.pem,
            "escaped newlines": self.pem.replace("\n", "\\n"),
            "folded to spaces": self.pem.replace("\n", " "),
            "quoted": '"' + self.pem.replace("\n", "\\n") + '"',
            "bare base64 body": body,
            "base64 of the .p8 file": base64.b64encode(self.pem.encode()).decode(),
            "crlf": self.pem.replace("\n", "\r\n"),
        }
        self.assertTrue(self._signs_with_openssl(self.pem))
        for name, text in shapes.items():
            with self.subTest(shape=name):
                self.assertTrue(self._signs_with_openssl(train._normalize_pem(text)), name)

    def test_codemagic_key_references_resolve_to_a_signing_key(self):
        # Live 2026-10-15: the codemagic_v4 integration's variable was a 72-character
        # single-line reference, not key text.
        with tempfile.NamedTemporaryFile("w", suffix=".p8", delete=False) as key_file:
            key_file.write(self.pem)
        try:
            ref = "@file:" + key_file.name
            self.assertIn("ref=@file", train._pem_shape(ref))
            self.assertTrue(self._signs_with_openssl(train._normalize_pem(train._resolve_key_ref(ref))))
            with unittest.mock.patch.dict(train.os.environ, {"CM_ASC_KEY": ref}):
                resolved = train._resolve_key_ref("@env:CM_ASC_KEY")
            self.assertTrue(self._signs_with_openssl(train._normalize_pem(resolved)))
        finally:
            Path(key_file.name).unlink()
        self.assertEqual(train._resolve_key_ref(self.pem), self.pem)

    def test_signer_accepts_pem_and_codemagic_references(self):
        import base64

        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / "AuthKey.p8"
            key.write_text(self.pem)
            for name, raw in (("KEY_ID", self.pem), ("KEY_IDENTIFIER", f"@file:{key}"),
                              ("KEY_IDENTIFIER", "@env:CM_ASC_KEY")):
                with self.subTest(name=name, reference=raw.startswith("@")), patch.dict(train.os.environ, {
                    "APP_STORE_CONNECT_ISSUER_ID": "issuer",
                    f"APP_STORE_CONNECT_{name}": "kid",
                    "APP_STORE_CONNECT_PRIVATE_KEY": raw,
                    "CM_ASC_KEY": f"@file:{key}",
                }, clear=True):
                    header, claims, signature = map(
                        lambda part: base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)),
                        train._asc_rest_token().split("."),
                    )
                    self.assertEqual(json.loads(header), {"alg": "ES256", "kid": "kid", "typ": "JWT"})
                    self.assertEqual(json.loads(claims)["aud"], "appstoreconnect-v1")
                    self.assertEqual(len(signature), 64)

    def test_unreadable_key_reference_fails_closed(self):
        with self.assertRaises(train.TrainError):
            train._resolve_key_ref("@file:/nonexistent/AuthKey.p8")
        with unittest.mock.patch.dict(train.os.environ, {}, clear=False):
            with self.assertRaises(train.TrainError):
                train._resolve_key_ref("@env:OMI_DEFINITELY_UNSET_KEY")

    def test_garbage_fails_closed_without_echoing_the_key(self):
        with self.assertRaises(train.TrainError) as ctx:
            train._normalize_pem("not a key at all!")
        self.assertIn("len=", str(ctx.exception))
        self.assertNotIn("not a key", str(ctx.exception))

    def test_shape_never_contains_key_material(self):
        shape = train._pem_shape(self.pem)
        body = "".join(line for line in self.pem.splitlines() if "-----" not in line)
        self.assertNotIn(body[:16], shape)
        self.assertIn("armored=True", shape)



class AndroidAutomaticReviewTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.production = {
            "track": "production",
            "releases": [{"name": "1.0.552 (g:6a961580,n:-00)", "versionCodes": ["1246"], "status": "completed"}],
        }
        self.tracks = {
            "production": self.production,
            "internal": {"track": "internal", "releases": [{"name": "1.0.554", "versionCodes": ["1340"], "status": "completed"}]},
            "alpha": {"track": "alpha", "releases": []},
        }
        mocks = [
            patch.object(promote, "play_edit", return_value=(self.client, "edit")),
            patch.object(promote, "play_track", side_effect=lambda client, edit_id, track: self.tracks[track]),
            patch.object(train, "ensure_release_notes", return_value=Path("unused")),
            patch.object(promote, "require_notes", return_value="Faster sync"),
            patch.object(train.time, "sleep"),
            patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.554/1340"}),
        ]
        train.os.environ.pop("TRAIN_ANDROID_AUTO_SUBMIT")
        self.addCleanup(train.os.environ.__setitem__, "TRAIN_ANDROID_AUTO_SUBMIT", "false")
        for mock in mocks:
            mock.start()
            self.addCleanup(mock.stop)

    def run_train(self):
        return train.run_android(dry_run=False, release_date="2026-10-06")

    def staged(self, name):
        self.production["releases"].append({
            "name": name, "versionCodes": ["1340"], "status": "inProgress", "userFraction": 0.01,
        })

    def lifecycle(self, name, state, code=1340):
        self.client.applications().tracks().releases().list().execute.return_value = {
            "releases": [{
                "track": "production",
                "releaseName": name,
                "activeArtifacts": [{"versionCode": code}],
                "releaseLifecycleState": state,
            }],
        }

    def test_default_submits_a_pinned_build_with_guard_and_preserves_public_base(self):
        self.assertIn("automatic review commit accepted", self.run_train())
        self.client.edits().commit.assert_called_once_with(
            packageName=promote.PACKAGE_NAME, editId="edit", changesInReviewBehavior="ERROR_IF_IN_REVIEW",
        )
        releases = self.client.edits().tracks().update.call_args.kwargs["body"]["releases"]
        self.assertTrue(releases[0]["name"].endswith(train.ANDROID_AUTO_REVIEW))
        self.assertEqual(releases[0]["userFraction"], 0.10)
        self.assertEqual(releases[1], self.production["releases"][0])

    def test_self_gated_admission_without_pin_submits_when_health_passes_and_blocks_on_breach(self):
        del train.os.environ["TRAIN_PIN_ANDROID"]
        halt_verdict = train.release_health.HealthVerdict(
            "android", "1340", "admit", "halt", "Play Vitals crash breach", ()
        )
        with patch.object(train, "evaluate_rollout_health", return_value=halt_verdict):
            self.assertIn("android=blocked-health 1.0.554 (1340)", self.run_train())
        self.client.edits().tracks().update.assert_not_called()
        # With green health (default fixture), self-gated admission proceeds without an external pin
        self.assertIn("automatic review commit accepted", self.run_train())

    def test_existing_human_staged_release_keeps_its_cap(self):
        self.staged("1340 (1.0.554)")
        self.assertIn("operator-owned rollout", self.run_train())
        self.client.edits().tracks().update.assert_not_called()

    def test_halted_rollout_with_a_draft_stays_parked(self):
        self.staged(STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT)
        self.production["releases"][-1]["status"] = "halted"
        self.assertIn("staged-halted", self.run_train())
        self.production["releases"].append({"name": "1.0.555", "versionCodes": ["1350"], "status": "draft"})
        with patch.object(train, "_sync_canary_builds", return_value=True) as sync:
            self.assertIn("multiple staged or draft", self.run_train())
        sync.assert_called_once_with(["1340"], platform="android", dry_run=False, preserve_existing=True)
        self.client.edits().tracks().update.assert_not_called()

    def test_foreign_draft_stays_parked(self):
        self.production["releases"].append({"name": "1.0.555", "versionCodes": ["1350"], "status": "draft"})
        self.assertIn("another production draft exists", self.run_train())
        self.client.edits().tracks().update.assert_not_called()

    def test_in_review_and_wrong_code_are_never_advanced(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
        self.staged(name)
        self.lifecycle(name, "RELEASE_LIFECYCLE_STATE_IN_REVIEW")
        self.assertIn("IN_REVIEW", self.run_train())
        self.lifecycle(name, train.PLAY_PUBLISHED, 999)
        self.assertIn("unverified review state", self.run_train())
        self.client.edits().tracks().update.assert_not_called()

    def test_lifecycle_outage_alerts_and_blocks_advancement_and_observation(self):
        for action in ("proceed", "hold"):
            for marker in (train.ANDROID_AUTO_ROLLOUT, train.ANDROID_AUTO_REVIEW):
                with self.subTest(action=action, marker=marker):
                    self.production["releases"] = self.production["releases"][:1]
                    self.staged(STALE_RECEIPT_NAME + marker)
                    self.production["releases"][-1]["userFraction"] = 0.10
                    self.client.applications().tracks().releases().list().execute.side_effect = RuntimeError("403")
                    verdict = train.release_health.HealthVerdict("android", "1340", "hop", action, "test", ())
                    with (
                        patch.object(train, "evaluate_rollout_health", return_value=verdict) as gate,
                        redirect_stdout(io.StringIO()) as output,
                        self.assertRaisesRegex(train.TrainError, "lifecycle lookup failed"),
                    ):
                        self.run_train()
                    gate.assert_called_once_with("android", build="1340", stage="hop")
                    self.assertIn("::error::Android 1340 Play release lifecycle lookup failed", output.getvalue())
                    self.client.edits().tracks().update.assert_not_called()
                    self.client.edits().commit.assert_not_called()
                    self.client.edits().delete.assert_called()

    def test_lifecycle_outage_allows_only_a_guarded_halt_at_current_fraction(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
        self.staged(name)
        self.production["releases"][-1]["userFraction"] = 0.10
        self.client.applications().tracks().releases().list().execute.side_effect = RuntimeError("403")
        verdict = train.release_health.HealthVerdict("android", "1340", "hop", "halt", "native fatal", ())
        with patch.object(train, "evaluate_rollout_health", return_value=verdict), redirect_stdout(io.StringIO()) as out:
            self.assertIn("dry-run:auto-halt", train.run_android(dry_run=True, release_date="2026-10-06"))
            self.client.edits().tracks().update.assert_not_called()
            self.client.edits().commit.assert_not_called()
            with self.assertRaisesRegex(train.TrainError, "AUTO_HALTED"):
                self.run_train()
        self.assertIn("::error::Android 1340 Play release lifecycle lookup failed", out.getvalue())
        update = self.client.edits().tracks().update
        update.assert_called_once()
        halted, retained = update.call_args.kwargs["body"]["releases"]
        self.assertEqual(retained, self.production["releases"][0])
        self.assertEqual(halted["name"], name)
        self.assertEqual(halted["versionCodes"], ["1340"])
        self.assertEqual((halted["status"], halted["userFraction"]), ("halted", 0.10))
        self.client.edits().commit.assert_called_once_with(
            packageName=promote.PACKAGE_NAME, editId="edit", changesInReviewBehavior="ERROR_IF_IN_REVIEW",
        )

    def test_confirmed_review_stays_parked_even_on_unhealthy_telemetry(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_REVIEW
        self.staged(name)
        self.lifecycle(name, "RELEASE_LIFECYCLE_STATE_IN_REVIEW")
        verdict = train.release_health.HealthVerdict("android", "1340", "admit", "halt", "native fatal", ())
        with patch.object(train, "evaluate_rollout_health", return_value=verdict):
            self.assertIn("IN_REVIEW", self.run_train())
        self.client.edits().tracks().update.assert_not_called()
        self.client.edits().commit.assert_not_called()

    CANDIDATE = train.PlayCandidate("internal", "1.0.622", "1950")

    @staticmethod
    def _seen(version, moment):
        return f"{version} (g:{int(moment.timestamp()):08x},n:-00)" + train.ANDROID_AUTO_ROLLOUT

    def _wait_at(self, now, *releases, installs=(), **env):
        with patch.object(train, "datetime", wraps=datetime) as clock, patch.dict(train.os.environ, env), patch.object(
            train, "_android_installs", return_value=(dict(installs), 1000)
        ):
            clock.now.return_value = now
            return train.android_weekly_hold({"track": "production", "releases": list(releases)}, self.CANDIDATE)

    def test_a_second_wide_release_waits_seven_days_from_the_first_step(self):
        began = datetime(2026, 12, 1, 20, 41, tzinfo=timezone.utc)
        self.production["releases"][0]["name"] = self._seen("1.0.552", began)
        with patch.object(train, "datetime", wraps=datetime) as clock:
            clock.now.return_value = began + timedelta(days=7, seconds=-1)
            held = self.run_train()
            self.client.edits().tracks().update.assert_not_called()
            self.client.edits().delete.assert_called_once_with(packageName=promote.PACKAGE_NAME, editId="edit")
            clock.now.return_value = began + timedelta(days=7)
            self.assertIn("automatic review commit accepted", self.run_train())
        self.assertEqual(
            held,
            "android=hold (1.0.554 (1340): weekly limit: 1.0.552 (1246) passed a 5% share 2026-12-01 20:41Z; "
            "the next version may start 2026-12-08 20:41Z)",
        )

    def test_halted_1927_does_not_hold_1_0_622_and_the_week_runs_from_1877(self):
        track = (
            {"name": "1.0.618 (g:6b286d00,n:-) (daily rollout)", "versionCodes": ["1877"], "status": "completed"},
            {"name": "1.0.621 (g:6b2c31dc,n:-) (daily rollout)", "versionCodes": ["1927"], "status": "halted",
             "userFraction": 0.10},
        )
        reached = {1877: 159, 1901: 10, 1927: 7}  # Firebase, 2026-12-25, per 1000 phones
        opens = datetime(2026, 12, 27, 20, 35, tzinfo=timezone.utc)
        self.assertEqual(
            self._wait_at(opens - timedelta(seconds=1), *track, installs=reached),
            "weekly limit: 1.0.618 (1877) passed a 5% share 2026-12-20 20:35Z; the next version may start 2026-12-27 20:35Z",
        )
        self.assertIsNone(self._wait_at(opens, *track, installs=reached))

    def test_what_counts_as_reaching_more_than_five_percent(self):
        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        base = {"name": self._seen("1.0.600", now - timedelta(days=30)), "versionCodes": ["1500"], "status": "completed"}

        def release(status, share=None, name="1.0.610 (g:6b0f0000,n:-)"):
            return {"name": name, "versionCodes": ["1600"], "status": status, **({"userFraction": share} if share else {})}

        for label, latest, installs, counts in (
            ("share of exactly 5%", release("inProgress", 0.05), {}, False),
            ("share just above 5%", release("inProgress", 0.051), {}, True),
            ("halted at 10%, exactly 5% of phones", release("halted", 0.10), {1600: 50}, False),
            ("halted at 10%, more than 5% of phones", release("halted", 0.10), {1600: 51}, True),
            ("100% by hand", release("completed"), {}, True),
            ("draft", release("draft"), {}, False),
        ):
            with self.subTest(label):
                hold = self._wait_at(now, base, latest, installs=installs)
                (self.assertIn if counts else self.assertNotIn)("unknown when 1.0.610 (1600) passed a 5% share", str(hold))
                self.assertEqual(hold is not None, counts)
        # A replaced release leaves the track. Its phones still count.
        self.assertIn("unknown when 1600 passed a 5% share", self._wait_at(now, base, installs={1600: 51}))
        self.assertIsNone(self._wait_at(now, base, installs={1600: 50}))
        self.assertIsNone(self._wait_at(now))

    def test_a_commit_time_never_counts_as_the_start(self):
        committed = datetime(2027, 1, 4, 9, tzinfo=timezone.utc)
        stamp = f"{int(committed.timestamp()):08x}"
        now = committed + timedelta(days=8)
        for name in (f"1.0.622 (g:{stamp},n:-)", f"1.0.622 (g:{stamp},n:{stamp})" + train.ANDROID_AUTO_REVIEW,
                     "1.0.622 (gate 2027-01-04-0900)", "1.0.622"):
            sent = {"name": name, "versionCodes": ["1940"], "status": "completed"}
            with self.subTest(name=name):
                self.assertIn(
                    "unknown when 1.0.622 (1940) passed a 5% share; record it in ANDROID_RELEASE_STARTED "
                    "as 1.0.622/1940@YYYY-MM-DDTHH:MMZ", self._wait_at(now, sent),
                )
        # Held on Jan 4, live on Jan 8: the next version waits until Jan 15.
        sent["name"] = f"1.0.622 (g:{stamp},n:-)"
        live = {"ANDROID_RELEASE_STARTED": "1.0.622/1940@2027-01-08T10:00Z"}
        self.assertIn("may start 2027-01-15 10:00Z", self._wait_at(datetime(2027, 1, 15, 9, 59, tzinfo=timezone.utc), sent, **live))
        self.assertIsNone(self._wait_at(datetime(2027, 1, 15, 10, tzinfo=timezone.utc), sent, **live))
        for value, problem in (
            ("1.0.622/1940@2027-01-04T08:59Z", "in the future or before the release was committed"),
            ("1.0.622/1940@2027-02-01T10:00Z", "in the future or before the release was committed"),
            ("1.0.622/1941@2027-01-05T10:00Z", "another release"), ("1.0.623/1940@2027-01-05T10:00Z", "another release"),
            ("1.0.622/1940@2027-01-05", "is not X.Y.Z/build@"), ("1.0.622/1940", "is not X.Y.Z/build@"),
            ("1.0.622/1940@2027-01-05T10:00+03:00", "is not X.Y.Z/build@"),
        ):
            with self.subTest(value=value):
                self.assertIn(problem, self._wait_at(now + timedelta(days=9), sent, ANDROID_RELEASE_STARTED=value))
        # A time that the train saw itself wins over a recorded one.
        seen = {**sent, "name": self._seen("1.0.622", now - timedelta(days=1))}
        self.assertIn("passed a 5% share 2027-01-11 09:00Z", self._wait_at(now, seen, **live))

    def test_unreadable_install_counts_or_codes_hold(self):
        candidate = train.PlayCandidate("internal", "1.0.554", "1340")
        with patch.object(train, "_android_installs", side_effect=train.release_health.ReleaseHealthError("stale")):
            self.assertIn("cannot read how many phones each release reached", self.run_train())
        self.client.edits().tracks().update.assert_not_called()
        self.production["releases"][0]["versionCodes"] = ["x"]
        self.assertIn("cannot read", train.android_weekly_hold(self.production, candidate))

    def test_install_counts_need_fresh_firebase_sessions(self):
        rows = [{"build": "1877", "installs": "1196", "total": "7539", "age_minutes": "3"},
                {"build": None, "installs": "1", "total": "7539", "age_minutes": "3"}]
        read = _ANDROID_INSTALLS.temp_original
        with patch.object(train.release_health, "_query_crashlytics", return_value=rows) as query:
            self.assertEqual(read(), ({1877: 1196}, 7539))
            self.assertIn("INTERVAL 28 DAY", query.call_args.args[1])
            for bad in ([], [{**rows[0], "age_minutes": "121"}]):
                query.return_value = bad
                with self.assertRaises(train.release_health.ReleaseHealthError):
                    read()

    def test_weekly_exception_needs_a_reason_and_the_exact_build(self):
        self.production["releases"][0]["name"] = self._seen("1.0.552", datetime.now(timezone.utc))
        for value in (
            "1.0.554/1340", "1.0.554/1340>crash", "1.0.554/1340>crash: ", "1.0.554/1340>new design: nicer",
            "1.0.554/1341>crash: ANR on start", "1.0.555/1340>crash: ANR on start", "true",
        ):
            with self.subTest(value=value), patch.dict(train.os.environ, {"ANDROID_WEEKLY_EXCEPTION": value}):
                self.assertIn("does not match 1.0.554/1340>reason: text", self.run_train())
        self.client.edits().tracks().update.assert_not_called()
        candidate = train.PlayCandidate("internal", "1.0.554", "1340")
        for reason in ("crash", "lost-recordings", "sign-in", "payment"):
            with patch.dict(train.os.environ, {"ANDROID_WEEKLY_EXCEPTION": f"1.0.554/1340>{reason}: why"}):
                self.assertIsNone(train.android_weekly_hold(self.production, candidate))
        with patch.dict(train.os.environ, {"ANDROID_WEEKLY_EXCEPTION": "1.0.554/1340>crash: ANR on start"}):
            self.assertIn("automatic review commit accepted", self.run_train())

    @patch.object(promote, "submission_hold", _SUBMISSION_HOLD)
    def test_a_new_production_version_needs_the_exact_allowed_build(self):
        env = train.os.environ
        for value in ("", "unset", "1.0.554", "1.0.554/1341", "1.0.555/1340"):
            with self.subTest(value=value), patch.dict(env, {"ANDROID_SUBMIT_ALLOWED_BUILD": value}):
                self.assertRegex(
                    self.run_train(), r"^android=hold .*ANDROID_SUBMIT_ALLOWED_BUILD is .*not 1\.0\.554/1340; nothing submitted"
                )
        self.client.edits().tracks().update.assert_not_called()
        for value in ("1.0.554/1340", " 1.0.554/1340\n"):
            with self.subTest(value=value), patch.dict(env, {"ANDROID_SUBMIT_ALLOWED_BUILD": value}):
                self.assertIn("automatic review commit accepted", self.run_train())

    @patch.object(promote, "submission_hold", _SUBMISSION_HOLD)
    def test_a_rollout_in_flight_advances_without_an_allowed_build(self):
        with patch.dict(train.os.environ, {"ANDROID_SUBMIT_ALLOWED_BUILD": ""}):
            self._slow_rollout(datetime(2026, 12, 1, 10, tzinfo=timezone.utc), 0.10, (30, "inProgress", 0.10), (72.5, "inProgress", 0.50))

    def _slow_rollout(self, began, share, *steps):
        """Run the ladder at the given ages in hours; return the last written release."""
        stamp = f"{int(began.timestamp()):08x}"
        release = {"name": f"1.0.1000 (g:{stamp},n:{stamp})" + train.ANDROID_AUTO_REVIEW,
                   "versionCodes": ["1340"], "status": "inProgress", "userFraction": share}
        for age, status, fraction in steps:
            self.production["releases"] = [release]
            self.lifecycle(release["name"], train.PLAY_PUBLISHED)
            with patch.object(train, "datetime", wraps=datetime) as clock, patch.object(
                train, "_observe_android_publication"
            ):
                clock.now.return_value = began + timedelta(hours=age)
                train.run_android(dry_run=False, release_date="2026-12-07", advance_only=True)
            release = self.client.edits().tracks().update.call_args.kwargs["body"]["releases"][0]
            self.assertEqual((release["status"], release.get("userFraction")), (status, fraction))
            # Play refuses longer names, and an 8-character version is the longest expected one.
            self.assertLessEqual(len(release["name"]), 50)
            self.assertEqual(train._notes_receipt_dt(release["name"]), began)
        return release

    def test_first_wide_step_survives_every_later_step_of_a_slow_rollout(self):
        began = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
        # Committed at 10%, seen live 30 hours later, then 50%, seen live, and 100%.
        release = self._slow_rollout(began, 0.10, (30, "inProgress", 0.10), (72.5, "inProgress", 0.50),
                                     (92.7, "inProgress", 0.50), (144.2, "completed", None))
        late = train._wide_start_dt(release["name"]) - (began + timedelta(hours=30))
        self.assertTrue(timedelta(0) <= late < timedelta(hours=3), late)
        # Longer than ff hours: the start can only move later.
        release = self._slow_rollout(began, 0.10, (1, "inProgress", 0.10), (400, "inProgress", 0.50))
        self.assertEqual(len(release["name"] + "  "), 50 + 1)
        self.assertEqual(train._wide_start_dt(release["name"]), began + timedelta(hours=400 - 255))

    def test_a_step_at_or_below_five_percent_is_not_the_start(self):
        began = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
        release = self._slow_rollout(began, 0.05, (1, "inProgress", 0.05), (20, "inProgress", 0.10))
        self.assertIsNone(train._wide_start_dt(release["name"]))
        release = self._slow_rollout(began, 0.05, (1, "inProgress", 0.05), (20, "inProgress", 0.10), (22, "inProgress", 0.10))
        self.assertEqual(train._wide_start_dt(release["name"]), began + timedelta(hours=22))

    def test_lifecycle_failure_after_commit_warns_without_repeating_submission(self):
        self.client.applications().tracks().releases().list().execute.side_effect = RuntimeError("403")
        with redirect_stdout(io.StringIO()) as output:
            self.assertIn("automatic review commit accepted", self.run_train())
        self.assertIn("::warning::Android publication observation deferred", output.getvalue())
        self.client.edits().commit.assert_called_once()
        self.client.edits().tracks().update.assert_called_once()

    def test_previously_capped_build_can_advance_to_fifty_and_full(self):
        for current, next_fraction in ((0.10, 0.50), (0.50, 1.0)):
            with self.subTest(current=current):
                name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
                self.production["releases"] = self.production["releases"][:1]
                self.staged(name)
                self.production["releases"][-1].update(versionCodes=["1698"], userFraction=current)
                self.lifecycle(name, train.PLAY_PUBLISHED, code=1698)
                self.assertIn(f"{next_fraction:.0%}", self.run_train())
                written = self.client.edits().tracks().update.call_args.kwargs["body"]["releases"][0]
                self.assertEqual(written.get("userFraction", 1.0), next_fraction)


    def test_shared_watcher_still_advances_ios_while_android_is_held(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_REVIEW
        self.staged(name)
        self.production["releases"][-1]["versionCodes"] = ["1698"]
        self.lifecycle(name, "RELEASE_LIFECYCLE_STATE_IN_REVIEW", 1698)
        run_ios = train.run_ios
        with (
            patch.dict(train.os.environ, CREDENTIALS | {
                "TRAIN_PLATFORM": "both", "TRAIN_ADVANCE_ROLLOUTS": "true",
            }),
            patch.object(train, "run_ios", side_effect=lambda **kwargs: run_ios(asc=FakeASC(live_responses()), **kwargs)),
            patch.object(train, "ios_phased_release_action", return_value=("complete", "window closed")),
            patch.object(train, "_complete_phased_release") as complete,
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(train.main([]), 0)
        complete.assert_called_once_with("live")
        self.assertIn("ios=advance (released to everyone (jump to 100%))", output.getvalue())
        self.assertIn("1698 @1% parked (RELEASE_LIFECYCLE_STATE_IN_REVIEW)", output.getvalue())
        self.client.edits().tracks().update.assert_not_called()
        self.client.edits().commit.assert_not_called()

    def test_completing_ios_rollout_prunes_canary_to_review_builds_only(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_REVIEW
        self.staged(name)
        self.production["releases"][-1]["versionCodes"] = ["1698"]
        self.lifecycle(name, train.PLAY_PUBLISHED, 1698)
        run_ios = train.run_ios
        with (
            patch.dict(train.os.environ, CREDENTIALS | {
                "TRAIN_PLATFORM": "both", "TRAIN_ADVANCE_ROLLOUTS": "true",
            }),
            patch.object(train, "run_ios", side_effect=lambda **kwargs: run_ios(asc=FakeASC(live_responses()), **kwargs)),
            patch.object(train, "ios_phased_release_action", return_value=("complete", "window closed")),
            patch.object(train, "_complete_phased_release"),
            patch.object(train, "ios_external_beta_group", return_value="grp-discord"),
            patch.object(train, "ios_beta_group_sampling_builds", return_value=["1690"]) as beta,
            patch.object(train, "_sync_canary_builds", return_value=True) as sync,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(train.main([]), 0)
        beta.assert_not_called()
        ios_syncs = [c for c in sync.call_args_list if c.kwargs.get("platform") == "ios"]
        self.assertTrue(ios_syncs)
        self.assertNotIn("1690", ios_syncs[0].args[0])

    def test_first_published_observation_starts_the_window_without_a_hop(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_REVIEW
        self.staged(name)
        self.lifecycle(name, train.PLAY_PUBLISHED)
        self.assertIn("stamped, holding", self.run_train())
        release, base = self.client.edits().tracks().update.call_args.kwargs["body"]["releases"]
        self.assertEqual(release["userFraction"], 0.01)
        self.assertTrue(release["name"].endswith(train.ANDROID_AUTO_ROLLOUT))
        self.assertEqual(base, self.production["releases"][0])

    def test_published_rollout_with_closed_window_hops_with_guard(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
        self.staged(name)
        self.lifecycle(name, train.PLAY_PUBLISHED)
        self.assertIn("@10%", self.run_train())
        release, base = self.client.edits().tracks().update.call_args.kwargs["body"]["releases"]
        self.assertEqual(release["userFraction"], 0.10)
        self.assertTrue(release["name"].endswith(train.ANDROID_AUTO_REVIEW))
        self.assertEqual(base, self.production["releases"][0])
        self.client.edits().commit.assert_called_once_with(
            packageName=promote.PACKAGE_NAME, editId="edit", changesInReviewBehavior="ERROR_IF_IN_REVIEW",
        )

    def test_resumed_1795_needs_four_hours_despite_retained_play_receipt(self):
        name = "1.0.613 (g:6b221d2a,n:-) (daily rollout)"
        self.staged(name)
        self.production["releases"][-1].update(versionCodes=["1795"], userFraction=0.10)
        self.lifecycle(name, train.PLAY_PUBLISHED, code=1795)
        with (
            patch.object(train, "datetime", wraps=datetime) as clock,
            patch.object(promote, "submit_android") as submit,
            patch.object(train, "_observe_android_publication"),
            patch.dict(train.os.environ, {"TRAIN_PIN_ANDROID": "1.0.613/1795"}),
        ):
            for hour, minute, second in ((13, 0, 0), (15, 0, 0), (15, 16, 49)):
                clock.now.return_value = datetime(2026, 12, 16, hour, minute, second, tzinfo=timezone.utc)
                self.assertIn("window 4h", train.run_android(
                    dry_run=False, release_date="2026-12-16", advance_only=True,
                ))
                submit.assert_not_called()
            clock.now.return_value = datetime(2026, 12, 16, 15, 16, 50, tzinfo=timezone.utc)
            # A newer receipt still takes precedence over the resume time.
            later = train._staged_name_with_receipt("1.0.613", observed=True)
            self.production["releases"][-1]["name"] = later
            self.lifecycle(later, train.PLAY_PUBLISHED, code=1795)
            self.assertIn("window 4h", train.run_android(dry_run=False, release_date="2026-12-16"))
            submit.assert_not_called()
            self.production["releases"][-1]["name"] = name
            self.lifecycle(name, train.PLAY_PUBLISHED, code=1795)
            self.assertIn("@50%", train.run_android(dry_run=False, release_date="2026-12-16"))
            submit.assert_called_once()
            self.assertEqual(submit.call_args.kwargs["user_fraction"], 0.50)

    def test_published_android_hops_require_twenty_vitals_users_even_after_timeout(self):
        health = train.release_health
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
        self.staged(name)
        self.lifecycle(name, train.PLAY_PUBLISHED)
        for fraction in (0.10, 0.50):
            self.production["releases"][-1]["userFraction"] = fraction
            for users in (0, 19, 20):
                hourly = {"1340": health.VitalsMetrics(0.0, 0.0, users, "HOURLY")} if users else {}
                check = health.judge_play_vitals({}, hourly, "1340", stage="hop")
                verdict = health.HealthVerdict("android", "1340", "hop", check.action, check.reason, (check,))
                with self.subTest(fraction=fraction, users=users), patch.object(
                    train, "evaluate_rollout_health", return_value=verdict
                ) as gate, patch.object(promote, "submit_android") as submit, patch.object(
                    train, "_observe_android_publication"
                ):
                    result = train.run_android(dry_run=False, release_date="2026-10-06", advance_only=True)
                    gate.assert_called_once_with("android", build="1340", stage="hop")
                    if users < 20:
                        self.assertIn("held on release health", result)
                        submit.assert_not_called()
                    else:
                        submit.assert_called_once()
                        self.assertEqual(submit.call_args.kwargs["status"], "inProgress" if fraction == 0.10 else "completed")

    def test_legacy_build_uses_thin_admission_then_requires_full_samples(self):
        name = STALE_RECEIPT_NAME.replace("1.0.554", "1.0.605") + train.ANDROID_AUTO_ROLLOUT
        self.staged(name)
        staged = self.production["releases"][-1]
        staged["versionCodes"] = ["1698"]
        self.lifecycle(name, train.PLAY_PUBLISHED, 1698)

        def health(platform, *, build, stage):
            return train.release_health.HealthVerdict(
                platform, build, stage, "proceed" if stage == "admit" else "hold", "thin sample", ()
            )

        with patch.object(train, "evaluate_rollout_health", side_effect=health) as gate, patch.object(
            train, "_sync_canary_builds", return_value=False
        ) as sync:
            result = train.run_android(dry_run=False, release_date="2026-10-06", advance_only=True)
            self.assertIn("1698 @10%", result)
            gate.assert_called_once_with("android", build="1698", stage="admit")
            sync.assert_called_once_with(["1698"], platform="android", dry_run=False, preserve_existing=False)
            update = self.client.edits().tracks().update
            self.assertEqual(update.call_args.kwargs["body"]["releases"][0]["userFraction"], 0.10)

            for fraction in (0.10, 0.10 - 1e-10):
                with self.subTest(fraction=fraction):
                    staged["userFraction"] = fraction
                    update.reset_mock()
                    gate.reset_mock()
                    sync.reset_mock()
                    result = train.run_android(dry_run=False, release_date="2026-10-06", advance_only=True)
                    self.assertIn("1698 @10% held on release health (thin sample)", result)
                    gate.assert_called_once_with("android", build="1698", stage="hop")
                    sync.assert_called_once_with(["1698"], platform="android", dry_run=False, preserve_existing=False)
                    update.assert_not_called()

    def test_later_fraction_observes_a_full_window_after_delayed_publication(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_REVIEW
        self.staged(name)
        self.production["releases"][-1]["userFraction"] = 0.10
        self.lifecycle(name, "RELEASE_LIFECYCLE_STATE_IN_REVIEW")
        self.assertIn("IN_REVIEW", self.run_train())
        update = self.client.edits().tracks().update
        update.assert_not_called()

        self.lifecycle(name, train.PLAY_PUBLISHED)
        self.assertIn("first published observation; stamped, holding 4h", self.run_train())
        observed = update.call_args.kwargs["body"]["releases"][0]
        self.assertEqual(observed["userFraction"], 0.10)
        self.assertTrue(observed["name"].endswith(train.ANDROID_AUTO_ROLLOUT))

        self.production["releases"][-1] = observed
        self.lifecycle(observed["name"], train.PLAY_PUBLISHED)
        update.reset_mock()
        self.assertIn("window 4h", self.run_train())
        update.assert_not_called()

    def test_prompt_publication_completes_the_ladder_in_two_watches(self):
        first_tick = datetime(2026, 10, 6, tzinfo=timezone.utc)
        now = first_tick

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        def wait(seconds):
            nonlocal now
            now += timedelta(seconds=seconds)

        def update_track(*, body, **kwargs):
            self.production["releases"] = body["releases"]
            return Mock()

        def read_lifecycle(*, parent):
            release = self.production["releases"][0]
            self.assertEqual(parent, f"applications/{promote.PACKAGE_NAME}/tracks/production")
            return Mock(**{"execute.return_value": {"releases": [{
                "track": "production",
                "releaseName": release["name"],
                "activeArtifacts": [{"versionCode": 1340}],
                "releaseLifecycleState": train.PLAY_PUBLISHED,
            }]}})

        self.client.edits().tracks().update.side_effect = update_track
        self.client.applications().tracks().releases().list.side_effect = read_lifecycle
        with (
            patch.object(train, "datetime", Clock),
            patch.object(train.time, "sleep", side_effect=wait),
            patch.object(promote, "open_play_edit", return_value="fresh-edit"),
        ):
            self.assertIn("@10%", self.run_train())
            self.assertTrue(self.production["releases"][0]["name"].endswith(train.ANDROID_AUTO_ROLLOUT))
            for step, percentage in enumerate((50, 100), start=1):
                now = first_tick + timedelta(hours=4 * step, seconds=-5)
                result = train.run_android(dry_run=False, release_date="2026-10-06", advance_only=True)
                self.assertIn(f"{percentage}%", result)
                self.assertEqual(now, first_tick + timedelta(hours=4 * step))
                release = self.production["releases"][0]
                if percentage < 100:
                    self.assertEqual(release["userFraction"], percentage / 100)
                    self.assertTrue(release["name"].endswith(train.ANDROID_AUTO_ROLLOUT))
                else:
                    self.assertEqual(release["status"], "completed")
            self.assertLess(train._wide_start_dt(release["name"]) - first_tick, timedelta(hours=1))

    def test_prompt_observation_discards_edit_when_an_operator_changes_the_fraction(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_REVIEW
        self.staged(name)
        self.production["releases"][-1]["userFraction"] = 0.10
        self.lifecycle(name, train.PLAY_PUBLISHED)
        with patch.object(promote, "open_play_edit", return_value="fresh-edit"):
            train._observe_android_publication(self.client, name, ["1340"], 0.05, "1.0.554", "Faster sync")
        self.client.edits().delete.assert_called_once_with(packageName=promote.PACKAGE_NAME, editId="fresh-edit")
        self.client.edits().tracks().update.assert_not_called()

    def test_automatic_dry_run_and_release_health_hold_do_not_commit(self):
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_REVIEW
        self.staged(name)
        self.lifecycle(name, train.PLAY_PUBLISHED)
        self.assertIn("would stamp and hold", train.run_android(dry_run=True, release_date="2026-10-06"))
        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
        self.production["releases"][-1]["name"] = name
        self.lifecycle(name, train.PLAY_PUBLISHED)
        hold_verdict = train.release_health.HealthVerdict("android", "1340", "hop", "hold", "fixture hold", ())
        with patch.object(train, "evaluate_rollout_health", return_value=hold_verdict):
            self.assertIn("held on release health", self.run_train())
        self.client.edits().tracks().update.assert_not_called()
        self.client.edits().commit.assert_not_called()

    def test_explicit_held_error_falls_back_at_ten_percent(self):
        error = RuntimeError("Set the query parameter changesNotSentForReview to true.")
        error.resp = Mock(status=400)
        self.client.edits().commit().execute.side_effect = [error, {}]
        self.client.edits().commit.reset_mock()
        self.assertIn("held; send for review", self.run_train())
        first, fallback = self.client.edits().commit.call_args_list
        self.assertNotIn("changesNotSentForReview", first.kwargs)
        self.assertIs(fallback.kwargs["changesNotSentForReview"], True)
        self.assertEqual(fallback.kwargs["changesInReviewBehavior"], "ERROR_IF_IN_REVIEW")

    def test_store_review_conflict_parks_android_without_failing_the_shared_train(self):
        error = RuntimeError("Play review conflict")
        error.resp = Mock(status=400)
        error.content = b'{"error":{"details":[{"reason":"CHANGES_ALREADY_IN_REVIEW"}]}}'
        self.client.edits().commit().execute.side_effect = error
        self.client.edits().commit.reset_mock()
        with patch.object(train, "run_ios", return_value="ios=unchanged"), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(train.main([]), 0)
        self.assertIn("ios=unchanged android=parked (Play already has changes in review)", output.getvalue())
        self.client.edits().commit.assert_called_once()
        self.client.edits().delete.assert_called_once()

    def test_ambiguous_commit_and_held_error_on_hop_are_not_retried(self):
        self.client.edits().commit().execute.side_effect = TimeoutError()
        self.client.edits().commit.reset_mock()
        with self.assertRaises(train.TrainError):
            self.run_train()
        self.client.edits().commit.assert_called_once()

        name = STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT
        self.staged(name)
        self.lifecycle(name, train.PLAY_PUBLISHED)
        error = RuntimeError("Set the query parameter changesNotSentForReview to true.")
        error.resp = Mock(status=400)
        self.client.edits().commit().execute.side_effect = error
        self.client.edits().commit.reset_mock()
        with patch.object(train, "run_ios", return_value="ios=unchanged"), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(train.main([]), 0)
        self.assertIn("android=parked (Play requires manual review submission)", output.getvalue())
        self.client.edits().commit.assert_called_once()

    def test_play_rejecting_an_auto_halt_makes_the_train_fail(self):
        self.staged(STALE_RECEIPT_NAME + train.ANDROID_AUTO_ROLLOUT)
        halt_verdict = train.release_health.HealthVerdict(
            "android", "1340", "hop", "halt", "Play Vitals crash breach", ()
        )
        out = io.StringIO()
        with patch.object(train, "evaluate_rollout_health", return_value=halt_verdict), patch.object(
            train, "_staged_release_notes", return_value="Faster sync"
        ), patch.object(
            promote, "play_release_lifecycle", return_value=train.PLAY_PUBLISHED
        ), patch.object(
            promote, "submit_android", side_effect=promote.PlayReviewBlocked("Play requires manual review submission")
        ), redirect_stdout(out):
            code = train.main(["--platform", "android", "--date", "2026-10-06"])
        self.assertEqual(code, 1)
        self.assertIn("AUTO_HALT failed for android", out.getvalue())
        self.assertIn("TRAIN SUMMARY: android=FAILED", out.getvalue())
        self.assertNotIn("android=parked", out.getvalue())


def beta_snapshot(state, *, member=False):
    groups = [{"type": "betaGroups", "id": train.testflight.EVERYONE}] if member else []
    return {
        "data": {"relationships": {
            "betaGroups": {"data": groups},
            "buildBetaDetail": {"data": {"id": "beta-detail"}},
        }},
        "included": [{"type": "buildBetaDetails", "id": "beta-detail",
                      "attributes": {"externalBuildState": state}}],
    }


class EveryoneCanaryTest(unittest.TestCase):
    BUILD = {"id": "build-exact"}
    GROUP = {"data": {"attributes": {"name": "Everyone", "isInternalGroup": False}}}

    def test_submit_for_beta_review_then_retry_after_approval(self):
        request = Mock(side_effect=[
            beta_snapshot("READY_FOR_BETA_SUBMISSION"), {}, beta_snapshot("WAITING_FOR_BETA_REVIEW"),
        ])
        current = Mock(return_value=self.BUILD)
        self.assertEqual(train.testflight.reconcile(request, current), ("waiting", False, "WAITING_FOR_BETA_REVIEW"))
        self.assertEqual(request.call_args_list[1], call("betaAppReviewSubmissions", "POST", {
            "data": {"type": "betaAppReviewSubmissions",
                     "relationships": {"build": {"data": {"type": "builds", "id": "build-exact"}}}},
        }))

        request = Mock(side_effect=[
            beta_snapshot("BETA_APPROVED"), self.GROUP, {}, beta_snapshot("IN_BETA_TESTING", member=True),
        ])
        self.assertEqual(train.testflight.reconcile(request, current), ("available", True, "IN_BETA_TESTING"))
        self.assertEqual(request.call_args_list[2], call(f"betaGroups/{train.testflight.EVERYONE}/relationships/builds", "POST", {
            "data": [{"type": "builds", "id": "build-exact"}],
        }))
        self.assertEqual(request.call_count, 4)

    def test_late_approval_for_superseded_pin_cannot_assign_membership(self):
        request = Mock(side_effect=[beta_snapshot("READY_FOR_BETA_TESTING"), self.GROUP])
        current = Mock(side_effect=[self.BUILD, {"id": "replacement"}])
        self.assertEqual(train.testflight.reconcile(request, current),
                         ("superseded-or-held", False, "READY_FOR_BETA_TESTING"))
        self.assertEqual(request.call_count, 2)

    def test_retries_read_back_an_assignment_that_already_landed(self):
        request = Mock(return_value=beta_snapshot("IN_BETA_TESTING", member=True))
        current = Mock(return_value=self.BUILD)
        self.assertEqual(train.testflight.reconcile(request, current), ("available", True, "IN_BETA_TESTING"))
        request.assert_called_once()

        request = Mock(side_effect=[
            beta_snapshot("READY_FOR_BETA_TESTING"), self.GROUP, train.testflight.CanaryError("response lost"),
            beta_snapshot("IN_BETA_TESTING", member=True),
        ])
        self.assertEqual(train.testflight.reconcile(request, current), ("available", True, "IN_BETA_TESTING"))

    def test_membership_alone_does_not_claim_external_availability(self):
        request = Mock(return_value=beta_snapshot("READY_FOR_BETA_TESTING", member=True))
        self.assertEqual(train.testflight.reconcile(request, Mock(return_value=self.BUILD)),
                         ("waiting", True, "READY_FOR_BETA_TESTING"))


if __name__ == "__main__":
    unittest.main()
