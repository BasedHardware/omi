"""Exercise the production batch rollout gate without contacting GKE."""

import importlib.util
import json
from pathlib import Path
import subprocess
from copy import deepcopy

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / ".github/scripts/deploy_diarizer_batch.py"
SPEC = importlib.util.spec_from_file_location("deploy_diarizer_batch", SCRIPT)
deploy_batch = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(deploy_batch)

DIGEST = "sha256:" + "a" * 64
PRIMARY = "prod-omi-diarizer-batch"
FALLBACK = "prod-omi-diarizer-batch-fallback"
GATEWAY = PRIMARY + "-gw"


def deployment(name, instance, image="gcr.io/omi/diarizer@sha256:" + "b" * 64, replicas=1):
    labels = {"app.kubernetes.io/instance": instance, "app.kubernetes.io/name": "diarizer"}
    return {
        "kind": "Deployment",
        "metadata": {"name": name},
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {"containers": [{"name": "diarizer", "image": image}]},
            },
        },
    }


def pod(name, ip, instance):
    return {
        "metadata": {"name": name, "labels": {"app.kubernetes.io/instance": instance}},
        "status": {
            "phase": "Running",
            "podIP": ip,
            "conditions": [{"type": "Ready", "status": "True"}],
        },
    }


class FakeRuntime:
    def __init__(
        self,
        *,
        fallback_replicas=1,
        fallback_image=None,
        queue_empty=True,
        change_fallback_on_drain=False,
        neg_detach_after=1,
        neg_reattach_at=None,
        policy_apply_after=2,
        missing_queue_pods=(),
        external_metric_ready=True,
        external_metric_empty_after=None,
        hpa_active_after=1,
        hpa_current_metric_after=1,
        hpa_min_replicas=1,
        fail_hpa_after_final=False,
        mismatch_images_on_drain=False,
        pending_previous_status="deployed",
        change_fallback_on_render=False,
        neg_include_fallback=True,
        service_endpoint_ready=True,
    ):
        current_image = "gcr.io/omi/diarizer@sha256:" + "b" * 64
        self.deployments = {
            PRIMARY: deployment(PRIMARY, PRIMARY, current_image),
            FALLBACK: deployment(FALLBACK, FALLBACK, fallback_image or current_image, fallback_replicas),
        }
        self.initial_primary = deepcopy(self.deployments[PRIMARY])
        self.pod_list = [pod("primary-0", "10.0.0.1", PRIMARY)]
        if fallback_replicas:
            self.pod_list.append(pod("fallback-0", "10.0.0.2", FALLBACK))
        self.queue_values = {item["metadata"]["name"]: (0 if queue_empty else 2) for item in self.pod_list}
        self.missing_queue_pods = set(missing_queue_pods)
        self.change_fallback_on_drain = change_fallback_on_drain
        self.neg_detach_after = neg_detach_after
        self.neg_reattach_at = neg_reattach_at
        self.neg_reads = 0
        self.policy_apply_after = policy_apply_after
        self.policy_backend_reads = 0
        self.policy_applied = False
        self.external_metric_ready = external_metric_ready
        self.external_metric_empty_after = external_metric_empty_after
        self.external_metric_reads = 0
        self.hpa_active_after = hpa_active_after
        self.hpa_current_metric_after = hpa_current_metric_after
        self.hpa_min_replicas = hpa_min_replicas
        self.fail_hpa_after_final = fail_hpa_after_final
        self.mismatch_images_on_drain = mismatch_images_on_drain
        self.pending_previous_status = pending_previous_status
        self.hpa_reads = 0
        self.hpa_overlay_applied = False
        self.final_rollout_applied = False
        self.change_fallback_on_render = change_fallback_on_render
        self.neg_include_fallback = neg_include_fallback
        self.service_endpoint_ready = service_endpoint_ready
        self.routing_detached = False
        self.current_revision = 1
        self.rollback_revision = None
        self.pending_helm_operation = False
        self.checkpoint_revision = None
        self.checkpoint_detached_revision = None
        self.checkpoint_history = []
        self.initial_fallback = deepcopy(self.deployments[FALLBACK])
        self.calls = []

    def run(self, argv, **kwargs):
        self.calls.append(argv)
        stdout = ""
        if argv[:2] == ["helm", "upgrade"]:
            self.current_revision += 1
        if argv[:3] == ["helm", "get", "values"]:
            stdout = "{}\n"
        elif argv[:2] == ["kubectl", "apply"]:
            checkpoint = json.loads(kwargs["input"])
            self.checkpoint_revision = int(checkpoint["data"]["routedRevision"])
            detached_revision = checkpoint["data"].get("detachedRevision")
            self.checkpoint_detached_revision = int(detached_revision) if detached_revision else None
            self.checkpoint_history.append((self.checkpoint_revision, self.checkpoint_detached_revision))
        elif argv[:3] == ["kubectl", "delete", "configmap"]:
            self.checkpoint_revision = None
            self.checkpoint_detached_revision = None
        elif argv[:2] == ["helm", "history"]:
            if self.pending_helm_operation:
                stdout = json.dumps(
                    [
                        {"revision": self.current_revision - 1, "status": self.pending_previous_status},
                        {"revision": self.current_revision, "status": "pending-upgrade"},
                    ]
                )
            else:
                stdout = json.dumps([{"revision": self.current_revision, "status": "deployed"}])
        elif argv[:2] == ["helm", "template"]:
            rendered = [deepcopy(item) for item in self.deployments.values()]
            if self.change_fallback_on_render and any(
                "prod_omi_diarizer_batch_drain_values.yaml" in item for item in argv
            ):
                rendered[1]["spec"]["template"]["metadata"]["labels"]["changed"] = "true"
            stdout = "\n---\n".join(json.dumps(item) for item in rendered)
        elif argv[:2] == ["kubectl", "create"] and "--dry-run=client" in argv:
            documents = [json.loads(document) for document in kwargs["input"].split("---") if document.strip()]
            stdout = "\n".join(json.dumps(document) for document in documents)
        if argv[:2] == ["helm", "upgrade"] and any(
            "prod_omi_diarizer_batch_drain_values.yaml" in item for item in argv
        ):
            assert self.policy_applied
            self.routing_detached = True
            if self.change_fallback_on_drain:
                self.deployments[FALLBACK]["spec"]["template"]["metadata"]["labels"]["changed"] = "true"
            if self.mismatch_images_on_drain:
                self.deployments[FALLBACK]["spec"]["template"]["spec"]["containers"][0]["image"] = (
                    "gcr.io/omi/diarizer@sha256:" + "c" * 64
                )
        if argv[:2] == ["helm", "upgrade"] and any("prod_omi_diarizer_batch_hpa_values.yaml" in item for item in argv):
            self.hpa_overlay_applied = True
        if argv[:2] == ["helm", "upgrade"] and any("image.digest=" in item for item in argv):
            self.hpa_overlay_applied = True
            self.final_rollout_applied = True
            self.deployments.pop(FALLBACK, None)
        if argv[:2] == ["helm", "upgrade"] and any(
            "prod_omi_diarizer_batch_shared_values.yaml" in item for item in argv
        ):
            self.routing_detached = False
        if argv[:2] == ["helm", "rollback"]:
            self.rollback_revision = int(argv[3])
            self.current_revision += 1
            self.pending_helm_operation = False
            self.deployments[PRIMARY] = deepcopy(self.initial_primary)
            self.deployments[FALLBACK] = deepcopy(self.initial_fallback)
            self.deployments[FALLBACK]["spec"]["replicas"] = 1
            self.routing_detached = self.rollback_revision == self.checkpoint_detached_revision
            self.final_rollout_applied = False
        if argv[:3] == ["kubectl", "get", "configmap"]:
            if self.checkpoint_revision is not None:
                data = {"routedRevision": str(self.checkpoint_revision)}
                if self.checkpoint_detached_revision is not None:
                    data["detachedRevision"] = str(self.checkpoint_detached_revision)
                stdout = json.dumps({"data": data})
        elif argv[:3] == ["kubectl", "get", "deployment"]:
            value = self.deployments.get(argv[3])
            stdout = json.dumps(value) if value else ""
        elif argv[:3] == ["kubectl", "get", "hpa"]:
            self.hpa_reads += 1
            metric_enabled = self.hpa_overlay_applied or any("image.digest=" in item for item in argv)
            stdout = json.dumps(
                {
                    "spec": {
                        "minReplicas": self.hpa_min_replicas,
                        "metrics": (
                            [
                                {
                                    "type": "External",
                                    "external": {"metric": {"name": deploy_batch.EXTERNAL_HPA_METRIC}},
                                }
                            ]
                            if metric_enabled
                            else []
                        ),
                    },
                    "status": {
                        "currentMetrics": (
                            [
                                {
                                    "type": "External",
                                    "external": {"metric": {"name": deploy_batch.EXTERNAL_HPA_METRIC}},
                                }
                            ]
                            if (
                                metric_enabled
                                and self.hpa_reads >= self.hpa_current_metric_after
                                and not (self.fail_hpa_after_final and self.final_rollout_applied)
                            )
                            else []
                        ),
                        "conditions": [
                            {
                                "type": "ScalingActive",
                                "status": "True" if self.hpa_reads >= self.hpa_active_after else "False",
                            }
                        ],
                    },
                }
            )
        elif argv[:3] == ["kubectl", "get", "pods"]:
            selector = argv[argv.index("-l") + 1]
            instance = selector.split(",", 1)[0].split("=", 1)[1]
            stdout = json.dumps(
                {
                    "items": [
                        item
                        for item in self.pod_list
                        if item["metadata"]["labels"]["app.kubernetes.io/instance"] == instance
                    ]
                }
            )
        elif argv[:3] == ["kubectl", "get", "endpointslices"]:
            service = argv[argv.index("-l") + 1].split("=", 1)[1]
            names = ["primary-0"]
            if not self.routing_detached:
                names.append("fallback-0")
            endpoint_ips = {"primary-0": ["10.0.0.1"], "fallback-0": ["10.0.0.2"]}
            endpoints = [
                {
                    "targetRef": {"name": name},
                    "addresses": endpoint_ips[name],
                    "conditions": {"ready": self.service_endpoint_ready},
                }
                for name in names
            ]
            stdout = json.dumps({"items": [{"endpoints": endpoints}] if service in {PRIMARY, GATEWAY} else []})
        elif argv[:3] == ["kubectl", "get", "service"]:
            status = {"network_endpoint_groups": {"8080": "prod-diarizer-neg"}, "zones": ["us-central1-a"]}
            stdout = json.dumps({"metadata": {"annotations": {deploy_batch.NEG_STATUS_ANNOTATION: json.dumps(status)}}})
        elif argv[:3] == ["kubectl", "get", "gcpbackendpolicy"]:
            stdout = json.dumps(
                {
                    "metadata": {"generation": 2},
                    "spec": {"default": {"connectionDraining": {"drainingTimeoutSec": 900}}},
                    # Deliberately omit observedGeneration like the GKE status example.
                    "status": {"conditions": [{"type": "Attached", "status": "True"}]},
                }
            )
        elif argv[:3] == ["kubectl", "get", "--raw"]:
            if "/external.metrics.k8s.io/" in argv[3]:
                self.external_metric_reads += 1
                available = self.external_metric_ready and (
                    self.external_metric_empty_after is None
                    or self.external_metric_reads < self.external_metric_empty_after
                )
                items = [{"value": "0"}] if available else []
            else:
                assert "/custom.metrics.k8s.io/" in argv[3]
                items = [
                    {
                        "describedObject": {"kind": "Pod", "name": name},
                        "value": str(value),
                    }
                    for name, value in self.queue_values.items()
                    if name not in self.missing_queue_pods
                ]
            stdout = json.dumps({"items": items})
        elif argv[:4] == ["gcloud", "compute", "backend-services", "list"]:
            assert f"--regions={deploy_batch.GCP_REGION}" in argv
            stdout = json.dumps(
                [
                    {
                        "name": "k8s1-prod-diarizer-gw",
                        "backends": [
                            {
                                "group": "https://www.googleapis.com/compute/v1/projects/based-hardware/"
                                "zones/us-central1-a/networkEndpointGroups/prod-diarizer-neg"
                            }
                        ],
                    }
                ]
            )
        elif argv[:4] == ["gcloud", "compute", "backend-services", "describe"]:
            assert f"--region={deploy_batch.GCP_REGION}" in argv
            self.policy_backend_reads += 1
            effective_drain = 900 if self.policy_backend_reads >= self.policy_apply_after else 0
            self.policy_applied = effective_drain == 900
            stdout = json.dumps({"connectionDraining": {"drainingTimeoutSec": effective_drain}})
        elif argv[:4] == ["gcloud", "compute", "network-endpoint-groups", "list-network-endpoints"]:
            self.neg_reads += 1
            endpoints = [{"networkEndpoint": {"ipAddress": "10.0.0.1"}}]
            if (
                (not self.routing_detached and self.neg_include_fallback)
                or self.neg_reads < self.neg_detach_after
                or self.neg_reads == self.neg_reattach_at
            ):
                endpoints.append({"networkEndpoint": {"ipAddress": "10.0.0.2"}})
            stdout = json.dumps(endpoints)
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")


def deploy(runtime, *, monotonic=lambda: 0.0, sleep=lambda _: None):
    deploy_batch.deploy(
        release=PRIMARY,
        namespace="prod-omi-backend",
        chart="./backend/charts/diarizer",
        base_values="./backend/charts/diarizer/prod_omi_diarizer_values.yaml",
        steady_values=("./backend/charts/diarizer/prod_omi_diarizer_batch_values.yaml",),
        drain_values="./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml",
        hpa_values="./backend/charts/diarizer/prod_omi_diarizer_batch_hpa_values.yaml",
        shared_values="./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml",
        image_digest=DIGEST,
        runner=runtime.run,
        monotonic=monotonic,
        sleep=sleep,
    )


def test_serving_fallback_stays_on_old_image_until_neg_detach_queue_and_drain_finish():
    runtime = FakeRuntime(neg_detach_after=3, policy_apply_after=3)
    elapsed = [0.0]
    deploy(runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))

    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 4
    source = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    assert [f"chartSourceCommit={source}" in call for call in helm_calls] == [False, False, False, True]
    assert runtime.checkpoint_history == [(3, None), (3, 4)]
    assert runtime.checkpoint_revision is None
    assert runtime.checkpoint_detached_revision is None
    checkpoint_write = next(index for index, call in enumerate(runtime.calls) if call[:2] == ["kubectl", "apply"])
    assert checkpoint_write < runtime.calls.index(helm_calls[2])
    assert "--reuse-values" in helm_calls[0]
    assert "gateway.connectionDrainingSeconds=900" in helm_calls[0]
    assert "--reuse-values" in helm_calls[1]
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_hpa_values.yaml" in helm_calls[1]
    assert "--reuse-values" in helm_calls[2]
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml" in helm_calls[2]
    assert not any("image.digest=" in item or "image.tag=" in item for item in helm_calls[2])
    assert not any("prod_omi_diarizer_values.yaml" in item for item in helm_calls[2])
    assert not any("prod_omi_diarizer_batch_values.yaml" in item for item in helm_calls[2])
    assert "--reuse-values" not in helm_calls[3]
    assert f"image.digest={DIGEST}" in helm_calls[3]
    policy_get = next(i for i, call in enumerate(runtime.calls) if call[:3] == ["kubectl", "get", "gcpbackendpolicy"])
    backend_confirm = max(
        i for i, call in enumerate(runtime.calls) if call[:4] == ["gcloud", "compute", "backend-services", "describe"]
    )
    assert runtime.calls.index(helm_calls[0]) < policy_get < backend_confirm < runtime.calls.index(helm_calls[1])
    assert runtime.policy_backend_reads >= 3
    assert elapsed[0] >= deploy_batch.CONNECTION_DRAIN_SECONDS + 40
    assert runtime.calls.index(helm_calls[1]) < runtime.calls.index(helm_calls[2])
    assert runtime.calls.index(helm_calls[2]) < runtime.calls.index(helm_calls[3])
    raw_path = next(
        call[3]
        for call in runtime.calls
        if call[:3] == ["kubectl", "get", "--raw"] and "/custom.metrics.k8s.io/" in call[3]
    )
    assert "/custom.metrics.k8s.io/" in raw_path
    assert "queue_depth_max" not in raw_path


def test_release_without_live_fallback_uses_the_steady_upgrade_directly():
    runtime = FakeRuntime(fallback_replicas=0)
    deploy(runtime)
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 1
    assert "--reuse-values" not in helm_calls[0]
    assert f"image.digest={DIGEST}" in helm_calls[0]
    assert not any(call[:2] == ["kubectl", "wait"] for call in runtime.calls)


@pytest.mark.parametrize("hpa_left", [False, True])
def test_scaled_to_zero_steady_release_requires_no_hpa_instead_of_an_active_one(hpa_left):
    # SCA-8387: the steady values render replicas 0 and no HPA.
    runtime = FakeRuntime(fallback_replicas=0)
    runtime.deployments[PRIMARY]["spec"]["replicas"] = 0
    fake_run = runtime.run

    def run(argv, **kwargs):
        if argv[:3] == ["kubectl", "get", "hpa"] and not hpa_left:
            runtime.calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        return fake_run(argv, **kwargs)

    runtime.run = run
    if hpa_left:
        with pytest.raises(RuntimeError, match="scaled to zero but still has an HPA"):
            deploy(runtime)
    else:
        deploy(runtime)
    assert not any(call[:3] == ["kubectl", "get", "--raw"] for call in runtime.calls)


def test_interrupted_detach_restores_shared_routing_before_restarting_drain():
    runtime = FakeRuntime(neg_detach_after=3, policy_apply_after=3)
    runtime.routing_detached = True
    elapsed = [0.0]
    deploy(runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))

    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml" in helm_calls[0]
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml" in helm_calls[-2]
    assert runtime.calls.index(helm_calls[0]) < runtime.calls.index(helm_calls[1])
    assert elapsed[0] >= deploy_batch.CONNECTION_DRAIN_SECONDS


@pytest.mark.parametrize(
    ("routing_detached", "previous_status"),
    [(True, "deployed"), (False, "superseded")],
)
def test_pending_detach_rolls_back_to_previous_routed_revision_before_route_recovery(routing_detached, previous_status):
    runtime = FakeRuntime(neg_detach_after=3, policy_apply_after=3)
    runtime.routing_detached = routing_detached
    runtime.current_revision = 4
    runtime.pending_helm_operation = True
    runtime.pending_previous_status = previous_status
    elapsed = [0.0]
    deploy(runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))

    rollback_call = next(call for call in runtime.calls if call[:2] == ["helm", "rollback"])
    assert rollback_call[3] == "3"
    assert runtime.rollback_revision == 3
    assert not runtime.pending_helm_operation
    history_index = next(index for index, call in enumerate(runtime.calls) if call[:2] == ["helm", "history"])
    endpoints_index = next(
        index for index, call in enumerate(runtime.calls) if call[:3] == ["kubectl", "get", "endpointslices"]
    )
    assert history_index < endpoints_index
    assert elapsed[0] >= deploy_batch.CONNECTION_DRAIN_SECONDS


def test_drain_failure_does_not_reattach_a_mismatched_fallback():
    runtime = FakeRuntime(mismatch_images_on_drain=True)
    with pytest.raises(RuntimeError, match="fallback route restoration failed.*images differ"):
        deploy(runtime)
    helm_calls = [call for call in runtime.calls if call[:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 3
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml" in helm_calls[-1]
    assert runtime.routing_detached


def test_interrupted_detach_refuses_image_mismatch_before_route_recovery():
    runtime = FakeRuntime(fallback_image="gcr.io/omi/diarizer@sha256:" + "c" * 64)
    runtime.routing_detached = True
    with pytest.raises(RuntimeError, match="images differ"):
        deploy(runtime)
    assert not any(call[:2] in (["helm", "upgrade"], ["helm", "rollback"]) for call in runtime.calls)


def test_resource_quantity_rendering_matches_live_kubernetes_quantity_strings():
    rendered = {
        "resources": {
            "requests": {"cpu": 2, "memory": "2Gi"},
            "limits": {"cpu": 0.5, "memory": 1024},
        }
    }
    live = {
        "resources": {
            "requests": {"cpu": "2000m", "memory": "2048Mi"},
            "limits": {"cpu": "500m", "memory": "1Ki"},
        }
    }
    assert deploy_batch._rendered_fields_match_live(rendered, live)
    live["resources"]["requests"]["cpu"] = "3"
    assert not deploy_batch._rendered_fields_match_live(rendered, live)


def test_mismatched_live_images_refuse_routing_changes():
    runtime = FakeRuntime(fallback_image="gcr.io/omi/diarizer@sha256:" + "c" * 64)
    with pytest.raises(RuntimeError, match="images differ"):
        deploy(runtime)
    assert not any(call[:2] in (["helm", "upgrade"], ["helm", "rollback"]) for call in runtime.calls)


def test_changed_fallback_template_refuses_to_start_the_drain_wait():
    runtime = FakeRuntime(change_fallback_on_drain=True)
    with pytest.raises(RuntimeError, match="pod template"):
        deploy(runtime)
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 4
    assert any("prod_omi_diarizer_batch_shared_values.yaml" in item for item in helm_calls[-1])
    assert not any(
        call[:3] == ["kubectl", "get", "--raw"] and "/custom.metrics.k8s.io/" in call[3] for call in runtime.calls
    )


def test_rendered_drain_overlay_template_change_is_rejected_before_selector_upgrade():
    runtime = FakeRuntime(change_fallback_on_render=True)
    with pytest.raises(RuntimeError, match="rendered fallback pod template"):
        deploy(runtime)
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 2  # policy and HPA qualification only
    assert not any(any("prod_omi_diarizer_batch_drain_values.yaml" in item for item in call) for call in helm_calls)


def test_empty_external_hpa_metric_refuses_before_changing_serving_release():
    runtime = FakeRuntime(external_metric_ready=False)
    with pytest.raises(RuntimeError, match="external HPA metric .* is empty or unavailable"):
        deploy(runtime)
    assert not any(call[:2] == ["helm", "upgrade"] for call in runtime.calls)


def test_services_with_fallback_do_not_bypass_missing_gateway_neg_membership(monkeypatch):
    monkeypatch.setattr(deploy_batch, "FALLBACK_ROUTE_WAIT_SECONDS", 20)
    runtime = FakeRuntime(neg_include_fallback=False)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="did not reattach to both Services and Gateway NEG"):
        deploy(
            runtime,
            monotonic=lambda: elapsed[0],
            sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )
    helm_calls = [call for call in runtime.calls if call[:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 1
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml" in helm_calls[0]


def test_fallback_route_requires_ready_service_endpoints(monkeypatch):
    monkeypatch.setattr(deploy_batch, "FALLBACK_ROUTE_WAIT_SECONDS", 20)
    runtime = FakeRuntime(service_endpoint_ready=False)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="did not reattach to both Services and Gateway NEG"):
        deploy(
            runtime,
            monotonic=lambda: elapsed[0],
            sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )
    helm_calls = [call for call in runtime.calls if call[:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 1
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml" in helm_calls[0]


def test_inactive_hpa_refuses_service_detach_while_fallback_is_still_routed(monkeypatch):
    monkeypatch.setattr(deploy_batch, "HPA_WAIT_SECONDS", 20)
    runtime = FakeRuntime(hpa_active_after=100)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="has not reported the external queue metric"):
        deploy(
            runtime,
            monotonic=lambda: elapsed[0],
            sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 2  # policy and HPA stages; no Service selector change
    assert not runtime.routing_detached


def test_hpa_without_the_one_replica_floor_refuses_service_detach(monkeypatch):
    monkeypatch.setattr(deploy_batch, "HPA_WAIT_SECONDS", 20)
    runtime = FakeRuntime(hpa_min_replicas=2)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="has not reported the external queue metric"):
        deploy(
            runtime,
            monotonic=lambda: elapsed[0],
            sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )
    assert not runtime.routing_detached


def test_stale_scaling_active_without_current_external_metric_refuses_detach(monkeypatch):
    monkeypatch.setattr(deploy_batch, "HPA_WAIT_SECONDS", 20)
    runtime = FakeRuntime(hpa_current_metric_after=100)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="has not reported the external queue metric"):
        deploy(
            runtime,
            monotonic=lambda: elapsed[0],
            sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )
    assert not runtime.routing_detached


def test_final_hpa_failure_restores_detached_images_before_routing_fallback(monkeypatch):
    monkeypatch.setattr(deploy_batch, "HPA_WAIT_SECONDS", 20)
    runtime = FakeRuntime(fail_hpa_after_final=True)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="has not reported the external queue metric"):
        deploy(
            runtime,
            monotonic=lambda: elapsed[0],
            sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )
    assert runtime.rollback_revision == 4
    assert runtime.deployments[FALLBACK]["spec"]["replicas"] == 1
    assert not runtime.routing_detached
    assert runtime.checkpoint_revision == runtime.current_revision
    assert runtime.checkpoint_detached_revision is None


def test_recovered_route_checkpoint_prevents_replaying_rollback_when_metric_stays_missing(monkeypatch):
    monkeypatch.setattr(deploy_batch, "HPA_WAIT_SECONDS", 20)
    runtime = FakeRuntime(fail_hpa_after_final=True)
    elapsed = [0.0]
    sleep = lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)

    with pytest.raises(TimeoutError, match="has not reported the external queue metric"):
        deploy(runtime, monotonic=lambda: elapsed[0], sleep=sleep)

    assert runtime.checkpoint_revision == runtime.current_revision
    assert runtime.checkpoint_detached_revision is None
    mutations_after_recovery = [
        call for call in runtime.calls if call[:2] in (["helm", "upgrade"], ["helm", "rollback"])
    ]

    runtime.external_metric_ready = False
    runtime.external_metric_reads = 0
    with pytest.raises(RuntimeError, match="external HPA metric .* is empty or unavailable"):
        deploy(runtime, monotonic=lambda: elapsed[0], sleep=sleep)

    mutations_after_retry = [call for call in runtime.calls if call[:2] in (["helm", "upgrade"], ["helm", "rollback"])]
    assert mutations_after_retry == mutations_after_recovery


def test_stale_detached_checkpoint_recognizes_verified_route_without_helm_mutation():
    runtime = FakeRuntime(external_metric_ready=False)
    runtime.current_revision = 6
    runtime.checkpoint_revision = 3
    runtime.checkpoint_detached_revision = 4
    runtime.routing_detached = False

    with pytest.raises(RuntimeError, match="external HPA metric .* is empty or unavailable"):
        deploy(runtime)

    assert runtime.checkpoint_revision == runtime.current_revision
    assert runtime.checkpoint_detached_revision is None
    assert not any(call[:2] in (["helm", "upgrade"], ["helm", "rollback"]) for call in runtime.calls)


@pytest.mark.parametrize("pending_final_revision", [False, True])
def test_missing_fallback_with_checkpoint_rolls_back_before_retrying_retirement(pending_final_revision):
    runtime = FakeRuntime()
    runtime.deployments.pop(FALLBACK)
    runtime.current_revision = 4
    runtime.pending_helm_operation = pending_final_revision
    runtime.checkpoint_revision = 3
    elapsed = [0.0]

    deploy(runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))

    first_helm_call = next(call for call in runtime.calls if call[:2] in (["helm", "rollback"], ["helm", "upgrade"]))
    assert first_helm_call[:2] == ["helm", "rollback"]
    assert first_helm_call[3] == "3"
    assert runtime.rollback_revision == 3
    assert runtime.checkpoint_revision is None


def test_partial_final_upgrade_recovers_images_while_detached_before_restoring_route():
    runtime = FakeRuntime()
    runtime.current_revision = 5
    runtime.pending_helm_operation = True
    runtime.routing_detached = True
    runtime.checkpoint_revision = 3
    runtime.checkpoint_detached_revision = 4
    runtime.deployments[PRIMARY]["spec"]["template"]["spec"]["containers"][0]["image"] = (
        "gcr.io/omi/diarizer@sha256:" + "c" * 64
    )
    elapsed = [0.0]

    deploy(
        runtime,
        monotonic=lambda: elapsed[0],
        sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
    )

    rollback = next(call for call in runtime.calls if call[:2] == ["helm", "rollback"])
    assert rollback[3] == "4"
    route_restore = next(
        index
        for index, call in enumerate(runtime.calls)
        if call[:2] == ["helm", "upgrade"]
        and "./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml" in call
    )
    resumed_drain = next(
        index
        for index, call in enumerate(runtime.calls)
        if call[:2] == ["helm", "upgrade"]
        and "./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml" in call
    )
    assert runtime.calls.index(rollback) < route_restore < resumed_drain
    assert runtime.checkpoint_revision is None
    assert FALLBACK not in runtime.deployments


def test_hpa_metric_loss_during_drain_restores_fallback_route(monkeypatch):
    monkeypatch.setattr(deploy_batch, "HPA_WAIT_SECONDS", 20)
    runtime = FakeRuntime(external_metric_empty_after=3)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="has not reported the external queue metric"):
        deploy(
            runtime,
            monotonic=lambda: elapsed[0],
            sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml" in helm_calls[-1]
    assert not runtime.routing_detached


def test_nonzero_fallback_queue_times_out_without_removing_fallback():
    runtime = FakeRuntime(queue_empty=True)
    runtime.queue_values["fallback-0"] = 2
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="did not detach and drain"):
        deploy(
            runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)
        )
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 4
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_drain_values.yaml" in helm_calls[2]
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml" in helm_calls[3]


def test_missing_fallback_queue_sample_fails_closed():
    runtime = FakeRuntime(missing_queue_pods={"fallback-0"})
    with pytest.raises(RuntimeError, match="missing samples for fallback-0"):
        deploy(runtime)
    helm_calls = [call for call in runtime.calls if call[0:2] == ["helm", "upgrade"]]
    assert len(helm_calls) == 4
    assert "./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml" in helm_calls[3]


def test_fallback_neg_membership_must_disappear_before_drain_timer_starts():
    runtime = FakeRuntime(neg_detach_after=10_000)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="did not detach and drain"):
        deploy(
            runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)
        )
    assert elapsed[0] == deploy_batch.QUEUE_WAIT_SECONDS + deploy_batch.POLICY_POLL_SECONDS
    assert not any(call[0:2] == ["helm", "upgrade"] and f"image.digest={DIGEST}" in call for call in runtime.calls)


def test_fallback_reattachment_restarts_the_connection_drain_window():
    runtime = FakeRuntime(neg_detach_after=1, neg_reattach_at=4)
    elapsed = [0.0]
    deploy(runtime, monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds))
    assert elapsed[0] >= deploy_batch.CONNECTION_DRAIN_SECONDS + 90


def test_attached_policy_condition_does_not_bypass_effective_backend_drain_config(monkeypatch):
    monkeypatch.setattr(deploy_batch, "POLICY_WAIT_SECONDS", 20)
    runtime = FakeRuntime(policy_apply_after=100)
    elapsed = [0.0]
    with pytest.raises(TimeoutError, match="did not apply the connection-drain timeout"):
        deploy(
            runtime,
            monotonic=lambda: elapsed[0],
            sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
        )
    assert not any(
        call[0:2] == ["helm", "upgrade"] and any("prod_omi_diarizer_batch_drain_values.yaml" in item for item in call)
        for call in runtime.calls
    )
