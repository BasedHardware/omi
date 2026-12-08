from __future__ import annotations

import base64
import copy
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


def test_dream_sweep_targets_backfill_with_its_sync_oidc_audience():
    jobs = reconcile.load_manifest()['environments']['prod']['jobs']
    dream = next(job for job in jobs if job['name'] == 'dream-agent-sweep-hourly')
    target = dream['target']
    assert target['uri'].split('/')[2].startswith('backend-sync-backfill-')
    assert target['uri'] == target['oidc']['audience'].removesuffix('/v2/sync-jobs/run') + '/v2/dream-agent/sweep'
    assert dream['schedule'] == '0,30 * * * *' and dream['attempt_deadline'] == '1740s'
    cap_hold = next(job for job in jobs if job['name'] == 'cap-hold-durable-redrive')
    assert cap_hold['target']['uri'].split('/')[2].startswith('backend-sync-')
    assert not cap_hold['target']['uri'].split('/')[2].startswith('backend-sync-backfill-')


def test_privacy_scrub_uses_existing_backfill_invoker_and_is_opt_in_for_reconcile():
    jobs = {job['name']: job for job in reconcile.load_manifest()['environments']['prod']['jobs']}
    scrub = jobs['recurring-voice-privacy-scrub']
    target = scrub['target']
    assert target['oidc'] == jobs['dream-agent-sweep-hourly']['target']['oidc']
    assert target['uri'] == target['oidc']['audience'].removesuffix('/v2/sync-jobs/run') + (
        '/v1/users/recurring-voice-privacy/sweep'
    )
    assert scrub['lifecycle'] == 'planned'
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
    assert set(prod_jobs) == {
        "batch-stock-census",
        "batch-stock-census-ages",
        "cap-hold-durable-redrive",
        "app-review-config-sweep-hourly",
        "candidate-integration-sweep",
        "conversations-v3-legacy-users",
        "conversations-v3-sweep",
        "dream-agent-canary-half-hourly",
        "dream-agent-sweep-hourly",
        "day3-reengagement-email-daily",
        "enrichment-maintenance",
        "error-class-alerts-sweep",
        "finops-unit-cost-daily",
        "frame-request-retention-hourly",
        "messaging-maintenance-hourly",
        "new-owner-offer-last-call-hourly",
        "notifications-job-scheduler-trigger",
        "recurring-voice-privacy-scrub",
        "omi-admin-stats-precompute",
        "omi-admin-wall-warm",
        "omi-tv-rollup-daily",
        "summary-auto-retry-sweep",
    }
    # C4: prod is active (Plan C prod activation; it also sweeps the provider-stt outbox); dev stays planned.
    assert dev_jobs["enrichment-maintenance"]["lifecycle"] == "planned"
    assert "lifecycle" not in prod_jobs["enrichment-maintenance"]
    assert prod_jobs["enrichment-maintenance"]["state"] == "ENABLED"
    assert "lifecycle" not in prod_jobs["app-review-config-sweep-hourly"]
    assert prod_jobs["app-review-config-sweep-hourly"]["state"] == "ENABLED"
    assert dev_jobs["enrichment-maintenance"]["state"] == "PAUSED"  # dev shares prod Firestore
    assert dev_jobs["error-class-alerts-sweep"]["state"] == "PAUSED"  # logging.read not granted in dev
    rollup = prod_jobs["omi-tv-rollup-daily"]
    assert rollup["lifecycle"] == "planned"
    assert rollup["state"] == "PAUSED"
    assert rollup["target"]["oauth"]["service_account"] == (
        "finops-unit-cost-scheduler@based-hardware.iam.gserviceaccount.com"
    )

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
    for env_jobs, project in ((dev_jobs, "based-hardware-dev"), (prod_jobs, "based-hardware")):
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
