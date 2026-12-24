"""Recording Retry, the ordinary sweep and the one-time repair share one Firestore history."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from threading import Barrier

import pytest
from fastapi import BackgroundTasks, HTTPException

from database import (
    conversations_v3_leases as leases,
    conversations_v3_processing as writers,
    processing_attention as ledger,
)
from routers import conversations, pending_work as routes
from tests.unit import test_repair_go_late_audio_dead_letters as quiet
from tests.unit.test_repair_go_late_audio_dead_letters import CARD, JOB, NOW, ROW, USER, card, settings, store
from utils.conversations import process_conversation as process, recording_retry
from utils.conversations.v3 import policy, service

ITEM = ledger.item_id('rec', quiet.recording())
ATTENTION = (*USER, 'processing_attention_items', ITEM)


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
    for cid in ('hidden', 'deleted', 'gone'):
        key = (*CARD[:-1], cid)
        assert client.rows[key] == before[key]
    for cid in ('card', 'outline', 'short'):
        row = client.rows[(*CARD[:-1], cid)]
        assert row['summary_covers_through'] is None
        assert row['v3_process_pending'] and row['v3_process_attempts'] == 0 and row['tile_state'] == 'writing'
    done = client.rows[(*CARD[:-1], 'done')]
    assert not done['v3_process_pending'] and done['tile_state'] == 'done' and done['v3_process_attempts'] == 2
    assert not client.rows[ATTENTION]['active']
    assert client.rows[JOB] == before[JOB]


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
        assert retry().status_code == 409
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


@pytest.mark.parametrize('delete', [ROW, CARD, None])
def test_sweep(client, delete):
    retry()
    row = dict(client.rows[CARD])
    if delete:
        client.rows[delete]['deleted'] = True
    token = leases.acquire('u', 'summary-card', firestore_client=client)
    assert token and not leases.acquire('u', 'summary-card', firestore_client=client)
    assert writers.begin_processing('u', row, token, firestore_client=client) is (delete is None)
    if not delete:
        assert writers.begin_processing('u', row, token, firestore_client=client) is writers.TERMINAL
        assert not client.rows[CARD]['summary_retryable']


def test_reprocess_never_returns_raw_as_finished(client, monkeypatch):
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', lambda *args: client.rows[ROW])
    with pytest.raises(HTTPException) as error:
        conversations.reprocess_conversation('rec', uid='u')
    assert error.value.status_code == 409 and error.value.detail == conversations.REPROCESS_IN_PROGRESS_ERROR_DETAIL
    assert client.rows[CARD]['v3_process_pending']


def test_retry_all_replays_one_handoff(client, monkeypatch):
    monkeypatch.setattr(ledger, 'list_items', lambda uid: [client.rows[ATTENTION]])
    request = routes.RetryAllRequest(idempotency_key='batch-key')
    first = routes.retry_all(request, BackgroundTasks(), 'u')
    assert first['operations'][0]['state'] == 'in_progress'
    client.rows[CARD]['v3_process_attempts'] = 1
    assert routes.retry_all(request, BackgroundTasks(), 'u') == first
    assert client.rows[CARD]['v3_process_attempts'] == 1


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


def test_sweep_one_notes_and_effects_pass(client, monkeypatch):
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
    stale = deepcopy(client.rows[CARD])
    for _ in range(2):
        token = leases.acquire('u', 'summary-card', firestore_client=client)
        service._process('u', stale, token)
        leases.release('u', 'summary-card', token, firestore_client=client)
    assert calls == [('card', service.ProcessingTrigger.CAPTURE_END)]
    assert client.rows[CARD]['v3_notes_written']
    assert not client.rows[CARD]['v3_process_pending']
    assert client.rows[CARD]['summary_covers_through'] == stale['finished_at']


def test_changed_job_cannot_inherit_an_older_item(client):
    client.rows[ROW].update(finalization_job_id='next', sync_content_revision=22)
    client.rows[('conversation_finalization_jobs', 'next')] = quiet.job()
    before = deepcopy(client.rows)
    assert retry().status_code == 409
    assert client.rows == before


def test_source_tombstone_after_admission_fences_persistence(client):
    retry()
    row = client.rows[CARD]
    token = leases.acquire('u', 'summary-card', firestore_client=client)
    assert writers.begin_processing('u', row, token, firestore_client=client)
    client.rows[(*USER, 'deleted_conversations', 'rec')] = {}
    assert not ledger.run_transactional(
        client, ledger.firestore.transactional(writers.permits_retry_source), client, 'u', 'card', row
    )
