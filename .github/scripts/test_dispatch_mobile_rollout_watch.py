#!/usr/bin/env python3
"""Offline tests for the decoupled intraday rollout-advance dispatcher."""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dispatch_mobile_rollout_watch as dispatcher  # noqa: E402


class AdvanceDispatchTests(unittest.TestCase):
    def test_payload_targets_the_advance_workflow_with_its_mode_flag_set(self):
        payload = dispatcher.build_payload("app-1", dry_run=False)
        self.assertEqual(payload["workflowId"], "mobile-rollout-advance")
        self.assertEqual(payload["branch"], "main")
        self.assertEqual(
            payload["environment"]["variables"],
            {"TRAIN_ADVANCE_ROLLOUTS": "true", "TRAIN_DRY_RUN": "false"},
        )
        self.assertEqual(
            dispatcher.build_payload("app-1", dry_run=True)["environment"]["variables"]["TRAIN_DRY_RUN"],
            "true",
        )
        with self.assertRaises(dispatcher.DispatchError):
            dispatcher.build_payload("", dry_run=False)

    def test_scoped_platform_sets_train_platform_and_skips_peer(self):
        for selected, excluded in (("ios", "android"), ("android", "ios")):
            with self.subTest(selected=selected):
                variables = dispatcher.build_payload("app-1", dry_run=False, platform=selected)["environment"][
                    "variables"
                ]
                self.assertEqual(
                    variables,
                    {
                        "TRAIN_ADVANCE_ROLLOUTS": "true",
                        "TRAIN_DRY_RUN": "false",
                        "TRAIN_PLATFORM": selected,
                        f"TRAIN_PIN_{excluded.upper()}": "skip",
                    },
                )

    def test_ios_canary_pin_and_canary_only_flag_travel_when_supplied(self):
        variables = dispatcher.build_payload(
            "app-1", dry_run=False, platform="ios", ios_pin="1.0.605/1695", canary_only=True
        )["environment"]["variables"]
        self.assertEqual(variables["TRAIN_IOS_CANARY_PIN"], "1.0.605/1695")
        self.assertEqual(variables["TRAIN_IOS_CANARY_ONLY"], "true")
        with self.assertRaises(dispatcher.DispatchError):
            dispatcher.build_payload("app-1", dry_run=False, ios_pin="bad")

    def test_dispatch_requires_a_build_id(self):
        with patch.object(dispatcher, "_api_post", return_value={"buildId": "b-9"}) as post:
            self.assertEqual(dispatcher.dispatch("app-1", "token", dry_run=False), "b-9")
        self.assertEqual(post.call_args.args[0], dispatcher.BUILDS_API)
        self.assertEqual(post.call_args.args[2]["workflowId"], "mobile-rollout-advance")
        with patch.object(dispatcher, "_api_post", return_value={}):
            with self.assertRaisesRegex(dispatcher.DispatchError, "buildId"):
                dispatcher.dispatch("app-1", "token", dry_run=False)

    def test_override_and_direct_main_dispatch_without_26h_freeze(self):
        self.assertNotIn(
            "TRAIN_CAPTURE_HEALTH_OVERRIDE",
            dispatcher.build_payload("app-1", dry_run=False, capture_health_override="  ")["environment"]["variables"],
        )
        with patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": "t"}), patch.object(
            dispatcher, "_api_post", return_value={"buildId": "b-1"}
        ) as post:
            self.assertEqual(
                dispatcher.main(
                    ["--app-id", "app-1", "--platform", "android", "--capture-health-override", "why"]
                ),
                0,
            )
        variables = post.call_args.args[2]["environment"]["variables"]
        self.assertEqual(variables["TRAIN_PLATFORM"], "android")
        self.assertEqual(variables["TRAIN_PIN_IOS"], "skip")
        self.assertEqual(variables["TRAIN_CAPTURE_HEALTH_OVERRIDE"], "why")

    def test_main_fails_without_a_token_and_before_any_codemagic_request(self):
        with patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": ""}), patch.object(dispatcher, "_api_post") as post:
            self.assertEqual(dispatcher.main(["--app-id", "app-1"]), 1)
        post.assert_not_called()

    def test_best_effort_ios_canary_pin_recovery_never_freezes_watch(self):
        with patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": "t"}), patch.object(
            dispatcher, "latest_ios_canary_pin", return_value="1.0.605/1695"
        ), patch.object(dispatcher, "_api_post", return_value={"buildId": "b-2"}) as post:
            self.assertEqual(dispatcher.main(["--app-id", "app-1"]), 0)
        self.assertEqual(post.call_args.args[2]["environment"]["variables"]["TRAIN_IOS_CANARY_PIN"], "1.0.605/1695")
        # GitHub lookup error falls back to empty pin without blocking dispatch
        with patch.object(dispatcher.subprocess, "run", side_effect=OSError("gh down")):
            self.assertEqual(dispatcher.latest_ios_canary_pin(), "")


if __name__ == "__main__":
    unittest.main()
