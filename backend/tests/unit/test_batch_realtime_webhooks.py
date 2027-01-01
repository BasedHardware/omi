"""Batch-arrival realtime webhook and app dispatch (SCA-3363). Synthetic owner and rows only."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from database import batch_realtime_webhook_claims as claims
from database.batch_pipeline_projection import ProjectionReplay
from utils.batch_pipeline import projection
from utils.batch_pipeline import realtime_webhooks as rw
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.capture import batch_coverage
from utils.conversations.v3 import triggers

NOW = 1_700_000_120.0


def _segments():
    return [{'id': 'seg-1', 'text': 'Synthetic batch words', 'speaker_id': 0, 'is_user': False, 'start': 0.0}]


def _call(*, binding=None, part=None, conversation=None, segments=None, job=None, entry=None, receipt=None, **kw):
    binding = binding or SimpleNamespace(
        owner_id='owner', is_locked=False, record_origin=False, client_platform='ios', source='omi'
    )
    part = part or SimpleNamespace(capture_at=NOW - 60.0, duration_seconds=30.0)
    conversation = {'id': 'conv-1'} if conversation is None else conversation
    assigned = (conversation, False, _segments() if segments is None else segments)
    receipt = {'conversation_id': 'conv-1'} if receipt is None else receipt
    return rw.dispatch_batch_realtime_webhooks(
        binding, 'unit-1', 0, part, assigned, receipt, job or {}, entry or {}, kw.pop('now', NOW), **kw
    )


def _binding(**overrides):
    values = dict(owner_id='owner', is_locked=False, record_origin=False, client_platform='ios', source='omi')
    return SimpleNamespace(**{**values, **overrides})


def _inline():
    results = []

    def submit(factory):
        results.append(asyncio.run(factory()))
        return True

    return submit, results


@pytest.fixture
def sinks(monkeypatch, source_documents):
    from database import conversations

    monkeypatch.setattr(
        conversations, 'get_conversation', lambda uid, cid, **kw: {'id': cid, 'transcript_segments': _segments()}
    )
    monkeypatch.setattr('utils.conversations.media_disclosure.deleted_ids', lambda *a, **kw: set())
    webhook, apps = AsyncMock(), AsyncMock()
    monkeypatch.setattr(rw, 'realtime_transcript_webhook', webhook)
    monkeypatch.setattr(rw, 'trigger_realtime_integrations', apps)
    monkeypatch.setattr(rw, 'try_claim_batch_realtime_webhook_delivery', lambda sid, idx: True)
    return webhook, apps


def _dev_webhook(monkeypatch, url='https://example.invalid/rt'):
    monkeypatch.setattr(rw, 'user_webhook_status_db', lambda uid, kind: True)
    monkeypatch.setattr(rw, 'get_user_webhook_db', lambda uid, kind: url)
    monkeypatch.setattr(rw, 'get_enabled_apps', lambda uid: [])


def test_no_consumer_costs_two_redis_reads_and_no_app_catalog(monkeypatch):
    monkeypatch.setattr(rw, 'user_webhook_status_db', lambda uid, kind: None)
    monkeypatch.setattr(rw, 'get_enabled_apps', lambda uid: [])
    url, catalog, submit = MagicMock(), MagicMock(), MagicMock(return_value=True)
    monkeypatch.setattr(rw, 'get_user_webhook_db', url)
    monkeypatch.setattr(rw, 'get_available_apps', catalog)
    assert _call(submit_fn=submit) == 'skipped_no_consumer'
    url.assert_not_called()
    catalog.assert_not_called()
    submit.assert_not_called()


def test_toggled_webhook_without_url_is_no_consumer(monkeypatch):
    _dev_webhook(monkeypatch, url='')
    submit = MagicMock(return_value=True)
    assert _call(submit_fn=submit) == 'skipped_no_consumer'
    submit.assert_not_called()


def test_dev_webhook_receives_committed_segments(monkeypatch, sinks):
    webhook, apps = sinks
    _dev_webhook(monkeypatch)
    submit, results = _inline()
    assert _call(submit_fn=submit) == 'queued'
    assert results == ['dispatched']
    args, kwargs = webhook.await_args
    assert args[0] == 'owner' and args[1][0]['text'] == 'Synthetic batch words'
    assert kwargs['client_kind'] == 'mobile_ios'
    apps.assert_not_awaited()


def test_realtime_app_receives_segments_and_claim_dedupes(monkeypatch, sinks):
    webhook, apps = sinks
    monkeypatch.setattr(rw, 'user_webhook_status_db', lambda uid, kind: False)
    monkeypatch.setattr(rw, 'get_enabled_apps', lambda uid: ['app-1'])
    app = SimpleNamespace(
        enabled=True,
        triggers_realtime=lambda: True,
        external_integration=SimpleNamespace(webhook_url='https://x.invalid'),
    )
    monkeypatch.setattr(rw, 'get_available_apps', lambda uid, enabled_only=False: [app])
    claimed = iter([True, False])
    monkeypatch.setattr(rw, 'try_claim_batch_realtime_webhook_delivery', lambda sid, idx: next(claimed))
    submit, results = _inline()
    assert _call(submit_fn=submit) == 'queued'
    assert _call(submit_fn=submit) == 'queued'
    assert results == ['dispatched', 'skipped_dedupe']
    args, kwargs = apps.await_args
    assert args[0] == 'owner' and args[2] == 'conv-1'
    assert kwargs == {'source': 'omi', 'client_kind': 'mobile_ios'}
    webhook.assert_not_awaited()


def test_enabled_apps_without_a_realtime_trigger_claim_nothing(monkeypatch, sinks):
    monkeypatch.setattr(rw, 'user_webhook_status_db', lambda uid, kind: False)
    monkeypatch.setattr(rw, 'get_enabled_apps', lambda uid: ['summary-app'])
    app = SimpleNamespace(
        enabled=True, triggers_realtime=lambda: False, external_integration=SimpleNamespace(webhook_url='https://x')
    )
    monkeypatch.setattr(rw, 'get_available_apps', lambda uid, enabled_only=False: [app])
    claim = MagicMock(return_value=True)
    monkeypatch.setattr(rw, 'try_claim_batch_realtime_webhook_delivery', claim)
    submit, results = _inline()
    assert _call(submit_fn=submit) == 'queued'
    assert results == ['skipped_no_consumer']
    claim.assert_not_called()


@pytest.mark.parametrize(
    'job, conversation, expected',
    [
        ({}, {'id': 'conv-1'}, 'skipped_live_covered'),
        ({'server_batch_only': True}, {'id': 'conv-1'}, 'queued'),
        ({}, {'id': 'conv-1', 'server_batch_only': True}, 'queued'),
        ({}, {'id': 'conv-1', 'external_data': {'server_batch_only': True}}, 'queued'),
    ],
)
def test_record_origin_dispatches_only_without_a_live_stream(monkeypatch, sinks, job, conversation, expected):
    _dev_webhook(monkeypatch)
    submit, _ = _inline()
    assert _call(binding=_binding(record_origin=True), job=job, conversation=conversation, submit_fn=submit) == expected


@pytest.mark.parametrize(
    'env, kwargs, expected',
    [
        ({'BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED': 'false'}, {}, 'skipped_disabled'),
        ({}, {'segments': []}, 'skipped_empty'),
        ({}, {'binding': _binding(is_locked=True)}, 'skipped_locked'),
        ({}, {'conversation': {'id': 'conv-1', 'is_locked': True}}, 'skipped_locked'),
        ({}, {'entry': {'projection_redriven_at': 1234.0}}, 'skipped_redrive'),
        ({}, {'receipt': {'silent_redrive': True}}, 'skipped_redrive'),
        ({}, {'part': SimpleNamespace(capture_at=NOW - 9000.0, duration_seconds=30.0)}, 'skipped_stale'),
    ],
)
def test_ineligible_parts_never_submit(monkeypatch, env, kwargs, expected):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    submit = MagicMock(return_value=True)
    assert _call(submit_fn=submit, **kwargs) == expected
    submit.assert_not_called()


@pytest.mark.parametrize('raw', ['false', 'off', '0', 'no', ' FALSE '])
def test_kill_switch_values_disable(monkeypatch, raw):
    monkeypatch.setenv('BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED', raw)
    assert rw.batch_realtime_webhook_dispatch_enabled() is False


def test_kill_switch_defaults_on(monkeypatch):
    monkeypatch.delenv('BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED', raising=False)
    assert rw.batch_realtime_webhook_dispatch_enabled() is True


def test_full_dispatcher_drops(monkeypatch):
    _dev_webhook(monkeypatch)
    assert _call(submit_fn=lambda _: False) == 'dropped_full'


def test_errors_never_escape_into_projection(monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError('synthetic')

    monkeypatch.setattr(rw, 'user_webhook_status_db', boom)
    assert _call() == 'error'


def test_dispatcher_caps_in_flight_and_releases_slots():
    dispatcher = rw._Dispatcher(max_in_flight=1)
    done = threading.Event()

    async def slow():
        await asyncio.sleep(0.05)
        done.set()

    try:
        assert dispatcher.submit(slow)
        assert not dispatcher.submit(slow)  # cap reached while the first is in flight
        assert done.wait(timeout=5)
        deadline = time.monotonic() + 5
        while dispatcher._in_flight and time.monotonic() < deadline:
            time.sleep(0.01)
        assert dispatcher._in_flight == 0
        assert dispatcher.submit(slow)
    finally:
        asyncio.run(dispatcher.drain(timeout=5))
        dispatcher.shutdown()


def test_claim_fails_closed_on_redis_error(monkeypatch):
    redis = Mock()
    redis.set.side_effect = ConnectionError('synthetic')
    monkeypatch.setattr(claims.redis_db, 'r', redis)
    assert claims.try_claim_batch_realtime_webhook_delivery('unit-1', 0) is False
    redis.set.side_effect = None
    redis.set.return_value = True
    assert claims.try_claim_batch_realtime_webhook_delivery('unit-1', 0) is True
    assert redis.set.call_args.kwargs == {'nx': True, 'ex': claims.CLAIM_TTL_SECONDS}


# --- App shutdown drain ------------------------------------------------------------------------


@pytest.fixture
def dispatcher(monkeypatch):
    fresh = rw._Dispatcher()
    monkeypatch.setattr(rw, '_dispatcher', fresh)
    yield fresh
    fresh.shutdown()


def _outcomes(outcome):
    return rw.OMI_BATCH_REALTIME_WEBHOOK_DISPATCH_TOTAL.labels(outcome=outcome)._value.get()


def _part_in_flight(monkeypatch):
    """Queue one dev-webhook part whose app lookup holds a db_executor worker until released."""
    _dev_webhook(monkeypatch)
    monkeypatch.setattr(rw, 'get_enabled_apps', lambda uid: ['synthetic-app'])
    entered, release = threading.Event(), threading.Event()

    def lookup(uid):
        entered.set()
        assert release.wait(timeout=5)
        return False

    monkeypatch.setattr(rw, '_has_realtime_app', lookup)
    pool = ThreadPoolExecutor(max_workers=2)
    monkeypatch.setattr(rw, 'db_executor', pool)
    assert _call() == 'queued'
    assert entered.wait(timeout=5)
    return pool, release


def test_executor_shutdown_under_an_in_flight_part_loses_it(monkeypatch, sinks, dispatcher, caplog):
    # Prod failure: interpreter exit shut the shared pools while the dispatcher loop still ran.
    pool, release = _part_in_flight(monkeypatch)
    pool.shutdown(wait=False)
    release.set()
    asyncio.run(dispatcher.drain(timeout=5))
    sinks[0].assert_not_awaited()
    assert 'batch realtime webhook task failed type=RuntimeError' in caplog.text


def test_drain_delivers_in_flight_parts_before_executors_shut_down(monkeypatch, sinks, dispatcher):
    pool, release = _part_in_flight(monkeypatch)
    timer = threading.Timer(0.1, release.set)
    timer.start()
    try:
        assert asyncio.run(rw.drain_batch_realtime_webhooks(timeout=5)) == 0
        sinks[0].assert_awaited_once()
    finally:
        timer.join(timeout=5)
        pool.shutdown(wait=True)  # what interpreter exit then does to the shared executors


def test_parts_after_shutdown_began_are_dropped_not_raised(monkeypatch, sinks, dispatcher):
    _dev_webhook(monkeypatch)
    before = _outcomes('dropped_shutdown')
    assert asyncio.run(rw.drain_batch_realtime_webhooks(timeout=1)) == 0
    assert _call() == 'dropped_shutdown'
    assert _outcomes('dropped_shutdown') == before + 1
    assert dispatcher._loop is None and dispatcher._in_flight == 0  # no loop restarted for it
    sinks[0].assert_not_awaited()


def test_drain_is_bounded_and_cancels_a_stuck_part(monkeypatch, sinks, dispatcher):
    _dev_webhook(monkeypatch)
    started, cancelled = threading.Event(), threading.Event()

    async def hang(*args, **kwargs):
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(rw, 'realtime_transcript_webhook', hang)
    assert _call() == 'queued'
    assert started.wait(timeout=5)
    began = time.monotonic()
    assert asyncio.run(rw.drain_batch_realtime_webhooks(timeout=0.5)) == 1
    assert time.monotonic() - began < 2
    assert cancelled.is_set() and dispatcher._in_flight == 0


def test_app_shutdown_drains_after_serving_stops_and_before_clients_close():
    source = (Path(rw.__file__).resolve().parents[2] / 'main.py').read_text()
    handler = source[source.index('async def shutdown_event') :]
    calls = ('await stop_serving(', 'await drain_batch_realtime_webhooks()', 'await close_all_clients()')
    positions = [handler.index(call) for call in calls]
    assert positions == sorted(positions)


# --- Projector.assign_parts integration -------------------------------------------------------


def _project(monkeypatch, *, replay=False):
    binding = ProjectionBinding('synthetic-owner', 'job', 'content', ('segment',))
    item = WorkItem('segment', binding.owner_id, 0, 'gs://synthetic/audio', 1, Priority.DEEP)
    payload = {
        'words': [{'word': 'Fixture.', 'timestamp': [0, 1]}],
        'audio_seconds': 1,
        'speech_seconds': 1,
        'diarization': {'turns': []},
    }
    projector = projection.Projector(Mock(), Mock(return_value=payload))
    projector.store = Mock()
    projector.store.session.return_value.persist.return_value = {'state': 'persisted', 'conversation_id': 'row'}
    if replay:
        projector.store.check.side_effect = ProjectionReplay({'state': 'persisted', 'conversation_id': 'row'})
    incoming = {
        'id': 'row',
        'source': 'omi',
        'data_protection_level': 'standard',
        'structured': {'title': 'synthetic'},
        'transcript_segments': [{'text': 'Synthetic speech.', 'speaker_id_scope': 'sync:fixture'}],
        'started_at': Mock(timestamp=lambda: 0),
        'finished_at': Mock(timestamp=lambda: 1),
    }
    monkeypatch.setattr(projection, 'build_incoming', lambda *a, **kw: incoming)
    monkeypatch.setattr(projection.conversations_db, 'get_closest_conversation_to_timestamps', lambda *a: None)
    monkeypatch.setattr(triggers, 'conversations_v3_enabled', lambda uid: False)
    survivors = [{'id': 's1', 'text': 'Synthetic speech.'}]
    order = []

    def assign(uid, row, **kwargs):
        stored = dict(row)
        kwargs['after_assign'](Mock(), (stored, True, survivors))
        order.append('commit')
        return stored, True, survivors

    monkeypatch.setattr(projection.conversations_db, 'assign_sync_conversation', assign)
    monkeypatch.setattr(batch_coverage, 'record_projection', Mock())
    dispatch = Mock(side_effect=lambda *a, **kw: order.append('dispatch'))
    monkeypatch.setattr(projection, 'dispatch_batch_realtime_webhooks', dispatch)
    projector.finish_part = lambda *a, **kw: order.append('finish')
    projector.assign_parts(item, {'result': {'result_uri': 'fixture'}}, binding)
    return dispatch, order, binding, survivors


def test_projection_dispatches_committed_survivors_after_commit(monkeypatch):
    dispatch, order, binding, survivors = _project(monkeypatch)
    assert order == ['commit', 'dispatch', 'finish']
    args = dispatch.call_args.args
    assert args[0] is binding and args[1:3] == ('segment', 0)
    assert args[4][2] is survivors
    assert args[5] == {'state': 'persisted', 'conversation_id': 'row'}


def test_projection_replay_never_dispatches(monkeypatch):
    dispatch, order, _, _ = _project(monkeypatch, replay=True)
    dispatch.assert_not_called()
    assert order == ['finish']
