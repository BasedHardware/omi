"""Exercise real Pusher source admission before any cloud/deployment action."""

from __future__ import annotations

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from scripts.select_backend_unit_tests import discover_all_tests, tests_for_changed_paths as _tests_for_changed_paths
from scripts.verify_pusher_live_alert_route import RULES as PUSHER_ALERT_RULES

ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = "backend/scripts/verify_pusher_promotion_evidence.py"
PROOF_PATH = ".github/scripts/verify_backend_release_admission.py"
MONITORING = Path("backend/charts/monitoring")
UNRELATED_ALERTS = (
    "alerts/batch-record-dead-letter.json",
    "alerts/resilience.json",
    "live-alert-gate.json",
    "mute-timings.json",
)


def test_source_helper_and_workflows_select_admission_regressions():
    tests = discover_all_tests()
    for source in (
        SCRIPT_PATH,
        ".github/workflows/gcp_backend_pusher.yml",
        ".github/workflows/gcp_backend_pusher_auto_deploy.yml",
    ):
        selected, _ = _tests_for_changed_paths([source], tests)
        assert "tests/unit/test_verify_pusher_release_source.py" in selected


def _git(repository: Path, *args: str, input: str | None = None) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Pusher Source Test",
            "-c",
            "user.email=pusher-source@example.com",
            "-c",
            "core.hooksPath=/dev/null",
            "-C",
            str(repository),
            *args,
        ],
        input=input,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    repository = tmp_path_factory.mktemp("pusher-source")
    _git(repository, "init", "-q", "-b", "main")
    for relative in (SCRIPT_PATH, PROOF_PATH):
        path = repository / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((ROOT / relative).read_bytes())
    control = repository / "backend/scripts/pusher_prod_canary.py"
    control.parent.mkdir(parents=True, exist_ok=True)
    control.write_text("# control v1\n")
    manifest = repository / "backend/deploy/runtime_env.yaml"
    manifest.parent.mkdir(parents=True)
    policy = {
        "schema_version": 1,
        "environments": {
            environment: {
                "gke": {"pusher": {"env": {"PUSHER_FLAG": "true"}}, "config_map": {"env": {"SHARED_FLAG": "true"}}},
                "cloud_run": {"backend": {"env": {"OTHER_FLAG": "false"}}},
            }
            for environment in ("dev", "prod")
        },
    }
    manifest.write_text(yaml.safe_dump(policy))

    def commit(message):
        _git(repository, "add", "-A")
        _git(repository, "commit", "-qm", message)
        return _git(repository, "rev-parse", "HEAD")

    alerts = {"alert": PUSHER_ALERT_RULES.relative_to(ROOT), **{name: MONITORING / name for name in UNRELATED_ALERTS}}
    for relative in (
        *alerts.values(),
        "backend/charts/pusher/prod_omi_pusher_values.yaml",
        ".github/workflows/gcp_backend_pusher.yml",
    ):
        path = repository / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((ROOT / relative).read_bytes())
    unrelated = repository / "backend/scripts/run-emulator-proofs.sh"
    unrelated.write_text("# emulator v1\n")
    source = commit("qualified source")
    unrelated.write_text("# emulator v2\n")
    policy["environments"]["prod"]["cloud_run"]["backend"]["env"]["OTHER_FLAG"] = "true"
    manifest.write_text(yaml.safe_dump(policy))
    workflow = commit("unrelated main movement")
    unrelated.write_text("# emulator v3\n")
    unrelated_main = commit("another unrelated script change")
    _git(repository, "checkout", "-q", "--detach", workflow)
    control.write_text("# control v2\n")
    changed_controls = commit("new deployment control")
    policy_commits = {}
    for kind in (
        "pusher",
        "config_map",
        "chart",
        "alert",
        *UNRELATED_ALERTS,
        "missing",
        "inverse_helper",
        "inverse_dependency",
        "workflow",
    ):
        _git(repository, "checkout", "-q", "--detach", workflow)
        if kind in {"pusher", "config_map"}:
            changed = yaml.safe_load(manifest.read_text())
            changed["environments"]["prod"]["gke"][kind]["env"]["POLICY_CHANGE"] = "false"
            manifest.write_text(yaml.safe_dump(changed))
        elif kind == "missing":
            manifest.unlink()
        elif kind in {"inverse_helper", "inverse_dependency"}:
            # The canary inverse receipt names its producer; its code must match the workflow revision.
            name = "pusher_canary_inverse.py" if kind == "inverse_helper" else "pusher_image_rehearsal.py"
            path = repository / ".github/scripts" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# changed canary inverse producer\n")
        elif kind == "workflow":
            path = repository / ".github/workflows/gcp_backend_pusher.yml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("name: changed Pusher workflow\n")
        elif kind == "chart":
            path = repository / "backend/charts/pusher/prod_omi_pusher_values.yaml"
            path.write_text("policy: changed\n")
        elif kind == "alerts/resilience.json":
            path = repository / alerts[kind]
            rules = json.loads(path.read_text())
            chat = next(rule for rule in rules if rule["uid"] == "omi-journey-chat-fail")
            chat["annotations"]["summary"] = "Updated chat alert summary"
            path.write_text(json.dumps(rules, indent=2, ensure_ascii=False) + "\n")
        else:
            path = repository / alerts[kind]
            path.write_bytes(path.read_bytes() + b"\n")
        policy_commits[kind] = commit(f"changed {kind} policy")
    foreign = _git(repository, "commit-tree", f"{source}^{{tree}}", input="foreign unmerged commit\n")
    _git(repository, "remote", "add", "origin", str(repository))
    verifier = SimpleNamespace(**runpy.run_path(str(ROOT / SCRIPT_PATH)))
    return SimpleNamespace(
        repository=repository,
        source=source,
        workflow=workflow,
        unrelated_main=unrelated_main,
        changed_controls=changed_controls,
        policy_commits=policy_commits,
        foreign=foreign,
        verifier=verifier,
    )


@pytest.fixture
def admitted_history(history, isolated_git_env):
    # Reuse one immutable history; each case restores only its disposable refs.
    _git(history.repository, "checkout", "-q", "--detach", history.workflow)
    _git(history.repository, "update-ref", "refs/heads/main", history.workflow)
    _git(history.repository, "update-ref", "refs/remotes/origin/main", history.workflow)
    return history


def test_unrelated_main_advance_preserves_exact_pin_and_blank_defaults(admitted_history):
    h = admitted_history
    _git(h.repository, "update-ref", "refs/remotes/origin/main", h.unrelated_main)
    assert h.verifier.admit_source(h.repository, release_sha=h.source, workflow_sha=h.workflow) == h.source
    assert h.verifier.admit_source(h.repository, release_sha="", workflow_sha=h.workflow) == h.workflow


@pytest.mark.parametrize("alert", UNRELATED_ALERTS)
def test_unrelated_alert_change_preserves_rollback_pin(admitted_history, alert):
    h = admitted_history
    changed = h.policy_commits[alert]
    _git(h.repository, "update-ref", "refs/remotes/origin/main", changed)
    for workflow in (h.workflow, changed):
        _git(h.repository, "checkout", "-q", "--detach", workflow)
        assert h.verifier.admit_source(h.repository, release_sha=h.workflow, workflow_sha=workflow) == h.workflow


@pytest.mark.parametrize("release_sha", ["short", "A" * 40, "0" * 40, "f" * 40, " "])
def test_malformed_or_unknown_pin_refuses(admitted_history, release_sha):
    h = admitted_history
    with pytest.raises(h.verifier.SourceAdmissionError):
        h.verifier.admit_source(h.repository, release_sha=release_sha, workflow_sha=h.workflow)


def test_foreign_source_and_wrong_control_checkout_refuse(admitted_history):
    h = admitted_history
    with pytest.raises(h.verifier.SourceAdmissionError, match="merged ancestors"):
        h.verifier.admit_source(h.repository, release_sha=h.foreign, workflow_sha=h.workflow)
    with pytest.raises(h.verifier.SourceAdmissionError, match="workflow-control checkout"):
        h.verifier.admit_source(h.repository, release_sha=h.source, workflow_sha=h.source)


def test_changed_or_stale_deployment_controls_refuse(admitted_history):
    h = admitted_history
    _git(h.repository, "update-ref", "refs/remotes/origin/main", h.changed_controls)
    # Main changed a control after this workflow was dispatched.
    with pytest.raises(h.verifier.SourceAdmissionError, match="controls changed"):
        h.verifier.admit_source(h.repository, release_sha=h.source, workflow_sha=h.workflow)
    _git(h.repository, "checkout", "-q", "--detach", h.changed_controls)
    # A new workflow cannot run scripts from an older runtime pin either.
    with pytest.raises(h.verifier.SourceAdmissionError, match="controls changed"):
        h.verifier.admit_source(h.repository, release_sha=h.source, workflow_sha=h.changed_controls)


@pytest.mark.parametrize(
    "kind", ["pusher", "config_map", "chart", "alert", "missing", "inverse_helper", "inverse_dependency", "workflow"]
)
def test_policy_and_workflow_cannot_be_downgraded_by_a_pin(admitted_history, kind):
    h = admitted_history
    changed = h.policy_commits[kind]
    _git(h.repository, "update-ref", "refs/remotes/origin/main", changed)
    # Refuse both a main advance after dispatch and an old pin under new controls.
    for workflow in (h.workflow, changed):
        _git(h.repository, "checkout", "-q", "--detach", workflow)
        with pytest.raises(h.verifier.SourceAdmissionError):
            h.verifier.admit_source(h.repository, release_sha=h.source, workflow_sha=workflow)


def _run_admission(h, tmp_path, *, branch, proof_status="success", github_sha=None, environment="prod"):
    workflow = yaml.load((ROOT / ".github/workflows/gcp_backend_pusher.yml").read_text(), Loader=yaml.CSafeLoader)
    step = next(
        s
        for s in workflow["jobs"]["deploy"]["steps"]
        if s.get("name") == "Admit checked-out production source and image identity"
    )
    script = step["run"]
    assert "${{" not in script
    # The test venv already has PyYAML; avoid network/package-manager side effects.
    script = script.replace("python3 -m pip install -q pyyaml", ": # dependency already installed")
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "python3").write_text(
        f"#!{sys.executable}\nimport os, sys\nos.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
    )
    (stub / "python3").chmod(0o755)
    # Exercise the canonical proof verifier against an API-shaped response;
    # gh is replaced, Python selects this venv, and Git/shell/checkout are real.
    (stub / "gh").write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        "open(os.environ['GH_CALLS'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "print(os.environ['PROOF_RESPONSE'])\n"
    )
    (stub / "gh").chmod(0o755)
    run = {
        "name": "Release Eligibility",
        "path": ".github/workflows/release-eligibility.yml",
        "event": "push",
        "status": "completed",
        "conclusion": proof_status,
        "run_attempt": 1,
        "head_branch": "main",
        "head_sha": branch,
        "head_repository": {"full_name": "BasedHardware/omi"},
    }
    environ = dict(
        os.environ,
        PATH=f"{stub}:{os.environ['PATH']}",
        GH_CALLS=str(tmp_path / "gh-calls"),
        PROOF_RESPONSE=json.dumps({"workflow_runs": [run]}),
        BRANCH_INPUT=branch,
        DISPATCH_ENVIRONMENT=environment,
        WORKFLOW_CONTROL_SHA=h.workflow,
        GITHUB_SHA=github_sha or h.workflow,
        GITHUB_REF="refs/heads/main",
        GITHUB_REPOSITORY="BasedHardware/omi",
        GITHUB_ENV=str(tmp_path / "github-env"),
        RUNNER_TEMP=str(tmp_path),
    )
    result = subprocess.run(
        ["bash", "-e", "-c", script], cwd=h.repository, env=environ, capture_output=True, text=True, check=False
    )
    return result, tmp_path / "gh-calls", tmp_path / "github-env"


@pytest.mark.parametrize("legacy_main", [False, True])
def test_real_workflow_admits_pin_or_legacy_main_before_cloud_actions(admitted_history, tmp_path, legacy_main):
    h = admitted_history
    pin = "main" if legacy_main else h.source
    result, calls, output = _run_admission(h, tmp_path, branch=pin)
    assert result.returncode == 0, result.stderr
    expected = h.workflow if legacy_main else h.source
    assert _git(h.repository, "rev-parse", "HEAD") == expected
    assert f"CHECKED_OUT_SHA={expected}\n" in output.read_text()
    normalized_pin = "" if legacy_main else h.source
    assert f"PINNED_PUSHER_RELEASE_SHA={normalized_pin}\n" in output.read_text()
    assert calls.exists() is (not legacy_main)
    if not legacy_main:
        assert f"head_sha={h.source}" in calls.read_text()


@pytest.mark.parametrize("failure", ["proof", "workflow", "stale"])
def test_real_workflow_refuses_before_runtime_switch(admitted_history, tmp_path, failure):
    h = admitted_history
    if failure == "stale":
        _git(h.repository, "update-ref", "refs/heads/main", h.changed_controls)
    result, calls, output = _run_admission(
        h,
        tmp_path,
        branch=h.source,
        proof_status="failure" if failure == "proof" else "success",
        github_sha=h.source if failure == "workflow" else None,
    )
    assert result.returncode != 0
    assert _git(h.repository, "rev-parse", "HEAD") == h.workflow
    assert not output.exists()
    assert calls.exists() is (failure == "proof")


def test_real_development_admission_keeps_branch_checkout(admitted_history, tmp_path):
    h = admitted_history
    result, calls, output = _run_admission(h, tmp_path, branch="feature/example", environment="development")
    assert result.returncode == 0, result.stderr
    assert f"CHECKED_OUT_SHA={h.workflow}\n" in output.read_text()
    assert not calls.exists()


@pytest.mark.parametrize("branch", ["feature/example", "", "main~1"])
def test_real_production_admission_rejects_branch_names_and_empty_input(admitted_history, tmp_path, branch):
    h = admitted_history
    result, calls, output = _run_admission(h, tmp_path, branch=branch)
    assert result.returncode != 0
    assert "Production branch must be main or a full nonzero" in result.stderr
    assert _git(h.repository, "rev-parse", "HEAD") == h.workflow
    assert not calls.exists()
    assert not output.exists()


def test_admission_cli_does_not_relax_existing_evidence_requirements():
    for arguments, missing in ((["--phase", "qualification"], "--evidence"), (["--admit-source"], "--workflow-sha")):
        result = subprocess.run(
            [sys.executable, str(ROOT / SCRIPT_PATH), *arguments], capture_output=True, text=True, check=False
        )
        assert result.returncode == 2
        assert missing in result.stderr


# SCA-10672: protected rollback admission binds recorded pre-roll state and the forward transition,
# while pinning current controls independently from the rollback source.
PRIOR_DIGEST = "sha256:" + "1" * 64
FORWARD_DIGEST = "sha256:" + "2" * 64
PRIOR_UID = "deploy-uid-1"
LAYER_REPO = "gcr.io/based-hardware/pusher"


def _rollback_fixture(tmp_path: Path):
    repo = tmp_path / "rollback-source"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    verifier_path = repo / SCRIPT_PATH
    verifier_path.parent.mkdir(parents=True, exist_ok=True)
    verifier_path.write_bytes((ROOT / SCRIPT_PATH).read_bytes())
    control = repo / "backend/scripts/verify_pusher_cohost_env_diff.py"
    control.parent.mkdir(parents=True, exist_ok=True)
    control.write_text("# control v1\n")
    values = repo / "backend/charts/pusher/prod_omi_pusher_values.yaml"
    values.parent.mkdir(parents=True, exist_ok=True)
    values.write_text("service:\n  trafficDistribution: PreferClose\n")
    manifest = repo / "backend/deploy/runtime_env.yaml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    prior_env = {
        "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": {"value": "0", "category": "rollout"},
        "AUDIO_CANONICAL_REGIONAL_WAL_PERCENT": {"value": "1", "category": "rollout"},
        "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": {"value": "true", "category": "rollout"},
        "BUCKET_AUDIO_CANONICAL_REGIONAL": {"value": "omi-audio-canonical-uc1", "category": "rollout"},
        "BUCKET_AUDIO_DERIVED": {"value": "omi-audio-derived-uc1", "category": "rollout"},
    }
    import copy

    policy = {
        "schema_version": 1,
        "environments": {
            name: {
                "gke": {"pusher": {"env": copy.deepcopy(prior_env)}, "config_map": {"env": {}}},
                "region": "us-central1",
            }
            for name in ("dev", "prod")
        },
    }
    manifest.write_text(yaml.safe_dump(policy))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "recorded pre-roll source")
    prior = _git(repo, "rev-parse", "HEAD")
    control.write_text("# control v2\n")
    policy["environments"]["prod"]["gke"]["pusher"]["env"]["AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT"] = {
        "value": "25",
        "category": "rollout",
    }
    manifest.write_text(yaml.safe_dump(policy))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "current main controls and 25% policy")
    workflow = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/main", workflow)
    verifier = SimpleNamespace(**runpy.run_path(str(ROOT / SCRIPT_PATH)))
    prior_path = tmp_path / "prior-manifest.yaml"
    prior_path.write_text(_git(repo, "show", f"{prior}:backend/deploy/runtime_env.yaml"))
    prior_policy = verifier.canonical_sha256(verifier.pusher_runtime_env_projection(prior_path))
    prior_cm = {
        "metadata": {"name": "prod-omi-backend-config"},
        "data": {**{k: v["value"] for k, v in prior_env.items()}, "UNRELATED_SETTING": "old"},
    }
    packet = {
        "schema": 1,
        "forward_run_id": 51209122376,
        "forward_repository": LAYER_REPO,
        "forward_source_sha": workflow,
        "forward_digest": FORWARD_DIGEST,
        "forward_deployment_uid": PRIOR_UID,
        "prior_source_sha": prior,
        "prior_qualification_run_id": 500,
        "prior_digest": PRIOR_DIGEST,
        "prior_deployment_uid": PRIOR_UID,
        "prior_generation": 10,
        "prior_template_sha256": "sha256:" + "a" * 64,
        "prior_live_config_sha256": verifier.config_map_fingerprint(prior_cm),
        "prior_policy_sha256": prior_policy,
        "traffic_distribution": "",
    }
    return SimpleNamespace(
        repository=repo,
        prior=prior,
        workflow=workflow,
        packet=packet,
        verifier=verifier,
        control=control,
        manifest=manifest,
        prior_cm=prior_cm,
    )


def _forward_evidence(packet, *, receipt=True):
    forward_cm = {
        "metadata": {"name": "prod-omi-backend-config"},
        "data": {
            "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "25",
            "AUDIO_CANONICAL_REGIONAL_WAL_PERCENT": "1",
            "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "true",
            "BUCKET_AUDIO_CANONICAL_REGIONAL": "omi-audio-canonical-uc1",
            "BUCKET_AUDIO_DERIVED": "omi-audio-derived-uc1",
            "UNRELATED_SETTING": "new-forward-value",
        },
    }
    import copy

    forward_cm = copy.deepcopy(forward_cm)
    verifier = SimpleNamespace(**runpy.run_path(str(ROOT / SCRIPT_PATH)))
    config_sha = verifier.config_map_fingerprint(forward_cm)
    template_sha = "sha256:" + "b" * 64
    deployment = {
        "metadata": {"uid": PRIOR_UID, "generation": 12, "name": "prod-omi-pusher"},
        "spec": {"template": {"spec": {"containers": [{"name": "pusher", "image": f"{LAYER_REPO}@{FORWARD_DIGEST}"}]}}},
    }
    live_identity = {
        "deployment_uid": PRIOR_UID,
        "generation": 12,
        "namespace": "prod-omi-backend",
        "deployment_name": "prod-omi-pusher",
        "replicas": 35,
        "ready_replicas": 35,
    }
    live_receipt = {
        "schema_version": 1,
        "environment": "prod",
        "run_id": packet["forward_run_id"],
        "source_sha": packet["forward_source_sha"],
        "image": {"repository": LAYER_REPO, "digest": FORWARD_DIGEST},
        "expected_pod_template_sha256": template_sha,
        "live_pod_template_sha256": template_sha,
        "config_sha256": config_sha,
        "live_identity": live_identity,
    }
    run = {
        "id": packet["forward_run_id"],
        "path": ".github/workflows/gcp_backend_pusher.yml",
        "event": "workflow_dispatch",
        "head_branch": "main",
        "run_attempt": 1,
        "status": "completed",
        "conclusion": "failure",
        "head_repository": {"full_name": "BasedHardware/omi"},
    }
    steps = {
        "Admit checked-out production source and image identity": "success",
        "Select development-qualified Pusher digest for production": "success",
        "Deploy Pusher to GKE cluster using Helm": "success",
        "Record exact live production Pusher deployment receipt": "success",
        "Upload protected production Pusher canary evidence": "success",
        "Upload exact live production Pusher deployment receipt": "skipped",
    }
    jobs = {"jobs": [{"name": "deploy", "steps": [{"name": k, "conclusion": v} for k, v in steps.items()]}]}
    forward_receipt = dict(live_receipt) if receipt else None
    service = {"spec": {}}
    return forward_receipt, live_receipt, deployment, service, run, jobs, forward_cm


def test_rollback_admission_accepts_recorded_preroll_under_independent_current_controls(tmp_path):
    f = _rollback_fixture(tmp_path)
    assert (
        f.verifier.admit_rollback(
            f.repository,
            release_sha=f.prior,
            workflow_sha=f.workflow,
            packet=f.packet,
            expected_digest=f.packet["prior_digest"],
            expected_qualification_run_id=500,
        )
        == f.prior
    )


@pytest.mark.parametrize("case", ["stale_contract", "forward_equals_prior", "stale_controls", "not_zero", "prior_uid"])
def test_rollback_admission_refuses_stale_forged_or_incompatible_state(tmp_path, case):
    f = _rollback_fixture(tmp_path)
    packet = dict(f.packet)
    if case == "prior_uid":
        packet["prior_deployment_uid"] = "other-uid"
        with pytest.raises(f.verifier.SourceAdmissionError, match="prior UID"):
            f.verifier.admit_rollback(
                f.repository,
                release_sha=f.prior,
                workflow_sha=f.workflow,
                packet=packet,
                expected_digest=f.packet["prior_digest"],
                expected_qualification_run_id=500,
            )
    elif case == "stale_contract":
        packet["prior_policy_sha256"] = "sha256:" + "9" * 64
        with pytest.raises(f.verifier.SourceAdmissionError, match="prior_policy_sha256"):
            f.verifier.admit_rollback(
                f.repository,
                release_sha=f.prior,
                workflow_sha=f.workflow,
                packet=packet,
                expected_digest=f.packet["prior_digest"],
                expected_qualification_run_id=500,
            )
    elif case == "forward_equals_prior":
        packet["forward_digest"] = packet["prior_digest"]
        with pytest.raises(f.verifier.SourceAdmissionError, match="must differ"):
            f.verifier.admit_rollback(
                f.repository,
                release_sha=f.prior,
                workflow_sha=f.workflow,
                packet=packet,
                expected_digest=f.packet["prior_digest"],
                expected_qualification_run_id=500,
            )
    elif case == "stale_controls":
        f.control.write_text("# control v3 not in the pinned workflow controls\n")
        _git(f.repository, "add", "-A")
        _git(f.repository, "commit", "-qm", "main moves after dispatch controls")
        newer = _git(f.repository, "rev-parse", "HEAD")
        _git(f.repository, "reset", "-q", "--hard", f.workflow)
        _git(f.repository, "update-ref", "refs/remotes/origin/main", newer)
        with pytest.raises(f.verifier.SourceAdmissionError, match="not current"):
            f.verifier.admit_rollback(
                f.repository,
                release_sha=f.prior,
                workflow_sha=f.workflow,
                packet=packet,
                expected_digest=f.packet["prior_digest"],
                expected_qualification_run_id=500,
            )
    else:
        manifest = Path(f.manifest)
        data = yaml.safe_load(manifest.read_text())
        data["environments"]["prod"]["gke"]["pusher"]["env"]["AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT"][
            "value"
        ] = "25"
        manifest.write_text(yaml.safe_dump(data))
        errors = f.verifier.rollback_policy_errors(manifest)
        assert any("RAW_LIVE_PERCENT" in message for message in errors)


def test_rollback_config_plan_restores_25_to_0_and_preserves_unrelated_shared_settings(tmp_path):
    f = _rollback_fixture(tmp_path)
    _, _, _, _, _, _, forward_cm = _forward_evidence(f.packet)
    patch, expected = f.verifier.rollback_config_plan(forward_cm, f.prior_cm)
    assert patch["data"]["AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT"] == "0"
    restored = {"metadata": forward_cm["metadata"], "data": {**forward_cm["data"], **patch["data"]}}
    assert restored["data"]["UNRELATED_SETTING"] == "new-forward-value"
    assert f.verifier.config_map_fingerprint(restored) == expected
    assert expected != f.verifier.config_map_fingerprint(forward_cm)


def test_forward_receipt_path_binds_run_digest_uid_generation_template_config_and_service(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, _ = _forward_evidence(f.packet)
    assert f.verifier.verify_forward_receipt(f.packet, run, jobs, receipt, live, dep, svc) == []
    bad_dep = {**dep, "metadata": {"uid": "other", "generation": 12}}
    assert any("UID" in e for e in f.verifier.verify_forward_receipt(f.packet, run, jobs, receipt, live, bad_dep, svc))
    assert any(
        "trafficDistribution" in e
        for e in f.verifier.verify_forward_receipt(
            f.packet, run, jobs, receipt, live, dep, {"spec": {"trafficDistribution": "PreferClose"}}
        )
    )


def test_failed_forward_without_receipt_uses_jobs_and_live_render_evidence(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, _ = _forward_evidence(f.packet, receipt=False)
    assert f.verifier.verify_forward_receipt(f.packet, run, jobs, None, live, dep, svc) == []
    # Missing Helm success step means the forward run is not independent proof of mutation.
    bad_jobs = {
        "jobs": [
            {
                "name": "deploy",
                "steps": [
                    {
                        "name": s["name"],
                        "conclusion": (
                            "failure" if s["name"] == "Deploy Pusher to GKE cluster using Helm" else s["conclusion"]
                        ),
                    }
                    for s in jobs["jobs"][0]["steps"]
                ],
            }
        ]
    }
    assert any(
        "Deploy Pusher" in e for e in f.verifier.verify_forward_receipt(f.packet, run, bad_jobs, None, live, dep, svc)
    )


def test_after_config_check_requires_exact_result_and_never_skips_config_hash(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, forward_cm = _forward_evidence(f.packet)
    patch, expected = f.verifier.rollback_config_plan(forward_cm, f.prior_cm)
    restored = {"metadata": forward_cm["metadata"], "data": {**forward_cm["data"], **patch["data"]}}
    after = dict(live, config_sha256=f.verifier.config_map_fingerprint(restored))
    assert (
        f.verifier.verify_forward_receipt(
            f.packet, run, jobs, receipt, after, dep, svc, expected_config_sha256=expected, after_config_changes=True
        )
        == []
    )
    wrong = dict(after, config_sha256="sha256:" + "7" * 64)
    assert any(
        "exact expected" in e
        for e in f.verifier.verify_forward_receipt(
            f.packet, run, jobs, receipt, wrong, dep, svc, expected_config_sha256=expected, after_config_changes=True
        )
    )
    assert any(
        "exact expected" in e
        for e in f.verifier.verify_forward_receipt(
            f.packet, run, jobs, receipt, after, dep, svc, after_config_changes=True
        )
    )


def test_failed_forward_without_receipt_after_config_requires_exact_expected_hash(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, forward_cm = _forward_evidence(f.packet, receipt=False)
    patch, expected = f.verifier.rollback_config_plan(forward_cm, f.prior_cm)
    restored = {"metadata": forward_cm["metadata"], "data": {**forward_cm["data"], **patch["data"]}}
    after = dict(live, config_sha256=f.verifier.config_map_fingerprint(restored))
    forward_config = f.verifier.config_map_fingerprint(forward_cm)
    assert (
        f.verifier.verify_forward_receipt(
            f.packet,
            run,
            jobs,
            None,
            after,
            dep,
            svc,
            expected_config_sha256=expected,
            forward_config_sha256=forward_config,
            forward_template_sha256=live["live_pod_template_sha256"],
            after_config_changes=True,
        )
        == []
    )
    wrong = dict(after, config_sha256="sha256:" + "8" * 64)
    assert any(
        "exact expected" in e
        for e in f.verifier.verify_forward_receipt(
            f.packet,
            run,
            jobs,
            None,
            wrong,
            dep,
            svc,
            expected_config_sha256=expected,
            forward_config_sha256=forward_config,
            forward_template_sha256=live["live_pod_template_sha256"],
            after_config_changes=True,
        )
    )
