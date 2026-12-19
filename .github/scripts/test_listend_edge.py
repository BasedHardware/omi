"""No credentials or cluster. Exercise the production chart and final Helm render guard."""

from copy import deepcopy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml

import listend_edge as edge

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "gcr.io/based-hardware/listend@sha256:" + "c" * 64
NEXT = "gcr.io/based-hardware/listend@sha256:" + "e" * 64
CIDR = "10.28.0.0/14"
VALUES = dict(
    image=IMAGE, upstream="ws://prod-omi-backend-listen:8080", replicaCount=8, edgePercent=0,
    negName="live", firebaseProject="based-hardware",
    route=dict(canaryPercent=100, backendService="prod-listend-be", podCIDRs=[CIDR], receiverTrustedCIDRs=[CIDR]),
)


def render(values, *args, env=None):
    return subprocess.check_output(
        ["helm", "template", edge.RELEASE, edge.CHART, "-n", edge.NS, "--is-upgrade", "-f", "-", *args],
        cwd=ROOT, input=json.dumps(values), text=True, env=env,
    )


@unittest.skipUnless(shutil.which("helm"), "requires Helm")
class Upgrade(unittest.TestCase):
    def test_both_directions_through_helm_post_renderer(self):
        cases = [(VALUES | {"edgePercent": start}, mode, IMAGE, VALUES | {"edgePercent": 1 - start})
                 for start, mode in enumerate(("listend-edge-one", "listend-edge-zero"))]
        # Image upgrade and its inverse keep the live edge percentage.
        cases += [(VALUES | {"edgePercent": start}, "listend-image", NEXT, VALUES | {"edgePercent": start, "image": NEXT})
                  for start in (0, 1)]
        cases.append((VALUES | {"image": NEXT}, "listend-image", IMAGE, VALUES))
        for values, mode, image, want in cases:
            original = render(values)
            live = edge.resources(original)
            live["Service"]["spec"]["type"] = "ClusterIP"

            def upgrade(argv, env, check):
                self.assertEqual(argv[:4], ["helm", "upgrade", edge.RELEASE, edge.CHART])
                self.assertNotIn("--install", argv)
                self.assertIn("--no-hooks", argv)
                candidate = json.loads(Path(argv[argv.index("-f") + 1]).read_text())
                self.assertEqual(candidate, want)
                with tempfile.TemporaryDirectory() as tmp:
                    fake = Path(tmp) / "helm"
                    fake.write_text('#!/bin/sh\ntest "$1" = status || exit 1\necho \'{"version":7,"info":{"status":"deployed"}}\'\n')
                    fake.chmod(0o755)
                    renderer = argv[argv.index("--post-renderer") + 1]
                    # Only the renderer's status read should see the fake Helm.
                    env["PATH"] = tmp + os.pathsep + env["PATH"]
                    # Release Eligibility can have Helm 4, whose plugin protocol
                    # injects filename annotations. Feed the final manifest to
                    # the exact executable instead. Keep native flag coverage on
                    # the pinned Helm 3 writer and both repo-checks jobs.
                    if subprocess.check_output(["helm", "version", "--short"], text=True).startswith("v4."):
                        output = subprocess.check_output(
                            [renderer], input=render(candidate), env=env, cwd=ROOT, text=True,
                        )
                    else:
                        output = subprocess.check_output(
                            [shutil.which("helm"), "template", edge.RELEASE, edge.CHART, "-n", edge.NS,
                             "-f", argv[argv.index("-f") + 1], "--post-renderer", renderer], env=env, cwd=ROOT, text=True)
                live["Deployment"] = edge.resources(output)["Deployment"]

            with patch.object(edge, "revision") as status, patch.object(edge, "route", return_value="map"), \
                    patch.object(edge, "get", side_effect=lambda kind, name: live[kind]), \
                    patch.object(edge, "read", side_effect=[json.dumps(values), original, "ready"]), \
                    patch.object(edge, "promotion") as gate, patch.object(edge, "run_upgrade", side_effect=upgrade), \
                    patch.object(edge, "pod_uids", return_value={"old"}), patch.object(edge, "drained") as drain:
                edge.change(mode, image, 7)
                self.assertEqual(gate.call_count, int(mode == "listend-edge-one"))
                self.assertEqual([c.args for c in status.call_args_list], [(7,), (8,)])
                self.assertEqual(drain.call_args.args[1:], ({"old"}, image))
                self.assertEqual(live["Deployment"]["spec"]["template"]["spec"]["containers"][0]["image"], image)

    def test_drift_rejected_in_final_render_and_live_objects(self):
        baseline = edge.resources(render(VALUES))
        live = deepcopy(baseline)
        live["Service"]["spec"]["ports"][0]["port"] = 9090
        with patch.object(edge, "get", side_effect=lambda kind, name: live[kind]), self.assertRaises(ValueError):
            edge.check_live(baseline)
        with tempfile.NamedTemporaryFile(mode="w") as proof:
            json.dump(baseline, proof)
            proof.flush()
            with patch.dict(os.environ, LISTEND_PROOF=proof.name, LISTEND_REVISION="7"):
                for drift in (dict(image=IMAGE[:-1] + "d"), dict(replicaCount=9), dict(negName="other"),
                              dict(route=VALUES["route"] | {"canaryPercent": 25}), dict(podMonitoring=False),
                              dict(autoscaling={"enabled": True})):
                    with self.subTest(drift=drift), self.assertRaisesRegex(ValueError, "unrelated"):
                        edge.post_render(render(VALUES | drift))
                with self.assertRaisesRegex(ValueError, "unrelated"):
                    edge.post_render(render(VALUES).replace("ws://prod-omi-backend-listen", "ws://elsewhere"))
                with patch.object(edge, "read", return_value='{"version":8,"info":{"status":"deployed"}}'), \
                        self.assertRaisesRegex(ValueError, "stale"):
                    edge.post_render(render(VALUES))


class Guards(unittest.TestCase):
    def test_manifest_runners_match_listend_helm(self):
        def helm_pin(workflow, job):
            jobs = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text())["jobs"]
            steps = jobs[job]["steps"]
            setup, = [s for s in steps if s.get("uses", "").startswith("azure/setup-helm@")]
            return setup["with"]["version"]

        release = helm_pin("gcp_backend_listen_helm.yml", "apply-listend-dark")
        self.assertTrue(release.startswith("v3."), release)
        for job in ("main-push-manifest", "hygiene"):
            self.assertEqual(helm_pin("repo-checks.yml", job), release, job)

    def test_external_route_must_remain_dedicated(self):
        root = "https://www.googleapis.com/compute/v1/projects/based-hardware/global/backendServices/"
        rules = [dict(priority=i, matchRules=[dict(fullPathMatch=path)], service=root + "incumbent")
                 for i, path in enumerate(("/v4/listen", "/v3/listen", "/v4/web/listen", "/v4/live-words"))]
        snapshot = dict(name=edge.URL_MAP, fingerprint="fp",
                        hostRules=[dict(hosts=["api.omi.me"], pathMatcher="api")],
                        pathMatchers=[dict(name="api", routeRules=rules)])
        with patch.object(edge, "read", return_value=json.dumps(snapshot)), self.assertRaises(ValueError):
            edge.route()
        rules[0]["service"] = root + "custom-domains-api-omi-me-listend-49a4-be"
        with patch.object(edge, "read", return_value=json.dumps(snapshot)):
            self.assertEqual(edge.route(), "fp")
        rules[0]["routeAction"] = {"weightedBackendServices": []}
        with patch.object(edge, "read", return_value=json.dumps(snapshot)), self.assertRaises(ValueError):
            edge.route()

    def test_only_opposite_live_revision(self):
        for version, status in ((8, "deployed"), (7, "pending-upgrade")):
            with patch.object(edge, "read", return_value=json.dumps(dict(version=version, info=dict(status=status)))), \
                    self.assertRaisesRegex(ValueError, "stale"):
                edge.change("listend-edge-one", IMAGE, 7)
        for bad in (dict(edgePercent=1), dict(edgePercent=2), dict(replicaCount=0), dict(negName=""),
                    dict(image="latest"), dict(upstream="ws://elsewhere")):
            with patch.object(edge, "revision"), patch.object(edge, "route"), \
                    patch.object(edge, "read", return_value=json.dumps(VALUES | bad)), self.assertRaises(ValueError):
                edge.change("listend-edge-one", IMAGE, 7)

    def test_image_mode_requires_a_new_pinned_digest(self):
        for image, live in ((IMAGE, VALUES), ("gcr.io/based-hardware/listend:latest", VALUES),
                            (NEXT, VALUES | {"image": "latest"}), (NEXT, VALUES | {"replicaCount": 0})):
            with self.subTest(image=image), patch.object(edge, "revision"), patch.object(edge, "route"), \
                    patch.object(edge, "read", return_value=json.dumps(live)), self.assertRaises(ValueError):
                edge.change("listend-image", image, 7)

    def test_drain_waits_for_previous_pods_then_checks_image(self):
        pod = dict(metadata=dict(uid="new", labels={}), status=dict(conditions=[dict(type="Ready", status="True")]),
                   spec=dict(containers=[dict(name="listend", image=NEXT)]))
        with patch.object(edge, "pod_uids", side_effect=[{"old", "new"}, {"new"}]), \
                patch.object(edge, "ready_pods", return_value=[pod]), patch.object(edge.time, "sleep") as nap:
            edge.drained({"app": "listend"}, {"old"}, NEXT)
            self.assertEqual(nap.call_count, 1)
        with patch.object(edge, "pod_uids", return_value={"new"}), patch.object(edge, "ready_pods", return_value=[pod]), \
                self.assertRaisesRegex(ValueError, "target image"):
            edge.drained({"app": "listend"}, {"old"}, IMAGE)
        with patch.object(edge, "pod_uids", return_value={"old"}), patch.object(edge.time, "sleep"), \
                self.assertRaisesRegex(ValueError, "draining"):
            edge.drained({"app": "listend"}, {"old"}, NEXT, timeout=0)

    def test_receiver_and_scrape_must_be_ready(self):
        relay = dict(status=dict(podIP="10.28.1.1"), spec=dict(containers=[
            dict(name="listend", image=IMAGE, env=[dict(name=edge.EDGE, value="0")])]))
        env = dict(LISTEN_EDGE_ENABLED="1", LISTEN_EDGE_SHADOW_VAD="true", LISTEN_EDGE_TRUSTED_CIDRS=CIDR)
        labels = dict(app="receiver")
        service = dict(spec=dict(selector=labels, ports=[dict(port=8080, targetPort="http")]))
        for bad in ({}, dict(LISTEN_EDGE_ENABLED="0"), dict(LISTEN_EDGE_SHADOW_VAD=""),
                    dict(LISTEN_EDGE_TRUSTED_CIDRS="0.0.0.0/0"), dict(drop="omi_listen_edge_.*"),
                    dict(age=500), dict(missing=True), dict(peer="10.32.1.1")):
            relay["status"]["podIP"] = bad.get("peer", "10.28.1.1")
            receiver = dict(metadata=dict(name="pod", labels=labels), spec=dict(containers=[
                dict(name="backend-listen", env=[dict(name=k, value=bad.get(k, v)) for k, v in env.items()
                                                  if bad.get(k, v)])]))
            endpoint = dict(port="http", path="/metrics", interval="120s", metricRelabeling=[
                dict(action="drop", sourceLabels=["__name__"], regex=bad.get("drop", "other"))])
            monitor = dict(spec=dict(selector=dict(matchLabels=labels), endpoints=[endpoint]))
            sample = dict(metric=dict(pod="pod"), value=[0, str(time.time() - bad.get("age", 0))])
            data = dict(status="success", data=dict(result=[] if bad.get("missing") else [sample]))
            with self.subTest(bad=bad), patch.object(edge, "ready_pods", side_effect=[[relay], [receiver]]), \
                    patch.object(edge, "get", side_effect=[service, monitor]), patch.object(edge, "read", return_value="fake"), \
                    patch.object(edge.urllib.request, "urlopen", return_value=io.StringIO(json.dumps(data))):
                if bad:
                    with self.assertRaises(ValueError):
                        edge.promotion(VALUES, {})
                else:
                    edge.promotion(VALUES, {})


if __name__ == "__main__":
    unittest.main()
