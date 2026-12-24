"""Quarantine recovery sends nothing the owner deleted, and asks less often while a unit stays held."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from google.cloud import firestore

from database import batch_pipeline_privacy, batch_pipeline_shadow_hook, batch_pipeline_store
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_quarantine_recovery import cancel_fenced_recovery as cancel_fenced
from database.jobstore.postgres_store import PostgresStore
from tests.unit.test_batch_language_recovery import guarded
from tests.unit.test_batch_pipeline_quarantine_recovery import (  # noqa: F401 (fixtures)
    _wake_env,
    legacy_dependencies,
    row,
    setup,
)
from tests.unit.test_soniox_batch import FILE, TRANSCRIPT, TRANSCRIPTION
from utils.batch_pipeline import vendor_route_metrics
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.stt import allowance_watch, pre_recorded, soniox_batch

CARD = ('users', 'synthetic-owner', 'conversations', 'card')
MODULATE = pre_recorded.modulate_prerecorded_from_bytes
SONIOX, SONIOX_ASYNC = soniox_batch.transcribe, soniox_batch.transcribe_async
SYNC_CLIENT = httpx.Client
WORDS = [{'text': 'synthetic words', 'start_ms': 1000, 'duration_ms': 900, 'language': 'vi'}]


def at(second):
    return datetime.fromtimestamp(second, timezone.utc)


def cut(start, end):
    return {'conversation_id': 'gone', 'start': at(start), 'end': at(end)}


# The unit is [1, 6).
MARKS = {
    'purge': ({'v3_audio_purge_pending': True}, 'cancelled', 'deleted'),
    'covered': ({'deleted_spans': [cut(0, 60)]}, 'cancelled', 'deleted'),
    'overlap': ({'deleted_spans': [cut(3, 60)]}, 'held', 'span_overlap'),
    'unknown': ({'deleted_spans': [{'start': at(0)}]}, 'held', 'span_unknown'),
    'broken_link': ({'sync_merged_into': 'nowhere'}, 'held', 'unavailable'),
    # The store's own privacy fence refuses this one as well.
    'broken_merge': ({'deleted': True, 'sync_merged_into': 'nowhere'}, 'held', 'unavailable'),
}


@pytest.fixture
def blocked(monkeypatch):
    counted = []
    monkeypatch.setattr(vendor_route_metrics, 'dispatch_blocked', lambda outcome: counted.append(outcome.value))
    return counted


@pytest.fixture
def live(setup, monkeypatch, legacy_dependencies, blocked):
    """A language-guarded unit of a live card, the real vendor clients and a transport that logs every POST."""
    client, _, _, artifacts, _, _, recovery, _ = guarded(setup, monkeypatch, legacy_dependencies)
    monkeypatch.setattr(allowance_watch, 'entitlement', lambda *a, **kw: ('paid_or_trial', None))
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'false')
    row(client)['conversation_id'] = 'card'
    client.rows[CARD] = {}
    world = SimpleNamespace(card=client.rows[CARD], posts=[], utterances=WORDS, on_modulate=lambda: None)

    def handler(request):
        if request.method == 'POST':
            world.posts.append(request.url.path.rsplit('/', 1)[-1])
        if request.url.path.endswith('velma-2-stt-batch'):
            world.on_modulate()
            return httpx.Response(200, json={'text': '', 'duration_ms': 5000, 'utterances': world.utterances})
        if request.url.path.endswith('/transcript'):
            return httpx.Response(200, json=TRANSCRIPT)
        created = TRANSCRIPTION if 'transcriptions' in request.url.path else FILE
        return httpx.Response(200, json={'id': created, 'status': 'completed'})

    transport = httpx.MockTransport(handler)
    sync_client = lambda **kwargs: SYNC_CLIENT(**{**kwargs, 'transport': transport})
    monkeypatch.setattr(pre_recorded.httpx, 'Client', sync_client)
    monkeypatch.setattr(pre_recorded, 'modulate_prerecorded_from_bytes', MODULATE)

    async def soniox(*args, **kwargs):
        async with httpx.AsyncClient(transport=transport) as async_client:
            return await SONIOX_ASYNC(*args, **kwargs, client=async_client)

    monkeypatch.setattr(soniox_batch, 'transcribe_async', soniox)
    monkeypatch.setattr(
        soniox_batch, 'transcribe', lambda *a, **kw: SONIOX(*a, **kw, client_factory=sync_client, sleep=lambda _: None)
    )
    return client, artifacts, recovery, world


def recover(recovery, driver='async'):
    if driver == 'sync':
        return recovery.recover('bad', 'synthetic-owner')
    return asyncio.run(recovery.recover_async('bad', 'synthetic-owner'))


def unspent(job):
    return not {'started_at', 'provider', 'recognizers', 'failure'} & set(job.get('recovery') or {})


def test_a_wanted_unit_is_sent_once(live):
    client, _, recovery, world = live
    world.card['deleted_spans'] = [cut(6, 60)]
    assert recover(recovery) == 'recovered'
    assert world.posts == ['velma-2-stt-batch']


@pytest.mark.parametrize('mark', MARKS)
def test_a_refused_unit_is_neither_downloaded_nor_sent(live, blocked, mark):
    client, artifacts, recovery, world = live
    fields, outcome, reason = MARKS[mark]
    world.card.update(fields)
    assert recover(recovery) == outcome
    artifacts.fetch_audio.assert_not_called()
    assert world.posts == [] and blocked == [reason]
    # Under the store's own fence not even the intent could be prepared.
    waiting = 'held' if mark == 'broken_merge' else 'prepared'
    assert row(client)['recovery_state'] == ('cancelled' if outcome == 'cancelled' else waiting)
    assert unspent(row(client))


def test_a_unit_from_before_the_clock_mark_is_held_not_ended(live, blocked):
    client, artifacts, recovery, world = live
    del row(client)['capture_clock_reset']
    world.card.update(MARKS['covered'][0])
    assert recover(recovery) == 'held'
    artifacts.fetch_audio.assert_not_called()
    assert world.posts == [] and blocked == ['span_unknown']
    assert row(client)['recovery_state'] == 'prepared' and unspent(row(client))


@pytest.mark.parametrize('driver', ['async', 'sync'])
@pytest.mark.parametrize('mark', MARKS)
def test_a_mark_written_during_the_download_stops_the_request(live, blocked, monkeypatch, mark, driver):
    client, artifacts, recovery, world = live
    burn = Mock()
    monkeypatch.setattr(pre_recorded, 'record_vendor_burn', burn)
    fields, outcome, reason = MARKS[mark]
    audio = artifacts.fetch_audio.return_value
    artifacts.fetch_audio.side_effect = lambda *a, **kw: world.card.update(fields) or audio
    assert recover(recovery, driver) == outcome
    assert world.posts == [] and blocked == [reason]
    burn.assert_not_called()
    assert unspent(row(client))
    if outcome == 'cancelled':
        assert row(client)['recovery_state'] == 'cancelled'
        return
    # The owner's audio is still wanted: the same intent runs once the marks allow it.
    token = row(client)['recovery']['token']
    artifacts.fetch_audio.side_effect = None
    for key in fields:
        del world.card[key]
    assert recover(recovery, driver) == 'recovered'
    assert world.posts == ['velma-2-stt-batch']
    assert row(client)['recovery']['token'] == token


@pytest.mark.parametrize('driver', ['async', 'sync'])
@pytest.mark.parametrize('mark', MARKS)
def test_a_mark_written_during_the_first_call_stops_the_second_vendor(live, blocked, mark, driver):
    client, _, recovery, world = live
    fields, outcome, reason = MARKS[mark]
    world.utterances, world.on_modulate = [], lambda: world.card.update(fields)
    ended = {'cancelled': 'cancelled', 'held': 'failed_held'}[outcome]
    if mark == 'broken_merge':
        ended = 'held'  # Nothing can be written until the link is repaired.
    assert recover(recovery, driver) == ended
    assert world.posts == ['velma-2-stt-batch'] and set(blocked) == {reason}
    if mark == 'broken_merge':
        assert row(client)['recovery_state'] == 'running'
        return
    receipts = row(client)['recovery']['recognizers']
    assert receipts['modulate']['outcome'] == 'empty' and receipts['soniox']['outcome'] == 'refused'


def test_the_second_vendor_still_answers_for_a_wanted_unit(live):
    _, _, recovery, world = live
    world.utterances = []
    assert recover(recovery) == 'recovered'
    assert world.posts == ['velma-2-stt-batch', 'files', 'transcriptions']


@pytest.mark.parametrize('reason', ['redirect_cycle', 'redirect_missing', 'fence_budget', 'deleted'])
@pytest.mark.parametrize('store', ['firestore', 'fallback', 'postgres'])
def test_only_a_real_deletion_cancels_the_intent(monkeypatch, store, reason):
    refusal = Mock(side_effect=BatchPrivacyBlocked(f'conversation_{reason}'))
    monkeypatch.setattr(firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(batch_pipeline_privacy, 'assert_batch_write_allowed', refusal)
    monkeypatch.setattr(batch_pipeline_store, 'assert_batch_write_allowed', refusal)
    monkeypatch.setattr(batch_pipeline_store, 'track_queue_transaction', lambda fn: fn)
    monkeypatch.setattr(batch_pipeline_store.batch_pipeline_queue_flow, 'stage_job', Mock())
    monkeypatch.setattr(batch_pipeline_shadow_hook, 'mirror_refresh', Mock())
    binding = ProjectionBinding('synthetic-owner', 'job', 'content', ('bad',))
    job = {'owner_id': 'synthetic-owner', 'recovery': {'token': 't'}, 'projection_binding': asdict(binding)}
    if store == 'postgres':
        tx = Mock(get=Mock(return_value=job), check_privacy=refusal)
        cancelled = PostgresStore.cancel_fenced_recovery(SimpleNamespace(run=lambda body: body(tx)), 'bad')
        written = tx.store.write_doc
    else:
        client = Mock()
        client.collection.return_value.document.return_value.get.return_value.to_dict.return_value = job
        fields = SimpleNamespace(client=client, namespace='batch_pipeline_dev')
        cancel = {'firestore': batch_pipeline_store.FirestoreStore.cancel_fenced_recovery, 'fallback': cancel_fenced}
        cancelled = cancel[store](fields, 'bad')
        written = client.transaction.return_value.update
    assert refusal.called
    assert cancelled is written.called is (reason == 'deleted')


def test_the_pause_grows_while_a_unit_stays_held(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, _, recovery = setup
    monkeypatch.setattr(module.random, 'uniform', lambda low, high: high)
    clock = [1000.0]
    recovery.clock = lambda: clock[0]
    pauses = []
    for _ in range(7):
        assert recovery.dispatch('bad', binding.owner_id) == 'queued'
        recovery.delivered('bad', 'held', enqueue.call_args.args[2])
        until = row(client)['recovery_wake']['wake_until']
        pauses.append(until - clock[0])
        clock[0] = until - 1
        assert recovery.dispatch('bad', binding.owner_id) == 'pending'
        clock[0] = until + 1
    assert pauses == [120, 240, 480, 960, 1800, 1800, 1800]
    assert enqueue.call_count == 7
