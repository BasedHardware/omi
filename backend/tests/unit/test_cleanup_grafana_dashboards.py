"""Exercise dashboard cleanup against an in-memory Grafana API, including rollback."""

import copy
import json
from pathlib import Path

import pytest


@pytest.fixture
def cleanup(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'scripts'))
    from scripts import cleanup_grafana_dashboards

    return cleanup_grafana_dashboards


class FakeGrafana:
    def __init__(self, cleanup):
        self.org = 1
        self.boards = {
            uid: {
                'dashboard': {'uid': uid, 'title': title, 'id': i, 'version': 3},
                'meta': {'folderUid': '' if uid in cleanup.GENERAL else 'old', 'provisioned': False},
            }
            for i, (uid, title) in enumerate(cleanup.TITLES.items(), 1)
        }
        self.folders = []
        self.alerts = {}
        self.writes = []

    def rules(self):
        return self.alerts

    def request(self, path, body=None, method='GET'):
        uid = path.split('/')[-1]
        if method == 'GET':
            if path == '/api/org':
                return {'id': self.org}
            if path.startswith('/api/search?'):
                page = int(path.split('page=')[1])
                return [{'uid': key} for key in list(self.boards)[(page - 1) * 15 : page * 15]]
            if path.startswith('/api/folders?'):
                return self.folders
            return copy.deepcopy(self.boards[uid])
        self.writes.append((method, path))
        if method == 'DELETE':
            return self.boards.pop(uid)
        if path == '/api/folders':
            self.folders.append(body)
            return body
        assert path == '/api/dashboards/db' and body['overwrite'] is False
        board = body['dashboard']
        self.boards[board['uid']] = {
            'dashboard': board,
            'meta': {'folderUid': body['folderUid'], 'provisioned': False},
        }


SHA = 'a' * 40


@pytest.mark.parametrize('reason', ['org', 'title', 'provisioned', 'dashboard', 'alert', 'missing'])
def test_preflight_refuses_before_writing(cleanup, tmp_path, reason):
    api = FakeGrafana(cleanup)
    target = next(iter(cleanup.DELETE))
    other = api.boards['omi-weekly-reliability']
    if reason == 'org':
        api.org = 2
    elif reason == 'title':
        api.boards[target]['dashboard']['title'] += ' renamed'
    elif reason == 'provisioned':
        other['meta']['provisioned'] = True
    elif reason == 'dashboard':
        other['dashboard']['links'] = [{'url': '/d/' + target}]
    elif reason == 'alert':
        api.alerts['a'] = {'annotations': {'__dashboardUid__': target}}
    else:
        del api.boards['omi-core-features']
    with pytest.raises(ValueError):
        cleanup.run(api, 'apply', tmp_path / 'backup', SHA, '1')
    assert not api.writes and not list(tmp_path.iterdir())


def test_plan_apply_rerun_restore(cleanup, tmp_path, capsys):
    api = FakeGrafana(cleanup)
    before = copy.deepcopy(api.boards)
    backup = tmp_path / 'apply'
    cleanup.run(api, 'plan', backup, SHA, '1')
    output = capsys.readouterr().out
    assert all(uid in output for uid in before)
    assert not api.writes and not backup.exists()
    cleanup.run(api, 'apply', backup, SHA, '1')
    with backup.open() as stream:
        assert json.load(stream)['boards'] == before
    assert not api.writes
    cleanup.run(api, 'apply', backup, SHA, '1', commit=True)
    assert before.keys() - api.boards.keys() == {'fedizdcosu1oga', 'your_custom_uid_X0dfg'}
    assert {uid: entry['meta']['folderUid'] for uid, entry in api.boards.items()} == cleanup.DESTINATIONS
    api.writes.clear()
    for commit in (False, True):
        cleanup.run(api, 'apply', tmp_path / 'again', SHA, '2', commit=commit)
    assert not api.writes
    with pytest.raises(ValueError, match='wrong cleanup'):
        cleanup.run(api, 'restore', tmp_path / 'wrong', SHA, '3', source=(backup, SHA, '2'))
    api.boards['omi-llm-gateway-prod']['dashboard']['description'] = 'later edit'
    for commit in (False, True):
        cleanup.run(api, 'restore', tmp_path / 'restore', SHA, '3', source=(backup, SHA, '1'), commit=commit)
    assert api.boards.keys() == before.keys()
    assert api.boards['omi-llm-gateway-prod']['dashboard']['description'] == 'later edit'
    for uid, entry in before.items():
        assert api.boards[uid]['meta'] == entry['meta']
        assert api.boards[uid]['dashboard']['title'] == entry['dashboard']['title']


def test_change_after_upload_aborts(cleanup, tmp_path):
    api = FakeGrafana(cleanup)
    backup = tmp_path / 'backup'
    cleanup.run(api, 'apply', backup, SHA, '1')
    api.boards['fedizdcosu1oga']['dashboard']['version'] += 1
    with pytest.raises(ValueError, match='changed after backup'):
        cleanup.run(api, 'apply', backup, SHA, '1', commit=True)
    assert not api.writes
