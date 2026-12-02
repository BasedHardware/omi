"""Slice D vendor clients and LID-under-outage, on mock transports only (no vendor is called)."""

import asyncio
from io import BytesIO
from unittest.mock import Mock
import wave

import httpx
import pytest

from config import batch_pipeline_vendor_health as health_config
from utils.batch_pipeline import provider_stt, vendor_health, vendor_route_contracts as contracts
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.observability.reasons import VendorAttemptOutcome
from utils.stt import batch_language as lid
from utils.stt import language_gate, soniox_batch, vendor_guard
from utils.stt import modulate_batch, pre_recorded


def wav(seconds=5):
    output = BytesIO()
    with wave.open(output, 'wb') as writer:
        writer.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        writer.writeframes(b'\x01\x00' * int(seconds * 16000))
    return output.getvalue()


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    from utils.stt import allowance_watch

    # Provider transport/outcome tests own no billing fixture. Keep the real
    # operation/executor path, but never cold-load subscription/Stripe policy
    # or read account state for these synthetic owners.
    monkeypatch.setattr(allowance_watch, 'entitlement', lambda *a, **kw: ('paid_or_trial', None))
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-not-a-key')
    monkeypatch.setenv('SONIOX_API_KEY', 'synthetic-not-a-key')
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'false')
    monkeypatch.delenv('BATCH_VENDOR_FAILOVER_ENABLED', raising=False)


def modulate(handler):
    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await modulate_batch.modulate_batch_async(wav(), language='ja', client=client)

    return asyncio.run(call())


UTTERANCES = {
    'text': 'synthetic fixture',
    'duration_ms': 5000,
    'utterances': [{'text': 'synthetic fixture words', 'start_ms': 500, 'duration_ms': 900, 'language': 'ja-JP'}],
}


def test_velma_batch_async_posts_once_and_parses_like_the_sync_client():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        assert request.headers['x-api-key'] == 'synthetic-not-a-key'
        return httpx.Response(200, json=UTTERANCES)

    words, language = modulate(handler)
    assert calls == ['/api/velma-2-stt-batch'] and language == 'ja'
    assert words == [{'timestamp': [0.5, 1.4], 'speaker': 'SPEAKER_00', 'text': 'synthetic fixture words'}]
    assert (words, language) == pre_recorded.modulate_batch_words(UTTERANCES, True, 'ja')


@pytest.mark.parametrize(
    'status,body,kind',
    [
        (402, 'payment required', 'credit_refusal'),
        (429, 'Insufficient credits', 'credit_refusal'),
        (401, 'unauthorized', 'error'),
        (403, 'forbidden', 'error'),
        (429, 'concurrent request limit reached', 'rate_limited'),
        (429, 'The uploaded file is too large', 'payload_too_large'),
        (413, 'too large', 'payload_too_large'),
        (500, 'internal', 'error_5xx'),
        (504, 'timeout', 'error_5xx'),
    ],
)
def test_velma_batch_async_types_every_refusal_without_retry(status, body, kind, caplog):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status, text=body)

    with caplog.at_level('WARNING', logger='utils.stt.modulate_batch'):
        with pytest.raises(modulate_batch.ModulateBatchError) as raised:
            modulate(handler)
    assert raised.value.kind == kind and raised.value.posted and raised.value.status_code == status and len(calls) == 1
    assert 'synthetic' not in str(raised.value) and str(raised.value) == 'modulate_batch_failed'
    assert f'event=modulate_batch_failure kind={kind} http_status={status}' in caplog.text
    assert body not in caplog.text


def test_velma_batch_async_403_opens_local_breaker_without_credit_refusal(monkeypatch):
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'true')
    vendor_guard.reset_vendor_guard_for_tests()
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(403, text='waf blocked')

    try:
        for _ in range(vendor_guard.BREAKER_FAILURE_THRESHOLD):
            with pytest.raises(modulate_batch.ModulateBatchError) as raised:
                modulate(handler)
            assert raised.value.kind == 'error' and raised.value.posted and raised.value.status_code == 403

        assert len(calls) == vendor_guard.BREAKER_FAILURE_THRESHOLD
        assert not vendor_guard.breaker_budget_exhausted(vendor_guard.ENDPOINT_STT)

        # Once the process-local breaker opens on 403s, follow-up calls fast-fail as breaker_open
        # without another HTTP POST and without reporting credit_refusal to the fleet health store.
        with pytest.raises(modulate_batch.ModulateBatchError) as raised:
            modulate(handler)
        assert raised.value.kind == 'breaker_open' and not raised.value.posted
        assert len(calls) == vendor_guard.BREAKER_FAILURE_THRESHOLD
    finally:
        vendor_guard.reset_vendor_guard_for_tests()


def test_velma_batch_async_enforces_exact_payload_size_boundary_before_upload(monkeypatch):
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'true')
    payload = wav(1)
    breaker_calls = []
    monkeypatch.setattr(modulate_batch, 'record_breaker_other_failure', lambda *a, **kw: breaker_calls.append(a))
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=UTTERANCES)

    async def call_with(audio):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await modulate_batch.modulate_batch_async(audio, language='ja', client=client)

    # Exact limit is admitted and posted once.
    monkeypatch.setattr(modulate_batch, 'MODULATE_BATCH_MAX_BYTES', len(payload))
    words, _ = asyncio.run(call_with(payload))
    assert len(calls) == 1 and words

    # Limit + 1 byte is rejected pre-upload without posting or touching the breaker.
    monkeypatch.setattr(modulate_batch, 'MODULATE_BATCH_MAX_BYTES', len(payload) - 1)
    with pytest.raises(modulate_batch.ModulateBatchError) as raised:
        asyncio.run(call_with(payload))
    assert raised.value.kind == 'payload_too_large'
    assert raised.value.posted is False
    assert len(calls) == 1
    assert breaker_calls == []


def test_velma_batch_async_429_too_large_releases_half_open_trial_without_tripping_breaker(monkeypatch):
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'true')
    vendor_guard.reset_vendor_guard_for_tests()
    try:
        now = [1000.0]
        monkeypatch.setattr(vendor_guard, '_clock', lambda: now[0])
        for _ in range(vendor_guard.BREAKER_FAILURE_THRESHOLD):
            vendor_guard.record_breaker_quota_error(vendor_guard.ENDPOINT_STT, budget=False)
        # Advance past the open window so the next call acquires the half-open trial.
        now[0] += vendor_guard.BREAKER_OPEN_SECONDS + 1.0

        def handler(request):
            return httpx.Response(429, text='The uploaded file is too large')

        with pytest.raises(modulate_batch.ModulateBatchError) as raised:
            modulate(handler)
        assert raised.value.kind == 'payload_too_large'
        assert raised.value.posted is True
        # Half-open trial must be released immediately so a subsequent healthy probe is allowed.
        assert vendor_guard.breaker_allows(vendor_guard.ENDPOINT_STT) is True
    finally:
        vendor_guard.reset_vendor_guard_for_tests()


@pytest.mark.parametrize(
    'handler,kind',
    [
        (lambda request: (_ for _ in ()).throw(httpx.ReadTimeout('synthetic')), 'timeout'),
        (lambda request: (_ for _ in ()).throw(httpx.ConnectError('synthetic')), 'error'),
        (lambda request: httpx.Response(200, json={'unexpected': True}), 'invalid_response'),
    ],
)
def test_velma_batch_async_types_transport_and_shape_failures(handler, kind):
    with pytest.raises(modulate_batch.ModulateBatchError) as raised:
        modulate(handler)
    assert raised.value.kind == kind


def soniox(handler, **kwargs):
    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await soniox_batch.transcribe_async(
                wav(), 5, client=client, semaphore=asyncio.Semaphore(4), failover=True, **kwargs
            )

    return asyncio.run(call())


FILE = '00000000-0000-4000-8000-000000000001'
TRANSCRIPTION = '00000000-0000-4000-8000-000000000002'


def soniox_handler(*, create_status=201, poll_status='completed', transcript=None):
    def handler(request):
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        if request.method == 'POST':
            if create_status != 201:
                return httpx.Response(create_status, text='organization_balance_exhausted')
            return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'queued'})
        if request.url.path.endswith('/transcript'):
            return httpx.Response(
                200,
                json=transcript
                or {
                    'text': 'hi',
                    'tokens': [{'text': 'hi', 'start_ms': 500, 'end_ms': 900, 'is_final': True, 'language': 'ja'}],
                },
            )
        return httpx.Response(200, json={'status': poll_status})

    return handler


def test_soniox_failover_is_admitted_by_the_prerecorded_surface_not_the_recovery_budget(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'false')
    words, language = soniox(soniox_handler(), sleep=lambda _: asyncio.sleep(0))
    assert words[0]['text'] == 'hi' and language == 'ja'
    with pytest.raises(soniox_batch.SonioxBatchError):
        soniox_batch.authorization(5)  # held recovery keeps its own opt-in budget
    with pytest.raises(soniox_batch.SonioxBatchError) as raised:
        soniox_batch.authorization(7201, failover=True)
    assert raised.value.kind == 'refused'


@pytest.mark.parametrize('status,kind', [(402, 'credit_refusal'), (429, 'rate_limited')])
def test_soniox_refusal_at_submission_is_typed_and_not_submitted(status, kind):
    with pytest.raises(soniox_batch.SonioxBatchError) as raised:
        soniox(soniox_handler(create_status=status))
    assert (raised.value.kind, raised.value.submitted) == (kind, False)


def test_soniox_5xx_at_submission_is_typed_as_paid_uncertainty():
    # request() preserves paid uncertainty on 5xx: the POST /transcriptions
    # attempt may have registered before the failure answer came back.
    with pytest.raises(soniox_batch.SonioxBatchError) as raised:
        soniox(soniox_handler(create_status=503))
    assert (raised.value.kind, raised.value.submitted) == ('error_5xx', True)


def test_soniox_failure_after_submission_counts_as_paid():
    with pytest.raises(soniox_batch.SonioxBatchError) as raised:
        soniox(soniox_handler(poll_status='error'), sleep=lambda _: asyncio.sleep(0))
    assert (raised.value.kind, raised.value.submitted) == ('error_5xx', True)


@pytest.mark.parametrize(
    'error,outcome',
    [
        (modulate_batch.ModulateBatchError('breaker_open'), VendorAttemptOutcome.RATE_LIMITED),
        (modulate_batch.ModulateBatchError('credit_refusal', posted=True), VendorAttemptOutcome.CREDIT_REFUSAL),
        (modulate_batch.ModulateBatchError('payload_too_large', posted=False), VendorAttemptOutcome.PAYLOAD_TOO_LARGE),
        (modulate_batch.ModulateBatchError('timeout', posted=True), VendorAttemptOutcome.TIMEOUT),
        (modulate_batch.ModulateBatchError('error_5xx', posted=True), VendorAttemptOutcome.ERROR_5XX),
        (modulate_batch.ModulateBatchError('invalid_response', posted=True), VendorAttemptOutcome.INVALID_RESPONSE),
    ],
)
def test_stage_transcribe_maps_typed_client_failures_onto_attempt_outcomes(monkeypatch, error, outcome):
    async def failing(*args, **kwargs):
        raise error

    monkeypatch.setattr(modulate_batch, 'modulate_batch_async', failing)
    item = WorkItem('p1', 'synthetic-owner', 10, 'gs://synthetic/audio/p1', 5.0, Priority.FRESH)
    inspected = (b'\0\0' * 16000 * 5, 5.0, [{'start': 0.5, 'end': 1.0}])
    with pytest.raises(provider_stt.VendorCallFailure) as raised:
        asyncio.run(provider_stt.transcribe_async(item, 'ja', inspected, service='modulate'))
    assert raised.value.outcome is outcome and provider_stt.attempt_outcome_for(raised.value) is outcome


def test_payload_too_large_fails_over_to_soniox_without_retrying_modulate_or_counting_as_throttling():
    assert (
        vendor_health.increments(VendorAttemptOutcome.PAYLOAD_TOO_LARGE, 1.0, health_config.Thresholds(), 60.0) is None
    )
    assert VendorAttemptOutcome.PAYLOAD_TOO_LARGE in contracts.UNBILLED_OUTCOMES
    attempt = provider_stt._settled(
        contracts.VendorAttempt(
            attempt=1,
            service='modulate',
            token='tok-1',
            privacy_generation=0,
            started_at=100.0,
            table_version='builtin',
        ),
        VendorAttemptOutcome.PAYLOAD_TOO_LARGE,
        101.0,
        3200.0,
    )
    assert attempt.audio_seconds == 0.0
    assert attempt.billable is False
    with pytest.raises(contracts.AttemptRefused):
        contracts.check_new_attempt([attempt], 'modulate')
    assert contracts.check_new_attempt([attempt], 'soniox') == 2


@pytest.mark.parametrize(
    'kind,submitted,outcome',
    [
        ('rate_limited', False, VendorAttemptOutcome.RATE_LIMITED),
        ('credit_refusal', False, VendorAttemptOutcome.CREDIT_REFUSAL),
        # Refused on a poll after the paid submission: billed, so Soniox is never submitted twice.
        ('rate_limited', True, VendorAttemptOutcome.ERROR_5XX),
        ('credit_refusal', True, VendorAttemptOutcome.ERROR_5XX),
        ('timeout', True, VendorAttemptOutcome.TIMEOUT),
        ('refused', False, VendorAttemptOutcome.LOCAL_FAILURE),
    ],
)
def test_soniox_refusals_are_unbilled_only_before_the_paid_submission(monkeypatch, kind, submitted, outcome):
    async def failing(*args, **kwargs):
        raise soniox_batch.SonioxBatchError(kind, submitted=submitted)

    monkeypatch.setattr(soniox_batch, 'transcribe_async', failing)
    item = WorkItem('p1', 'synthetic-owner', 10, 'gs://synthetic/audio/p1', 5.0, Priority.FRESH)
    inspected = (b'\0\0' * 16000 * 5, 5.0, [{'start': 0.5, 'end': 1.0}])
    with pytest.raises(provider_stt.VendorCallFailure) as raised:
        asyncio.run(provider_stt.transcribe_async(item, 'ja', inspected, service='soniox'))
    assert raised.value.outcome is outcome


@pytest.mark.parametrize('killed', [False, True])
def test_stage_transcribe_keeps_vendor_speaker_turns_unless_killed(monkeypatch, killed):
    async def words(*args, **kwargs):
        return [{'text': 'synthetic', 'timestamp': [0.5, 1.0], 'speaker': 'SPEAKER_01'}], 'ja'

    monkeypatch.setattr(modulate_batch, 'modulate_batch_async', words)
    if killed:
        monkeypatch.setenv('BATCH_VENDOR_SPEAKER_TURNS_ENABLED', 'false')
    item = WorkItem('p1', 'synthetic-owner', 10, 'gs://synthetic/audio/p1', 5.0, Priority.FRESH)
    inspected = (b'\0\0' * 16000 * 5, 5.0, [{'start': 0.5, 'end': 1.0}])
    payload = asyncio.run(provider_stt.transcribe_async(item, 'ja', inspected, service='modulate'))
    turns = [] if killed else [{'start': 0.5, 'end': 1.0, 'speaker': 'SPEAKER_01'}]
    assert payload['diarization'] == {'turns': turns} and payload['words_provider'] == 'modulate'


# --- LID survives a Modulate outage --------------------------------------------------------------


def outage(monkeypatch, outcome='breaker_open'):
    monkeypatch.setattr(
        lid, '_detect', lambda audio, **kwargs: (lid.LanguageDecision('und', 0.0, 'unavailable'), outcome)
    )
    monkeypatch.setattr(lid, 'language_gate_shadow_enabled', lambda: False)


def self_verdict(monkeypatch, language='en', p_supported=0.99, seconds=6.0):
    detect = Mock(return_value=language_gate.SelfVerdict(language, 0.99, p_supported, seconds))
    monkeypatch.setattr(language_gate, 'self_detect', lambda probe, *, surface: detect(probe, surface))
    return detect


@pytest.mark.parametrize('outcome', sorted(lid.VENDOR_OUTAGE_OUTCOMES))
def test_vendor_lid_outage_uses_the_self_gate_verdict_under_its_floor(monkeypatch, outcome):
    outage(monkeypatch, outcome)
    detect = self_verdict(monkeypatch)
    authorize = Mock(return_value=True)
    decision = lid.resolve_language('multi', wav(6), surface='batch', before_self_probe=authorize)
    assert (decision.language, decision.evidence) == ('en', 'self_lid') and decision.parakeet_safe
    authorize.assert_called_once_with()
    assert detect.call_count == 1


@pytest.mark.parametrize('outcome', ['skipped', 'no_key', 'unsupported_format'])
def test_our_own_refusals_are_not_an_outage(monkeypatch, outcome):
    outage(monkeypatch, outcome)
    detect = self_verdict(monkeypatch)
    assert lid.resolve_language('multi', wav(6), surface='batch').language == 'und'
    detect.assert_not_called()


def test_an_unsafe_or_unauthorized_self_verdict_keeps_und(monkeypatch):
    outage(monkeypatch)
    self_verdict(monkeypatch, p_supported=0.2)
    assert lid.resolve_language('multi', wav(6), surface='batch').language == 'und'
    detect = self_verdict(monkeypatch)
    denied = lid.resolve_language('multi', wav(6), surface='batch', before_self_probe=lambda: False)
    assert denied.language == 'und'
    detect.assert_not_called()


def test_failover_kill_switch_restores_vendor_only_lid(monkeypatch):
    monkeypatch.setenv('BATCH_VENDOR_FAILOVER_ENABLED', 'false')
    outage(monkeypatch)
    detect = self_verdict(monkeypatch)
    assert lid.resolve_language('multi', wav(6), surface='batch').language == 'und'
    detect.assert_not_called()


def test_declared_language_never_probes(monkeypatch):
    outage(monkeypatch)
    detect = self_verdict(monkeypatch)
    decision = lid.resolve_language('ja', wav(6), surface='batch')
    assert (decision.language, decision.evidence) == ('ja', 'declared')
    detect.assert_not_called()


@pytest.mark.parametrize(
    'flag',
    ['deleted', 'v3_audio_purge_pending', 'v3_audio_erased', 'marker', 'missing', 'timeout', 'clear'],
)
def test_dispatch_reads_source_and_target_even_inside_fresh_permit(flag, monkeypatch):
    from google.auth.credentials import AnonymousCredentials
    from google.cloud.firestore import Client
    from database.batch_provider_dispatch import check_dispatch
    from utils.batch_pipeline import vendor_admission

    client = Client(project='synthetic', credentials=AnonymousCredentials())
    work = WorkItem(
        's', 'owner', 1, 'memory', 5, Priority.FRESH, conversation_id='target', capture_source_conversation_id='source'
    )
    calls = []

    def snapshots(refs, **kwargs):
        assert len(refs) == 5
        if flag == 'timeout':
            raise TimeoutError()
        for ref in reversed(refs):
            if flag == 'missing' and ref.id == 'target':
                continue
            card = ref.parent.id == 'conversations'
            marker = flag == 'marker' and ref.parent.id == 'deleted_conversations' and ref.id == 'source'
            row = {flag: True} if card and ref.id == 'source' else {}
            yield Mock(reference=ref, exists=card or marker, to_dict=lambda: row)

    monkeypatch.setattr(client, 'get_all', snapshots)

    def post(request):
        calls.append(request.method)
        return httpx.Response(200, json=UTTERANCES)

    with vendor_admission.attempt(
        't',
        dispatch_check=lambda billable: check_dispatch(
            client, work, {'projection_binding': {'target_conversation_id': 'target', 'native_record': True}}
        ),
    ):
        if flag == 'clear':
            modulate(post)
            assert calls == ['POST']
        else:
            with pytest.raises(modulate_batch.ModulateBatchError) as error:
                modulate(post)
            assert error.value.kind == 'admission_refused' and not error.value.posted
            assert calls == []
