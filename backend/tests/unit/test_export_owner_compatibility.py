"""Compatibility coverage for both account JSON formats, using the production account iterator."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import conversation_tombstones, conversations
from database.recording_cuts import _cut_patch
from services.users import data_export
from services.users.export_audio import ExportAudio
from tests.unit.test_data_export_cursor_pagination import _Firestore
from tests.unit.test_pre_pairing_quarantine_export import _doc, _FakeExportDb, export_env


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize(
    'patch,listed,complete',
    [
        ({}, True, True),
        ({'owner_uid': None}, True, True),
        ({'owner_uid': ''}, True, True),
        ({'owner_uid': '  '}, True, True),
        ({'uid': '  '}, True, True),
        ({'owner_uid': ' owner-synth '}, False, True),
        ({'uid': 'OWNER-SYNTH'}, False, True),
        ({'uid': 'owner-synth\u200b'}, False, True),
        ({'owner_uid': 'owner-synth'}, True, True),
        ({'owner_uid': 'other'}, False, True),
        ({'uid': 'other'}, False, True),
        ({'owner_uid': ['malformed']}, True, True),
        ({'status': 'processing'}, True, True),
        ({'v3_pending': True}, False, False),
        ({'v3_pending': True, 'owner_uid': 'other'}, False, False),
        ({'sync_processing_hold': {'held': True}}, True, True),
        ({'sync_processing_hold': {'held': False}}, True, True),
        ({'sync_processing_hold': {}}, True, True),
        ({'sync_bridge_pending': {'expires_at': 4102444800}}, True, True),
        ({'sync_bridge_pending': {'expires_at': 1}}, True, True),
        ({'owner_check': 'pending'}, True, True),
        ({'claims': 'malformed'}, True, True),
        ({'claims': [{}]}, True, True),
        ({'claims': [{'conversation_id': 'other/path'}]}, True, True),
        ({'hidden': True}, False, True),
        ({'suppressed': True}, False, True),
        ({'pairing_pending': True}, True, True),
        ({'pre_pairing_quarantined': True, 'pre_pairing_quarantine_hold': True}, False, True),
        ({'deleted': True}, False, True),
        ({'v3_audio_erased': True}, False, True),
        ({'v3_audio_purge_pending': True}, True, True),
    ],
)
def test_account_export_preserves_existing_completion(account, stream, patch, listed, complete):
    del account[1].fields['uid']
    account[1].fields.update(patch)
    reader = data_export.iter_user_data_export_streaming if stream else data_export.iter_user_data_export
    payload = json.loads(''.join(reader('owner-synth')))
    assert [row['id'] for row in payload['conversations']] == (['doc-0', 'doc-1'] if listed else ['doc-0'])
    if stream or not complete:
        assert payload['export_complete'] is complete
    else:
        assert 'export_complete' not in payload


NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)
UID = 'owner-synth'


@pytest.fixture
def account(export_env, monkeypatch):
    iterate = conversations.iter_all_conversations
    export_env(NOW, {}, [])
    db = _Firestore(2)
    for doc in db.query.docs:
        doc.fields.update(_doc(doc.id, started_at=NOW, quarantined=False))
    monkeypatch.setattr(conversations, 'db', db)
    monkeypatch.setattr(conversations, 'iter_all_conversations', iterate)
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: cid == 'removed')
    monkeypatch.setattr(conversations, 'export_deleted_ids', lambda uid, ids: set())
    return db.query.docs


@pytest.fixture(params=[False, True])
def read(request):
    reader = data_export.iter_user_data_export_streaming if request.param else data_export.iter_user_data_export
    return lambda **kw: json.loads(''.join(reader(UID, **kw)))


@pytest.mark.parametrize('owner', [UID, 'other'])
def test_card_and_source_share_the_account_policy(export_env, read, owner):
    card = _doc('card', started_at=NOW, quarantined=False)
    card['v3_recording_ids'] = ['source']
    source = _doc('source', started_at=NOW, quarantined=False, recording=True)
    source.update(uid=owner, claims=[dict(conversation_id='card', start=NOW, end=card['finished_at'])])
    export_env(NOW, {'source': source}, [card])
    result = read()
    assert [row['id'] for row in result['conversations']] == (['card'] if owner == UID else [])
    assert result.get('export_complete', True) is (owner == UID)


@pytest.mark.parametrize('owner', [UID, 'other'])
@pytest.mark.parametrize(
    'patch',
    [
        dict(recording=True, v3_audio_purge_pending=True),
        dict(recording=True, claims='invalid'),
        dict(recording=True, claims=[{'conversation_id': 'removed'}]),
        dict(
            recording=True,
            v3_pending=True,
            claims=[dict(conversation_id='card', start=NOW + timedelta(seconds=61), end=NOW + timedelta(seconds=90))],
        ),
        dict(deleted_spans=[{}]),
        dict(v3_recording_ids=['doc-1']),
    ],
)
def test_disclosure_still_controls_completion(account, read, owner, patch):
    account[1].fields.update(patch, owner_uid=owner)
    result = read()
    assert result['export_complete'] is False
    if not patch.get('v3_recording_ids'):
        assert result['recording_redactions'] == {'applied': True}
    assert [row['id'] for row in result['conversations']] == ['doc-0']


@pytest.mark.parametrize('owner', [UID, 'other'])
def test_removed_claim_cannot_return_in_other_sections(account, read, monkeypatch, owner):
    row = account[1].fields
    row.update(
        recording=True, uid=owner, claims=[dict(conversation_id='removed', start=NOW, end=NOW + timedelta(seconds=60))]
    )
    row.update(_cut_patch(row, 'removed', {}))
    link = dict(conversation_id='doc-1')
    monkeypatch.setattr(
        data_export,
        '_iter_user_subcollection',
        lambda uid, section: iter([{'id': 'removed'}] if section == 'deleted_conversations' else []),
    )
    monkeypatch.setattr(
        data_export, 'iter_all_action_items', lambda uid: iter([dict(link, id='t', description='excluded-task')])
    )
    memory = SimpleNamespace(model_dump=lambda **kw: dict(link, id='m', content='excluded-memory'))
    monkeypatch.setattr(
        data_export.MemoryService, 'iter_portability_export_memories', lambda *args, **kw: iter([memory])
    )
    monkeypatch.setattr(
        data_export,
        'get_people',
        lambda *args, **kw: [dict(id='p', speech_sample_source=link, speech_sample_transcripts=['excluded-sample'])],
    )
    monkeypatch.setattr(
        conversations, 'iter_all_conversation_photos', lambda uid: iter([('doc-1', {'id': 'excluded-photo'})])
    )
    result = read()
    assert result['export_complete'] is False
    assert 'excluded-' not in json.dumps(result)


@pytest.mark.parametrize('state', ['changed', 'removed', 'missing', 'kept'])
def test_batch_marker_and_refreshed_owner(account, read, monkeypatch, state):
    batches = []

    def deleted(uid, ids):
        batches.append(list(ids))
        return {'doc-0'}

    monkeypatch.setattr(conversations, 'export_deleted_ids', deleted)
    doc = account[1]
    latest = dict(doc.fields)
    if state == 'changed':
        latest.update(uid='other', recording=True, v3_audio_purge_pending=True)
    doc.fields['transcript_segments'] = {'format': conversations.transcript_multipart.FORMAT}
    user = _FakeExportDb(NOW, {doc.id: latest}).collection('users').document(UID)
    doc.reference = user.collection('conversations').document(doc.id)
    marker = user.collection('deleted_conversations').document(doc.id)

    def refresh(refs, *, timeout, retry):
        assert retry is None and timeout > 0
        assert refs == [doc.reference, marker]
        if state == 'missing':
            return [doc.reference.get()]
        return [SimpleNamespace(reference=marker, exists=state == 'removed'), doc.reference.get()]

    batch = Mock(side_effect=refresh)
    monkeypatch.setattr(conversations.db, 'get_all', batch, raising=False)
    monkeypatch.setattr(
        conversations.db, 'document', lambda *path: marker if '/'.join(path) == marker.path else conversations.db
    )

    def prepare(row, uid):
        assert row['id'] == 'doc-1' and row['uid'] == uid
        if not isinstance(row['transcript_segments'], dict):
            assert state == 'kept'
            return row
        raise conversations.transcript_pointer.MultipartPointerReadExpired('fixture')

    monkeypatch.setattr(conversations, 'prepare_conversation_for_read', prepare)
    if state == 'missing':
        with pytest.raises(conversations.conversation_markers.MarkerReadUnavailable):
            read()
    else:
        result = read()
        assert [row['id'] for row in result['conversations']] == (['doc-1'] if state == 'kept' else [])
        if state == 'changed':
            assert result['export_complete'] is False
            assert result['recording_redactions'] == {'applied': True}
    batch.assert_called_once()
    assert batches == [['doc-0', 'doc-1']]


def test_conflict_suppresses_children_and_connected_audio(account, read, monkeypatch, caplog):
    account[0].fields.update(recording=True)
    account[1].fields.update(owner_uid='other', deleted=True, v3_recording_ids=['doc-0'])
    monkeypatch.setattr(
        conversations, 'iter_all_conversation_photos', lambda uid: iter([('doc-1', {'id': 'excluded-photo'})])
    )
    audio = ExportAudio()
    blocked = Mock(wraps=audio.block)
    monkeypatch.setattr(audio, 'block', blocked)
    result = read(audio=audio)
    assert 'excluded-photo' not in json.dumps(result)
    blocked.assert_any_call('doc-1', 'unrecognized')
    assert not audio.allowed()
    assert 'owner_mismatch' in caplog.text and UID not in caplog.text
