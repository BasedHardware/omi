#!/usr/bin/env python3
"""CAS-guarded preview, enable, and journaled rollback for Go Batch compute polling on prod GPU workers.

Owns ONLY the three BATCH_PIPELINE_GO_COMPUTE_* env vars on prod-omi-batch-pipeline-worker and
prod-omi-batch-pipeline-worker-t4 (SCA-4373). Refuses any write if Deployment UID, resourceVersion,
or any other pod spec field drifts, and preserves all live bindings including BATCH_PIPELINE_UID_ALLOWLIST.
"""

from __future__ import annotations

import argparse
import copy
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from worker_image_only import NAMESPACE, PB_TARGET, TARGET, digest, pod_spec, require, require_pb_inactive

CONTEXT = "gke_based-hardware_us-central1_prod-omi-gke"
TARGETS = (TARGET, f"{TARGET}-t4")
GO_COMPUTE_ORIGIN = "https://workerd-intake.internal.omi.me"
DESIRED_FORWARD = (
    ("BATCH_PIPELINE_GO_COMPUTE_ENABLED", "1"),
    ("BATCH_PIPELINE_GO_COMPUTE_URL", GO_COMPUTE_ORIGIN),
    ("BATCH_PIPELINE_GO_COMPUTE_AUDIENCE", GO_COMPUTE_ORIGIN),
)
MANAGED_KEYS = tuple(key for key, _ in DESIRED_FORWARD)
SCHEMA = 1


def kubectl(name, verb, *args):
    result = subprocess.run(
        [
            "kubectl",
            "--context",
            CONTEXT,
            "-n",
            NAMESPACE,
            "--request-timeout=30s",
            verb,
            "deployment",
            name,
            *args,
            "-o",
            "json",
        ],
        capture_output=True,
        text=True,
        timeout=45,
    )
    require(result.returncode == 0, f"{name}: kubectl {verb} failed (exit {result.returncode})")
    # Only a --ignore-not-found read of an absent Deployment prints nothing (read as None).
    return json.loads(result.stdout or "null")


def inspect(name, obj):
    meta = obj["metadata"]
    require(
        obj["apiVersion"] == "apps/v1"
        and obj["kind"] == "Deployment"
        and meta["name"] == name
        and meta["namespace"] == NAMESPACE
        and meta.get("uid")
        and meta.get("resourceVersion")
        and not meta.get("deletionTimestamp"),
        f"{name}: unexpected or unstable Deployment identity",
    )
    containers = pod_spec(obj)["containers"]
    workers = [i for i, container in enumerate(containers) if container["name"] == "worker"]
    require(len(workers) == 1, f"{name}: expected exactly one worker container")
    worker = workers[0]
    env = containers[worker].get("env", [])
    positions = {}
    values = {}
    for key in MANAGED_KEYS:
        matches = [i for i, entry in enumerate(env) if entry.get("name") == key]
        require(len(matches) <= 1, f"{name}: duplicate {key} entry")
        if matches:
            entry = env[matches[0]]
            require(entry.keys() == {"name", "value"} and isinstance(entry["value"], str), f"{name}: non-literal {key}")
            positions[key] = matches[0]
            values[key] = entry["value"]
        else:
            positions[key] = None
            values[key] = None
    return (
        {
            "uid": meta["uid"],
            "generation": meta["generation"],
            "resourceVersion": meta["resourceVersion"],
            "env": values,
            "templateSHA256": digest(obj["spec"]["template"]),
        },
        worker,
        positions,
    )


def same_template_version(actual, expected):
    fields = ("uid", "generation", "env", "templateSHA256")
    return all(actual[key] == expected[key] for key in fields)


def build_patch(before, worker, positions, live_env, target_env):
    """Build an atomic RFC 6902 JSON patch that transitions ONLY MANAGED_KEYS."""
    container_path = f"/spec/template/spec/containers/{worker}"
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": before["uid"]},
        {"op": "test", "path": "/metadata/resourceVersion", "value": before["resourceVersion"]},
        {"op": "test", "path": f"{container_path}/name", "value": "worker"},
    ]
    expected_env = copy.deepcopy(live_env)
    # Apply removals in descending index order so earlier indices stay valid.
    removals = []
    replacements = []
    additions = []
    for key in MANAGED_KEYS:
        idx = positions[key]
        want = target_env[key]
        have = before["env"][key]
        if idx is not None:
            patch.append({"op": "test", "path": f"{container_path}/env/{idx}", "value": {"name": key, "value": have}})
            if want is None:
                removals.append((idx, key))
            elif want != have:
                replacements.append((idx, key, want))
        elif want is not None:
            additions.append((key, want))
    for idx, _ in sorted(removals, reverse=True):
        patch.append({"op": "remove", "path": f"{container_path}/env/{idx}"})
        expected_env.pop(idx)
    for idx, key, want in replacements:
        # Adjust index for any removed keys at lower indices.
        shift = sum(1 for r_idx, _ in removals if r_idx < idx)
        new_idx = idx - shift
        patch.append({"op": "replace", "path": f"{container_path}/env/{new_idx}/value", "value": want})
        expected_env[new_idx]["value"] = want
    for key, want in additions:
        patch.append({"op": "add", "path": f"{container_path}/env/-", "value": {"name": key, "value": want}})
        expected_env.append({"name": key, "value": want})
    return patch, expected_env


def patch_deployment(run, name, patch, *, dry_run):
    flags = ("--dry-run=server",) if dry_run else ()
    return run(name, "patch", "--type=json", "-p", json.dumps(patch), *flags)


def server_preview(run, name, live, target_env):
    before, worker, positions = inspect(name, live)
    require(before["env"] != target_env, f"{name}: Deployment already matches target Go compute env")
    live_env = live["spec"]["template"]["spec"]["containers"][worker].get("env", [])
    patch, expected_env = build_patch(before, worker, positions, live_env, target_env)
    expected = copy.deepcopy(live["spec"])
    expected["template"]["spec"]["containers"][worker]["env"] = expected_env
    preview = patch_deployment(run, name, patch, dry_run=True)
    after, _, _ = inspect(name, preview)
    require(
        after["uid"] == before["uid"] and after["env"] == target_env and preview["spec"] == expected,
        f"{name}: server dry-run differs beyond allowed BATCH_PIPELINE_GO_COMPUTE_* keys",
    )
    return (
        {
            "before": before,
            "afterTemplateSHA256": after["templateSHA256"],
            "afterEnv": target_env,
        },
        patch,
        expected,
    )


def require_no_active_canary(run):
    # SCA-9157: every direction, like the depth and env-primary writers; scale -pb to 0 first.
    require_pb_inactive([run(PB_TARGET, "get", "--ignore-not-found")], "Go compute env")


def read_both(run):
    return {name: run(name, "get") for name in TARGETS}


def inverse_targets(journal, observed):
    selected = []
    for name in TARGETS:
        record = journal["deployments"][name]
        actual = observed[name]
        phase = record["phase"]
        if phase in ("applied", "inverseInFlight"):
            require(same_template_version(actual, record["postForward"]), f"{name}: post-forward identity drift")
            selected.append(name)
        elif phase == "reverted":
            require(same_template_version(actual, record["postInverse"]), f"{name}: post-inverse identity drift")
        else:
            require(
                phase in ("pending", "forwardInFlight")
                and same_template_version(actual, record["before"])
                and (phase == "pending" or actual["resourceVersion"] != record["attemptResourceVersion"]),
                f"{name}: unresolved write or Deployment drift; reconcile from API audit before recovery",
            )
    return selected


def plan(run, direction, journal=None):
    live = read_both(run)
    observed = {name: inspect(name, obj)[0] for name, obj in live.items()}
    if direction == "forward":
        selected = TARGETS
        targets = {name: dict(DESIRED_FORWARD) for name in selected}
        for name in selected:
            enabled = observed[name]["env"]["BATCH_PIPELINE_GO_COMPUTE_ENABLED"]
            require(enabled in (None, "0"), f"{name}: expected Go compute disabled or absent before forward")
    else:
        selected = inverse_targets(journal, observed)
        targets = {name: journal["deployments"][name]["before"]["env"] for name in selected}
    return {
        "schema": SCHEMA,
        "context": CONTEXT,
        "namespace": NAMESPACE,
        "direction": direction,
        "observed": observed,
        "serverDryRun": {name: server_preview(run, name, live[name], targets[name])[0] for name in selected},
    }


def check_admission(admitted, refreshed):
    for key in ("schema", "context", "namespace", "direction"):
        require(admitted[key] == refreshed[key], f"admission receipt {key} mismatch")
    for name in TARGETS:
        require(
            same_template_version(refreshed["observed"][name], admitted["observed"][name]),
            f"{name}: admitted Deployment identity drift",
        )
    require(admitted["serverDryRun"].keys() == refreshed["serverDryRun"].keys(), "admitted targets changed")
    for name, receipt in refreshed["serverDryRun"].items():
        approved = admitted["serverDryRun"][name]
        require(
            receipt["afterTemplateSHA256"] == approved["afterTemplateSHA256"]
            and receipt["afterEnv"] == approved["afterEnv"],
            f"{name}: server dry-run differs from admitted change",
        )


def write_journal(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(data, output, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def read_journal(path):
    data = json.loads(path.read_text())
    require(
        data["schema"] == SCHEMA
        and data["context"] == CONTEXT
        and data["namespace"] == NAMESPACE
        and data["deployments"].keys() == set(TARGETS),
        "invalid forward journal",
    )
    return data


def emit(receipt, *, lines=False):
    print(json.dumps(receipt, indent=None if lines else 2), flush=True)


def apply(run, direction, admitted, journal_path):
    inverse = direction == "inverse"
    journal = read_journal(journal_path) if inverse else None
    require(inverse or not journal_path.exists(), "forward requires a new journal path")
    refreshed = plan(run, direction, journal)
    check_admission(admitted, refreshed)
    if not inverse:
        journal = {
            "schema": SCHEMA,
            "context": CONTEXT,
            "namespace": NAMESPACE,
            "deployments": {
                name: {"phase": "pending", "before": before} for name, before in refreshed["observed"].items()
            },
        }
        write_journal(journal_path, journal)
    emit({"phase": "preflight", **refreshed}, lines=True)

    for name, approved in refreshed["serverDryRun"].items():
        record = journal["deployments"][name]
        live = run(name, "get")
        fresh, _, _ = inspect(name, live)
        require(same_template_version(fresh, approved["before"]), f"{name}: Deployment drift before write")
        receipt, patch, expected = server_preview(run, name, live, approved["afterEnv"])
        require(receipt["afterTemplateSHA256"] == approved["afterTemplateSHA256"], f"{name}: final dry-run mismatch")
        emit({"phase": "write preview", "deployment": name, **receipt}, lines=True)
        record["phase"] = "inverseInFlight" if inverse else "forwardInFlight"
        record["attemptResourceVersion"] = fresh["resourceVersion"]
        write_journal(journal_path, journal)
        result = patch_deployment(run, name, patch, dry_run=False)
        after, _, _ = inspect(name, result)
        require(
            after["uid"] == fresh["uid"]
            and after["generation"] == fresh["generation"] + 1
            and result["spec"] == expected,
            f"{name}: write response disagrees with admission; retain journal and reconcile",
        )
        record["phase"] = "reverted" if inverse else "applied"
        record["postInverse" if inverse else "postForward"] = after
        write_journal(journal_path, journal)
        emit({"phase": record["phase"], "deployment": name, **after}, lines=True)

    observed = {name: inspect(name, obj)[0] for name, obj in read_both(run).items()}
    emit({"phase": "template readback", "deployments": observed}, lines=True)
    for name, actual in observed.items():
        record = journal["deployments"][name]
        expected = record.get("postInverse") or record.get("postForward") or record["before"]
        require(same_template_version(actual, expected), f"{name}: Deployment drift at readback")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("preview")
    subparsers.add_parser("observe")
    subparsers.add_parser("inverse-preview").add_argument("--journal", type=Path, required=True)
    for name in ("forward", "inverse"):
        command = subparsers.add_parser(name)
        command.add_argument("--admitted", type=Path, required=True)
        command.add_argument("--journal", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "observe":
            emit({name: inspect(name, obj)[0] for name, obj in read_both(kubectl).items()})
        elif args.command == "preview":
            require_no_active_canary(kubectl)
            emit(plan(kubectl, "forward"))
        elif args.command == "inverse-preview":
            require_no_active_canary(kubectl)
            emit(plan(kubectl, "inverse", read_journal(args.journal)))
        else:
            admitted = json.loads(args.admitted.read_text())
            lock = args.journal.with_name(args.journal.name + ".lock")
            with lock.open("a") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                require_no_active_canary(kubectl)
                apply(kubectl, args.command, admitted, args.journal)
    except json.JSONDecodeError:
        print("Invalid JSON in Kubernetes response or receipt", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"Operation refused: {error}", file=sys.stderr)
        return 1
    except (KeyError, TypeError, OSError, subprocess.TimeoutExpired):
        print("Could not process Kubernetes state or receipt; retain any existing journal", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
