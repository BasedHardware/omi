"""Provider-STT outbox privacy, wake delivery and settlement on the Firestore emulator.

The unit suite injects ``privacy_blocked``; only a real client shows that the default fence reads through
``assert_batch_write_allowed`` without an unstarted transaction (which raises 'Transaction not in progress').
Skipped without a loopback emulator unless ``OMI_REQUIRE_STORE_BACKENDS`` names it.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from config.policy import BatchUnitPolicy
from database.batch_pipeline_intake import admit
from database.batch_pipeline_store import FirestoreStore
from database.outbox import Claim, Outcome
from database.outbox_provider_stt import REWAKE_AFTER_SECONDS, FirestoreProviderSttOutbox
from routers.batch_provider_stt import run_delivery_async
from testing.store_fixtures import BackendUnavailable, ClientCustomerData, make_emulator, required_backends
from utils import cloud_tasks
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.provider_stt import ProviderSttConsumer, ProviderSttStage
from utils.batch_pipeline.provider_stt_admission import SttRoute, provider_enqueue

pytestmark = pytest.mark.integration


@pytest.fixture
def emulator():
    try:
        harness = make_emulator()
    except BackendUnavailable as exc:
        if 'emulator' in required_backends():
            pytest.fail(f'required store backend emulator unavailable: {exc}')
        pytest.skip(f'emulator unavailable: {exc}')
    client = harness.customer.client
    collection = f'{harness.namespace}_provider_stt_outbox'
    try:
        yield client, collection
    finally:
        for doc in client.collection(collection).stream():
            doc.reference.delete()
        harness.close()


def _outbox(client, collection, wakes):
    return FirestoreProviderSttOutbox(
        client, create_wake=lambda row_id, token, at: wakes.append((row_id, token, at)), collection=collection
    )


def _segment(label: str) -> str:
    return hashlib.sha256(f'{label}-{uuid.uuid4().hex}'.encode()).hexdigest()


def test_default_privacy_fence_claims_an_allowed_owner_and_discards_a_deleted_one(emulator):
    client, collection = emulator
    customer = ClientCustomerData(client)
    allowed, deleted = f'allowed-{uuid.uuid4().hex[:8]}', f'deleted-{uuid.uuid4().hex[:8]}'
    customer.add_user(allowed)
    customer.add_user(deleted)
    wakes: list = []
    outbox = _outbox(client, collection, wakes)

    live = _segment('live')
    queued = outbox.enqueue(live, allowed, {'segment_id': live}, 100.0, now=100.0)
    assert queued.wake_token
    claim = outbox.claim_key(live, queued.wake_token, 1800.0, now=101.0)
    assert isinstance(claim, Claim) and claim.owner_id == allowed

    gone = _segment('gone')
    fenced = outbox.enqueue(gone, deleted, {'segment_id': gone}, 100.0, now=100.0)
    assert fenced.wake_token
    customer.delete_account(deleted)
    assert outbox.claim_key(gone, fenced.wake_token, 1800.0, now=101.0) is Outcome.DISCARDED
    row = client.collection(collection).document(gone).get().to_dict()
    assert row['state'] == 'closed' and row['closed_reason'] == 'privacy_blocked'
    assert row['expires_at'] == datetime.fromtimestamp(101, timezone.utc) + timedelta(days=14)


def test_default_privacy_fence_runs_inside_the_sweep(emulator):
    client, collection = emulator
    customer = ClientCustomerData(client)
    deleted = f'deleted-{uuid.uuid4().hex[:8]}'
    customer.add_user(deleted)
    outbox = _outbox(client, collection, [])
    gone = _segment('sweep')
    outbox.enqueue(gone, deleted, {'segment_id': gone}, 100.0, now=100.0)
    customer.delete_account(deleted)
    counts = outbox.sweep(now=5000.0)
    assert (counts.discarded, counts.errors) == (1, 0)
    row = client.collection(collection).document(gone).get().to_dict()
    assert row['expires_at'] == datetime.fromtimestamp(5000, timezone.utc) + timedelta(days=14)


def test_parked_outbox_can_expire_and_release_still_reopens_without_ttl(emulator):
    from database.batch_pipeline_store import FirestoreStore

    client, collection = emulator
    store = FirestoreStore(collection.removesuffix('_provider_stt_outbox'), firestore_client=client)
    owner = _segment('owner')
    ClientCustomerData(client).add_user(owner)
    outbox = _outbox(client, collection, [])
    segment = _segment('parked')
    queued = outbox.enqueue(segment, owner, {'segment_id': segment}, 100.0, now=100.0)
    claim = outbox.claim_key(segment, queued.wake_token, 1800, now=101.0)
    assert isinstance(claim, Claim)
    doc = client.collection(collection).document(segment)
    assert 'expires_at' not in doc.get().to_dict()
    job = {'segment_id': segment, 'owner_id': owner}

    for parked_at, remove_closed in ((102.0, False), (106.0, True)):
        assert store.run(lambda tx: outbox.park_in_transaction(tx, claim, parked_at))
        closed = doc.get().to_dict()
        assert closed['closed_reason'] == 'allowance_held'
        assert closed['expires_at'] == datetime.fromtimestamp(parked_at, timezone.utc) + timedelta(days=14)
        if remove_closed:
            doc.delete()  # Simulate the TTL service deleting the closed wake receipt.
        token = store.run(lambda tx: outbox.reopen_in_transaction(tx, job, parked_at + 1))
        reopened = doc.get().to_dict()
        assert reopened['state'] == 'open' and 'expires_at' not in reopened
        assert outbox.claim_key(segment, claim.wake_token, 1800, now=parked_at + 2) is Outcome.STALE
        claim = outbox.claim_key(segment, token, 1800, now=parked_at + 2)
        assert isinstance(claim, Claim)


def test_history_prune_preserves_open_ttl_and_concurrently_reopened_rows(emulator, monkeypatch):
    from scripts import prune_legacy_provider_stt_outbox as cleanup

    client, collection = emulator
    rows = client.collection(collection)
    rows.document('a-legacy').set({'state': 'closed'})
    rows.document('b-closed').set({'state': 'closed', 'expires_at': datetime.now(timezone.utc)})
    rows.document('c-reopen').set({'state': 'closed'})
    rows.document('d-legacy').set({'state': 'closed'})
    rows.document('e-open').set({'state': 'open'})
    monkeypatch.setattr(cleanup, 'PAGE_SIZE', 3)
    monkeypatch.setattr(cleanup, 'sleep', lambda _: None)
    assert cleanup.prune(client, collection) == {'scanned': 4, 'legacy_closed': 3, 'deleted': 0, 'conflicts': 0}

    delete_page = cleanup._delete_page

    def reopen_before_delete(client, snapshots):
        rows.document('c-reopen').set({'state': 'open'})
        return delete_page(client, snapshots)

    monkeypatch.setattr(cleanup, '_delete_page', reopen_before_delete)
    assert cleanup.prune(client, collection, apply=True) == {
        'scanned': 4,
        'legacy_closed': 3,
        'deleted': 2,
        'conflicts': 1,
    }
    assert {row.id for row in rows.stream()} == {'b-closed', 'c-reopen', 'e-open'}


def test_provider_running_intent_may_register_its_one_result(emulator):
    """M1 re-review L08-3: register_batch_artifact accepted results only for leased GPU jobs and quarantine
    writes, so a paid provider result raised result_lease_lost and stranded the unit in provider_running."""
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from utils.batch_pipeline.retention import register_batch_artifact

    client, collection = emulator
    namespace = collection.removesuffix('_provider_stt_outbox')
    store = FirestoreStore(namespace, firestore_client=client)
    customer = ClientCustomerData(client)
    owner = f'provider-{uuid.uuid4().hex[:8]}'
    customer.add_user(owner)
    customer.add_conversation(owner, 'conv-1')
    segment, token = _segment('result'), uuid.uuid4().hex
    jobs = client.collection(f'{namespace}_jobs')
    jobs.document(segment).set(
        {
            'owner_id': owner,
            'conversation_id': 'conv-1',
            'state': 'provider_running',
            'provider_intent': {'token': token, 'service': 'modulate', 'privacy_generation': 0},
        }
    )
    try:
        prefix = f'gs://synthetic/{owner}/results/{segment}'
        assert register_batch_artifact(store, owner, segment, f'{prefix}/{token}.enc', 'results', 0)
        with pytest.raises(BatchPrivacyBlocked):
            register_batch_artifact(store, owner, segment, f'{prefix}/{uuid.uuid4().hex}.enc', 'results', 0)
        jobs.document(segment).update({'state': 'provider_pending'})
        with pytest.raises(BatchPrivacyBlocked):
            register_batch_artifact(store, owner, segment, f'{prefix}/{token}.enc', 'results', 0)
    finally:
        jobs.document(segment).delete()
        for doc in client.collection(f'{namespace}_artifacts').stream():
            doc.reference.delete()


def test_job_side_sweep_reaches_ancient_open_missing_and_closed_wakes(emulator):
    from config.batch_pipeline_retention import LIFECYCLE_SECONDS

    client, collection = emulator
    owner = f'provider-repair-{uuid.uuid4().hex[:8]}'
    ClientCustomerData(client).add_user(owner)
    wakes: list = []
    outbox = _outbox(client, collection, wakes)
    jobs = client.collection(f"{collection.removesuffix('_provider_stt_outbox')}_jobs")
    now = LIFECYCLE_SECONDS + 10_000
    segments = {label: _segment(label) for label in ('ancient', 'missing', 'closed', 'live', 'recent', 'settled')}
    for label, segment in segments.items():
        jobs.document(segment).set(
            {
                'state': 'result_ready' if label == 'settled' else 'provider_running',
                'enqueued_at': now - 1 if label == 'recent' else 100.0,
                'owner_id': owner,
            }
        )

    ancient = segments['ancient']
    initial = outbox.enqueue(ancient, owner, {'segment_id': ancient}, 100.0, now=100.0)
    assert isinstance(outbox.claim_key(ancient, initial.wake_token, 1800, now=101.0), Claim)
    assert outbox.sweep(now=now).rewoken == 0

    closed = segments['closed']
    initial_closed = outbox.enqueue(closed, owner, {'segment_id': closed}, 100.0, now=100.0)
    claim = outbox.claim_key(closed, initial_closed.wake_token, 1800, now=101.0)
    assert isinstance(claim, Claim) and outbox.ack(claim, 'processed', now=110.0)
    closed_row = client.collection(collection).document(closed).get().to_dict()
    assert closed_row['expires_at'] == datetime.fromtimestamp(110, timezone.utc) + timedelta(days=14)

    live = segments['live']
    active = outbox.enqueue(live, owner, {'segment_id': live}, now - 1, now=now - 1)
    assert isinstance(outbox.claim_key(live, active.wake_token, 1800, now=now - 1), Claim)
    wakes.clear()

    # Four matching jobs share the same timestamp. A two-row page must reach both pages,
    # including past the live lease, and a subsequent pass must respect the new tokens.
    assert sum(outbox.sweep_running(now=now, limit=2)[0] for _ in range(3)) == 3
    assert {segment for segment, _, _ in wakes} == {segments[key] for key in ('ancient', 'missing', 'closed')}
    assert outbox.claim_key(ancient, initial.wake_token, 1800, now=now) is Outcome.STALE
    assert all(outbox.sweep_running(now=now, limit=2) == (0, 0) for _ in range(3))
    assert outbox.claim_key(live, active.wake_token, 1800, now=now) is Outcome.BUSY


def test_held_sweep_rewakes_only_overdue_holds_whose_wake_was_lost(emulator):
    from config.batch_pipeline_retention import LIFECYCLE_SECONDS
    from utils.batch_pipeline.input_retention import STAGING_BUCKET

    client, collection = emulator
    owner = f'provider-held-{uuid.uuid4().hex[:8]}'
    ClientCustomerData(client).add_user(owner)
    wakes: list = []
    outbox = _outbox(client, collection, wakes)
    jobs = client.collection(f"{collection.removesuffix('_provider_stt_outbox')}_jobs")
    now = LIFECYCLE_SECONDS + 1_000_000.0
    overdue = now - 10 * REWAKE_AFTER_SECONDS
    labels = ('lost', 'missing', 'closed', 'future', 'fresh_wake', 'staged_expired', 'retained', 'bad_clock', 'pending')
    segments = {label: _segment(label) for label in labels}
    for label, segment in segments.items():
        redrive_at = now + 300 if label == 'future' else overdue
        job = {
            'state': 'provider_pending' if label == 'pending' else 'vendor_held',
            'enqueued_at': now - 86400,
            'owner_id': owner,
            'audio_uri': f'gs://{STAGING_BUCKET}/{owner}/{segment}.enc',
            'vendor_hold': {'reason': 'rate_limited', 'redrive_at': redrive_at},
        }
        if label == 'staged_expired':
            job['audio_uri'] = f'gs://{STAGING_BUCKET}/session-staging/{owner}/{segment}.enc'
        if label in {'staged_expired', 'retained'}:
            job['audio_staged_at'] = now - LIFECYCLE_SECONDS - 1  # staged before the cutoff, enqueued since
        if label == 'bad_clock':
            job['audio_staged_at'] = 'not-a-clock'
        jobs.document(segment).set(job)
        if label != 'missing':
            queued = outbox.enqueue(segment, owner, {'segment_id': segment}, redrive_at, now=now - 86400)
            if label == 'closed':
                claim = outbox.claim_key(segment, queued.wake_token, 1800, now=overdue)
                assert isinstance(claim, Claim) and outbox.ack(claim, 'processed', now=overdue)
    outbox._mutate(segments['fresh_wake'], lambda old: ({**old, 'woken_at': now - 1}, None))
    wakes.clear()

    # Two-row pages reach every held job. Only overdue holds whose staged audio is retained or
    # inside its lifecycle and whose wake is not fresh are re-armed; an open row keeps its due time, and a missing or
    # closed row is recreated due now. Holds past retention or with an invalid staging clock are counted.
    passes = [outbox.sweep_held(now=now, limit=2) for _ in range(4)]
    assert sum(rewoken for rewoken, _, _ in passes) == 4
    assert sum(errors for _, errors, _ in passes) == 0
    assert sum(expired for _, _, expired in passes) == 2
    due = {segment: at for segment, _, at in wakes}
    assert due == {
        segments['lost']: overdue,
        segments['missing']: now,
        segments['closed']: now,
        segments['retained']: overdue,
    }
    assert all(outbox.sweep_held(now=now, limit=2)[:2] == (0, 0) for _ in range(4))


@pytest.mark.asyncio
@pytest.mark.parametrize('saved', [True, False])
@pytest.mark.parametrize(('released', 'regular_first'), [(True, False), (False, False), (False, True)])
async def test_delayed_running_wake_settles_once(emulator, monkeypatch, saved, released, regular_first):
    """A 24-minute queue delay spans two 10-minute repairs. Either delivery must be able to settle."""
    client, collection = emulator
    namespace = collection.removesuffix('_provider_stt_outbox')
    store = FirestoreStore(namespace, firestore_client=client)
    owner, segment = f'owner-{uuid.uuid4().hex}', _segment('queued')
    ClientCustomerData(client).add_user(owner)
    enqueued = time.time() - 86400
    item = WorkItem(segment, owner, enqueued - 5, 'gs://synthetic/audio', 5, Priority.FRESH, privacy_generation=0)
    binding = ProjectionBinding(owner, 'upload', 'content', (segment,), language='ja')
    route = SttRoute('provider', 'unsupported_language', 'modulate', 'ja')
    outbox = FirestoreProviderSttOutbox(client, collection=collection)
    admission = {}
    assert (
        admit(
            store,
            [item],
            binding,
            enqueued,
            namespace=namespace,
            policy=BatchUnitPolicy(batch_enabled=True, batch_percent=100),
            enqueue=provider_enqueue(route, outbox, admission),
        )['outcome']
        == 'batch'
    )

    # The worker died before settlement, either before or after saving the result.
    claim = outbox.claim_key(segment, admission[segment], 1800, now=enqueued)
    assert isinstance(claim, Claim)
    artifacts, vendor = Mock(), Mock()
    stage = ProviderSttStage(store, artifacts, stt=vendor, armed=lambda: False)
    consumer = ProviderSttConsumer(lambda: stage)
    paid = uuid.uuid4().hex
    stage.protocol.start(segment, paid, enqueued + 1, 'modulate')
    if released:
        assert outbox.release(claim, 'dependency_warming', now=enqueued + 2)
    uri = f'gs://synthetic/{owner}/results/{segment}/{paid}.enc'
    artifacts.recover_result.return_value = (uri, {'outcome': 'success'}) if saved else None
    sent = []
    monkeypatch.setenv('PROVIDER_STT_TASKS_HANDLER_URL', 'https://workers.example')
    monkeypatch.setenv('PROVIDER_STT_TASKS_QUEUE', 'provider-stt')
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', lambda q, url, name, body, **kw: sent.append((name, body)))
    now = time.time()
    if regular_first:
        # Maintenance retries the existing open row before the job scan on every tick.
        for tick in (now - 1440, now - 840, now - 240):
            assert outbox.sweep(now=tick).rewoken == 1
            assert outbox.sweep_running(now=tick) == (0, 0)
    else:
        assert outbox.sweep_running(now=now - 1440) == (1, 0)
        assert outbox.sweep_running(now=now - 840) == (1, 0)
        assert outbox.sweep(now=now - 240).rewoken == 1
    assert len(sent) == 3
    assert len({name for name, _ in sent}) == 3
    assert len({body['wake_token'] for _, body in sent}) == 1
    assert (sent[0][1]['wake_token'] == admission[segment]) is released
    assert not outbox.ack(claim, 'processed', now=now)

    async def deliver(body):
        return (await run_delivery_async(body['row_id'], body['wake_token'], consumer=consumer, outbox=outbox)).outcome

    # Either an original task retry or a replacement can arrive first.
    assert await deliver(sent[0 if saved else 1][1]) is Outcome.DONE
    assert await deliver(sent[0][1]) is Outcome.STALE
    assert await deliver(sent[1][1]) is Outcome.STALE
    assert await deliver(sent[2][1]) is Outcome.STALE
    settled = client.collection(f'{namespace}_jobs').document(segment).get().to_dict()
    if saved:
        assert settled['state'] == 'result_ready' and settled['result']['result_uri'] == uri
    else:
        assert settled['state'] == 'quarantined' and settled['recovery_state'] == 'failed_held'
        assert settled['provider_intent']['failure']['reason'] == 'abandoned_running'
    assert settled['provider_intent']['token'] == paid and len(settled['provider_attempts']) == 1
    assert settled['audio_uri'] == item.audio_uri
    assert client.collection(collection).document(segment).get().to_dict()['state'] == 'closed'
    assert outbox.sweep_running(now=now + 3600) == (0, 0)
    artifacts.recover_result.assert_called_once()
    assert artifacts.recover_result.call_args.args[1] == paid
    vendor.assert_not_called()


def test_running_repair_retries_failed_create_and_respects_custody(emulator, monkeypatch):
    client, collection = emulator
    owner, segment = f'owner-{uuid.uuid4().hex}', _segment('lost')
    customer = ClientCustomerData(client)
    customer.add_user(owner)
    jobs = client.collection(f"{collection.removesuffix('_provider_stt_outbox')}_jobs")
    jobs.document(segment).set({'owner_id': owner, 'state': 'provider_running', 'enqueued_at': 100.0})
    create = Mock(side_effect=[TimeoutError(), None, None])
    outbox = FirestoreProviderSttOutbox(client, collection=collection, create_wake=create)
    now = 100_000.0
    assert outbox.sweep_running(now=now) == (0, 1)
    assert outbox.sweep_running(now=now + 599) == (0, 0)
    assert outbox.sweep_running(now=now + 600) == (1, 0)
    first = create.call_args.args[1]
    assert first == create.call_args_list[0].args[1]

    monkeypatch.setenv('BATCH_PROVIDER_RUNNING_STABLE_WAKE_ENABLED', 'false')
    assert outbox.sweep_running(now=now + 1200) == (1, 0)
    replacement = create.call_args.args[1]
    assert outbox.claim_key(segment, first, 1800, now=now + 1201) is Outcome.STALE
    monkeypatch.delenv('BATCH_PROVIDER_RUNNING_STABLE_WAKE_ENABLED')
    assert isinstance(outbox.claim_key(segment, replacement, 1800, now=now + 1201), Claim)
    assert outbox.sweep_running(now=now + 2400) == (0, 0)
    assert outbox.claim_key(segment, replacement, 1800, now=now + 2400) is Outcome.BUSY
    customer.delete_account(owner)
    assert outbox.sweep_running(now=now + 3600) == (0, 0)
    assert create.call_count == 3
