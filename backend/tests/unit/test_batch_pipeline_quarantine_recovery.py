"""Synthetic recovery through real CAS/privacy/assignment/accounting transactions."""

from copy import deepcopy
from dataclasses import asdict, replace
import json
import logging
from unittest.mock import AsyncMock, Mock

from types import SimpleNamespace
import pytest
from google.api_core.exceptions import Aborted

from config.batch_pipeline import recovery_owners
from config.policy import ProjectionPolicy, resolve_batch_policy, resolve_stage_policy
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from database.batch_pipeline_projection import ProjectionStore
from database.batch_pipeline_projection_protocol import ProjectionBlocked, ProjectionReplay
from database.batch_pipeline_store import FirestoreStore
from database.batch_privacy_cert import store_site
from database.firestore_transaction_retry import FirestoreContentionExhausted
from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils.batch_pipeline.contracts import ProjectionBinding, Priority, WorkItem
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.quarantine_recovery import QuarantineRecovery, log_failure
from utils.batch_pipeline.scheduler import Scheduler, owner_key


@pytest.fixture
def setup(monkeypatch):
    # Existing recovery contract under the explicit safety-net rollback. The
    # ship-on positive-VAD boundary is exercised in test_batch_pipeline_empty_safety.
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'false')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'on')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', 'synthetic-owner')
    monkeypatch.delenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', raising=False)
    binding = ProjectionBinding('synthetic-owner', 'bp_upload', 'content', ('bad', 'good'))
    item = WorkItem('bad', binding.owner_id, 1, 'gs://synthetic/audio', 5, Priority.FRESH, privacy_generation=0)
    result = {'segment_id': 'good', 'result_uri': 'gs://synthetic/good', 'outcome': 'success'}
    rows = {
        ('users', binding.owner_id): {'data_protection_level': 'standard'},
        ('batch_pipeline_prod_jobs', 'bad'): {
            **asdict(item),
            'projection_binding': asdict(binding),
            'owner_key': owner_key(binding.owner_id),
            'protocol_version': 1,
            'state': 'quarantined',
            'quarantine_reason': 'worker_failed',
            'recovery_state': 'held',
            'merge_pending': False,
            'token': '',
            'lease_until': 0,
            'enqueued_at': 0,
        },
        ('batch_pipeline_prod_jobs', 'good'): {
            **asdict(replace(item, segment_id='good', capture_at=10)),
            'state': 'committed',
            'projection_binding': asdict(binding),
            'result': result,
        },
        ('batch_pipeline_prod_results', 'good'): {
            'protocol_version': 1,
            'segment_id': 'good',
            'owner_key': owner_key(binding.owner_id),
            'capture_at': 10,
            'previous_segment_id': None,
            'result': result,
            'projection_state': 'quarantine_held',
            'projection': {
                'state': 'ready',
                'speech_seconds': 3,
                'conversation_id': None,
                'created': False,
            },
        },
        ('batch_pipeline_prod_owners', owner_key(binding.owner_id)): {
            'watermark': {'capture_at': 10, 'segment_id': 'good'},
            'log_tail': 'good',
            'log_sequence': 1,
            'projection_watermark': 'good',
        },
        ('users', binding.owner_id, 'sync_content_ledger', binding.content_id): {
            'dispatch_protocol': 'batch_v1',
            'status': 'processing',
            'job_id': binding.job_id,
            'batch_pipeline': {
                'protocol_version': 1,
                'namespace': 'batch_pipeline_prod',
                'segment_ids': list(binding.segment_ids),
            },
        },
    }
    client = StrictFirestore(rows)
    store = FirestoreStore('batch_pipeline_prod', firestore_client=client)
    artifacts = Mock()
    artifacts.fetch_audio.return_value = b'synthetic-only'
    artifacts.persist_recovery_result.return_value = 'gs://synthetic/recovered'
    artifacts.recover_result.return_value = None
    artifacts.load_result.return_value = {'synthetic': True}
    stt = Mock(return_value={'synthetic': True})
    recovery = QuarantineRecovery(store, artifacts, stt=stt, clock=lambda: 100)
    return client, store, binding, artifacts, stt, recovery


def row(client, table='jobs', sid='bad'):
    return client.rows[(f'batch_pipeline_prod_{table}', sid)]


@pytest.mark.parametrize('revoked', [False, True])
def test_recovery_live_privacy_read_restarts_in_a_new_transaction(setup, monkeypatch, revoked):
    client, _, binding, _, _, recovery = setup
    monkeypatch.setenv('BPP_CERT_MODE', 'off')
    get = StrictFirestoreDocument.get
    attempts = []

    def abort_account_read(ref, transaction=None, **kwargs):
        if (
            ref.path == ('users', binding.owner_id)
            and transaction is not None
            and store_site() == 'store_post_intake'
            and transaction not in attempts
        ):
            attempts.append(transaction)
            if len(attempts) == 1:
                if revoked:
                    client.rows[ref.path]['data_protection_level'] = 'e2ee'
                raise Aborted('synthetic concurrent account write')
        return get(ref, transaction=transaction, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', abort_account_read)
    if revoked:
        with pytest.raises(BatchPrivacyBlocked, match='data_protection_changed'):
            recovery.protocol.prepare('bad', binding.owner_id, 100)
        assert row(client)['recovery_state'] == 'held'
    else:
        assert recovery.protocol.prepare('bad', binding.owner_id, 100)['recovery_state'] == 'prepared'
        assert row(client)['recovery_state'] == 'prepared'
    assert len(attempts) == 2


@pytest.mark.asyncio
async def test_recovery_task_retries_exhausted_atomic_contention(setup, monkeypatch):
    from routers import batch_pipeline as routes
    from utils.batch_pipeline.serving import Serving

    _, store, _, _, _, recovery = setup
    recovery.recover_async = AsyncMock(side_effect=FirestoreContentionExhausted('synthetic contention'))
    service = Serving(store, recovery=recovery)
    monkeypatch.setattr(routes, 'serving_for_stage', lambda stage: service)
    body = routes.RedriveRequest(stage='prod', segment_id='bad')
    response = await routes.recover_quarantine(body, SimpleNamespace(headers={}))
    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'dependency_warming'}


@pytest.mark.parametrize('mode,owners', [('off', 'synthetic-owner'), ('bad', 'synthetic-owner'), ('on', '')])
def test_gate_default_off_and_empty_allowlist_do_no_io(setup, monkeypatch, mode, owners):
    _, _, _, artifacts, stt, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', mode)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', owners)
    assert not recovery_owners()
    assert recovery.recover('bad', 'synthetic-owner') == 'disabled'
    stt.assert_not_called()
    artifacts.fetch_audio.assert_not_called()
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_MODE')
    assert not recovery_owners()


@pytest.mark.parametrize('change', ['lease', 'token', 'result', 'assignment', 'binding', 'legacy'])
def test_handoff_refuses_live_or_receipted_or_foreign_work(setup, change):
    client, _, _, _, stt, recovery = setup
    job = row(client)
    if change == 'lease':
        job['lease_until'] = 200
    elif change == 'token':
        job['token'] = 'old-gpu-flight'
    elif change == 'result':
        job['result'] = {'result_uri': 'already'}
    elif change == 'assignment':
        client.rows[('batch_pipeline_prod_results', 'bad')] = {'projection': {'state': 'persisted'}}
    elif change == 'binding':
        job['projection_binding']['content_id'] = 'foreign'
    else:
        client.rows[('users', 'synthetic-owner', 'sync_content_ledger', 'content')]['dispatch_protocol'] = 'legacy'
    assert recovery.recover('bad', 'synthetic-owner') == 'held'
    stt.assert_not_called()


def test_lease_loss_during_download_blocks_dispatch_and_stale_gpu_cannot_publish(setup):
    client, store, _, artifacts, stt, recovery = setup
    artifacts.fetch_audio.side_effect = lambda *_, **__: row(client).update(recovery_state='cancelled') or b'synthetic'
    assert recovery.recover('bad', 'synthetic-owner') == 'held'
    stt.assert_not_called()
    queue = Scheduler(store)
    assert not queue.heartbeat('bad', 'stale-gpu-token', 100)
    from utils.batch_pipeline.contracts import WorkResult

    assert not queue.complete(WorkResult('bad', 'gs://synthetic/stale'), 'stale-gpu-token', 100)


def test_double_delivery_uses_one_stt_and_original_late_capture_identity(setup, monkeypatch):
    client, store, binding, artifacts, stt, recovery = setup
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert stt.call_count == 1
    assert artifacts.persist_recovery_result.call_count == 1
    # Exercise the ordinary merge policy on the real handoff job. Query is a
    # supplied hint only; all job/log/privacy writes still use strict transactions.
    monkeypatch.setattr('database.batch_pipeline_store.first_pending', lambda *args, **kwargs: deepcopy(row(client)))
    entry = OrderedMerge(store).commit_next(binding.owner_id, 101)
    assert entry['segment_id'] == 'bad' and entry['capture_at'] == 1
    assert entry['late_capture'] and entry['previous_segment_id'] == 'good'
    assert entry['recovery_version'] == 1 and entry['log_sequence'] == 2
    assert row(client, 'owners', owner_key(binding.owner_id))['watermark']['segment_id'] == 'good'


def test_lost_start_reply_does_not_repeat_stt(setup, monkeypatch):
    client, _, binding, _, stt, recovery = setup
    start = recovery.protocol.start

    def lost(*args, **kwargs):
        assert start(*args, **kwargs)
        raise TimeoutError('synthetic')

    monkeypatch.setattr(recovery.protocol, 'start', lost)
    with pytest.raises(TimeoutError):
        recovery.recover('bad', binding.owner_id)
    assert row(client)['recovery_state'] == 'running'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    stt.assert_not_called()


def test_lost_storage_reply_reconciles_artifact_without_repeating_stt(setup):
    client, _, binding, artifacts, stt, recovery = setup
    artifacts.persist_recovery_result.side_effect = TimeoutError('synthetic')
    assert recovery.recover('bad', binding.owner_id) == 'result_held'
    artifacts.recover_result.return_value = ('gs://synthetic/recovered', artifacts.load_result.return_value)
    assert recovery.recover('bad', binding.owner_id) == 'reconciled'
    assert stt.call_count == 1 and row(client)['state'] == 'result_ready'
    assert row(client)['ready_at'] > 0  # Re-entry restarts the bounded merge head wait.


def test_lost_settle_reply_is_reread_without_stt(setup, monkeypatch):
    _, _, binding, _, stt, recovery = setup
    settle = recovery.protocol.settle

    def lost(*args):
        assert settle(*args)
        raise TimeoutError('synthetic')

    monkeypatch.setattr(recovery.protocol, 'settle', lost)
    assert recovery.recover('bad', binding.owner_id) == 'result_held'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert stt.call_count == 1


@pytest.mark.parametrize('change', ['account', 'source', 'protection', 'generation'])
@pytest.mark.parametrize('phase', ['download', 'stt'])
def test_deletion_or_protection_change_cancels_mid_recovery(setup, change, phase):
    client, _, binding, artifacts, stt, recovery = setup

    def revoke(*args, **kwargs):
        if change == 'account':
            client.rows[('account_deletions', binding.owner_id)] = {'wipe_status': 'pending'}
        elif change == 'source':
            row(client)['conversation_id'] = 'deleted-source'
            client.rows[('users', binding.owner_id, 'deleted_conversations', 'deleted-source')] = {'deleted': True}
        elif change == 'protection':
            client.rows[('users', binding.owner_id)]['data_protection_level'] = 'e2ee'
        else:
            client.rows[('batch_pipeline_privacy', privacy_owner_key(binding.owner_id))] = {'generation': 1}
        return b'synthetic' if phase == 'download' else {'synthetic': True}

    if phase == 'download':
        artifacts.fetch_audio.side_effect = revoke
    else:
        stt.side_effect = revoke
    assert recovery.recover('bad', binding.owner_id) == 'cancelled'
    assert row(client)['recovery_state'] == 'cancelled'
    assert row(client)['state'] == 'quarantined'
    if phase == 'download':
        stt.assert_not_called()
    assert ('batch_pipeline_prod_results', 'bad') not in client.rows


def test_log_failure_preserves_terminal_event(caplog):
    with caplog.at_level(logging.WARNING):
        log_failure({'stage': 'provider', 'reason': 'provider_failed'})
    assert caplog.messages == ['event=batch_recovery_failure stage=provider reason=provider_failed']
    assert all(record.exc_info is None for record in caplog.records)


def test_failed_stt_is_permanently_held_without_loop_or_sensitive_logs(setup, caplog):
    client, _, binding, _, stt, recovery = setup
    stt.side_effect = RuntimeError('PRIVATE_SYNTHETIC_SENTINEL')
    assert recovery.recover('bad', binding.owner_id) == 'failed_held'
    for _ in range(3):
        assert recovery.recover('bad', binding.owner_id) == 'held'
    assert stt.call_count == 1 and row(client)['recovery_state'] == 'failed_held'
    assert row(client)['state'] == 'quarantined' and 'result' not in row(client)
    assert 'PRIVATE_SYNTHETIC_SENTINEL' not in caplog.text


def test_ambiguous_started_intent_is_held_after_bounded_dwell(setup):
    client, _, binding, _, stt, recovery = setup
    prepared = recovery.protocol.prepare('bad', binding.owner_id, 0)
    assert recovery.protocol.start('bad', prepared['recovery']['token'], 0)
    recovery.clock = lambda: 901
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert row(client)['recovery_state'] == 'failed_held'
    stt.assert_not_called()


def running_words(setup):
    from database.batch_pipeline_recognizer_receipts import record_recognizer

    client, store, binding, _, _, recovery = setup
    prepared = recovery.protocol.prepare('bad', binding.owner_id, 0)
    token = prepared['recovery']['token']
    assert recovery.protocol.start('bad', token, 0)
    assert record_recognizer(store, 'bad', token, 'recovery', 'modulate', 'words', 3, 1.0)
    return token


def test_missing_words_result_requeues_once_then_recovers_via_normal_task(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    client, _, binding, artifacts, stt, recovery = setup
    old_token = running_words(setup)
    original = deepcopy(row(client)['recovery'])
    recovery.clock = lambda: 900
    assert recovery.dispatch('bad', binding.owner_id) == 'held'
    assert row(client)['recovery'] == original
    recovery.clock = lambda: 901
    assert recovery.dispatch('bad', binding.owner_id) == 'held'
    marker = row(client)['recovery']
    assert row(client)['recovery_state'] == 'prepared'
    assert marker['token'] != old_token and marker['missing_result_retries'] == 1
    assert marker['missing_result_history'] == [{key: original[key] for key in ('token', 'started_at', 'recognizers')}]
    assert row(client)['audio_uri'] == 'gs://synthetic/audio'
    assert not recovery.protocol.settle('bad', old_token, 902, 'gs://synthetic/late')
    # A concurrent stale scanner cannot mint another replacement.
    assert recovery.protocol.retry_missing_result('bad', old_token, 902) == 'held'
    artifacts.fetch_audio.assert_not_called()
    stt.assert_not_called()
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', 'https://synthetic.run.app')
    monkeypatch.setenv('SYNC_TASKS_QUEUE', 'sync-jobs')
    enqueue = Mock()
    monkeypatch.setattr(module, 'enqueue_named_task', enqueue)
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert marker['token'] in enqueue.call_args.args[2]
    stt.assert_not_called()
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert row(client)['recovery_state'] == 'recovered'
    stt.assert_called_once()


def test_repeated_persist_failure_spends_only_one_replacement_call(setup):
    from database.batch_pipeline_recognizer_receipts import record_recognizer

    client, store, binding, artifacts, stt, recovery = setup

    def words(*args):
        token = row(client)['recovery']['token']
        assert record_recognizer(store, 'bad', token, 'recovery', 'modulate', 'words', 3, 1.0)
        return {'synthetic': True}

    stt.side_effect = words
    artifacts.persist_recovery_result.side_effect = OSError('synthetic storage outage')
    assert recovery.recover('bad', binding.owner_id) == 'result_held'
    recovery.clock = lambda: 1001
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert row(client)['recovery_state'] == 'prepared'
    assert recovery.recover('bad', binding.owner_id) == 'result_held'
    recovery.clock = lambda: 1902
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert row(client)['recovery_state'] == 'failed_held'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert stt.call_count == artifacts.persist_recovery_result.call_count == 2


@pytest.mark.parametrize('arrival', ['before_delivery', 'during_download'])
def test_replacement_adopts_late_old_upload_without_recognizing_again(setup, arrival):
    client, _, binding, artifacts, stt, recovery = setup
    old = running_words(setup)
    recovery.clock = lambda: 901
    assert recovery.recover('bad', binding.owner_id) == 'held'
    replacement = row(client)['recovery']['token']
    available = [arrival == 'before_delivery']
    artifacts.recover_result.side_effect = lambda item, token: (
        ('gs://synthetic/late-old-result', artifacts.load_result.return_value)
        if token == old and available[0]
        else None
    )
    if arrival == 'during_download':

        def download(item, **kwargs):
            available[0] = True
            return b'synthetic'

        artifacts.fetch_audio.side_effect = download
    assert recovery.recover('bad', binding.owner_id) == 'reconciled'
    assert row(client)['recovery_state'] == 'recovered'
    assert row(client)['recovery']['token'] == replacement
    assert row(client)['result']['result_uri'] == 'gs://synthetic/late-old-result'
    stt.assert_not_called()
    artifacts.persist_recovery_result.assert_not_called()
    if arrival == 'before_delivery':
        artifacts.fetch_audio.assert_not_called()


@pytest.mark.parametrize('change', ['wrong_history', 'already_started'])
def test_previous_result_adoption_is_fenced_against_replacement_start(setup, change):
    client, _, binding, _, _, recovery = setup
    old = running_words(setup)
    recovery.clock = lambda: 901
    assert recovery.recover('bad', binding.owner_id) == 'held'
    token = row(client)['recovery']['token']
    if change == 'already_started':
        assert recovery.protocol.start('bad', token, 902)
    else:
        old = 'foreign-history-token'
    assert not recovery.protocol.settle('bad', token, 903, 'gs://synthetic/late', previous_token=old)
    assert 'result' not in row(client)


def test_requeued_words_rechecks_funding_before_replacement_call(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    client, _, binding, artifacts, stt, recovery = setup
    running_words(setup)
    recovery.clock = lambda: 901
    assert recovery.recover('bad', binding.owner_id) == 'held'
    monkeypatch.setattr(module, 'sync_allowed', Mock(return_value=False))
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert row(client)['recovery_state'] == 'prepared'
    stt.assert_not_called()
    artifacts.fetch_audio.assert_not_called()


@pytest.mark.parametrize(
    'receipt',
    [
        None,
        {},
        {'outcome': 'empty', 'word_count': 0},
        {'outcome': 'words', 'word_count': 0},
        {'outcome': 'words', 'word_count': True},
    ],
)
def test_unusable_words_evidence_keeps_original_dwell_bound(setup, receipt):
    client, _, binding, _, stt, recovery = setup
    token = running_words(setup)
    row(client)['recovery']['recognizers'] = (
        {'modulate': {'provider': 'modulate', **receipt}} if receipt is not None else {}
    )
    recovery.clock = lambda: 901
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert row(client)['recovery_state'] == 'failed_held'
    assert row(client)['recovery']['token'] == token
    assert row(client)['recovery']['failure'] == {'stage': 'provider', 'reason': 'abandoned_running'}
    stt.assert_not_called()


@pytest.mark.parametrize('result', ['object', 'row'])
def test_words_with_existing_result_never_requeues(setup, result):
    client, _, binding, artifacts, stt, recovery = setup
    token = running_words(setup)
    recovery.clock = lambda: 901
    if result == 'object':
        artifacts.recover_result.return_value = ('gs://synthetic/recovered', artifacts.load_result.return_value)
        assert recovery.recover('bad', binding.owner_id) == 'reconciled'
    else:
        row(client)['result'] = {'result_uri': 'gs://synthetic/existing'}
        assert recovery.protocol.retry_missing_result('bad', token, 901) == 'held'
    assert row(client)['recovery']['token'] == token
    assert 'missing_result_retries' not in row(client)['recovery']
    stt.assert_not_called()


@pytest.mark.parametrize('bound', ['spent', 'operator', 'malformed'])
def test_words_retry_bound_retains_custody_and_does_not_claim_abandonment(setup, bound, caplog):
    client, _, binding, artifacts, stt, recovery = setup
    token = running_words(setup)
    row(client)['recovery'].update(
        {'missing_result_retries': 1}
        if bound == 'spent'
        else {'paid_state': 'attempted'} if bound == 'operator' else {'missing_result_retries': True}
    )
    recovery.clock = lambda: 901
    with caplog.at_level(logging.WARNING):
        assert recovery.recover('bad', binding.owner_id) == 'held'
    assert row(client)['recovery_state'] == 'failed_held'
    assert row(client)['recovery']['failure'] == {'stage': 'payload_validation', 'reason': 'operation_failed'}
    assert row(client)['recovery']['token'] == token
    assert row(client)['recovery']['recognizers']['modulate']['outcome'] == 'words'
    assert row(client)['audio_uri'] == 'gs://synthetic/audio'
    assert 'outcome=exhausted' in caplog.text
    artifacts.fetch_audio.assert_not_called()
    stt.assert_not_called()


@pytest.mark.parametrize('change', ['token', 'lease', 'result', 'privacy', 'owner'])
def test_words_retry_rechecks_fences(setup, change):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    client, _, binding, _, stt, recovery = setup
    token = running_words(setup)
    if change == 'token':
        row(client)['recovery']['token'] = 'replacement'
    elif change == 'lease':
        row(client)['lease_until'] = 1000
    elif change == 'result':
        client.rows[('batch_pipeline_prod_results', 'bad')] = {'result': 'synthetic'}
    elif change == 'privacy':
        client.rows[('account_deletions', binding.owner_id)] = {'wipe_status': 'pending'}
    else:
        client.rows[('users', binding.owner_id, 'sync_content_ledger', binding.content_id)]['job_id'] = 'foreign'
    if change in {'privacy', 'owner'}:
        with pytest.raises((BatchPrivacyBlocked, ProjectionBlocked)):
            recovery.protocol.retry_missing_result('bad', token, 901)
    else:
        assert recovery.protocol.retry_missing_result('bad', token, 901) == 'held'
    assert row(client)['recovery_state'] == 'running'
    stt.assert_not_called()


def test_late_words_receipt_blocks_stale_abandonment(setup):
    client, _, _, _, _, recovery = setup
    token = running_words(setup)
    assert not recovery.protocol.settle('bad', token, 901, failure={'stage': 'provider', 'reason': 'abandoned_running'})
    assert row(client)['recovery_state'] == 'running'


@pytest.mark.parametrize('fault', ['persist', 'settle', 'refused'])
def test_result_held_logs_stage_and_type_without_private_exception(setup, monkeypatch, caplog, fault):
    _, _, binding, artifacts, _, recovery = setup
    private = 'PRIVATE_TRANSCRIPT_AUDIO_SENTINEL'
    if fault == 'persist':
        artifacts.persist_recovery_result.side_effect = OSError(private)
    elif fault == 'settle':
        monkeypatch.setattr(recovery.protocol, 'settle', Mock(side_effect=TimeoutError(private)))
    else:
        monkeypatch.setattr(recovery.protocol, 'settle', Mock(return_value=False))
    with caplog.at_level(logging.WARNING):
        assert recovery.recover('bad', binding.owner_id) == 'result_held'
    assert f'route=quarantine stage={"persist" if fault == "persist" else "settle"}' in caplog.text
    assert (
        f'exception_type={"OSError" if fault == "persist" else "TimeoutError" if fault == "settle" else "none"}'
        in caplog.text
    )
    if fault == 'refused':
        assert 'reason=refused' in caplog.text
    assert private not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.parametrize('async_head,async_sibling', [(False, False), (True, False), (False, True), (True, True)])
def test_crash_after_assignment_replays_receipt_and_meters_once(setup, async_head, async_sibling):
    client, store, binding, _, stt, recovery = setup
    for sid, async_policy in [('bad', async_head), ('good', async_sibling)]:
        row(client, 'jobs', sid)['policy_parts'] = {
            'projection': ProjectionPolicy(async_projection=async_policy).to_dict()
        }
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    result = row(client)['result']
    row(client)['state'] = 'committed'
    client.rows[('batch_pipeline_prod_results', 'bad')] = {
        'protocol_version': 1,
        'segment_id': 'bad',
        'owner_key': owner_key(binding.owner_id),
        'capture_at': 1,
        'previous_segment_id': 'good',
        'late_capture': True,
        'result': result,
        'projection_state': 'pending',
    }
    projection = ProjectionStore(store)
    binding = projection.read('bad')[2]
    session = projection.session('bad', binding, 101)

    def assign(transaction):
        session.prepare(transaction)
        session.speech_seconds = 2
        session.persist(transaction)

    projection.run(assign)
    # Simulate loss of the assignment reply/process: a fresh session sees the
    # original durable receipt and cannot assign or advance its cursor again.
    with pytest.raises(ProjectionReplay):
        projection.check(projection.session('bad', binding, 102))
    projection.ready('bad', binding, 103)
    accounting = {'seconds': 5.0, 'source': 'sync_fresh', 'updates': {}, 'hour': 'synthetic-hour'}
    first = projection.complete('bad', binding, 104, accounting)
    assert first is not None
    ledger_key = ('users', binding.owner_id, 'sync_content_ledger', binding.content_id)
    original_usage = client.rows[ledger_key]['usage_committed_at']
    assert row(client, 'results', 'good')['projection_state'] == 'ready'
    for sid, async_policy in [('bad', async_head), ('good', async_sibling)]:
        assert row(client, 'results', sid)['projection_finish_due_at'] == (-1.0 if async_policy else 104)
        assert row(client, 'results', sid)['projection_followup_due_at'] == 104
    assert projection.complete('bad', binding, 105, accounting) == first
    assert client.rows[ledger_key]['usage_committed_at'] == original_usage
    # The strict fixture does not model hourly merge writes; exercise the real
    # transaction's metering marker and no-double-charge guard without widening it.
    assert sum(sum('usage_committed_at' in data for _, data in tx.updates) for tx in client.transactions) == 1
    assert stt.call_count == 1


@pytest.fixture
def legacy_dependencies():
    # Provider/model imports are fixture setup, not protocol work.
    import importlib

    for module in (
        'models.conversation',
        'models.conversation_enums',
        'utils.conversations.deterministic_minimum',
        'utils.conversations.final_pass_assignment',
        'utils.sync.intake_completion',
    ):
        importlib.import_module(module)
    from utils.stt import pre_recorded, local_vad as vad
    from utils.batch_pipeline.projection_parts import split_result
    from utils.batch_pipeline.projection import build_incoming
    from utils import fair_use
    from database import llm_usage, hourly_usage_updates

    return pre_recorded, vad, split_result, build_incoming, fair_use, llm_usage, hourly_usage_updates


def test_legacy_adapter_preserves_original_clocks_and_uses_one_sync_client_attempt(monkeypatch, legacy_dependencies):
    import io
    import wave

    pre_recorded, vad, split_result, build_incoming, *_ = legacy_dependencies
    from utils.batch_pipeline.recovery_recognizers import transcribe

    data = io.BytesIO()
    with wave.open(data, 'wb') as wav:
        wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b'\0' * (5 * 32000))
    binding = ProjectionBinding('synthetic-owner', 'job', 'content', ('bad',))
    item = WorkItem('bad', binding.owner_id, 100, 'gs://synthetic/audio', 5, Priority.FRESH)
    client = Mock(return_value=([{'text': 'Synthetic.', 'timestamp': [2.2, 3.1], 'speaker': 'SPEAKER_01'}], 'en'))
    monkeypatch.setattr(pre_recorded, 'prerecorded_from_bytes', client)
    monkeypatch.setattr(vad, 'offline_pcm_speech_segments', lambda pcm: [{'start': 2, 'end': 4}])
    from utils.batch_pipeline.audio import with_context

    registered = with_context(data.getvalue(), {'synthetic_provenance': 'PRIVATE_MANIFEST_SENTINEL'})
    payload = transcribe(item, binding, registered)
    assert client.call_count == 1 and client.call_args.kwargs['attempts'] == 2
    assert client.call_args.args[0] == data.getvalue()
    assert b'PRIVATE_MANIFEST_SENTINEL' not in client.call_args.args[0]
    assert payload['speech_seconds'] == 2  # VAD, not whole-unit duration or word estimate
    part, part_payload = split_result(item, payload)[0]
    incoming = build_incoming(part, binding, part_payload)
    first = incoming['transcript_segments'][0]
    assert incoming['started_at'].timestamp() + first['start'] == 102.2
    assert incoming['started_at'].timestamp() + first['end'] == 103.1
    assert first['speaker'] == 'SPEAKER_01'
    assert first['id'] and first['speaker_id_scope'].startswith('sync:')
    client.return_value = ([], 'en')
    with pytest.raises(ValueError, match='empty_asr'):
        transcribe(item, binding, data.getvalue())


def test_projector_replay_bills_fair_use_once_and_releases_retention_after_all_receipts(
    setup, monkeypatch, legacy_dependencies
):
    from utils.batch_pipeline.projection import Projector
    from utils.batch_pipeline import retention

    *_, fair_use, llm_usage, hourly_usage_updates = legacy_dependencies

    client, store, binding, artifacts, stt, recovery = setup
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    row(client)['state'] = 'committed'
    client.rows[('batch_pipeline_prod_results', 'bad')] = {
        'protocol_version': 1,
        'segment_id': 'bad',
        'owner_key': owner_key(binding.owner_id),
        'capture_at': 1,
        'previous_segment_id': 'good',
        'result': row(client)['result'],
        'projection_state': 'persisted',
        'projection': {'state': 'persisted', 'conversation_id': None, 'created': False, 'speech_seconds': 2},
    }
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'synthetic-plan')
    # This fixture cannot model merge=True hourly writes. The real ledger marker
    # and fair-use idempotency boundary remain active; no fake transaction escape.
    monkeypatch.setattr(hourly_usage_updates, 'prepare_hourly_usage_updates', lambda *args, **kwargs: {})
    meter = Mock()
    monkeypatch.setattr(fair_use, 'record_speech_ms', meter)

    def expire(*args):
        assert client.rows[('users', binding.owner_id, 'sync_content_ledger', 'content')]['status'] == 'completed'
        assert all(row(client, 'results', sid)['projection']['state'] == 'ready' for sid in binding.segment_ids)
        return True

    monkeypatch.setattr(retention, 'expire_completed_segment', expire)
    projector = Projector(store, artifacts.load_result, publish=Mock(), clock=lambda: 104)
    assert projector.project('bad') is not None
    assert projector.project('bad') is not None
    meter.assert_called_once_with(
        binding.owner_id, 5000, source='sync_fresh', idempotency_key=binding.content_id, raise_on_error=True
    )
    artifacts.load_result.assert_not_called()  # persisted assignment replay never rebuilds a transcript
    assert stt.call_count == 1


def test_reentrant_delivery_while_provider_is_running_never_calls_stt_twice(setup):
    _, _, binding, _, stt, recovery = setup

    def during_request(*args):
        assert recovery.recover('bad', binding.owner_id) == 'held'
        return {'synthetic': True}

    stt.side_effect = during_request
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert stt.call_count == 1


def test_recovery_cas_lost_token_and_artifact_registration_are_fenced(setup):
    from utils.batch_pipeline.retention import register_batch_artifact
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    client, store, binding, _, stt, recovery = setup
    job = recovery.protocol.prepare('bad', binding.owner_id, 100)
    token = job['recovery']['token']
    row(client)['recovery']['token'] = 'b' * 32
    assert not recovery.protocol.start('bad', token, 100)
    assert recovery.protocol.start('bad', 'b' * 32, 100)
    with pytest.raises(BatchPrivacyBlocked, match='result_lease_lost'):
        register_batch_artifact(store, binding.owner_id, 'bad', f'gs://synthetic/{token}.enc', 'results', 0)
    register_batch_artifact(store, binding.owner_id, 'bad', 'gs://synthetic/' + 'b' * 32 + '.enc', 'results', 0)
    assert sum(path[0] == 'batch_pipeline_prod_artifacts' for path in client.rows) == 1
    row(client)['recovery_state'] = 'failed_held'
    with pytest.raises(BatchPrivacyBlocked):
        register_batch_artifact(store, binding.owner_id, 'bad', 'gs://synthetic/' + 'b' * 32 + '.enc', 'results', 0)
    stt.assert_not_called()


@pytest.mark.parametrize('enforce', [False, True])
def test_exhausted_recovery_never_starts_a_provider_call(setup, monkeypatch, enforce):
    from types import SimpleNamespace
    from utils import stt_cap_dispatch as cap

    _, _, _, artifacts, stt, recovery = setup
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', str(enforce))
    monkeypatch.setattr(
        cap, 'funded_allowance', Mock(return_value=SimpleNamespace(managed=False, reason='plan_allowance_exhausted'))
    )
    result = recovery.recover('bad', 'synthetic-owner')
    if enforce:
        assert result == 'held'
        stt.assert_not_called()
        artifacts.fetch_audio.assert_not_called()
    else:
        stt.assert_called_once()
        cap.funded_allowance.assert_not_called()


def test_recovery_rechecks_after_audio_download(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    _, _, _, artifacts, stt, recovery = setup
    monkeypatch.setattr(module, 'sync_allowed', Mock(side_effect=[True, False]))
    assert recovery.recover('bad', 'synthetic-owner') == 'held'
    artifacts.fetch_audio.assert_called_once()
    stt.assert_not_called()


def test_unavailable_completion_lookup_is_not_reported_as_genuine_exhaustion(setup, monkeypatch):
    from types import SimpleNamespace
    from utils.batch_pipeline import quarantine_recovery as module

    _, _, _, _, _, recovery = setup
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setattr(module, 'sync_allowed', Mock(return_value=True))
    monkeypatch.setattr(
        module, 'funded_allowance', Mock(return_value=SimpleNamespace(managed=False, reason='allowance_unavailable'))
    )
    metric = Mock()
    monkeypatch.setattr(module, 'record_audio', metric)
    assert recovery.recover('bad', 'synthetic-owner') == 'recovered'
    metric.assert_called_once_with('sync', 'accepted', 'unknown', 5, False)


def test_all_admitted_gate_drains_non_allowlisted_obligations_without_admission_flag(setup, monkeypatch):
    client, _, binding, _, stt, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', '')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'false')
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert stt.call_count == 1 and row(client)['recovery_state'] == 'recovered'


def test_authoritative_projection_preserves_pyannote_groups_and_gap_abstention(monkeypatch, legacy_dependencies):
    _, _, _, build_incoming, *_ = legacy_dependencies
    monkeypatch.setenv('BATCH_PIPELINE_AUTHORITATIVE_LABELS_ENABLED', 'true')
    binding = ProjectionBinding('synthetic-owner', 'job', 'content', ('unit',))
    item = WorkItem('part', binding.owner_id, 100, 'gs://synthetic/audio', 5, Priority.FRESH)
    payload = {
        'audio_seconds': 5,
        'words_provider': 'parakeet',
        'words': [
            {'word': 'First.', 'timestamp': [0, 1]},
            {'word': 'Gap.', 'timestamp': [2, 3]},
            {'word': 'Last.', 'timestamp': [4, 5]},
        ],
        'diarization': {
            'turns': [
                {'start': 0, 'end': 1, 'speaker': 'SPEAKER_00'},
                {'start': 4, 'end': 5, 'speaker': 'SPEAKER_01'},
            ]
        },
    }
    row = build_incoming(
        item, binding, payload, batch_segment_id='unit', policy=resolve_stage_policy(binding.owner_id, 'projection')
    )
    segments = row['transcript_segments']
    assert [s['speaker'] for s in segments] == ['SPEAKER_00', 'BATCH_UNASSIGNED_part_1', 'SPEAKER_01']
    assert {s['speaker_id_scope'] for s in segments} == {'final:batch:unit'}
    assert all(not s['is_user'] and s['person_id'] is None for s in segments)
    assert segments[1]['speaker_match_source'] == 'batch_abstention'
    assert segments[1]['speaker_identity_status'] == 'ambiguous'
    # Recovery returns legacy utterance labels, never pyannote authority.
    recovered = dict(payload, recovery_version=1)
    recovered['words'] = [dict(w, speaker='SPEAKER_01') for w in payload['words']]
    assert all(
        s['speaker_id_scope'].startswith('sync:')
        for s in build_incoming(item, binding, recovered)['transcript_segments']
    )


def test_recovered_duration_counts_only_one_settlement(setup, monkeypatch):
    from database import batch_pipeline_quarantine_recovery as module

    _, _, binding, _, _, recovery = setup
    metric = Mock()
    monkeypatch.setattr(module, 'record_correctness', metric)
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    metric.assert_called_once_with('recovered', seconds=5)


@pytest.mark.parametrize('enabled', [None, 'true', 'false'])
def test_recovery_tasks_ship_on_with_inline_kill_switch(monkeypatch, enabled):
    from config.batch_pipeline import recovery_tasks_enabled

    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', raising=False)
    if enabled is not None:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', enabled)
    assert recovery_tasks_enabled() is (enabled != 'false')


@pytest.mark.parametrize('queue', [None, '', '  ', 'batch-quarantine-recovery'])
def test_request_dispatch_persists_intent_and_retries_wake_without_paid_call(setup, monkeypatch, queue):
    from utils.batch_pipeline import quarantine_recovery as module

    client, _, binding, artifacts, stt, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', 'https://synthetic.run.app')
    monkeypatch.setenv('SYNC_TASKS_QUEUE', 'sync-jobs')
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_TASKS_QUEUE', raising=False)
    if queue is not None:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASKS_QUEUE', queue)
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'synthetic-invoker')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_WAKE_LEASE_SECONDS', '0')  # Legacy wake kill switch.
    enqueue = Mock()
    monkeypatch.setattr(module, 'enqueue_named_task', enqueue)
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    intent = deepcopy(row(client)['recovery'])
    assert row(client)['recovery_state'] == 'prepared'
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert enqueue.call_args_list[0] == enqueue.call_args_list[1]
    assert enqueue.call_args.args[0] == (queue.strip() if queue and queue.strip() else 'sync-jobs')
    assert enqueue.call_args.args[1] == 'https://synthetic.run.app/v2/batch-pipeline/recover-quarantine'
    assert enqueue.call_args.args[3] == {'stage': 'prod', 'segment_id': 'bad'}
    recovery.clock = lambda: 240
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert enqueue.call_args_list[2].args[2] != enqueue.call_args_list[1].args[2]
    assert row(client)['recovery'] == intent  # New wake is never a new paid epoch.
    # A delayed old-queue delivery can race the replacement queue's wake.
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASKS_QUEUE', 'replacement-recovery')
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert enqueue.call_args.args[0] == 'replacement-recovery'
    assert row(client)['recovery'] == intent
    artifacts.fetch_audio.assert_not_called()
    stt.assert_not_called()
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert stt.call_count == 1


def test_running_dispatch_only_reconciles_and_never_reissues_provider(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    _, _, binding, artifacts, stt, recovery = setup
    job = recovery.protocol.prepare('bad', binding.owner_id, 100)
    assert recovery.protocol.start('bad', job['recovery']['token'], 100)
    enqueue = Mock()
    monkeypatch.setattr(module, 'enqueue_named_task', enqueue)
    assert recovery.dispatch('bad', binding.owner_id) == 'held'
    artifacts.recover_result.assert_called_once()
    artifacts.fetch_audio.assert_not_called()
    stt.assert_not_called()
    enqueue.assert_not_called()


def test_sweep_batch_one_rollback_and_inline_calls_recover(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    _, _, binding, _, _, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '1')
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[('bad', binding.owner_id)] * 2))
    recovery.dispatch = Mock(return_value='queued')
    recovery.recover = Mock(return_value='recovered')
    assert recovery.sweep() == {'queued': 1}
    recovery.recover.assert_not_called()
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', 'false')
    assert recovery.sweep() == {'recovered': 1}
    recovery.recover.assert_called_once()


@pytest.mark.parametrize(
    'audience', ['', 'http://synthetic.invalid', 'https://synthetic.invalid/foreign', 'https://synthetic.invalid?x=1']
)
def test_invalid_request_target_falls_back_inline_with_same_intent(setup, monkeypatch, audience):
    from utils.batch_pipeline import quarantine_recovery as module

    client, _, binding, artifacts, stt, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', audience)
    enqueue = Mock()
    monkeypatch.setattr(module, 'enqueue_named_task', enqueue)
    intent = recovery.protocol.prepare('bad', binding.owner_id, 100)['recovery']
    assert recovery.dispatch('bad', binding.owner_id) == 'recovered'
    assert row(client)['recovery']['token'] == intent['token']
    assert row(client)['recovery_state'] == 'recovered'
    enqueue.assert_not_called()
    stt.assert_called_once()
    artifacts.fetch_audio.assert_called_once()


@pytest.mark.parametrize('blocked', ['account', 'source', 'protection'])
def test_dispatch_keeps_privacy_cancellation_before_enqueue(setup, monkeypatch, blocked):
    from utils.batch_pipeline import quarantine_recovery as module

    client, _, binding, artifacts, stt, recovery = setup
    recovery.protocol.prepare('bad', binding.owner_id, 100)
    if blocked == 'account':
        client.rows[('account_deletions', binding.owner_id)] = {'wipe_status': 'pending'}
    elif blocked == 'source':
        row(client)['conversation_id'] = 'deleted-source'
        client.rows[('users', binding.owner_id, 'deleted_conversations', 'deleted-source')] = {'deleted': True}
    else:
        client.rows[('users', binding.owner_id)]['data_protection_level'] = 'e2ee'
    enqueue = Mock()
    monkeypatch.setattr(module, 'enqueue_named_task', enqueue)
    assert recovery.dispatch('bad', binding.owner_id) == 'cancelled'
    assert row(client)['recovery_state'] == 'cancelled'
    enqueue.assert_not_called()
    stt.assert_not_called()
    artifacts.fetch_audio.assert_not_called()


def test_asgi_recovery_delivery_spends_one_fenced_intent(setup, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import batch_pipeline as routes
    from utils.batch_pipeline.serving import Serving
    from unittest.mock import AsyncMock

    _, store, binding, _, stt, recovery = setup
    service = Serving(store, recovery=recovery)
    service.reconcile_async = AsyncMock()
    monkeypatch.setattr(routes, 'serving_for_stage', lambda stage: service)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.verify_worker] = lambda: 0
    client = TestClient(app)
    payload = {'stage': 'prod', 'segment_id': 'bad'}
    assert client.post('/v2/batch-pipeline/recover-quarantine', json=payload).json() == {'status': 'recovered'}
    assert client.post('/v2/batch-pipeline/recover-quarantine', json=payload).json() == {'status': 'held'}
    assert stt.call_count == 1
    service.reconcile_async.assert_awaited_once_with(
        owner_id=binding.owner_id, recovered='bad', owner_only=True, run_held_expiry=False
    )


@pytest.mark.parametrize('delivery_wins', [False, True])
def test_enqueue_failure_falls_back_inline_without_second_paid_call(setup, monkeypatch, delivery_wins):
    from utils.batch_pipeline import quarantine_recovery as module

    client, store, binding, artifacts, stt, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', 'https://integration.run.app')
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[('bad', binding.owner_id)]))
    intent = recovery.protocol.prepare('bad', binding.owner_id, 100)['recovery']

    def enqueue(*args, **kwargs):
        if delivery_wins:
            # The task was created, but the caller lost its acknowledgement.
            assert recovery.recover('bad', binding.owner_id) == 'recovered'
        raise TimeoutError('synthetic lost acknowledgement')

    monkeypatch.setattr(module, 'enqueue_named_task', enqueue)
    metric = Mock()
    monkeypatch.setattr(module, 'record_fallback', metric)
    assert recovery.sweep() == {('held' if delivery_wins else 'recovered'): 1}
    assert row(client)['recovery']['token'] == intent['token']
    assert recovery.recover('bad', binding.owner_id) == 'held'  # Later task delivery/retry.
    stt.assert_called_once()
    assert any(call.kwargs.get('reason') == 'enqueue_failed' for call in metric.call_args_list)


@pytest.mark.parametrize('disabled', ['host', 'cohort', 'missing_recovery'])
def test_asgi_disabled_recovery_is_retryable_without_spending_intent(setup, monkeypatch, disabled):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import batch_pipeline as routes
    from utils.batch_pipeline.serving import Serving

    client, store, binding, artifacts, stt, recovery = setup
    if disabled == 'host':
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'off')
    elif disabled == 'cohort':
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', '')
    recovery.protocol.prepare('bad', binding.owner_id, 100)
    service = Serving(store, recovery=None if disabled == 'missing_recovery' else recovery)
    monkeypatch.setattr(routes, 'serving_for_stage', lambda stage: service)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.verify_worker] = lambda: 0
    response = TestClient(app).post(
        '/v2/batch-pipeline/recover-quarantine', json={'stage': 'prod', 'segment_id': 'bad'}
    )
    # Contract (d): retryable means 409 retry (Cloud Tasks retries any non-2xx); 503 throttles the queue.
    assert response.status_code == 409
    assert response.json() == {'status': 'retry', 'reason': 'kill_switch_off'}
    assert row(client)['recovery_state'] == 'prepared'
    stt.assert_not_called()
    artifacts.fetch_audio.assert_not_called()


@pytest.mark.asyncio
async def test_504_leaves_executor_running_and_retry_adopts_token(setup, monkeypatch):
    import asyncio
    import threading
    from starlette.requests import Request
    from routers import batch_pipeline as routes
    from utils.batch_pipeline.serving import Serving
    from utils.other.timeout import TimeoutMiddleware
    from unittest.mock import AsyncMock

    client, store, binding, artifacts, stt, recovery = setup
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def paid_call(*args):
        entered.set()
        assert release.wait(5)
        return {'synthetic': True}

    stt.side_effect = paid_call

    def persist(*args, **kwargs):
        finished.set()
        return 'gs://synthetic/recovered'

    artifacts.persist_recovery_result.side_effect = persist
    service = Serving(store, recovery=recovery)
    service.reconcile_async = AsyncMock()
    monkeypatch.setattr(routes, 'serving_for_stage', lambda stage: service)
    body = routes.RedriveRequest(stage='prod', segment_id='bad')
    path = '/v2/batch-pipeline/recover-quarantine'
    middleware = TimeoutMiddleware(Mock(), paths_timeout={path: 0.05})
    request = Request({'type': 'http', 'path': path, 'method': 'POST', 'headers': []})

    paid_request = asyncio.create_task(routes.recover_quarantine(body, SimpleNamespace(headers={})))

    async def call_next(request):
        return await paid_request

    try:
        assert await asyncio.to_thread(entered.wait, 2)
        response = await middleware.dispatch(request, call_next)
        assert entered.is_set()
        assert response.status_code == 504
        token = row(client)['recovery']['token']
        assert row(client)['recovery_state'] == 'running'
        assert not finished.is_set()  # Cancelling the await did not stop paid work.
        assert await routes.recover_quarantine(body, SimpleNamespace(headers={})) == {'status': 'held'}
        assert row(client)['recovery']['token'] == token
        stt.assert_called_once()
    finally:
        release.set()
    assert await asyncio.to_thread(finished.wait, 2)
    # Wait for settlement after result persistence, without timing assumptions.
    for _ in range(100):
        if row(client)['recovery_state'] == 'recovered':
            break
        await asyncio.sleep(0.01)
    assert row(client)['recovery_state'] == 'recovered'
    stt.assert_called_once()


@pytest.mark.parametrize('value,expected', [(None, 16), ('1', 1), ('64', 64), ('0', 16), ('65', 16), ('bad', 16)])
def test_recovery_batch_config_is_bounded(monkeypatch, value, expected):
    from config.batch_pipeline import recovery_dispatch_batch_size

    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', raising=False)
    if value is not None:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', value)
    assert recovery_dispatch_batch_size() == expected


def test_default_sweep_dispatches_sixteen_resumes_cursor_and_wraps_after_short_page(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    _, _, binding, _, _, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    candidates = [(f'bad-{i:02}', binding.owner_id) for i in range(33)]
    monkeypatch.setattr(
        module, 'load_stage_policy', lambda *args: ({}, resolve_stage_policy(binding.owner_id, 'recovery'))
    )

    def page(client, namespace, owner, limit, *, after_id):
        assert limit == 16
        return [(sid, uid) for sid, uid in candidates if after_id is None or sid > after_id][:limit]

    query = Mock(side_effect=page)
    monkeypatch.setattr(module, 'recovery_candidates', query)
    recovery.dispatch = Mock(return_value='queued')
    assert recovery.sweep() == {'queued': 16}
    restarted = module.QuarantineRecovery(recovery.store, recovery.artifacts)
    restarted.dispatch = recovery.dispatch
    recovery = restarted
    assert recovery.sweep() == {'queued': 16}
    assert recovery.sweep() == {'queued': 1}
    assert recovery.dispatch.call_count == 33
    assert query.call_count == 3
    # The short page ended the scan: the next pass restarts at the first
    # candidate instead of spending a whole pass on an empty page.
    assert recovery.sweep() == {'queued': 16}
    assert query.call_args.kwargs['after_id'] is None
    assert query.call_count == 4


def test_short_page_restarts_scan_so_new_quarantines_dispatch_next_pass(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    _, _, binding, _, _, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    candidates = [('seg-m', binding.owner_id)]
    monkeypatch.setattr(
        module, 'load_stage_policy', lambda *args: ({}, resolve_stage_policy(binding.owner_id, 'recovery'))
    )
    monkeypatch.setattr(
        module,
        'recovery_candidates',
        lambda client, namespace, owner, limit, *, after_id: [
            (sid, uid) for sid, uid in sorted(candidates) if after_id is None or sid > after_id
        ][:limit],
    )
    recovery.dispatch = Mock(return_value='queued')
    assert recovery.sweep() == {'queued': 1}
    candidates.append(('seg-a', binding.owner_id))  # A new quarantine sorting before the last ID.
    assert recovery.sweep() == {'queued': 2}
    assert [call.args[0] for call in recovery.dispatch.call_args_list] == ['seg-m', 'seg-a', 'seg-m']


def test_overlapping_sweeps_on_one_instance_do_not_double_dispatch(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    _, _, binding, _, _, recovery = setup
    query = Mock(return_value=[])
    monkeypatch.setattr(module, 'recovery_candidates', query)
    assert recovery._sweeping.acquire(blocking=False)  # The serving pass is mid-scan.
    try:
        assert recovery.sweep() == {}
        query.assert_not_called()
    finally:
        recovery._sweeping.release()
    assert recovery.sweep() == {}
    query.assert_called_once()


@pytest.mark.parametrize(
    'value,expected',
    [(None, 5.0), ('off', 0.0), ('0', 0.0), ('-1', 0.0), ('2', 2.0), ('0.5', 5.0), ('61', 5.0), ('x', 5.0)],
)
def test_recovery_dispatch_interval_is_bounded(monkeypatch, value, expected):
    from config.batch_pipeline import recovery_dispatch_interval_seconds

    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS', raising=False)
    if value is not None:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS', value)
    assert recovery_dispatch_interval_seconds() == expected


def test_sweep_bounds_held_errors_and_advances_global_cursor(setup, monkeypatch):
    from utils.batch_pipeline import quarantine_recovery as module

    _, _, binding, _, _, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '2')
    monkeypatch.setattr(
        module, 'load_stage_policy', lambda *args: ({}, resolve_stage_policy(binding.owner_id, 'recovery'))
    )
    query = Mock(side_effect=[[("a", "first"), ("b", "first")], [("c", "second")]])
    monkeypatch.setattr(module, 'recovery_candidates', query)
    recovery.dispatch = Mock(side_effect=["held", RuntimeError("private"), "queued"])
    assert recovery.sweep() == {'held': 2}
    assert recovery.sweep() == {'queued': 1}
    assert query.call_args_list[1].kwargs['after_id'] == 'b'


def test_prepared_recovery_uses_its_owner_stamp_after_env_rollback(setup, monkeypatch):
    client, store, binding, artifacts, stt, recovery = setup
    recovery.protocol.prepare('bad', binding.owner_id, 100)
    recorded = row(client)['policy_parts']['recovery']
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'off')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', '')
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert row(client)['policy_parts']['recovery'] == recorded
    stt.assert_called_once()


def _wake_env(monkeypatch, lease=None):
    from utils.batch_pipeline import quarantine_recovery as module

    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', 'https://synthetic.run.app')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASKS_QUEUE', 'batch-quarantine-recovery')
    if lease is None:
        monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_WAKE_LEASE_SECONDS', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_WAKE_LEASE_SECONDS', lease)
    enqueue = Mock()
    monkeypatch.setattr(module, 'enqueue_named_task', enqueue)
    # Default custody: the previous wake's task is gone (delivered or exhausted).
    monkeypatch.setattr(module, 'named_task_exists', Mock(return_value=False))
    return module, enqueue


def test_waiting_unit_gets_one_task_across_sweeps_until_the_wake_lease_expires(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, artifacts, stt, recovery = setup
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[('bad', binding.owner_id)]))
    clock = [100.0]
    recovery.clock = lambda: clock[0]
    outcomes = []
    # A backlog: the queued task is not delivered for ten minutes of 20s sweeps.
    while clock[0] < 100 + 600:
        outcomes.append(recovery.sweep())
        clock[0] += 20
    assert outcomes[0] == {'queued': 1}
    assert all(sweep == {'pending': 1} for sweep in outcomes[1:])
    assert enqueue.call_count == 1
    intent = deepcopy(row(client)['recovery'])
    assert enqueue.call_args.args[2].endswith(f"-{intent['token']}-w1")
    # At expiry a task still waiting in a saturated queue keeps its lease.
    module.named_task_exists.return_value = True
    clock[0] = 701.0
    assert recovery.sweep() == {'pending': 1}
    assert enqueue.call_count == 1
    assert module.named_task_exists.call_args.args == ('batch-quarantine-recovery', enqueue.call_args.args[2])
    assert row(client)['recovery_wake']['wake_until'] == 701.0 + 600
    # Only an authoritative NotFound repairs it with a new deterministic name.
    module.named_task_exists.return_value = False
    clock[0] = 1302.0
    assert recovery.sweep() == {'queued': 1}
    assert enqueue.call_count == 2
    assert enqueue.call_args.args[2].endswith(f"-{intent['token']}-w2")
    assert row(client)['recovery'] == intent
    artifacts.fetch_audio.assert_not_called()
    stt.assert_not_called()


def test_duplicate_wake_names_are_deterministic_and_deliveries_spend_once(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, stt, recovery = setup
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    first = enqueue.call_args.args[2]
    # A concurrent sweeper that read the same pre-claim snapshot cannot add a wake.
    token = row(client)['recovery']['token']
    assert recovery.protocol.claim_wake('bad', token, 100, 600) is None
    assert recovery.dispatch('bad', binding.owner_id) == 'pending'
    assert enqueue.call_count == 1 and enqueue.call_args.args[2] == first
    # Old-style and new-style deliveries of the same intent still spend once.
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert stt.call_count == 1
    assert recovery.dispatch('bad', binding.owner_id) == 'held'  # Settled: no further wakes.
    assert enqueue.call_count == 1


def test_held_delivery_rearms_the_former_cadence_without_new_intent(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, stt, recovery = setup
    clock = [100.0]
    recovery.clock = lambda: clock[0]
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    intent = deepcopy(row(client)['recovery'])
    clock[0] = 200.0
    name = enqueue.call_args.args[2]
    recovery.delivered('bad', 'held')  # An unnamed (legacy) delivery changes nothing.
    assert row(client)['recovery_wake']['wake_until'] == 700.0
    # Delivered, but e.g. allowance refused the start: Cloud Tasks names the wake.
    recovery.delivered('bad', 'held', f'projects/p/locations/l/queues/q/tasks/{name}')
    assert row(client)['recovery_wake']['wake_until'] == 320.0
    clock[0] = 300.0
    assert recovery.dispatch('bad', binding.owner_id) == 'pending'
    clock[0] = 321.0
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert enqueue.call_count == 2
    assert row(client)['recovery'] == intent
    recovery.delivered('bad', 'recovered', enqueue.call_args.args[2])  # Only held shortens.
    assert row(client)['recovery_wake']['wake_until'] == 921.0
    stt.assert_not_called()


def test_wake_kill_switch_restores_time_bucketed_wakes(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch, lease='0')
    client, _, binding, _, _, recovery = setup
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert enqueue.call_count == 2
    assert 'recovery_wake' not in row(client)
    recovery.delivered('bad', 'held')
    assert 'recovery_wake' not in row(client)


def test_wake_claim_keeps_the_privacy_fence(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, artifacts, stt, recovery = setup
    token = recovery.protocol.prepare('bad', binding.owner_id, 100)['recovery']['token']
    client.rows[('account_deletions', binding.owner_id)] = {'wipe_status': 'pending'}
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    with pytest.raises(BatchPrivacyBlocked):
        recovery.protocol.claim_wake('bad', token, 100, 600)
    assert recovery.dispatch('bad', binding.owner_id) == 'cancelled'
    enqueue.assert_not_called()
    stt.assert_not_called()


@pytest.mark.parametrize(
    'value,expected', [(None, 600), ('0', 0), ('120', 120), ('3600', 3600), ('119', 600), ('3601', 600), ('x', 600)]
)
def test_recovery_wake_lease_config_is_bounded(monkeypatch, value, expected):
    from config.batch_pipeline import recovery_wake_lease_seconds

    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_WAKE_LEASE_SECONDS', raising=False)
    if value is not None:
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_WAKE_LEASE_SECONDS', value)
    assert recovery_wake_lease_seconds() == expected


def test_enqueue_failure_rearms_the_former_cadence_instead_of_the_full_lease(setup, monkeypatch):
    module, _ = _wake_env(monkeypatch)
    client, _, binding, _, stt, recovery = setup
    monkeypatch.setattr(module, 'enqueue_named_task', Mock(side_effect=RuntimeError('synthetic rejected task')))
    recovery.recover = Mock(return_value='held')  # Inline fallback could not start either.
    assert recovery.dispatch('bad', binding.owner_id) == 'held'
    assert row(client)['recovery_state'] == 'prepared'
    assert row(client)['recovery_wake']['wake_until'] == 100 + 120
    stt.assert_not_called()


def test_stack_harness_accepts_leased_and_legacy_wake_names():
    from testing.sync_cloud_tasks_stack.cloud_tasks import _RECOVERY_TASK_ID

    prefix = 'bpr-prod-' + 'a' * 64 + '-' + 'b' * 32
    assert _RECOVERY_TASK_ID.fullmatch(prefix + '-w1')
    assert _RECOVERY_TASK_ID.fullmatch(prefix + '-15000000')
    assert not _RECOVERY_TASK_ID.fullmatch(prefix + '-wx')


def test_stale_held_delivery_never_shortens_a_newer_wake(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, stt, recovery = setup
    clock = [100.0]
    recovery.clock = lambda: clock[0]
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    first = enqueue.call_args.args[2]
    clock[0] = 701.0  # w1 was lost before delivery; NotFound repairs with w2.
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    assert row(client)['recovery_wake']['seq'] == 2
    clock[0] = 750.0
    recovery.delivered('bad', 'held', first)  # A late duplicate of w1 answers held.
    assert row(client)['recovery_wake']['wake_until'] == 1301.0
    module.named_task_exists.return_value = True
    clock[0] = 900.0
    assert recovery.dispatch('bad', binding.owner_id) == 'pending'  # w2 is still outstanding.
    assert enqueue.call_count == 2
    stt.assert_not_called()


def test_unknown_task_custody_extends_a_bounded_number_of_times(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, stt, recovery = setup
    clock = [100.0]
    recovery.clock = lambda: clock[0]
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    module.named_task_exists.side_effect = PermissionError('synthetic missing tasks.get')
    for attempt in range(1, 4):
        clock[0] += 601
        assert recovery.dispatch('bad', binding.owner_id) == 'pending'
        assert row(client)['recovery_wake']['probe_errors'] == attempt
    clock[0] += 601
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'  # Never stranded.
    assert row(client)['recovery_wake']['seq'] == 2
    assert 'probe_errors' not in row(client)['recovery_wake']
    assert enqueue.call_count == 2
    stt.assert_not_called()


def test_concurrent_sweepers_cannot_both_advance_an_expired_wake(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, _, recovery = setup
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    token = row(client)['recovery']['token']
    assert recovery.protocol.claim_wake('bad', token, 800, 600, expected_seq=1) == 2
    # A second sweeper that inspected seq 1 loses the compare-and-set.
    assert recovery.protocol.claim_wake('bad', token, 1500, 600, expected_seq=1) is None


def test_wake_shortening_keeps_the_privacy_fence(setup, monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, _, recovery = setup
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    before = deepcopy(row(client)['recovery_wake'])
    client.rows[('account_deletions', binding.owner_id)] = {'wipe_status': 'pending'}
    with pytest.raises(BatchPrivacyBlocked):
        recovery.delivered('bad', 'held', enqueue.call_args.args[2])
    assert row(client)['recovery_wake'] == before


def test_asgi_held_delivery_rearms_only_its_named_wake(setup, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import batch_pipeline as routes
    from utils.batch_pipeline.serving import Serving

    module, enqueue = _wake_env(monkeypatch)
    client, store, binding, _, stt, recovery = setup
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    monkeypatch.setattr(module, 'sync_allowed', lambda *args, **kwargs: False)  # Allowance refuses the start.
    service = Serving(store, recovery=recovery)
    monkeypatch.setattr(routes, 'serving_for_stage', lambda stage: service)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.verify_worker] = lambda: 0
    response = TestClient(app).post(
        '/v2/batch-pipeline/recover-quarantine',
        json={'stage': 'prod', 'segment_id': 'bad'},
        headers={'X-CloudTasks-TaskName': f'projects/p/locations/l/queues/q/tasks/{enqueue.call_args.args[2]}'},
    )
    assert response.json() == {'status': 'held'}
    assert row(client)['recovery_wake']['wake_until'] == 100 + 120
    stt.assert_not_called()


def test_extend_never_overrides_a_concurrent_held_rearm(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, _, recovery = setup
    clock = [100.0]
    recovery.clock = lambda: clock[0]
    assert recovery.dispatch('bad', binding.owner_id) == 'queued'
    token = row(client)['recovery']['token']
    clock[0] = 701.0
    # The delivery answers held while the sweep's custody probe is in flight.
    recovery.delivered('bad', 'held', enqueue.call_args.args[2])
    assert row(client)['recovery_wake']['wake_until'] == 821.0
    assert recovery.protocol.extend_wake('bad', token, 1, 701.0, 600) is False
    assert row(client)['recovery_wake']['wake_until'] == 821.0


def _freeze_disabled_snapshot(monkeypatch, recovery, binding):
    """Admit the unit's recovery part while recovery is off for its owner."""
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', '')
    assert recovery.recover('bad', binding.owner_id) == 'disabled'


def test_disabled_snapshot_with_no_paid_intent_refreshes_once_enabled(setup, monkeypatch):
    client, _, binding, _, stt, recovery = setup
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_POLICY_REFRESH_ENABLED', 'false')
    _freeze_disabled_snapshot(monkeypatch, recovery, binding)
    assert row(client)['policy_parts']['recovery']['recovery_enabled'] is False
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    # Kill switch off: the frozen verdict stands even though recovery is now on.
    assert recovery.recover('bad', binding.owner_id) == 'disabled'
    stt.assert_not_called()
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_POLICY_REFRESH_ENABLED')
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert stt.call_count == 1
    assert row(client)['policy_parts']['recovery']['recovery_enabled'] is True
    assert row(client)['policy_part_sources']['recovery'] == 'refreshed'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert stt.call_count == 1


def test_refresh_never_adopts_a_still_disabled_setting(setup, monkeypatch):
    client, _, binding, artifacts, stt, recovery = setup
    _freeze_disabled_snapshot(monkeypatch, recovery, binding)
    recorded = dict(row(client)['policy_parts']['recovery'])
    assert recovery.recover('bad', binding.owner_id) == 'disabled'
    assert row(client)['policy_parts']['recovery'] == recorded
    assert 'policy_part_sources' not in row(client) or row(client)['policy_part_sources'].get('recovery') != 'refreshed'
    stt.assert_not_called()
    artifacts.fetch_audio.assert_not_called()


@pytest.mark.parametrize('change', ['intent', 'failed_held', 'foreign'])
def test_refresh_never_touches_spent_or_foreign_units(setup, monkeypatch, change):
    from database.batch_pipeline_policy import refresh_disabled_recovery

    client, store, binding, _, stt, recovery = setup
    _freeze_disabled_snapshot(monkeypatch, recovery, binding)
    if change == 'intent':
        row(client)['recovery'] = {'token': 'spent', 'epoch': 1, 'privacy_generation': 0}
    elif change == 'failed_held':
        row(client)['recovery_state'] = 'failed_held'
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    owner = 'other-owner' if change == 'foreign' else binding.owner_id
    before = dict(row(client))
    assert refresh_disabled_recovery(store, 'bad', owner) is None
    assert row(client) == before
    stt.assert_not_called()


def test_dispatch_refreshes_disabled_snapshot_before_enqueue(setup, monkeypatch):
    client, _, binding, _, stt, recovery = setup
    _freeze_disabled_snapshot(monkeypatch, recovery, binding)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', binding.owner_id)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', '')
    outcome = recovery.dispatch('bad', binding.owner_id)
    assert outcome != 'disabled'
    assert row(client)['policy_parts']['recovery']['recovery_enabled'] is True


PARTIAL_ACCOUNTING = {
    'seconds': 3,
    'source': 'sync_fresh',
    'updates': {},
    'hour': 'synthetic-hour',
    'completed': False,
    'charged': 0.0,
}


def ledger_row(client, binding):
    return client.rows[('users', binding.owner_id, 'sync_content_ledger', binding.content_id)]


def test_terminally_held_upload_completes_partial_once_without_touching_held_unit(setup):
    client, store, binding, artifacts, stt, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    jobs_before = deepcopy({key: value for key, value in client.rows.items() if key[0].endswith('_jobs')})
    good_before = deepcopy(row(client, 'results', 'good'))
    projection = ProjectionStore(store)
    result, step = projection.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
    assert result == {
        'new_memories': [],
        'updated_memories': [],
        'failed_segments': 1,
        'held_segments': 1,
        'total_segments': 2,
        'errors': [],
        'outcome': 'partial',
    }
    ledger = ledger_row(client, binding)
    assert ledger['status'] == 'partial' and ledger['result'] == result
    assert ledger['usage_committed_seconds'] == 3 and ledger['job_id'] == binding.job_id
    assert step == ([0.0, 3], [101]) and ledger['usage_steps'] == [0.0, 3] and ledger['usage_step_times'] == [101]
    # Paid-once and ordered-head: no provider call, no job/intent/merge write,
    # the parked sibling keeps its receipt, and the held audio is not touched.
    assert {key: value for key, value in client.rows.items() if key[0].endswith('_jobs')} == jobs_before
    assert row(client, 'results', 'good') == good_before
    assert ('batch_pipeline_prod_results', 'bad') not in client.rows
    stt.assert_not_called()
    artifacts.fetch_audio.assert_not_called()
    # Idempotent: a replay reads the same partial and writes nothing.
    writes = sum(len(tx.updates) for tx in client.transactions)
    assert projection.complete_partial(binding, 102, PARTIAL_ACCOUNTING) == (result, step)
    assert sum(len(tx.updates) for tx in client.transactions) == writes
    assert ledger_row(client, binding)['updated_at'] == ledger['updated_at']


@pytest.mark.parametrize('change', ['prepared', 'running', 'enabled_held', 'operator_intent', 'not_ready', 'none'])
def test_partial_waits_while_anything_can_still_change(setup, change):
    client, store, binding, _, stt, _ = setup
    job = row(client)
    job['recovery_state'] = 'failed_held'
    if change in {'prepared', 'running'}:
        job['recovery_state'] = change
    elif change == 'enabled_held':
        job['recovery_state'] = 'held'
        job['policy_parts'] = {'recovery': resolve_stage_policy(binding.owner_id, 'recovery').to_dict()}
        assert job['policy_parts']['recovery']['recovery_enabled'] is True
    elif change == 'operator_intent':
        job['speech_redrive'] = {'state': 'prepared', 'token': 'reviewed'}
    elif change == 'not_ready':
        row(client, 'results', 'good')['projection']['state'] = 'persisted'
    else:
        job.update(state='committed', recovery_state='recovered')
    before = deepcopy(client.rows)
    assert ProjectionStore(store).complete_partial(binding, 101, PARTIAL_ACCOUNTING) is None
    assert client.rows == before
    stt.assert_not_called()


def test_partial_refuses_a_completed_or_foreign_ledger(setup):
    client, store, binding, _, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    ledger_row(client, binding)['job_id'] = 'bp_replacement'
    with pytest.raises(ProjectionBlocked, match='ledger owner'):
        ProjectionStore(store).complete_partial(binding, 101, PARTIAL_ACCOUNTING)
    ledger_row(client, binding).update(job_id=binding.job_id, status='completed')
    before = deepcopy(client.rows)
    assert ProjectionStore(store).complete_partial(binding, 101, PARTIAL_ACCOUNTING) is None
    assert client.rows == before


def test_partial_status_preserves_custody_with_held_span(setup):
    import json
    from pathlib import Path
    from utils.batch_pipeline.intake import durable_status

    client, store, binding, _, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    client.rows[('batch_pipeline_prod_intakes', binding.job_id)] = {
        'owner_id': binding.owner_id,
        'content_id': binding.content_id,
        'segment_ids': list(binding.segment_ids),
        'lane': 'backfill',
        'total_files': 1,
    }
    result, _ = ProjectionStore(store).complete_partial(binding, 101, PARTIAL_ACCOUNTING)
    status = durable_status(store, binding.owner_id, binding.job_id)
    assert status['status'] == 'processing' and status['reason_code'] == 'batch_unit_held'
    assert status['failed_segments'] == 1 and status['successful_segments'] == 1
    assert status['result'] == result and status['poll_after_ms'] == 300000 and status['errors'] == []
    golden = json.loads((Path(__file__).parents[1] / 'fixtures/held_partial_status.json').read_text())
    assert status == golden


def test_deleting_a_projected_sibling_cannot_ack_unresolved_partial_custody(setup):
    from utils.batch_pipeline.intake import _deleted_conversation_status

    client, store, binding, *_ = setup
    row(client)['recovery_state'] = 'failed_held'
    ProjectionStore(store).complete_partial(binding, 101, PARTIAL_ACCOUNTING)
    assert (
        _deleted_conversation_status(
            ledger_row(client, binding), {'lane': 'backfill', 'total_files': 1}, binding.job_id
        )
        is None
    )


def test_recovery_disabled_unit_completes_partial_then_upgrades_after_recovery(setup, monkeypatch):
    client, store, binding, _, stt, recovery = setup
    _freeze_disabled_snapshot(monkeypatch, recovery, binding)
    projection = ProjectionStore(store)
    partial, _ = projection.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
    assert partial['held_segments'] == 1 and ledger_row(client, binding)['status'] == 'partial'
    # Recovery turns on later: the partial ledger still belongs to the batch job,
    # so the one paid recovery runs and the ordinary completion upgrades it.
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert stt.call_count == 1
    result = row(client)['result']
    row(client)['state'] = 'committed'
    client.rows[('batch_pipeline_prod_results', 'bad')] = {
        'protocol_version': 1,
        'segment_id': 'bad',
        'owner_key': owner_key(binding.owner_id),
        'capture_at': 1,
        'previous_segment_id': 'good',
        'late_capture': True,
        'result': result,
        'projection_state': 'pending',
    }
    binding = projection.read('bad')[2]
    session = projection.session('bad', binding, 102)

    def assign(transaction):
        session.prepare(transaction)
        session.speech_seconds = 2
        session.persist(transaction)

    projection.run(assign)
    projection.ready('bad', binding, 103)
    stale = {**PARTIAL_ACCOUNTING, 'seconds': 5.0}
    with pytest.raises(ProjectionBlocked, match='usage accounting changed'):
        projection.complete('bad', binding, 104, stale)
    upgraded = projection.complete('bad', binding, 104, {**stale, 'charged': 3})
    ledger = ledger_row(client, binding)
    assert ledger['status'] == 'completed' and ledger['result'] == upgraded
    assert upgraded['failed_segments'] == 0 and upgraded['total_segments'] == 2
    assert ledger['usage_committed_seconds'] == 5.0 and ledger['usage_steps'] == [0.0, 3, 5.0]
    assert ledger['usage_step_times'] == [101, 104]
    # A held span already settled as partial is never re-partialed after completion.
    assert projection.complete_partial(binding, 105, PARTIAL_ACCOUNTING) is None
    assert stt.call_count == 1


def test_partial_accounting_charges_only_the_remainder(setup, monkeypatch):
    from database import hourly_usage_updates, llm_usage

    client, store, binding, _, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    charged = []
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'synthetic-plan')
    monkeypatch.setattr(
        hourly_usage_updates,
        'prepare_hourly_usage_updates',
        lambda stamp, counts, *args, **kwargs: charged.append(counts) or {'synthetic': counts},
    )
    projection = ProjectionStore(store)
    assert projection.prepare_accounting(binding, 100) is None
    accounting = projection.prepare_accounting(binding, 100, held=True)
    assert accounting['seconds'] == 3 and accounting['charged'] == 0.0
    assert charged == [{'transcription_seconds': 3, 'speech_seconds': 3}]
    ledger_row(client, binding).update(status='partial', usage_committed_seconds=3)
    row(client, 'results', 'good')['projection']['speech_seconds'] = 8
    again = projection.prepare_accounting(binding, 100, held=True)
    assert again['charged'] == 3 and charged[-1] == {'transcription_seconds': 5, 'speech_seconds': 5}


def test_held_sweep_completes_each_upload_once_and_contains_failures(setup, monkeypatch):
    from utils import fair_use
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, stt, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    # The first fair-use write fails after the partial committed (Redis outage).
    monkeypatch.setattr(fair_use, 'record_speech_ms', Mock(side_effect=[RuntimeError('synthetic redis'), None]))
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    real_accounting = projector.store.prepare_accounting

    def accounting(target, now, *, held=False):
        assert held
        if target.content_id != binding.content_id:
            return real_accounting(target, now, held=held)
        return dict(PARTIAL_ACCOUNTING)

    projector.store.prepare_accounting = accounting
    foreign = {'projection_binding': {**row(client)['projection_binding'], 'content_id': 'foreign'}}
    page = [('bad', row(client)), ('bad-sibling', deepcopy(row(client))), ('foreign', foreign), ('broken', {})]
    fetch = Mock(side_effect=[page[:4], page, page])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', fetch)
    # Same upload once; a foreign ledger is never charged; a malformed row is contained.
    # Page reads: 4 examined rows + two S=2 attempts (5 reads/sibling + 7).
    assert projector.sweep_held(limit=4) == {
        'partial': 0,
        'waiting': 1,
        'error': 2,
        'units': 4,
        'reads': 40,
        'more': 1,
        'pages': 1,
    }
    assert ledger_row(client, binding)['status'] == 'partial'
    assert projector.held_after == 'broken'
    writes = sum(len(tx.updates) for tx in client.transactions)
    # A short page wraps the cursor but is still the same pass: the attempted
    # uploads stay deduped, so this segment reads rows without re-attempting.
    assert projector.sweep_held(limit=5) == {
        'partial': 0,
        'waiting': 0,
        'error': 1,
        'units': 4,
        'reads': 6,
        'more': 0,
        'pages': 1,
    }
    assert projector.held_after is None
    assert sum(len(tx.updates) for tx in client.transactions) == writes
    # The next call is a fresh pass: the replay re-attempted the upload, wrote
    # nothing new and re-issued the same durable fair-use step, so the lost
    # charge lands exactly once.
    assert projector.sweep_held(limit=5) == {
        'partial': 1,
        'waiting': 1,
        'error': 1,
        'units': 4,
        'reads': 40,
        'more': 0,
        'pages': 1,
    }
    assert sum(len(tx.updates) for tx in client.transactions) == writes
    keys = [(call.args[1], call.kwargs['idempotency_key']) for call in fair_use.record_speech_ms.call_args_list]
    assert keys == [(3000, 'content'), (3000, 'content')]
    stt.assert_not_called()


def held_unit_rows(client, count, *, duplicate_at=()):
    """Synthetic held page rows in document order; ``duplicate_at`` repeats a
    content id so a pass's upload dedupe is provable across pages."""
    rows = []
    for index in range(count):
        job = deepcopy(row(client))
        duplicate = next((d for d in duplicate_at if d[0] == index), None)
        job['projection_binding'] = {
            **job['projection_binding'],
            'content_id': f'upload-{duplicate[1] if duplicate else index}',
        }
        rows.append((f'unit-{index:04d}', job))
    return rows


def test_full_pages_chain_into_one_pass_and_attempt_each_upload_once(setup, monkeypatch):
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    attempts = []
    monkeypatch.setattr(projector, 'complete_held', lambda b: attempts.append(b.content_id) or None)
    rows = held_unit_rows(client, 8, duplicate_at=((4, 1),))
    pages = Mock(side_effect=[rows[0:3], rows[3:6], rows[6:8]])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    counts = projector.sweep_held(3, deadline=1e12)
    # Two full pages schedule the third immediately: one call, three fetches.
    assert pages.call_count == 3
    assert counts == {'partial': 0, 'waiting': 7, 'error': 0, 'units': 8, 'reads': 129, 'more': 0, 'pages': 3}
    # The unit repeated across pages is one upload: one attempt for the pass.
    assert attempts == [f'upload-{index}' for index in (0, 1, 2, 3, 5, 6, 7)]
    assert projector.held_after is None


def test_restarted_instance_resumes_the_held_pass_from_the_durable_cursor(setup, monkeypatch):
    """bp_2ba4592b: instances restart far more often than a pass wraps; the
    next instance must resume where the last one stopped, not at page one."""
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    rows = held_unit_rows(client, 4)
    pages = Mock(side_effect=[rows[0:2], rows[2:4]])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    first = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(first, 'complete_held', lambda b: None)
    assert first.sweep_held(2, max_pages=1)['more'] == 1
    restarted = Projector(store, artifacts.load_result, clock=lambda: 102)
    monkeypatch.setattr(restarted, 'complete_held', lambda b: None)
    assert restarted.held_after is None
    assert restarted.sweep_held(2, max_pages=1)['pages'] == 1
    assert pages.call_args_list[1].kwargs['after_id'] == 'unit-0001'
    assert restarted.held_after == 'unit-0003'
    # A pass another instance wrapped starts fresh here, dedupe included.
    restarted.held_pass_seen.add(('stale', 'upload'))
    from database.batch_pipeline_projection_release import HELD_PARTIAL_CURSOR_KEY, save_release_cursor

    save_release_cursor(restarted.store, None, 103, key=HELD_PARTIAL_CURSOR_KEY)
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', Mock(return_value=[]))
    restarted.sweep_held(2)
    assert restarted.held_pass_seen == set()


def test_peer_wrap_and_advance_drops_dedupe_from_the_previous_pass(setup, monkeypatch):
    from database.batch_pipeline_projection_release import HELD_PARTIAL_CURSOR_KEY, save_release_cursor
    from utils.batch_pipeline.projection import Projector

    client, store, _, artifacts, _, _ = setup
    rows = held_unit_rows(client, 3)

    def candidates(_client, _namespace, limit, *, after_id):
        return [(key, row) for key, row in rows if after_id is None or key > after_id][:limit]

    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', candidates)
    first = Projector(store, artifacts.load_result, clock=lambda: 101)
    peer = Projector(store, artifacts.load_result, clock=lambda: 102)
    attempts = []
    monkeypatch.setattr(first, 'complete_held', lambda binding: attempts.append(binding.content_id))
    monkeypatch.setattr(peer, 'complete_held', lambda binding: None)
    save_release_cursor(first.store, 'unit-0000', 100, key=HELD_PARTIAL_CURSOR_KEY)

    first.sweep_held(1)
    peer.sweep_held(1)
    peer.sweep_held(1)
    peer.sweep_held(1)
    assert peer.held_after == 'unit-0000'
    first.sweep_held(1)

    assert attempts == ['upload-1', 'upload-1']


def test_a_failed_cursor_save_keeps_the_in_memory_cursor(setup, monkeypatch):
    """A lost durable write must not send the next segment back to the stale cursor."""
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    rows = held_unit_rows(client, 4)
    pages = Mock(side_effect=[rows[0:2], rows[2:4]])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    saves = Mock(side_effect=[None, {'after_id': 'unit-0003'}])
    monkeypatch.setattr('database.batch_pipeline_projection_release.advance_held_partial_cursor', saves)
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda b: None)
    projector.sweep_held(2, max_pages=1)
    projector.sweep_held(2, max_pages=1)
    assert pages.call_args_list[1].kwargs['after_id'] == 'unit-0001'
    assert saves.call_args_list[1].args[2] == 'unit-0003'


def test_failed_cursor_load_keeps_local_progress_until_the_baseline_is_readable(setup, monkeypatch):
    from database import batch_pipeline_projection_release as cursors
    from utils.batch_pipeline.projection import Projector

    client, store, _, artifacts, _, _ = setup
    rows = held_unit_rows(client, 6)
    pages = Mock(side_effect=[rows[:2], rows[2:4], rows[4:]])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    load = cursors.load_held_partial_cursor
    read = Mock(side_effect=lambda projection_store: None if read.call_count == 2 else load(projection_store))
    monkeypatch.setattr(cursors, 'load_held_partial_cursor', read)
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda binding: None)

    projector.sweep_held(2, max_pages=1)
    projector.sweep_held(2, max_pages=1)
    assert projector.held_after == 'unit-0003'
    assert load(projector.store)['after_id'] == 'unit-0001'
    projector.sweep_held(2, max_pages=1)

    assert [call.kwargs['after_id'] for call in pages.call_args_list] == [None, 'unit-0001', 'unit-0003']
    assert load(projector.store)['after_id'] == 'unit-0005'


def test_first_successful_read_of_missing_checkpoint_keeps_local_progress(setup, monkeypatch):
    from database import batch_pipeline_projection_release as cursors
    from utils.batch_pipeline.projection import Projector

    client, store, _, artifacts, _, _ = setup
    rows = held_unit_rows(client, 4)
    pages = Mock(side_effect=[rows[:2], rows[2:]])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    load = cursors.load_held_partial_cursor
    monkeypatch.setattr(cursors, 'load_held_partial_cursor', Mock(side_effect=[None, {}]))
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda binding: None)

    first = projector.sweep_held(2, max_pages=1)
    assert projector.held_after == 'unit-0001'
    assert load(projector.store) == {}
    second = projector.sweep_held(2, max_pages=1)

    assert pages.call_args_list[1].kwargs['after_id'] == 'unit-0001'
    assert first['reads'] == 37  # Two units, two attempts, and the failed lookup.
    assert second['reads'] == 38  # The lookup and the checkpoint transaction are both charged.
    assert load(projector.store)['after_id'] == 'unit-0003'


@pytest.mark.parametrize('start', ['unit-0001', None])
def test_rejected_cursor_wrap_is_reported_as_unconfirmed(setup, monkeypatch, start):
    from database import batch_pipeline_projection_release as cursors
    from utils.batch_pipeline.projection import Projector

    client, store, _, artifacts, _, _ = setup
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    baseline = cursors.advance_held_partial_cursor(projector.store, {}, start, 100)
    assert baseline is not None
    monkeypatch.setattr(projector, 'complete_held', lambda binding: None)
    rows = held_unit_rows(client, 1)

    def candidates(*args, **kwargs):
        assert cursors.advance_held_partial_cursor(projector.store, baseline, 'unit-0003', 101)
        return rows

    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', candidates)
    counts = projector.sweep_held(2, max_pages=1)

    assert counts['more'] == 0
    assert counts['wrap_unconfirmed'] == 1
    assert cursors.load_held_partial_cursor(projector.store)['after_id'] == 'unit-0003'


def test_cursor_writes_reject_late_advances_and_wraps_even_at_a_repeated_id(setup):
    from database.batch_pipeline_projection_release import advance_held_partial_cursor, load_held_partial_cursor

    _, store, _, _, _, _ = setup
    projection_store = ProjectionStore(store)
    missing = load_held_partial_cursor(projection_store)
    assert missing == {}
    first = advance_held_partial_cursor(projection_store, missing, 'a', 101)
    assert first is not None
    assert advance_held_partial_cursor(projection_store, missing, 'b', 101) is None
    wrapped = advance_held_partial_cursor(projection_store, first, None, 101)
    assert wrapped is not None
    repeated = advance_held_partial_cursor(projection_store, wrapped, 'a', 101)
    assert repeated is not None
    assert advance_held_partial_cursor(projection_store, first, None, 101) is None
    assert load_held_partial_cursor(projection_store) == repeated


def test_pass_deadline_stops_between_pages_and_keeps_the_cursor(setup, monkeypatch):
    from utils.batch_pipeline import projection as projection_module
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda b: None)
    rows = held_unit_rows(client, 4)
    pages = Mock(side_effect=[rows[0:2], rows[2:4], rows[0:2], []])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    monotonic = Mock(side_effect=[105.0, 115.0, 125.0, 135.0])
    monkeypatch.setattr(projection_module, 'time', SimpleNamespace(monotonic=monotonic, time=lambda: 101))
    counts = projector.sweep_held(2, deadline=110.0)
    # The first page ran before the deadline, the second after it: two fetches
    # only, with the cursor left on the second page's last unit.
    assert pages.call_count == 2
    assert counts == {'partial': 0, 'waiting': 4, 'error': 0, 'units': 4, 'reads': 74, 'more': 1, 'pages': 2}
    assert projector.held_after == 'unit-0003'
    resumed = projector.sweep_held(2, deadline=1e12)
    # The resumed segment is the same pass: both uploads stay deduped, so its
    # page reads rows without re-attempting, then the short page wraps.
    assert pages.call_count == 4
    assert resumed == {'partial': 0, 'waiting': 0, 'error': 0, 'units': 2, 'reads': 4, 'more': 0, 'pages': 2}


def test_page_budget_caps_a_pass_at_max_pages(setup, monkeypatch):
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda b: None)
    rows = held_unit_rows(client, 10)
    pages = Mock(side_effect=[rows[0:2], rows[2:4], rows[4:6], rows[6:8], rows[8:10]])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    counts = projector.sweep_held(2, deadline=1e12, max_pages=3)
    assert pages.call_count == 3
    assert counts == {'partial': 0, 'waiting': 6, 'error': 0, 'units': 6, 'reads': 110, 'more': 1, 'pages': 3}


def test_max_pages_alone_chains_full_pages(setup, monkeypatch):
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda b: None)
    rows = held_unit_rows(client, 8)
    pages = Mock(side_effect=[rows[0:2], rows[2:4], rows[4:6], rows[6:8], []])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    # No deadline: the page budget alone must still chain the pass.
    counts = projector.sweep_held(2, max_pages=3)
    assert pages.call_count == 3
    assert counts == {'partial': 0, 'waiting': 6, 'error': 0, 'units': 6, 'reads': 110, 'more': 1, 'pages': 3}


def test_failed_fetch_ends_the_segment_with_its_pages_charged(setup, monkeypatch):
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda b: None)
    rows = held_unit_rows(client, 4)
    pages = Mock(side_effect=[rows[0:2], RuntimeError('synthetic fetch failure'), rows[2:4], []])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    counts = projector.sweep_held(2, deadline=1e12)
    # The failed fetch raises nothing and charges the page already served, so
    # the caller's read budget sees it; the cursor stays resumable.
    assert pages.call_count == 2
    assert counts == {'partial': 0, 'waiting': 2, 'error': 0, 'units': 2, 'reads': 38, 'more': 1, 'pages': 1}
    assert projector.held_after == 'unit-0001'
    resumed = projector.sweep_held(2, deadline=1e12)
    assert pages.call_count == 4
    assert resumed == {'partial': 0, 'waiting': 2, 'error': 0, 'units': 2, 'reads': 38, 'more': 0, 'pages': 2}


def test_a_full_pass_over_a_large_backlog_finishes_within_the_tick_bound(setup, monkeypatch):
    from utils.batch_pipeline import projection as projection_module
    from utils.batch_pipeline.projection import HELD_PARTIAL_PAGE, Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda b: None)
    rows = held_unit_rows(client, 200)
    pages = Mock(side_effect=[rows[offset : offset + HELD_PARTIAL_PAGE] for offset in range(0, 200, HELD_PARTIAL_PAGE)])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    tick = iter(float(second) for second in range(0, 60))  # one simulated second per page
    monkeypatch.setattr(projection_module, 'time', SimpleNamespace(monotonic=lambda: next(tick), time=lambda: 101))
    counts = projector.sweep_held(deadline=20.0)
    # 200 units at the production page size: 7 fetches (6 full, 1 short) in 6
    # simulated seconds, inside a 20 s tick budget.
    assert pages.call_count == 7
    assert counts['units'] == 200 and counts['more'] == 0 and counts['error'] == 0
    assert counts['waiting'] == 200 and counts['reads'] == 200 + 200 * 17 + 2
    assert projector.held_after is None


def test_unit_failures_never_stop_a_multi_page_pass(setup, monkeypatch):
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)

    def flaky(binding):
        if int(binding.content_id.rsplit('-', 1)[1]) % 2 == 0:
            raise TimeoutError('synthetic page-mate failure')
        return None

    monkeypatch.setattr(projector, 'complete_held', flaky)
    rows = held_unit_rows(client, 6)
    pages = Mock(side_effect=[rows[0:3], rows[3:6], []])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    counts = projector.sweep_held(3, deadline=1e12)
    # Every even unit failed — still charged for its reads — and the pass
    # served both pages to the end.
    assert pages.call_count == 3
    assert counts == {'partial': 0, 'waiting': 3, 'error': 3, 'units': 6, 'reads': 110, 'more': 0, 'pages': 3}


def test_attempt_charge_floors_at_the_measured_single_upload_worst(setup, monkeypatch):
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    monkeypatch.setattr(projector, 'complete_held', lambda b: None)
    solo = deepcopy(row(client))
    solo['projection_binding'] = {**solo['projection_binding'], 'segment_ids': ['solo-unit']}
    pages = Mock(side_effect=[[('solo-unit', solo)], []])
    monkeypatch.setattr('utils.batch_pipeline.projection.held_candidates', pages)
    counts = projector.sweep_held(2, deadline=1e12)
    # One examined row plus a 16-read attempt charge: the formula's 5 x 1 + 7
    # must never undercut the measured per-attempt worst case. The short page
    # wraps the scan in the same call.
    assert pages.call_count == 1
    assert counts == {'partial': 0, 'waiting': 1, 'error': 0, 'units': 1, 'reads': 19, 'more': 0, 'pages': 1}


@pytest.mark.parametrize('change', ['speech_redrive', 'recovery_enabled'])
def test_unfinished_held_unit_is_never_accounted_or_charged(setup, monkeypatch, change):
    from utils import fair_use
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    job = row(client)
    if change == 'speech_redrive':
        job.update(recovery_state='failed_held', speech_redrive={'state': 'running', 'token': 'reviewed'})
    else:
        job['policy_parts'] = {'recovery': resolve_stage_policy(binding.owner_id, 'recovery').to_dict()}
    monkeypatch.setattr(fair_use, 'record_speech_ms', Mock())
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    before = deepcopy(client.rows)
    assert projector.store.prepare_accounting(binding, 101, held=True) is None
    assert projector.complete_held(binding) is None
    fair_use.record_speech_ms.assert_not_called()
    assert client.rows == before


def test_fair_use_charge_after_partial_uses_a_distinct_once_key(monkeypatch):
    from utils import fair_use
    from utils.batch_pipeline.projection import record_speech

    calls = []
    monkeypatch.setattr(fair_use, 'record_speech_ms', lambda *args, **kwargs: calls.append((args, kwargs)))
    binding = ProjectionBinding('synthetic-owner', 'bp_upload', 'content', ('bad', 'good'))
    record_speech(binding, {'seconds': 3, 'source': 'sync_fresh', 'completed': False}, 100)
    calls.clear()
    # After a partial at 3 s (stored steps [0, 3]) the upgrade re-issues the base
    # step under its own key, then the remainder: a base lost to a Redis failure
    # after the partial commit still lands, and one that landed is a SET NX no-op.
    record_speech(
        binding, {'seconds': 5, 'source': 'sync_fresh', 'completed': False, 'steps': [0.0, 3], 'step_times': [90]}, 100
    )
    assert [(args[1], kwargs['idempotency_key']) for args, kwargs in calls] == [
        (3000, 'content'),
        (2000, 'content:3000'),
    ]
    calls.clear()
    record_speech(
        binding, {'seconds': 5, 'source': 'sync_fresh', 'completed': True, 'steps': [0.0, 3], 'step_times': [90]}, 100
    )
    assert calls == []


def test_expired_or_unknown_age_step_is_never_readmitted(monkeypatch):
    from utils import fair_use
    from utils.batch_pipeline.projection import record_speech_steps, reissue_window_seconds

    calls = []
    monkeypatch.setattr(fair_use, 'record_speech_ms', lambda *args, **kwargs: calls.append(kwargs['idempotency_key']))
    binding = ProjectionBinding('synthetic-owner', 'bp_upload', 'content', ('bad', 'good'))
    now = 10 * 86400.0
    window = reissue_window_seconds()
    assert 0 < window < fair_use.FAIR_USE_REDIS_RETENTION_SECONDS
    # A unit held past the once-key TTL: its old step stays out, the fresh one lands.
    record_speech_steps(binding, 'sync_fresh', [0.0, 3, 5], [now - window - 1, now], now)
    assert calls == ['content:3000']
    calls.clear()
    # A legacy partial without commit times: never re-issued.
    record_speech_steps(binding, 'sync_fresh', [0.0, 3], [None], now)
    assert calls == []


def test_lost_base_charge_lands_after_a_newer_partial_step(setup, monkeypatch):
    from utils import fair_use
    from utils.batch_pipeline.projection import Projector

    client, store, binding, artifacts, _, _ = setup
    row(client)['recovery_state'] = 'failed_held'
    landed = {}

    def once(uid, ms, source, idempotency_key, raise_on_error):
        if fail[0]:
            fail[0] = False
            raise RuntimeError('synthetic redis')
        landed.setdefault(idempotency_key, ms)

    fail = [True]
    monkeypatch.setattr(fair_use, 'record_speech_ms', once)
    projector = Projector(store, artifacts.load_result, clock=lambda: 101)
    projector.store.prepare_accounting = lambda target, now, held=False: {
        **PARTIAL_ACCOUNTING,
        'charged': 0.0,
        'steps': [0.0],
    }
    with pytest.raises(RuntimeError):
        projector.complete_held(binding)
    # The partial committed (0 -> 3) but its fair-use write was lost. A newer
    # step (3 -> 5) commits next: both keys land, base included.
    assert ledger_row(client, binding)['usage_steps'] == [0.0, 3]
    # Stand in for an earlier partial over a wider held span, so this pass rewrites it.
    ledger_row(client, binding)['result'] = {**ledger_row(client, binding)['result'], 'superseded_segments': 1}
    row(client, 'results', 'good')['projection']['speech_seconds'] = 5
    projector.store.prepare_accounting = lambda target, now, held=False: {
        **PARTIAL_ACCOUNTING,
        'seconds': 5,
        'charged': 3,
        'steps': [0.0, 3],
    }
    assert projector.complete_held(binding) is not None
    assert ledger_row(client, binding)['usage_steps'] == [0.0, 3, 5]
    assert landed == {'content': 3000, 'content:3000': 2000}


@pytest.mark.parametrize('access', ['capped', 'byok', 'reviewer', 'paid', 'kill_off'])
def test_default_on_quarantine_allowance_preserves_custody_and_funding(setup, monkeypatch, access):
    from utils import stt_cap_dispatch as cap

    client, store, binding, artifacts, stt, recovery = setup
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'false' if access == 'kill_off' else 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')
    if access == 'byok':
        row(client)['policy'] = {'provider_reason': 'byok'}
    resolver = Mock(
        return_value=SimpleNamespace(managed=access in {'reviewer', 'paid'}, reason='plan_allowance_exhausted')
    )
    monkeypatch.setattr(cap, 'funded_allowance', resolver)
    result = recovery.recover('bad', binding.owner_id)
    assert stt.call_count == (0 if access == 'capped' else 1)
    if access == 'capped':
        assert result == 'held' and row(client)['recovery_state'] == 'prepared'
    if access in {'byok', 'kill_off'}:
        resolver.assert_not_called()


class _CandidateQuery:
    """Evaluates the ==/in filters, __name__ order, cursor and limit recovery_candidates uses."""

    def __init__(self, docs, filters=(), after=None, count=None):
        self.docs, self.filters, self.after, self.count = docs, filters, after, count

    def where(self, field, op, value):
        assert op in {'==', 'in'}
        return _CandidateQuery(self.docs, (*self.filters, (field, op, value)), self.after, self.count)

    def order_by(self, field):
        assert field == '__name__'
        return self

    def document(self, doc_id):
        return doc_id

    def start_after(self, cursor):
        return _CandidateQuery(self.docs, self.filters, cursor['__name__'], self.count)

    def limit(self, count):
        return _CandidateQuery(self.docs, self.filters, self.after, count)

    def stream(self):
        rows = [
            SimpleNamespace(id=doc_id, to_dict=lambda data=data: dict(data))
            for doc_id, data in sorted(self.docs.items())
            if (self.after is None or doc_id > self.after)
            and all(data.get(f) == v if op == '==' else data.get(f) in v for f, op, v in self.filters)
        ]
        return iter(rows[: self.count])


def test_recovery_candidates_skip_committed_units_held_by_projection():
    """A quarantine-held projection marks its committed job recovery_state=held for the
    held-partial scan. prepare() refuses any job that is not quarantined, so such jobs
    must not fill the recovery dispatch page ahead of real quarantined units."""
    from database.batch_pipeline_quarantine_recovery import recovery_candidates

    docs = {f'c-{index:03d}': {'owner_id': 'o', 'state': 'committed', 'recovery_state': 'held'} for index in range(80)}
    docs['q-held'] = {'owner_id': 'o', 'state': 'quarantined', 'recovery_state': 'held'}
    docs['q-prepared'] = {'owner_id': 'o', 'state': 'quarantined', 'recovery_state': 'prepared'}
    docs['q-failed'] = {'owner_id': 'o', 'state': 'quarantined', 'recovery_state': 'failed_held'}
    client = SimpleNamespace(collection=lambda name: _CandidateQuery(docs))
    assert recovery_candidates(client, 'test', None, limit=64) == [('q-held', 'o'), ('q-prepared', 'o')]
    assert recovery_candidates(client, 'test', 'o', limit=64) == [('q-held', 'o'), ('q-prepared', 'o')]
    assert recovery_candidates(client, 'test', None, limit=64, after_id='q-held') == [('q-prepared', 'o')]


LEGACY_ENQUEUED_AT = 1795161600.0  # 2026-11-20T08:00Z, before the 2026-12-01 rollover


def _legacy_decisions():
    from utils.observability.stt_cap_dispatch import DISPATCH_DECISIONS

    return DISPATCH_DECISIONS.labels('batch_quarantine', 'allowed', 'legacy_period')._value.get()


def test_legacy_recovery_pass_counts_its_waiver_once(setup, monkeypatch):
    """SCA-6157 F7: the pre-download and pre-call allowance checks share one legacy decision."""
    from utils.batch_pipeline import quarantine_recovery as module

    client, _, binding, _, stt, recovery = setup
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    funding = Mock(return_value=False)
    monkeypatch.setattr(module, 'sync_allowed', funding)
    before = _legacy_decisions()
    recovery.recover('bad', binding.owner_id)
    stt.assert_called_once()
    funding.assert_not_called()
    assert _legacy_decisions() == before + 1


@pytest.mark.parametrize('redriven', [False, True])
def test_prepare_rearms_only_a_settled_intent_from_an_earlier_redrive(setup, redriven):
    client, _, binding, _, stt, recovery = setup
    job = row(client)
    job['recovery'] = {'epoch': 1, 'token': 'a' * 32, 'privacy_generation': 0, 'settled_at': 60}
    job['quarantined_at'] = 90
    if redriven:
        job['held_requeued_at'] = 80
    prepared = recovery.protocol.prepare('bad', binding.owner_id, 100)
    if redriven:
        assert prepared['recovery_state'] == 'prepared'
        assert prepared['recovery']['epoch'] == 2
        assert prepared['recovery']['token'] != 'a' * 32
    else:
        assert prepared is None
    stt.assert_not_called()


def test_park_removes_quarantine_without_spending_and_operator_can_requeue(setup, monkeypatch):
    from database import batch_pipeline_store

    # StrictFirestore exercises the transaction while the ordered frontier query
    # supplies the same scalar that scheduler admission uses in production.
    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *_: 0.0)
    client, _, binding, _, stt, recovery = setup
    uri = 'gs://based-hardware-batch-pipeline-staging/synthetic.enc#1'
    row(client).update(audio_uri=uri, enqueued_at=10, quarantined_at=20)
    assert not recovery.protocol.park_quarantined('bad', 100, before=20)
    assert recovery.protocol.park_quarantined('bad', 100, before=21)
    assert row(client)['state'] == 'quarantine_parked'
    assert row(client)['recovery_state'] == 'parked'
    assert row(client)['audio_uri'] == uri
    assert recovery.protocol.prepare('bad', binding.owner_id, 100) is None
    assert recovery.protocol.requeue_quarantined('bad', 101)
    assert row(client)['state'] == 'ready'
    assert row(client)['audio_uri'] == uri
    stt.assert_not_called()


@pytest.mark.parametrize('during_download', [True, False])
def test_retained_native_redrive_never_spends_or_cancels(setup, during_download):
    client, _, binding, artifacts, stt, recovery = setup
    row(client)['projection_binding'].update(native_record=True, target_conversation_id='record')
    target = ('users', binding.owner_id, 'conversations', 'record')
    client.rows[target] = {'record_audio_closed': True}

    def tag(*args, **kwargs):
        client.rows[target]['retained_without_transcription_at'] = None
        return b'synthetic'

    if during_download:
        artifacts.fetch_audio.side_effect = tag
    else:
        tag()
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert artifacts.fetch_audio.call_count == int(during_download)
    stt.assert_not_called()
    artifacts.persist_recovery_result.assert_not_called()
    assert row(client)['audio_uri'] == 'gs://synthetic/audio'
    assert row(client)['recovery_state'] in {'prepared', 'held'}


def park_bad(setup, monkeypatch):
    """Park the held unit the way the recovery pass does."""
    from database import batch_pipeline_store, hourly_usage_updates, llm_usage

    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *_: 0.0)
    # Usage rows are out of scope here, and the strict fixture does not model their merge writes.
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'synthetic-plan')
    monkeypatch.setattr(hourly_usage_updates, 'prepare_hourly_usage_updates', lambda *args, **kwargs: {})
    client, _, _, _, _, recovery = setup
    row(client).update(
        audio_uri='gs://based-hardware-batch-pipeline-staging/synthetic.enc#1', enqueued_at=10, quarantined_at=20
    )
    assert recovery.protocol.park_quarantined('bad', 100, before=21)
    row(client, 'results', 'good')['projection_state'] = 'persisted'


def unpinned(job):
    """The job without the stage policy any projection read pins on it."""
    return {key: value for key, value in job.items() if key not in ('policy_parts', 'policy_part_sources')}


def parked_projector(setup):
    from utils.batch_pipeline.projection import Projector

    _, store, _, artifacts, _, _ = setup
    return Projector(store, artifacts.load_result, clock=lambda: 101)


def test_a_piece_finishing_beside_a_parked_one_settles_the_upload_once(setup, monkeypatch):
    client, store, binding, artifacts, stt, _ = setup
    park_bad(setup, monkeypatch)
    parked = unpinned(deepcopy(row(client)))
    projector = parked_projector(setup)

    assert projector.complete_content('good', binding) is None

    ledger = deepcopy(ledger_row(client, binding))
    assert ledger['status'] == 'partial' and ledger['usage_committed_seconds'] == 3
    assert row(client, 'results', 'good')['projection_state'] == 'ready'
    assert unpinned(row(client)) == parked
    stt.assert_not_called()
    artifacts.fetch_audio.assert_not_called()
    # A replay reads the same partial, and the follow-up pass now finds nothing to do.
    assert projector.complete_content('good', binding) is None
    assert ledger_row(client, binding) == ledger


@pytest.mark.parametrize('blocker', ['recoverable_sibling', 'operator_intent'])
def test_a_parked_upload_waits_while_something_can_still_change(setup, monkeypatch, blocker):
    client, store, binding, _, _, _ = setup
    park_bad(setup, monkeypatch)
    if blocker == 'operator_intent':
        row(client)['speech_redrive'] = {'state': 'prepared', 'token': 'reviewed'}
    else:
        three = replace(binding, segment_ids=(*binding.segment_ids, 'other'))
        for sid in binding.segment_ids:
            row(client, sid=sid)['projection_binding'] = asdict(three)
        client.rows[('batch_pipeline_prod_jobs', 'other')] = {
            **deepcopy(row(client)),
            'segment_id': 'other',
            'state': 'quarantined',
            'recovery_state': 'held',
            'policy_parts': {'recovery': resolve_stage_policy(binding.owner_id, 'recovery').to_dict()},
        }
        ledger_row(client, binding)['batch_pipeline']['segment_ids'] = list(three.segment_ids)
        binding = three

    assert parked_projector(setup).complete_content('good', binding) is None

    assert ledger_row(client, binding)['status'] == 'processing'


def test_a_failed_parked_settlement_changes_nothing(setup, monkeypatch):
    client, _, binding, _, _, _ = setup
    park_bad(setup, monkeypatch)
    projector = parked_projector(setup)
    monkeypatch.setattr(projector, 'complete_held', Mock(side_effect=RuntimeError('synthetic')))
    before = deepcopy(client.rows)

    assert projector.complete_content('good', binding) is None

    changed = [key for key, value in client.rows.items() if unpinned(value) != unpinned(before.get(key, {}))]
    assert changed == []
    projector.complete_held.assert_called_once()


def test_the_followup_precheck_lets_an_unsettled_parked_upload_through(setup, monkeypatch):
    from database.batch_pipeline_projection_hold import completion_cannot_progress, hold_fields

    client, _, binding, _, _, _ = setup
    park_bad(setup, monkeypatch)
    # Only async follow-ups are prechecked.
    policy = {**resolve_stage_policy(binding.owner_id, 'projection').to_dict(), 'async_projection': True}
    row(client, sid='good')['policy_parts'] = {'projection': policy}

    def rows():
        return {
            sid: (row(client, sid=sid), client.rows.get(('batch_pipeline_prod_results', sid), {}))
            for sid in ('bad', 'good')
        }

    assert completion_cannot_progress(client, binding, rows(), Mock(), 101) is False
    # A ready row whose clocks are already current still owes the settlement.
    row(client, 'results', 'good').update(hold_fields(row(client, 'results', 'good'), 101, async_projection=True))
    assert hold_fields(row(client, 'results', 'good'), 102, async_projection=True) == {}
    assert completion_cannot_progress(client, binding, rows(), Mock(), 102) is False
    parked_projector(setup).complete_content('good', binding)
    assert completion_cannot_progress(client, binding, rows(), Mock(), 102) is True


def test_the_parked_piece_completing_later_charges_only_the_difference(setup, monkeypatch):
    client, _, binding, _, _, recovery = setup
    park_bad(setup, monkeypatch)
    parked_projector(setup).complete_content('good', binding)
    # A partial ledger does not stop the parked piece being picked up again.
    assert recovery.protocol.requeue_quarantined('bad', 102) is not None
    row(client).update(state='committed', recovery_state='recovered', result={'outcome': 'success'})
    client.rows[('batch_pipeline_prod_results', 'bad')] = {
        'projection': {'state': 'ready', 'speech_seconds': 2, 'conversation_id': None, 'created': False}
    }
    accounting = ProjectionStore(setup[1]).prepare_accounting(binding, 103)
    assert accounting['seconds'] == 5 and accounting['charged'] == 3


@pytest.mark.parametrize('now, counted', [(10_000, 3), (400_000, 0)])
def test_old_speech_in_a_partial_upload_stays_out_of_fair_use(setup, monkeypatch, now, counted):
    client, store, binding, _, _, _ = setup
    park_bad(setup, monkeypatch)
    projection = ProjectionStore(store)
    accounting = projection.prepare_accounting(binding, now, held=True)
    # Usage is charged as before; only the live fair-use windows skip old speech.
    assert accounting['seconds'] == 3 and accounting['fair_use_seconds'] == counted
    # The later completion of that partial leaves the old speech out too.
    ledger_row(client, binding).update(status='partial', usage_committed_seconds=3, usage_steps=[0.0])
    client.rows[('batch_pipeline_prod_results', 'bad')] = {'projection': {'state': 'ready', 'speech_seconds': 2}}
    later = projection.prepare_accounting(binding, now)
    assert later['seconds'] == 5 and later['fair_use_seconds'] == (5 if counted else 0)
