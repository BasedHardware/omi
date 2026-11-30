import copy
import json
import unittest

from worker_shadow_percent_only import ENV, NAMESPACE, TARGETS, inspect, inverse_targets, plan, server_preview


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


if __name__ == "__main__":
    unittest.main()
