"""Keep the Grafana workflow's production alert scopes isolated and reversible."""

import json
import os
import shutil
import subprocess
import types
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[3] / '.github/workflows/grafana_dashboard_provisioning.yml'


def load_workflow():
    return yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)


def step_by_name(steps, name):
    return next(step for step in steps if step.get('name') == name)


def test_dashboard_json_validation_runs_for_every_scope():
    workflow = load_workflow()
    validate = step_by_name(workflow['jobs']['validate']['steps'], 'Validate dashboard JSON')
    assert 'if' not in validate


def test_soniox_scope_is_prod_gated_and_skips_every_dashboard_write():
    workflow = load_workflow()
    inputs = workflow['on']['workflow_dispatch']['inputs']
    job = workflow['jobs']['provision']
    steps = job['steps']

    assert inputs['alert_scope']['options'] == [
        'all',
        'soniox-alert',
        'sca-2116-page-alarms',
        'capture-retry-cap-shadow',
        'batch-idle-backlog',
    ]
    assert inputs['alert_scope']['default'] == 'all'
    assert inputs['alert_operation']['options'] == ['apply', 'restore']
    assert job['environment'] == 'prod'
    assert job['if'] == "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    assert job['concurrency']['group'] == 'grafana-alert-provisioning-${{ matrix.environment }}'
    assert 'monitor.omiapi.com' not in WORKFLOW.read_text()

    assert (
        step_by_name(steps, 'Provision dashboards')['if']
        == "github.event_name != 'workflow_dispatch' || (inputs.alert_scope == 'all' && "
        "(inputs.scope == 'full' || inputs.scope == 'census'))"
    )
    # A Soniox dispatch owns no dashboard, and a scoped census dispatch owns no
    # Business board (SCA-2119); both exclusions must hold together.
    business_if = step_by_name(steps, 'Provision private Business board (prod only)')['if']
    assert business_if.startswith("matrix.environment == 'prod'")
    assert "inputs.alert_scope == 'all'" in business_if
    assert (
        "(github.event_name != 'workflow_dispatch' || (inputs.alert_scope == 'all' && inputs.scope == 'full'))"
        in business_if
    )

    full_apply = step_by_name(steps, 'Apply production alert definitions and check drift')
    soniox_apply = step_by_name(steps, 'Apply only the Soniox daily-hours alert')
    assert "inputs.alert_scope == 'all'" in full_apply['if']
    assert "inputs.alert_scope == 'soniox-alert'" in soniox_apply['if']
    assert "inputs.alert_operation == 'apply'" in soniox_apply['if']
    assert '--soniox-alert-only' in soniox_apply['run']
    assert 'provision_grafana_dashboards.py' not in str(soniox_apply)
    # Merging only this workflow/helper change must not trigger dashboard applies.
    push_paths = workflow['on']['push']['paths']
    assert '.github/workflows/grafana_dashboard_provisioning.yml' not in push_paths
    assert 'backend/scripts/provision_monitoring_alerts.py' not in push_paths


def test_soniox_preimage_is_uploaded_before_versioned_apply_and_restore_uses_it():
    workflow = load_workflow()
    steps = workflow['jobs']['provision']['steps']
    prepare = step_by_name(steps, 'Capture the Soniox alert preimage')
    apply = step_by_name(steps, 'Apply only the Soniox daily-hours alert')
    preserve = step_by_name(steps, 'Preserve pre-apply Soniox alert state for rollback')
    download = step_by_name(steps, 'Download the selected Soniox apply snapshot')
    restore = step_by_name(steps, 'Restore or remove only the Soniox daily-hours alert')

    assert (
        prepare['if']
        == apply['if']
        == (
            "github.event_name == 'workflow_dispatch' && matrix.environment == 'prod' "
            "&& inputs.alert_scope == 'soniox-alert' && inputs.alert_operation == 'apply'"
        )
    )
    assert '--prepare-soniox-alert' in prepare['run']
    assert '--apply-soniox-alert' in apply['run']
    assert steps.index(prepare) < steps.index(preserve) < steps.index(apply)
    assert preserve['if'] == prepare['if']
    assert preserve['with']['name'] == 'grafana-soniox-alert-backup-${{ github.run_id }}'
    assert preserve['with']['if-no-files-found'] == 'error'

    assert download['with']['run-id'] == '${{ inputs.source_run_id }}'
    assert download['with']['name'] == 'grafana-soniox-alert-backup-${{ inputs.source_run_id }}'
    assert download['with']['github-token'] == '${{ secrets.GITHUB_TOKEN }}'
    assert restore['if'] == download['if']
    assert 'restore_soniox_alert.py' in restore['run']
    assert '--expected-source-sha "$SOURCE_SHA"' in restore['run']
    assert '--expected-source-run-id "$SOURCE_RUN_ID"' in restore['run']
    assert '--confirm-soniox-alert-restore' in restore['run']


def test_soniox_scope_requires_prod_main_and_valid_restore_coordinates():
    workflow = load_workflow()
    validate = step_by_name(workflow['jobs']['validate']['steps'], 'Validate alert scope and operation')

    assert 'refs/heads/main' in validate['run']
    assert '"$ENVIRONMENT" == prod' in validate['run']
    assert 'SOURCE_RUN_ID' in validate['run']
    assert 'SOURCE_SHA' in validate['run']
    assert 'soniox-alert-only --lint' in validate['run']


def test_scoped_dispatch_wiring_is_pinned():
    """A scoped census dispatch is prod-only and passes --scope to both provisioners."""
    workflow = load_workflow()
    inputs = workflow['on']['workflow_dispatch']['inputs']
    steps = workflow['jobs']['provision']['steps']

    assert inputs['scope']['options'] == ['full', 'census', 'device-signals', 'conversations-v3', 'cleanup']
    assert inputs['scope']['default'] == 'full'

    refusal = step_by_name(steps, 'Refuse a scoped dispatch outside production')
    assert refusal['if'] == (
        "github.event_name == 'workflow_dispatch' && github.event.inputs.scope != 'full' "
        '&& matrix.environment != \'prod\''
    )
    assert 'production-only reviewed subset' in refusal['run']

    assert step_by_name(steps, 'Provision dashboards')['env']['MONITORING_SCOPE'] == (
        "${{ github.event.inputs.scope || 'full' }}"
    )
    assert 'selection=(--scope "$MONITORING_SCOPE")' in step_by_name(steps, 'Provision dashboards')['run']
    assert (
        'scope_args=(--scope "$MONITORING_SCOPE")'
        in step_by_name(steps, 'Apply production alert definitions and check drift')['run']
    )


def test_page_alarms_use_the_protected_job_and_upload_before_any_write():
    workflow = load_workflow()
    job = workflow['jobs']['provision']
    assert job['if'] == "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    assert job['environment'] == 'prod'
    assert job['concurrency']['group'] == 'grafana-alert-provisioning-${{ matrix.environment }}'
    steps = job['steps']
    capture = step_by_name(steps, 'Capture the SCA-2116 page-alarm preimage')
    preserve = step_by_name(steps, 'Preserve SCA-2116 preimage before any rule write')
    apply = step_by_name(steps, 'Apply only the five SCA-2116 page alarms')
    origin = step_by_name(steps, 'Verify the backup came from a completed main dispatch')
    download = step_by_name(steps, 'Download the selected SCA-2116 apply backup')
    restore = step_by_name(steps, 'Restore only the five SCA-2116 page alarms')
    condition = (
        "github.event_name == 'workflow_dispatch' && matrix.environment == 'prod' "
        "&& inputs.alert_scope == 'sca-2116-page-alarms' && inputs.alert_operation == "
    )
    assert capture['if'] == preserve['if'] == apply['if'] == condition + "'apply'"
    assert download['if'] == restore['if'] == condition + "'restore'"
    assert "inputs.alert_scope == 'sca-2116-page-alarms'" in origin['if']
    assert "inputs.alert_operation == 'restore'" in origin['if']
    assert steps.index(origin) < steps.index(download) < steps.index(restore)
    assert '.head_sha == $sha' in origin['run']
    assert '.head_branch == "main"' in origin['run']
    assert steps.index(capture) < steps.index(preserve) < steps.index(apply)
    assert 'provision_page_alarms.py prepare' in capture['run']
    assert 'provision_page_alarms.py apply' in apply['run']
    assert preserve['uses'].startswith('actions/upload-artifact@')
    assert preserve['with']['name'] == 'sca-2116-page-alarms-${{ github.run_id }}'
    assert preserve['with']['if-no-files-found'] == 'error'
    assert download['with']['run-id'] == '${{ inputs.source_run_id }}'
    assert download['with']['name'] == 'sca-2116-page-alarms-${{ inputs.source_run_id }}'
    assert 'provision_page_alarms.py restore' in restore['run']
    assert 'backend/scripts/provision_page_alarms.py' not in workflow['on']['push']['paths']


@pytest.mark.parametrize(
    'scope,script,checkout_name,capture_name,preserve_name,apply_name,download_name,restore_name',
    [
        (
            'capture-retry-cap-shadow',
            'provision_retry_cap_alert.py',
            'Check out the pinned retry-cap alert definitions',
            'Capture the retry-cap alert preimage',
            'Preserve the retry-cap preimage before any rule write',
            'Apply only the retry-cap shadow alert',
            'Download the selected retry-cap apply backup',
            'Restore only the retry-cap shadow alert',
        ),
        (
            'batch-idle-backlog',
            'provision_batch_idle_backlog.py',
            'Check out the pinned idle-backlog alert definitions',
            'Capture the idle-backlog alert preimages',
            'Preserve the idle-backlog preimages before any rule write',
            'Apply only the two idle-backlog alerts',
            'Download the selected idle-backlog apply backup',
            'Restore only the two idle-backlog alerts',
        ),
    ],
)
def test_pinned_apply_and_restore_are_isolated_and_backup_bound(
    scope, script, checkout_name, capture_name, preserve_name, apply_name, download_name, restore_name
):
    workflow = load_workflow()
    job = workflow['jobs']['provision']
    assert job['if'] == "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    assert job['needs'] == 'validate'
    assert job['environment'] == 'prod'
    assert job['concurrency']['group'] == 'grafana-alert-provisioning-${{ matrix.environment }}'
    steps = job['steps']
    checkout = step_by_name(steps, checkout_name)
    capture = step_by_name(steps, capture_name)
    preserve = step_by_name(steps, preserve_name)
    apply = step_by_name(steps, apply_name)
    origin = step_by_name(steps, 'Verify the backup came from a completed main dispatch')
    download = step_by_name(steps, download_name)
    restore = step_by_name(steps, restore_name)
    condition = (
        "github.event_name == 'workflow_dispatch' && matrix.environment == 'prod' "
        f"&& inputs.alert_scope == '{scope}' && inputs.alert_operation == "
    )
    assert checkout['if'] == capture['if'] == preserve['if'] == apply['if'] == condition + "'apply'"
    assert checkout['uses'].startswith('actions/checkout@')
    assert checkout['with']['ref'] == '${{ inputs.source_sha }}'
    assert checkout['with']['persist-credentials'] == 'false'
    assert checkout['with']['sparse-checkout-cone-mode'] == 'false'
    assert checkout['with']['sparse-checkout'].splitlines() == [
        '/backend/charts/monitoring/alert-rules.json',
        '/backend/charts/monitoring/alerts/',
    ]
    rules_file = f"{checkout['with']['path']}/backend/charts/monitoring/alert-rules.json"
    for step in (capture, apply):
        assert f'--rules-file {rules_file}' in step['run']
    assert '--rules-file' not in restore['run']
    for step in (capture, apply, restore):
        assert step['env']['SOURCE_SHA'] == '${{ inputs.source_sha }}'
        assert '--source-sha "$SOURCE_SHA"' in step['run']
    assert download['if'] == restore['if'] == condition + "'restore'"
    assert f"inputs.alert_scope == '{scope}'" in origin['if']
    assert "inputs.alert_operation == 'restore'" in origin['if']
    assert steps.index(checkout) < steps.index(capture) < steps.index(preserve) < steps.index(apply)
    assert steps.index(origin) < steps.index(download) < steps.index(restore)
    assert f'backend/scripts/{script} prepare' in capture['run']
    assert f'backend/scripts/{script} apply' in apply['run']
    assert f'backend/scripts/{script} restore' in restore['run']
    assert preserve['uses'].startswith('actions/upload-artifact@')
    assert preserve['with']['if-no-files-found'] == 'error'
    assert preserve['with']['retention-days'] == '15'
    assert preserve['with']['name'] == scope + '-${{ github.run_id }}'
    assert download['uses'].startswith('actions/download-artifact@')
    assert download['with']['name'] == scope + '-${{ inputs.source_run_id }}'
    assert restore['env']['SOURCE_RUN_ID'] == '${{ inputs.source_run_id }}'
    assert '--source-run-id "$SOURCE_RUN_ID"' in restore['run']
    assert download['with']['run-id'] == '${{ inputs.source_run_id }}'
    assert f'backend/scripts/{script}' not in workflow['on']['push']['paths']


@pytest.mark.parametrize(
    'checkout_name',
    ('Check out the pinned retry-cap alert definitions', 'Check out the pinned idle-backlog alert definitions'),
)
def test_code_that_holds_the_grafana_token_comes_from_the_dispatch_commit(checkout_name):
    workflow = load_workflow()
    pinned_checkout = step_by_name(workflow['jobs']['provision']['steps'], checkout_name)
    pinned_dir = pinned_checkout['with']['path']
    allowed_data_references = {
        f'mkdir {pinned_dir}',
        f'tar -xf - -C {pinned_dir}',
        f'--rules-file {pinned_dir}/backend/charts/monitoring/alert-rules.json',
    }
    for job in workflow['jobs'].values():
        for step in job['steps']:
            for line in step.get('run', '').splitlines():
                if pinned_dir in line:
                    assert line.strip().removesuffix(' \\') in allowed_data_references, line
            if 'MONITOR_GRAFANA_TOKEN' in step.get('env', {}):
                assert 'working-directory' not in step
                assert 'working-directory' not in job.get('defaults', {}).get('run', {})
                assert 'working-directory' not in workflow.get('defaults', {}).get('run', {})
                checkout = job['steps'][0]
                assert checkout['uses'].startswith('actions/checkout@')
                assert 'ref' not in checkout.get('with', {})


@pytest.mark.skipif(shutil.which('jq') is None, reason='Restore provenance requires jq')
@pytest.mark.parametrize(
    'scope,head_sha,branch,status,accepted',
    [
        ('capture-retry-cap-shadow', 'b' * 40, 'main', 'completed', True),
        ('capture-retry-cap-shadow', 'b' * 40, 'feature', 'completed', False),
        ('capture-retry-cap-shadow', 'b' * 40, 'main', 'in_progress', False),
        ('batch-idle-backlog', 'b' * 40, 'main', 'completed', True),
        ('batch-idle-backlog', 'b' * 40, 'feature', 'completed', False),
        ('batch-idle-backlog', 'b' * 40, 'main', 'in_progress', False),
        ('sca-2116-page-alarms', 'b' * 40, 'main', 'completed', False),
        ('sca-2116-page-alarms', 'a' * 40, 'main', 'completed', True),
    ],
)
def test_restore_provenance_binds_pinned_scopes_to_main_run_and_page_alarms_to_head(
    scope, head_sha, branch, status, accepted
):
    steps = load_workflow()['jobs']['provision']['steps']
    verify = step_by_name(steps, 'Verify the backup came from a completed main dispatch')
    repo = 'BasedHardware/omi'
    run = {
        'workflow_id': 42,
        'head_repository': {'full_name': repo},
        'head_branch': branch,
        'head_sha': head_sha,
        'event': 'workflow_dispatch',
        'status': status,
    }
    stub = """
gh() {
  [[ "$1" == api ]] || return 1
  case "$2" in
    "repos/$GITHUB_REPOSITORY/actions/workflows/grafana_dashboard_provisioning.yml") echo 42 ;;
    "repos/$GITHUB_REPOSITORY/actions/runs/$SOURCE_RUN_ID") echo "$MOCK_RUN" ;;
    *) return 1 ;;
  esac
}
"""
    env = {
        **os.environ,
        'GITHUB_REPOSITORY': repo,
        'SOURCE_RUN_ID': '123',
        'SOURCE_SHA': 'a' * 40,
        'ALERT_SCOPE': scope,
        'MOCK_RUN': json.dumps(run),
    }
    result = subprocess.run(['bash', '-c', stub + verify['run']], env=env, capture_output=True, text=True)
    assert result.returncode == (0 if accepted else 1), result.stderr


def run_alert_validation(cwd, **overrides):
    validate = step_by_name(load_workflow()['jobs']['validate']['steps'], 'Validate alert scope and operation')
    env = {
        **os.environ,
        'EVENT_NAME': 'workflow_dispatch',
        'GITHUB_REF': 'refs/heads/main',
        'GITHUB_SHA': 'a' * 40,
        'ENVIRONMENT': 'prod',
        'ALERT_SCOPE': 'capture-retry-cap-shadow',
        'ALERT_OPERATION': 'apply',
        'MONITORING_SCOPE': 'full',
        'SOURCE_SHA': 'a' * 40,
        **overrides,
    }
    env.pop('MONITOR_GRAFANA_TOKEN', None)
    return subprocess.run(['bash', '-c', validate['run']], cwd=cwd, env=env, capture_output=True, text=True)


@pytest.mark.parametrize(
    'override',
    [
        {'ALERT_SCOPE': 'soniox-alert'},
        {'GITHUB_REF': 'refs/heads/feature'},
        {'ENVIRONMENT': 'dev'},
        {'ALERT_OPERATION': 'restore'},
    ],
)
@pytest.mark.parametrize('scope', ['device-signals', 'conversations-v3', 'cleanup'])
def test_scopes_reject_other_alert_modes_or_targets(override, scope):
    inputs = {
        'ALERT_SCOPE': 'all',
        'MONITORING_SCOPE': scope,
        'CLEANUP_OPERATION': 'plan',
        'SOURCE_SHA': '',
        **override,
    }
    assert run_alert_validation(WORKFLOW.parents[2], **inputs).returncode != 0


@pytest.mark.parametrize(
    'overrides,expected',
    [
        ({'GITHUB_REF': 'refs/heads/feature'}, 'requires main and prod'),
        ({'ENVIRONMENT': 'dev'}, 'requires main and prod'),
        ({'MONITORING_SCOPE': 'census'}, 'cannot be combined with a dashboard scope'),
        ({'SOURCE_SHA': 'B' * 40}, 'requires a full lowercase source_sha'),
        ({'ALERT_OPERATION': 'restore', 'SOURCE_RUN_ID': ''}, 'requires a positive source_run_id'),
        ({'ALERT_OPERATION': 'restore', 'SOURCE_RUN_ID': '123', 'SOURCE_SHA': 'b' * 40}, ''),
    ],
)
@pytest.mark.parametrize('scope', ('capture-retry-cap-shadow', 'batch-idle-backlog'))
def test_pinned_scope_validation_runs_offline(overrides, expected, scope):
    result = run_alert_validation(WORKFLOW.parents[2], ALERT_SCOPE=scope, **overrides)
    if expected == '':
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == expected
    else:
        assert result.returncode != 0
        assert expected in result.stderr


PINNED_SCOPES = [
    ('capture-retry-cap-shadow', 'batch-queue-safety.json', 'retry-cap-source', ('omi-capture-retry-cap-shadow-7d',)),
    (
        'batch-idle-backlog',
        'batch-idle-backlog.json',
        'batch-idle-source',
        ('omi-batch-idle-promoted', 'omi-batch-idle-50d'),
    ),
]


def pinned_origin(tmp_path, uid, split_file):
    """Build an origin whose main tip changes and then restores a reviewed definition."""
    origin = tmp_path / 'origin'
    origin.mkdir()

    def git(cwd, *args):
        return subprocess.check_output(
            [
                'git',
                '-c',
                'user.name=Workflow Test',
                '-c',
                'user.email=workflow@example.com',
                '-c',
                'commit.gpgsign=false',
                *args,
            ],
            cwd=cwd,
            text=True,
        ).strip()

    git(origin, 'init', '-q', '-b', 'main')
    git(origin, 'config', 'uploadpack.allowFilter', 'true')
    monitoring = Path('backend/charts/monitoring')
    rules_file = monitoring / 'alert-rules.json'
    (origin / rules_file).parent.mkdir(parents=True)
    shutil.copyfile(WORKFLOW.parents[2] / rules_file, origin / rules_file)
    shutil.copytree(WORKFLOW.parents[2] / monitoring / 'alerts', origin / monitoring / 'alerts')
    for path in (
        'backend/scripts/provision_retry_cap_alert.py',
        'backend/scripts/provision_batch_idle_backlog.py',
        'backend/scripts/provision_monitoring_alerts.py',
        'backend/scripts/census_age_retirement.py',
        'backend/scripts/monitoring_scope.py',
        'backend/scripts/redis_pager_route.py',
        'backend/paging/queue_routes.py',
    ):
        (origin / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(WORKFLOW.parents[2] / path, origin / path)
    git(origin, 'add', 'backend')
    git(origin, 'commit', '-qm', 'Reviewed alert definitions with the provisioner')
    pinned = git(origin, 'rev-parse', 'HEAD')
    git(origin, 'switch', '-qc', 'unmerged')
    git(origin, 'commit', '--allow-empty', '-qm', 'Unmerged alert source')
    unmerged = git(origin, 'rev-parse', 'HEAD')
    git(origin, 'switch', '-q', 'main')

    def retitle(title):
        # main keeps the combined export and the split source in step.
        for relative in (rules_file, monitoring / 'alerts' / split_file):
            path = origin / relative
            rules = json.loads(path.read_text())
            next(rule for rule in rules if rule['uid'] == uid)['title'] = title
            path.write_text(json.dumps(rules, indent=2) + '\n')
            git(origin, 'add', str(relative))
        git(origin, 'commit', '-qm', f'Alert title: {title}')
        return git(origin, 'rev-parse', 'HEAD')

    reviewed = json.loads((origin / rules_file).read_text())
    original = next(rule for rule in reviewed if rule['uid'] == uid)['title']
    changed = retitle('Changed on main after the pin')
    restored = retitle(original)
    return types.SimpleNamespace(
        origin=origin, git=git, pinned=pinned, unmerged=unmerged, changed=changed, restored=restored
    )


def shallow_dispatch_checkout(origin_state, tmp_path, name, dispatch):
    """Clone main's tip shallowly, then put the dispatch checkout on `dispatch` like actions/checkout."""
    checkout = tmp_path / name
    origin_state.git(
        tmp_path, 'clone', '-q', '--depth=1', '--no-single-branch', origin_state.origin.as_uri(), str(checkout)
    )
    if dispatch != origin_state.restored:
        origin_state.git(checkout, 'fetch', '-q', '--depth=1', 'origin', dispatch)
        origin_state.git(checkout, 'checkout', '-q', '--detach', dispatch)
    return checkout


@pytest.mark.parametrize('scope,split_file,pinned_dir,uids', PINNED_SCOPES)
def test_apply_uses_only_a_source_reachable_from_the_dispatch(
    tmp_path, isolated_git_env, scope, split_file, pinned_dir, uids
):
    origin_state = pinned_origin(tmp_path, uids[0], split_file)
    rules_file = Path('backend/charts/monitoring/alert-rules.json')

    refused = run_alert_validation(
        shallow_dispatch_checkout(origin_state, tmp_path, 'unmerged', origin_state.restored),
        ALERT_SCOPE=scope,
        GITHUB_SHA=origin_state.restored,
        SOURCE_SHA=origin_state.unmerged,
    )
    assert refused.returncode != 0
    assert 'source_sha must be reachable from the main dispatch commit' in refused.stderr
    assert 'Selected alert UID:' not in refused.stdout

    # A fresh shallow checkout makes the accepted ancestor exercise the history fetch.
    accepted_checkout = shallow_dispatch_checkout(origin_state, tmp_path, 'accepted', origin_state.restored)
    accepted = run_alert_validation(
        accepted_checkout, ALERT_SCOPE=scope, GITHUB_SHA=origin_state.restored, SOURCE_SHA=origin_state.pinned
    )
    assert accepted.returncode == 0, accepted.stderr
    assert accepted.stdout.splitlines() == [f'Selected alert UID: {uid}' for uid in uids]
    assert origin_state.git(accepted_checkout, 'rev-parse', 'HEAD') == origin_state.restored
    assert (accepted_checkout / pinned_dir / rules_file).is_file()


@pytest.mark.parametrize('scope,split_file,_pinned_dir,uids', PINNED_SCOPES)
def test_apply_refuses_a_pinned_definition_the_dispatch_commit_changed(
    tmp_path, isolated_git_env, scope, split_file, _pinned_dir, uids
):
    origin_state = pinned_origin(tmp_path, uids[0], split_file)
    checkout = shallow_dispatch_checkout(origin_state, tmp_path, 'changed', origin_state.changed)

    # The pin still passes the merged definition gate; only the dispatch commit's copy moved.
    refused = run_alert_validation(
        checkout, ALERT_SCOPE=scope, GITHUB_SHA=origin_state.changed, SOURCE_SHA=origin_state.pinned
    )
    assert refused.returncode != 0
    assert f'{uids[0]}: pinned definition differs from the dispatch commit definition' in refused.stderr
    assert 'Selected alert UID:' not in refused.stdout
    assert origin_state.git(checkout, 'rev-parse', 'HEAD') == origin_state.changed


def test_retry_cap_validation_compares_the_pin_with_the_dispatch_commit_definition():
    validate = step_by_name(load_workflow()['jobs']['validate']['steps'], 'Validate alert scope and operation')
    lines = [line.strip() for line in validate['run'].splitlines()]
    dry_run = lines.index('python3 backend/scripts/provision_retry_cap_alert.py dry-run \\')
    assert lines[dry_run + 1 : dry_run + 3] == [
        '--rules-file retry-cap-source/backend/charts/monitoring/alert-rules.json \\',
        '--dispatch-rules-file backend/charts/monitoring/alert-rules.json',
    ]


def test_cleanup_is_dispatch_only_and_upload_precedes_writes():
    workflow = load_workflow()
    assert workflow['on']['workflow_dispatch']['inputs']['cleanup_operation']['default'] == 'plan'
    steps = workflow['jobs']['provision']['steps']
    prepare = step_by_name(steps, 'Plan cleanup and capture affected dashboards')
    upload = step_by_name(steps, 'Upload dashboard backup before cleanup or restore')
    commit = step_by_name(steps, 'Recheck and commit dashboard cleanup or restore')
    assert steps.index(prepare) < steps.index(upload) < steps.index(commit)
    assert upload['with']['if-no-files-found'] == 'error'
    assert commit['if'] == upload['if'] == prepare['if'] + " && inputs.cleanup_operation != 'plan'"
    assert "inputs.scope == 'cleanup'" in prepare['if']
    assert (
        "inputs.scope != 'cleanup'" in step_by_name(steps, 'Apply production alert definitions and check drift')['if']
    )
    assert 'cleanup_grafana_dashboards' not in str(workflow['jobs']['provision-prod-ops-dashboards'])
    for mode in ('plan', 'apply', 'restore'):
        result = run_alert_validation(
            WORKFLOW.parents[2],
            MONITORING_SCOPE='cleanup',
            CLEANUP_OPERATION=mode,
            ALERT_SCOPE='all',
            SOURCE_RUN_ID='123' if mode == 'restore' else '',
            SOURCE_SHA='a' * 40 if mode == 'restore' else '',
        )
        assert result.returncode == 0, result.stderr
