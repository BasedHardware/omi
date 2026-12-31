from __future__ import annotations

import base64
import copy
from pathlib import Path

import pytest
import yaml

from scripts import scheduler_reconcile as reconcile


class Response:
    def __init__(self, payload=None, status_code=200):
        self.payload = payload or {}
        self.status_code = status_code

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")


class FakeSession:
    def __init__(self, current=None):
        self.current = current
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("get", url, kwargs))
        if ":access" in url:
            return Response({"payload": {"data": base64.b64encode(b"never-print-me").decode()}})
        if "/locations" in url and "/jobs" not in url:
            return Response({"locations": []})
        if "/jobs/" in url:
            return Response(self.current, 200 if self.current else 404)
        return Response({"jobs": []})

    def patch(self, url, **kwargs):
        self.calls.append(("patch", url, kwargs))
        return Response({})

    def post(self, url, **kwargs):
        self.calls.append(("post", url, kwargs))
        return Response({})


def test_dream_sweep_declares_the_deployed_backend_sync_target_with_its_sync_oidc_audience():
    # SCA-7911: prod serves the sweep from backend-sync; the 2026-11-01 backfill move was never applied.
    jobs = reconcile.load_manifest()['environments']['prod']['jobs']
    dream = next(job for job in jobs if job['name'] == 'dream-agent-sweep-hourly')
    target = dream['target']
    assert target['uri'].split('/')[2].startswith('backend-sync-')
    assert not target['uri'].split('/')[2].startswith('backend-sync-backfill-')
    assert target['uri'] == target['oidc']['audience'].removesuffix('/v2/sync-jobs/run') + '/v2/dream-agent/sweep'
    assert dream['schedule'] == '0,30 * * * *' and dream['attempt_deadline'] == '1740s'
    cap_hold = next(job for job in jobs if job['name'] == 'cap-hold-durable-redrive')
    assert cap_hold['target']['uri'].split('/')[2].startswith('backend-sync-')
    assert not cap_hold['target']['uri'].split('/')[2].startswith('backend-sync-backfill-')


def test_privacy_scrub_uses_the_production_sync_invoker_and_audience():
    jobs = {job['name']: job for job in reconcile.load_manifest()['environments']['prod']['jobs']}
    scrub = jobs['recurring-voice-privacy-scrub']
    target = scrub['target']
    runtime_path = Path(__file__).resolve().parents[2] / 'deploy' / 'runtime_env.yaml'
    runtime = yaml.safe_load(runtime_path.read_text())
    sync = runtime['environments']['prod']['cloud_run']['services']['backend-sync']['env']
    assert target['oidc'] == {
        'audience': sync['SYNC_TASKS_OIDC_AUDIENCE']['default'],
        'service_account': sync['SYNC_TASKS_INVOKER_SA']['default'],
    }
    assert target['uri'] == target['oidc']['audience'].removesuffix('/v2/sync-jobs/run') + (
        '/v1/users/recurring-voice-privacy/sweep'
    )
    assert scrub['state'] == 'ENABLED'
    assert scrub['attempt_deadline'] == '60s'


def test_secret_headers_are_resolved_in_memory_and_never_in_diff_output():
    session = FakeSession()
    manifest = reconcile.load_manifest()
    prod = manifest["environments"]["prod"]
    job = next(item for item in prod["jobs"] if item["name"] == "omi-admin-stats-precompute")

    desired = reconcile.desired_resource(session, prod["project"], job)
    assert desired["httpTarget"]["headers"] == {"x-cron-secret": "never-print-me"}
    current = copy.deepcopy(desired)
    current["httpTarget"]["headers"] = {"x-cron-secret": "different"}
    fields = reconcile.diff_fields(current, desired)
    assert fields == ["httpTarget.headers"]
    assert "never-print-me" not in str(fields)


def test_http_failures_show_method_status_and_redacted_path_without_query_or_body():
    class FailingSession:
        def get(self, _url, **_kwargs):
            return Response({"error": {"message": "response-body-secret"}}, status_code=403)

    url = (
        "https://secretmanager.googleapis.com/v1/projects/based-hardware/secrets/"
        "private-secret-name/versions/private-version:access?alt=json&access_token=query-secret"
    )
    with pytest.raises(reconcile.ReconcileError) as error:
        reconcile._request(FailingSession(), "get", url)

    message = str(error.value)
    assert message == (
        "HTTP GET /v1/projects/based-hardware/secrets/[REDACTED]/versions/[REDACTED]:access returned status 403"
    )
    for sensitive_value in ("private-secret-name", "private-version", "response-body-secret", "query-secret", "?"):
        assert sensitive_value not in message


# SCA-7911: prod declarations equal the jobs deployed in based-hardware (ro-prod, 2026-12-09T23:24Z).
PROD_DEPLOYED_JOBS = {
    "app-review-config-sweep-hourly",
    "batch-stock-census",
    "cap-hold-durable-redrive",
    "candidate-integration-sweep",
    "conversations-v3-legacy-users",
    "conversations-v3-sweep",
    "day3-reengagement-email-daily",
    "dream-agent-canary-half-hourly",
    "dream-agent-sweep-hourly",
    "enrichment-maintenance",
    "finops-unit-cost-daily",
    "messaging-maintenance-hourly",
    "notifications-job-scheduler-trigger",
    "omi-admin-stats-precompute",
    "omi-admin-wall-warm",
    "omi-margin-hourly",
    "play-billing-reconcile-hourly",
    "sentry-feedback-poll",
    "x-connector-sync-6h",
}


def test_manifest_declares_both_projects_and_frame_retention_jobs_without_retired_agent_vm():
    manifest = reconcile.load_manifest()
    assert manifest["environments"]["dev"]["project"] == "based-hardware-dev"
    assert manifest["environments"]["prod"]["project"] == "based-hardware"
    dev_jobs = {job["name"]: job for job in manifest["environments"]["dev"]["jobs"]}
    prod_jobs = {job["name"]: job for job in manifest["environments"]["prod"]["jobs"]}
    assert set(dev_jobs) == {
        "dream-agent-canary-half-hourly",
        "day3-reengagement-email-daily",
        "enrichment-maintenance",
        "error-class-alerts-sweep",
        "frame-request-retention-hourly",
        "summary-auto-retry-sweep",
    }
    # SCA-7911 step 2: internal sweeps are declared ahead of their release apply.
    assert set(prod_jobs) == PROD_DEPLOYED_JOBS | {
        "summary-auto-retry-sweep",
        "batch-stock-census-ages",
        "recurring-voice-privacy-scrub",
        "conversations-v3-parts-sweep",
    }
    sweep = prod_jobs["conversations-v3-sweep"]
    assert sweep["state"] == "ENABLED"
    assert prod_jobs["conversations-v3-parts-sweep"] == {
        **sweep,
        "name": "conversations-v3-parts-sweep",
        "schedule": "8-28/5,38-58/5 * * * *",
        "state": "PAUSED",
        "attempt_deadline": "120s",
        "target": {**sweep["target"], "uri": sweep["target"]["uri"] + "-transcript-parts"},
    }
    for name in ("summary-auto-retry-sweep", "batch-stock-census-ages"):
        assert prod_jobs[name]["state"] == "ENABLED" and "lifecycle" not in prod_jobs[name]
    assert {"error-class-alerts-sweep", "frame-request-retention-hourly"}.isdisjoint(prod_jobs)
    # C4: prod is active (Plan C prod activation; it also sweeps the provider-stt outbox); dev stays planned.
    assert dev_jobs["enrichment-maintenance"]["lifecycle"] == "planned"
    assert "lifecycle" not in prod_jobs["enrichment-maintenance"]
    assert prod_jobs["enrichment-maintenance"]["state"] == "ENABLED"
    assert "lifecycle" not in prod_jobs["app-review-config-sweep-hourly"]
    # Paused in prod pending their owners; the day3 deploy workflow re-applies this state.
    assert prod_jobs["app-review-config-sweep-hourly"]["state"] == "PAUSED"
    assert prod_jobs["day3-reengagement-email-daily"]["state"] == "PAUSED"
    assert prod_jobs["sentry-feedback-poll"]["state"] == "PAUSED"
    assert prod_jobs["play-billing-reconcile-hourly"]["retry"]["retry_count"] == 1
    assert dev_jobs["enrichment-maintenance"]["state"] == "PAUSED"  # dev shares prod Firestore
    assert dev_jobs["error-class-alerts-sweep"]["state"] == "PAUSED"  # logging.read not granted in dev

    warm = prod_jobs["omi-admin-wall-warm"]  # Omi TV legs fill off the viewing path
    assert warm["state"] == "ENABLED"
    assert warm["target"]["uri"] == "https://admin.omi.me/api/internal/wall-warm"
    assert warm["target"]["headers"]["x-cron-secret"]["secret"] == "WEB_ADMIN_CRON_SECRET"

    assert "agent-vm-reconciler-5m" not in dev_jobs
    assert "candidate-integration-sweep" not in dev_jobs
    assert prod_jobs["candidate-integration-sweep"]["state"] == "ENABLED"
    assert "lifecycle" not in prod_jobs["candidate-integration-sweep"]  # active once backend-sync serves the route
    messaging = prod_jobs["messaging-maintenance-hourly"]
    assert "lifecycle" not in messaging
    assert messaging["target"]["oauth"]["service_account"] == (
        "msg-maintenance-scheduler@based-hardware.iam.gserviceaccount.com"
    )
    for env_jobs, project in ((dev_jobs, "based-hardware-dev"),):
        job = env_jobs["frame-request-retention-hourly"]
        assert job["lifecycle"] == "planned"
        assert job["schedule"] == "0 * * * *"
        assert job["time_zone"] == "Etc/UTC"
        assert job["state"] == "ENABLED"
        assert job["target"]["uri"] == (
            f"https://run.googleapis.com/v2/projects/{project}/locations/us-central1/"
            "jobs/frame-request-retention-job:run"
        )
        assert job["target"]["oauth"]["service_account"] == (
            f"frame-retention-scheduler@{project}.iam.gserviceaccount.com"
        )


@pytest.mark.parametrize('auth_type', ['oauth', 'oidc'])
@pytest.mark.parametrize('account_id', ['abcde', 'a' * 31, 'messaging-maintenance-scheduler', 'Uppercase', 'abcde-'])
def test_manifest_rejects_invalid_service_account_ids_before_io(tmp_path, auth_type, account_id):
    manifest = copy.deepcopy(reconcile.load_manifest())
    job = manifest['environments']['prod']['jobs'][0]
    job['target'].pop('oauth')
    job['target'][auth_type] = {'service_account': f'{account_id}@based-hardware.iam.gserviceaccount.com'}
    path = tmp_path / 'jobs.yaml'
    path.write_text(yaml.safe_dump(manifest))
    with pytest.raises(reconcile.ReconcileError, match='6-30 character ID'):
        reconcile.load_manifest(path)


@pytest.mark.parametrize('account_id', ['abcdef', 'a' * 30])
def test_manifest_accepts_service_account_id_length_boundaries(tmp_path, account_id):
    manifest = copy.deepcopy(reconcile.load_manifest())
    manifest['environments']['prod']['jobs'][0]['target']['oauth'][
        'service_account'
    ] = f'{account_id}@based-hardware.iam.gserviceaccount.com'
    path = tmp_path / 'jobs.yaml'
    path.write_text(yaml.safe_dump(manifest))
    assert reconcile.load_manifest(path)


def _planned_frame_retention_manifest():
    manifest = copy.deepcopy(reconcile.load_manifest())
    for environment in manifest["environments"].values():
        environment["jobs"] = [job for job in environment["jobs"] if job["name"] == "frame-request-retention-hourly"]
    return manifest


def test_check_reports_missing_planned_job_without_counting_a_difference():
    manifest = _planned_frame_retention_manifest()
    session = FakeSession()

    differences, messages = reconcile.reconcile(
        session,
        manifest,
        "dev",
        "based-hardware-dev",
        apply=False,
        include_unlisted=False,
    )

    assert differences == []
    assert messages == [
        "PLANNED projects/based-hardware-dev/locations/us-central1/jobs/frame-request-retention-hourly: not deployed"
    ]


def test_full_apply_skips_planned_job_unless_it_is_explicitly_selected():
    manifest = _planned_frame_retention_manifest()
    session = FakeSession()

    differences, messages = reconcile.reconcile(
        session,
        manifest,
        "dev",
        "based-hardware-dev",
        apply=True,
        include_unlisted=False,
    )

    assert differences == []
    assert messages == [
        "PLANNED projects/based-hardware-dev/locations/us-central1/jobs/frame-request-retention-hourly: "
        "skipped; select it explicitly with --jobs to deploy"
    ]
    assert session.calls == []


def test_explicitly_selected_planned_job_can_be_created():
    manifest = _planned_frame_retention_manifest()
    session = FakeSession()
    resource = "projects/based-hardware-dev/locations/us-central1/jobs/frame-request-retention-hourly"

    differences, messages = reconcile.reconcile(
        session,
        manifest,
        "dev",
        "based-hardware-dev",
        apply=True,
        selected_jobs={"frame-request-retention-hourly"},
        include_unlisted=False,
    )

    assert differences == [resource]
    assert messages == [f"APPLIED {resource}: missing, state"]
    # Cloud Scheduler v1 create takes the full job name in the body; it has no jobId parameter.
    posts = [(url, kwargs) for method, url, kwargs in session.calls if method == "post"]
    assert len(posts) == 1
    url, kwargs = posts[0]
    assert url.endswith("/projects/based-hardware-dev/locations/us-central1/jobs")
    assert "params" not in kwargs
    assert kwargs["json"]["name"] == resource


def test_check_validates_a_planned_job_after_it_exists():
    manifest = _planned_frame_retention_manifest()
    project = "based-hardware-dev"
    job = manifest["environments"]["dev"]["jobs"][0]
    resource = f"projects/{project}/locations/us-central1/jobs/frame-request-retention-hourly"
    current = reconcile.desired_resource(FakeSession(), project, job)
    current.update({"name": resource, "state": "ENABLED"})

    differences, messages = reconcile.reconcile(
        FakeSession(current),
        manifest,
        "dev",
        project,
        apply=False,
        include_unlisted=False,
    )

    assert differences == []
    assert messages == [f"MATCH {resource}"]


def test_project_is_pinned_and_apply_only_updates_declared_jobs():
    manifest = reconcile.load_manifest()
    with pytest.raises(reconcile.ReconcileError, match="project mismatch"):
        reconcile.reconcile(FakeSession(), manifest, "dev", "based-hardware", apply=True, include_unlisted=False)

    job = manifest["environments"]["dev"]["jobs"][0]
    current = {
        "name": f"projects/based-hardware-dev/locations/{job['region']}/jobs/{job['name']}",
        "schedule": "wrong",
        "timeZone": job["time_zone"],
        "httpTarget": {"uri": job["target"]["uri"], "httpMethod": "POST"},
        "state": "ENABLED",
    }
    session = FakeSession(current)
    differences, messages = reconcile.reconcile(
        session,
        manifest,
        "dev",
        "based-hardware-dev",
        apply=True,
        selected_jobs={job["name"]},
        include_unlisted=False,
    )
    assert differences == [current["name"]]
    assert messages[0].startswith("APPLIED ")
    assert any(call[0] == "patch" for call in session.calls)
    assert all("delete" not in call[0] for call in session.calls)


def test_check_reports_unlisted_job_without_deleting():
    manifest = reconcile.load_manifest()
    session = FakeSession()
    session.get = lambda url, **kwargs: Response(
        {"locations": [{"name": "projects/based-hardware-dev/locations/us-central1", "locationId": "us-central1"}]}
        if "/locations" in url and "/jobs" not in url
        else {"jobs": [{"name": "projects/based-hardware-dev/locations/us-central1/jobs/unlisted"}]}
    )
    differences, messages = reconcile.reconcile(
        session, manifest, "dev", "based-hardware-dev", apply=False, selected_jobs=set(), include_unlisted=True
    )
    assert differences == ["unlisted:us-central1/unlisted"]
    assert messages == [
        "UNLISTED projects/based-hardware-dev/locations/us-central1/jobs/unlisted: retained; no delete performed"
    ]


def test_owner_scheduler_checks_are_scoped_and_central_reconcile_supports_planned_job_selection():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    owner_checks = {
        ".github/workflows/gcp_day3_reengagement_email_job.yml": "--check --jobs \"$SCHEDULER_JOB\"",
        ".github/workflows/gcp_day3_reengagement_email_job_auto_dev.yml": "--check --jobs \"$SCHEDULER_JOB\"",
        ".github/workflows/gcp_frame_request_retention_job.yml": "--check --jobs \"$SCHEDULER_JOB\"",
        ".github/workflows/gcp_notifications_job.yml": "--check --jobs notifications-job-scheduler-trigger",
    }
    for relative_path, scoped_args in owner_checks.items():
        text = (root / relative_path).read_text(encoding="utf-8")
        assert scoped_args in text, relative_path
        scheduler_calls = [segment[:400] for segment in text.split("scheduler_reconcile.py")[1:]]
        check_commands = [command for command in scheduler_calls if "--check" in command]
        assert check_commands, relative_path
        assert all("--jobs" in command for command in check_commands), relative_path

    admin_workflow = (root / ".github/workflows/gcp_admin.yml").read_text(encoding="utf-8")
    assert "scheduler_reconcile.py" not in admin_workflow
    assert "omi-admin-stats-precompute" not in admin_workflow

    central_workflow = (root / ".github/workflows/gcp_scheduler_reconcile.yml").read_text(encoding="utf-8")
    assert "--apply" in central_workflow
    assert "--check" in central_workflow

    jobs_yaml = (root / "backend/deploy/scheduler/jobs.yaml").read_text(encoding="utf-8")
    admin_job = jobs_yaml.split("- name: omi-admin-stats-precompute", 1)[1].split("- name:", 1)[0]
    assert "owner: .github/workflows/gcp_scheduler_reconcile.yml" in admin_job

    central = (root / ".github/workflows/gcp_scheduler_reconcile.yml").read_text(encoding="utf-8")
    assert "Declared job names, space-separated. A pinned run requires exactly one." in central
    assert "Full commit SHA on main. Required for production reconcile." in central
    assert 'JOBS: ${{ github.event.inputs.jobs }}' in central
    assert "Production reconcile requires APPLY_PROD_SCHEDULER and a full source SHA." in central
    assert "Dispatch pinned runs from main with a full lowercase commit SHA." in central
    assert "A pinned run requires exactly one job name." in central
    assert "The source SHA must be on main at the dispatch commit." in central
    assert "SELECTED_JOBS=()" in central
    assert "JOB_ARGS=()" in central
    assert 'read -r -a SELECTED_JOBS <<< "$JOBS"' in central
    assert 'JOB_ARGS=(--jobs "${SELECTED_JOBS[@]}")' in central
    assert '--project "$PROJECT_ID" --apply "${JOB_ARGS[@]}"' in central
    assert '--project "$PROJECT_ID" --check "${JOB_ARGS[@]}"' in central


def test_scheduler_cli_parses_unfiltered_and_multiple_job_selections_without_io():
    prefix = ["--environment", "dev", "--project", "based-hardware-dev"]

    unfiltered = reconcile._parser().parse_args([*prefix, "--check"])
    assert unfiltered.jobs is None

    selected = reconcile._parser().parse_args(
        [*prefix, "--apply", "--jobs", "app-review-config-sweep-hourly", "dream-agent-sweep-hourly"]
    )
    assert selected.jobs == ["app-review-config-sweep-hourly", "dream-agent-sweep-hourly"]


def test_production_dispatch_of_development_only_job_is_rejected_before_auth(monkeypatch, capsys):
    def auth_must_not_run(*_args, **_kwargs):
        raise AssertionError("authentication ran before scheduler scope validation")

    monkeypatch.setattr(reconcile.subprocess, "run", auth_must_not_run)
    result = reconcile.main(
        [
            "--environment",
            "prod",
            "--project",
            "based-hardware",
            "--apply",
            "--jobs",
            "frame-request-retention-hourly",
            "--gcloud-auth",
        ]
    )

    assert result == 2
    assert "jobs are not declared for prod: frame-request-retention-hourly" in capsys.readouterr().err


def test_frame_retention_deploy_workflow_is_fixed_to_development():
    root = Path(__file__).resolve().parents[3]
    workflow_path = root / ".github/workflows/gcp_frame_request_retention_job.yml"
    workflow_text = workflow_path.read_text(encoding="utf-8")
    workflow = yaml.load(workflow_text, Loader=yaml.BaseLoader)
    runtime = yaml.safe_load((root / "backend/deploy/runtime_env.yaml").read_text(encoding="utf-8"))

    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert set(workflow["on"]["workflow_dispatch"]["inputs"]) == {"release_sha"}
    assert workflow["jobs"]["deploy"]["environment"] == "development"
    assert "workloadIdentityPools/omi-gha-deploy-dev/providers/github" in workflow_text
    assert "omi-ci-deployer-dev@based-hardware-dev.iam.gserviceaccount.com" in workflow_text
    assert "gcr.io/based-hardware-dev/" in workflow_text
    assert "omi-ci-deployer@based-hardware.iam.gserviceaccount.com" not in workflow_text
    assert "${{ vars.ENV }}" not in workflow_text
    assert "${{ vars.GCP_PROJECT_ID }}" not in workflow_text

    for environment, expected in (("dev", True), ("prod", False)):
        jobs = runtime["environments"][environment]["cloud_run"].get("jobs", {})
        assert ("frame-request-retention-job" in jobs) is expected


def test_notifications_cadence_covers_every_local_hour_boundary():
    manifest = reconcile.load_manifest()
    job = next(
        job for job in manifest['environments']['prod']['jobs'] if job['name'] == 'notifications-job-scheduler-trigger'
    )
    assert job['schedule'] == '*/15 * * * *'
    assert job['state'] == 'ENABLED'
    assert job.get('lifecycle') is None  # Existing managed resource, scoped by the owner workflow.
    assert job['owner'] == '.github/workflows/gcp_notifications_job.yml'
    assert job['target']['uri'].endswith('/jobs/notifications-job:run')
    assert job['retry']['max_retry'] == '0s'
    # Dedicated least-privilege invoker, never the project default compute account.
    assert (
        job['target']['oauth']['service_account']
        == 'notifications-job-scheduler@based-hardware.iam.gserviceaccount.com'
    )


def test_operator_gcloud_auth_is_explicit_and_never_prints_tokens(monkeypatch, capsys):
    import subprocess
    from google.auth.transport import requests as auth_requests

    seen = []
    monkeypatch.setattr(
        reconcile.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "private-token\n", "")
    )
    monkeypatch.setattr(
        auth_requests, "AuthorizedSession", lambda credentials: seen.append(credentials.token) or object()
    )
    monkeypatch.setattr(reconcile, "reconcile", lambda *a, **k: ([], ["MATCH messaging-maintenance-hourly"]))
    assert (
        reconcile.main(
            [
                "--gcloud-auth",
                "--environment",
                "prod",
                "--project",
                "based-hardware",
                "--check",
                "--jobs",
                "messaging-maintenance-hourly",
            ]
        )
        == 0
    )
    assert seen == ["private-token"] and "private-token" not in capsys.readouterr().out


def test_prod_declares_no_planned_jobs_so_the_drift_check_sees_every_missing_job():
    # A planned job that is not deployed reports PLANNED, not a difference, so a
    # planned prod declaration would hide a missing job from the daily drift check.
    for job in reconcile.load_manifest()["environments"]["prod"]["jobs"]:
        assert job.get("lifecycle") is None, job["name"]


@pytest.mark.parametrize("retry_count", [True, -1, 6, "1", 1.0])
def test_manifest_rejects_invalid_retry_count_before_io(tmp_path, retry_count):
    manifest = copy.deepcopy(reconcile.load_manifest())
    manifest["environments"]["prod"]["jobs"][0]["retry"]["retry_count"] = retry_count
    path = tmp_path / "jobs.yaml"
    path.write_text(yaml.safe_dump(manifest))
    with pytest.raises(reconcile.ReconcileError, match="retry_count must be an integer from 0 to 5"):
        reconcile.load_manifest(path)


@pytest.mark.parametrize("retry_count, expected", [(None, None), (0, None), (1, 1), (5, 5)])
def test_retry_count_is_sent_only_when_nonzero_to_match_the_live_resource(retry_count, expected):
    prod = reconcile.load_manifest()["environments"]["prod"]
    job = copy.deepcopy(next(item for item in prod["jobs"] if item["name"] == "messaging-maintenance-hourly"))
    if retry_count is not None:
        job["retry"]["retry_count"] = retry_count
    retry = reconcile.desired_resource(FakeSession(), prod["project"], job)["retryConfig"]
    assert retry.get("retryCount") == expected


class InventorySession(FakeSession):
    """A whole-project Scheduler inventory keyed by resource name."""

    def get(self, url, **kwargs):
        self.calls.append(("get", url, kwargs))
        if ":access" in url:
            return Response({"payload": {"data": base64.b64encode(b"never-print-me").decode()}})
        if url.endswith("/locations"):
            return Response({"locations": [{"locationId": "us-central1"}]})
        if url.endswith("/jobs"):
            return Response({"jobs": list(self.current.values())})
        name = url.split("/v1/", 1)[1]
        return Response(self.current.get(name), 200 if name in self.current else 404)


def test_full_prod_check_matches_a_deployed_inventory_in_both_directions():
    manifest = reconcile.load_manifest()
    prod = manifest["environments"]["prod"]
    session = InventorySession({})
    for job in prod["jobs"]:
        name = reconcile._job_resource(prod["project"], job)
        session.current[name] = {
            "name": name,
            "state": job["state"],
            **reconcile.desired_resource(session, prod["project"], job),
        }
    differences, messages = reconcile.reconcile(session, manifest, "prod", "based-hardware", apply=False)
    assert differences == [] and all(message.startswith("MATCH ") for message in messages)

    # A deployed job missing from the manifest and a declared job missing from prod both fail the check.
    extra = "projects/based-hardware/locations/us-central1/jobs/undeclared-live-job"
    session.current[extra] = {"name": extra, "state": "ENABLED"}
    removed = reconcile._job_resource(prod["project"], prod["jobs"][0])
    del session.current[removed]
    differences, _ = reconcile.reconcile(session, manifest, "prod", "based-hardware", apply=False)
    assert sorted(differences) == sorted([removed, "unlisted:us-central1/undeclared-live-job"])


def test_scheduled_drift_check_is_read_only_and_cannot_reach_the_apply_job():
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[3] / ".github/workflows/gcp_scheduler_reconcile.yml").read_text()
    )
    triggers = workflow[True]  # PyYAML parses the bare `on` key as boolean True.
    assert [entry["cron"] for entry in triggers["schedule"]] == ["47 15 * * *"]
    jobs = workflow["jobs"]
    assert jobs["reconcile"]["if"] == "github.event_name == 'workflow_dispatch'"
    drift = jobs["drift-check"]
    assert drift["if"] == "github.event_name == 'schedule'"
    assert drift["environment"] == "cron"
    script = "\n".join(step.get("run", "") for step in drift["steps"])
    assert "scheduler_reconcile.py" in script and "--check" in script
    assert "--apply" not in script and "--jobs" not in script
    assert "--environment prod --project based-hardware" in script
    assert 'exit "$status"' in script
