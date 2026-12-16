#!/usr/bin/env python3
"""Tests for hermetic mobile store-result parsing and version selection."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).with_name("mobile_store_version.py")
SPEC = importlib.util.spec_from_file_location("mobile_store_version", SCRIPT)
assert SPEC and SPEC.loader
store = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = store
SPEC.loader.exec_module(store)


def snapshots(
    *,
    tf: store.StoreSnapshot,
    app: store.StoreSnapshot,
    play: store.StoreSnapshot,
    play_bundles: store.StoreSnapshot | None = None,
) -> dict[str, store.StoreSnapshot]:
    return {
        "testflight": tf,
        "app_store": app,
        "play": play,
        "play_production": store.StoreSnapshot.empty("play_production"),
        "play_bundles": play_bundles if play_bundles is not None else store.StoreSnapshot.empty("play_bundles"),
    }


def shorebird_releases(*versions: str) -> str:
    return json.dumps(
        {
            "status": "success",
            "data": {"releases": [{"id": i, "app_id": "app", "version": v, "platforms": {}} for i, v in enumerate(versions)]},
            "meta": {"version": "1.6.156", "command": "releases list"},
        }
    )


class MobileStoreVersionTests(unittest.TestCase):
    def run_main(self, platform: str, payload: dict, switches: dict[str, str]) -> dict:
        with patch.dict(os.environ, switches, clear=True), patch("sys.stdin", io.StringIO(json.dumps(payload))):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                store.main(["--platform", platform, "--pubspec-version", "1.0.0+1", "--input", "-"])
        return json.loads(out.getvalue())

    def ios_payload(self, **extra: dict) -> dict:
        return {
            "testflight": {"stdout": '{"version":"1.0.612","buildNumber":1780}'},
            "app_store": {"stdout": '{"version":"1.0.610","buildNumber":1772}'},
            **extra,
        }

    def test_shorebird_releases_parse(self) -> None:
        self.assertEqual(store.parse_shorebird_releases_output(shorebird_releases()).status, "empty")
        snapshot = store.parse_shorebird_releases_output(shorebird_releases("1.0.612+1789", "1.0.611+1777"))
        self.assertEqual((snapshot.status, snapshot.build_number), ("available", 1789))

    def test_shorebird_releases_fail_closed(self) -> None:
        bad = [
            "",
            "not json",
            "[]",
            json.dumps({"status": "error", "message": "unauthorized"}),
            json.dumps({"status": "success", "data": {}}),
            json.dumps({"status": "success", "data": {"releases": {}}}),
            shorebird_releases("1.0.612"),
            shorebird_releases("1.0.612+0"),
            shorebird_releases("1.0.612+abc"),
            shorebird_releases(f"1.0.612+{store.MAX_BUILD_NUMBER + 1}"),
            json.dumps({"status": "success", "data": {"releases": [{"version": 5}]}}),
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(store.StoreLookupError):
                store.parse_shorebird_releases_output(raw)
        with self.assertRaisesRegex(store.StoreLookupError, "failed"):
            store.parse_shorebird_releases_output(shorebird_releases(), returncode=1)

    def test_registered_shorebird_release_advances_the_store_floor(self) -> None:
        # A failed TestFlight upload left 1.0.612+1782 registered in Shorebird.
        payload = self.ios_payload(shorebird={"stdout": shorebird_releases("1.0.612+1782", "1.0.612+1781")})
        plan = self.run_main("ios", payload, {"OMI_SHOREBIRD_IOS": "true"})
        self.assertEqual((plan["version"], plan["build_number"]), ("1.0.612", 1784))
        payload["shorebird"] = {"stdout": shorebird_releases("1.0.612+1783")}
        self.assertEqual(self.run_main("ios", payload, {"OMI_SHOREBIRD_IOS": "true"})["build_number"], 1784)
        android = {
            "testflight": {"stdout": '{"version":"1.0.612","buildNumber":1780}'},
            "app_store": {"stdout": '{"version":"1.0.610","buildNumber":1772}'},
            "play": {"stdout": "1779"},
            "play_bundles": {"stdout": "[]"},
            "play_production": {"stdout": '{"track":"production","releases":[]}'},
            "shorebird": {"stdout": shorebird_releases("1.0.612+1783")},
        }
        self.assertEqual(self.run_main("android", android, {"OMI_SHOREBIRD_ANDROID": "true"})["build_number"], 1785)
        # Below the store floor, Shorebird history changes nothing.
        payload["shorebird"] = {"stdout": shorebird_releases("1.0.600+1700")}
        self.assertEqual(self.run_main("ios", payload, {"OMI_SHOREBIRD_IOS": "true"})["build_number"], 1782)
        payload["shorebird"] = {"stdout": shorebird_releases()}
        self.assertEqual(self.run_main("ios", payload, {"OMI_SHOREBIRD_IOS": "true"})["build_number"], 1782)

    def test_shorebird_floor_seeds_empty_store_history(self) -> None:
        payload = {
            "testflight": {"stdout": ""},
            "app_store": {"stdout": ""},
            "shorebird": {"stdout": shorebird_releases("1.0.612+9")},
        }
        plan = self.run_main("ios", payload, {"OMI_SHOREBIRD_IOS": "true"})
        self.assertEqual((plan["version"], plan["build_number"]), ("1.0.0", 10))

    def test_shorebird_lookup_is_required_only_when_enabled(self) -> None:
        for shorebird in (None, {"stdout": "oops"}, {"stdout": shorebird_releases(), "exit_code": 1}):
            payload = self.ios_payload() if shorebird is None else self.ios_payload(shorebird=shorebird)
            with self.subTest(shorebird=shorebird):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    self.run_main("ios", payload, {"OMI_SHOREBIRD_IOS": "true"})
                # Disabled: the store-only contract ignores any Shorebird input.
                self.assertEqual(self.run_main("ios", payload, {"OMI_SHOREBIRD_IOS": "false"})["build_number"], 1781)

    def test_automatic_shorebird_builds_cannot_share_a_release_across_platforms(self) -> None:
        # Both stores shipped 1.0.611+1776 from different commits.
        def allocate(platform: str, floor: int, switches: dict[str, str]) -> tuple[str, int]:
            payload = {
                "testflight": {"stdout": json.dumps({"version": "1.0.611", "buildNumber": floor})},
                "app_store": {"stdout": '{"version":"1.0.610","buildNumber":1772}'},
                "play": {"stdout": str(floor)},
                "play_bundles": {"stdout": "[]"},
                "play_production": {"stdout": '{"track":"production","releases":[]}'},
                "shorebird": {"stdout": shorebird_releases()},
            }
            with patch.dict(os.environ, switches, clear=True), patch("sys.stdin", io.StringIO(json.dumps(payload))):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    store.main(["--platform", platform, "--pubspec-version", "1.0.0+1", "--input", "-"])
            plan = json.loads(out.getvalue())
            return plan["version"], plan["build_number"]

        both = {"OMI_SHOREBIRD_IOS": "true", "OMI_SHOREBIRD_ANDROID": "true"}
        self.assertEqual(allocate("ios", 1775, both), ("1.0.611", 1776))
        self.assertEqual(allocate("android", 1775, both), ("1.0.611", 1777))
        self.assertEqual(allocate("ios", 1776, both), ("1.0.611", 1778))
        self.assertEqual(allocate("android", 1776, both), ("1.0.611", 1777))
        self.assertEqual(allocate("android", 1775, {"OMI_SHOREBIRD_IOS": "true"}), ("1.0.611", 1776))
        self.assertEqual(allocate("ios", 1776, {"OMI_SHOREBIRD_IOS": "false"}), ("1.0.611", 1777))

    def test_shorebird_build_number_never_wraps(self) -> None:
        maximum = store.MAX_BUILD_NUMBER
        self.assertEqual(store.shorebird_plan(store.ReleasePlan("ios", "1.0.611", maximum)).build_number, maximum)
        with self.assertRaises(store.StoreLookupError):
            store.shorebird_plan(store.ReleasePlan("android", "1.0.611", maximum))

    def test_blank_successful_reads_are_empty_history(self) -> None:
        self.assertEqual(store.parse_app_store_output("", provider="testflight").status, "empty")
        self.assertEqual(store.parse_play_output("\n").status, "empty")

    def test_failed_reads_are_errors_not_empty_history(self) -> None:
        with self.assertRaisesRegex(store.StoreLookupError, "failed"):
            store.parse_app_store_output("", provider="testflight", returncode=1)
        with self.assertRaisesRegex(store.StoreLookupError, "failed"):
            store.parse_play_output("", returncode=1)
        with self.assertRaisesRegex(store.StoreLookupError, "failed"):
            store.parse_play_bundles_output("[]", returncode=1)

    def test_valid_app_store_and_play_values_parse(self) -> None:
        tf = store.parse_app_store_output(
            '{"version":"1.2.3","buildNumber":"456","buildId":"codemagic-build-123"}',
            provider="testflight",
        )
        play = store.parse_play_output("789\n")
        self.assertEqual((tf.version, tf.build_number), ("1.2.3", 456))
        self.assertEqual(play.build_number, 789)

        app_store = store.parse_app_store_output(
            '{"version":"2.0.0","buildNumber":789,"buildId":"asc-build-456"}',
            provider="app_store",
        )
        self.assertEqual((app_store.version, app_store.build_number), ("2.0.0", 789))

    def test_play_bundle_list_takes_the_highest_uploaded_version_code(self) -> None:
        self.assertEqual(store.parse_play_bundles_output("[]").status, "empty")
        bundles = store.parse_play_bundles_output(
            '[{"versionCode": "1526", "sha1": "a", "sha256": "b"}, {"versionCode": 1527, "sha1": "c", "sha256": "d"}]'
        )
        self.assertEqual((bundles.status, bundles.build_number), ("available", 1527))

    def test_play_bundle_list_blank_and_null_fail_closed(self) -> None:
        # A successful bundles list --json always prints a JSON array, so
        # blank output and null cannot be trusted as empty history.
        for raw in ("", "\n", "null"):
            with self.subTest(raw=raw):
                with self.assertRaises(store.StoreLookupError):
                    store.parse_play_bundles_output(raw)

    def test_malformed_or_zero_store_values_fail_closed(self) -> None:
        cases = (
            lambda: store.parse_app_store_output('{"version":"1.2","buildNumber":"456"}', provider="app_store"),
            lambda: store.parse_app_store_output('{"version":"1.2.3","buildNumber":"0"}', provider="app_store"),
            lambda: store.parse_app_store_output('{"version":"1.2.3","buildNumber":0}', provider="app_store"),
            lambda: store.parse_app_store_output('{"version":"1.2.3","buildNumber":-1}', provider="app_store"),
            lambda: store.parse_play_output("-1"),
            lambda: store.parse_play_output("9" * 100),
            lambda: store.parse_play_bundles_output('[{"versionCode": "0"}]'),
            lambda: store.parse_play_bundles_output('[{"sha1": "a", "sha256": "b"}]'),
            lambda: store.parse_play_bundles_output('[{"versionCode": "1", "unknown": true}]'),
            lambda: store.parse_play_bundles_output('{"versionCode": 1}'),
            lambda: store.parse_play_bundles_output("not json"),
        )
        for case in cases:
            with self.subTest():
                with self.assertRaises(store.StoreLookupError):
                    case()

    def test_empty_history_seeds_from_pubspec_without_zero(self) -> None:
        empty = snapshots(
            tf=store.StoreSnapshot.empty("testflight"),
            app=store.StoreSnapshot.empty("app_store"),
            play=store.StoreSnapshot.empty("play"),
        )
        plan = store.resolve_next_release("android", "1.2.3+456", empty)
        self.assertEqual((plan.version, plan.build_number), ("1.2.3", 456))

    def test_ios_does_not_require_an_android_store_read(self) -> None:
        empty = {"testflight": store.StoreSnapshot.empty("testflight"), "app_store": store.StoreSnapshot.empty("app_store")}
        plan = store.resolve_next_release("ios", "1.2.3+456", empty)
        self.assertEqual((plan.version, plan.build_number), ("1.2.3", 456))

    def test_available_history_bumps_above_every_store(self) -> None:
        values = snapshots(
            tf=store.StoreSnapshot.available("testflight", "1.2.3", 456),
            app=store.StoreSnapshot.available("app_store", "1.2.2", 460),
            play=store.StoreSnapshot.available("play", None, 999),
        )
        plan = store.resolve_next_release("android", "1.0.0+1", values)
        self.assertEqual((plan.version, plan.build_number), ("1.2.3", 1000))

    def test_store_history_is_authoritative_over_a_higher_pubspec_build(self) -> None:
        values = snapshots(
            tf=store.StoreSnapshot.available("testflight", "1.2.3", 900),
            app=store.StoreSnapshot.available("app_store", "1.2.3", 900),
            play=store.StoreSnapshot.available("play", None, 900),
        )
        plan = store.resolve_next_release("android", "1.2.3+992", values)
        self.assertEqual(plan.build_number, 901)

    def test_off_track_play_bundle_advances_build_above_every_track(self) -> None:
        # A rejected Play release leaves its uploaded bundle on no track: the
        # track read still says 1526 while the bundle list sees 1527, and the
        # next build must clear the burned code.
        values = snapshots(
            tf=store.StoreSnapshot.available("testflight", "1.2.3", 456),
            app=store.StoreSnapshot.available("app_store", "1.2.2", 460),
            play=store.StoreSnapshot.available("play", None, 1526),
            play_bundles=store.parse_play_bundles_output('[{"versionCode": "1527", "sha1": "a", "sha256": "b"}]'),
        )
        plan = store.resolve_next_release("android", "1.0.0+1", values)
        self.assertEqual((plan.version, plan.build_number), ("1.2.3", 1528))

    def test_play_hotfix_does_not_wait_for_apple_to_catch_up(self) -> None:
        values = snapshots(
            tf=store.StoreSnapshot.available("testflight", "1.0.611", 1779),
            app=store.StoreSnapshot.available("app_store", "1.0.610", 1772),
            play=store.StoreSnapshot.available("play", None, 1782),
        )
        for live, expected in (("1.0.609", "1.0.611"), ("1.0.611", "1.0.612"), ("1.0.612", "1.0.613")):
            with self.subTest(live=live):
                values["play_production"] = store.parse_play_production_output(json.dumps({
                    "track": "production",
                    "releases": [{"name": f"1776 ({live})", "versionCodes": ["1776"], "status": "completed"}],
                }))
                plan = store.resolve_next_release("android", "1.0.543+992", values)
                self.assertEqual((plan.version, plan.build_number), (expected, 1783))

    def test_play_floor_includes_halted_releases_and_ignores_drafts(self) -> None:
        production = store.parse_play_production_output(json.dumps({
            "track": "production",
            "releases": [
                {"name": "1.0.10 (gate 2026-12-01-0900)", "versionCodes": ["90"], "status": "inProgress"},
                {"name": "1.0.9", "versionCodes": ["89"], "status": "completed"},
                {"name": "1.0.12", "versionCodes": ["92"], "status": "draft"},
                {"name": "1.0.11", "versionCodes": ["91"], "status": "halted"},
            ],
        }))
        self.assertEqual((production.version, production.build_number), ("1.0.11", 91))

    def test_android_replacement_clears_halted_version_even_with_newer_internal_code(self) -> None:
        values = snapshots(
            tf=store.StoreSnapshot.available("testflight", "1.0.613", 1808),
            app=store.StoreSnapshot.available("app_store", "1.0.612", 1792),
            play=store.StoreSnapshot.available("play", None, 1811),
        )
        values["play_production"] = store.parse_play_production_output(json.dumps({
            "track": "production",
            "releases": [
                {"name": "1.0.611", "versionCodes": ["1776"], "status": "completed"},
                {"name": "1.0.613 (g:6b221d2a,n:-) (daily rollout)", "versionCodes": ["1795"], "status": "halted"},
            ],
        }))
        plan = store.shorebird_plan(store.resolve_next_release("android", "1.0.543+992", values))
        self.assertEqual((plan.version, plan.build_number), ("1.0.614", 1813))

    def test_play_production_lookup_fails_closed_except_empty_track(self) -> None:
        track = '{"track":"production"}'
        self.assertEqual(store.parse_play_production_output(track).status, "empty")
        with self.assertRaises(store.StoreLookupError):
            store.parse_play_production_output(track, returncode=1)
        for raw in ("", "null", "[]", '{"track":"internal"}', '{"track":"production","releases":null}'):
            with self.subTest(raw=raw), self.assertRaises(store.StoreLookupError):
                store.parse_play_production_output(raw)
        for bad in (None, {}, {"status": "unknown"}, {"status": "completed"},
                    {"name": "hotfix", "status": "inProgress", "versionCodes": ["123"]},
                    {"name": "1.0.1", "status": "completed", "versionCodes": ["0"]}):
            with self.subTest(release=bad), self.assertRaises(store.StoreLookupError):
                store.parse_play_production_output(json.dumps({"track": "production", "releases": [bad]}))

    def test_failed_play_bundles_read_exits_nonzero(self) -> None:
        payload = json.dumps(
            {
                "testflight": {"stdout": '{"version":"1.2.3","buildNumber":"456"}', "exit_code": 0},
                "app_store": {"stdout": '{"version":"1.2.2","buildNumber":"460"}', "exit_code": 0},
                "play": {"stdout": "1526", "exit_code": 0},
                "play_bundles": {"stdout": "", "exit_code": 1},
            }
        )
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
            handle.write(payload)
            input_path = handle.name
        try:
            with self.assertRaises(SystemExit) as raised:
                store.main(
                    ["--platform", "android", "--pubspec-version", "1.2.3+456", "--input", input_path]
                )
            self.assertNotEqual(raised.exception.code, 0)
        finally:
            os.unlink(input_path)

    def test_store_snapshot_set_must_be_complete(self) -> None:
        with self.assertRaises(store.StoreLookupError):
            store.resolve_next_release("ios", "1.2.3+1", {})
        with self.assertRaises(store.StoreLookupError):
            store.resolve_next_release(
                "android",
                "1.2.3+1",
                {
                    "testflight": store.StoreSnapshot.empty("testflight"),
                    "app_store": store.StoreSnapshot.empty("app_store"),
                    "play": store.StoreSnapshot.empty("play"),
                },
            )


if __name__ == "__main__":
    unittest.main()
