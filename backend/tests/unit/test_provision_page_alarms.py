"""Exercise the five-rule write boundary against the legacy Grafana API shape."""

import copy
import json
from pathlib import Path

import pytest


@pytest.fixture
def page(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'scripts'))
    import provision_page_alarms

    return provision_page_alarms


class FakeGrafana:
    def __init__(self, page, rules):
        self.page = page
        self.live = copy.deepcopy(rules)
        self.writes = []
        self.after_put = None

    def rules(self):
        return copy.deepcopy(self.live)

    def request(self, path, body=None, method='GET', *, editable=False):
        if path == '/api/org' and method == 'GET':
            return {'id': 1}
        if path == self.page.CONTACT_POINTS_PATH and method == 'GET':
            return [{'name': self.page.RECEIVER, 'type': 'telegram'}]
        assert method == 'PUT'
        uid = body['uid']
        assert uid in self.page.UIDS and path == f'{self.page.API}/{uid}'
        self.writes.append(uid)
        self.live[uid] = copy.deepcopy(body) | {'provenance': '' if editable else 'api'}
        if self.after_put:
            self.after_put()


@pytest.fixture
def setup(page, monkeypatch, tmp_path):
    source = page.load_rules(page.RULES)
    prior = {}
    for index, uid in enumerate(page.UIDS):
        rule = source[uid]
        rule['isPaused'] = True
        rule['notification_settings']['repeat_interval'] = '4h' if index < 3 else '24h'
        prior[uid] = copy.deepcopy(rule) | {'provenance': 'api' if index < 3 else ''}
        rule['isPaused'] = False
        rule['notification_settings']['repeat_interval'] = '24h'
        rule['annotations']['page_disposition'] = 'Reviewed SCA-2116 disposition'
    for uid in page.CANARY_UIDS:
        prior[uid] = source[uid] | {'provenance': 'api'}
    # Pre-existing live drift elsewhere is outside the apply contract.
    prior['unrelated-live-rule'] = {
        'uid': 'unrelated-live-rule',
        'isPaused': True,
        'title': 'Live exception',
        'provenance': 'file',
    }
    monkeypatch.setattr(page, 'REVIEWED_DIGEST', page.digest({uid: page.definition(source[uid]) for uid in page.UIDS}))
    monkeypatch.setattr(page, 'probe_datasources', lambda *_: [])
    return FakeGrafana(page, prior), source, tmp_path / 'backup.json'


def test_partial_apply_restores_exactly_the_two_writes_that_landed(page, setup, capsys):
    api, source, path = setup
    original = api.rules()
    page.prepare(api, source, path, 'a' * 40, '123')
    assert not api.writes
    snapshot = page.load_snapshot(path, 'a' * 40, '123')
    assert snapshot['previous'] == {uid: original[uid] for uid in page.UIDS}

    def lose_second_put_response():
        assert json.loads(path.read_text()) == snapshot
        if len(api.writes) == 2:
            raise ValueError('connection failed after PUT landed')

    api.after_put = lose_second_put_response
    with pytest.raises(ValueError, match='after PUT landed'):
        page.change_rules(api, snapshot, restore=False)
    assert api.writes == list(page.UIDS[:2])
    assert page.signatures(api.rules()) == snapshot['non_targets']

    api.after_put = None
    api.writes.clear()
    page.change_rules(api, snapshot, restore=True)
    assert api.writes == list(page.UIDS[:2])
    for uid in page.UIDS:
        assert page._rule_matches(api.live[uid], original[uid], page._rule_provenance(original[uid]))
    assert page.signatures(api.rules()) == page.signatures(original)
    page.change_rules(api, snapshot, restore=True)
    assert api.writes == list(page.UIDS[:2])
    assert 'Changed non-target rules: 0' in capsys.readouterr().out


def test_apply_and_verify_all_five_preserves_non_targets(page, setup, capsys):
    api, source, path = setup
    page.prepare(api, source, path, 'a' * 40, '123')
    snapshot = page.load_snapshot(path, 'a' * 40, '123')
    page.change_rules(api, snapshot, restore=False)
    assert api.writes == list(page.UIDS)
    assert all(api.live[uid]['isPaused'] is False for uid in page.UIDS)
    assert {api.live[uid]['notification_settings']['repeat_interval'] for uid in page.UIDS} == {'24h'}
    assert page.signatures(api.rules()) == snapshot['non_targets']
    assert 'Changed non-target rules: 0' in capsys.readouterr().out


def test_tampered_or_wrong_run_backup_cannot_be_loaded(page, setup):
    api, source, path = setup
    page.prepare(api, source, path, 'a' * 40, '123')
    with pytest.raises(ValueError, match='selected apply run'):
        page.load_snapshot(path, 'a' * 40, '124')
    payload = json.loads(path.read_text())
    payload['previous']['outside'] = {'uid': 'outside'}
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match='exactly the five'):
        page.load_snapshot(path, 'a' * 40, '123')
    assert not api.writes


def test_live_drift_blocks_the_first_write_or_stops_remaining_writes(page, setup):
    api, source, path = setup
    page.prepare(api, source, path, 'a' * 40, '123')
    snapshot = page.load_snapshot(path, 'a' * 40, '123')
    api.live[page.UIDS[-1]]['annotations']['summary'] = 'Concurrent target edit'
    with pytest.raises(ValueError, match='live definition or provenance changed'):
        page.change_rules(api, snapshot, restore=True)
    assert not api.writes
    api.live[page.UIDS[-1]] = copy.deepcopy(snapshot['previous'][page.UIDS[-1]])

    def change_unrelated_rule():
        api.live['unrelated-live-rule']['isPaused'] = False

    api.after_put = change_unrelated_rule
    with pytest.raises(ValueError, match='non-target rules changed against live baseline: 1'):
        page.change_rules(api, snapshot, restore=False)
    assert api.writes == [page.UIDS[0]]
    api.after_put = None
    page.change_rules(api, snapshot, restore=True)
    assert api.writes == [page.UIDS[0], page.UIDS[0]]
    assert api.live['unrelated-live-rule']['isPaused'] is False


def test_unreviewed_source_and_protected_live_drift_fail_before_backup(page, setup):
    api, source, path = setup
    uid = page.UIDS[0]
    source[uid]['isPaused'] = True
    with pytest.raises(ValueError, match='must match reviewed head'):
        page.prepare(api, source, path, 'a' * 40, '123')
    source[uid]['isPaused'] = False
    api.live[uid]['notification_settings']['group_wait'] = '99s'
    with pytest.raises(ValueError, match='live drift outside disposition'):
        page.prepare(api, source, path, 'a' * 40, '123')
    assert not api.writes
    assert not path.exists()
