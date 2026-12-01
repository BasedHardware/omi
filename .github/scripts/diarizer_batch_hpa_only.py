#!/usr/bin/env python3
"""Patch only the production batch diarizer HPA floor under the GKE deploy lock."""

from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

NAMESPACE = "prod-omi-backend"
TARGET = "prod-omi-diarizer-batch"
GATEWAY_SERVICE = f"{TARGET}-gw"
EXPECTED_SELECTOR = {
    "app.kubernetes.io/name": "diarizer",
    "omi.ai/diarizer-batch-route": "prod",
}
QUEUE_METRIC = "omi_diarization_v2_queue_depth"
READY_TIMEOUT_SECONDS = 900


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def kubectl(*args: str) -> dict:
    result = subprocess.run(
        ["kubectl", "-n", NAMESPACE, *args, "--request-timeout=30s"],
        capture_output=True,
        text=True,
        timeout=45,
    )
    require(result.returncode == 0, "kubectl failed; inspect the release before retrying")
    return json.loads(result.stdout)


def checked_hpa(obj: dict) -> dict:
    meta = obj.get("metadata", {})
    require(
        obj.get("apiVersion") == "autoscaling/v2"
        and obj.get("kind") == "HorizontalPodAutoscaler"
        and meta.get("namespace") == NAMESPACE
        and meta.get("name") == TARGET
        and meta.get("uid")
        and not meta.get("deletionTimestamp"),
        "unexpected or unstable HPA identity",
    )
    spec = obj.get("spec", {})
    require(
        spec.get("scaleTargetRef")
        == {"apiVersion": "apps/v1", "kind": "Deployment", "name": TARGET},
        "HPA no longer targets the production batch Deployment",
    )
    require(spec.get("minReplicas") in (1, 3) and spec.get("maxReplicas") == 5, "unexpected HPA bounds")
    metrics = spec.get("metrics", [])
    require(len(metrics) == 1, "HPA must have exactly one queue-depth metric")
    metric = metrics[0]
    pods = metric.get("pods", {})
    metric_id = pods.get("metric", {})
    target = pods.get("target", {})
    require(
        metric.get("type") == "Pods"
        and metric_id.get("name") == QUEUE_METRIC
        and metric_id.get("selector") in (None, {})
        and target.get("type") == "AverageValue"
        and str(target.get("averageValue")) == "2"
        and target.get("averageUtilization") is None,
        "HPA metric differs from the reviewed queue-depth contract",
    )
    return obj


def checked_deployment(obj: dict) -> dict:
    meta = obj.get("metadata", {})
    require(
        obj.get("apiVersion") == "apps/v1"
        and obj.get("kind") == "Deployment"
        and meta.get("namespace") == NAMESPACE
        and meta.get("name") == TARGET
        and meta.get("uid")
        and not meta.get("deletionTimestamp"),
        "unexpected or unstable batch Deployment identity",
    )
    containers = obj.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
    require(containers and all(container.get("image") for container in containers), "Deployment image is missing")
    return obj


def checked_service(obj: dict) -> dict:
    meta = obj.get("metadata", {})
    spec = obj.get("spec", {})
    require(
        obj.get("apiVersion") == "v1"
        and obj.get("kind") == "Service"
        and meta.get("namespace") == NAMESPACE
        and meta.get("name") == GATEWAY_SERVICE
        and meta.get("uid")
        and spec.get("type") == "ClusterIP"
        and spec.get("selector") == EXPECTED_SELECTOR,
        "gateway Service identity or selector differs from the reviewed batch route",
    )
    return obj


def ready_endpoints(slices: dict) -> set[str]:
    addresses = set()
    for endpoint_slice in slices.get("items", []):
        for endpoint in endpoint_slice.get("endpoints", []):
            if endpoint.get("conditions", {}).get("ready") is True:
                addresses.update(endpoint.get("addresses", []))
    return addresses


def read_live(run=kubectl) -> dict:
    hpa = checked_hpa(run("get", "hpa", TARGET, "-o", "json"))
    deployment = checked_deployment(run("get", "deployment", TARGET, "-o", "json"))
    service = checked_service(run("get", "service", GATEWAY_SERVICE, "-o", "json"))
    slices = run(
        "get",
        "endpointslices",
        "-l",
        f"kubernetes.io/service-name={GATEWAY_SERVICE}",
        "-o",
        "json",
    )
    return {"hpa": hpa, "deployment": deployment, "service": service, "slices": slices}


def compare_preserved(before: dict, after: dict, target_min: int) -> None:
    old_hpa = before["hpa"]
    new_hpa = checked_hpa(after["hpa"])
    expected_hpa_spec = copy.deepcopy(old_hpa["spec"])
    expected_hpa_spec["minReplicas"] = target_min
    require(new_hpa["metadata"]["uid"] == old_hpa["metadata"]["uid"], "HPA identity changed")
    require(new_hpa["spec"] == expected_hpa_spec, "HPA changed beyond minReplicas")

    old_deployment = before["deployment"]
    new_deployment = checked_deployment(after["deployment"])
    require(new_deployment["metadata"]["uid"] == old_deployment["metadata"]["uid"], "Deployment identity changed")
    old_spec = copy.deepcopy(old_deployment["spec"])
    new_spec = copy.deepcopy(new_deployment["spec"])
    old_spec.pop("replicas", None)
    new_spec.pop("replicas", None)
    require(new_spec == old_spec, "Deployment changed beyond HPA-owned replica count")

    old_service = before["service"]
    new_service = checked_service(after["service"])
    require(
        new_service["metadata"]["uid"] == old_service["metadata"]["uid"]
        and new_service["spec"] == old_service["spec"],
        "gateway Service changed during the HPA operation",
    )


def serving_counts(live: dict) -> dict:
    deployment = live["deployment"]
    hpa_status = live["hpa"].get("status", {})
    return {
        "desiredReplicas": hpa_status.get("desiredReplicas", 0),
        "currentReplicas": hpa_status.get("currentReplicas", 0),
        "deploymentReplicas": deployment.get("spec", {}).get("replicas", 0),
        "readyReplicas": deployment.get("status", {}).get("readyReplicas", 0),
        "gatewayReadyEndpoints": len(ready_endpoints(live["slices"])),
    }


def wait_for_serving(before: dict, target_min: int, *, run=kubectl, timeout=READY_TIMEOUT_SECONDS) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        live = read_live(run)
        compare_preserved(before, live, target_min)
        counts = serving_counts(live)
        generation = live["deployment"]["metadata"].get("generation", 0)
        observed = live["deployment"].get("status", {}).get("observedGeneration", 0)
        if (
            live["hpa"]["spec"]["minReplicas"] == target_min
            and all(counts[key] >= target_min for key in counts)
            and observed >= generation
        ):
            return live
        if time.monotonic() >= deadline:
            raise ValueError(
                f"HPA floor applied, but {target_min} serving gateway endpoint(s) did not become ready in 15 minutes"
            )
        time.sleep(10)


def patch_floor(before: dict, target_min: int, *, run=kubectl, preview: bool = False) -> dict:
    hpa = before["hpa"]
    old_spec = hpa["spec"]
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": hpa["metadata"]["uid"]},
        {"op": "test", "path": "/spec", "value": old_spec},
        {"op": "replace", "path": "/spec/minReplicas", "value": target_min},
    ]
    preview_flags = ("--dry-run=server",) if preview else ()
    try:
        result = run("patch", "hpa", TARGET, "--type=json", "-p", json.dumps(patch), *preview_flags, "-o", "json")
    except (ValueError, subprocess.TimeoutExpired, OSError):
        if preview:
            raise
        # A lost API response is ambiguous. Read the object once; never repeat the write.
        observed = checked_hpa(run("get", "hpa", TARGET, "-o", "json"))
        expected_spec = copy.deepcopy(old_spec)
        expected_spec["minReplicas"] = target_min
        require(
            observed["metadata"]["uid"] == hpa["metadata"]["uid"] and observed["spec"] == expected_spec,
            "HPA patch outcome is not the requested minReplicas; inspect production before retrying",
        )
        return observed
    expected_spec = copy.deepcopy(old_spec)
    expected_spec["minReplicas"] = target_min
    require(
        result.get("metadata", {}).get("uid") == hpa["metadata"]["uid"]
        and result.get("spec") == expected_spec,
        "HPA patch changed unexpected fields; inspect production before retrying",
    )
    return result


def execute(operation: str, target_min: int, source: str, *, run=kubectl, wait=wait_for_serving, emit=None) -> None:
    require(operation in ("plan", "apply"), "operation must be plan or apply")
    require(target_min in (1, 3), "target minReplicas must be 1 (rollback) or 3 (activation)")
    require(re.fullmatch(r"[a-f0-9]{40}", source), "source must be a full commit SHA")
    if target_min == 3:
        values = Path("backend/charts/diarizer/prod_omi_diarizer_batch_values.yaml").read_text(encoding="utf-8")
        floors = re.findall(r"(?m)^\s+minReplicas:\s*(\d+)\s*(?:#.*)?$", values)
        require(floors == ["3"], "activation target must match the merged chart's three-replica floor")
    before = read_live(run)
    current_min = before["hpa"]["spec"]["minReplicas"]
    images = [container["image"] for container in before["deployment"]["spec"]["template"]["spec"]["containers"]]
    require(ready_endpoints(before["slices"]), "gateway has no ready endpoint before the HPA change")
    receipt = {
        "operation": operation,
        "source": source,
        "namespace": NAMESPACE,
        "hpa": TARGET,
        "hpaUid": before["hpa"]["metadata"]["uid"],
        "minReplicas": {"before": current_min, "target": target_min},
        "maxReplicas": before["hpa"]["spec"]["maxReplicas"],
        "metric": QUEUE_METRIC,
        "gatewayService": GATEWAY_SERVICE,
        "readyGatewayEndpointsBefore": len(ready_endpoints(before["slices"])),
        "deploymentImagesPreserved": images,
    }
    if operation == "plan":
        if current_min != target_min:
            patch_floor(before, target_min, run=run, preview=True)
        receipt["phase"] = "read-only plan"
        receipt["serverDryRun"] = current_min != target_min
    else:
        if current_min != target_min:
            patch_floor(before, target_min, run=run)
        live = wait(before, target_min, run=run)
        receipt["phase"] = "serving readback"
        receipt["serving"] = serving_counts(live)
        receipt["deploymentImagesPreserved"] = [
            container["image"]
            for container in live["deployment"]["spec"]["template"]["spec"]["containers"]
        ]
    if emit:
        emit(receipt)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("plan", "apply"))
    parser.add_argument("--target-min", type=int, required=True)
    parser.add_argument("--source", required=True)
    args = parser.parse_args()

    def emit(receipt: dict) -> None:
        receipt["workflowSHA"] = os.environ["GITHUB_WORKFLOW_SHA"]
        receipt["actor"] = os.environ.get("GITHUB_ACTOR", "unknown")
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
            summary.write(f"### Diarizer batch HPA-only receipt\n\n```json\n{json.dumps(receipt, indent=2)}\n```\n")

    try:
        require(os.environ.get("GITHUB_ACTIONS") == "true", "HPA-only mode requires GitHub Actions")
        require(os.environ.get("GITHUB_REF") == "refs/heads/main", "HPA-only mode requires main")
        execute(args.operation, args.target_min, args.source, emit=emit)
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError, OSError, subprocess.TimeoutExpired):
        print("HPA-only operation failed while reading Kubernetes state or writing its receipt", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"HPA-only operation refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
