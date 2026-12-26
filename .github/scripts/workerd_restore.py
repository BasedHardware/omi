"""Decide how prod workerd returns to an earlier Helm revision. Changes nothing in the cluster.

`helm rollback` applies the stored manifest server-side. If another field manager (such as `kubectl set env`) has
since given one of its settings another value, that is a conflict and Kubernetes refuses the whole restore. Only then
this writes OUT/chart, OUT/values.json and OUT/kept.json: the stored chart and values, with the live value of those
settings. Any other difference or conflict refuses. Without OUT the caller runs the ordinary rollback.
Used by the automatic restore after a failed install and by the workerd-rollback mode.

It prints names of settings and field managers, never values.
"""

import base64
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys

import yaml

# The chart value behind each running-worker setting that may be kept: the ones the install preflight lets change.
SETTINGS = {
    "CONVERSATIONS_V3_MULTIPART_WRITES": "multipartWrites",
    "CONVERSATIONS_V3_MULTIPART_WRITE_COHORT": "multipartWriteCohort",
    "GO_BATCH_AUDIO_SAVER_PAUSE_LOAD": "audioSaverPauseLoad",
    "GO_BATCH_AUDIO_SAVER_RESUME_LOAD": "audioSaverResumeLoad",
    "GO_BATCH_CHUNK_RECOVERY": "chunkRecovery",
    "GO_BATCH_GPU_SECOND_TRANSCRIBER": "gpuSecondTranscriber",
    "GO_BATCH_KEEP_STAGED_AUDIO": "keepStagedAudio",
    "GO_BATCH_REPEAT_CHECK_ENABLED": "repeatCheck",
    "GO_BATCH_ROUTE_METRICS_ENABLED": "routeMetrics",
    "GO_BATCH_SAVE_SESSION_AUDIO": "saveSessionAudio",
    "GO_BATCH_SESSION_NATIVE_RECORD": "nativeRecord",
    "GO_BATCH_VENDOR_CONCURRENCY": "vendorConcurrency",
}


class Refused(Exception):
    pass


def run(*command, stdin=None):
    return subprocess.run(command, input=stdin, capture_output=True, text=True)


def read(*command):
    result = run(*command)
    if result.returncode:
        raise Refused(f"cannot read {command[4]}")
    return json.loads(result.stdout)


def stored_release(namespace, release, revision):
    secret = read("kubectl", "-n", namespace, "get", f"secret/sh.helm.release.v1.{release}.v{revision}", "-o", "json")
    # Helm's own encoding inside the Secret's.
    return json.loads(gzip.decompress(base64.b64decode(base64.b64decode(secret["data"]["release"]))))


def documents(manifest):
    return [doc for doc in yaml.safe_load_all(manifest) if doc]


def environment(docs, release):
    """The env entries of the one container, as references into docs."""
    found = [doc for doc in docs if doc["kind"] == "Deployment" and doc["metadata"]["name"] == release]
    if len(found) != 1 or len(found[0]["spec"]["template"]["spec"]["containers"]) != 1:
        raise Refused("the stored revision does not hold exactly one worker container")
    return {entry["name"]: entry for entry in found[0]["spec"]["template"]["spec"]["containers"][0]["env"]}


def other_owners(live):
    """Env names whose value a field manager other than Helm owns."""
    owners = {}
    for entry in live["metadata"].get("managedFields") or []:
        if entry["manager"] == "helm" and entry["operation"] == "Apply":
            continue
        pod = entry.get("fieldsV1", {}).get("f:spec", {}).get("f:template", {}).get("f:spec", {})
        for container in pod.get("f:containers", {}).values():
            for key, fields in container.get("f:env", {}).items():
                if key.startswith("k:") and fields.keys() & {"f:value", "f:valueFrom"}:
                    owners.setdefault(json.loads(key[2:])["name"], set()).add(entry["manager"])
    return owners


def plan(stored, live, release):
    """The settings to keep, who set each one, the names the Deployment lacks, and the exact objects to render."""
    docs = documents(stored["manifest"])
    target = environment(docs, release)
    running = environment([live], release)
    kept, owners = {}, {}
    for name, managers in sorted(other_owners(live).items()):
        # A setting the stored revision does not render is not applied, so its live value stays by itself.
        if name not in target or target[name] == running.get(name):
            continue
        if name not in SETTINGS or target[name].keys() != {"name", "value"} or running.get(name, {}).keys() != {"name", "value"}:
            raise Refused(f"{', '.join(sorted(managers))} changed {name}, which a restore may not keep")
        target[name]["value"] = kept[name] = running[name]["value"]
        owners[name] = ", ".join(sorted(managers))
    return kept, owners, sorted(target.keys() - running.keys()), docs


def write(stored, kept, out):
    chart = out / "chart"
    chart.mkdir(parents=True)
    (chart / "Chart.yaml").write_text(json.dumps(stored["chart"]["metadata"]))
    (chart / "values.yaml").write_text(json.dumps(stored["chart"]["values"]))
    for template in stored["chart"]["templates"]:
        path = (chart / template["name"]).resolve()
        if chart.resolve() not in path.parents:
            raise Refused("the stored chart has a template outside its directory")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(template["data"]))
    (out / "values.json").write_text(json.dumps(stored["config"]))
    (out / "kept.json").write_text(json.dumps({"intake": {SETTINGS[name]: value for name, value in kept.items()}}))


def prepare(namespace, release, revision, out):
    stored = stored_release(namespace, release, revision)
    live = read("kubectl", "-n", namespace, "get", f"deployment/{release}", "-o", "json", "--show-managed-fields")
    kept, owners, returning, expected = plan(stored, live, release)
    notes = [f"- The running Deployment has no {name}; revision {revision} sets it again" for name in returning]
    if not kept:
        print("\n".join(["- No changed setting conflicts: ordinary rollback", *notes]))
        return
    # `helm rollback` runs over an unfinished operation, but an upgrade refuses it.
    newest = max(read("helm", "-n", namespace, "history", release, "-o", "json"), key=lambda entry: entry["revision"])
    if newest["status"].startswith("pending-"):
        raise Refused(f"Helm revision {newest['revision']} is still {newest['status']}. If no Helm operation is running, a person "
                      f"clears its record with `kubectl -n {namespace} delete secret sh.helm.release.v1.{release}.v{newest['revision']}` "
                      f"and dispatches gcp_backend.yml with mode=workerd-rollback, workerd_helm_revision={revision}")
    write(stored, kept, out)
    rendered = run("helm", "template", release, str(out / "chart"), "--namespace", namespace,
                   "-f", str(out / "values.json"), "-f", str(out / "kept.json"), "--no-hooks")
    if rendered.returncode or documents(rendered.stdout) != expected:
        raise Refused("the stored chart with the kept settings differs from the stored revision in something else")
    # Kubernetes' own answer, as Helm's field manager and without writing: no other conflict is left.
    if run("kubectl", "-n", namespace, "apply", "--server-side", "--dry-run=server", "--field-manager=helm", "-f", "-",
           stdin=rendered.stdout).returncode:
        raise Refused("Kubernetes would still refuse the restore; another field changed outside Helm")
    for name, managers in owners.items():
        notes.append(f"- Restore keeps the live value of {name}, set by {managers}")
    print("\n".join(notes))


if __name__ == "__main__":
    try:
        prepare(os.environ["NAMESPACE"], os.environ["RELEASE"], os.environ["REVISION"], Path(sys.argv[1]))
    except Refused as error:
        print(f"::error::Restore refused, nothing changed: {error}.", file=sys.stderr)
        raise SystemExit(1)
