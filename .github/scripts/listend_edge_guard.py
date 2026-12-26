"""Release-side LEP1 observer. The only write is a pinned edge-zero workflow dispatch."""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import time
import urllib.parse
import urllib.request

from listend_edge import ARM_SECONDS, NS, PINNED, RELEASE, arm_pin, deployment, read, receipt, require
from scripts.finops.auth_http import open_authenticated
from scripts.listen_canary_preflight import INCUMBENT, query_for, read_counts, window_counts

REPO = "repos/BasedHardware/omi"
WORKFLOW = "gcp_backend_listen_helm.yml"
GMP = "https://monitoring.googleapis.com/v1/projects/based-hardware/location/global/prometheus/api/v1/query_range"
DAY = 86400
POLL = 120
WINDOW = 600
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


def gmp_token():
    return subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True,
                                   timeout=30, stderr=subprocess.DEVNULL).strip()


def observe(comparator, deployed):
    now = int(time.time())
    token = gmp_token()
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


def live(release=RELEASE):
    require(release == RELEASE, "unsupported release")
    raw = subprocess.check_output(["kubectl", "-n", NS, "get", "deployment", RELEASE, "-o", "json"],
                                  text=True, timeout=15, stderr=subprocess.DEVNULL)
    return deployment(json.loads(raw))


def pinned(args, percent):
    generation = args.generation + percent
    return args.uid, generation, args.image, percent, generation, True


def verified_revision(args, run):
    # Release supplies the ID returned by its own dispatch. Never select a
    # recent run by branch, timestamp, or matching Deployment state.
    url = f"{REPO}/actions/runs/{run}"
    info = json.loads(read("gh", "api", url))
    path = ".github/workflows/" + WORKFLOW
    require(info["id"] == int(run) and info["run_attempt"] == 1
            and info["repository"]["full_name"] == "BasedHardware/omi"
            and info["path"] in (path, path + "@main")
            and info["event"] == "workflow_dispatch" and info["head_branch"] == "main"
            and info["head_sha"] == args.control, "wrong forward run")
    if info["status"] != "completed":
        require(info["conclusion"] is None, "ambiguous forward run")
        return None
    require(info["conclusion"] == "success", "failed forward run")
    result = json.loads(read("gh", "api", url + "/artifacts"))
    require(result["total_count"] == 1, "missing or ambiguous receipt")
    artifact, = result["artifacts"]
    match = re.fullmatch(r"lep1-([1-9][0-9]{0,8})-[0-9]+-[a-f0-9]{64}", artifact["name"])
    require(match and artifact["expired"] is False and artifact["workflow_run"]["id"] == int(run),
            "invalid forward receipt")
    number = int(match[1])
    require(artifact["name"] == receipt(args.arm, run, number), "unrelated forward receipt")
    return number


def check_stop(path):
    require(path.is_absolute() and path.parent.resolve(strict=True) == path.parent, "unsafe stop path")
    directory = path.parent.stat()
    require(directory.st_uid == os.getuid() and stat.S_IMODE(directory.st_mode) == 0o700,
            "private stop directory required")
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise ValueError("guard disabled, operator owns rollback")


def preflight(args, comparator):
    check_stop(args.kill_file)
    ready = True
    try:
        state = live()
        require(state == pinned(args, 0), "expected pinned edge-zero")
        print("listend pinned edge-zero OK", flush=True)
    except Exception as error:
        print("listend unavailable or drifted", type(error).__name__, flush=True)
        ready = False
    for name in ("receiver_up", "relay_up"):
        source = "Grafana" if name == "receiver_up" else "GMP"
        try:
            now = int(time.time())
            if name == "receiver_up":
                require(os.environ.get("OMI_PROMETHEUS_TOKEN"), "missing Grafana binding")
                token = None
            else:
                token = gmp_token()
            require(samples(name, CURRENT[name], now, now, token).get(now) == 1, "scrape unavailable")
            print(source, "scrape OK", flush=True)
        except Exception as error:
            print(source, "unavailable", type(error).__name__, flush=True)
            ready = False
    if ready:
        try:
            return int(bool(timed_observation(comparator, None)))
        except Exception as error:
            print("baseline unavailable", type(error).__name__, flush=True)
    return 1


def inverse(args):
    require(live()[:-1] == pinned(args, 1)[:-1], "release drift before inverse")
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
                  listend_guard=f"{args.arm}:{args.run}:{args.control}",
                  helm_revision=str(args.revision), listend_image=args.image, listend_source_sha=args.source)
    command = ["gh", "api", "-X", "POST", f"{REPO}/actions/workflows/{WORKFLOW}/dispatches",
               "-f", "ref=main", "-F", "return_run_details=true"]
    for key, value in fields.items():
        command.extend(["-f", f"inputs[{key}]={value}"])
    check_stop(args.kill_file)
    run_id = json.loads(read(*command))["workflow_run_id"]
    require(type(run_id) is int and run_id > 0, "unknown inverse run, do not retry blindly")
    print(f"INVERSE dispatched https://github.com/BasedHardware/omi/actions/runs/{run_id}", flush=True)


def watch(args, comparator):
    check_stop(args.kill_file)
    require(live() == pinned(args, 0), "expected pinned edge-zero")
    require(not timed_observation(comparator, None), "unhealthy direct baseline")
    check_stop(args.kill_file)
    dispatch = args.kill_file.parent / "forward-run"
    require(not dispatch.exists(), "use a fresh guard directory")
    until = time.monotonic() + ARM_SECONDS
    expiry = int(time.time()) + ARM_SECONDS
    prefix = f"{args.uid}:{args.generation}:{expiry}:{secrets.token_hex(16)}"
    args.arm = arm_pin(prefix, args.image, args.source, args.control)
    print(f"ARMED listend_guard={args.arm} image={args.image} control={args.control}", flush=True)
    run = None
    while time.monotonic() < until:
        check_stop(args.kill_file)
        try:
            state = live()
            require(state == pinned(args, 0) or state[:4] == pinned(args, 1)[:4], "unexpected Deployment")
            if run is None and dispatch.exists():
                run = dispatch.read_text().strip()
                require(re.fullmatch("[1-9][0-9]{0,19}", run), "invalid dispatch ID")
            if run:
                number = verified_revision(args, run)
                if number is not None:
                    require(live() == pinned(args, 1), "forward Deployment drift")
                    check_stop(args.kill_file)
                    require(time.monotonic() < until and time.time() < expiry, "late readback")
                    args.run, args.revision = run, number
                    break
        except (subprocess.SubprocessError, OSError, json.JSONDecodeError):
            print("Waiting for forward readback", flush=True)
        time.sleep(10)
    else:
        raise TimeoutError("edge-one not observed, check pending dispatch")
    print(f"OBSERVED edge-one run={run} revision={number} listend_guard={args.arm}:{run}:{args.control}", flush=True)
    deployed = time.time()
    until = time.monotonic() + VERIFY_SECONDS
    failures = 0
    # A bad last sample gets at most two confirmation reads. A healthy
    # sample or the third failure terminates that extension.
    while time.monotonic() < until or failures:
        time.sleep(POLL)
        check_stop(args.kill_file)
        try:
            unhealthy = bool(timed_observation(comparator, deployed))
        except Exception as error:
            print(f"UNHEALTHY incomplete read: {type(error).__name__}", flush=True)
            unhealthy = True
        failures = failures + 1 if unhealthy else 0
        if failures >= 3:
            inverse(args)
            return 1
    require(live() == pinned(args, 1), "Deployment drift during observation")
    print("HEALTHY verification complete, no expansion authorized")
    return 0


if __name__ == "__main__":
    # Release supplies the shared comparator from its reviewed workspace.
    import canary_comparator

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--watch", action="store_true")
    parser.add_argument("--image", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--control", required=True)
    parser.add_argument("--uid", required=True)
    parser.add_argument("--generation", required=True, type=int)
    parser.add_argument("--kill-file", required=True, type=Path)
    args = parser.parse_args()
    require(re.fullmatch(PINNED, args.image) and args.generation > 0 and
            all(re.fullmatch("[a-f0-9]{40}", sha) for sha in (args.source, args.control)), "invalid pins")
    signal.signal(signal.SIGALRM, expired)
    raise SystemExit((preflight if args.preflight else watch)(args, canary_comparator))
