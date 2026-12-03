"""SCA-6184: the region-move config copier and copy verifier plan and compare correctly."""

import json

import pytest

from scripts.firestore_migration import copy_config, verify
from scripts.firestore_migration.rest import Api, FirestoreRestError

SRC = 'projects/p/databases/(default)'
DST = 'projects/p/databases/omi-uc1'


def _index(db, group, iid, fields, state='READY', scope='COLLECTION'):
    return {
        'name': f'{db}/collectionGroups/{group}/indexes/{iid}',
        'queryScope': scope,
        'fields': fields,
        'state': state,
    }


F_UID_ASC = [{'fieldPath': 'uid', 'order': 'ASCENDING'}, {'fieldPath': '__name__', 'order': 'ASCENDING'}]
F_AT_DESC = [{'fieldPath': 'at', 'order': 'DESCENDING'}, {'fieldPath': '__name__', 'order': 'DESCENDING'}]


def _field_index(path, order, state='READY', scope='COLLECTION'):
    return {'queryScope': scope, 'fields': [{'fieldPath': path, 'order': order}], 'state': state}


def _plan(source_indexes=(), target_indexes=(), source_fields=None, target_fields=None, ss=None, ts=None):
    return copy_config.plan_copy(
        SRC, DST, source_indexes, target_indexes, source_fields or {}, target_fields or {}, ss or {}, ts or {}
    )


def test_index_identity_ignores_server_id_and_state():
    a = _index(SRC, 'conversations', 'CICAgA', F_UID_ASC)
    b = _index(DST, 'conversations', 'XYZ', F_UID_ASC, state='CREATING')
    assert copy_config.index_key(a) == copy_config.index_key(b)
    assert copy_config.index_key(a) != copy_config.index_key(_index(SRC, 'memories', 'CICAgA', F_UID_ASC))


def test_plan_creates_only_missing_indexes_under_the_target():
    plan = _plan(
        [
            _index(SRC, 'conversations', '1', F_UID_ASC),
            _index(SRC, 'memories', '2', F_AT_DESC, scope='COLLECTION_GROUP'),
        ],
        [_index(DST, 'conversations', '9', F_UID_ASC)],
    )
    assert plan.create_indexes == [
        {
            'parent': f'{DST}/collectionGroups/memories',
            'body': {'queryScope': 'COLLECTION_GROUP', 'fields': F_AT_DESC},
        }
    ]
    assert not plan.extra_target_indexes


def test_plan_copies_exemptions_and_ttl_but_not_inherited_fields():
    exempt = {'indexConfig': {'indexes': [], 'usesAncestorConfig': False}}
    ttl = {'indexConfig': {'usesAncestorConfig': True}, 'ttlConfig': {'state': 'ACTIVE'}}
    inherited = {'indexConfig': {'usesAncestorConfig': True, 'indexes': [_field_index('plain', 'ASCENDING')]}}
    plan = _plan(
        source_fields={
            'collectionGroups/users/fields/embedding': exempt,
            'collectionGroups/jobs/fields/expire_at': ttl,
            'collectionGroups/jobs/fields/plain': inherited,
        }
    )
    assert plan.patch_fields == [
        (f'{DST}/collectionGroups/jobs/fields/expire_at', {'ttlConfig': {}}, ['ttlConfig']),
        (f'{DST}/collectionGroups/users/fields/embedding', {'indexConfig': {'indexes': []}}, ['indexConfig']),
    ]


def test_field_override_patch_keeps_each_index_field_list():
    source = {'indexConfig': {'indexes': [_field_index('status', 'DESCENDING'), _field_index('status', 'ASCENDING')]}}
    plan = _plan(source_fields={'collectionGroups/c/fields/status': source})
    [(name, body, mask)] = plan.patch_fields
    assert mask == ['indexConfig']
    assert sorted(i['fields'][0]['order'] for i in body['indexConfig']['indexes']) == ['ASCENDING', 'DESCENDING']
    assert all('state' not in i and i['fields'][0]['fieldPath'] == 'status' for i in body['indexConfig']['indexes'])


def test_plan_is_empty_when_target_already_matches():
    field = {'indexConfig': {'indexes': [_field_index('x', 'ASCENDING', 'READY')]}}
    target_field = {'indexConfig': {'indexes': [_field_index('x', 'ASCENDING', 'CREATING')]}}
    plan = _plan(
        [_index(SRC, 'c', '1', F_UID_ASC)],
        [_index(DST, 'c', '2', F_UID_ASC)],
        {'collectionGroups/c/fields/x': field},
        {'collectionGroups/c/fields/x': target_field},
        {'pointInTimeRecoveryEnablement': 'POINT_IN_TIME_RECOVERY_ENABLED'},
        {'pointInTimeRecoveryEnablement': 'POINT_IN_TIME_RECOVERY_DISABLED'},
    )
    assert plan.empty()
    assert plan.settings_diff == {
        'pointInTimeRecoveryEnablement': ('POINT_IN_TIME_RECOVERY_ENABLED', 'POINT_IN_TIME_RECOVERY_DISABLED')
    }


def test_hash_ignores_key_order_and_reference_database_but_flags_foreign_references():
    src_doc = {'fields': {'b': {'integerValue': '1'}, 'ref': {'referenceValue': f'{SRC}/documents/users/u1'}}}
    dst_same = {'fields': {'ref': {'referenceValue': f'{DST}/documents/users/u1'}, 'b': {'integerValue': '1'}}}
    dst_stale = {'fields': {'ref': {'referenceValue': f'{SRC}/documents/users/u1'}, 'b': {'integerValue': '1'}}}
    foreign_same, foreign_stale = [], []
    expected = verify.document_hash(src_doc, SRC, [])
    assert verify.document_hash(dst_same, DST, foreign_same) == expected
    assert verify.document_hash(dst_stale, DST, foreign_stale) == expected
    assert foreign_same == [] and foreign_stale == [f'{SRC}/documents/users/u1']
    changed = {'fields': {'b': {'integerValue': '2'}, 'ref': {'referenceValue': f'{DST}/documents/users/u1'}}}
    assert verify.document_hash(changed, DST, []) != expected


def test_target_reference_still_naming_the_source_fails_verification():
    other = 'projects/p/databases/omi-flags/documents/flags/f1'
    docs = [
        {'name': f'{SRC}/documents/c/1', 'fields': {'r': {'referenceValue': f'{SRC}/documents/users/u1'}}},
        {'name': f'{SRC}/documents/c/2', 'fields': {'r': {'referenceValue': other}}},
    ]
    target = {
        f'{DST}/documents/c/1': {
            'name': f'{DST}/documents/c/1',
            'fields': {'r': {'referenceValue': f'{SRC}/documents/users/u1'}},
        },
        f'{DST}/documents/c/2': {'name': f'{DST}/documents/c/2', 'fields': {'r': {'referenceValue': other}}},
    }
    result = verify.GroupResult('c', source_count=2, target_count=2)
    verify.compare_documents(docs, _FakeApi(target), SRC, DST, result)
    assert result.mismatched == 0
    assert result.foreign_references_in_target == 2
    assert result.stale_source_references_in_target == 1
    assert not result.ok


def test_reference_count_walks_maps_and_arrays():
    fields = {
        'a': {'mapValue': {'fields': {'r': {'referenceValue': 'x'}}}},
        'b': {'arrayValue': {'values': [{'referenceValue': 'y'}, {'stringValue': 'z'}]}},
    }
    assert verify.count_references(fields) == 2


def test_rebase_name_refuses_a_document_of_another_database():
    assert verify.rebase_name(f'{SRC}/documents/users/u1', SRC, DST) == f'{DST}/documents/users/u1'
    with pytest.raises(ValueError):
        verify.rebase_name(f'{DST}/documents/users/u1', SRC, DST)


def test_segments_cover_the_whole_group_with_half_open_bounds():
    c1 = {'values': [{'referenceValue': 'a'}]}
    c2 = {'values': [{'referenceValue': 'b'}]}
    assert verify.segments([]) == [(None, None)]
    parts = verify.segments([c1, c2])
    assert parts == [(None, c1), (c1, c2), (c2, None)]
    query = verify.bounded_query('g', c1, c2)
    assert query['startAt'] == {'values': c1['values'], 'before': True}
    assert query['endAt'] == {'values': c2['values'], 'before': True}
    assert query['from'] == [{'collectionId': 'g', 'allDescendants': True}]


class _FakeApi:
    def __init__(self, target):
        self.target = target

    def request(self, method, path, body=None, **_):
        assert path == f'{DST}/documents:batchGet'
        return [
            {'found': self.target[name]} if name in self.target else {'missing': name} for name in body['documents']
        ]


def test_compare_counts_missing_and_mismatched_documents():
    docs = [
        {'name': f'{SRC}/documents/c/1', 'fields': {'v': {'integerValue': '1'}}},
        {'name': f'{SRC}/documents/c/2', 'fields': {'v': {'integerValue': '2'}}},
        {'name': f'{SRC}/documents/c/3', 'fields': {'v': {'integerValue': '3'}}},
    ]
    target = {
        f'{DST}/documents/c/1': {'name': f'{DST}/documents/c/1', 'fields': {'v': {'integerValue': '1'}}},
        f'{DST}/documents/c/2': {'name': f'{DST}/documents/c/2', 'fields': {'v': {'integerValue': '9'}}},
    }
    result = verify.GroupResult('c', source_count=3, target_count=3)
    verify.compare_documents(docs, _FakeApi(target), SRC, DST, result)
    assert (result.compared, result.missing_in_target, result.mismatched, result.target_docs_read) == (3, 1, 1, 3)
    assert not result.ok


class _Response:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload or {}
        self.content = json.dumps(self._payload).encode()
        self.text = self.content.decode()

    def json(self):
        return self._payload


class _Session:
    def __init__(self, statuses):
        self.statuses = list(statuses)

    def request(self, *_args, **_kwargs):
        return _Response(self.statuses.pop(0), {'ok': True})


def test_api_retries_transient_errors_then_raises_with_status():
    api = Api(_Session([503, 200]), sleep=lambda _s: None)
    assert api.request('GET', 'x') == {'ok': True}
    assert api.calls == 2
    api = Api(_Session([504, 504]), sleep=lambda _s: None)
    with pytest.raises(FirestoreRestError) as caught:
        api.request('GET', 'x', retryable=frozenset({429, 503}))
    assert caught.value.status == 504 and api.calls == 1


class _RecordingApi:
    def __init__(self):
        self.calls = []

    def request(self, method, path, params=None, body=None, **_):
        self.calls.append((method, path, params, body))
        return {}


def test_apply_sends_field_mask_as_the_update_mask_query_parameter():
    plan = copy_config.Plan(
        patch_fields=[(f'{DST}/collectionGroups/c/fields/x', {'ttlConfig': {}}, ['indexConfig', 'ttlConfig'])]
    )
    api = _RecordingApi()
    assert copy_config.apply_plan(api, plan, pause=0) == []
    assert api.calls == [
        ('PATCH', f'{DST}/collectionGroups/c/fields/x', {'updateMask': 'indexConfig,ttlConfig'}, {'ttlConfig': {}})
    ]
