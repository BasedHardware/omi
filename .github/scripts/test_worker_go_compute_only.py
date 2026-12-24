"""Hermetic tests for .github/scripts/worker_go_compute_only.py CAS forward and rollback paths."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import worker_go_compute_only as mod


def make_deployment(name: str, env: list[dict], *, uid: str = "uid-1", rv: str = "10", gen: int = 1) -> dict:
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": mod.NAMESPACE,
            "uid": f"{uid}-{name}",
            "resourceVersion": rv,
            "generation": gen,
        },
        "spec": {
            "template": {
                "spec": {
                    "containers": [
                        {
                            "name": "worker",
                            "image": "gcr.io/based-hardware/batch-pipeline-worker@sha256:" + "a" * 64,
                            "env": copy.deepcopy(env),
                        }
                    ]
                }
            }
        },
    }


def apply_json_patch(obj: dict, patch: list[dict]) -> dict:
    doc = copy.deepcopy(obj)

    def resolve(root, pointer):
        parts = pointer.lstrip("/").split("/")
        cur = root
        for part in parts[:-1]:
            cur = cur[int(part)] if isinstance(cur, list) else cur[part]
        return cur, parts[-1]

    for op in patch:
        parent, key = resolve(doc, op["path"])
        kind = op["op"]
        if kind == "test":
            actual = parent[int(key)] if isinstance(parent, list) else parent[key]
            if actual != op["value"]:
                raise ValueError(f"test failed at {op['path']}")
        elif kind == "add":
            if isinstance(parent, list) and key == "-":
                parent.append(copy.deepcopy(op["value"]))
            else:
                parent[key] = copy.deepcopy(op["value"])
        elif kind == "replace":
            if isinstance(parent, list):
                parent[int(key)] = copy.deepcopy(op["value"])
            else:
                parent[key] = copy.deepcopy(op["value"])
        elif kind == "remove":
            if isinstance(parent, list):
                parent.pop(int(key))
            else:
                del parent[key]
        else:
            raise ValueError(f"unsupported op {kind}")
    return doc


class FakeCluster:
    def __init__(self, initial: dict[str, dict]):
        self.objs = copy.deepcopy(initial)

    def run(self, name: str, verb: str, *args: str) -> dict:
        if verb == "get":
            return copy.deepcopy(self.objs[name])
        if verb == "patch":
            idx = args.index("-p")
            patch = json.loads(args[idx + 1])
            dry_run = "--dry-run=server" in args
            updated = apply_json_patch(self.objs[name], patch)
            if not dry_run:
                updated["metadata"]["generation"] += 1
                updated["metadata"]["resourceVersion"] = str(int(updated["metadata"]["resourceVersion"]) + 1)
                self.objs[name] = copy.deepcopy(updated)
            return updated
        raise AssertionError(f"unexpected verb {verb}")


class WorkerGoComputeOnlyTest(unittest.TestCase):
    def test_every_direction_refuses_an_active_phrase_boost_canary(self):
        # SCA-9157: Helm copies the primary's live env onto <target>-pb; this writer never moves it.
        canary = {"metadata": {"name": mod.PB_TARGET}, "spec": {"replicas": 1}}
        with self.assertRaisesRegex(ValueError, "active phrase-boost canary"):
            mod.require_no_active_canary(lambda name, verb, *args: canary)
        canary["spec"]["replicas"] = 0
        mod.require_no_active_canary(lambda name, verb, *args: canary)
        mod.require_no_active_canary(lambda name, verb, *args: None)  # absent canary

    def test_forward_from_absent_and_inverse_removes_added_keys(self):
        base_env = [
            {"name": "BATCH_PIPELINE_UID_ALLOWLIST", "valueFrom": {"secretKeyRef": {"name": "s", "key": "k"}}},
            {"name": "BATCH_PIPELINE_API_URL", "value": "https://backend-sync-hhibjajaja-uc.a.run.app"},
        ]
        cluster = FakeCluster({name: make_deployment(name, base_env) for name in mod.TARGETS})
        journal = Path(self._testMethodName + ".journal.json")
        self.addCleanup(lambda: journal.unlink(missing_ok=True))

        admitted = mod.plan(cluster.run, "forward")
        mod.apply(cluster.run, "forward", admitted, journal)

        for name in mod.TARGETS:
            env = {e["name"]: e for e in cluster.objs[name]["spec"]["template"]["spec"]["containers"][0]["env"]}
            self.assertEqual(env["BATCH_PIPELINE_GO_COMPUTE_ENABLED"]["value"], "1")
            self.assertEqual(env["BATCH_PIPELINE_GO_COMPUTE_URL"]["value"], mod.GO_COMPUTE_ORIGIN)
            self.assertEqual(env["BATCH_PIPELINE_GO_COMPUTE_AUDIENCE"]["value"], mod.GO_COMPUTE_ORIGIN)
            self.assertIn("BATCH_PIPELINE_UID_ALLOWLIST", env)

        inv_admitted = mod.plan(cluster.run, "inverse", mod.read_journal(journal))
        mod.apply(cluster.run, "inverse", inv_admitted, journal)

        for name in mod.TARGETS:
            env = cluster.objs[name]["spec"]["template"]["spec"]["containers"][0]["env"]
            self.assertEqual(env, base_env)

    def test_forward_from_disabled_zero_and_inverse_restores_zero(self):
        base_env = [
            {"name": "BATCH_PIPELINE_GO_COMPUTE_ENABLED", "value": "0"},
            {"name": "BATCH_PIPELINE_GO_COMPUTE_URL", "value": "https://old.example"},
        ]
        cluster = FakeCluster({name: make_deployment(name, base_env) for name in mod.TARGETS})
        journal = Path(self._testMethodName + ".journal.json")
        self.addCleanup(lambda: journal.unlink(missing_ok=True))

        admitted = mod.plan(cluster.run, "forward")
        mod.apply(cluster.run, "forward", admitted, journal)
        inv_admitted = mod.plan(cluster.run, "inverse", mod.read_journal(journal))
        mod.apply(cluster.run, "inverse", inv_admitted, journal)

        for name in mod.TARGETS:
            env = cluster.objs[name]["spec"]["template"]["spec"]["containers"][0]["env"]
            self.assertEqual(env, base_env)

    def test_refuses_forward_when_already_enabled_or_drifted(self):
        enabled_env = [{"name": k, "value": v} for k, v in mod.DESIRED_FORWARD]
        cluster = FakeCluster({name: make_deployment(name, enabled_env) for name in mod.TARGETS})
        with self.assertRaisesRegex(ValueError, "expected Go compute disabled or absent"):
            mod.plan(cluster.run, "forward")

        absent_cluster = FakeCluster({name: make_deployment(name, []) for name in mod.TARGETS})
        admitted = mod.plan(absent_cluster.run, "forward")
        absent_cluster.objs[mod.TARGETS[0]]["spec"]["template"]["spec"]["containers"][0]["env"].append(
            {"name": "UNRELATED", "value": "drift"}
        )
        journal = Path(self._testMethodName + ".journal.json")
        self.addCleanup(lambda: journal.unlink(missing_ok=True))
        with self.assertRaisesRegex(ValueError, "admitted Deployment identity drift"):
            mod.apply(absent_cluster.run, "forward", admitted, journal)


if __name__ == "__main__":
    unittest.main()
