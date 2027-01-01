"""Listen confirms a committed original to pusher in a heartbeat payload (SCA-10532)."""

import struct
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.unit.test_audio_durable_outbox import host
from tests.unit.fixtures.single_pcm_world import (
    A,
    B,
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
    switch,
    world,
)
from tests.unit.utils.test_listen_pusher_session import FakePusherWebSocket, make_session
from utils.other import live_audio_archive, storage
from utils.other.live_audio_archive import LiveAudioArchive

# --- Listen side -------------------------------------------------------------------------------


def listen_session(monkeypatch, *, percent='100', ws=None, connect=None, **config):
    monkeypatch.setenv(FLAG, percent)
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'true')
    calls = []

    async def connect_to_pusher(uid, sample_rate, **kwargs):
        calls.append(kwargs)
        return ws if connect is None else connect(kwargs)

    session = make_session(
        ws=ws,
        config_overrides={'audio_timeline_v2': True, 'sample_rate': RATE, 'max_audio_buffer_size': 10**6, **config},
        deps_overrides={'connect_to_pusher': connect_to_pusher, 'finish_recording_audio': AsyncMock()},
    )
    session._await_audio_timeline_ack = AsyncMock(return_value=True)
    return session, calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'percent,config,advertised',
    [
        ('100', {}, True),
        ('0', {}, False),
        ('100', {'is_multi_channel': True}, False),
        ('100', {'audio_timeline_v2': False}, False),
        ('100', {'pushd_url': 'http://pushd.invalid'}, False),
    ],
)
async def test_listen_advertises_only_when_it_will_confirm(monkeypatch, percent, config, advertised):
    session, calls = listen_session(monkeypatch, percent=percent, ws=FakePusherWebSocket(), **config)
    await session.connect()
    assert calls and ('original_confirmations' in calls[0]) is advertised is session.confirms_originals
    session.confirm_original('conversation', [{'start': 1.0, 'samples': 160}], RATE)
    assert bool(session.original_confirmations) is advertised


@pytest.mark.asyncio
async def test_listen_stops_confirming_when_the_pusher_is_too_old(monkeypatch):
    session, calls = listen_session(monkeypatch, connect=lambda kwargs: FakePusherWebSocket())
    session._await_audio_timeline_ack = AsyncMock(return_value=False)
    await session.connect()
    assert [('original_confirmations' in call) for call in calls] == [True, False]
    assert not session.confirms_originals


@pytest.mark.asyncio
async def test_confirmation_is_an_ordinary_heartbeat_and_never_costs_audio(monkeypatch):
    class FlakySocket(FakePusherWebSocket):
        fail = True

        async def send(self, data):
            if self.fail and data[:4] == HEARTBEAT and len(data) > 4:
                raise OSError('transient')
            await super().send(data)

    ws = FlakySocket()
    session, _ = listen_session(monkeypatch, ws=ws)
    await session.connect()
    session.confirm_original('conv-1', [{'start': 1000.0, 'samples': 160}], RATE)
    session.audio_bytes_send(A, received_at=1.0, conversation_id='conv-1', start_wall=1000.0)
    await session._audio_bytes_flush()
    assert [struct.unpack('<I', data[:4])[0] for data in ws.sent] == [103, 101]
    assert len(session.original_confirmations) == 1  # Kept for the next flush.
    ws.fail = False
    await session._audio_bytes_flush()
    assert ws.sent[-1] == confirm('conv-1', [1000.0, 1000.01]) and not session.original_confirmations


@pytest.mark.asyncio
async def test_archive_confirms_only_after_its_original_is_stored(remote, monkeypatch):
    h = host()
    confirmed = []
    h.pusher_audio_session = SimpleNamespace(
        confirm_original=lambda cid, frames, rate: confirmed.append((cid, len(frames), rate, len(packs(remote))))
    )
    archive = LiveAudioArchive(h)
    real = live_audio_archive.commit_capture
    monkeypatch.setattr(live_audio_archive, 'commit_capture', MagicMock(side_effect=OSError('unavailable')))
    await archive.append(A, 'conversation', 1000.0, 160)
    await archive.flush(0)
    await settle()
    assert not confirmed
    monkeypatch.setattr(live_audio_archive, 'commit_capture', real)
    await archive.close()
    assert confirmed == [('conversation', 1, RATE, 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['multi-channel', 'unlinked', 'raises', 'no-session'])
async def test_archive_commit_never_depends_on_the_confirmation(remote, case):
    h = host()
    session = SimpleNamespace(confirm_original=MagicMock(side_effect=RuntimeError('confirmation failed')))
    if case != 'no-session':
        h.pusher_audio_session = session
    h.is_multi_channel = case == 'multi-channel'
    archive = LiveAudioArchive(h)
    await archive.append(A, None if case == 'unlinked' else 'conversation', 1000.0, 160)
    await archive.close()
    assert remote.list_blobs('raw-live/')
    assert session.confirm_original.called is (case == 'raises')


@pytest.mark.asyncio
async def test_listen_original_to_single_chunk_end_to_end(world, monkeypatch, outcomes):
    """The real archive's confirmation, over the real wire frame, releases the real pusher window."""
    session, _ = listen_session(monkeypatch, ws=FakePusherWebSocket())
    await session.connect()
    h = host()
    h.pusher_audio_session = session
    archive = LiveAudioArchive(h)
    await archive.append(A, 'conversation', 1000.0, 160)
    await archive.append(B, 'conversation', 1000.01, 160)
    await archive.close()
    before = Counter(world.writes)
    await session._audio_bytes_flush()
    confirmation = next(data for data in session.pusher_ws.sent if data[:4] == HEARTBEAT)
    await run(ScriptedSocket(switch('conversation'), audio(A, 1000.0), audio(B, 1000.01), confirmation, settle))
    assert world.writes - before == {'chunks': 1}
    assert outcomes() == {'single_copy': 1}
    # Playback reads the same samples from the pair of stored objects.
    assert storage.download_audio_chunks_and_merge('owner', 'conversation', [1000.0]) == A + B
