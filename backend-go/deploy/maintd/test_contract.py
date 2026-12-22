"""Check the Cloud Run v2 replacement against the existing Python job and Scheduler.

Run with pytest from backend-go. Requires Helm and PyYAML.
"""

import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

HERE = Path(__file__).parent
BACKEND = HERE.parents[2] / "backend"
sys.path.insert(0, str(HERE))
import cutover  # noqa: E402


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


# --- Single scheduler owner, dry-run safety and the four-field inverse (cutover.py) -----------

CHART = BACKEND / "charts/messaging-maintenance"
POLICY = json.loads((HERE / "contract.json").read_text())
FIELDS = POLICY["replaceAndRestore"]
PAUSED = [{"name": POLICY["exclusiveScheduler"], "state": "PAUSED"}]


def load(path):
    return json.loads(path.read_text())


def helm(*options):
    return subprocess.run(["helm", "template", "x", CHART, *options], capture_output=True, text=True)


def test_chart_default_renders_no_scheduler_and_matches_the_contract():
    subprocess.run(["helm", "lint", CHART], check=True)
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    assert values["enabled"] is False and values["schedulerOwner"] == POLICY["requiredChartSchedulerOwner"]
    result = helm()
    assert result.returncode == 0 and not [d for d in yaml.safe_load_all(result.stdout) if d]


@pytest.mark.parametrize("options", [
    ["--set", "enabled=true"],  # the CronJob while Cloud Scheduler owns the Job
    ["--set", "schedulerOwner=gke-cronjob"],  # GKE declared owner but nothing scheduled
    ["--set", "schedulerOwner=both"],
    ["--set-string", "enabled=true", "--set", "schedulerOwner=gke-cronjob"],
])
def test_chart_refuses_two_or_zero_owners(options):
    full = ["--set", "image=i,serviceAccountName=s,secretName=z", *options]
    result = helm(*full)
    assert result.returncode != 0 and ("scheduler" in result.stderr or "boolean" in result.stderr)


def test_chart_renders_the_cronjob_only_as_sole_owner():
    result = helm("--set", "enabled=true,schedulerOwner=gke-cronjob,image=i,serviceAccountName=s,secretName=z")
    (cron,) = [d for d in yaml.safe_load_all(result.stdout) if d]
    assert cron["kind"] == "CronJob" and cron["spec"]["concurrencyPolicy"] == "Forbid"


def test_swap_is_admitted_only_with_one_paused_scheduler_and_no_cronjob():
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    assert cutover.scheduler_refusals(POLICY, values, PAUSED, 0, []) == []
    enabled = [{"name": POLICY["exclusiveScheduler"], "state": "ENABLED"}]
    second = PAUSED + [{"name": POLICY["exclusiveScheduler"] + "-go", "state": "PAUSED"}]
    for chart, schedulers, active, cronjobs in [
        (values | {"enabled": True, "schedulerOwner": "gke-cronjob"}, PAUSED, 0, []),
        (values | {"schedulerOwner": "gke-cronjob"}, PAUSED, 0, []),
        (values, enabled, 0, []),
        (values, second, 0, []),
        (values, [], 0, []),
        (values, PAUSED, 1, []),
        (values, PAUSED, 0, ["prod-omi-messaging-maintenance"]),
    ]:
        assert cutover.scheduler_refusals(POLICY, chart, schedulers, active, cronjobs), (chart, schedulers, active, cronjobs)


def test_template_is_validation_only_with_zero_deletion_authority():
    template = load(HERE / "maintenance-job.json")
    assert cutover.template_refusals(POLICY, template) == []
    for mutate in [
        lambda c: c.update(args=["messaging-cleanup"]),
        lambda c: c.update(args=["messaging-cleanup-dry-run", "--execute"]),
        lambda c: c.update(command=["python"]),
        lambda c: c["env"].append({"name": "ENCRYPTION_SECRET", "valueSource": {"secretKeyRef": {"secret": "ENCRYPTION_SECRET"}}}),
        lambda c: c["env"].__setitem__(0, {"name": "DATABASE_URL", "value": "postgres://10.0.0.5:5432/prod"}),
        lambda c: c["env"].__setitem__(2, {"name": "FIRESTORE_EMULATOR_HOST", "value": ""}),
    ]:
        bad = json.loads(json.dumps(template))
        mutate(cutover.container(bad))
        assert cutover.template_refusals(POLICY, bad)
    for key in ("automaticDeletion", "automaticResume", "allowAlternateCronJob"):
        assert cutover.template_refusals(POLICY | {key: True}, template)


def test_four_field_inverse_restores_the_live_job_exactly():
    live = load(BACKEND / "deploy/messaging/maintenance-job.json")
    template = load(HERE / "maintenance-job.json")
    snap = cutover.snapshot(live, FIELDS)
    assert set(snap["present"]) == set(FIELDS) and snap["absent"] == []
    staged = cutover.stage(live, template, FIELDS)
    assert cutover.container(staged) == cutover.container(template)
    assert {k: v for k, v in staged.items() if k != "template"} == {k: v for k, v in live.items() if k != "template"}
    assert cutover.restore(staged, snap, FIELDS) == live


def test_inverse_removes_fields_that_were_absent_and_keeps_live_only_fields():
    live = load(BACKEND / "deploy/messaging/maintenance-job.json")
    c = cutover.container(live)
    del c["command"]
    c["ports"] = [{"containerPort": 8080}]  # a live-only field the swap must not touch
    snap = cutover.snapshot(live, FIELDS)
    assert snap["absent"] == ["command"]
    staged = cutover.stage(live, load(HERE / "maintenance-job.json"), FIELDS)
    assert cutover.container(staged)["command"] == ["/maintd"] and cutover.container(staged)["ports"] == c["ports"]
    assert cutover.restore(staged, snap, FIELDS) == live


@pytest.mark.parametrize("snap", [
    {"present": {"image": "x", "command": [], "args": []}, "absent": []},  # env missing
    {"present": {"image": "x", "command": [], "args": [], "env": []}, "absent": ["env"]},  # env twice
    {"present": {"image": "x", "command": [], "args": [], "env": [], "ports": []}, "absent": []},
])
def test_restore_refuses_an_incomplete_snapshot(snap):
    staged = load(HERE / "maintenance-job.json")
    with pytest.raises(ValueError):
        cutover.restore(staged, snap, FIELDS)


def test_multi_container_job_is_refused():
    live = load(BACKEND / "deploy/messaging/maintenance-job.json")
    live["template"]["template"]["containers"].append({"image": "sidecar"})
    with pytest.raises(ValueError):
        cutover.snapshot(live, FIELDS)
