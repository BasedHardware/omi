"""Production side-service dispatch contract. All controls run from the main workflow checkout."""

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import admit_producer_proof as proof
import verify_backend_release_admission as release
from worker_image_only import REPOSITORY, require

REPO = "BasedHardware/omi"
WORKERS = "gcr.io/based-hardware/backend-workers"
BATCH_FLOOR = "f3902ec5435809d95ac7c15f6be7e9f056564d3d"
SEAL = "record-seal-image-only"
MESSAGING = "messaging-image-only"


@dataclass(frozen=True)
class Roll:
    seal: bool
    prior_sha: str
    target_sha: str
    prior: str
    target: str
    generation: int
    run_id: str

    @property
    def inverse(self):
        return self.run_id != "0"

    @property
    def images(self):
        return (self.target, self.prior) if self.inverse else (self.prior, self.target)

    @property
    def workflow(self):
        return ".github/workflows/gcp_diarizer.yml" if self.seal else ".github/workflows/gcp_backend.yml"


def parse(inputs):
    mode = inputs["mode"]
    require(mode in (SEAL, MESSAGING) and inputs["environment"] == "prod", "Expected a production image roll")
    seal = mode == SEAL
    sha_key = "branch" if seal else "release_sha"
    defaults = {"break_glass_lock": "false"}
    if seal:
        require(inputs.get("service") == "batch-pipeline-worker", "Expected the batch lock")
        defaults.update(
            service="batch-pipeline-worker",
            depth_operation="plan",
            t4_operation="plan",
            worker_dry_run="false",
            preserve_live_worker="false",
        )
    else:
        require(inputs.get("requested_by") == "deployer", "Expected the deployer")
        defaults.update(
            requested_by="deployer",
            cloud_run_service="all",
            deploy_targets="cloud-run-only",
            deploy_gateway="false",
            skip_eligibility_proof="false",
        )
    for key, value in inputs.items():
        if key not in ("mode", "environment", sha_key, "release_version"):
            require(value == defaults.get(key, ""), "Mixed modes and break-glass inputs are forbidden")
    prior_sha, prior, target, generation, run_id = inputs["release_version"].split(",")
    target_sha = inputs[sha_key]
    for sha in (prior_sha, target_sha):
        release.require_full_sha(sha)
    for pin in (prior, target):
        require(re.fullmatch(r"sha256:[a-f0-9]{64}", pin), "Expected an immutable digest")
    require(prior_sha != target_sha and prior != target, "No change")
    require(re.fullmatch(r"[1-9][0-9]*", generation) and re.fullmatch(r"0|[1-9][0-9]*", run_id), "Invalid binding")
    repo = REPOSITORY if seal else WORKERS
    return Roll(seal, prior_sha, target_sha, f"{repo}@{prior}", f"{repo}@{target}", int(generation), run_id)


def dispatch():
    roll = parse(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["inputs"])
    require(
        os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
        and os.environ["GITHUB_REF"] == "refs/heads/main"
        and os.environ["GITHUB_WORKFLOW_REF"] == f"{REPO}/{roll.workflow}@refs/heads/main"
        and os.environ["GITHUB_RUN_ATTEMPT"] == "1",
        "Only an original main dispatch is allowed",
    )
    return roll


def command(*args):
    return subprocess.check_output(args, text=True, timeout=120).strip()


def api(path):
    return json.loads(command("gh", "api", f"repos/{REPO}/actions/{path}"))


def artifact(run_id, name, filename):
    with tempfile.TemporaryDirectory() as directory:
        command("gh", "run", "download", str(run_id), "--repo", REPO, "-n", name, "--dir", directory)
        return json.loads((Path(directory) / filename).read_text())


def trusted(run, workflow):
    return (
        run["path"] == workflow
        and run["event"] == "workflow_dispatch"
        and run["head_branch"] == "main"
        and run["head_repository"]["full_name"] == REPO
        and run["status"] == "completed"
    )


def receipt_path():
    return Path(os.environ["RUNNER_TEMP"]) / "side-service.json"


def admit(roll):
    require(os.environ["ENABLED"] == "true", "Production image lane disabled")
    command("git", "merge-base", "--is-ancestor", roll.prior_sha, roll.target_sha)
    command("git", "merge-base", "--is-ancestor", roll.target_sha, "origin/main")
    if roll.seal:
        command("git", "merge-base", "--is-ancestor", BATCH_FLOOR, roll.prior_sha)
    for sha in (roll.prior_sha, roll.target_sha):
        command("python3", ".github/scripts/verify_backend_release_floor.py", "--sha", sha)
        runs = api(
            f"workflows/release-eligibility.yml/runs?event=push&branch=main&status=completed&head_sha={sha}&per_page=100"
        )
        release.validate_admission(runs, sha=sha, repository=REPO)
    if roll.inverse:
        # A rollout timeout can leave a failed run with a valid pre-write receipt.
        run = api(f"runs/{roll.run_id}")
        require(trusted(run, roll.workflow) and run["run_attempt"] == 1, "Untrusted forward run")
        receipt = artifact(roll.run_id, "side-service-inverse", "side-service.json")
        receipt_path().write_text(json.dumps(receipt))
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"destination_sha={roll.prior_sha if roll.inverse else roll.target_sha}", file=output)
        print(f"seal={str(roll.seal).lower()}", file=output)
        print(f"inverse={str(roll.inverse).lower()}", file=output)


def qualified_role(manifest, sha, image):
    workers = [entry for entry in manifest["images"] if entry["name"] == "backend-workers"]
    return (
        manifest["sha"] == sha
        and len(workers) == 1
        and workers[0]["ref"] == image
        and workers[0]["tag"] == f"{WORKERS}:{sha[:12]}"
        and workers[0]["probe"]["ok"] is True
        and "utils.messaging.maintenance" in workers[0]["entrypoints"]
    )


def qualify(roll):
    pins = ((roll.prior_sha, roll.prior), (roll.target_sha, roll.target))
    if roll.seal:
        minimum = proof.load_floor(
            Path("backend/charts/batch-pipeline-worker/producer-proof-floor.json"), required=True
        )
        for sha, image in pins:
            require(proof.resolve(image)["revision"] == sha, "Attested batch revision mismatch")
        # A forward roll must land on an image that satisfies the current contract; the image
        # being replaced may predate a stricter check and must not wedge the roll. A rollback
        # restores the exact image that served before the receipt-bound forward roll, which may
        # also predate the current check, so it re-attests both revisions and probes neither.
        if not roll.inverse:
            proof.contract(
                proof.probe_image(roll.target, Path(".github/scripts/producer_proof_contract_probe.py")),
                roll.target,
                minimum,
            )
        return

    pending = dict(pins)
    for page in range(1, 11):
        runs = api(
            f"workflows/gcp_backend.yml/runs?branch=main&event=workflow_dispatch&status=success&per_page=100&page={page}"
        )["workflow_runs"]
        for run in runs:
            if not trusted(run, roll.workflow) or run["conclusion"] != "success":
                continue
            for sha, image in list(pending.items()):
                title = f"Deploy Backend (prod build-only service=all source={sha} lock=build images=default eligibility=proof) by "
                if run["display_title"].startswith(title):
                    manifest = artifact(run["id"], "role-images-prod", "role-images.json")
                    require(qualified_role(manifest, sha, image), "Unqualified workers digest")
                    del pending[sha]
        if not pending or len(runs) < 100:
            break
    require(not pending, "Missing successful build-only qualification")
    for sha, image in pins:
        digest = command(
            "gcloud", "container", "images", "describe", f"{WORKERS}:{sha[:12]}", "--format=value(image_summary.digest)"
        )
        require(image == f"{WORKERS}@{digest}", "Workers tag drift")
        revision = command(
            "docker",
            "buildx",
            "imagetools",
            "inspect",
            image,
            "--format",
            '{{ index .Image.Config.Labels "org.opencontainers.image.revision" }}',
        )
        require(revision == sha, "Workers revision mismatch")


def bind(roll, uid, fingerprint, apply):
    # Never store runtime configuration, credentials or API responses in the artifact.
    receipt = dict(
        run_id=roll.run_id if roll.inverse else os.environ["GITHUB_RUN_ID"],
        uid=uid,
        config=fingerprint,
        generation=roll.generation,
        prior=roll.prior,
        target=roll.target,
        prior_sha=roll.prior_sha,
        target_sha=roll.target_sha,
    )
    if roll.inverse or apply:
        require(json.loads(receipt_path().read_text()) == receipt, "Forward receipt or live configuration mismatch")
    else:
        receipt_path().write_text(json.dumps(receipt))


if __name__ == "__main__":
    {"admit": admit, "qualify": qualify}[sys.argv[1]](dispatch())
