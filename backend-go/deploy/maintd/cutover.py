"""Offline checks for the Python -> Go maintd container swap on messaging-maintenance-job.

Pure functions over documents the deployer already read (contract.json, the template, the
GKE chart values, the live Job, Scheduler and execution state). Nothing here calls a cloud
API, runs the Job or resumes a scheduler.
"""

from __future__ import annotations

from copy import deepcopy

# The only environment the dry-run template may carry: unusable stores, no secrets.
DRY_RUN_ENV = {
    "DATABASE_URL": "postgres://127.0.0.1:1/dryrun",
    "FIRESTORE_PROJECT": "demo-maintd",
    "FIRESTORE_EMULATOR_HOST": "127.0.0.1:1",
    "OMI_MESSAGING_RETENTION_DAYS": "30",
    "MAINTD_TIMEOUT_SECONDS": "540",
}


def container(job: dict) -> dict:
    containers = job["template"]["template"]["containers"]
    if len(containers) != 1:
        raise ValueError("the Job must have exactly one container")
    return containers[0]


def scheduler_refusals(policy: dict, chart_values: dict, schedulers: list[dict], active_executions: int, cronjobs: list[str]) -> list[str]:
    """Why the swap may not proceed: empty only when exactly one scheduler exists and it is paused.

    schedulers are the live Cloud Scheduler jobs whose target runs policy["job"] ({"name", "state"}).
    cronjobs are the names of any Kubernetes CronJobs that run messaging maintenance.
    """
    refusals = []
    if chart_values.get("enabled") is not False or chart_values.get("schedulerOwner") != policy["requiredChartSchedulerOwner"]:
        refusals.append("the GKE messaging-maintenance CronJob is or may be enabled")
    if cronjobs:
        refusals.append("an alternate CronJob exists")
    if [s["name"] for s in schedulers] != [policy["exclusiveScheduler"]]:
        refusals.append("expected exactly the one exclusive Scheduler job")
    elif schedulers[0]["state"] != policy["requiredSchedulerState"]:
        refusals.append("the exclusive Scheduler job is not paused")
    if active_executions != policy["requiredActiveExecutions"]:
        refusals.append("the Job has running executions")
    return refusals


def template_refusals(policy: dict, template: dict) -> list[str]:
    """The Go template must stay validation-only: dry-run args, unusable stores, no secrets, no deletion."""
    refusals = []
    if policy["automaticDeletion"] is not False or policy["automaticResume"] is not False or policy["allowAlternateCronJob"] is not False:
        refusals.append("the contract grants automatic deletion, resume or an alternate CronJob")
    c = container(template)
    if c.get("command") != ["/maintd"] or c.get("args") != policy["dryRunArgs"]:
        refusals.append("the template is not the maintd dry run")
    env = c.get("env", [])
    if any(set(v) != {"name", "value"} for v in env) or {v["name"]: v["value"] for v in env} != DRY_RUN_ENV or len(env) != len(DRY_RUN_ENV):
        refusals.append("the template environment is not the unusable dry-run set")
    return refusals


def snapshot(live: dict, fields: list[str]) -> dict:
    """The four live fields, recording absence so restore can remove what was not there."""
    c = container(live)
    return {"present": {k: deepcopy(c[k]) for k in fields if k in c}, "absent": [k for k in fields if k not in c]}


def _replace(job: dict, values: dict, absent: list[str], fields: list[str]) -> dict:
    if set(values) | set(absent) != set(fields) or set(values) & set(absent):
        raise ValueError("snapshot is incomplete: every field must be present or absent exactly once")
    out = deepcopy(job)
    c = container(out)
    for key in absent:
        c.pop(key, None)
    c.update(deepcopy(values))
    return out


def stage(live: dict, template: dict, fields: list[str]) -> dict:
    """Replace only the four fields with the template's; every other live field is preserved."""
    wanted = snapshot(template, fields)
    return _replace(live, wanted["present"], wanted["absent"], fields)


def restore(staged: dict, snap: dict, fields: list[str]) -> dict:
    return _replace(staged, snap["present"], snap["absent"], fields)
