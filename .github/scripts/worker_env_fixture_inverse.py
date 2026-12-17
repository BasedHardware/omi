#!/usr/bin/env python3
"""Server dry-run the inverse env patch on the two seeded SCA-6559 fixtures."""

import argparse
import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from worker_env_only import CONTEXT, SETTINGS, admission_metadata
from worker_image_only import digest, pod_spec, require

NAMESPACE = "sca-6559-batch-admission-fixtures"
NAMESPACE_TARGET = f"namespaces/{NAMESPACE}"
QUOTA_TARGET = "resourcequotas/block-fixture-pods-and-jobs"
QUOTA = {"count/pods": "0", "count/jobs.batch": "0"}
TARGETS = {
    "deployments.apps/sca-6559-inverse-deployment": ("apps/v1", "Deployment", "worker", "/spec/template"),
    "cronjobs.batch/sca-6559-inverse-cronjob": ("batch/v1", "CronJob", "repair", "/spec/jobTemplate/spec/template"),
}
RESTORED_ENV = [{"name": "SCA_6559_FIXTURE", "value": "true"}]
SEEDED_ENV = RESTORED_ENV + [{"name": name, "value": value} for name, value in SETTINGS.items()]
KUBECTL = ["kubectl", "--context", CONTEXT, "-n", NAMESPACE, "--request-timeout=30s"]


def request(verb, target, patch_file=None):
    if verb == "get" and target in (*TARGETS, NAMESPACE_TARGET, QUOTA_TARGET) and patch_file is None:
        options = []
    elif verb == "patch" and target in TARGETS and patch_file is not None:
        options = ["--type=json", "--dry-run=server", "--patch-file", str(patch_file)]
    else:
        raise ValueError("only named fixture reads and server dry-run patches are allowed")
    result = subprocess.run(KUBECTL + [verb, target, *options, "-o", "json"],
                            capture_output=True, text=True, timeout=45)
    if result.returncode:
        # Kubernetes errors can include object data and patch contents.
        reason = "forbidden" if result.stderr.startswith("Error from server (Forbidden):") else "request failed"
        raise ValueError(f"{verb} {target}: {reason}")
    return json.loads(result.stdout)


def isolation(namespace_uid):
    namespace = request("get", NAMESPACE_TARGET)
    meta = namespace["metadata"]
    require(meta["name"] == NAMESPACE and meta["uid"] == namespace_uid
            and not meta.get("deletionTimestamp") and namespace["status"]["phase"] == "Active",
            "fixture namespace differs from the approved active namespace")
    quota = request("get", QUOTA_TARGET)
    meta = quota["metadata"]
    require(meta["name"] == QUOTA_TARGET.split("/")[1] and meta["namespace"] == NAMESPACE
            and meta.get("uid") and not meta.get("deletionTimestamp")
            and quota["spec"]["hard"] == QUOTA and quota["status"]["hard"] == QUOTA
            and quota["status"]["used"] == QUOTA, "fixture Pod and Job quotas are not active and empty")
    return meta["uid"]


def inverse(target, obj, approved):
    version, kind, container_name, template = TARGETS[target]
    meta = obj["metadata"]
    spec = obj["spec"]
    require((obj["apiVersion"], obj["kind"], meta["namespace"], meta["name"], meta["uid"])
            == (version, kind, NAMESPACE, target.split("/")[1], approved["uid"])
            and meta.get("resourceVersion") and not meta.get("deletionTimestamp")
            and digest(spec) == approved["seeded_spec_sha256"],
            f"{target}: fixture differs from approved identity or seeded spec")
    inert = spec.get("replicas") == 0 if kind == "Deployment" else spec.get("suspend") is True
    pod = pod_spec(obj)
    containers = pod["containers"]
    require(inert and pod.get("automountServiceAccountToken") is False and len(containers) == 1
            and containers[0]["name"] == container_name and containers[0]["env"] == SEEDED_ENV
            and not containers[0].get("envFrom"), f"{target}: fixture is not inert and seeded")
    container_path = f"{template}/spec/containers/0"
    env_path = f"{container_path}/env"
    operations = [
        {"op": "test", "path": "/metadata/uid", "value": meta["uid"]},
        {"op": "test", "path": "/metadata/resourceVersion", "value": meta["resourceVersion"]},
        {"op": "test", "path": f"{container_path}/name", "value": container_name},
        {"op": "test", "path": env_path, "value": SEEDED_ENV},
        *({"op": "remove", "path": f"{env_path}/{index}"}
          for index in reversed(range(len(RESTORED_ENV), len(SEEDED_ENV)))),
    ]
    projected = copy.deepcopy(obj)
    pod_spec(projected)["containers"][0]["env"] = RESTORED_ENV
    return operations, projected["spec"]


def rehearse(baseline):
    uid_pattern = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
    namespace_uid = baseline["namespace_uid"]
    policy_receipt = baseline["policy_receipt"]
    approved = baseline["workloads"]
    require(re.fullmatch(uid_pattern, namespace_uid)
            and re.fullmatch(r"https://[A-Za-z0-9._~:/?#@!&=+%,;-]{1,492}", policy_receipt)
            and set(approved) == set(TARGETS)
            and all(re.fullmatch(uid_pattern, fixture["uid"])
                    and re.fullmatch(r"[0-9a-f]{64}", fixture["seeded_spec_sha256"])
                    for fixture in approved.values()),
            "expected approved namespace and both fixture identities, spec hashes and policy receipt")
    quota_uid = isolation(namespace_uid)
    seeded = {target: request("get", target) for target in TARGETS}
    # Validate both approved seeds before sending either PATCH.
    previews = {target: inverse(target, seeded[target], approved[target]) for target in TARGETS}
    results = {}
    for target, (operations, expected) in previews.items():
        original = seeded[target]
        result = {
            "uid": original["metadata"]["uid"],
            "seeded_spec_sha256": approved[target]["seeded_spec_sha256"],
            "resource_version": original["metadata"]["resourceVersion"],
        }
        try:
            with tempfile.TemporaryDirectory(prefix="worker-fixture-inverse-") as directory:
                path = Path(directory) / "patch.json"
                path.write_text(json.dumps(operations), encoding="utf-8")
                admitted = request("patch", target, path)
            require(admitted["spec"] == expected and admission_metadata(admitted) == admission_metadata(original),
                    f"{target}: admission changed fields outside the inverse patch")
            after = request("get", target)
            require(after["spec"] == original["spec"] and admission_metadata(after) == admission_metadata(original),
                    f"{target}: seeded identity or spec changed after the dry-run")
            result.update(admitted=True, restored_spec_sha256=digest(expected), seeded_spec_rechecked=True)
        except (json.JSONDecodeError, KeyError, TypeError, subprocess.TimeoutExpired):
            result.update(admitted=False, reason="invalid or missing Kubernetes response")
        except ValueError as error:
            result.update(admitted=False, reason=str(error))
        results[target] = result
    try:
        isolation_rechecked = isolation(namespace_uid) == quota_uid
    except (ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        isolation_rechecked = False
    ok = isolation_rechecked and all(result["admitted"] for result in results.values())
    print(json.dumps({
        "ok": ok, "context": CONTEXT, "namespace": NAMESPACE, "namespace_uid": namespace_uid,
        "quota_uid": quota_uid, "isolation_rechecked": isolation_rechecked,
        "policy_receipt": policy_receipt, "workloads": results,
    }, indent=2))
    return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    args = parser.parse_args()
    try:
        return rehearse(json.loads(args.baseline.read_text(encoding="utf-8")))
    except (OSError, KeyError, TypeError, json.JSONDecodeError, subprocess.TimeoutExpired):
        print("Fixture inverse rehearsal failed to read an approved baseline or Kubernetes response", file=sys.stderr)
    except ValueError as error:
        print(f"Fixture inverse rehearsal failed: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
