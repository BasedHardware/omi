import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from worker_shadow_percent_only import (
    ENV,
    NAMESPACE,
    TARGETS,
    apply,
    inspect,
    inverse_targets,
    plan,
    read_journal,
    require_no_active_canary,
    server_preview,
)


def deployment(name, percent="25", *, generation=1, version="100"):
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": NAMESPACE,
            "uid": name,
            "generation": generation,
            "resourceVersion": version,
        },
        "spec": {
            "replicas": 0,
            "template": {
                "spec": {
                    "containers": [
                        {"name": "sidecar", "image": "example/sidecar:pin"},
                        {"name": "worker", "image": "example/worker:pin", "env": [{"name": ENV, "value": percent}]},
                    ]
                }
            },
        },
    }


class WorkerShadowPercentTests(unittest.TestCase):
    def test_every_direction_refuses_an_active_phrase_boost_canary(self):
        # SCA-9157: Helm copies the primary's live env onto <target>-pb; this writer never moves it.
        canary = {"metadata": {"name": f"{TARGETS[0]}-pb"}, "spec": {"replicas": 1}}
        with self.assertRaisesRegex(ValueError, "active phrase-boost canary"):
            require_no_active_canary(lambda name, verb, *args: canary)
        canary["spec"]["replicas"] = 0
        require_no_active_canary(lambda name, verb, *args: canary)
        require_no_active_canary(lambda name, verb, *args: None)  # absent canary

    def test_preview_is_one_replace_with_uid_resource_version_and_old_entry_tests(self):
        name = TARGETS[0]
        before = deployment(name)
        after = deployment(name, "0")

        def run(deployment_name, verb, *args):
            self.assertEqual((deployment_name, verb), (name, "patch"))
            self.assertEqual(args, ("--type=json", "-p", args[2], "--dry-run=server"))
            patch = json.loads(args[2])
            entry_path = "/spec/template/spec/containers/1/env/0"
            self.assertEqual(
                patch,
                [
                    {"op": "test", "path": "/metadata/uid", "value": name},
                    {"op": "test", "path": "/metadata/resourceVersion", "value": "100"},
                    {"op": "test", "path": "/spec/template/spec/containers/1/name", "value": "worker"},
                    {"op": "test", "path": entry_path, "value": {"name": ENV, "value": "25"}},
                    {"op": "replace", "path": f"{entry_path}/value", "value": "0"},
                ],
            )
            return after

        receipt, _, _ = server_preview(run, name, before, "25", "0")
        self.assertEqual(receipt["afterTemplateSHA256"], inspect(name, after)[0]["templateSHA256"])

    def test_t4_preview_refuses_a_server_admission_change(self):
        def run(name, verb, *args):
            if verb == "get":
                return deployment(name)
            self.assertEqual(args[-1], "--dry-run=server")
            result = deployment(name, "0")
            if name == TARGETS[1]:
                result["spec"]["template"]["spec"]["containers"][0]["image"] = "example/sidecar:other"
            return result

        with self.assertRaisesRegex(ValueError, f"{TARGETS[1]}: server dry-run differs"):
            plan(run, "forward")

    def test_duplicate_env_entry_refuses_patch(self):
        name = TARGETS[0]
        before = deployment(name)
        env = before["spec"]["template"]["spec"]["containers"][1]["env"]
        env.append(copy.deepcopy(env[0]))
        with self.assertRaisesRegex(ValueError, "expected exactly one"):
            server_preview(None, name, before, "25", "0")

    def test_partial_forward_uses_post_forward_identity_and_excludes_unchanged_t4(self):
        primary, t4 = TARGETS
        post_forward = inspect(primary, deployment(primary, "0", generation=2, version="101"))[0]
        t4_before = inspect(t4, deployment(t4))[0]
        journal = {
            "deployments": {
                primary: {"phase": "applied", "postForward": post_forward},
                t4: {"phase": "forwardInFlight", "before": t4_before, "attemptResourceVersion": "100"},
            }
        }
        observed = {
            primary: {**post_forward, "resourceVersion": "102"},
            t4: {**t4_before, "resourceVersion": "103"},
        }
        self.assertEqual(inverse_targets(journal, observed), [primary])

        with self.subTest("attempt still matches current resourceVersion"):
            observed[t4] = t4_before
            with self.assertRaisesRegex(ValueError, "unresolved write"):
                inverse_targets(journal, observed)

        with self.subTest("post-forward identity drift"):
            observed[primary]["generation"] += 1
            with self.assertRaisesRegex(ValueError, "post-forward identity drift"):
                inverse_targets(journal, observed)

    @patch("worker_shadow_percent_only.emit")
    def test_interrupted_t4_inverse_retries_only_t4_at_same_resource_version(self, _emit):
        primary, t4 = TARGETS
        live = {name: deployment(name) for name in TARGETS}
        writes = []
        interrupted = False

        def run(name, verb, *args):
            if verb == "get":
                return copy.deepcopy(live[name])
            before = inspect(name, live[name])[0]
            operations = json.loads(args[2])
            self.assertIn(
                {"op": "test", "path": "/metadata/resourceVersion", "value": before["resourceVersion"]}, operations
            )
            current = operations[-2]["value"]["value"]
            target = operations[-1]["value"]
            self.assertEqual(current, before["percent"])
            result = deployment(
                name, target, generation=before["generation"] + 1, version=str(int(before["resourceVersion"]) + 1)
            )
            if "--dry-run=server" in args:
                return result
            if name == t4 and interrupted:
                self.assertEqual(read_journal(journal)["deployments"][t4]["phase"], "inverseInFlight")
                raise InterruptedError("T4 PATCH unsent")
            live[name] = result
            writes.append((name, current, target))
            return result

        with tempfile.TemporaryDirectory() as directory:
            journal = Path(directory) / "journal.json"
            apply(run, "forward", plan(run, "forward"), journal)
            initial_inverse = plan(run, "inverse", read_journal(journal))
            self.assertEqual(list(initial_inverse["serverDryRun"]), list(TARGETS))
            interrupted = True
            with self.assertRaisesRegex(InterruptedError, "T4 PATCH unsent"):
                apply(run, "inverse", initial_inverse, journal)

            saved = read_journal(journal)
            self.assertEqual(saved["deployments"][primary]["phase"], "reverted")
            t4_record = saved["deployments"][t4]
            self.assertEqual(t4_record["phase"], "inverseInFlight")
            self.assertEqual(inspect(t4, live[t4])[0], t4_record["postForward"])
            self.assertEqual(inspect(t4, live[t4])[0]["resourceVersion"], t4_record["attemptResourceVersion"])

            still_forward = live[t4]
            live[t4] = deployment(t4, "25", generation=3, version="102")
            with self.assertRaisesRegex(ValueError, "post-forward identity drift"):
                plan(run, "inverse", saved)
            live[t4] = still_forward

            interrupted = False
            recovered = plan(run, "inverse", saved)
            self.assertEqual(list(recovered["serverDryRun"]), [t4])
            apply(run, "inverse", recovered, journal)
            self.assertEqual(writes, [(primary, "25", "0"), (t4, "25", "0"), (primary, "0", "25"), (t4, "0", "25")])
            self.assertTrue(
                all(record["phase"] == "reverted" for record in read_journal(journal)["deployments"].values())
            )
            for name in TARGETS:
                self.assertEqual(live[name]["spec"], deployment(name)["spec"])


if __name__ == "__main__":
    unittest.main()
