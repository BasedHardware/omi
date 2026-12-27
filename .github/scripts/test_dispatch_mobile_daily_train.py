#!/usr/bin/env python3
"""Offline tests for the daily train dispatcher."""

from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dispatch_mobile_daily_train as dispatcher  # noqa: E402
import ios_cycle_idle as poll  # noqa: E402


class IdlePollTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 15, 20, tzinfo=timezone.utc)
        self.train = poll.train
        self.pending = self.train.IOSVersion("p", "1.0.611", self.train.PENDING_STATE)
        self.live = [self.train.IOSVersion(str(n), f"1.0.{n}", self.train.LIVE_STATE) for n in (99, 610, 609)]
        self.stub("ios_versions_in_state").side_effect = lambda _, state: (
            self.live if state == self.train.LIVE_STATE else [self.pending]
        )
        self.phase = self.stub("ios_phased_release", {"attributes": {"phasedReleaseState": "COMPLETE"}})
        self.stub("ios_version_build", {"id": "exact", "attributes": {"version": "1779"}})
        self.stub("ios_external_beta_group", "Everyone")
        self.readback = self.stub("ios_beta_readback", (True, True, "ready", self.now.isoformat()))
        self.review = self.stub("ios_review_sampling_builds", ["1779"])
        self.stub("ios_beta_group_sampling_builds", ["1778", "1779"])
        self.http = self.enterContext(patch.object(poll.urllib.request, "urlopen"))
        self.enterContext(patch.dict(os.environ, {"POSTHOG_PERSONAL_API_KEY": "test"}))
        self.set_sampling("android:1787,ios:1779")

    def stub(self, name, value=None):
        return self.enterContext(patch.object(self.train, name, return_value=value))

    def set_sampling(self, value):
        data = '{"inputs_schema":[{"key":"canaryBuilds"}],"inputs":{"canaryBuilds":{"value":"%s"}}}' % value
        self.http.return_value.__enter__.return_value.read.return_value = data.encode()

    def test_only_skips_while_approved_build_is_soaking(self):
        self.assertTrue(poll.idle(now=self.now))
        self.phase.assert_called_once_with("610")
        self.readback.assert_called_once_with(self.train._asc_rest_json, "exact", "Everyone")
        cutoff = self.now + timedelta(hours=self.train.IOS_BETA_MIN_SOAK_HOURS, minutes=-30)
        for instant in (cutoff, cutoff + timedelta(hours=1), self.now - timedelta(seconds=1)):
            self.assertFalse(poll.idle(now=instant))

    def test_active_paused_missing_or_unknown_phase_runs_full_train(self):
        for state in ("ACTIVE", "PAUSED", "UNKNOWN", None):
            self.phase.return_value = {"attributes": {"phasedReleaseState": state}} if state else None
            self.assertFalse(poll.idle(now=self.now))
        self.http.assert_not_called()

    def test_no_approved_build_cannot_suppress_submission(self):
        self.train.ios_versions_in_state.side_effect = None
        self.train.ios_versions_in_state.return_value = []
        self.assertFalse(poll.idle(now=self.now))
        self.http.assert_not_called()

    def test_requires_exact_review_and_installable_beta(self):
        self.review.return_value = ["1778"]
        self.assertFalse(poll.idle(now=self.now))
        self.review.return_value = ["1779"]
        self.readback.return_value = (True, False, "not installable", None)
        self.assertFalse(poll.idle(now=self.now))
        self.http.assert_not_called()

    def test_sampling_drift_or_unavailable_runs_train_without_writes(self):
        for value in ("ios:1778", "ios:1778,ios:1779"):
            self.set_sampling(value)
            self.assertFalse(poll.idle(now=self.now))
        self.http.side_effect = TimeoutError()
        self.assertFalse(poll.idle(now=self.now))
        self.assertTrue(self.http.called)
        for call in self.http.call_args_list:
            self.assertEqual(call.args[0].get_method(), "GET")


class DispatchTests(unittest.TestCase):
    def test_cycle_carries_settings_and_excludes_android(self):
        with patch.dict(os.environ, {"IOS_PHASED_JUMP_HOURS": "8", "ANDROID_THIN_LIMIT_HOURS": "16",
                                     "ANDROID_HOLD_DECISION": "1950:aaa,p1"}):
            variables = dispatcher.build_payload("app", mode="ios-cycle", dry_run=False)["environment"]["variables"]
        self.assertEqual(variables["TRAIN_MODE"], "ios-cycle")
        self.assertEqual(variables["TRAIN_PIN_ANDROID"], "skip")
        self.assertEqual(variables["IOS_PHASED_JUMP_HOURS"], "8")
        self.assertEqual(variables["ANDROID_THIN_LIMIT_HOURS"], "16")
        self.assertEqual(variables["ANDROID_HOLD_DECISION"], "1950:aaa,p1")
        with self.assertRaises(dispatcher.DispatchError):
            dispatcher.build_payload("app", mode="ios-cycle", dry_run=False, platform="android")

    def test_pending_release_hold_only_reaches_ios_release_runs(self):
        with patch.dict(os.environ, {"IOS_PENDING_RELEASE_HOLD": "1.0.621/1926"}):
            for mode in ("train", "ios-cycle"):
                variables = dispatcher.build_payload("app", mode=mode, dry_run=False)["environment"]["variables"]
                self.assertEqual(variables["IOS_PENDING_RELEASE_HOLD"], "1.0.621/1926")
            for options in ({"mode": "promote-beta"}, {"platform": "android", "pin_android": "1.0.621/1927"}):
                variables = dispatcher.build_payload("app", dry_run=False, **options)["environment"]["variables"]
                self.assertNotIn("IOS_PENDING_RELEASE_HOLD", variables)

    def test_allowed_build_reaches_every_submitting_mode_and_never_as_an_empty_value(self):
        allowed = {"IOS_SUBMIT_ALLOWED_BUILD": "1.0.622/1942", "ANDROID_SUBMIT_ALLOWED_BUILD": "1.0.622/1943"}
        with patch.dict(os.environ, allowed):
            for options in ({}, {"mode": "ios-cycle"}, {"platform": "ios", "pin_ios": "1.0.622/1942"}):
                with self.subTest(options=options):
                    variables = dispatcher.build_payload("app", dry_run=False, **options)["environment"]["variables"]
                    self.assertEqual({key: variables[key] for key in allowed}, allowed)
        with patch.dict(os.environ, dict.fromkeys(allowed, "")):
            self.assertNotIn("", dispatcher.build_payload("app", dry_run=False)["environment"]["variables"].values())

    def test_the_train_workflow_passes_both_allowed_builds(self):
        workflow = (Path(__file__).parents[1] / "workflows/mobile_daily_train.yml").read_text(encoding="utf-8")
        env = workflow.split("\nenv:\n")[1].split("\njobs:\n")[0]
        for name in ("IOS_SUBMIT_ALLOWED_BUILD", "ANDROID_SUBMIT_ALLOWED_BUILD"):
            self.assertIn(f"\n  {name}: ${{{{ vars.{name} }}}}\n", env)

    def test_submit_during_phase_travels_only_with_an_exact_scoped_ios_pin(self):
        pair, pin = "1.0.621/1926>1.0.622", "1.0.622/1942"
        with patch.dict(os.environ, {"IOS_SUBMIT_DURING_PHASE": pair}):
            variables = dispatcher.build_payload("app", dry_run=False, platform="ios", pin_ios=pin)["environment"]["variables"]
            self.assertEqual(variables["IOS_SUBMIT_DURING_PHASE"], pair)
            for options in (
                {}, {"pin_ios": pin}, {"mode": "ios-cycle"}, {"mode": "promote-beta"},
                {"platform": "android", "pin_android": "1.0.622/1943"}, {"platform": "ios", "dry_run": True},
            ):
                with self.subTest(options=options):
                    variables = dispatcher.build_payload("app", **{"dry_run": False, **options})["environment"]["variables"]
                    self.assertNotIn("IOS_SUBMIT_DURING_PHASE", variables)

    def test_urgent_requires_exact_ios_scope_and_declaration(self):
        with patch.dict(os.environ, {"TRAIN_IOS_URGENT": "production-incident"}):
            for scope, pin in [("", ""), ("both", "1.0.611/1700"), ("ios", "none")]:
                with self.assertRaises(dispatcher.DispatchError):
                    dispatcher.build_payload("app", platform=scope, pin_ios=pin, dry_run=False)
            payload = dispatcher.build_payload("app", platform="ios", pin_ios="1.0.611/1700", dry_run=False)
            self.assertEqual(payload["environment"]["variables"]["TRAIN_IOS_URGENT"], "production-incident")

    def test_payload_targets_the_train_on_main_with_a_non_empty_dry_run_flag(self):
        payload = dispatcher.build_payload("app-1", dry_run=False)
        self.assertEqual(payload["workflowId"], "mobile-daily-train")
        self.assertEqual(payload["branch"], "main")
        self.assertEqual(payload["environment"]["variables"], {"TRAIN_DRY_RUN": "false"})
        self.assertEqual(dispatcher.build_payload("app-1", dry_run=True)["environment"]["variables"], {"TRAIN_DRY_RUN": "true"})
        with self.assertRaises(dispatcher.DispatchError):
            dispatcher.build_payload("", dry_run=False)

    def test_payload_carries_the_gate_pins_when_supplied(self):
        payload = dispatcher.build_payload("app-1", dry_run=False, pin_ios="1.0.554/1334", pin_android="1.0.554/1340")
        self.assertEqual(
            payload["environment"]["variables"],
            {"TRAIN_DRY_RUN": "false", "TRAIN_PIN_IOS": "1.0.554/1334", "TRAIN_PIN_ANDROID": "1.0.554/1340"},
        )
        # Pins are optional: an unpinned dispatch keeps the variables non-empty-only.
        bare = dispatcher.build_payload("app-1", dry_run=False)
        self.assertNotIn("TRAIN_PIN_IOS", bare["environment"]["variables"])
        self.assertNotIn("TRAIN_PIN_ANDROID", bare["environment"]["variables"])

    def test_payload_accepts_none_as_an_audited_no_candidate(self):
        payload = dispatcher.build_payload("app-1", dry_run=False, pin_android="none")
        self.assertEqual(payload["environment"]["variables"]["TRAIN_PIN_ANDROID"], "none")
        with self.assertRaisesRegex(dispatcher.DispatchError, "X.Y.Z/build, none, or empty"):
            dispatcher.build_payload("app-1", dry_run=False, pin_ios="1.0.554")

    def test_dispatch_passes_pins_through_to_the_build(self):
        with patch.object(dispatcher, "_api_post", return_value={"buildId": "b-1"}) as post:
            self.assertEqual(
                dispatcher.dispatch("app-1", "token", dry_run=False, pin_ios="1.0.554/1334"),
                "b-1",
            )
        self.assertEqual(post.call_args.args[2]["environment"]["variables"]["TRAIN_PIN_IOS"], "1.0.554/1334")
        self.assertNotIn("TRAIN_PIN_ANDROID", post.call_args.args[2]["environment"]["variables"])

    def test_scopes_pass_exact_pins_and_protect_excluded_peers_on_older_recipes(self):
        ios_pin, android_pin = "1.0.611/1700", "1.0.611/1683"
        for scope, pins, expected in (
            ("ios", {"pin_ios": ios_pin}, (ios_pin, "skip")),
            ("android", {"pin_android": android_pin}, ("skip", android_pin)),
            ("both", {"pin_ios": ios_pin, "pin_android": android_pin}, (ios_pin, android_pin)),
        ):
            with self.subTest(scope=scope):
                variables = dispatcher.build_payload("app-1", dry_run=False, platform=scope, **pins)["environment"]["variables"]
                self.assertEqual(
                    variables,
                    {"TRAIN_DRY_RUN": "false", "TRAIN_PLATFORM": scope, "TRAIN_PIN_IOS": expected[0], "TRAIN_PIN_ANDROID": expected[1]},
                )

    def test_scoped_dispatch_never_posts_bad_or_missing_pins(self):
        cases = (
            {"platform": "missing"},
            {"platform": "ios"},
            {"platform": "both", "pin_ios": "1.0.611/1700"},
            {"platform": "android", "pin_android": "none"},
            {"platform": "android", "pin_android": "skip"},
            {"platform": "ios", "pin_ios": "1.0.611/1700", "pin_android": "none"},
        )
        with patch.object(dispatcher, "_api_post") as post:
            for kwargs in cases:
                with self.subTest(**kwargs), self.assertRaises(dispatcher.DispatchError):
                    dispatcher.dispatch("app-1", "token", dry_run=False, **kwargs)
        post.assert_not_called()

    def test_scoped_dry_run_can_inspect_one_platform_without_a_pin(self):
        variables = dispatcher.build_payload("app-1", dry_run=True, platform="ios")["environment"]["variables"]
        self.assertEqual(variables, {"TRAIN_DRY_RUN": "true", "TRAIN_PLATFORM": "ios", "TRAIN_PIN_ANDROID": "skip"})

    def test_dispatch_requires_a_build_id(self):
        with patch.object(dispatcher, "_api_post", return_value={"buildId": "b-1"}) as post:
            self.assertEqual(dispatcher.dispatch("app-1", "token", dry_run=True), "b-1")
        self.assertEqual(post.call_args.args[0], dispatcher.BUILDS_API)
        self.assertEqual(post.call_args.args[2]["environment"]["variables"]["TRAIN_DRY_RUN"], "true")
        with patch.object(dispatcher, "_api_post", return_value={}):
            with self.assertRaisesRegex(dispatcher.DispatchError, "buildId"):
                dispatcher.dispatch("app-1", "token", dry_run=False)

    def test_a_capture_health_override_travels_only_when_given(self):
        variables = dispatcher.build_payload("app-1", dry_run=False)["environment"]["variables"]
        self.assertNotIn("TRAIN_CAPTURE_HEALTH_OVERRIDE", variables)
        variables = dispatcher.build_payload("app-1", dry_run=False, capture_health_override="noise, DZ")[
            "environment"
        ]["variables"]
        self.assertEqual(variables["TRAIN_CAPTURE_HEALTH_OVERRIDE"], "noise, DZ")
        with patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": "t"}), patch.object(
            dispatcher, "_api_post", return_value={"buildId": "b-1"}
        ) as post, patch.object(dispatcher, "wait_for_build", return_value=0):
            self.assertEqual(
                dispatcher.main(["--app-id", "app-1", "--capture-health-override", "why", "--pin-ios", "1.0.566/1417"]), 0
            )
        sent = post.call_args.args[2]["environment"]["variables"]
        self.assertEqual(sent["TRAIN_CAPTURE_HEALTH_OVERRIDE"], "why")
        self.assertEqual(sent["TRAIN_PIN_IOS"], "1.0.566/1417")

    def test_android_weekly_values_only_reach_android_release_runs(self):
        value, started = "1.0.622/1950>crash: the app closes on start", "1.0.618/1877@2026-12-20T20:35Z"
        with patch.dict(os.environ, {"ANDROID_WEEKLY_EXCEPTION": value, "ANDROID_RELEASE_STARTED": started}):
            for options, expected in (
                ({}, value), ({"platform": "android", "pin_android": "1.0.622/1950"}, value),
                ({"platform": "ios", "pin_ios": "1.0.622/1951"}, None),
                ({"mode": "ios-cycle"}, None), ({"mode": "promote-beta"}, None),
            ):
                with self.subTest(options=options):
                    variables = dispatcher.build_payload("app", dry_run=False, **options)["environment"]["variables"]
                    self.assertEqual(variables.get("ANDROID_WEEKLY_EXCEPTION"), expected)
                    self.assertEqual(variables.get("ANDROID_RELEASE_STARTED"), expected and started)
        with patch.dict(os.environ, {"ANDROID_WEEKLY_EXCEPTION": "", "ANDROID_RELEASE_STARTED": ""}):
            self.assertNotIn("", dispatcher.build_payload("app", dry_run=False)["environment"]["variables"].values())

    def test_main_fails_without_a_token_and_before_any_request(self):
        with patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": ""}), patch.object(dispatcher, "_api_post") as post:
            self.assertEqual(dispatcher.main(["--app-id", "app-1"]), 1)
        post.assert_not_called()

    def test_promote_beta_mode_sets_flag_without_pins(self):
        payload = dispatcher.build_payload("app-1", dry_run=False, mode="promote-beta")
        self.assertEqual(payload["workflowId"], "mobile-daily-train")
        self.assertEqual(
            payload["environment"]["variables"],
            {"TRAIN_DRY_RUN": "false", "TRAIN_PROMOTE_BETA": "true"},
        )
        with patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": "t"}), patch.object(
            dispatcher, "_api_post", return_value={"buildId": "b-beta"}
        ) as post, patch.object(dispatcher, "wait_for_build", return_value=0):
            self.assertEqual(dispatcher.main(["--app-id", "app-1", "--mode", "promote-beta"]), 0)
        self.assertEqual(
            post.call_args.args[2]["environment"]["variables"],
            {"TRAIN_DRY_RUN": "false", "TRAIN_PROMOTE_BETA": "true"},
        )


class WaitForBuildTests(unittest.TestCase):
    BUILD_ID = "66c95e6ec76853c447b8bcba"
    BUILD_URL = f"{dispatcher.BUILDS_API}/{BUILD_ID}"
    LOG_URL = f"{BUILD_URL}/step/6a774ecd3749c8b7cfa41988"
    ARGS = ["--app-id", "app-1"]

    def terminal_build(self, status, log_url=LOG_URL):
        return {
            "build": {
                "status": status,
                "buildActions": [
                    {"name": dispatcher.TRAIN_STEP, "subactions": [{"logUrl": log_url}]},
                ],
            },
        }

    def test_main_waits_for_exact_build_and_reports_failed_train_from_script_log(self):
        log = "\n".join(
            ["TRAIN SUMMARY: android=FAILED", "line too old for tail"]
            + [f"tail {i}" for i in range(24)]
            + ["::error::AUTO_HALTED CODEMAGIC_API_TOKEN=secret-value ##[warning]remote log"]
        )
        with (
            patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": "the-token"}),
            patch.object(dispatcher, "_api_post", return_value={"buildId": self.BUILD_ID}) as post,
            patch.object(dispatcher, "_api_get", side_effect=[
                {"build": {"status": "queued"}},
                self.terminal_build("failed"),
            ]) as get,
            patch.object(dispatcher.time, "sleep") as sleep,
            patch.object(dispatcher.urllib.request, "build_opener") as opener,
            redirect_stdout(io.StringIO()) as output,
        ):
            opener.return_value.open.return_value = io.BytesIO(log.encode())
            self.assertEqual(dispatcher.main(self.ARGS), 1)
        post.assert_called_once()
        self.assertEqual([c.args for c in get.call_args_list], [(self.BUILD_URL, "the-token")] * 2)
        sleep.assert_called_once_with(15)
        self.assertEqual(opener.return_value.open.call_args.args[0].full_url, self.LOG_URL)
        rendered = output.getvalue()
        self.assertIn("TRAIN SUMMARY: android=FAILED", rendered)
        self.assertIn("| ::error::AUTO_HALTED", rendered)
        self.assertIn("tail 0", rendered)
        self.assertNotIn("line too old", rendered)
        self.assertNotIn("secret-value", rendered)
        self.assertNotIn("##[", rendered)
        self.assertIn("## [warning]remote log", rendered)

    def test_terminal_status_controls_result_even_if_log_is_unavailable(self):
        for status in ("finished", "failed", "canceled", "timeout", "skipped"):
            with self.subTest(status=status), patch.object(
                dispatcher, "_api_get", return_value=self.terminal_build(status)
            ), patch.object(dispatcher.urllib.request, "build_opener") as opener, redirect_stdout(io.StringIO()):
                opener.return_value.open.side_effect = OSError("unreachable")
                self.assertEqual(dispatcher.wait_for_build(
                    self.BUILD_ID, "token", step_name=dispatcher.TRAIN_STEP, timeout_minutes=1
                ), 0 if status == "finished" else 1)

    def test_skips_untrusted_log_url(self):
        other_build = self.LOG_URL.replace(self.BUILD_ID, "0" * 24)
        for url in ("https://example.org/logs/1", other_build):
            with self.subTest(url=url), patch.object(
                dispatcher, "_api_get", return_value=self.terminal_build("finished", log_url=url)
            ), patch.object(dispatcher.urllib.request, "build_opener") as opener, redirect_stdout(io.StringIO()):
                self.assertEqual(dispatcher.wait_for_build(
                    self.BUILD_ID, "token", step_name=dispatcher.TRAIN_STEP, timeout_minutes=1
                ), 0)
                opener.assert_not_called()

    def test_timeout_fails_the_dispatch_even_when_codemagic_is_still_queued(self):
        with (
            patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": "token"}),
            patch.object(dispatcher, "_api_post", return_value={"buildId": self.BUILD_ID}),
            patch.object(dispatcher, "_api_get", return_value={"build": {"status": "queued"}}),
            patch.object(dispatcher.time, "monotonic", side_effect=[0, 0, 7199, 7200]),
            patch.object(dispatcher.time, "sleep") as sleep,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(dispatcher.main(self.ARGS), 1)
        sleep.assert_called_once_with(1)


if __name__ == "__main__":
    unittest.main()
