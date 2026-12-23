"""Workflow-level regression tests for Pusher artifact promotion and live gates."""

from __future__ import annotations

import json
import re
import runpy
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
MANUAL = (ROOT / ".github/workflows/gcp_backend_pusher.yml").read_text(encoding="utf-8")
AUTO = (ROOT / ".github/workflows/gcp_backend_pusher_auto_deploy.yml").read_text(encoding="utf-8")


def test_prod_semantic_probe_finishes_before_canary_recording_rechecks_listen():
    workflow = yaml.safe_load(MANUAL)
    step = next(
        step
        for step in workflow['jobs']['deploy']['steps']
        if step.get('name') == 'Exercise isolated production Pusher finalization semantics'
    )
    script = step['run']
    probe = script.index('python3 backend/scripts/pusher_semantic_probe.py')
    record = script.index('python3 backend/scripts/pusher_prod_canary.py record-canary')
    verify = script.index('python3 backend/scripts/verify_pusher_promotion_evidence.py')
    assert probe < record < verify
    assert '--listener-receipt pusher-prod-canary-listener-receipt.json' in script[record:verify]


def test_dev_semantic_probe_uses_the_cluster_service_for_streaming_and_readback():
    workflow = yaml.safe_load(AUTO)
    step = next(
        step
        for step in workflow['jobs']['deploy']['steps']
        if step.get('name') == 'Probe deployed development Pusher finalization semantics'
    )
    script = step['run']
    commands = [shlex.split(line) for line in script.replace('\\\n', ' ').splitlines() if line.strip()]
    probe = next(command for command in commands if 'backend/scripts/pusher_semantic_probe.py' in command)
    assert probe[probe.index('--api-url') + 1] == 'http://127.0.0.1:18080'
    assert '--allow-local-http' in probe
    forward = next(command for command in commands if command[0] == 'kubectl' and 'port-forward' in command)
    assert forward[:5] == ['kubectl', '--context', '$producer_context', '-n', 'dev-omi-backend']
    assert 'service/dev-omi-backend-listen' in forward
    assert '18080:8080' in forward
    assert '--address=127.0.0.1' in forward
    assert 'pods --subresource=portforward' in script
    assert 'producer_environment_mismatch' in script
    assert script.index('if [[ "$ready" != true ]]') < script.index('backend/scripts/firebase_release_probe_token.py')
    assert 'kill "$port_forward_pid"' in script and 'wait "$port_forward_pid"' in script


def _write_stub(path: Path, body: str) -> None:
    path.write_text('#!/bin/sh\n' + body)
    path.chmod(0o755)


def _run_dev_probe_step(tmp_path: Path, *, stages: list[str], generations: list[int | str]):
    """Run the real probe step with kubectl/curl/python3/jq-free stubs.

    `stages` is what each probe attempt reports (PASS or a failure stage);
    `generations` is what each read of the listen Deployment's generation returns.
    """
    workflow = yaml.safe_load(AUTO)
    step = next(
        step
        for step in workflow['jobs']['deploy']['steps']
        if step.get('name') == 'Probe deployed development Pusher finalization semantics'
    )
    script = step['run'].replace('${{ vars.GCP_PROJECT_ID }}', 'based-hardware-dev').replace('${{ vars.ENV }}', 'dev')
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (tmp_path / 'stages').write_text('\n'.join(stages) + '\n')
    (tmp_path / 'generations').write_text('\n'.join(str(g) for g in generations) + '\n')
    # Each stub pops the next line of its scenario file.
    pop = 'n=$(cat "$STATE/$1.count" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$STATE/$1.count"; sed -n "${n}p" "$STATE/$1"'
    _write_stub(bin_dir / 'pop', pop + '\n')
    _write_stub(
        bin_dir / 'kubectl',
        'case "$*" in\n'
        '  "config current-context") echo gke_based-hardware-dev_us-central1_c;;\n'
        '  *"auth can-i"*) echo yes;;\n'
        '  *port-forward*) trap "exit 0" TERM; echo "Forwarding from 127.0.0.1:18080 -> 8080"; while :; do sleep 0.1; done;;\n'
        '  *"get deploy/dev-omi-backend-listen"*) pop generations;;\n'
        '  *"rollout status"*) exit 0;;\n'
        '  *) exit 9;;\n'
        'esac\n',
    )
    _write_stub(bin_dir / 'curl', 'exit 0\n')
    _write_stub(
        bin_dir / 'python3',
        'case "$*" in\n'
        '  *pusher_semantic_probe.py*)\n'
        '    stage=$(pop stages)\n'
        '    if [ "$stage" = PASS ]; then echo \'{"status": "PASS"}\' > pusher-dev-semantic-probe.json; exit 0; fi\n'
        '    printf \'{"status": "FAIL", "failure_stage": "%s", "listen_close_code": 1006}\\n\' "$stage" '
        '> pusher-dev-semantic-probe.json; exit 1;;\n'
        '  *) exit 0;;\n'
        'esac\n',
    )
    # jq is on every hosted runner; resolve the real one so the gate's parsing is exercised.
    jq = shutil.which('jq')
    if jq is None:
        pytest.skip('jq is not installed')
    env = {
        'PATH': f'{bin_dir}:{Path(jq).parent}:/usr/bin:/bin',
        'STATE': str(tmp_path),
        'RUNNER_TEMP': str(tmp_path),
        'GITHUB_RUN_ID': '1',
        'FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT': 'signer@example.invalid',
    }
    result = subprocess.run(['bash', '-c', script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    attempts = int((tmp_path / 'stages.count').read_text()) if (tmp_path / 'stages.count').exists() else 0
    return result, attempts


def test_dev_probe_retries_once_when_listen_rolled_out_mid_probe(tmp_path):
    """2026-10-19/20: six listen_closed_early failures, each 15-17 s after a dev listen helm upgrade."""
    result, attempts = _run_dev_probe_step(tmp_path, stages=['listen_closed_early', 'PASS'], generations=[7, 8])
    assert result.returncode == 0, result.stdout + result.stderr
    assert attempts == 2
    assert 'Pusher probe retried once' in result.stdout
    assert 'listen_close_code=1006' in result.stdout
    assert (tmp_path / 'pusher-dev-semantic-probe.attempt1.json').exists()


@pytest.mark.parametrize(
    'stages,generations',
    [
        (['listen_closed_early', 'PASS'], [7, 7]),  # listen never rolled: a real failure
        (['transcript_mismatch', 'PASS'], [7, 8]),  # any other stage is final
        (['listen_closed_early', 'PASS'], [7, 7, 7]),
        # An unreadable generation on either side is not proof of a rollout.
        (['listen_closed_early', 'PASS'], [7, 'unknown']),
        (['listen_closed_early', 'PASS'], ['unknown', 8]),
    ],
)
def test_dev_probe_does_not_retry_without_a_listen_rollout(tmp_path, stages, generations):
    result, attempts = _run_dev_probe_step(tmp_path, stages=stages, generations=generations)
    assert result.returncode != 0
    assert attempts == 1


def test_dev_probe_retries_at_most_once(tmp_path):
    result, attempts = _run_dev_probe_step(
        tmp_path, stages=['listen_closed_early', 'listen_closed_early', 'PASS'], generations=[7, 8, 9]
    )
    assert result.returncode != 0
    assert attempts == 2


def test_dev_probe_attempt_receipt_is_uploaded():
    workflow = yaml.safe_load(AUTO)
    upload = next(
        step
        for step in workflow['jobs']['deploy']['steps']
        if step.get('name') == 'Upload development Pusher probe diagnostics'
    )
    assert 'pusher-dev-semantic-probe.attempt1.json' in upload['with']['path']


def _bash5() -> str | None:
    """Resolve a bash >= 5, or None when the host has none.

    macOS still ships /bin/bash 3.2, which ACCEPTS the unquoted
    parenthesized ``--format=value(account)`` that bash 5 rejects at
    parse time -- the exact false negative that let run 35536072843's
    regression reach main. Parsing is only meaningful under a bash new
    enough to match the ubuntu runner's.
    """
    candidates = [
        shutil.which("bash"),
        "/opt/homebrew/bin/bash",
        "/usr/local/bin/bash",
        "/usr/bin/bash",
        "/bin/bash",
    ]
    for candidate in dict.fromkeys(entry for entry in candidates if entry):
        try:
            version = subprocess.run([candidate, "--version"], capture_output=True, text=True, check=False).stdout
        except OSError:
            # Broken/architecturally-mismatched bash on PATH: skip it.
            continue
        match = re.search(r"version (\d+)\.", version)
        if match and int(match.group(1)) >= 5:
            return candidate
    return None


def test_embedded_step_scripts_parse_under_the_runners_bash() -> None:
    """Run 35536072843 (2026-09-20): the signer preflight died at bash PARSE
    time -- ``--format=value(account)`` unquoted inside ``$( )`` is a syntax
    error on the ubuntu runner's bash 5 -- before gcloud ever executed, and
    PR checks never run this deploy job's script, so no pre-merge surface
    executed it. Every embedded ``run:`` block must at least parse. macOS's
    /bin/bash 3.2 accepts the construct, so the check runs only under a
    resolved bash >= 5 and skips where none exists; CI's ubuntu runners
    always have one, which is where the enforcement bites."""
    bash = _bash5()
    if bash is None:
        pytest.skip(
            "no bash >= 5 found: macOS /bin/bash 3.2 accepts the unquoted "
            "parenthesized gcloud formats the runner's bash 5 rejects"
        )

    parsed_blocks = 0
    for label, workflow_text in (("auto", AUTO), ("manual", MANUAL)):
        workflow = yaml.safe_load(workflow_text)
        for job_id, job in workflow["jobs"].items():
            for step in job.get("steps") or []:
                script = step.get("run")
                if not isinstance(script, str) or not str(step.get("shell", "bash")).startswith("bash"):
                    continue
                parsed_blocks += 1
                parsed = subprocess.run([bash, "-n"], input=script, capture_output=True, text=True, check=False)
                assert (
                    parsed.returncode == 0
                ), f"{label} jobs.{job_id} [{step.get('name', '?')}]: {parsed.stderr.strip()}"

    # 15 auto + 31 manual blocks at introduction; the floor keeps a YAML
    # reshape from silently scanning nothing.
    assert parsed_blocks >= 40


def test_dev_bake_records_exact_live_identity_only_after_rollout_success() -> None:
    build = AUTO.index("- name: Build and Push Docker image")
    resolve = AUTO.index("PUSHER_IMAGE_DIGEST=\"$(gcloud container images describe", build)
    helm = AUTO.index('image.digest=${PUSHER_IMAGE_DIGEST}')
    rollout = AUTO.index("kubectl -n ${{ vars.ENV }}-omi-backend rollout status")
    report = AUTO.index(
        "backend/scripts/deploy_status_report.py --env ${{ vars.ENV }} --include-gke --gke-service pusher"
    )
    record = AUTO.index("Record exact live development Pusher deployment receipt")
    probe = AUTO.index("Probe deployed development Pusher finalization semantics")
    qualify = AUTO.index("Record development Pusher qualification evidence")
    upload = AUTO.index("Upload development Pusher qualification")

    assert resolve < helm < rollout < report < record < probe < qualify < upload
    assert "pusher_release_receipt.py record-live" in AUTO[record:probe]
    assert '--source-sha "$GITHUB_SHA"' in AUTO[record:probe]
    assert '--digest "$PUSHER_IMAGE_DIGEST"' in AUTO[record:probe]
    assert "pusher-dev-deployment-receipt.json" in AUTO
    assert "--set-string image.tag=" in AUTO
    assert "--set-string image.pullPolicy=IfNotPresent" in AUTO


def test_prod_pusher_requires_successful_dev_attestation_and_never_rebuilds() -> None:
    selection = MANUAL.index("Select development-qualified Pusher digest for production")
    build = MANUAL.index("- name: Build and Push Docker image")
    promotion = MANUAL.index("Promote qualified Pusher digest into the production registry")
    listener_preflight = MANUAL.index("Preflight the active production Listen slot")
    canary_config = MANUAL.index("Create isolated proposed production Pusher ConfigMap")
    helm = MANUAL.index('image.digest=${PUSHER_IMAGE_DIGEST}')

    assert "pusher_image_digest:" in MANUAL
    assert "pusher_dev_qualification_run_id:" in MANUAL
    assert "gh run download" in MANUAL
    assert "verify_pusher_promotion_evidence.py" in MANUAL
    assert '--deployment-receipt "${DEPLOYMENT_RECEIPTS[0]}"' in MANUAL
    assert "Create isolated production Pusher and listener canary" in MANUAL
    assert "pusher_prod_canary.py create-listener" in MANUAL
    assert "--canary-evidence pusher-prod-canary-evidence.json" in MANUAL
    assert "pusher-prod-canary-evidence" in MANUAL
    assert "gcloud container images add-tag --quiet" in MANUAL
    assert selection < listener_preflight < promotion < canary_config < helm
    assert "pusher_prod_canary.py preflight-listener" in MANUAL[listener_preflight:promotion]
    assert "--source-deployment" not in MANUAL
    assert "--source-service" not in MANUAL
    cleanup = MANUAL.index("Remove isolated production Pusher canary")
    assert "env.PUSHER_CANARY_CONFIG != ''" in MANUAL[cleanup : cleanup + 300]
    # Plan B B3: development may skip the build for an admitted backend-pusher
    # digest; production still never builds.
    assert (
        "if: env.SERVICE == 'llm-gateway' || (github.event.inputs.environment != 'prod' "
        "&& github.event.inputs.pusher_role_image_digest == '')" in MANUAL[build - 100 : build + 300]
    )
    assert 'image.tag=${IMAGE_TAG}' not in MANUAL[helm - 300 : helm + 500]


def test_prod_evidence_failure_halts_before_any_registry_or_helm_mutation() -> None:
    selection = MANUAL.index("Select development-qualified Pusher digest for production")
    qualification_verifier = MANUAL.index("verify_pusher_promotion_evidence.py", selection)
    registry_mutation = MANUAL.index("gcloud container images add-tag --quiet")
    canary_verifier = MANUAL.index("verify_pusher_promotion_evidence.py", qualification_verifier + 1)
    config_mutation = MANUAL.index("Apply non-secret pusher runtime config")
    helm_mutation = MANUAL.index("helm -n ${{ vars.ENV }}-omi-backend upgrade --install")

    assert qualification_verifier < registry_mutation < canary_verifier < config_mutation < helm_mutation
    qualification_block = MANUAL[qualification_verifier : qualification_verifier + 900]
    canary_block = MANUAL[canary_verifier : canary_verifier + 1200]
    assert "--phase qualification" in qualification_block
    assert "--phase canary" in canary_block
    assert '--expected-canary-source-sha "$CHECKED_OUT_SHA"' not in qualification_block
    assert '--expected-canary-source-sha "$CHECKED_OUT_SHA"' in canary_block


def test_dev_qualification_runs_real_deployed_semantic_probe_before_recording_pass() -> None:
    signer_preflight = AUTO.index("Validate Firebase probe signer configuration before publishing")
    probe = AUTO.index("Probe deployed development Pusher finalization semantics")
    build = AUTO.index("- name: Build and Push Docker image")
    diagnostics = AUTO.index("Upload development Pusher probe diagnostics")
    qualification = AUTO.index("Record development Pusher qualification evidence")
    upload = AUTO.index("Upload development Pusher qualification")
    probe_block = AUTO[probe:qualification]
    qualification_block = AUTO[qualification:upload]

    assert signer_preflight < build < probe < diagnostics < qualification < upload
    assert (
        "FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT: ${{ vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT }}"
        in AUTO[signer_preflight:build]
    )
    assert "@based-hardware.iam.gserviceaccount.com" in AUTO[signer_preflight:build]
    assert "firebase_release_probe_token.py" in probe_block
    assert "pusher_semantic_probe.py" in probe_block
    assert "--api-url http://127.0.0.1:18080" in probe_block
    assert "--allow-local-http" in probe_block
    assert "FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT: ${{ vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT }}" in probe_block
    assert '--signer-service-account "$FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT"' in probe_block
    assert "--firebase-project based-hardware" in probe_block
    assert "secrets.GCP_CREDENTIALS" not in probe_block
    assert "secrets.GCP_SERVICE_ACCOUNT" not in probe_block
    assert "--signer-credentials-file" not in probe_block
    diagnostics_block = AUTO[diagnostics:qualification]
    assert "if: always()" in diagnostics_block
    assert "pusher-dev-deployment-receipt.json" in diagnostics_block
    assert "pusher-dev-semantic-probe.json" in diagnostics_block
    assert "--semantic-probe-evidence pusher-dev-semantic-probe.json" in qualification_block
    assert "NOT_RUN" not in qualification_block


def test_dev_probe_impersonates_a_named_firebase_project_signer() -> None:
    """7883c816db signed this probe as the lane's based-hardware-dev deploy
    identity while minting for --firebase-project based-hardware; the token
    minter failed closed (signer/project_mismatch) on every run and froze the
    qualification lane -- and with it every production Pusher promotion -- from
    2026-08-31. The signer must be named from
    vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT and impersonated via IAM signJwt:
    a materialized key is forbidden in this backend image builder, and signing
    as the deploy identity is unsatisfiable by construction.
    """
    probe = AUTO.index("Probe deployed development Pusher finalization semantics")
    qualification = AUTO.index("Record development Pusher qualification evidence")
    block = AUTO[probe:qualification]

    assert "FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT: ${{ vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT }}" in block
    assert '--signer-service-account "$FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT"' in block
    assert 'if [[ -z "$FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT" ]]' in block
    assert "secrets.GCP_CREDENTIALS" not in block
    assert "--signer-credentials-file" not in block
    assert "GCP_SERVICE_ACCOUNT" not in AUTO


def test_dev_fails_fast_when_the_deploy_identity_cannot_sign_as_the_named_signer() -> None:
    """Since the named-signer cutover, every run discovered a signJwt denial
    only after a full image build and Helm rollout, then failed at the
    semantic probe -- whether the cause was a rotated credential or a missing
    grant. The pre-publish signer validation must test the signing permission
    itself, fail fast, and name the resolved caller alongside both causes."""
    preflight = AUTO.index("Validate Firebase probe signer configuration before publishing")
    build = AUTO.index("- name: Build and Push Docker image")
    block = AUTO[preflight:build]
    # gcloud has no service-account test-iam-permissions, so the gate proves
    # the grant by signing a throwaway JWT via the real sign-jwt primitive.
    assert "iam service-accounts sign-jwt" in block
    assert "test-iam-permissions" not in block
    assert "roles/iam.serviceAccountTokenCreator" in block
    assert "add-iam-policy-binding" in block
    # The 2026-09-13 -> 09-20 outage was a GCP_CREDENTIALS key rotated to
    # another service account, not a missing grant: the remediation must name
    # the resolved caller and check the identity before prescribing the grant.
    assert "Check the active identity first" in block
    assert "GCP_CREDENTIALS key rotated to another" in block


def test_dev_auto_deploy_skips_retired_dev_grafana_and_still_runs_semantic_probe() -> None:
    record = AUTO.index("Record exact live development Pusher deployment receipt")
    probe = AUTO.index("Probe deployed development Pusher finalization semantics")

    assert record < probe
    assert "monitor.omiapi.com" not in AUTO
    assert "python3 backend/scripts/verify_pusher_live_alert_route.py" not in AUTO


def test_prod_records_runtime_identity_after_rollout_without_calling_workflow_success_state() -> None:
    rollout = MANUAL.index("kubectl -n ${{ vars.ENV }}-omi-backend rollout status")
    live_receipt = MANUAL.index("Record exact live production Pusher deployment receipt")
    upload = MANUAL.index("Upload exact live production Pusher deployment receipt")

    assert rollout < live_receipt < upload
    assert "pusher_release_receipt.py record-live" in MANUAL[live_receipt:upload]
    assert "job.status" not in MANUAL[live_receipt:upload]
    assert "pusher-prod-deployment-receipt.json" in MANUAL[live_receipt:upload]


def test_prod_has_no_blind_rollback_to_an_unqualified_previous_revision() -> None:
    assert "helm rollback" not in MANUAL
    assert "kubectl rollout undo" not in MANUAL


def test_dev_and_prod_validate_semantic_runtime_admission_before_cluster_mutation() -> None:
    dev_admission = AUTO.index('validate-backend-runtime-env.py --env "${{ vars.ENV }}"')
    dev_publish = AUTO.index('docker push "${PUSHER_IMAGE_REPOSITORY}:${GITHUB_SHA::7}"')
    dev_helm = AUTO.index("helm -n ${{ vars.ENV }}-omi-backend upgrade --install")
    prod_admission = MANUAL.index('validate-backend-runtime-env.py --env "${{ vars.ENV }}"')
    prod_publish = MANUAL.index('gcloud container images add-tag --quiet')
    prod_canary = MANUAL.index('backend/scripts/pusher_canary_from_live.py workload')

    assert dev_admission < dev_publish < dev_helm
    assert prod_admission < prod_publish < prod_canary


def test_prod_requires_the_live_finalization_alert_route_before_publishing() -> None:
    prod_alert = MANUAL.index("verify_pusher_live_alert_route.py")
    prod_publish = MANUAL.index("gcloud container images add-tag --quiet")

    assert prod_alert < prod_publish
    assert "monitor.omiapi.com" not in MANUAL
    assert "secrets.MONITOR_GRAFANA_TOKEN" in MANUAL
    assert "secrets.GRAFANA_TOKEN" not in MANUAL
    steps = {step["name"]: step for step in yaml.safe_load(MANUAL)["jobs"]["deploy"]["steps"] if "name" in step}
    assert steps["Verify live finalization alert route before publishing"]["if"] == (
        "env.SERVICE == 'pusher' && github.event.inputs.environment == 'prod'"
    )


def test_prod_rechecks_live_finalization_alerts_after_rollout_before_final_pass() -> None:
    live_receipt = MANUAL.index("Record exact live production Pusher deployment receipt")
    final_alert = MANUAL.index("Reverify live finalization alert route after production rollout")
    final_verify = MANUAL.index("Verify final production Pusher matches the canary-qualified candidate")

    assert live_receipt < final_alert < final_verify
    assert MANUAL.count("verify_pusher_live_alert_route.py") == 2

    steps = {step["name"]: step for step in yaml.safe_load(MANUAL)["jobs"]["deploy"]["steps"] if "name" in step}
    deploy = steps["Deploy Pusher to GKE cluster using Helm"]
    receipt = steps["Record exact live production Pusher deployment receipt"]
    alert = steps["Reverify live finalization alert route after production rollout"]
    final = steps["Verify final production Pusher matches the canary-qualified candidate"]
    marker = 'echo "pusher_helm_attempted=true" >> "$GITHUB_OUTPUT"'
    assert deploy["run"].index(marker) < deploy["run"].index("upgrade --install")
    for step in (receipt, alert, final):
        assert "!cancelled()" in step["if"]
        assert f"steps.{deploy['id']}.outputs.pusher_helm_attempted == 'true'" in step["if"]
        assert "success()" not in step["if"]

    for deploy_outcome, receipt_outcome, error in (
        ("failure", "success", "Pusher Helm deploy or rollout check failed"),
        ("success", "failure", "Pusher Helm upgrade applied, but the live receipt failed"),
    ):
        command = final["run"].replace("${{ steps.deploy-gke.outcome }}", deploy_outcome)
        command = command.replace("${{ steps.pusher-prod-receipt.outcome }}", receipt_outcome)
        result = subprocess.run(["bash", "-e", "-c", command], capture_output=True, text=True)
        assert result.returncode == 1
        assert f"::error::{error}" in result.stdout


def test_prod_http_guard_uses_managed_prometheus_after_rollout() -> None:
    steps = {step["name"]: step for step in yaml.safe_load(MANUAL)["jobs"]["deploy"]["steps"] if "name" in step}
    step = steps["Verify production Pusher HTTP rollout guard"]
    command = step["run"]

    assert "success()" in step["if"]
    assert "pusher_helm_attempted" in step["if"]
    assert "verify_pusher_http_guard.py" in command
    deploy = steps["Deploy Pusher to GKE cluster using Helm"]["run"]
    assert deploy.index("rollout status") < deploy.index("pusher_rollout_completed_at=")
    assert step["env"]["PUSHER_ROLLOUT_COMPLETED_AT"] == "${{ steps.deploy-gke.outputs.pusher_rollout_completed_at }}"
    assert '--rollout-completed-at "$PUSHER_ROLLOUT_COMPLETED_AT"' in command
    assert "--deployment-receipt pusher-prod-deployment-receipt.json" in command
    assert '--project "${{ vars.GCP_PROJECT_ID }}"' in command
    assert "--max-5xx-rate 0.01" in command
    assert MANUAL.count("verify_pusher_http_guard.py") == 1


def test_prod_qualifies_an_isolated_config_then_proves_the_shared_config_is_identical() -> None:
    proposed = MANUAL.index("Create isolated proposed production Pusher ConfigMap")
    canary = MANUAL.index("Create isolated production Pusher and listener canary")
    shared = MANUAL.index("Apply non-secret pusher runtime config")
    final_receipt = MANUAL.index("Record exact live production Pusher deployment receipt")
    final_verify = MANUAL.index("Verify final production Pusher matches the canary-qualified candidate")
    upload = MANUAL.index("Upload exact live production Pusher deployment receipt")

    assert proposed < canary < shared < final_receipt < final_verify
    assert 'backend/scripts/pusher_canary_from_live.py config-map' in MANUAL[proposed:canary]
    assert '--live-config-map prod-omi-backend-config' in MANUAL[proposed:canary]
    assert '--canary-config-map "$PUSHER_CANARY_CONFIG"' in MANUAL[proposed:canary]
    # SCA-4763: only the isolated canary-only producer copies the live config. An
    # ordinary full deploy still renders the proposed config its canary exercises.
    assert (
        'CONFIG_MAP_NAME_OVERRIDE="$PUSHER_CANARY_CONFIG" backend/scripts/deploy-backend-config.sh'
        in MANUAL[proposed:canary]
    )
    assert 'if [[ "$CANARY_ONLY" == \'true\' || "${PUSHER_ROLLBACK:-false}" == \'true\' ]]' in MANUAL[proposed:canary]
    # Ordinary full deploy has both producer flags false; only canary-only and rollback copy live ConfigMap.
    assert 'PUSHER_ROLLBACK: ${{ github.event.inputs.pusher_rollback_packet != \'\' }}' in MANUAL
    assert '--config-map-name "$PUSHER_CANARY_CONFIG"' in MANUAL[canary:shared]
    assert "--phase final" in MANUAL[final_verify:upload]
    assert "--final-deployment-receipt pusher-prod-deployment-receipt.json" in MANUAL[final_verify:upload]
    assert '--expected-canary-source-sha "$CHECKED_OUT_SHA"' in MANUAL[final_verify:upload]


def test_prod_pusher_compares_full_dockerfile_source_closure_not_subset() -> None:
    """The prod freshness check must derive comparison paths from the Dockerfile's
    COPY instructions, not a hardcoded two-directory subset.  Otherwise a change
    to a shared backend module (e.g. backend/utils/apps.py) would silently ship a
    stale digest."""
    assert "verify_pusher_source_closure.py" in MANUAL
    assert "PUSHER_SOURCE_PATHS" in MANUAL
    assert '"${PUSHER_SOURCE_PATHS[@]}"' in MANUAL
    assert MANUAL.index("verify_pusher_source_closure.py") < MANUAL.index("gcloud container images add-tag --quiet")
    # The stale hardcoded subset must not be present.
    assert "backend/pusher backend/charts/pusher" not in MANUAL


def test_prod_pusher_selects_the_closure_by_qualified_repository() -> None:
    """Plan B B3 review: a backend-pusher qualification must compare the role
    image's closure (Dockerfile.roles pusher target), selected by the repository
    the evidence names — not always the fat Dockerfile's closure."""
    assert 'verify_pusher_source_closure.py --image-repository "$DEV_PUSHER_REPOSITORY"' in MANUAL
    # A role-image bake must also be re-qualified when the role Dockerfile moves.
    assert "'backend/Dockerfile.roles'" in AUTO


def test_dev_auto_qualification_covers_every_pusher_dockerfile_source_input() -> None:
    """A source change that can alter the Pusher image must trigger a new dev bake."""
    closure = runpy.run_path(str(ROOT / "backend/scripts/verify_pusher_source_closure.py"))
    source_paths = closure["final_stage_copy_sources"](ROOT / "backend/pusher/Dockerfile")

    for source_path in source_paths:
        # Directory sources need a recursive glob; a single copied file (omi_logging.py) its exact path.
        pattern = f"'{source_path}**'" if source_path.endswith("/") else f"'{source_path}'"
        assert pattern in AUTO, f"development qualification does not trigger for {source_path}"
    assert "'backend/charts/pusher/**'" in AUTO
    assert "'.github/workflows/gcp_backend_pusher.yml'" in AUTO


def test_live_capacity_gate_has_break_glass_hatch() -> None:
    """Every gated surface must have a break-glass hatch (AGENTS.md L122-L129).
    The live surge-capacity gate queries cluster metadata and can fail during an
    urgent rollout, so it must be skippable with confirm-and-reason."""
    gate = MANUAL.index("Verify live Pusher surge capacity and digest render")
    # The if: condition is on the line AFTER the - name: line, not before it.
    gate_if = MANUAL.index("\n        if:", gate)
    assert "github.event.inputs.skip_live_capacity_gate != 'true'" in MANUAL[gate : gate_if + 200]
    assert "skip_live_capacity_gate:" in MANUAL
    assert "break_glass_confirm:" in MANUAL
    assert "break_glass_reason:" in MANUAL
    assert "Record live-capacity-gate break-glass use" in MANUAL


def test_real_config_and_capacity_gates_precede_every_pusher_helm_mutation() -> None:
    auto_config = AUTO.index("verify_pusher_config_references.py")
    auto_live = AUTO.index("verify_pusher_live_deployment_gate.py", auto_config)
    auto_helm = AUTO.index("helm -n ${{ vars.ENV }}-omi-backend upgrade --install")
    assert auto_config < auto_live < auto_helm
    assert "--image \"$PUSHER_IMAGE_REFERENCE\"" in AUTO[auto_live:auto_helm]

    render_only = MANUAL.index("Preflight existing pusher ConfigMap and Secret references")
    apply_config = MANUAL.index("Apply non-secret pusher runtime config")
    reconciled_config = MANUAL.index("Verify reconciled pusher ConfigMap and Secret references")
    live = MANUAL.index("Verify live Pusher surge capacity and digest render", reconciled_config)
    helm = MANUAL.index("helm -n ${{ vars.ENV }}-omi-backend upgrade --install")

    assert render_only < apply_config < reconciled_config < live < helm
    assert "--render-only" in MANUAL[render_only:apply_config]
    assert "--image \"$PUSHER_IMAGE_REFERENCE\"" in MANUAL[live:helm]


def test_prod_canary_reuses_the_workload_identity_bound_shared_ksa() -> None:
    canary = MANUAL.index('Create isolated production Pusher and listener canary')
    rollout = MANUAL.index('kubectl -n prod-omi-backend rollout status "deployment/$PUSHER_CANARY"')
    install = MANUAL[canary:rollout]
    # The ordinary deploy keeps its Helm canary on the shared KSA.
    assert "--set serviceAccount.create=false" in install
    assert "--set-string serviceAccount.name=prod-omi-pusher" in install
    # SCA-4763: the isolated canary copies the live PodTemplate, so it inherits
    # that same shared KSA instead of creating a release-named one.
    assert 'backend/scripts/pusher_canary_from_live.py workload' in install
    assert '--live-deployment prod-omi-pusher' in install


def test_development_qualification_does_not_start_a_second_production_writer():
    production = yaml.load(MANUAL, Loader=yaml.BaseLoader)
    development = yaml.load(AUTO, Loader=yaml.BaseLoader)
    assert set(production['on']) == {'workflow_dispatch'}
    assert 'push' in development['on']
    inputs = production['on']['workflow_dispatch']['inputs']
    assert {'pusher_image_digest', 'pusher_dev_qualification_run_id'} <= inputs.keys()


def test_verify_only_selects_read_only_job_and_shares_dispatch_config():
    jobs = yaml.safe_load(MANUAL)['jobs']
    verify = jobs['pusher-verify-only']
    dispatch = "github.event_name == 'workflow_dispatch' && "
    assert verify['if'] == dispatch + "inputs.pusher_verify_helm_revision != ''"
    assert jobs['deploy']['if'].startswith(dispatch + "inputs.pusher_verify_helm_revision == '' &&")
    assert dispatch + "inputs.pusher_verify_helm_revision == '' &&" in jobs['pusher-image-only']['if']
    assert "github.event.workflow_run.conclusion == 'success'" in jobs['pusher-image-only']['if']
    assert all(jobs['deploy']['permissions'][name] == access for name, access in verify['permissions'].items())
    assert verify['environment'] == 'prod'
    deploy_steps = {step.get('name'): step for step in jobs['deploy']['steps']}
    verify_steps = {step['name']: step for step in verify['steps']}
    compare_step = verify_steps['Compare stored Helm and dispatch ConfigMap to live Pusher']
    bind_lease_inputs = 'Bind shared record token lease rollout inputs'
    assert verify_steps[bind_lease_inputs] == deploy_steps[bind_lease_inputs]
    assert verify['steps'].index(verify_steps[bind_lease_inputs]) < verify['steps'].index(compare_step)
    assert compare_step['env'] == deploy_steps['Apply non-secret pusher runtime config']['env']
    assert (
        verify_steps['Resolve production pusher runtime targets']['run']
        == deploy_steps['Resolve production pusher runtime targets']['run']
    )
    assert verify_steps['Google Auth (prod WIF)']['with'] == deploy_steps['Google Auth (prod WIF)']['with']


@pytest.mark.parametrize('drift', [None, 'template', 'monitor', 'bulk_monitor', 'config'])
def test_verify_only_reports_hashes_and_keys_without_values(monkeypatch, capsys, drift):
    monkeypatch.syspath_prepend(str(ROOT / 'backend/scripts'))
    import verify_pusher_helm_baseline as verifier

    def template(flag):
        env = [{'name': 'MEMORY_ENABLED', 'value': 'on'}, {'name': 'FLAG', 'value': flag}]
        return {'spec': {'containers': [{'name': 'pusher', 'env': env}]}}

    stored = [
        {'kind': 'Deployment', 'metadata': {'name': verifier.RELEASE}, 'spec': {'template': template('stored-value')}},
        *(
            {'kind': 'PodMonitoring', 'metadata': {'name': monitor}, 'spec': {'private': 'monitor-value'}}
            for monitor in verifier.MONITORS
        ),
    ]
    config = {'metadata': {'name': verifier.CONFIG, 'resourceVersion': '123'}, 'data': {'KEY': 'config-value'}}
    commands = {
        (
            'helm',
            '-n',
            verifier.NAMESPACE,
            'get',
            'manifest',
            verifier.RELEASE,
            '--revision',
            '207',
        ): yaml.safe_dump_all(stored),
        ('backend/scripts/deploy-backend-config.sh', '--render-only'): json.dumps(config),
    }
    live = {
        ('deployment', verifier.RELEASE): {
            'metadata': {'generation': 3400, 'annotations': {'deployment.kubernetes.io/revision': '270'}},
            'spec': {'template': template('stored-value')},
        },
        ('configmap', verifier.CONFIG): config,
        **{('podmonitoring', monitor): {'spec': {'private': 'monitor-value'}} for monitor in verifier.MONITORS},
    }
    if drift == 'template':
        live_template = template('live-value')
        live_template['spec']['nodeSelector'] = {'pool': 'private-pool'}
        live['deployment', verifier.RELEASE]['spec']['template'] = live_template
    elif drift in ('monitor', 'bulk_monitor'):
        monitor = verifier.MONITORS[drift == 'bulk_monitor']
        live['podmonitoring', monitor]['spec']['private'] = 'live-monitor-value'
    elif drift == 'config':
        live['configmap', verifier.CONFIG] = {**config, 'data': {'KEY': 'live-config-value'}}

    monkeypatch.setattr(verifier, 'read', lambda _label, *command: commands[command])
    monkeypatch.setattr(verifier, 'live_json', lambda kind, name: live[kind, name])
    monkeypatch.setenv('ENVIRONMENT', 'prod')
    monkeypatch.setenv('HELM_REVISION', '207')
    assert verifier.main() == int(drift is not None)
    output = capsys.readouterr().out
    report = json.loads(output)
    assert report['helm_revision'] == 207
    assert report['deployment_revision'] == '270'
    template_evidence = report['pod_template']
    assert (template_evidence['stored_sha256'] != template_evidence['live_sha256']) == (drift == 'template')
    assert template_evidence['env']['changed'] == (['FLAG'] if drift == 'template' else [])
    if drift == 'template':
        assert 'differing pod fields: nodeSelector' in template_evidence['semantic_difference']
    for name, monitor_drift in zip(verifier.MONITORS, ('monitor', 'bulk_monitor')):
        spec = report['pod_monitoring'][name]
        assert (spec['stored_spec_sha256'] != spec['live_spec_sha256']) == (drift == monitor_drift)
        assert spec['changed'] == (['private'] if drift == monitor_drift else [])
    config_evidence = report['config_map']
    assert (config_evidence['dispatch_sha256'] != config_evidence['live_sha256']) == (drift == 'config')
    assert config_evidence['changed'] == (['KEY'] if drift == 'config' else [])
    assert all(
        value not in output for value in ('stored-value', 'live-value', 'monitor-value', 'config-value', 'private-pool')
    )


def test_protected_pusher_rollback_is_pinned_to_recorded_preroll_and_forward_transition():
    assert "pusher_rollback_packet:" in MANUAL
    assert "verify_pusher_promotion_evidence.py --admit-rollback" in MANUAL
    assert "--verify-rollback-evidence" in MANUAL
    assert "--rollback-packet \"$ROLLBACK_PACKET\"" in MANUAL
    assert "--expected-digest \"$ROLLBACK_DIGEST\"" in MANUAL
    assert "--expected-qualification-run-id \"$ROLLBACK_QUALIFICATION\"" in MANUAL
    assert "service.trafficDistribution=" in MANUAL
    # Current rollback admission remains unavailable to break-glass and image-only modes.
    rollback_validation = MANUAL[
        MANUAL.index("PUSHER_ROLLBACK_PACKET_INPUT") : MANUAL.index("- name: Bind shared record token lease")
    ]
    assert "PUSHER_ROLLBACK_IMAGE_ONLY" in rollback_validation
    assert "PUSHER_ROLLBACK_SKIP_CAPACITY" in rollback_validation
    assert "PUSHER_ROLLBACK_SKIP_LOCK" in rollback_validation
    assert "pusher_rollback_packet requires a prod Pusher dispatch pinned" in rollback_validation
    # Preserve the isolated canary/inverse receipt path for rollback.
    for step in (
        "Stage the canary inverse helper from workflow controls",
        "Prove the canary inverse admission at one replica",
        "Exercise isolated production Pusher finalization semantics",
    ):
        assert step in MANUAL
    assert "PUSHER_ROLLBACK == 'true'" in MANUAL


def test_protected_pusher_rollback_restores_via_helm_and_preserves_shared_configmap():
    assert "--verify-rollback-evidence" in MANUAL
    assert "--verify-rollback-restored" in MANUAL
    assert "RollbackConfig" not in MANUAL
    assert "--rollback-config-plan" not in MANUAL
    assert "Apply selective pre-roll ConfigMap for rollback" not in MANUAL
    assert "rollback-config-patch" not in MANUAL
    assert "rollback-expected-config-sha" not in MANUAL
    assert "PUSHER_CONFIG_APPLIED" not in MANUAL
    apply_config = MANUAL.index("Apply non-secret pusher runtime config")
    helm = MANUAL.index('helm -n ${{ vars.ENV }}-omi-backend upgrade --install')
    helm_check = MANUAL.index("Recheck rollback drift immediately before Helm")
    restored = MANUAL.index("Verify restored Pusher template, explicit env policy and unchanged shared ConfigMap")
    assert "env.PUSHER_ROLLBACK != 'true'" in MANUAL[apply_config - 300 : apply_config + 300]
    assert MANUAL.index("Remove isolated production Pusher canary") < helm_check < helm < restored
    artifact_check = MANUAL.index("--verify-forward-artifact")
    worktree = MANUAL.index('git worktree add --detach "$RUNNER_TEMP/forward-src"')
    record_live = MANUAL.index('forward-src/backend/scripts/pusher_release_receipt.py')
    assert artifact_check < worktree < record_live
    assert "Apply immutable workflow controls to rollback runtime checkout" in MANUAL
    assert 'git worktree add --detach "$RUNNER_TEMP/control-src" "$WORKFLOW_CONTROL_SHA"' in MANUAL
    assert 'cp -a "$RUNNER_TEMP/control-src/.github/actions/." .github/actions/' in MANUAL
    assert 'cp -a "$RUNNER_TEMP/control-src/.github/actions/." "$RUNNER_TEMP/forward-src/.github/actions/"' in MANUAL
    assert 'git worktree add --detach "$RUNNER_TEMP/contract-src" "$DEPLOY_SHA"' in MANUAL
    assert "--contract-root" in MANUAL
    assert 'if [[ "$CANARY_ONLY" == \'true\' || "${PUSHER_ROLLBACK:-false}" == \'true\' ]]' in MANUAL
    for token in (
        "forward-config-sha",
        "forward-template-sha",
        "forward-generation",
        "forward-jobs.json",
        "forward-src/backend/scripts/pusher_release_receipt.py",
        "pusher-prod-canary-evidence",
        "--forward-canary-receipt",
        "--forward-generation",
        "--verify-forward-artifact",
        "Forward deployment receipt upload succeeded but artifact download failed",
        "Forward receipt upload was skipped and pusher-prod-canary-evidence is missing",
        "service.trafficDistribution=",
    ):
        assert token in MANUAL


def test_protected_forward_captures_preroll_receipt_before_mutation_and_rollback_requires_it():
    capture = MANUAL.index("Attest pre-roll Pusher Deployment and shared ConfigMap digests")
    upload = MANUAL.index("Upload pre-roll digest-only receipt")
    canary = MANUAL.index("Create isolated production Pusher and listener canary")
    apply_config = MANUAL.index("Apply non-secret pusher runtime config")
    helm = MANUAL.index("helm -n ${{ vars.ENV }}-omi-backend upgrade --install")
    assert capture < upload < canary < apply_config < helm
    capture_block = MANUAL[capture:upload]
    assert "--write-preroll-receipt" in capture_block
    assert "preroll-deployment.json" in capture_block
    assert "preroll-configmap.json" in capture_block
    assert "preroll-service.json" in capture_block
    upload_block = MANUAL[upload:canary]
    assert "name: pusher-preroll-receipt" in upload_block
    assert "if-no-files-found: error" in upload_block
    assert "continue-on-error" not in upload_block
    assert "env.PUSHER_ROLLBACK != 'true'" in MANUAL[capture - 300 : capture + 300]
    assert "env.CANARY_ONLY != 'true'" in MANUAL[capture - 300 : capture + 300]
    # Rollback requires the digest-only receipt before using the forward source or record-live.
    rollback_start = MANUAL.index("Verify forward deployment evidence and live state for rollback")
    artifact_call = MANUAL.index("--verify-forward-artifact", rollback_start)
    worktree = MANUAL.index('git worktree add --detach "$RUNNER_TEMP/forward-src"', rollback_start)
    record_live = MANUAL.index("forward-src/backend/scripts/pusher_release_receipt.py", rollback_start)
    preroll_download = MANUAL.index("pusher-preroll-receipt", rollback_start)
    assert preroll_download < artifact_call < worktree < record_live
    assert "--forward-preroll-receipt" in MANUAL[rollback_start:worktree]
    assert "Forward pre-roll digest-only receipt artifact is missing" in MANUAL[rollback_start:worktree]
