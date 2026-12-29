"""Count-only zero-span sample against an isolated Firestore database."""

from datetime import datetime, timezone
import time

import pytest

from tests.integration import test_batch_go_engine_emulator as go_emulator
from utils.batch_pipeline import zero_span_sample as sample

pytestmark = pytest.mark.integration
plane = go_emulator.plane


def test_zero_span_snapshot_is_bounded_and_read_only(plane, monkeypatch):
    client, _, uid = plane
    owner = client.collection('users').document(uid)
    conv = owner.collection('conversations').document('live')
    row = {
        'started_at': datetime.fromtimestamp(100, timezone.utc),
        'private_cloud_sync_enabled': True,
        'capture_evidence': {'origin': 'live'},
        'transcript_segments': [
            {'text': '声', 'speaker_id_scope': 'a' * 32 + ':3', 'start': 0.0, 'end': 9.0},
            {'text': 'upload', 'speaker_id_scope': 'sync:chunk', 'start': 9.0, 'end': 10.0},
        ],
        'unrelated': 'omit',
    }
    conv.set(row)
    owner.collection('conversations').document('later').set(
        dict(row, started_at=datetime.fromtimestamp(110, timezone.utc))
    )
    day = int(time.time()) // 86400
    api = client._firestore_api
    batch, query = api.batch_get_documents, api.run_query
    reads = []

    def count_batch(*args, **kwargs):
        assert kwargs['retry'] is None
        reads.append(len(kwargs['request']['documents']))
        return batch(*args, **kwargs)

    def count_query(*args, **kwargs):
        assert kwargs['retry'] is None
        reads.append(1)
        return query(*args, **kwargs)

    # The normal write path stamps Home metadata on the seed document.
    before = conv.get()
    with monkeypatch.context() as calls:
        calls.setattr(api, 'batch_get_documents', count_batch)
        calls.setattr(api, 'run_query', count_query)
        for target in ('live', None):
            reads.clear()
            got = sample._read(uid, target, 100, 110, day)
            assert reads == ([3, 1, 1] if target else [3, 1, 1, 1])
            assert 'unrelated' not in got
            assert sample._coverage(uid, got, 100, 110) == 9

        # A recording outside the piece must not hide the newer ordinary live row.
        old = owner.collection('conversations').document('old')
        calls.setattr(sample.omi_flags, 'resolve', lambda *_: None)
        calls.setattr(sample, '_reserve', lambda _: True)
        for finish in (99, 100):
            old.set(
                dict(
                    row,
                    recording=True,
                    started_at=datetime.fromtimestamp(10, timezone.utc),
                    finished_at=datetime.fromtimestamp(finish, timezone.utc),
                )
            )
            reads.clear()
            assert sample._measure(uid, None, 'ja', 100, 10) == 'gap'
            assert reads == [3, 1, 1, 1]
        old.delete()
    after = conv.get()
    assert before.update_time == after.update_time and before.to_dict() == after.to_dict()
    for marker, reason in [
        (client.collection('legal_holds').document(uid), 'excluded_account'),
        (client.collection('account_deletions').document(uid), 'excluded_account'),
        (owner.collection('deleted_conversations').document('live'), 'excluded_row_state'),
    ]:
        marker.set({'exists': True})
        assert sample._read(uid, None, 100, 110, day) == reason
        marker.delete()
    for excluded in [
        {'deleted_spans': [{'start': 0, 'end': 1}]},
        {'is_locked': True},
        {'deleted': True},
        {'uses_custom_stt': True},
    ]:
        conv.set(dict(row, **excluded))
        assert sample._read(uid, None, 100, 110, day) == 'excluded_row_state'
    conv.set(row)
    for policy in [
        {'private_cloud_sync_enabled': False},
        {'data_protection_level': 'e2ee'},
        {'migration_status': 'moving'},
    ]:
        owner.set(policy)
        assert sample._read(uid, None, 100, 110, day) == 'excluded_account'


def test_recording_precedes_newer_v3_card(plane):
    client, _, uid = plane
    conversations = client.collection('users').document(uid).collection('conversations')
    conversations.document('recording').set(
        {
            'recording': True,
            'private_cloud_sync_enabled': True,
            'started_at': datetime.fromtimestamp(100, timezone.utc),
            'transcript_segments': [{'text': '声', 'speaker_id_scope': 'a' * 32 + ':0', 'start': 0, 'end': 9}],
        }
    )
    conversations.document('card').set(
        {'started_at': datetime.fromtimestamp(102, timezone.utc), 'v3_derived': True, 'v3_recording_ids': ['recording']}
    )
    row = sample._read(uid, None, 100, 110, int(time.time()) // 86400)
    assert row and sample._coverage(uid, row, 100, 110) == 9


def test_recording_policy_survives_owner_reenabling_sync(plane, monkeypatch):
    from database.conversations import encode_conversation_for_write

    client, _, uid = plane
    ref = client.collection('users').document(uid).collection('conversations').document('live')
    monkeypatch.setattr(sample.omi_flags, 'resolve', lambda *_: None)
    monkeypatch.setattr(sample, '_reserve', lambda _: True)
    row = {
        'id': ref.id,
        'started_at': datetime.fromtimestamp(100, timezone.utc),
        'recording': True,
        'transcript_segments': [{'text': '声', 'speaker_id_scope': 'a' * 32 + ':0', 'start': 0, 'end': 9}],
    }
    for policy in ({'private_cloud_sync_enabled': False}, {}, {'private_cloud_sync_enabled': None}):
        ref.set(encode_conversation_for_write(uid, {**row, **policy}))
        for target in (ref.id, None):
            assert sample._measure(uid, target, 'ja', 100, 10) == (
                'excluded_consent_off'
                if policy.get('private_cloud_sync_enabled') is False
                else 'excluded_consent_missing'
            )
    row['private_cloud_sync_enabled'] = True
    ref.set(encode_conversation_for_write(uid, row))
    assert sample._measure(uid, None, 'ja', 100, 10) == 'gap'
    # Only the authenticated sidecar may restore the provider scope on a stored row.
    spoofed = dict(
        row['transcript_segments'][0], speaker_id_scope='conversation:live', provider_speaker={'scope': 'a' * 32 + ':0'}
    )
    ref.set(dict(row, transcript_segments=[spoofed]))
    unavailable = sample.PIECES.labels('ja', 'unavailable')._value
    before = unavailable.get()
    sample._sample(uid, None, 'ja', 100, 10)
    assert unavailable.get() == before + 1
    for blocked in (
        {'migration_status': 'moving'},
        {'pre_pairing_quarantined': True},
        {'home_hidden_reason': 'pre_account_untrusted_capture'},
        {'visibility': 'shared'},
        {'merge_job_id': 'merge'},
        {'transcript_corrections_moved_to': 'other'},
        {'v3_backfill_deleted_copies': ['other']},
    ):
        ref.set(encode_conversation_for_write(uid, {**row, **blocked}))
        assert sample._measure(uid, None, 'ja', 100, 10) == 'excluded_row_state', blocked


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_stored_speaker_scope_and_capture_windows(plane, monkeypatch, level):
    from database.conversations import encode_conversation_for_write
    from models.transcript_segment import TranscriptSegment

    client, _, uid = plane
    ref = client.collection('users').document(uid).collection('conversations').document('live')
    monkeypatch.setattr(sample.omi_flags, 'resolve', lambda *_: None)
    monkeypatch.setattr(sample, '_reserve', lambda _: True)
    scope = 'a' * 32 + ':0'

    def line(sid, start, end, source=scope, **fields):
        return TranscriptSegment(
            id=sid, start=start, end=end, text='声', speaker_id=0, is_user=False, speaker_id_scope=source, **fields
        )

    resolved = line('resolved', 0, 2, audio_capture_start=103, audio_capture_end=108)
    upload = line('upload', 8, 10, 'sync:chunk')
    for segment in (resolved, upload):
        segment.assign_resolved_speaker(1, 'conversation:live')
    row = {
        'id': ref.id,
        'private_cloud_sync_enabled': True,
        'data_protection_level': level,
        'started_at': datetime.fromtimestamp(100, timezone.utc),
        'finished_at': datetime.fromtimestamp(110, timezone.utc),
        'capture_evidence': {'origin': 'live'},
        'transcript_segments': [
            line('original', 0, 2).model_dump(),
            resolved.model_dump(),
            upload.model_dump(),
            dict(line('deleted', 2, 3).model_dump(), deleted=True),
            dict(line('punctuation', 8, 10).model_dump(), text='!!'),
        ],
    }
    stored = encode_conversation_for_write(uid, row, level)
    assert stored['transcript_segments_compressed']
    assert isinstance(stored['transcript_segments'], bytes if level == 'standard' else str)
    ref.set(stored)
    uncovered = sample.SECONDS.labels('ja', 'uncovered')._value
    before = uncovered.get()
    assert sample._measure(uid, None, 'ja', 100, 10) == 'gap'
    assert uncovered.get() - before == 3
