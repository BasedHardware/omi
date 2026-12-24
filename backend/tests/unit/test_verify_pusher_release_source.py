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
EXPECTED_ENV = {
    "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "0",
    "AUDIO_CANONICAL_REGIONAL_WAL_PERCENT": "1",
    "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "true",
    "BUCKET_AUDIO_CANONICAL_REGIONAL": "omi-audio-canonical-uc1",
    "BUCKET_AUDIO_DERIVED": "omi-audio-derived-uc1",
}


def _deployment(uid, generation, digest, env, template_marker="t1"):
    return {
        "metadata": {"uid": uid, "generation": generation, "name": "prod-omi-pusher"},
        "spec": {
            "template": {
                "metadata": {"annotations": {"marker": template_marker}},
                "spec": {
                    "containers": [
                        {
                            "name": "pusher",
                            "image": f"{LAYER_REPO}@{digest}",
                            "env": [{"name": k, "value": v} for k, v in env.items()],
                        }
                    ]
                },
            }
        },
    }


def _rollback_fixture(tmp_path: Path, prior_raw_live: str = "0"):
    repo = tmp_path / "rollback-source"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    verifier_path = repo / SCRIPT_PATH
    verifier_path.parent.mkdir(parents=True, exist_ok=True)
    verifier_path.write_bytes((ROOT / SCRIPT_PATH).read_bytes())
    control = repo / "backend/scripts/verify_pusher_cohost_env_diff.py"
    control.parent.mkdir(parents=True, exist_ok=True)
    control.write_text("# control v1\n")
    manifest = repo / "backend/deploy/runtime_env.yaml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    import copy

    prior_env = {k: {"value": v, "category": "rollout"} for k, v in EXPECTED_ENV.items()}
    prior_env["AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT"] = {"value": prior_raw_live, "category": "rollout"}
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
    # The five policy keys are explicit Deployment container env, never in the shared ConfigMap.
    prior_cm = {"metadata": {"name": "prod-omi-backend-config"}, "data": {"UNRELATED_SETTING": "old"}}
    prior_dep = _deployment(
        PRIOR_UID,
        10,
        PRIOR_DIGEST,
        {**EXPECTED_ENV, "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": prior_raw_live},
        template_marker="prior",
    )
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
        "prior_template_sha256": verifier.deployment_template_sha256(prior_dep),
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
        prior_dep=prior_dep,
    )


def _preroll(packet, run, **overrides):
    receipt = {
        "schema": 1,
        "run_id": packet["forward_run_id"],
        "run_attempt": 1,
        "workflow_path": ".github/workflows/gcp_backend_pusher.yml",
        "event": "workflow_dispatch",
        "head_branch": "main",
        "head_repository": "BasedHardware/omi",
        "workflow_sha": run["head_sha"],
        "forward_source_sha": packet["forward_source_sha"],
        "forward_digest": packet["forward_digest"],
        "forward_repository": packet["forward_repository"],
        "prior_image_digest": packet["prior_digest"],
        "prior_config_sha256": packet["prior_live_config_sha256"],
        "prior_deployment_uid": packet["prior_deployment_uid"],
        "prior_generation": packet["prior_generation"],
        "prior_template_sha256": packet["prior_template_sha256"],
    }
    receipt.update(overrides)
    return receipt


def _check_forward(verifier, packet, run_json, jobs_json, receipt, live, dep, svc, **kwargs):
    kwargs.setdefault("preroll_receipt", _preroll(packet, run_json))
    return verifier.verify_forward_receipt(packet, run_json, jobs_json, receipt, live, dep, svc, **kwargs)


def _check_artifact(verifier, packet, run_json, jobs_json, receipt, canary, preroll_receipt=None):
    if preroll_receipt is None:
        preroll_receipt = _preroll(packet, run_json)
    return verifier.verify_forward_artifact(packet, run_json, jobs_json, receipt, canary, preroll_receipt)


def _forward_evidence(packet, *, receipt=True, shared_data=None):
    config_map = {
        "metadata": {"name": "prod-omi-backend-config"},
        "data": shared_data if shared_data is not None else {"UNRELATED_SETTING": "old"},
    }
    verifier = SimpleNamespace(**runpy.run_path(str(ROOT / SCRIPT_PATH)))
    config_sha = verifier.config_map_fingerprint(config_map)
    template_sha = "sha256:" + "b" * 64
    forward_env = {**EXPECTED_ENV, "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "25"}
    deployment = _deployment(PRIOR_UID, 12, FORWARD_DIGEST, forward_env, template_marker="forward")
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
        "head_sha": "c" * 40,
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
        "Upload exact live production Pusher deployment receipt": "success" if receipt else "skipped",
    }
    jobs = {"jobs": [{"name": "deploy", "steps": [{"name": k, "conclusion": v} for k, v in steps.items()]}]}
    forward_receipt = dict(live_receipt) if receipt else None
    canary_receipt = {
        "schema_version": 1,
        "environment": "prod",
        "run_id": packet["forward_run_id"],
        "source_sha": packet["forward_source_sha"],
        "image": {"repository": LAYER_REPO, "digest": FORWARD_DIGEST},
        "config_sha256": config_sha,
    }
    return forward_receipt, live_receipt, deployment, {"spec": {}}, run, jobs, canary_receipt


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


def test_rollback_admission_accepts_recorded_preroll_at_25_percent_raw_live(tmp_path):
    # SCA-10870 / #29790: the recording serving source already declares raw-live 25%, so the
    # recorded pre-roll policy hash, rollback admission and restored template all stay valid at 25.
    f = _rollback_fixture(tmp_path, prior_raw_live="25")
    assert f.verifier.rollback_policy_errors(f.manifest) == []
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
    forward_cm = {"metadata": {"name": "prod-omi-backend-config"}, "data": {"UNRELATED_SETTING": "new-forward-value"}}
    forward_sha = f.verifier.config_map_fingerprint(forward_cm)
    restored_dep = _deployment(
        PRIOR_UID,
        14,
        PRIOR_DIGEST,
        {**EXPECTED_ENV, "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "25"},
        template_marker="prior",
    )
    errors = f.verifier.verify_rollback_restored(
        f.packet, restored_dep, {"spec": {}}, forward_cm, forward_generation=12, forward_config_sha256=forward_sha
    )
    assert errors == []


@pytest.mark.parametrize(
    "case", ["stale_contract", "forward_equals_prior", "stale_controls", "invalid_raw_live", "prior_uid"]
)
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
        data = yaml.safe_load(Path(f.manifest).read_text())
        data["environments"]["prod"]["gke"]["pusher"]["env"]["AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT"][
            "value"
        ] = "101"
        Path(f.manifest).write_text(yaml.safe_dump(data))
        assert any("RAW_LIVE_PERCENT" in m for m in f.verifier.rollback_policy_errors(f.manifest))


def test_forward_receipt_missing_receipt_and_equal_shared_config_hash(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, canary = _forward_evidence(f.packet)
    assert _check_forward(f.verifier, f.packet, run, jobs, receipt, live, dep, svc) == []
    assert _check_forward(f.verifier, f.packet, run, jobs, None, live, dep, svc, canary_receipt=canary) == []
    # Shared ConfigMap unchanged by forward: equality with the recorded pre-roll hash is exact and valid.
    same_receipt, same_live, same_dep, same_svc, same_run, same_jobs, same_canary = _forward_evidence(
        f.packet, shared_data={"UNRELATED_SETTING": "old"}
    )
    assert same_receipt["config_sha256"] == f.packet["prior_live_config_sha256"]
    assert _check_forward(f.verifier, f.packet, same_run, same_jobs, same_receipt, same_live, same_dep, same_svc) == []
    bad_dep = _deployment(
        "other-uid", 12, FORWARD_DIGEST, {**EXPECTED_ENV, "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "25"}, "forward"
    )
    assert any("UID" in e for e in _check_forward(f.verifier, f.packet, run, jobs, receipt, live, bad_dep, svc))
    assert any(
        "trafficDistribution" in e
        for e in _check_forward(
            f.verifier, f.packet, run, jobs, receipt, live, dep, {"spec": {"trafficDistribution": "PreferClose"}}
        )
    )


def test_missing_receipt_requires_helm_mutation_step_and_exact_config_hash(tmp_path):
    f = _rollback_fixture(tmp_path)
    _, live, dep, svc, run, jobs, canary = _forward_evidence(f.packet, receipt=False)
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
    assert any("Deploy Pusher" in e for e in _check_forward(f.verifier, f.packet, run, bad_jobs, None, live, dep, svc))
    drifted = dict(live, config_sha256="sha256:" + "7" * 64)
    assert any(
        "ConfigMap drifted" in e
        for e in _check_forward(
            f.verifier,
            f.packet,
            run,
            jobs,
            None,
            drifted,
            dep,
            svc,
            canary_receipt=canary,
            forward_config_sha256=live["config_sha256"],
        )
    )


def test_restored_state_restores_recorded_template_policy_no_preferclose_and_unchanged_shared_map(tmp_path):
    f = _rollback_fixture(tmp_path)
    forward_cm = {"metadata": {"name": "prod-omi-backend-config"}, "data": {"UNRELATED_SETTING": "new-forward-value"}}
    forward_sha = f.verifier.config_map_fingerprint(forward_cm)
    restored_dep = _deployment(PRIOR_UID, 14, PRIOR_DIGEST, EXPECTED_ENV, template_marker="prior")
    restored_cm = {"metadata": {"name": "prod-omi-backend-config"}, "data": {"UNRELATED_SETTING": "new-forward-value"}}
    errors = f.verifier.verify_rollback_restored(
        f.packet, restored_dep, {"spec": {}}, restored_cm, forward_generation=12, forward_config_sha256=forward_sha
    )
    assert errors == []
    wrong_env = _deployment(
        PRIOR_UID,
        14,
        PRIOR_DIGEST,
        {**EXPECTED_ENV, "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "25"},
        template_marker="prior",
    )
    assert any(
        "prior template" in e
        for e in f.verifier.verify_rollback_restored(
            f.packet, wrong_env, {"spec": {}}, restored_cm, forward_generation=12, forward_config_sha256=forward_sha
        )
    )
    assert any(
        "trafficDistribution" in e
        for e in f.verifier.verify_rollback_restored(
            f.packet,
            restored_dep,
            {"spec": {"trafficDistribution": "PreferClose"}},
            restored_cm,
            forward_generation=12,
            forward_config_sha256=forward_sha,
        )
    )
    assert any(
        "shared ConfigMap" in e
        for e in f.verifier.verify_rollback_restored(
            f.packet, restored_dep, {"spec": {}}, f.prior_cm, forward_generation=12, forward_config_sha256=forward_sha
        )
    )
    wrong_template = _deployment(PRIOR_UID, 14, PRIOR_DIGEST, EXPECTED_ENV, template_marker="other")
    assert any(
        "prior template" in e
        for e in f.verifier.verify_rollback_restored(
            f.packet,
            wrong_template,
            {"spec": {}},
            restored_cm,
            forward_generation=12,
            forward_config_sha256=forward_sha,
        )
    )


def test_51209122376_missing_final_receipt_requires_matching_canary_and_saved_generation(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, canary = _forward_evidence(f.packet, receipt=False)
    assert (
        _check_forward(
            f.verifier, f.packet, run, jobs, None, live, dep, svc, canary_receipt=canary, forward_generation=12
        )
        == []
    )
    bad_canaries = [
        {**canary, "environment": "development"},
        {**canary, "run_id": 999},
        {**canary, "source_sha": "f" * 40},
        {**canary, "image": {**canary["image"], "repository": "gcr.io/other/pusher"}},
        {**canary, "image": {**canary["image"], "digest": "sha256:" + "9" * 64}},
    ]
    for bad in bad_canaries:
        assert any(
            "canary deployment receipt" in e
            for e in _check_forward(
                f.verifier, f.packet, run, jobs, None, live, dep, svc, canary_receipt=bad, forward_generation=12
            )
        )
    assert any(
        "canary deployment receipt" in e
        for e in _check_forward(
            f.verifier, f.packet, run, jobs, None, live, dep, svc, canary_receipt=None, forward_generation=12
        )
    )
    # Generation drift between the first authenticated check and a later recheck is refused.
    later = dict(live, live_identity={**live["live_identity"], "generation": 13})
    later_dep = _deployment(
        PRIOR_UID, 13, FORWARD_DIGEST, {**EXPECTED_ENV, "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "25"}, "forward"
    )
    assert any(
        "generation drifted" in e
        for e in _check_forward(
            f.verifier, f.packet, run, jobs, None, later, later_dep, svc, canary_receipt=canary, forward_generation=12
        )
    )


def test_stale_restore_generation_at_or_below_forward_is_refused(tmp_path):
    f = _rollback_fixture(tmp_path)
    forward_cm = {"metadata": {"name": "prod-omi-backend-config"}, "data": {"UNRELATED_SETTING": "new-forward-value"}}
    forward_sha = f.verifier.config_map_fingerprint(forward_cm)
    stale = _deployment(PRIOR_UID, 12, PRIOR_DIGEST, EXPECTED_ENV, template_marker="prior")
    errors = f.verifier.verify_rollback_restored(
        f.packet, stale, {"spec": {}}, forward_cm, forward_generation=12, forward_config_sha256=forward_sha
    )
    assert any("strictly greater" in e for e in errors)
    equal_prior = _deployment(PRIOR_UID, 10, PRIOR_DIGEST, EXPECTED_ENV, template_marker="prior")
    errors = f.verifier.verify_rollback_restored(
        f.packet, equal_prior, {"spec": {}}, forward_cm, forward_generation=12, forward_config_sha256=forward_sha
    )
    assert any("strictly greater" in e for e in errors)


def test_forward_artifact_precheck_refuses_run_jobs_and_artifact_mismatches(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, canary = _forward_evidence(f.packet)
    assert _check_artifact(f.verifier, f.packet, run, jobs, receipt, None) == []
    assert _check_artifact(f.verifier, f.packet, run, jobs, None, canary) == []
    bad_canary_dev = {**canary, "environment": "development"}
    assert any("development-only" in e for e in _check_artifact(f.verifier, f.packet, run, jobs, None, bad_canary_dev))
    assert any(
        "workflow run id" in e for e in _check_artifact(f.verifier, f.packet, {**run, "id": 1}, jobs, receipt, None)
    )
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
    assert any("Deploy Pusher" in e for e in _check_artifact(f.verifier, f.packet, run, bad_jobs, receipt, None))
    assert any(
        "source does not match" in e
        for e in _check_artifact(f.verifier, f.packet, run, jobs, {**receipt, "source_sha": "f" * 40}, None)
    )
    assert any(
        "digest does not match" in e
        for e in _check_artifact(
            f.verifier,
            f.packet,
            run,
            jobs,
            {**receipt, "image": {**receipt["image"], "digest": "sha256:" + "9" * 64}},
            None,
        )
    )


def test_forward_evidence_allows_differing_forward_shared_configmap_with_authenticated_receipt(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, canary = _forward_evidence(
        f.packet, shared_data={"UNRELATED_SETTING": "new-forward-value"}
    )
    assert receipt["config_sha256"] != f.packet["prior_live_config_sha256"]
    assert _check_forward(f.verifier, f.packet, run, jobs, receipt, live, dep, svc) == []


def test_rollback_evidence_compares_rendered_config_keys_and_preserves_out_of_band_keys(tmp_path):
    f = _rollback_fixture(tmp_path)
    rendered_key = "BATCH_FINAL_PASS_ENABLED"
    out_of_band = "LIVE_AUDIO_HOLD_ENABLED"
    prior_cm = {
        "metadata": {"name": "prod-omi-backend-config"},
        "data": {rendered_key: "false", out_of_band: "false"},
    }
    packet = dict(f.packet, prior_live_config_sha256=f.verifier.config_map_fingerprint(prior_cm))
    run_id = packet["forward_run_id"]
    forward_digest = packet["forward_digest"]
    forward_repository = packet["forward_repository"]
    forward_source = packet["forward_source_sha"]
    prior_dep = _deployment(
        packet["prior_deployment_uid"], packet["prior_generation"], packet["prior_digest"], EXPECTED_ENV, "prior"
    )
    packet["prior_template_sha256"] = f.verifier.deployment_template_sha256(prior_dep)
    _, live, dep, svc, run, jobs, canary = _forward_evidence(
        packet, receipt=False, shared_data={rendered_key: "true", out_of_band: "false"}
    )
    preroll = f.verifier.build_preroll_receipt(
        prior_dep,
        prior_cm,
        run_id=run_id,
        run_attempt=1,
        workflow_sha=run["head_sha"],
        forward_source_sha=forward_source,
        forward_digest=forward_digest,
        forward_repository=forward_repository,
    )
    assert f.verifier.verify_preroll_receipt(packet, run, preroll) == []
    keys = f.verifier.workflow_rendered_config_map_keys()
    assert rendered_key in keys and out_of_band not in keys
    live_fp = f.verifier.config_map_projection_fingerprints(
        {"data": {rendered_key: "true", out_of_band: "false"}}, rendered_keys=keys
    )
    canary_fp = f.verifier.config_map_projection_fingerprints({"data": {rendered_key: "true"}}, rendered_keys=keys)
    live = {
        **live,
        "config_sha256": live_fp["config_sha256"],
        "rendered_config_sha256": live_fp["rendered_config_sha256"],
        "preserved_config_sha256": live_fp["preserved_config_sha256"],
    }
    canary = {
        **canary,
        "config_sha256": canary_fp["config_sha256"],
        "rendered_config_sha256": canary_fp["rendered_config_sha256"],
        "preserved_config_sha256": canary_fp["preserved_config_sha256"],
    }
    assert (
        _check_forward(
            f.verifier, packet, run, jobs, None, live, dep, svc, canary_receipt=canary, preroll_receipt=preroll
        )
        == []
    )
    # A changed workflow-rendered key still drifts from the canary-qualified value.
    rendered_drift = dict(live_fp)
    rendered_drift["rendered_config_sha256"] = "sha256:" + "8" * 64
    assert any(
        "workflow-rendered keys drifted" in e
        for e in _check_forward(
            f.verifier,
            packet,
            run,
            jobs,
            None,
            {**live, **rendered_drift},
            dep,
            svc,
            canary_receipt=canary,
            preroll_receipt=preroll,
        )
    )
    # An out-of-band key that changed since the pre-roll state is refused in the preserved projection.
    changed_preserved = f.verifier.config_map_projection_fingerprints(
        {"data": {rendered_key: "true", out_of_band: "true"}}, rendered_keys=keys
    )
    assert any(
        "preserved non-rendered keys drifted" in e
        for e in _check_forward(
            f.verifier,
            packet,
            run,
            jobs,
            None,
            {
                **live,
                "config_sha256": changed_preserved["config_sha256"],
                "preserved_config_sha256": changed_preserved["preserved_config_sha256"],
            },
            dep,
            svc,
            canary_receipt=canary,
            preroll_receipt=preroll,
        )
    )


def test_pre_roll_receipt_excludes_previously_applied_removed_key_from_preserved(tmp_path):
    f = _rollback_fixture(tmp_path)
    rendered_key = "BATCH_FINAL_PASS_ENABLED"
    removed_key = "REMOVED_RENDERED_KEY"
    out_of_band = "LIVE_AUDIO_HOLD_ENABLED"
    last_applied = json.dumps({"data": {rendered_key: "false", removed_key: "old"}}, sort_keys=True)
    config_map = {
        "metadata": {
            "name": "prod-omi-backend-config",
            "annotations": {"kubectl.kubernetes.io/last-applied-configuration": last_applied},
        },
        "data": {rendered_key: "false", removed_key: "old", out_of_band: "true"},
    }
    receipt = f.verifier.build_preroll_receipt(
        f.prior_dep,
        config_map,
        run_id=f.packet["forward_run_id"],
        run_attempt=1,
        workflow_sha="c" * 40,
        forward_source_sha=f.packet["forward_source_sha"],
        forward_digest=f.packet["forward_digest"],
        forward_repository=f.packet["forward_repository"],
    )
    expected = f.verifier.config_map_projection_fingerprints({"data": {out_of_band: "true"}}, rendered_keys=())[
        "config_sha256"
    ]
    assert receipt["prior_preserved_config_sha256"] == expected


def test_legacy_forward_artifacts_accept_out_of_band_key_with_unchanged_whole_map(tmp_path):
    f = _rollback_fixture(tmp_path)
    rendered_key = "BATCH_FINAL_PASS_ENABLED"
    out_of_band = "LIVE_AUDIO_HOLD_ENABLED"
    prior_cm = {
        "metadata": {"name": "prod-omi-backend-config"},
        "data": {rendered_key: "false", out_of_band: "true"},
    }
    packet = dict(f.packet, prior_live_config_sha256=f.verifier.config_map_fingerprint(prior_cm))
    _, live, dep, svc, run, jobs, canary = _forward_evidence(
        packet, receipt=False, shared_data={rendered_key: "false", out_of_band: "true"}
    )
    keys = f.verifier.workflow_rendered_config_map_keys()
    live_fp = f.verifier.config_map_projection_fingerprints(
        {"data": {rendered_key: "false", out_of_band: "true"}}, rendered_keys=keys
    )
    canary_fp = f.verifier.config_map_projection_fingerprints({"data": {rendered_key: "false"}}, rendered_keys=keys)
    live = {
        **live,
        "config_sha256": live_fp["config_sha256"],
        "rendered_config_sha256": live_fp["rendered_config_sha256"],
        "preserved_config_sha256": live_fp["preserved_config_sha256"],
    }
    legacy_canary = {**canary, "config_sha256": canary_fp["config_sha256"]}
    legacy_preroll = _preroll(packet, run)
    assert (
        _check_forward(
            f.verifier,
            packet,
            run,
            jobs,
            None,
            live,
            dep,
            svc,
            canary_receipt=legacy_canary,
            preroll_receipt=legacy_preroll,
        )
        == []
    )
    # A legacy canary-only receipt can carry the whole live-map digest (copied live ConfigMap).
    whole_map_canary = {**legacy_canary, "config_sha256": live_fp["config_sha256"]}
    assert (
        _check_forward(
            f.verifier,
            packet,
            run,
            jobs,
            None,
            live,
            dep,
            svc,
            canary_receipt=whole_map_canary,
            preroll_receipt=legacy_preroll,
        )
        == []
    )
    changed_rendered = f.verifier.config_map_projection_fingerprints(
        {"data": {rendered_key: "true", out_of_band: "true"}}, rendered_keys=keys
    )
    assert any(
        "pre-roll receipt lacks the preserved ConfigMap digest" in e
        for e in _check_forward(
            f.verifier,
            packet,
            run,
            jobs,
            None,
            {
                **live,
                "config_sha256": changed_rendered["config_sha256"],
                "rendered_config_sha256": changed_rendered["rendered_config_sha256"],
            },
            dep,
            svc,
            canary_receipt={**legacy_canary, "config_sha256": changed_rendered["rendered_config_sha256"]},
            preroll_receipt=legacy_preroll,
        )
    )


def test_historical_contract_root_separates_original_contract_from_current_control_code(tmp_path):
    f = _rollback_fixture(tmp_path)
    historical = tmp_path / "historical-contract"
    current = tmp_path / "current-controls"
    for root in (historical, current):
        manifest = root / "backend/deploy/runtime_env.yaml"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_bytes(f.manifest.read_bytes())
        for source in f.verifier.CONTRACT_FILES:
            relative = source.relative_to(f.verifier.ROOT)
            if relative.as_posix() == "backend/deploy/runtime_env.yaml":
                continue
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"contract:{relative}\n")
    original = f.verifier.contract_fingerprint(historical / "backend/deploy/runtime_env.yaml", root=historical)
    changed_control = current / "backend/scripts/verify_pusher_promotion_evidence.py"
    changed_control.write_text("# current verifier control code\n")
    assert f.verifier.contract_fingerprint(current / "backend/deploy/runtime_env.yaml", root=current) != original
    assert f.verifier.contract_fingerprint(historical / "backend/deploy/runtime_env.yaml", root=historical) == original


def test_preroll_digest_receipt_binds_run_attempt_transition_and_prior_baseline(tmp_path):
    f = _rollback_fixture(tmp_path)
    receipt, live, dep, svc, run, jobs, canary = _forward_evidence(f.packet)
    good = _preroll(f.packet, run)
    assert f.verifier.verify_preroll_receipt(f.packet, run, good) == []
    # Never carries ConfigMap contents or extra fields.
    with_contents = {**good, "config_contents": {"UNRELATED_SETTING": "old"}}
    assert any("unexpected fields" in e for e in f.verifier.verify_preroll_receipt(f.packet, run, with_contents))
    for bad, match in (
        (_preroll(f.packet, run, run_id=999), "run_id"),
        (_preroll(f.packet, run, run_attempt=2), "run_attempt"),
        (_preroll(f.packet, run, workflow_sha="d" * 40), "workflow_sha"),
        (_preroll(f.packet, run, forward_digest="sha256:" + "8" * 64), "forward_digest"),
        (_preroll(f.packet, run, prior_config_sha256="sha256:" + "7" * 64), "prior_config_sha256"),
        (_preroll(f.packet, run, prior_generation=9), "prior_generation"),
        (_preroll(f.packet, run, prior_template_sha256="sha256:" + "6" * 64), "prior_template_sha256"),
        (_preroll(f.packet, run, prior_deployment_uid="other-uid"), "prior_deployment_uid"),
    ):
        errors = f.verifier.verify_preroll_receipt(f.packet, run, bad)
        assert any(match in e for e in errors), (match, errors)
    assert any("missing" in e for e in f.verifier.verify_preroll_receipt(f.packet, run, None))
    # Artifact and evidence checks fail closed when the pre-roll receipt is absent.
    assert any("pre-roll" in e for e in f.verifier.verify_forward_artifact(f.packet, run, jobs, receipt, None, None))
    assert any(
        "pre-roll" in e
        for e in _check_forward(f.verifier, f.packet, run, jobs, receipt, live, dep, svc, preroll_receipt=None)
    )


def test_preroll_receipt_authenticates_changed_and_unchanged_forward_maps(tmp_path):
    f = _rollback_fixture(tmp_path)
    # Unchanged shared ConfigMap: forward hash == authenticated pre-roll hash.
    receipt, live, dep, svc, run, jobs, canary = _forward_evidence(f.packet)
    assert receipt["config_sha256"] == f.packet["prior_live_config_sha256"]
    assert f.verifier.verify_preroll_receipt(f.packet, run, _preroll(f.packet, run)) == []
    assert _check_forward(f.verifier, f.packet, run, jobs, receipt, live, dep, svc) == []
    # Changed shared ConfigMap: authenticated pre-roll receipt still matches the recorded prior hash,
    # while forward receipt/canary independently authenticates the new forward map.
    changed_receipt, changed_live, changed_dep, changed_svc, changed_run, changed_jobs, changed_canary = (
        _forward_evidence(f.packet, shared_data={"UNRELATED_SETTING": "new-forward-value"})
    )
    preroll = _preroll(f.packet, changed_run)
    assert preroll["prior_config_sha256"] != changed_receipt["config_sha256"]
    assert f.verifier.verify_preroll_receipt(f.packet, changed_run, preroll) == []
    assert (
        _check_forward(
            f.verifier, f.packet, changed_run, changed_jobs, changed_receipt, changed_live, changed_dep, changed_svc
        )
        == []
    )
    # Missing final receipt uses the canary receipt's authenticated config hash, not live inference.
    no_final_receipt, no_final_live, no_final_dep, no_final_svc, no_final_run, no_final_jobs, no_final_canary = (
        _forward_evidence(f.packet, receipt=False, shared_data={"UNRELATED_SETTING": "new-forward-value"})
    )
    assert no_final_canary["config_sha256"] == no_final_receipt["config_sha256"] if no_final_receipt else True
    assert (
        _check_forward(
            f.verifier,
            f.packet,
            no_final_run,
            no_final_jobs,
            None,
            no_final_live,
            no_final_dep,
            no_final_svc,
            canary_receipt=no_final_canary,
            forward_template_sha256=no_final_live["live_pod_template_sha256"],
        )
        == []
    )
    no_canary_config = {k: v for k, v in no_final_canary.items() if k != "config_sha256"}
    assert any(
        "canary receipt lacks" in e
        for e in _check_forward(
            f.verifier,
            f.packet,
            no_final_run,
            no_final_jobs,
            None,
            no_final_live,
            no_final_dep,
            no_final_svc,
            canary_receipt=no_canary_config,
            forward_template_sha256=no_final_live["live_pod_template_sha256"],
        )
    )
