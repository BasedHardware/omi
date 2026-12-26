"""Deploy the production batch diarizer while preserving its serving fallback through drain."""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Sequence


Runner = Callable[..., subprocess.CompletedProcess[str]]
QUEUE_METRIC = "omi_diarization_v2_queue_depth"
EXTERNAL_HPA_METRIC = "omi_diarization_v2_queue_depth_max"
NEG_STATUS_ANNOTATION = "cloud.google.com/neg-status"
GCP_PROJECT = "based-hardware"
GCP_REGION = "us-central1"
CONNECTION_DRAIN_SECONDS = 900
QUEUE_WAIT_SECONDS = 1800
POLICY_WAIT_SECONDS = 300
POLICY_POLL_SECONDS = 10
HPA_WAIT_SECONDS = 300
FALLBACK_ROUTE_WAIT_SECONDS = 300
_QUANTITY_PATTERN = re.compile(
    r"^([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)(Ki|Mi|Gi|Ti|Pi|Ei|n|u|m|k|K|M|G|T|P|E)?$"
)
_QUANTITY_FACTORS = {
    "": Decimal(1),
    "n": Decimal("1e-9"),
    "u": Decimal("1e-6"),
    "m": Decimal("1e-3"),
    "k": Decimal("1e3"),
    "K": Decimal("1e3"),
    "M": Decimal("1e6"),
    "G": Decimal("1e9"),
    "T": Decimal("1e12"),
    "P": Decimal("1e15"),
    "E": Decimal("1e18"),
    "Ki": Decimal(1024),
    "Mi": Decimal(1024**2),
    "Gi": Decimal(1024**3),
    "Ti": Decimal(1024**4),
    "Pi": Decimal(1024**5),
    "Ei": Decimal(1024**6),
}


def _run(
    runner: Runner,
    argv: Sequence[str],
    *,
    capture: bool = False,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    kwargs = {"check": True, "text": True, "capture_output": capture}
    if input_text is not None:
        kwargs["input"] = input_text
    return runner(list(argv), **kwargs)


def _deployment(runner: Runner, namespace: str, name: str) -> dict | None:
    result = _run(
        runner,
        ["kubectl", "get", "deployment", name, "-n", namespace, "--ignore-not-found", "-o", "json"],
        capture=True,
    )
    if not result.stdout.strip():
        return None
    value = json.loads(result.stdout)
    if value.get("kind") == "List" and not value.get("items"):
        return None
    return value


def _images(deployment: dict) -> tuple[tuple[str, str], ...]:
    containers = deployment.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
    return tuple((container["name"], container["image"]) for container in containers)


def _template(deployment: dict) -> str:
    return json.dumps(deployment["spec"]["template"], sort_keys=True, separators=(",", ":"))


def _json_documents(value: str) -> list[dict]:
    decoder = json.JSONDecoder()
    documents = []
    offset = 0
    while offset < len(value):
        while offset < len(value) and value[offset].isspace():
            offset += 1
        if offset == len(value):
            break
        document, offset = decoder.raw_decode(value, offset)
        if not isinstance(document, dict):
            raise RuntimeError("kubectl manifest conversion returned a non-object")
        documents.append(document)
    return documents


def _rendered_deployments(
    runner: Runner,
    release: str,
    chart: str,
    namespace: str,
    values: Sequence[str],
) -> dict[str, dict]:
    argv = ["helm", "template", release, chart, "--namespace", namespace]
    for value_file in values:
        argv.extend(("--values", value_file))
    argv.extend(("--show-only", "templates/deployment.yaml"))
    rendered = _run(runner, argv, capture=True)
    converted = _run(
        runner,
        ["kubectl", "create", "--dry-run=client", "--namespace", namespace, "-f", "-", "-o", "json"],
        capture=True,
        input_text=rendered.stdout,
    )
    deployments = {
        item.get("metadata", {}).get("name"): item
        for item in _json_documents(converted.stdout)
        if item.get("kind") == "Deployment" and item.get("metadata", {}).get("name")
    }
    if not deployments:
        raise RuntimeError("rendered chart contains no Deployments; keeping the fallback")
    return deployments


def _resource_quantity(value: object) -> Decimal | None:
    """Normalize a Kubernetes resource quantity to base units for comparison."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    match = _QUANTITY_PATTERN.fullmatch(str(value))
    if not match:
        return None
    try:
        return Decimal(match.group(1)) * _QUANTITY_FACTORS[match.group(2) or ""]
    except ArithmeticError:
        return None


def _rendered_fields_match_live(
    rendered: object,
    live: object,
    *,
    resource_quantities: bool = False,
) -> bool:
    """Require every explicitly rendered field to match the live API object."""
    if resource_quantities:
        rendered_quantity = _resource_quantity(rendered)
        live_quantity = _resource_quantity(live)
        if rendered_quantity is not None and live_quantity is not None:
            return rendered_quantity == live_quantity
    if isinstance(rendered, dict):
        return isinstance(live, dict) and all(
            key in live
            and _rendered_fields_match_live(
                value,
                live[key],
                resource_quantities=resource_quantities or key in {"requests", "limits"},
            )
            for key, value in rendered.items()
        )
    if isinstance(rendered, list):
        return (
            isinstance(live, list)
            and len(rendered) == len(live)
            and all(
                _rendered_fields_match_live(a, b, resource_quantities=resource_quantities)
                for a, b in zip(rendered, live)
            )
        )
    return rendered == live


def _assert_drain_preserves_fallback_template(
    runner: Runner,
    release: str,
    namespace: str,
    chart: str,
    drain_values: str,
    fallback: dict,
) -> None:
    live_values = _run(
        runner,
        ["helm", "get", "values", release, "--namespace", namespace, "--all", "--output", "yaml"],
        capture=True,
    )
    with tempfile.TemporaryDirectory(prefix="diarizer-drain-values-") as directory:
        live_values_path = Path(directory) / "live-values.yaml"
        live_values_path.write_text(live_values.stdout)
        live_values_file = str(live_values_path)
        before = _rendered_deployments(runner, release, chart, namespace, (live_values_file,))
        after = _rendered_deployments(
            runner, release, chart, namespace, (live_values_file, drain_values)
        )
    fallback_name = fallback.get("metadata", {}).get("name")
    rendered_before = before.get(fallback_name)
    rendered_after = after.get(fallback_name)
    if not rendered_before or not rendered_after:
        raise RuntimeError("drain render omitted the serving fallback; keeping it")
    rendered_template = rendered_after.get("spec", {}).get("template")
    live_template = fallback.get("spec", {}).get("template")
    if not isinstance(rendered_template, dict) or not isinstance(live_template, dict):
        raise RuntimeError("drain render or live fallback has no pod template; keeping it")
    if _template(rendered_before) != _template(rendered_after):
        raise RuntimeError("drain overlay changes the rendered fallback pod template; keeping it")
    if not _rendered_fields_match_live(
        rendered_template,
        live_template,
    ):
        raise RuntimeError("drain render differs from the live fallback pod template; keeping it")


def _upgrade(
    runner: Runner,
    release: str,
    chart: str,
    namespace: str,
    *,
    values: Sequence[str] = (),
    reuse_values: bool = False,
    sets: Sequence[tuple[str, str]] = (),
) -> None:
    argv = ["helm", "upgrade", "--install", release, chart, "--namespace", namespace]
    if reuse_values:
        # Transitional drain steps must keep the live fallback pod template unchanged.
        argv.append("--reuse-values")
    else:
        source = subprocess.check_output(["git", "rev-parse", "--verify", "HEAD"], text=True).strip()
        argv.extend(("--set-string", f"chartSourceCommit={source}"))
    for value_file in values:
        argv.extend(("--values", value_file))
    for key, value in sets:
        argv.extend(("--set-string", f"{key}={value}"))
    argv.extend(("--atomic", "--wait", "--timeout", "15m"))
    _run(runner, argv)


def _current_release_revision(runner: Runner, release: str, namespace: str) -> int:
    result = _run(
        runner,
        ["helm", "history", release, "--namespace", namespace, "--max", "1", "--output", "json"],
        capture=True,
    )
    history = json.loads(result.stdout)
    if not isinstance(history, list) or not history or "revision" not in history[-1]:
        raise RuntimeError("could not capture the routed Helm release revision")
    revision = int(history[-1]["revision"])
    if revision < 1:
        raise RuntimeError("captured Helm release revision is invalid")
    return revision


def _routed_revision_checkpoint_name(release: str) -> str:
    return f"{release}-drain-checkpoint"


def _read_routed_revision_checkpoint(
    runner: Runner, release: str, namespace: str
) -> tuple[int, int | None] | None:
    result = _run(
        runner,
        [
            "kubectl",
            "get",
            "configmap",
            _routed_revision_checkpoint_name(release),
            "-n",
            namespace,
            "--ignore-not-found",
            "-o",
            "json",
        ],
        capture=True,
    )
    if not result.stdout.strip():
        return None
    config_map = json.loads(result.stdout)
    try:
        data = config_map["data"]
        revision = int(data["routedRevision"])
        detached_revision = (
            int(data["detachedRevision"]) if data.get("detachedRevision") else None
        )
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("routed-revision checkpoint is malformed; refusing rollout recovery") from error
    if revision < 1:
        raise RuntimeError("routed-revision checkpoint is invalid; refusing rollout recovery")
    if detached_revision is not None and detached_revision < 1:
        raise RuntimeError("detached-revision checkpoint is invalid; refusing rollout recovery")
    return revision, detached_revision


def _write_routed_revision_checkpoint(
    runner: Runner,
    release: str,
    namespace: str,
    routed_revision: int,
    detached_revision: int | None = None,
) -> None:
    data = {"routedRevision": str(routed_revision)}
    if detached_revision is not None:
        data["detachedRevision"] = str(detached_revision)
    checkpoint = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": _routed_revision_checkpoint_name(release)},
        "data": data,
    }
    _run(
        runner,
        ["kubectl", "apply", "-n", namespace, "-f", "-"],
        input_text=json.dumps(checkpoint),
    )


def _refresh_routed_revision_checkpoint(
    runner: Runner, release: str, namespace: str
) -> int:
    revision = _current_release_revision(runner, release, namespace)
    _write_routed_revision_checkpoint(runner, release, namespace, revision)
    return revision


def _delete_routed_revision_checkpoint(runner: Runner, release: str, namespace: str) -> None:
    _run(
        runner,
        [
            "kubectl",
            "delete",
            "configmap",
            _routed_revision_checkpoint_name(release),
            "-n",
            namespace,
            "--ignore-not-found",
        ],
    )


def _pending_helm_operation(
    runner: Runner, release: str, namespace: str
) -> tuple[bool, int | None]:
    result = _run(
        runner,
        [
            "helm",
            "history",
            release,
            "--namespace",
            namespace,
            "--max",
            "2",
            "--output",
            "json",
        ],
        capture=True,
    )
    history = json.loads(result.stdout)
    if not isinstance(history, list) or not history:
        raise RuntimeError("could not inspect Helm history before fallback route recovery")
    latest = max(history, key=lambda item: int(item.get("revision", 0)))
    if latest.get("status") not in {"pending-install", "pending-upgrade", "pending-rollback"}:
        return False, None
    latest_revision = int(latest["revision"])
    previous = [
        item
        for item in history
        if int(item.get("revision", 0)) < latest_revision
        and item.get("status") in {"deployed", "superseded"}
    ]
    if not previous:
        return True, None
    return True, int(max(previous, key=lambda item: int(item["revision"]))["revision"])


def _rollback_to_revision(runner: Runner, release: str, namespace: str, revision: int) -> None:
    _run(
        runner,
        [
            "helm",
            "rollback",
            release,
            str(revision),
            "--namespace",
            namespace,
            "--wait",
            "--timeout",
            "15m",
        ],
    )


def _pods(runner: Runner, namespace: str, deployment: dict) -> list[dict]:
    labels = deployment.get("spec", {}).get("selector", {}).get("matchLabels", {})
    if not labels:
        raise RuntimeError("deployment has no matchLabels selector; keeping the fallback")
    selector = ",".join(f"{key}={value}" for key, value in sorted(labels.items()))
    result = _run(
        runner,
        ["kubectl", "get", "pods", "-n", namespace, "-l", selector, "-o", "json"],
        capture=True,
    )
    items = json.loads(result.stdout).get("items", [])
    return [
        pod
        for pod in items
        if (pod.get("status", {}).get("phase") or "") not in {"Succeeded", "Failed"}
    ]


def _queue_is_empty(runner: Runner, namespace: str, deployments: Sequence[dict]) -> bool:
    expected_pods = {
        pod.get("metadata", {}).get("name")
        for deployment in deployments
        for pod in _pods(runner, namespace, deployment)
    }
    expected_pods.discard(None)
    if not expected_pods:
        raise RuntimeError("primary and fallback have no live pods to verify; keeping the fallback")

    path = (
        f"/apis/custom.metrics.k8s.io/v1beta1/namespaces/{namespace}"
        f"/pods/*/{QUEUE_METRIC}"
    )
    result = _run(runner, ["kubectl", "get", "--raw", path], capture=True)
    items = json.loads(result.stdout).get("items", [])
    samples: dict[str, Decimal] = {}
    for item in items:
        pod_name = item.get("describedObject", {}).get("name")
        if pod_name:
            samples[pod_name] = Decimal(str(item["value"]))
    missing = sorted(expected_pods - samples.keys())
    if missing:
        raise RuntimeError(
            "queue-depth metric is missing samples for " + ", ".join(missing) + "; keeping the fallback"
        )
    return all(samples[pod_name] == 0 for pod_name in expected_pods)


def _external_hpa_metric_available(runner: Runner, namespace: str) -> bool:
    path = (
        f"/apis/external.metrics.k8s.io/v1beta1/namespaces/{namespace}/"
        f"{EXTERNAL_HPA_METRIC}"
    )
    try:
        result = _run(
            runner,
            ["kubectl", "get", "--raw", path, "--request-timeout=30s"],
            capture=True,
        )
    except subprocess.CalledProcessError:
        return False
    items = json.loads(result.stdout).get("items", [])
    for item in items:
        try:
            value = Decimal(str(item["value"]))
        except (KeyError, ArithmeticError, ValueError):
            continue
        if value.is_finite():
            return True
    return False


def _hpa_uses_external_metric_and_is_active(hpa: dict) -> bool:
    has_one_replica_floor = hpa.get("spec", {}).get("minReplicas") == 1
    uses_metric = any(
        metric.get("type") == "External"
        and metric.get("external", {}).get("metric", {}).get("name") == EXTERNAL_HPA_METRIC
        for metric in hpa.get("spec", {}).get("metrics", [])
    )
    reports_metric = any(
        metric.get("type") == "External"
        and metric.get("external", {}).get("metric", {}).get("name") == EXTERNAL_HPA_METRIC
        for metric in hpa.get("status", {}).get("currentMetrics", [])
    )
    scaling_active = any(
        condition.get("type") == "ScalingActive" and condition.get("status") == "True"
        for condition in hpa.get("status", {}).get("conditions", [])
    )
    return has_one_replica_floor and uses_metric and reports_metric and scaling_active


def _wait_for_hpa_active(
    runner: Runner,
    namespace: str,
    release: str,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
    timeout_seconds: int = HPA_WAIT_SECONDS,
) -> None:
    deadline = monotonic() + timeout_seconds
    while True:
        hpa_result = _run(
            runner,
            [
                "kubectl",
                "get",
                "hpa",
                release,
                "-n",
                namespace,
                "--request-timeout=30s",
                "-o",
                "json",
            ],
            capture=True,
        )
        hpa = json.loads(hpa_result.stdout)
        if _hpa_uses_external_metric_and_is_active(hpa) and _external_hpa_metric_available(
            runner, namespace
        ):
            return
        now = monotonic()
        if now >= deadline:
            raise TimeoutError(
                "the diarizer batch HPA has not reported the external queue metric as ScalingActive or the required one-replica floor"
            )
        sleep(min(POLICY_POLL_SECONDS, deadline - now))


def _fallback_route_is_ready(
    runner: Runner,
    namespace: str,
    release: str,
    fallback: dict,
) -> bool:
    gateway_service = f"{release}-gw"
    fallback_pods = [
        pod
        for pod in _pods(runner, namespace, fallback)
        if any(
            condition.get("type") == "Ready" and condition.get("status") == "True"
            for condition in pod.get("status", {}).get("conditions", [])
        )
    ]
    fallback_names = {pod.get("metadata", {}).get("name") for pod in fallback_pods}
    fallback_names.discard(None)
    fallback_ips = {pod.get("status", {}).get("podIP") for pod in fallback_pods}
    fallback_ips.discard(None)
    if not fallback_names or not fallback_ips:
        return False
    regular_names, regular_ips = _service_endpoint_targets(runner, namespace, release)
    gateway_names, gateway_ips = _service_endpoint_targets(
        runner, namespace, gateway_service
    )
    neg_has_fallback = _gateway_neg_contains_fallback(
        runner, namespace, gateway_service, fallback_pods
    )
    return (
        fallback_names <= regular_names
        and fallback_names <= gateway_names
        and fallback_ips <= regular_ips
        and fallback_ips <= gateway_ips
        and neg_has_fallback is True
    )


def _wait_for_fallback_routed(
    runner: Runner,
    namespace: str,
    release: str,
    fallback: dict,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    deadline = monotonic() + FALLBACK_ROUTE_WAIT_SECONDS
    while True:
        if _fallback_route_is_ready(runner, namespace, release, fallback):
            print("Fallback endpoints are routed through both Services and the Gateway NEG again.")
            return
        now = monotonic()
        if now >= deadline:
            raise TimeoutError("fallback did not reattach to both Services and Gateway NEG")
        sleep(min(POLICY_POLL_SECONDS, deadline - now))


def _wait_for_fallback_detached(
    runner: Runner,
    namespace: str,
    release: str,
    fallback: dict,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    deadline = monotonic() + FALLBACK_ROUTE_WAIT_SECONDS
    while True:
        fallback_pods = _pods(runner, namespace, fallback)
        if not _gateway_neg_has_fallback(
            runner, namespace, f"{release}-gw", fallback_pods
        ):
            print("Fallback endpoints remain detached from both Services and the Gateway NEG.")
            return
        now = monotonic()
        if now >= deadline:
            raise TimeoutError("fallback reattached while restoring the detached Helm revision")
        sleep(min(POLICY_POLL_SECONDS, deadline - now))


def _restore_fallback_routing(
    runner: Runner,
    namespace: str,
    release: str,
    chart: str,
    shared_values: str,
    fallback: dict,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> dict:
    primary_now = _deployment(runner, namespace, release)
    fallback_now = _deployment(runner, namespace, f"{release}-fallback")
    if not primary_now or not fallback_now:
        raise RuntimeError("primary or fallback deployment disappeared; refusing to reattach fallback routing")
    if not _images(primary_now) or _images(primary_now) != _images(fallback_now):
        raise RuntimeError("primary and fallback images differ; refusing to reattach fallback routing")
    _upgrade(
        runner,
        release,
        chart,
        namespace,
        values=(shared_values,),
        reuse_values=True,
    )
    _wait_for_fallback_routed(
        runner,
        namespace,
        release,
        fallback_now,
        monotonic=monotonic,
        sleep=sleep,
    )
    return fallback_now


def _restore_routed_revision(
    runner: Runner,
    namespace: str,
    release: str,
    revision: int,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> dict:
    _rollback_to_revision(runner, release, namespace, revision)
    primary_now = _deployment(runner, namespace, release)
    fallback_now = _deployment(runner, namespace, f"{release}-fallback")
    if not primary_now or not fallback_now:
        raise RuntimeError("routed Helm revision did not restore both diarizer deployments")
    if not _images(primary_now) or _images(primary_now) != _images(fallback_now):
        raise RuntimeError("routed Helm revision restored mismatched primary and fallback images")
    _wait_for_fallback_routed(
        runner,
        namespace,
        release,
        fallback_now,
        monotonic=monotonic,
        sleep=sleep,
    )
    return fallback_now


def _restore_detached_revision(
    runner: Runner,
    namespace: str,
    release: str,
    revision: int,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> dict:
    _rollback_to_revision(runner, release, namespace, revision)
    primary_now = _deployment(runner, namespace, release)
    fallback_now = _deployment(runner, namespace, f"{release}-fallback")
    if not primary_now or not fallback_now:
        raise RuntimeError("detached Helm revision did not restore both diarizer deployments")
    if int(fallback_now.get("spec", {}).get("replicas") or 0) < 1:
        raise RuntimeError("detached Helm revision did not retain a serving fallback replica")
    if not _images(primary_now) or _images(primary_now) != _images(fallback_now):
        raise RuntimeError("detached Helm revision restored mismatched primary and fallback images")
    _wait_for_fallback_detached(
        runner,
        namespace,
        release,
        fallback_now,
        monotonic=monotonic,
        sleep=sleep,
    )
    return fallback_now


def _wait_for_steady_release(
    runner: Runner,
    namespace: str,
    release: str,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    primary = _deployment(runner, namespace, release)
    if primary is not None and primary.get("spec", {}).get("replicas") == 0:
        # Scaled to zero (SCA-8387): no HPA may remain, or it would rescale the zero.
        hpa = _run(
            runner,
            ["kubectl", "get", "hpa", release, "-n", namespace, "--ignore-not-found", "-o", "name"],
            capture=True,
        )
        if hpa.stdout.strip():
            raise RuntimeError(f"{release} is scaled to zero but still has an HPA")
    else:
        _wait_for_hpa_active(
            runner,
            namespace,
            release,
            monotonic=monotonic,
            sleep=sleep,
        )
    if _deployment(runner, namespace, f"{release}-fallback") is not None:
        raise RuntimeError(
            f"production steady release still contains {release}-fallback after the completed drain"
        )


def _service_endpoint_targets(runner: Runner, namespace: str, service: str) -> tuple[set[str], set[str]]:
    result = _run(
        runner,
        [
            "kubectl",
            "get",
            "endpointslices",
            "-n",
            namespace,
            "-l",
            f"kubernetes.io/service-name={service}",
            "-o",
            "json",
        ],
        capture=True,
    )
    pods: set[str] = set()
    addresses: set[str] = set()
    for endpoint_slice in json.loads(result.stdout).get("items", []):
        for endpoint in endpoint_slice.get("endpoints", []):
            if (endpoint.get("conditions") or {}).get("ready") is not True:
                continue
            name = (endpoint.get("targetRef") or {}).get("name")
            if name:
                pods.add(name)
            addresses.update(endpoint.get("addresses") or [])
    return pods, addresses


def _gateway_neg_groups(runner: Runner, namespace: str, gateway_service: str) -> tuple[dict, list]:
    service_result = _run(
        runner,
        ["kubectl", "get", "service", gateway_service, "-n", namespace, "-o", "json"],
        capture=True,
    )
    service = json.loads(service_result.stdout)
    annotations = service.get("metadata", {}).get("annotations", {})
    raw_status = annotations.get(NEG_STATUS_ANNOTATION)
    if not raw_status:
        return {}, []
    status = json.loads(raw_status)
    groups = status.get("network_endpoint_groups")
    zones = status.get("zones")
    if not isinstance(groups, dict) or not groups or not isinstance(zones, list) or not zones:
        raise RuntimeError("Gateway Service NEG status is incomplete; keeping the fallback")
    return groups, zones


def _gateway_drain_timeout_applied(
    runner: Runner,
    namespace: str,
    gateway_service: str,
    drain_seconds: int,
) -> bool:
    policy_result = _run(
        runner,
        ["kubectl", "get", "gcpbackendpolicy", gateway_service, "-n", namespace, "-o", "json"],
        capture=True,
    )
    policy = json.loads(policy_result.stdout)
    policy_seconds = (
        policy.get("spec", {}).get("default", {}).get("connectionDraining", {}).get("drainingTimeoutSec")
    )
    if policy_seconds != drain_seconds:
        return False
    attached = any(
        item.get("type") == "Attached" and item.get("status") == "True"
        for item in policy.get("status", {}).get("conditions", [])
    )
    if not attached:
        return False

    groups, zones = _gateway_neg_groups(runner, namespace, gateway_service)
    if not groups or not zones:
        return False
    expected_groups = {(str(zone), str(group)) for zone in zones for group in groups.values()}
    if not expected_groups:
        return False

    result = _run(
        runner,
        [
            "gcloud",
            "compute",
            "backend-services",
            "list",
            f"--regions={GCP_REGION}",
            "--format=json",
            f"--project={GCP_PROJECT}",
            "--quiet",
        ],
        capture=True,
    )
    backend_services = json.loads(result.stdout)
    if not isinstance(backend_services, list):
        raise RuntimeError("Gateway backend-service listing returned an unexpected response")
    group_pattern = re.compile(r"/zones/([^/]+)/networkEndpointGroups/([^/?#]+)$")
    candidates: set[str] = set()
    for backend_service in backend_services:
        attached_groups = set()
        for backend in backend_service.get("backends", []):
            group_url = backend.get("group", "")
            match = group_pattern.search(group_url)
            if match:
                attached_groups.add((match.group(1), match.group(2)))
        if expected_groups <= attached_groups and backend_service.get("name"):
            candidates.add(backend_service["name"])
    if not candidates:
        return False

    for name in sorted(candidates):
        backend_result = _run(
            runner,
            [
                "gcloud",
                "compute",
                "backend-services",
                "describe",
                name,
                f"--region={GCP_REGION}",
                "--format=json",
                f"--project={GCP_PROJECT}",
                "--quiet",
            ],
            capture=True,
        )
        backend_service = json.loads(backend_result.stdout)
        effective_seconds = (
            backend_service.get("connectionDraining", {}).get("drainingTimeoutSec")
        )
        if effective_seconds != drain_seconds:
            return False
    return True


def _wait_for_gateway_drain_timeout(
    runner: Runner,
    namespace: str,
    gateway_service: str,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
    drain_seconds: int = CONNECTION_DRAIN_SECONDS,
    timeout_seconds: int = POLICY_WAIT_SECONDS,
) -> None:
    deadline = monotonic() + timeout_seconds
    while True:
        if _gateway_drain_timeout_applied(runner, namespace, gateway_service, drain_seconds):
            print(f"Gateway backend service confirms the {drain_seconds}-second connection drain.")
            return
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Gateway backend service did not apply the connection-drain timeout; keeping the fallback")
        print("Retaining the fallback: waiting for the Gateway backend service to apply connection draining.")
        sleep(min(POLICY_POLL_SECONDS, remaining))


def _gateway_neg_has_fallback(
    runner: Runner,
    namespace: str,
    gateway_service: str,
    fallback_pods: Sequence[dict],
) -> bool:
    fallback_names = {pod.get("metadata", {}).get("name") for pod in fallback_pods}
    fallback_names.discard(None)
    fallback_ips = {pod.get("status", {}).get("podIP") for pod in fallback_pods}
    fallback_ips.discard(None)
    if not fallback_names or not fallback_ips:
        raise RuntimeError("fallback pods or pod IPs are missing; keeping the fallback")

    gateway_pods, gateway_ips = _service_endpoint_targets(runner, namespace, gateway_service)
    service_pods, service_ips = _service_endpoint_targets(
        runner, namespace, gateway_service.removesuffix("-gw")
    )
    if (fallback_names & (gateway_pods | service_pods)) or (fallback_ips & (gateway_ips | service_ips)):
        return True

    return _gateway_neg_contains_fallback(
        runner,
        namespace,
        gateway_service,
        fallback_pods,
        missing_is_present=True,
    )


def _gateway_neg_contains_fallback(
    runner: Runner,
    namespace: str,
    gateway_service: str,
    fallback_pods: Sequence[dict],
    *,
    missing_is_present: bool = False,
) -> bool:
    fallback_ips = {pod.get("status", {}).get("podIP") for pod in fallback_pods}
    fallback_ips.discard(None)
    if not fallback_ips:
        raise RuntimeError("fallback pod IPs are missing; keeping the fallback")
    groups, zones = _gateway_neg_groups(runner, namespace, gateway_service)
    if not groups or not zones:
        return missing_is_present

    for zone in zones:
        for group in groups.values():
            result = _run(
                runner,
                [
                    "gcloud",
                    "compute",
                    "network-endpoint-groups",
                    "list-network-endpoints",
                    group,
                    f"--zone={zone}",
                    "--format=json",
                    f"--project={GCP_PROJECT}",
                    "--quiet",
                ],
                capture=True,
            )
            endpoints = json.loads(result.stdout)
            if isinstance(endpoints, dict):
                endpoints = endpoints.get("items")
            if not isinstance(endpoints, list):
                raise RuntimeError("Gateway NEG endpoint listing returned an unexpected response")
            endpoint_ips: set[str] = set()
            for item in endpoints:
                endpoint = item.get("networkEndpoint", item)
                address = endpoint.get("ipAddress")
                if not address:
                    raise RuntimeError("Gateway NEG endpoint has no IP address; keeping the fallback")
                endpoint_ips.add(address)
            if fallback_ips & endpoint_ips:
                return True
    return False


def _wait_for_drain(
    runner: Runner,
    namespace: str,
    release: str,
    primary: dict,
    fallback: dict,
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
    drain_seconds: int = CONNECTION_DRAIN_SECONDS,
    timeout_seconds: int = QUEUE_WAIT_SECONDS,
) -> None:
    started = monotonic()
    timeout = started + timeout_seconds
    drain_deadline: float | None = None
    while True:
        fallback_pods = _pods(runner, namespace, fallback)
        detached = not _gateway_neg_has_fallback(runner, namespace, f"{release}-gw", fallback_pods)
        now = monotonic()
        if detached and drain_deadline is None:
            drain_deadline = now + drain_seconds
            print(f"Gateway NEG no longer contains fallback endpoints; starting the {drain_seconds}-second drain.")
        elif not detached:
            # A newly attached endpoint invalidates the previous drain window.
            drain_deadline = None
        if drain_deadline is not None:
            empty = _queue_is_empty(runner, namespace, (primary, fallback))
        else:
            empty = False
        now = monotonic()
        if empty and drain_deadline is not None and now >= drain_deadline:
            final_fallback_pods = _pods(runner, namespace, fallback)
            if not _gateway_neg_has_fallback(
                runner, namespace, f"{release}-gw", final_fallback_pods
            ):
                print(f"Queue depth is zero and the {drain_seconds}-second connection drain elapsed.")
                return
            drain_deadline = None
        remaining = timeout - now
        if remaining <= 0:
            raise TimeoutError("fallback did not detach and drain within 30 minutes; keeping the fallback")
        if drain_deadline is None:
            reason = "fallback endpoints remain attached to the Gateway"
        elif not empty:
            reason = "a primary or fallback pod has nonzero queue depth"
        else:
            reason = "waiting for the Gateway connection-drain window"
        print(f"Retaining the fallback: {reason}.")
        sleep(min(30, remaining))


def deploy(
    *,
    release: str,
    namespace: str,
    chart: str,
    base_values: str,
    steady_values: Sequence[str],
    drain_values: str,
    hpa_values: str,
    shared_values: str,
    image_digest: str,
    runner: Runner = subprocess.run,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest):
        raise ValueError("image digest must be sha256:<64 lowercase hex>")

    fallback_name = f"{release}-fallback"
    checkpoint = _read_routed_revision_checkpoint(runner, release, namespace)
    routed_revision_checkpoint = checkpoint[0] if checkpoint else None
    detached_revision_checkpoint = checkpoint[1] if checkpoint else None
    fallback = _deployment(runner, namespace, fallback_name)
    routed_revision: int | None = None
    detached_revision: int | None = None
    fallback_is_live = bool(fallback and int(fallback.get("spec", {}).get("replicas") or 0) > 0)
    detached_checkpoint_recovered = False

    # Check the durable checkpoint and Helm's operation state before deciding
    # that the fallback Deployment is absent or already routed. Final retirement
    # removes the Deployment before the post-upgrade HPA gate can complete.
    pending_operation = False
    pending_previous_revision: int | None = None
    if routed_revision_checkpoint is not None or fallback_is_live:
        pending_operation, pending_previous_revision = _pending_helm_operation(
            runner, release, namespace
        )

    if checkpoint is not None and detached_revision_checkpoint is not None:
        primary = _deployment(runner, namespace, release) if fallback_is_live else None
        route_already_restored = (
            not pending_operation
            and fallback_is_live
            and primary is not None
            and bool(_images(primary))
            and _images(primary) == _images(fallback)
            and _fallback_route_is_ready(runner, namespace, release, fallback)
        )
        if route_already_restored:
            print("Found the verified routed fallback; refreshing its stale retirement checkpoint.")
        else:
            print("Recovering the interrupted final upgrade from its detached Helm checkpoint.")
            fallback = _restore_detached_revision(
                runner,
                namespace,
                release,
                detached_revision_checkpoint,
                monotonic=monotonic,
                sleep=sleep,
            )
            fallback = _restore_fallback_routing(
                runner,
                namespace,
                release,
                chart,
                shared_values,
                fallback,
                monotonic=monotonic,
                sleep=sleep,
            )
        routed_revision_checkpoint = _refresh_routed_revision_checkpoint(
            runner, release, namespace
        )
        detached_revision_checkpoint = None
        fallback_is_live = True
        detached_checkpoint_recovered = True
    elif fallback_is_live:
        primary = _deployment(runner, namespace, release)
        if not primary:
            raise RuntimeError("fallback exists without the primary deployment; refusing production rollout")
        old_images = _images(primary)
        old_fallback_images = _images(fallback)
        if not old_images or old_images != old_fallback_images:
            raise RuntimeError("primary and serving fallback images differ; refusing to change live routing")

    if not detached_checkpoint_recovered and routed_revision_checkpoint is not None:
        if not fallback_is_live or pending_operation or not _fallback_route_is_ready(
            runner, namespace, release, fallback
        ):
            print("Recovering the interrupted diarizer retirement from its routed Helm checkpoint.")
            fallback = _restore_routed_revision(
                runner,
                namespace,
                release,
                routed_revision_checkpoint,
                monotonic=monotonic,
                sleep=sleep,
            )
    elif not detached_checkpoint_recovered and fallback_is_live:
        if pending_operation:
            if pending_previous_revision is None:
                raise RuntimeError(
                    "Helm has a pending operation and no prior revision to restore the fallback route"
                )
            print("Found an interrupted Helm detach; rolling back and verifying the fallback route.")
            fallback = _restore_routed_revision(
                runner,
                namespace,
                release,
                pending_previous_revision,
                monotonic=monotonic,
                sleep=sleep,
            )
        elif not _fallback_route_is_ready(runner, namespace, release, fallback):
            print("Found an interrupted detach; restoring the shared route before restarting the drain.")
            fallback = _restore_fallback_routing(
                runner,
                namespace,
                release,
                chart,
                shared_values,
                fallback,
                monotonic=monotonic,
                sleep=sleep,
            )

    fallback_is_live = bool(fallback and int(fallback.get("spec", {}).get("replicas") or 0) > 0)
    if fallback_is_live:
        primary = _deployment(runner, namespace, release)
        if not primary:
            raise RuntimeError("fallback exists without the primary deployment; refusing production rollout")
        old_images = _images(primary)
        old_fallback_images = _images(fallback)
        if not old_images or old_images != old_fallback_images:
            raise RuntimeError("primary and serving fallback images differ; refusing to change live routing")
        if not _external_hpa_metric_available(runner, namespace):
            raise RuntimeError(
                f"external HPA metric {EXTERNAL_HPA_METRIC} is empty or unavailable; keeping the fallback"
            )
        original_template = _template(fallback)

        # Reuse the live release's values so this policy-only upgrade leaves both
        # Services and the currently serving fallback pod template intact.
        _upgrade(
            runner,
            release,
            chart,
            namespace,
            reuse_values=True,
            sets=(("gateway.connectionDrainingSeconds", str(CONNECTION_DRAIN_SECONDS)),),
        )
        primary_after_policy = _deployment(runner, namespace, release)
        fallback_after_policy = _deployment(runner, namespace, fallback_name)
        if not primary_after_policy or not fallback_after_policy:
            raise RuntimeError("policy-only stage removed a serving deployment")
        if _images(primary_after_policy) != old_images or _images(fallback_after_policy) != old_fallback_images:
            raise RuntimeError("policy-only stage changed a serving image")
        if _template(fallback_after_policy) != original_template:
            raise RuntimeError("policy-only stage changed the fallback pod template")
        _wait_for_gateway_drain_timeout(
            runner,
            namespace,
            f"{release}-gw",
            monotonic=monotonic,
            sleep=sleep,
        )

        # Switch and qualify the new HPA signal while the fallback is still
        # routed. A missing adapter rule or inactive HPA must stop before detach.
        _upgrade(
            runner,
            release,
            chart,
            namespace,
            values=(hpa_values,),
            reuse_values=True,
        )
        _wait_for_hpa_active(
            runner,
            namespace,
            release,
            monotonic=monotonic,
            sleep=sleep,
        )
        routed_revision = _current_release_revision(runner, release, namespace)
        _write_routed_revision_checkpoint(runner, release, namespace, routed_revision)

        # Render the routing-only overlay against the effective live Helm values
        # and reject any pod-template delta before it reaches the API server.
        _assert_drain_preserves_fallback_template(
            runner,
            release,
            namespace,
            chart,
            drain_values,
            fallback,
        )

        # Keep the prior image and pod spec while the Services detach the fallback.
        try:
            _upgrade(
                runner,
                release,
                chart,
                namespace,
                values=(drain_values,),
                reuse_values=True,
            )
            primary_after = _deployment(runner, namespace, release)
            fallback_after = _deployment(runner, namespace, fallback_name)
            if (
                not primary_after
                or not fallback_after
                or int(fallback_after.get("spec", {}).get("replicas") or 0) < 1
            ):
                raise RuntimeError("fallback was not retained during the routing drain")
            if _images(primary_after) != old_images or _images(fallback_after) != old_fallback_images:
                raise RuntimeError("routing drain changed a live diarizer image; refusing fallback deletion")
            if _template(fallback_after) != original_template:
                raise RuntimeError("routing drain changed the fallback pod template; refusing fallback deletion")

            _wait_for_drain(
                runner,
                namespace,
                release,
                primary_after,
                fallback_after,
                monotonic=monotonic,
                sleep=sleep,
            )
            _wait_for_hpa_active(
                runner,
                namespace,
                release,
                monotonic=monotonic,
                sleep=sleep,
            )
            detached_revision = _current_release_revision(runner, release, namespace)
            _write_routed_revision_checkpoint(
                runner,
                release,
                namespace,
                routed_revision,
                detached_revision,
            )
        except Exception as drain_error:
            try:
                _restore_fallback_routing(
                    runner,
                    namespace,
                    release,
                    chart,
                    shared_values,
                    fallback,
                    monotonic=monotonic,
                    sleep=sleep,
                )
                _refresh_routed_revision_checkpoint(runner, release, namespace)
            except Exception as restore_error:
                raise RuntimeError(
                    f"drain failed ({drain_error}); fallback route restoration failed ({restore_error})"
                ) from drain_error
            raise

    # A new installation or an already-drained release has no serving fallback.
    # Only this final stage applies the newly published image and steady values.
    try:
        _upgrade(
            runner,
            release,
            chart,
            namespace,
            values=(base_values, *steady_values),
            sets=(("image.tag", ""), ("image.digest", image_digest)),
        )
        _wait_for_steady_release(
            runner,
            namespace,
            release,
            monotonic=monotonic,
            sleep=sleep,
        )
    except Exception as rollout_error:
        if detached_revision is not None and fallback and int(fallback.get("spec", {}).get("replicas") or 0) > 0:
            try:
                fallback = _restore_detached_revision(
                    runner,
                    namespace,
                    release,
                    detached_revision,
                    monotonic=monotonic,
                    sleep=sleep,
                )
                _restore_fallback_routing(
                    runner,
                    namespace,
                    release,
                    chart,
                    shared_values,
                    fallback,
                    monotonic=monotonic,
                    sleep=sleep,
                )
                _refresh_routed_revision_checkpoint(runner, release, namespace)
            except Exception as restore_error:
                raise RuntimeError(
                    "steady rollout failed "
                    f"({rollout_error}); staged recovery to the routed fallback failed ({restore_error})"
                ) from rollout_error
        raise
    _delete_routed_revision_checkpoint(runner, release, namespace)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--chart", required=True)
    parser.add_argument("--base-values", required=True)
    parser.add_argument("--steady-values", action="append", required=True)
    parser.add_argument("--drain-values", required=True)
    parser.add_argument("--hpa-values", required=True)
    parser.add_argument("--shared-values", required=True)
    parser.add_argument("--image-digest", required=True)
    args = parser.parse_args()
    try:
        deploy(
            release=args.release,
            namespace=args.namespace,
            chart=args.chart,
            base_values=args.base_values,
            steady_values=args.steady_values,
            drain_values=args.drain_values,
            hpa_values=args.hpa_values,
            shared_values=args.shared_values,
            image_digest=args.image_digest,
        )
    except (subprocess.CalledProcessError, RuntimeError, TimeoutError, ValueError, json.JSONDecodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
