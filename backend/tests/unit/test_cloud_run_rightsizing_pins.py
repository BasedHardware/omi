"""Contract pins for the margin-20 prod Cloud Run targets (2026-11-04).

Read-only serving revisions before this change: backend 8Gi/cpu 2/concurrency 20;
backend-sync 6Gi/cpu 2/concurrency 20; backfill 3Gi/cpu 2/concurrency 6;
integration 4Gi/cpu 2/concurrency 80. Seven-day application-memory histogram
p95/max upper bounds (GiB): backend 1.312/1.710, sync 1.007/3.786,
backfill 0.882/1.149, integration 1.312/2.229. Integration now uses 3Gi.

Backend, sync and integration memory come from the environment's ops file. Backfill still
uses 2Gi/concurrency 6 (concurrency 10 unqualified, Luna P2 on #24596).
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.ops import drift_check as dc

RIGHTSIZED_SERVICES = ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration')
REPO_ROOT = Path(__file__).resolve().parents[3]
# Named literally so an ops-file edit selects this test through the data-path import graph
# (dc.source_model reads them by computed path, which the selector cannot see).
OPS_FILES = ('backend/deploy/ops/prod.yaml', 'backend/deploy/ops/staging.yaml')


def test_source_model_reads_the_named_ops_files():
    for ops_file in OPS_FILES:
        assert (REPO_ROOT / ops_file).is_file(), ops_file


def test_workflow_backend_sync_memory_fallback_is_the_costcut_value():
    # The composite action now honors this input only for dev.
    text = (REPO_ROOT / '.github' / 'workflows' / 'gcp_backend.yml').read_text(encoding='utf-8')
    assert re.search(
        r"backend_sync_memory: \$\{\{ vars\.BACKEND_SYNC_MEMORY \|\| "
        r"\(github\.event\.inputs\.environment == 'prod' && '6Gi' \|\| '8Gi'\) \}\}",
        text,
    )


def test_deploy_action_accepts_the_5gi_sync_trial_value():
    # 5Gi is a trial value (vars.BACKEND_SYNC_MEMORY), not the fallback: the 10-25 fleet peak was
    # 4.74 GiB and the runbook's 4.9 GiB sample predates it, so 6Gi stays until a trial qualifies 5Gi.
    text = (REPO_ROOT / '.github' / 'actions' / 'deploy-backend-stack' / 'action.yml').read_text(encoding='utf-8')
    assert 'case "$SYNC_MEMORY" in 4Gi|5Gi|6Gi|8Gi) ;;' in text


def test_integration_only_selection_resolves_ops_memory_for_the_deploy_step():
    action = REPO_ROOT / '.github' / 'actions' / 'deploy-backend-stack' / 'action.yml'
    steps = yaml.safe_load(action.read_text())['runs']['steps']
    resolver = next(step for step in steps if step.get('id') == 'ops-memory')
    assert "inputs.cloud_run_service == 'backend-integration'" in resolver['if']
    assert 'for service in backend backend-sync backend-integration; do' in resolver['run']


def test_prod_deploy_flags_match_the_margin20_target():
    model = dc.source_model('prod')
    ops = yaml.safe_load((REPO_ROOT / OPS_FILES[0]).read_text())['cloud_run']

    backend = model['backend'].scale
    assert (backend['memory'], backend['cpu'], backend['concurrency']) == (ops['backend']['memory'], '2', 20)
    assert (backend['revision_min'], backend['revision_max']) == (3, 100)

    sync = model['backend-sync'].scale
    assert (sync['memory'], sync['cpu']) == (ops['backend-sync']['memory'], '2')
    # max-instances is live-resolved by design (Resolve live sync maxScale); the cap
    # itself is pinned in the ops file. The deploy never touches sync min.
    assert sync['revision_min'] is None and sync['revision_max'] is None

    backfill = model['backend-sync-backfill'].scale
    assert (backfill['memory'], backfill['cpu'], backfill['concurrency'], backfill['revision_min']) == (
        '2Gi',
        '2',
        6,
        0,
    )

    integration = model['backend-integration'].scale
    # 2026-11-01 packing (#24308): LLM-bound enrichment runs 80 per instance with 64 postprocess threads.
    assert ops['backend-integration']['memory'] == '3Gi'
    assert (integration['memory'], integration['cpu'], integration['concurrency']) == ('3Gi', '2', 80)
    assert sync['memory'] == '6Gi'
    # max-instances is live-resolved like sync (Resolve live integration maxScale, prod default 35).
    assert (integration['revision_min'], integration['revision_max']) == (3, None)


def test_ops_train_values_match_the_live_right_sizing():
    model = dc.source_model('prod')

    sync = model['backend-sync'].ops_scale
    # Legacy-dark (2026-11-04, David e53a35) dropped the warm floor 5 -> 0.
    # SCA-6050 (2026-12-01): the cap is declared at the live 60 (ro-prod read 04:31Z).
    assert (sync['service_min'], sync['service_max']) == (0, 60)

    # redis_guard owns the backfill cap between its bounds (live 16).
    backfill = model['backend-sync-backfill'].ops_scale
    assert backfill['service_min'] is None
    assert backfill['service_max']['owner'] == 'redis_guard'
    assert backfill['service_max']['floor'] <= 16 <= backfill['service_max']['ceiling']

    # Equal to the deploy flag (prod && 3): the ops file must never fight the deploy.
    integration = model['backend-integration'].ops_scale
    assert (integration['service_min'], integration['service_max']) == (3, None)

    # The Home trial restored the production service minimum independently of the revision minimum.
    backend = model['backend'].ops_scale
    assert (backend['service_min'], backend['service_max']) == (30, None)


def test_staging_shape_keeps_parity_with_prod():
    prod = dc.source_model('prod')
    staging = dc.source_model('staging')
    assert staging['backend'].scale['concurrency'] == 20
    assert staging['backend-integration'].scale['memory'] == '3Gi'
    ops = yaml.safe_load((REPO_ROOT / OPS_FILES[1]).read_text())['cloud_run']
    for name in RIGHTSIZED_SERVICES:
        expected = dict(prod[name].scale)
        # A staging trial or production rollout can change memory independently.
        if memory := ops[f'{name}-staging'].get('memory'):
            expected['memory'] = memory
        findings = dc._scale_vs_prod(name, staging[name].scale, expected)
        assert not findings, f'{name}: {[f.line() for f in findings]}'
