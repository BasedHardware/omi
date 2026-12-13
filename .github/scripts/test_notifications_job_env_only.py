#!/usr/bin/env python3
"""Exercise the env-only notifications job path against a Cloud Run v2 API double (SCA-5350)."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend/scripts"))
sys.path.insert(0, str(ROOT / ".github/scripts"))

import notifications_job_env_only as env_only
import notifications_job_image_only as base
from test_notifications_job_image_only import CloudRun

VALIDATE = base.JOB + "?validateOnly=true"
APPLY = base.JOB + "?validateOnly=false"


def keys(job):
    return env_only.key_state(job)


class EnvOnlyTest(unittest.TestCase):
    def setUp(self):
        self.api = CloudRun()

    def change(self, mode, direction, generation="66", receipt=None):
        return env_only.change_env(self.api, mode=mode, direction=direction, generation=generation, receipt=receipt)

    def test_forward_and_inverse_round_trip_exactly_the_two_keys(self):
        before = copy.deepcopy(self.api.job)
        receipt = self.change("env-only-validate", "forward")
        self.assertEqual(self.api.job, before)
        self.assertEqual(receipt["terminal"], True)
        self.assertEqual(receipt["applied"], False)
        # Forward validation also server-validates the inverse (the live config, keys absent) before any write.
        self.assertEqual([p[0] for p in self.api.patches], [VALIDATE, VALIDATE])
        inverse_body = self.api.patches[1][1]
        self.assertEqual(env_only.key_state(inverse_body), {name: None for name in env_only.KEYS})
        base.assert_projection(inverse_body, before)
        self.assertTrue(receipt["inverse_validate_operation"])

        applied = self.change("env-only-apply", "forward", receipt=receipt)
        self.assertEqual(applied["applied_generation"], "67")
        self.assertEqual(self.api.patches[-1][0], APPLY)
        self.assertEqual(self.api.patches[-1][1]["etag"], "etag-66")
        self.assertEqual(
            keys(self.api.job),
            {name: {"name": name, "value": "off"} for name in env_only.KEYS},
        )
        self.assertEqual(base.app_container(self.api.job)["image"], base.app_container(before)["image"])
        self.assertEqual(env_only.without_keys(self.api.job), env_only.without_keys(before))

        inverse = self.change("env-only-validate", "inverse", generation="67")
        self.change("env-only-apply", "inverse", generation="67", receipt=inverse)
        self.assertEqual(keys(self.api.job), {name: None for name in env_only.KEYS})
        base.assert_projection(self.api.job, before)
        self.assertEqual(self.api.writes, 2)

    def test_stale_etag_fails_closed_without_retry(self):
        receipt = self.change("env-only-validate", "forward")
        self.api.race_on_apply = True
        with self.assertRaisesRegex(ValueError, "operation failed"):
            self.change("env-only-apply", "forward", receipt=receipt)
        self.assertEqual(self.api.writes, 0)
        self.assertEqual(sum(p[0] == APPLY for p in self.api.patches), 1)
        self.assertEqual(keys(self.api.job), {name: None for name in env_only.KEYS})

    def test_moved_generation_or_config_rejects_the_receipt(self):
        receipt = self.change("env-only-validate", "forward")
        with self.assertRaisesRegex(ValueError, "validation receipt"):
            self.change("env-only-apply", "forward", receipt=dict(receipt, applied=True))
        self.assertEqual(self.api.writes, 0)
        with self.assertRaisesRegex(ValueError, "pre-apply inverse validation"):
            self.change("env-only-apply", "forward", receipt=dict(receipt, inverse_validate_operation=None))
        moved = dict(receipt, generation="65")
        with self.assertRaisesRegex(ValueError, "validation receipt"):
            self.change("env-only-apply", "forward", receipt=moved)
        self.api.job["template"]["template"]["timeout"] = "60s"
        with self.assertRaisesRegex(ValueError, "validation receipt"):
            self.change("env-only-apply", "forward", receipt=receipt)
        with self.assertRaisesRegex(ValueError, "generation differs"):
            self.change("env-only-validate", "forward", generation="65")
        self.assertEqual(self.api.writes, 0)

    def test_validation_that_changes_anything_else_fails_closed(self):
        self.api.drift_validation = base.app_container(self.api.job)["image"]
        with self.assertRaisesRegex(ValueError, "drift"):
            self.change("env-only-validate", "forward")
        self.assertEqual(self.api.writes, 0)

    def test_wrong_live_state_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Inverse requires"):
            self.change("env-only-validate", "inverse")
        base.app_container(self.api.job)["env"].append({"name": "CALLS_RECAP_MODE", "value": "on"})
        with self.assertRaisesRegex(ValueError, "Forward requires"):
            self.change("env-only-validate", "forward")

    def test_etag_moving_during_validation_fails_closed(self):
        class Racing(CloudRun):
            gets = 0

            def __call__(self, path, body=None):
                if path == base.JOB:
                    self.gets += 1
                    if self.gets == 2:
                        self.job["etag"] = "concurrent-etag"
                return super().__call__(path, body)

        self.api = Racing()
        with self.assertRaisesRegex(ValueError, "etag changed during validation"):
            self.change("env-only-validate", "forward")
        self.assertEqual(self.api.writes, 0)


    def test_workflow_gates_and_isolates_the_env_only_job(self):
        workflow = (ROOT / ".github/workflows/gcp_notifications_job.yml").read_text()
        self.assertIn("options: [full, image-only-validate, image-only-apply, image-only-rollback, env-only-validate, env-only-apply]", workflow)
        self.assertIn("group: deploy-cloud-run-notifications-job-${{ github.event.inputs.environment }}", workflow)
        env_only = workflow.split("\n  env-only:\n", 1)[1]
        self.assertNotIn("\n  image-only:\n", env_only)
        self.assertIn("    if: startsWith(inputs.mode, 'env-only-')", env_only)
        self.assertIn("    environment: prod", env_only)
        for line in ('test "$GITHUB_REF" = refs/heads/main', 'test "$TARGET_ENVIRONMENT" = prod',
                     'test "$GCP_PROJECT" = based-hardware', 'env-only-validate) test -z "$VALIDATION_RUN" ;;'):
            self.assertIn(line, env_only)
        self.assertIn("- name: Read the successful env-only validation receipt\n        if: inputs.mode == 'env-only-apply'", env_only)
        self.assertIn("run: python3 backend/scripts/notifications_job_env_only.py", env_only)
        for forbidden in ("docker", "build-push-action", "deploy-cloudrun", "scheduler_reconcile", "gcloud monitoring",
                          "gcloud logging", "attach_cloud_run_gmp_sidecar", "jobs run", "gcloud run", "notifications_job_image_only"):
            self.assertNotIn(forbidden, env_only)


if __name__ == "__main__":
    unittest.main()
