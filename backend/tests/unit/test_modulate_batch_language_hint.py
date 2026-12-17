"""Request-payload and caller-wiring tests for Modulate (Velma-2) batch language hints."""

import asyncio
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock
import wave

import httpx
import pytest

from config.prerecorded_stt import PrerecordedSTTService
from config.stt_provider_policy import modulate_language_hint
from utils.batch_pipeline import provider_stt, recovery_recognizers
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.stt import allowance_watch, modulate_batch, modulate_language, pre_recorded


def _wav(seconds: float = 2.0) -> bytes:
    buf = BytesIO()
    with wave.open(buf, 'wb') as writer:
        writer.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        writer.writeframes(b'\x01\x00' * int(seconds * 16000))
    return buf.getvalue()


def _multipart_fields(request: httpx.Request) -> dict[str, str]:
    """Parse non-file multipart/form-data fields from an httpx.Request body."""
    content_type = request.headers['content-type']
    boundary = content_type.split('boundary=', 1)[1].strip().strip('"').encode()
    fields: dict[str, str] = {}
    for part in request.content.split(b'--' + boundary):
        if b'Content-Disposition:' not in part or b'filename=' in part:
            continue
        header_bytes, _, body_bytes = part.partition(b'\r\n\r\n')
        header_text = header_bytes.decode('utf-8', errors='replace')
        marker = 'name="'
        if marker not in header_text:
            continue
        name = header_text.split(marker, 1)[1].split('"', 1)[0]
        fields[name] = body_bytes.rstrip(b'\r\n').decode('utf-8', errors='replace')
    return fields


def _velma_ok_json() -> dict:
    return {
        'text': 'synthetic',
        'duration_ms': 2000,
        'utterances': [{'text': 'synthetic', 'start_ms': 100, 'duration_ms': 900, 'speaker': 1, 'language': 'he'}],
    }


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-test-key')
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'false')
    monkeypatch.setattr(allowance_watch, 'entitlement', lambda *a, **kw: ('paid_or_trial', None))


@pytest.fixture
def sync_modulate_post(monkeypatch):
    captured: list[dict] = []
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = _velma_ok_json()
    client = MagicMock()
    client.__enter__.return_value = client

    def post(url, *, headers=None, files=None, data=None, **kwargs):
        captured.append(dict(data or {}))
        return response

    client.post.side_effect = post
    monkeypatch.setattr(pre_recorded.httpx, 'Client', lambda **kwargs: client)
    return captured


@pytest.fixture
def provider_stt_harness(monkeypatch):
    from utils import dream_vocabulary

    seen_fields: list[dict[str, str]] = []
    prefs_box: dict[str, object] = {'fn': lambda _uid: {}}
    monkeypatch.setattr(dream_vocabulary, 'batch_custom_terms', AsyncMock(return_value=[]))
    monkeypatch.setattr(modulate_language, 'get_user_transcription_preferences', lambda uid: prefs_box['fn'](uid))

    def handler(request: httpx.Request) -> httpx.Response:
        seen_fields.append(_multipart_fields(request))
        return httpx.Response(200, json=_velma_ok_json())

    original = modulate_batch.modulate_batch_async

    async def run(prefs_or_fn, route_language: str):
        prefs_box['fn'] = prefs_or_fn if callable(prefs_or_fn) else (lambda _uid: prefs_or_fn)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:

            async def with_mock_client(*args, **kwargs):
                kwargs['client'] = client
                return await original(*args, **kwargs)

            monkeypatch.setattr(modulate_batch, 'modulate_batch_async', with_mock_client)
            item = WorkItem('seg-1', 'owner-he', 10, 'gs://synthetic/audio/seg-1', 2.0, Priority.FRESH)
            inspected = (b'\x01\x00' * 16000 * 2, 2.0, [{'start': 0.1, 'end': 1.0}])
            return await provider_stt.transcribe_async(item, route_language, inspected, service='modulate')

    return run, seen_fields


# --- code mapping ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    'raw,expected',
    [
        ('he', 'he'),
        ('he-IL', 'he'),
        ('HE_IL', 'he'),
        ('iw', 'he'),
        ('iw-IL', 'he'),
        ('pt', 'pt'),
        ('pt-BR', 'pt'),
        ('zh-Hans', 'zh'),
        ('in', 'id'),
        ('fil', 'tl'),
        ('nb-NO', 'no'),
        ('nn', 'no'),
        ('mt', 'mt'),
        ('multi', None),
        ('auto', None),
        ('und', None),
        ('unknown', None),
        ('xx', None),
        ('japanese', None),
        ('not-a-language', None),
        ('', None),
        ('   ', None),
        (None, None),
    ],
)
def test_modulate_language_hint_mapping(raw, expected):
    assert modulate_language_hint(raw) == expected


@pytest.mark.parametrize(
    'prefs,expected',
    [
        ({'single_language_mode': True, 'language': 'he'}, 'he'),
        ({'single_language_mode': True, 'language': 'he-IL'}, 'he'),
        ({'single_language_mode': True, 'language': 'iw'}, 'he'),
        ({'single_language_mode': True, 'language': 'pt-BR'}, 'pt'),
        ({'single_language_mode': False, 'language': 'he'}, None),
        ({'language': 'he'}, None),  # missing single_language_mode
        ({'single_language_mode': True}, None),  # missing language
        ({'single_language_mode': True, 'language': 'multi'}, None),
        ({'single_language_mode': True, 'language': 'xx-unmapped'}, None),
        ({}, None),
        (None, None),
    ],
)
def test_language_hint_from_preferences(prefs, expected):
    assert modulate_language.language_hint_from_preferences(prefs) == expected


# --- request payload: modulate_batch_async --------------------------------------------------------


@pytest.mark.parametrize(
    'language,expected_field',
    [
        ('he', 'he'),
        ('he-IL', 'he'),
        ('iw', 'he'),
        ('pt-BR', 'pt'),
        ('multi', None),
        ('und', None),
        ('xx', None),
        ('japanese', None),
        (None, None),
    ],
)
def test_modulate_batch_async_request_payload_language_hint(language, expected_field):
    seen_fields: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_fields.append(_multipart_fields(request))
        return httpx.Response(200, json=_velma_ok_json())

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await modulate_batch.modulate_batch_async(
                _wav(), language=language, custom_terms=['Omi'], client=client
            )

    asyncio.run(call())
    assert len(seen_fields) == 1
    fields = seen_fields[0]
    assert fields['speaker_diarization'] == 'true'
    assert fields['config'] == '{"custom_terms": ["Omi"]}'
    if expected_field is None:
        assert 'language' not in fields
    else:
        assert fields['language'] == expected_field


# --- request payload: modulate_prerecorded_from_bytes ---------------------------------------------


@pytest.mark.parametrize(
    'language,expected_field',
    [
        ('he', 'he'),
        ('he-IL', 'he'),
        ('iw', 'he'),
        ('pt-BR', 'pt'),
        ('multi', None),
        ('und', None),
        ('xx', None),
        ('japanese', None),
        (None, None),
    ],
)
def test_modulate_prerecorded_from_bytes_request_payload_language_hint(sync_modulate_post, language, expected_field):
    pre_recorded.modulate_prerecorded_from_bytes(_wav(), return_language=True, language=language)
    assert len(sync_modulate_post) == 1
    assert sync_modulate_post[0]['speaker_diarization'] == 'true'
    if expected_field is None:
        assert 'language' not in sync_modulate_post[0]
    else:
        assert sync_modulate_post[0]['language'] == expected_field


# --- get_prerecorded_service: preserves hint without changing lane selection ----------------------


def test_get_prerecorded_service_preserves_hebrew_and_keeps_lane_selection(monkeypatch):
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
    assert pre_recorded.get_prerecorded_service('he') == (PrerecordedSTTService.MODULATE, 'he', 'velma-2')
    assert pre_recorded.get_prerecorded_service('he-IL') == (PrerecordedSTTService.MODULATE, 'he', 'velma-2')
    assert pre_recorded.get_prerecorded_service('iw') == (PrerecordedSTTService.MODULATE, 'he', 'velma-2')
    assert pre_recorded.get_prerecorded_service('multi') == (PrerecordedSTTService.MODULATE, 'multi', 'velma-2')
    assert pre_recorded.get_prerecorded_service('xx-unmapped') == (PrerecordedSTTService.MODULATE, 'multi', 'velma-2')
    # Parakeet-supported languages keep the Parakeet lane unchanged.
    assert pre_recorded.get_prerecorded_service('en') == (PrerecordedSTTService.PARAKEET, 'en', 'parakeet')
    assert pre_recorded.get_prerecorded_service('pt') == (PrerecordedSTTService.PARAKEET, 'pt', 'parakeet')
    assert pre_recorded.get_prerecorded_service('ru') == (PrerecordedSTTService.PARAKEET, 'ru', 'parakeet')


# --- batch pipeline caller (provider_stt.transcribe_async) ----------------------------------------


@pytest.mark.parametrize(
    'prefs,route_language,expected_sent',
    [
        ({'single_language_mode': True, 'language': 'he'}, 'he', 'he'),
        ({'single_language_mode': True, 'language': 'he-IL'}, 'und', 'he'),
        ({'single_language_mode': True, 'language': 'iw'}, 'multi', 'he'),
        ({'single_language_mode': True, 'language': 'pt-BR'}, 'pt', 'pt'),
        ({'single_language_mode': False, 'language': 'he'}, 'he', None),
        ({}, 'he', None),  # missing preference
        ({'single_language_mode': True, 'language': 'xx-unmapped'}, 'xx', None),
    ],
)
def test_provider_stt_transcribe_async_respects_single_language_mode(
    provider_stt_harness, prefs, route_language, expected_sent
):
    run, seen_fields = provider_stt_harness
    payload = asyncio.run(run(prefs, route_language))
    assert payload['words_provider'] == 'modulate'
    assert len(seen_fields) == 1
    if expected_sent is None:
        assert 'language' not in seen_fields[0]
    else:
        assert seen_fields[0]['language'] == expected_sent


def test_provider_stt_preference_read_failure_fails_open_to_auto_detect(monkeypatch, provider_stt_harness):
    fallbacks: list[dict] = []
    monkeypatch.setattr(modulate_language, 'record_fallback', lambda **kw: fallbacks.append(kw))
    run, seen_fields = provider_stt_harness

    def boom(_uid):
        raise RuntimeError('firestore unavailable')

    asyncio.run(run(boom, 'he'))
    assert 'language' not in seen_fields[0]
    assert len(fallbacks) == 1
    assert fallbacks[0]['component'] == 'stt_prerecorded'
    assert fallbacks[0]['outcome'] == 'degraded'


# --- quarantine recovery & speech-redrive caller (recovery_recognizers.transcribe) ----------------


@pytest.mark.parametrize(
    'prefs,binding_language,expected_sent',
    [
        ({'single_language_mode': True, 'language': 'he'}, 'he', 'he'),
        ({'single_language_mode': True, 'language': 'he-IL'}, None, 'he'),
        ({'single_language_mode': True, 'language': 'pt-BR'}, 'pt', 'pt'),
        ({'single_language_mode': False, 'language': 'he'}, 'he', None),
        ({}, 'he', None),
        ({'single_language_mode': True, 'language': 'xx-unmapped'}, 'xx', None),
    ],
)
def test_recovery_and_speech_redrive_respects_single_language_mode(
    monkeypatch, sync_modulate_post, prefs, binding_language, expected_sent
):
    monkeypatch.setattr(modulate_language, 'get_user_transcription_preferences', lambda _uid: prefs)
    monkeypatch.setattr(
        recovery_recognizers,
        'inspect_audio',
        lambda item, audio: (b'\x01\x00' * 16000 * 2, 2.0, [{'start': 0.1, 'end': 1.0}]),
    )

    item = WorkItem('seg-1', 'owner-he', 10, 'gs://synthetic/audio/seg-1', 2.0, Priority.FRESH)
    binding = ProjectionBinding(
        owner_id='owner-he',
        job_id='bp_1',
        content_id='c1',
        segment_ids=('seg-1',),
        language=binding_language,
    )
    payload = recovery_recognizers.transcribe(item, binding, _wav(), multilingual=True)
    assert payload['words']
    assert len(sync_modulate_post) == 1
    if expected_sent is None:
        assert 'language' not in sync_modulate_post[0]
    else:
        assert sync_modulate_post[0]['language'] == expected_sent


# --- voice message / PTT caller (utils.chat.transcribe_pcm_bytes -> pre_recorded) -----------------


@pytest.mark.parametrize(
    'single_language_mode,user_language,expected_sent',
    [
        (True, 'he', 'he'),
        (True, 'he-IL', 'he'),
        (False, 'he', None),
        (True, 'xx-unmapped', None),
    ],
)
def test_voice_message_pcm_carries_language_through_get_prerecorded_service(
    monkeypatch, sync_modulate_post, single_language_mode, user_language, expected_sent
):
    from utils import chat as chat_utils

    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
    monkeypatch.delenv('OMI_STT_STUB', raising=False)
    monkeypatch.setattr(chat_utils.user_db, 'get_user_language_preference', lambda _uid: user_language)
    monkeypatch.setattr(
        chat_utils.user_db,
        'get_user_transcription_preferences',
        lambda _uid: {'single_language_mode': single_language_mode},
    )
    monkeypatch.setattr(chat_utils, 'linear16_pcm_is_silent', lambda *a, **kw: False)
    monkeypatch.setattr(
        pre_recorded,
        'prerecorded_bytes_route',
        lambda audio_bytes, language, **kw: (pre_recorded.get_prerecorded_service(language), language),
    )

    text, detected = chat_utils.transcribe_pcm_bytes(b'\x01\x00' * 16000, 'owner-he', language='')
    assert text == 'Synthetic'
    assert len(sync_modulate_post) == 1
    if expected_sent is None:
        assert 'language' not in sync_modulate_post[0]
    else:
        assert sync_modulate_post[0]['language'] == expected_sent
        assert detected == expected_sent
