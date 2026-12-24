"""Exercise the HTTP poll and real Firestore SDK against a socket-free transport."""

from datetime import datetime, timezone
import time
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import DeadlineExceeded
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers, types

from database import batch_pipeline_reads, batch_pipeline_store, record_wal_handoff
from utils.batch_pipeline import artifact_reads
from utils.batch_pipeline.artifact_reads import status_read_budget
from routers import sync
from tests.unit.test_sync_poll_limit import poll_client, poll_redis, poll_lua  # noqa: F401

JOB = 'bp_sample'
URL = '/v2/sync-local-files/'
INTAKE = f'batch_pipeline_prod_intakes/{JOB}'
LEDGER = 'users/owner/sync_content_ledger/content'
SEGMENT = 'batch_pipeline_prod_jobs/unit'
CONVERSATION = 'users/owner/conversations/source'


@pytest.fixture
def transport(poll_client, monkeypatch):
    monkeypatch.delenv('SYNC_STATUS_READ_DEADLINE_SECONDS', raising=False)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_status_skip":0,"admission_frontier_hint":0}')
    client = firestore.Client(project='synthetic', credentials=AnonymousCredentials())
    api = Mock()
    client._firestore_api_internal = api
    monkeypatch.setattr(batch_pipeline_store, 'get_data_plane_firestore_client', lambda: client)
    api.begin_transaction.return_value = types.BeginTransactionResponse(transaction=b'poll')
    api.commit.return_value = types.CommitResponse()
    api.rows = {
        INTAKE: dict(owner_id='owner', content_id='content', lane='fresh', total_files=1, segment_ids=['unit']),
        LEDGER: {'status': 'processing'},
        SEGMENT: dict(
            segment_id='unit', state='leased', owner_id='owner', conversation_id='source', privacy_generation=0
        ),
        'users/owner': {},
        CONVERSATION: {},
    }
    api.reads = []
    api.on_read = lambda path, options: None

    def read(request, **options):
        for name in request['documents']:
            path = name.split('/documents/')[1]
            api.reads.append(path)
            api.on_read(path, options)
            data = api.rows.get(path)
            result = (
                {'missing': name}
                if data is None
                else {'found': types.Document(name=name, fields=_helpers.encode_dict(data))}
            )
            yield types.BatchGetDocumentsResponse(result, read_time=datetime.now(timezone.utc))

    api.batch_get_documents.side_effect = read
    return api


def assert_retry(response, job=JOB):
    assert response.status_code == 200
    answer = response.json()
    assert (answer['job_id'], answer['status'], answer['poll_after_ms']) == (job, 'processing', 3000)
    assert 'result' not in answer and 'reason_code' not in answer
    assert answer['successful_segments'] == 0


def test_default_budget_includes_limiter_and_all_privacy_reads(poll_client, transport, monkeypatch):
    started = time.monotonic()
    monkeypatch.setattr(sync, 'admit_sync_job_poll', lambda uid: time.sleep(0.02) or True)
    response = poll_client.get(URL + JOB)
    assert response.status_code == 200
    assert response.json()['total_segments'] == 1
    assert response.json()['poll_after_ms'] == 3000
    assert {INTAKE, LEDGER, SEGMENT, 'users/owner', CONVERSATION} <= set(transport.reads)
    calls = [transport.begin_transaction.call_args, *transport.batch_get_documents.call_args_list]
    timeouts = [call.kwargs['timeout'] for call in calls]
    assert 8 - (time.monotonic() - started) <= timeouts[0] <= 7.99
    assert 0 < timeouts[-1] and timeouts == sorted(timeouts, reverse=True)
    assert all(call.kwargs['retry'] is None for call in calls)
    transport.commit.assert_not_called()


@pytest.mark.parametrize('slow', [INTAKE, LEDGER, SEGMENT, 'users/owner', CONVERSATION])
def test_read_deadline_returns_no_receipt(poll_client, transport, slow):
    def stall(path, options):
        if path == slow:
            raise DeadlineExceeded('synthetic read tail')

    transport.on_read = stall
    assert_retry(poll_client.get(URL + JOB))
    transport.commit.assert_not_called()
    transport.rollback.assert_called_once()


def test_worker_released_at_rpc_deadline(poll_client, transport, monkeypatch):
    clock = Mock(wraps=time)
    clock.monotonic.return_value = 100.0
    for module in (sync, artifact_reads, batch_pipeline_reads):
        monkeypatch.setattr(module, 'time', clock)

    def stall(path, options):
        assert options['timeout'] == 8 and options['retry'] is None
        clock.monotonic.return_value += options['timeout']
        raise DeadlineExceeded('elapsed')

    transport.on_read = stall
    assert_retry(poll_client.get(URL + JOB))
    assert clock.monotonic() == 108.0
    transport.commit.assert_not_called()
    transport.rollback.assert_not_called()


@pytest.mark.parametrize('expire', [True, False])
def test_redrive_only_commits_after_final_fence(poll_client, transport, expire):
    transport.rows[SEGMENT].update(state='dead', merge_pending=True, priority=0, owner_key='00000000')
    transport.rows['batch_pipeline_prod_control/scheduler_00'] = {'p0_active': True}

    def last_read(path, options):
        # A late successful read at flush must still prevent the buffered redrive.
        if expire and path == CONVERSATION and transport.reads.count(path) == 2:
            status_read_budget.get().deadline = time.monotonic() - 1

    transport.on_read = last_read
    response = poll_client.get(URL + JOB)
    assert transport.reads.count(CONVERSATION) == 2
    if expire:
        assert_retry(response)
        transport.commit.assert_not_called()
    else:
        assert response.status_code == 200 and response.json()['status'] == 'queued'
        transport.commit.assert_called_once()
        commit = transport.commit.call_args.kwargs
        assert 0 < commit['timeout'] <= 8 and commit['retry'] is None
        assert any(write.update.name.endswith(SEGMENT) for write in commit['request']['writes'])


@pytest.mark.parametrize('case,code', [('missing', 404), ('foreign', 403), ('privacy', 409), ('cancelled', 200)])
def test_owner_and_privacy_contract(poll_client, transport, case, code):
    if case == 'missing':
        del transport.rows[INTAKE]
    elif case == 'foreign':
        transport.rows[INTAKE]['owner_id'] = 'other'
    elif case == 'privacy':
        del transport.rows['users/owner']
    else:
        transport.rows[INTAKE]['owner_cancelled_at'] = 1
    response = poll_client.get(URL + JOB)
    assert response.status_code == code
    assert 'result' not in response.json()
    if case == 'cancelled':
        assert response.json()['reason_code'] == 'owner_cancelled'
        assert response.json()['status'] == 'failed' and response.json()['poll_after_ms'] == 0
    if case == 'privacy':
        assert response.json()['code'] == 'sync_batch_privacy_blocked'
    else:
        assert transport.reads == [INTAKE]
    transport.commit.assert_not_called()


def test_wal_receipt_and_fences_share_budget(poll_client, transport):
    job = 'bp_wh_receipt'
    receipt = f'batch_pipeline_prod_intakes/{job}'
    transport.rows[receipt] = dict(
        schema=record_wal_handoff.SCHEMA,
        version=record_wal_handoff.VERSION,
        owner_id='owner',
        job_id=job,
        state='accepted',
        files=['file'],
        privacy_generation=0,
        conversation_id='source',
        settled_at=1,
    )

    def stall(path, options):
        assert 0 < options['timeout'] <= 8 and options['retry'] is None
        if path == CONVERSATION:
            raise DeadlineExceeded('conversation fence')

    transport.on_read = stall
    assert_retry(poll_client.get(URL + job), job)
    transport.commit.assert_not_called()
    transport.on_read = lambda *_: None
    assert poll_client.get(URL + job).json()['status'] == 'completed'


def test_kill_switch_restores_sdk_defaults(poll_client, transport, monkeypatch):
    monkeypatch.setenv('SYNC_STATUS_READ_DEADLINE_SECONDS', '0')
    response = poll_client.get(URL + JOB)
    assert response.status_code == 200 and response.json()['total_segments'] == 1
    for call in [transport.begin_transaction.call_args, *transport.batch_get_documents.call_args_list]:
        assert 'timeout' not in call.kwargs and 'retry' not in call.kwargs
    transport.commit.assert_called_once()


def test_limiter_precedes_storage(poll_client, transport, monkeypatch):
    monkeypatch.setattr(sync, 'admit_sync_job_poll', lambda uid: False)
    assert poll_client.get(URL + JOB).status_code == 429
    transport.begin_transaction.assert_not_called()


def test_repair_protocol_still_required_for_exact_bundle_retry(poll_client, transport):
    transport.rows[SEGMENT]['artifact_disposition'] = {'state': 'missing'}
    legacy = poll_client.get(URL + JOB).json()
    repair = poll_client.get(URL + JOB, headers={'X-Omi-Custody-Repair-Protocol': '1'}).json()
    assert legacy['reason_code'] == repair['reason_code'] == 'batch_artifact_missing'
    assert (legacy['status'], legacy['poll_after_ms']) == ('processing', 300000)
    assert (repair['status'], repair['poll_after_ms']) == ('failed', 0)


def test_duplicate_witness_cannot_restart_budget(poll_client, transport, monkeypatch):
    job = 'bp_' + 'a' * 64
    monkeypatch.setenv('SYNC_STATUS_READ_DEADLINE_SECONDS', '1')

    def expire(path, options):
        assert path.endswith('wal_duplicate_terminal_' + job)
        assert 0 < options['timeout'] <= 1 and options['retry'] is None
        status_read_budget.get().deadline = time.monotonic() - 1

    transport.on_read = expire
    assert_retry(poll_client.get(URL + job), job)
    transport.begin_transaction.assert_not_called()
    transport.commit.assert_not_called()


def test_go_deadline_does_not_use_python_fallback(poll_client, transport, monkeypatch):
    def go(*args, **kwargs):
        assert status_read_budget.get() is None
        raise DeadlineExceeded('go')

    monkeypatch.setattr(sync, 'read_go_sync_job_status', go)
    with pytest.raises(DeadlineExceeded):
        sync._read_sync_job_status('bp_go_sample', 'owner', None)


def test_journal_fence_deadline_aborts_redrive(poll_client, transport):
    transport.rows[SEGMENT].update(
        state='dead', merge_pending=True, priority=0, owner_key='00000000', journal_generation=1
    )
    transport.rows['batch_pipeline_prod_control/scheduler_00'] = {'p0_active': True}

    def stall(path, options):
        if path.startswith('pendant_journal_prod/'):
            assert 0 < options['timeout'] <= 8 and options['retry'] is None
            raise DeadlineExceeded('journal')

    transport.on_read = stall
    assert_retry(poll_client.get(URL + JOB))
    transport.commit.assert_not_called()
