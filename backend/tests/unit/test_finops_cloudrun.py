"""Tests for the Cloud Run finops producer path (FINOPS_AUTH=cloudrun).

Covers the identity boundary (cloudrun.py), the auth-mode switch in the pipeline
modules, the bq_stub translation layer, and the scheduler provisioning contract.
The laptop path (FINOPS_AUTH unset / gcpauth) must be untouched: the existing
test_finops_unit_cost.py suite keeps passing alongside these.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest
import yaml

_FINOPS = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "finops"
_BACKEND = pathlib.Path(__file__).resolve().parents[2]


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def cloudrun(monkeypatch):
    monkeypatch.setenv("FINOPS_AUTH", "cloudrun")
    return _load("finops_cloudrun", _FINOPS / "cloudrun.py")


# ---------------------------------------------------------------- identity


def test_runtime_identity_fails_closed_without_adc(monkeypatch):
    """No usable ADC (or a non-SA ADC) must exit non-zero, never fall through."""
    monkeypatch.setenv("FINOPS_AUTH", "cloudrun")
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    # mask any ambient gcloud ADC so the failure path is deterministic
    import types

    import google

    mod = types.ModuleType("google.auth")

    def _raise(scopes=None):
        import google.auth.exceptions as exc

        raise exc.DefaultCredentialsError("no ADC")

    mod.default = _raise
    monkeypatch.setattr(google, "auth", mod, raising=False)
    monkeypatch.setitem(sys.modules, "google.auth", mod)
    cr = _load("finops_cloudrun_noadc", _FINOPS / "cloudrun.py")
    with pytest.raises(SystemExit, match="no Application Default Credentials"):
        cr.runtime_identity()


def _fake_google_auth(monkeypatch, email: str) -> None:
    import types

    import google

    class FakeCreds:
        service_account_email = email

    mod = types.ModuleType("google.auth")
    mod.default = lambda scopes=None: (FakeCreds(), "based-hardware")
    monkeypatch.setattr(google, "auth", mod, raising=False)
    monkeypatch.setitem(sys.modules, "google.auth", mod)


def test_assert_runtime_identity_refuses_a_different_sa(monkeypatch, cloudrun):
    _fake_google_auth(monkeypatch, "someone-else@based-hardware.iam.gserviceaccount.com")
    with pytest.raises(SystemExit, match="runtime SA is"):
        cloudrun.assert_runtime_identity()


def test_expected_writer_sa_override(monkeypatch, cloudrun):
    monkeypatch.setenv("FINOPS_WRITER_SA", "replacement-sa@based-hardware.iam.gserviceaccount.com")
    assert cloudrun.expected_writer_sa() == "replacement-sa@based-hardware.iam.gserviceaccount.com"


def test_assert_runtime_identity_accepts_expected_sa(monkeypatch, cloudrun):
    _fake_google_auth(monkeypatch, cloudrun.WRITER_SA_DEFAULT)
    assert cloudrun.assert_runtime_identity() == cloudrun.WRITER_SA_DEFAULT


# ---------------------------------------------------------------- secrets


def test_secret_reads_mounted_file_never_home_paths(cloudrun, tmp_path, monkeypatch):
    secdir = tmp_path / "secrets"
    secdir.mkdir()
    (secdir / "STRIPE_READ_API_KEY").write_text("  sk-test-value  \n")
    monkeypatch.setenv("FINOPS_SECRETS_DIR", str(secdir))
    assert cloudrun.secret("stripe") == "sk-test-value"


def test_secret_missing_file_is_an_error_naming_the_mount(cloudrun, tmp_path, monkeypatch):
    monkeypatch.setenv("FINOPS_SECRETS_DIR", str(tmp_path / "absent"))
    with pytest.raises(SystemExit, match="FINOPS_SECRETS_DIR"):
        cloudrun.secret("stripe")


def test_secret_rejects_unknown_name(cloudrun, tmp_path, monkeypatch):
    monkeypatch.setenv("FINOPS_SECRETS_DIR", str(tmp_path))
    with pytest.raises(SystemExit, match="unknown finops secret name"):
        cloudrun.secret("not_a_secret")


def test_secret_files_never_reference_hermes_paths(cloudrun):
    assert all("/" not in str(v) for v in cloudrun.SECRET_FILES.values())
    assert str(cloudrun.secrets_dir()).startswith("/run")


_WORKFLOW = pathlib.Path(__file__).resolve().parents[3] / ".github" / "workflows" / "gcp_finops_unit_cost_job.yml"


def test_deploy_workflow_mounts_the_read_only_stripe_key(cloudrun):
    """The job's Stripe access is the restricted STRIPE_READ_API_KEY mount, never
    the full STRIPE_API_KEY, and the mount name matches cloudrun.SECRET_FILES."""
    text = _WORKFLOW.read_text()
    name = cloudrun.SECRET_FILES["stripe"]
    assert name == "STRIPE_READ_API_KEY"
    assert f"/run/secrets/finops/{name}/{name}={name}:latest" in text
    mount_lines = [
        line
        for line in text.splitlines()
        if "run/secrets/finops/" in line and ("secrets=" in line or "secrets+=" in line)
    ]
    assert mount_lines, "expected finops secret mount lines in the deploy step"
    for line in mount_lines:
        assert "STRIPE_API_KEY" not in line.replace("STRIPE_READ_API_KEY", ""), (
            "full-key Stripe mount must not return: %s" % line.strip()
        )


def test_deploy_workflow_stripe_mount_cannot_fail_a_dev_deploy(cloudrun):
    """The read-key mount is required only in prod; a development deploy adds it
    just when the secret resource exists in the target project, so an
    unprovisioned dev project cannot fail the job deploy during secret
    resolution (Luna r2 P2)."""
    lines = _WORKFLOW.read_text().splitlines()
    gate = next((i for i, l in enumerate(lines) if '"$DEPLOY_ENVIRONMENT" == "prod"' in l), None)
    assert gate is not None, "expected an environment == prod gate around the Stripe mount"
    mount = next(
        (i for i, l in enumerate(lines) if "secrets+=" in l and "STRIPE_READ_API_KEY=STRIPE_READ_API_KEY" in l), None
    )
    assert mount is not None and gate < mount, "the Stripe mount line must sit inside the prod gate"
    branch = next((i for i, l in enumerate(lines[gate:], start=gate) if l.strip() == "else"), None)
    assert branch is not None and mount < branch, "the prod gate must have an else branch after the mount"
    existence = next(
        (i for i, l in enumerate(lines[gate:mount], start=gate) if "gcloud secrets describe STRIPE_READ_API_KEY" in l),
        None,
    )
    assert existence is not None, "the dev path must check the secret resource exists before mounting"


# ---------------------------------------------------------------- auth-mode switch


def test_run_unit_cost_defaults_to_local_auth(monkeypatch):
    monkeypatch.delenv("FINOPS_AUTH", raising=False)
    mod = _load("finops_ruc_local", _FINOPS / "run_unit_cost.py")
    assert mod.AUTH_MODE == "local"
    assert mod.gcpauth.__name__ == "gcpauth"


def test_fs_uses_cloudrun_token_module_when_env_set(monkeypatch):
    monkeypatch.setenv("FINOPS_AUTH", "cloudrun")
    fs = _load("finops_fs_cloudrun", _FINOPS / "fs.py")
    assert fs.TOKEN is not None
    assert fs.PROJECT == "based-hardware"


def test_load_bigquery_cloudrun_binds_writer_to_runtime_identity(monkeypatch):
    monkeypatch.setenv("FINOPS_AUTH", "cloudrun")
    mod = _load("finops_lb_cloudrun", _FINOPS / "load_bigquery.py")
    assert mod.AUTH_MODE == "cloudrun"
    assert callable(mod.assert_writer_identity)


def test_pull_gcp_cloudrun_routes_bq_through_stub(monkeypatch):
    monkeypatch.setenv("FINOPS_AUTH", "cloudrun")
    mod = _load("finops_pg_cloudrun", _FINOPS / "pull_gcp.py")
    assert mod.AUTH_MODE == "cloudrun"
    assert mod.READONLY_ENV is None


# ---------------------------------------------------------------- bq stub


def test_bq_stub_refuses_unknown_command():
    p = subprocess.run(
        [sys.executable, str(_FINOPS / "bq_stub.py"), "extract", "x", "y"],
        capture_output=True,
        text=True,
        input="",
    )
    assert p.returncode != 0
    assert "does not implement" in p.stderr


def test_bq_stub_query_requires_stdin_sql():
    p = subprocess.run(
        [sys.executable, str(_FINOPS / "bq_stub.py"), "query", "--format=json"],
        capture_output=True,
        text=True,
        input="",
    )
    assert p.returncode != 0
    assert "requires SQL" in p.stderr


# ---------------------------------------------------------------- scheduler contract


def test_scheduler_args_carry_expected_schedule_and_target():
    prov = _load("finops_prov_sched", _BACKEND / "scripts" / "provision_finops_unit_cost_scheduler.py")
    args = prov.scheduler_http_args(
        "create",
        project="based-hardware",
        region="us-central1",
        scheduler_job="finops-unit-cost-daily",
        cloud_run_job="finops-unit-cost-job",
        service_account="finops-unit-cost-scheduler@based-hardware.iam.gserviceaccount.com",
    )
    assert "--schedule=30 10 * * *" in args
    assert "--time-zone=America/New_York" in args
    assert (
        "--uri=https://run.googleapis.com/v2/projects/based-hardware/locations/us-central1/jobs/finops-unit-cost-job:run"
        in args
    )
    assert "--http-method=POST" in args


def test_scheduler_args_reject_a_foreign_job_name():
    prov = _load("finops_prov_sched2", _BACKEND / "scripts" / "provision_finops_unit_cost_scheduler.py")
    with pytest.raises(ValueError, match="does not match"):
        prov.scheduler_http_args(
            "create",
            project="based-hardware",
            region="us-central1",
            scheduler_job="some-other-job",
            cloud_run_job="finops-unit-cost-job",
            service_account="finops-unit-cost-scheduler@based-hardware.iam.gserviceaccount.com",
        )


# ---------------------------------------------------------------- overlap lease


@pytest.fixture()
def retry_entry(monkeypatch):
    from unittest.mock import Mock

    entry = _load("finops_entry_retry", _FINOPS / "cloudrun_entry.py")
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "daily-abc")
    monkeypatch.setenv("CLOUD_RUN_TASK_INDEX", "0")
    monkeypatch.setenv("CLOUD_RUN_TASK_ATTEMPT", "0")
    monkeypatch.setattr(entry.cloudrun, "runtime_identity", lambda: "writer")
    blob = Mock(generation=41, updated=dt.datetime.now(dt.timezone.utc))
    monkeypatch.setattr(entry, "lease_blob", lambda date: blob)
    bucket = Mock()
    bucket.get_blob.return_value = None
    monkeypatch.setattr(entry.bq_stub, "_lock_bucket", lambda: bucket)
    monkeypatch.setattr(entry, "load_present_days", lambda start, end: set())
    monkeypatch.setattr(entry, "subprocess_run", Mock(return_value=0))

    # First attempt dies after create. Retry loses create-if-absent.
    assert entry.acquire_lease("2026-12-26") == 41
    blob.download_as_text.return_value = blob.upload_from_string.call_args.args[0]
    blob.upload_from_string.reset_mock()
    blob.upload_from_string.side_effect = [Exception("412"), None]
    monkeypatch.setenv("CLOUD_RUN_TASK_ATTEMPT", "1")
    return entry, blob


def test_retry_reclaims_only_the_generation_it_read(retry_entry):
    entry, blob = retry_entry
    assert entry.run_one("2026-12-26") == 0
    blob.download_as_text.assert_called_once_with(if_generation_match=41)
    write = blob.upload_from_string.call_args
    assert write.kwargs == {"if_generation_match": 41}
    assert json.loads(write.args[0])["task_attempt"] == ["daily-abc", "0", 1]
    entry.subprocess_run.assert_called_once_with("2026-12-26", lease="2026-12-26.41")
    blob.delete.assert_not_called()


@pytest.mark.parametrize("owner", [None, ["daily-xyz", "0", 0], ["daily-abc", "1", 0], ["daily-abc", "0", 1]])
def test_retry_respects_other_or_unknown_owners(retry_entry, owner):
    entry, blob = retry_entry
    blob.download_as_text.return_value = json.dumps({"task_attempt": owner})
    assert entry.run_one("2026-12-26") == 1
    assert blob.upload_from_string.call_count == 1
    entry.subprocess_run.assert_not_called()
    blob.delete.assert_not_called()


def test_retry_losing_generation_race_never_runs_or_deletes(retry_entry):
    entry, blob = retry_entry
    blob.upload_from_string.side_effect = Exception("412")
    assert entry.run_one("2026-12-26") == 1
    assert blob.upload_from_string.call_count == 2
    entry.subprocess_run.assert_not_called()
    blob.delete.assert_not_called()


def test_retry_skips_completed_date_before_reclaim(retry_entry, monkeypatch):
    entry, blob = retry_entry
    monkeypatch.setattr(entry, "load_present_days", lambda start, end: {start})
    assert entry.run_one("2026-12-26") == 0
    blob.download_as_text.assert_not_called()
    entry.subprocess_run.assert_not_called()


def test_child_timeout_releases_only_owned_generation(retry_entry):
    entry, blob = retry_entry
    blob.upload_from_string.side_effect = None
    entry.subprocess_run.side_effect = subprocess.TimeoutExpired("producer", 3600)
    with pytest.raises(subprocess.TimeoutExpired):
        entry.run_one("2026-12-26")
    blob.delete.assert_called_once_with(if_generation_match=41)


@pytest.fixture()
def remote_job(retry_entry, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    entry, blob = retry_entry
    stub = entry.bq_stub
    bucket = stub._lock_bucket()
    marker = bucket.blob.return_value
    marker.generation = 87
    marker.download_as_text.return_value = "finops_stub_" + "a" * 32
    bucket.get_blob.return_value = marker
    client = Mock()
    bigquery = SimpleNamespace(Client=lambda **kw: client, QueryJobConfig=SimpleNamespace)
    monkeypatch.setitem(sys.modules, "google.cloud", SimpleNamespace(bigquery=bigquery))
    monkeypatch.setattr(stub, "time", SimpleNamespace(sleep=lambda seconds: None))
    blob.upload_from_string.side_effect = None
    return entry, blob, marker, client


def test_interrupted_submission_preserves_preallocated_job_id(remote_job, monkeypatch):
    from io import StringIO

    entry, _, marker, client = remote_job
    stub = entry.bq_stub
    monkeypatch.setattr(stub, "client", lambda: client)
    monkeypatch.setenv("FINOPS_LOADER_LEASE", "2026-12-26.41")
    monkeypatch.setattr(sys, "stdin", StringIO("COMMIT TRANSACTION;"))

    def submit(sql, *, job_config, job_id, location):
        marker.upload_from_string.assert_called_once_with(job_id, if_generation_match=0)
        assert location == "US"
        raise TimeoutError("lost submission response")

    client.query.side_effect = submit
    with pytest.raises(TimeoutError):
        stub.cmd_query({"format": "none"})
    marker.delete.assert_not_called()


@pytest.mark.parametrize("timeout", [True, False])
def test_release_waits_for_remote_terminal_state(remote_job, timeout):
    from unittest.mock import Mock

    entry, blob, marker, client = remote_job
    entry.subprocess_run.return_value = 7
    if timeout:
        entry.subprocess_run.side_effect = subprocess.TimeoutExpired("producer", 3600)

    def states(*args, **kwargs):
        blob.delete.assert_not_called()
        marker.delete.assert_not_called()
        return Mock(state=next(sequence))

    sequence = iter(["RUNNING", "RUNNING", "DONE"])
    client.get_job.side_effect = states
    if timeout:
        with pytest.raises(subprocess.TimeoutExpired):
            entry.run_one("2026-12-26")
    else:
        assert entry.run_one("2026-12-26") == 7
    entry.bq_stub._lock_bucket().get_blob.assert_called_once_with("locks/unit-cost/2026-12-26.41.pending")
    client.cancel_job.assert_called_once_with("finops_stub_" + "a" * 32, location="US", retry=None, timeout=10)
    assert client.get_job.call_count == 3
    marker.delete.assert_called_once_with(if_generation_match=87)
    blob.delete.assert_called_once_with(if_generation_match=41)


@pytest.mark.parametrize("timeout", [True, False], ids=["timeout", "nonzero"])
def test_book_failure_drains_remote_job_before_return(remote_job, monkeypatch, timeout):
    from unittest.mock import Mock, call

    _, _, marker, client = remote_job
    entry = _load("finops_entry_book_remote", _FINOPS / "cloudrun_entry.py")
    stub = entry.bq_stub
    bucket = stub._lock_bucket()
    bucket.get_blob.side_effect = [None, marker]
    client.get_job.side_effect = [Mock(state=state) for state in ("RUNNING", "RUNNING", "DONE")]

    def produce(argv, env):
        assert "--book-only" in argv
        assert env["FINOPS_PRODUCER_LEASE"] == "book-2026-12-26"
        monkeypatch.setenv("FINOPS_LOADER_LEASE", env["FINOPS_PRODUCER_LEASE"])
        monkeypatch.setenv("FINOPS_BOOK_OWNER", env["FINOPS_BOOK_OWNER"])
        with pytest.raises(TimeoutError):
            with stub.loader_job() as options:
                marker.upload_from_string.assert_called_once_with(options["job_id"], if_generation_match=0)
                marker.download_as_text.return_value = options["job_id"]
                raise TimeoutError("interrupted loader")
        if timeout:
            raise subprocess.TimeoutExpired(argv, 3600)
        return subprocess.CompletedProcess(argv, 7, "", "")

    monkeypatch.setattr(entry, "_run_producer", produce)
    if timeout:
        with pytest.raises(subprocess.TimeoutExpired):
            entry.snapshot_book("2026-12-26")
    else:
        entry.snapshot_book("2026-12-26")
    path = "locks/unit-cost/book-2026-12-26.pending"
    bucket.blob.assert_called_once_with(path)
    assert bucket.get_blob.call_args_list == [call(path), call(path)]
    client.cancel_job.assert_called_once_with(
        marker.download_as_text.return_value, location="US", retry=None, timeout=10
    )
    assert client.get_job.call_count == 3
    marker.delete.assert_called_once_with(if_generation_match=87)


def test_losing_book_snapshot_cannot_cancel_another_writer(remote_job):
    entry, _, marker, client = remote_job
    marker.metadata = {"owner": "winner"}
    assert not entry.bq_stub.drain_loader("book-2026-12-26", owner="loser")
    client.cancel_job.assert_not_called()
    marker.delete.assert_not_called()


def test_unconfirmed_book_job_blocks_snapshot_and_full_retry(remote_job, monkeypatch):
    from unittest.mock import Mock

    _, _, marker, client = remote_job
    entry = _load("finops_entry_book_remote", _FINOPS / "cloudrun_entry.py")

    def fail(argv, env):
        marker.metadata = {"owner": env["FINOPS_BOOK_OWNER"]}
        return subprocess.CompletedProcess(argv, 7, "", "")

    producer = Mock(side_effect=fail)
    monkeypatch.setattr(entry, "_run_producer", producer)
    entry.bq_stub._lock_bucket().get_blob.side_effect = [None, marker, marker, marker]
    client.get_job.return_value.state = "RUNNING"
    with pytest.raises(RuntimeError, match="still active"):
        entry.snapshot_book("2026-12-26")
    with pytest.raises(RuntimeError, match="still active"):
        entry.snapshot_book("2026-12-26")
    assert entry.subprocess_run("2026-12-26", lease="2026-12-26.41") == 1
    producer.assert_called_once()
    client.cancel_job.assert_called_once()
    marker.delete.assert_not_called()


@pytest.mark.parametrize("lookup_error", [True, False])
def test_unconfirmed_remote_job_blocks_release_retry_and_stale_takeover(remote_job, lookup_error):
    entry, blob, marker, client = remote_job
    if lookup_error:
        client.get_job.side_effect = TimeoutError("unverified")
    else:
        client.get_job.return_value.state = "RUNNING"
    entry.release_lease("2026-12-26", 41)
    assert entry.reclaim_previous_attempt("2026-12-26") is None
    blob.updated -= dt.timedelta(hours=7)
    assert entry.takeover_if_stale("2026-12-26") is None
    marker.delete.assert_not_called()
    blob.delete.assert_not_called()
    blob.upload_from_string.assert_not_called()


@pytest.mark.skipif(os.name != "posix", reason="Cloud Run uses POSIX process groups")
@pytest.mark.parametrize("timeout", [True, False], ids=["timeout", "nonzero"])
def test_failed_producer_reaps_loader_before_lease_release(monkeypatch, tmp_path, timeout):
    entry = _load("finops_entry_group", _FINOPS / "cloudrun_entry.py")
    monkeypatch.setattr(entry, "HERE", tmp_path)
    monkeypatch.setattr(entry, "PRODUCER_TIMEOUT", 2)
    monkeypatch.setattr(entry.bq_stub, "drain_loader", lambda *args, **kwargs: True)
    monkeypatch.setattr(entry, "acquire_lease", lambda date: 41)
    script = """
import os, pathlib, subprocess, sys, time
assert os.environ["FINOPS_PRODUCER_LEASE"] == "2026-12-26.41"
loader = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
pathlib.Path(__file__).with_name("pids").write_text(f"{os.getpid()} {loader.pid}")
"""
    (tmp_path / "run_unit_cost.py").write_text(script + ("time.sleep(15)" if timeout else "sys.exit(7)"))
    released = []

    def release(date, generation):
        leader, loader = map(int, (tmp_path / "pids").read_text().split())
        with pytest.raises(ProcessLookupError):
            os.killpg(leader, 0)
        with pytest.raises(ProcessLookupError):
            os.kill(loader, 0)
        released.append((date, generation))

    monkeypatch.setattr(entry, "release_lease", release)
    if timeout:
        with pytest.raises(subprocess.TimeoutExpired):
            entry.run_one("2026-12-26")
    else:
        assert entry.run_one("2026-12-26") == 7
    assert released == [("2026-12-26", 41)]


def test_cloudrun_entry_exposes_identity_and_help_subcommands():
    p = subprocess.run(
        [sys.executable, str(_FINOPS / "cloudrun_entry.py"), "--help"],
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0
    assert "overlap" in p.stdout


def test_cloudrun_entry_identity_fails_closed_without_adc(monkeypatch):
    """Entry subcommand must exit non-zero whenever the runtime identity cannot be proven."""
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setenv("FINOPS_AUTH", "cloudrun")
    # mask ambient gcloud ADC for a deterministic no-ADC environment
    env = {k: v for k, v in os.environ.items() if k != "GOOGLE_APPLICATION_CREDENTIALS"}
    env["FINOPS_ADC_MASK_DIR"] = "1"
    # run with a scrubbed CLOUDSDK_CONFIG so ~/.config/gcloud ADC is invisible
    env["CLOUDSDK_CONFIG"] = "/nonexistent-gcloud-config"
    p = subprocess.run(
        [sys.executable, str(_FINOPS / "cloudrun_entry.py"), "identity"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p.returncode != 0
    assert "no Application Default Credentials" in p.stderr


# ---------------------------------------------------------------- no secrets in git


def test_no_secret_values_checked_in():
    """The producer sources must reference secret FILE NAMES only, never values."""
    forbidden = [
        "sk-ant-",
        "sk-proj-",
        "STRIPE_API_KEY=sk",
        "xoxb-",
        "pha_",
    ]
    for path in _FINOPS.rglob("*.py"):
        if "vendor" in path.parts:
            continue  # vendored upstream admin scripts contain prefix-validation literals
        text = path.read_text(errors="ignore")
        for needle in forbidden:
            assert needle not in text, "%s contains %r" % (path.name, needle)


def test_secret_supports_per_secret_volume_layout(cloudrun, tmp_path, monkeypatch):
    """Cloud Run mounts each secret as <prefix>/<SECRET_NAME>/<file>; both layouts work."""
    d = tmp_path / "secrets" / "STRIPE_READ_API_KEY"  # dir = Secret Manager resource name
    d.mkdir(parents=True)
    val = "sk-" + "test" + "-value"
    (d / "STRIPE_READ_API_KEY").write_text(val + "\n")
    monkeypatch.setenv("FINOPS_SECRETS_DIR", str(tmp_path / "secrets"))
    assert cloudrun.secret("stripe") == val


def test_gap_fill_includes_the_known_hole_and_caps():
    entry = _load("finops_entry_gap", _FINOPS / "cloudrun_entry.py")
    today = dt.date(2026, 10, 6)
    present = {
        (dt.date(2026, 9, 22) + dt.timedelta(days=i)).isoformat()
        for i in range(14)
        if (dt.date(2026, 9, 22) + dt.timedelta(days=i)).isoformat() != "2026-09-27"
    }
    extras, skipped = entry.gap_fill_dates(today, present)
    assert "2026-09-27" in extras
    assert entry.settlement_frontier(today).isoformat() not in extras
    assert extras == sorted(extras)
    many_missing = set()
    extras, skipped = entry.gap_fill_dates(today, many_missing, cap=3)
    assert len(extras) == 3
    assert skipped
    assert extras[0] < extras[-1]


def test_explicit_date_refuses_unsettled_and_accepts_the_hole():
    entry = _load("finops_entry_date", _FINOPS / "cloudrun_entry.py")
    today = dt.date(2026, 10, 6)
    present = {
        (dt.date(2026, 9, 22) + dt.timedelta(days=i)).isoformat()
        for i in range(12)
        if (dt.date(2026, 9, 22) + dt.timedelta(days=i)).isoformat() != "2026-09-27"
    }
    assert entry.parse_explicit_date("2026-09-27", today) == "2026-09-27"
    with pytest.raises(SystemExit, match="not settled"):
        entry.parse_explicit_date("2026-10-05", today)
    with pytest.raises(SystemExit, match="YYYY-MM-DD"):
        entry.parse_explicit_date("09-27", today)
    assert entry.dates_for_run(today, present, "") == ["2026-09-27", "2026-10-04"]
    assert entry.dates_for_run(today, None, "") == ["2026-10-04"]
    assert entry.dates_for_run(today, set(), "2026-09-27") == ["2026-09-27"]


def _entry_main(monkeypatch, name, env, book_rc=0, run_rc=0):
    entry = _load(name, _FINOPS / "cloudrun_entry.py")
    for k in ("FINOPS_DATE", "FINOPS_BACKFILL_FROM", "FINOPS_SPEND_BACKFILL_FROM"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    calls = []
    monkeypatch.setattr(entry.cloudrun, "assert_runtime_identity", lambda: "sa")
    monkeypatch.setattr(entry, "ensure_config", lambda: None)
    monkeypatch.setattr(entry, "load_present_days", lambda start, end: None)
    monkeypatch.setattr(entry, "run_one", lambda date: calls.append(("run", date)) or run_rc)

    def sub(date, backfill_from="", spend_only=False, book_only=False, lease=""):
        assert lease == f"book-{date}"
        calls.append(("book" if book_only else "sub", date))
        return book_rc

    monkeypatch.setattr(entry, "subprocess_run", sub)
    return entry.main(), calls


def test_daily_run_writes_the_plan_book_before_the_heavy_dates(monkeypatch):
    frontier = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=2)).isoformat()
    rc, calls = _entry_main(monkeypatch, "finops_entry_book", {}, run_rc=1)
    # The book lands first, so the failed full run still leaves today's snapshot.
    assert calls == [("book", frontier), ("run", frontier)]
    assert rc == 1


def test_a_failed_book_step_only_warns(monkeypatch, capsys):
    frontier = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=2)).isoformat()
    rc, calls = _entry_main(monkeypatch, "finops_entry_book_fail", {}, book_rc=1)
    assert calls == [("book", frontier), ("run", frontier)]
    assert rc == 0
    assert "plan book snapshot failed" in capsys.readouterr().err


def test_explicit_reruns_take_no_book_snapshot(monkeypatch):
    rc, calls = _entry_main(monkeypatch, "finops_entry_book_explicit", {"FINOPS_DATE": "2026-11-20"})
    assert calls == [("run", "2026-11-20")]
    assert rc == 0


def test_a_failed_execution_has_a_declared_alert():
    alert = json.loads((_BACKEND / "deploy/monitoring/finops-unit-cost-job-failed.alert.json").read_text())
    [condition] = alert["conditions"]
    threshold = condition["conditionThreshold"]
    # The job's own name, the completed-execution metric, every non-success result, on the first one.
    assert 'resource.labels.job_name="finops-unit-cost-job"' in threshold["filter"]
    assert 'metric.type="run.googleapis.com/job/completed_execution_count"' in threshold["filter"]
    assert 'metric.labels.result!="succeeded"' in threshold["filter"]
    assert (threshold["comparison"], threshold["thresholdValue"], threshold["duration"]) == ("COMPARISON_GT", 0, "0s")
    assert alert["enabled"] and alert["notificationChannels"] == []  # bound at apply time
    workflow = (_BACKEND.parent / ".github/workflows/gcp_finops_unit_cost_job.yml").read_text()
    assert "finops-unit-cost-job" in workflow  # the job name the alert keys on


def test_pull_log_tail_is_what_cloud_logging_will_see(tmp_path, monkeypatch):
    monkeypatch.delenv("FINOPS_AUTH", raising=False)
    mod = _load("finops_ruc_tail", _FINOPS / "run_unit_cost.py")
    log = tmp_path / "pull.log"
    log.write_text("provider pull failed: openai_admin.py\nHTTP 401\n")
    assert "HTTP 401" in mod.pull_log_tail(log)
    assert mod.pull_log_tail(tmp_path / "missing.log") == ""


def test_deploy_workflow_updates_the_job_by_a_verified_full_sha_digest(cloudrun):
    """SCA-6861: the job is updated only by a registry digest whose image records the
    full source SHA; never by a mutable or short tag."""
    steps = yaml.safe_load(_WORKFLOW.read_text())["jobs"]["deploy"]["steps"]
    by_name = {step["name"]: step for step in steps}
    names = [step["name"] for step in steps]
    build = by_name["Build runtime image"]["with"]
    assert "org.opencontainers.image.revision=${{ steps.image-tag.outputs.full_sha }}" in build["labels"]
    verify = by_name["Verify the pushed digest records the full source SHA"]
    assert verify["id"] == "digest"
    script = verify["run"]
    for check in ("^[0-9a-f]{40}$", "image_summary.digest", 'docker pull -q "$REPO@$digest"'):
        assert check in script
    assert '[[ "$label" == "$FULL_SHA" ]]' in script
    assert "digest $digest records revision '$label', expected $FULL_SHA" in script
    assert "exit 1" in script.split('[[ "$label" == "$FULL_SHA" ]]', 1)[1]
    assert 'org.opencontainers.image.revision' in script and 'echo "image=$REPO@$digest"' in script
    deploy = by_name["Deploy to Cloud Run Job"]["run"]
    assert "--task-timeout=9000s" in deploy
    assert "--max-retries=1" in deploy
    assert by_name["Run producer once so a missed settled day is filled"]["timeout-minutes"] >= 300
    assert '--image="${{ steps.digest.outputs.image }}"' in deploy
    assert "--labels=source-sha=${{ steps.image-tag.outputs.full_sha }}" in deploy
    assert "outputs.short_sha }}\" \\" not in deploy.split("--image=")[1].splitlines()[0]
    assert (
        names.index("Push verified runtime image")
        < names.index(verify["name"])
        < names.index("Deploy to Cloud Run Job")
    )
