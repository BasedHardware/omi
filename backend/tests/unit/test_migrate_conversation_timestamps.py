"""scripts/migrate_conversation_timestamps.py: dry-run default, project confirm, no early stop."""

from datetime import datetime, timezone

import pytest

import scripts.migrate_conversation_timestamps as script

NATIVE = datetime(2026, 6, 2, tzinfo=timezone.utc)


class _Conversation:
    def __init__(self, doc_id, data, writes):
        self.id = doc_id
        self.data = data
        self.update_time = NATIVE
        self.reference = self
        self._writes = writes

    def to_dict(self):
        return dict(self.data)

    def update(self, updates, option=None):
        assert option is not None
        self.data.update(updates)
        self._writes.append((self.id, sorted(updates)))


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def document(self, uid):
        return _Query(self._rows[uid]) if isinstance(self._rows, dict) else self

    def collection(self, _name):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def stream(self):
        return iter(self._rows)


class _Db:
    project = 'test-project'

    def __init__(self):
        self.writes = []
        newest = {'created_at': NATIVE, 'started_at': NATIVE, 'finished_at': NATIVE}
        older = {'created_at': NATIVE, 'started_at': '2026-06-01T00:00:00Z', 'finished_at': NATIVE}
        self.users = {
            'a': [_Conversation('new', newest, self.writes), _Conversation('old', older, self.writes)],
            'b': [_Conversation('b1', {'created_at': '2026-06-01T00:00:00Z'}, self.writes)],
        }

    def collection(self, _name):
        return _Query(self.users)


@pytest.fixture
def db(monkeypatch):
    fake = _Db()
    monkeypatch.setattr(script, 'db', fake)
    monkeypatch.setattr(script, 'get_users_uid', lambda: ['b', 'a'])
    return fake


def test_default_run_writes_nothing(db, tmp_path):
    checkpoint = tmp_path / 'checkpoint'
    assert script.main(['--checkpoint', str(checkpoint)]) == 0
    assert db.writes == []
    assert not checkpoint.exists()


@pytest.mark.parametrize('confirm', [[], ['--confirm-project', 'other']])
def test_apply_without_matching_project_exits_2(db, confirm):
    with pytest.raises(SystemExit) as exit_info:
        script.main(['--apply', *confirm])
    assert exit_info.value.code == 2
    assert db.writes == []


def test_apply_fixes_older_rows_once(db, tmp_path):
    checkpoint = tmp_path / 'checkpoint'
    argv = ['--apply', '--confirm-project', 'test-project']
    assert script.main([*argv, '--checkpoint', str(checkpoint)]) == 0
    assert isinstance(db.users['a'][1].data['started_at'], datetime)
    assert sorted(db.writes) == [('b1', ['created_at']), ('old', ['started_at'])]
    assert checkpoint.read_bytes() == b'b'

    assert script.main(argv) == 0
    assert len(db.writes) == 2


def test_checkpoint_does_not_pass_a_failed_user(db, tmp_path):
    def fail(*_args, **_kwargs):
        raise RuntimeError('precondition failed')

    db.users['b'][0].update = fail
    checkpoint = tmp_path / 'checkpoint'
    argv = ['--apply', '--confirm-project', 'test-project', '--checkpoint', str(checkpoint)]
    assert script.main(argv) == 1
    assert checkpoint.read_bytes() == b'a'
