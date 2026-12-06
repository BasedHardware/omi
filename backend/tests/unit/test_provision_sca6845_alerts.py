"""Keep the SCA-6845 restore focused on the historical backup and three rule UIDs."""

import copy
import json
from pathlib import Path

import pytest
import yaml

from scripts import provision_sca6845_alerts as recovery

ROOT = Path(__file__).resolve().parents[3]


class Grafana:
    def __init__(self, rules):
        self.rules = copy.deepcopy(rules)
        self.puts = []

    def request(self, path, body=None, method='GET'):
        if path == '/api/org':
            assert method == 'GET'
            return {'id': 1}
        prefix, _, uid = path.rpartition('/')
        assert prefix == recovery.API and uid in recovery.REVIEWED
        if method == 'GET':
            return copy.deepcopy(self.rules[uid] | {'provenance': 'api'})
        assert method == 'PUT' and body['uid'] == uid
        self.rules[uid] = body
        self.puts.append(uid)


@pytest.fixture
def snapshot(monkeypatch, tmp_path):
    # Exercise the restore against its backup even after main's alert definitions change.
    previous = {uid: {'uid': uid, 'title': 'Old', 'orgID': 1} for uid in recovery.REVIEWED}
    applied = {uid: rule | {'title': 'Applied'} for uid, rule in previous.items()}
    monkeypatch.setattr(
        recovery,
        'REVIEWED',
        {
            uid: (recovery.digest(recovery.comparable(rule)), recovery.digest(recovery.comparable(applied[uid])))
            for uid, rule in previous.items()
        },
    )
    run_id = '47541636970'
    path = tmp_path / 'sca6845-preimage.json'
    path.write_text(json.dumps({'source': recovery.SOURCE, 'run_id': run_id, 'previous': previous}))
    return path, run_id, previous, applied


def test_restore_replays_only_rules_that_were_applied(snapshot):
    path, run_id, previous, applied = snapshot
    uid = 'omi-cr-start-fail'
    api = Grafana(previous | {uid: applied[uid]})
    backup = recovery.load_backup(path, run_id)
    recovery.restore_rules(api, backup)
    assert api.puts == [uid]
    assert api.rules == previous
    api.puts.clear()
    recovery.restore_rules(api, backup)
    assert api.puts == []


def test_restore_refuses_changed_live_rules_without_writing(snapshot):
    path, run_id, _, applied = snapshot
    api = Grafana(applied | {'omi-cr-start-fail': applied['omi-cr-start-fail'] | {'title': 'Later update'}})
    with pytest.raises(ValueError, match='live rule differs'):
        recovery.restore_rules(api, recovery.load_backup(path, run_id))
    assert api.puts == []


def test_backup_refuses_unrelated_uids_and_wrong_run(snapshot):
    path, run_id, _, _ = snapshot
    with pytest.raises(ValueError, match='backup identity'):
        recovery.load_backup(path, '2')
    backup = json.loads(path.read_text())
    backup['previous']['unrelated'] = {'uid': 'unrelated'}
    path.write_text(json.dumps(backup))
    with pytest.raises(ValueError, match='exactly the reviewed rule UIDs'):
        recovery.load_backup(path, run_id)


def test_workflow_is_restore_only_with_prod_gate_and_shared_lock():
    path = ROOT / '.github/workflows/grafana_sca6845_alert_recovery.yml'
    workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    assert set(workflow['on']) == {'workflow_dispatch'}
    assert set(workflow['on']['workflow_dispatch']['inputs']) == {'backup_run'}
    job = workflow['jobs']['recover']
    assert job['environment'] == 'prod'
    assert "github.ref == 'refs/heads/main'" in job['if']
    assert job['concurrency'] == {'group': 'grafana-alert-provisioning-prod', 'cancel-in-progress': 'false'}
    steps = {step['name']: step for step in job['steps'] if 'name' in step}
    assert list(steps) == [
        'Confirm the approved apply run',
        'Fetch the approved apply preimage',
        'Restore the three rules from the backup',
    ]
    assert steps['Confirm the approved apply run']['run'] == 'test "$BACKUP_RUN" = 47541636970'
    assert steps['Fetch the approved apply preimage']['with']['run-id'] == '${{ inputs.backup_run }}'
