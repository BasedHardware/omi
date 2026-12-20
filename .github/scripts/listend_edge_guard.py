"""Release-side LEP1 observer. The only write is a pinned edge-zero workflow dispatch."""

import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import urllib.parse
import urllib.request

from listend_edge import NS, PINNED, RELEASE, read, require
from scripts.finops.auth_http import open_authenticated
from scripts.listen_canary_preflight import INCUMBENT, query_for, read_counts, window_counts

REPO = "repos/BasedHardware/omi"
WORKFLOW = "gcp_backend_listen_helm.yml"
GMP = "https://monitoring.googleapis.com/v1/projects/based-hardware/location/global/prometheus/api/v1/query_range"
DAY = 86400
POLL = 120
WINDOW = 600
ARM_SECONDS = 1200
VERIFY_SECONDS = 5400


def increase(name, labels=""):
    return query_for(name + labels, WINDOW // 60)


def ratio(name, bad, total):
    return f'{increase(name, bad)} / {increase(name, total)}'


# Local Listen Prometheus retains first-text buckets that GMP drops. Shared
# reconnect counters need max across replicas and 150s to settle (preflight).
SESSION = "omi_listen_rollout_session_branches_total"
ENDS = "omi_listen_rollout_socket_ends_total"
UPGRADES = "omi_listen_rollout_upgrade_outcomes_total"
SHADOW = "omi_listen_edge_vad_shadow_windows_total"
SOCKET = {
    "failures": ratio(SESSION, '{outcome="no_transcript"}', '{outcome=~"transcribed|no_transcript"}'),
    "reconnects": ratio(ENDS, '{outcome="reconnected"}', '{outcome=~"reconnected|ended"}'),
    "first_text": f'histogram_quantile(0.95,sum by(le)(rate(omi_stt_window_first_text_seconds_bucket{{{INCUMBENT}}}[10m])))',
    "close_errors": 'sum(increase(omi_listend_socket_close_errors_total{cluster="prod-omi-gke",'
                    'namespace="prod-omi-backend",job="prod-omi-listend"}[10m]))',
}
CURRENT = {
    "requests": increase(UPGRADES),
    "http_5xx": increase(UPGRADES, '{outcome="server_error"}'),
    "receiver_up": f'min(up{{{INCUMBENT}}})',
    "relay_up": 'min(up{cluster="prod-omi-gke",namespace="prod-omi-backend",job="prod-omi-listend"})',
}
EDGE_SESSIONS = "omi_listen_edge_sessions_total"
MIN_EDGE_SAMPLES = 20
EDGE_ENDS = "omi_listen_edge_socket_ends_total"
EDGE = {
    "edge_ends": increase(EDGE_ENDS, '{outcome=~"reconnected|ended"}'),
    "edge_reconnects": ratio(EDGE_ENDS, '{outcome="reconnected"}', '{outcome=~"reconnected|ended"}'),
    "edge_texts": increase("omi_listen_edge_first_text_seconds_count"),
    "edge_first_text": f'histogram_quantile(0.95,sum by(le)(rate(omi_listen_edge_first_text_seconds_bucket{{{INCUMBENT}}}[10m])))',
    "edge_live": increase(EDGE_SESSIONS, '{outcome=~"transcribed|no_transcript"}'),
    "edge_failed": increase(EDGE_SESSIONS, '{outcome="no_transcript"}'),
    "batch_failed": increase(EDGE_SESSIONS, '{outcome="batch_failed"}'),
    "batches": increase("omi_listen_edge_batches_total"),
    "compared": increase(SHADOW),
    "mismatch": increase(SHADOW, '{outcome="mismatch"}'),
}


def samples(name, query, start, end, token):
    if name not in ("close_errors", "relay_up"):
        return read_counts(os.environ["OMI_PROMETHEUS_TOKEN"], query, start, end, DAY)
    params = urllib.parse.urlencode(dict(query=query, start=start, end=end, step=DAY))
    request = urllib.request.Request(GMP + "?" + params, headers={"Authorization": "Bearer " + token})
    with open_authenticated(request, timeout=15) as response:
        return window_counts(json.load(response), start, end, DAY)


def observe(comparator, deployed):
    now = int(time.time())
    token = read("gcloud", "auth", "print-access-token").strip()
    values, limits = {}, {}
    for name, query in (SOCKET | CURRENT | (EDGE if deployed else {})).items():
        # Redis publishes settled ends later. query_for offsets the scrape
        # forward to now while the event clock (and deploy mask) lags by 150s.
        end = now - 150 if name in ("reconnects", "edge_reconnects", "edge_ends") else now
        start = end - 7 * DAY if name in SOCKET else end
        points = samples(name, query, start, end, token)
        require(end in points, f"missing {name}")
        values[name] = points[end]
        if name in SOCKET:
            baseline = comparator.same_hour_samples(points.items(), end)
            require(len(baseline) >= comparator.MIN_BASELINE_SAMPLES, f"insufficient history for {name}")
            limits[name] = comparator.p90(baseline)

    faults = comparator.fault_reasons(values)
    if not values["requests"] or values["relay_up"] != 1 or values["receiver_up"] != 1:
        faults.append("missing traffic or scrape")
    if deployed and (not values["batches"] or not values["compared"]
                     or values["mismatch"] >= 0.001 * values["compared"]):
        faults.append("LEP1 coverage or mismatch")
    # The fleet can hide even a complete failure of the 1% cohort. Use
    # the historical live SLI as the pre-edge baseline, never a pooled
    # denominator. A batch socket owes no live transcript.
    if deployed:
        for name in ("edge_live", "edge_ends", "edge_texts"):
            if values[name] < MIN_EDGE_SAMPLES:
                faults.append("insufficient " + name)
        if values["edge_failed"] > limits["failures"] * values["edge_live"] or values["batch_failed"]:
            faults.append("LEP1 session failure")
        if values["edge_first_text"] > limits["first_text"]:
            faults.append("edge_first_text")
    # User-visible failures and latency are never hidden by a rollout. Retry
    # and close noise alone is not evidence of a user fault.
    for name in ("failures", "first_text"):
        if values[name] > limits[name]:
            faults.append(name)
    for name in ("reconnects", "close_errors"):
        start = now - WINDOW - (150 if name == "reconnects" else 0)
        elevated = values[name] > limits[name]
        if deployed and name == "reconnects":
            elevated |= values["edge_reconnects"] > limits[name]
        if (elevated and (values["failures"] or values["http_5xx"] or values.get("edge_failed") or values.get("batch_failed"))
                and not (deployed and (start < deployed or comparator.masked(start, [deployed])))):
            faults.append(name)
    print(json.dumps(dict(values=values, p90=limits, faults=faults)), flush=True)
    return faults


def timed_observation(comparator, deployed):
    # Bound the whole read including DNS, gcloud and both Prometheus sources.
    signal.alarm(90)
    try:
        return observe(comparator, deployed)
    finally:
        signal.alarm(0)


def expired(*_):
    raise TimeoutError("observation deadline")


def live():
    status = json.loads(read("helm", "status", RELEASE, "-n", NS, "-o", "json"))
    values = json.loads(read("helm", "get", "values", RELEASE, "-n", NS, "--revision",
                             str(status["version"]), "--all", "-o", "json"))
    return status["version"], status["info"]["status"], values["image"], values["edgePercent"]


def inverse(args):
    require(live() == (args.revision + 1, "deployed", args.image, 1), "release drift before inverse")
    # Admission requires the workflow SHA at dispatch. Never follow changes
    # to the reviewed writer, workflow or chart while refreshing that SHA.
    sha = read("gh", "api", REPO + "/commits/main", "--jq", ".sha").strip()
    require(re.fullmatch("[0-9a-f]{40}", sha), "invalid main SHA")
    if sha != args.control:
        diff = json.loads(read("gh", "api", f"{REPO}/compare/{args.control}...{sha}"))
        files = diff["files"]
        require(diff["status"] == "ahead" and len(files) < 300 and not any(
            f.get(key, "").startswith((
                ".github/workflows/" + WORKFLOW, ".github/scripts/listend_edge.py", ".github/scripts/admit-listend-dark.sh",
                ".github/scripts/verify-listend-image.sh", "backend-go/deploy/listend/", "backend/scripts/listen_canary_",
            ))
            for f in files for key in ("filename", "previous_filename")
        ), "control drift, check live state immediately")
    fields = dict(environment="prod", branch="main", mode="listend-edge-zero", expected_sha=sha,
                  helm_revision=str(args.revision + 1), listend_image=args.image, listend_source_sha=args.source)
    command = ["gh", "api", "-X", "POST", f"{REPO}/actions/workflows/{WORKFLOW}/dispatches",
               "-f", "ref=main", "-F", "return_run_details=true"]
    for key, value in fields.items():
        command.extend(["-f", f"inputs[{key}]={value}"])
    require(not args.kill_file.exists(), "guard disabled before dispatch")
    run_id = json.loads(read(*command))["workflow_run_id"]
    require(type(run_id) is int and run_id > 0, "unknown inverse run, do not retry blindly")
    print(f"INVERSE dispatched https://github.com/BasedHardware/omi/actions/runs/{run_id}", flush=True)


def watch(args, comparator):
    require(not args.kill_file.exists(), "guard disabled")
    require(live() == (args.revision, "deployed", args.image, 0), "expected pinned edge-zero")
    require(not timed_observation(comparator, None), "unhealthy direct baseline")
    print(f"ARMED revision={args.revision} image={args.image} control={args.control}", flush=True)
    until = time.monotonic() + ARM_SECONDS
    while time.monotonic() < until:
        require(not args.kill_file.exists(), "guard disabled")
        try:
            state = live()
        except (subprocess.SubprocessError, OSError, json.JSONDecodeError):
            print("Waiting for Helm readback", flush=True)
            time.sleep(10)
            continue
        if state == (args.revision + 1, "deployed", args.image, 1):
            break
        require(state in ((args.revision, "deployed", args.image, 0),
                          (args.revision + 1, "pending-upgrade", args.image, 1)), "unexpected release")
        time.sleep(10)
    else:
        raise TimeoutError("edge-one not observed, check pending dispatch")
    print(f"OBSERVED edge-one revision={args.revision + 1}", flush=True)
    deployed = time.time()
    until = time.monotonic() + VERIFY_SECONDS
    failures = 0
    # A bad last sample gets at most two confirmation reads. A healthy
    # sample or the third failure terminates that extension.
    while time.monotonic() < until or failures:
        time.sleep(POLL)
        require(not args.kill_file.exists(), "guard disabled, operator owns rollback")
        try:
            unhealthy = bool(timed_observation(comparator, deployed))
        except Exception as error:
            print(f"UNHEALTHY incomplete read: {type(error).__name__}", flush=True)
            unhealthy = True
        failures = failures + 1 if unhealthy else 0
        if failures >= 3:
            inverse(args)
            return 1
    print("HEALTHY verification complete, no expansion authorized")
    return 0


if __name__ == "__main__":
    # Release supplies the shared comparator from its reviewed workspace.
    import canary_comparator

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--control", required=True)
    parser.add_argument("--revision", required=True, type=int)
    parser.add_argument("--kill-file", required=True, type=Path)
    args = parser.parse_args()
    require(re.fullmatch(PINNED, args.image) and 0 < args.revision < 999999999 and
            all(re.fullmatch("[a-f0-9]{40}", sha) for sha in (args.source, args.control)), "invalid pins")
    signal.signal(signal.SIGALRM, expired)
    raise SystemExit(watch(args, canary_comparator))
