#!/usr/bin/env python3
"""Inventory and server dry-run only for the five production batch canonical env templates."""

import argparse
import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from worker_image_only import (
    NAMESPACE,
    PB_LIST,
    autoscalers,
    digest,
    identity_spec,
    pod_spec,
    require,
    require_pb_inactive,
)

CONTEXT = "gke_based-hardware_us-central1_prod-omi-gke"
TARGETS = {
    "deployments.apps/prod-omi-batch-pipeline-worker": ("apps/v1", "Deployment", "worker"),
    "deployments.apps/prod-omi-batch-pipeline-worker-t4": ("apps/v1", "Deployment", "worker"),
    "deployments.apps/record-seal-worker": ("apps/v1", "Deployment", "seal"),
    "cronjobs.batch/record-seal-repair": ("batch/v1", "CronJob", "repair"),
    "cronjobs.batch/record-seal-sweeper": ("batch/v1", "CronJob", "sweeper"),
}
HPAS = (
    "horizontalpodautoscalers.autoscaling/prod-omi-batch-pipeline-worker",
    "horizontalpodautoscalers.autoscaling/record-seal-worker",
)
SETTINGS = {
    "BUCKET_AUDIO_CANONICAL_REGIONAL": "omi-audio-canonical-uc1",
    "AUDIO_CANONICAL_REGIONAL_WAL_PERCENT": "0",
    "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "0",
    "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "false",
}
PIN = re.compile(r"[^\s@]+@sha256:[a-f0-9]{64}")
KUBECTL = ["kubectl", "--context", CONTEXT, "-n", NAMESPACE, "--request-timeout=30s"]


def execute(args):
    method, target = args[:2]
    is_read = method == "get" and (target in TARGETS or target in HPAS) and args[2:] == ["-o", "json"]
    is_read = is_read or tuple(args) == PB_LIST
    is_preview = (
        method == "patch" and target in TARGETS and len(args) == 8
        and args[2:5] == ["--type=json", "--dry-run=server", "--patch-file"] and args[6:] == ["-o", "json"]
    )
    require(is_read or is_preview, "only named reads and server dry-run patches are allowed")
    result = subprocess.run(KUBECTL + args, capture_output=True, text=True, timeout=45)
    # Kubernetes errors can quote patch bodies. Report a bounded reason and never log raw stderr.
    if result.returncode:
        if result.stderr.startswith("Error from server (Forbidden):"):
            raise ValueError("forbidden")
        raise ValueError("Kubernetes request failed")
    return json.loads(result.stdout)


def read(target):
    require(target in TARGETS or target in HPAS, "unexpected read target")
    return execute(["get", target, "-o", "json"])


def preview(target, operations):
    require(target in TARGETS, "unexpected patch target")
    with tempfile.TemporaryDirectory(prefix="worker-env-patch-") as directory:
        path = Path(directory) / "patch.json"
        path.write_text(json.dumps(operations), encoding="utf-8")
        return execute(["patch", target, "--type=json", "--dry-run=server", "--patch-file", str(path), "-o", "json"])


def read_hpas():
    hpas = {}
    for target in HPAS:
        hpa = read(target)
        name = target.split("/")[1]
        meta = hpa["metadata"]
        require(
            hpa["kind"] == "HorizontalPodAutoscaler" and meta["namespace"] == NAMESPACE
            and meta["name"] == name and hpa["spec"]["scaleTargetRef"]["name"] == name,
            "unexpected HPA identity",
        )
        hpas[name] = hpa
    return {
        binding["name"]: {
            "uid": binding["uid"],
            "spec_sha256": binding["spec_sha256"],
            "min": hpas[binding["name"]]["spec"].get("minReplicas", 1),
            "max": hpas[binding["name"]]["spec"]["maxReplicas"],
        }
        for binding in autoscalers(hpas.values())
    }


def inspect(target, obj):
    api_version, kind, container_name = TARGETS[target]
    meta = obj["metadata"]
    require(
        obj["apiVersion"] == api_version and obj["kind"] == kind
        and meta["namespace"] == NAMESPACE and meta["name"] == target.split("/")[1]
        and meta.get("uid") and meta.get("resourceVersion") and not meta.get("deletionTimestamp"),
        "unexpected or unstable workload identity",
    )
    pod = pod_spec(obj)
    matches = [i for i, container in enumerate(pod["containers"]) if container["name"] == container_name]
    require(len(matches) == 1, "expected exactly one target container")
    index = matches[0]
    container = pod["containers"][index]
    env = container.get("env")
    require(isinstance(env, list) and not container.get("envFrom"), "unexpected env layout")
    require(all(entry["name"] not in SETTINGS for entry in env), "canonical settings already present")
    images = {
        f"{field}/{item['name']}": item["image"]
        for field in ("containers", "initContainers")
        for item in pod.get(field, [])
    }
    require(all(PIN.fullmatch(image) for image in images.values()), "every image must have a digest pin")
    identity = {"uid": meta["uid"], "images": images, "spec_sha256": digest(identity_spec(obj))}
    return identity, index, env


def snapshot():
    # Verify ownership before excluding HPA-controlled replica counts from the saved inventory.
    hpas = read_hpas()
    require_pb_inactive(execute(list(PB_LIST))["items"], "env")
    workloads = {target: read(target) for target in TARGETS}
    identities = {target: inspect(target, obj)[0] for target, obj in workloads.items()}
    return {"schema": 1, "hpas": hpas, "workloads": identities}, workloads


def patches(target, obj):
    _, index, env = inspect(target, obj)
    template = "/spec/template" if obj["kind"] == "Deployment" else "/spec/jobTemplate/spec/template"
    container = f"{template}/spec/containers/{index}"
    env_path = f"{container}/env"
    additions = [{"name": name, "value": value} for name, value in SETTINGS.items()]
    forward = [
        {"op": "test", "path": "/metadata/uid", "value": obj["metadata"]["uid"]},
        {"op": "test", "path": "/metadata/resourceVersion", "value": obj["metadata"]["resourceVersion"]},
        {"op": "test", "path": f"{container}/name", "value": TARGETS[target][2]},
        {"op": "test", "path": env_path, "value": env},
        *({"op": "add", "path": f"{env_path}/-", "value": entry} for entry in additions),
    ]
    round_trip = [
        *forward,
        {"op": "test", "path": env_path, "value": env + additions},
        *(
            {"op": "remove", "path": f"{env_path}/{i}"}
            for i in reversed(range(len(env), len(env) + len(additions)))
        ),
    ]
    expected = copy.deepcopy(obj["spec"])
    projected = dict(obj, spec=expected)
    pod_spec(projected)["containers"][index]["env"].extend(additions)
    return forward, round_trip, expected


def admission_metadata(obj):
    server_fields = {"generation", "resourceVersion", "managedFields"}
    return {name: value for name, value in obj["metadata"].items() if name not in server_fields}


def rehearse(baseline):
    current, workloads = snapshot()
    require(current == baseline, "saved workload or HPA baseline differs from live inventory")
    results = {}
    for target, obj in workloads.items():
        forward, round_trip, expected = patches(target, obj)
        evidence = {"resource_version": obj["metadata"]["resourceVersion"]}
        for direction, operations, spec in (
            ("forward", forward, expected), ("round_trip", round_trip, obj["spec"]),
        ):
            try:
                admitted = preview(target, operations)
                require(
                    admitted["spec"] == spec and admission_metadata(admitted) == admission_metadata(obj),
                    "admission changed fields outside the expected patch",
                )
                evidence[direction] = {"admitted": True, "spec_sha256": digest(admitted["spec"])}
            except (ValueError, KeyError, subprocess.TimeoutExpired) as error:
                if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError):
                    reason = str(error)
                else:
                    reason = "invalid or missing Kubernetes response"
                evidence[direction] = {"admitted": False, "reason": reason}
        results[target] = evidence
    try:
        hpas_match = read_hpas() == current["hpas"]
    except (ValueError, KeyError, subprocess.TimeoutExpired):
        hpas_match = False
    ok = hpas_match and all(
        entry[direction]["admitted"] for entry in results.values() for direction in ("forward", "round_trip")
    )
    print(json.dumps({
        "ok": ok, "context": CONTEXT, "namespace": NAMESPACE, "baseline": current,
        "settings": SETTINGS, "hpas_rechecked": hpas_match, "workloads": results,
    }, indent=2))
    return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inventory")
    commands.add_parser("rehearse").add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "inventory":
            baseline, _ = snapshot()
            print(json.dumps(baseline, indent=2))
            return 0
        return rehearse(json.loads(args.baseline.read_text(encoding="utf-8")))
    except (OSError, KeyError, TypeError, json.JSONDecodeError, subprocess.TimeoutExpired):
        print("Worker env rehearsal failed to read a valid baseline or Kubernetes response", file=sys.stderr)
    except ValueError as error:
        print(f"Worker env rehearsal failed: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
