#!/usr/bin/env python3
"""Protected live relay upgrade: edge percentage or image digest. Also validates Helm's final render before any write."""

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


def revision(number):
    status = json.loads(read("helm", "status", RELEASE, "-n", NS, "-o", "json"))
    require(status["version"] == number and status["info"]["status"] == "deployed", "stale or busy release")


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


def drained(selector, old, image, timeout=240):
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


def change(mode, image, number):
    revision(number)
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
    if target and mode != "listend-image":
        promotion(values, selector)
    old = pod_uids(selector)

    relay["image"] = image
    for entry in relay["env"]:
        if entry["name"] == EDGE:
            entry["value"] = str(target)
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
             "--no-hooks", "--atomic", "--wait", "--timeout", "6m",
             "--post-renderer", str(Path(__file__).resolve())],
            env=os.environ | {"LISTEND_PROOF": str(proof), "LISTEND_REVISION": str(number)}, check=True,
        )
    read("kubectl", "-n", NS, "rollout", "status", "deployment/" + RELEASE, "--timeout=120s")
    revision(number + 1)
    check_live(expected)
    drained(selector, old, image)
    require(route() == fingerprint, "route changed during rollout")
    print(f"{RELEASE} revision {number + 1} ready on {image} at {target}% with unchanged route and "
          "previous pods gone.")
    if mode == "listend-edge-one":
        print("Confirm the armed Release guard observed this revision (listend_edge_guard.py).")


def post_render(manifest):
    expected = json.loads(Path(os.environ["LISTEND_PROOF"]).read_text())
    require(json.dumps(resources(manifest), sort_keys=True) == json.dumps(expected, sort_keys=True), "Helm rendered unrelated changes")
    revision(int(os.environ["LISTEND_REVISION"]))
    return manifest


if __name__ == "__main__":
    if "LISTEND_PROOF" in os.environ:
        sys.stdout.write(post_render(sys.stdin.read()))
    else:
        change(sys.argv[1], sys.argv[2], int(sys.argv[3]))
