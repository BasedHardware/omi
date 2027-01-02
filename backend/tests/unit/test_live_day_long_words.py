"""A day of dense invented speech goes through the real live write path, and every word is stored once.

Real: the persist loop, the conversation controller and its continuation pointer, the segment transaction, and
the compression and encryption of a private row. Stood in for: Firestore itself, by an in-memory store that
applies Firestore's two size limits with Firestore's own wording, and the services around the write.
"""

import asyncio
import json
import random
from collections import Counter, deque
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.api_core.exceptions import InvalidArgument

from database import conversations as db, listen_continuations
from routers.listen import conversations as controller_module, transcripts
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreTransaction
from utils.observability import recording_stt

PROPERTY_LIMIT = 1_048_487
DOCUMENT_LIMIT = 1_048_576
ROOT = ('users', 'u', 'recording_sessions', 'origin')
WORDS_PER_SEGMENT = 24
SEGMENTS_PER_DRAIN = 1000  # the whole live buffer, so each write is as large as one drain can be


def _size(value):
    if isinstance(value, dict):
        return sum(len(str(key)) + 1 + _size(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return sum(_size(item) for item in value)
    return len(value) if isinstance(value, (str, bytes)) else 8


class SizedFirestore(StrictFirestore):
    def __init__(self):
        super().__init__()
        self.refusals = Counter()

    def transaction(self, max_attempts=None):
        return SizedTransaction(self)


class SizedTransaction(StrictFirestoreTransaction):
    def update(self, ref, patch):
        for name, value in patch.items():
            if isinstance(value, (str, bytes)) and len(value) > PROPERTY_LIMIT:
                self._database.refusals['property'] += 1
                raise InvalidArgument(f'The value of property "{name}" is longer than {PROPERTY_LIMIT} bytes.')
        size = _size({**self._database.rows[ref.path], **patch})
        if size > DOCUMENT_LIMIT:
            self._database.refusals['document'] += 1
            raise InvalidArgument(
                f"Document 'projects/p/databases/(default)/documents/{'/'.join(ref.path)}' cannot be written because "
                f'its size ({size:,} bytes) exceeds the maximum allowed size of {DOCUMENT_LIMIT:,} bytes.'
            )
        super().update(ref, patch)


def _day_of_speech(hours, words_per_minute):
    """Two people talking in turn: numbered words, so a lost, repeated or reordered one is visible."""
    noise = random.Random(7)
    vocabulary = [''.join(noise.choices('aeioulnrstdkmp', k=noise.randint(3, 9))) for _ in range(4000)]
    total = hours * 60 * words_per_minute // WORDS_PER_SEGMENT
    seconds = WORDS_PER_SEGMENT * 60 / words_per_minute
    for index in range(total):
        words = [f'w{index}', *noise.choices(vocabulary, k=WORDS_PER_SEGMENT - 1)]
        yield {
            'id': f'segment-{index}',
            'text': ' '.join(words),
            'speaker': f'SPEAKER_0{index % 2}',
            'speaker_id': index % 2,
            'is_user': False,
            'person_id': None,
            'start': index * seconds,
            'end': index * seconds + seconds - 0.1,
        }


def _session(monkeypatch, store):
    started = datetime(2026, 9, 19, 6, 0, tzinfo=timezone.utc)
    finalized = []

    def row(conversation_id):
        return ('users', 'u', 'conversations', conversation_id)

    def load(conversation_id):
        raw = deepcopy(store.rows.get(row(conversation_id)))
        if raw:
            raw['transcript_segments'] = db.decode_transcript_segments_verified(
                'u', raw.get('transcript_segments') or [], bool(raw.get('transcript_segments_compressed'))
            )
        return raw

    store.rows[row('origin')] = dict(id='origin', source='omi', client_device_id='phone', status='completed')
    store.rows[ROOT] = dict(uid='u', recording_session_id='origin', conversation_id='origin')

    async def call(fn, *args, **kwargs):
        name = getattr(fn, '__name__', '')
        if fn in {
            listen_continuations.resolve_live_continuation,
            listen_continuations.supersede_live_continuation,
            listen_continuations.read_live_continuation_pointer,
        }:
            return fn(*args, firestore_client=store, **kwargs)
        if fn is db.update_conversation_segments:
            return fn(*args, firestore_client=store, **kwargs)
        if name == 'open_live_recording_session':
            stored = load(args[2])
            return dict(
                conversation_id=args[2],
                requires_rollover=False,
                conversation_snapshot=stored,
                conversation_snapshot_known=True,
                lifecycle_version=1,
                lifecycle_phase='in_progress',
                lifecycle_sequence=0,
            )
        if name == 'create_in_progress_conversation':
            created = deepcopy(args[1])
            created.update(data_protection_level='enhanced', transcript_segments=[], created_at=started)
            store.rows[row(created['id'])] = created
            return True
        if name == 'get_conversation':
            return load(args[1])
        if name == 'get_meetings_in_time_range':
            return []
        return None

    state = SimpleNamespace(
        active=True,
        current_conversation_id=None,
        first_audio_byte_timestamp=started.timestamp(),
        last_transcript_time=None,
        words_transcribed_since_last_record=0,
        speaker_map_dirty=False,
        source_position_map=None,
        speaker_id_done=asyncio.Event(),
    )
    host = SimpleNamespace(
        request=SimpleNamespace(
            uid='u',
            source='omi',
            conversation_role='ambient',
            geolocation=None,
            call_id=None,
            onboarding_mode=False,
            websocket=SimpleNamespace(send_json=AsyncMock()),
        ),
        limits=SimpleNamespace(max_segment_buffer_size=SEGMENTS_PER_DRAIN, max_photo_buffer_size=8),
        client_device_context=SimpleNamespace(client_device_id='phone', platform='ios'),
        client_conversation_id='origin',
        recording_session_id='origin',
        recording_session_ids_by_conversation={},
        is_multi_channel=False,
        use_custom_stt=False,
        private_cloud_sync_enabled=False,
        language='en',
        translation_language=None,
        onboarding_handler=None,
        conversation_creation_timeout=120,
        transcript_send=None,
        user_has_credits=True,
        pusher_enabled=True,
        client_kind='app',
        state=state,
        persistence=SimpleNamespace(call=call),
        send_event=lambda _event: None,
        complete_live_transcription=lambda: None,
        speakers=SimpleNamespace(
            tasks=set(),
            queue=None,
            drain=AsyncMock(),
            segment_assignments={},
            speaker_to_person={},
            segment_identity_status={},
            refresh_for_conversation=AsyncMock(),
        ),
    )
    host.transcripts = transcripts.TranscriptProcessor(host)
    host.transcripts._deliver_live_updates = AsyncMock()
    host.transcripts._speaker_detection = AsyncMock()
    host.conversations = controller_module.LiveConversationController(host)

    async def process(conversation_id):
        finalized.append(conversation_id)
        store.rows[row(conversation_id)]['status'] = 'processing'
        return True

    host.conversations.process_conversation = process
    host.conversations.on_conversation_processed = lambda _conversation_id: None
    monkeypatch.setattr(transcripts, 'late_audio_intake_enabled', lambda: False)
    monkeypatch.setattr(transcripts, 'admit_segments', lambda _uid, segments, **_kwargs: segments)
    monkeypatch.setattr(transcripts, 'publish_committed', AsyncMock())
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda _uid: None)
    # The invented clock runs with the speech, so a row that just took words is always a recent one.
    clock = [started]
    host.conversations.clock = lambda: clock[0]
    monkeypatch.setattr(
        transcripts, 'datetime', SimpleNamespace(now=lambda _tz: clock[0], fromtimestamp=datetime.fromtimestamp)
    )
    real_time = transcripts.time
    monkeypatch.setattr(
        transcripts,
        'time',
        SimpleNamespace(monotonic=lambda: (clock[0] - started).total_seconds(), time=real_time.time),
    )
    return host, clock, finalized, load


@pytest.mark.slow
@pytest.mark.asyncio
async def test_a_day_of_private_speech_is_stored_word_for_word(monkeypatch):
    store = SizedFirestore()
    host, clock, finalized, load = _session(monkeypatch, store)
    events = []
    monkeypatch.setattr(recording_stt.logger, 'info', lambda line: events.append(json.loads(line)))
    host.request.sample_rate = 16000
    host.recording_stt = recording_stt.RecordingSTT(host)
    await host.conversations.prepare()
    spoken = list(_day_of_speech(hours=24, words_per_minute=200))
    waiting = deque(spoken)
    idle = [0]

    async def wait(_seconds):
        await asyncio.sleep(0)
        clock[0] += timedelta(seconds=10)
        buffer = host.transcripts.segment_buffer
        # Speech does not pause for a stuck write: it keeps arriving whether or not the last batch landed.
        if waiting and (not buffer or idle[0] >= 3):
            idle[0] = 0
            batch = [dict(waiting.popleft()) for _ in range(min(SEGMENTS_PER_DRAIN, len(waiting)))]
            host.transcripts.enqueue(batch)
        else:
            idle[0] += 1
        if not waiting:
            host.state.active = False
        return False

    host.wait = wait
    await asyncio.wait_for(host.transcripts.process_loop(), timeout=120)
    await asyncio.sleep(0)

    owners = [path[3] for path in store.rows if path[2:3] == ('conversations',) and path[3] != 'origin']
    stored = [segment for owner in owners for segment in load(owner)['transcript_segments']]
    said = ' '.join(segment['text'] for segment in spoken).split()
    saved = ' '.join(segment['text'] for segment in stored).split()
    assert len(said) == 288_000
    assert len(saved) == len(said)
    assert saved == said
    # The day did not fit one private row, so this went through real refusals and more than one successor.
    assert store.refusals and len(owners) >= 3
    host.recording_stt.finish()
    assert [row['words'] for row in events] == [
        sum(len(segment['text'].split()) for segment in load(owner)['transcript_segments']) for owner in owners
    ]
    assert finalized == owners[:-1]
    assert store.rows[ROOT]['live_continuation']['conversation_id'] == host.state.current_conversation_id == owners[-1]
