"""The listen lifecycle loop under LISTEN_LIFECYCLE_EPOCH (SCA-6366).

``off`` and ``shadow`` read the row every iteration (the poll stays authoritative);
``on`` reads only when the epoch asks, and confirms with a fresh read before any
rollover, finalize, rotate or close.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from prometheus_client import REGISTRY

from config import listen_lifecycle_epoch as config
from config import listen_reconnect
from database.conversation_epoch import EpochObservation
from database.firestore_read_metrics import FirestoreReadSite
from models.conversation_continuity import resumable_continuation
from routers.listen.conversations import LiveConversationController

T0 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)
CID = 'conv-live'


class _Host:
    def __init__(self, rows, observations, *, iterations, timeout=120, renew=None, late=None):
        self.request = SimpleNamespace(uid='uid-1', source='omi')
        self.state = SimpleNamespace(
            current_conversation_id=CID,
            active=True,
            last_audio_received_time=None,
            finalization_reason=None,
        )
        self.conversation_creation_timeout = timeout
        self.transcripts = SimpleNamespace(flush_speaker_assignments=AsyncMock())
        self.persistence = SimpleNamespace(call=self._call)
        self.recording_session_ids_by_conversation = {CID: 'session-1'}
        self.recording_session_id = 'session-1'
        self.rows = rows  # callable(now) -> row
        self.observations = observations  # callable(iteration) -> EpochObservation
        self.renew = renew or (lambda: True)
        self.late = late or (lambda _i: None)
        self.late_reads = 0
        self.iterations = iterations
        self.iteration = 0
        self.now = T0
        self.reads: list[FirestoreReadSite] = []
        self.renews = 0

    async def _call(self, fn, *args, **kwargs):
        name = getattr(fn, '__name__', '')
        if name == 'get_conversation':
            self.reads.append(kwargs['read_site'])
            return self.rows(self.now)
        if name == 'tick':
            return self.observations(self.iteration)
        if name == 'observe':
            self.late_reads += 1
            return self.late(self.iteration)
        if name == 'renew':
            self.renews += 1
            return self.renew()
        return None

    async def wait(self, seconds):
        self.iteration += 1
        self.now += timedelta(seconds=seconds)
        if self.iteration > self.iterations:
            self.state.active = False
            return True
        return False


class _Controller(LiveConversationController):
    def __init__(self, host):
        super().__init__(host, clock=lambda: host.now)
        self.created = 0
        self.processed: list[str] = []
        self.notified: list[str] = []

    async def create_new_in_progress_conversation(self, *, rollover=False, supersede=None):
        self.created += 1
        self.host.state.active = False  # stop after the first action

    async def process_conversation(self, conversation_id):
        self.processed.append(conversation_id)
        return True

    async def _notify_recording_close(self, conversation_id):
        self.notified.append(conversation_id)


def _row(now, **extra):
    return {'id': CID, 'status': 'in_progress', 'finished_at': now - timedelta(seconds=1), **extra}


def _steady(value='n:0'):
    return lambda _i: EpochObservation(value=value)


def _sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.fixture
def mode(monkeypatch):
    def set_mode(value):
        monkeypatch.setenv(config.LISTEN_LIFECYCLE_EPOCH_ENV, value)

    return set_mode


async def test_off_polls_every_iteration(mode):
    mode('off')
    host = _Host(_row, _steady(), iterations=4)
    await _Controller(host).lifecycle_loop()
    assert host.reads == [FirestoreReadSite.LISTEN_LIFECYCLE_POLL] * 4


async def test_on_reads_at_bind_then_only_on_epoch_change_or_fallback(mode):
    mode('on')
    # A writer bumped before iteration 4.
    host = _Host(_row, lambda i: EpochObservation(value='n:0' if i < 4 else 'n:1'), iterations=12)
    await _Controller(host).lifecycle_loop()
    # bind (5 s), epoch (20 s), fallback 30 s after that read (50 s); nothing else.
    assert host.reads == [
        FirestoreReadSite.LISTEN_LIFECYCLE_EPOCH_REREAD,
        FirestoreReadSite.LISTEN_LIFECYCLE_EPOCH_REREAD,
        FirestoreReadSite.LISTEN_LIFECYCLE_FALLBACK,
    ]


async def test_on_degraded_pod_polls_every_iteration(mode):
    mode('on')
    host = _Host(_row, lambda _i: EpochObservation(value='n:0', pod_degraded=True), iterations=3)
    await _Controller(host).lifecycle_loop()
    assert host.reads == [FirestoreReadSite.LISTEN_LIFECYCLE_POLL] * 3


async def test_on_confirm_cancels_an_action_the_stale_cache_picked(mode):
    mode('on')
    # The row's finished_at keeps advancing (live speech); the cache holds the bind-time value.
    host = _Host(_row, _steady(), iterations=4, timeout=10)
    controller = _Controller(host)
    await controller.lifecycle_loop()
    # Iteration 3 (15 s): cache says quiet 11 s >= 10 s, the fresh row says 1 s: no action, no write.
    assert host.reads == [
        FirestoreReadSite.LISTEN_LIFECYCLE_EPOCH_REREAD,
        FirestoreReadSite.LISTEN_LIFECYCLE_CONFIRM,
    ]
    assert controller.processed == [] and controller.created == 0


async def test_on_confirmed_action_runs_the_existing_path(mode):
    mode('on')
    frozen = T0 - timedelta(seconds=60)
    host = _Host(lambda _now: _row(frozen), _steady(), iterations=3, timeout=10)
    controller = _Controller(host)
    await controller.lifecycle_loop()
    assert host.reads == [FirestoreReadSite.LISTEN_LIFECYCLE_EPOCH_REREAD]
    assert controller.processed == [CID] and controller.created == 1


async def test_on_external_finalize_after_bump_rolls_over(mode):
    mode('on')
    host = _Host(
        lambda now: _row(now, status='processing' if now >= T0 + timedelta(seconds=10) else 'in_progress'),
        lambda i: EpochObservation(value='n:0' if i < 2 else 'n:1'),
        iterations=4,
    )
    controller = _Controller(host)
    await controller.lifecycle_loop()
    assert host.reads == [FirestoreReadSite.LISTEN_LIFECYCLE_EPOCH_REREAD] * 2
    assert controller.notified == [CID] and controller.created == 1


def _producer_row(now, *, status='in_progress'):
    return _row(now, status=status, listen_batch_producer={'version': 1, 'token': 'tok', 'phase': 'active'})


async def test_on_renew_refusal_on_a_finalized_row_rolls_over_instead_of_1013(mode):
    mode('on')
    finalized_at = T0 + timedelta(seconds=10)
    host = _Host(
        lambda now: _producer_row(now, status='processing' if now >= finalized_at else 'in_progress'),
        _steady(),  # the finalizer's bump was lost
        iterations=8,
        renew=lambda: False,
    )
    controller = _Controller(host)
    controller._batch_producer_tokens[CID] = 'tok'
    # Renew next falls due at 30 s, on the cached row.
    controller._batch_renewed_at = T0 - timedelta(seconds=listen_reconnect.RENEW_SECONDS - 30)
    await controller.lifecycle_loop()
    assert host.renews == 1
    assert getattr(host.state, 'close_code', None) is None
    assert controller.created == 1 and controller.notified == [CID]


async def test_on_renew_refusal_on_a_live_row_still_closes_1013(mode):
    mode('on')
    host = _Host(_producer_row, _steady(), iterations=4, renew=lambda: False)
    controller = _Controller(host)
    controller._batch_producer_tokens[CID] = 'tok'
    await controller.lifecycle_loop()
    assert host.state.close_code == 1013
    assert controller.created == 0


async def test_on_takeover_seen_through_the_epoch_closes_1013(mode):
    mode('on')
    host = _Host(
        lambda now: _row(
            now,
            listen_batch_producer={
                'version': 1,
                'token': 'tok' if now < T0 + timedelta(seconds=10) else 'other',
                'phase': 'active',
            },
        ),
        lambda i: EpochObservation(value='n:0' if i < 3 else 'n:1'),
        iterations=6,
    )
    controller = _Controller(host)
    controller._batch_producer_tokens[CID] = 'tok'
    controller._batch_renewed_at = T0 + timedelta(hours=1)  # renew not due
    await controller.lifecycle_loop()
    assert host.state.close_code == 1013
    assert len(host.reads) == 2


async def test_shadow_keeps_the_poll_authoritative_and_counts_a_missed_change(mode):
    mode('shadow')
    missed = _sample('omi_listen_epoch_shadow_total', outcome='missed', field='status')
    host = _Host(
        lambda now: _row(now, status='processing' if now >= T0 + timedelta(seconds=15) else 'in_progress'),
        _steady(),  # no bump arrived: serve would have missed it
        iterations=6,
    )
    controller = _Controller(host)
    await controller.lifecycle_loop()
    assert host.reads == [FirestoreReadSite.LISTEN_LIFECYCLE_POLL] * 3
    assert controller.created == 1  # the poll acted on time
    assert _sample('omi_listen_epoch_shadow_total', outcome='missed', field='status') == missed + 1


async def test_shadow_counts_a_signalled_change(mode):
    mode('shadow')
    signalled = _sample('omi_listen_epoch_shadow_total', outcome='signalled', field='status')
    host = _Host(
        lambda now: _row(now, status='processing' if now >= T0 + timedelta(seconds=15) else 'in_progress'),
        lambda i: EpochObservation(value='n:0' if i < 3 else 'n:1'),
        iterations=6,
    )
    await _Controller(host).lifecycle_loop()
    assert _sample('omi_listen_epoch_shadow_total', outcome='signalled', field='status') == signalled + 1


async def test_shadow_bump_landing_between_epoch_and_row_reads_is_signalled_not_missed(mode):
    mode('shadow')
    missed = _sample('omi_listen_epoch_shadow_total', outcome='missed', field='status')
    signalled = _sample('omi_listen_epoch_shadow_total', outcome='signalled', field='status')
    host = _Host(
        lambda now: _row(now, status='processing' if now >= T0 + timedelta(seconds=15) else 'in_progress'),
        _steady(),  # the iteration's first observation predates the writer's bump
        iterations=6,
        late=lambda _i: EpochObservation(value='n:1'),
    )
    await _Controller(host).lifecycle_loop()
    assert host.late_reads == 1
    assert _sample('omi_listen_epoch_shadow_total', outcome='missed', field='status') == missed
    assert _sample('omi_listen_epoch_shadow_total', outcome='signalled', field='status') == signalled + 1


async def test_on_counts_a_change_only_the_fallback_caught(mode):
    mode('on')
    caught = _sample('omi_listen_epoch_shadow_total', outcome='fallback_only', field='status')
    host = _Host(
        lambda now: _row(now, status='processing' if now >= T0 + timedelta(seconds=10) else 'in_progress'),
        _steady(),  # the finalizer's bumps were lost
        iterations=8,
    )
    controller = _Controller(host)
    await controller.lifecycle_loop()
    # bind at 5 s; the 30 s backstop reads at 35 s and rolls over.
    assert host.reads == [FirestoreReadSite.LISTEN_LIFECYCLE_EPOCH_REREAD, FirestoreReadSite.LISTEN_LIFECYCLE_FALLBACK]
    assert controller.created == 1
    assert _sample('omi_listen_epoch_shadow_total', outcome='fallback_only', field='status') == caught + 1


async def test_on_counts_a_signalled_change(mode):
    mode('on')
    signalled = _sample('omi_listen_epoch_shadow_total', outcome='signalled', field='status')
    host = _Host(
        lambda now: _row(now, status='processing' if now >= T0 + timedelta(seconds=10) else 'in_progress'),
        lambda i: EpochObservation(value='n:0' if i < 2 else 'n:1'),
        iterations=4,
    )
    await _Controller(host).lifecycle_loop()
    assert _sample('omi_listen_epoch_shadow_total', outcome='signalled', field='status') == signalled + 1


def test_cached_row_keeps_photo_presence_only():
    from routers.listen import lifecycle_epoch

    state = lifecycle_epoch.bound(CID, EpochObservation(value='n:0'), T0, {'id': CID, 'photos': [{'base64': 'x' * 10}]})
    assert state.row['photos'] is True
    assert lifecycle_epoch.bound(CID, EpochObservation(value='n:0'), T0, {'id': CID}, keep_row=False).row is None


@pytest.mark.parametrize('epoch', ['off', 'on'])
async def test_windows_waits_for_first_words_across_quiet_timeouts(mode, epoch):
    mode(epoch)
    row = _row(
        T0,
        source='desktop',
        client_platform='windows',
        client_device_id='windows_device',
        started_at=T0,
        finished_at=T0,
        recorded_start=T0,
        recorded_end=T0,
        transcript_segments=[],
        audio_files=[{'duration': 0.01}],
    )
    host = _Host(lambda now: row, _steady(), iterations=0)
    host.request.source = 'desktop'
    controller = LiveConversationController(host, clock=lambda: host.now)
    controller.schedule_finalization = AsyncMock(return_value=True)
    controller.create_new_in_progress_conversation = AsyncMock()

    # Keepalives can register audio before STT returns anything. Then real audio
    # arrives just before the second deadline and its words arrive just after.
    for seconds in (125, 245):
        host.now = T0 + timedelta(seconds=seconds)
        host.state.last_audio_received_time = host.now.timestamp() - 1
        assert await controller._lifecycle_iteration(CID)
    controller.create_new_in_progress_conversation.assert_not_awaited()
    host.transcripts.flush_speaker_assignments.assert_not_awaited()

    # A different socket must still pass the ordinary reconnect deadline.
    assert not resumable_continuation(
        row, source='desktop', device_id='windows_device', arrival_at=host.now, timeout=120
    )
    end = host.now
    row.update(
        transcript_segments=[{'start': 243, 'end': 245, 'text': 'Please save this thought for tomorrow.'}],
        recorded_end=end,
        finished_at=end,
    )
    host.now = end + timedelta(seconds=35)
    assert resumable_continuation(row, source='desktop', device_id='windows_device', arrival_at=host.now, timeout=120)
    assert await controller._lifecycle_iteration(CID)
    controller.schedule_finalization.assert_not_awaited()
    host.now = end + timedelta(seconds=125)
    assert await controller._lifecycle_iteration(CID)
    controller.schedule_finalization.assert_awaited_once_with(CID)
    controller.create_new_in_progress_conversation.assert_awaited_once_with(rollover=True)


@pytest.mark.parametrize(
    'fields',
    [
        {'photos': [True]},
        {'has_content': True},
        {'client_platform': 'macos'},
        {'record_lane_owner': 'batch_live_v1', 'server_batch_only': True},
        {'discarded': True},
    ],
)
async def test_desktop_quiet_timeout_still_rolls_over(mode, fields):
    mode('off')
    row = _row(T0, source='desktop', client_platform='windows')
    row.update(fields)
    host = _Host(lambda now: row, _steady(), iterations=0)
    host.now = T0 + timedelta(seconds=125)
    controller = _Controller(host)
    assert await controller._lifecycle_iteration(CID)
    assert controller.processed == [CID] and controller.created == 1
