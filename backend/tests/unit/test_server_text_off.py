"""An owner on the ``no-server-text`` list: no recogniser gets their sound, and the sound is kept."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config import rollout_cohorts as cohorts, server_batch
from database.batch_pipeline_store import is_allowance_policy_hold
from routers.listen import local_preview, preview_custody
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
from utils.observability.stt_cap_dispatch import DispatchPath, DispatchReason
from utils.stt import server_text, server_text_send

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
