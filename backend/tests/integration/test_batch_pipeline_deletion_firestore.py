"""Synthetic deletion races against real loopback Firestore, never cloud data."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import os
import uuid
from unittest.mock import Mock

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from config.policy import BatchUnitPolicy, RecoveryPolicy
from database.batch_pipeline_intake import admit
from database.batch_pipeline_privacy import (
    BatchPrivacyBlocked,
    assert_batch_write_allowed,
    privacy_owner_key,
    erased_predecessors,
)
from database.batch_pipeline_purge import purge_batch_owner
from database.batch_pipeline_quarantine_recovery import RecoveryStore, SilenceDispositionStore
from database.batch_pipeline_source_reuse import receipt_id
from database.batch_pipeline_speech_redrive import SpeechRedriveStore
from database.batch_pipeline_staging import ORPHAN_GRACE, ResultReservationUnavailable, artifact_id, reap_one
from database.batch_pipeline_store import FirestoreStore
from database.batch_pipeline_terminal_empty import TerminalEmptyStore, intent_snapshot
from tests.unit.test_batch_pipeline_artifacts import ObjectClient
from utils.batch_pipeline import retention
from utils.batch_pipeline.artifact_policy import create_artifact_store
from utils.batch_pipeline.contracts import WorkItem, WorkResult, Priority, ProjectionBinding
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.provider_stt import ProviderSttStage, ProviderSttStore
from utils.batch_pipeline.provider_stt_admission import resolve_route
from utils.batch_pipeline.scheduler import Scheduler
from utils.batch_pipeline.retention import (
    delete_batch_object,
    register_batch_artifact,
    expire_completed_segment,
)

pytestmark = pytest.mark.integration


def _cleanup_after_owner_read(store, reference, now, delete_uri):
    """SCA-8001: a receipt due at its reservation window's end waits until cleanup's owner read started after it
    (no late sweep can then be missed), then goes on the next owner read."""
    assert cleanup_completed_artifacts(store, now, delete_uri=delete_uri) == 0
    recheck = reference.get().get('cleanup_after')
    assert recheck >= now + retention.CLEANUP_LATE_OWNERS_WAIT
    retention.CLEANUP.late_read_at = None  # the next owner read, every ten minutes
    return cleanup_completed_artifacts(store, recheck, delete_uri=delete_uri)


def cleanup_completed_artifacts(store, now, **kwargs):
    """One cleanup pass from the head with no checkpoint. These tests move their clock back and forth,
    while the scan's moving bound (SCA-8001) relies on due times being written at or after the clock."""
    retention.CLEANUP.reset()
    retention.CLEANUP.loaded = True
    kwargs.setdefault('read_legal_holds', lambda _limit: [])  # no legal holds in these proofs
    return retention.cleanup_completed_artifacts(store, now, **kwargs)


@pytest.fixture
def state():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    client = firestore.Client(project='demo-batch-pipeline-d', credentials=AnonymousCredentials())
    store = FirestoreStore(f'batch_pipeline_test_{uuid.uuid4().hex}', firestore_client=client)
    uid = f'synthetic-{uuid.uuid4().hex}'
    user = client.collection('users').document(uid)
    user.set({'data_protection_level': 'enhanced'})
    user.collection('conversations').document('source').set({'id': 'source'})
    erased = []

    def purge(conversation_id=None, reason='deleted', delete_uri=None):
        return purge_batch_owner(
            uid,
            firestore_client=client,
            namespaces=[store.namespace],
            conversation_id=conversation_id,
            reason=reason,
            delete_uri=delete_uri or (lambda owner, uri: erased.append(uri)),
        )

    yield store, uid, user, purge, erased
    for table in ('jobs', 'queues', 'owners', 'control', 'results', 'gpus', 'artifacts', 'projections', 'intakes'):
        for doc in client.collection(f'{store.namespace}_{table}').stream():
            doc.reference.delete()
    for sub in user.collections():
        for doc in sub.stream():
            doc.reference.delete()
    user.delete()
    client.collection('account_deletions').document(uid).delete()
    # Durable privacy authority must survive erasure; the disposable emulator
    # removes these synthetic hashed heads when its process exits.
    client.close()


def work(uid, segment='a', conversation='source'):
    return WorkItem(
        segment,
        uid,
        1,
        f'gs://synthetic/{segment}',
        30,
        Priority.DEEP,
        conversation_id=conversation,
        privacy_generation=0,
    )


@pytest.mark.parametrize(
    'writer',
    ['scheduler', 'provider', 'recovery', 'silence', 'redrive', 'terminal', 'provider_skipped', 'provider_reaped'],
)
def test_registered_result_retires_in_each_attachment_writer(state, monkeypatch, writer):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'batch_result_attach_retirement')
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'true')
    store, uid, _, _, _ = state
    artifacts = create_artifact_store(store, ObjectClient(), 'synthetic-batch-results', b't' * 32)
    item = work(uid)
    sid, token, plan = item.segment_id, 'a' * 32, 'synthetic-plan'
    now = datetime.now(timezone.utc).timestamp()
    binding = ProjectionBinding(uid, 'bp-test', 'test-content', (sid,))
    stage_policy = RecoveryPolicy(
        recovery_enabled=True, terminal_empty_disposition=True, speech_empty_multilingual=True
    ).to_dict()
    marker = {'state': 'prepared', 'token': token, 'privacy_generation': 0, 'plan_digest': plan}
    job = {
        **item.to_dict(),
        'projection_binding': asdict(binding),
        'policy_parts': {'recovery': stage_policy},
        'state': 'quarantined',
        'quarantine_reason': 'worker_failed',
        'recovery_state': 'failed_held',
        'merge_pending': False,
        'recovery': {'privacy_generation': 0, 'settled_at': now - 1},
    }
    if writer == 'scheduler':
        job.update(state='leased', token=token, lease_until=now + 30)
    elif writer in {'provider', 'provider_skipped', 'provider_reaped'}:
        job.update(state='provider_pending')
    elif writer == 'recovery':
        job.update(recovery_state='running', recovery={**marker, 'started_at': now - 1})
    elif writer == 'silence':
        job['silence_disposition'] = marker
    elif writer == 'redrive':
        job['speech_redrive'] = {
            **marker,
            'state': 'running',
            'paid_epoch': 2,
            'provider': 'modulate',
            'prior_recovery': job['recovery'],
        }
    elif writer == 'terminal':
        job['terminal_disposition'] = {**marker, 'outcome': 'silence', 'prior_intents': intent_snapshot(job)}

    def put_job(tx):
        tx.put(
            'content',
            f'{uid}/{binding.content_id}',
            {
                'job_id': binding.job_id,
                'status': 'processing',
                'dispatch_protocol': 'batch_v1',
                'batch_pipeline': {'protocol_version': 1, 'namespace': store.namespace, 'segment_ids': [sid]},
            },
        )
        tx.put('jobs', sid, job)

    store.run(put_job)
    if writer == 'provider':
        assert ProviderSttStore(store).start(sid, token, now - 1, 'modulate')
    if writer in {'provider_skipped', 'provider_reaped'}:
        monkeypatch.setenv('BATCH_VENDOR_FAILOVER_ENABLED', 'true')
        stt = Mock(side_effect=AssertionError('vendor was skipped'))
        health = Mock()
        replay = ProviderSttStage(store, artifacts, stt=stt, clock=lambda: now, health=health, armed=lambda: True)
        running = replay.protocol.start(
            sid, token, now - 3 * 3600, 'modulate', measured_vad_speech_seconds=0.25, vendor_skipped=True
        )
        if writer == 'provider_reaped':
            reaped_uri = artifacts.persist_recovery_result(item, {'words': []}, token)
            receipt = store.client.collection(f'{store.namespace}_artifacts').document(artifact_id(sid, reaped_uri))
            expiry = datetime.fromtimestamp(now, timezone.utc) - ORPHAN_GRACE
            receipt.update({'write_pending_until': expiry})
            assert reap_one(store, receipt.id, datetime.fromtimestamp(now, timezone.utc))
        result = replay._reconcile(sid, running, item, resolve_route('ja'))
        stt.assert_not_called()
        health.record_attempt.assert_not_called()
        saved = store.run(lambda tx: tx.get('jobs', sid))
        attempt = saved['provider_attempts'][-1]
        if writer == 'provider_reaped':
            assert result.outcome == 'retry'
            assert saved['state'] == 'provider_running'
            assert attempt.get('settled_at') is None
        else:
            assert result.reason == 'processed'
            assert saved['result']['outcome'] == 'silence'
            assert attempt['outcome'] == 'silence'
            assert attempt.get('audio_seconds', 0) == 0
        return
    uri = artifacts.persist_recovery_result(item, {'words': []}, token)
    receipt = store.client.collection(f'{store.namespace}_artifacts').document(artifact_id(sid, uri))
    registered = receipt.get().to_dict()
    assert registered['result_reservation_id']
    assert registered['result_object_generation'] == uri.split('#')[1]
    attachments = {
        'scheduler': lambda: Scheduler(store).complete(WorkResult(sid, uri), token, now),
        'provider': lambda: ProviderSttStore(store).settle(sid, token, now, uri),
        'recovery': lambda: RecoveryStore(store).settle(sid, token, now, uri),
        'silence': lambda: SilenceDispositionStore(store, server_flags=None).complete_silence(
            sid, token, plan, uri, now, measured_held_vad_speech_seconds=0
        ),
        'redrive': lambda: SpeechRedriveStore(store, server_flags=None).settle(sid, token, plan, now, uri),
        'terminal': lambda: TerminalEmptyStore(store, server_flags=None).complete(
            sid, token, plan, uri, now, measured_held_vad_speech_seconds=0
        ),
    }
    assert attachments[writer]()
    assert store.run(lambda tx: tx.get('jobs', sid))['result']['result_uri'] == uri
    retired = receipt.get().to_dict()
    assert 'write_pending_until' not in retired
    assert retired['late_erasure_pending_until'] == registered['write_pending_until']


def test_registered_source_alias_retires_result_on_admission(state, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'batch_result_attach_retirement')
    store, uid, _, _, _ = state
    artifacts = create_artifact_store(store, ObjectClient(), 'synthetic-batch-results', b't' * 32)
    canonical = '1' * 64
    key = '2' * 64
    item = replace(work(uid), source_alias_of=canonical, source_reuse_key=key)
    canonical_content = 'canonical-content'
    now = datetime.now(timezone.utc)
    result = WorkResult(canonical, 'gs://synthetic/canonical-result#1').to_dict()

    def seed_source(tx):
        tx.put(
            'jobs',
            canonical,
            {
                **replace(item, segment_id=canonical, source_alias_of=None).to_dict(),
                'state': 'committed',
                'result': result,
                'projection_binding': {'owner_id': uid, 'content_id': canonical_content, 'job_id': 'canonical-job'},
            },
        )
        tx.put(
            'results',
            canonical,
            {
                'owner_id': uid,
                'privacy_generation': 0,
                'result': result,
                'projection': {'state': 'ready'},
            },
        )
        tx.put('content', f'{uid}/{canonical_content}', {'job_id': 'canonical-job', 'status': 'completed'})
        tx.put(
            'projections',
            receipt_id(key),
            {
                'segment_id': canonical,
                'owner_id': uid,
                'privacy_generation': 0,
                'complete': True,
                'expires_at': now + timedelta(hours=1),
            },
        )
        for uri in (item.audio_uri, result['result_uri']):
            tx.put('artifacts', artifact_id(canonical, uri), {'owner_id': uid, 'privacy_generation': 0})

    store.run(seed_source)
    item = replace(item, audio_uri=artifacts.stage_audio(item, b'synthetic audio'))
    uri = artifacts.persist_result(item, {'source_alias_version': 1})
    receipt = store.client.collection(f'{store.namespace}_artifacts').document(artifact_id(item.segment_id, uri))
    registered = receipt.get().to_dict()
    assert registered['result_object_generation'] == uri.split('#')[1]
    binding = ProjectionBinding(uid, 'alias-job', 'alias-content', (item.segment_id,))
    assert (
        admit(
            store,
            [item],
            binding,
            now.timestamp(),
            namespace=store.namespace,
            require_artifacts=True,
            policy=replace(BatchUnitPolicy(), batch_enabled=True),
            source_aliases={item.segment_id: {'segment_id': canonical, 'result_uri': uri}},
        )['outcome']
        == 'batch'
    )
    assert store.run(lambda tx: tx.get('jobs', item.segment_id))['result']['result_uri'] == uri
    retired = receipt.get().to_dict()
    assert 'write_pending_until' not in retired
    assert retired['late_erasure_pending_until'] == registered['write_pending_until']


@pytest.mark.parametrize('reaper_wins', [False, True])
def test_result_reservation_fences_generation_and_reaper(state, monkeypatch, reaper_wins):
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'batch_result_attach_retirement')
    store, uid, _, _, _ = state
    queue = Scheduler(store)
    item = work(uid)
    queue.enqueue(item, 0)
    lease = queue.pull(0)[0]
    name = 'gs://synthetic/same-name'
    previous_uri = f'{name}#40'
    current_uri = f'{name}#41'
    key = artifact_id(item.segment_id, previous_uri)
    assert key == artifact_id(item.segment_id, current_uri)
    receipt = store.client.collection(f'{store.namespace}_artifacts').document(key)
    now = datetime.now(timezone.utc)
    deadline = now - ORPHAN_GRACE
    current = {
        'uri': name,
        'kind': 'results',
        'owner_id': uid,
        'owner_key': privacy_owner_key(uid),
        'segment_id': item.segment_id,
        'privacy_generation': item.privacy_generation,
        'capture_at': item.capture_at,
        'duration_seconds': item.duration_seconds,
        'write_pending_until': deadline,
        'result_reservation_id': 'replacement-upload',
    }
    receipt.set(current)
    with pytest.raises(ResultReservationUnavailable, match='replaced'):
        retention.bind_result_generation(store, item, previous_uri, 'previous-upload')
    assert receipt.get().to_dict() == current
    retention.bind_result_generation(store, item, current_uri, 'replacement-upload')
    retention.bind_result_generation(store, item, current_uri, 'replacement-upload')
    bound = {**current, 'result_object_generation': '41'}
    assert receipt.get().to_dict() == bound
    with pytest.raises(ResultReservationUnavailable, match='generation mismatch'):
        queue.complete(WorkResult(item.segment_id, previous_uri), lease.token, 1)
    assert receipt.get().to_dict() == bound

    result = WorkResult(item.segment_id, current_uri)
    if reaper_wins:
        assert reap_one(store, key, now)
        with pytest.raises(ResultReservationUnavailable, match='unavailable'):
            retention.bind_result_generation(store, item, current_uri, 'replacement-upload')
        with pytest.raises(ResultReservationUnavailable, match='unavailable'):
            queue.complete(result, lease.token, 1)
        assert receipt.get().to_dict()['cleanup_after'] == now
        assert not store.run(lambda tx: tx.get('jobs', item.segment_id)).get('result')
    else:
        assert queue.complete(result, lease.token, 1)
        assert queue.complete(result, lease.token, 1)
        assert not reap_one(store, key, now)  # A pass already selected this receipt.
        assert 'cleanup_after' not in receipt.get().to_dict()
        assert store.run(lambda tx: tx.get('jobs', item.segment_id))['result'] == result.to_dict()
    saved = receipt.get().to_dict()
    assert 'write_pending_until' not in saved
    assert saved['late_erasure_pending_until'] == deadline
    if reaper_wins:
        delete_uri = Mock()
        assert cleanup_completed_artifacts(store, now, delete_uri=delete_uri) == 1
        delete_uri.assert_called_once_with(uid, current_uri)


def delete_source(user):
    user.collection('deleted_conversations').document('source').set({'conversation_id': 'source'})
    user.collection('conversations').document('source').delete()


def project(store, uid, segment='a'):
    @firestore.transactional
    def commit(transaction):
        result = store.client.collection(f'{store.namespace}_results').document(segment).get(transaction=transaction)
        assert_batch_write_allowed(store.client, transaction, uid, conversation_ids=['source'], expected_generation=0)
        if not result.exists:
            return False
        transaction.set(
            store.client.collection('users').document(uid).collection('conversations').document('source'),
            {'id': 'source', 'synthetic_projected': True},
        )
        return True

    return commit(store.client.transaction())


@pytest.mark.parametrize('phase', ['before_run', 'during_run', 'committed'])
@pytest.mark.parametrize('scope', ['conversation', 'account'])
def test_deletion_at_each_durable_boundary_never_resurrects(state, phase, scope):
    store, uid, user, purge, erased = state
    queue, merge = Scheduler(store), OrderedMerge(store)
    queue.enqueue(work(uid), 0)
    lease = None
    if phase != 'before_run':
        lease = queue.pull(0)[0]
    if phase == 'committed':
        assert queue.complete(WorkResult('a', 'gs://synthetic/result'), lease.token, 1)
        assert merge.commit_next(uid, 2)
    if scope == 'conversation':
        delete_source(user)
        purge('source')
    else:
        store.client.collection('account_deletions').document(uid).set({'wipe_status': 'running'})
        purge()
        for sub in user.collections():
            for doc in sub.stream():
                doc.reference.delete()
        user.delete()
    assert queue.pull(3) == []
    if lease:
        assert not queue.complete(WorkResult('a', 'gs://synthetic/late'), lease.token, 3)
    assert merge.commit_next(uid, 3) is None
    with pytest.raises(BatchPrivacyBlocked):
        project(store, uid)
    assert not user.collection('conversations').document('source').get().exists
    assert not list(store.client.collection(f'{store.namespace}_jobs').stream())
    results = [row.to_dict() for row in store.client.collection(f'{store.namespace}_results').stream()]
    assert (
        not results
        if scope == 'account'
        else all(row['projection_state'] == 'erased' and 'result' not in row for row in results)
    )
    assert 'gs://synthetic/a' in erased


def test_conversation_purge_unlinks_middle_and_preserves_other_work(state):
    store, uid, user, purge, _ = state
    queue = Scheduler(store)
    queue.enqueue(work(uid, 'a', 'keep'), 0)
    queue.enqueue(work(uid, 'b'), 0)
    queue.enqueue(work(uid, 'c', 'keep'), 0)
    delete_source(user)
    purge('source')
    leases = queue.pull(0, 3)
    assert [v.item.segment_id for v in leases] == ['a', 'c']


def test_pending_lease_old_next_pointer_does_not_corrupt_unlink(state):
    store, uid, user, purge, _ = state
    queue = Scheduler(store)
    queue.enqueue(work(uid, 'a', 'keep'), 0)
    queue.enqueue(work(uid, 'b'), 0)
    queue.enqueue(work(uid, 'c', 'keep'), 0)
    assert queue.pull(0)[0].item.segment_id == 'a'
    delete_source(user)
    purge('source')
    assert queue.pull(0)[0].item.segment_id == 'c'


def test_delete_during_projection_serializes_with_tombstone(state):
    store, uid, user, purge, _ = state
    queue = Scheduler(store)
    queue.enqueue(work(uid), 0)
    lease = queue.pull(0)[0]
    queue.complete(WorkResult('a', 'gs://synthetic/result'), lease.token, 1)
    OrderedMerge(store).commit_next(uid, 2)

    def projection():
        try:
            return project(store, uid)
        except BatchPrivacyBlocked:
            return False

    def deletion():
        # Intent first. If projection commits first, this physical delete wins;
        # if intent commits first, projection must retry and reject.
        delete_source(user)
        purge('source')

    with ThreadPoolExecutor(max_workers=2) as pool:
        projected, deleted = pool.submit(projection), pool.submit(deletion)
        projected.result()
        deleted.result()
    assert not user.collection('conversations').document('source').get().exists
    with pytest.raises(BatchPrivacyBlocked):
        project(store, uid)


def test_protection_change_and_return_to_enhanced_cannot_accept_old_generation(state):
    store, uid, user, purge, _ = state
    queue = Scheduler(store)
    queue.enqueue(work(uid), 0)
    user.update({'data_protection_level': 'e2ee'})
    purge(reason='data_protection')
    user.update({'data_protection_level': 'enhanced'})
    with pytest.raises(BatchPrivacyBlocked):
        queue.enqueue(work(uid, 'stale'), 1)
    assert queue.enqueue(replace(work(uid, 'new'), privacy_generation=1), 1)


def test_object_failure_preserves_retryable_reference_and_blocks_admission(state):
    store, uid, user, purge, _ = state
    queue = Scheduler(store)
    queue.enqueue(work(uid), 0)

    def reject(*args):
        raise RuntimeError('synthetic storage unavailable')

    with pytest.raises(RuntimeError, match='storage unavailable'):
        purge(delete_uri=reject)
    assert store.client.collection(f'{store.namespace}_jobs').document('a').get().exists
    with pytest.raises(BatchPrivacyBlocked):
        queue.enqueue(work(uid, 'new'), 1)
    assert purge() > 0
    assert not store.client.collection(f'{store.namespace}_jobs').document('a').get().exists


def test_completion_retention_waits_for_projection_and_object_erasure(state):
    store, uid, _, _, _ = state
    queue = Scheduler(store)
    queue.enqueue(work(uid), 0)
    lease = queue.pull(0)[0]
    artifact = register_batch_artifact(store, uid, 'a', 'gs://synthetic/result', 'result', 0)
    queue.complete(WorkResult('a', 'gs://synthetic/result'), lease.token, 1)
    OrderedMerge(store).commit_next(uid, 2)
    assert not expire_completed_segment(store, uid, 'a', 3)
    reference = store.client.collection(f'{store.namespace}_results').document('a')
    assert 'expires_at' not in reference.get().to_dict()
    reference.update({'projection_state': 'ready'})
    assert expire_completed_segment(store, uid, 'a', 3)
    artifact_ref = store.client.collection(f'{store.namespace}_artifacts').document(artifact)
    data = artifact_ref.get().to_dict()
    assert 'expires_at' not in data
    due = datetime.fromtimestamp(3, timezone.utc) + timedelta(hours=24)
    # On this test's clock the upload landed at 0: its reservation window closed long before completion.
    artifact_ref.update({'write_pending_until': datetime.fromtimestamp(1, timezone.utc)})
    erased = []
    assert cleanup_completed_artifacts(store, due - timedelta(seconds=1), delete_uri=lambda *v: erased.append(v)) == 0
    assert cleanup_completed_artifacts(store, due, delete_uri=lambda *v: erased.append(v)) == 1
    assert erased == [(uid, 'gs://synthetic/result')]
    # SCA-8001: the receipt is deleted with its object, not kept for 45 days.
    assert not artifact_ref.get().exists


def test_incident_hold_and_uri_less_receipt_do_not_block_unrelated_or_privacy_cleanup(state, monkeypatch):
    store, uid, _, _, _ = state
    monkeypatch.delenv('AUDIO_CLEANUP_HOLD_ENABLED', raising=False)
    monkeypatch.delenv('AUDIO_CLEANUP_HOLD_WINDOWS', raising=False)
    now = datetime(2026, 10, 25, tzinfo=timezone.utc)
    table = store.client.collection(f'{store.namespace}_artifacts')
    base = {
        'owner_id': uid,
        'owner_key': privacy_owner_key(uid),
        'kind': 'audio',
        'cleanup_after': now - timedelta(seconds=1),
        'duration_seconds': 60,
        'capture_at': datetime(2026, 10, 23, tzinfo=timezone.utc).timestamp(),
        'uri': 'gs://synthetic/held#42',
    }
    table.document('held').set(base)
    table.document('missing').set({key: value for key, value in base.items() if key != 'uri'})
    table.document('good').set(
        {
            **base,
            'uri': 'gs://synthetic/good#42',
            'capture_at': datetime(2026, 10, 24, 8, tzinfo=timezone.utc).timestamp(),
        }
    )
    table.document('erasure').set({**base, 'uri': 'gs://synthetic/erase#42', 'erasure_requested': True})
    table.document('false-erasure').set({**base, 'erasure_requested': 'false'})
    table.document('invalid-calendar').set({**base, 'capture_at': 1792000000000})
    table.document('inconsistent-owner').set(
        {**base, 'owner_key': privacy_owner_key('different-synthetic-owner'), 'erasure_requested': True}
    )
    store.client.collection(f'{store.namespace}_jobs').document('foreign-job').set(
        {
            'owner_id': 'different-synthetic-owner',
            'capture_at': datetime(2026, 10, 24, 8, tzinfo=timezone.utc).timestamp(),
            'duration_seconds': 60,
        }
    )
    table.document('foreign-capture-ref').set(
        {**base, 'segment_id': 'foreign-job', 'capture_at': None, 'duration_seconds': None}
    )
    erased = []
    assert cleanup_completed_artifacts(store, now, delete_uri=lambda owner, uri: erased.append(uri)) == 2
    assert set(erased) == {'gs://synthetic/good#42', 'gs://synthetic/erase#42'}
    held = table.document('held').get().to_dict()
    assert held['uri'] == base['uri'] and held['cleanup_after'] == now + timedelta(hours=1)
    missing = table.document('missing').get().to_dict()
    assert missing['cleanup_error'] == 'missing_uri' and 'cleanup_after' not in missing
    assert not table.document('erasure').get().exists
    assert table.document('false-erasure').get().to_dict()['cleanup_hold'] == 'capture_window'
    assert table.document('invalid-calendar').get().to_dict()['cleanup_hold'] == 'unknown_capture_range'
    inconsistent = table.document('inconsistent-owner').get().to_dict()
    assert inconsistent['cleanup_error'] == 'owner_mismatch'
    assert inconsistent['uri'] == base['uri'] and 'cleanup_after' not in inconsistent
    assert table.document('foreign-capture-ref').get().to_dict()['cleanup_error'] == 'capture_owner_mismatch'


def test_real_firestore_update_precondition_preserves_a_newer_privacy_erasure(state, monkeypatch):

    store, uid, _, _, _ = state
    monkeypatch.delenv('AUDIO_CLEANUP_HOLD_ENABLED', raising=False)
    monkeypatch.delenv('AUDIO_CLEANUP_HOLD_WINDOWS', raising=False)
    now = datetime(2026, 10, 25, tzinfo=timezone.utc)
    reference = store.client.collection(f'{store.namespace}_artifacts').document('race')
    reference.set(
        {
            'owner_id': uid,
            'owner_key': privacy_owner_key(uid),
            'uri': 'gs://synthetic/race#42',
            'kind': 'audio',
            'capture_at': datetime(2026, 10, 23, tzinfo=timezone.utc).timestamp(),
            'duration_seconds': 60,
            'cleanup_after': now,
        }
    )
    stale = reference.get()
    reference.update({'erasure_requested': True, 'cleanup_after': now})
    monkeypatch.setattr(retention.queries, 'due_artifacts', lambda *args: [stale])
    erased = []
    assert cleanup_completed_artifacts(store, now, delete_uri=lambda owner, uri: erased.append(uri)) == 0
    assert reference.get().to_dict()['cleanup_after'] == now and not erased
    monkeypatch.setattr(retention.queries, 'due_artifacts', lambda *args: [reference.get()])
    assert cleanup_completed_artifacts(store, now, delete_uri=lambda owner, uri: erased.append(uri)) == 1
    assert erased == ['gs://synthetic/race#42'] and not reference.get().exists


@pytest.mark.parametrize('scope', ['conversation', 'account'])
@pytest.mark.parametrize('pending', [False, True])
@pytest.mark.parametrize('bad_key', [None, 'mismatched-owner-key'])
@pytest.mark.parametrize('has_uri', [False, True])
def test_privacy_erases_parked_owner_mismatch_and_finishes_pending_uploads(
    state, monkeypatch, scope, pending, bad_key, has_uri
):
    store, uid, user, purge, _ = state
    monkeypatch.delenv('AUDIO_CLEANUP_HOLD_ENABLED', raising=False)
    now = datetime.now(timezone.utc)
    table = store.client.collection(f'{store.namespace}_artifacts')
    reference = table.document('mismatched')
    uri = f'gs://synthetic/syncing/{uid}/accepted-audio#42'
    data = {
        'owner_id': uid,
        'owner_key': bad_key,
        'conversation_ids': ['source'],
        'capture_at': datetime(2026, 10, 23, tzinfo=timezone.utc).timestamp(),
        'cleanup_after': now,
        'expires_at': now,
        **({'uri': uri} if has_uri else {}),
        **({'write_pending_until': now + timedelta(minutes=5)} if pending else {}),
    }
    reference.set(data)
    foreign = table.document('other-owner')
    foreign.set({'owner_id': 'different-synthetic-owner', 'owner_key': 'other-key', 'uri': 'gs://synthetic/other'})
    objects, erased = ({uri} if has_uri else set()), []

    def erase(owner, target):
        assert owner == uid and target == uri
        objects.discard(target)
        erased.append(target)

    assert cleanup_completed_artifacts(store, now, delete_uri=erase) == 0
    assert reference.get().exists and 'cleanup_after' not in reference.get().to_dict()
    if scope == 'conversation':
        delete_source(user)
    assert purge('source' if scope == 'conversation' else None, delete_uri=erase) == 1
    assert not objects and foreign.get().exists
    if pending:
        repaired = reference.get().to_dict()
        assert repaired['owner_id'] == uid and repaired['owner_key'] == privacy_owner_key(uid)
        assert repaired['erasure_requested'] is True and 'expires_at' not in repaired
        if has_uri:
            objects.add(uri)  # An accepted upload finishes after the first erase.
        assert _cleanup_after_owner_read(store, reference, repaired['cleanup_after'], erase) == 1
    assert not reference.get().exists and not objects
    assert len(erased) == ((2 if pending else 1) if has_uri else 0)


def test_conversation_purge_preserves_other_conversation_mismatch_and_uses_segment_binding(state):
    store, uid, user, purge, erased = state
    Scheduler(store).enqueue(work(uid), 0)
    table = store.client.collection(f'{store.namespace}_artifacts')
    table.document('source-artifact').set(
        {'owner_id': uid, 'owner_key': 'wrong-key', 'segment_id': 'a', 'uri': 'gs://synthetic/erase'}
    )
    keep = table.document('other-conversation')
    keep.set({'owner_id': uid, 'owner_key': 'wrong-key', 'conversation_ids': ['keep'], 'uri': 'gs://synthetic/keep'})
    delete_source(user)
    purge('source')
    assert not table.document('source-artifact').get().exists
    assert keep.get().exists and 'gs://synthetic/keep' not in erased
    assert 'gs://synthetic/erase' in erased


@pytest.mark.parametrize('scope', ['conversation', 'account'])
def test_privacy_mismatch_discovery_refuses_foreign_uri_before_ack_or_metadata_repair(state, monkeypatch, scope):

    store, uid, user, purge, _ = state
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    factory = Mock()
    monkeypatch.setattr('utils.other.local_storage.create_storage_client', factory)
    reference = store.client.collection(f'{store.namespace}_artifacts').document('foreign-uri')
    reference.set(
        {
            'owner_id': uid,
            'owner_key': 'wrong-key',
            'conversation_ids': ['source'],
            'uri': 'gs://synthetic-batch/syncing/different-synthetic-owner/audio',
            'write_pending_until': datetime.now(timezone.utc) + timedelta(minutes=5),
        }
    )
    if scope == 'conversation':
        delete_source(user)
    with pytest.raises(ValueError, match='outside configured owner storage'):
        purge('source' if scope == 'conversation' else None, delete_uri=delete_batch_object)
    factory.assert_not_called()
    retained = reference.get().to_dict()
    assert retained['owner_key'] == 'wrong-key' and 'erasure_requested' not in retained


def test_owner_id_artifact_fallback_pages_past_one_hundred_rows(state):
    store, uid, _, purge, erased = state
    table = store.client.collection(f'{store.namespace}_artifacts')
    for index in range(105):
        table.document(f'parked-{index:03}').set(
            {'owner_id': uid, 'owner_key': 'wrong-key', 'uri': f'gs://synthetic/accepted-{index}'}
        )
    assert purge() == 105
    assert len(erased) == 105 and not list(table.stream())


def test_stale_owner_mismatch_scan_cannot_repark_a_repaired_privacy_outbox(state, monkeypatch):

    store, uid, user, purge, erased = state
    now = datetime.now(timezone.utc)
    pending = now + timedelta(minutes=5)
    reference = store.client.collection(f'{store.namespace}_artifacts').document('repair-race')
    reference.set(
        {
            'owner_id': uid,
            'owner_key': 'wrong-key',
            'conversation_ids': ['source'],
            'uri': 'gs://synthetic/late-upload',
            'cleanup_after': now,
            'write_pending_until': pending,
        }
    )
    stale = reference.get()
    delete_source(user)
    assert purge('source') == 1
    monkeypatch.setattr(retention.queries, 'due_artifacts', lambda *args: [stale])
    assert cleanup_completed_artifacts(store, now, delete_uri=lambda *args: pytest.fail('stale delete')) == 0
    current = reference.get().to_dict()
    assert current['owner_key'] == privacy_owner_key(uid)
    assert current['erasure_requested'] is True and current['cleanup_after'] == pending
    monkeypatch.setattr(retention.queries, 'due_artifacts', lambda *args: [reference.get()])
    assert _cleanup_after_owner_read(store, reference, pending, lambda owner, uri: erased.append(uri)) == 1
    assert erased == ['gs://synthetic/late-upload', 'gs://synthetic/late-upload']
    assert not reference.get().exists


def test_inflight_object_reference_survives_until_final_erasure(state):
    store, uid, user, purge, _ = state
    queue = Scheduler(store)
    queue.enqueue(work(uid), 0)
    queue.pull(0)
    artifact = register_batch_artifact(store, uid, 'a', 'gs://synthetic/result', 'result', 0)
    artifact_ref = store.client.collection(f'{store.namespace}_artifacts').document(artifact)
    delete_source(user)
    purge('source')
    pending = artifact_ref.get().to_dict()
    assert pending['erasure_requested'] and 'expires_at' not in pending
    erased = []
    assert _cleanup_after_owner_read(store, artifact_ref, pending['cleanup_after'], lambda *v: erased.append(v)) == 1
    assert not artifact_ref.get().exists
    assert erased == [(uid, 'gs://synthetic/result')]


def test_erased_ordering_edge_never_skips_an_unfinished_earlier_projection(state):
    store, uid, user, purge, _ = state
    queue, merge = Scheduler(store), OrderedMerge(store)
    for segment, conversation in [('a', 'keep'), ('b', 'source'), ('c', 'keep')]:
        queue.enqueue(work(uid, segment, conversation), 0)
    for lease in queue.pull(0, 3):
        queue.complete(
            WorkResult(lease.item.segment_id, f'gs://synthetic/{lease.item.segment_id}-result'), lease.token, 1
        )
    for _ in range(3):
        assert merge.commit_next(uid, 2)
    delete_source(user)
    purge('source')
    receipt = store.client.collection(f'{store.namespace}_results').document('b').get().to_dict()
    assert receipt['projection_state'] == 'erased' and 'result' not in receipt and 'expires_at' not in receipt

    @firestore.transactional
    def read(transaction, cursor):
        return erased_predecessors(store.client, transaction, store.namespace, privacy_owner_key(uid), 'b', cursor)

    assert read(store.client.transaction(), None) is None
    refs = read(store.client.transaction(), 'a')
    assert [ref.id for ref in refs] == ['b']


def test_assigned_target_deletion_erases_jobs_artifacts_and_intake_mapping(state):
    store, uid, user, purge, erased = state
    queue, merge = Scheduler(store), OrderedMerge(store)
    queue.enqueue(work(uid, conversation='original'), 0)
    lease = queue.pull(0)[0]
    artifact = register_batch_artifact(store, uid, 'a', 'gs://synthetic/result', 'result', 0)
    queue.complete(WorkResult('a', 'gs://synthetic/result'), lease.token, 1)
    merge.commit_next(uid, 2)
    result = store.client.collection(f'{store.namespace}_results').document('a')
    result.update({'projection': {'conversation_id': 'source', 'state': 'persisted'}})
    intake = store.client.collection(f'{store.namespace}_intakes').document('bp_synthetic')
    intake.set({'owner_key': privacy_owner_key(uid), 'segment_ids': ['a']})
    delete_source(user)
    purge('source')
    assert not store.client.collection(f'{store.namespace}_jobs').document('a').get().exists
    assert not intake.get().exists
    assert 'gs://synthetic/result' in erased
    assert (
        store.client.collection(f'{store.namespace}_artifacts').document(artifact).get().to_dict()['erasure_requested']
    )


def test_partial_conversation_purge_trims_a_shared_capture_span_intake(state):
    """One upload's intake shared by two conversations' units: only the deleted conversation's unit leaves it."""
    store, uid, user, purge, erased = state
    queue = Scheduler(store)
    queue.enqueue(work(uid, 'a', conversation='source'), 0)
    queue.enqueue(replace(work(uid, 'b', conversation='kept'), duration_seconds=25), 0)
    intake = store.client.collection(f'{store.namespace}_intakes').document('bp_shared')
    intake.set(
        {
            'owner_key': privacy_owner_key(uid),
            'owner_id': uid,
            'content_id': 'content',
            'conversation_id': None,
            'segment_ids': ['a', 'b'],
            'total_audio_seconds': 55,
            'lane': 'backfill',
            'repair_languages': {'a': {'stt_language': 'de'}, 'b': {'stt_language': 'en'}},
            'frame_outcome_text_v1': {'a': {'0': {'of': 1, 'uri': 'gs://synthetic/result-a', 'spans': [0, 1]}}},
        }
    )
    delete_source(user)
    purge('source')
    assert not store.client.collection(f'{store.namespace}_jobs').document('a').get().exists
    assert store.client.collection(f'{store.namespace}_jobs').document('b').get().exists
    row = intake.get().to_dict()
    assert row['segment_ids'] == ['b'] and row['total_audio_seconds'] == 25
    assert row['repair_languages'] == {'b': {'stt_language': 'en'}}
    assert 'frame_outcome_text_v1' not in row
    assert row['content_id'] == 'content' and row['lane'] == 'backfill'
    # Replaying the purge is a no-op for the trimmed row.
    purge('source')
    assert intake.get().to_dict() == row
    # An owner purge still deletes the row with every unit.
    purge(reason='deleted')
    assert not intake.get().exists


def test_owner_purge_pages_past_one_hundred_references(state):
    store, uid, _, purge, erased = state
    batch = store.client.batch()
    for index in range(105):
        batch.set(
            store.client.collection(f'{store.namespace}_artifacts').document(f'{index:04}'),
            {'owner_key': privacy_owner_key(uid), 'uri': f'gs://synthetic/{index}'},
        )
    batch.commit()
    assert purge() == 105
    assert len(erased) == 105
    assert not list(store.client.collection(f'{store.namespace}_artifacts').stream())


def test_server_merge_redirect_is_allowed_but_user_intent_and_cycles_deny(state):
    store, uid, user, _, _ = state
    user.collection('conversations').document('source').set({'deleted': True, 'sync_merged_into': 'canonical'})
    target = user.collection('conversations').document('canonical')
    target.set({'id': 'canonical'})

    @firestore.transactional
    def guard(transaction):
        return assert_batch_write_allowed(store.client, transaction, uid, conversation_ids=['source', 'canonical'])

    assert guard(store.client.transaction()) == 0
    target.update({'deleted': True, 'sync_merged_into': 'source'})
    with pytest.raises(BatchPrivacyBlocked, match='redirect_cycle'):
        guard(store.client.transaction())
    target.set({'id': 'canonical'})
    user.collection('deleted_conversations').document('canonical').set({'conversation_id': 'canonical'})
    with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
        guard(store.client.transaction())


def test_deleted_ready_prefix_leaves_erasure_to_purge_and_commits_only_live_successors(state):
    store, uid, user, purge, _ = state
    queue, merge = Scheduler(store), OrderedMerge(store)
    for segment, conversation in [('a', 'source'), ('b', 'source'), ('c', 'keep'), ('d', 'keep')]:
        queue.enqueue(work(uid, segment, conversation), 0)
    for lease in queue.pull(0, 4):
        segment = lease.item.segment_id
        assert queue.complete(WorkResult(segment, f'gs://synthetic/{segment}-result'), lease.token, 1)
    delete_source(user)
    jobs = store.client.collection(f'{store.namespace}_jobs')
    results = store.client.collection(f'{store.namespace}_results')
    before = [jobs.document(key).get().to_dict() for key in 'ab']
    first = merge.commit_next(uid, 2)
    assert first['segment_id'] == 'c' and first['previous_segment_id'] is None
    second = merge.commit_next(uid, 3)
    assert second['segment_id'] == 'd' and second['previous_segment_id'] == 'c'
    with pytest.raises(BatchPrivacyBlocked):
        merge.commit_next(uid, 4)
    assert [jobs.document(key).get().to_dict() for key in 'ab'] == before
    assert sorted(doc.id for doc in results.stream()) == ['c', 'd']
    purge('source')
    assert not any(jobs.document(key).get().exists for key in 'ab')
    assert sorted(doc.id for doc in results.stream()) == ['c', 'd']
    assert merge.commit_next(uid, 5) is None


def test_deleted_ready_prefix_rechecks_successor_source_at_flush(state):
    store, uid, user, _, _ = state
    queue = Scheduler(store)
    for segment, target in [('a', 'source'), ('b', 'keep'), ('c', 'next')]:
        queue.enqueue(work(uid, segment, target), 0)
    for lease in queue.pull(0, 3):
        segment = lease.item.segment_id
        assert queue.complete(WorkResult(segment, f'gs://synthetic/{segment}-result'), lease.token, 1)
    jobs = store.client.collection(f'{store.namespace}_jobs')
    jobs.document('b').update({'capture_source_conversation_id': 'origin'})
    user.collection('deleted_conversations').document('origin').set({'conversation_id': 'origin'})
    delete_source(user)
    with pytest.raises(BatchPrivacyBlocked) as refusal:
        OrderedMerge(store).commit_next(uid, 2)
    assert refusal.value.conversation_id == 'origin'
    assert not list(store.client.collection(f'{store.namespace}_results').stream())
    assert all(jobs.document(key).get().get('state') == 'result_ready' for key in 'abc')


@pytest.mark.parametrize('at_cap', [False, True])
def test_deleted_ready_prefix_preserves_fresh_priority_in_transaction(state, at_cap):
    store, uid, user, _, _ = state
    queue = Scheduler(store)
    for segment, target in [('a', 'source'), ('b', 'older'), ('c', 'new')]:
        queue.enqueue(work(uid, segment, target), 0)
    jobs = store.client.collection(f'{store.namespace}_jobs')
    for lease in queue.pull(0, 3):
        segment = lease.item.segment_id
        assert queue.complete(WorkResult(segment, f'gs://synthetic/{segment}-result'), lease.token, 1)
        jobs.document(segment).update({'fresh_capture': segment != 'b'})
    delete_source(user)
    if at_cap:
        store.client.collection(f'{store.namespace}_owners').document(privacy_owner_key(uid)).update(
            {'log_sequence': 4}
        )
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=4)
    first = merge.commit_next(uid, 2)
    assert first['segment_id'] == 'c' and first['fresh_first'] is True
    assert [doc.id for doc in store.client.collection(f'{store.namespace}_results').stream()] == ['c']
    assert all(jobs.document(key).get().get('state') == 'result_ready' for key in 'ab')
