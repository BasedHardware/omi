"""Exercise the primary-only worker env CAS against private, synthetic Kubernetes objects."""

import copy
import importlib.util
import json
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / ".github/scripts"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    spec = importlib.util.spec_from_file_location("worker_env_primary", TOOLS / "worker_env_primary.py")
    env = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(env)

DIGEST = "sha256:" + "a" * 64
T4_DIGEST = "sha256:" + "c" * 64
UID = "80db3851-b9b5-4b56-8e8e-1f80b8f3d8ff"
PRIVATE = "fixture-private-binding"
KEY = "BUCKET_AUDIO_DERIVED"
BUCKET = "omi-audio-derived-uc1"
FORWARD = {"key": KEY, "from": "", "to": BUCKET}
MUTATING = {"patch", "apply", "replace", "edit", "delete", "set", "scale", "rollout", "create", "label", "annotate"}


def omitempty(entry):
    return {name: value for name, value in entry.items() if not (name == "value" and value == "")}


def reviewed(path):
    return (ROOT / path).read_text(encoding="utf-8")


def workload(kind, name, image_digest=DIGEST, bucket=""):
    api_version = "apps/v1" if kind == "Deployment" else "batch/v1"
    entries = [{"name": "BATCH_PIPELINE_UID_ALLOWLIST", "value": PRIVATE}]
    if bucket is not None:
        # Live shape (prod read 2026-12-10T00:04Z): the API server omits an empty value.
        entries.append(omitempty({"name": KEY, "value": bucket}))
    entries.append({"name": "BATCH_PIPELINE_WORKER_PIPELINE_DEPTH", "value": "3"})
    template = {
        "spec": {"containers": [{"name": "worker", "image": f"{env.REPOSITORY}@{image_digest}", "env": entries}]}
    }
    spec = {"template": template}
    if kind == "Deployment":
        spec.update(
            replicas=12,
            strategy={"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 0, "maxUnavailable": 1}},
        )
    else:
        spec = {"jobTemplate": {"spec": spec}}
    return {
        "apiVersion": api_version,
        "kind": kind,
        "metadata": {
            "namespace": env.NAMESPACE,
            "name": name,
            "uid": UID,
            "resourceVersion": "47",
            "generation": 9,
        },
        "spec": spec,
        "status": {"readyReplicas": 12},
    }


def env_entries(obj):
    return env.pod_spec(obj)["containers"][0]["env"]


def bucket_of(obj):
    values = [entry.get("value", "") for entry in env_entries(obj) if entry["name"] == KEY]
    return values[0] if values else None


class Cluster:
    def __init__(self, bucket=""):
        self.primary = workload("Deployment", env.TARGET, bucket=bucket)
        self.siblings = [
            workload(kind, name, image_digest=T4_DIGEST if name == env.T4 else DIGEST, bucket="")
            for kind, name in env.SIBLINGS
        ]
        self.siblings[0]["spec"]["replicas"] = 0
        self.commands = []
        self.receipts = []
        self.previews = []
        self.writes = []
        self.waits = []
        self.patch_admission = {}
        self.t4_admission = {}
        self.t4_reads = 0
        self.wait_results = []
        self.write_errors = []
        self.canaries = []

    @property
    def t4(self):
        return self.siblings[0]

    def call(self, *args):
        self.commands.append(args)
        # Fail the test outright on any mutating call that names the T4 fallback, whatever the guard did.
        assert not (args[0] in MUTATING and any(env.T4 in str(a) for a in args)), args
        if args == env.PB_LIST:
            return {"items": copy.deepcopy(self.canaries)}
        if args[:3] == ("get", "deployment", env.TARGET):
            return copy.deepcopy(self.primary)
        if args[:3] == ("get", "deployment", env.T4):
            self.t4_reads += 1
            if self.t4_reads in self.t4_admission:
                self.t4_admission[self.t4_reads](self.t4)
            return copy.deepcopy(self.t4)
        if args[0] == "get":
            # kubectl returns a bare object, not a List, when one named resource is requested.
            return copy.deepcopy(self.siblings[0]) if len(self.siblings) == 1 else {"items": copy.deepcopy(self.siblings)}
        assert args[:5] == ("patch", "deployment", env.TARGET, "--type=json", "-p"), args
        ops = json.loads(args[5])
        preview = "--dry-run=server" in args
        requests = self.previews if preview else self.writes
        requests.append(ops)
        if not preview and self.write_errors:
            raise self.write_errors.pop(0)
        result = copy.deepcopy(self.primary)
        for op in ops:
            *segments, leaf = op["path"][1:].split("/")
            node = result
            for segment in segments:
                node = node[int(segment) if isinstance(node, list) else segment]
            if isinstance(node, list):
                leaf = int(leaf)
            if op["op"] == "test":
                if isinstance(node, list) and leaf >= len(node) or node[leaf] != op["value"]:
                    raise ValueError("Kubernetes CAS conflict")
            elif op["op"] == "replace":
                node[leaf] = op["value"]
            elif op["op"] == "add":
                assert isinstance(node, list) and leaf <= len(node)
                node.insert(leaf, op["value"])
            else:
                assert op["op"] == "remove"
                del node[leaf]
        # The API server stores and returns env entries with an empty value dropped.
        for container in env.pod_spec(result)["containers"]:
            container["env"] = [omitempty(entry) for entry in container.get("env", [])]
        admission = self.patch_admission.get(len(self.previews) + len(self.writes))
        if admission:
            admission(result)
        if not preview:
            result["metadata"]["resourceVersion"] = str(int(result["metadata"]["resourceVersion"]) + 1)
            result["metadata"]["generation"] += 1
            self.primary = copy.deepcopy(result)
        return result

    def emit(self, receipt):
        self.commands.append("receipt")
        self.receipts.append(receipt)

    def wait(self, timeout):
        self.commands.append("rollout wait")
        self.waits.append(timeout)
        if self.wait_results:
            outcome = self.wait_results.pop(0)
            if callable(outcome):
                outcome(self)
            elif outcome:
                raise ValueError("worker rollout wait failed")
        # A finished roll advances status, and with it resourceVersion, without a spec write.
        self.primary["metadata"]["resourceVersion"] = str(int(self.primary["metadata"]["resourceVersion"]) + 5)

    def execute(self, *, operation="plan", change=FORWARD, digest=DIGEST, uid=UID, version="47", read=reviewed):
        env.execute(operation, change, digest, uid, version, self.emit, read=read, run=self.call, wait=self.wait)


class WorkerEnvPrimaryTest(unittest.TestCase):
    def assertNoT4Write(self, cluster):
        for command in cluster.commands:
            if isinstance(command, tuple) and command[0] != "get":
                self.assertEqual(command[2], env.TARGET)
        self.assertEqual(cluster.t4["metadata"]["generation"], 9)
        self.assertEqual(bucket_of(cluster.t4), "")

    def test_plan_sends_two_server_dry_runs_and_never_writes(self):
        cluster = Cluster()
        cluster.execute()
        forward, composed = cluster.previews
        self.assertEqual(composed[: len(forward)], forward)
        path = forward[-1]["path"]
        self.assertEqual(path, "/spec/template/spec/containers/0/env/1")
        # The test matches the live value-less entry; the replace writes the whole entry.
        self.assertEqual(
            forward[-2:],
            [
                {"op": "test", "path": path, "value": {"name": KEY}},
                {"op": "replace", "path": path, "value": {"name": KEY, "value": BUCKET}},
            ],
        )
        self.assertEqual(
            composed[len(forward) :],
            [
                {"op": "test", "path": path, "value": {"name": KEY, "value": BUCKET}},
                {"op": "replace", "path": path, "value": {"name": KEY}},
            ],
        )
        self.assertEqual(cluster.writes, [])
        self.assertEqual(cluster.waits, [])
        self.assertEqual(bucket_of(cluster.primary), "")
        self.assertNotIn(PRIVATE, json.dumps([cluster.receipts, cluster.previews]))
        receipt = cluster.receipts[0]
        self.assertEqual(receipt["forward"], {"key": KEY, "before": "", "after": BUCKET, "only_spec_change": path})
        self.assertEqual(
            json.loads(receipt["inverse_dispatch"]["worker_env_change"]), {"key": KEY, "from": BUCKET, "to": ""}
        )
        self.assertEqual(receipt["inverse_dispatch"]["expected_worker_uid"], UID)
        self.assertEqual(receipt["inverse_dispatch"]["expected_worker_digest"], DIGEST)
        self.assertEqual(receipt["t4_untouched"]["generation"], 9)
        self.assertEqual(receipt["preserved_sibling_templates"], [f"Deployment/{env.T4}"])
        self.assertNoT4Write(cluster)

    def test_active_phrase_boost_canary_refuses_before_any_dry_run(self):
        # SCA-9157: Helm copies the primary's live env onto <target>-pb; this writer never moves it.
        cluster = Cluster()
        canary = workload("Deployment", f"{env.TARGET}-pb")
        cluster.canaries = [canary]
        with self.assertRaisesRegex(ValueError, "active phrase-boost canary"):
            cluster.execute(operation="apply")
        self.assertEqual((cluster.previews, cluster.writes), ([], []))
        canary["spec"]["replicas"] = 0
        cluster.execute()  # a canary scaled to 0 never blocks
        self.assertEqual(len(cluster.previews), 2)

    def test_apply_writes_the_rehearsed_patch_waits_and_changes_only_the_env_entry(self):
        cluster = Cluster()
        before = copy.deepcopy(cluster.primary)
        cluster.execute(operation="apply")
        self.assertEqual(cluster.writes, [cluster.previews[0]])
        self.assertEqual([op["op"] for op in cluster.writes[0]], ["test"] * 5 + ["replace"])
        self.assertEqual(cluster.waits, [env.ROLLOUT_TIMEOUT])
        self.assertEqual(bucket_of(cluster.primary), BUCKET)
        expected = copy.deepcopy(before["spec"])
        self.assertEqual(env_entries(before)[1], {"name": KEY})
        env_entries({"kind": "Deployment", "spec": expected})[1] = {"name": KEY, "value": BUCKET}
        self.assertEqual(cluster.primary["spec"], expected)
        readback = cluster.receipts[-1]
        self.assertEqual(readback["phase"], "rollout readback")
        self.assertEqual(readback["value"], BUCKET)
        self.assertEqual(readback["inverse_dispatch"]["expected_worker_resource_version"], "53")
        self.assertNoT4Write(cluster)

    def test_absent_entry_is_added_and_the_composed_inverse_removes_it(self):
        cluster = Cluster(bucket=None)
        cluster.execute(operation="apply", change={"key": KEY, "from": None, "to": BUCKET})
        forward, composed = cluster.previews
        self.assertEqual(
            forward[-1], {"op": "add", "path": forward[-1]["path"], "value": {"name": KEY, "value": BUCKET}}
        )
        self.assertEqual(composed[-1], {"op": "remove", "path": forward[-1]["path"]})
        self.assertEqual(env_entries(cluster.primary)[-1], {"name": KEY, "value": BUCKET})
        self.assertNoT4Write(cluster)

    def test_inverse_dispatch_restores_empty_or_absent(self):
        for target in ("", None):
            with self.subTest(target=target):
                cluster = Cluster(bucket=BUCKET)
                cluster.execute(operation="apply", change={"key": KEY, "from": BUCKET, "to": target})
                self.assertEqual(bucket_of(cluster.primary), target)
                self.assertEqual(len(env_entries(cluster.primary)), 3 if target == "" else 2)
                if target == "":
                    # The server stores the restored empty value as the value-less live shape.
                    self.assertEqual(env_entries(cluster.primary)[1], {"name": KEY})
                    self.assertEqual(cluster.writes[0][-1]["value"], {"name": KEY})
                self.assertNoT4Write(cluster)

    def test_value_less_live_entry_round_trips_to_the_exact_live_spec(self):
        # Prod 2026-12-10T00:04Z: the primary holds {"name": "BUCKET_AUDIO_DERIVED"} with no value member.
        cluster = Cluster()
        live = copy.deepcopy(cluster.primary)
        self.assertEqual(env_entries(live)[1], {"name": KEY})
        admitted = []
        original = cluster.call

        def recording(*args):
            result = original(*args)
            if args[0] == "patch":
                admitted.append(result)
            return result

        cluster.call = recording
        cluster.execute()
        forward, restored = admitted
        self.assertEqual(env_entries(forward)[1], {"name": KEY, "value": BUCKET})
        self.assertEqual(restored["spec"], live["spec"])
        self.assertEqual(env.project(live, 0, 1, KEY, BUCKET)["spec"], forward["spec"])
        self.assertEqual(env.project(forward, 0, 1, KEY, "")["spec"], live["spec"])

    def test_explicit_empty_value_member_fails_closed(self):
        # A server never returns "value": "" (omitempty); if it did, the stored-form test op refuses the write.
        cluster = Cluster()
        env_entries(cluster.primary)[1] = {"name": KEY, "value": ""}
        with self.assertRaisesRegex(ValueError, "CAS conflict"):
            cluster.execute(operation="apply")
        self.assertEqual(cluster.writes, [])

    def test_cas_mismatches_refuse_before_any_patch(self):
        for kwargs, message in (
            ({"uid": "005980ad-2c1b-4265-b3b4-30957ab9a423"}, "UID changed"),
            ({"version": "48"}, "resourceVersion changed"),
            ({"digest": "sha256:" + "b" * 64}, "expected digest"),
            ({"change": {"key": KEY, "from": None, "to": BUCKET}}, "not the expected null"),
            ({"change": {"key": KEY, "from": BUCKET, "to": ""}}, "not the expected"),
        ):
            with self.subTest(kwargs=kwargs):
                cluster = Cluster()
                with self.assertRaisesRegex(ValueError, message):
                    cluster.execute(operation="apply", **kwargs)
                self.assertEqual(cluster.previews, [])
                self.assertEqual(cluster.writes, [])

    def test_invalid_inputs_refuse_before_kubernetes(self):
        for kwargs in (
            {"operation": "write"},
            {"digest": "latest"},
            {"uid": "wrong"},
            {"version": ""},
            {"change": {"key": "BUCKET_AUDIO_DERIVED_X", "from": "", "to": BUCKET}},
            {"change": {"key": "BATCH_PIPELINE_ENABLED", "from": "true", "to": "false"}},
            {"change": {"key": KEY, "from": "", "to": "attacker-bucket"}},
            {"change": {"key": KEY, "from": "", "to": ""}},
            {"change": {"key": KEY, "from": None, "to": None}},
            {"change": {"key": KEY, "from": BUCKET, "to": BUCKET}},
            {"change": {"key": KEY, "from": "other", "to": ""}},
            {"change": {"key": KEY, "from": "", "to": BUCKET, "extra": 1}},
            {"change": [KEY, "", BUCKET]},
        ):
            with self.subTest(kwargs=kwargs):
                cluster = Cluster()
                with self.assertRaises(ValueError):
                    cluster.execute(**kwargs)
                self.assertEqual(cluster.commands, [])

    def test_admission_url_rollback_moves_only_between_unset_and_the_reviewed_host(self):
        # SCA-5987 Track 1A rollback: the CAS writer returns authorize-compute to backend-sync.
        key = "BATCH_PIPELINE_ADMISSION_API_URL"
        integration = "https://backend-integration-hhibjajaja-uc.a.run.app"
        for change in ({"key": key, "from": integration, "to": None}, {"key": key, "from": "", "to": integration}):
            self.assertEqual(env.reviewed_change(change, reviewed), (key, change["from"], change["to"]))
        for bad in (
            {"key": key, "from": integration, "to": "https://backend-sync-hhibjajaja-uc.a.run.app"},
            {"key": key, "from": "", "to": "https://attacker.example"},
        ):
            with self.assertRaises(ValueError):
                env.reviewed_change(bad, reviewed)

    def test_dispatch_grant_window_moves_only_to_a_reviewed_0_15_or_60(self):
        # SCA-5987 PR C: David's recorded window (60 s) is the reviewed production value, so the writer
        # moves only unset <-> "60"; any other reviewed value would allow only unset <-> itself.
        key = "BATCH_PIPELINE_DISPATCH_GRANT_MAX_AGE_SECONDS"
        for change in ({"key": key, "from": None, "to": "60"}, {"key": key, "from": "60", "to": None}):
            self.assertEqual(env.reviewed_change(change, reviewed), (key, change["from"], change["to"]))
        for to in ("15", "0"):
            with self.assertRaises(ValueError):
                env.reviewed_change({"key": key, "from": None, "to": to}, reviewed)
        prod = "".join(
            line
            for line in reviewed(env.PROD_VALUES).splitlines(keepends=True)
            if not line.startswith("dispatchGrantMaxAgeSeconds:")
        )
        for value in ("0", "15", "60"):
            read = lambda path, value=value: (
                prod + f'dispatchGrantMaxAgeSeconds: "{value}"\n' if path == env.PROD_VALUES else reviewed(path)
            )
            for change in ({"key": key, "from": None, "to": value}, {"key": key, "from": value, "to": None}):
                self.assertEqual(env.reviewed_change(change, read), (key, change["from"], change["to"]))
            with self.assertRaises(ValueError):
                env.reviewed_change({"key": key, "from": None, "to": "30" if value != "30" else "15"}, read)
        for bad in ("30", "120", "true", " 15", "15 ", "060"):
            read = lambda path, bad=bad: (
                prod + f'dispatchGrantMaxAgeSeconds: "{bad}"\n' if path == env.PROD_VALUES else reviewed(path)
            )
            with self.assertRaises(ValueError):
                env.reviewed_change({"key": key, "from": None, "to": bad}, read)

    def test_phrase_boosting_arms_only_from_a_reviewed_true(self):
        key = "BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED"
        prod = "".join(
            line
            for line in reviewed(env.PROD_VALUES).splitlines(keepends=True)
            if not line.startswith("parakeetPhraseBoostingEnabled:")
        )
        with self.assertRaises(ValueError):
            env.reviewed_change(
                {"key": key, "from": None, "to": "true"}, lambda path: prod if path == env.PROD_VALUES else reviewed(path)
            )
        for value, admitted in (("true", True), ("false", False), ("1", False), ("True", False)):
            read = lambda path, value=value: (
                prod + f'parakeetPhraseBoostingEnabled: "{value}"\n' if path == env.PROD_VALUES else reviewed(path)
            )
            for change in ({"key": key, "from": None, "to": value}, {"key": key, "from": value, "to": ""}):
                if admitted:
                    self.assertEqual(env.reviewed_change(change, read), (key, change["from"], change["to"]))
                else:
                    with self.assertRaises(ValueError):
                        env.reviewed_change(change, read)

    def test_cloud_admission_gate_moves_between_false_and_true(self):
        # SCA-10944 / R-20261223-01: the prod chart and the live primary hold literal "false" when off.
        key = "CLOUD_ADMISSION_GATE_ENABLED"
        for change in (
            {"key": key, "from": "false", "to": "true"},
            {"key": key, "from": "true", "to": "false"},
            {"key": key, "from": "", "to": "true"},
            {"key": key, "from": None, "to": "true"},
        ):
            self.assertEqual(env.reviewed_change(change, reviewed), (key, change["from"], change["to"]))
        for bad in (
            {"key": key, "from": "false", "to": "True"},
            {"key": key, "from": "false", "to": "1"},
            {"key": key, "from": "0", "to": "true"},
            {"key": key, "from": "true", "to": "True"},
            {"key": key, "from": "", "to": "false"},
        ):
            with self.assertRaises(ValueError):
                env.reviewed_change(bad, reviewed)

    def test_private_archive_bucket_moves_only_between_unset_and_the_reviewed_value(self):
        key, value = "BUCKET_PRIVATE_CLOUD_SYNC", "omi-private-cloud-sync"
        change = {"key": key, "from": None, "to": value}
        self.assertEqual(env.reviewed_change(change, reviewed), (key, None, value))
        with self.assertRaises(ValueError):
            env.reviewed_change({"key": key, "from": None, "to": "other-bucket"}, reviewed)

    def test_value_comes_only_from_the_reviewed_chart(self):
        def chart(**files):
            return lambda path: files[path] if path in files else reviewed(path)

        prod = reviewed(env.PROD_VALUES)
        template = reviewed(env.TEMPLATE)
        line = env.ALLOWLIST[KEY][1]
        for name, read in (
            ("other value", chart(**{env.PROD_VALUES: prod.replace(BUCKET, "omi-audio-other")})),
            ("missing key", chart(**{env.PROD_VALUES: prod.replace("audioDerivedBucket:", "#")})),
            ("duplicate key", chart(**{env.PROD_VALUES: prod + 'audioDerivedBucket: "omi-audio-derived-uc1"\n'})),
            ("unrendered", chart(**{env.TEMPLATE: template.replace(line, "")})),
            (
                "default set",
                chart(
                    **{
                        env.BASE_VALUES: reviewed(env.BASE_VALUES).replace(
                            'audioDerivedBucket: ""', 'audioDerivedBucket: "x-bucket"'
                        )
                    }
                ),
            ),
        ):
            with self.subTest(name=name):
                cluster = Cluster()
                with self.assertRaises(ValueError):
                    cluster.execute(read=read)
                self.assertEqual(cluster.commands, [])
        # A different reviewed value is the only one admitted from that source.
        cluster = Cluster()
        other = chart(**{env.PROD_VALUES: prod.replace(BUCKET, "omi-audio-other")})
        cluster.execute(read=other, change={"key": KEY, "from": "", "to": "omi-audio-other"})
        self.assertEqual(len(cluster.previews), 2)

    def test_guard_refuses_every_write_but_a_primary_json_patch(self):
        calls = []
        run = env.guarded(lambda *args: calls.append(args) or {})
        for args in (
            ("patch", "deployment", env.T4, "--type=json", "-p", "[]"),
            ("patch", "deployment/" + env.T4, "--type=json", "-p", "[]"),
            ("patch", "deployment", env.TARGET, "--type=merge", "-p", "{}"),
            ("patch", "deployment", env.TARGET, "--type=json", "-p", "[]", "deployment", env.T4),
            ("apply", "-f", "chart.yaml"),
            ("delete", "deployment", env.TARGET),
            ("set", "env", "deployment/" + env.TARGET, "X=1"),
            ("rollout", "restart", "deployment/" + env.TARGET),
        ):
            with self.subTest(args=args):
                with self.assertRaisesRegex(ValueError, "only the primary"):
                    run(*args)
        self.assertEqual(calls, [])
        run("get", "deployment", env.T4, "-o", "json")
        run("patch", "deployment", env.TARGET, "--type=json", "-p", "[]", "-o", "json")
        self.assertEqual(len(calls), 2)

    def test_invalid_live_spec_refuses(self):
        for change in (
            lambda obj: obj["spec"]["strategy"].update(type="Recreate"),
            lambda obj: obj["spec"]["strategy"]["rollingUpdate"].update(maxSurge=1),
            lambda obj: obj["spec"]["strategy"]["rollingUpdate"].update(maxUnavailable=2),
            lambda obj: obj["spec"].update(paused=True),
            lambda obj: obj["metadata"].update(name=env.T4),
            lambda obj: env_entries(obj).append({"name": KEY, "value": ""}),
            lambda obj: env_entries(obj)[1].update(value=None, valueFrom={"configMapKeyRef": {}}),
            lambda obj: env_entries(obj)[1].update(valueFrom={"configMapKeyRef": {}}),
            lambda obj: env_entries(obj)[1].update(value=7),
            lambda obj: env.pod_spec(obj)["containers"].append(copy.deepcopy(env.pod_spec(obj)["containers"][0])),
        ):
            with self.subTest(change=change):
                cluster = Cluster()
                change(cluster.primary)
                with self.assertRaises(ValueError):
                    cluster.execute(operation="apply")
                self.assertEqual(cluster.previews, [])
                self.assertEqual(cluster.writes, [])

    def test_each_server_dry_run_refuses_extra_changes(self):
        for phase in (1, 2):
            for change in (
                lambda obj: obj["spec"]["strategy"]["rollingUpdate"].update(maxUnavailable="50%"),
                lambda obj: env.pod_spec(obj)["containers"][0].update(image=env.REPOSITORY + "@sha256:" + "b" * 64),
                lambda obj: env_entries(obj)[0].update(value="injected"),
                lambda obj: env_entries(obj)[2].update(value="4"),
                lambda obj: obj["spec"].update(replicas=11),
            ):
                with self.subTest(phase=phase, change=change):
                    cluster = Cluster()
                    cluster.patch_admission[phase] = change
                    with self.assertRaises(ValueError):
                        cluster.execute(operation="apply")
                    self.assertEqual(cluster.writes, [])

    def test_t4_drift_before_the_write_refuses(self):
        for read in (2, 3):
            with self.subTest(read=read):
                cluster = Cluster()
                cluster.t4_admission[read] = lambda t4: t4["metadata"].update(generation=10)
                with self.assertRaisesRegex(ValueError, "T4 fallback drift"):
                    cluster.execute(operation="apply")
                self.assertEqual(cluster.writes, [])

    def test_t4_status_only_change_is_not_drift(self):
        cluster = Cluster()
        cluster.t4_admission[4] = lambda t4: t4["metadata"].update(resourceVersion="900")
        cluster.execute(operation="apply")
        self.assertEqual(bucket_of(cluster.primary), BUCKET)

    def test_t4_drift_after_the_roll_fails_loudly_and_runs_the_inverse(self):
        cluster = Cluster()
        cluster.t4_admission[4] = lambda t4: env.pod_spec(t4)["containers"][0].update(
            image=f"{env.REPOSITORY}@{DIGEST}"
        )
        with self.assertRaisesRegex(ValueError, "T4 fallback drift after the primary roll; inverse written"):
            cluster.execute(operation="apply")
        self.assertEqual(len(cluster.writes), 2)
        inverse = cluster.writes[1]
        self.assertEqual([op["path"] for op in inverse[:2]], ["/metadata/uid", "/metadata/resourceVersion"])
        entry = inverse[3]["path"]
        self.assertEqual(inverse[2], {"op": "test", "path": entry, "value": {"name": KEY, "value": BUCKET}})
        self.assertEqual(inverse[3], {"op": "replace", "path": inverse[3]["path"], "value": {"name": KEY}})
        self.assertEqual(env_entries(cluster.primary)[1], {"name": KEY})
        self.assertEqual(bucket_of(cluster.primary), "")
        self.assertEqual(cluster.waits, [env.ROLLOUT_TIMEOUT, env.INVERSE_WAIT])
        self.assertEqual(cluster.receipts[-1]["phase"], "inverse after failed apply")

    def test_rollout_failure_runs_the_inverse_under_cas(self):
        cluster = Cluster()
        cluster.wait_results = [True, False]
        with self.assertRaisesRegex(ValueError, "rollout wait failed or timed out; inverse written; prior value"):
            cluster.execute(operation="apply")
        self.assertEqual(bucket_of(cluster.primary), "")
        self.assertEqual(cluster.primary["metadata"]["generation"], 11)

    def test_inverse_survives_an_hpa_rescale_during_the_failed_roll(self):
        cluster = Cluster()

        def rescaled_and_failed(c):
            c.primary["spec"]["replicas"] = 14
            c.primary["metadata"]["generation"] += 1
            raise ValueError("worker rollout wait failed")

        cluster.wait_results = [rescaled_and_failed]
        with self.assertRaisesRegex(ValueError, "inverse written; prior value rolled out"):
            cluster.execute(operation="apply")
        self.assertEqual(bucket_of(cluster.primary), "")
        self.assertEqual(cluster.primary["spec"]["replicas"], 14)

    def test_inverse_retries_status_races_and_reports_a_slow_inverse_roll(self):
        cluster = Cluster()
        cluster.wait_results = [True, True]
        original = cluster.call
        raced = []

        def racing(*args):
            if args[0] == "patch" and "--dry-run=server" not in args and len(cluster.writes) == 1 and not raced:
                raced.append(True)
                cluster.writes.append(json.loads(args[5]))
                raise ValueError("Kubernetes CAS conflict")
            return original(*args)

        cluster.call = racing
        with self.assertRaisesRegex(ValueError, "rollout still in progress"):
            cluster.execute(operation="apply")
        self.assertEqual(bucket_of(cluster.primary), "")

    def test_inverse_refused_when_the_primary_moved_past_the_write(self):
        cluster = Cluster()

        def failed_and_moved(c):
            env_entries(c.primary)[2]["value"] = "4"
            c.primary["metadata"]["generation"] += 1
            raise ValueError("worker rollout wait failed")

        cluster.wait_results = [failed_and_moved]
        with self.assertRaisesRegex(ValueError, "primary moved past the forward write"):
            cluster.execute(operation="apply")
        self.assertEqual(len(cluster.writes), 1)
        self.assertEqual(bucket_of(cluster.primary), BUCKET)

    def test_forward_conflict_is_never_retried_or_inverted(self):
        cluster = Cluster()
        cluster.write_errors = [ValueError("Kubernetes CAS conflict")]
        with self.assertRaisesRegex(ValueError, "CAS conflict"):
            cluster.execute(operation="apply")
        self.assertEqual(len(cluster.writes), 1)
        self.assertEqual(cluster.waits, [env.ROLLOUT_TIMEOUT])
        self.assertEqual(bucket_of(cluster.primary), "")

    def test_post_rollout_allows_replica_scaling_but_refuses_template_drift(self):
        cluster = Cluster()
        cluster.wait_results = [lambda c: c.primary["spec"].update(replicas=14)]
        cluster.execute(operation="apply")

        cluster = Cluster()
        cluster.wait_results = [lambda c: env_entries(c.primary)[2].update(value="4")]
        with self.assertRaisesRegex(ValueError, "post-rollout primary drift; inverse not attempted"):
            cluster.execute(operation="apply")
        self.assertEqual(len(cluster.writes), 1)


class WorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = yaml.load((ROOT / ".github/workflows/gcp_diarizer.yml").read_text(), Loader=yaml.BaseLoader)
        cls.steps = cls.workflow["jobs"]["deploy"]["steps"]

    def step(self, name):
        return next(s for s in self.steps if s.get("name") == name)

    def test_env_step_guards_controls_and_outlives_both_waits(self):
        step = self.step("Rehearse or apply the production primary worker env CAS")
        self.assertEqual(step["if"], "inputs.mode == 'worker-env-primary' && inputs.worker_dry_run != true")
        self.assertGreater(int(step["timeout-minutes"]) * 60, env.ROLLOUT_TIMEOUT + 30 + env.INVERSE_WAIT + 30 + 60)
        self.assertLessEqual(int(step["timeout-minutes"]), int(self.workflow["jobs"]["deploy"]["timeout-minutes"]))
        for control in (
            ".github/workflows/gcp_diarizer.yml",
            ".github/scripts/worker_env_primary.py",
            ".github/scripts/worker_depth_only.py",
            ".github/scripts/worker_image_only.py",
            "backend/scripts/deploy_status_report.py",
        ):
            self.assertIn(control, step["run"])
        self.assertIn('git diff --exit-code --quiet "$GITHUB_WORKFLOW_SHA" "$REVIEWED_SOURCE"', step["run"])
        self.assertIn('worker_env_primary.py "$ENV_OPERATION" --source "$REVIEWED_SOURCE"', step["run"])
        self.assertNotIn("helm", step["run"])
        names = [s.get("name") for s in self.steps]
        for gate in (
            "Select merged production source and image tag",
            "Verify serving Firestore indexes",
            "Get GKE credentials",
        ):
            self.assertLess(names.index(gate), names.index(step["name"]))
        health = self.step("Verify worker env apply pod health")
        self.assertEqual(names.index(health["name"]), names.index(step["name"]) + 1)
        self.assertEqual(
            health["if"],
            "inputs.mode == 'worker-env-primary' && inputs.depth_operation == 'apply' && inputs.worker_dry_run != true",
        )
        self.assertNotIn("continue-on-error", health)

    def test_env_mode_never_builds_renders_helm_or_rolls_t4(self):
        for name in (
            "Build and Push Docker image",
            "Verify promoted worker digest",
            "Deploy Diarizer to GKE cluster using Helm",
            "Verify rollout",
            "Generate deployment summary",
            "Notify deployment status on Telegram",
        ):
            self.assertIn("inputs.mode != 'worker-env-primary'", self.step(name)["if"], name)
        configure = next(s for s in self.steps if s.get("run", "").strip() == "gcloud auth configure-docker")
        self.assertIn("inputs.mode != 'worker-env-primary'", configure["if"])
        for name in ("Deploy worker image preserving live runtime", "Dry-run worker image preserving live runtime"):
            self.assertIn("inputs.preserve_live_worker == true", self.step(name)["if"])
        # Same workflow-level lock as image rolls and the depth CAS.
        self.assertNotIn("concurrency", self.workflow["jobs"]["deploy"])
        group = self.workflow["concurrency"]["group"]
        self.assertIn(
            "format('deploy-gke-{0}-{1}', github.event.inputs.service || 'diarizer', "
            "github.event.inputs.environment)",
            group,
        )
        self.assertIn("github.event.inputs.mode == 'publish-only'", group)
        self.assertNotIn("worker-env-primary", group)

    def test_rehearsal_job_rejects_the_env_change_input(self):
        step = self.workflow["jobs"]["worker-env-rehearsal"]["steps"][0]
        self.assertIn("inputs.worker_env_change", step["env"]["DEPTH_INPUTS"])

    def test_dispatch_gate(self):
        first = next(step for step in self.steps if step.get("name") == "Validate Environment Input")
        self.assertIn("bash .github/deploy-inputs/.github/scripts/validate_deploy_inputs.sh", first["run"])
        fields = {
            "DEPTH_OPERATION": "plan",
            "ENV_CHANGE": json.dumps(FORWARD),
            "EXPECTED_WORKER_DIGEST": DIGEST,
            "EXPECTED_WORKER_UID": UID,
            "EXPECTED_WORKER_RESOURCE_VERSION": "47",
            "MODE": "worker-env-primary",
            "GITHUB_REF": "refs/heads/main",
            "SERVICE": "batch-pipeline-worker",
            "SOURCE_REF": "a" * 40,
        }

        script = "bash " + shlex.quote(str(TOOLS / "validate_deploy_inputs.sh"))

        def invoke(environment="prod", **changes):
            return subprocess.run(
                ["bash", "-e", "-c", script],
                env={**fields, "DEPLOY_ENVIRONMENT": environment, **changes},
                capture_output=True,
            )

        self.assertEqual(invoke().returncode, 0)
        self.assertEqual(invoke(DEPTH_OPERATION="apply").returncode, 0)
        for changes in (
            {"environment": "development"},
            {"GITHUB_REF": "refs/heads/other"},
            {"SERVICE": "diarizer"},
            {"BREAK_GLASS_LOCK": "true"},
            {"DRY_RUN": "true"},
            {"PRESERVE_LIVE": "true"},
            {"ROLLBACK_RECEIPT": "{}"},
            {"LIVE_BASELINE": "{}"},
            {"CANDIDATE_DIGEST": DIGEST},
            {"RELEASE_VERSION": "legacy"},
            {"TARGET_DEPTH": "4"},
            {"EXPECTED_CURRENT_DEPTH": "3"},
            {"SOURCE_REF": "main"},
            {"ENV_CHANGE": ""},
            {"EXPECTED_WORKER_RESOURCE_VERSION": ""},
            {"DEPTH_OPERATION": "invalid"},
            {"T4_OPERATION": "apply"},
            {"ENV_BASELINE": "{}"},
        ):
            with self.subTest(changes=changes):
                self.assertNotEqual(invoke(**changes).returncode, 0)
        # Every other deploy-job mode keeps admitting its own inputs and refuses the change input.
        base = {
            "DEPLOY_ENVIRONMENT": "prod",
            "GITHUB_REF": "refs/heads/main",
            "SERVICE": "batch-pipeline-worker",
            "SOURCE_REF": "a" * 40,
            "DEPTH_OPERATION": "plan",
        }
        depth = {
            key: fields[key]
            for key in ("EXPECTED_WORKER_DIGEST", "EXPECTED_WORKER_UID", "EXPECTED_WORKER_RESOURCE_VERSION")
        }
        for mode, extra in (
            ("standard", {}),
            ("publish-only", {}),
            ("worker-t4-repin", {"CANDIDATE_DIGEST": DIGEST, "LIVE_BASELINE": "{}"}),
            ("worker-depth-only", {"TARGET_DEPTH": "4", "EXPECTED_CURRENT_DEPTH": "3", **depth}),
        ):
            with self.subTest(mode=mode):
                admitted = {**base, "MODE": mode, **extra}
                run = lambda variables: subprocess.run(["bash", "-e", "-c", script], env=variables, capture_output=True)
                self.assertEqual(run(admitted).returncode, 0)
                self.assertNotEqual(run({**admitted, "ENV_CHANGE": fields["ENV_CHANGE"]}).returncode, 0)


if __name__ == "__main__":
    unittest.main()
