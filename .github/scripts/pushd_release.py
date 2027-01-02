"""Protected prod dispatch. The route is the last write, and the only rollback write."""

import json
import os
import re
import subprocess
import time
import uuid

NS = "prod-omi-backend"
RELEASE = "prod-omi-pushd"
SERVICE = RELEASE + "-serve"
ROUTE = RELEASE + "-route"
CHART = "backend-go/deploy/pushd"
WRITER = "pushd-runtime@based-hardware.iam.gserviceaccount.com"
HANDLER = "https://backend-sync-hhibjajaja-uc.a.run.app/v1/speaker-learning-jobs/run"
K = ["kubectl", "-n", NS]


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def get(kind, *args):
    out = subprocess.check_output([*K, "get", kind, *args, "-o", "json"], text=True)
    return json.loads(out) if out.strip() else {}


def route(value, previous=None):
    # Atomic file projection. No subPath, no env snapshot, no Listen rollout.
    obj = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": ROUTE}, "data": {"route": value}}
    # An out-of-band stop during Helm convergence must win over this promotion.
    if previous is None:
        # Even another off -> off stop must fence a promotion using the old resourceVersion.
        obj["metadata"]["annotations"] = {"omi.me/pushd-stop": str(uuid.uuid4())}
        action = "apply"
    else:
        action = "replace" if previous else "create"
        if previous:
            obj["metadata"]["resourceVersion"] = previous["metadata"]["resourceVersion"]
    subprocess.run([*K, action, "-f", "-"], input=json.dumps(obj), text=True, check=True)
    require(get("configmap", ROUTE)["data"]["route"] == value, "route readback failed")
    print(f"Route requested: {value}. Verify projection and new connections before declaring success.")


def approval(receipt, source, digest, percent):
    require(receipt["source"] == source and receipt["digest"] == digest, "approval pin mismatch")
    require(1 <= percent <= int(receipt["max_percent"]) <= 100, "outside approved cohort")
    require(time.time() < int(receipt["expires_unix"]), "expired release receipt")
    for key, minimum in {"c0_minutes": 120, "matched": 500, "opcode103": 50, "reconnects": 13}.items():
        require(type(receipt[key]) is int and receipt[key] >= minimum, f"insufficient {key}")
    for key in ("missing", "mismatched", "drops"):
        require(type(receipt[key]) is int and receipt[key] == 0, f"nonzero {key}")
    for key in (
        "proof_floor",
        "writer",
        "app_authorization",
        "sync_headroom",
        "learning_readback",
        "finalization",
        "mirror_drained",
        "python_headroom",
        "rollback_armed",
    ):
        require(receipt[key] is True, f"missing {key} signoff")
    invoker = receipt["learning_invoker"]
    require(
        re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@based-hardware\.iam\.gserviceaccount\.com", invoker)
        and invoker != WRITER,
        "dedicated speaker-learning invoker required",
    )
    return invoker


def ready(deploy, minimum):
    status = deploy["status"]
    count = deploy["spec"]["replicas"]
    return (
        count >= minimum
        and status.get("observedGeneration") == deploy["metadata"]["generation"]
        and all(
            status.get(k, 0) == count for k in ("replicas", "readyReplicas", "updatedReplicas", "availableReplicas")
        )
    )


def preflight(receipt):
    expected_seal = "true" if receipt.get("record_seal") is True else "false"
    for name in ("record-seal-repair", "record-seal-sweeper"):
        job = get("cronjob", name)["spec"]
        (worker,) = job["jobTemplate"]["spec"]["template"]["spec"]["containers"]
        flags = {e["name"]: e.get("value") for e in worker["env"]}
        prefix = name.upper().replace("-", "_")
        require(
            not job.get("suspend")
            and worker["image"] == receipt["proof_images"][name]
            and flags.get(prefix + "_ENABLED") == "true"
            and flags.get(prefix + "_MODE") == "apply"
            and flags.get("GO_RECORD_SEAL", "false") == expected_seal
            and flags.get("RECORD_PRODUCER_PROOF_COVERAGE") == "pusher,pushd",
            f"{name} lacks pinned dual producer proof",
        )
    python = get("deployment", "prod-omi-pusher")
    require(ready(python, max(1, int(receipt["python_min_ready"]))), "Python rollback capacity unavailable")
    slots = [
        get("deployment", name, "--ignore-not-found")
        for name in ("prod-omi-backend-listen", "prod-omi-backend-listen-slot-b")
    ]
    active = [slot for slot in slots if slot and (slot["spec"]["replicas"] or slot["status"].get("replicas"))]
    require(active, "no live Listen slot")
    for listen in active:
        check_listener(listen, receipt)


def check_listener(listen, receipt):
    require(ready(listen, 1), "Listen rollout incomplete")
    pod = listen["spec"]["template"]["spec"]
    (listener,) = [c for c in pod["containers"] if c["name"] == "backend-listen"]
    env = {}
    for ref in listener.get("envFrom", []):
        if "configMapRef" in ref:
            env.update(get("configmap", ref["configMapRef"]["name"])["data"])
    env.update({e["name"]: e.get("value") for e in listener["env"]})
    require(
        env.get("LISTEN_FINALIZATION_DISPATCH_MODE") == "cloud_tasks"
        and env.get("LISTEN_LOCAL_BYOK_FINALIZATION_ENABLED") == "true"
        and env.get("LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED") == "true",
        "P1, F1 and F2 must already be enabled",
    )
    require(
        listener["image"] == receipt["listen_image"]
        and env.get("LISTEN_PUSHD_ROUTE_MODE") == "shadow"
        and env.get("LISTEN_PUSHD_MIRROR_PERCENT") == "0",
        "Listen pin or mirror stop missing",
    )
    require(
        any(v.get("configMap", {}).get("name") == ROUTE and v["name"] == "pushd-route" for v in pod["volumes"])
        and any(
            v["name"] == "pushd-route" and v["mountPath"] == "/var/run/omi-pushd" and "subPath" not in v
            for v in listener["volumeMounts"]
        ),
        "Listen lacks live route mount",
    )


def check_learning(env, invoker):
    require(
        env.get("SPEAKER_LEARNING_TASKS_INVOKER_SA") == invoker
        and env.get("SPEAKER_LEARNING_TASKS_HANDLER_URL") == HANDLER
        and env.get("PUSHD_SPEAKER_LEARNING") == "live"
        and env.get("PUSHD_SPEAKER_LEARNING_READBACK") == "approved",
        "writer does not match approved speaker learning binding",
    )


def verify(digest, invoker):
    deploy = get("deployment", RELEASE)
    if not ready(deploy, 10):
        return False
    hpa = get("hpa", RELEASE)["spec"]
    require(
        hpa["scaleTargetRef"]["name"] == RELEASE and hpa["minReplicas"] == 10 and hpa["maxReplicas"] == 12,
        "unexpected HPA",
    )
    require(
        get("serviceaccount", RELEASE)["metadata"]["annotations"]["iam.gke.io/gcp-service-account"] == WRITER,
        "unexpected writer identity",
    )
    selector = {"app.kubernetes.io/instance": RELEASE, "app.kubernetes.io/name": "pushd", "pushd-serve": "true"}
    svc = get("service", SERVICE)["spec"]
    require(
        svc["type"] == "ClusterIP"
        and not svc.get("externalIPs")
        and not svc.get("publishNotReadyAddresses")
        and svc["selector"] == selector
        and len(svc["ports"]) == 1
        and svc["ports"][0]["port"] == 8080
        and svc["ports"][0]["targetPort"] == "http",
        "unexpected serve Service",
    )
    pods = get("pods", "-l", ",".join(f"{k}={v}" for k, v in selector.items()))["items"]
    targets = {
        a["targetRef"]["name"] for s in get("endpoints", SERVICE).get("subsets", []) for a in s.get("addresses", [])
    }
    verified = set()
    for pod in pods:
        if pod["metadata"].get("deletionTimestamp"):
            continue
        (container,) = pod["spec"]["containers"]
        (status,) = pod["status"].get("containerStatuses") or [{}]
        env = {e["name"]: e.get("value") for e in container["env"]}
        check_learning(env, invoker)
        require(
            container["image"] == "gcr.io/based-hardware/workerd@" + digest
            and pod["spec"]["serviceAccountName"] == RELEASE
            and env["PUSHD_MODE"] == "serve"
            and env["PUSHD_MAX_SESSIONS"] == "140"
            and env["PUSHD_CUSTODY"] == "live"
            and env["PUSHER_SHARED_SECRET_REQUIRED"] == "true",
            "unexpected writer pod",
        )
        if status.get("ready") and status["imageID"].endswith(digest):
            verified.add(pod["metadata"]["name"])
    return len(verified) >= 10 and targets == verified


def serve():
    digest = os.environ["PUSHD_DIGEST"]
    percent = int(os.environ["PUSHD_PERCENT"])
    receipt = json.loads(os.environ["PUSHD_SERVE_APPROVAL"])
    invoker = approval(receipt, os.environ["SOURCE"], digest, percent)
    preflight(receipt)
    previous = get("configmap", ROUTE, "--ignore-not-found")
    current = previous["data"]["route"] if previous else "off"
    if current == "off":
        require(percent <= 5, "first serve cohort must be at most 5%")
        # An off route may have latched connections after a stop. Never roll those pods.
        live = get("deployment", RELEASE)["spec"]["template"]["metadata"]["labels"]
        if live.get("pushd-serve") != "true":
            install(digest, invoker)
    else:
        require(
            re.fullmatch(r"serve:([1-9][0-9]?|100)", current) and receipt.get("canary_readback") is True,
            "invalid route or missing canary readback",
        )
    for _ in range(60):
        if verify(digest, invoker):
            break
        time.sleep(5)
    else:
        raise SystemExit("serve capacity or endpoint digest did not converge")
    preflight(receipt)
    approval(receipt, os.environ["SOURCE"], digest, percent)
    route(f"serve:{percent}", previous)


def install(digest, invoker):
    source = subprocess.check_output(["git", "-C", CHART, "rev-parse", "--verify", "HEAD"], text=True).strip()
    subprocess.run(
        [
            "helm",
            "upgrade",
            RELEASE,
            CHART,
            "-n",
            NS,
            "--reset-values",
            "-f",
            CHART + "/values-prod.yaml",
            "-f",
            CHART + "/values-prod-serve.yaml",
            "--set-string",
            "image.digest=" + digest,
            "--set-string",
            "chartSourceCommit=" + source,
            "--set-string",
            r"recordProducerProofCoverage=pusher\,pushd",
            "--set",
            "appIntegrations.authorizationApproved=true,appIntegrations.headroomApproved=true",
            "--set-string",
            "speakerLearning.readback=approved,speakerLearning.handlerUrl=" + HANDLER,
            "--set-string",
            "speakerLearning.invokerServiceAccount=" + invoker,
            "--wait",
            "--timeout",
            "10m",
        ],
        check=True,
    )


def dark_guard(mode):
    state = get("configmap", ROUTE, "--ignore-not-found")
    require(not state or state["data"]["route"] == "off", "close the route first")
    deploy = get("deployment", RELEASE, "--ignore-not-found")
    if not deploy:
        return
    (container,) = deploy["spec"]["template"]["spec"]["containers"]
    if not any(e["name"] == "PUSHD_MODE" and e.get("value") == "serve" for e in container["env"]):
        return
    require(mode == "pushd-rollback" and state, "stop and drain before writer teardown")
    proof = json.loads(os.environ["PUSHD_SERVE_APPROVAL"])
    require(
        proof["drained_route_version"] == state["metadata"]["resourceVersion"]
        and proof["source"] == os.environ["SOURCE"]
        and proof["digest"] == os.environ["PUSHD_DIGEST"]
        and container["image"] == "gcr.io/based-hardware/workerd@" + proof["digest"]
        and proof["sessions_drained"] is True
        and time.time() < int(proof["expires_unix"]),
        "a fresh zero-socket and latched-session drain receipt is required",
    )
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print("drained=true", file=output)


if __name__ == "__main__":
    if os.environ["MODE"] == "pushd-python":
        route("off")
    elif os.environ["MODE"] == "pushd-serve":
        serve()
    elif os.environ["MODE"] in ("pushd-rollback", "pushd-install", "pushd-mirror", "pushd-mirror-stop"):
        dark_guard(os.environ["MODE"])
    else:
        raise SystemExit("unknown pushd route command")
