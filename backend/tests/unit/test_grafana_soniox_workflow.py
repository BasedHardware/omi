"""Keep the existing Grafana workflow's Soniox route scoped and reversible."""

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[3] / '.github/workflows/grafana_dashboard_provisioning.yml'


def load_workflow():
    return yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)


def step_by_name(steps, name):
    return next(step for step in steps if step.get('name') == name)


def test_soniox_scope_is_prod_gated_and_skips_every_dashboard_write():
    workflow = load_workflow()
    inputs = workflow['on']['workflow_dispatch']['inputs']
    job = workflow['jobs']['provision']
    steps = job['steps']

    assert inputs['alert_scope']['options'] == ['all', 'soniox-alert', 'sca-2116-page-alarms']
    assert inputs['alert_scope']['default'] == 'all'
    assert inputs['alert_operation']['options'] == ['apply', 'restore']
    assert job['environment'] == 'prod'
    assert job['if'] == "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    assert job['concurrency']['group'] == 'grafana-alert-provisioning-${{ matrix.environment }}'
    assert 'monitor.omiapi.com' not in WORKFLOW.read_text()

    assert (
        step_by_name(steps, 'Provision dashboards')['if']
        == "github.event_name != 'workflow_dispatch' || inputs.alert_scope == 'all'"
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

    assert inputs['scope']['options'] == ['full', 'census']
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
    origin = step_by_name(steps, 'Verify the SCA-2116 backup came from a completed main dispatch')
    download = step_by_name(steps, 'Download the selected SCA-2116 apply backup')
    restore = step_by_name(steps, 'Restore only the five SCA-2116 page alarms')
    condition = (
        "github.event_name == 'workflow_dispatch' && matrix.environment == 'prod' "
        "&& inputs.alert_scope == 'sca-2116-page-alarms' && inputs.alert_operation == "
    )
    assert capture['if'] == preserve['if'] == apply['if'] == condition + "'apply'"
    assert origin['if'] == download['if'] == restore['if'] == condition + "'restore'"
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
