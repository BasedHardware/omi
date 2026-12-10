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


# copy_docs: the region-move copier


def test_copier_rebases_source_references_in_nested_values_and_leaves_foreign_ones():
    from scripts.firestore_migration import copy_docs

    other = 'projects/p/databases/omi-flags/documents/flags/f1'
    fields = {
        'r': {'referenceValue': f'{SRC}/documents/users/u1'},
        'm': {'mapValue': {'fields': {'a': {'arrayValue': {'values': [{'referenceValue': f'{SRC}/documents/x/1'}]}}}}},
        'f': {'referenceValue': other},
        's': {'stringValue': f'{SRC}/documents/users/u1'},
    }
    write = copy_docs.target_write({'name': f'{SRC}/documents/c/1', 'fields': fields}, SRC, DST)
    assert write['update']['name'] == f'{DST}/documents/c/1'
    out = write['update']['fields']
    assert out['r'] == {'referenceValue': f'{DST}/documents/users/u1'}
    assert out['m']['mapValue']['fields']['a']['arrayValue']['values'][0] == {'referenceValue': f'{DST}/documents/x/1'}
    assert out['f'] == {'referenceValue': other}
    assert out['s'] == fields['s']
    with pytest.raises(ValueError):
        copy_docs.target_write({'name': f'{DST}/documents/c/1'}, SRC, DST)


def test_copier_shards_partition_the_plan():
    from scripts.firestore_migration import copy_docs

    shards = [copy_docs.shard_indexes(10, k, 3) for k in range(3)]
    assert sorted(i for s in shards for i in s) == list(range(10))
    with pytest.raises(ValueError):
        copy_docs.shard_indexes(10, 3, 3)


def test_copier_plan_file_refuses_another_read_time_target_or_group_list(tmp_path):
    from scripts.firestore_migration import copy_docs

    path = tmp_path / 'plan.json'
    stored = {'source': SRC, 'target': DST, 'read_time': 'T1', 'groups': ['c'], 'segments': [['c', None, None]]}
    path.write_text(json.dumps(stored))
    plan = copy_docs.load_or_make_plan(str(path), None, SRC, DST, 'T1', [('c', 10)], 5000)
    assert plan.segments == [['c', None, None]]
    with pytest.raises(SystemExit):
        copy_docs.load_or_make_plan(str(path), None, SRC, DST, 'T2', [('c', 10)], 5000)
    with pytest.raises(SystemExit):
        copy_docs.load_or_make_plan(str(path), None, SRC, 'projects/p/databases/other', 'T1', [('c', 10)], 5000)
    with pytest.raises(SystemExit):  # a group added to the groups file after the plan was made
        copy_docs.load_or_make_plan(str(path), None, SRC, DST, 'T1', [('c', 10), ('d', 10)], 5000)
    path.write_text(json.dumps({**stored, 'segments': []}))
    with pytest.raises(SystemExit):
        copy_docs.load_or_make_plan(str(path), None, SRC, DST, 'T1', [('c', 10)], 5000)


def test_copier_throttle_judges_once_per_window():
    from scripts.firestore_migration import copy_docs

    now = [0.0]
    throttle = copy_docs.Throttle(20, 64, window=15, clock=lambda: now[0])
    throttle.acquire()
    throttle.release(400, 100)  # 20% retried, but the window has not passed: no change yet
    assert throttle.limit == 20
    now[0] = 15
    throttle.acquire()
    throttle.release(0, 0)
    assert throttle.limit == 15  # backs off by a quarter
    now[0] = 30
    throttle.acquire()
    throttle.release(950, 50)  # 5% retried: hold
    assert throttle.limit == 15
    now[0] = 45
    throttle.acquire()
    throttle.release(1000, 10)  # clean: grow by a fifth
    assert throttle.limit == 18
    small = copy_docs.Throttle(1, 2, window=0, clock=lambda: now[0])
    small.acquire()
    small.release(10, 0)
    assert small.limit == 2  # grows by at least one, never past the maximum
    small.acquire()
    small.release(10, 0)
    assert small.limit == 2


class _BatchWriteApi:
    def __init__(self, answers):
        self.answers = list(answers)
        self.bodies = []

    def request(self, method, path, body=None, **_):
        assert path == f'{DST}/documents:batchWrite'
        self.bodies.append(body)
        return {'status': self.answers.pop(0)}


def test_copier_retries_only_retryable_writes_and_records_hard_failures():
    from scripts.firestore_migration import copy_docs

    writes = [{'update': {'name': f'{DST}/documents/c/{i}', 'fields': {}}} for i in range(3)]
    api = _BatchWriteApi([[{}, {'code': 10}, {'code': 3, 'message': 'bad'}], [{}]])
    stats = copy_docs.Stats()
    copy_docs.write_batch(api, DST, writes, stats, copy_docs.Throttle(4, 4), sleep=lambda _s: None)
    assert api.bodies[1]['writes'] == [writes[1]]
    assert (stats.written, stats.retried, len(stats.failed)) == (2, 1, 1)
    assert stats.codes == {10: 1, 3: 1}

    api = _BatchWriteApi([[{'code': 10}], [{'code': 10}]])
    stats = copy_docs.Stats()
    copy_docs.write_batch(
        api,
        DST,
        [{'delete': f'{DST}/documents/c/9'}],
        stats,
        copy_docs.Throttle(4, 4),
        attempts=2,
        sleep=lambda _s: None,
    )
    assert stats.failed == [f'{DST}/documents/c/9: retries exhausted'] and stats.deleted == 0


def test_copier_delete_extras_only_targets_names_missing_from_the_source():
    from scripts.firestore_migration import copy_docs

    source = {f'{SRC}/documents/c/1', f'{SRC}/documents/c/2'}
    target = iter([(f'{DST}/documents/c/{i}', 'u') for i in (1, 2, 3)])
    assert copy_docs.extras_in_target(source, target, SRC, DST) == [(f'{DST}/documents/c/3', 'u')]


def test_copier_done_file_belongs_to_one_plan(tmp_path):
    from scripts.firestore_migration import copy_docs

    done = tmp_path / 'done.txt'
    assert copy_docs.read_done(str(done), 'aaaa') == set()
    assert done.read_text() == '# plan aaaa\n'
    with done.open('a') as handle:
        handle.write('3\n7\n')
    assert copy_docs.read_done(str(done), 'aaaa') == {3, 7}
    with pytest.raises(SystemExit):  # a freeze re-copy (new plan) must not skip the bulk copy's indexes
        copy_docs.read_done(str(done), 'bbbb')
    plan = copy_docs.Plan(SRC, DST, 'T1', ['c'], [['c', None, None]])
    assert plan.fingerprint() != copy_docs.Plan(SRC, DST, 'T2', ['c'], [['c', None, None]]).fingerprint()


def test_copier_cli_guards(tmp_path):
    from scripts.firestore_migration import copy_docs

    groups = tmp_path / 'g.txt'
    groups.write_text('c 1\n')
    base = ['--project', 'p', '--read-time', 'T', '--groups-file', str(groups)]
    with pytest.raises(SystemExit):
        copy_docs.main(base + ['--source', 'omi-uc1', '--target', '(default)'])
    with pytest.raises(SystemExit):
        copy_docs.main(base + ['--source', 'x', '--target', 'x'])
    with pytest.raises(SystemExit):  # deleting needs the report flag and a cap
        copy_docs.main(base + ['--source', 'x', '--target', 'y', '--apply-deletes', '--max-deletes', '5'])
    with pytest.raises(SystemExit):
        copy_docs.main(base + ['--source', 'x', '--target', 'y', '--delete-extras', '--apply-deletes'])
    groups.write_text('conversations\n')
    with pytest.raises(SystemExit):  # a group without a count would be one unpartitioned segment
        copy_docs.main(base + ['--source', 'x', '--target', 'y'])


RT = '2026-12-03T10:00:00Z'
BEFORE = '2026-12-01T09:00:00.123456789Z'
AFTER = '2026-12-03T10:00:00.000001Z'


class _SegmentApi:
    """Source and target runQuery plus batchWrite, for one segment of group c."""

    def __init__(self, source_docs, target_docs):
        self.source_docs = source_docs
        self.target_docs = target_docs  # (name, updateTime)
        self.queries = []
        self.writes = []

    def request(self, method, path, body=None, **_):
        if path.endswith(':batchWrite'):
            self.writes.append(body['writes'])
            return {'status': [{} for _ in body['writes']]}
        assert path.endswith(':runQuery')
        self.queries.append((path, body))
        if path.startswith(SRC):
            assert body['readTime'] == RT
            return [{'document': d} for d in self.source_docs]
        assert 'readTime' not in body
        return [{'document': {'name': n, 'updateTime': u}} for n, u in self.target_docs]


def _deletes(api):
    return [w for batch in api.writes for w in batch if 'delete' in w]


def test_copier_segment_reports_extras_and_deletes_only_old_ones_when_applied():
    from scripts.firestore_migration import copy_docs

    start = {'values': [{'referenceValue': f'{SRC}/documents/c/1'}]}
    end = {'values': [{'referenceValue': f'{SRC}/documents/c/5'}]}
    docs = [{'name': f'{SRC}/documents/c/{i}', 'fields': {}} for i in (1, 2)]
    plan = copy_docs.Plan(SRC, DST, RT, ['c'], [['c', start, end]])
    target = [(f'{DST}/documents/c/1', AFTER), (f'{DST}/documents/c/2', AFTER), (f'{DST}/documents/c/3', BEFORE)]

    api = _SegmentApi(docs, target)
    stats = copy_docs.Stats()
    copy_docs.copy_segment(api, plan, plan.segments[0], stats, copy_docs.Throttle(4, 4), True, None)
    assert _deletes(api) == []  # report only
    assert (stats.extras_found, stats.extras_sample, stats.deleted) == (1, [f'{DST}/documents/c/3'], 0)

    api = _SegmentApi(docs, target)
    stats = copy_docs.Stats()
    copy_docs.copy_segment(
        api, plan, plan.segments[0], stats, copy_docs.Throttle(4, 4), True, copy_docs.DeleteBudget(5)
    )
    assert _deletes(api) == [{'delete': f'{DST}/documents/c/3', 'currentDocument': {'updateTime': BEFORE}}]
    target_query = [b for p, b in api.queries if p.startswith(DST)][0]['structuredQuery']
    assert target_query['startAt']['values'] == [{'referenceValue': f'{DST}/documents/c/1'}]
    assert target_query['endAt']['values'] == [{'referenceValue': f'{DST}/documents/c/5'}]
    assert (stats.written, stats.deleted, stats.names_read) == (2, 1, 3)

    api = _SegmentApi(docs, target + [(f'{DST}/documents/c/4', BEFORE)])
    with pytest.raises(ValueError):  # two extras, cap of one: nothing is deleted
        copy_docs.copy_segment(
            api, plan, plan.segments[0], copy_docs.Stats(), copy_docs.Throttle(4, 4), True, copy_docs.DeleteBudget(1)
        )
    assert _deletes(api) == []

    api = _SegmentApi(docs, target + [(f'{DST}/documents/c/4', AFTER)])
    with pytest.raises(ValueError):  # an extra written after the read time: another writer, nothing is deleted
        copy_docs.copy_segment(
            api, plan, plan.segments[0], copy_docs.Stats(), copy_docs.Throttle(4, 4), True, copy_docs.DeleteBudget(9)
        )
    assert _deletes(api) == []


def test_copier_instant_handles_nanoseconds():
    from scripts.firestore_migration import copy_docs

    assert copy_docs.instant(BEFORE) < copy_docs.instant(RT) < copy_docs.instant(AFTER)


def test_copier_flushes_batches_by_bytes_as_well_as_count(monkeypatch):
    from scripts.firestore_migration import copy_docs

    docs = [{'name': f'{SRC}/documents/c/{i}', 'fields': {'p': {'stringValue': 'x' * 100}}} for i in range(5)]
    one = len(json.dumps(copy_docs.target_write(docs[0], SRC, DST), separators=(',', ':')))
    monkeypatch.setattr(copy_docs, 'WRITE_BYTES', 2 * one + 1)  # two documents fit, three do not
    api = _SegmentApi(docs, [])
    plan = copy_docs.Plan(SRC, DST, RT, ['c'], [['c', None, None]])
    stats = copy_docs.Stats()
    copy_docs.copy_segment(api, plan, plan.segments[0], stats, copy_docs.Throttle(4, 4), False, None)
    assert [len(batch) for batch in api.writes] == [2, 2, 1]
    assert stats.written == 5


def test_copier_treats_a_map_field_named_referencevalue_as_a_map():
    from scripts.firestore_migration import copy_docs

    value = {'mapValue': {'fields': {'referenceValue': {'stringValue': 'x'}}}}
    assert copy_docs.rebase_value(value, SRC, DST) == value


def test_copier_passes_typed_values_through_unchanged():
    from scripts.firestore_migration import copy_docs

    fields = {
        'i': {'integerValue': '9223372036854775807'},
        'd': {'doubleValue': 1.0},
        'nan': {'doubleValue': 'NaN'},
        'inf': {'doubleValue': '-Infinity'},
        't': {'timestampValue': '2026-12-03T10:00:00.123456Z'},
        'b': {'bytesValue': 'AAEC/w=='},
        'g': {'geoPointValue': {'latitude': 1.5, 'longitude': -2.25}},
        'n': {'nullValue': None},
        'empty': {'mapValue': {}},
        'arr': {'arrayValue': {}},
    }
    out = copy_docs.target_write({'name': f'{SRC}/documents/c/1', 'fields': fields}, SRC, DST)['update']['fields']
    assert json.dumps(out, sort_keys=True) == json.dumps(fields, sort_keys=True)
