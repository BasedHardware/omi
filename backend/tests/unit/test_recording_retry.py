"""Recording Retry, the ordinary sweep and the one-time repair share one Firestore history."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from threading import Barrier

import pytest
from fastapi import BackgroundTasks

from config import listen_reconnect
from database import (
    conversations_v3_leases as leases,
    conversations_v3_processing as writers,
    processing_attention as ledger,
)
from routers import pending_work as routes
from tests.unit import test_repair_go_late_audio_dead_letters as quiet
from tests.unit.test_repair_go_late_audio_dead_letters import CARD, JOB, NOW, ROW, USER, card, settings, store
from utils.conversations import process_conversation as process, recording_retry
from utils.conversations.v3 import policy, service

ITEM = ledger.item_id('rec', quiet.recording())
ATTENTION = (*USER, 'processing_attention_items', ITEM)
ROW2, OWN = (*ROW[:-1], 'rec2'), (*CARD[:-1], 'own')
JOB2 = ('conversation_finalization_jobs', 'job2')


def claims(*ids):
    return [{'conversation_id': cid, 'start': 0, 'end': 9} for cid in ids]


@pytest.fixture
def client(monkeypatch, settings):
    data = store()
    data.rows[ATTENTION].update(id=ITEM, retryable=True, generation=ledger.generation(data.rows[ROW]))
    for module in (routes, ledger):
        monkeypatch.setattr(module, 'db', data)
    for module in (ledger, recording_retry):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: data)
    monkeypatch.setattr(routes, 'run_claimed_retry', lambda *args: pytest.fail('inline model work'))
    return data


def retry(key='once'):
    return routes.retry(ITEM, BackgroundTasks(), 'u', key)


def test_release(client):
    for cid, change in {
        'done': dict(v3_notes_written=True, summary_covers_through=NOW),
        'short': dict(v3_notes_written=True, summary_covers_through=NOW - timedelta(days=6)),
        'outline': dict(summary_output_present=True, summary_covers_through=NOW),
        'hidden': dict(home_hidden=True),
        'deleted': dict(deleted=True),
        'gone': {},
    }.items():
        client.rows[ROW]['claims'].append({'conversation_id': cid})
        client.rows[(*CARD[:-1], cid)] = card(id=cid, **change)
    client.rows[(*USER, 'deleted_conversations', 'gone')] = {'deleted': True}
    before = deepcopy(client.rows)
    assert retry()['state'] == 'in_progress'
    for cid in ('deleted', 'gone'):
        key = (*CARD[:-1], cid)
        assert client.rows[key] == before[key]
    for cid in ('card', 'outline', 'short', 'hidden'):  # Nothing looks for a hidden card afterwards either.
        row = client.rows[(*CARD[:-1], cid)]
        assert row['summary_covers_through'] is None
        assert row['v3_process_pending'] and row['v3_process_attempts'] == 0 and row['tile_state'] == 'writing'
    done = client.rows[(*CARD[:-1], 'done')]
    assert not done['v3_process_pending'] and done['tile_state'] == 'done' and done['v3_process_attempts'] == 2
    assert not client.rows[ATTENTION]['active']
    assert client.rows[JOB] == before[JOB]


def linked(client, **change):
    client.rows[ROW2] = quiet.recording(finalization_job_id='job2', claims=claims('card', 'own'), **change)
    client.rows[JOB2] = quiet.job(conversation_id='rec2')
    client.rows[CARD]['v3_recording_ids'] = ['rec', 'rec2']
    client.rows[OWN] = card(id='own', v3_recording_ids=['rec2'])
    item = ledger.item_id('rec2', client.rows[ROW2])
    fields = dict(id=item, active=True, conversation_id='rec2', retryable=True)
    client.rows[(*USER, 'processing_attention_items', item)] = {
        **fields,
        'generation': ledger.generation(client.rows[ROW2]),
    }
    return item


def test_recordings_that_share_a_card_are_released_together(client):
    # On Dec 24 a shared card held 85 of 191 failed recordings: each one waited for the other.
    other = linked(client)
    assert retry()['state'] == 'in_progress'
    assert client.rows[ROW]['finalization_status'] == client.rows[ROW2]['finalization_status'] == 'completed'
    assert client.rows[CARD]['v3_process_pending'] and client.rows[OWN]['v3_process_pending']
    before = deepcopy(client.rows)
    assert routes.retry(other, BackgroundTasks(), 'u', 'other')['state'] == 'in_progress'
    assert client.rows == before


def test_a_linked_recording_that_owes_audio_keeps_its_failure(client):
    linked(client, server_batch_audio_received=True)
    client.rows[ROW]['claims'] += claims('mine')
    client.rows[(*CARD[:-1], 'mine')] = card(id='mine')
    before = deepcopy(client.rows)
    assert retry()['state'] == 'in_progress'
    assert client.rows[(*CARD[:-1], 'mine')]['v3_process_pending']
    for key in (ROW2, CARD, OWN):
        assert client.rows[key] == before[key]


def test_a_recording_without_a_failed_card_only_loses_its_failure(client):
    client.rows[CARD].update(v3_process_failed=False, v3_process_failure_reason=None, tile_state='done')
    before = deepcopy(client.rows[CARD])
    assert retry()['state'] == 'in_progress'
    assert client.rows[ROW]['finalization_status'] == 'completed' and client.rows[CARD] == before


def test_long_upload(client):
    row = client.rows[ROW]
    row.update(started_at=NOW - timedelta(hours=3), finished_at=NOW, v3_pending=True, sync_content_revision=132)
    client.rows[JOB]['terminal_at'] = row['started_at'] + timedelta(minutes=2)
    for n in range(131):
        row['claims'].append({'conversation_id': str(n)})
        client.rows[(*CARD[:-1], str(n))] = card(id=str(n))
    assert retry()['state'] == 'in_progress'
    assert sum(bool(v.get('v3_process_pending')) for v in client.rows.values()) == 132
    later = dict(client.rows[ROW], sync_batch_session_revision=4, v3_pending=True)
    assert not policy.transcription_failed(later)
    assert policy.builder_eligible(later)


def test_other_transient_with_no_audio_debt(client):
    client.rows[JOB]['last_failure_code'] = 'durable_attempts_exhausted'
    client.rows[ROW].pop('record_lane_owner')
    client.rows[ROW].pop(quiet.GO_SESSION_BINDING)
    assert retry()['state'] == 'in_progress'
    assert not policy.transcription_failed(client.rows[ROW])


@pytest.mark.parametrize(
    'key,value',
    [
        ('server_batch_audio_received', True),
        ('record_upload_failed', True),
        ('discarded', True),
        ('is_locked', True),
        ('backfilled', True),
        ('sync_merged_into', 'x'),
        ('data_protection_level', 'private'),
    ],
)
def test_refuse(client, key, value):
    client.rows[ROW][key] = value
    before = deepcopy(client.rows)
    assert not recording_retry.can_release(client.rows[ROW])
    assert retry().body == b'{"state":"not_retryable"}'
    assert client.rows == before


@pytest.mark.parametrize('record', [{}, {listen_reconnect.FIELD: None}, {listen_reconnect.FIELD: {'version': 2}}])
@pytest.mark.parametrize('days, received, released', [(2, False, True), (0, False, False), (2, True, False)])
def test_a_missing_reconnect_record_stops_mattering_after_a_day(client, record, days, received, released):
    row = client.rows[ROW]
    row.pop(listen_reconnect.FIELD)
    row.update(record, finished_at=NOW - timedelta(days=days), server_batch_audio_received=received)
    assert recording_retry.can_release(row) is released


@pytest.mark.parametrize('days, received, released', [(2, False, True), (0, False, False), (2, True, False)])
def test_a_missing_close_stops_mattering_a_day_after_the_session_ended(client, days, received, released):
    row = client.rows[ROW]
    # Silent since its last words two days ago. Only the lease says when the session really ended.
    row.update(record_audio_closed=None, server_batch_audio_received=received, finished_at=NOW - timedelta(days=2))
    active = {'version': 1, 'phase': 'active'}
    row[listen_reconnect.FIELD] = {**active, 'lease_expires_at': NOW - timedelta(days=days)}
    assert recording_retry.can_release(row) is released
    row[listen_reconnect.FIELD] = active
    assert not recording_retry.can_release(row)
    row.pop(listen_reconnect.FIELD)
    assert not recording_retry.can_release(row)


@pytest.mark.parametrize('record', [True, False])
@pytest.mark.parametrize(
    'stored',
    [
        {'server_batch_audio_received': True},
        {'server_batch_audio_start': 1.0, 'server_batch_audio_end': 2.0},
        {'record_upload_revision': 1},
    ],
)
def test_the_press_itself_checks_that_no_live_audio_is_stored(client, record, stored):
    """The button was offered while nothing was stored. What counts is the recording at the moment of the press."""
    row = client.rows[ROW]
    row['finished_at'] = NOW - timedelta(days=2)
    if not record:
        row.pop(listen_reconnect.FIELD)
    assert recording_retry.can_release(row)
    row.update(stored)
    before = deepcopy(client.rows)
    assert retry().status_code == 409
    assert client.rows == before
    for key in stored:
        row.pop(key)
    assert retry('again')['state'] == 'in_progress'


def test_limit(client):
    inventory = json.loads(
        (Path(__file__).resolve().parents[2] / 'charts/monitoring/metric-inventory.prod.json').read_text()
    )
    assert 'omi_recording_retry_total' in inventory['declared_metrics']
    counter = recording_retry.RETRIES.labels(reason='limit')
    initial = counter._value.get()
    claim = ledger.claim_id('rec', ledger.generation(client.rows[ROW]))
    client.rows[(*ROW, 'processing_retry_claims', claim)] = dict(attempt=3, state='failed', created_at=ledger.now_utc())
    before = deepcopy(client.rows)
    assert retry().status_code == 409
    assert counter._value.get() == initial + 1
    assert client.rows == before


@pytest.mark.parametrize('manual_first', [True, False])
def test_one_release(client, manual_first):
    if manual_first:
        assert retry()['state'] == 'in_progress'
    else:
        assert quiet.go(client)['recordings'] == {'repaired': 1}
    client.rows[CARD]['v3_process_attempts'] = 1
    before = deepcopy(client.rows)
    if manual_first:
        quiet.go(client)
    else:
        assert retry()['state'] == 'in_progress'
    assert client.rows == before


def test_concurrent_presses(client, monkeypatch):
    # Both requests have read the active item when they reach the claim. Serialize
    # only the transactions, as Firestore does after a conflicting commit.
    barrier = Barrier(2, timeout=5)
    run = ledger.run_transactional

    def race(*args, **kwargs):
        barrier.wait()
        with client.lock:
            return run(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(ledger, 'run_transactional', race)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(retry, ['one', 'two']))
    assert results[0] == results[1] == retry('one')
    assert results[0]['state'] == 'in_progress'
    assert client.rows[CARD]['v3_process_pending']
    assert len([key for key in client.rows if 'attempts' in key]) == 1


def test_a_card_deleted_after_the_press_is_never_processed(client):
    retry()
    row = dict(client.rows[CARD])
    client.rows[CARD]['deleted'] = True
    token = leases.acquire('u', 'summary-card', firestore_client=client)
    assert token and not leases.acquire('u', 'summary-card', firestore_client=client)
    assert writers.begin_processing('u', row, token, firestore_client=client) is False


def test_retry_all_replays_one_handoff(client, monkeypatch):
    monkeypatch.setattr(ledger, 'list_items', lambda uid: [client.rows[ATTENTION]])
    request = routes.RetryAllRequest(idempotency_key='batch-key')
    first = routes.retry_all(request, BackgroundTasks(), 'u')
    assert first['operations'][0]['state'] == 'in_progress'
    client.rows[CARD]['v3_process_attempts'] = 1
    assert routes.retry_all(request, BackgroundTasks(), 'u') == first
    assert client.rows[CARD]['v3_process_attempts'] == 1


@pytest.mark.parametrize('second', ['same tap', 'another tap', 'the other item'])
def test_retry_all_pays_once_for_recordings_that_share_a_card(client, monkeypatch, second):
    other = linked(client)
    items = [client.rows[(*USER, 'processing_attention_items', item)] for item in (ITEM, other)]
    monkeypatch.setattr(ledger, 'list_items', lambda uid: [deepcopy(item) for item in items])
    for cid in ('card', 'own'):
        row = client.rows[(*CARD[:-1], cid)]
        row.update(created_at=NOW, kind='conversation', summary_output_present=True)
        row['transcript_segments'][0]['is_user'] = False
    monkeypatch.setattr(writers.store, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(service.summary_wake, 'publish', lambda *args: None)
    paid = []

    def process_once(uid, language, conversation, **kwargs):
        paid.append(conversation.id)
        kwargs['persistence_observer'](True)
        return conversation

    monkeypatch.setattr(process, 'process_conversation', process_once)

    def sweep():
        for cid in ('card', 'own'):
            row = deepcopy(client.rows[(*CARD[:-1], cid)])
            if row.get('v3_process_pending'):
                token = leases.acquire('u', 'summary-' + cid, firestore_client=client)
                service._process('u', row, token)
                leases.release('u', 'summary-' + cid, token, firestore_client=client)

    first = routes.retry_all(routes.RetryAllRequest(idempotency_key='tap'), BackgroundTasks(), 'u')
    assert [operation['state'] for operation in first['operations']] == ['in_progress'] * 2
    sweep()
    if second == 'the other item':
        routes.retry(other, BackgroundTasks(), 'u', 'later')
    else:
        key = 'tap' if second == 'same tap' else 'later'
        routes.retry_all(routes.RetryAllRequest(idempotency_key=key), BackgroundTasks(), 'u')
    sweep()

    assert sorted(paid) == ['card', 'own']
    for key in (ROW, ROW2):
        assert client.rows[key]['finalization_status'] == 'completed'
    for cid in ('card', 'own'):
        row = client.rows[(*CARD[:-1], cid)]
        assert row['v3_notes_written'] and not row['v3_process_failed'] and not row['v3_process_pending']
        assert row['summary_covers_through'] == row['finished_at']


@pytest.mark.parametrize('block', ['privacy', 'deleted', 'hold', 'job', 'busy', 'source'])
def test_fences(client, monkeypatch, block):
    if block == 'privacy':
        client.rows[USER]['private_cloud_sync_enabled'] = False
    elif block == 'deleted':
        client.rows[(*USER, 'deleted_conversations', 'rec')] = {}
    elif block == 'hold':
        monkeypatch.setattr(recording_retry.legal_holds, 'validate_legal_hold_snapshot', lambda s: {'active': True})
    elif block == 'job':
        client.rows[JOB]['finalization_revision'] += 1
    elif block == 'busy':
        client.rows[(*USER, leases.LEASE_COLLECTION, 'summary-card')] = {'until': NOW + timedelta(hours=1)}
    else:
        client.rows[CARD]['v3_recording_ids'].append('another')
        client.rows[(*CARD[:-1], 'another')] = quiet.recording()
    before = deepcopy(client.rows)
    assert retry().status_code == 409
    assert client.rows == before


def test_the_ordinary_pass_writes_the_notes(client, monkeypatch):
    client.rows[CARD].update(created_at=NOW, kind='conversation', summary_output_present=True)
    client.rows[CARD]['transcript_segments'][0]['is_user'] = False
    monkeypatch.setattr(writers.store, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(service.summary_wake, 'publish', lambda *args: None)
    calls = []

    def process_once(uid, language, conversation, **kwargs):
        calls.append((conversation.id, kwargs['trigger']))
        kwargs['persistence_observer'](True)
        return conversation

    monkeypatch.setattr(process, 'process_conversation', process_once)
    retry()
    owed = deepcopy(client.rows[CARD])
    token = leases.acquire('u', 'summary-card', firestore_client=client)
    service._process('u', owed, token)
    leases.release('u', 'summary-card', token, firestore_client=client)
    assert calls == [('card', service.ProcessingTrigger.CAPTURE_END)]
    assert client.rows[CARD]['v3_notes_written']
    assert not client.rows[CARD]['v3_process_pending']
    assert client.rows[CARD]['summary_covers_through'] == owed['finished_at']


def test_changed_job_cannot_inherit_an_older_item(client):
    client.rows[ROW].update(finalization_job_id='next', sync_content_revision=22)
    client.rows[('conversation_finalization_jobs', 'next')] = quiet.job()
    before = deepcopy(client.rows)
    assert retry().status_code == 409
    assert client.rows == before
