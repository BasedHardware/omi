"""Request-payload and cross-path tests for Modulate (Velma-2) batch language hints."""

import asyncio
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock
import wave

import httpx
import pytest

from config.batch_pipeline_language import profile_inherited_language
from config.prerecorded_stt import PrerecordedSTTService
from config.stt_provider_policy import (
    MODULATE_SUPPORTED_LANGUAGE_HINTS,
    PARAKEET_MODEL_BY_SURFACE,
    PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL,
    STTServingSurface,
    modulate_language_hint,
)
from database import batch_pipeline_intake, users as users_db
from database.outbox import EnqueueResult
from testing.pipeline_sim.store import CustomerData, SimStore
from utils.batch_pipeline import provider_stt, provider_stt_admission, recovery_recognizers
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.provider_stt_admission import SttRoute
from utils.conversations.v3 import fast_finish
from utils.stt import allowance_watch, modulate_batch, pre_recorded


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
    monkeypatch.delenv('OMI_STT_STUB', raising=False)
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
def async_modulate_post(monkeypatch):
    from utils import dream_vocabulary

    seen_fields: list[dict[str, str]] = []
    monkeypatch.setattr(dream_vocabulary, 'batch_custom_terms', AsyncMock(return_value=[]))

    def handler(request: httpx.Request) -> httpx.Response:
        seen_fields.append(_multipart_fields(request))
        return httpx.Response(200, json=_velma_ok_json())

    original = modulate_batch.modulate_batch_async

    async def with_mock_client(*args, **kwargs):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            kwargs['client'] = client
            return await original(*args, **kwargs)

    monkeypatch.setattr(modulate_batch, 'modulate_batch_async', with_mock_client)
    return seen_fields


# --- code mapping & Parakeet-batch exclusion ------------------------------------------------------


def test_modulate_language_hints_exclude_every_parakeet_batch_language():
    parakeet_batch = PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL[PARAKEET_MODEL_BY_SURFACE[STTServingSurface.PRERECORDED]]
    assert MODULATE_SUPPORTED_LANGUAGE_HINTS.isdisjoint(parakeet_batch)
    assert {'he', 'ar', 'ja', 'ko', 'zh', 'hi', 'vi'} <= MODULATE_SUPPORTED_LANGUAGE_HINTS
    for code in parakeet_batch:
        assert modulate_language_hint(code) is None


@pytest.mark.parametrize(
    'raw,expected',
    [
        ('he', 'he'),
        ('he-IL', 'he'),
        ('HE_IL', 'he'),
        ('iw', 'he'),
        ('iw-IL', 'he'),
        ('ar', 'ar'),
        ('ja', 'ja'),
        ('ko-KR', 'ko'),
        ('zh-Hans', 'zh'),
        ('hi', 'hi'),
        ('vi', 'vi'),
        ('in', 'id'),
        ('fil', 'tl'),
        ('nb-NO', 'no'),
        ('nn', 'no'),
        # Parakeet-served languages stay on auto-detect at Velma.
        ('en', None),
        ('en-US', None),
        ('pt', None),
        ('pt-BR', None),
        ('es', None),
        ('fr', None),
        ('de', None),
        ('ru', None),
        ('pl', None),
        ('mt', None),
        # Sentinels and unmapped values omit the hint.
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


# --- request payload: modulate_batch_async --------------------------------------------------------


@pytest.mark.parametrize(
    'language,expected_field',
    [
        ('he', 'he'),
        ('he-IL', 'he'),
        ('iw', 'he'),
        ('ar', 'ar'),
        ('ja', 'ja'),
        ('en', None),
        ('pt-BR', None),
        ('es', None),
        ('mt', None),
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
        ('ar', 'ar'),
        ('ja', 'ja'),
        ('en', None),
        ('pt-BR', None),
        ('es', None),
        ('mt', None),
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


# --- get_prerecorded_service: preserves non-Parakeet hint without changing lane selection ---------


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


# --- batch pipeline (provider_stt): follows route language, never reads user preferences ----------


@pytest.mark.parametrize(
    'route_language,expected_sent',
    [
        ('he', 'he'),
        ('he-IL', 'he'),
        ('ar', 'ar'),
        ('ja', 'ja'),
        # Parakeet-served languages (including when routed to Velma under STT_GPU_FLEET_OFF) stay on auto-detect.
        ('en', None),
        ('pt-BR', None),
        ('es', None),
        ('mt', None),
        ('multi', None),
        ('und', None),
        ('xx', None),
    ],
)
def test_provider_stt_follows_route_language_and_never_reads_user_preferences(
    monkeypatch, async_modulate_post, route_language, expected_sent
):
    # provider_stt must derive the hint solely from route.language without reading user preferences.
    def fail_pref_read(_uid):
        raise AssertionError('provider_stt must not read user transcription_preferences')

    monkeypatch.setattr(users_db, 'get_user_transcription_preferences', fail_pref_read)
    item = WorkItem('seg-1', 'owner-he', 10, 'gs://synthetic/audio/seg-1', 2.0, Priority.FRESH)
    inspected = (b'\x01\x00' * 16000 * 2, 2.0, [{'start': 0.1, 'end': 1.0}])

    payload = asyncio.run(provider_stt.transcribe_async(item, route_language, inspected, service='modulate'))
    assert payload['words_provider'] == 'modulate'
    assert len(async_modulate_post) == 1
    if expected_sent is None:
        assert 'language' not in async_modulate_post[0]
    else:
        assert async_modulate_post[0]['language'] == expected_sent


# --- one rule across batch ProviderSttStage and v3 fast-finish ------------------------------------


@pytest.mark.parametrize(
    'declared_language,target_pin,expected_sent',
    [
        ('he', 'he', 'he'),
        ('ar', 'ar', 'ar'),
        ('ja', 'en', 'ja'),  # route decided 'ja' while target carried an 'en' pin: batch follows route
        ('en', 'en', None),  # Parakeet-served language gets no hint on batch or fast-finish
        ('pt', 'pt', None),
        ('es', 'es', None),
        ('multi', 'en', None),
        ('xx-unmapped', 'en', None),
    ],
)
def test_batch_stage_and_fast_finish_agree_on_modulate_hint(
    monkeypatch, async_modulate_post, sync_modulate_post, declared_language, target_pin, expected_sent
):
    # Fleet-off matches production so Parakeet-served declarations also reach Modulate on fast-finish.
    monkeypatch.setenv('STT_GPU_FLEET_OFF', 'true')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')

    class _Outbox:
        def enqueue(self, dedupe_key, owner_id, payload, available_at, *, tx=None, now):
            return EnqueueResult(dedupe_key, False, f'wake-{dedupe_key}')

    customer = CustomerData()
    customer.add_user('owner-he')
    customer.add_conversation('owner-he', 'conv-1')
    store = SimStore(customer)
    work_item = WorkItem(
        'seg-stage',
        'owner-he',
        10,
        'gs://synthetic/audio/seg-stage',
        5.0,
        Priority.FRESH,
        conversation_id='conv-1',
        privacy_generation=0,
    )
    # Intake builds binding.language from the target pin (intake.py:1389), not from route.language.
    route = SttRoute('provider', 'unsupported_language', 'modulate', declared_language)
    binding = ProjectionBinding('owner-he', 'bp_stage', 'content-stage', ('seg-stage',), language=target_pin)
    enqueue = provider_stt_admission.provider_enqueue(route, _Outbox(), {})
    outcome = batch_pipeline_intake.admit(
        store, [work_item], binding, 100.0, namespace=store.namespace, enqueue=enqueue
    )
    assert outcome['outcome'] == 'batch'

    class _Artifacts:
        def fetch_audio(self, _item):
            return _wav(5.0)

        def persist_recovery_result(self, _item, _payload, token):
            return f'gs://synthetic/results/{token}.json'

    stage = provider_stt.ProviderSttStage(
        store,
        _Artifacts(),
        allowed=lambda *_: True,
        inspect=lambda *_: (b'\x01\x00' * 16000 * 5, 5.0, [{'start': 0.5, 'end': 3.0}]),
        clock=lambda: 200.0,
    )
    unit_outcome = asyncio.run(stage.run_async('seg-stage', asyncio.to_thread))
    assert (unit_outcome.outcome, unit_outcome.reason) == ('done', 'processed')
    assert len(async_modulate_post) == 1
    batch_hint = async_modulate_post[0].get('language')

    ff_route = (pre_recorded.get_prerecorded_service(declared_language), declared_language)
    words = fast_finish._transcribe_words(b'\x01\x00' * 16000, declared_language, route=ff_route)
    assert words and words[0]['text'] == 'synthetic'
    assert len(sync_modulate_post) == 1
    fast_finish_hint = sync_modulate_post[0].get('language')

    assert batch_hint == expected_sent
    assert fast_finish_hint == expected_sent
    assert batch_hint == fast_finish_hint


# --- quarantine recovery & speech-redrive: binding built from target pin (intake.py:1389) ---------


@pytest.mark.parametrize(
    'target_language,user_language,live_sessions,expected_sent',
    [
        # Multilingual-profile user speaking Hebrew live whose conversation carries the 'en' app pin:
        # intake drops inheritance (pin_untrusted) and sets binding.language = target['language'] = 'en'.
        # After GPU refuses as unsupported_language, recovery MUST NOT send language=en onto Hebrew speech.
        ('en', 'en', [{'he': 20}, {'he': 25}], None),
        ('pt-BR', 'pt', [{'he': 20}, {'he': 25}], None),
        ('es', 'es', [], None),
        # Unsupported declarations (including multilingual-profile users) keep their Modulate hint.
        ('he', 'he', [{'he': 20}, {'he': 25}], 'he'),
        ('he', 'he', [], 'he'),
        ('ar', 'he', [], 'ar'),
        ('multi', 'he', [{'he': 20}, {'he': 25}], None),
        (None, None, [], None),
    ],
)
def test_recovery_and_speech_redrive_build_binding_from_target_and_omit_parakeet_pins(
    monkeypatch, sync_modulate_post, target_language, user_language, live_sessions, expected_sent
):
    def fail_pref_read(_uid):
        raise AssertionError('recovery_recognizers must not read user transcription_preferences')

    monkeypatch.setattr(users_db, 'get_user_transcription_preferences', fail_pref_read)
    monkeypatch.setattr(
        recovery_recognizers,
        'inspect_audio',
        lambda item, audio: (b'\x01\x00' * 16000 * 2, 2.0, [{'start': 0.1, 'end': 1.0}]),
    )

    target = {'language': target_language} if target_language is not None else {}
    user = {
        'language': user_language,
        'transcription_preferences': {'single_language_mode': False},
        'live_stt_language_sessions_v2': live_sessions,
    }
    # Mirrors intake.py:1389: binding.language = inherited or target.get('language')
    inherited = profile_inherited_language(target, user, inherit=True, keep_unsupported=False)
    binding_language = inherited or target.get('language')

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
        (True, 'en', None),  # Parakeet-served language reaching Modulate under fleet-off stays on auto-detect
        (True, 'xx-unmapped', None),
    ],
)
def test_voice_message_pcm_hints_non_parakeet_and_omits_parakeet_languages(
    monkeypatch, sync_modulate_post, single_language_mode, user_language, expected_sent
):
    from utils import chat as chat_utils

    monkeypatch.setenv('STT_GPU_FLEET_OFF', 'true')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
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

    text, _detected = chat_utils.transcribe_pcm_bytes(b'\x01\x00' * 16000, 'owner-he', language='')
    assert text == 'Synthetic'
    assert len(sync_modulate_post) == 1
    if expected_sent is None:
        assert 'language' not in sync_modulate_post[0]
    else:
        assert sync_modulate_post[0]['language'] == expected_sent
