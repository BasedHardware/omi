"""Check the Cloud Run v2 replacement against the existing Python job and Scheduler."""

import json
from pathlib import Path

import yaml

HERE = Path(__file__).parent
BACKEND = HERE.parents[2] / "backend"


def test_exclusive_scheduler_and_container_inverse():
    policy = json.loads((HERE / "contract.json").read_text())
    job = json.loads((HERE / "maintenance-job.json").read_text())
    old = json.loads((BACKEND / "deploy/messaging/maintenance-job.json").read_text())
    assert policy["job"] == old["name"] == job["name"]
    jobs = yaml.safe_load((BACKEND / "deploy/scheduler/jobs.yaml").read_text())["environments"]["prod"]["jobs"]
    (scheduler,) = [j for j in jobs if j["target"].get("uri", "").endswith("/" + job["name"] + ":run")]
    assert (
        policy["exclusiveScheduler"]
        == f"projects/based-hardware/locations/{scheduler['region']}/jobs/{scheduler['name']}"
    )
    assert policy["requiredSchedulerState"] == "PAUSED"
    assert policy["requiredActiveExecutions"] == 0
    assert policy["allowAlternateCronJob"] is policy["automaticDeletion"] is policy["automaticResume"] is False
    assert yaml.safe_load((BACKEND / "charts/messaging-maintenance/values.yaml").read_text())["enabled"] is False
    assert job["template"]["taskCount"] == job["template"]["parallelism"] == 1
    (container,) = job["template"]["template"]["containers"]
    assert container["command"] == ["/maintd"]
    assert container["args"] == ["messaging-cleanup-dry-run"]
    assert {v["name"]: v["value"] for v in container["env"]} == {
        "DATABASE_URL": "postgres://127.0.0.1:1/dryrun",
        "FIRESTORE_PROJECT": "demo-maintd",
        "FIRESTORE_EMULATOR_HOST": "127.0.0.1:1",
        "OMI_MESSAGING_RETENTION_DAYS": "30",
        "MAINTD_TIMEOUT_SECONDS": "540",
    }
    assert policy["container"] == "template.template.containers[0]"
    fields = policy["replaceAndRestore"]
    assert set(fields) == {"image", "command", "args", "env"}
    (before,) = old["template"]["template"]["containers"]
    snapshot = {key: before[key] for key in fields}
    staged = before | {key: container[key] for key in fields}
    assert staged == container
    assert staged | snapshot == before
    job["template"]["template"]["containers"] = [before]
    assert job == old
