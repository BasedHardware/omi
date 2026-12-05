"""Prevent drift and out-of-scope writes in the #27298 production recovery."""

import copy
from pathlib import Path

import pytest
import yaml

from scripts import provision_sca6845_alerts as recovery

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def rules():
    desired = recovery.desired_rules(recovery.load_rules(recovery.RULES))
    return {uid: rule | {'provenance': 'api'} for uid, rule in desired.items()}


class Grafana:
    def __init__(self, rules):
        self.rules = copy.deepcopy(rules)
        self.puts = []
        self.fail_after = None

    def request(self, path, body=None, method='GET'):
        if path == '/api/org':
            assert method == 'GET'
            return {'id': 1}
        prefix, _, uid = path.rpartition('/')
        assert prefix == recovery.API and uid in recovery.REVIEWED
        if method == 'GET':
            return copy.deepcopy(self.rules[uid])
        assert method == 'PUT' and body['uid'] == uid
        self.rules[uid] = body | {'provenance': 'api'}
        self.puts.append(uid)
        if self.fail_after == len(self.puts):
            raise ValueError('lost PUT response')


def test_read_only_plan_rejects_live_drift(rules, capsys):
    api = Grafana(rules)
    recovery.print_plan(recovery.read_targets(api), rules)
    assert capsys.readouterr().out.startswith('Plan SHA-256: ')
    assert api.puts == []
    api.rules['omi-cr-start-fail']['isPaused'] = True
    with pytest.raises(ValueError, match='live rule differs'):
        recovery.read_targets(api)


def test_backup_requires_matching_plan_and_exact_uids(rules, tmp_path):
    path = tmp_path / 'preimage.json'
    previous = recovery.read_targets(Grafana(rules))
    with pytest.raises(ValueError, match='differs from the reviewed dry run'):
        recovery.backup(path, previous, '1', '0' * 64)
    assert not path.exists()
    recovery.backup(path, previous, '1', recovery.plan_digest(previous))
    assert recovery.load_backup(path, '1') == previous
    with pytest.raises(ValueError, match='backup identity'):
        recovery.load_backup(path, '2')


def test_restore_after_partial_write_uses_only_changed_preimages(rules, monkeypatch, tmp_path):
    previous = {uid: rule | {'title': 'Previously deployed'} for uid, rule in rules.items()}
    monkeypatch.setattr(
        recovery,
        'REVIEWED',
        {
            uid: (recovery.digest(recovery.comparable(previous[uid])), reviewed[1])
            for uid, reviewed in recovery.REVIEWED.items()
        },
    )
    api = Grafana(previous)
    preimage = recovery.read_targets(api)
    path = tmp_path / 'preimage.json'
    recovery.backup(path, preimage, '1', recovery.plan_digest(preimage))
    preimage = recovery.load_backup(path, '1')
    desired = recovery.desired_rules(rules)

    api.fail_after = 2
    with pytest.raises(ValueError, match='lost PUT response'):
        recovery.change_rules(api, preimage, desired)
    assert api.puts == ['omi-cr-start-fail', 'omi-owner-identified-share-drop']
    api.puts.clear()
    api.fail_after = None
    recovery.restore_rules(api, preimage)
    assert api.puts == ['omi-cr-start-fail', 'omi-owner-identified-share-drop']
    assert api.rules == previous
    api.puts.clear()
    recovery.restore_rules(api, preimage)
    assert api.puts == []


def test_restore_does_not_load_current_source(rules, monkeypatch, tmp_path):
    api = Grafana(rules)
    path = tmp_path / 'preimage.json'
    previous = recovery.read_targets(api)
    recovery.backup(path, previous, '1', recovery.plan_digest(previous))

    def invalid_source(_path):
        pytest.fail('restore must not read alert definitions from current main')

    monkeypatch.setattr(recovery, 'load_rules', invalid_source)
    monkeypatch.setattr(recovery, 'Grafana', lambda *_args: api)
    monkeypatch.setattr(recovery.sys, 'argv', ['tool', 'restore', '--run-id', '1', '--backup', str(path)])
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fake')
    assert recovery.main() == 0
    assert api.puts == []


def test_apply_aborts_before_writes_if_datasource_canary_is_unhealthy(rules, monkeypatch, tmp_path):
    source = recovery.load_rules(recovery.RULES)
    api = Grafana(rules)
    request = api.request

    def request_with_canaries(path, body=None, method='GET'):
        if path == recovery.CONTACT_POINTS_PATH:
            assert method == 'GET'
            return [{'name': recovery.RECEIVER, 'type': 'telegram'}]
        if path.rsplit('/', 1)[-1] in recovery.CANARY_UIDS:
            assert method == 'GET'
            return source[path.rsplit('/', 1)[-1]]
        return request(path, body, method)

    path = tmp_path / 'preimage.json'
    previous = recovery.read_targets(api)
    plan = recovery.plan_digest(previous)
    recovery.backup(path, previous, '1', plan)
    monkeypatch.setattr(api, 'request', request_with_canaries)
    monkeypatch.setattr(recovery, 'probe_datasources', lambda *_args: ['omi-datasource-gmp: sentinel is unhealthy'])
    monkeypatch.setattr(recovery, 'Grafana', lambda *_args: api)
    monkeypatch.setattr(
        recovery.sys, 'argv', ['tool', 'apply', '--run-id', '1', '--backup', str(path), '--approved-plan', plan]
    )
    monkeypatch.setenv('MONITOR_GRAFANA_TOKEN', 'fake')
    assert recovery.main() == 1
    assert api.puts == []


def test_workflow_is_dispatch_only_and_preserves_preimage_before_apply():
    workflows = ROOT / '.github/workflows'
    workflow = yaml.load((workflows / 'grafana_sca6845_alert_recovery.yml').read_text(), Loader=yaml.BaseLoader)
    assert set(workflow['on']) == {'workflow_dispatch'}
    job = workflow['jobs']['recover']
    assert job['environment'] == 'prod'
    assert "github.ref == 'refs/heads/main'" in job['if']
    assert job['concurrency'] == {'group': 'grafana-alert-provisioning-prod', 'cancel-in-progress': 'false'}
    steps = {step['name']: step for step in job['steps'] if 'name' in step}
    prepare = 'Capture the reviewed live preimage'
    preserve = 'Preserve the preimage before any write'
    apply = 'Apply the reviewed plan'
    assert list(steps).index(prepare) < list(steps).index(preserve) < list(steps).index(apply)
    assert steps[prepare]['if'] == steps[preserve]['if'] == steps[apply]['if'] == "inputs.operation == 'apply'"
    assert steps[preserve]['with']['if-no-files-found'] == 'error'
    assert steps['Fetch the selected apply preimage']['with']['run-id'] == '${{ inputs.backup_run }}'
