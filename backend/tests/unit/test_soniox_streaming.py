"""Soniox streams token deltas, not utterances, so the socket must assemble segments.

Every message carries a ``tokens`` list whose entries flip ``is_final`` once committed;
non-final tokens are revised in place and forwarding them would emit text that the model
later retracts. Consecutive final tokens from one speaker must coalesce into a single
segment, because the listen pipeline expects provider-shaped segments rather than words.

Soniox is opt-in: it is absent from the policy defaults, so a deployment that does not
name it in STT_SERVICE_MODELS must never select it.
"""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from config.stt_provider_policy import (
    SONIOX_PROVIDER,
    STTServingSurface,
    default_models_for_surface,
    provider_is_enabled,
)
from utils.stt.streaming import SafeSonioxSocket, process_audio_soniox, validate_streaming_stt_env


class FakeWebSocket:
    def __init__(self, inbound):
        self._inbound = list(inbound)
        self.sent = []

    async def send(self, data):
        self.sent.append(data)

    async def close(self):
        pass

    def __aiter__(self):
        async def gen():
            for msg in self._inbound:
                yield json.dumps(msg)

        return gen()


def _drive(inbound, preseconds=0):
    captured = []

    async def main():
        ws = FakeWebSocket(inbound)
        sock = SafeSonioxSocket(ws, captured.append, asyncio.get_running_loop(), preseconds=preseconds)
        await asyncio.sleep(0.05)
        return sock

    sock = asyncio.run(main())
    return captured, sock


@pytest.mark.asyncio
async def test_checkpoint_waits_for_its_own_finalize_and_delivers_retained_word_first():
    inbox, sent = asyncio.Queue(), asyncio.Queue()

    class Wire(FakeWebSocket):
        async def send(self, data):
            await sent.put(data)

        async def __aiter__(self):
            while (msg := await inbox.get()) is not None:
                yield json.dumps(msg)

    words = []
    sock = SafeSonioxSocket(Wire([]), words.extend, asyncio.get_running_loop())
    sock.finalize()  # An earlier VAD cut shares this wire.
    checkpoint = asyncio.create_task(sock.checkpoint_flush())
    for _ in range(2):
        assert json.loads(await asyncio.wait_for(sent.get(), 1)) == {'type': 'finalize'}
    fin = {'text': '<fin>', 'is_final': True}
    await inbox.put({'tokens': [fin]})
    await asyncio.sleep(0)
    assert not checkpoint.done()
    await inbox.put({'tokens': [{'text': 'tail', 'start_ms': 10, 'end_ms': 100, 'is_final': True}, fin]})
    await asyncio.wait_for(checkpoint, 1)
    assert [seg['text'] for seg in words] == ['tail']
    await inbox.put({'finished': True})
    await sock.drain_and_close()


def test_only_final_tokens_reach_the_transcript():
    captured, _ = _drive(
        [
            {'tokens': [{'text': 'He', 'is_final': False, 'speaker': 1, 'start_ms': 0, 'end_ms': 100}]},
            {'tokens': [{'text': 'Hello ', 'is_final': True, 'speaker': 1, 'start_ms': 0, 'end_ms': 500}]},
        ]
    )
    texts = [segment['text'] for batch in captured for segment in batch]
    assert texts == ['Hello']


def test_final_token_language_is_forwarded_as_ephemeral_metadata():
    captured, _ = _drive(
        [
            {
                'tokens': [
                    {'text': 'Olá ', 'language': 'pt', 'is_final': True, 'speaker': 1, 'start_ms': 0, 'end_ms': 400},
                ]
            }
        ]
    )
    assert captured[0][0]['_provider_language'] == 'pt'


def test_mixed_token_languages_use_text_detection_instead_of_one_token_tag():
    captured, _ = _drive(
        [
            {
                'tokens': [
                    {'text': 'Olá', 'language': 'pt', 'is_final': True, 'speaker': 1, 'start_ms': 0, 'end_ms': 400},
                    {
                        'text': 'hello ',
                        'language': 'en',
                        'is_final': True,
                        'speaker': 1,
                        'start_ms': 400,
                        'end_ms': 800,
                    },
                ]
            }
        ]
    )
    assert '_provider_language' not in captured[0][0]


def test_consecutive_tokens_from_one_speaker_coalesce():
    captured, _ = _drive(
        [
            {
                'tokens': [
                    {'text': 'Hello ', 'is_final': True, 'speaker': 1, 'start_ms': 0, 'end_ms': 400},
                    {'text': 'there', 'is_final': True, 'speaker': 1, 'start_ms': 400, 'end_ms': 800},
                ]
            }
        ]
    )
    batch = [segment for batch in captured for segment in batch]
    assert [segment['text'] for segment in batch] == ['Hello', 'there']
    assert batch[0]['speaker'] == 'SPEAKER_00'
    assert batch[-1]['end'] == pytest.approx(0.8)


def test_documented_end_ms_is_used_even_when_duration_ms_is_null():
    """Soniox uses end_ms; a final word must not collapse to a zero-length span."""
    captured, _ = _drive(
        [
            {
                'tokens': [
                    {
                        'text': 'Hello ',
                        'is_final': True,
                        'speaker': 1,
                        'start_ms': 300,
                        'end_ms': 600,
                        'duration_ms': None,
                    },
                    {
                        'text': 'there',
                        'is_final': True,
                        'speaker': 1,
                        'start_ms': 900,
                        'end_ms': 1200,
                        'duration_ms': None,
                    },
                ]
            }
        ]
    )
    segment = captured[0][0]
    assert segment['start'] == pytest.approx(0.3)
    assert segment['end'] == pytest.approx(0.6)


def test_a_speaker_change_starts_a_new_segment():
    captured, _ = _drive(
        [
            {
                'tokens': [
                    {'text': 'Hi ', 'is_final': True, 'speaker': 1, 'start_ms': 0, 'end_ms': 300},
                    {'text': 'Bye', 'is_final': True, 'speaker': 2, 'start_ms': 300, 'end_ms': 600},
                ]
            }
        ]
    )
    batch = [segment for batch in captured for segment in batch]
    assert [segment['speaker'] for segment in batch] == ['SPEAKER_00', 'SPEAKER_01']


def test_a_missing_speaker_field_does_not_crash_the_socket():
    captured, sock = _drive([{'tokens': [{'text': 'Hello', 'is_final': True, 'start_ms': 0, 'end_ms': 200}]}])
    assert captured[0][0]['speaker'] == 'SPEAKER_00'
    assert not sock.is_connection_dead


def test_an_error_message_marks_the_socket_dead_with_its_reason():
    _, sock = _drive(
        [
            {
                'tokens': [],
                'error_code': 402,
                'error_type': 'organization_balance_exhausted',
                'error_message': 'Organization balance exhausted.',
            }
        ]
    )
    assert sock.is_connection_dead
    assert '402' in (sock.death_reason or '')
    assert 'organization_balance_exhausted' in (sock.death_reason or '')


def test_preseconds_audio_is_not_emitted_as_transcript():
    captured, _ = _drive(
        [
            {
                'tokens': [
                    {'text': 'profile ', 'is_final': True, 'speaker': 1, 'start_ms': 0, 'end_ms': 500},
                    {'text': 'real', 'is_final': True, 'speaker': 1, 'start_ms': 3000, 'end_ms': 3500},
                ]
            }
        ],
        preseconds=2,
    )
    texts = [segment['text'] for batch in captured for segment in batch]
    assert texts == ['real']


@pytest.mark.asyncio
async def test_auto_detect_sessions_send_no_language_hint():
    ws = AsyncMock()
    with patch.object(
        __import__('utils.stt.streaming', fromlist=['websockets']).websockets, 'connect', new=AsyncMock(return_value=ws)
    ), patch('utils.stt.streaming.SafeSonioxSocket', MagicMock()), patch.dict(
        'os.environ', {'SONIOX_API_KEY': 'test-key'}
    ):
        await process_audio_soniox(lambda _s: None, 16000, 'multi')
    config = json.loads(ws.send.await_args.args[0])
    assert 'language_hints' not in config
    assert config['enable_language_identification'] is True
    assert config['enable_speaker_diarization'] is True


@pytest.mark.asyncio
async def test_a_declared_language_is_sent_as_a_hint():
    ws = AsyncMock()
    with patch.object(
        __import__('utils.stt.streaming', fromlist=['websockets']).websockets, 'connect', new=AsyncMock(return_value=ws)
    ), patch('utils.stt.streaming.SafeSonioxSocket', MagicMock()), patch.dict(
        'os.environ', {'SONIOX_API_KEY': 'test-key'}
    ):
        await process_audio_soniox(lambda _s: None, 16000, 'ja')
    config = json.loads(ws.send.await_args.args[0])
    assert config['language_hints'] == ['ja']


@pytest.mark.asyncio
async def test_a_silent_socket_sends_keepalives_instead_of_idling_out():
    """VAD gating starves the socket of audio; Soniox drops it after 20s without one."""
    ws = AsyncMock()
    ws.__aiter__ = lambda _self: _empty_stream()
    with patch('utils.stt.soniox.SONIOX_KEEPALIVE_SECONDS', 0.01):
        sock = SafeSonioxSocket(ws, lambda _s: None, asyncio.get_running_loop())
        await asyncio.sleep(0.08)
        sock.finish()
    keepalives = [c.args[0] for c in ws.send.await_args_list if c.args and c.args[0] == '{"type": "keepalive"}']
    assert len(keepalives) >= 2


def _empty_stream():
    async def gen():
        await asyncio.sleep(10)
        if False:
            yield ''

    return gen()


def test_soniox_serves_streaming_only_and_backs_velma_there():
    """Soniox is the streaming failover hop directly behind Velma.

    The batch path admits Soniox on the prerecorded surface only as provider-STT failover capacity
    (slice D): it stays out of every non-streaming default model order and PTT.
    """
    assert provider_is_enabled(SONIOX_PROVIDER, STTServingSurface.STREAMING)
    assert provider_is_enabled(SONIOX_PROVIDER, STTServingSurface.PRERECORDED)  # batch failover only
    assert not provider_is_enabled(SONIOX_PROVIDER, STTServingSurface.PTT)

    streaming = default_models_for_surface(STTServingSurface.STREAMING)
    assert streaming.index('soniox') == streaming.index('modulate-velma-2') + 1
    for surface in (STTServingSurface.PRERECORDED, STTServingSurface.PTT):
        assert 'soniox' not in default_models_for_surface(surface)


def test_soniox_listed_without_key_is_rejected_at_config_check():
    with pytest.raises(RuntimeError, match='SONIOX_API_KEY is empty'):
        validate_streaming_stt_env(
            {'STT_SERVICE_MODELS': 'modulate-velma-2,soniox,dg-nova-3,parakeet', 'SONIOX_API_KEY': ''}
        )


def test_soniox_listed_with_key_is_accepted_at_config_check():
    validate_streaming_stt_env(
        {'STT_SERVICE_MODELS': 'modulate-velma-2,soniox,dg-nova-3,parakeet', 'SONIOX_API_KEY': 'k'}
    )


def test_default_chain_without_soniox_is_accepted_at_config_check():
    validate_streaming_stt_env({'STT_SERVICE_MODELS': 'modulate-velma-2,dg-nova-3,parakeet'})
