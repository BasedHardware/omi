"""An owner on the ``no-server-text`` list: no recogniser gets their sound, and the sound is kept."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from config import rollout_cohorts as cohorts, server_batch
from database.batch_pipeline_store import is_allowance_policy_hold
from routers import desktop_realtime, omni_relay, stt as stt_router, sync as sync_router
from routers.listen import live_words, local_preview, preview_custody
from tests.unit import test_batch_pipeline_admission as gpu, test_batch_provider_stt as vendors
from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from tests.unit.test_batch_provider_stt import world  # noqa: F401
from tests.unit.test_desktop_batch_only import host
from tests.unit.test_listen_runtime_regressions import _heartbeat_runtime
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from tests.unit.test_sync_future_recovery_admission import admission  # noqa: F401
from tests.unit.test_sync_pre_connection_gate import recording, send
from tests.unit.test_sync_receipt_clock_anchor import anchors  # noqa: F401
from utils import rollout_cohorts, stt_cap_dispatch as cap
from utils.batch_pipeline.provider_stt_admission import SttRoute
from utils.observability.reasons import VendorAttemptOutcome
from utils.observability.stt_cap_dispatch import DispatchPath, DispatchReason
from utils.stt import (
    allowance_session,
    batch_language,
    language_gate,
    modulate_batch,
    pre_recorded,
    server_text,
    server_text_send,
    soniox_batch,
)

LISTED = 'listed-owner'


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Reader:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def __call__(self):
        self.calls += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return tuple(answer)


@pytest.fixture
def listing(monkeypatch):
    """Binds a list that answers inline; returns a setter for its owners."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')

    def bind(*owners, reader=None):
        source = reader or Reader(owners)
        clock = Clock()
        listed = server_text.OwnerList(source, submit=lambda fn: fn(), clock=clock)
        monkeypatch.setattr(server_text, '_list', listed)
        return SimpleNamespace(owners=listed, reader=source, clock=clock)

    bind()
    return bind


@pytest.fixture
def own_key(monkeypatch):
    """Whether the owner brings a transcription key of their own."""
    return lambda key: monkeypatch.setattr(cap, 'get_byok_key', lambda _: key)


# --- the list ---


def test_the_list_ships_empty_and_is_runtime_membership_only():
    assert cohorts.COHORT_ENVS[cohorts.NO_SERVER_TEXT_COHORT]() == ''


def test_a_process_that_never_bound_the_list_changes_nothing(monkeypatch):
    monkeypatch.setattr(server_text, '_list', None)
    assert not server_text.refused(LISTED)
    server_text_send.require('modulate')


def test_the_rollout_runtime_binds_the_list(monkeypatch):
    bound = Mock()
    monkeypatch.setattr(server_text, 'configure', bound)
    rollout_cohorts.configure_rollout_runtime()
    bound.assert_called_once_with()


def test_an_unread_list_holds_everyone_in_production_only(listing, monkeypatch):
    listing(reader=Reader(RuntimeError('synthetic outage')))
    assert server_text.refusal('anyone') is DispatchReason.ALLOWANCE_UNAVAILABLE
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    assert server_text.refusal('anyone') is None


def test_the_last_good_answer_survives_an_outage_and_a_change_is_seen_within_a_minute(listing):
    held = listing(reader=Reader([LISTED], RuntimeError('synthetic outage'), []))
    assert server_text.refused(LISTED) and not server_text.refused('other')
    assert held.reader.calls == 1  # No read per piece.
    held.clock.now = server_text.REFRESH_SECONDS
    assert server_text.refused(LISTED) and held.reader.calls == 2
    held.clock.now += server_text.RETRY_SECONDS
    assert not server_text.refused(LISTED) and held.reader.calls == 3


def test_the_first_read_is_waited_for(monkeypatch):
    import threading

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    slow = server_text.OwnerList(lambda: (LISTED,), submit=lambda fn: threading.Timer(0.05, fn).start())
    monkeypatch.setattr(server_text, '_list', slow)
    assert server_text.refused(LISTED) and not server_text.refused('other')


# --- the shared permission ---


@pytest.mark.parametrize('path', [DispatchPath.SYNC_V2, DispatchPath.BATCH_GPU])
def test_neither_own_keys_nor_an_unlimited_plan_lifts_it(listing, own_key, monkeypatch, path):
    listing(LISTED)
    own_key('synthetic-key')
    monkeypatch.setattr(cap, 'funded_allowance', Mock(side_effect=AssertionError('funding was read')))
    assert cap.sync_admission(LISTED, 'deepgram', path=path) == (False, 'server_text_off')
    assert not cap.sync_allowed(LISTED)


# --- live ---


@pytest.fixture
def live(monkeypatch, own_key):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    own_key(None)
    monkeypatch.setattr(cap, 'record_audio', Mock())
    admission = cap.LiveAdmission(LISTED)
    admission.managed, admission.remaining, admission.reason = True, None, 'plan_unlimited'
    return admission


@pytest.mark.parametrize('provider', ['deepgram', 'soniox', 'modulate', 'parakeet'])
async def test_a_live_session_that_starts_listed_never_connects(listing, live, provider):
    listing(LISTED)
    factory = AsyncMock()
    token = cap.current_live_admission.set(live)
    try:
        socket = await cap.live_provider(provider, 0)(factory)(16000)
    finally:
        cap.current_live_admission.reset(token)
    socket.send(b'\0' * 32000)
    factory.assert_not_called()
    assert live.funded_paused and not socket.is_connection_dead


async def test_an_open_session_stops_and_starts_with_the_list(listing, live):
    raw = Mock(send=Mock(return_value=True))
    listing()
    live.send(raw, b'00', 'modulate', 16000)
    assert raw.send.call_count == 1 and not live.funded_paused
    listing(LISTED)
    live.send(raw, b'00', 'modulate', 16000)
    assert raw.send.call_count == 1 and live.funded_paused
    listing()
    live.send(raw, b'00', 'modulate', 16000)
    assert raw.send.call_count == 2


async def test_own_keys_do_not_open_a_live_session(listing, live, own_key):
    own_key('synthetic-key')
    listing(LISTED)
    raw = Mock()
    live.send(raw, b'00', 'deepgram', 16000)
    raw.send.assert_not_called()


async def test_a_session_without_an_admission_is_refused(listing):
    listing(LISTED)
    factory = AsyncMock()
    with server_text_send.sound_of(LISTED), pytest.raises(server_text_send.ServerTextOff):
        await cap.live_provider('soniox', 0)(factory)(16000)
    factory.assert_not_called()


def test_live_sound_of_a_listed_owner_does_not_join_the_queue(listing, monkeypatch):
    monkeypatch.setenv('HOSTED_PUSHER_API_URL', 'http://pusher.invalid')
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'true')
    session = host()
    assert server_batch.request_reason(session) is None
    listing('owner')
    assert server_batch.request_reason(session) == 'not_enabled'


def test_a_local_preview_session_does_not_join_the_queue(listing, monkeypatch):
    monkeypatch.setattr(local_preview, 'local_preview_batch_enabled', lambda: True)
    monkeypatch.setattr(preview_custody, 'preview_batch_custody_enabled', lambda: True)
    session = SimpleNamespace(
        request=SimpleNamespace(uid='owner', local_preview=True),
        state=SimpleNamespace(current_conversation_id='c'),
        local_preview_batch=True,
        use_custom_stt=False,
        server_batch_only=False,
    )
    receiver = SimpleNamespace(host=session, cloud_live_suppressed=True, _cloud_live_deferred_by='local_preview')
    assert preview_custody._needs_claim(receiver)
    listing('owner')
    assert not preview_custody._needs_claim(receiver)
    assert local_preview.local_preview_reason(session) == 'kill_switch'


# queue: the sound goes to the queue. paid: no check at each packet. metered: checked at each packet.
@pytest.mark.parametrize(
    'kind,listed,reconnects',
    [('queue', True, 1), ('queue', False, 0), ('paid', True, 1), ('paid', False, 0), ('metered', True, 0)]
    + [('own recogniser', True, 0), ('starting', True, 0)],
)
async def test_an_open_session_of_a_listed_owner_reconnects(listing, kind, listed, reconnects):
    listing(*([LISTED] if listed else []))
    runtime = _heartbeat_runtime(AsyncMock())
    runtime.request.uid, runtime.server_batch_only = LISTED, kind == 'queue'
    runtime.use_custom_stt = kind == 'own recogniser'
    if kind != 'starting':
        runtime.receiver = SimpleNamespace(cap_admission=object() if kind == 'metered' else None)
    runtime.state.first_audio_byte_timestamp = runtime.state.last_audio_received_time = None

    async def reconnect():
        runtime.state.active = False

    runtime.conversations = SimpleNamespace(reconnect_for_capture_policy=AsyncMock(side_effect=reconnect))
    runtime.wait = AsyncMock(return_value=True)
    await runtime._heartbeat()
    assert runtime.conversations.reconnect_for_capture_policy.await_count == reconnects


# --- uploads ---


def test_an_upload_stays_on_the_phone(admission, listing, tmp_path):
    http, _, _, staged = admission
    listing('synthetic-uid')
    answer = send(http, recording(tmp_path, 1_790_000_000))
    assert answer.status_code == 429, answer.text
    # The headers of the ordinary capacity pause: released apps keep the file and try again after it.
    assert answer.headers['X-Omi-Rate-Limit-Reason'] == 'backfill_capacity'
    assert answer.headers['Retry-After'] == '86400'
    assert answer.json()['code'] == 'backfill_capacity' and not staged


def test_an_unread_list_pauses_uploads_for_a_minute_only(admission, listing, tmp_path):
    http, _, _, staged = admission
    listing(reader=Reader(RuntimeError('synthetic outage')))
    answer = send(http, recording(tmp_path, 1_790_000_000))
    assert (answer.status_code, answer.headers['Retry-After']) == (429, '60') and not staged


# --- the queue ---


@pytest.mark.parametrize('kind', ['ordinary', 'byok', 'legacy', 'idle'])
def test_a_stored_piece_waits_whatever_would_pay_for_it(listing, monkeypatch, kind):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    store, queue, lease, reserve = gpu.setup(monkeypatch, fresh=kind != 'legacy')
    row = store.rows['jobs', 'segment']
    if kind == 'byok':
        row['policy'] = {'provider_reason': 'byok'}
    elif kind == 'idle':
        row['idle_backlog'] = {'period': '2026-10', 'releases': 1}
    elif kind == 'legacy':
        monkeypatch.setattr(gpu.admission, 'legacy_period', lambda job: '2026-10')
    listing('synthetic-owner')
    receipt = gpu.authorize(store, gpu.tokens(lease), now=1)
    assert receipt == {
        'allowed': [],
        'retry_after': {'segment': gpu.admission.allowance_hold_retry_seconds(gpu=True)},
        'held_reason': {'segment': 'server_text_off'},
    }
    reserve.assert_not_called()
    assert queue.defer('segment', lease.token, 1, 60, held_reason='server_text_off', admission_refused=True)
    row = store.rows['jobs', 'segment']
    assert is_allowance_policy_hold(row) and row['attempt'] == 0 and row['audio_uri']


def test_an_unread_list_defers_a_stored_piece_for_a_minute(listing, monkeypatch):
    store, _, lease, _ = gpu.setup(monkeypatch, fresh=True)
    listing(reader=Reader(RuntimeError('synthetic outage')))
    receipt = gpu.authorize(store, gpu.tokens(lease), now=1)
    assert receipt['allowed'] == [] and receipt['retry_after'] == {'segment': 60}


@pytest.mark.parametrize('reason', ['unsupported_language', 'byok'])
def test_a_stored_vendor_piece_waits(listing, own_key, world, monkeypatch, reason):  # noqa: F811
    _, store = world
    vendors.admit(
        monkeypatch, store, [vendors.item('p1', 10)], 'content-p', SttRoute('provider', reason, 'soniox', 'tr')
    )
    artifacts, vendor = vendors.Artifacts(), vendors.Vendor()
    own_key(None)
    listing(vendors.OWNER)
    stage = vendors.stage(store, artifacts, vendor)
    stage.allowed = vendors.provider_stt._default_allowed
    assert stage.run('p1').outcome == 'deferred'
    assert vendor.calls == 0 and vendors.job(store, 'p1')['state'] == vendors.PENDING
    listing()
    assert vendors.stage(store, artifacts, vendor, now=1e6).run('p1').reason == 'processed'


# --- the last check, right before sound leaves ---


SENDERS = {
    'deepgram url': lambda: pre_recorded.deepgram_prerecorded('https://synthetic.invalid/a.wav'),
    'deepgram': lambda: pre_recorded.deepgram_prerecorded_from_bytes(b'0' * 64),
    'modulate': lambda: pre_recorded.modulate_prerecorded_from_bytes(b'0' * 64),
    'modulate or soniox': lambda: pre_recorded.modulate_prerecorded_from_bytes_with_soniox(b'0' * 64),
    'parakeet': lambda: pre_recorded.parakeet_prerecorded_from_bytes(b'0' * 64),
    'soniox': lambda: soniox_batch.transcribe(b'0' * 64, 1.0),
    'language': lambda: batch_language.detect(b'0' * 64),
    'own language': lambda: language_gate.self_detect(b'0' * 64, surface='batch'),
    'modulate async': lambda: asyncio.run(modulate_batch.modulate_batch_async(b'0' * 64)),
    'soniox async': lambda: asyncio.run(soniox_batch.transcribe_async(b'0' * 64, 1.0)),
}


@pytest.mark.parametrize('sender', SENDERS)
def test_every_sender_refuses_before_a_request(listing, monkeypatch, sender):
    listing(LISTED)
    for name in ('MODULATE_API_KEY', 'SONIOX_API_KEY', 'DEEPGRAM_API_KEY'):
        monkeypatch.setenv(name, 'synthetic')
    monkeypatch.setenv('HOSTED_PARAKEET_API_URL', 'http://parakeet.invalid')
    sent = Mock(side_effect=AssertionError('sound left the server'))
    for client in (httpx.Client, httpx.AsyncClient):
        monkeypatch.setattr(client, 'send', sent)
    provider = {'language': 'modulate', 'own': 'parakeet'}.get(sender.split()[0], sender.split()[0])
    before = server_text_send.REFUSED.labels(provider)._value.get()
    with server_text_send.sound_of(LISTED), pytest.raises(Exception) as refusal:
        SENDERS[sender]()
    assert isinstance(refusal.value, server_text_send.ServerTextOff) or refusal.value.kind == 'admission_refused'
    assert server_text_send.REFUSED.labels(provider)._value.get() == before + 1
    sent.assert_not_called()


def test_the_owner_comes_from_the_scope_the_sound_is_in(listing, live):
    listing(LISTED)
    assert server_text_send.owner() is None
    before = server_text_send.UNNAMED.labels('modulate')._value.get()
    server_text_send.require('modulate')  # Nobody named: counted, so that it can be found and named.
    assert server_text_send.UNNAMED.labels('modulate')._value.get() == before + 1
    token = cap.current_live_admission.set(live)
    try:
        assert server_text_send.owner() == LISTED
    finally:
        cap.current_live_admission.reset(token)


async def test_an_upload_probes_its_language_under_its_owner(listing, monkeypatch):
    from utils.batch_pipeline import intake, language_probe_authorization

    listing('someone-else')
    seen = []
    monkeypatch.setattr(batch_language, 'resolve_language', lambda *a, **k: seen.append(server_text_send.owner()))
    monkeypatch.setattr(language_probe_authorization, 'ServingLanguageProbeGuard', Mock())
    memo = SimpleNamespace(reusable=AsyncMock(return_value=None), remember=AsyncMock())
    await intake._classify_unit(memo, None, SimpleNamespace(owner_id=LISTED), 'multi', b'')
    assert seen == [LISTED]


@pytest.mark.asyncio
async def test_a_queue_piece_sends_its_sound_under_its_owner(listing, monkeypatch):
    listing('someone-else')
    seen = []

    async def words(*args, **kwargs):
        seen.append(server_text_send.owner())
        raise vendors.provider_stt.VendorCallFailure('provider', 'provider_failed', VendorAttemptOutcome.LOCAL_FAILURE)

    monkeypatch.setattr(allowance_session.Operation, 'reserve_async', AsyncMock())
    monkeypatch.setattr(vendors.provider_stt, '_vendor_words', words)
    item = SimpleNamespace(owner_id=LISTED, segment_id='piece')
    with pytest.raises(vendors.provider_stt.VendorCallFailure):
        await vendors.provider_stt.transcribe_async(item, 'en', (b'\0' * 32000, 1.0, []), service='soniox')
    assert seen == [LISTED] and server_text_send.owner() is None


# --- requests that carry sound themselves ---


def test_direct_transcription_requests_are_refused(listing, monkeypatch):
    app = FastAPI()
    app.include_router(stt_router.router)
    for route in stt_router.router.routes:
        for dependency in route.dependant.dependencies:
            app.dependency_overrides[dependency.call] = lambda: LISTED
    listing(LISTED)
    answer = TestClient(app).post(
        '/v1/stt/transcribe', files={'audio': ('a.wav', b'0' * 64), 'file': ('a.wav', b'0' * 64)}
    )
    assert (answer.status_code, answer.json()['detail']) == (503, server_text.OFF_MESSAGE)


async def test_the_desktop_service_binds_the_list(monkeypatch):
    import desktop_backend

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(server_text, '_read', lambda: (LISTED,))
    for name in ('prepare_google_credentials', '_initialize_firebase_admin', 'install_month_shadow'):
        monkeypatch.setattr(desktop_backend, name, Mock())
    for name in ('start_metrics_sidecar_server', 'stop_metrics_sidecar_server'):
        monkeypatch.setattr(desktop_backend, name, Mock())
    app = desktop_backend._build_app()
    assert '/v2/realtime/session' in {getattr(route, 'path', '') for route in app.routes}
    async with desktop_backend.lifespan(app):
        answer = await desktop_realtime.mint_session(SimpleNamespace(provider='openai'), uid=LISTED)
    assert answer.status_code == 503


def test_a_check_without_a_bound_list_is_counted(monkeypatch):
    before = server_text.READS.labels('unbound')._value.get()
    server_text.refused(LISTED)
    server_text_send.require('modulate')
    assert server_text.READS.labels('unbound')._value.get() == before + 2


async def test_live_words_end_when_the_owner_is_listed(listing):
    listing(LISTED)
    websocket = SimpleNamespace(receive=AsyncMock(side_effect=AssertionError('sound was read')), close=AsyncMock())
    session = live_words.LiveWordsSession(websocket, LISTED, 'device', 'pcm16', 'en')
    session._dial = Mock()
    await session.run()
    assert websocket.close.await_args.kwargs == {'code': 1008, 'reason': 'server_text_off'}


async def test_realtime_voice_is_refused(listing):
    listing(LISTED)
    websocket = SimpleNamespace(close=AsyncMock(), accept=AsyncMock())
    await omni_relay._relay_entitled(websocket, LISTED, 'openai', {})
    assert websocket.close.await_args.kwargs['code'] == 1008
    answer = await desktop_realtime.mint_session(SimpleNamespace(), uid=LISTED)
    assert answer.status_code == 503


async def test_voice_messages_are_refused(listing, monkeypatch):
    from fastapi import HTTPException

    from routers import chat

    monkeypatch.setattr(chat, 'server_text', server_text)  # Another file may have imported chat with stubs.
    listing(LISTED)
    with pytest.raises(HTTPException) as sent:
        chat.create_voice_message_stream(files=[], uid=LISTED)
    with pytest.raises(HTTPException) as dictated:
        await chat.transcribe_voice_message(SimpleNamespace(), uid=LISTED)
    assert sent.value.status_code == dictated.value.status_code == 503
    websocket = SimpleNamespace(accept=AsyncMock(), close=AsyncMock())
    await chat.transcribe_voice_message_stream(websocket, uid=LISTED)
    assert websocket.close.await_args.kwargs['code'] == 1008
