"""Live replay offsets are relative to the phone's explicit group origin."""

from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

import pytest

from database import conversations
from database._client import get_firestore_client
from database.batch_pipeline_store import FirestoreStore
from utils.sync import held_local_replay as replay

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')),
    reason='requires loopback Firestore emulator',
)


def _rejoin(offset, extra=None, *, session_id='session', speech=0):
    client = get_firestore_client()
    uid = uuid4().hex
    store = FirestoreStore('batch_pipeline_test_' + uid, firestore_client=client)
    user = client.collection('users').document(uid)
    user.set({'data_protection_level': 'standard'})
    target = user.collection('conversations').document('live')
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    group = start + timedelta(seconds=offset)
    line = {'id': 'original', 'text': 'Yes', 'start': 0, 'end': 2}
    target.set(
        conversations.encode_conversation_for_write(
            uid,
            {
                'id': target.id,
                'status': 'completed',
                'started_at': start,
                'data_protection_level': 'standard',
                'transcript_segments': [line],
                **(extra or {}),
            },
        )
    )
    client.collection(store.namespace + '_jobs').document('one').set(
        {
            'segment_id': 'one',
            'owner_id': uid,
            'state': 'allowance_held',
            'conversation_id': target.id,
            'projection_binding': {'record_origin': True, 'owner_id': uid},
            'capture_at': group.timestamp(),
            'duration_seconds': 6,
        }
    )
    client.collection(store.namespace + '_allowance_holds').document(replay.owner_key_for(uid)).set(
        {'held_count': 1, 'active': True, 'owner_id': uid}
    )

    def commit():
        return replay.commit_held_local_transcript(
            uid,
            segment_ids=['one'],
            client_session_id=session_id,
            started_at=group,
            segments=[
                {**line, 'id': 'phone', 'start': speech, 'end': speech + 2},
                {'text': 'Goodbye', 'start': speech + 3, 'end': speech + 5},
            ],
            store=store,
            invalidate_cache=lambda _: None,
        )

    assert commit().outcome == 'committed'
    saved = target.get()
    assert commit().outcome == 'already_committed'
    assert target.get().update_time == saved.update_time
    assert saved.get('started_at') == start
    return saved, conversations.decode_transcript_segments_verified(uid, saved.get('transcript_segments'), True)


@pytest.mark.parametrize('offset', [-15, 0, 30])
def test_rejoin_compares_lines_on_the_live_clock(offset):
    _, lines = _rejoin(offset)
    expected = {('Yes', 0, 2), ('Yes', offset, offset + 2), ('Goodbye', offset + 3, offset + 5)}
    assert [(s['text'], s['start'], s['end']) for s in lines] == sorted(expected, key=lambda s: s[1])


def test_rejoin_preserves_both_existing_speakers_saying_the_same_words():
    existing = [
        {'id': str(i), 'speaker_id': i, 'speaker': f'SPEAKER_0{i}', 'text': 'Hello', 'start': 7, 'end': 8}
        for i in (1, 2)
    ]
    _, lines = _rejoin(0, {'transcript_segments': existing})
    assert [line['id'] for line in lines if line['text'] == 'Hello'] == ['1', '2']


def test_earlier_replay_keeps_the_end_of_a_longer_recording():
    finish = datetime(2026, 12, 1, 0, 1, tzinfo=timezone.utc)
    tail = {'id': 'tail', 'text': 'Last line', 'start': 58, 'end': 60}
    saved, lines = _rejoin(0, {'finished_at': finish, 'transcript_segments': [tail]})
    assert lines[-1]['text'] == 'Last line'
    assert saved.get('finished_at') == finish


def test_legacy_live_offsets_already_include_the_silent_first_unit():
    finish = datetime(2026, 12, 1, 0, 1, 6, tzinfo=timezone.utc)
    saved, lines = _rejoin(60, {'finished_at': finish}, session_id='held-live-old', speech=61)
    assert [line['start'] for line in lines if line['text'] == 'Yes'] == [0, 61]
    assert saved.get('finished_at') == finish
