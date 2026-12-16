"""Synthetic native Finish. Exercise real FIFO transitions, lost grants and encrypted stream delivery."""

import base64
from datetime import datetime, timedelta, timezone
import json
import time
from unittest.mock import AsyncMock, Mock

import pytest

from database import native_finish_transcript as native, redis_db
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import direct_finish as direct, record_provider
from utils.batch_pipeline.contracts import Priority, WorkItem, WorkResult
from utils.batch_pipeline.scheduler import Scheduler
from utils.conversations.v3 import finish_stream as stream, models, policy

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)
INTENT = {'job_id': 'job', 'revision': 1}


@pytest.fixture(autouse=True)
def stage(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')


def sealed(**kwargs):
    return dict(
        {
            'v3_native_manual_stop': {**INTENT, 'finished_at': NOW},
            'finished_at': NOW,
            'finalization_job_id': 'job',
            'finalization_revision': 1,
            'record_upload_revision': 2,
            'record_sealed_at': 1,
            'record_lane_owner': 'batch_live_v1',
            'record_audio_closed': True,
            'recording': True,
            'private_cloud_sync_enabled': True,
            'data_protection_level': 'enhanced',
            'status': 'completed',
            'language': 'en',
        },
        **kwargs
    )


@pytest.mark.parametrize('language, service', [('en-US', 'none'), ('de', 'none'), ('multi', 'none'), ('ja', 'soniox')])
@pytest.mark.parametrize('socket', ['', '/private/apid'])
def test_route_uses_capability_only(monkeypatch, language, service, socket):
    monkeypatch.delenv('OMI_PRIORITY_FINISH_ENABLED', raising=False)
    monkeypatch.setenv('OMI_FINISH_SOCKET', socket)
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT', '100')
    route = record_provider.native_finish_route('owner', sealed(language=language))
    assert route.provider_service == service
    assert route.stt_route == ('parakeet' if service == 'none' else 'provider')


@pytest.mark.parametrize(
    'change',
    [
        {'v3_native_manual_stop': None},
        {'record_audio_closed': False},
        {'record_audio_partial': True},
        {'finalization_revision': 2},
        {'private_cloud_sync_enabled': False},
        {'is_locked': True},
        {'uses_custom_stt': True},
    ],
)
def test_refuses_ineligible(monkeypatch, change):
    monkeypatch.setenv('OMI_FINISH_SOCKET', '/private/apid')
    assert record_provider.native_finish_route('owner', sealed(**change)) is None


def test_no_dispatcher_preserves_gpu_admission_without_soniox_outbox(monkeypatch):
    from config.policy import BatchUnitPolicy
    from utils.batch_pipeline.contracts import ProjectionBinding

    monkeypatch.delenv('OMI_PRIORITY_FINISH_ENABLED', raising=False)
    monkeypatch.delenv('OMI_FINISH_SOCKET', raising=False)
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT', '100')
    route = record_provider.native_finish_route('owner', sealed(started_at=NOW - timedelta(minutes=1)))
    binding = ProjectionBinding(
        'owner',
        'job',
        'content',
        ('unit',),
        native_record=True,
        record_origin=True,
        language='en',
        target_conversation_id='record',
    )
    item = WorkItem('unit', 'owner', 1000, 'gs://synthetic/audio', 60, Priority.FRESH, requires_compute_admission=True)
    admitted = Mock()
    monkeypatch.setattr(record_provider, 'admit', admitted)
    record_provider.admit_record_units(
        object(),
        [item],
        binding,
        1060,
        policy=BatchUnitPolicy(batch_enabled=True),
        finish_route=route,
        provider_outbox_factory=lambda: pytest.fail('unexpected vendor job'),
    )
    assert 'enqueue' not in admitted.call_args.kwargs
    assert admitted.call_args.args[1][0].requires_compute_admission


def queued():
    store = MemoryStore()
    queue = Scheduler(store)
    store.rows['conversations', 'owner/record'] = sealed()
    for sid in ('previous', 'segment', 'next'):
        item = WorkItem(
            sid,
            'owner',
            100,
            'gs://bucket/audio',
            1,
            Priority.FRESH,
            conversation_id='record',
            privacy_generation=1,
            requires_compute_admission=True,
        )
        queue.enqueue(item, 100)
        if sid == 'segment':
            selected = item
            store.rows['jobs', sid].update(
                native_finish_identity=INTENT,
                record_sealed_at=1,
                v3_native_manual_input_revision=2,
                projection_binding={'native_record': True, 'segment_ids': [sid]},
            )
    return store, selected


def test_direct_claim_splices_only_current_seal_and_replay_cannot_spend_again():
    store, item = queued()
    take = lambda: store.run(lambda tx: direct.claim(tx, item, INTENT))
    store.rows['conversations', 'owner/record']['record_upload_revision'] = 3
    assert take() is None
    store.rows['conversations', 'owner/record']['record_upload_revision'] = 2
    token = take()
    assert token
    leased = store.rows['jobs', 'segment']
    assert leased['state'] == 'leased' and leased['token'] == token
    assert leased['lease_until'] > time.time()
    assert store.rows['jobs', 'previous']['next'] == 'next'
    assert take() is None
    result = WorkResult('segment', 'gs://bucket/result')
    queue = Scheduler(store)
    assert not queue.complete(result, token, time.time())
    store.rows['jobs', 'segment']['compute_admission_token'] = token
    assert queue.complete(result, token, time.time())
    assert queue.complete(result, token, time.time())
    assert not queue.complete(result, 'stale', time.time())
    assert store.rows['jobs', 'segment']['merge_pending']


@pytest.mark.parametrize('failure', ['denied', 'gpu'])
async def test_failure_returns_to_canonical_retry_without_vendor(monkeypatch, failure):
    store, item = queued()
    monkeypatch.setattr(direct, 'inspect_audio', lambda *a: (b'audio', 1, [{'start': 0, 'end': 1}]))
    monkeypatch.setattr(
        direct.admission, 'authorize', AsyncMock(return_value={'allowed': [] if failure == 'denied' else ['segment']})
    )
    request = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(direct, 'transcribe', request)
    if failure == 'denied':
        assert await direct.gpu(store, Mock(), item, INTENT, 'en', 'socket') == 'denied'
        request.assert_not_called()
    else:
        with pytest.raises(TimeoutError):
            await direct.gpu(store, Mock(), item, INTENT, 'en', 'socket')
    assert store.rows['jobs', 'segment']['state'] == 'retry'
    assert store.rows['jobs', 'segment']['audio_uri'] == item.audio_uri


def test_empty_gpu_response_is_not_silence_and_invalid_clocks_fail():
    spans = [{'start': 0, 'end': 1}]
    for segments in ([], [{'text': 'test', 'start': 0, 'end': 10}]):
        with pytest.raises(ValueError):
            direct.gpu_payload({'text': 'test', 'segments': segments}, 'en', 1, spans)
    payload = direct.gpu_payload({'text': 'test', 'segments': [{'text': 'test', 'start': 0, 'end': 1}]}, 'en', 1, spans)
    assert payload['words'][0]['word'] == 'test'


class Bus:
    def __init__(self):
        self.messages = []
        self.values = {}

    def set(self, k, v, **kwargs):
        if kwargs.get('nx') and k in self.values:
            return False
        self.values[k] = v
        return True

    def get(self, k):
        return self.values.get(k)

    def publish(self, channel, data):
        self.messages.append((channel, data))

    def pubsub(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    async def subscribe(self, channel):
        self.channel = channel

    async def get_message(self, **kwargs):
        while self.messages:
            channel, data = self.messages.pop(0)
            if channel == self.channel:
                return {'data': data}
        raise ConnectionError


@pytest.mark.parametrize('approved', [True, False])
async def test_only_current_preview_then_exact_committed_output(monkeypatch, approved):
    bus = Bus()
    monkeypatch.setattr(stream, '_redis', lambda: bus)
    monkeypatch.setattr(redis_db, 'get_async_redis_client', AsyncMock(return_value=bus))
    monkeypatch.setattr(stream, 'current_preview', lambda *_: approved)
    row = {
        'v3_derived': True,
        'manual_end': True,
        'home_hidden': False,
        'id': 'window',
        'tile_state': 'writing',
        policy.NATIVE_MANUAL_BINDING: {'recording_id': 'source'},
    }
    publisher = stream.Publisher('owner', row, 'lease')
    callback = models.SectionEvents(publisher)
    callback.on_llm_new_token('{"sections":[{"heading":"Test",')
    callback.on_llm_new_token('"body_markdown":"synthetic preview"}]}')
    publisher.send('settled')
    assert all('synthetic preview' not in message for _, message in bus.messages)
    final = {'sections': [{'heading': 'Test', 'body_markdown': 'canonical'}], 'title': 'Title'}
    rows = iter([row, row, row, {**row, 'tile_state': 'done', 'structured': final, 'v3_notes_written': True}])
    frames = [frame async for frame in stream.stream('owner', 'source', lambda *a, **kw: next(rows), None)]
    assert frames[:-1] == (
        ['section: ' + json.dumps({'id': 'window', 'markdown': '## Test\n\nsynthetic preview'}) + '\n\n']
        if approved
        else []
    )
    done = json.loads(base64.b64decode(frames[-1].removeprefix('done: ')))
    assert done['structured'] == final and done['conversation_id'] == 'window'
    assert bus.closed


def test_missing_outcomes_and_replays(monkeypatch):
    bus = Bus()
    monkeypatch.setenv('OMI_FINISH_STREAM', '1')
    monkeypatch.setattr(stream, '_redis', lambda: bus)
    for metric in ('TOKEN', 'VISIBLE', 'TAPS'):
        monkeypatch.setattr(stream, metric, Mock())
    for _ in range(2):
        stream.tap('owner', 'pendant', NOW)
        for token in (True, False):
            stream.observe('owner', round(NOW.timestamp() * 1000), 2499, 'native', token=token)
    stream.tap('owner', 'app', None)
    assert stream.TAPS.labels.call_count == 2
    for metric in (stream.TOKEN, stream.VISIBLE):
        metric.labels.assert_called_once_with('native', 'pendant')
        metric.labels.return_value.observe.assert_called_once_with(2.499)


async def test_authorized_gpu_result_goes_to_ordered_merge_once(monkeypatch):
    store, item = queued()
    artifacts = Mock()
    artifacts.persist_result.return_value = 'gs://bucket/result'
    monkeypatch.setattr(direct, 'inspect_audio', lambda *a: (b'audio', 1, [{'start': 0, 'end': 1}]))

    async def authorize(store, leases):
        store.rows['jobs', 'segment']['compute_admission_token'] = leases[0]['token']
        return {'allowed': ['segment']}

    monkeypatch.setattr(direct.admission, 'authorize', authorize)
    call = Mock(return_value={'words': [{'word': 'synthetic'}]})
    monkeypatch.setattr(direct, 'transcribe', call)
    assert await direct.gpu(store, artifacts, item, INTENT, 'en', 'socket') == 'complete'
    assert await direct.gpu(store, artifacts, item, INTENT, 'en', 'socket') == 'not_claimed'
    assert store.rows['jobs', 'segment']['state'] == 'result_ready'
    assert store.rows['jobs', 'segment']['merge_pending']
    assert store.rows['jobs', 'previous']['state'] == 'ready'
    call.assert_called_once()
    artifacts.persist_result.assert_called_once()


async def test_privacy_revocation_prevents_socket_dispatch(monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    store, item = queued()
    artifacts = Mock()
    monkeypatch.setattr(direct, 'inspect_audio', lambda *a: (b'audio', 1, [{'start': 0, 'end': 1}]))
    monkeypatch.setattr(direct.admission, 'authorize', AsyncMock(return_value={'allowed': ['segment']}))
    monkeypatch.setattr(direct.batch_privacy_cert, 'precall_for_item', Mock(side_effect=BatchPrivacyBlocked()))
    post = Mock()
    monkeypatch.setattr(direct.httpx.Client, 'post', post)
    with pytest.raises(BatchPrivacyBlocked):
        await direct.gpu(store, artifacts, item, INTENT, 'en', 'socket')
    post.assert_not_called()
    artifacts.persist_result.assert_not_called()
    assert store.rows['jobs', 'segment']['state'] == 'retry'


@pytest.mark.parametrize('bound', [True, False])
async def test_late_subscriber_recovers_alias_without_new_notes_or_cached_sections(monkeypatch, bound):
    bus = Bus()
    monkeypatch.setattr(stream, '_redis', lambda: bus)
    monkeypatch.setattr(redis_db, 'get_async_redis_client', AsyncMock(return_value=bus))
    row = {
        'v3_derived': True,
        'manual_end': True,
        'home_hidden': False,
        'id': 'window',
        'tile_state': 'done',
        'v3_recording_ids': ['raw', 'other'],
        'v3_notes_written': True,
        'structured': {'title': 'stored'},
    }
    if bound:
        row[policy.NATIVE_MANUAL_BINDING] = {'recording_id': 'raw'}
    publisher = stream.Publisher('owner', row, 'lease')
    assert publisher.targets == ({'window', 'raw'} if bound else {'window', 'raw', 'other'})
    publisher.first_token()
    publisher('partial')
    publisher.send('stored')
    bus.messages.clear()
    read = Mock(return_value=row)
    frames = [frame async for frame in stream.stream('owner', 'raw', read, None)]
    assert len(frames) == 1 and frames[0].startswith('done: ')
    read.assert_called_once_with('owner', 'window', allow_recording=False)
    if bound:
        row[policy.NATIVE_MANUAL_BINDING] = {'recording_id': 'other'}
    else:
        row['v3_recording_ids'] = ['other']
    assert [frame async for frame in stream.stream('owner', 'raw', read, None)] == [stream.ERROR]


async def test_only_unsupported_finish_uses_synchronous_soniox(monkeypatch):
    from utils.batch_pipeline import provider_stt
    from utils.stt import soniox_batch

    sync = Mock(return_value=([], 'ja'))
    monkeypatch.setattr(soniox_batch, 'transcribe', sync)
    monkeypatch.setattr(soniox_batch, 'transcribe_async', AsyncMock(side_effect=AssertionError()))
    assert await provider_stt._vendor_words('soniox', b'wav', 1, 'ja', synchronous=True) == ([], 'ja')
    sync.assert_called_once()
    assert sync.call_args.kwargs['retry_rate_limits'] is False


def test_delayed_soniox_rescue_commits_once_with_unit(monkeypatch):
    from config.policy import BatchUnitPolicy
    from utils.batch_pipeline.provider_stt_admission import provider_enqueue

    monkeypatch.setenv('OMI_FINISH_SOCKET', '/private/apid')
    route = record_provider.native_finish_route('owner', sealed(language='ja'))
    store = MemoryStore()
    item = WorkItem(
        'segment', 'owner', 100, 'gs://bucket/audio', 1, Priority.FRESH, conversation_id='record', privacy_generation=1
    )
    outbox = Mock()
    enqueue = provider_enqueue(route, outbox, {}, native_record=True, rescue_after=60)
    for expected in [True, False]:
        assert store.run(lambda tx: enqueue(tx, item, 120, policy=BatchUnitPolicy(batch_enabled=True))) is expected
    assert store.rows['jobs', 'segment']['direct_finish']
    outbox.enqueue.assert_called_once()
    assert outbox.enqueue.call_args.args[3] == 180


async def test_post_commit_kick_uses_drain_claim_only_after_closed_seal(monkeypatch):
    from config.record_audio import record_identity
    from utils.batch_pipeline import live, serving

    store = MemoryStore()
    _, sid = record_identity('owner', 'record')
    store.rows['jobs', sid] = {
        'owner_id': 'owner',
        'conversation_id': 'record',
        'state': 'record_pending',
        'available_at': 0,
    }
    store.rows['conversations', 'owner/record'] = sealed(record_audio_closed=False)
    monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: Mock(store=store))
    admitted = AsyncMock()
    monkeypatch.setattr(live, 'admit_recording', admitted)
    await direct.kick('owner', 'record')
    admitted.assert_not_awaited()
    assert store.rows['jobs', sid]['available_at'] == 0
    store.rows['conversations', 'owner/record'] = sealed()
    await direct.kick('owner', 'record')
    await direct.kick('owner', 'record')
    admitted.assert_awaited_once()
    assert admitted.await_args.kwargs['finish_dispatch'] is direct.dispatch
    assert store.rows['jobs', sid]['available_at'] > time.time()


@pytest.mark.parametrize('outcome', ['failed', 'done', 'declined'])
async def test_finish_terminal_after_preview(monkeypatch, outcome):
    bus = Bus()
    monkeypatch.setattr(stream, '_redis', lambda: bus)
    monkeypatch.setattr(redis_db, 'get_async_redis_client', AsyncMock(return_value=bus))
    monkeypatch.setattr(stream, 'current_preview', lambda *_: True)
    row = {
        'id': 'window',
        'v3_derived': True,
        'manual_end': True,
        'home_hidden': False,
        'v3_recording_ids': ['raw'],
        'tile_state': 'writing',
    }
    publisher = stream.Publisher('owner', row, 'lease')
    publisher('partial')
    read = Mock(side_effect=[{'recording': True}, row])
    frames = stream.stream('owner', 'raw', read, None)
    assert (await anext(frames)).startswith('section: ')
    read.side_effect = None
    read.return_value = row
    if outcome == 'declined':
        publisher.send('failed')
        bus.get_message = AsyncMock(side_effect=[await bus.get_message(), None])
    else:
        bus.get_message = AsyncMock(side_effect=[None, None])
        assert await anext(frames) == ': heartbeat\n\n'
        assert await anext(frames) == ': heartbeat\n\n'
        row.update(tile_state=outcome, v3_notes_written=True, structured={'title': 'stored'})
    terminal = await anext(frames)
    read.assert_called_with('owner', 'window', allow_recording=False)
    if outcome == 'done':
        assert terminal.startswith('done: ')
    else:
        assert terminal == stream.ERROR
    assert [frame async for frame in frames] == []
    assert bus.closed


@pytest.mark.parametrize('outcome', ['declined', 'failed', 'exception'])
def test_finish_writer_signals_unsuccessful_pass(monkeypatch, outcome):
    from utils.conversations import process_conversation as process
    from utils.conversations.v3 import service

    row = {
        'id': 'window',
        'v3_derived': True,
        'manual_end': True,
        'kind': 'conversation',
        'created_at': NOW,
        'started_at': NOW,
        'finished_at': NOW,
        'structured': {},
        'transcript_segments': [{'text': 'speech ' * 40, 'start': 0, 'end': 10, 'is_user': False}],
    }
    publisher = Mock()
    monkeypatch.setenv('OMI_FINISH_STREAM', '1')
    monkeypatch.setattr(stream, 'Publisher', Mock(return_value=publisher))
    monkeypatch.setattr(service.writers, 'begin_processing', Mock(return_value=True))
    monkeypatch.setattr(service.writers, 'settle_processing', Mock())
    monkeypatch.setattr(service.writers, 'fail_processing', Mock())
    decline = 'changed' if outcome == 'declined' else None
    monkeypatch.setattr(service.fence, 'persistence_declined', lambda: decline)
    notes = Mock(return_value=Mock(status='failed'))
    monkeypatch.setattr(process, 'process_conversation', notes)
    if outcome == 'exception':
        notes.side_effect = TimeoutError('notes timeout')
        with pytest.raises(TimeoutError, match='notes timeout'):
            service._process('owner', row, 'lease')
    else:
        service._process('owner', row, 'lease')
    publisher.send.assert_called_once_with('failed')
