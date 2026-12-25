"""A held recording keeps its only audio until the conversation can really play it.

Recovery commits the words first and uploads the playback chunk second, then erases the held copy. These run the
real recovery row, segment pipeline, assignment and ingest proof over one in-memory store; only the provider, the
signed URL and the audio bucket are stood in for.
"""

import asyncio
from copy import deepcopy
import threading
import wave
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from google.api_core.exceptions import Forbidden
import pytest

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_cap_hold_recovery import state  # noqa: F401 -- fixture
from utils.conversations import lifecycle
from utils.other import storage
from utils.other.storage import StoredChunkConflict
from utils.sync import cap_hold_recovery as recovery, legacy_segment_core as pipeline
from utils.sync.assignment import assign_in_transaction

RECORDED_AT = 1792152000
PIECE = f'{RECORDED_AT}.wav'
HOLD = ('users', 'synthetic', 'stt_cap_holds', 'hold')


class WorkerLost(BaseException):
    """The pod goes away: nothing in the pipeline may catch it."""


@pytest.fixture
def held(state, monkeypatch, tmp_path):  # noqa: F811
    path = tmp_path / PIECE
    with wave.open(str(path), 'wb') as output:
        output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        output.writeframes(b'\1\0' * 16000 * 20)
    audio = path.read_bytes()
    clock = [float(RECORDED_AT + 5000)]
    client = StrictFirestore({HOLD: {'state': 'held', 'lease_until': 0, 'audio_path': 'chunks/synthetic/cap-held/a'}})
    ref = client.document('/'.join(HOLD))
    state.snapshot.reference = ref
    monkeypatch.setattr(recovery.time, 'time', lambda: clock[0])
    for module in (recovery.cap_hold, recovery.sync_cap_recovery):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: client)
        monkeypatch.setattr(module, 'external_write_fence', lambda *_, **__: nullcontext())
    monkeypatch.setattr(recovery.cap_hold, 'renew', state.renew)
    monkeypatch.setattr(recovery.cap_hold, 'checkpoint', state.checkpoint)
    monkeypatch.setattr(recovery.users_db, 'get_user_private_cloud_sync_enabled', Mock(return_value=True))
    monkeypatch.setattr(recovery.users_db, 'get_data_protection_level', Mock(return_value='enhanced'))
    recovery.prepare_audio.side_effect = lambda uid, _path, meta: ({str(path)}, {}, {}, {})

    async def in_a_worker(_pool, fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    monkeypatch.setattr(recovery, 'run_blocking', in_a_worker)
    monkeypatch.setattr(recovery, 'process_segment', pipeline.process_segment)
    monkeypatch.setattr(pipeline, 'ambiguous_binding_pending', lambda *_: False)
    monkeypatch.setattr(pipeline, 'sync_allowed', lambda *_, **__: True)
    monkeypatch.setattr(pipeline, 'funded_allowance', lambda *_, **__: SimpleNamespace(reason='available'))
    monkeypatch.setattr(pipeline, 'get_syncing_file_temporal_signed_url', lambda _path: 'https://synthetic.invalid')
    monkeypatch.setattr(pipeline, 'keyterms', AsyncMock(return_value=[]))
    monkeypatch.setattr(pipeline, 'get_closest_conversation_to_timestamps', Mock(return_value=None))
    monkeypatch.setattr(pipeline, 'identify_speakers_for_segments', Mock())
    monkeypatch.setattr(pipeline, 'finish_sync_segment', Mock())
    monkeypatch.setattr(pipeline, 'record_sync', Mock())
    provider = Mock(return_value=([{'text': 'invented', 'timestamp': [0, 1]}], 'en'))
    monkeypatch.setattr(pipeline, 'prerecorded', provider)
    lines = ['The invented meeting starts at nine.', 'Afterwards everybody walks to the harbour.']
    monkeypatch.setattr(
        pipeline,
        'postprocess_words',
        lambda *_, **__: [
            pipeline.TranscriptSegment(text=text, start=i * 10.0, end=i * 10.0 + 9, speaker='SPEAKER_00', is_user=False)
            for i, text in enumerate(lines)
        ],
    )

    def assign(uid, incoming, *, candidate_id=None, target_id=None, before_assign=None, after_assign=None):
        transaction = client.transaction()
        if before_assign:
            before_assign(transaction)
        assigned = assign_in_transaction(
            transaction,
            client.collection('users').document(uid),
            incoming,
            candidate_id=candidate_id,
            target_id=target_id,
            decode=deepcopy,
            encode=deepcopy,
            invalidate=lambda payload: None,
        )
        if after_assign:
            after_assign(transaction, assigned)
        return assigned

    monkeypatch.setattr(lifecycle.conversations_db, 'assign_sync_conversation', assign)
    monkeypatch.setattr(lifecycle, 'observe_completed_conversation_shape', Mock())
    download = Mock(return_value=audio)
    monkeypatch.setattr(pipeline, '_download_audio_bytes', download)
    upload = Mock()
    monkeypatch.setattr(pipeline, 'upload_audio_chunk', upload)
    monkeypatch.setattr(storage, 'upload_audio_chunk', upload)

    async def attempt():
        clock[0] += 3600
        row = recovery.cap_hold.claim('synthetic', ref, clock[0])
        return await recovery._recover_row('synthetic', state.snapshot, row)

    def conversations():
        return {key[3]: row for key, row in client.rows.items() if key[2:3] == ('conversations',)}

    return SimpleNamespace(
        attempt=attempt,
        conversations=conversations,
        hold=lambda: client.rows[HOLD],
        provider=provider,
        download=download,
        upload=upload,
        audio=audio,
        path=path,
        lines=lines,
    )


@pytest.mark.parametrize('fault', ['upload-timeout', 'download-failed', 'worker-lost'])
async def test_the_held_audio_stays_until_its_playback_is_stored(held, fault):
    if fault == 'download-failed':
        held.download.side_effect = [None, held.audio]
    else:
        held.upload.side_effect = [TimeoutError('synthetic') if fault == 'upload-timeout' else WorkerLost(), None]

    if fault == 'worker-lost':
        with pytest.raises(WorkerLost):
            await held.attempt()
    else:
        assert not await held.attempt()
    assert not held.hold().get('finalized') and not held.hold().get('processed_paths')
    assert held.hold()['audio_path']
    recovery.finalize_recovered_sync_segment.assert_not_called()

    assert await held.attempt()
    assert held.hold()['finalized'] and not held.hold()['retain_audio']
    held.provider.assert_called_once()  # the cached words are reused, never bought twice
    ((conversation_id, row),) = held.conversations().items()
    assert [segment['text'] for segment in row['transcript_segments']] == held.lines
    assert held.upload.call_count == (1 if fault == 'download-failed' else 2)
    pcm, uid, stored_for, timestamp, level = held.upload.call_args.args
    assert (uid, stored_for, timestamp, level) == ('synthetic', conversation_id, float(RECORDED_AT), 'enhanced')
    assert len(pcm) == 20 * 32000  # the whole piece, not only the lines a replay would have added


@pytest.mark.parametrize('refusal', ['different-bytes', 'forbidden'])
async def test_a_lasting_upload_refusal_finishes_the_words_and_keeps_the_held_audio(held, refusal):
    held.upload.side_effect = StoredChunkConflict('x') if refusal == 'different-bytes' else Forbidden('x')
    assert await held.attempt()
    assert held.hold()['finalized'] and held.hold()['retain_audio']
    assert len(held.conversations()) == 1


async def test_a_replay_uploads_only_the_lines_the_first_pass_added(held, monkeypatch):
    """The conversation already held one line with its own audio, so the retry owes only the other."""
    from utils.sync import merge_audio

    real = lifecycle.conversations_db.assign_sync_conversation

    def first_line_was_known(uid, incoming, **kwargs):
        after = kwargs.pop('after_assign')
        passes.append(True)

        def commit(transaction, assigned):
            result, created, survivors = assigned
            assigned = (result, created, survivors[1:] if len(passes) == 1 else [])
            after(transaction, assigned)
            trimmed.append(assigned)

        real(uid, incoming, after_assign=commit, **kwargs)
        return trimmed[-1]

    passes, trimmed = [], []
    monkeypatch.setattr(lifecycle.conversations_db, 'assign_sync_conversation', first_line_was_known)
    partial_upload = Mock(side_effect=[TimeoutError('synthetic'), None])
    monkeypatch.setattr(storage, 'upload_audio_chunk', partial_upload)
    assert merge_audio.store_partial_merge_survivor_audio is pipeline.store_partial_merge_survivor_audio

    assert not await held.attempt()
    assert await held.attempt()

    held.upload.assert_not_called()
    assert partial_upload.call_count == 2
    pcm, _uid, _conversation_id, timestamp, _level = partial_upload.call_args.args
    assert len(pcm) == 9 * 32000 and timestamp == RECORDED_AT + 10


def test_ordinary_sync_stays_best_effort_about_playback(held):
    """Outside recovery the phone still has the recording, so a failed upload never fails the words."""
    held.upload.side_effect = TimeoutError('synthetic')
    errors = []
    assert pipeline.process_segment(
        str(held.path),
        'synthetic',
        {'new_memories': set(), 'updated_memories': set()},
        threading.Lock(),
        errors,
        private_cloud_sync_enabled=True,
        data_protection_level='enhanced',
    )
    assert not errors and len(held.conversations()) == 1
