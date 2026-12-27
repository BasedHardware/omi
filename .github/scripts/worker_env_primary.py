#!/usr/bin/env python3
"""Change one reviewed env value on the production primary batch worker only, under the GKE workflow lock.

Never renders Helm and never writes the T4 fallback or any sibling. The key and value come from the reviewed
chart at the dispatched source, not from operator text. Runbook: .github/agent-docs/worker-env-primary.md
"""

from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from worker_depth_only import ALLOWED_MAX_UNAVAILABLE, ROLLOUT_TIMEOUT, SIBLINGS, sibling_specs
from worker_image_only import (
    NAMESPACE,
    PB_LIST,
    REPOSITORY,
    TARGET,
    digest,
    kubectl,
    pod_spec,
    require,
    require_pb_inactive,
    target_state,
)

T4 = f"{TARGET}-t4"
CHART = "backend/charts/batch-pipeline-worker"
PROD_VALUES = f"{CHART}/prod_omi_batch-pipeline-worker_values.yaml"
BASE_VALUES = f"{CHART}/values.yaml"
TEMPLATE = f"{CHART}/templates/deployment.yaml"
# env name -> (values key, the one template line that renders it, accepted production value).
ALLOWLIST = {
    "BUCKET_AUDIO_DERIVED": (
        "audioDerivedBucket",
        "- {name: BUCKET_AUDIO_DERIVED, value: {{ .Values.audioDerivedBucket | quote }}}",
        re.compile(r"[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]"),
    ),
    "BUCKET_PRIVATE_CLOUD_SYNC": (
        "privateCloudSyncBucket",
        "- {name: BUCKET_PRIVATE_CLOUD_SYNC, value: {{ .Values.privateCloudSyncBucket | quote }}}",
        re.compile(r"[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]"),
    ),
    # SCA-5987 Track 1A: GPU spend admission host; only backend-integration or backend-sync.
    "BATCH_PIPELINE_ADMISSION_API_URL": (
        "admissionApiUrl",
        "- {name: BATCH_PIPELINE_ADMISSION_API_URL, value: {{ .Values.admissionApiUrl | quote }}}",
        re.compile(r"https://backend-(?:integration|sync)-hhibjajaja-uc\.a\.run\.app"),
    ),
    # SCA-5987 PR C: lease-grant validity window for the GPU submit recheck. Only 0, 15 and 60; the
    # reviewed production value is David's 60 (2026-12-16). Activation and rollback without an image roll.
    "BATCH_PIPELINE_DISPATCH_GRANT_MAX_AGE_SECONDS": (
        "dispatchGrantMaxAgeSeconds",
        "- {name: BATCH_PIPELINE_DISPATCH_GRANT_MAX_AGE_SECONDS, value: {{ .Values.dispatchGrantMaxAgeSeconds | quote }}}",
        re.compile(r"0|15|60"),
    ),
    # SCA-9157: arms per-owner Parakeet phrase boosting on the primary; unset is off. Safe only once
    # backend-integration serves the batch_parakeet_phrase_boost owner cohort (boosts nobody until it admits).
    "BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED": (
        "parakeetPhraseBoostingEnabled",
        "- {name: BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED, value: {{ .Values.parakeetPhraseBoostingEnabled | quote }}}",
        re.compile(r"true"),
    ),
    # SCA-10944 / R-20261223-01: prod master switch; per-user control is the cloud_admission_gate rule.
    "CLOUD_ADMISSION_GATE_ENABLED": (
        "worker.cloudAdmissionGateEnabled",
        "- {name: CLOUD_ADMISSION_GATE_ENABLED, value: {{ .Values.worker.cloudAdmissionGateEnabled | quote }}}",
        re.compile(r"true"),
    ),
}
# Keys whose off side is a literal in the reviewed chart and the live primary instead of unset.
LITERAL_OFF = {
    "CLOUD_ADMISSION_GATE_ENABLED": "false",
}
# Budget left in the 115-minute workflow step after a full forward wait: the inverse is written under CAS
# and this wait reports whether its roll finished. Kubernetes keeps rolling after the step ends.
INVERSE_WAIT = 900
INVERSE_ATTEMPTS = 3


def git_show(source):
    def read(path):
        result = subprocess.run(["git", "show", f"{source}:{path}"], capture_output=True, text=True, timeout=30)
        require(result.returncode == 0, f"cannot read {path} at the reviewed source")
        return result.stdout

    return read


def chart_value(text, key):
    *parents, leaf = key.split(".")
    pattern = re.compile(rf'{re.escape(leaf)}:[ \t]*(?:"([^"\n]*)"|([^\s"#]*))[ \t]*')
    matches, path = [], []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        while path and path[-1][0] >= indent:
            path.pop()
        match = pattern.fullmatch(stripped)
        if match and [name for _, name in path] == parents:
            matches.append(match)
        if stripped.endswith(":") and " " not in stripped[:-1]:
            path.append((indent, stripped[:-1]))
    require(len(matches) == 1, f"expected exactly one literal {key} in the reviewed values")
    quoted, bare = matches[0].groups()
    return quoted if quoted is not None else bare


def reviewed_change(change, read):
    """Admit only {key, from, to} where one side is the reviewed production value and the other is off."""
    require(isinstance(change, dict) and change.keys() == {"key", "from", "to"}, "change must be {key, from, to}")
    key, before, after = change["key"], change["from"], change["to"]
    require(key in ALLOWLIST, "env key is not allowlisted for the primary env writer")
    values_key, line, accepted = ALLOWLIST[key]
    rendered = [text.strip() for text in read(TEMPLATE).splitlines()]
    require(rendered.count(line) == 1, f"reviewed chart must render {key} from {values_key} exactly once")
    value = chart_value(read(PROD_VALUES), values_key)
    require(accepted.fullmatch(value or ""), f"reviewed production {values_key} is not an accepted value")
    default = chart_value(read(BASE_VALUES), values_key)
    if key in LITERAL_OFF:
        require(default == LITERAL_OFF[key], f"reviewed chart default {values_key} must be {LITERAL_OFF[key]!r}")
    else:
        require(default == "", f"reviewed chart default {values_key} must be unset")
    unset = ("", None) + ((LITERAL_OFF[key],) if key in LITERAL_OFF else ())
    require(
        before in unset and after == value or before == value and after in unset,
        "change must move between the off value and the reviewed production value",
    )
    return key, before, after


def validate_cas(digest_value, uid, version):
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest_value), "expected digest must be an immutable SHA-256 digest")
    require(re.fullmatch(r"[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}", uid), "invalid expected Deployment UID")
    require(re.fullmatch(r"[1-9][0-9]*", version), "invalid expected Deployment resourceVersion")


def guarded(run):
    """Reads anywhere in the namespace; the only write is a JSON patch of the exact primary Deployment."""

    def call(*args):
        if args[0] != "get":
            require(
                args[:5] == ("patch", "deployment", TARGET, "--type=json", "-p")
                and not any(T4 in str(arg) for arg in args),
                "the env writer may patch only the primary Deployment",
            )
        return run(*args)

    return call


def env_state(obj, key):
    """Primary identity plus the worker container and the key's literal value (None when absent)."""
    state, index = target_state(obj)
    rolling = obj["spec"]["strategy"].get("rollingUpdate", {})
    require(
        obj["spec"]["strategy"]["type"] == "RollingUpdate"
        and rolling.get("maxUnavailable") in ALLOWED_MAX_UNAVAILABLE,
        "expected RollingUpdate with maxSurge 0 and maxUnavailable 1 or 50%",
    )
    env = pod_spec(obj)["containers"][index].get("env")
    require(isinstance(env, list), "worker env must be a list")
    matches = [i for i, entry in enumerate(env) if entry.get("name") == key]
    require(len(matches) <= 1, f"duplicate {key} entries")
    if not matches:
        return state, index, len(env), None
    entry = env[matches[0]]
    # The API server omits an empty value, so a set-but-empty entry reads back as {"name": key}.
    if entry.keys() == {"name"}:
        return state, index, matches[0], ""
    require(entry.keys() == {"name", "value"} and isinstance(entry["value"], str), f"{key} must be a literal value")
    return state, index, matches[0], entry["value"]


def stored(key, value):
    """The entry exactly as the API server holds it: an empty value is dropped (omitempty)."""
    return {"name": key} if value == "" else {"name": key, "value": value}


def change_ops(entry_path, key, before, after):
    """JSON patch for before -> after at entry_path; tests the prior entry, in its stored form, wherever it exists."""
    if before is None:
        return [{"op": "add", "path": entry_path, "value": stored(key, after)}]
    test = {"op": "test", "path": entry_path, "value": stored(key, before)}
    if after is None:
        return [test, {"op": "remove", "path": entry_path}]
    # Replace the whole entry: a value member may be absent, and an empty target must drop it.
    return [test, {"op": "replace", "path": entry_path, "value": stored(key, after)}]


def project(obj, index, env_index, key, after):
    expected = copy.deepcopy(obj)
    env = pod_spec(expected)["containers"][index]["env"]
    if after is None:
        del env[env_index]
    elif env_index == len(env):
        env.append(stored(key, after))
    else:
        env[env_index] = stored(key, after)
    return expected


def without_replicas(spec):
    return {name: value for name, value in spec.items() if name != "replicas"}


def admitted(obj, expected_spec, uid, message, *, after_rollout=False):
    state, _ = target_state(obj)
    actual = obj["spec"]
    if after_rollout:
        # HPA owns replicas; every other field, the whole pod template included, must match.
        actual, expected_spec = without_replicas(actual), without_replicas(expected_spec)
    require(state["uid"] == uid and actual == expected_spec, message)


def t4_identity(run):
    obj = run("get", "deployment", T4, "-o", "json")
    meta = obj["metadata"]
    require(
        obj.get("kind") == "Deployment" and meta.get("name") == T4 and meta.get("namespace") == NAMESPACE
        and meta.get("uid") and not meta.get("deletionTimestamp"),
        "unexpected or unstable T4 identity",
    )
    workers = [c.get("image") for c in pod_spec(obj)["containers"] if c.get("name") == "worker"]
    return {
        "uid": meta["uid"],
        "generation": meta["generation"],
        "resourceVersion": meta["resourceVersion"],
        "template_sha256": digest(obj["spec"]["template"]),
        "spec_sha256": digest(obj["spec"]),
        "image": workers[0] if len(workers) == 1 else None,
    }


def same_t4(actual, expected):
    # Status-only updates (pod readiness on an active fallback) advance resourceVersion without a write;
    # UID, generation and the full spec (template and replicas) prove nobody wrote T4.
    return all(actual[name] == expected[name] for name in ("uid", "generation", "template_sha256", "spec_sha256"))


def get_primary(run):
    return run("get", "deployment", TARGET, "-o", "json")


def patch_primary(run, operations, *, preview):
    flags = ("--dry-run=server",) if preview else ()
    return run("patch", "deployment", TARGET, "--type=json", "-p", json.dumps(operations), *flags, "-o", "json")


def rollout_status(timeout):
    result = subprocess.run(
        ["kubectl", "-n", NAMESPACE, "rollout", "status", f"deployment/{TARGET}", f"--timeout={timeout}s"],
        capture_output=True,
        timeout=timeout + 30,
    )
    require(result.returncode == 0, "worker rollout wait failed")


def invert(run, wait, entry_path, key, before, after, uid, forward_spec, live_spec):
    """Restore the prior value after a failed apply, only while the primary still holds exactly our write.

    An HPA rescale during the roll changes replicas and generation, so the proof is the UID and the whole
    forward spec apart from replicas; the resourceVersion test makes any concurrent writer fail the patch.
    """
    for _ in range(INVERSE_ATTEMPTS):
        obj = get_primary(run)
        meta = obj["metadata"]
        require(
            meta["uid"] == uid and without_replicas(obj["spec"]) == without_replicas(forward_spec),
            "primary moved past the forward write; inverse refused, reconcile from live state",
        )
        operations = [
            {"op": "test", "path": "/metadata/uid", "value": uid},
            {"op": "test", "path": "/metadata/resourceVersion", "value": meta["resourceVersion"]},
            *change_ops(entry_path, key, after, before),
        ]
        try:
            result = patch_primary(run, operations, preview=False)
        except ValueError:
            # A rollout status update raced the resourceVersion test; re-read and re-prove the write.
            continue
        admitted(result, live_spec, uid, "inverse admission differs from the prior spec", after_rollout=True)
        try:
            wait(INVERSE_WAIT)
            return "written; prior value rolled out"
        except (ValueError, subprocess.TimeoutExpired):
            return f"written; rollout still in progress after {INVERSE_WAIT}s, verify before any retry"
    raise ValueError("inverse CAS conflicted on every attempt; reconcile from live state")


def execute(operation, change, digest_value, uid, version, emit, *, read, run=kubectl, wait=rollout_status):
    require(operation in ("plan", "apply"), "expected plan or apply")
    validate_cas(digest_value, uid, version)
    key, before, after = reviewed_change(change, read)
    run = guarded(run)
    image = f"{REPOSITORY}@{digest_value}"

    live = get_primary(run)
    state, index, env_index, value = env_state(live, key)
    require(state["uid"] == uid, "Deployment UID changed")
    require(live["metadata"]["resourceVersion"] == version, "Deployment resourceVersion changed")
    require(state["image"] == image, "worker image does not match expected digest")
    require(value == before, f"live {key} is {json.dumps(value)}, not the expected {json.dumps(before)}")
    require_pb_inactive(run(*PB_LIST)["items"], key)
    t4 = t4_identity(run)
    siblings = sibling_specs(run)

    worker_path = f"/spec/template/spec/containers/{index}"
    entry_path = f"{worker_path}/env/{env_index}"
    forward = [
        {"op": "test", "path": "/metadata/uid", "value": uid},
        {"op": "test", "path": "/metadata/resourceVersion", "value": version},
        {"op": "test", "path": f"{worker_path}/name", "value": "worker"},
        {"op": "test", "path": f"{worker_path}/image", "value": image},
        *change_ops(entry_path, key, before, after),
    ]
    inverse = change_ops(entry_path, key, after, before)
    expected = project(live, index, env_index, key, after)

    def unchanged(message):
        require(same_t4(t4_identity(run), t4), f"T4 fallback drift {message}")
        require(sibling_specs(run) == siblings, f"sibling template drift {message}")

    preview = patch_primary(run, forward, preview=True)
    admitted(preview, expected["spec"], uid, "forward server dry-run differs beyond the admitted env change")
    unchanged("during forward rehearsal")
    # A dry-run does not persist the forward object, so the inverse runs after the forward in one request.
    restored = patch_primary(run, forward + inverse, preview=True)
    admitted(restored, live["spec"], uid, "inverse server dry-run did not restore the admitted live spec")
    unchanged("during inverse rehearsal")
    fresh = get_primary(run)
    require(fresh["metadata"]["resourceVersion"] == version, "Deployment changed during rehearsal")
    admitted(fresh, live["spec"], uid, "Deployment drift during rehearsal")
    emit(
        {
            "phase": "pre-write server dry-runs",
            "operation": operation,
            "deployment": f"{NAMESPACE}/{TARGET}",
            "uid": uid,
            "resourceVersion": version,
            "image": image,
            "readyReplicasBefore": live.get("status", {}).get("readyReplicas", 0),
            "forward": {"key": key, "before": before, "after": after, "only_spec_change": entry_path},
            "inverse": {"key": key, "before": after, "after": before, "composed_server_dry_run": True},
            "strategy": live["spec"]["strategy"],
            "t4_untouched": {name: t4[name] for name in ("uid", "generation", "resourceVersion", "template_sha256")},
            "preserved_sibling_templates": [f"{kind}/{name}" for kind, name in SIBLINGS],
            "inverse_dispatch": {
                "mode": "worker-env-primary",
                "depth_operation": "plan, then apply",
                "worker_env_change": json.dumps({"key": key, "from": after, "to": before}),
                "expected_worker_digest": digest_value,
                "expected_worker_uid": uid,
                "expected_worker_resource_version": "read live after the forward roll",
            },
        }
    )
    if operation == "plan":
        return

    # Never rebase the forward CAS on a later resourceVersion or retry a failed write.
    try:
        result = patch_primary(run, forward, preview=False)
        admitted(result, expected["spec"], uid, "write admission differed from rehearsal; inspect live state")
    except (ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        # A lost response can leave a write in flight. Keep the lock through the bounded wait, then stop.
        try:
            wait(ROLLOUT_TIMEOUT)
        except (ValueError, subprocess.TimeoutExpired):
            pass
        raise
    failure = None
    try:
        wait(ROLLOUT_TIMEOUT)
    except (ValueError, subprocess.TimeoutExpired):
        failure = "worker rollout wait failed or timed out"
    if failure is None:
        readback = get_primary(run)
        admitted(
            readback, expected["spec"], uid, "post-rollout primary drift; inverse not attempted", after_rollout=True
        )
        try:
            unchanged("after the primary roll")
        except ValueError as error:
            failure = str(error)
    if failure is not None:
        outcome = invert(run, wait, entry_path, key, before, after, uid, expected["spec"], live["spec"])
        emit({"phase": "inverse after failed apply", "reason": failure, "key": key, "restored": before,
              "inverse": outcome})
        raise ValueError(f"{failure}; inverse {outcome}")
    ready = readback.get("status", {}).get("readyReplicas", 0)
    emit({
        "phase": "rollout readback",
        "uid": uid,
        "image": image,
        "key": key,
        "value": after,
        "readyReplicas": ready,
        "resourceVersion": readback["metadata"]["resourceVersion"],
        "t4_untouched": True,
        "inverse_dispatch": {
            "mode": "worker-env-primary",
            "depth_operation": "plan, then apply",
            "worker_env_change": json.dumps({"key": key, "from": after, "to": before}),
            "expected_worker_digest": digest_value,
            "expected_worker_uid": uid,
            "expected_worker_resource_version": readback["metadata"]["resourceVersion"],
        },
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("plan", "apply"))
    for option in ("source", "change", "digest", "uid", "version"):
        parser.add_argument(f"--{option}", required=True)
    args = parser.parse_args()

    def emit(receipt):
        receipt["reviewedSource"] = args.source
        receipt["workflowSHA"] = os.environ["GITHUB_WORKFLOW_SHA"]
        text = json.dumps(receipt, indent=2)
        print(text, flush=True)
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
            summary.write(f"### Worker primary env receipt\n\n```json\n{text}\n```\n\n")

    try:
        require(os.environ.get("GITHUB_ACTIONS") == "true", "worker env primary mode requires GitHub Actions")
        require(os.environ.get("GITHUB_REF") == "refs/heads/main", "worker env primary mode requires main")
        require(re.fullmatch(r"[a-f0-9]{40}", args.source), "invalid reviewed source")
        change = json.loads(args.change)
        execute(args.operation, change, args.digest, args.uid, args.version, emit, read=git_show(args.source))
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError, OSError, subprocess.TimeoutExpired):
        print("Worker env operation failed while processing Kubernetes state or the receipt", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"Worker env operation refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
