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
        ) as post, patch.object(dispatcher, "wait_for_build", return_value=0) as wait:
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
        wait.assert_called_once_with("b-1", "t", step_name=dispatcher.WATCH_STEP, timeout_minutes=120)

    def test_main_fails_without_a_token_and_before_any_codemagic_request(self):
        with patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": ""}), patch.object(dispatcher, "_api_post") as post:
            self.assertEqual(dispatcher.main(["--app-id", "app-1"]), 1)
        post.assert_not_called()

    def test_default_watch_reports_failure_and_injects_no_canary_pin(self):
        with patch.dict(os.environ, {"CODEMAGIC_API_TOKEN": "t"}), patch.object(
            dispatcher, "_api_post", return_value={"buildId": "b-2"}
        ) as post, patch.object(dispatcher, "wait_for_build", return_value=1):
            self.assertEqual(dispatcher.main(["--app-id", "app-1"]), 1)
        self.assertNotIn("TRAIN_IOS_CANARY_PIN", post.call_args.args[2]["environment"]["variables"])


if __name__ == "__main__":
    unittest.main()
