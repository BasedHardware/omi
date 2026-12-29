"""Request-payload and cross-path tests for Modulate (Velma-2) opt-in batch language hints."""

import asyncio
from datetime import datetime, timezone
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock
import wave

import httpx
import pytest

from config.batch_pipeline_language import profile_inherited_language
from config.policy import RecoveryPolicy
from config.prerecorded_stt import PrerecordedSTTService
from config.stt_provider_policy import (
    MODULATE_SUPPORTED_LANGUAGES,
    PARAKEET_MODEL_BY_SURFACE,
    PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL,
    STTServingSurface,
    modulate_language_code,
    modulate_language_hint,
)
from database import batch_pipeline_intake, users as users_db
from database.outbox import EnqueueResult
from testing.pipeline_sim.store import CustomerData, SimStore
from utils import chat as chat_utils
from utils.batch_pipeline import (
    language_metrics,
    provider_stt,
    provider_stt_admission,
    recovery_recognizers,
    shadow_recovery,
)
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.provider_stt_admission import SttRoute
from utils.conversations.v3 import fast_finish
from utils.observability.fallback import bucket_component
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


def _fast_finish_row(language: str | None) -> dict:
    return {
        'recording': True,
        'v3_manual_end_requested': True,
        'status': 'completed',
        'private_cloud_sync_enabled': True,
        'data_protection_level': 'enhanced',
        'started_at': datetime(2026, 11, 24, 3, 0, tzinfo=timezone.utc),
        'language': language,
        'transcript_segments': [],
    }


def _fast_finish_units(count: int = 2, duration: float = 2.0) -> tuple[list, dict[str, bytes]]:
    origin = datetime(2026, 11, 24, 3, 0, tzinfo=timezone.utc).timestamp()
    frames = int(duration * 16000)
    pcm = b'\x01\x00' * frames
    units = []
    blobs: dict[str, bytes] = {}
    for idx in range(count):
        path = f'audio/u-{idx}.pcm'
        blobs[path] = pcm
        ref = {'bucket': 'b', 'path': path, 'generation': 1, 'start_frame': 0, 'offset_frame': 0, 'frames': frames}
        units.append((origin + idx * duration, duration, [ref]))
    return units, blobs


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
        if str(url).endswith('/velma-2-stt-batch'):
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


@pytest.fixture
def user_prefs(monkeypatch):
    """Stub the cached transcription-preferences lookup and count calls."""
    state: dict[str, object] = {'fn': lambda _uid: {'single_language_mode': False}, 'calls': []}

    def lookup(uid):
        state['calls'].append(uid)  # type: ignore[union-attr]
        return state['fn'](uid)  # type: ignore[operator]

    monkeypatch.setattr(users_db, 'get_user_transcription_preferences', lookup)

    def configure(value):
        state['calls'].clear()  # type: ignore[union-attr]
        state['fn'] = value if callable(value) else (lambda _uid: value)
        return state['calls']

    return configure


@pytest.fixture
def captured_fallbacks(monkeypatch):
    events: list[dict] = []
    monkeypatch.setattr(modulate_batch, 'record_fallback', lambda **kw: events.append(kw))
    return events


@pytest.fixture
def inspect_speech(monkeypatch):
    monkeypatch.setattr(
        recovery_recognizers,
        'inspect_audio',
        lambda item, audio: (b'\x01\x00' * 16000 * 2, 2.0, [{'start': 0.1, 'end': 1.0}]),
    )


# --- code mapping & Parakeet-batch exclusion ------------------------------------------------------


def test_admission_parakeet_model_matches_shared_prerecorded_policy():
    assert provider_stt_admission.PARAKEET_MODEL == PARAKEET_MODEL_BY_SURFACE[STTServingSurface.PRERECORDED]


def test_modulate_language_hints_exclude_every_parakeet_batch_language():
    parakeet_batch = PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL[PARAKEET_MODEL_BY_SURFACE[STTServingSurface.PRERECORDED]]
    hinted = {code for code in MODULATE_SUPPORTED_LANGUAGES if modulate_language_hint(code) is not None}
    assert hinted.isdisjoint(parakeet_batch)
    assert {'he', 'ar', 'ja', 'ko', 'zh', 'hi', 'vi'} <= hinted
    for code in parakeet_batch:
        assert modulate_language_hint(code) is None


def test_modulate_language_code_covers_parakeet_languages_too():
    assert [modulate_language_code(code) for code in ('en', 'es-MX', 'pt-BR', 'DE', 'ja')] == [
        'en',
        'es',
        'pt',
        'de',
        'ja',
    ]
    assert [modulate_language_code(code) for code in ('multi', 'xx', '', None, 7)] == [None] * 5


@pytest.mark.parametrize('failures', [0, 1, 2])
def test_a_spoken_language_reaches_every_attempt(monkeypatch, sync_modulate_post, failures):
    client = pre_recorded.httpx.Client()
    answer, left = client.post.side_effect, [failures]

    def post(url, **kwargs):
        response = answer(url, **kwargs)
        if left[0]:
            left[0] -= 1
            raise httpx.ConnectError('synthetic')
        return response

    client.post.side_effect = post
    pre_recorded.modulate_prerecorded_from_bytes(_wav(), diarize=False, spoken_language='es')
    assert [fields['language'] for fields in sync_modulate_post] == ['es'] * (failures + 1)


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
        ('zh-Hant', 'zh'),
        ('zh-HK', 'zh'),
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


# --- opt-in explicit language_hint on shared request functions ------------------------------------


@pytest.mark.parametrize(
    'language,language_hint,expected_field',
    [
        # Routing language alone NEVER triggers a hint (default language_hint=None).
        ('he', None, None),
        ('ja', None, None),
        ('ar', None, None),
        # Explicit language_hint sends only non-Parakeet verified codes.
        ('he', 'he', 'he'),
        ('he', 'he-IL', 'he'),
        ('he', 'iw', 'he'),
        ('ja', 'ja', 'ja'),
        ('en', 'en', None),
        ('pt', 'pt-BR', None),
        ('es', 'es', None),
        ('mt', 'mt', None),
        ('multi', 'multi', None),
        ('he', 'xx', None),
    ],
)
def test_modulate_batch_async_requires_explicit_language_hint(language, language_hint, expected_field):
    seen_fields: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_fields.append(_multipart_fields(request))
        return httpx.Response(200, json=_velma_ok_json())

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await modulate_batch.modulate_batch_async(
                _wav(), language=language, language_hint=language_hint, custom_terms=['Omi'], client=client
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


@pytest.mark.parametrize(
    'language,language_hint,expected_field',
    [
        ('he', None, None),
        ('ja', None, None),
        ('he', 'he', 'he'),
        ('he', 'he-IL', 'he'),
        ('he', 'iw', 'he'),
        ('ja', 'ja', 'ja'),
        ('en', 'en', None),
        ('pt', 'pt-BR', None),
        ('es', 'es', None),
        ('mt', 'mt', None),
        ('multi', 'multi', None),
        ('he', 'xx', None),
    ],
)
def test_modulate_prerecorded_from_bytes_requires_explicit_language_hint(
    sync_modulate_post, language, language_hint, expected_field
):
    pre_recorded.modulate_prerecorded_from_bytes(
        _wav(), return_language=True, language=language, language_hint=language_hint
    )
    assert len(sync_modulate_post) == 1
    assert sync_modulate_post[0]['speaker_diarization'] == 'true'
    if expected_field is None:
        assert 'language' not in sync_modulate_post[0]
    else:
        assert sync_modulate_post[0]['language'] == expected_field


def test_get_prerecorded_service_keeps_main_fallthrough_and_lane_selection(monkeypatch):
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
    assert pre_recorded.get_prerecorded_service('he') == (PrerecordedSTTService.MODULATE, 'multi', 'velma-2')
    assert pre_recorded.get_prerecorded_service('hi') == (PrerecordedSTTService.MODULATE, 'multi', 'velma-2')
    assert pre_recorded.get_prerecorded_service('multi') == (PrerecordedSTTService.MODULATE, 'multi', 'velma-2')
    assert pre_recorded.get_prerecorded_service('en') == (PrerecordedSTTService.PARAKEET, 'en', 'parakeet')
    assert pre_recorded.get_prerecorded_service('pt') == (PrerecordedSTTService.PARAKEET, 'pt', 'parakeet')
    assert pre_recorded.get_prerecorded_service('ru') == (PrerecordedSTTService.PARAKEET, 'ru', 'parakeet')


# --- ungated callers (chat voice messages / desktop PTT) must never leak a hint -------------------


@pytest.mark.parametrize('single_mode', [False, True])
@pytest.mark.parametrize('request_language', ['ja', 'he', ''])
def test_chat_and_ptt_never_send_language_hint(
    monkeypatch, sync_modulate_post, user_prefs, single_mode, request_language
):
    monkeypatch.setenv('STT_GPU_FLEET_OFF', 'true')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
    monkeypatch.setattr(chat_utils.user_db, 'get_user_language_preference', lambda _uid: 'ja')
    user_prefs({'single_language_mode': single_mode, 'language': 'ja'})
    monkeypatch.setattr(chat_utils, 'linear16_pcm_is_silent', lambda *a, **kw: False)
    monkeypatch.setattr(
        pre_recorded,
        'prerecorded_bytes_route',
        lambda audio_bytes, language, **kw: (pre_recorded.get_prerecorded_service(language), language),
    )

    text, _detected = chat_utils.transcribe_pcm_bytes(b'\x01\x00' * 16000, 'owner-ja', language=request_language)
    assert text == 'Synthetic'
    assert len(sync_modulate_post) == 1
    assert 'language' not in sync_modulate_post[0]


# --- batch pipeline (provider_stt): gated on single_language_mode + Parakeet exclusion ------------


@pytest.mark.parametrize(
    'route_language,prefs,expected_sent',
    [
        ('he', {'single_language_mode': True, 'language': 'he'}, 'he'),
        ('he-IL', {'single_language_mode': True, 'language': 'he'}, 'he'),
        ('ar', {'single_language_mode': True, 'language': 'he'}, 'ar'),
        ('ja', {'single_language_mode': True, 'language': 'ja'}, 'ja'),
        ('he', {'single_language_mode': False, 'language': 'he'}, None),
        ('ja', {'single_language_mode': False, 'language': 'ja'}, None),
        ('he', {}, None),
        ('en', {'single_language_mode': True, 'language': 'en'}, None),
        ('pt-BR', {'single_language_mode': True, 'language': 'pt'}, None),
        ('es', {'single_language_mode': True, 'language': 'es'}, None),
        ('mt', {'single_language_mode': True, 'language': 'mt'}, None),
        ('multi', {'single_language_mode': True, 'language': 'he'}, None),
        ('und', {'single_language_mode': True, 'language': 'he'}, None),
        ('xx', {'single_language_mode': True, 'language': 'he'}, None),
    ],
)
def test_provider_stt_gates_route_language_on_single_language_mode(
    async_modulate_post, user_prefs, route_language, prefs, expected_sent
):
    user_prefs(prefs)
    item = WorkItem('seg-1', 'owner-he', 10, 'gs://synthetic/audio/seg-1', 2.0, Priority.FRESH)
    inspected = (b'\x01\x00' * 16000 * 2, 2.0, [{'start': 0.1, 'end': 1.0}])

    payload = asyncio.run(provider_stt.transcribe_async(item, route_language, inspected, service='modulate'))
    assert payload['words_provider'] == 'modulate'
    assert len(async_modulate_post) == 1
    if expected_sent is None:
        assert 'language' not in async_modulate_post[0]
    else:
        assert async_modulate_post[0]['language'] == expected_sent


@pytest.mark.parametrize(
    'declared_language,single_mode,expected_sent',
    [
        ('he', True, 'he'),
        ('he', False, None),
        ('ja', False, None),
        ('ja', True, 'ja'),
        ('en', True, None),
    ],
)
def test_provider_stt_stage_roundtrips_single_language_hint(
    monkeypatch, async_modulate_post, user_prefs, declared_language, single_mode, expected_sent
):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    user_prefs({'single_language_mode': single_mode, 'language': declared_language})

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
    route = SttRoute('provider', 'unsupported_language', 'modulate', declared_language)
    binding = ProjectionBinding('owner-he', 'bp_stage', 'content-stage', ('seg-stage',), language='en')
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
    assert async_modulate_post[0].get('language') == expected_sent


# --- quarantine recovery & speech-redrive: BOTH default and multilingual branches gated -----------


@pytest.mark.parametrize('multilingual', [False, True])
@pytest.mark.parametrize(
    'target_language,user_language,single_mode,live_sessions,expected_sent',
    [
        ('en', 'en', False, [{'he': 20}, {'he': 25}], None),
        ('en', 'en', True, [], None),
        ('pt-BR', 'pt', True, [], None),
        ('es', 'es', True, [], None),
        ('he', 'he', False, [{'he': 20}, {'he': 25}], None),
        ('he', 'he', False, [], None),
        ('he', 'he', True, [], 'he'),
        ('ar', 'he', True, [], 'ar'),
        ('multi', 'multi', True, [], None),
        (None, None, True, [], None),
    ],
)
def test_recovery_both_branches_gate_on_single_language_and_omit_parakeet_pins(
    monkeypatch,
    sync_modulate_post,
    user_prefs,
    inspect_speech,
    multilingual,
    target_language,
    user_language,
    single_mode,
    live_sessions,
    expected_sent,
):
    monkeypatch.setenv('STT_GPU_FLEET_OFF', 'true')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
    monkeypatch.setenv('BATCH_LANGUAGE_GUARD_ENABLED', 'false')
    user_prefs({'single_language_mode': single_mode, 'language': user_language or ''})

    target = {'language': target_language} if target_language is not None else {}
    user = {
        'language': user_language,
        'transcription_preferences': {'single_language_mode': single_mode},
        'live_stt_language_sessions_v2': live_sessions,
    }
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
    payload = recovery_recognizers.transcribe(item, binding, _wav(), multilingual=multilingual)
    assert payload['words']
    assert len(sync_modulate_post) == 1
    assert sync_modulate_post[0].get('language') == expected_sent


# --- v3 fast-finish: real _chunked_segments & _serial_segments wiring, once-per-pass prefs --------


@pytest.mark.parametrize(
    'language,single_mode,expected_sent,expected_pref_reads',
    [
        ('he', True, 'he', 1),
        ('he', False, None, 1),
        ('ja', False, None, 1),
        ('en', True, None, 0),  # Parakeet-served code skips prefs read even when routed to Modulate
    ],
)
def test_fast_finish_chunked_segments_decides_hint_once_per_pass(
    monkeypatch, sync_modulate_post, user_prefs, language, single_mode, expected_sent, expected_pref_reads
):
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH_CHUNKED', 'true')
    monkeypatch.setenv('STT_GPU_FLEET_OFF', 'true')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
    monkeypatch.setenv('BATCH_LANGUAGE_GUARD_ENABLED', 'false')
    calls = user_prefs({'single_language_mode': single_mode, 'language': language})
    # Two units -> plan() creates 2 chunks, proving the prefs read runs once per pass, not per chunk.
    units, blobs = _fast_finish_units(count=2, duration=2.0)
    written: list = []
    outcome = fast_finish.run(
        'owner-he',
        'conv-ff',
        _fast_finish_row(language),
        units,
        lambda ref: blobs[ref['path']],
        write=lambda uid, cid, segs: written.append(segs) or True,
        authorize=lambda *_a: True,
        privacy=lambda: True,
    )
    assert outcome == 'written'
    assert len(sync_modulate_post) == 2
    assert [post.get('language') for post in sync_modulate_post] == [expected_sent, expected_sent]
    assert len(calls) == expected_pref_reads


@pytest.mark.parametrize(
    'language,single_mode,expected_sent,expected_pref_reads',
    [
        ('he', True, 'he', 1),
        ('he', False, None, 1),
        ('ja', False, None, 1),
        ('en', True, None, 0),
    ],
)
def test_fast_finish_serial_segments_decides_hint_once_per_pass_and_records_route(
    monkeypatch, sync_modulate_post, user_prefs, language, single_mode, expected_sent, expected_pref_reads
):
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH_CHUNKED', 'false')
    monkeypatch.setenv('STT_GPU_FLEET_OFF', 'true')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')
    monkeypatch.setenv('BATCH_LANGUAGE_GUARD_ENABLED', 'true')
    calls = user_prefs({'single_language_mode': single_mode, 'language': language})
    routes_recorded: list[tuple] = []
    monkeypatch.setattr(language_metrics, 'record_route', lambda *args: routes_recorded.append(args))

    units, blobs = _fast_finish_units(count=2, duration=2.0)
    written: list = []
    outcome = fast_finish.run(
        'owner-he',
        'conv-ff-serial',
        _fast_finish_row(language),
        units,
        lambda ref: blobs[ref['path']],
        write=lambda uid, cid, segs: written.append(segs) or True,
        authorize=lambda *_a: True,
        privacy=lambda: True,
    )
    assert outcome == 'written'
    assert len(sync_modulate_post) == 2
    assert [post.get('language') for post in sync_modulate_post] == [expected_sent, expected_sent]
    assert len(calls) == expected_pref_reads
    assert len(routes_recorded) == 2


def test_fast_finish_skips_prefs_read_when_selected_service_is_not_modulate(user_prefs):
    calls = user_prefs({'single_language_mode': True, 'language': 'he'})
    assert fast_finish._pass_language_hint('owner-he', 'he', None, PrerecordedSTTService.PARAKEET) is None
    assert len(calls) == 0
    assert fast_finish._pass_language_hint('owner-he', 'he', None, PrerecordedSTTService.MODULATE) == 'he'
    assert len(calls) == 1


@pytest.mark.parametrize('guarded', [False, True])
def test_shadow_recovery_real_transcribe_handles_missing_owner_id_and_omits_hint(
    monkeypatch, sync_modulate_post, user_prefs, inspect_speech, guarded
):
    monkeypatch.setenv('BATCH_PIPELINE_SHADOW_PERCENT', '100')
    monkeypatch.setattr(shadow_recovery, 'run_shadow_projection', lambda *_a, **_kw: {'status': 'planned'})
    calls = user_prefs({'single_language_mode': True, 'language': 'he'})

    item = WorkItem('seg-shadow', 'owner-he', 10, 'gs://synthetic/audio/seg-shadow', 2.0, Priority.FRESH)
    job = {
        'item': item.to_dict(),
        'language': 'he',
        'recovery_policy': RecoveryPolicy().to_dict(),
        **({'failure': {'stage': 'language_guard', 'reason': 'unsupported_language'}} if guarded else {}),
    }

    class _Repo:
        store = None

        def start_recovery(self, _segment):
            return job

        def paid(self, _segment, _provider):
            return True

        def finish(self, *_a, **_kw):
            pass

    class _Artifacts:
        def fetch_audio(self, _item):
            return _wav()

    outcome = shadow_recovery.recover(
        _Repo(),
        _Artifacts(),
        'seg-shadow',
        inspect=lambda _item, _audio: (b'\x01\x00' * 16000 * 2, 2.0, [{'start': 0.1, 'end': 1.0}]),
    )
    assert outcome == 'recovered'
    assert len(sync_modulate_post) == 1
    assert 'language' not in sync_modulate_post[0]
    assert len(calls) == 0


# --- fail-open on preference read error & deterministic timeout (no tiny real-clock sleeps) -------


@pytest.mark.parametrize(
    'exc_factory,expected_reason',
    [
        (lambda: RuntimeError('firestore unavailable'), 'unavailable'),
        (lambda: TimeoutError('prefs lookup timed out'), 'timeout'),
    ],
)
def test_prefs_read_error_and_timeout_fail_open_with_allowed_fallback_components(
    monkeypatch,
    async_modulate_post,
    sync_modulate_post,
    user_prefs,
    inspect_speech,
    captured_fallbacks,
    exc_factory,
    expected_reason,
):
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH_CHUNKED', 'false')
    monkeypatch.setenv('STT_GPU_FLEET_OFF', 'true')
    monkeypatch.setenv('STT_PRERECORDED_MODEL', 'parakeet,modulate-velma-2')

    def fail(_uid):
        raise exc_factory()

    user_prefs(fail)
    item = WorkItem('seg-err', 'owner-he', 10, 'gs://synthetic/audio/seg-err', 2.0, Priority.FRESH)
    inspected = (b'\x01\x00' * 16000 * 2, 2.0, [{'start': 0.1, 'end': 1.0}])

    # 1. Batch provider_stt
    asyncio.run(provider_stt.transcribe_async(item, 'he', inspected, service='modulate'))
    assert len(async_modulate_post) == 1 and 'language' not in async_modulate_post[0]

    # 2. Recovery default & multilingual branches
    binding = ProjectionBinding('owner-he', 'bp_1', 'c1', ('seg-err',), language='he')
    recovery_recognizers.transcribe(item, binding, _wav(), multilingual=False)
    recovery_recognizers.transcribe(item, binding, _wav(), multilingual=True)

    # 3. v3 fast-finish
    units, blobs = _fast_finish_units(count=1, duration=2.0)
    outcome = fast_finish.run(
        'owner-he',
        'conv-ff-err',
        _fast_finish_row('he'),
        units,
        lambda ref: blobs[ref['path']],
        write=lambda *_a: True,
        authorize=lambda *_a: True,
        privacy=lambda: True,
    )
    assert outcome == 'written'
    assert len(sync_modulate_post) == 3 and all('language' not in post for post in sync_modulate_post)

    assert [
        (bucket_component(e['component']), e['from_mode'], e['to_mode'], e['reason'], e['outcome'])
        for e in captured_fallbacks
    ] == [
        ('stt_prerecorded', 'language_hint', 'auto_detect', expected_reason, 'degraded'),
        ('stt_prerecorded', 'language_hint', 'auto_detect', expected_reason, 'degraded'),
        ('stt_prerecorded', 'language_hint', 'auto_detect', expected_reason, 'degraded'),
        ('conversations_v3', 'language_hint', 'auto_detect', expected_reason, 'degraded'),
    ]
