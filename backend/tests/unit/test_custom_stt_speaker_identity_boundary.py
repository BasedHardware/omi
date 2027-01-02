"""Custom STT live merge must keep an explicit speaker identity boundary.

In this case the provider reuses SPEAKER_00 within a single scope.
The stored tail can already carry a resolved identity while the next batch
is unlabeled or carries a different person.
"""

import asyncio
import json
from types import SimpleNamespace

import routers.listen.receiver as receiver_module
from models.transcript_segment import TranscriptSegment
from routers.listen.receiver import ListenReceiver
from utils.manual_speaker_assignments import merge_live_segments

NOW = 1_800_000_000.0


def _suggested(*segments):
    return {'text': json.dumps({'type': 'suggested_transcript', 'stt_provider': 'customLive', 'segments': segments})}


def _state():
    return SimpleNamespace(
        active=True,
        close_code=1001,
        last_audio_received_time=None,
        last_activity_time=None,
        first_audio_byte_timestamp=NOW - 100.0,
        last_usage_record_timestamp=None,
        audio_ring_buffer=None,
        last_transcript_time=None,
        words_transcribed_since_last_record=0,
        current_conversation_id='conversation-1',
        speaker_id_done=asyncio.Event(),
    )


def _receiver(state, enqueued):
    host = SimpleNamespace(
        request=SimpleNamespace(codec='opus'),
        state=state,
        is_multi_channel=False,
        use_custom_stt=True,
        transcripts=SimpleNamespace(enqueue=enqueued.extend),
    )
    return ListenReceiver(host, [], {})


def _stored(raw, identity):
    """The persisted form of a receiver segment once identification wrote its identity."""
    return TranscriptSegment(**{**raw, 'speech_profile_processed': True, 'is_user': False, **identity}).model_dump()


def test_custom_stt_merge_keeps_explicit_identity_boundary(monkeypatch):
    monkeypatch.setattr(receiver_module, 'record_listen_audio_outcome', lambda **kwargs: None)
    monkeypatch.setattr(receiver_module.time, 'time', lambda: NOW)
    receiver = _receiver(_state(), enqueued := [])

    # Two batches from one Custom STT socket: same provider, same speaker scope.
    asyncio.run(receiver._handle_text(_suggested({'id': 'a', 'text': 'Hello there', 'start': 1.0, 'end': 2.0})['text']))
    asyncio.run(
        receiver._handle_text(_suggested({'id': 'b', 'text': 'nice to meet you', 'start': 2.5, 'end': 3.5})['text'])
    )

    first, second = enqueued
    assert first['stt_provider'] == second['stt_provider'] == 'customLive'
    assert first['speaker_id_scope'] == second['speaker_id_scope']

    owner = _stored(first, {'is_user': True, 'speaker_identity_status': 'user'})
    guest = _stored(second, {'is_user': False, 'speaker_identity_status': 'unknown'})
    assert owner['speaker'] == guest['speaker'] == 'SPEAKER_00'

    # The unresolved guest voice must not be absorbed into the owner's turn.
    result = merge_live_segments([owner], [guest], {})
    assert [(segment['id'], segment['text'], segment['is_user']) for segment in result.segments] == [
        ('a', 'Hello there', True),
        ('b', 'nice to meet you', False),
    ]
    assert result.removed_ids == [] and result.absorbed_into == {}

    # Two explicit, different people keep their own words even on one SPEAKER_00.
    person_a = _stored(
        first, {'person_id': 'person-a', 'speaker_identity_status': 'not_user', 'speaker_label_source': 'manual'}
    )
    person_b = _stored(
        second, {'person_id': 'person-b', 'speaker_identity_status': 'not_user', 'speaker_label_source': 'manual'}
    )
    named = merge_live_segments([person_a], [person_b], {})
    assert [(segment['id'], segment['text'], segment['person_id']) for segment in named.segments] == [
        ('a', 'Hello there', 'person-a'),
        ('b', 'nice to meet you', 'person-b'),
    ]
    assert named.removed_ids == []

    # Same speaker with the same explicit identity still joins into one utterance.
    joined = merge_live_segments([owner], [_stored(second, {'is_user': True, 'speaker_identity_status': 'user'})], {})
    assert [(segment['id'], segment['text']) for segment in joined.segments] == [('a', 'Hello there nice to meet you')]
    assert joined.removed_ids == ['b']
