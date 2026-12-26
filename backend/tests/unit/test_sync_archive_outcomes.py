from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.api_core.exceptions import NotFound, PreconditionFailed

from database import archive_links as links
from database.batch_pipeline_store import FirestoreStore
from routers import sync
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
)
from tests.unit.test_sync_capture_time_skew import client, _default_skew, _filename  # noqa: F401
from utils.batch_pipeline import archive_followup as follow, live_upload as live


@pytest.fixture
def uploaded(client, monkeypatch):
    db = StrictFirestore(
        {
            ('users', 'synthetic-uid'): {'private_cloud_sync_enabled': True},
            ('users', 'synthetic-uid', 'conversations', 'source'): {'deleted': False},
        }
    )
    db.write_option = Mock(return_value=None)
    monkeypatch.setattr(links, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(
        StrictFirestoreSnapshot, 'update_time', property(lambda self: 1 if self.exists else None), raising=False
    )
    get = StrictFirestoreDocument.get

    def read(ref, *args, **kwargs):
        if kwargs.get('field_paths') == ['state', 'wait_reason', 'registered']:
            assert kwargs['retry'] is None and kwargs['timeout'] < 1
            fields = kwargs.pop('field_paths')
            data = get(ref, *args, **kwargs).to_dict()
            return StrictFirestoreSnapshot({k: data[k] for k in fields if k in data} if data else None)
        return get(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', read)
    monkeypatch.setattr(StrictFirestoreDocument, 'delete', lambda ref, **kw: db.rows.pop(ref.path))
    updates = []

    def update(ref, fields, **kwargs):
        updates.append(fields)
        db.rows[ref.path].update(fields)

    monkeypatch.setattr(StrictFirestoreDocument, 'update', update, raising=False)
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'true')
    stash = SimpleNamespace(db=db, updates=updates)

    def archive(uid, paths, metadata):
        name = f'raw-mobile-batch/{uid}/synthetic'
        content = metadata['_archive_content']
        stash.ref = links.pending(db, uid, content)
        stash.blob = Mock(generation=1, metageneration=2, metadata={}, time_created=follow._FIRST_CREATION)
        stash.blob.name = name
        db.rows[stash.ref.path] = dict(owner=uid, content=content, paths=[name], state='waiting', since=1)
        db.rows[('users', uid, 'conversations', 'source')] = {'deleted': False}
        return [name]

    monkeypatch.setattr(sync, 'archive_mobile_batch_raw_files', archive)
    monkeypatch.setattr(live, 'FirestoreStore', lambda *_: FirestoreStore('batch_pipeline_dev', firestore_client=db))
    monkeypatch.setattr(live.record_wal_sample, 'observe', AsyncMock())
    monkeypatch.setattr(live.record_wal_settle_shadow, 'observe', AsyncMock())

    def post(reason='record_jobs_missing', opened=False, expired=False):
        async def answer(*args, **kwargs):
            await args[11](hint_cid='source')
            return live._pending(live.RecordUploadWait(reason))

        async def route(**kwargs):
            kwargs.update(
                loaded_conversation=dict(
                    record_lane_owner=live.OWNER,
                    private_cloud_sync_enabled=True,
                    status='in_progress' if opened else 'completed',
                    source=kwargs['source'],
                    client_device_id=kwargs['client_device_id'],
                ),
                policy=SimpleNamespace(live_record_enabled=True, live_admission_enabled=False),
                audio_end_seconds=1 if expired else None,
                replay_pin=None,
                conversation_id='source',
            )
            return await live.registered_record_response(**kwargs)

        monkeypatch.setattr(live, '_answer_registered_upload', answer)
        monkeypatch.setattr(sync, 'registered_record_response', route)
        return client.post(
            '/v2/sync-local-files',
            params={'conversation_id': 'source'},
            files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
        )

    stash.post = post
    return stash


@pytest.mark.parametrize(
    'reason,opened,expired,expected',
    [
        ('record_jobs_missing', True, False, 'deferred_open_record'),
        ('record_jobs_missing', False, False, 'record_jobs_missing'),
        ('audio_coverage_unproven', False, False, 'audio_coverage_unproven'),
        ('audio_coverage_unproven', False, True, 'record_capture_conflict'),
        ('coverage_check_failed', False, False, 'other'),
    ],
)
def test_multipart_reason(uploaded, reason, opened, expired, expected):
    response = uploaded.post(reason, opened, expired)
    assert response.status_code == (409 if expired else 503), response.text
    assert response.json()['code'] == ('record_capture_conflict' if expired else 'record_capture_pending')
    row = uploaded.ref.get().to_dict()
    assert row.get('wait_reason', 'other') == expected
    assert uploaded.updates == ([] if expected == 'other' else [{'wait_reason': expected}])
    links.note_wait(row['owner'], row['content'], expected, 10, firestore_client=uploaded.db)
    assert len(uploaded.updates) <= 1


@pytest.mark.parametrize('outcome', ['linked', 'linked_incomplete', 'no_sound', 'file_gone', 'too_old', 'other'])
def test_multipart_retirement(uploaded, outcome):
    assert uploaded.post().status_code == 503
    db, ref, blob = uploaded.db, uploaded.ref, uploaded.blob
    row = db.rows[ref.path]
    row.update(
        state='ready',
        ids=['source'] if outcome.startswith('linked') else [],
        suppressed=outcome in ('linked_incomplete', 'other'),
        empty=outcome == 'no_sound',
    )
    if outcome == 'file_gone':
        blob.reload.side_effect = NotFound('gone')
    if outcome == 'too_old':
        blob.time_created -= timedelta(seconds=1)
    snap = ref.get()
    snap.reference = ref
    metric = follow.OUTCOMES.labels(outcome)
    before = metric._value.get()
    follow.deliver(db, Mock(blob=Mock(return_value=blob)), snap)
    assert ref.path not in db.rows
    assert metric._value.get() == before + 1
    if outcome.startswith('linked'):
        assert links.final_ids(blob.metadata) == {'source'}
        follow.deliver(db, Mock(blob=Mock(return_value=blob)), snap)
        assert metric._value.get() == before + 1


def test_wait_report_counts_rows_and_file_references(monkeypatch):
    work = Mock()
    projected = work.order_by.return_value.limit.return_value.select.return_value
    projected.stream.return_value = [
        Mock(to_dict=Mock(return_value={'wait_reason': reason, 'since': since, 'paths': paths}))
        for reason, since, paths in [
            ('record_jobs_missing', 8, ['one', 'two']),
            ('record_jobs_missing', 4, ['three']),
            ('unexpected', 7, ['four', 'one']),
        ]
    ]
    totals = follow.waiting_report(work, 10)
    assert totals['record_jobs_missing'] == [2, 3, 6]
    assert totals['other'] == [1, 1, 3]
    assert totals['audio_coverage_unproven'] == [0, 0, 0]
    follow.publish_report([], totals)
    assert follow.REASON_FILES.labels('record_jobs_missing')._value.get() == 3
    follow.clear_report()
    assert not next(iter(follow.REASON_ROWS.collect())).samples


@pytest.mark.parametrize('row', [None, {'state': 'ready'}, {'state': 'waiting', 'registered': 11}])
def test_reason_never_overrides_worker_or_new_upload(row, monkeypatch):
    ref = Mock()
    ref.get.return_value.to_dict.return_value = row
    monkeypatch.setattr(links, 'pending', lambda *_: ref)
    links.note_wait('owner', 'content', 'record_jobs_missing', 10, firestore_client=Mock())
    ref.update.assert_not_called()
    ref.create.assert_not_called()


def test_note_failure_preserves_answer(uploaded, monkeypatch):
    monkeypatch.setattr(StrictFirestoreDocument, 'update', Mock(side_effect=PreconditionFailed('worker won')))
    response = uploaded.post()
    assert response.status_code == 503
    assert response.json()['code'] == 'record_capture_pending'
    assert 'wait_reason' not in uploaded.ref.get().to_dict()


def test_repeat_registration_can_only_advance_due(monkeypatch):
    ref = Mock()
    ref.create.side_effect = links.AlreadyExists('exists')
    monkeypatch.setattr(links, 'pending', lambda *_: ref)
    links.register('owner', 'content', 'synthetic', None, firestore_client=Mock())
    patch = ref.update.call_args.args[0]
    assert isinstance(patch['due'], links.firestore.Minimum)
    assert 'state' not in patch


def test_one_outcome_for_mixed_upload(uploaded):
    assert uploaded.post().status_code == 503
    db, ref, blob = uploaded.db, uploaded.ref, uploaded.blob
    row = db.rows[ref.path]
    row.update(state='ready', ids=['source'])
    row['paths'].append(blob.name + '-gone')
    metric = follow.OUTCOMES.labels('linked_incomplete')
    before = metric._value.get()
    # A removed path restarts delivery at offset zero. Replaying the
    # already patched sibling must not produce another outcome.
    for index in range(3):
        assert metric._value.get() == before
        blob.reload.side_effect = NotFound('gone') if index == 1 else None
        snap = ref.get()
        snap.reference = ref
        follow.deliver(db, Mock(blob=Mock(return_value=blob)), snap)
    assert metric._value.get() == before + 1
    assert ref.path not in db.rows
