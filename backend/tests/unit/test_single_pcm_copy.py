"""Pusher stores one PCM copy of a window once Listen confirms its original (SCA-10532)."""

import asyncio
import hashlib
import json
import struct
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from config.audio_custody import single_pcm_copy
from tests.unit.test_audio_durable_outbox import Bucket, pusher
from tests.unit.fixtures.single_pcm_world import (
    A,
    B,
    C,
    CountingBlob,
    FLAG,
    HEARTBEAT,
    RATE,
    ScriptedSocket,
    audio,
    confirm,
    outcomes,
    packs,
    remote,
    run,
    settle,
    stored_pcm,
    switch,
    world,
)
from utils import encryption
from utils.other import single_pcm_copy as single, storage
from utils.other.audio_outbox import commit_pcm

# --- Object writes per window on both settings -------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'percent,expected,read_backs',
    [('100', {'chunks': 1}, 0), ('0', {'raw-live': 1, 'audio-outbox': 1, 'chunks': 1}, 1)],
)
async def test_object_writes_per_window_on_both_settings(world, monkeypatch, outcomes, percent, expected, read_backs):
    monkeypatch.setenv(FLAG, percent)
    measured = {}

    async def measure():
        await settle()
        measured.update(world.writes)

    await run(
        ScriptedSocket(
            switch('conversation'),
            confirm('conversation', [1000.0, 1000.02]),
            audio(A, 1000.0),
            audio(B, 1000.01),
            measure,
        )
    )
    assert measured == dict(world.writes) == expected
    assert len(world.reads) == read_backs
    assert stored_pcm(world.bucket) == A + B
    chunk = world.bucket.list_blobs('chunks/')[0]
    assert chunk.name == 'chunks/owner/conversation/1000.000.batch.bin'
    # Identical playback object either way.
    assert chunk.stored_metadata == {
        'record_sample_rate': '16000',
        **storage.span_blob_metadata({'start': 1000.0, 'samples': 320, 'sample_rate': RATE}),
        'pcm_sha256': hashlib.sha256(A + B).hexdigest(),
    }
    assert ('conversation', (chunk.name,)) in world.refreshed
    assert outcomes() == ({'single_copy': 1} if percent == '100' else {})


@pytest.mark.parametrize('level,suffix', [('standard', 'bin'), ('enhanced', 'enc')])
def test_single_copy_is_readable_and_keeps_the_protection_level(world, level, suffix):
    chunk = single.commit_pcm_chunk('owner', A + B, 'conversation', 1000.0, RATE, level)
    assert chunk.paths == (f'chunks/owner/conversation/1000.000.batch.{suffix}',)
    data = world.bucket.blob(chunk.paths[0]).data
    assert (data == A + B) is (level == 'standard')
    assert (encryption.decrypt_audio_file(data, 'owner') if level == 'enhanced' else data) == A + B
    assert storage.download_and_decode_chunk_blob(world.bucket, chunk.paths[0], 'owner', RATE) == A + B


# --- Waiting for the confirmation --------------------------------------------------------------


@pytest.mark.asyncio
async def test_late_confirmation_is_waited_for_without_writing_or_releasing(world, outcomes):
    def nothing_yet():
        assert not world.writes

    await run(
        ScriptedSocket(
            switch('conversation'),
            audio(A, 1000.0),
            audio(B, 1000.01),
            audio(C, 1000.02),
            nothing_yet,
            confirm('conversation', [1000.0, 1000.01]),  # Only half of the window.
            HEARTBEAT,
            nothing_yet,
            confirm('conversation', [1000.01, 1000.02]),
            HEARTBEAT,
            settle,
            lambda: world.writes.update({'checked': int(world.writes == {'chunks': 1})}),
        )
    )
    assert world.writes.pop('checked') == 1
    # The unfinished tail had no answer before the disconnect: today's path.
    assert world.writes == {'chunks': 2, 'raw-live': 1, 'audio-outbox': 1}
    assert stored_pcm(world.bucket) == A + B + C
    assert outcomes() == {'single_copy': 1, 'unconfirmed_boundary': 1}


@pytest.mark.asyncio
async def test_no_confirmation_falls_back_after_the_bound(world, monkeypatch, outcomes):
    monkeypatch.setattr(pusher, 'CONFIRM_SECONDS', 0.05)
    seen = []

    async def past_the_bound():
        seen.append(dict(world.writes))
        await asyncio.sleep(0.06)

    await run(
        ScriptedSocket(
            switch('conversation'),
            audio(A, 1000.0),
            audio(B, 1000.01),
            past_the_bound,
            HEARTBEAT,
            settle,
            lambda: seen.append(dict(world.writes)),
        )
    )
    assert seen == [{}, {'raw-live': 1, 'audio-outbox': 1, 'chunks': 1}]
    assert outcomes() == {'unconfirmed_timeout': 1}
    assert [(f['from_mode'], f['to_mode'], f['reason']) for f in world.fallbacks] == [
        ('single_pcm_copy', 'pcm_pack', 'timeout')
    ]


@pytest.mark.asyncio
async def test_buffered_audio_pressure_ends_the_wait(world, monkeypatch, outcomes):
    monkeypatch.setattr(pusher, 'BUFFERED_AUDIO_MAX_BYTES', 1000)
    await run(ScriptedSocket(switch('conversation'), audio(A, 1000.0), audio(B, 1000.01), settle))
    assert outcomes() == {'unconfirmed_capacity': 1}
    assert stored_pcm(world.bucket) == A + B and len(packs(world.bucket)) == 1


@pytest.mark.asyncio
async def test_disconnect_while_waiting_stores_todays_pack(world, outcomes):
    await run(ScriptedSocket(switch('conversation'), audio(A, 1000.0), audio(B, 1000.01)))
    assert world.writes == {'raw-live': 1, 'audio-outbox': 1, 'chunks': 1}
    assert outcomes() == {'unconfirmed_boundary': 1} and not world.fallbacks


@pytest.mark.asyncio
async def test_a_window_ends_with_the_original_instead_of_past_it(world, outcomes):
    """The run that would cross the length opens the next window, so one original can cover it."""
    long_run = B + C
    await run(
        ScriptedSocket(
            switch('conversation'),
            confirm('conversation', [1000.0, 1000.01]),
            audio(A, 1000.0),
            audio(long_run, 1000.01),
            settle,
        )
    )
    assert outcomes() == {'single_copy': 1, 'unconfirmed_boundary': 1}
    assert stored_pcm(world.bucket) == A + long_run


# --- Conversation boundaries -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_conversation_switch_waits_briefly_and_keeps_each_owner(world, monkeypatch, outcomes):
    closed_early = []
    real_finish = pusher.PusherRecordBarrier.finish_recording

    async def finish(self, cid):
        closed_early.append((cid, dict(world.writes)))
        return await real_finish(self, cid)

    monkeypatch.setattr(pusher.PusherRecordBarrier, 'finish_recording', finish)
    await run(
        ScriptedSocket(
            switch('first'),
            audio(A, 1000.0),
            switch('second'),
            audio(B, 1000.01),
            settle,
            lambda: closed_early.append(('waiting', dict(world.writes))),
            confirm('second', [1000.0, 1000.02]),  # Another recording's original proves nothing here.
            HEARTBEAT,
            confirm('first', [1000.0, 1000.01]),
            settle,
        )
    )
    # The first recording cannot finish while its window is still held.
    assert closed_early[0] == ('waiting', {})
    assert closed_early[1] == ('first', {'chunks': 1})
    assert stored_pcm(world.bucket, 'first') == A and not packs(world.bucket, 'first')
    assert stored_pcm(world.bucket, 'second') == B and len(packs(world.bucket, 'second')) == 1
    assert outcomes() == {'single_copy': 1, 'unconfirmed_boundary': 1}


@pytest.mark.asyncio
async def test_conversation_switch_shortens_an_earlier_wait(world, monkeypatch, outcomes):
    monkeypatch.setattr(pusher, 'SWITCH_CONFIRM_SECONDS', 0.02)
    await run(
        ScriptedSocket(
            switch('first'),
            audio(A, 1000.0),
            audio(B, 1000.01),
            switch('second'),
            lambda: asyncio.sleep(0.03),
            HEARTBEAT,
            settle,
            lambda: world.writes.update({'seen': int(len(packs(world.bucket, 'first')) == 1)}),
        )
    )
    assert world.writes.pop('seen') == 1 and outcomes() == {'unconfirmed_timeout': 1}


@pytest.mark.asyncio
async def test_process_request_stores_held_audio_before_dispatch(world, monkeypatch):
    dispatched = []

    async def process(*args, **kwargs):
        dispatched.append(dict(world.writes))

    monkeypatch.setattr(pusher, 'process_conversation_task', process)
    request = struct.pack('<I', 104) + b'{"conversation_id":"conversation"}'
    await run(ScriptedSocket(switch('conversation'), audio(A, 1000.0), audio(B, 1000.01), request, settle))
    assert dispatched and dispatched[0]['raw-live'] == 1 and dispatched[0]['audio-outbox'] == 1


@pytest.mark.asyncio
async def test_close_reply_after_a_switch_never_precedes_the_stored_window(world, monkeypatch):
    monkeypatch.setattr(pusher, 'close_notify_enabled', lambda uid: True)
    stored_at_reply = []

    class Socket(ScriptedSocket):
        async def send_bytes(self, data):
            if b'"accepted"' in data:
                stored_at_reply.append(len(packs(world.bucket, 'first')))
            await super().send_bytes(data)

    def control(phase, watermark):
        body = {'conversation_id': 'first', 'record_close_only': True, 'request_id': 'r', 'phase': phase}
        return struct.pack('<I', 104) + json.dumps({**body, 'watermark': watermark}).encode()

    sock = Socket(
        switch('first'), control('prepare', 0), audio(A, 1000.0), switch('second'), control('commit', len(A)), settle
    )
    await run(sock, record_close_protocol=pusher.RECORD_CLOSE_VERSION)
    assert stored_at_reply == [1]


# --- Failures around the chunk write -----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize('committed_first', [False, True])
async def test_write_failure_before_or_after_the_commit_keeps_the_window(world, outcomes, committed_first):
    def fault(commit):
        if committed_first:
            commit()
        raise TimeoutError('storage outcome unknown')

    CountingBlob.chunk_fault = fault
    await run(
        ScriptedSocket(
            switch('conversation'),
            confirm('conversation', [1000.0, 1000.02]),
            audio(A, 1000.0),
            audio(B, 1000.01),
            settle,
        )
    )
    # The pack holds the audio, and exactly one chunk exists whichever writer got there.
    assert world.writes == {'raw-live': 1, 'audio-outbox': 1, 'chunks': 1}
    assert stored_pcm(world.bucket) == packs(world.bucket)[0].data == A + B
    assert outcomes() == {'write_failed': 1}
    assert [f['reason'] for f in world.fallbacks] == ['other']


@pytest.mark.asyncio
@pytest.mark.parametrize('written', [False, True])
async def test_crash_around_the_chunk_write_then_replay_stores_the_audio_once(world, written):
    """The process dies before anything was released; the replayed window converges on one chunk."""

    class Crash(BaseException):
        pass

    def die(commit):
        if written:
            commit()
        raise Crash

    CountingBlob.chunk_fault = die
    with pytest.raises(Crash):
        single.commit_pcm_chunk('owner', A + B, 'conversation', 1000.0, RATE, 'standard')
    CountingBlob.chunk_fault = None  # A new process.
    assert world.writes == ({'chunks': 1} if written else {})
    await run(
        ScriptedSocket(
            switch('conversation'),
            confirm('conversation', [1000.0, 1000.02]),
            audio(A, 1000.0),
            audio(B, 1000.01),
            settle,
        )
    )
    assert world.writes == {'chunks': 1}
    assert stored_pcm(world.bucket) == A + B


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_retry_is_idempotent_and_different_bytes_are_refused(world, monkeypatch, level):
    first = single.commit_pcm_chunk('owner', A + B, 'conversation', 1000.0, RATE, level)
    for listing_available in (True, False):
        if not listing_available:  # The create-only write itself must then detect the earlier object.
            monkeypatch.setattr(storage, 'list_audio_chunks', MagicMock(side_effect=OSError('listing')))
        assert single.commit_pcm_chunk('owner', A + B, 'conversation', 1000.0, RATE, level).paths == first.paths
        with pytest.raises(ValueError):
            single.commit_pcm_chunk('owner', A + C, 'conversation', 1000.0, RATE, level)
    assert world.writes == {'chunks': 1}


def test_partly_stored_window_and_foreign_bucket_name_are_refused(world, monkeypatch):
    single.commit_pcm_chunk('owner', A, 'conversation', 1000.0, RATE, 'standard')
    with pytest.raises(ValueError, match='partly'):
        single.commit_pcm_chunk('owner', A + B, 'conversation', 1000.0, RATE, 'standard')
    other = Bucket()
    other.blob = lambda name: SimpleNamespace(exists=lambda: True)
    monkeypatch.setattr(storage, 'chunk_bucket_names', lambda primary: [primary, 'derived'])
    monkeypatch.setattr(storage, 'chunk_source_bucket', lambda name: other)
    with pytest.raises(storage.AudioChunkContentConflict):
        single.commit_pcm_chunk('owner', C, 'conversation', 2000.0, RATE, 'standard')
    assert world.writes == {'chunks': 1}


def test_a_pack_never_stands_in_for_the_only_copy(world):
    commit_pcm('owner', A + B, 'conversation', 1000.0, RATE, 'root', 0)
    chunk = single.commit_pcm_chunk('owner', A + B, 'conversation', 1000.0, RATE, 'standard')
    assert chunk.paths == ('chunks/owner/conversation/1000.000.batch.bin',)
    assert world.writes['chunks'] == 1


# --- Deletion ----------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize('percent', ['0', '100'])
async def test_conversation_deleted_during_the_wait_stores_no_audio(world, monkeypatch, percent):
    monkeypatch.setenv(FLAG, percent)
    deleted = []
    world.tombstone.answer = lambda: bool(deleted)
    sock = ScriptedSocket(
        switch('conversation'),
        audio(A, 1000.0),
        lambda: percent == '0' and deleted.append(True),  # Without a wait, only the open window can race.
        audio(B, 1000.01),
        lambda: deleted.append(True),
        confirm('conversation', [1000.0, 1000.02]),
        settle,
    )
    await asyncio.wait_for(
        pusher._websocket_util_trigger(sock, 'owner', RATE, audio_timeline=2, original_confirmations=1), 20
    )
    # The same refusal on both settings: no object, and an error close instead of a release.
    assert not world.writes and sock.close_code == 1003


def test_deletion_during_the_upload_erases_exactly_the_new_object(world):
    kept = single.commit_pcm_chunk('owner', C, 'conversation', 900.0, RATE, 'standard').paths[0]
    world.tombstone.answer = iter([False, True]).__next__
    with pytest.raises(single.audio_packs.CaptureDeleted):
        single.commit_pcm_chunk('owner', A, 'conversation', 1000.0, RATE, 'standard')
    assert [blob.name for blob in world.bucket.list_blobs('chunks/')] == [kept]


def test_account_write_fence_covers_the_chunk(world, monkeypatch):
    def refused(uid, bucket):
        raise RuntimeError('account deletion owns the gate')

    monkeypatch.setattr(storage, 'owner_storage_write_gate', refused)
    with pytest.raises(RuntimeError):
        single.commit_pcm_chunk('owner', A, 'conversation', 1000.0, RATE, 'standard')
    assert not world.writes


@pytest.mark.asyncio
@pytest.mark.parametrize('percent', ['0', '100'])
async def test_regrouped_conversation_keeps_a_pack_and_gets_no_chunk(world, monkeypatch, outcomes, percent):
    """Why some packs have no chunk under their id: a merged-away owner is marked deleted without a
    deletion tombstone. Custody keeps the pack and the projection skips it, on both settings."""
    monkeypatch.setenv(FLAG, percent)
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED', 'true')
    world.owner['row'] = {'deleted': True}
    await run(
        ScriptedSocket(
            switch('conversation'),
            confirm('conversation', [1000.0, 1000.02]),
            audio(A, 1000.0),
            audio(B, 1000.01),
            settle,
        )
    )
    assert world.writes == {'raw-live': 1, 'audio-outbox': 1}
    assert outcomes() == ({'owner_gone': 1} if percent == '100' else {}) and not world.fallbacks


# --- Sessions that must behave as today --------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'options',
    [
        pytest.param({'original_confirmations': None}, id='old-listen'),
        pytest.param({'audio_timeline': None}, id='estimated-clock'),
        pytest.param({'audio_custody': 1}, id='acking-producer'),
    ],
)
async def test_ineligible_sessions_store_at_once_as_today(world, outcomes, options):
    at_window_end = []
    await run(
        ScriptedSocket(
            switch('conversation'),
            confirm('conversation', [1000.0, 1000.02]),
            audio(A, 1000.0),
            audio(B, 1000.01),
            lambda: at_window_end.append((world.writes['raw-live'], world.writes['audio-outbox'])),
        ),
        **options,
    )
    assert at_window_end == [(1, 1)]
    assert outcomes() == {}


@pytest.mark.asyncio
async def test_audio_without_a_conversation_id_is_never_held(world, outcomes):
    at_window_end = []
    await run(
        ScriptedSocket(
            audio(A, 1000.0), audio(B, 1000.01), lambda: at_window_end.append(len(packs(world.bucket, 'unlinked')))
        )
    )
    assert at_window_end == [1] and outcomes() == {}


@pytest.mark.asyncio
async def test_framed_sessions_keep_their_pack(world, monkeypatch, outcomes):
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '100')
    await run(
        ScriptedSocket(
            switch('conversation'), confirm('conversation', [1000.0, 1000.02]), audio(A, 1000.0), audio(B, 1000.01)
        )
    )
    assert world.writes['raw-live'] == 1 and outcomes() == {}


@pytest.mark.parametrize(
    'payload',
    [
        b'',
        b'\xff',
        b'[]',
        b'{}',
        b'{"conversation_id":1,"original_spans":[[1,2]]}',
        b'{"conversation_id":"c","original_spans":[[2,1]]}',
        b'{"conversation_id":"c","original_spans":[[1,NaN]]}',
        b'{"conversation_id":"c","original_spans":[[0,Infinity]]}',
        b'{"conversation_id":"c","original_spans":7}',
    ],
)
def test_malformed_confirmations_prove_nothing(payload):
    confirmed = single.ConfirmedOriginals()
    confirmed.add(payload)
    assert not confirmed.covers('c', [{'start': 1.0, 'samples': 160}], RATE)


def test_confirmed_spans_are_exact_and_bounded():
    confirmed = single.ConfirmedOriginals()
    frames = [
        {'start': 1000.0, 'samples': 160},
        {'start': 1000.01, 'samples': 160},
        {'start': 1000.5, 'samples': 160},
        {'start': 1000.6, 'samples': 0},  # Undecodable original: no samples to vouch for.
    ]
    payload = single.confirmation_payload('c', frames, RATE)
    assert len(json.loads(payload)['original_spans']) == 2
    confirmed.add(payload)
    assert confirmed.covers('c', frames[:3], RATE)
    assert not confirmed.covers('c', [{'start': 1000.02, 'samples': 160}], RATE)
    assert not confirmed.covers(None, frames[:1], RATE)
    assert single.confirmation_payload('', frames, RATE) is None
    assert single.confirmation_payload('c', frames[3:], RATE) is None
    assert single.confirmation_payload('c', [{'start': i, 'samples': 1} for i in range(257)], RATE) is None
    for index in range(single.MAX_CONVERSATIONS):
        confirmed.add(single.confirmation_payload(f'other-{index}', frames, RATE))
    assert not confirmed.covers('c', frames[:1], RATE)


@pytest.mark.parametrize('value,admitted', [(None, False), ('0', False), ('bad', False), ('101', False), ('100', True)])
def test_switch_is_off_by_default_and_fails_closed(monkeypatch, value, admitted):
    monkeypatch.delenv(FLAG, raising=False)
    if value is not None:
        monkeypatch.setenv(FLAG, value)
    assert single_pcm_copy('owner') is admitted
    assert not single_pcm_copy('')
