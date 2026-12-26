#!/usr/bin/env python3
"""Hermetic tests for authenticated mobile admission collection."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest

SCRIPT = Path(__file__).with_name("collect_mobile_release_admission.py")
SPEC = importlib.util.spec_from_file_location("collect_mobile_release_admission", SCRIPT)
assert SPEC and SPEC.loader
collector = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = collector
SPEC.loader.exec_module(collector)

SHA = "a" * 40
MAIN = "b" * 40
BASE = "e" * 40
REPOSITORY = "BasedHardware/omi"
RELEASE_RUNS_PATH = f"/repos/{REPOSITORY}/actions/runs?head_sha={SHA}&event=push&branch=main&per_page=100"


def responses() -> dict[str, dict[str, object]]:
    return {
        f"/repos/{REPOSITORY}/git/ref/heads/main": {"object": {"sha": MAIN}},
        f"/repos/{REPOSITORY}/compare/{SHA}...{MAIN}": {"status": "ahead"},
        f"/repos/{REPOSITORY}/actions/runs?head_sha={SHA}&event=push&branch=main&per_page=100": {
            "workflow_runs": [
                {
                    "name": "Release Eligibility",
                    "path": ".github/workflows/release-eligibility.yml",
                    "event": "push",
                    "status": "completed",
                    "conclusion": "success",
                    "run_attempt": 1,
                    "head_branch": "main",
                    "head_sha": SHA,
                    "repository": {"full_name": REPOSITORY},
                }
            ],
        },
        f"/repos/{REPOSITORY}/commits/{SHA}/check-runs?per_page=100": {
            "check_runs": [
                {
                    "name": "Mobile Release Eligibility",
                    "status": "completed",
                    "conclusion": "success",
                    "head_sha": SHA,
                    "details_url": "https://github.com/BasedHardware/omi/actions/runs/12345/job/67890",
                }
            ],
        },
        f"/repos/{REPOSITORY}/actions/runs/12345": {
            "name": "Mobile App Checks",
            "path": ".github/workflows/mobile-app-checks.yml",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "head_branch": "main",
            "head_sha": SHA,
            "head_repository": {"full_name": REPOSITORY},
            "repository": {"full_name": REPOSITORY},
        },
        f"/repos/{REPOSITORY}/actions/runs/12345/jobs?per_page=100": {
            "jobs": [
                {
                    "id": 67890,
                    "name": "Mobile Release Eligibility",
                    "status": "completed",
                    "conclusion": "success",
                }
            ],
        },
    }


def add_page_two_evidence(data: dict[str, dict[str, object]]) -> None:
    release_path = f"/repos/{REPOSITORY}/actions/runs?head_sha={SHA}&event=push&branch=main&per_page=100"
    checks_path = f"/repos/{REPOSITORY}/commits/{SHA}/check-runs?per_page=100"
    jobs_path = f"/repos/{REPOSITORY}/actions/runs/12345/jobs?per_page=100"

    release = data[release_path]["workflow_runs"][0]
    aggregate = data[checks_path]["check_runs"][0]
    job = data[jobs_path]["jobs"][0]
    data[release_path]["workflow_runs"] = [{} for _ in range(collector.GITHUB_PAGE_SIZE)]
    data[checks_path]["check_runs"] = [{} for _ in range(collector.GITHUB_PAGE_SIZE)]
    data[jobs_path]["jobs"] = [{} for _ in range(collector.GITHUB_PAGE_SIZE)]
    data[f"{release_path}&page=2"] = {"workflow_runs": [release]}
    data[f"{checks_path}&page=2"] = {"check_runs": [aggregate]}
    data[f"{jobs_path}&page=2"] = {"jobs": [job]}


class CollectorTests(unittest.TestCase):
    def test_collects_and_revalidates_exact_success(self) -> None:
        data = responses()
        proof = collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)
        self.assertEqual(proof["source_sha"], SHA)
        self.assertEqual(proof["mobile_aggregate"]["check_name"], "Mobile Release Eligibility")

    def test_collects_first_attempt_main_merge_group_aggregate(self) -> None:
        data = responses()
        data[f"/repos/{REPOSITORY}/actions/runs/12345"].update(
            event="merge_group",
            head_branch=f"gh-readonly-queue/main/pr-123-{SHA}",
        )

        proof = collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)

        self.assertEqual(proof["mobile_aggregate"]["event"], "merge_group")
        self.assertEqual(proof["mobile_aggregate"]["head_sha"], SHA)
        self.assertEqual(proof["mobile_aggregate"]["head_repository"], REPOSITORY)

    def test_collects_workflow_dispatch_mobile_aggregate_for_manual_remint(self) -> None:
        data = responses()
        data[f"/repos/{REPOSITORY}/actions/runs/12345"]["event"] = "workflow_dispatch"

        proof = collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)

        self.assertEqual(proof["mobile_aggregate"]["event"], "workflow_dispatch")

    def android_data(self, event="push"):
        data = responses()
        check = {
            "name": "Android Emulator Acceptance",
            "status": "completed",
            "conclusion": "success",
            "head_sha": SHA,
            "details_url": "https://github.com/BasedHardware/omi/actions/runs/54321/job/98765",
        }
        data[f"/repos/{REPOSITORY}/commits/{SHA}/check-runs?per_page=100"]["check_runs"].append(check)
        data[f"/repos/{REPOSITORY}/actions/runs/54321"] = {
            **data[f"/repos/{REPOSITORY}/actions/runs/12345"],
            "event": event,
        }
        if event == "merge_group":
            data[f"/repos/{REPOSITORY}/actions/runs/54321"]["head_branch"] = f"gh-readonly-queue/main/pr-123-{SHA}"
        data[f"/repos/{REPOSITORY}/actions/runs/54321/jobs?per_page=100"] = {
            "jobs": [{"id": 98765, "name": check["name"], "status": "completed", "conclusion": "success"}],
        }
        return data

    def queue_android_data(self, event="merge_group"):
        data = self.android_data(event)
        check = data[f"/repos/{REPOSITORY}/commits/{SHA}/check-runs?per_page=100"]["check_runs"][-1]
        job = data[f"/repos/{REPOSITORY}/actions/runs/54321/jobs?per_page=100"]["jobs"][0]
        check["name"] = job["name"] = "Android Emulator Acceptance (merge group)"
        job["steps"] = [
            {"name": "Resolve merge-group mobile scope", "status": "completed", "conclusion": "success"},
            {
                "name": "Exercise actual native lifecycle and packaged startup",
                "status": "completed",
                "conclusion": "success",
            },
        ]
        return data, job

    def hotfix_data(self, platform="ios"):
        """A release/ota-* hotfix: off main, manual checks, base under both."""
        data = self.android_data("workflow_dispatch") if platform == "android" else responses()
        data[f"/repos/{REPOSITORY}/compare/{SHA}...{MAIN}"] = {"status": "diverged"}
        data[f"/repos/{REPOSITORY}/compare/{BASE}...{MAIN}"] = {"status": "ahead"}
        data[f"/repos/{REPOSITORY}/compare/{BASE}...{SHA}"] = {"status": "ahead"}
        del data[RELEASE_RUNS_PATH]
        for run_id in ("12345", "54321"):
            run = data.get(f"/repos/{REPOSITORY}/actions/runs/{run_id}")
            if run is not None:
                run.update(event="workflow_dispatch", head_branch="release/ota-3.44.9")
        return data

    def test_collects_release_ota_hotfix_with_patch_base(self):
        for platform in ("ios", "android"):
            with self.subTest(platform=platform):
                data = self.hotfix_data(platform)
                proof = collector.collect_from_github(
                    data.__getitem__, repository=REPOSITORY, source_sha=SHA, platform=platform, patch_base=BASE
                )
                self.assertFalse(proof["current_main"]["source_sha_is_ancestor_of_current_main"])
                self.assertEqual(
                    proof["patch_base"],
                    {"sha": BASE, "is_ancestor_of_current_main": True, "is_ancestor_of_source": True},
                )
                self.assertNotIn("release_eligibility", proof)
                self.assertEqual(proof["mobile_aggregate"]["head_branch"], "release/ota-3.44.9")
                if platform == "android":
                    self.assertEqual(proof["android_acceptance"]["event"], "workflow_dispatch")

    def test_main_source_with_patch_base_uses_the_main_proof(self):
        data = responses()
        proof = collector.collect_from_github(data.__getitem__, repository=REPOSITORY, source_sha=SHA, patch_base=BASE)
        self.assertTrue(proof["current_main"]["source_sha_is_ancestor_of_current_main"])
        self.assertIn("release_eligibility", proof)
        self.assertNotIn("patch_base", proof)

    def test_hotfix_collection_fails_closed(self):
        run_path = f"/repos/{REPOSITORY}/actions/runs/12345"
        android_run_path = f"/repos/{REPOSITORY}/actions/runs/54321"
        cases = (
            ("no patch base", None, None, None),
            ("invalid patch base", None, None, "not-a-sha"),
            ("base off main", f"/repos/{REPOSITORY}/compare/{BASE}...{MAIN}", {"status": "diverged"}, BASE),
            ("base not under source", f"/repos/{REPOSITORY}/compare/{BASE}...{SHA}", {"status": "behind"}, BASE),
            ("base is source", None, None, SHA),
            ("push run", run_path, {"event": "push"}, BASE),
            ("main branch", run_path, {"head_branch": "main"}, BASE),
            ("other branch", run_path, {"head_branch": "feature/ota-1"}, BASE),
            ("empty suffix", run_path, {"head_branch": "release/ota-"}, BASE),
            ("fork", run_path, {"head_repository": {"full_name": "fork/omi"}}, BASE),
            ("no head repository", run_path, {"head_repository": None}, BASE),
            ("rerun", run_path, {"run_attempt": 2}, BASE),
            ("android push run", android_run_path, {"event": "push"}, BASE),
            ("android fork", android_run_path, {"head_repository": {"full_name": "fork/omi"}}, BASE),
            ("android rerun", android_run_path, {"run_attempt": 2}, BASE),
        )
        for name, path, change, base in cases:
            with self.subTest(name=name):
                data = self.hotfix_data("android")
                if path is not None:
                    data[path] = {**data[path], **change}
                with self.assertRaises(collector.AdmissionCollectionError):
                    collector.collect_from_github(
                        data.__getitem__, repository=REPOSITORY, source_sha=SHA, platform="android", patch_base=base
                    )

    def test_android_queue_job_requires_real_emulator_execution(self):
        data, job = self.queue_android_data()
        checks = data[f"/repos/{REPOSITORY}/commits/{SHA}/check-runs?per_page=100"]["check_runs"]
        checks.append({**checks[-1], "name": "Android Emulator Acceptance", "conclusion": "skipped"})
        proof = collector.collect_from_github(
            data.__getitem__, repository=REPOSITORY, source_sha=SHA, platform="android"
        )
        self.assertEqual(proof["android_acceptance"]["check_name"], job["name"])
        self.assertEqual(proof["android_acceptance"]["emulator_step"], job["steps"][1])
        for change in (
            {"emulator_step": None},
            {"emulator_step": {**job["steps"][1], "conclusion": "skipped"}},
            {"event": "workflow_dispatch", "head_branch": "main"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                collector.validate_admission(
                    {**proof, "android_acceptance": {**proof["android_acceptance"], **change}},
                    sha=SHA,
                    repository=REPOSITORY,
                    platform="android",
                )

    def test_android_queue_rejects_wrong_event_job_and_unexecuted_step(self):
        _, job = self.queue_android_data()
        step = job["steps"][1]
        for event, change in (
            ("push", {}),
            ("workflow_dispatch", {}),
            ("merge_group", {"name": "Android Emulator Acceptance"}),
            ("merge_group", {"steps": None}),
            ("merge_group", {"steps": job["steps"][:1]}),
            ("merge_group", {"steps": [{**step, "conclusion": "skipped"}]}),
            ("merge_group", {"steps": [{**step, "conclusion": "failure"}]}),
            ("merge_group", {"steps": [{**step, "status": "in_progress"}]}),
            ("merge_group", {"steps": [step, step]}),
        ):
            with self.subTest(event=event, change=change):
                data, target = self.queue_android_data(event)
                target.update(change)
                with self.assertRaises(collector.AdmissionCollectionError):
                    collector.collect_from_github(
                        data.__getitem__, repository=REPOSITORY, source_sha=SHA, platform="android"
                    )

    def test_android_requires_successful_actual_job_on_exact_main_source(self):
        for event in ("push", "workflow_dispatch", "merge_group"):
            with self.subTest(event=event):
                data = self.android_data(event)
                if event == "workflow_dispatch":
                    # Manual execution emits a second successful aggregate; it
                    # cannot be mistaken for the canonical main-push aggregate.
                    data[f"/repos/{REPOSITORY}/commits/{SHA}/check-runs?per_page=100"]["check_runs"].append(
                        {
                            "name": "Mobile Release Eligibility",
                            "status": "completed",
                            "conclusion": "success",
                            "head_sha": SHA,
                            "details_url": "https://github.com/BasedHardware/omi/actions/runs/54321/job/87654",
                        }
                    )
                    data[f"/repos/{REPOSITORY}/actions/runs/54321/jobs?per_page=100"]["jobs"].append(
                        {
                            "id": 87654,
                            "name": "Mobile Release Eligibility",
                            "status": "completed",
                            "conclusion": "success",
                        }
                    )
                proof = collector.collect_from_github(
                    lambda path: data[path], repository=REPOSITORY, source_sha=SHA, platform="android"
                )
                self.assertEqual(proof["android_acceptance"]["event"], event)
                self.assertEqual(proof["mobile_aggregate"]["event"], "push")

    def test_android_collects_both_required_jobs_from_one_merge_group_run(self):
        data = self.android_data("merge_group")
        data[f"/repos/{REPOSITORY}/actions/runs/12345"].update(
            event="merge_group",
            head_branch=f"gh-readonly-queue/main/pr-123-{SHA}",
        )

        proof = collector.collect_from_github(
            lambda path: data[path], repository=REPOSITORY, source_sha=SHA, platform="android"
        )

        self.assertEqual(proof["mobile_aggregate"]["event"], "merge_group")
        self.assertEqual(proof["android_acceptance"]["event"], "merge_group")

    def test_android_rejects_missing_emulator_acceptance(self):
        with self.assertRaises(collector.AdmissionCollectionError):
            data = responses()
            collector.collect_from_github(
                lambda path: data[path], repository=REPOSITORY, source_sha=SHA, platform="android"
            )

    def test_android_rejects_skipped_job_forged_run_stale_source_and_rerun(self):
        run_path = f"/repos/{REPOSITORY}/actions/runs/54321"
        jobs_path = run_path + "/jobs?per_page=100"
        changes = (
            (run_path, "head_sha", "c" * 40),
            (run_path, "head_branch", "feature"),
            (run_path, "event", "pull_request"),
            (run_path, "event", "schedule"),
            (run_path, "run_attempt", 2),
            (run_path, "path", ".github/workflows/other.yml"),
            (jobs_path, "conclusion", "skipped"),
            (jobs_path, "conclusion", "failure"),
        )
        for path, key, value in changes:
            with self.subTest(key=key, value=value):
                data = self.android_data()
                target = data[path]["jobs"][0] if path == jobs_path else data[path]
                target[key] = value
                with self.assertRaises(collector.AdmissionCollectionError):
                    collector.collect_from_github(
                        lambda request: data[request], repository=REPOSITORY, source_sha=SHA, platform="android"
                    )

    def test_android_merge_group_rejects_fork_and_wrong_queue_branch(self):
        run_path = f"/repos/{REPOSITORY}/actions/runs/54321"
        for key, value in (
            ("head_branch", f"gh-readonly-queue/release/pr-123-{SHA}"),
            ("head_repository", {"full_name": "fork/omi"}),
        ):
            with self.subTest(key=key):
                data = self.android_data("merge_group")
                data[run_path][key] = value
                with self.assertRaises(collector.AdmissionCollectionError):
                    collector.collect_from_github(
                        lambda request: data[request], repository=REPOSITORY, source_sha=SHA, platform="android"
                    )

    def test_rejects_wrong_sha_or_missing_proof(self) -> None:
        data = responses()
        data[RELEASE_RUNS_PATH]["workflow_runs"] = []
        with self.assertRaises(collector.AdmissionCollectionError):
            collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)

    def test_rejects_rerun_and_failed_aggregate(self) -> None:
        data = responses()
        data[RELEASE_RUNS_PATH]["workflow_runs"][0]["run_attempt"] = 2
        with self.assertRaises(collector.AdmissionCollectionError):
            collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)

        data = responses()
        data[f"/repos/{REPOSITORY}/commits/{SHA}/check-runs?per_page=100"]["check_runs"][0]["conclusion"] = "failure"
        with self.assertRaises(collector.AdmissionCollectionError):
            collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)

        data = responses()
        data[f"/repos/{REPOSITORY}/commits/{SHA}/check-runs?per_page=100"]["check_runs"][0]["conclusion"] = "skipped"
        with self.assertRaises(collector.AdmissionCollectionError):
            collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)

    def test_merge_group_rejects_wrong_sha_attempt_branch_fork_and_required_job(self) -> None:
        run_path = f"/repos/{REPOSITORY}/actions/runs/12345"
        jobs_path = run_path + "/jobs?per_page=100"
        cases = (
            (run_path, "head_sha", "c" * 40),
            (run_path, "run_attempt", 2),
            (run_path, "head_branch", f"gh-readonly-queue/release/pr-123-{SHA}"),
            (run_path, "head_branch", "feature"),
            (run_path, "head_repository", {"full_name": "fork/omi"}),
            (run_path, "repository", {"full_name": "fork/omi"}),
            (jobs_path, "conclusion", "failure"),
            (jobs_path, "conclusion", "skipped"),
        )
        for path, key, value in cases:
            with self.subTest(key=key, value=value):
                data = responses()
                data[run_path].update(event="merge_group", head_branch=f"gh-readonly-queue/main/pr-123-{SHA}")
                target = data[jobs_path]["jobs"][0] if path == jobs_path else data[path]
                target[key] = value
                with self.assertRaises(collector.AdmissionCollectionError):
                    collector.collect_from_github(lambda request: data[request], repository=REPOSITORY, source_sha=SHA)

    def test_collects_exact_release_aggregate_and_job_from_page_two(self) -> None:
        data = responses()
        add_page_two_evidence(data)

        proof = collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)

        self.assertEqual(proof["release_eligibility"]["head_sha"], SHA)
        self.assertEqual(proof["mobile_aggregate"]["check_name"], "Mobile Release Eligibility")

    def test_rejects_malformed_or_exhausted_pagination(self) -> None:
        data = responses()
        release_path = RELEASE_RUNS_PATH
        data[release_path]["workflow_runs"] = [{} for _ in range(collector.GITHUB_PAGE_SIZE)]
        data[f"{release_path}&page=2"] = {"workflow_runs": {"unexpected": "object"}}
        with self.assertRaises(collector.AdmissionCollectionError):
            collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)

        data = responses()
        data[release_path]["workflow_runs"] = [{} for _ in range(collector.GITHUB_PAGE_SIZE)]
        for page_number in range(2, collector.MAX_PAGINATION_PAGES + 1):
            data[f"{release_path}&page={page_number}"] = {
                "workflow_runs": [{} for _ in range(collector.GITHUB_PAGE_SIZE)]
            }
        with self.assertRaises(collector.AdmissionCollectionError):
            collector.collect_from_github(lambda path: data[path], repository=REPOSITORY, source_sha=SHA)


if __name__ == "__main__":
    unittest.main()
