"""Only the two fixed production resources can be changed, under their existing workflow locks."""

import copy
import json
import subprocess
import sys

import messaging_operations as messaging
import notifications_job_image_only as cloud
import worker_image_only as worker
from side_service_image import bind, command, dispatch
from worker_image_only import digest, kubectl, require

SEAL = "record-seal-worker"
JOB = "projects/based-hardware/locations/us-central1/jobs/messaging-maintenance-job"


def configuration(job):
    require(not job.keys() - cloud.CONFIG_FIELDS - cloud.OUTPUT_FIELDS - {"etag"}, "Unknown Job fields")
    require(
        job["name"] in (JOB, JOB.replace("based-hardware", "208440318997")) and not job.get("deleteTime"),
        "Wrong or deleted Job",
    )
    return {**{key: job[key] for key in cloud.CONFIG_FIELDS if key in job}, "name": JOB}


def job_roll(roll, apply, request):
    before, after = roll.images
    live = request(JOB)
    generation = roll.generation + int(roll.inverse)
    cloud.require_live_generation(live, str(generation))
    current = configuration(live)

    def patch(document, validate_only=True):
        body = {**document, "etag": live["etag"]}
        result, _ = cloud.patch_job(request, body, job_name=JOB, validate_only=validate_only)
        return configuration(result)

    target = messaging.validate_image_change(current, before, after, patch)
    bind(roll, live["uid"], digest(target if roll.inverse else current), apply)
    if not apply:
        return
    require(patch(target, False) == target, "Unexpected update result")
    updated = request(JOB)
    cloud.require_live_generation(updated, str(generation + 1))
    require(updated["uid"] == live["uid"] and configuration(updated) == target, "Job readback drift")
    print(f"Updated messaging-maintenance-job generation {generation + 1} to {after}. Scheduled execution pending.")


def deployment(name):
    return kubectl("get", "deployment", name, "-o", "json")


def healthy(obj, name, image):
    spec, status = obj["spec"], obj["status"]
    replicas = spec["replicas"]
    require(
        replicas > 0
        and status["observedGeneration"] == obj["metadata"]["generation"]
        and all(
            status.get(key) == replicas for key in ("replicas", "updatedReplicas", "readyReplicas", "availableReplicas")
        )
        and not status.get("unavailableReplicas")
        and not status.get("terminatingReplicas"),
        "Incomplete rollout",
    )
    selector = ",".join(f"{k}={v}" for k, v in spec["selector"]["matchLabels"].items())
    require(selector and not spec["selector"].get("matchExpressions"), "Unexpected pod selector")
    pods = kubectl("get", "pods", "-l", selector, "-o", "json")["items"]
    require(len(pods) == replicas, "Missing or draining pods")
    for pod in pods:
        state = pod["status"]
        require(
            not pod["metadata"].get("deletionTimestamp")
            and state["phase"] == "Running"
            and any(c["type"] == "Ready" and c["status"] == "True" for c in state["conditions"]),
            "Unready pod",
        )
        (container,) = (c for c in state["containerStatuses"] if c["name"] == name)
        require(
            container["ready"]
            and "running" in container["state"]
            and container["imageID"].split("@")[-1] == image.split("@")[-1],
            "Wrong or unhealthy running digest",
        )
    print(f'{obj["metadata"]["name"]} {replicas}/{replicas} Ready on {image}')


def batch_ready(image):
    batch = deployment(worker.TARGET)
    require(worker.target_state(batch)[0]["image"] == image, "Primary batch digest moved")
    healthy(batch, "worker", image)


def seal_spec(obj, image):
    meta, spec = obj["metadata"], obj["spec"]
    require(
        meta["name"] == SEAL
        and meta["namespace"] == worker.NAMESPACE
        and meta["uid"]
        and not meta.get("deletionTimestamp")
        and not spec.get("paused"),
        "Unstable seal deployment",
    )
    pod = worker.pod_spec(obj)
    (container,) = pod["containers"]
    require(
        spec["strategy"]["type"] == "RollingUpdate"
        and spec["strategy"]["rollingUpdate"] == {"maxSurge": 0, "maxUnavailable": 1}
        and pod["terminationGracePeriodSeconds"] >= 30
        and container["name"] == "seal"
        and container["command"] == ["python", "scripts/record_seal_worker.py"]
        and container["readinessProbe"]["httpGet"]["path"] == "/metrics"
        and container["image"] == image,
        "Unexpected seal image, entrypoint or drain contract",
    )
    return worker.identity_spec(obj)


def seal_roll(roll, apply):
    before, after = roll.images
    if not roll.inverse:
        batch_ready(after)
    obj = deployment(SEAL)
    meta = obj["metadata"]
    spec = seal_spec(obj, before)
    # A scale by the bound HPA can advance generation during rollout. Only a
    # template roll advances the Deployment revision. Never undo a later roll.
    revision = int(meta["annotations"]["deployment.kubernetes.io/revision"])
    if roll.inverse:
        require(meta["generation"] > roll.generation, "Expected the forward generation")
    else:
        require(meta["generation"] == roll.generation, "Seal generation drift")
        healthy(obj, "seal", before)
    hpas = worker.autoscalers(kubectl("get", "hpa", "-o", "json")["items"])
    target = copy.deepcopy(spec)
    target["template"]["spec"]["containers"][0]["image"] = after
    bind(roll, meta["uid"], digest([hpas, revision - int(roll.inverse), target if roll.inverse else spec]), apply)
    path = "/spec/template/spec/containers/0/image"
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": meta["uid"]},
        {"op": "test", "path": "/metadata/resourceVersion", "value": meta["resourceVersion"]},
        {"op": "test", "path": path, "value": before},
        {"op": "replace", "path": path, "value": after},
    ]
    inverse = [{"op": "test", "path": path, "value": after}, {"op": "replace", "path": path, "value": before}]

    def update(operations, dry_run=True):
        flags = ["--dry-run=server"] if dry_run else []
        return kubectl("patch", "deployment", SEAL, "--type=json", "-p", json.dumps(operations), "-o", "json", *flags)

    require(
        seal_spec(update(patch), after) == target and seal_spec(update(patch + inverse), before) == spec,
        "Server dry-run changed seal configuration",
    )
    if not apply:
        return
    require(seal_spec(update(patch, False), after) == target, "Unexpected seal update")
    subprocess.run(
        ["kubectl", "-n", worker.NAMESPACE, "rollout", "status", f"deployment/{SEAL}", "--timeout=1200s"],
        timeout=1230,
        check=True,
    )
    updated = deployment(SEAL)
    require(updated["metadata"]["uid"] == meta["uid"] and seal_spec(updated, after) == target, "Seal readback drift")
    healthy(updated, "seal", after)
    if not roll.inverse:
        batch_ready(after)


if __name__ == "__main__":
    roll = dispatch()
    apply = {"prepare": False, "apply": True}[sys.argv[1]]
    if roll.seal:
        seal_roll(roll, apply)
    else:
        token = command("gcloud", "auth", "print-access-token", "--quiet")
        job_roll(roll, apply, lambda path, body=None: cloud.request_job(token, path, body))
