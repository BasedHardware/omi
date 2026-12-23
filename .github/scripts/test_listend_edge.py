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
from types import SimpleNamespace
from unittest.mock import patch

import yaml

import listend_edge as edge
import listend_edge_guard as guard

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
    def test_zero_direct_preserves_legacy_manifest_and_refuses_activation(self):
        self.assertEqual(render(VALUES), render(VALUES | {"directPercent": 0}))
        for bad in (1, 0.5, False, "0", -1, None):
            with self.subTest(bad=bad), self.assertRaises(subprocess.CalledProcessError):
                render(VALUES | {"directPercent": bad})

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

    def test_image_and_edge_modes_refuse_direct_drift(self):
        name = "LISTEND_DIRECT_PERCENT"
        zero = {"name": name, "value": "0"}
        edge.require_proxy({"env": [zero]})
        edge.require_proxy({})
        for relay in ({"envFrom": [{"configMapRef": {"name": "unknown"}}]},
                      {"env": [zero, zero]}, {"env": [{"name": name, "valueFrom": {}}]},
                      {"env": [{"name": name, "value": "1"}]}):
            with self.subTest(relay=relay), self.assertRaisesRegex(ValueError, "direct admission disabled"):
                edge.require_proxy(relay)
        for bad in (True, 1, "0", None):
            with patch.object(edge, "revision"), patch.object(edge, "route"), \
                    patch.object(edge, "read", return_value=json.dumps(VALUES | {"directPercent": bad})), \
                    patch.object(edge, "run_upgrade") as upgrade, self.assertRaisesRegex(ValueError, "direct admission"):
                edge.change("listend-image", NEXT, 7)
            upgrade.assert_not_called()

    def test_indirect_direct_setting_refused_on_deployment_old_and_new_pods(self):
        pod = dict(metadata=dict(uid="old"), spec=dict(containers=[dict(name="listend", image=IMAGE)]))
        expected = {"Deployment": {"spec": {"template": deepcopy(pod)}}}
        edge.container(pod, "listend")["envFrom"] = [{"configMapRef": {"name": "unknown"}}]
        with patch.object(edge, "get", return_value={"spec": {"template": pod}}), self.assertRaisesRegex(
                ValueError, "direct admission disabled"):
            edge.check_live(expected)
        with patch.object(edge, "get", return_value={"items": [pod]}), self.assertRaisesRegex(
                ValueError, "direct admission disabled"):
            edge.pod_uids({"app": "listend"})
        with patch.object(edge, "pod_uids", return_value={"new"}), patch.object(edge, "ready_pods", return_value=[pod]), \
                self.assertRaisesRegex(ValueError, "direct admission disabled"):
            edge.drained({"app": "listend"}, {"old"}, IMAGE)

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


class Guard(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.args = SimpleNamespace(image=IMAGE, source="b" * 40, control="a" * 40, revision=7,
                                    kill_file=Path(temp.name).resolve() / "stop")
        self.zero = (7, "deployed", IMAGE, 0)
        self.one = (8, "deployed", IMAGE, 1)
        token = patch.object(guard, "gmp_token", return_value="fake")
        token.start()
        self.addCleanup(token.stop)
        self.clock = 1000000
        self.posts = []
        # The shared comparator lives in Release's workspace. CI uses a
        # constant historical series, whose p90 is the same constant.
        self.comparator = SimpleNamespace(
            same_hour_samples=lambda pairs, end: [v for t, v in pairs if t < end],
            p90=lambda series: series[0], MIN_BASELINE_SAMPLES=5,
            masked=lambda start, rolls: 0 <= start - rolls[0] < 3600,
            fault_reasons=lambda v: ["5xx"] if v["http_5xx"] > 0.005 * v["requests"] else [],
        )

    def sleep(self, seconds):
        self.clock += seconds

    def read(self, *cmd):
        if cmd[:4] == ("gh", "api", "-X", "POST"):
            self.posts.append(cmd)
            return '{"workflow_run_id": 123}'
        self.assertEqual(cmd[2], guard.REPO + "/commits/main")
        return self.args.control

    def run_guard(self, changes):
        def samples(name, query, start, end, token):
            default = dict(failures=0.01, first_text=5, reconnects=0.1, close_errors=0, requests=1000,
                           http_5xx=0, receiver_up=1, relay_up=1, batches=200, compared=10000, mismatch=1,
                           edge_live=100, edge_failed=1, batch_failed=0, edge_ends=100,
                           edge_texts=100, edge_reconnects=0.1, edge_first_text=5)
            point = default[name]
            series = {t: point for t in range(start, end, guard.DAY)}
            index = (self.clock - 1000000) // guard.POLL - 1
            value = changes[index].get(name, point) if index >= 0 else point
            if value is not None:
                series[end] = value
            return series

        fake = SimpleNamespace(monotonic=lambda: self.clock, time=lambda: self.clock, sleep=self.sleep)
        with patch.object(guard, "time", fake), patch.object(guard, "VERIFY_SECONDS", guard.POLL * len(changes)), \
                patch.object(guard, "live", side_effect=[self.zero, self.one, self.one]), \
                patch.object(guard, "read", self.read), patch.object(guard, "samples", samples), \
                patch("builtins.print"):
            return guard.watch(self.args, self.comparator)

    def test_healthy_and_masked_noise_finish_without_dispatch(self):
        self.assertEqual(self.run_guard([dict(close_errors=5, reconnects=0.2)] * 4), 0)
        self.assertEqual(self.posts, [])

    def test_three_bad_reads_dispatch_exact_inverse_once(self):
        self.assertEqual(self.run_guard([dict(batches=0), dict(mismatch=10), dict(http_5xx=6), {}]), 1)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0][4], "repos/BasedHardware/omi/actions/workflows/gcp_backend_listen_helm.yml/dispatches")
        self.assertEqual([x for x in self.posts[0] if "=" in x], [
            "ref=main", "return_run_details=true", "inputs[environment]=prod", "inputs[branch]=main",
            "inputs[mode]=listend-edge-zero", "inputs[expected_sha]=" + self.args.control,
            "inputs[helm_revision]=8", "inputs[listend_image]=" + IMAGE, "inputs[listend_source_sha]=" + self.args.source,
        ])

    def test_edge_only_faults_trip_with_flat_fleet_and_matching_vad(self):
        for change in (dict(edge_live=0, edge_failed=0), dict(edge_failed=10), dict(batch_failed=1)):
            with self.subTest(change=change):
                self.clock = 1000000
                self.posts.clear()
                self.assertEqual(self.run_guard([change] * 3), 1)
                self.assertEqual(len(self.posts), 1)

    def test_edge_only_regressions_and_sparse_samples_trigger_inverse(self):
        for name, value in dict(edge_first_text=8, edge_reconnects=0.5,
                                edge_live=19, edge_ends=19, edge_texts=19).items():
            with self.subTest(name=name):
                self.clock = 1000000
                self.posts.clear()
                prefix = [{}] * 38 if name == "edge_reconnects" else []
                self.assertEqual(self.run_guard(prefix + [{name: value}] * 3), 1)
                self.assertEqual(len(self.posts), 1)

    def test_edge_selectors_do_not_pool_direct_sessions(self):
        for name, query in guard.EDGE.items():
            self.assertIn("omi_listen_edge_", query, name)
            self.assertNotIn("omi_listen_rollout_", query, name)
        for name in ("edge_reconnects", "edge_ends"):
            self.assertIn("max by (backend,revision,outcome)", guard.EDGE[name])

    def test_flapping_resets_streak(self):
        bad = dict(failures=0.02)
        self.assertEqual(self.run_guard([bad, bad, {}, bad, bad, {}]), 0)
        self.assertEqual(self.posts, [])

    def test_missing_is_unhealthy_even_during_deploy_mask(self):
        for name in guard.SOCKET | guard.CURRENT | guard.EDGE:
            with self.subTest(name=name):
                self.clock = 1000000
                self.posts.clear()
                self.assertEqual(self.run_guard([{name: None}] * 3), 1)
                self.assertEqual(len(self.posts), 1)

    def test_noisy_close_errors_after_mask_and_user_latency_during_mask(self):
        self.assertEqual(self.run_guard([{}] * 35 + [dict(close_errors=3)] * 3), 1)
        self.clock = 1000000
        self.assertEqual(self.run_guard([dict(first_text=6)] * 3), 1)

    def test_kill_switch_revokes_write_even_after_third_read(self):
        def stop_before_dispatch(*cmd):
            if cmd[:2] == ("gh", "api"):
                self.args.kill_file.touch()
            return Guard.read(self, *cmd)

        with patch.object(self, "read", stop_before_dispatch), self.assertRaisesRegex(ValueError, "disabled"):
            self.run_guard([dict(compared=0)] * 3)
        self.assertEqual(self.posts, [])

    def test_private_stop(self):
        path = self.args.kill_file
        with self.assertRaises(ValueError):
            guard.check_stop(Path("stop"))
        path.symlink_to("absent")
        with self.assertRaises(ValueError):
            guard.check_stop(path)
        path.unlink()
        path.parent.chmod(0o755)
        with self.assertRaises(ValueError):
            guard.check_stop(path)

    def test_projection_only(self):
        state = dict(revision=7, status="deployed", image=IMAGE, edgePercent=0)
        key = "prod-omi-backend/prod-omi-listend"
        with patch.object(subprocess, "check_output", return_value=json.dumps({key: state})) as reader:
            with self.assertRaises(ValueError):
                guard.live("another-release")
            reader.assert_not_called()
            self.assertEqual(guard.live(), self.zero)
            self.assertEqual(reader.call_args.args, ([guard.READER],))
            reader.return_value = json.dumps({"prod-omi-backend/another-release": state})
            with self.assertRaises(ValueError):
                guard.live()
            for extra in (dict(values={}), dict(revision=True), dict(edgePercent=False),
                          dict(image="latest"), dict(status="failed")):
                reader.return_value = json.dumps({key: state | extra})
                with self.assertRaises(ValueError):
                    guard.live()

    def test_preflight_no_writer(self):
        def scrape(name, query, start, end, token):
            return {end: 1} if name != missing else {}

        with patch.object(guard, "live", return_value=self.zero), patch.object(guard, "read", self.read), \
                patch.object(guard, "samples", scrape), patch.dict(os.environ, OMI_PROMETHEUS_TOKEN="fixture"), \
                patch.object(guard, "timed_observation", return_value=[]) as baseline, patch("builtins.print"):
            for missing in ("relay_up", "receiver_up"):
                self.assertEqual(guard.preflight(self.args, self.comparator), 1)
            baseline.assert_not_called()
            missing = None
            self.assertEqual(guard.preflight(self.args, self.comparator), 0)
            baseline.assert_called_once_with(self.comparator, None)
        self.assertEqual(self.posts, [])

    def test_full_supervised_window_and_expiry(self):
        fake = SimpleNamespace(monotonic=lambda: self.clock, time=lambda: self.clock, sleep=self.sleep)
        with patch.object(guard, "time", fake), patch.object(guard, "timed_observation", return_value=[]) as reads, \
                patch.object(guard, "live", return_value=self.zero) as live, patch("builtins.print"):
            with self.assertRaises(TimeoutError):
                guard.watch(self.args, self.comparator)
            self.assertEqual(self.clock, 1001200)
            live.side_effect = lambda: self.zero if self.clock < 1002390 else self.one
            reads.reset_mock()
            self.assertEqual(guard.watch(self.args, self.comparator), 0)
            self.assertEqual(self.clock, 1002390 + 5400)
            self.assertEqual(reads.call_count, 46)

    def test_writer_drift(self):
        diff = dict(status="ahead", files=[dict(filename=".github/workflows/" + guard.WORKFLOW)])
        with patch.object(guard, "live", return_value=self.one), \
                patch.object(guard, "read", side_effect=["d" * 40, json.dumps(diff)]), \
                self.assertRaisesRegex(ValueError, "control drift"):
            guard.inverse(self.args)

    def test_ineligible_revision_and_ambiguous_dispatch_are_not_retried(self):
        with patch.object(guard, "live", return_value=self.zero), self.assertRaisesRegex(ValueError, "drift"):
            guard.inverse(self.args)
        with patch.object(guard, "live", return_value=self.one), \
                patch.object(guard, "read", side_effect=[self.args.control, '{"workflow_run_id": null}']) as read, \
                self.assertRaisesRegex(ValueError, "unknown inverse"):
            guard.inverse(self.args)
        self.assertEqual(read.call_count, 2)


if __name__ == "__main__":
    unittest.main()
