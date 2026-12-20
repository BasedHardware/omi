from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import subprocess
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from scripts import verify_backend_release_vector as verifier

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPOSITORY_ROOT = BACKEND_DIR.parent
DEPLOY_BACKEND_STACK_ACTION = REPOSITORY_ROOT / '.github/actions/deploy-backend-stack/action.yml'
_GITHUB_SCRIPTS = REPOSITORY_ROOT / '.github' / 'scripts'
if str(_GITHUB_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GITHUB_SCRIPTS))
from workflow_composite_contract import backend_deploy_contract_text as _expand_contract  # noqa: E402


def backend_deploy_contract_text(workflow_name: str) -> str:
    workflow = (REPOSITORY_ROOT / '.github' / 'workflows' / workflow_name).read_text(encoding='utf-8')
    return _expand_contract(workflow, REPOSITORY_ROOT, Path('.github/actions/deploy-backend-stack/action.yml'))


PREFLIGHT_SCRIPT = BACKEND_DIR / 'scripts' / 'preflight-cloud-run-deploy.py'


def _load_preflight():
    spec = importlib.util.spec_from_file_location('preflight_cloud_run_deploy', PREFLIGHT_SCRIPT)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _expectation() -> verifier.DeploymentExpectation:
    return verifier.build_expectation(
        commit_sha='abcdef1234567890',
        deploy_run_id='12345',
        deploy_run_attempt='1',
        project='based-hardware-dev',
        region='us-central1',
        environment='dev',
    )


def test_integration_only_vector_has_no_omitted_consumer_or_gke_reads():
    kwargs = dict(
        commit_sha='d' * 40,
        deploy_run_id='123',
        deploy_run_attempt='1',
        project='based-hardware',
        region='us-central1',
        environment='prod',
        integration_only=True,
        expected_image='gcr.io/based-hardware/backend@sha256:' + 'a' * 64,
    )
    expectation = verifier.build_expectation(**kwargs)
    assert set(expectation.revisions) == {'backend-integration'}
    commands = verifier.build_read_only_commands(expectation, include_listener=False, include_revision_documents=True)
    assert set(commands) == {'cloud_run/backend-integration', 'cloud_run_revision/backend-integration'}
    verifier.assert_commands_are_read_only(commands)
    for changes in (
        {'environment': 'dev'},
        {'project': 'elsewhere'},
        {'commit_sha': 'abcdef1'},
        {'service_images': {'backend-sync': 'x@sha256:' + 'a' * 64}},
    ):
        with pytest.raises(ValueError, match='integration-only'):
            verifier.build_expectation(**{**kwargs, **changes})


def _cloud_run_document(*, revision: str, image: str, environment: str = 'dev') -> dict:
    return {
        'spec': {
            'template': {
                'spec': {
                    'timeoutSeconds': 300,
                    'containers': [{'image': image, 'env': [{'name': 'OMI_ENV_STAGE', 'value': environment}]}],
                }
            }
        },
        'status': {
            'latestCreatedRevisionName': revision,
            'latestReadyRevisionName': revision,
            'traffic': [{'revisionName': revision, 'percent': 100}],
        },
    }


def _cloud_run_revision_document(*, image: str, ready: str = 'True', reason: str = 'Ready') -> dict:
    return {
        'spec': {'containers': [{'image': image}]},
        'status': {'conditions': [{'type': 'Ready', 'status': ready, 'reason': reason}]},
    }


def _documents(expectation: verifier.DeploymentExpectation) -> dict:
    documents = {
        f'cloud_run/{service}': _cloud_run_document(
            revision=revision,
            image=expectation.image,
            environment=expectation.environment,
        )
        for service, revision in expectation.revisions.items()
    }
    documents.update(
        {
            f'cloud_run_revision/{service}': _cloud_run_revision_document(image=expectation.image)
            for service in expectation.revisions
        }
    )
    documents.update(
        {
            'gke/deployment': {
                'metadata': {'name': expectation.listener_deployment, 'generation': 4},
                'spec': {
                    'replicas': 1,
                    'template': {
                        'spec': {
                            'serviceAccountName': expectation.listener_deployment,
                            'containers': [
                                {
                                    'image': expectation.image,
                                    'env': [{'name': 'OMI_ENV_STAGE', 'value': expectation.environment}],
                                }
                            ],
                        }
                    },
                },
                'status': {'observedGeneration': 4, 'availableReplicas': 1, 'updatedReplicas': 1},
            },
            'gke/service': {
                'metadata': {'name': expectation.listener_service},
                'spec': {'type': 'ClusterIP', 'ports': [{'port': 8080}], 'selector': {'app': 'backend'}},
            },
            'gke/endpointslices': {
                'items': [
                    {
                        'metadata': {'labels': {'kubernetes.io/service-name': expectation.listener_service}},
                        'endpoints': [{'addresses': ['10.1.2.3'], 'conditions': {'ready': True}}],
                    }
                ]
            },
        }
    )
    return documents


def test_dev_deploy_migrates_only_exact_legacy_google_client_id_secrets_without_traffic() -> None:
    preflight = _load_preflight()
    legacy_service = {
        'spec': {
            'template': {
                'spec': {
                    'containers': [
                        {
                            'env': [
                                {
                                    'name': 'GOOGLE_CLIENT_ID',
                                    'valueFrom': {'secretKeyRef': {'name': 'GOOGLE_CLIENT_ID', 'key': 'latest'}},
                                },
                                {
                                    'name': 'STT_PRERECORDED_MODEL',
                                    'valueFrom': {'secretKeyRef': {'name': 'STT_PRERECORDED_MODEL', 'key': 'latest'}},
                                },
                            ]
                        }
                    ]
                }
            }
        }
    }
    literal_service = {
        'spec': {'template': {'spec': {'containers': [{'env': [{'name': 'GOOGLE_CLIENT_ID', 'value': 'public'}]}]}}}
    }
    commands: list[list[str]] = []

    def runner(command: list[str], **_kwargs):
        commands.append(command)
        if command[:4] == ['gcloud', 'run', 'services', 'describe']:
            service = command[4]
            document = legacy_service if service == 'backend' else literal_service
            return SimpleNamespace(stdout=json.dumps(document))
        return SimpleNamespace(stdout='')

    migrated = preflight.migrate_legacy_public_bindings(
        services=('backend', 'backend-sync'),
        env='dev',
        project='based-hardware-dev',
        region='us-central1',
        runner=runner,
    )

    assert migrated == ['backend']
    assert commands == [
        [
            'gcloud',
            'run',
            'services',
            'describe',
            'backend',
            '--project=based-hardware-dev',
            '--region=us-central1',
            '--format=json',
        ],
        [
            'gcloud',
            'run',
            'services',
            'update',
            'backend',
            '--project=based-hardware-dev',
            '--region=us-central1',
            '--remove-secrets=GOOGLE_CLIENT_ID,STT_PRERECORDED_MODEL',
            '--no-traffic',
            '--quiet',
        ],
        [
            'gcloud',
            'run',
            'services',
            'describe',
            'backend-sync',
            '--project=based-hardware-dev',
            '--region=us-central1',
            '--format=json',
        ],
    ]


def test_legacy_binding_migration_is_idempotent_after_removal() -> None:
    preflight = _load_preflight()
    state = {'legacy': True}
    updates: list[list[str]] = []

    def runner(command: list[str], **_kwargs):
        if command[:4] == ['gcloud', 'run', 'services', 'describe']:
            entry = (
                {'name': 'GOOGLE_CLIENT_ID', 'valueFrom': {'secretKeyRef': {'name': 'GOOGLE_CLIENT_ID'}}}
                if state['legacy']
                else {'name': 'GOOGLE_CLIENT_ID', 'value': 'public'}
            )
            document = {
                'spec': {
                    'template': {
                        'spec': {
                            'containers': [
                                {'env': [entry]},
                            ]
                        }
                    }
                }
            }
            return SimpleNamespace(stdout=json.dumps(document))
        updates.append(command)
        state['legacy'] = False
        return SimpleNamespace(stdout='')

    first = preflight.migrate_legacy_public_bindings(
        services=('backend',), env='dev', project='based-hardware-dev', region='us-central1', runner=runner
    )
    second = preflight.migrate_legacy_public_bindings(
        services=('backend',), env='dev', project='based-hardware-dev', region='us-central1', runner=runner
    )

    assert first == ['backend']
    assert second == []
    assert updates == [
        [
            'gcloud',
            'run',
            'services',
            'update',
            'backend',
            '--project=based-hardware-dev',
            '--region=us-central1',
            '--remove-secrets=GOOGLE_CLIENT_ID',
            '--no-traffic',
            '--quiet',
        ]
    ]


def test_legacy_binding_migration_rejects_multi_container_services_without_mutation() -> None:
    preflight = _load_preflight()
    commands: list[list[str]] = []
    multi_container_service = {
        'spec': {
            'template': {
                'spec': {
                    'containers': [
                        {'env': []},
                        {
                            'env': [
                                {
                                    'name': 'GOOGLE_CLIENT_ID',
                                    'valueFrom': {'secretKeyRef': {'name': 'GOOGLE_CLIENT_ID'}},
                                }
                            ]
                        },
                    ]
                }
            }
        }
    }

    def runner(command: list[str], **_kwargs):
        commands.append(command)
        return SimpleNamespace(stdout=json.dumps(multi_container_service))

    with pytest.raises(ValueError, match='exactly one application container'):
        preflight.migrate_legacy_public_bindings(
            services=('backend',), env='dev', project='based-hardware-dev', region='us-central1', runner=runner
        )

    assert commands == [
        [
            'gcloud',
            'run',
            'services',
            'describe',
            'backend',
            '--project=based-hardware-dev',
            '--region=us-central1',
            '--format=json',
        ]
    ]


def test_legacy_binding_migration_rejects_mismatched_projects_without_gcloud_calls(tmp_path: Path) -> None:
    preflight = _load_preflight()
    calls: list[list[str]] = []
    # Project admission needs only this scope; unrelated service bindings make
    # parsing the full production manifest dominate this fast boundary test.
    manifest = tmp_path / 'runtime-env.yaml'
    manifest.write_text('environments:\n  prod:\n    compute_project: based-hardware\n')

    with pytest.raises(ValueError, match="prod expects project 'based-hardware'"):
        preflight.migrate_legacy_public_bindings(
            services=('backend',),
            env='prod',
            project='based-hardware-dev',
            region='us-central1',
            manifest_path=manifest,
            runner=lambda command, **_kwargs: calls.append(command),
        )

    assert calls == []


def test_legacy_binding_migration_strips_prod_legacy_bindings() -> None:
    preflight = _load_preflight()
    legacy_service = {
        'spec': {
            'template': {
                'spec': {
                    'containers': [
                        {
                            'env': [
                                {
                                    'name': 'GOOGLE_CLIENT_ID',
                                    'valueFrom': {'secretKeyRef': {'name': 'GOOGLE_CLIENT_ID', 'key': 'latest'}},
                                },
                                {
                                    'name': 'GOOGLE_CLIENT_SECRET',
                                    'valueFrom': {'secretKeyRef': {'name': 'GOOGLE_CLIENT_SECRET', 'key': 'latest'}},
                                },
                            ]
                        }
                    ]
                }
            }
        }
    }
    commands: list[list[str]] = []

    def runner(command: list[str], **_kwargs):
        commands.append(command)
        return SimpleNamespace(stdout=json.dumps(legacy_service))

    migrated = preflight.migrate_legacy_public_bindings(
        services=('backend',),
        env='prod',
        project='based-hardware',
        region='us-central1',
        runner=runner,
    )

    assert migrated == ['backend']
    update = commands[-1]
    assert update[:5] == ['gcloud', 'run', 'services', 'update', 'backend']
    assert '--project=based-hardware' in update
    assert '--no-traffic' in update
    # Only the manifest-declared public setting is stripped; the real secret stays bound.
    assert '--remove-secrets=GOOGLE_CLIENT_ID' in update


def test_prod_deploy_invokes_legacy_binding_migration_before_deploy() -> None:
    text = backend_deploy_contract_text('gcp_backend.yml')

    assert 'preflight-cloud-run-deploy.py' in text
    assert 'for service in $SELECTED_CLOUD_RUN_SERVICES' in text
    assert '--migrate-legacy-public-binding "$service"' in text
    assert 'SELECTED_CLOUD_RUN_SERVICES=backend backend-sync backend-sync-backfill backend-integration' in text
    assert text.index('migrate-legacy-public-binding') < text.index('Deploy ${{ inputs.service }} to Cloud Run')


def test_dev_deploy_invokes_legacy_binding_migration_only_for_dev_services() -> None:
    text = backend_deploy_contract_text('gcp_backend_auto_dev.yml')
    production_text = backend_deploy_contract_text('gcp_backend.yml')

    assert 'environment: development' in text
    assert 'preflight-cloud-run-deploy.py' in text
    assert 'for service in $SELECTED_CLOUD_RUN_SERVICES' in text
    assert '--migrate-legacy-public-binding "$service"' in text
    assert 'SELECTED_CLOUD_RUN_SERVICES=backend backend-sync backend-sync-backfill backend-integration' in text
    assert text.index('migrate-legacy-public-binding') < text.index('Deploy ${{ inputs.service }} to Cloud Run')
    assert '--check-runtime-bindings' in text
    assert text.index('migrate-legacy-public-binding') < text.index('--check-runtime-bindings')
    assert text.index('--check-runtime-bindings') < text.index('Deploy ${{ inputs.service }} to Cloud Run')
    check_bindings = production_text[
        production_text.index('Check development Cloud Run runtime bindings') : production_text.index(
            'Deploy ${{ inputs.service }} to Cloud Run'
        )
    ]
    assert "inputs.deploy_profile == 'auto-dev'" in check_bindings


def test_static_backend_deploys_only_check_the_serving_firestore_schema() -> None:
    composite = (BACKEND_DIR.parent / '.github/actions/firestore-readiness/action.yml').read_text(encoding='utf-8')
    workflows = (
        BACKEND_DIR.parent / '.github/workflows/gcp_backend_auto_dev.yml',
        BACKEND_DIR.parent / '.github/workflows/gcp_backend.yml',
    )

    assert composite.count('backend/scripts/reconcile_firestore_indexes.py') == 2
    assert composite.count('--check-only') == 1
    assert composite.count('--validate-proposal') == 1
    assert '--provision-missing' not in composite
    assert '--proposal-output "$FIRESTORE_PROPOSAL_PATH"' in composite
    assert '--source-commit "$FIRESTORE_SOURCE_COMMIT"' in composite
    assert '--proposal-ttl-seconds 3600' in composite
    assert 'actions/upload-artifact@v7' in composite
    assert 'steps.validate_firestore_proposal.outcome == \'success\'' in composite
    assert 'if-no-files-found: error' in composite
    assert 'retention-days: 1' in composite
    assert 'export_environment_variables: false' in composite
    assert 'create_credentials_file: true' in composite
    assert 'CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE' in composite
    assert 'backend/docs/runbooks/firestore-missing-index.md' in composite

    for workflow in workflows:
        text = workflow.read_text(encoding='utf-8')
        assert 'backend/scripts/reconcile_firestore_indexes.py' not in text
        assert '--check-only' not in text
        assert 'uses: ./.github/firestore-workflow/.github/actions/firestore-readiness' in text
        assert 'ref: ${{ github.workflow_sha }}' in text
        assert 'path: .github/firestore-workflow' in text
        assert 'project_id: ${{ vars.RUNTIME_GCP_PROJECT_ID }}' in text
        assert 'service_account: omi-ci-index-check@based-hardware.iam.gserviceaccount.com' in text
        assert 'workloadIdentityPools/omi-gha-deploy-' in text
        assert 'GCP_FIRESTORE_READONLY_CREDENTIALS' not in text
        assert re.search(
            r"(?m)^    needs: (?:firestore_readiness|\[[^\]\n]*\bfirestore_readiness\b[^\]\n]*\])$",
            text,
        )


def test_dev_firestore_readiness_requires_read_only_credentials_for_the_runtime_project() -> None:
    workflow = BACKEND_DIR.parent / '.github/workflows/gcp_backend_auto_dev.yml'
    text = workflow.read_text(encoding='utf-8')
    readiness = text.split('\n  firestore_readiness:\n', 1)[1].split('\n  deploy:\n', 1)[0]
    composite = (BACKEND_DIR.parent / '.github/actions/firestore-readiness/action.yml').read_text(encoding='utf-8')

    assert "verify_credential_project: 'true'" in readiness
    assert 'Verify read-only Firestore credentials target the runtime project' in composite
    assert "if: inputs.verify_credential_project == 'true'" in composite
    assert 'RUNTIME_GCP_PROJECT_ID: ${{ inputs.project_id }}' in composite
    assert 'credential_project="$(gcloud config get-value project 2>/dev/null)"' in composite
    assert '"$credential_project" != "$RUNTIME_GCP_PROJECT_ID"' in composite
    assert composite.index('Google Auth for read-only Firestore inventory') < composite.index(
        'Verify read-only Firestore credentials target the runtime project'
    )
    assert composite.index('Verify read-only Firestore credentials target the runtime project') < composite.index(
        'Verify serving Firestore indexes'
    )


def test_static_firestore_index_migration_is_approved_and_main_scoped() -> None:
    """Schema writes remain pinned, confirmed and environment-protected.

    SCA-2225: a pending automatic prod migration blocked the release owner's
    pinned reconcile for three hours. Push validates locally and reports an
    owned pending deadline; the explicit release dispatch retains all guards.
    Development still applies automatically under its shared manual/dev lock.
    """

    workflow = BACKEND_DIR.parent / '.github/workflows/gcp_firestore_indexes.yml'
    text = workflow.read_text(encoding='utf-8')
    resolved_environment = "${{ github.event.inputs.environment }}"

    assert 'workflow_dispatch:' in text
    assert 'APPLY_FIRESTORE_INDEXES' in text
    assert 'if [[ "$EVENT_NAME" != "workflow_dispatch" || "$CONFIRMATION" != "APPLY_FIRESTORE_INDEXES" ]]; then' in text
    assert 'elif [[ "$EVENT_NAME" != "push" ]]; then' not in text
    assert '\nconcurrency:' not in text
    assert 'SCHEMA_PENDING source=$GITHUB_SHA owner=release-owner deadline=$deadline' in text
    assert "github.ref == 'refs/heads/main'" in text
    assert "  push:\n    branches: [ \"main\" ]\n    paths:\n      - 'firestore.indexes.json'\n" in text
    # Manual environments are validated before auth; each writer acquires the
    # exact environment group without locking credential-free push/PR checks.
    assert f'group: firestore-schema-{resolved_environment}' in text
    assert f'environment: {resolved_environment}' in text
    assert 'group: deploy-backend-stack-' not in text
    assert 'environment: ${{ github.event.inputs.environment }}' in text
    assert 'ref: ${{ github.sha }}' in text
    assert 'git rev-parse HEAD' in text
    assert 'if [[ "$checked_sha" != "$GITHUB_SHA" ]]; then' in text
    # Both lanes authenticate keylessly: prod through omi-gha-deploy-prod, development
    # through omi-gha-deploy-dev. No JSON key is passed.
    assert 'secrets.GCP_CREDENTIALS' not in text
    assert 'omi-gha-deploy-prod/providers/github' in text
    assert 'omi-gha-deploy-dev/providers/github' in text
    composite = text.split('\n  reconcile_composite_indexes:', 1)[1].split(
        '\n  reconcile_development_composite_indexes:', 1
    )[0]
    # Development converges its own schema on the same merge. It is a separate
    # job precisely so the reviewed production migration above keeps its gate;
    # assert the two lanes stay one-apply-each rather than counting globally.
    development = text.split('\n  reconcile_development_composite_indexes:', 1)[1].split(
        '\n  reject_nonprod_field_exemptions:', 1
    )[0]
    field_exemptions = text.split('\n  apply_field_exemptions:', 1)[1]

    assert composite.count('--provision-missing') == 1
    assert development.count('--provision-missing') == 1
    assert '--provision-missing \\\n            --dry-run' not in text
    assert composite.count('--dry-run') == 1
    assert development.count('--dry-run') == 1
    assert 'vars.RUNTIME_GCP_PROJECT_ID' in text

    # The development lane must never bind production, and must not be able to
    # run from a manual dispatch that selected prod.
    assert 'environment: development' in development
    assert 'group: firestore-schema-development' in development
    assert "github.event_name == 'push'" in development
    assert 'environment: prod' not in development
    assert 'github.event.inputs.environment' not in development
    assert 'reconcile_firestore_field_exemptions.py' not in development

    plan_step = '- name: Show create-only Firestore schema plan'
    apply_step = '- name: Apply approved Firestore schema plan and wait for readiness'
    verification_step = '- name: Verify dispatched Firestore control plane'
    plan = composite.split(plan_step, 1)[1].split(apply_step, 1)[0]
    apply = composite.split(apply_step, 1)[1]
    assert text.index(verification_step) < text.index(plan_step)
    assert text.index(plan_step) < text.index(apply_step)
    assert '--provision-missing' not in plan
    assert '--dry-run' in plan
    assert '--dry-run' in plan
    assert '--dry-run' not in apply
    assert 'timeout-minutes: 240' in composite
    assert 'timeout-minutes: 240' in development
    assert '--timeout-seconds 10800' in apply
    assert '--timeout-seconds 10800' in development

    # Firestore documents `gcloud firestore indexes fields update --disable-indexes`
    # as an explicit field override that does not affect composites. Keep that
    # destructive operation manual/prod-only and distinct from the monotone lane.
    assert "github.event.inputs.operation == 'field-exemptions'" in field_exemptions
    assert "github.event.inputs.environment == 'prod'" in field_exemptions
    assert 'environment: prod' in field_exemptions
    assert 'APPLY_FIRESTORE_FIELD_EXEMPTIONS' in field_exemptions
    assert field_exemptions.count('--dry-run') == 1
    assert field_exemptions.count('--apply') == 1
    assert '--confirmation APPLY_FIRESTORE_FIELD_EXEMPTIONS' in field_exemptions
    assert 'reconcile_firestore_field_exemptions.py' in composite
    assert '--check-only' in composite


def test_static_manual_deploy_requires_an_admitted_main_source() -> None:
    workflow = BACKEND_DIR.parent / '.github/workflows/gcp_backend.yml'
    text = workflow.read_text(encoding='utf-8')
    readiness = text.split('\n  firestore_readiness:\n', 1)[1].split('\n  deploy:\n', 1)[0]
    deploy = text.split('\n  deploy:\n', 1)[1]

    assert 'release_sha:' in text
    assert 'github.event.inputs.branch' not in text
    assert 'Checkout current main for source admission' in readiness
    assert 'git merge-base --is-ancestor "$DEPLOY_SHA" "$main_sha"' in readiness
    assert (
        'actions/workflows/release-eligibility.yml/runs?event=push&branch=main&status=completed&head_sha=${DEPLOY_SHA}'
        in readiness
    )
    assert '.github/scripts/verify_backend_release_admission.py' in readiness
    assert "printf 'admitted_sha=%s\\n' \"$DEPLOY_SHA\" >> \"$GITHUB_OUTPUT\"" in readiness
    assert 'admitted_sha: ${{ needs.firestore_readiness.outputs.admitted_sha }}' in deploy
    assert readiness.index('Verify exact admitted main source') < readiness.index('Verify serving Firestore indexes')
    assert 'secrets.GCP_CREDENTIALS' not in readiness


def test_static_release_vector_verify_binds_the_workflow_short_sha() -> None:
    # git rev-parse --short=7 HEAD can extend past seven characters; the verifier
    # must receive the exact short SHA the workflow used to tag the image and
    # revision suffix, so it does not reject a correctly deployed release whose
    # 7-character prefix is ambiguous. Every release-vector verify call in the
    # backend deploy workflows must pass --short-sha bound to image-tag output.
    workflows = (
        'gcp_backend.yml',
        'gcp_backend_auto_dev.yml',
    )
    for workflow_name in workflows:
        text = backend_deploy_contract_text(workflow_name)
        assert 'verify_backend_release_vector.py' in text, f'{workflow_name} must invoke the release-vector verifier'
        # Count verify invocations and the --short-sha wiring; require a 1:1 match.
        invocations = text.count('verify_backend_release_vector.py') - text.count('--preflight-listen-slot-a')
        wired = text.count('--short-sha "${{ steps.image-tag.outputs.short_sha }}"')
        assert invocations == wired, (
            f'{workflow_name}: {invocations} release-vector verify call(s) but '
            f'{wired} --short-sha wiring(s); each verify must bind the workflow short SHA'
        )


def test_prod_all_targets_checks_the_listen_route_before_deployment():
    action = DEPLOY_BACKEND_STACK_ACTION.read_text()
    auth = action.index('- name: Set up gcloud')
    guard = action.index('- name: Verify production all-targets deploy can write Listen slot A')
    repair = action.index('PREFLIGHT_ARGS+=(--repair-traffic)')
    assert auth < guard < repair
    step = action[guard : action.index('    - name:', guard + 1)]
    assert "inputs.runtime_env == 'prod' && inputs.deploy_targets == 'all'" in step
    assert 'verify_backend_release_vector.py" --preflight-listen-slot-a' in step


@pytest.mark.parametrize('slot_b_serving', [False, True])
def test_slot_a_preflight_reads_only_the_live_route(monkeypatch, capsys, slot_b_serving):
    from scripts.listen_canary_routes import SECOND_SLOT
    from tests.unit.test_listen_canary_routes import snapshot

    route = snapshot()
    if slot_b_serving:
        route['pathMatchers'][0]['pathRules'][0]['service'] = SECOND_SLOT
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=json.dumps(route))

    monkeypatch.setattr(sys, 'argv', ['verify_backend_release_vector.py', '--preflight-listen-slot-a'])
    monkeypatch.setattr(verifier.subprocess, 'run', run)
    assert verifier.main() == int(slot_b_serving)
    assert calls == [
        [
            'gcloud',
            'compute',
            'url-maps',
            'describe',
            'custom-domains-49a4',
            '--global',
            '--project=based-hardware',
            '--format=json',
        ]
    ]
    assert ('slot B is serving' in capsys.readouterr().err) == slot_b_serving


@pytest.mark.parametrize('slot_b_serving', [False, True])
def test_slot_a_preflight_allows_independent_listend_on_v4_listen(monkeypatch, capsys, slot_b_serving):
    from scripts.listen_canary_routes import BACKEND_ROOT, HOST, INCUMBENT, RULE_PATHS, SECOND_SLOT, URL_MAP

    listend = BACKEND_ROOT + 'custom-domains-api-omi-me-listend-49a4-be'
    active_slot = SECOND_SLOT if slot_b_serving else INCUMBENT
    route = {
        'name': URL_MAP,
        'fingerprint': 'live',
        'hostRules': [{'hosts': [HOST], 'pathMatcher': 'api'}],
        'pathMatchers': [
            {
                'name': 'api',
                'routeRules': [
                    {
                        'priority': idx,
                        'matchRules': [{'fullPathMatch': path}],
                        'service': listend if path == '/v4/listen' else active_slot,
                    }
                    for idx, path in enumerate(sorted(RULE_PATHS), start=10)
                ],
            }
        ],
    }

    monkeypatch.setattr(sys, 'argv', ['verify_backend_release_vector.py', '--preflight-listen-slot-a'])
    monkeypatch.setattr(
        verifier.subprocess, 'run', lambda command, **kwargs: SimpleNamespace(returncode=0, stdout=json.dumps(route))
    )
    assert verifier.main() == int(slot_b_serving)
    assert ('slot B is serving' in capsys.readouterr().err) == slot_b_serving


def test_expectation_binds_commit_to_deploy_run_revision_and_image() -> None:
    expectation = _expectation()

    assert expectation.image == 'gcr.io/based-hardware-dev/backend:abcdef1'
    assert expectation.revisions['backend-sync'] == 'backend-sync-abcdef1-12345-1'
    assert expectation.listener_deployment == 'dev-omi-backend-listen'


def test_expectation_derives_a_prod_vector_with_the_matching_environment() -> None:
    expectation = verifier.build_expectation(
        commit_sha='abcdef1234567890',
        deploy_run_id='54321',
        deploy_run_attempt='2',
        project='based-hardware',
        region='us-central1',
        environment='prod',
    )

    assert expectation.image == 'gcr.io/based-hardware/backend:abcdef1'
    assert expectation.revisions['backend'] == 'backend-abcdef1-54321-2'
    assert expectation.listener_deployment == 'prod-omi-backend-listen'
    assert verifier.evaluate(expectation, _documents(expectation)) == []


def test_expectation_uses_the_immutable_release_record_image_when_provided() -> None:
    recorded_image = 'gcr.io/based-hardware/backend@sha256:' + 'a' * 64

    expectation = verifier.build_expectation(
        commit_sha='abcdef1234567890',
        deploy_run_id='54321',
        deploy_run_attempt='2',
        project='based-hardware',
        region='us-central1',
        environment='prod',
        expected_image=recorded_image,
    )

    assert expectation.image == recorded_image


def test_expectation_uses_the_workflow_short_sha_when_ambiguous() -> None:
    # git rev-parse --short=7 HEAD can return 8+ characters when the 7-character
    # prefix is ambiguous; the workflow tags the image with that longer suffix.
    # The verifier must bind to the workflow's exact short SHA rather than a
    # naive 7-character truncation of the commit SHA.
    expectation = verifier.build_expectation(
        commit_sha='abcdef1234567890',
        short_sha='abcdef12',
        deploy_run_id='12345',
        deploy_run_attempt='1',
        project='based-hardware-dev',
        region='us-central1',
        environment='dev',
    )

    assert expectation.image == 'gcr.io/based-hardware-dev/backend:abcdef12'
    assert expectation.revisions['backend'] == 'backend-abcdef12-12345-1'
    assert verifier.evaluate(expectation, _documents(expectation)) == []


def test_expectation_rejects_a_short_sha_that_is_not_a_prefix() -> None:
    with pytest.raises(ValueError, match='short SHA must be a prefix of the commit SHA'):
        verifier.build_expectation(
            commit_sha='abcdef1234567890',
            short_sha='deadbeef',
            deploy_run_id='12345',
            deploy_run_attempt='1',
            project='based-hardware-dev',
            region='us-central1',
            environment='dev',
        )


def test_expectation_rejects_a_malformed_short_sha() -> None:
    with pytest.raises(ValueError, match='short SHA must be a hexadecimal value'):
        verifier.build_expectation(
            commit_sha='abcdef1234567890',
            short_sha='abcdefg',
            deploy_run_id='12345',
            deploy_run_attempt='1',
            project='based-hardware-dev',
            region='us-central1',
            environment='dev',
        )


def test_read_only_commands_are_limited_to_queries() -> None:
    commands = verifier.build_read_only_commands(_expectation())

    verifier.assert_commands_are_read_only(commands)
    assert all('delete' not in ' '.join(command) for command in commands.values())
    assert commands['cloud_run/backend'][:4] == ['gcloud', 'run', 'services', 'describe']


def test_candidate_read_only_commands_describe_each_expected_revision() -> None:
    expectation = _expectation()
    commands = verifier.build_read_only_commands(expectation, include_revision_documents=True)

    verifier.assert_commands_are_read_only(commands)
    assert commands['cloud_run_revision/backend'][:5] == [
        'gcloud',
        'run',
        'revisions',
        'describe',
        expectation.revisions['backend'],
    ]


def test_evaluate_accepts_matching_deployed_composition() -> None:
    expectation = _expectation()

    assert verifier.evaluate(expectation, _documents(expectation)) == []


def test_role_image_opt_in_expects_each_moved_service_at_its_digest() -> None:
    api = 'gcr.io/based-hardware-dev/backend-api@sha256:' + 'c' * 64
    listen = 'gcr.io/based-hardware-dev/backend-realtime@sha256:' + 'd' * 64
    expectation = verifier.build_expectation(
        commit_sha='abcdef1234567890',
        deploy_run_id='12345',
        deploy_run_attempt='1',
        project='based-hardware-dev',
        region='us-central1',
        environment='dev',
        service_images={'backend': api, 'backend-listen': listen},
    )
    documents = _documents(expectation)
    # Today's image on a moved service is a stale composition, not a pass.
    assert verifier.evaluate(expectation, documents) == [
        f'cloud_run/backend: template image is not {api}',
        f'gke/deployment: template image is not {listen}',
    ]
    documents['cloud_run/backend']['spec']['template']['spec']['containers'][0]['image'] = api
    documents['gke/deployment']['spec']['template']['spec']['containers'][0]['image'] = listen
    assert verifier.evaluate(expectation, documents) == []
    report = verifier.evidence(expectation, documents, [])
    assert report['release_vector']['service_images'] == {'backend': api, 'backend-listen': listen}
    assert report['release_vector']['backend_listen']['image'] == listen


def test_role_image_opt_in_rejects_unknown_services_and_tags() -> None:
    kwargs = dict(
        commit_sha='abcdef1234567890',
        deploy_run_id='12345',
        deploy_run_attempt='1',
        project='based-hardware-dev',
        region='us-central1',
        environment='dev',
    )
    with pytest.raises(ValueError, match='unknown services'):
        verifier.build_expectation(**kwargs, service_images={'pusher': 'x@sha256:' + 'c' * 64})
    with pytest.raises(ValueError, match='digest references'):
        verifier.build_expectation(**kwargs, service_images={'backend': 'gcr.io/p/backend-api:abcdef1'})


def test_evaluate_fails_closed_when_a_stale_revision_is_serving() -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    documents['cloud_run/backend']['status']['latestReadyRevisionName'] = 'backend-old'
    documents['cloud_run/backend']['status']['traffic'] = [{'revisionName': 'backend-old', 'percent': 100}]
    documents['gke/deployment']['status']['availableReplicas'] = 0
    documents['gke/deployment']['status']['updatedReplicas'] = 0

    errors = verifier.evaluate(expectation, documents)

    assert 'cloud_run/backend: latest ready revision is not backend-abcdef1-12345-1' in errors
    assert 'cloud_run/backend: expected revision does not receive 100% traffic' in errors
    assert 'gke/deployment: desired replicas are not all available' in errors
    assert 'gke/deployment: desired replicas are not all updated' in errors


def test_evaluate_rejects_a_partial_cloud_run_traffic_apply() -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    documents['cloud_run/backend-sync']['status']['traffic'] = [{'revisionName': 'backend-sync-old', 'percent': 100}]

    errors = verifier.evaluate(expectation, documents)

    assert errors == ['cloud_run/backend-sync: expected revision does not receive 100% traffic']


def test_candidate_evaluation_accepts_ready_revision_before_traffic_promotion() -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    for service, revision in expectation.revisions.items():
        documents[f'cloud_run/{service}']['status'].update(
            {
                'latestCreatedRevisionName': revision,
                'latestReadyRevisionName': f'{service}-old',
                'traffic': [{'revisionName': f'{service}-old', 'percent': 100}],
            }
        )
        documents[f'cloud_run_revision/{service}'] = _cloud_run_revision_document(
            image=expectation.image,
            ready='True',
            reason='Retired',
        )

    errors = verifier.evaluate(expectation, documents, require_serving_traffic=False)

    assert errors == []

    serving_errors = verifier.evaluate(expectation, documents)
    assert 'cloud_run/backend: latest ready revision is not backend-abcdef1-12345-1' in serving_errors
    assert 'cloud_run/backend: expected revision does not receive 100% traffic' in serving_errors


def test_candidate_evaluation_accepts_a_tagged_candidate_with_omitted_percent() -> None:
    """Regression for run 29891331283: Cloud Run serializes a tagged, no-allocation
    candidate revision with ``percent: null`` (effective 0%). The verifier must read
    an omitted/null percent as zero, not as pre-promotion traffic. Mirrors the exact
    failed-development shape: prior serving revision at 100% plus the Ready candidate
    with an omitted percent.
    """
    expectation = _expectation()
    documents = _documents(expectation)
    for service, revision in expectation.revisions.items():
        documents[f'cloud_run/{service}']['status'].update(
            {
                'latestCreatedRevisionName': revision,
                'latestReadyRevisionName': f'{service}-old',
                'traffic': [
                    {'revisionName': f'{service}-old', 'percent': 100},
                    {'revisionName': revision, 'tag': 'candidate', 'percent': None},
                ],
            }
        )
        documents[f'cloud_run_revision/{service}'] = _cloud_run_revision_document(
            image=expectation.image,
            ready='True',
            reason='Retired',
        )

    errors = verifier.evaluate(expectation, documents, require_serving_traffic=False)

    assert errors == []

    # Strict serving verification still rejects the no-traffic candidate until it is promoted to 100%.
    serving_errors = verifier.evaluate(expectation, documents)
    assert 'cloud_run/backend: expected revision does not receive 100% traffic' in serving_errors


@pytest.mark.parametrize(
    ('percent', 'expected_error'),
    (
        (5, 'cloud_run/backend: expected revision carries traffic before promotion'),
        (100, 'cloud_run/backend: expected revision carries traffic before promotion'),
        ('0', 'cloud_run/backend: candidate traffic allocation is ambiguous'),
        (True, 'cloud_run/backend: candidate traffic allocation is ambiguous'),
        (-1, 'cloud_run/backend: candidate traffic allocation is ambiguous'),
    ),
)
def test_candidate_evaluation_rejects_positive_or_ambiguous_candidate_traffic(percent, expected_error: str) -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    for service in expectation.revisions:
        documents[f'cloud_run/{service}']['status']['traffic'] = [
            {'revisionName': f'{service}-old', 'percent': 100},
            {'revisionName': expectation.revisions[service], 'percent': percent},
        ]

    errors = verifier.evaluate(expectation, documents, require_serving_traffic=False)

    assert expected_error in errors


@pytest.mark.parametrize(
    ('mutate', 'expected_error'),
    (
        (
            lambda expectation, documents: documents['cloud_run_revision/backend']['status'].update(
                {'conditions': [{'type': 'Ready', 'status': 'False'}]}
            ),
            'cloud_run/backend: expected revision is not Ready',
        ),
        (
            lambda expectation, documents: documents.pop('cloud_run_revision/backend'),
            'cloud_run/backend: expected revision is not Ready',
        ),
        (
            lambda expectation, documents: documents['cloud_run/backend']['spec']['template']['spec']['containers'][
                0
            ].update({'image': 'gcr.io/based-hardware-dev/backend:wrong'}),
            'cloud_run/backend: template image is not gcr.io/based-hardware-dev/backend:abcdef1',
        ),
        (
            lambda expectation, documents: documents['cloud_run/backend']['status'].update(
                {'traffic': [{'revisionName': expectation.revisions['backend'], 'percent': 100}]}
            ),
            'cloud_run/backend: expected revision carries traffic before promotion',
        ),
        (
            lambda expectation, documents: documents['cloud_run/backend']['status'].update(
                {'latestCreatedRevisionName': 'backend-wrong'}
            ),
            'cloud_run/backend: latest created revision is not backend-abcdef1-12345-1',
        ),
    ),
)
def test_candidate_evaluation_rejects_invalid_revision_state(mutate, expected_error: str) -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    for service in expectation.revisions:
        documents[f'cloud_run/{service}']['status']['traffic'] = [{'revisionName': f'{service}-old', 'percent': 100}]

    mutate(expectation, documents)

    assert expected_error in verifier.evaluate(expectation, documents, require_serving_traffic=False)


def test_evaluate_rejects_a_listener_rollout_timeout_when_updated_replicas_lag() -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    documents['gke/deployment']['status']['updatedReplicas'] = 0

    errors = verifier.evaluate(expectation, documents)

    assert 'gke/deployment: desired replicas are not all available' not in errors
    assert 'gke/deployment: desired replicas are not all updated' in errors


def test_retry_derives_a_new_vector_and_accepts_only_the_converged_attempt() -> None:
    first_attempt = _expectation()
    partial_documents = _documents(first_attempt)
    partial_documents['cloud_run/backend-integration']['status']['traffic'] = [
        {'revisionName': 'backend-integration-old', 'percent': 100}
    ]

    retry = verifier.build_expectation(
        commit_sha=first_attempt.commit_sha,
        deploy_run_id=first_attempt.deploy_run_id,
        deploy_run_attempt='2',
        project=first_attempt.project,
        region=first_attempt.region,
        environment=first_attempt.environment,
    )

    assert verifier.evaluate(first_attempt, partial_documents) == [
        'cloud_run/backend-integration: expected revision does not receive 100% traffic'
    ]
    assert retry.revisions['backend-integration'] != first_attempt.revisions['backend-integration']
    assert verifier.evaluate(retry, _documents(retry)) == []


def _lagging_serving_documents(
    expectation: verifier.DeploymentExpectation, service: str = 'backend-integration'
) -> dict:
    """The false-rollback shape from gcp_backend.yml runs 40788118426 / 40795861405:
    the expected revision is Ready and serves 100% of traffic, but the
    service-level latestReadyRevisionName aggregate still names the previous
    revision minutes after the promotion."""
    documents = _documents(expectation)
    documents[f'cloud_run/{service}']['status']['latestReadyRevisionName'] = f'{service}-previous'
    return documents


def _run_main(monkeypatch: pytest.MonkeyPatch, expectation, snapshots, tmp_path: Path, extra_argv=()) -> tuple:
    """Run main() against successive collect_documents snapshots.

    The first collection (the full command set) sees snapshots[0]; every later
    collection (a poll refresh) sees the next snapshot, holding on the last.
    """
    calls: list[set[str]] = []
    index = {'next': 0}

    def fake_collect(commands):
        calls.append(set(commands))
        snapshot = snapshots[min(index['next'], len(snapshots) - 1)]
        index['next'] += 1
        return {key: snapshot[key] for key in commands}

    monkeypatch.setattr(verifier, 'collect_documents', fake_collect)
    evidence_path = tmp_path / 'evidence.json'
    argv = [
        'verify_backend_release_vector.py',
        '--commit-sha',
        expectation.commit_sha,
        '--deploy-run-id',
        expectation.deploy_run_id,
        '--deploy-run-attempt',
        expectation.deploy_run_attempt,
        '--project',
        expectation.project,
        '--region',
        expectation.region,
        '--environment',
        expectation.environment,
        '--evidence-path',
        str(evidence_path),
        *extra_argv,
    ]
    monkeypatch.setattr(sys, 'argv', argv)
    rc = verifier.main()
    report = json.loads(evidence_path.read_text(encoding='utf-8'))
    return rc, report, calls


def test_serving_evaluation_reports_only_the_pointer_error_when_the_revision_is_ready() -> None:
    expectation = _expectation()

    errors = verifier.evaluate(expectation, _lagging_serving_documents(expectation))

    assert errors == ['cloud_run/backend-integration: latest ready revision is not backend-integration-abcdef1-12345-1']


def test_serving_evaluation_fails_a_pointer_mismatch_on_a_not_ready_revision() -> None:
    expectation = _expectation()
    documents = _lagging_serving_documents(expectation)
    documents['cloud_run_revision/backend-integration']['status']['conditions'] = [
        {'type': 'Ready', 'status': 'False', 'reason': 'ContainerHealthy'}
    ]

    errors = verifier.evaluate(expectation, documents)

    assert 'cloud_run/backend-integration: latest ready revision is not backend-integration-abcdef1-12345-1' in errors
    assert 'cloud_run/backend-integration: expected revision is not Ready' in errors


def test_partition_latest_ready_lag_separates_pointer_lag_from_other_errors() -> None:
    expectation = _expectation()
    lag = 'cloud_run/backend-integration: latest ready revision is not backend-integration-abcdef1-12345-1'
    other = 'cloud_run/backend: expected revision does not receive 100% traffic'

    assert verifier.partition_latest_ready_lag(expectation, [lag]) == (['backend-integration'], [])
    assert verifier.partition_latest_ready_lag(expectation, [lag, other]) == (['backend-integration'], [other])
    assert verifier.partition_latest_ready_lag(expectation, [other]) == ([], [other])


def test_collect_documents_fails_closed_when_a_query_stalls(monkeypatch) -> None:
    # A stalled gcloud during the latest-ready poll must surface as a clean
    # RuntimeError (exit 1), never an unbounded subprocess holding the deploy.
    def stalled_run(command, **kwargs):
        assert kwargs.get('timeout') == verifier.QUERY_TIMEOUT_SECONDS, 'queries must carry a subprocess timeout'
        raise subprocess.TimeoutExpired(cmd=command, timeout=kwargs['timeout'])

    monkeypatch.setattr(
        verifier,
        'subprocess',
        SimpleNamespace(run=stalled_run, TimeoutExpired=subprocess.TimeoutExpired),
    )

    with pytest.raises(RuntimeError, match='cloud_run/backend query timed out'):
        verifier.collect_documents({'cloud_run/backend': ['gcloud', 'run', 'services', 'describe', 'backend']})


@pytest.mark.parametrize(('resource', 'check'), [('services', 'cloud_run'), ('revisions', 'cloud_run_revision')])
def test_collect_documents_reports_only_the_check_and_exit_status(monkeypatch, resource, check) -> None:
    result = SimpleNamespace(returncode=17, stdout='private stdout', stderr='private stderr')
    monkeypatch.setattr(verifier.subprocess, 'run', lambda *args, **kwargs: result)

    with pytest.raises(RuntimeError) as error:
        verifier.collect_documents({f'{check}/backend-sync-backfill': ['gcloud', 'run', resource, 'describe']})

    assert str(error.value) == f'{check}/backend-sync-backfill query failed: exit status 17'


def test_latest_ready_poll_refreshes_only_lagging_services_until_convergence() -> None:
    expectation = _expectation()
    converged = _documents(expectation)
    refreshes: list[set[str]] = []

    def collector(commands):
        refreshes.append(set(commands))
        return {key: converged[key] for key in commands}

    outcome = verifier.poll_latest_ready_convergence(
        expectation,
        _lagging_serving_documents(expectation),
        ['backend-integration'],
        wait_seconds=5,
        interval_seconds=0.01,
        collector=collector,
    )

    assert outcome.converged
    assert not outcome.timed_out
    assert refreshes == [{'cloud_run/backend-integration', 'cloud_run_revision/backend-integration'}]
    assert verifier.evaluate(expectation, outcome.documents) == []


def test_latest_ready_poll_retains_the_admitted_traffic_share() -> None:
    service = 'backend'
    expectation = verifier.build_expectation(
        commit_sha='a' * 40,
        deploy_run_id='12345',
        deploy_run_attempt='1',
        project='based-hardware',
        region='us-central1',
        environment='prod',
        cloud_run_service=service,
    )
    lagging = _lagging_serving_documents(expectation, service)
    converged = _documents(expectation)
    for snapshot in (lagging, converged):
        snapshot[f'cloud_run/{service}']['status']['traffic'] = [
            {'revisionName': expectation.revisions[service], 'percent': 90},
            {'revisionName': 'backend-previous', 'percent': 10},
        ]

    outcome = verifier.poll_latest_ready_convergence(
        expectation,
        lagging,
        [service],
        wait_seconds=5,
        interval_seconds=0.01,
        include_listener=False,
        expected_serving_percent=90,
        collector=lambda commands: {key: converged[key] for key in commands},
    )

    assert outcome.converged


def test_latest_ready_poll_times_out_when_the_pointer_never_converges() -> None:
    expectation = _expectation()

    outcome = verifier.poll_latest_ready_convergence(
        expectation,
        _lagging_serving_documents(expectation),
        ['backend-integration'],
        wait_seconds=0.05,
        interval_seconds=0.01,
        collector=lambda _commands: {},
    )

    assert not outcome.converged
    assert outcome.timed_out


def test_latest_ready_poll_stops_when_another_mismatch_appears_mid_poll() -> None:
    expectation = _expectation()
    broken = _lagging_serving_documents(expectation)
    broken['cloud_run/backend-integration']['status']['traffic'] = [
        {'revisionName': 'backend-integration-previous', 'percent': 100}
    ]

    outcome = verifier.poll_latest_ready_convergence(
        expectation,
        _lagging_serving_documents(expectation),
        ['backend-integration'],
        wait_seconds=5,
        interval_seconds=0.01,
        collector=lambda _commands: {key: broken[key] for key in _commands},
    )

    assert not outcome.converged
    assert not outcome.timed_out
    errors = verifier.evaluate(expectation, outcome.documents)
    assert 'cloud_run/backend-integration: expected revision does not receive 100% traffic' in errors


def test_serving_verify_polls_a_lagging_pointer_and_passes_when_it_converges(tmp_path, monkeypatch) -> None:
    expectation = _expectation()

    rc, report, calls = _run_main(
        monkeypatch,
        expectation,
        [_lagging_serving_documents(expectation), _documents(expectation)],
        tmp_path,
        ['--latest-ready-wait-seconds', '5', '--latest-ready-poll-interval-seconds', '0.01'],
    )

    assert rc == 0
    assert report['result'] == 'pass'
    assert report['errors'] == []
    assert len(calls) == 2
    assert calls[1] == {'cloud_run/backend-integration', 'cloud_run_revision/backend-integration'}
    poll_report = report['latest_ready_lag_poll']
    elapsed = poll_report.pop('elapsed_seconds')
    assert poll_report == {
        'services': ['backend-integration'],
        'wait_seconds': 5.0,
        'poll_interval_seconds': 0.01,
        'converged': True,
        'timed_out': False,
    }
    assert 0 <= elapsed < 5


def test_serving_verify_fails_fast_when_the_lagging_revision_is_not_ready(tmp_path, monkeypatch) -> None:
    expectation = _expectation()
    lagging = _lagging_serving_documents(expectation)
    lagging['cloud_run_revision/backend-integration']['status']['conditions'] = [
        {'type': 'Ready', 'status': 'False', 'reason': 'ContainerHealthy'}
    ]

    rc, report, calls = _run_main(
        monkeypatch,
        expectation,
        [lagging],
        tmp_path,
        ['--latest-ready-wait-seconds', '5', '--latest-ready-poll-interval-seconds', '0.01'],
    )

    assert rc == 1
    assert len(calls) == 1, 'a not-Ready revision must fail before any polling'
    assert (
        'cloud_run/backend-integration: latest ready revision is not backend-integration-abcdef1-12345-1'
        in report['errors']
    )
    assert 'cloud_run/backend-integration: expected revision is not Ready' in report['errors']
    assert 'latest_ready_lag_poll' not in report


def test_serving_verify_fails_fast_when_traffic_is_not_on_the_expected_revision(tmp_path, monkeypatch) -> None:
    expectation = _expectation()
    lagging = _lagging_serving_documents(expectation)
    lagging['cloud_run/backend-integration']['status']['traffic'] = [
        {'revisionName': 'backend-integration-previous', 'percent': 100}
    ]

    rc, report, calls = _run_main(
        monkeypatch,
        expectation,
        [lagging],
        tmp_path,
        ['--latest-ready-wait-seconds', '5', '--latest-ready-poll-interval-seconds', '0.01'],
    )

    assert rc == 1
    assert len(calls) == 1, 'a traffic mismatch must fail before any polling'
    assert 'cloud_run/backend-integration: expected revision does not receive 100% traffic' in report['errors']
    assert 'latest_ready_lag_poll' not in report


def test_serving_verify_fails_with_a_clear_error_when_the_pointer_never_converges(tmp_path, monkeypatch) -> None:
    expectation = _expectation()

    rc, report, calls = _run_main(
        monkeypatch,
        expectation,
        [_lagging_serving_documents(expectation)],
        tmp_path,
        ['--latest-ready-wait-seconds', '0.05', '--latest-ready-poll-interval-seconds', '0.01'],
    )

    assert rc == 1
    assert len(calls) >= 2, 'the bounded window must have polled before failing'
    assert report['latest_ready_lag_poll']['timed_out'] is True
    assert report['latest_ready_lag_poll']['converged'] is False
    assert any('after waiting 0.05s' in error for error in report['errors']), report['errors']
    assert any('latestReadyRevisionName pointer did not converge' in error for error in report['errors'])
    assert any(
        'cloud_run/backend-integration: latest ready revision is not backend-integration-abcdef1-12345-1' in error
        for error in report['errors']
    )


def test_serving_verify_can_disable_the_latest_ready_wait(tmp_path, monkeypatch) -> None:
    expectation = _expectation()

    rc, report, calls = _run_main(
        monkeypatch,
        expectation,
        [_lagging_serving_documents(expectation)],
        tmp_path,
        ['--latest-ready-wait-seconds', '0'],
    )

    assert rc == 1
    assert len(calls) == 1
    assert 'latest_ready_lag_poll' not in report


def test_candidate_verification_never_polls_the_latest_ready_pointer(tmp_path, monkeypatch) -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    for service in expectation.revisions:
        documents[f'cloud_run/{service}']['status'].update(
            {
                'latestReadyRevisionName': f'{service}-old',
                'traffic': [{'revisionName': f'{service}-old', 'percent': 100}],
            }
        )

    rc, report, calls = _run_main(monkeypatch, expectation, [documents], tmp_path, ['--candidate'])

    assert rc == 0
    assert len(calls) == 1
    assert 'latest_ready_lag_poll' not in report


@pytest.mark.parametrize(
    ('name', 'entries'),
    [
        (None, None),
        ('SYNC_TASKS_HANDLER_URL', [{'value': 'https://sibling.invalid/v2/sync-jobs/run'}]),
        ('SYNC_TASKS_OIDC_AUDIENCE', []),
        ('SYNC_TASKS_QUEUE', [{'value': 'sync-backfill'}]),
        ('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', [{'value': 'true'}]),
        ('BATCH_PROJECTION_OUTBOX', [{'value': False}]),
        ('BATCH_PROJECTION_OUTBOX', [{'value': 'false'}, {'value': 'false'}]),
        ('BATCH_PROJECTION_OUTBOX', [{'valueFrom': {'secretKeyRef': {'name': 'flag'}}}]),
    ],
)
@pytest.mark.parametrize('candidate_state', ['ready', 'not-ready', 'missing-traffic'])
def test_prod_backfill_candidate_gate_checks_literal_revision_env(
    tmp_path, monkeypatch, name, entries, candidate_state
) -> None:
    service = 'backend-sync-backfill'
    expectation = verifier.build_expectation(
        commit_sha='d' * 40,
        deploy_run_id='123',
        deploy_run_attempt='1',
        project='based-hardware',
        region='us-central1',
        environment='prod',
        cloud_run_service=service,
    )
    revision = expectation.revisions[service]
    documents = _documents(expectation)
    documents[f'cloud_run/{service}']['status']['traffic'] = [{'revisionName': f'{service}-old', 'percent': 100}]
    endpoint = 'https://backfill.invalid/v2/sync-jobs/run'
    bindings = {
        'SYNC_TASKS_HANDLER_URL': endpoint,
        'SYNC_TASKS_OIDC_AUDIENCE': endpoint,
        'SYNC_TASKS_QUEUE': 'sync-backfill-fresh',
        'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED': 'false',
        'BATCH_PROJECTION_OUTBOX': 'false',
    }
    env = [{'name': key, 'value': value} for key, value in bindings.items() if key != name]
    if entries is not None:
        env.extend({'name': name, **entry} for entry in entries)
    candidate = documents[f'cloud_run_revision/{service}']
    candidate['metadata'] = {'name': revision, 'labels': {'serving.knative.dev/service': service}}
    candidate['spec']['containers'][0].update({'name': 'backend-1', 'env': env})
    if candidate_state == 'not-ready':
        candidate['status']['conditions'][0]['status'] = 'False'
    elif candidate_state == 'missing-traffic':
        del documents[f'cloud_run/{service}']['status']['traffic']

    rc, report, _ = _run_main(
        monkeypatch,
        expectation,
        [documents],
        tmp_path,
        [
            '--candidate',
            '--cloud-run-only',
            '--cloud-run-service',
            service,
            '--backfill-binding-sha256',
            hashlib.sha256(endpoint.encode()).hexdigest(),
        ],
    )

    errors = report['errors']
    expected_errors = {
        'ready': [],
        'not-ready': [f'cloud_run/{service}: expected revision is not Ready'],
        'missing-traffic': [f'cloud_run/{service}: serving traffic status is unavailable'],
    }[candidate_state]
    if name is not None:
        expected_errors.append(f'cloud_run/{service}: {name}')
    assert rc == int(bool(expected_errors))
    assert len(errors) == len(expected_errors)
    assert all(actual.startswith(expected) for actual, expected in zip(errors, expected_errors))
    assert all(endpoint not in error for error in errors)


@pytest.mark.parametrize(
    ('status', 'message'),
    [
        ({}, 'serving traffic status is unavailable'),
        ({'traffic': []}, 'serving traffic status is unavailable'),
        ({'traffic': {}}, 'serving traffic status is unavailable'),
        ({'traffic': ['invalid']}, 'serving traffic target is ambiguous'),
        ({'traffic': [{'latestRevision': True, 'percent': 100}]}, 'serving traffic target is ambiguous'),
        ({'traffic': [{'revisionName': 'old', 'percent': '100'}]}, 'serving traffic target is ambiguous'),
        ({'traffic': [{'revisionName': 'old', 'percent': True}]}, 'serving traffic target is ambiguous'),
        (
            {'traffic': [{'revisionName': 'old', 'latestRevision': 'true', 'percent': 100}]},
            'serving traffic target is ambiguous',
        ),
        ({'traffic': [{'revisionName': 'old', 'percent': 90}]}, 'serving traffic allocation is incomplete'),
        (
            {'traffic': [{'revisionName': 'old', 'percent': 99}, {'revisionName': 'candidate', 'percent': 1}]},
            'expected revision carries traffic before promotion',
        ),
        (
            {
                'traffic': [{'revisionName': 'old', 'latestRevision': True, 'percent': 100}],
                'latestReadyRevisionName': 'candidate',
            },
            'serving traffic target is ambiguous',
        ),
        (
            {'traffic': [{'latestRevision': True, 'percent': 100}], 'latestReadyRevisionName': 'candidate'},
            'expected revision carries traffic before promotion',
        ),
        (
            {'traffic': [{'latestRevision': True, 'percent': 100}], 'latestReadyRevisionName': 'old'},
            None,
        ),
        (
            {'traffic': [{'revisionName': 'old', 'percent': 100}, {'revisionName': 'candidate', 'tag': 'verify'}]},
            None,
        ),
        (
            {
                'traffic': [
                    {'revisionName': 'old', 'percent': 100},
                    {'revisionName': 'candidate', 'tag': 'verify', 'percent': 0},
                ],
            },
            None,
        ),
    ],
)
def test_backfill_candidate_requires_resolved_zero_traffic(status, message) -> None:
    errors = verifier.evaluate_candidate_zero_traffic('backend-sync-backfill', 'candidate', status)
    assert errors == ([] if message is None else [f'cloud_run/backend-sync-backfill: {message}'])


@pytest.mark.parametrize(
    ('configured', 'message'),
    [
        ([{'revisionName': 'old', 'percent': 100}], None),
        ([{'latestRevision': True, 'percent': 100}], 'configured and serving candidate traffic disagree'),
        ([{'revisionName': 'candidate', 'percent': 100}], 'configured and serving candidate traffic disagree'),
        ([{'revisionName': 'old', 'latestRevision': True, 'percent': 100}], 'configured traffic target is ambiguous'),
    ],
)
def test_backfill_candidate_cross_checks_configured_traffic(configured, message) -> None:
    service = 'backend-sync-backfill'
    document = _cloud_run_document(revision='candidate', image='expected-image', environment='prod')
    document['status']['traffic'] = [{'revisionName': 'old', 'percent': 100}]
    document['spec']['traffic'] = configured

    errors = verifier.evaluate_cloud_run_service(
        service,
        'candidate',
        'expected-image',
        document,
        expected_environment='prod',
        require_serving_traffic=False,
        expected_revision_document=_cloud_run_revision_document(image='expected-image'),
        require_resolved_candidate_traffic=True,
    )
    assert errors == ([] if message is None else [f'cloud_run/{service}: {message}'])


def test_candidate_action_passes_the_pinned_backfill_digest_only_in_production_scope() -> None:
    action = DEPLOY_BACKEND_STACK_ACTION.read_text(encoding='utf-8')
    candidate = action.split('id: verify-cloud-run-candidate', 1)[1].split('\n    - name:', 1)[0]
    pin_lines = [line.strip() for line in candidate.splitlines() if '--backfill-binding-sha256' in line]
    assert pin_lines == [
        "${{ inputs.runtime_env == 'prod' && inputs.integration_only != 'true' && "
        "(inputs.cloud_run_service == 'all' || inputs.cloud_run_service == 'backend-sync-backfill') && "
        "'--backfill-binding-sha256 3a180b6e241438dbc43a7292b07de3866e95a35af1bb08210be1d05e80017ceb' || '' }} \\"
    ]
    assert action.count('--backfill-binding-sha256') == 1


def test_main_passes_errors_into_evidence_so_a_successful_check_writes_evidence(tmp_path) -> None:
    """Regression for the missing positional ``errors`` argument.

    ``main()`` builds ``errors`` via ``evaluate()`` and then renders
    ``evidence(...)``. When the --candidate / --cloud-run-only paths landed,
    the call site forgot to forward ``errors``, so a successful candidate or
    serving-vector check raised ``TypeError: evidence() missing 1 required
    positional argument: 'errors'`` before writing any evidence. Both edited
    deploy workflows hit this path.
    """
    expectation = _expectation()
    documents = _documents(expectation)

    monkeypatch_collect = pytest.MonkeyPatch()
    monkeypatch_collect.setattr(verifier, 'collect_documents', lambda commands: documents)

    evidence_path = tmp_path / 'evidence.json'

    argv = [
        'verify_backend_release_vector.py',
        '--commit-sha',
        expectation.commit_sha,
        '--short-sha',
        expectation.commit_sha[:7],
        '--deploy-run-id',
        expectation.deploy_run_id,
        '--deploy-run-attempt',
        expectation.deploy_run_attempt,
        '--project',
        'based-hardware-dev',
        '--region',
        'us-central1',
        '--environment',
        'dev',
        '--evidence-path',
        str(evidence_path),
    ]
    monkeypatch_collect.setattr(sys, 'argv', argv)
    try:
        rc = verifier.main()
    finally:
        monkeypatch_collect.undo()

    assert rc == 0, 'a fully-converged serving vector must return success'
    report = json.loads(evidence_path.read_text(encoding='utf-8'))
    assert report['result'] == 'pass'
    assert report['errors'] == []


def test_evidence_records_the_derived_release_vector() -> None:
    expectation = _expectation()

    report = verifier.evidence(expectation, _documents(expectation), [])

    assert report['release_vector'] == {
        'schema_version': 1,
        'commit_sha': 'abcdef1234567890',
        'deploy_run_id': '12345',
        'deploy_run_attempt': '1',
        'environment': 'dev',
        'immutable_image': 'gcr.io/based-hardware-dev/backend:abcdef1',
        'cloud_run_revisions': dict(expectation.revisions),
        'backend_listen': {
            'deployment': 'dev-omi-backend-listen',
            'image': 'gcr.io/based-hardware-dev/backend:abcdef1',
        },
        'require_serving_traffic': True,
    }


def test_candidate_cloud_run_only_verification_does_not_require_listener_mutations() -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    for service in expectation.revisions:
        documents[f'cloud_run/{service}']['status']['traffic'] = [{'revisionName': f'{service}-old', 'percent': 100}]
    cloud_run_only = {key: value for key, value in documents.items() if key.startswith('cloud_run')}

    commands = verifier.build_read_only_commands(expectation, include_listener=False, include_revision_documents=True)
    errors = verifier.evaluate(
        expectation,
        cloud_run_only,
        require_serving_traffic=False,
        include_listener=False,
    )
    report = verifier.evidence(
        expectation,
        cloud_run_only,
        errors,
        require_serving_traffic=False,
        include_listener=False,
    )

    assert set(commands) == set(cloud_run_only)
    assert errors == []
    assert report['release_vector']['backend_listen_required'] is False
    assert 'gke_listener' not in report


def test_candidate_verification_accepts_a_ready_retired_zero_traffic_revision() -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    for service in expectation.revisions:
        documents[f'cloud_run/{service}']['status']['traffic'] = [
            {'revisionName': f'{service}-serving', 'percent': 100},
            {'revisionName': expectation.revisions[service], 'percent': 0},
        ]
        documents[f'cloud_run_revision/{service}']['status']['conditions'][0]['reason'] = 'Retired'

    cloud_run_only = {key: value for key, value in documents.items() if key.startswith('cloud_run')}

    assert (
        verifier.evaluate(
            expectation,
            cloud_run_only,
            require_serving_traffic=False,
            include_listener=False,
        )
        == []
    )


def test_serving_cloud_run_only_verification_is_allowed_and_requires_exact_traffic(monkeypatch) -> None:
    expectation = _expectation()
    documents = _documents(expectation)
    monkeypatch.setattr(verifier, 'collect_documents', lambda _commands: documents)
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'verify_backend_release_vector.py',
            '--commit-sha',
            expectation.commit_sha,
            '--deploy-run-id',
            expectation.deploy_run_id,
            '--deploy-run-attempt',
            expectation.deploy_run_attempt,
            '--project',
            expectation.project,
            '--environment',
            expectation.environment,
            '--cloud-run-only',
        ],
    )

    assert verifier.main() == 0

    documents['cloud_run/backend']['status']['traffic'] = [{'revisionName': 'backend-old', 'percent': 100}]
    assert verifier.evaluate(expectation, documents, include_listener=False) == [
        'cloud_run/backend: expected revision does not receive 100% traffic'
    ]


def test_deploy_stages_workflow_owned_control_and_validation_sources_inside_admitted_workspace(tmp_path: Path) -> None:
    workflow = (BACKEND_DIR.parent / '.github/workflows/gcp_backend.yml').read_text(encoding='utf-8')
    deploy = DEPLOY_BACKEND_STACK_ACTION.read_text(encoding='utf-8')
    assert './.github/actions/deploy-backend-stack' in workflow

    control_checkout = 'Checkout workflow-owned deploy-control source'
    staging = 'Stage immutable workflow validation source and deploy-control scripts'
    release_checkout = 'Checkout admitted runtime source'
    install = 'Install immutable workflow validation source and deploy-control scripts'
    assert control_checkout in deploy
    assert staging in deploy
    assert release_checkout in deploy
    assert install in deploy
    assert (
        deploy.index(control_checkout) < deploy.index(staging) < deploy.index(release_checkout) < deploy.index(install)
    )
    checkout_step = deploy[
        deploy.index(control_checkout) : deploy.index('\n    - name:', deploy.index(control_checkout) + 1)
    ]
    stage_step = deploy[deploy.index(staging) : deploy.index('\n    - name:', deploy.index(staging) + 1)]
    install_step = deploy[deploy.index(install) : deploy.index('\n    - name:', deploy.index(install) + 1)]
    assert 'ref: ${{ github.sha }}' in checkout_step
    assert 'workflow_source="$RUNNER_TEMP/backend-deploy-workflow-source"' in stage_step
    assert 'cp -a .workflow-source/.github "$workflow_source/.github"' in stage_step
    assert 'control_source="$RUNNER_TEMP/backend-deploy-control-source"' in stage_step
    assert 'cp -a .workflow-source/backend "$control_source/backend"' in stage_step
    assert 'cp -a .workflow-source/.github "$control_source/.github"' in stage_step
    assert 'workflow_root="$GITHUB_WORKSPACE/.deploy-workflow-source"' in install_step
    assert 'cp -a "$RUNNER_TEMP/backend-deploy-workflow-source/.github" "$workflow_root/.github"' in install_step
    assert 'control_root="$GITHUB_WORKSPACE/.deploy-control"' in install_step
    assert 'control_scripts="$control_root/backend/scripts"' in install_step
    assert 'cp -a "$RUNNER_TEMP/backend-deploy-control-source/backend" "$control_root/backend"' in install_step
    assert 'cp -a "$RUNNER_TEMP/backend-deploy-control-source/.github" "$control_root/.github"' in install_step
    assert 'DEPLOY_CONTROL_SCRIPTS=%s' in install_step
    assert 'DEPLOY_WORKFLOW_ROOT=%s' in install_step
    assert '>> "$GITHUB_ENV"' in install_step

    workspace = tmp_path / 'workspace'
    manifest = workspace / 'backend' / 'deploy' / 'runtime_env.yaml'
    manifest.parent.mkdir(parents=True)
    manifest.touch()
    legacy_script = (
        tmp_path
        / 'runner-temp'
        / 'backend-deploy-control-source'
        / 'backend'
        / 'scripts'
        / 'preflight-cloud-run-deploy.py'
    )
    legacy_script.parent.mkdir(parents=True)
    legacy_script.touch()
    assert legacy_script.resolve().parents[1].name == 'backend'

    control_script = workspace / '.deploy-control' / 'backend' / 'scripts' / 'preflight-cloud-run-deploy.py'
    control_script.parent.mkdir(parents=True)
    control_script.touch()
    assert control_script.resolve().parents[2] == workspace / '.deploy-control'
    assert (control_script.resolve().parents[2] / 'backend' / 'deploy' / 'runtime_env.yaml') != manifest

    workflow_file = workspace / '.deploy-workflow-source' / '.github' / 'workflows' / 'gcp_backend.yml'
    workflow_file.parent.mkdir(parents=True)
    workflow_file.touch()
    assert workflow_file.resolve().parents[3] == workspace
    assert workflow_file.resolve().parents[3] / 'backend' / 'deploy' / 'runtime_env.yaml' == manifest

    dockerfile = (BACKEND_DIR / 'Dockerfile').read_text(encoding='utf-8')
    assert 'COPY backend/ .' in dockerfile
    assert '.deploy-control' not in dockerfile
    assert '.deploy-workflow-source' not in dockerfile
    before_validation = deploy[
        deploy.index('Validate backend runtime env before deploy') : deploy.index(
            'Migrate legacy public Cloud Run bindings'
        )
    ]
    validation_steps = [
        before_validation,
        deploy[
            deploy.index('Validate backend runtime env after deploy') : deploy.index(
                'Resolve transcription candidate URL'
            )
        ],
    ]
    assert deploy.index('Render backend runtime env') < deploy.index('Validate backend runtime env before deploy')
    assert deploy.index('Validate backend runtime env before deploy') < deploy.index(
        'Deploy ${{ inputs.service }} to Cloud Run'
    )
    assert '--state-output "$RUNNER_TEMP/backend-runtime-env-state.json"' in deploy
    assert '--cloud-run-state "$RUNNER_TEMP/backend-runtime-env-state.json"' in before_validation
    assert '--check-rendered-cloud-run' not in before_validation
    assert all('--workflow-root "$DEPLOY_WORKFLOW_ROOT"' in step for step in validation_steps)
    assert all('--manifest "$GITHUB_WORKSPACE/backend/deploy/runtime_env.yaml"' in step for step in validation_steps)
    for action_name in (
        'sync-backfill-lifecycle',
        'transcription-release-candidate-probe',
        'deployment-summary',
        'deployment-notifier',
    ):
        assert f'uses: ./.deploy-workflow-source/.github/actions/{action_name}' in deploy
    assert 'python3 backend/scripts/' not in deploy
    assert 'bash backend/scripts/' not in deploy
    assert 'run: backend/scripts/' not in deploy

    for action in (
        BACKEND_DIR.parent / '.github/actions/sync-backfill-lifecycle/action.yml',
        BACKEND_DIR.parent / '.github/actions/transcription-release-candidate-probe/action.yml',
        DEPLOY_BACKEND_STACK_ACTION,
    ):
        action_text = action.read_text(encoding='utf-8')
        assert 'DEPLOY_CONTROL_SCRIPTS' in action_text
        assert 'python3 backend/scripts/' not in action_text


def test_candidate_failure_status_report_uses_candidate_evidence_before_promotion() -> None:
    workflow = backend_deploy_contract_text('gcp_backend.yml')
    candidate = workflow[
        workflow.index('Accept no-traffic Cloud Run candidate') : workflow.index('Remove passed transcription')
    ]
    status = workflow[
        workflow.rindex('Cloud Run deploy status report') : workflow.index('Upload backend release-vector evidence')
    ]

    assert 'id: verify-cloud-run-candidate' in candidate
    assert 'steps.verify-cloud-run-candidate.outcome' in status
    assert 'artifacts/backend-cloud-run-candidate-release-vector.json' in status
    assert 'steps.shift-cloud-run-traffic.outcome' in status
    assert '"${expected_traffic[@]}"' in status


def test_full_backend_deploys_verify_the_serving_release_vector_after_promotion() -> None:
    root = BACKEND_DIR.parent
    workflows = {
        'gcp_backend.yml': '--commit-sha "${{ inputs.admitted_sha }}"',
        'gcp_backend_auto_dev.yml': '--commit-sha "${{ inputs.admitted_sha }}"',
    }

    for filename, commit_marker in workflows.items():
        text = backend_deploy_contract_text(filename)
        promotion = text.index('Shift Cloud Run traffic to validated revisions')
        verification = text.index('Verify serving backend release vector')
        assert promotion < verification
        release_vector_step = text[verification : text.index('\n    - name:', verification + 1)]
        assert 'verify_backend_release_vector.py' in release_vector_step
        assert commit_marker in release_vector_step
        assert '--environment' in release_vector_step

    manual = backend_deploy_contract_text('gcp_backend.yml')
    manual_verification = manual[manual.index('Verify serving backend release vector') :]
    assert "github.event.inputs.deploy_targets" in manual_verification or "inputs.deploy_targets" in manual_verification
    assert "--cloud-run-only" in manual_verification

    assert '--revision-suffix=${{ steps.image-tag.outputs.revision_suffix }}' in manual


def test_backend_promotions_are_phase_aware_and_restore_the_recorded_traffic_snapshot() -> None:
    """Static workflow contract for #9950; live traffic mutation remains CI-owned."""
    workflows = (
        'gcp_backend.yml',
        'gcp_backend_auto_dev.yml',
    )

    for workflow_name in workflows:
        text = backend_deploy_contract_text(workflow_name)
        relative = f'.github/workflows/{workflow_name}'

        candidate_acceptance = text.index('Accept no-traffic Cloud Run candidate')
        runtime_config = text.index('Apply non-secret backend runtime config')
        backend_secrets = text.index('Deploy backend-secrets')
        backend_listen = text.index('Deploy ${{ env.SERVICE }}-listen to GKE')
        snapshot = text.index('Capture Cloud Run pre-promotion traffic snapshot')
        promotion = text.index('Shift Cloud Run traffic to validated revisions')
        serving_vector = text.index('Verify serving backend release vector')
        restore_marker = 'Restore Cloud Run traffic snapshot after failed promotion'
        if workflow_name == 'gcp_backend.yml':
            restore = text.index('artifacts/backend-cloud-run-traffic-restore.json')
            restore = text.rfind(restore_marker, 0, restore)
        else:
            restore = text.index(restore_marker)

        assert candidate_acceptance < runtime_config, relative
        assert candidate_acceptance < backend_secrets, relative
        assert candidate_acceptance < backend_listen, relative
        assert candidate_acceptance < snapshot < promotion < serving_vector < restore, relative

        snapshot_step = text[snapshot : text.index('\n    - name:', snapshot + 1)]
        assert 'cloud_run_traffic_snapshot.py' in snapshot_step
        assert ' capture' in snapshot_step
        for service in ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration'):
            assert f'--service {service}' in snapshot_step

        restore_step = text[restore : text.index('\n    - name:', restore + 1)]
        for fragment in (
            "steps.cloud-run-traffic-snapshot.outcome == 'success'",
            "steps.shift-cloud-run-traffic.outcome == 'failure'",
            "steps.verify-serving-release-vector.outcome == 'failure'",
        ):
            assert fragment in restore_step
        if workflow_name == 'gcp_backend.yml':
            serving_smoke = text.index('Smoke promoted production serving API')
            assert serving_vector < serving_smoke < restore
            assert "steps.smoke-promoted-production-serving-api.outcome == 'failure'" in restore_step
        else:
            assert "inputs.deploy_profile == 'auto-dev'" in restore_step
        assert 'cancelled()' in restore_step
        assert 'cloud_run_traffic_snapshot.py' in restore_step
        assert ' restore' in restore_step

        evidence_upload = text[text.index('Upload ') :]
        assert 'cloud-run-pre-promotion-traffic-snapshot.json' in evidence_upload
        assert 'cloud-run-traffic-restore.json' in evidence_upload


def test_production_cloud_run_only_boundary_smokes_serving_after_promotion():
    """Static workflow contract: prod/all fails before mutation; smoke is post-promotion."""
    workflow = backend_deploy_contract_text('gcp_backend.yml')
    boundary = workflow.split('\n  validate-production-boundary:\n', 1)[1].split('\n  repair-traffic:\n', 1)[0]

    assert 'transactional GKE/config rollback parity does not exist' not in boundary
    assert workflow.index('validate-production-boundary') < workflow.index('  firestore_readiness:')
    assert 'needs: validate-production-boundary' in workflow
    assert 'needs: [validate-production-boundary, firestore_readiness, record_break_glass]' in workflow
    assert boundary.count('actions/checkout') == 1
    assert 'ref: ${{ github.workflow_sha }}' in boundary
    assert 'sparse-checkout: /.github/scripts/verify_backend_deploy_levers.py' in boundary
    for forbidden in ('google-github-actions/auth', 'docker build', 'docker push', 'gcloud run'):
        assert forbidden not in boundary

    snapshot = workflow.index('Capture Cloud Run pre-promotion traffic snapshot')
    traffic = workflow.index('Shift Cloud Run traffic to validated revisions')
    verify = workflow.index('Verify serving backend release vector')
    smoke = workflow.index('Smoke promoted production serving API')
    restore = workflow.index('Restore Cloud Run traffic snapshot after failed promotion')
    assert snapshot < traffic < verify < smoke < restore
    assert '--tag={0}' in workflow
    assert "default: 'cloud-run-only'" in workflow
    assert 'environment=prod, deploy_targets=all is unsupported' in workflow
    assert 'https://api.omi.me/v2/desktop/beta/candidates/reserve' in workflow
    assert '--candidate-api-url https://api.omi.me' in workflow
    assert 'firebase-production-serving-token' in workflow
    assert '--data \'{"tag":"v0.0.0+1-macos"}\'' in workflow
    assert "--data '{}')" not in workflow
    assert "steps.smoke-promoted-production-serving-api.outcome == 'failure'" in workflow
    assert 'CLOUD_RUN_ONLY="--cloud-run-only"' in workflow
    assert 'probe-transcription-candidate-from-cloud-run.sh' not in workflow


def test_backend_listen_rollout_wait_can_cover_a_real_rollout():
    """The rollout wait must outlast a healthy roll, not just one pod's startup.

    backend-listen rolls `maxSurge + maxUnavailable` pods at a time and its
    startupProbe alone permits `failureThreshold * periodSeconds` per pod, so a
    wait sized for a single pod fails a healthy deploy (2026-07-17, run
    29576112586: 28 replicas, `timed out waiting for the condition`, rollout
    converged on its own minutes later). A stalled rollout is caught by the
    deployment's progressDeadlineSeconds, not by this bound.
    """
    import re

    import yaml

    root = BACKEND_DIR.parent
    values = yaml.safe_load(
        (root / 'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml').read_text(encoding='utf-8')
    )
    startup = values['startupProbe']
    per_pod_startup_seconds = startup['failureThreshold'] * startup['periodSeconds']
    min_replicas = values['autoscaling']['minReplicas']
    rolling = values['strategy']['rollingUpdate']
    pods_in_flight = rolling['maxSurge'] + rolling['maxUnavailable']

    # Even at the HPA floor the roll needs this many sequential waves.
    waves = -(-min_replicas // pods_in_flight)
    required_seconds = waves * per_pod_startup_seconds

    workflows = (
        'gcp_backend.yml',
        'gcp_backend_listen_helm.yml',
        'gcp_backend_auto_dev.yml',
    )
    patterns = (
        re.compile(r'rollout status deploy/\$\{\{ vars\.ENV \}\}-omi-backend-listen --timeout=(\d+)s'),
        re.compile(r'rollout status deploy/\$\{\{ inputs\.runtime_env \}\}-omi-backend-listen --timeout=(\d+)s'),
    )
    for workflow_name in workflows:
        if workflow_name in {'gcp_backend.yml', 'gcp_backend_auto_dev.yml'}:
            text = backend_deploy_contract_text(workflow_name)
        else:
            text = (root / '.github/workflows' / workflow_name).read_text(encoding='utf-8')
        if workflow_name == 'gcp_backend_listen_helm.yml':
            assert 'LISTEN_SERVICE: backend-listen' in text
            assert 'RELEASE="${LISTEN_RELEASE:-${{ vars.ENV }}-omi-${LISTEN_SERVICE}}"' in text
            found = re.findall(r'rollout status "deploy/\$RELEASE" --timeout=(\d+)s', text)
        else:
            found = [match for pattern in patterns for match in pattern.findall(text)]
        assert found, f'{workflow_name} must wait on the backend-listen rollout'
        for value in found:
            assert int(value) >= required_seconds, (
                f'{workflow_name} waits {value}s on backend-listen, but a roll at the HPA floor needs '
                f'>= {required_seconds}s ({waves} waves x {per_pod_startup_seconds}s startup budget)'
            )

    # The k8s deadline is the actual failure point (kubectl returns
    # ProgressDeadlineExceeded the moment it trips, regardless of the CLI
    # --timeout). It defaults to 600s and must be raised to cover a real roll,
    # or a healthy-but-slow rollout fails at the deployment level even though the
    # CLI would wait (2026-07-17, runs 29591891153 / 29611750428).
    progress_deadline = values.get('progressDeadlineSeconds')
    assert progress_deadline is not None, (
        'backend-listen chart must set progressDeadlineSeconds; the k8s default (600s) '
        f'is below the {required_seconds}s a real roll needs'
    )
    assert progress_deadline >= required_seconds, (
        f'progressDeadlineSeconds={progress_deadline}s is below the {required_seconds}s a roll at '
        f'the HPA floor needs ({waves} waves x {per_pod_startup_seconds}s startup budget)'
    )


def _collect_deploy_script_argparse_literals(directory, pattern):
    paths = sorted((REPOSITORY_ROOT / directory).glob(pattern))
    literals = []
    for path in paths:
        source = path.read_text(encoding='utf-8')
        if '%' not in source:
            continue
        # Python can normalize Unicode identifiers to the keywords we scan for.
        if source.isascii() and 'help' not in source and 'description' not in source:
            continue
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg not in ('help', 'description'):
                    continue
                for value in ast.walk(keyword.value):
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        literals.append((path, value.lineno, value.value))
    return literals


@pytest.fixture(scope='module')
def deploy_script_argparse_literals(request):
    # Only scan groups selected in this worker, so the fast lane still skips backend/scripts.
    groups = dict.fromkeys(
        item.callspec.params['argparse_script_group']
        for item in request.session.items
        if isinstance(item, pytest.Function)
        and item.getparent(pytest.Module) is request.node
        and 'deploy_script_argparse_literals' in item.fixturenames
    )
    return {group: _collect_deploy_script_argparse_literals(*group) for group in groups}


@pytest.mark.parametrize(
    'argparse_script_group',
    [
        pytest.param(('backend/scripts', '*.py'), marks=pytest.mark.slow, id='backend/scripts-*.py'),
        pytest.param(('infra/rollout', '**/*.py'), id='infra/rollout-**/*.py'),
        pytest.param(('.github/scripts', '**/*.py'), id='.github/scripts-**/*.py'),
    ],
)
def test_deploy_script_argparse_percent_escapes(argparse_script_group, deploy_script_argparse_literals):
    # Deploy run 42177595382: Python 3.14 rejects bare % while building the parser.
    for path, lineno, literal in deploy_script_argparse_literals[argparse_script_group]:
        remainder = re.sub(r'%%|%\([^)]+\)s', '', literal)
        assert '%' not in remainder, f'{path}:{lineno}: escape literal percent as %%'
