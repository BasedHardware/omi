"""The half-deleted tool only counts."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from scripts import complete_half_deleted_conversations as cleanup


@pytest.fixture
def runtime(monkeypatch):
    client = MagicMock()
    client.project = 'plane-a'
    client._database = '(default)'
    client.collection.return_value.select.return_value.stream.return_value = []
    monkeypatch.setenv('PINECONE_INDEX_NAME', 'index-a')
    monkeypatch.setattr(cleanup, 'runtime_client', lambda: client)
    monkeypatch.setattr(
        cleanup, 'scan', lambda *a: iter([('u1', 'live-1', 'live'), ('u1', 'gone-1', 'gone'), ('u2', 'live-2', 'live')])
    )
    return SimpleNamespace(client=client, digest=cleanup.runtime_digest(cleanup.runtime_bindings(client)))


def test_reports_counts_and_the_runtime_digest(runtime, capsys):
    assert cleanup.main([]) == 0
    out = capsys.readouterr().out
    assert f'runtime_digest={runtime.digest}' in out
    assert '"firestore_project": "plane-a"' in out and '"pinecone_index": "index-a"' in out
    assert 'conversation_live=2' in out and 'accounts_with_live_leftovers=2' in out


def test_pending_count_excludes_readiness_control_metadata(runtime, capsys):

    runtime.client.collection.return_value.select.return_value.stream.return_value = [
        SimpleNamespace(id='a' * 64),
        SimpleNamespace(id='_owner_scan_v1_readiness'),
        SimpleNamespace(id='b' * 64),
    ]
    assert cleanup.main([]) == 0
    assert 'batch_purge_obligations_pending=2' in capsys.readouterr().out


def test_standalone_production_scan_reports_the_named_database(runtime, monkeypatch, capsys):
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    standalone = MagicMock(return_value=runtime.client)
    monkeypatch.setattr(cleanup.firestore, 'Client', standalone)

    assert cleanup.main(['--project', 'based-hardware']) == 0
    standalone.assert_called_once_with(project='based-hardware', database='omi-uc1')
    assert (
        'bindings={"firestore_database": "omi-uc1", "firestore_project": "based-hardware"}' in capsys.readouterr().out
    )


class ReadOnlyRef:
    """Offers only the reads the count needs, so any write or delete raises."""

    def __init__(self, rows, path=''):
        self.rows, self.path = rows, path
        self.id = path.rsplit('/', 1)[-1]

    @property
    def parent(self):
        return ReadOnlyRef(self.rows, self.path.rsplit('/', 1)[0])

    def document(self, name):
        return ReadOnlyRef(self.rows, f'{self.path}/{name}'.lstrip('/'))

    collection = document

    def collection_group(self, name):
        found = [path for path in self.rows if path.split('/')[-2] == name]
        return SimpleNamespace(select=lambda fields: SimpleNamespace(stream=lambda: map(self.snapshot, found)))

    def select(self, fields):
        return SimpleNamespace(stream=lambda: iter(()))

    def snapshot(self, path):
        return SimpleNamespace(
            id=path.rsplit('/', 1)[-1],
            reference=ReadOnlyRef(self.rows, path),
            exists=path in self.rows,
            to_dict=lambda: dict(self.rows[path]),
        )

    def get_all(self, refs, field_paths):
        assert field_paths == ['deleted']
        return [self.snapshot(ref.path) for ref in refs]


def test_the_whole_run_only_reads(monkeypatch, capsys):
    marker = {'deleted_at': datetime(2026, 12, 1, tzinfo=timezone.utc)}
    rows = {f'users/u1/deleted_conversations/{name}': marker for name in ('live', 'hidden', 'gone')}
    rows['users/u1/deleted_conversations/owed'] = {**marker, 'erase_owed': True}
    rows['users/u1/conversations/owed'] = {'deleted': True}
    rows |= {'users/u1/conversations/live': {}, 'users/u1/conversations/hidden': {'deleted': True}}
    before = {path: dict(row) for path, row in rows.items()}
    monkeypatch.setattr(cleanup, 'runtime_client', lambda: ReadOnlyRef(rows))
    assert cleanup.main([]) == 0
    out = capsys.readouterr().out
    for state in ('live', 'soft_deleted', 'erase_owed', 'gone'):
        assert f'conversation_{state}=1' in out
    assert rows == before


@pytest.mark.parametrize('extra', [['--execute'], ['--execute', '--confirm-runtime', 'digest'], ['--limit', '1']])
def test_the_erase_options_are_refused(runtime, extra):
    with pytest.raises(SystemExit) as refused:
        cleanup.main(extra)
    assert refused.value.code == 2
