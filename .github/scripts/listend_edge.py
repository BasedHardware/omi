#!/usr/bin/env python3
"""Protected live relay upgrade: edge percentage or image digest. Also validates Helm's final render before any write."""

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
from subprocess import run as run_upgrade
import sys
import tempfile
import time
import urllib.parse
import urllib.request

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from scripts.listen_canary_routes import URL_MAP, listen_rules

RELEASE = "prod-omi-listend"
NS = "prod-omi-backend"
RECEIVER = "prod-omi-backend-listen"
CHART = "backend-go/deploy/listend"
EDGE = "LISTEND_EDGE_PERCENT"
PINNED = r"gcr[.]io/based-hardware/listend@sha256:[a-f0-9]{64}"
METRICS = ["omi_listen_edge_" + suffix + "_total" for suffix in (
    "batches", "vad_shadow_windows", "vad_rotations", "vad_session_seconds",
)]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(*args):
    return subprocess.check_output(args, text=True, timeout=30)


def get(resource, *args):
    return json.loads(read("kubectl", "-n", NS, "get", resource, *args, "-o", "json"))


def revision(number=None, description=None):
    status = json.loads(read("helm", "status", RELEASE, "-n", NS, "-o", "json"))
    current = status["version"]
    require(type(current) is int and current > 0 and (number is None or current == number)
            and status["info"]["status"] == "deployed"
            and status.get("name") == RELEASE and status.get("namespace") == NS, "stale or busy release")
    if description is not None:
        require(status["info"]["description"] == description, "unrelated Helm operation")
    return current


ARM_SECONDS = 1200


def deployment(obj):
    meta, spec, status = obj["metadata"], obj["spec"], obj["status"]
    uid, generation = meta["uid"], meta["generation"]
    require(obj["kind"] == "Deployment" and meta["name"] == RELEASE and meta["namespace"] == NS
            and not meta.get("deletionTimestamp") and not spec.get("paused")
            and re.fullmatch("[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}", uid)
            and type(generation) is int and generation > 0, "unexpected Deployment")
    relay = container(spec["template"], "listend")
    require_proxy(relay)
    percent = env_value(relay, EDGE)
    require(percent in ("0", "1") and re.fullmatch(PINNED, relay["image"]), "invalid relay")
    count = spec["replicas"]
    require(count > 0, "expected live replicas")
    observed = status.get("observedGeneration")
    counts = ("replicas", "updatedReplicas", "readyReplicas", "availableReplicas")
    ready = (observed == generation and all(status.get(key) == count for key in counts)
             and not status.get("unavailableReplicas") and not status.get("terminatingReplicas"))
    return uid, generation, relay["image"], int(percent), observed, ready


def arm_pin(prefix, image, source, control):
    binding = "|".join((NS, RELEASE, prefix, image, source, control))
    return prefix + ":" + hashlib.sha256(binding.encode()).hexdigest()


def receipt(arm, run, number):
    # Helm stores the run binding in the revision itself. A historical
    # rollback cannot recreate it at a different revision.
    return f"lep1-{number}-{run}-" + hashlib.sha256(arm.encode()).hexdigest()


def edge_pins(target, image, number):
    arm = os.environ["LISTEND_GUARD"]
    if target:
        run, control = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_SHA"]
    else:
        arm, run, control = arm.rsplit(":", 2)
    prefix, _ = arm.rsplit(":", 1)
    uid, generation, expiry, _ = prefix.split(":")
    require(arm == arm_pin(prefix, image, os.environ["SOURCE_SHA"], control), "guard pin mismatch")
    if target:
        require(0 < int(expiry) - time.time() <= ARM_SECONDS, "expired guard")
    return uid, int(generation), receipt(arm, run, number + target)


def before_edge(target, image, number):
    uid, generation, proof = edge_pins(target, image, number)
    start = 1 - target
    state = deployment(get("deployment", RELEASE))
    # A failed relay may need rollback. Its controller must still have
    # observed the exact forward generation, even if no pod is ready.
    expected = generation + start
    require(state[:-1] == (uid, expected, image, start, expected) and (not target or state[-1]),
            "Deployment changed before mutation")
    revision(number, None if target else proof)
    return proof


def route():
    snapshot = json.loads(read("gcloud", "compute", "url-maps", "describe", URL_MAP,
                               "--global", "--project=based-hardware", "--format=json"))
    rules = listen_rules(snapshot, snapshot["pathMatchers"], allow_listend=True)
    require(all("matchRules" in rule and rule["matchRules"] != [{"fullPathMatch": "/v4/listen"}]
                for rule in rules), "expected dedicated live listend route")
    return snapshot["fingerprint"]


def resources(manifest):
    result = {}
    for doc in yaml.safe_load_all(manifest):
        if doc is None:
            continue
        kind = doc["kind"]
        require(kind not in result and doc["metadata"]["name"] == RELEASE, "unexpected relay object")
        result[kind] = doc
    return result


def matches(expected, live):
    # The API defaults additional fields in submitted objects.
    if isinstance(expected, dict):
        return all(key in live and matches(value, live[key]) for key, value in expected.items())
    if isinstance(expected, list):
        return len(expected) == len(live) and all(matches(a, b) for a, b in zip(expected, live))
    return type(expected) == type(live) and expected == live


def require_proxy(relay):
    # Image and LEP1 operations cannot activate direct sessions. Legacy
    # releases omit the variable. An indirect or duplicate value is unknown.
    direct = [e for e in relay.get("env", []) if e["name"] == "LISTEND_DIRECT_PERCENT"]
    require(not relay.get("envFrom") and direct in ([], [{"name": "LISTEND_DIRECT_PERCENT", "value": "0"}]),
            "expected direct admission disabled")


def check_live(objects):
    for kind, obj in objects.items():
        live = get(kind, RELEASE)
        require(matches(obj, live), f"live {kind} differs from Helm")
        if kind == "Deployment":
            require_proxy(container(live["spec"]["template"], "listend"))
        if kind == "Service":
            require(live["spec"]["selector"] == obj["spec"]["selector"]
                    and live["spec"]["type"] == "ClusterIP", "unexpected relay Service")
    return objects["Service"]["spec"]["selector"]


def container(pod, name):
    item, = [c for c in pod["spec"]["containers"] if c["name"] == name]
    return item


def env_value(item, name):
    entry, = [e for e in item["env"] if e["name"] == name]
    return entry["value"]


def ready_pods(selector):
    require(selector, "missing Service selector")
    pods = get("pods", "-l", ",".join(f"{k}={v}" for k, v in selector.items()))["items"]
    require(pods and all(not pod["metadata"].get("deletionTimestamp") and
                         any(c["type"] == "Ready" and c["status"] == "True"
                             for c in pod["status"]["conditions"]) for pod in pods), "pods missing or draining")
    return pods


def scrape(monitor, pods):
    spec = monitor["spec"]
    labels = spec["selector"]["matchLabels"]
    require(labels and not spec["selector"].get("matchExpressions") and
            all(matches(labels, pod["metadata"]["labels"]) for pod in pods), "receiver scrape selector")
    endpoint, = spec["endpoints"]
    require(endpoint["port"] == "http" and endpoint["path"] == "/metrics" and
            endpoint["interval"] == "120s", "unexpected bulk scrape")
    for rule in endpoint["metricRelabeling"]:
        require(rule["action"] == "drop" and rule["sourceLabels"] == ["__name__"]
                and not any(re.fullmatch(rule["regex"], m) for m in METRICS), "edge counters filtered")

    query = f'up{{cluster="prod-omi-gke",namespace="{NS}",job="{RECEIVER}-bulk"}}'
    url = "https://monitoring.googleapis.com/v1/projects/based-hardware/location/global/prometheus/api/v1/query?"
    token = read("gcloud", "auth", "print-access-token").strip()
    request = urllib.request.Request(url + urllib.parse.urlencode({"query": f"timestamp({query} == 1)"}),
                                     headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(request, timeout=15) as response:
        data = json.load(response)
    require(data["status"] == "success" and not data.get("warnings"), "incomplete scrape query")
    healthy = {r["metric"]["pod"] for r in data["data"]["result"] if 0 <= time.time() - float(r["value"][1]) <= 240}
    require(all(p["metadata"]["name"] in healthy for p in pods), "receiver bulk scrape missing")


def promotion(values, selector):
    networks = values["route"]["podCIDRs"]
    require(networks == values["route"]["receiverTrustedCIDRs"] == ["10.28.0.0/14"], "prod trust mismatch")
    for pod in ready_pods(selector):
        relay = container(pod, "listend")
        require(relay["image"] == values["image"] and env_value(relay, EDGE) == "0" and
                ipaddress.ip_address(pod["status"]["podIP"]) in ipaddress.ip_network(networks[0]),
                "unexpected relay or untrusted peer")
    service = get("service", RECEIVER)
    require(any(p["port"] == 8080 and p["targetPort"] == "http" for p in service["spec"]["ports"]),
            "unexpected receiver port")
    pods = ready_pods(service["spec"]["selector"])
    for pod in pods:
        receiver = container(pod, "backend-listen")
        require(env_value(receiver, "LISTEN_EDGE_TRUSTED_CIDRS").split() == networks and
                all(env_value(receiver, key).lower() in ("true", "1")
                    for key in ("LISTEN_EDGE_ENABLED", "LISTEN_EDGE_SHADOW_VAD")), "receiver trust or shadow off")
    scrape(get("podmonitoring", RECEIVER + "-bulk"), pods)


def pod_uids(selector):
    pods = get("pods", "-l", ",".join(f"{k}={v}" for k, v in selector.items()))["items"]
    for pod in pods:
        require_proxy(container(pod, "listend"))
    return {pod["metadata"]["uid"] for pod in pods}


def drained(selector, old, image, timeout=240, *, percent=None):
    # Each previous pod closes its sockets within the 120s grace period. Wait
    # until all are gone, then require every ready relay on the target image.
    deadline = time.monotonic() + timeout
    while pod_uids(selector) & old:
        require(time.monotonic() < deadline, "previous relay pods still draining")
        time.sleep(5)
    for pod in ready_pods(selector):
        relay = container(pod, "listend")
        require(relay["image"] == image, "relay pods not on the target image")
        require_proxy(relay)
        if percent is not None:
            require(env_value(relay, EDGE) == str(percent), "relay pod percentage drift")


def change(mode, image, number):
    is_edge = mode != "listend-image"
    require(number is not None or mode == "listend-edge-one", "missing revision")
    current = revision(number)
    if number is None:
        number = current
    fingerprint = route()
    pinned = [RELEASE, "-n", NS, "--revision", str(number)]
    values = json.loads(read("helm", "get", "values", *pinned, "--all", "-o", "json"))
    direct = values.get("directPercent", 0)
    require(type(direct) is int and direct == 0, "expected direct admission disabled")
    require(all(re.fullmatch(PINNED, str(ref)) for ref in (image, values["image"]))
            and values["upstream"] == f"ws://{RECEIVER}:8080" and values["replicaCount"] > 0
            and values["negName"] and values["route"]["canaryPercent"] > 0
            and type(values["edgePercent"]) is int, "expected live pinned release")
    if mode == "listend-image":
        # Image only: the live edge percentage stays. The inverse is this mode
        # with the previous digest at the next revision.
        target = values["edgePercent"]
        require(values["image"] != image, "relay already runs the target image")
    else:
        target = {"listend-edge-one": 1, "listend-edge-zero": 0}[mode]
        require(values["image"] == image and values["edgePercent"] == 1 - target,
                "expected live pinned release at opposite percentage")
    expected = resources(read("helm", "get", "manifest", *pinned))
    selector = check_live(expected)
    relay = container(expected["Deployment"]["spec"]["template"], "listend")
    require(relay["image"] == values["image"] and env_value(relay, EDGE) == str(values["edgePercent"]),
            "relay drift")
    options = []
    if is_edge:
        forward = before_edge(target, image, number)
        description = forward if target else f"undo-{forward}"
        options = ["--description", description]
    if target and is_edge:
        promotion(values, selector)
    old = pod_uids(selector)

    relay["image"] = image
    for entry in relay["env"]:
        if entry["name"] == EDGE:
            entry["value"] = str(target)
    source = subprocess.check_output(["git", "-C", CHART, "rev-parse", "--verify", "HEAD"], text=True).strip()
    expected_deployment = expected["Deployment"]
    for obj in (expected_deployment, expected_deployment["spec"]["template"]):
        obj["metadata"].setdefault("annotations", {})["omi.ai/chart-source-commit"] = source
    values["image"] = image
    values["edgePercent"] = target
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "pinned.json"
        path.write_text(json.dumps(values))
        proof = Path(tmp) / "expected.json"
        proof.write_text(json.dumps(expected))
        require(route() == fingerprint, "route changed")
        run_upgrade(
            ["helm", "upgrade", RELEASE, CHART, "-n", NS, "--reset-values", "-f", str(path),
             "--set-string", "chartSourceCommit=" + source, *options, "--no-hooks", "--atomic", "--wait", "--timeout", "6m",
             "--post-renderer", str(Path(__file__).resolve())],
            env=os.environ | {"LISTEND_PROOF": str(proof), "LISTEND_REVISION": str(number)}, check=True,
        )
    read("kubectl", "-n", NS, "rollout", "status", "deployment/" + RELEASE, "--timeout=120s")
    revision(number + 1)
    check_live(expected)
    drained(selector, old, image, percent=target if is_edge else None)
    require(route() == fingerprint, "route changed during rollout")
    if is_edge:
        uid, generation, _ = edge_pins(target, image, number)
        final_generation = generation + 2 - target
        require(deployment(get("deployment", RELEASE)) == (uid, final_generation, image, target, final_generation, True),
                "Deployment drift after rollout")
        revision(number + 1, description)
        if target:
            Path(os.environ["RUNNER_TEMP"], "lep1.txt").write_text(forward + "\n")
            with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                print(f"receipt={forward}", file=output)
    print(f"{RELEASE} revision {number + 1} ready on {image} at {target}% with unchanged route and "
          "previous pods gone.")
    if mode == "listend-edge-one":
        print("Confirm the armed Release guard observed this revision (listend_edge_guard.py).")


def post_render(manifest):
    expected = json.loads(Path(os.environ["LISTEND_PROOF"]).read_text())
    require(json.dumps(resources(manifest), sort_keys=True) == json.dumps(expected, sort_keys=True), "Helm rendered unrelated changes")
    number = int(os.environ["LISTEND_REVISION"])
    mode = os.environ.get("MODE")
    if mode in ("listend-edge-one", "listend-edge-zero"):
        before_edge(int(mode == "listend-edge-one"), os.environ["IMAGE"], number)
    else:
        revision(number)
    return manifest


if __name__ == "__main__":
    if "LISTEND_PROOF" in os.environ:
        sys.stdout.write(post_render(sys.stdin.read()))
    else:
        change(sys.argv[1], sys.argv[2], int(sys.argv[3]) if sys.argv[3] else None)
