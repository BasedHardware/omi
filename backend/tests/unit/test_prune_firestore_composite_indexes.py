import hashlib
import json
from types import SimpleNamespace

import pytest

from scripts import prune_firestore_composite_indexes as pruner

PREFIX = 'projects/based-hardware/databases/omi-uc1/collectionGroups'


def _index(collection, index_id, fields, api_scope='ANY_API'):
    return {
        'name': f'{PREFIX}/{collection}/indexes/{index_id}',
        'queryScope': 'COLLECTION',
        'fields': [{'fieldPath': field, 'order': 'ASCENDING'} for field in fields],
        'apiScope': api_scope,
        'state': 'READY',
    }


@pytest.mark.parametrize(
    'apply,expected_count,error',
    [
        (False, 1, None),
        (True, 1, None),
        (True, 2, 'Expected 2 unmanaged composites, found 1'),
        (True, 1, 'candidate digest differs'),
    ],
)
def test_prune_checks_unmanaged_native_indexes_against_reviewed_plan(monkeypatch, capsys, apply, expected_count, error):
    alias = _index('memories', 'alias-id', ['uid', 'created_at', '__name__'])
    declared = _index('memories', 'declared-id', ['uid', 'updated_at', '__name__'])
    unmanaged = _index('memories', 'unmanaged-id', ['uid', 'deleted_at', '__name__'])
    datastore = _index('legacy', 'datastore-id', ['a', 'b', '__name__'], 'DATASTORE_MODE_API')
    mongo = _index('legacy', 'mongo-id', ['a', 'b', '__name__'], 'MONGODB_COMPATIBLE_API')
    manifest = {
        'indexes': [
            {'collectionGroup': 'memories', 'queryScope': 'COLLECTION', 'fields': alias['fields'][:-1]},
            {'collectionGroup': 'memories', 'queryScope': 'COLLECTION', 'fields': declared['fields']},
        ]
    }
    monkeypatch.setattr(pruner.indexes, 'verify_manifest_source', lambda _: manifest)
    deletes = []

    def runner(command, **_kwargs):
        if command[:5] == ['gcloud', 'firestore', 'indexes', 'composite', 'list']:
            assert '--project=based-hardware' in command
            assert '--database=omi-uc1' in command
            return SimpleNamespace(returncode=0, stdout=json.dumps([alias, declared, unmanaged, datastore, mongo]))
        assert command[:5] == ['gcloud', 'firestore', 'indexes', 'composite', 'delete']
        deletes.append(command[5])
        return SimpleNamespace(returncode=0)

    digest = hashlib.sha256(f"{unmanaged['name']}\n".encode()).hexdigest()
    replaced_id = hashlib.sha256(f'{PREFIX}/memories/indexes/previous-id\n'.encode()).hexdigest()
    kwargs = dict(
        expected_count=expected_count,
        apply=apply,
        confirmation=pruner.CONFIRMATION,
        expected_digest=replaced_id if error == 'candidate digest differs' else digest,
        runner=runner,
    )
    if error:
        with pytest.raises(RuntimeError, match=error):
            pruner.prune(**kwargs)
    else:
        pruner.prune(**kwargs)
    output = capsys.readouterr().out
    assert f"PRUNE_CANDIDATE {unmanaged['name']}" in output
    assert f'PRUNE_DIGEST {digest}' in output
    for kept in (alias, declared, datastore, mongo):
        assert kept['name'] not in output
    if apply and not error:
        assert deletes == [unmanaged['name']]
        assert f"PRUNE_DELETED {unmanaged['name']} operation=DeleteIndex operation_name=none" in output
    else:
        assert deletes == []
        assert 'PRUNE_DELETED' not in output


def test_prune_refuses_unconfirmed_apply():
    with pytest.raises(ValueError, match=pruner.CONFIRMATION):
        pruner.prune(expected_count=1, apply=True, confirmation='APPLY_FIRESTORE_INDEXES')
