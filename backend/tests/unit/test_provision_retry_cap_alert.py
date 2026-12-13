"""Exercise the production retry-cap scope without contacting Grafana."""

import copy
import json
import shutil
from pathlib import Path

import pytest


@pytest.fixture
def retry_cap(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'scripts'))
    import provision_retry_cap_alert

    return provision_retry_cap_alert


class FakeGrafana:
    def __init__(self, live):
        self.live = copy.deepcopy(live)
        self.writes = []
        self.after_put = lambda: None

    def rules(self):
        return copy.deepcopy(self.live)

    def request(self, path, body=None, method='GET', *, editable=False):
        if path == '/api/org' and method == 'GET':
            return {'id': 1}
        assert method == 'PUT'
        self.writes.append(path)
        self.live[body['uid']] = copy.deepcopy(body) | {'provenance': '' if editable else 'api'}
        self.after_put()


@pytest.fixture
def setup(retry_cap, tmp_path):
    desired = retry_cap.reviewed_rule(retry_cap.load_rules(retry_cap.RULES))
    previous = copy.deepcopy(desired)
    previous['provenance'] = 'api'
    query = next(entry for entry in previous['data'] if entry['refId'] == 'A')
    query['datasourceUid'] = query['model']['datasource']['uid'] = 'prometheus'
    query['model']['expr'] = 'sum(increase(omi_capture_retry_cap_total{outcome="would_quarantine"}[7d]))'
    api = FakeGrafana({retry_cap.UID: previous, 'unrelated': {'uid': 'unrelated', 'title': 'Live rule'}})
    identity = retry_cap.snapshot_identity('a' * 40, '123')
    return api, desired, previous, tmp_path / 'backup.json', identity


def test_offline_dry_run_reports_only_the_pinned_uid(retry_cap, monkeypatch, capsys):
    monkeypatch.delenv('MONITOR_GRAFANA_TOKEN', raising=False)
    monkeypatch.setattr('sys.argv', ['provision_retry_cap_alert.py', 'dry-run'])
    assert retry_cap.main() == 0
    assert capsys.readouterr().out.splitlines() == ['Selected alert UID: omi-capture-retry-cap-shadow-7d']


def test_reviewed_definition_refuses_a_later_edit(retry_cap, setup):
    _, desired, _, _, _ = setup
    with pytest.raises(ValueError, match=retry_cap.SOURCE_COMMIT):
        retry_cap.reviewed_rule({retry_cap.UID: desired | {'for': '2h'}})


@pytest.mark.parametrize(
    'dispatch_rules',
    [{}, {'omi-capture-retry-cap-shadow-7d': None}, 'retitled'],
)
def test_dispatch_definition_check_requires_the_same_rule_record(retry_cap, setup, dispatch_rules):
    _, desired, _, _, _ = setup
    if dispatch_rules == 'retitled':
        dispatch_rules = {retry_cap.UID: desired | {'title': 'Changed on main after the pin'}}
    retry_cap.check_dispatch_definition(desired, {retry_cap.UID: desired, 'unrelated': {'uid': 'unrelated'}})
    with pytest.raises(ValueError, match='pinned definition differs from the dispatch commit definition'):
        retry_cap.check_dispatch_definition(desired, dispatch_rules)


def copy_rule_tree(retry_cap, root):
    """Copy the combined export and its split sources under root."""
    monitoring = root / 'backend/charts/monitoring'
    monitoring.mkdir(parents=True)
    shutil.copytree(retry_cap.RULES.parent / 'alerts', monitoring / 'alerts')
    shutil.copyfile(retry_cap.RULES, monitoring / 'alert-rules.json')
    return monitoring / 'alert-rules.json'


def retitle_retry_cap(rules_file, title):
    """Change the UID in the combined export and its split source, so the tree still loads."""
    for path in (rules_file, *sorted((rules_file.parent / 'alerts').glob('*.json'))):
        rules = json.loads(path.read_text())
        for rule in rules:
            if rule.get('uid') == 'omi-capture-retry-cap-shadow-7d':
                rule['title'] = title
        path.write_text(json.dumps(rules, indent=2) + '\n')


def test_dry_run_refuses_a_pinned_definition_the_dispatch_commit_changed(retry_cap, tmp_path, monkeypatch, capsys):
    pinned = copy_rule_tree(retry_cap, tmp_path / 'pinned')
    changed = copy_rule_tree(retry_cap, tmp_path / 'changed')
    retitle_retry_cap(changed, 'Changed on main after the pin')

    def dry_run(dispatch_rules_file):
        monkeypatch.setattr(
            'sys.argv',
            [
                'provision_retry_cap_alert.py',
                'dry-run',
                '--rules-file',
                str(pinned),
                '--dispatch-rules-file',
                str(dispatch_rules_file),
            ],
        )
        return retry_cap.main()

    # The pin still passes the merged definition gate; only main's copy of the rule moved.
    assert dry_run(changed) == 1
    output = capsys.readouterr()
    assert 'Selected alert UID:' not in output.out
    assert (
        f'Retry-cap alert dry-run stopped: {retry_cap.UID}: pinned definition differs '
        'from the dispatch commit definition' in output.err
    )
    assert dry_run(copy_rule_tree(retry_cap, tmp_path / 'unchanged')) == 0
    assert capsys.readouterr().out.strip() == 'Selected alert UID: omi-capture-retry-cap-shadow-7d'


def test_dispatch_rules_file_is_a_dry_run_check_only(retry_cap, monkeypatch, capsys):
    monkeypatch.setattr(
        'sys.argv',
        [
            'provision_retry_cap_alert.py',
            'prepare',
            '--rules-file',
            'pinned.json',
            '--dispatch-rules-file',
            'dispatch.json',
            '--backup-file',
            'backup.json',
            '--source-sha',
            'a' * 40,
            '--source-run-id',
            '123',
        ],
    )
    with pytest.raises(SystemExit) as stop:
        retry_cap.main()
    assert stop.value.code == 2
    assert '--dispatch-rules-file is checked by dry-run only' in capsys.readouterr().err


@pytest.mark.parametrize('provenance', ['', 'api'])
def test_apply_then_restore_and_skip_already_restored_rule(retry_cap, setup, provenance, capsys):
    api, desired, previous, path, identity = setup
    api.live[retry_cap.UID]['provenance'] = previous['provenance'] = provenance
    original_live = api.rules()
    retry_cap.prepare(api, desired, path, identity)
    snapshot = retry_cap.load_snapshot(path, identity)
    assert not api.writes
    assert snapshot['previous'] == previous
    assert snapshot['non_targets'] == retry_cap.fingerprints(original_live)

    retry_cap.change_rule(api, snapshot, restore=False)
    assert retry_cap._rule_matches(api.live[retry_cap.UID], desired, provenance)
    retry_cap.change_rule(api, snapshot, restore=True)
    assert retry_cap._rule_matches(api.live[retry_cap.UID], previous, provenance)
    retry_cap.change_rule(api, snapshot, restore=True)
    assert api.writes == [f'{retry_cap.API}/{retry_cap.UID}'] * 2
    assert retry_cap.fingerprints(api.rules()) == snapshot['non_targets']
    assert capsys.readouterr().out.count('Changed non-target rules: 0') == 3


@pytest.mark.parametrize('field,value', [('source_run_id', '124'), ('source_sha', 'b' * 40), ('scope', 'another')])
def test_restore_rejects_an_artifact_from_a_different_apply(retry_cap, setup, field, value):
    api, desired, _, path, identity = setup
    retry_cap.prepare(api, desired, path, identity)
    original = json.loads(path.read_text())
    path.write_text(json.dumps(original | {field: value}))
    with pytest.raises(ValueError, match='does not match the selected apply run'):
        retry_cap.load_snapshot(path, identity)


def test_apply_fails_on_non_target_drift_before_the_put(retry_cap, setup):
    api, desired, _, path, identity = setup
    retry_cap.prepare(api, desired, path, identity)
    api.live['unrelated']['updated'] = 'changed'
    with pytest.raises(ValueError, match='non-target rules changed against live baseline: 1'):
        retry_cap.change_rule(api, retry_cap.load_snapshot(path, identity), restore=False)
    assert not api.writes


@pytest.mark.parametrize(
    'changed_uid,error', [('unrelated', 'non-target rules changed'), ('target', 'readback differs')]
)
def test_apply_fails_on_readback_drift(retry_cap, setup, changed_uid, error):
    api, desired, _, path, identity = setup
    retry_cap.prepare(api, desired, path, identity)
    uid = retry_cap.UID if changed_uid == 'target' else changed_uid
    api.after_put = lambda: api.live[uid].update(title='changed during PUT')
    with pytest.raises(ValueError, match=error):
        retry_cap.change_rule(api, retry_cap.load_snapshot(path, identity), restore=False)
    assert api.writes == [f'{retry_cap.API}/{retry_cap.UID}']


def test_restore_refuses_to_overwrite_a_new_target_edit(retry_cap, setup):
    api, desired, _, path, identity = setup
    retry_cap.prepare(api, desired, path, identity)
    api.live[retry_cap.UID]['title'] = 'operator edit'
    with pytest.raises(ValueError, match='live rule differs'):
        retry_cap.change_rule(api, retry_cap.load_snapshot(path, identity), restore=True)
    assert not api.writes
