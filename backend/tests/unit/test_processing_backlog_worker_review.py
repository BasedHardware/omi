"""Worker review regressions, including real SDK traffic to a loopback query stub.

The gRPC stub implements the RunQuery ordering/cursor subset used here. This
checks SDK serialization over the emulator transport; it is not the Java
Firestore emulator and does not establish index readiness or transaction safety.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.api_core.exceptions import NotFound
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import Document, RunQueryRequest, RunQueryResponse, StructuredQuery, Value
import grpc
import pytest

from database import legal_holds
from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

from utils import processing_backlog_worker as worker
from utils.other import storage


@pytest.fixture(autouse=True)
def no_cap_hold_reservations(monkeypatch):
    # Cap-hold batch reservations (lane 6) are covered by test_cap_hold_batch_debit.py; here none are open.
    monkeypatch.setattr(worker.cap_hold_reservations, 'open_units', lambda *args, **kwargs: 0.0)


def snapshot(identity, **row):
    return SimpleNamespace(id=identity, to_dict=lambda: dict(row))


def protocol_value(value):
    """Firestore ordering for the numeric/timestamp/reference types under test."""
    proto = Value.pb(value)
    kind = proto.WhichOneof('value_type')
    if kind == 'timestamp_value':
        return 3, (proto.timestamp_value.seconds, proto.timestamp_value.nanos)
    if kind == 'reference_value':
        return 6, proto.reference_value
    if kind in {'double_value', 'integer_value'}:
        return 2, getattr(proto, kind)
    raise AssertionError(f'Unexpected cursor type: {kind}')


@pytest.fixture
def query_protocol():
    """Real SDK + loopback gRPC, isolated from all actual customer databases."""
    documents, requests = {}, []

    def run_query(request, context):
        query = request.structured_query
        requests.append(request)
        collection = request.parent + '/' + query.from_[0].collection_id
        rows = [(path, row) for path, row in documents.items() if path.rsplit('/', 1)[0] == collection]
        # The server supplies the implicit name order, but a timestamp-only
        # cursor is still a prefix: start_after excludes all equal timestamps.
        orders = list(query.order_by)
        if not any(order.field.field_path == '__name__' for order in orders):
            orders.append(
                StructuredQuery.Order(
                    field=StructuredQuery.FieldReference(field_path='__name__'), direction=orders[-1].direction
                )
            )
        assert all(order.direction == StructuredQuery.Direction.DESCENDING for order in orders)

        def key(path, row):
            return tuple(
                protocol_value(
                    Value(reference_value=path)
                    if order.field.field_path == '__name__'
                    else _helpers.encode_value(row[order.field.field_path])
                )
                for order in orders
            )

        rows.sort(key=lambda entry: key(*entry), reverse=True)
        if query.start_at.values:
            assert query.start_at.before is False
            cursor = tuple(protocol_value(value) for value in query.start_at.values)
            rows = [entry for entry in rows if key(*entry)[: len(cursor)] < cursor]
        for path, row in rows[: query.limit]:
            yield RunQueryResponse(document=Document(name=path, fields=_helpers.encode_dict(row)))

    executor = ThreadPoolExecutor(max_workers=1)
    server = grpc.server(executor)
    server.add_generic_rpc_handlers(
        (
            grpc.method_handlers_generic_handler(
                'google.firestore.v1.Firestore',
                {
                    'RunQuery': grpc.unary_stream_rpc_method_handler(
                        run_query,
                        request_deserializer=RunQueryRequest.deserialize,
                        response_serializer=RunQueryResponse.serialize,
                    )
                },
            ),
        )
    )
    port = server.add_insecure_port('127.0.0.1:0')
    assert port
    server.start()
    client = firestore.Client(project='demo-processing-backlog-review', credentials=AnonymousCredentials())
    # Not FIRESTORE_EMULATOR_HOST: a background refresh could build the shared client from it, and that
    # client would outlive this server and stall later tests in the process for 300 s per read.
    client._emulator_host = f'127.0.0.1:{port}'
    try:
        yield client, documents, requests
    finally:
        client.close()
        server.stop(0).wait(timeout=5)
        executor.shutdown(wait=True)


@pytest.mark.parametrize('kind', ['audio', 'text'])
@pytest.mark.parametrize(
    'timestamp', [1000.0, DatetimeWithNanoseconds(2026, 10, 1, nanosecond=123456000, tzinfo=timezone.utc)]
)
def test_equal_timestamp_pages_reach_every_sibling_through_sdk_protocol(monkeypatch, query_protocol, kind, timestamp):
    client, documents, requests = query_protocol
    collection = client.collection('users').document('synthetic').collection(kind)
    monkeypatch.setattr(
        worker.cap_hold if kind == 'audio' else worker.store,
        'holds' if kind == 'audio' else 'items',
        lambda uid: collection,
    )
    field = 'listed_at' if kind == 'audio' else 'started_at'
    identities = [f'capture-{index:03}' for index in range(worker.PAGE * 2 + 3)]
    for identity in identities:
        documents[collection.document(identity)._document_path] = {field: timestamp, 'state': 'held'}

    # Reproduce the old builder through the same SDK/transport. The mapping's
    # extra __name__ is dropped; the second page skips all remaining siblings.
    old_query = collection.order_by(field, direction=firestore.Query.DESCENDING)
    old_first = list(old_query.limit(worker.PAGE).stream())
    old_second = list(
        old_query.start_after({field: timestamp, '__name__': old_first[-1].reference}).limit(worker.PAGE).stream()
    )
    assert len(old_first) == worker.PAGE and old_second == []
    assert len(requests[-1].structured_query.start_at.values) == 1

    requests.clear()
    seen, cursor = [], None
    for _ in range(5):
        page = worker._page('synthetic', kind, cursor)
        if not page:
            break
        seen.extend(snap.id for _, snap in page)
        candidate = worker._candidate(*page[-1])
        cursor = {'at': candidate['at'], 'id': candidate['id']}
    else:
        pytest.fail('Cursor failed to terminate')
    assert seen == sorted(identities, reverse=True)
    assert len(set(seen)) == len(identities)
    for request in requests:
        query = request.structured_query
        assert [order.field.field_path for order in query.order_by] == [field, '__name__']
        if query.start_at.values:
            assert len(query.start_at.values) == 2
            assert protocol_value(query.start_at.values[0]) == protocol_value(_helpers.encode_value(timestamp))
            assert query.start_at.values[1].reference_value.startswith(collection._parent_info()[0] + '/')


@pytest.fixture
def job_harness(monkeypatch):
    real_page = worker._page
    real_process = worker._process
    real_selected = worker._selected
    job = {
        'state': 'processing',
        'period': '2026-10',
        'token': 'choice',
        'lease': 'lease',
        'lease_until': 1,
        'cutoff': 100,
        'remaining': 10,
        'reserved': {},
    }
    processed, finishes, scheduled = [], [], []
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_COHORT', 'all')
    monkeypatch.setenv('STT_CAP_DISPATCH_LANES', 'live,sync,batch')
    monkeypatch.setattr(worker, '_selected', AsyncMock(return_value=True))
    monkeypatch.setattr(worker.funded_processing, 'period_id', lambda: '2026-10')
    monkeypatch.setattr(worker.funded_processing, 'allowance', lambda uid: SimpleNamespace(managed=True))
    monkeypatch.setattr(worker.funded_processing, 'capacity', lambda current: (100, 100))
    monkeypatch.setattr(worker.cap_hold, 'recovery_cooldown', lambda uid: True)
    monkeypatch.setattr(worker.store, 'read', lambda uid: deepcopy(job))

    def claim(uid, token, period):
        if job['state'] != 'processing' or job['token'] != token or job['period'] != period:
            return None
        job['lease_until'] = worker.time.time() + 1800
        return 'lease'

    def fenced(token, lease):
        return job['token'] == token and job['lease'] == lease and job['lease_until'] > worker.time.time()

    def checkpoint(uid, token, lease, updates):
        if not fenced(token, lease):
            return False
        job.update(deepcopy(updates))
        return True

    def finish(uid, token, lease, period):
        finishes.append((uid, token, lease, period))
        if not fenced(token, lease) or job.get('reserved'):
            return False
        pending = job.get('pending_upgrade') or {}
        if pending.get('period') == period == job['period']:
            job.update(
                state='processing',
                token='upgrade-choice',
                remaining=pending['remaining'],
                cutoff=pending['cutoff'],
                pending_upgrade={},
                reserved={},
                scope_skipped=False,
                cursor_audio=None,
                cursor_text=None,
                lease_until=0,
            )
            return True
        if job.get('scope_skipped'):
            job.update(cursor_audio=None, cursor_text=None, scope_skipped=False, lease_until=0)
            return False
        job.update(state='waiting_choice', pending_upgrade={}, lease_until=0)
        return False

    async def run_blocking(executor, function, *args, **kwargs):
        return function(*args, **kwargs)

    async def process(uid, item):
        processed.append(deepcopy(item))
        return worker.AttemptOutcome.COMPLETE

    monkeypatch.setattr(worker.store, 'claim', claim)
    monkeypatch.setattr(worker.store, 'checkpoint', checkpoint)
    monkeypatch.setattr(worker.store, 'finish', finish)
    # This fake exercises worker composition. Root's lane separately verifies
    # the actual finish transaction's reservation and pending-upgrade predicates.
    monkeypatch.setattr(worker, 'run_blocking', run_blocking)
    monkeypatch.setattr(worker, '_process', process)
    monkeypatch.setattr(worker, '_page', lambda *args: [])
    return SimpleNamespace(
        job=job,
        processed=processed,
        finishes=finishes,
        scheduled=scheduled,
        checkpoint=checkpoint,
        real_page=real_page,
        real_process=real_process,
        real_selected=real_selected,
        claim=claim,
    )


@pytest.mark.parametrize('audio_timestamp', [False, True])
async def test_worker_merges_multiple_equal_timestamp_pages_without_drops_or_double_debits(
    monkeypatch, query_protocol, job_harness, audio_timestamp
):
    client, documents, requests = query_protocol
    harness = job_harness
    harness.job['remaining'] = 10000
    collections = {
        kind: client.collection('users').document('synthetic').collection(kind) for kind in ('audio', 'text')
    }
    monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: collections['audio'])
    monkeypatch.setattr(worker.store, 'items', lambda uid: collections['text'])
    monkeypatch.setattr(worker, '_page', harness.real_page)
    expected = []
    for index in range(worker.PAGE * 2 + 3):
        for kind in ('audio', 'text'):
            identity = f'capture-{index:03}-{kind}'
            at = datetime.fromtimestamp(1000, tz=timezone.utc) if kind == 'audio' and audio_timestamp else 1000.0
            field = 'listed_at' if kind == 'audio' else 'started_at'
            documents[collections[kind].document(identity)._document_path] = {
                field: at,
                'state': 'held',
                'created_at': 50,
                'queued_at': 50,
                'units': 1,
            }
            expected.append((kind, identity))
    for _ in range(10):
        await worker.run('synthetic', continuation=True)
        if harness.job['state'] == 'waiting_choice':
            break
    else:
        pytest.fail('Worker failed to finish bounded continuation pages')
    actual = [(item['kind'], item['id']) for item in harness.processed]
    assert actual == sorted(expected, key=lambda item: item[1], reverse=True)
    assert len(set(actual)) == len(expected)
    assert harness.job['remaining'] == 10000 - sum(item['units'] for item in harness.processed)
    assert harness.job['reserved'] == {} and len(harness.finishes) == 1
    assert isinstance(harness.job['cursor_audio']['at'], datetime if audio_timestamp else float)
    assert isinstance(harness.job['cursor_text']['at'], float)
    assert harness.scheduled == []  # Repeated durable sweeps drive the pages.


async def test_worker_observes_the_oldest_held_audio_it_examined(monkeypatch, job_harness):
    """The scheduler's paid-only age comes from the rows the worker already read."""

    def page(uid, kind, cursor):
        if kind == 'audio':
            return [
                ('audio', snapshot('newest', listed_at=900, state='held', seconds=10)),
                ('audio', snapshot('oldest', listed_at=100, state='held', seconds=10)),
            ]
        return [('text', snapshot('text', started_at=1, state='processing', units=1))]

    monkeypatch.setattr(worker, '_page', page)
    seen = []
    await worker.run('synthetic', observe=lambda at, waiting: seen.append(at))
    # Text rows carry a started_at, not a hold clock, so they never set the paid age.
    assert seen == [100.0]


@pytest.mark.parametrize('naive', [False, True])
async def test_paid_age_reads_firestore_timestamp_holds_without_deferring_the_turn(monkeypatch, job_harness, naive):
    """Legacy manifests store listed_at as a timestamp; Firestore sorts those ahead of numbers."""
    legacy = datetime(2026, 11, 1, tzinfo=None if naive else timezone.utc)

    def page(uid, kind, cursor):
        if kind == 'audio':
            return [
                ('audio', snapshot('legacy', listed_at=legacy, state='held', seconds=10)),
                (
                    'audio',
                    snapshot(
                        'numeric',
                        listed_at=legacy.replace(tzinfo=timezone.utc).timestamp() + 60,
                        state='held',
                        seconds=10,
                    ),
                ),
            ]
        return []

    monkeypatch.setattr(worker, '_page', page)
    seen = []
    await worker.run('synthetic', observe=lambda at, waiting: seen.append(at))
    assert seen == [legacy.replace(tzinfo=timezone.utc).timestamp()]


async def test_a_failing_paid_age_observer_never_costs_the_owner_their_turn(monkeypatch, job_harness):
    def page(uid, kind, cursor):
        if kind == 'audio':
            return [('audio', snapshot('held', listed_at=100, state='held', seconds=10))]
        return []

    def observe(_age, _waiting):
        raise RuntimeError('synthetic gauge failure')

    monkeypatch.setattr(worker, '_page', page)
    await worker.run('synthetic', observe=observe)
    assert [item['id'] for item in job_harness.processed] == ['held']


async def test_flags_off_worker_does_not_read_or_schedule(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')
    blocked = Mock(side_effect=AssertionError('Flag-off worker touched IO/scheduling'))
    monkeypatch.setattr(worker, 'run_blocking', blocked)
    await worker.run('synthetic')
    blocked.assert_not_called()


async def test_resumed_reservation_consumes_single_candidate_rotation_turn(monkeypatch, job_harness):
    reserved = {'kind': 'audio', 'id': 'reserved', 'units': 1, 'at': 100}
    job_harness.job['reserved'] = reserved
    page = Mock(side_effect=AssertionError('owner took a second candidate in one turn'))
    monkeypatch.setattr(worker, '_page', page)
    assert await worker.run('synthetic', max_items=1)
    assert job_harness.processed == [reserved]
    assert job_harness.job['reserved'] == {}
    assert job_harness.job['state'] == 'processing'
    page.assert_not_called()


@pytest.mark.parametrize('naive', [False, True])
async def test_mixed_datetime_numeric_queues_sort_and_compare_without_changing_cursor_types(
    monkeypatch, job_harness, naive
):
    harness = job_harness

    def timestamp(seconds):
        value = DatetimeWithNanoseconds.fromtimestamp(seconds, tz=timezone.utc)
        return value.replace(tzinfo=None) if naive else value

    harness.job['cutoff'] = timestamp(100)
    rows = {
        'audio': [
            ('audio', snapshot('audio-new', listed_at=timestamp(120), created_at=50, seconds=1)),
            ('audio', snapshot('audio-old', listed_at=timestamp(60), created_at=timestamp(5), seconds=1)),
        ],
        'text': [
            ('text', snapshot('after-choice', started_at=timestamp(200), queued_at=timestamp(101), units=1)),
            ('text', snapshot('text-middle', started_at=100.0, queued_at=40, units=1)),
        ],
    }
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: rows[kind])
    monkeypatch.setattr(worker.cap_hold, 'remaining_seconds', lambda row: 0)
    await worker.run('synthetic')
    assert [item['id'] for item in harness.processed] == ['audio-new', 'text-middle', 'audio-old']
    assert harness.job['state'] == 'waiting_choice'
    assert harness.job['cursor_audio']['at'] == timestamp(60)
    assert isinstance(harness.job['cursor_audio']['at'], datetime)
    assert harness.job['cursor_text']['at'] == 100.0
    assert isinstance(harness.job['cursor_text']['at'], float)
    assert harness.finishes == [('synthetic', 'choice', 'lease', '2026-10')]


@pytest.mark.parametrize('kind', ['audio', 'text'])
async def test_query_failure_returns_unreserved_choice_to_waiting(monkeypatch, job_harness, kind):
    harness = job_harness

    def page(uid, queue, cursor):
        if queue == kind:
            raise RuntimeError('Synthetic query rejection')
        return []

    monkeypatch.setattr(worker, '_page', page)
    await worker.run('synthetic')
    assert harness.job['state'] == 'waiting_choice'
    assert harness.job['lease_until'] == 0 and harness.job['reserved'] == {}
    assert harness.finishes == [('synthetic', 'choice', 'lease', '2026-10')]
    assert harness.processed == []


async def test_allowance_failure_before_reservation_returns_to_choice(monkeypatch, job_harness):
    harness = job_harness
    row = ('text', snapshot('capture', started_at=20, queued_at=10, units=3))
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [row] if kind == 'text' else [])
    monkeypatch.setattr(worker.funded_processing, 'allowance', Mock(side_effect=RuntimeError('Allowance unavailable')))
    await worker.run('synthetic')
    assert harness.job['state'] == 'waiting_choice'
    assert harness.job['remaining'] == 10 and harness.job['reserved'] == {}
    assert harness.processed == []


async def test_processing_exception_retries_same_reserved_identity_without_second_debit(monkeypatch, job_harness):
    harness = job_harness
    row = ('text', snapshot('capture', started_at=20, queued_at=10, units=3))
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [row] if kind == 'text' and not cursor else [])
    attempts = []

    async def process(uid, item):
        attempts.append(deepcopy(item))
        if len(attempts) == 1:
            raise RuntimeError('Application response lost')
        return worker.AttemptOutcome.COMPLETE

    monkeypatch.setattr(worker, '_process', process)
    await worker.run('synthetic')
    reserved = deepcopy(harness.job['reserved'])
    assert reserved['id'] == 'capture'
    assert harness.job['state'] == 'processing' and harness.job['remaining'] == 7
    assert harness.job['lease_until'] == 0
    await worker.run('synthetic', continuation=True)
    assert attempts == [reserved, reserved]
    assert harness.job['remaining'] == 7 and harness.job['reserved'] == {}
    assert harness.job['state'] == 'waiting_choice'


class _WorkerStopped(BaseException):
    """The process stops, so neither the erasure handler nor the queue checkpoint runs."""


@pytest.mark.parametrize('state', ['completed', 'batch_admitted'])
@pytest.mark.parametrize('failure', [_WorkerStopped(), RuntimeError('listing failed')], ids=['stopped', 'deferred'])
async def test_unverified_erasure_after_sidecar_removal_charges_the_choice_once(
    monkeypatch, job_harness, state, failure
):
    recovery = worker.cap_hold_recovery
    client = StrictFirestore(require_begun=True)
    monkeypatch.setattr(legal_holds, 'account_deletion_firestore_client', lambda **kwargs: client)
    job = job_harness.job
    reserved = {'kind': 'audio', 'id': 'held', 'units': 3, 'at': 100}
    job.update(reserved=reserved, remaining=7)
    row = {'state': state, 'metadata_path': 'chunks/synthetic/cap-held/context.enc'}
    if state == 'batch_admitted':
        row['batch_job_id'] = 'bp_job'
    ref = Mock()
    held = SimpleNamespace(id='held', exists=True, reference=ref, to_dict=lambda: dict(row))
    ref.get.return_value = held
    ref.update.side_effect = row.update
    holds = Mock()
    holds.document.return_value = ref
    monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: holds)
    monkeypatch.setattr(worker, '_selected', job_harness.real_selected)
    monkeypatch.setattr(worker, '_process', job_harness.real_process)
    monkeypatch.setattr(recovery, 'run_blocking', worker.run_blocking)
    monkeypatch.setattr(worker.cap_hold, 'decrypt', lambda data, uid: data)
    settle, projected = Mock(return_value=True), Mock(return_value=True)
    monkeypatch.setattr(recovery.sync_cap_holds, 'settle_hold', settle)
    monkeypatch.setattr(recovery.cap_hold_admission, 'handoff_projected', projected)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'release_projected', Mock())
    bucket = Mock()
    sidecar = bucket.blob.return_value
    sidecar.download_as_text.return_value = '{"origin":"sync","content_id":"content"}'
    blob = SimpleNamespace(
        name=row['metadata_path'],
        generation=1,
        metageneration=1,
        temporary_hold=False,
        bucket=SimpleNamespace(name='private'),
        delete=Mock(),
    )
    bucket.list_blobs.side_effect = [[blob], failure, [], []]
    monkeypatch.setattr(worker.cap_hold, 'get_private_cloud_sync_bucket', lambda: bucket)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: True)
    following = ('text', snapshot('next', started_at=20, queued_at=10, units=2))
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [following] if kind == 'text' and not cursor else [])
    process_text = Mock(return_value=worker.AttemptOutcome.COMPLETE)
    monkeypatch.setattr(worker, '_process_text', process_text)

    if isinstance(failure, _WorkerStopped):
        with pytest.raises(_WorkerStopped):
            await worker.run('synthetic')
        assert job['reserved'] == reserved and job['remaining'] == 7
        process_text.assert_not_called()
    else:
        await worker.run('synthetic')
    blob.delete.assert_called_once()
    ref.delete.assert_not_called()

    sidecar.download_as_text.side_effect = NotFound('previous attempt deleted the sidecar')
    if isinstance(failure, _WorkerStopped):
        await worker.run('synthetic', continuation=True)
    else:
        # The queue has already moved on. The sweep finishes the retained manifest.
        assert await recovery.finish_handoff('synthetic', held)
    ref.delete.assert_called_once()
    assert settle.call_count == (1 if state == 'completed' else 0)
    assert projected.call_count == (2 if state == 'batch_admitted' else 0)
    process_text.assert_called_once_with('synthetic', 'next')
    assert job['reserved'] == {} and job['remaining'] == 5


@pytest.mark.parametrize(
    'checkpoint', [{'state': 'completed', 'settled': True}, {'state': 'batch_admitted', 'batch_job_id': 'bp_job'}]
)
async def test_terminal_sidecar_present_or_unreadable_still_fences_cleanup(monkeypatch, job_harness, checkpoint):
    recovery = worker.cap_hold_recovery
    row = {**checkpoint, 'metadata_path': 'chunks/synthetic/cap-held/context.enc'}
    snap = snapshot('held', **row)
    metadata = Mock(return_value={'origin': 'live'})
    monkeypatch.setattr(worker.cap_hold, 'metadata', metadata)
    monkeypatch.setattr(recovery, 'enabled', lambda uid, lane: lane == 'sync')
    monkeypatch.setattr(recovery, '_erase', lambda *args: pytest.fail('unexpected erasure'))
    monkeypatch.setattr(
        recovery.cap_hold_admission, 'handoff_projected', lambda *args: pytest.fail('unexpected handoff')
    )
    assert await recovery.recovery_skip('synthetic', row) == recovery.HeldRecoverySkipOutcome.OUT_OF_SCOPE
    assert not await recovery.recover_selected('synthetic', snap)
    metadata.side_effect = TimeoutError('sidecar unavailable')
    with pytest.raises(TimeoutError):
        await recovery.recovery_skip('synthetic', row)
    with pytest.raises(TimeoutError):
        await recovery.recover_selected('synthetic', snap)


@pytest.mark.parametrize('checkpoint', [{'state': 'held'}, {'state': 'completed'}, {'state': 'batch_admitted'}])
async def test_missing_sidecar_is_not_permission_to_begin_cleanup(monkeypatch, job_harness, checkpoint):
    row = {**checkpoint, 'metadata_path': 'chunks/synthetic/cap-held/context.enc'}
    monkeypatch.setattr(worker.cap_hold, 'metadata', Mock(side_effect=NotFound('sidecar missing')))
    with pytest.raises(NotFound):
        await worker.cap_hold_recovery.recovery_skip('synthetic', row)


async def test_committed_reservation_with_lost_checkpoint_response_is_not_replaced(monkeypatch, job_harness):
    harness = job_harness
    row = ('text', snapshot('capture', started_at=20, queued_at=10, units=3))
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [row] if kind == 'text' and not cursor else [])

    def checkpoint(uid, token, lease, updates):
        result = harness.checkpoint(uid, token, lease, updates)
        if updates.get('reserved'):
            raise RuntimeError('Committed checkpoint response lost')
        return result

    monkeypatch.setattr(worker.store, 'checkpoint', checkpoint)
    await worker.run('synthetic')
    assert harness.job['state'] == 'processing' and harness.job['remaining'] == 7
    assert harness.job['reserved']['id'] == 'capture'
    assert harness.processed == []
    monkeypatch.setattr(worker.store, 'checkpoint', harness.checkpoint)
    await worker.run('synthetic', continuation=True)
    assert [item['id'] for item in harness.processed] == ['capture']
    assert harness.job['remaining'] == 7 and harness.job['state'] == 'waiting_choice'


async def test_query_failure_after_successful_reserved_retry_returns_to_choice(monkeypatch, job_harness):
    harness = job_harness
    harness.job.update(reserved={'kind': 'text', 'id': 'already-debited', 'units': 3}, remaining=7)
    monkeypatch.setattr(worker, '_page', Mock(side_effect=RuntimeError('Query rejected after application')))
    await worker.run('synthetic')
    assert [item['id'] for item in harness.processed] == ['already-debited']
    assert harness.job['reserved'] == {} and harness.job['remaining'] == 7
    assert harness.job['state'] == 'waiting_choice'


async def test_exception_cleanup_cannot_finish_newer_token(monkeypatch, job_harness):
    harness = job_harness

    def page(*args):
        harness.job.update(token='new-choice', lease='new-lease')
        raise RuntimeError('Worker superseded during query')

    monkeypatch.setattr(worker, '_page', page)
    await worker.run('synthetic')
    assert harness.job['state'] == 'processing' and harness.job['token'] == 'new-choice'
    assert harness.job['lease'] == 'new-lease' and harness.job['lease_until'] > worker.time.time()
    assert harness.finishes == [('synthetic', 'choice', 'lease', '2026-10')]
    assert harness.scheduled == []


def conversation_row(identity='capture'):
    at = datetime(2026, 10, 1, tzinfo=timezone.utc)
    return {
        'id': identity,
        'created_at': at,
        'started_at': at,
        'finished_at': at,
        'structured': {},
        'processing_deferred': True,
    }


@pytest.mark.parametrize('condition', ['missing', 'deleted', 'done', 'busy', 'deferred', 'complete'])
def test_text_attempt_reports_known_completion_separately_from_busy_lease(monkeypatch, condition):
    row = conversation_row()
    if condition == 'missing':
        row = None
    elif condition == 'deleted':
        row['deleted'] = True
    elif condition == 'done':
        row['processing_deferred'] = False
    monkeypatch.setattr(worker.conversations_db, 'get_conversation', lambda *args: row)
    claim = Mock(return_value=None if condition == 'busy' else 'item-lease')
    remove, release = Mock(), Mock()
    process = Mock(return_value=SimpleNamespace(processing_deferred=condition == 'deferred'))
    monkeypatch.setattr(worker.store, 'claim_item', claim)
    monkeypatch.setattr(worker.store, 'remove', remove)
    monkeypatch.setattr(worker.store, 'release_item', release)
    monkeypatch.setattr(worker, 'process_conversation', process)
    result = worker._process_text('synthetic', 'capture')
    if condition in {'missing', 'deleted', 'done'}:
        assert result is worker.AttemptOutcome.COMPLETE
        remove.assert_called_once_with('synthetic', 'capture')
        claim.assert_not_called()
        release.assert_not_called()
        process.assert_not_called()
    elif condition == 'busy':
        assert result is worker.AttemptOutcome.RETRY
        process.assert_not_called()
        release.assert_not_called()
    else:
        assert result is (worker.AttemptOutcome.DEFERRED if condition == 'deferred' else worker.AttemptOutcome.COMPLETE)
        remove.assert_not_called()
        release.assert_called_once_with('synthetic', 'capture', 'item-lease')
        assert process.call_args.kwargs['trigger'] is worker.ProcessingTrigger.BACKLOG_CHOICE


@pytest.mark.parametrize(
    'exists,state,recovered,expected',
    [
        (False, 'held', False, worker.AttemptOutcome.COMPLETE),
        (True, 'purged', False, worker.AttemptOutcome.COMPLETE),
        (True, 'held', True, worker.AttemptOutcome.COMPLETE),
        (True, 'held', False, worker.AttemptOutcome.RETRY),
    ],
)
async def test_audio_attempt_adapts_recovery_boolean_without_losing_unknown_attempts(
    monkeypatch, job_harness, exists, state, recovered, expected
):
    snap = SimpleNamespace(exists=exists, to_dict=lambda: {'state': state})
    holds = Mock()
    holds.document.return_value.get.return_value = snap
    monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: holds)
    recover = AsyncMock(return_value=recovered)
    monkeypatch.setattr(worker.cap_hold_recovery, 'recover_selected', recover)
    result = await job_harness.real_process('synthetic', {'kind': 'audio', 'id': 'capture'})
    assert result is expected
    if not exists or state == 'purged':
        recover.assert_not_awaited()
    else:
        recover.assert_awaited_once_with('synthetic', snap)


@pytest.mark.parametrize('include_older', [False, True])
async def test_returned_deferred_releases_reservation_and_considers_older_fitting_text(
    monkeypatch, job_harness, include_older
):
    harness = job_harness
    rows = [('text', snapshot('new-deferred', started_at=20, queued_at=10, units=6))]
    if include_older:
        rows.append(('text', snapshot('older-fitting', started_at=15, queued_at=10, units=3)))
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: rows if kind == 'text' else [])
    monkeypatch.setattr(worker, '_process', harness.real_process)
    monkeypatch.setattr(worker.conversations_db, 'get_conversation', lambda uid, identity: conversation_row(identity))
    monkeypatch.setattr(worker.store, 'claim_item', lambda *args: 'item-lease')
    release, remove = Mock(), Mock()
    monkeypatch.setattr(worker.store, 'release_item', release)
    monkeypatch.setattr(worker.store, 'remove', remove)
    attempts = []

    def process(uid, language, conversation, *, trigger):
        attempts.append(conversation.id)
        return SimpleNamespace(processing_deferred=conversation.id == 'new-deferred')

    monkeypatch.setattr(worker, 'process_conversation', process)
    await worker.run('synthetic')
    expected = ['new-deferred', 'older-fitting'] if include_older else ['new-deferred']
    assert attempts == expected
    assert harness.job['state'] == 'waiting_choice' and harness.job['reserved'] == {}
    assert harness.job['remaining'] == (1 if include_older else 4)
    assert harness.job['cursor_text']['id'] == ('older-fitting' if include_older else 'new-deferred')
    assert release.call_count == len(attempts)
    remove.assert_not_called()
    assert harness.finishes == [('synthetic', 'choice', 'lease', '2026-10')]
    assert harness.scheduled == []


@pytest.mark.parametrize('remaining', [0, 10])
async def test_exhausted_actual_allowance_finishes_without_advancing_or_scanning_the_backlog(
    monkeypatch, job_harness, remaining
):
    harness = job_harness
    harness.job['remaining'] = remaining
    rows = [
        ('text', snapshot(f'capture-{index}', started_at=20 - index, queued_at=10, units=1))
        for index in range(worker.PAGE)
    ]
    page = Mock(side_effect=lambda uid, kind, cursor: rows if kind == 'text' else [])
    monkeypatch.setattr(worker, '_page', page)
    allowance = Mock(return_value=SimpleNamespace(managed=False))
    monkeypatch.setattr(worker.funded_processing, 'allowance', allowance)
    await worker.run('synthetic')
    assert harness.job['state'] == 'waiting_choice' and harness.job['remaining'] == remaining
    assert harness.job.get('cursor_text') is None and harness.job['reserved'] == {}
    assert allowance.call_count == 1 and page.call_count == 2
    assert harness.processed == [] and harness.scheduled == []
    assert harness.finishes == [('synthetic', 'choice', 'lease', '2026-10')]


@pytest.mark.parametrize('failure', ['query', 'allowance'])
async def test_unreserved_failure_consumes_pending_upgrade_and_schedules_new_token(monkeypatch, job_harness, failure):
    harness = job_harness
    harness.job['pending_upgrade'] = {'period': '2026-10', 'remaining': 100, 'cutoff': 200}
    choose = Mock(side_effect=AssertionError('Worker created new consent'))
    monkeypatch.setattr(worker, 'choose', choose)
    if failure == 'query':
        monkeypatch.setattr(worker, '_page', Mock(side_effect=RuntimeError('Query unavailable')))
    else:
        row = ('text', snapshot('capture', started_at=20, queued_at=10, units=3))
        monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [row] if kind == 'text' else [])
        monkeypatch.setattr(
            worker.funded_processing, 'allowance', Mock(side_effect=RuntimeError('Allowance unavailable'))
        )
    await worker.run('synthetic')
    assert harness.finishes == [('synthetic', 'choice', 'lease', '2026-10')]
    assert harness.job['state'] == 'processing' and harness.job['token'] == 'upgrade-choice'
    assert harness.job['remaining'] == 100 and harness.job['pending_upgrade'] == {}
    assert harness.job['lease_until'] == 0 and harness.job['reserved'] == {}
    assert harness.scheduled == []  # The durable sweep owns the next token/page.
    monkeypatch.setattr(worker, '_page', lambda *args: [])
    await worker.run('synthetic', continuation=True)
    assert harness.finishes[-1] == ('synthetic', 'upgrade-choice', 'lease', '2026-10')
    assert harness.job['state'] == 'waiting_choice'
    choose.assert_not_called()


@pytest.mark.parametrize('kind', ['text', 'audio'])
async def test_busy_text_or_unknown_audio_retry_retains_identity_and_debits_only_once(monkeypatch, job_harness, kind):
    harness = job_harness
    field = 'started_at' if kind == 'text' else 'listed_at'
    row = (kind, snapshot('capture', **{field: 20, 'queued_at': 10, 'created_at': 10, 'units': 3}))
    monkeypatch.setattr(worker, '_page', lambda uid, queue, cursor: [row] if queue == kind and not cursor else [])
    monkeypatch.setattr(worker, '_process', harness.real_process)
    if kind == 'text':
        monkeypatch.setattr(worker.conversations_db, 'get_conversation', lambda *args: conversation_row())
        monkeypatch.setattr(worker.store, 'claim_item', Mock(side_effect=[None, 'item-lease']))
        monkeypatch.setattr(worker.store, 'release_item', Mock())
        process = Mock(return_value=SimpleNamespace(processing_deferred=False))
        monkeypatch.setattr(worker, 'process_conversation', process)
    else:
        holds = Mock()
        holds.document.return_value.get.return_value = SimpleNamespace(exists=True, to_dict=lambda: {'state': 'held'})
        monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: holds)
        monkeypatch.setattr(worker.cap_hold, 'remaining_seconds', lambda row: 3600)
        monkeypatch.setattr(worker, 'recording_units_per_hour', lambda mode: 3)
        process = AsyncMock(side_effect=[False, True])
        monkeypatch.setattr(worker.cap_hold_recovery, 'recover_selected', process)
    await worker.run('synthetic')
    reserved = deepcopy(harness.job['reserved'])
    assert reserved['id'] == 'capture' and reserved['kind'] == kind
    assert harness.job['state'] == 'processing' and harness.job['remaining'] == 7
    assert harness.job['lease_until'] == 0 and harness.finishes == []
    await worker.run('synthetic', continuation=True)
    assert harness.job['remaining'] == 7 and harness.job['reserved'] == {}
    assert harness.job['state'] == 'waiting_choice' and harness.scheduled == []
    assert process.call_count == (1 if kind == 'text' else 2)


@pytest.mark.parametrize('query_failure', [False, True])
async def test_finish_failure_is_logged_once_and_releases_lease(monkeypatch, job_harness, caplog, query_failure):
    harness = job_harness
    if query_failure:
        monkeypatch.setattr(worker, '_page', Mock(side_effect=RuntimeError('Query unavailable')))
    finish = Mock(side_effect=RuntimeError('Finish unavailable'))
    monkeypatch.setattr(worker.store, 'finish', finish)
    await worker.run('synthetic')
    finish.assert_called_once_with('synthetic', 'choice', 'lease', '2026-10')
    assert harness.job['lease_until'] == 0 and harness.scheduled == []
    assert 'outcome=finish_deferred exception_type=RuntimeError' in caplog.text


@pytest.mark.parametrize('raises', [False, True])
async def test_pending_upgrade_waits_for_reserved_attempt_to_have_known_outcome(monkeypatch, job_harness, raises):
    harness = job_harness
    reserved = {'kind': 'text', 'id': 'already-debited', 'units': 3}
    pending = {'period': '2026-10', 'remaining': 100, 'cutoff': 200}
    harness.job.update(reserved=deepcopy(reserved), remaining=7, pending_upgrade=deepcopy(pending))
    process = AsyncMock(return_value=worker.AttemptOutcome.RETRY)
    if raises:
        process.side_effect = RuntimeError('Uncertain application result')
    monkeypatch.setattr(worker, '_process', process)
    page = Mock(side_effect=AssertionError('Queried behind an unknown reservation'))
    monkeypatch.setattr(worker, '_page', page)
    await worker.run('synthetic')
    assert harness.job['reserved'] == reserved and harness.job['remaining'] == 7
    assert harness.job['pending_upgrade'] == pending and harness.job['token'] == 'choice'
    assert harness.job['lease_until'] == 0 and harness.scheduled == []
    assert len(harness.finishes) == int(raises)
    page.assert_not_called()
    process.side_effect = None
    process.return_value = worker.AttemptOutcome.COMPLETE
    monkeypatch.setattr(worker, '_page', lambda *args: [])
    await worker.run('synthetic', continuation=True)
    assert process.await_args_list[0].args == process.await_args_list[1].args == ('synthetic', reserved)
    assert harness.job['reserved'] == {} and harness.job['pending_upgrade'] == {}
    assert harness.job['token'] == 'upgrade-choice' and harness.job['remaining'] == 100
    assert harness.scheduled == []  # The durable sweep owns the next token/page.


async def test_prior_month_job_cannot_create_consent_or_claim_a_lease(monkeypatch, job_harness):
    harness = job_harness
    harness.job['period'] = '2026-09'
    harness.job['pending_upgrade'] = {'period': '2026-09', 'remaining': 100, 'cutoff': 200}
    original = deepcopy(harness.job)
    claim = Mock(side_effect=AssertionError('Old month claimed a lease'))
    monkeypatch.setattr(worker.store, 'claim', claim)
    await worker.run('synthetic')
    claim.assert_not_called()
    assert harness.job == original and harness.finishes == [] and harness.scheduled == []


async def test_reserved_attempt_rechecks_period_after_claim_before_application(monkeypatch, job_harness):
    harness = job_harness
    harness.job.update(reserved={'kind': 'text', 'id': 'already-debited', 'units': 3}, remaining=7)
    clock = {'period': '2026-10'}
    monkeypatch.setattr(worker.funded_processing, 'period_id', lambda: clock['period'])

    def claim(*args):
        lease = harness.claim(*args)
        clock['period'] = '2026-11'
        return lease

    monkeypatch.setattr(worker.store, 'claim', claim)
    await worker.run('synthetic')
    assert harness.processed == [] and harness.finishes == [] and harness.scheduled == []
    assert harness.job['reserved']['id'] == 'already-debited' and harness.job['remaining'] == 7
    assert harness.job['lease_until'] == 0


async def test_month_rollover_query_failure_does_not_continue_previous_month_upgrade(monkeypatch, job_harness):
    harness = job_harness
    harness.job['pending_upgrade'] = {'period': '2026-10', 'remaining': 100, 'cutoff': 200}
    clock = {'period': '2026-10'}
    monkeypatch.setattr(worker.funded_processing, 'period_id', lambda: clock['period'])

    def page(*args):
        clock['period'] = '2026-11'
        raise RuntimeError('Month rolled during query')

    monkeypatch.setattr(worker, '_page', page)
    await worker.run('synthetic')
    assert harness.finishes == [('synthetic', 'choice', 'lease', '2026-11')]
    assert harness.job['state'] == 'waiting_choice' and harness.job['token'] == 'choice'
    assert harness.job['remaining'] == 10 and harness.job['pending_upgrade'] == {}
    assert harness.scheduled == []


async def test_owner_visit_drains_multiple_pages_without_self_respawn(monkeypatch, job_harness):
    harness = job_harness
    harness.job['remaining'] = 100
    rows = [snapshot(str(i), started_at=100 - i, queued_at=1, units=1) for i in range(35)]

    def page(uid, kind, cursor):
        if kind == 'audio':
            return []
        offset = 0 if cursor is None else int(cursor['id']) + 1
        return [('text', snap) for snap in rows[offset : offset + worker.PAGE]]

    monkeypatch.setattr(worker, '_page', page)
    await worker.run('synthetic', max_items=100, time_budget=900)
    assert len(harness.processed) == 35
    assert harness.job['state'] == 'waiting_choice' and not harness.scheduled


async def test_monotonic_budget_stops_before_next_item_retaining_intent(monkeypatch, job_harness):
    harness = job_harness
    rows = [snapshot(str(i), started_at=90 - i, queued_at=1, units=1) for i in range(5)]
    monkeypatch.setattr(
        worker, '_page', lambda uid, kind, cursor: [('text', snap) for snap in rows] if kind == 'text' else []
    )
    now = [0.0]
    monkeypatch.setattr(worker.cap_work_budget.time, 'monotonic', lambda: now[0])

    async def process(uid, item):
        harness.processed.append(item)
        now[0] += 901
        return worker.AttemptOutcome.COMPLETE

    monkeypatch.setattr(worker, '_process', process)
    await worker.run('synthetic', max_items=100, time_budget=900)
    assert len(harness.processed) == 1
    assert harness.job['state'] == 'processing' and harness.job['reserved'] == {}
    assert harness.job['cursor_text']['id'] == '0' and not harness.finishes


async def test_prechoice_staging_remains_authorized_until_seal(monkeypatch, job_harness):
    harness = job_harness
    row = {'state': 'staging', 'created_at': 90, 'listed_at': 80, 'seconds': 1}
    snap = SimpleNamespace(id='live', to_dict=lambda: dict(row))
    monkeypatch.setattr(
        worker, '_page', lambda uid, kind, cursor: [('audio', snap)] if kind == 'audio' and not cursor else []
    )
    await worker.run('synthetic', max_items=100, time_budget=900)
    assert not harness.finishes and not harness.processed and harness.job['state'] == 'processing'
    row['state'] = 'held'  # seal retains created_at/listed_at, even after cutoff
    await worker.run('synthetic', max_items=100, time_budget=900)
    assert [p['id'] for p in harness.processed] == ['live']
    assert harness.job['state'] == 'waiting_choice'


async def test_disabled_lane_does_not_spend_estimate_or_finish_choice(job_harness, monkeypatch):
    job, processed, finishes = job_harness.job, job_harness.processed, job_harness.finishes
    row = snapshot('old-sync', listed_at=20, created_at=10, state='held', seconds=30)
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [('audio', row)] if kind == 'audio' else [])
    monkeypatch.setattr(worker, '_selected', AsyncMock(return_value=False))
    before = job['remaining']
    await worker.run('owner')
    assert job['remaining'] == before and job['reserved'] == {}
    assert job['state'] == 'processing' and len(finishes) == 1 and not processed
    assert job['cursor_audio'] is None and job['scope_skipped'] is False


async def test_skipped_lane_survives_restart_until_cursor_rewinds(job_harness, monkeypatch):
    job, processed, finishes = job_harness.job, job_harness.processed, job_harness.finishes
    job.update(scope_skipped=True, cursor_audio={'at': 20, 'id': 'excluded'})
    monkeypatch.setattr(worker, '_page', lambda *args: [])
    await worker.run('owner')
    assert job['cursor_audio'] is None and job['scope_skipped'] is False
    assert job['state'] == 'processing' and len(finishes) == 1


@pytest.mark.parametrize('origin,selected', [('live', True), ('sync', False), ('batch', False), ('unknown', False)])
async def test_worker_selects_original_encrypted_audio_lane(monkeypatch, origin, selected):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_COHORT', 'uid:owner')
    monkeypatch.setenv('STT_CAP_DISPATCH_LANES', 'live')
    ref = Mock()
    ref.document.return_value.get.return_value = SimpleNamespace(exists=True, to_dict=lambda: {'metadata': 'cipher'})
    monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: ref)
    monkeypatch.setattr(worker.cap_hold, 'metadata', lambda uid, row: {'origin': origin})
    assert await worker._selected('owner', {'kind': 'audio', 'id': 'held'}) is selected


def test_cursor_problem_accepts_only_shapes_start_after_can_seed():
    usable = [
        None,
        {'at': 1, 'id': 'hold'},
        {'at': 1000.5, 'id': 'hold'},
        {'at': DatetimeWithNanoseconds(2026, 10, 1, nanosecond=123456000, tzinfo=timezone.utc), 'id': 'hold'},
        {'at': datetime(2026, 10, 1, tzinfo=timezone.utc), 'id': 'hold'},
    ]
    for cursor in usable:
        assert worker._cursor_problem(cursor) is None, cursor
    # A null at orders below every number (the queue looks drained forever), a
    # bool at hides all dated rows, NaN/inf never match, and an empty id makes
    # the SDK build a document name with a trailing slash that the server
    # rejects with InvalidArgument on every visit.
    rejected = {
        'empty map': ({}, 'at_type'),
        'empty list': ([], 'not_a_map'),
        'empty string': ('', 'not_a_map'),
        'zero': (0, 'not_a_map'),
        'null at': ({'at': None, 'id': 'hold'}, 'at_type'),
        'bool at': ({'at': True, 'id': 'hold'}, 'at_type'),
        'nan at': ({'at': float('nan'), 'id': 'hold'}, 'at_type'),
        'inf at': ({'at': float('inf'), 'id': 'hold'}, 'at_type'),
        'string at': ({'at': '1000', 'id': 'hold'}, 'at_type'),
        'missing at': ({'id': 'hold'}, 'at_type'),
        'map at': ({'at': {'seconds': 1000}, 'id': 'hold'}, 'at_type'),
        'empty id': ({'at': 1, 'id': ''}, 'id_shape'),
        'missing id': ({'at': 1}, 'id_shape'),
        'slash id': ({'at': 1, 'id': 'users/x/stt_cap_holds/hold'}, 'id_shape'),
        'numeric id': ({'at': 1, 'id': 5}, 'id_shape'),
        'not a map': ([1, 'hold'], 'not_a_map'),
    }
    for label, (cursor, reason) in rejected.items():
        assert worker._cursor_problem(cursor) == reason, label


@pytest.mark.parametrize(
    'poisoned,reason',
    [
        ({}, 'at_type'),
        ([], 'not_a_map'),
        ('', 'not_a_map'),
        (0, 'not_a_map'),
        ({'at': None, 'id': ''}, 'at_type'),
        ({'at': 1, 'id': ''}, 'id_shape'),
        ('legacy-cursor', 'not_a_map'),
    ],
)
def test_poisoned_stored_cursor_rewinds_instead_of_rebuilding_a_rejected_query(
    monkeypatch, query_protocol, caplog, poisoned, reason
):
    client, documents, requests = query_protocol
    collection = client.collection('users').document('synthetic').collection('audio')
    monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: collection)
    for index in range(worker.PAGE + 2):
        documents[collection.document(f'hold-{index:02d}')._document_path] = {
            'listed_at': 1000 - index,
            'state': 'held',
        }

    rows = worker._page('synthetic', 'audio', dict(poisoned) if isinstance(poisoned, dict) else poisoned)
    assert [snap.id for _, snap in rows] == [f'hold-{index:02d}' for index in range(worker.PAGE)]
    assert f'outcome=cursor_invalid uid=synthetic kind=audio reason={reason}' in caplog.text
    # The repaired page is the cursorless shape: nothing reaches RunQuery that
    # the server would reject again on the next visit.
    assert not requests[-1].structured_query.start_at.values


def test_absent_cursor_does_not_emit_cursor_invalid(monkeypatch, query_protocol, caplog):
    client, documents, requests = query_protocol
    collection = client.collection('users').document('synthetic').collection('audio')
    monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: collection)
    documents[collection.document('first-hold')._document_path] = {'listed_at': 1000, 'state': 'held'}

    rows = worker._page('synthetic', 'audio', None)

    assert [snap.id for _, snap in rows] == ['first-hold']
    assert 'outcome=cursor_invalid' not in caplog.text
    assert not requests[-1].structured_query.start_at.values


async def test_owner_with_poisoned_cursors_still_drains_and_self_heals(
    monkeypatch, query_protocol, job_harness, caplog
):
    client, documents, requests = query_protocol
    harness = job_harness
    harness.job['remaining'] = 10000
    harness.job['cursor_audio'] = {'at': None, 'id': ''}
    harness.job['cursor_text'] = 'legacy-cursor'
    collections = {
        kind: client.collection('users').document('synthetic').collection(kind) for kind in ('audio', 'text')
    }
    monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: collections['audio'])
    monkeypatch.setattr(worker.store, 'items', lambda uid: collections['text'])
    monkeypatch.setattr(worker, '_page', harness.real_page)
    # Candidate order is (listed_at/started_at desc, id desc): newest capture
    # first, and for equal timestamps the text sibling outranks the audio one.
    expected = []
    for index in range(3):
        for kind in ('text', 'audio'):
            identity = f'capture-{index:02d}-{kind}'
            field = 'listed_at' if kind == 'audio' else 'started_at'
            documents[collections[kind].document(identity)._document_path] = {
                field: 1000 - index,
                'state': 'held',
                'created_at': 50,
                'queued_at': 50,
                'units': 1,
                'seconds': 1,
            }
            expected.append((kind, identity))
    for _ in range(10):
        await worker.run('synthetic', continuation=True)
        if harness.job['state'] == 'waiting_choice':
            break
    else:
        pytest.fail('Poisoned cursors stalled the owner instead of draining')
    assert [(item['kind'], item['id']) for item in harness.processed] == expected
    assert harness.job['reserved'] == {} and harness.job['remaining'] == pytest.approx(
        10000 - sum(item['units'] for item in harness.processed)
    )
    # The rewound run leaves valid cursors behind: later pages stop rewinding.
    assert worker._cursor_problem(harness.job['cursor_audio']) is None
    assert worker._cursor_problem(harness.job['cursor_text']) is None
    assert 'outcome=cursor_invalid uid=synthetic kind=audio reason=at_type' in caplog.text
    assert 'outcome=cursor_invalid uid=synthetic kind=text reason=not_a_map' in caplog.text


async def test_deferral_logs_traceback_and_owner_so_the_next_one_is_typable(monkeypatch, job_harness, caplog):
    harness = job_harness
    monkeypatch.setattr(worker, '_page', Mock(side_effect=RuntimeError('Synthetic query rejection')))
    await worker.run('synthetic')
    assert 'outcome=deferred uid=synthetic exception_type=RuntimeError' in caplog.text
    assert any(record.exc_info and record.exc_info[0] is RuntimeError for record in caplog.records)
    assert harness.job['state'] == 'waiting_choice'


async def test_post_cutoff_excluded_lane_does_not_stall_chosen_work(job_harness, monkeypatch):
    job = job_harness.job
    row = snapshot('later-sync', listed_at=200, created_at=200, state='held', seconds=30)
    monkeypatch.setattr(worker, '_page', lambda uid, kind, cursor: [('audio', row)] if kind == 'audio' else [])
    selection = AsyncMock(return_value=False)
    monkeypatch.setattr(worker, '_selected', selection)
    await worker.run('owner')
    selection.assert_not_called()
    assert job_harness.finishes and not job.get('scope_skipped')


@pytest.mark.parametrize('failure', ['lookup', 'metadata'])
async def test_unreadable_provenance_stays_paused_without_spend(monkeypatch, failure):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_COHORT', 'all')
    ref = Mock()
    ref.document.return_value.get.return_value = SimpleNamespace(exists=True, to_dict=lambda: {'metadata': 'cipher'})
    monkeypatch.setattr(worker.cap_hold, 'holds', lambda uid: ref)
    monkeypatch.setattr(worker.cap_hold, 'metadata', Mock(side_effect=OSError('synthetic storage failure')))
    if failure == 'lookup':
        ref.document.return_value.get.side_effect = OSError('synthetic manifest read failure')
    assert not await worker._selected('owner', {'kind': 'audio', 'id': 'held'})


def test_foreign_backlog_row_defers_without_claiming_item(monkeypatch):
    monkeypatch.setattr(
        worker.conversations_db,
        'get_conversation',
        lambda *_: {'processing_deferred': True, 'finalization_engine': 'go', 'finalization_owner_epoch': 1},
    )
    claim = Mock()
    monkeypatch.setattr(worker.store, 'claim_item', claim)

    assert worker._process_text('u', 'c') is worker.AttemptOutcome.DEFERRED
    claim.assert_not_called()
