#!/usr/bin/env python3
"""Preview or change only the production batch workers' shadow percent.

Runbook: .github/agent-docs/worker-shadow-percent.md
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
ENV = "BATCH_PIPELINE_SHADOW_PERCENT"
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
    # A server error can include the Deployment definition.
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
        and meta["uid"]
        and meta["resourceVersion"]
        and not meta.get("deletionTimestamp"),
        f"{name}: unexpected or unstable Deployment identity",
    )
    containers = pod_spec(obj)["containers"]
    workers = [i for i, container in enumerate(containers) if container["name"] == "worker"]
    require(len(workers) == 1, f"{name}: expected exactly one worker container")
    worker = workers[0]
    env = containers[worker].get("env", [])
    entries = [i for i, entry in enumerate(env) if entry["name"] == ENV]
    require(len(entries) == 1, f"{name}: expected exactly one {ENV} entry")
    index = entries[0]
    entry = env[index]
    require(
        entry.keys() == {"name", "value"} and entry["value"] in ("25", "0"),
        f"{name}: {ENV} must be a literal 25 or 0",
    )
    return (
        {
            "uid": meta["uid"],
            "generation": meta["generation"],
            "resourceVersion": meta["resourceVersion"],
            "percent": entry["value"],
            "templateSHA256": digest(obj["spec"]["template"]),
        },
        worker,
        index,
    )


def same_template_version(actual, expected):
    # Status updates can advance resourceVersion. Rebind the CAS only after
    # checking the original UID, generation, percent and complete template.
    fields = ("uid", "generation", "percent", "templateSHA256")
    return all(actual[key] == expected[key] for key in fields)


def patch_deployment(run, name, patch, *, dry_run):
    flags = ("--dry-run=server",) if dry_run else ()
    return run(name, "patch", "--type=json", "-p", json.dumps(patch), *flags)


def server_preview(run, name, live, current, target):
    before, worker, index = inspect(name, live)
    require(before["percent"] == current, f"{name}: expected shadow percent {current}")
    container_path = f"/spec/template/spec/containers/{worker}"
    entry_path = f"{container_path}/env/{index}"
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": before["uid"]},
        {"op": "test", "path": "/metadata/resourceVersion", "value": before["resourceVersion"]},
        {"op": "test", "path": f"{container_path}/name", "value": "worker"},
        {"op": "test", "path": entry_path, "value": {"name": ENV, "value": current}},
        {"op": "replace", "path": f"{entry_path}/value", "value": target},
    ]
    expected = copy.deepcopy(live["spec"])
    expected["template"]["spec"]["containers"][worker]["env"][index]["value"] = target
    preview = patch_deployment(run, name, patch, dry_run=True)
    after, _, _ = inspect(name, preview)
    require(
        after["uid"] == before["uid"] and preview["spec"] == expected,
        f"{name}: server dry-run differs beyond the allowed percent change",
    )
    return (
        {
            "before": before,
            "afterTemplateSHA256": after["templateSHA256"],
            "afterPercent": target,
            "onlySpecChange": {"path": f"{entry_path}/value", "env": ENV, "from": current, "to": target},
        },
        patch,
        expected,
    )


def require_no_active_canary(run):
    # SCA-9157: every direction, like the depth and env-primary writers; scale -pb to 0 first.
    require_pb_inactive([run(PB_TARGET, "get", "--ignore-not-found")], "shadow percent")


def read_both(run):
    return {name: run(name, "get") for name in TARGETS}


def inverse_targets(journal, observed):
    selected = []
    for name in TARGETS:
        record = journal["deployments"][name]
        actual = observed[name]
        phase = record["phase"]
        if phase in ("applied", "inverseInFlight"):
            # An interrupted inverse can be retried while the post-forward state
            # still matches. Even at the same resourceVersion, the old and new
            # PATCH both test that version and percent 0, so only one can commit.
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
    selected = TARGETS if direction == "forward" else inverse_targets(journal, observed)
    current, target = ("25", "0") if direction == "forward" else ("0", "25")
    return {
        "schema": SCHEMA,
        "context": CONTEXT,
        "namespace": NAMESPACE,
        "direction": direction,
        "observed": observed,
        "serverDryRun": {name: server_preview(run, name, live[name], current, target)[0] for name in selected},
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
            all(receipt[key] == approved[key] for key in ("afterTemplateSHA256", "afterPercent", "onlySpecChange")),
            f"{name}: server dry-run differs from the admitted change",
        )


def write_journal(path, data):
    # Persist intent before sending PATCH and preserve the most recent complete
    # journal if the process stops during a write to disk.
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
        receipt, patch, expected = server_preview(run, name, live, fresh["percent"], approved["afterPercent"])
        require(
            receipt["afterTemplateSHA256"] == approved["afterTemplateSHA256"],
            f"{name}: final dry-run differs from admission",
        )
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
