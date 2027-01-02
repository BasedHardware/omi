"""Exercise dashboard cleanup against an in-memory Grafana API, including rollback."""

import copy
import json
import shlex
from pathlib import Path

import pytest
import yaml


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
        self.unlisted = {}

    def rules(self):
        return self.alerts

    def request(self, path, body=None, method='GET'):
        uid = path.split('/')[-1]
        if method == 'GET':
            if path == '/api/org':
                return {'id': self.org}
            if path.startswith('/api/search?'):
                page = int(path.split('page=')[1])
                listed = [key for key in self.boards if key not in self.unlisted]
                return [{'uid': key} for key in listed[(page - 1) * 15 : page * 15]]
            if path.startswith('/api/folders?'):
                return self.folders
            status = self.unlisted.get(uid, 200) if uid in self.boards else 404
            if status != 200:
                raise ValueError(f'Grafana GET {path}: HTTP {status}')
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


@pytest.mark.parametrize('reason', ['org', 'title', 'provisioned', 'dashboard', 'alert', 'missing', 'hidden'])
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
    elif reason == 'hidden':
        api.unlisted[target] = 403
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
    assert before.keys() - api.boards.keys() == cleanup.DELETE.keys()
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


ZOMBIE = '8709ff88-b089-4e34-9ddb-999a11440fdb'


def test_board_missing_from_search_is_still_deleted(cleanup, tmp_path, capsys):
    """Search omits boards without a role grant, which left the old Pusher board live after a clean plan."""
    api = FakeGrafana(cleanup)
    api.unlisted[ZOMBIE] = 200
    cleanup.run(api, 'plan', tmp_path / 'plan', SHA, '1')
    line = next(line for line in capsys.readouterr().out.splitlines() if ZOMBIE in line)
    assert line.startswith('DELETE') and '(absent)' not in line
    for commit in (False, True):
        cleanup.run(api, 'apply', tmp_path / 'apply', SHA, '1', commit=commit)
    assert ZOMBIE not in api.boards
    with open(tmp_path / 'apply') as stream:
        assert ZOMBIE in json.load(stream)['boards']


def test_unreadable_board_is_reported_and_never_called_absent(cleanup, tmp_path, capsys):
    api = FakeGrafana(cleanup)
    api.unlisted[ZOMBIE] = 403
    with pytest.raises(ValueError, match=f'{ZOMBIE}: cannot prove .* HTTP 403'):
        cleanup.run(api, 'plan', tmp_path / 'plan', SHA, '1')
    assert '(absent)' not in capsys.readouterr().out


def test_restore_accepts_a_backup_made_before_the_delete_list_grew(cleanup, tmp_path):
    """The first cleanup moved these boards to the incident folder; its backup stays restorable for 15 days."""
    api = FakeGrafana(cleanup)
    first_deletes = ('fedizdcosu1oga', 'your_custom_uid_X0dfg')
    never_managed = (ZOMBIE, '57c2a5ea-c310-4401-ac72-54dbc6da4c7e')
    before = {uid: copy.deepcopy(entry) for uid, entry in api.boards.items() if uid not in never_managed}
    backup = tmp_path / 'first'
    backup.write_text(json.dumps({'operation': 'apply', 'sha': SHA, 'run_id': '1', 'boards': before}))
    for uid in first_deletes:
        del api.boards[uid]
    for uid, entry in api.boards.items():
        if uid not in never_managed:
            entry['meta']['folderUid'] = '' if uid in cleanup.GENERAL else cleanup.INCIDENT
    for commit in (False, True):
        cleanup.run(api, 'restore', tmp_path / 'restore', SHA, '2', source=(backup, SHA, '1'), commit=commit)
    for uid, entry in before.items():
        assert api.boards[uid]['meta'] == entry['meta'], uid


REPO = Path(__file__).resolve().parents[3]


def test_git_and_the_workflow_cannot_bring_a_deleted_board_back(cleanup):
    sources = {}
    for path in (REPO / 'backend/charts/monitoring/dashboards').rglob('*.json'):
        with path.open() as stream:
            sources[json.load(stream)['uid']] = path.name
    assert not sources.keys() & cleanup.DELETE.keys()
    assert not cleanup.DELETE.keys() & cleanup.DESTINATIONS.keys()

    with open(REPO / '.github/workflows/grafana_dashboard_provisioning.yml') as stream:
        jobs = yaml.safe_load(stream)['jobs']
    expressions = [step.get('env', {}).get('DASHBOARD_ALLOWLIST') for step in jobs['provision']['steps']]
    dispatch = next(filter(None, expressions)).split("'")[3].split(',')
    steps = {step.get('name'): step for step in jobs['provision-prod-ops-dashboards']['steps']}
    command = shlex.split(steps['Provision prod Ops dashboards (dashboard JSON only)']['run'], comments=True)
    push = command[command.index('--allowlist') + 1].split(',')
    assert dispatch == push and len(push) == len(set(push))
    assert set(push) <= set(sources.values())
