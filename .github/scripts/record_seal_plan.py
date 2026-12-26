"""Server admission only for the three SCA-10513 templates. No apply or standalone inverse."""

import copy
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time
from urllib.parse import urlsplit

import admit_producer_proof as proof
import worker_image_only as worker
from worker_image_only import require

MODE = "record-seal-cronjob-plan"
SERVICE = "batch-pipeline-worker"
TARGETS = {
    "CronJob/record-seal-repair": "repair",
    "CronJob/record-seal-sweeper": "sweeper",
    "Deployment/" + worker.T4_TARGET: "worker",
}
GUARDS = (
    "08646eeb363a8d183191ceb4df94ed72ff4b41b5",
    "8d8bcb441c70ad0696c1d5d6a00b599bb4ca824f",
    "795a46c2977264172475977d0cf971aed539745b",
    "f59b15c0b4f9faf491c23b3afe6b8e5b477c1551",
    "ec3c1c7c9c6083c391fa8c18aba43a8cd102a857",
)


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate field")
    return dict(pairs)


def parse(inputs):
    fixed = {"mode": MODE, "service": SERVICE, "environment": "prod", "worker_dry_run": "true"}
    defaults = {"t4_operation": "plan", "depth_operation": "plan",
                "break_glass_lock": "false", "preserve_live_worker": "false"}
    require(all(inputs.get(k) == v for k, v in fixed.items()), "wrong scope")
    for key, value in inputs.items():
        if key not in fixed and key not in ("branch", "image_digest", "worker_live_baseline"):
            require(value == defaults.get(key, ""), "conflicting option")
    source = inputs["branch"]
    image = worker.REPOSITORY + "@" + inputs["image_digest"]
    require(re.fullmatch("[0-9a-f]{40}", source) and worker.IMAGE.fullmatch(image), "pin source and digest")
    baseline = json.loads(inputs["worker_live_baseline"], object_pairs_hook=unique)
    require(set(baseline) == {"inventory_sha256", "targets"}
            and re.fullmatch("[0-9a-f]{64}", baseline["inventory_sha256"])
            and set(baseline["targets"]) == TARGETS.keys(), "wrong inventory")
    for row in baseline["targets"].values():
        require(set(row) == {"uid", "resourceVersion", "generation", "image"}
                and re.fullmatch("[a-zA-Z0-9-]+", row["uid"])
                and re.fullmatch("[1-9][0-9]*", row["resourceVersion"])
                and type(row["generation"]) is int and row["generation"] > 0
                and worker.IMAGE.fullmatch(row["image"]) and row["image"] != image, "invalid target")
    return {"source": source, "image": image, "baseline": baseline}


def provenance(plan):
    resolved = proof.resolve(plan["image"])
    require(resolved["revision"] == plan["source"] and resolved["attestation_run"], "unproven build")
    for commit in GUARDS:
        require(proof.run(["git", "merge-base", "--is-ancestor", commit, plan["source"]]).returncode == 0,
                "required guard missing")


def controls(endpoint, plan, previous=None):
    """Read a fresh Release decision. The operator's host lock cannot be queried by Actions locally."""
    url = urlsplit(endpoint)
    require(url.scheme == "https" and url.hostname and not (url.username or url.password or url.query or url.fragment),
            "missing Release verifier")
    scope = {
        "issue": "SCA-10513", "service": SERVICE, "mode": MODE, "plan": worker.digest(plan),
        "run": os.environ["GITHUB_RUN_ID"], "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "workflow_sha": os.environ["GITHUB_SHA"], "nonce": secrets.token_hex(16),
    }
    connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=10)
    try:
        connection.request("GET", url.path, headers={"X-Release-Scope": json.dumps(scope), "Cache-Control": "no-store"})
        response = connection.getresponse()
        require(response.status == 200, "Release refused")
        payload = response.read(4097)
        require(len(payload) <= 4096, "invalid Release response")
        decision = json.loads(payload, object_pairs_hook=unique)
    finally:
        connection.close()
    require(decision["scope"] == scope, "wrong Release scope")
    ids = []
    for key in ("writer_lock", "service_lease"):
        grant = decision[key]
        require(grant["held"] is True and type(grant["expires"]) is int and grant["expires"] > time.time() + 60
                and re.fullmatch("[a-zA-Z0-9_-]+", grant["id"]), "invalid Release control")
        ids.append(grant["id"])
    binding = worker.digest([scope["plan"], *ids])
    require(previous is None or binding == previous, "Release ownership changed")
    return binding


def snapshot(run, baseline):
    t4, inventory = worker.dormant_t4_snapshot(run)
    require(worker.digest(inventory) == baseline["inventory_sha256"], "shared inventory drift")
    objects = {}
    for target, container in TARGETS.items():
        kind, name = target.split("/")
        cron = kind == "CronJob"
        obj = run("get", "cronjob", name, "-o", "json") if cron else t4
        meta = obj["metadata"]
        row = baseline["targets"][target]
        require(obj["kind"] == kind and obj["apiVersion"] == ("batch/v1" if cron else "apps/v1")
                and meta["namespace"] == worker.NAMESPACE and meta["name"] == name
                and not meta.get("deletionTimestamp")
                and all(meta[k] == row[k] for k in ("uid", "resourceVersion", "generation")), "target drift")
        if cron:
            require(obj["spec"]["suspend"] is False, "suspended")
        pod = worker.pod_spec(obj)
        first = pod["containers"][0]
        require(first["name"] == container and first["image"] == row["image"]
                and sum(c["image"].startswith(worker.REPOSITORY) for c in
                        pod["containers"] + pod.get("initContainers", [])) == 1, "ambiguous image")
        objects[target] = obj
    return objects


def patches(target, row, image):
    cron = target.startswith("CronJob/")
    prefix = ("/spec/jobTemplate" if cron else "") + "/spec/template/spec/containers/0/"
    path = prefix + "image"
    tests = {"/metadata/" + k: row[k] for k in ("uid", "resourceVersion", "generation")}
    tests.update({"/spec/suspend": False} if cron else {"/spec/replicas": 0})
    tests[prefix + "name"] = TARGETS[target]
    tests[path] = row["image"]
    forward = [{"op": "test", "path": k, "value": v} for k, v in tests.items()]
    forward.append({"op": "replace", "path": path, "value": image})
    # A single request has no intermediate admitted generation.
    return forward, forward + [
        {"op": "test", "path": path, "value": image},
        {"op": "replace", "path": path, "value": row["image"]},
    ]


def comparable(obj):
    value = copy.deepcopy(obj)
    # Server-owned bookkeeping can advance even on a non-persisting preview.
    for key in ("generation", "managedFields", "resourceVersion"):
        value["metadata"].pop(key, None)
    return worker.digest(value)


def rehearse(plan, endpoint):
    worker.require_dry_run_env()
    run = worker.guarded(worker.kubectl)
    binding = controls(endpoint, plan, os.environ["CONTROL_BINDING"])
    provenance(plan)
    baseline = plan["baseline"]
    objects = snapshot(run, baseline)
    for target, obj in objects.items():
        kind, name = target.split("/")
        forward, combined = patches(target, baseline["targets"][target], plan["image"])
        expected = copy.deepcopy(obj)
        worker.pod_spec(expected)["containers"][0]["image"] = plan["image"]
        for operations, wanted in ((forward, expected), (combined, obj)):
            controls(endpoint, plan, binding)
            result = run("patch", kind.lower(), name, "--type=json", "--dry-run=server",
                         "-p", json.dumps(operations), "-o", "json")
            require(comparable(result) == comparable(wanted), "unexpected admission change")
    require(snapshot(run, baseline) == objects, "baseline changed")
    controls(endpoint, plan, binding)
    return {"plan_sha256": worker.digest(plan), "source": plan["source"], "image": plan["image"],
            "targets": list(TARGETS), "forward": "passed", "round_trip": "passed",
            "standalone_inverse": "blocked", "dry_run": True}


def main():
    stage = "dispatch"
    try:
        worker.require_dry_run_env()
        require(os.environ["GITHUB_REF"] == "refs/heads/main" and os.environ["GITHUB_REPOSITORY"] == proof.REPO,
                "wrong workflow")
        inputs = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(), object_pairs_hook=unique)["inputs"]
        plan = parse(inputs)
        endpoint = os.environ.pop("RELEASE_CONTROL_URL")
        if sys.argv[1:] == ["check"]:
            stage = "Release controls"
            binding = controls(endpoint, plan)
            with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                print(f"binding={binding}", file=output)
            return 0
        require(sys.argv[1:] == ["plan"], "unknown operation")
        stage = "server rehearsal"
        print(json.dumps(rehearse(plan, endpoint), sort_keys=True))
        return 0
    except Exception:
        # Neither API responses nor exceptions containing dispatch/credential material belong in Actions.
        print(f"Record seal plan refused at {stage}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
