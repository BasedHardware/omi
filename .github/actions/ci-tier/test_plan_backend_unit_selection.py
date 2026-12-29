#!/usr/bin/env python3
"""Offline fixtures for the backend unit selection plan (one plan per run)."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("plan_backend_unit_selection.sh")
SHA = "a" * 40
GROUP_HEAD = "b" * 40
DIFF_BASE = "d" * 40


class PlanTests(unittest.TestCase):
    def plan(self, gh_stdout: str = "", gh_fail: bool = False, **env_overrides):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            calls = root / "calls"
            gh = root / "gh"
            gh.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$*\" >> \"$FAKE_CALLS\"\n"
                + ("exit 1\n" if gh_fail else "printf '%s\\n' \"$FAKE_STDOUT\"\n")
            )
            gh.chmod(0o755)
            output = root / "output"
            env = dict(
                os.environ,
                REPO="BasedHardware/omi",
                PR_NUMBER="123",
                GH_TOKEN="fixture-token",
                GITHUB_OUTPUT=str(output),
                FAKE_CALLS=str(calls),
                FAKE_STDOUT=gh_stdout,
                PATH=f"{root}:{os.environ['PATH']}",
            )
            for key in (
                "EVENT_NAME",
                "REF",
                "NIGHTLY_MAIN_SHA",
                "MAIN_SELECTION",
                "MERGE_GROUP_BASE_SHA",
                "MERGE_GROUP_HEAD_SHA",
                "MERGE_GROUP_BASE_REF",
                "MERGE_GROUP_DIFF_BASE",
                "MERGE_GROUP_CHANGED_FILES",
                "MERGE_GROUP_FAST_LANE",
            ):
                env.pop(key, None)
            env.update(env_overrides)
            result = subprocess.run(["bash", str(SCRIPT)], env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            values = dict(line.split("=", 1) for line in output.read_text().splitlines())
            return values, calls.read_text().splitlines() if calls.exists() else []

    def test_nightly_runs_everything_without_api(self):
        values, calls = self.plan(EVENT_NAME="workflow_call", NIGHTLY_MAIN_SHA=SHA)
        self.assertEqual(values["mode"], "all")
        self.assertEqual(calls, [])

    def test_pull_request_selects_unless_ci_full(self):
        values, calls = self.plan(gh_stdout="bug\nsync", EVENT_NAME="pull_request")
        self.assertEqual(values["mode"], "pr")
        self.assertEqual(len(calls), 1)
        values, _ = self.plan(gh_stdout="bug\nci:full", EVENT_NAME="pull_request")
        self.assertEqual(values["mode"], "all")
        self.assertEqual(values["reason"], "ci:full label")

    def test_pr_hop_bound_is_reported(self):
        for value in ("2", "3", "all"):
            plan, _ = self.plan(EVENT_NAME="pull_request", BACKEND_PR_SELECTION_HOPS=value)
            self.assertEqual(plan["mode"], "pr")
            self.assertIn("graph hops: " + value, plan["reason"])

    def test_pull_request_label_failure_keeps_selection(self):
        values, _ = self.plan(gh_fail=True, EVENT_NAME="pull_request")
        self.assertEqual(values["mode"], "pr")

    def merge_group_queue(
        self,
        *,
        head=GROUP_HEAD,
        head_repo="BasedHardware/omi",
        labels=(),
        page_has_next=False,
        queue_page_has_next=False,
        base=SHA,
        previous=(),
    ):
        entries = [
            {
                "headCommit": {"oid": previous_head},
                "baseCommit": {"oid": previous_base},
                "position": position,
                "pullRequest": {
                    "number": number,
                    "headRepository": {"nameWithOwner": previous_repo},
                    "labels": {
                        "nodes": [{"name": label} for label in previous_labels],
                        "pageInfo": {"hasNextPage": False},
                    },
                },
            }
            for position, (number, previous_base, previous_head, previous_repo, previous_labels) in enumerate(previous, 1)
        ]
        target_position = len(entries) + 1
        entries.append(
            {
                "headCommit": {"oid": head},
                "baseCommit": {"oid": base},
                "position": target_position,
                "pullRequest": {
                    "number": 456,
                    "headRepository": {"nameWithOwner": head_repo},
                    "labels": {
                        "nodes": [{"name": label} for label in labels],
                        "pageInfo": {"hasNextPage": page_has_next},
                    },
                },
            }
        )
        return json.dumps(
            {
                "data": {
                    "repository": {
                        "mergeQueue": {
                            "entries": {
                                "nodes": entries,
                                "pageInfo": {"hasNextPage": queue_page_has_next},
                            }
                        }
                    }
                }
            }
        )

    def test_in_scope_merge_group_runs_all_tests_and_keeps_pr_guardrail_policy(self):
        values, calls = self.plan(
            gh_stdout=self.merge_group_queue(),
            EVENT_NAME="merge_group",
            MERGE_GROUP_BASE_SHA=SHA,
            MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
            MERGE_GROUP_BASE_REF="refs/heads/main",
        )
        self.assertEqual(values["mode"], "all")
        self.assertEqual(values["group_base"], SHA)
        self.assertEqual(values["group_full_ci"], "true")  # internal PRs get the same full-ci tier as PR CI
        self.assertIn("queued PR group #456", values["reason"])
        self.assertEqual(sum("api graphql" in call for call in calls), 1)
        self.assertIn("mergeQueue", "\n".join(calls))
        self.assertIn("headCommit", "\n".join(calls))

        values, _ = self.plan(
            gh_stdout=self.merge_group_queue(head_repo="contributor/fork"),
            EVENT_NAME="merge_group",
            MERGE_GROUP_BASE_SHA=SHA,
            MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
            MERGE_GROUP_BASE_REF="main",
        )
        self.assertEqual(values["mode"], "all")
        # Fork-only groups run guardrails too: PR CI skips them for forks.
        self.assertEqual(values["group_full_ci"], "true")

    def test_merge_group_includes_every_pr_from_its_base_commit_chain(self):
        prior_head = "c" * 40
        queue = self.merge_group_queue(
            head_repo="contributor/fork",
            base=prior_head,
            previous=((455, SHA, prior_head, "BasedHardware/omi", ("ci:full",)),),
        )
        values, _ = self.plan(
            gh_stdout=queue,
            EVENT_NAME="merge_group",
            MERGE_GROUP_BASE_SHA=SHA,
            MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
            MERGE_GROUP_BASE_REF="refs/heads/main",
        )
        self.assertEqual(values["mode"], "all")
        self.assertEqual(values["group_full_ci"], "true")
        self.assertIn("PR group #455,456", values["reason"])

    def test_merge_group_ci_full_label_runs_all_and_enables_guardrails(self):
        values, _ = self.plan(
            gh_stdout=self.merge_group_queue(head_repo="contributor/fork", labels=("ci:full",)),
            EVENT_NAME="merge_group",
            MERGE_GROUP_BASE_SHA=SHA,
            MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
            MERGE_GROUP_BASE_REF="refs/heads/main",
        )
        self.assertEqual(values["mode"], "all")
        self.assertEqual(values["group_full_ci"], "true")
        self.assertEqual(values["group_base"], SHA)
        self.assertEqual(values["reason"], "ci:full label in queued PR group #456")

    def test_merge_group_lookup_uncertainty_runs_full_suite_and_guardrails(self):
        cases = (
            {"gh_fail": True},
            {"gh_stdout": self.merge_group_queue(head="c" * 40)},
            {"gh_stdout": self.merge_group_queue(page_has_next=True)},
            {"gh_stdout": self.merge_group_queue(queue_page_has_next=True)},
        )
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                values, _ = self.plan(
                    EVENT_NAME="merge_group",
                    MERGE_GROUP_BASE_SHA=SHA,
                    MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
                    MERGE_GROUP_BASE_REF="refs/heads/main",
                    **kwargs,
                )
                self.assertEqual(values["mode"], "all")
                self.assertEqual(values["group_full_ci"], "true")
        values, calls = self.plan(
            EVENT_NAME="merge_group",
            MERGE_GROUP_BASE_SHA="bad-sha",
            MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
            MERGE_GROUP_BASE_REF="refs/heads/main",
        )
        self.assertEqual(values["mode"], "all")
        self.assertEqual(values["group_full_ci"], "true")
        self.assertEqual(calls, [])

    def test_merge_group_duplicate_predecessor_fails_closed(self):
        prior_head = "c" * 40
        queue = self.merge_group_queue(
            head_repo="contributor/fork",
            base=prior_head,
            previous=(
                (455, SHA, prior_head, "contributor/one", ()),
                (457, SHA, prior_head, "contributor/two", ()),
            ),
        )
        values, _ = self.plan(
            gh_stdout=queue,
            EVENT_NAME="merge_group",
            MERGE_GROUP_BASE_SHA=SHA,
            MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
            MERGE_GROUP_BASE_REF="refs/heads/main",
        )
        self.assertEqual(values["mode"], "all")
        self.assertEqual(values["group_full_ci"], "true")

    def fast_lane_plan(self, paths, queue=None, **env):
        with tempfile.TemporaryDirectory() as temp:
            changed = Path(temp) / "group.nul"
            changed.write_bytes(b"".join(path.encode() + b"\0" for path in paths))
            env.setdefault("MERGE_GROUP_DIFF_BASE", DIFF_BASE)
            env.setdefault("MERGE_GROUP_CHANGED_FILES", str(changed))
            values, _ = self.plan(
                gh_stdout=queue or self.merge_group_queue(),
                EVENT_NAME="merge_group",
                MERGE_GROUP_BASE_SHA=SHA,
                MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
                MERGE_GROUP_BASE_REF="refs/heads/main",
                **env,
            )
            return values

    def test_app_only_reader_shard_plan(self):
        repo = SCRIPT.resolve().parents[3]
        paths = ["app/lib/pages/home/home_deep_links.dart", "app/lib/pages/home/page.dart"]
        pr, _ = self.plan(EVENT_NAME="pull_request")
        for mode, plan in (("pr", pr), ("merge_group", self.fast_lane_plan(paths))):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                self.assertEqual(plan["mode"], mode)
                root = Path(temp)
                # Substitute only Git history. Run the real changed-files, selector and shard planner.
                git = root / "git"
                git.write_text(
                    "#!/bin/sh\ncase $1 in\n"
                    f"rev-parse) echo {GROUP_HEAD} ;;\nmerge-base) echo {DIFF_BASE} ;;\n"
                    "cat-file) exit 0 ;;\ndiff) printf '%s\\n' " + " ".join(paths) + " ;;\n*) exit 1 ;;\nesac\n"
                )
                git.chmod(0o755)
                output = root / "output"
                env = dict(
                    os.environ, PATH=f"{root}:{os.environ['PATH']}", RUNNER_TEMP=temp,
                    GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY="", BASE_REF="main", APPLIES="true",
                    UNIT_MODE=plan["mode"], UNIT_GROUP_BASE=plan["group_base"], UNIT_GROUP_HEAD=GROUP_HEAD,
                )
                subprocess.run(["bash", "backend/scripts/prepare_backend_unit_shards.sh"], cwd=repo, env=env, check=True)
                self.assertIn("shard_count=1", output.read_text().splitlines())
                selection = root / "backend-unit-selection"
                self.assertEqual((selection / "changed-files.txt").read_text().splitlines(), paths)
                self.assertEqual(
                    (selection / "selected-tests.txt").read_text().splitlines(),
                    ["tests/unit/test_silent_device_push.py", "tests/unit/test_wear_reactivation.py"],
                )

    def test_merge_group_without_shell_lock_or_ci_selects_from_the_diff_against_main(self):
        values = self.fast_lane_plan(
            [
                "backend/utils/stt/provider_stt.py",
                "backend/typings/stub.pyi",
                "backend/charts/backend-listen/prod_omi_backend_listen_values.yaml",
                "backend/deploy/cloud_run_gmp_sync.yaml",
                "backend/docs/runbook.md",
                "backend-go/internal/intake/intake.go",
                "app/lib/backend/http/api/users.dart",
            ]
        )
        self.assertEqual(values["mode"], "merge_group")
        # The diff base is where the queue left main, not merge_group.base_sha,
        # so the selection covers every entry this commit merges.
        self.assertEqual(values["group_base"], DIFF_BASE)
        self.assertEqual(values["group_full_ci"], "true")  # guardrails still run
        self.assertIn("queued PR group #456", values["reason"])

    @staticmethod
    def with_headless_entries(queue, *positions):
        # QUEUED / UNMERGEABLE entries come back with headCommit: null.
        payload = json.loads(queue)
        nodes = payload["data"]["repository"]["mergeQueue"]["entries"]["nodes"]
        for position in positions:
            nodes.insert(
                position - 1,
                {
                    "headCommit": None,
                    "baseCommit": None,
                    "position": position,
                    "pullRequest": {
                        "number": 900 + position,
                        "headRepository": {"nameWithOwner": "contributor/other"},
                        "labels": {"nodes": [], "pageInfo": {"hasNextPage": False}},
                    },
                },
            )
        return json.dumps(payload)

    def test_merge_group_fast_lane_ignores_queued_entries_without_head_commit(self):
        queue = self.with_headless_entries(self.merge_group_queue(), 2, 3)
        values = self.fast_lane_plan(["backend/utils/stt/provider_stt.py"], queue=queue)
        self.assertEqual(values["mode"], "merge_group")
        self.assertIn("queued PR group #456:", values["reason"])

    def test_merge_group_chains_past_an_unmergeable_entry_without_head_commit(self):
        prior_head = "c" * 40
        queue = self.merge_group_queue(
            base=prior_head,
            previous=((455, SHA, prior_head, "BasedHardware/omi", ()),),
        )
        # Position 2 is UNMERGEABLE (headCommit: null); position 3 chains to position 1.
        queue = self.with_headless_entries(queue, 2)
        values = self.fast_lane_plan(["backend/utils/stt/provider_stt.py"], queue=queue)
        self.assertEqual(values["mode"], "merge_group")
        self.assertIn("queued PR group #455,456:", values["reason"])

    def test_merge_group_with_shell_lock_or_ci_edits_runs_the_full_suite(self):
        chart = "backend/charts/pusher/values.yaml"
        for path in (
            "backend/test.sh",
            "backend/scripts/run-unit-ci.sh",
            "scripts/check_backend_test_imports_prod.py",
            # A backend unit test names run.sh, so a Go-tree script of that name still counts.
            "backend-go/scripts/parity/run.sh",
            "backend/pylock.toml",
            "backend/requirements.txt",
            "backend/.python-version",
            "package-lock.json",
            "scripts/changed-files",
            ".github/workflows/backend-unit-tests.yml",
            ".github/actions/ci-tier/merge_group_fast_lane.py",
            # Unit tests read these, and no workflow contract selects them.
            ".github/scripts/provision_grafana_dashboards.py",
            ".github/workflows/gcp_storage_lifecycle.yml",
        ):
            with self.subTest(path=path):
                values = self.fast_lane_plan([chart, path])
                self.assertEqual(values["mode"], "all")
                self.assertEqual(values["group_base"], SHA)
                self.assertIn(path, values["reason"])

    def test_merge_group_ci_files_outside_test_selection_go_to_the_selector(self):
        # Workflow contracts map these to the unit tests that read them, the
        # same selection a pull request gets.
        for path in (
            ".github/checks-manifest.yaml",
            ".github/ci-budget.yaml",
            ".github/firestore-collection-budgets.json",
            # No unit test reads these; their own checks run them.
            "scripts/backend_test_imports_prod_baseline.txt",
            "backend-go/deploy/pushd/test-render.sh",
            # ci_file_readers_* contracts select every unit test that reads these.
            ".github/scripts/deploy_diarizer_batch.py",
            ".github/workflows/openapi-contract.yml",
            ".github/workflows/backend-emulator-proofs.yml",
            ".github/workflows/gcp_backend.yml",
        ):
            with self.subTest(path=path):
                values = self.fast_lane_plan(["backend/charts/pusher/values.yaml", path])
                self.assertEqual(values["mode"], "merge_group")
                self.assertEqual(values["group_full_ci"], "true")

    def test_merge_group_fast_lane_fails_closed(self):
        chart = ["backend/charts/pusher/values.yaml"]
        cases = (
            ({"MERGE_GROUP_FAST_LANE": "off"}, "kill switch"),
            ({"MERGE_GROUP_FAST_LANE": "0"}, "kill switch"),
            ({"MERGE_GROUP_DIFF_BASE": ""}, "diff base is unavailable"),
            ({"MERGE_GROUP_DIFF_BASE": "not-a-sha"}, "diff base is unavailable"),
            ({"MERGE_GROUP_CHANGED_FILES": ""}, "unavailable"),
            ({"MERGE_GROUP_CHANGED_FILES": "/nonexistent/group.nul"}, "unreadable"),
        )
        for env, reason in cases:
            with self.subTest(env=env):
                values = self.fast_lane_plan(chart, **env)
                self.assertEqual(values["mode"], "all")
                self.assertIn(reason, values["reason"])
        values = self.fast_lane_plan([])
        self.assertEqual(values["mode"], "all")
        self.assertIn("no changed paths", values["reason"])
        values = self.fast_lane_plan(chart, MERGE_GROUP_FAST_LANE="on")
        self.assertEqual(values["mode"], "merge_group")

    def test_merge_group_ci_full_label_wins_over_the_fast_lane(self):
        with tempfile.TemporaryDirectory() as temp:
            changed = Path(temp) / "group.nul"
            changed.write_bytes(b"backend/charts/pusher/values.yaml\0")
            values, _ = self.plan(
                gh_stdout=self.merge_group_queue(labels=("ci:full",)),
                EVENT_NAME="merge_group",
                MERGE_GROUP_BASE_SHA=SHA,
                MERGE_GROUP_HEAD_SHA=GROUP_HEAD,
                MERGE_GROUP_BASE_REF="refs/heads/main",
                MERGE_GROUP_DIFF_BASE=DIFF_BASE,
                MERGE_GROUP_CHANGED_FILES=str(changed),
            )
        self.assertEqual(values["mode"], "all")
        self.assertEqual(values["reason"], "ci:full label in queued PR group #456")

    def test_main_push_diffs_from_last_green_run_with_rotation(self):
        values, calls = self.plan(gh_stdout=f"1203 {SHA}", EVENT_NAME="push", REF="refs/heads/main")
        self.assertEqual(values["mode"], "main")
        self.assertEqual(values["main_base"], SHA)
        self.assertEqual(values["rotation"], "3/8")  # 1203 green main runs % 8
        self.assertIn("status=success", calls[0])
        self.assertIn("event=push", calls[0])

    def test_main_push_falls_back_to_all(self):
        for kwargs in (
            {"gh_fail": True},
            {"gh_stdout": ""},
            {"gh_stdout": "0 "},
            {"gh_stdout": "5 not-a-sha"},
            {"gh_stdout": f"x {SHA}"},
            {"gh_stdout": f"5 {SHA}", "MAIN_SELECTION": "off"},
            {"gh_stdout": f"5 {SHA}", "MAIN_SELECTION": "0"},
        ):
            with self.subTest(kwargs=kwargs):
                values, _ = self.plan(EVENT_NAME="push", REF="refs/heads/main", **kwargs)
                self.assertEqual(values["mode"], "all")

    def test_other_events_run_everything(self):
        for env in ({"EVENT_NAME": "workflow_dispatch"}, {"EVENT_NAME": "push", "REF": "refs/heads/feature"}):
            with self.subTest(env=env):
                values, calls = self.plan(gh_stdout=f"5 {SHA}", **env)
                self.assertEqual(values["mode"], "all")
                self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
