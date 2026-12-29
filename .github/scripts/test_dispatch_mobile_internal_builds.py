#!/usr/bin/env python3
"""Tests for the mobile internal build dispatch decision."""

import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import zipfile
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "dispatch_mobile_internal_builds",
    pathlib.Path(__file__).with_name("dispatch_mobile_internal_builds.py"),
)
assert SPEC and SPEC.loader
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

INSTANT = {"mdmohsin7"}
MOBILE_DISTRIBUTION_SCHEMA = "omi-mobile-distribution/v1"


def decide(event, *, actor="someone", authors=(), pending=False, instant=INSTANT):
    return mod.decide_dispatch(
        event=event,
        actor=actor,
        commit_authors=authors,
        instant_actors=instant,
        has_pending_app_commits=pending,
    )


class TestPushEvent(unittest.TestCase):
    def test_an_allowlisted_pusher_builds_immediately(self):
        should, reason = decide("push", actor="mdmohsin7")
        self.assertTrue(should)
        self.assertEqual(reason, "instant-actor")

    def test_matching_is_case_insensitive(self):
        self.assertTrue(decide("push", actor="MDMohsin7")[0])

    def test_an_allowlisted_commit_author_builds_immediately(self):
        # Someone else merged the change, but it is still their commit.
        self.assertTrue(decide("push", actor="other-dev", authors=["mdmohsin7"])[0])

    def test_everyone_else_waits_for_the_batch(self):
        should, reason = decide("push", actor="other-dev", authors=["other-dev"])
        self.assertFalse(should)
        self.assertIn("batched", reason)

    def test_an_empty_allowlist_batches_everyone(self):
        self.assertFalse(decide("push", actor="mdmohsin7", instant=set())[0])


class TestScheduleEvent(unittest.TestCase):
    def test_builds_when_app_changed_since_the_last_build(self):
        should, reason = decide("schedule", pending=True)
        self.assertTrue(should)
        self.assertIn("app changes", reason)

    def test_skips_when_nothing_changed(self):
        should, reason = decide("schedule", pending=False)
        self.assertFalse(should)
        self.assertIn("no app changes", reason)

    def test_the_allowlist_does_not_apply_to_the_batch(self):
        # The batch is decided by pending work, never by who happens to be the actor.
        self.assertFalse(decide("schedule", actor="mdmohsin7", pending=False)[0])


class TestManualAndUnknown(unittest.TestCase):
    def test_manual_always_dispatches(self):
        should, reason = decide("workflow_dispatch", actor="anyone")
        self.assertTrue(should)
        self.assertEqual(reason, "manual")

    def test_an_unknown_event_never_dispatches(self):
        self.assertFalse(decide("pull_request")[0])


class TestActorParsing(unittest.TestCase):
    def test_parses_and_normalizes_a_comma_list(self):
        self.assertEqual(mod.normalized_actors(" MDMohsin7 , someone "), {"mdmohsin7", "someone"})

    def test_empty_input_is_an_empty_set(self):
        self.assertEqual(mod.normalized_actors(None), set())
        self.assertEqual(mod.normalized_actors(" , "), set())


IOS_SHA = "a" * 40
ANDROID_SHA = "b" * 40


def built(
    created,
    sha=IOS_SHA,
    status="finished",
    *,
    platform="ios",
    outcome="distributed",
    verification="verified",
    evidence=True,
):
    build = {"createdAt": created, "commit": sha, "status": status}
    if evidence:
        build["distribution_evidence"] = {
            "schema": MOBILE_DISTRIBUTION_SCHEMA,
            "platform": platform,
            "source_sha": sha,
            "outcome": outcome,
            "verification": verification,
        }
    return build


class TestNewestBuiltSha(unittest.TestCase):
    def test_picks_the_newest_build_regardless_of_list_order(self):
        builds = [built("2026-08-01T09:00:00Z", IOS_SHA), built("2026-08-02T09:00:00Z", "c" * 40)]
        self.assertEqual(mod.newest_built_sha(builds), "c" * 40)
        self.assertEqual(mod.newest_built_sha(list(reversed(builds))), "c" * 40)

    def test_reads_a_nested_commit_object(self):
        self.assertEqual(
            mod.newest_built_sha(
                [
                    {
                        "createdAt": "x",
                        "status": "finished",
                        "commit": {"hash": "d" * 40},
                        "distribution_evidence": {
                            "schema": MOBILE_DISTRIBUTION_SCHEMA,
                            "platform": "ios",
                            "source_sha": "d" * 40,
                            "outcome": "distributed",
                            "verification": "verified",
                        },
                    }
                ]
            ), "d" * 40
        )

    def test_ignores_provider_label_before_valid_source_sha(self):
        sha = "d" * 40
        build = {
            "createdAt": "x",
            "status": "finished",
            "commit": "main",
            "commitHash": sha,
            "distribution_evidence": {
                "schema": MOBILE_DISTRIBUTION_SCHEMA,
                "platform": "ios",
                "source_sha": sha,
                "outcome": "distributed",
                "verification": "verified",
            },
        }
        self.assertEqual(mod.build_sha(build), sha)

    def test_ignores_builds_with_no_commit(self):
        builds = [{"createdAt": "2026-08-03T09:00:00Z", "status": "finished"}, built("2026-08-01T09:00:00Z", "e" * 40)]
        self.assertEqual(mod.newest_built_sha(builds), "e" * 40)

    def test_no_builds_means_no_baseline(self):
        self.assertIsNone(mod.newest_built_sha([]))

    def test_a_failed_build_does_not_become_the_baseline(self):
        # Otherwise a broken merge sits unbuilt until some later app commit happens along.
        builds = [built("2026-08-01T09:00:00Z", "f" * 40), built("2026-08-02T09:00:00Z", "1" * 40, "failed")]
        self.assertEqual(mod.newest_built_sha(builds), "f" * 40)

    def test_a_finished_build_with_a_failed_store_task_does_not_become_the_baseline(self):
        builds = [
            built("2026-08-01T09:00:00Z", "f" * 40),
            built(
                "2026-08-02T09:00:00Z",
                "1" * 40,
                outcome="failed",
                verification="unknown",
            ),
        ]
        self.assertEqual(mod.newest_built_sha(builds), "f" * 40)

    def test_cancelled_and_in_progress_builds_do_not_become_the_baseline(self):
        for status in ("canceled", "cancelled", "timeout", "building", "queued", ""):
            with self.subTest(status=status):
                self.assertIsNone(mod.newest_built_sha([built("2026-08-02T09:00:00Z", "2" * 40, status)]))

    def test_a_skipped_build_is_a_baseline(self):
        # Codemagic looked and decided there was nothing to build; that commit is settled.
        self.assertEqual(
            mod.newest_built_sha(
                [built("2026-08-02T09:00:00Z", "3" * 40, "skipped", outcome="no-op", verification="not_applicable")]
            ),
            "3" * 40,
        )

    def test_status_matching_is_case_insensitive(self):
        self.assertEqual(mod.newest_built_sha([built("2026-08-02T09:00:00Z", "4" * 40, "Finished")]), "4" * 40)

    def test_missing_distribution_evidence_does_not_become_a_baseline(self):
        self.assertIsNone(mod.newest_built_sha([built("x", "5" * 40, evidence=False)]))

    def test_malformed_distribution_evidence_does_not_become_a_baseline(self):
        build = built("x", "5" * 40)
        build["distribution_evidence"]["unexpected"] = "unknown"
        self.assertIsNone(mod.newest_built_sha([build]))

    def test_ios_and_android_baselines_are_independent(self):
        builds = [built("x", ANDROID_SHA, platform="android")]
        self.assertIsNone(mod.newest_built_sha(builds, platform="ios"))
        self.assertEqual(mod.newest_built_sha(builds, platform="android"), ANDROID_SHA)

    def test_mismatched_distribution_source_does_not_become_a_baseline(self):
        build = built("x", "6" * 40)
        build["distribution_evidence"]["source_sha"] = "7" * 40
        self.assertIsNone(mod.newest_built_sha([build]))

    def test_last_built_adapts_codemagic_build_detail(self):
        build_id = "build-1"
        detail = {
            "build": {
                "status": "finished",
                "commit": {"hash": IOS_SHA},
                "buildActions": [{"type": "publishing", "status": "success"}],
            }
        }
        with patch.object(mod, "_api_get", side_effect=[{"builds": [{"_id": build_id}]}, detail]):
            self.assertEqual(mod.build_sha(mod.last_built("app", "android-internal-auto", "token", platform="android")), IOS_SHA)

    def test_last_built_does_not_adapt_failed_ios_store_task(self):
        detail = {
            "build": {
                "status": "finished",
                "commit": {"hash": IOS_SHA},
                "buildActions": [{"type": "publishing", "status": "success"}],
                "appStoreConnectTasks": [{"status": "failed"}],
            }
        }
        with patch.object(mod, "_api_get", side_effect=[{"builds": [{"_id": "build-1"}]}, detail]):
            self.assertIsNone(mod.last_built("app", "ios-internal-auto", "token", platform="ios"))

    def test_malformed_ios_store_task_does_not_block_android_baseline(self):
        detail = {
            "build": {
                "status": "finished",
                "commit": {"hash": ANDROID_SHA},
                "buildActions": [{"type": "publishing", "status": "success"}],
                "appStoreConnectTasks": [None],
            }
        }
        with patch.object(
            mod,
            "_api_get",
            side_effect=[
                {"builds": [{"_id": "ios-build"}]},
                detail,
                {"builds": [{"_id": "android-build"}]},
                detail,
            ],
        ):
            self.assertIsNone(mod.last_built("app", "ios-internal-auto", "token", platform="ios"))
            self.assertEqual(
                mod.build_sha(mod.last_built("app", "android-internal-auto", "token", platform="android")),
                ANDROID_SHA,
            )


class TestCodemagicReceipts(unittest.TestCase):
    def setUp(self):
        self.time = "2026-12-15T09:00:00Z"
        self.pin = "c" * 40
        self.variables = {"OMI_RELEASE_SOURCE_SHA": self.pin, "OMI_RELEASE_PLATFORM": "ios"}
        self.verify = {"name": "Verify dispatcher source pin", "status": "success"}
        self.publish = {"name": "Publishing", "type": "publishing", "status": "success",
                        "subactions": [], "finishedAt": self.time}
        self.task = {"name": "App Store Connect distribution", "status": "finished", "buildId": "id",
                     "finishedAt": self.time, "errorMessage": None}
        self.build = {
            "_id": "id", "appId": "app", "branch": "main", "createdAt": self.time, "status": "finished",
            "commit": {"hash": IOS_SHA}, "dynamicConfig": {"environment": {"variables": self.variables}},
            "buildActions": [self.verify, self.publish], "appStoreConnectTasks": [self.task],
        }

    def baseline(self, *rows, platform="ios"):
        with patch.object(mod, "_api_get", return_value={"builds": list(rows)}):
            return mod.last_built("app", platform + "-internal-auto", "token", platform=platform)

    def test_only_checkout_pin_counts_when_clone_was_newer(self):
        older = dict(self.build, createdAt="2026-12-14", dynamicConfig=None, buildActions=[self.publish])
        failed = dict(self.build, createdAt="2026-12-16", appStoreConnectTasks=[dict(self.task, status="failed")])
        selected = self.baseline(older, failed, self.build)
        self.assertEqual(mod.build_sha(selected), self.pin)
        self.assertEqual(selected["distribution_evidence"]["source_sha"], self.pin)
        self.assertEqual(mod.build_sha(self.build), IOS_SHA)

    def test_invalid_asc_tasks_stay_pending(self):
        for change in ({"status": "failed"}, {"errorMessage": "failed"}, {"finishedAt": None}, {"finishedAt": "invalid"},
                       {"buildId": "other"}, {"subactions": [{"status": "failed"}]}):
            with self.subTest(change=change):
                self.assertIsNone(self.baseline(dict(self.build, appStoreConnectTasks=[dict(self.task, **change)])))
        del self.task["errorMessage"]
        self.assertIsNone(self.baseline(self.build))

    def test_wrong_source_cannot_advance_baseline(self):
        for change in ({"branch": "release/backport"}, {"appId": "other"}, {"fileWorkflowId": "other"},
                       {"dynamicConfig": None}, {"buildActions": [self.publish]}):
            with self.subTest(change=change):
                self.assertIsNone(self.baseline(dict(self.build, **change)))
        for row, change in [(self.variables, {"OMI_RELEASE_PLATFORM": "android"}),
                            (self.variables, {"OMI_RELEASE_SOURCE_SHA": "bad"}),
                            (self.verify, {"status": "failed"}), (self.publish, {"finishedAt": ""})]:
            with self.subTest(change=change), patch.dict(row, change):
                self.assertIsNone(self.baseline(self.build))

    def bundle(self, mode="normal", track="internal"):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            receipt = {"schema": "omi-play-internal-publish/v1", "mode": mode, "track": track}
            archive.writestr(f"build/play-internal-publish/play-internal-publish-{mode}.json", json.dumps(receipt))
        raw = data.getvalue()
        uuid = "12345678-1234-1234-1234-123456789012"
        self.artifact = {"type": "bundle", "size": len(raw), "name": "Omi_4628_artifacts.zip",
                         "url": f"https://api.codemagic.io/artifacts/{uuid}/{uuid}/Omi_4628_artifacts.zip"}
        self.variables["OMI_RELEASE_PLATFORM"] = "android"
        self.build["artefacts"] = [self.artifact]
        self.build["buildActions"] = [self.verify, self.publish, {
            "name": "Publish to Google Play internal (self-healing review mode)", "status": "success",
            "subactions": [{"status": "success"}],
        }]
        return raw

    def test_android_mode_requires_valid_receipt(self):
        for mode in ("normal", "held"):
            raw = self.bundle(mode)
            with patch.object(mod.urllib.request, "urlopen", return_value=io.BytesIO(raw)) as fetch:
                selected = self.baseline(self.build, platform="android")
                self.assertEqual(selected["play_review_mode"], mode)
                self.assertEqual(mod.build_sha(selected), self.pin)
                self.assertNotIn("X-auth-token", fetch.call_args.args[0].headers)

    def test_invalid_bundle_keeps_android_pending(self):
        raw = self.bundle(track="production")
        for data in (raw, raw[:-1], bytes(len(raw))):
            with patch.object(mod.urllib.request, "urlopen", return_value=io.BytesIO(data)):
                self.assertIsNone(self.baseline(self.build, platform="android"))
        with patch.object(mod.urllib.request, "urlopen", side_effect=TimeoutError):
            self.assertIsNone(self.baseline(self.build, platform="android"))

    def test_do_not_download_untrusted_ambiguous_or_oversized_artifacts(self):
        self.bundle()
        for changes in ({"url": "https://example.org/Omi_4628_artifacts.zip"}, {"size": 65537}):
            with patch.dict(self.artifact, changes), patch.object(mod.urllib.request, "urlopen") as fetch:
                self.assertIsNone(self.baseline(self.build, platform="android"))
                fetch.assert_not_called()
        with patch.object(mod.urllib.request, "urlopen") as fetch:
            self.build["artefacts"].append(self.artifact)
            self.assertIsNone(self.baseline(self.build, platform="android"))
            self.build["buildActions"].pop()
            self.assertIsNone(self.baseline(self.build, platform="android"))
            fetch.assert_not_called()


class TestPendingCommits(unittest.TestCase):
    def test_no_known_baseline_counts_as_pending(self):
        # First ever build, or a pruned SHA: never silently stop building.
        self.assertEqual(mod.app_commits_since(None), ["HEAD"])

    def test_an_unknown_sha_counts_as_pending(self):
        self.assertEqual(mod.app_commits_since("0" * 40), ["HEAD"])

    def test_a_non_ancestor_baseline_counts_as_pending(self):
        # A rewound or rewritten main leaves the baseline off this history: the range would read
        # empty and skip a batch that is genuinely pending.
        head = mod.subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        self.assertTrue(mod.is_ancestor(head))
        # An unresolvable SHA is sufficient to exercise the same fail-open-to-pending branch;
        # creating an orphan commit would mutate the shared worktree's object database.
        orphan = "f" * 40
        self.assertFalse(mod.is_ancestor(orphan))
        self.assertEqual(mod.app_commits_since(orphan), ["HEAD"])


class TestSourceIdentity(unittest.TestCase):
    def test_exact_checkout_source_is_accepted(self):
        sha = "8" * 40
        self.assertTrue(mod.source_identity_matches(sha, sha))

    def test_branch_movement_or_checkout_mismatch_is_rejected(self):
        self.assertFalse(mod.source_identity_matches("9" * 40, "a" * 40))

    def test_dispatch_carries_the_source_pin_to_the_provider(self):
        with patch.object(mod, "_api_post", return_value={"buildId": "build-123"}) as post:
            self.assertEqual(
                mod.dispatch("app", "ios-internal-auto", "secret", "main", "b" * 40),
                "build-123",
            )
        payload = post.call_args.args[2]
        self.assertEqual(payload["branch"], "main")
        self.assertEqual(payload["environment"]["variables"]["OMI_RELEASE_SOURCE_SHA"], "b" * 40)
        self.assertEqual(payload["environment"]["variables"]["OMI_RELEASE_PLATFORM"], "ios")
        self.assertNotIn("secret", repr(payload))

    def test_checkout_movement_is_rejected_before_downstream_dispatch(self):
        with patch.dict(mod.os.environ, {"CODEMAGIC_API_TOKEN": "secret"}), patch.object(
            mod.subprocess,
            "run",
            return_value=SimpleNamespace(stdout="b" * 40 + "\n"),
        ), patch.object(mod, "dispatch") as dispatch:
            with self.assertRaisesRegex(mod.DispatchError, "does not match the checked-out commit"):
                mod.main(
                    [
                        "--event",
                        "workflow_dispatch",
                        "--app-id",
                        "app",
                        "--source-sha",
                        "a" * 40,
                    ]
                )
        dispatch.assert_not_called()


class TestGithubAndroidDistribution(unittest.TestCase):
    def _run(self, run_id, source_sha=ANDROID_SHA, **overrides):
        return {
            "id": run_id,
            "run_attempt": 2,
            "created_at": f"2026-12-06T00:{run_id:02}:00Z",
            "display_title": f"Android internal {source_sha}",
            "head_sha": "c" * 40,
            "head_branch": "main",
            "event": "workflow_dispatch",
            "conclusion": "success",
            **overrides,
        }

    def _jobs(self, *, receipt="success", held="skipped", conclusion="success"):
        return {
            "jobs": [{
                "name": "Build and publish Android internal",
                "conclusion": conclusion,
                "steps": [
                    {"name": "Record Android internal distribution", "conclusion": receipt},
                    {"name": "Announce held Play review", "conclusion": held},
                ],
            }],
        }

    def test_baseline_uses_exact_source_pin_and_receipt_on_current_attempt(self):
        runs = [
            self._run(1),
            self._run(3, IOS_SHA),
            self._run(4, conclusion="failure"),
            self._run(5, display_title=f"Android internal {ANDROID_SHA} extra"),
            self._run(6, head_branch="other"),
        ]
        with patch.object(
            mod, "_github_request",
            side_effect=[{"workflow_runs": runs}, self._jobs(conclusion="skipped"), self._jobs(held="success")],
        ) as request:
            self.assertEqual(mod.last_github_android_build("token"), (ANDROID_SHA, "held"))
        self.assertIn("/runs/3/attempts/2/jobs", request.call_args_list[1].args[0])
        self.assertIn("/runs/1/attempts/2/jobs", request.call_args_list[2].args[0])

    def test_successful_job_without_receipt_is_ineligible(self):
        with patch.object(
            mod, "_github_request", side_effect=[{"workflow_runs": [self._run(1)]}, self._jobs(receipt="skipped")]
        ):
            self.assertEqual(mod.last_github_android_build("token"), (None, None))

    def test_normal_receipt_is_eligible(self):
        with patch.object(
            mod, "_github_request", side_effect=[{"workflow_runs": [self._run(1)]}, self._jobs()]
        ):
            self.assertEqual(mod.last_github_android_build("token"), (ANDROID_SHA, "normal"))

    def test_android_app_config_uses_only_runtime_secrets(self):
        workflow = (REPO_ROOT / ".github/workflows" / mod.GITHUB_ANDROID_WORKFLOW).read_text(encoding="utf-8")
        self.assertNotIn("secrets.OPENAI_API_KEY", workflow)
        step = workflow.split("- name: Prepare Firebase and production app configuration", 1)[1].split("- name:", 1)[0]
        bindings, script = step.split("run: |", 1)
        keys = ("INTERCOM_APP_ID", "INTERCOM_ANDROID_API_KEY", "POSTHOG_API_KEY")
        self.assertCountEqual(
            [line.strip() for line in bindings.split("env:", 1)[1].strip().splitlines()],
            [f"{key}: ${{{{ secrets.{key} }}}}" for key in keys],
        )
        self.assertIn("API_BASE_URL=https://api.omi.me/", script)
        self.assertIn(f"for key in {' '.join(keys)}; do", script)

    def test_workflow_declares_the_receipt_names_consumed_by_the_dispatcher(self):
        workflow = (REPO_ROOT / ".github/workflows" / mod.GITHUB_ANDROID_WORKFLOW).read_text(encoding="utf-8")
        self.assertIn(f"run-name: {mod.ANDROID_RUN_TITLE_PREFIX}" + "${{ inputs.source_sha }}", workflow)
        for name in (mod.ANDROID_BUILD_JOB, mod.ANDROID_RECEIPT_STEP, mod.ANDROID_HELD_STEP):
            self.assertIn(f"name: {name}\n", workflow)

    def _step(self, name):
        workflow = (REPO_ROOT / ".github/workflows" / mod.GITHUB_ANDROID_WORKFLOW).read_text(encoding="utf-8")
        return workflow.split(f"- name: {name}\n", 1)[1].split("\n      - name:", 1)[0]

    def _run_step(self, name, cwd, **env):
        script = textwrap.dedent(self._step(name).split("run: |\n", 1)[1])
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
            cwd=cwd, env={"PATH": f"{cwd}/bin:{os.environ['PATH']}", **env}, capture_output=True, text=True,
        )

    def test_build_only_skips_the_upload_and_its_receipt(self):
        for name in ("Publish to Google Play internal", mod.ANDROID_RECEIPT_STEP):
            self.assertIn("        if: ${{ !inputs.build_only }}\n", self._step(name))

    def test_a_paused_android_runs_only_without_an_upload(self):
        step = self._step("Verify and check out the source pin")
        self.assertIn("          BUILD_PAUSED: ${{ vars.ANDROID_INTERNAL_BUILD_PAUSED }}\n", step)
        self.assertIn("          BUILD_ONLY: ${{ inputs.build_only }}\n", step)
        with tempfile.TemporaryDirectory() as cwd:
            for paused, build_only, refused in (
                ("true", "false", True), ("true", "", True), ("true", "true", False), ("false", "false", False), ("", "false", False),
            ):
                with self.subTest(paused=paused, build_only=build_only):
                    result = self._run_step(
                        "Verify and check out the source pin", cwd, DIRECT_BUILD_ENABLED="true", BUILD_PAUSED=paused,
                        BUILD_ONLY=build_only, OMI_RELEASE_SOURCE_SHA="stops here",
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual("ANDROID_INTERNAL_BUILD_PAUSED" in result.stdout, refused)

    def test_only_a_bundle_with_the_play_upload_certificate_reaches_the_upload(self):
        name = "Verify the upload certificate"
        workflow = (REPO_ROOT / ".github/workflows" / mod.GITHUB_ANDROID_WORKFLOW).read_text(encoding="utf-8")
        self.assertLess(workflow.index("- name: Build and sign the production AAB"), workflow.index(f"- name: {name}"))
        self.assertLess(workflow.index(f"- name: {name}"), workflow.index("- name: Publish to Google Play internal"))
        self.assertNotIn("        if:", self._step(name))
        self.assertNotIn("continue-on-error", self._step(name))
        # Google Play named this certificate when it refused build 1931 on 2026-12-23.
        expected = "B7:A8:0E:1E:3F:15:7A:05:28:92:26:A2:44:5B:2D:AE:6D:E6:E9:5A"
        self.assertIn(f"          PLAY_UPLOAD_CERT_SHA1: '{expected}'\n", self._step(name))
        good, bad = f"\t SHA1: {expected}\n", f"\t SHA1: {'8D' + expected[2:]}\n"
        for output, code, bundles, passes in (
            (good, 0, 1, True), (bad, 0, 1, False), (good + bad, 0, 1, False), ("Not a signed jar file\n", 0, 1, False),
            (good, 1, 1, False), (good, 0, 0, False), (good, 0, 2, False),
        ):
            with self.subTest(output=output, code=code, bundles=bundles), tempfile.TemporaryDirectory() as cwd:
                root = pathlib.Path(cwd)
                (root / "bin").mkdir()
                (root / "bin/keytool").write_text(f"#!/bin/sh\nprintf '%s' '{output}'\nexit {code}\n", encoding="utf-8")
                (root / "bin/keytool").chmod(0o755)
                out = root / "build/app/outputs/bundle/prodRelease"
                out.mkdir(parents=True)
                for index in range(bundles):
                    (out / f"{index}.aab").touch()
                result = self._run_step(
                    name, cwd, PLAY_UPLOAD_CERT_SHA1=expected, OMI_RELEASE_SOURCE_SHA=ANDROID_SHA, BUILD_NAME="1.0.0",
                    BUILD_NUMBER="1", GITHUB_STEP_SUMMARY=f"{cwd}/summary",
                )
                self.assertEqual(result.returncode == 0, passes, result.stderr)

    def _version_lookup(self, failures=0, error=""):
        outputs = {
            "get-latest-testflight-build-number": '{"version": "1.0.621", "buildNumber": "1958"}',
            "get-latest-app-store-build-number": '{"version": "1.0.620", "buildNumber": "1900"}',
            "get-latest-build-number": "1927",
            "bundles": json.dumps([{"versionCode": code, "sha256": "a" * 64} for code in range(1, 2000)]),
            "tracks": '{"track": "production", "releases": []}',
        }
        self.assertGreater(len(outputs["bundles"]), 128 * 1024)
        with tempfile.TemporaryDirectory() as cwd:
            root = pathlib.Path(cwd)
            (root / "bin").mkdir()
            for name, output in outputs.items():
                (root / name).write_text(output, encoding="utf-8")
            stub = """#!/bin/sh
echo "$1" >> calls
if [ "$1" = tracks ] && [ "$(grep -c ^tracks calls)" -le "$FAILURES" ]; then
    echo 'partial response'
    echo "$ERROR" >&2
    exit 1
fi
cat "$1"
"""
            for name in ("app-store-connect", "google-play"):
                (root / "bin" / name).write_text(stub, encoding="utf-8")
                (root / "bin" / name).chmod(0o755)
            (root / "bin/sleep").write_text("#!/bin/sh\necho sleep >> calls\n")
            (root / "bin/sleep").chmod(0o755)
            (root / "scripts").symlink_to(REPO_ROOT / "app/scripts")
            (root / "pubspec.yaml").write_text("version: 1.0.600+1\n", encoding="utf-8")
            result = self._run_step(
                "Resolve the version from TestFlight, App Store and Play", cwd, APP_STORE_CONNECT_ISSUER_ID="x",
                APP_STORE_CONNECT_KEY_IDENTIFIER="x", APP_STORE_CONNECT_PRIVATE_KEY="x",
                GCLOUD_SERVICE_ACCOUNT_CREDENTIALS="x", APP_ID="1", PACKAGE_NAME="p", GITHUB_ENV=f"{cwd}/env",
                FAILURES=str(failures), ERROR=error,
            )
            env = root / "env"
            return result, (root / "calls").read_text().splitlines(), env.read_text() if env.exists() else ""

    def test_version_lookup_takes_a_bundle_list_above_the_linux_variable_limit(self):
        result, calls, env = self._version_lookup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(env.splitlines()[1], "BUILD_NUMBER=2000")
        self.assertEqual(calls.count("tracks"), 1)

    def test_only_unavailable_production_lookup_retries_once_without_partial_output(self):
        unavailable = "The service is currently unavailable."
        for failures, message, reads in ((1, unavailable, 2), (2, unavailable, 2), (1, "Permission denied", 1)):
            with self.subTest(failures=failures, message=message):
                result, calls, env = self._version_lookup(failures, message)
                self.assertEqual(calls.count("tracks"), reads)
                self.assertEqual(calls.count("sleep"), reads - 1)
                self.assertEqual(calls.count("bundles"), 1)
                if failures < reads:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("BUILD_NUMBER=2000", env)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(env, "")

    def test_dispatch_pins_source_as_input(self):
        with patch.object(mod, "_github_request", return_value={"workflow_run_id": 123}) as request:
            self.assertEqual(mod.dispatch_github_android("token", "main", ANDROID_SHA), 123)
        request.assert_called_once_with(
            "/workflows/android_internal_build.yml/dispatches", "token", {"ref": "main", "inputs": {"source_sha": ANDROID_SHA}}
        )

    def test_dispatch_refuses_a_non_main_ref_or_invalid_pin(self):
        with patch.object(mod, "_github_request") as request:
            for branch, sha in (("other", ANDROID_SHA), ("main", "main")):
                with self.subTest(branch=branch, sha=sha), self.assertRaises(mod.DispatchError):
                    mod.dispatch_github_android("token", branch, sha)
        request.assert_not_called()


class TestBetaWait(unittest.TestCase):
    def setUp(self):
        self.latest = {
            "_id": "cm", "appId": "app", "fileWorkflowId": "ios-internal-auto", "branch": "main",
            "status": "finished", "commit": ANDROID_SHA,
            "dynamicConfig": {"environment": {"variables": {"OMI_RELEASE_SOURCE_SHA": IOS_SHA, "OMI_RELEASE_PLATFORM": "ios"}}},
            "buildActions": [{"name": "Verify dispatcher source pin", "status": "success"}],
            "appStoreConnectTasks": [{"buildId": "cm", "name": "App Store Connect distribution", "status": "failed"}],
            "artefacts": [{"type": "ipa", "version": "1.0.612", "versionCode": "1786"}],
        }
        self.builds = [
            {"id": n, "attributes": {"version": n, "expired": False, "processingState": "VALID"},
             "relationships": {"preReleaseVersion": {"data": {"id": "release"}}, "buildBetaDetail": {"data": {"id": n}}}}
            for n in ("1786", "1780")
        ]
        self.current = {"internalBuildState": "IN_BETA_TESTING", "externalBuildState": "READY_FOR_BETA_SUBMISSION"}
        self.other = {"externalBuildState": "WAITING_FOR_BETA_REVIEW"}
        data = {"data": self.builds, "included": [
            {"type": "preReleaseVersions", "id": "release", "attributes": {"version": "1.0.612"}},
            {"type": "buildBetaDetails", "id": "1786", "attributes": self.current},
            {"type": "buildBetaDetails", "id": "1780", "attributes": self.other},
        ]}
        self.asc = unittest.mock.Mock(return_value=(200, data))
        for mock in (
            patch.dict(mod.os.environ, {"APP_STORE_CONNECT_ISSUER_ID": "issuer"}),
            patch.dict(sys.modules, {"mobile_daily_train": SimpleNamespace(APP_ID="id", _asc_rest_json=self.asc)}),
            patch.object(mod, "_api_get", return_value={"builds": [self.latest]}),
            patch.object(mod, "is_ancestor", return_value=True),
            patch.object(mod.subprocess, "run", return_value=SimpleNamespace(returncode=0)),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def test_same_source_beta_wait_is_read_only(self):
        self.assertEqual(mod.ios_beta_wait("app", "token"), "1.0.612/1786")
        self.assertEqual(self.asc.call_args.args[0], "GET")
        self.assertEqual(mod.subprocess.run.call_args.args[0][3:], [IOS_SHA, "HEAD", "--", "app", "codemagic.yaml"])

    def test_different_inputs_or_unverified_pin_never_defer(self):
        mod.subprocess.run.return_value.returncode = 1
        self.assertIsNone(mod.ios_beta_wait("app", "token"))
        mod.subprocess.run.return_value.returncode = 0
        self.latest["buildActions"][0]["status"] = "failed"
        self.assertIsNone(mod.ios_beta_wait("app", "token"))
        self.asc.assert_not_called()

    def test_only_retry_a_failed_task_bound_to_the_exact_pinned_archive(self):
        for obj, change in (
            (self.latest, {"branch": "other"}),
            (self.latest["appStoreConnectTasks"][0], {"buildId": "other"}),
            (self.latest["appStoreConnectTasks"][0], {"status": "finished"}),
            (self.latest["dynamicConfig"]["environment"]["variables"], {"OMI_RELEASE_SOURCE_SHA": ""}),
        ):
            with self.subTest(change=change), patch.dict(obj, change):
                self.assertIsNone(mod.ios_beta_wait("app", "token"))
        self.asc.assert_not_called()

    def test_require_current_internal_installability_and_another_review(self):
        for obj, change in (
            (self.current, {"internalBuildState": "PROCESSING"}),
            (self.current, {"externalBuildState": "IN_BETA_TESTING"}),
            (self.other, {"externalBuildState": "IN_BETA_TESTING"}),
            (self.builds[0]["attributes"], {"version": "1788"}),
            (self.builds[0]["attributes"], {"expired": True}),
            (self.builds[1]["relationships"]["preReleaseVersion"]["data"], {"id": "other"}),
        ):
            with self.subTest(change=change), patch.dict(obj, change):
                self.assertIsNone(mod.ios_beta_wait("app", "token"))


def queued_ios():
    return {
        "appId": "app", "fileWorkflowId": "ios-internal-auto", "branch": "main", "status": "queued",
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "dynamicConfig": {"environment": {"variables": {"OMI_RELEASE_PLATFORM": "ios", "OMI_RELEASE_SOURCE_SHA": IOS_SHA}}},
    }


class TestActiveSource(unittest.TestCase):
    def test_only_equivalent_recent_main_builds_can_defer(self):
        def check(**fields):
            return mod.active_source({**queued_ios(), **fields}, "app", "ios-internal-auto")

        with patch.object(mod, "is_ancestor", return_value=True), patch.object(
            mod.subprocess, "run", return_value=SimpleNamespace(returncode=0)
        ) as diff:
            self.assertEqual(check(), IOS_SHA)
            self.assertEqual(check(status="building"), IOS_SHA)
            self.assertEqual(diff.call_args.args[0], [
                "git", "diff", "--quiet", IOS_SHA, "HEAD", "--", "app/", "codemagic.yaml", ".github/scripts",
            ])
            overrides = queued_ios()["dynamicConfig"]
            variables = overrides["environment"]["variables"]
            for key, value in (("OMI_RELEASE_PLATFORM", "android"), ("OMI_RELEASE_SOURCE_SHA", "bad"), ("OTHER", "1")):
                with patch.dict(variables, {key: value}):
                    self.assertIsNone(check(dynamicConfig=overrides))
            for changed in ({"status": "failed"}, {"status": "finished"}, {"status": "canceled"}, {"branch": "dev"},
                            {"appId": "other"}, {"tag": "test"}, {"fileWorkflowId": "android-internal-auto"},
                            {"createdAt": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()},
                            {"createdAt": "invalid"}, {"createdAt": None}, {"dynamicConfig": None}):
                self.assertIsNone(check(**changed))
            diff.return_value.returncode = 1
            self.assertIsNone(check())
            diff.return_value.returncode = 128
            self.assertIsNone(check())
        with patch.object(mod, "is_ancestor", return_value=False):
            self.assertIsNone(check())


class TestProviderRouting(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(
            mod.os.environ,
            {"CODEMAGIC_API_TOKEN": "cm-token", "GITHUB_TOKEN": "gh-token", "ANDROID_INTERNAL_BUILD_DIRECT_GHA": "false"},
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        checkout = patch.object(mod.subprocess, "run", return_value=SimpleNamespace(stdout=ANDROID_SHA + "\n"))
        checkout.start()
        self.addCleanup(checkout.stop)

    def _main(self, event):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(mod.main(["--event", event, "--app-id", "app", "--source-sha", ANDROID_SHA]), 0)
        return output.getvalue()

    def test_android_pause_preserves_ios_and_skips_both_android_providers(self):
        for direct in ("false", "true"):
            for event in ("schedule", "workflow_dispatch"):
                with self.subTest(direct=direct, event=event), patch.dict(
                    mod.os.environ, ANDROID_INTERNAL_BUILD_PAUSED="true", ANDROID_INTERNAL_BUILD_DIRECT_GHA=direct
                ), patch.object(mod, "last_built", return_value=None), patch.object(
                    mod, "last_github_android_build"
                ) as baseline, patch.object(mod, "app_commits_since", return_value=["HEAD"]), patch.object(
                    mod, "ios_beta_wait", return_value=None
                ), patch.object(mod, "dispatch") as cm, patch.object(mod, "dispatch_github_android") as gh:
                    self.assertIn("android-internal-auto paused", self._main(event))
                    cm.assert_called_once_with("app", "ios-internal-auto", "cm-token", "main", ANDROID_SHA)
                    baseline.assert_not_called()
                    gh.assert_not_called()

    def test_queued_ios_keeps_pending_count_and_dispatches_android(self):
        with patch.object(mod, "_api_get", return_value={"builds": [queued_ios()]}), patch.object(
            mod, "app_commits_since", return_value=["HEAD"]
        ), patch.object(mod.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=ANDROID_SHA)), patch.object(
            mod, "ios_beta_wait"
        ) as beta, patch.object(mod, "dispatch") as cm:
            output = self._main("schedule")
        self.assertIn("ios-internal-auto_pending=1", output)
        self.assertIn("ios-internal-auto in flight", output)
        beta.assert_not_called()
        cm.assert_called_once_with("app", "android-internal-auto", "cm-token", "main", ANDROID_SHA)

    def test_wait_keeps_ios_pending_without_blocking_android(self):
        for android in ([], ["HEAD"]):
            with patch.object(mod, "last_built", return_value=None), patch.object(
                mod, "app_commits_since", side_effect=[["HEAD"], android]
            ), patch.object(mod, "ios_beta_wait", return_value="1.0.612/1786"), patch.object(mod, "dispatch") as cm:
                output = self._main("schedule")
                self.assertIn("ios-internal-auto_pending=1", output)
                self.assertEqual([call.args[1] for call in cm.call_args_list], ["android-internal-auto"] if android else [])

    def test_unavailable_wait_check_preserves_retry(self):
        with patch.object(mod, "last_built", return_value=None), patch.object(
            mod, "app_commits_since", side_effect=[["HEAD"], []]
        ), patch.object(mod, "ios_beta_wait", side_effect=TimeoutError), patch.object(mod, "dispatch") as cm:
            self.assertIn("unconfirmed", self._main("schedule"))
            cm.assert_called_once_with("app", "ios-internal-auto", "cm-token", "main", ANDROID_SHA)

    def test_default_manual_routes_both_platforms_to_codemagic(self):
        for toggle in (None, "false", "TRUE"):
            with self.subTest(toggle=toggle):
                if toggle is None:
                    mod.os.environ.pop("ANDROID_INTERNAL_BUILD_DIRECT_GHA")
                else:
                    mod.os.environ["ANDROID_INTERNAL_BUILD_DIRECT_GHA"] = toggle
                with patch.object(mod, "dispatch", return_value="cm-run") as cm, patch.object(
                    mod, "dispatch_github_android"
                ) as gh:
                    self._main("workflow_dispatch")
                self.assertEqual([item.args[1] for item in cm.call_args_list], ["ios-internal-auto", "android-internal-auto"])
                gh.assert_not_called()

    def test_opt_in_manual_routes_only_android_to_github(self):
        mod.os.environ["ANDROID_INTERNAL_BUILD_DIRECT_GHA"] = "true"
        with patch.object(mod, "dispatch", return_value="cm-run") as cm, patch.object(
            mod, "dispatch_github_android", return_value=123
        ) as gh:
            output = self._main("workflow_dispatch")
        cm.assert_called_once_with("app", "ios-internal-auto", "cm-token", "main", ANDROID_SHA)
        gh.assert_called_once_with("gh-token", "main", ANDROID_SHA)
        self.assertIn("run_id=123", output)

    def test_schedule_uses_the_github_receipt_to_skip_the_built_source(self):
        mod.os.environ["ANDROID_INTERNAL_BUILD_DIRECT_GHA"] = "true"
        with patch.object(mod, "last_built", return_value=built("x")) as cm, patch.object(
            mod, "last_github_android_build", return_value=(ANDROID_SHA, "held")
        ) as gh, patch.object(mod, "app_commits_since", return_value=[]) as pending, patch.object(
            mod, "dispatch_github_android"
        ) as dispatch:
            output = self._main("schedule")
        cm.assert_called_once_with("app", "ios-internal-auto", "cm-token", platform="ios", in_flight={})
        gh.assert_called_once_with("gh-token")
        self.assertEqual([item.args[0] for item in pending.call_args_list], [IOS_SHA, ANDROID_SHA])
        dispatch.assert_not_called()
        self.assertIn("dispatch=False", output)
        self.assertIn("held-changes-mode", output)

    def test_schedule_dispatches_android_only_when_it_has_no_receipt_yet(self):
        mod.os.environ["ANDROID_INTERNAL_BUILD_DIRECT_GHA"] = "true"
        with patch.object(mod, "last_built", return_value=built("x")) as cm, patch.object(
            mod, "last_github_android_build", return_value=(None, None)
        ), patch.object(mod, "app_commits_since", side_effect=[[], ["HEAD"]]), patch.object(
            mod, "dispatch", return_value="cm-run"
        ) as cm_dispatch, patch.object(mod, "dispatch_github_android", return_value=None) as gh_dispatch:
            self._main("schedule")
        cm.assert_called_once_with("app", "ios-internal-auto", "cm-token", platform="ios", in_flight={})
        cm_dispatch.assert_not_called()
        gh_dispatch.assert_called_once_with("gh-token", "main", ANDROID_SHA)


class TestHeldChangesReminder(unittest.TestCase):
    def _android_detail(self, mode, step_status="success"):
        return {
            "build": {
                "status": "finished",
                "commit": {"hash": ANDROID_SHA},
                "buildActions": [
                    {"name": sys.modules["mobile_distribution"].PLAY_INTERNAL_PUBLISH_STEP, "status": step_status},
                    {"type": "publishing", "status": "success"},
                ],
                "artefacts": [{"name": f"play-internal-publish-{mode}.json"}],
            }
        }

    def _schedule_dry_run(self, android_detail=None):
        def api_get(url, token):
            if "workflowId=android-internal-auto" in url and android_detail is not None:
                return {"builds": [{"_id": "android-build"}]}
            if url.endswith("/android-build"):
                return android_detail
            return {"builds": []}

        with patch.dict(mod.os.environ, {"CODEMAGIC_API_TOKEN": "secret"}), patch.object(
            mod, "_api_get", side_effect=api_get
        ), patch.object(mod, "app_commits_since", return_value=[]), patch.object(
            mod.subprocess, "run", return_value=SimpleNamespace(stdout="a" * 40 + "\n")
        ):
            with redirect_stdout(io.StringIO()) as captured:
                rc = mod.main(
                    ["--event", "schedule", "--app-id", "app", "--source-sha", "a" * 40, "--dry-run"]
                )
        self.assertEqual(rc, 0)
        return captured.getvalue()

    def test_no_held_line_without_android_evidence(self):
        self.assertNotIn("held-changes-mode", self._schedule_dry_run())

    def test_no_held_line_after_a_normal_publish(self):
        self.assertNotIn("held-changes-mode", self._schedule_dry_run(self._android_detail("normal")))

    def test_a_held_publish_names_the_held_android_distribution(self):
        # A held publish committed the edit, but testers cannot install it until
        # the Console press; every scheduled run must say so.
        captured = self._schedule_dry_run(self._android_detail("held"))
        self.assertIn("android_distribution=held-changes-mode", captured)
        self.assertIn("Send for review", captured)

    def test_a_failed_publish_step_is_not_a_baseline(self):
        captured = self._schedule_dry_run(self._android_detail("held", step_status="failed"))
        self.assertNotIn("held-changes-mode", captured)


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
PIN_SCRIPT = REPO_ROOT / "app/scripts/checkout_release_source_pin.sh"


class _GitFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = pathlib.Path(self._tmp.name)
        self._git("init", "--quiet", "--initial-branch=main")
        self.first = self._commit("first")

    def _git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def _commit(self, message):
        self._git("commit", "--quiet", "--allow-empty", "-m", message)
        return self._git("rev-parse", "HEAD")


class TestScheduledBuildPaths(_GitFixture):
    def test_release_checks_alone_do_not_restart_the_soak(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        scripts = self.repo / "app/scripts"
        scripts.mkdir(parents=True)
        (self.repo / "app/AGENTS.md").touch()
        for name in ("mobile_daily_train.py", "mobile_release_health.py", "mobile_release_health_test.py"):
            (scripts / name).touch()
        self._git("add", "app")
        baseline = self._commit("release checks only")
        self.assertEqual(mod.app_commits_since(self.first), [])

        (scripts / "mobile_daily_train.py").write_text("# rollout change")
        (self.repo / "app/lib").mkdir()
        (self.repo / "app/lib/main.dart").touch()
        self._git("add", "app")
        mixed = self._commit("app and rollout change")
        self.assertEqual(mod.app_commits_since(baseline), [mixed])

        (scripts / "shorebird_release.sh").touch()
        self._git("add", "app")
        script = self._commit("change the binary builder")
        self.assertEqual(mod.app_commits_since(mixed), [script])


class TestCodemagicSourcePinCheckout(_GitFixture):
    """The Codemagic side of the pin: build the evaluated commit or fail closed."""

    def _run(self, pin, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CM_"))}
        env.update(extra)
        if pin is not None:
            env["OMI_RELEASE_SOURCE_SHA"] = pin
        return subprocess.run(
            ["bash", str(PIN_SCRIPT)], cwd=self.repo, env=env, capture_output=True, text=True
        )

    def test_matching_head_passes_unchanged(self):
        result = self._run(self.first)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._git("rev-parse", "HEAD"), self.first)

    def test_moved_tip_that_contains_the_pin_builds_the_pin(self):
        """2026-10-20: main moved between dispatch and clone; both builds died."""
        tip = self._commit("landed after dispatch")
        cm_env = self.repo / "cm_env"
        result = self._run(self.first, CM_BUILD_ID="b", CM_ENV=str(cm_env))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._git("rev-parse", "HEAD"), self.first)
        # build_provenance_dart_defines.sh accepts HEAD != CM_COMMIT only with this record.
        self.assertEqual(cm_env.read_text(), f"OMI_RELEASE_PIN_CLONED_TIP={tip}\n")

    def test_moved_tip_inside_codemagic_without_cm_env_fails_closed(self):
        tip = self._commit("landed after dispatch")
        self.assertNotEqual(self._run(self.first, CM_BUILD_ID="b").returncode, 0)
        self.assertEqual(self._git("rev-parse", "HEAD"), tip)

    def test_pin_off_the_tip_history_fails_closed(self):
        self._git("checkout", "--quiet", "-b", "side")
        side = self._commit("side")
        self._git("checkout", "--quiet", "main")
        tip = self._commit("main moved")
        result = self._run(side)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not contained", result.stderr)
        self.assertEqual(self._git("rev-parse", "HEAD"), tip)

    def test_invalid_or_unknown_pin_fails_closed(self):
        for pin in ("main", "A" * 40, "c" * 40):
            with self.subTest(pin=pin):
                self.assertNotEqual(self._run(pin).returncode, 0)
                self.assertEqual(self._git("rev-parse", "HEAD"), self.first)

    def test_unpinned_build_keeps_the_branch_tip(self):
        self.assertEqual(self._run(None).returncode, 0)

    def test_both_internal_workflows_run_the_pin_checkout(self):
        config = (REPO_ROOT / "codemagic.yaml").read_text(encoding="utf-8")
        self.assertEqual(config.count("bash scripts/checkout_release_source_pin.sh"), 2)
        self.assertNotIn("dispatcher source pin does not match checked-out HEAD", config)


if __name__ == "__main__":
    unittest.main()
