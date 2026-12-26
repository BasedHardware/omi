"""Only a fully reconciled inventory permits returning to a sweep that ignores holds."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import check_cap_staging_rollback as rollback


@pytest.fixture
def inventory():
    db, bucket = Mock(), Mock()
    query = db.collection_group.return_value.where.return_value.select.return_value.limit.return_value
    query.stream.return_value = []
    blob = SimpleNamespace(name='chunks/synthetic/cap-held/group.digest.opus.enc', generation=7)
    bucket.list_blobs.return_value = [blob]
    doc = db.collection.return_value.document.return_value.collection.return_value.document.return_value
    row = dict(audio_path=blob.name, audio_generation=7, state='held')
    doc.get.return_value.to_dict.return_value = row
    return db, bucket, query, row


@pytest.mark.parametrize('at', [0, 1, 2, 3])
def test_flag_or_unfinished_seal_before_or_after_listing_vetoes_rollback(inventory, at):
    db, bucket, query, _ = inventory
    query.stream.side_effect = [[]] * at + [[object()]]
    assert rollback.check(db, bucket) == 'pending'
    assert bucket.list_blobs.call_count == int(at >= 2)
    filters = [call.kwargs['filter'] for call in db.collection_group.return_value.where.call_args_list]
    assert [(f.field_path, f.op_string, f.value) for f in filters][:2] == [
        ('staging_cleanup', '==', True),
        ('state', 'in', ['staging', 'sealing']),
    ][: at + 1]


def test_only_exact_published_versions_are_exempt(inventory):
    db, bucket, _, row = inventory
    assert rollback.check(db, bucket) == 'clear'
    args = bucket.list_blobs.call_args.kwargs
    assert args['versions'] and args['fields'] == 'items(name,generation),nextPageToken'
    bucket.list_blobs.return_value.append(SimpleNamespace(name=row['audio_path'], generation=6))
    assert rollback.check(db, bucket) == 'unmatched'


@pytest.mark.parametrize('change', [dict(audio_path='other'), dict(state='purged'), dict(audio_generation=None)])
def test_orphans_and_unpublished_targets_block_rollback(inventory, change):
    db, bucket, _, row = inventory
    row.update(change)
    assert rollback.check(db, bucket) == 'unmatched'


def test_no_rollback_or_identifiers_on_read_failure(monkeypatch, capsys):
    monkeypatch.setattr(rollback, 'operator_firestore_database', lambda project: 'omi-uc1')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('STORAGE_EMULATOR_HOST', raising=False)
    client = Mock(side_effect=PermissionError('sensitive'))
    monkeypatch.setattr(rollback.firestore, 'Client', client)
    assert rollback.main() != 0
    client.assert_called_once()
    assert capsys.readouterr().out == 'unknown\n'
