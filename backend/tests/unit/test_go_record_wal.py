"""Synthetic Record WAL custody across Go admission, a lost response and rollback."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from fastapi.responses import JSONResponse

import pytest

from config import go_batch
from config.go_batch import record_wal_route_enabled
from config.policy import BatchUnitPolicy
from config.record_audio import record_identity
from database import batch_engine_pin as pins, batch_pipeline_coalescing as groups
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import FirestoreStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from tests.unit.test_batch_upload_coalescing import member, store as group_store
from utils.batch_pipeline import go_record_wal, go_session, go_session_intake, intake, live_upload
from utils.batch_pipeline.audio import audio_unit

UID, CID = 'synthetic', 'target'
PIN = pins.EnginePin('go', 3)
POLICY = BatchUnitPolicy(batch_enabled=True)
UNIT = audio_unit(1700000000, bytes(32000))
TARGET = dict(
    record_lane_owner='batch_sync_v1',
    client_device_id='device',
    private_cloud_sync_enabled=True,
    source='omi',
    started_at=datetime.fromtimestamp(UNIT.capture_at, timezone.utc),
    language='en',
)
OWNER = dict(batch_engine='go', batch_engine_epoch=3, go_batch_external=True)


class SyntheticStore(FirestoreStore):
    def run_read_only(self, body, *, deadline=None):
        # StrictFirestore supports transactional reads but not the gRPC snapshot transport.
        return self.run(body)


def _install_store(monkeypatch, module, client):
    store = SyntheticStore('batch_pipeline_dev', firestore_client=client)
    monkeypatch.setattr(module, 'FirestoreStore', lambda namespace: store)
    return store


@pytest.fixture
def reads(monkeypatch):
    seen = []
    original = StrictFirestoreDocument.get

    def get(ref, *args, **kwargs):
        seen.append(ref.path)
        return original(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    return seen


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv('GO_BATCH_RECORD_WAL_ROUTE', 'on')
    monkeypatch.setenv('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', 'true')
    monkeypatch.delenv('GO_BATCH_SESSION_UID_ALLOWLIST', raising=False)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic')
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'x' * 32)
    monkeypatch.setattr(go_batch, 'production_session_cohort', lambda: True)
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 100)
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)


@pytest.mark.parametrize('value', [None, 'off', 'true', 'invalid', 'on'])
def test_closed_switch(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('GO_BATCH_RECORD_WAL_ROUTE', raising=False)
    else:
        monkeypatch.setenv('GO_BATCH_RECORD_WAL_ROUTE', value)
    assert record_wal_route_enabled() is (value == 'on')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'kind', ['ordinary', 'sync', 'enroll', 'timeout', 'repair', 'repin', 'byok', 'checkpoint', 'deleted', 'merged']
)
async def test_journal_keeps_target_content_and_epoch(monkeypatch, enabled, kind, reads):
    from utils.capture import batch_coverage

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    target = {} if kind == 'ordinary' else TARGET
    owner_key = ('batch_pipeline_dev_owners', privacy_owner_key(UID))
    client = StrictFirestore(
        {
            owner_key: OWNER,
            ('users', UID): {'private_cloud_sync_enabled': True},
            ('users', UID, 'conversations', CID): target,
        }
    )
    _install_store(monkeypatch, intake, client)
    content = 'a' * 64
    calls = []

    def authorize(store, seed, *, snapshots):
        snapshots.update(
            user={'private_cloud_sync_enabled': True, 'byok': {'active': kind == 'byok'}}, conversations={CID: target}
        )
        return SimpleNamespace(generation=0)

    def submit(method, path, uid, body, **kwargs):
        assert method == 'POST' and uid == UID
        wire = json.loads(body)
        calls.append(wire)
        if kind == 'timeout':
            raise go_session.GoAdmissionUnavailable('timeout')
        return dict(version=1, disposition='accepted', upload_id='bp_go_' + wire['chunk_keys'][0])

    def enroll(store, uid, *, content_id):
        assert content_id == content and uid == UID and kind == 'enroll'
        return PIN

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    monkeypatch.setattr(go_session_intake, 'begin_go_handoff', enroll)
    monkeypatch.setattr(batch_coverage, 'decode_for_intake', lambda *a, **kw: iter([UNIT]))
    monkeypatch.setattr(go_session, '_call', submit)
    if kind in ('deleted', 'merged'):
        client.rows['users', UID, 'conversations', CID] = dict(
            TARGET, deleted=True, sync_merged_into='replacement' if kind == 'merged' else None
        )

        async def stale_status(uid, previous, cid, **kwargs):
            calls.append('generic status')
            return JSONResponse({}, status_code=200)

        monkeypatch.setattr(go_session_intake, 'prior_go_response', stale_status)
    if kind in ('repair', 'deleted', 'merged'):
        client.rows['users', UID, 'sync_content_ledger_dev', content] = dict(
            engine='go', job_id='bp_go_' + 'b' * 64, status='go_session_receipt'
        )
    if kind == 'repin':
        client.rows[owner_key] = dict(OWNER, batch_engine_epoch=4)
    response = await intake.accept_upload(
        uid=UID,
        job_id='original',
        content_id=content,
        paths=['one'],
        lane='fresh',
        recording_age_seconds=1,
        source='omi',
        should_lock=False,
        conversation_id=CID,
        client_device_id='device',
        client_platform='ios',
        policy=POLICY,
        routing_pin=pins.EnginePin() if kind == 'enroll' else PIN,
        repair_job_id='bp_original' if kind == 'repair' else None,
        intake_context={'end_id': 'checkpoint'} if kind == 'checkpoint' else {},
    )
    assert response is not None
    if kind in ('repair', 'byok', 'checkpoint', 'repin', 'deleted', 'merged'):
        assert response.status_code == (409 if kind == 'repair' else 503)
        assert not calls
        return
    assert len(reads) == (1 if kind == 'ordinary' else 8)
    assert len(calls) == 1
    wire = calls[0]
    assert 'kind' not in wire and wire['content_id'] == content
    meta = wire['chunks'][0]['meta']
    assert (meta['conversation_id'], meta['privacy_generation'], meta['engine_epoch']) == (CID, 0, 3)
    assert response.status_code == (503 if kind == 'timeout' else 202)
    assert not any(tx.has_written for tx in client.transactions)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'fault',
    [
        'none',
        'earlier_epoch',
        'later_epoch',
        'own_lease',
        'other_lease',
        'packed',
        'finish',
        'bad_count',
        'changed',
        'revision',
        'deleted',
        'repin',
        'partial',
        'missing',
        'prior',
        'unbound',
        'failed',
        'off',
    ],
)
async def test_live_alias_needs_exact_completed_native_seal(monkeypatch, enabled, fault, reads):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    content, segment = record_identity(UID, CID)
    units = [UNIT]
    if fault == 'finish':
        units = [audio_unit(UNIT.capture_at, bytes(300 * 32000)), audio_unit(UNIT.capture_at + 300, bytes(32000))]
    upload = go_session.Upload(UID)
    try:
        for unit in units:
            upload.add(unit.wav, unit.capture_at, 'gpu', {})
        handle = upload.handle()
    finally:
        upload.close()
    # A parked owner comes back to Go at the next epoch, so a finished recording can be one or more behind the pin.
    epoch = {'earlier_epoch': 2, 'later_epoch': 4}.get(fault, 3)
    marker = dict(engine_epoch=epoch, upload_revision=2, claim_token='token')
    target = ('users', UID, 'conversations', CID)
    owner = ('batch_pipeline_dev_owners', privacy_owner_key(UID))
    ledger = ('users', UID, 'sync_content_ledger_dev')
    alias = (*ledger, 'wal')
    client = StrictFirestore(
        {
            ('users', UID): {'private_cloud_sync_enabled': True},
            target: dict(
                TARGET,
                record_lane_owner='batch_live_v1',
                record_audio_closed=True,
                record_upload_revision=2,
                status='completed',
                record_audio_partial=fault == 'partial',
            ),
            owner: OWNER,
            (*ledger, content): dict(
                marker, engine='go', job_id=handle, status='go_session_receipt', kind='native_record'
            ),
            ('batch_pipeline_dev_jobs', segment): dict(
                owner_id=UID,
                conversation_id=CID,
                privacy_generation=0,
                record_content_id=content,
                state='committed',
                go_native_record=dict(marker, handle=handle, completed_at=1, failed_segments=0),
            ),
        }
    )
    store = _install_store(monkeypatch, live_upload, client)
    leases = {'self': True}
    if fault in ('own_lease', 'other_lease'):
        monkeypatch.setattr('utils.sync.record_token_lease.upload_session', lambda uid, cid: 'self')
        if fault == 'other_lease':
            leases['other'] = True
        client.rows[target]['record_upload_sessions'] = leases.copy()
    if fault == 'off':
        monkeypatch.delenv('GO_BATCH_RECORD_WAL_ROUTE')
    if fault == 'unbound':
        client.rows[alias] = dict(engine='go', status='go_session_receipt', job_id=handle, engine_epoch=2)
    if fault == 'prior':
        client.rows[alias] = {'job_id': 'other', 'status': 'owner_cancelled'}

    def decode(paths, *, max_seconds):
        if fault == 'changed':
            return iter([audio_unit(UNIT.capture_at, bytes(2))])
        if fault == 'finish' and max_seconds == 3600:
            return iter([audio_unit(UNIT.capture_at, bytes(301 * 32000))])
        return iter(units)

    monkeypatch.setattr(go_record_wal, 'decode_units', decode)

    status_calls = []

    def status(uid, job, *, replay=False):
        status_calls.append(job)
        assert uid == UID and job == handle
        if fault == 'revision':
            client.rows[target]['record_upload_revision'] += 1
        if fault == 'deleted':
            client.rows[target]['deleted'] = True
        if fault == 'repin':
            client.rows[owner]['batch_engine_epoch'] += 1
        if fault == 'missing':
            return None
        return dict(
            job_id=job,
            status='completed',
            total_files=2 if fault == 'bad_count' else len(units),
            total_segments=len(units),
            lane='fresh',
            poll_after_ms=0,
            failed_segments=int(fault == 'failed'),
        )

    monkeypatch.setattr(go_session, 'status', status)
    args: dict[str, Any] = dict(
        uid=UID,
        conversation_id=CID,
        paths=['one', 'two'] if fault == 'packed' else ['one'],
        content_id='wal',
        source='omi',
        client_device_id='device',
        loaded_conversation=client.rows[target],
        replay_pin=PIN,
        policy=POLICY,
    )
    result = await live_upload.registered_record_response(**args)
    assert isinstance(result, JSONResponse)
    if fault == 'unbound':
        assert not status_calls
    if fault in ('own_lease', 'other_lease'):
        assert client.rows[target]['record_upload_sessions'] == leases
    if fault in ('none', 'earlier_epoch', 'packed', 'finish', 'own_lease'):
        assert result.status_code == 202, result.body
        # One routing read finds the Go native_record fence first.
        assert len(reads) == 19
        assert client.rows[alias]['job_id'] == handle
        monkeypatch.delenv('GO_BATCH_RECORD_WAL_ROUTE')
        again = await live_upload.registered_record_response(**args)
        assert len(reads) == 34
        assert isinstance(again, JSONResponse) and again.body == result.body
        assert (
            await go_session_intake.prior_go_response(UID, client.rows[alias], CID, store=store)
        ).body == result.body
        assert sum(len(tx.sets) for tx in client.transactions) == 1
        status_calls.clear()
        for changes in ({'record_content_id': None}, {'record_content_id': 'other'}, {'privacy_generation': 1}):
            stale = dict(client.rows[alias], **changes)
            assert (await go_session_intake.prior_go_response(UID, stale, CID, store=store)).status_code == 409
        assert (await go_session_intake.prior_go_response(UID, client.rows[alias], None)).status_code == 503
        assert not status_calls
    else:
        if fault == 'off':
            # One extra intake read: no completed Python record exists to prove against.
            assert len(reads) == 9
        # A conversation deleted mid-proof stays a paced 503 wait (cause=privacy_blocked)
        # until shipped clients handle 409 record_capture_privacy_blocked terminally (#28256).
        assert result.status_code == 503
        assert not any(tx.sets for tx in client.transactions)


def test_group_cannot_claim_after_pin(enabled):
    store = group_store()
    store.rows['owners', 'owner-hash'] = OWNER
    assert groups.enqueue(store, member('one'), 'key', 10) is None
    assert ('content', 'owner/one') not in store.rows


@pytest.mark.parametrize('cause', ['coalescing_receipt', 'prior_custody', 'pin_state'])
def test_handoff_refusal_preserves_custody_and_labels_the_gate(monkeypatch, enabled, cause):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(go_session, 'require_ready_transport', lambda uid: None)
    rows: dict[tuple[str, ...], dict] = {
        ('batch_pipeline_dev_coalesce_quota', 'global'): {'owners': {privacy_owner_key(UID): 1}}
    }
    if cause == 'prior_custody':
        rows['users', UID, 'sync_content_ledger_dev', 'wal'] = {'status': 'processing'}
    if cause == 'pin_state':
        rows['batch_pipeline_dev_owners', privacy_owner_key(UID)] = dict(OWNER, batch_engine='to_python')
    client = StrictFirestore(rows)
    with pytest.raises(pins.GoCohortRefused) as error:
        pins.begin_go_handoff(SimpleNamespace(client=client, namespace='batch_pipeline_dev'), UID, content_id='wal')
    assert error.value.cause.value == cause
    assert not client.transactions[0].has_written


@pytest.mark.parametrize('route', ['off', ''])
def test_draining_receipts_block_handoff_whatever_the_wal_route_says(monkeypatch, enabled, route):
    monkeypatch.setenv('GO_BATCH_RECORD_WAL_ROUTE', route)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(go_session, 'require_ready_transport', lambda uid: None)
    rows: dict[tuple[str, ...], dict] = {
        ('batch_pipeline_dev_coalesce_quota', 'global'): {'owners': {privacy_owner_key(UID): 1}}
    }
    client = StrictFirestore(rows)
    with pytest.raises(pins.GoCohortRefused) as error:
        pins.begin_go_handoff(SimpleNamespace(client=client, namespace='batch_pipeline_dev'), UID)
    assert error.value.cause.value == 'coalescing_receipt'
    assert not client.transactions[0].has_written


@pytest.mark.parametrize(
    'change',
    [
        {'language': 'multi'},
        {'record_lane_owner': 'batch_live_v1'},
        {'client_device_id': 'foreign'},
        {'deleted': True},
        {'uses_custom_stt': True},
        {'private_cloud_sync_enabled': False},
        {'record_wal_handoff_present': True},
        {'external_data': {'server_batch_only': True}},
    ],
)
def test_unsupported_sync_target_does_not_enroll(enabled, change):
    owner, route = go_session_intake.record_route(
        UID, POLICY, {**TARGET, **change}, {}, 'omi', 'device', {}, True, {}, False, 'fresh', intake.LegacySyncMode.DARK
    )
    assert owner and route is None


def test_disappearing_target_cannot_turn_into_ordinary_upload(enabled):
    owner, route = go_session_intake.record_route(
        UID,
        POLICY,
        {},
        {},
        'omi',
        'device',
        {'sync_record_snapshot': True},
        True,
        {},
        False,
        'fresh',
        intake.LegacySyncMode.DARK,
    )
    assert owner and route is None


def test_wal_cannot_be_detached_from_its_record():
    assert go_record_wal.overlaps_target(TARGET, UNIT, UNIT.capture_at)
    assert not go_record_wal.overlaps_target(TARGET, UNIT, UNIT.capture_at - 10)
    assert not go_record_wal.overlaps_target(TARGET, SimpleNamespace(recovery_id='untrusted'), UNIT.capture_at)


@pytest.mark.asyncio
@pytest.mark.parametrize('rollback', ['none', 'wal', 'both'])
@pytest.mark.parametrize('case', ['missing', 'merged', 'tombstone', 'ordinary', 'private', 'target_private'])
async def test_projected_go_receipt_checks_current_target(monkeypatch, enabled, reads, case, rollback):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    if rollback != 'none':
        monkeypatch.setenv('GO_BATCH_RECORD_WAL_ROUTE', 'off')
    if rollback == 'both':
        monkeypatch.setenv('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', 'false')
    content = 'a' * 64
    handle = 'bp_go_' + 'b' * 64
    target = ('users', UID, 'conversations', CID)
    rows = {
        ('users', UID): {'private_cloud_sync_enabled': case != 'private'},
        ('batch_pipeline_dev_owners', privacy_owner_key(UID)): OWNER,
        ('users', UID, 'sync_content_ledger_dev', content): dict(
            engine='go', engine_epoch=2, job_id=handle, status='go_session_receipt'
        ),
        target: {'source': 'omi'},
    }
    if case == 'missing':
        del rows[target]
    elif case == 'merged':
        rows[target] = dict(deleted=True, sync_merged_into='replacement')
        rows['users', UID, 'conversations', 'replacement'] = {'source': 'omi'}
    elif case == 'target_private':
        rows[target] = {'private_cloud_sync_enabled': False}
    elif case == 'tombstone':
        rows['users', UID, 'deleted_conversations', CID] = {'deleted': True}
    client = StrictFirestore(rows)
    _install_store(monkeypatch, intake, client)
    calls = []

    def status(uid, job, *, replay=False):
        calls.append((uid, job))
        return dict(job_id=handle, status='completed', total_files=1, total_segments=1, poll_after_ms=0, lane='fresh')

    monkeypatch.setattr(go_session, 'status', status)
    response = await intake.accept_upload(
        uid=UID,
        job_id='original',
        content_id=content,
        paths=['one'],
        lane='fresh',
        recording_age_seconds=1,
        source='omi',
        should_lock=False,
        conversation_id=CID,
        client_device_id='device',
        client_platform='ios',
        policy=POLICY,
        routing_pin=PIN,
    )
    assert response is not None
    assert not any(tx.has_written for tx in client.transactions)
    if case == 'ordinary':
        assert response.status_code == 202 and json.loads(bytes(response.body))['job_id'] == handle
        assert calls == [(UID, handle)]
        assert len(reads) == (6 if rollback == 'both' else 7)
    else:
        assert calls == []
        assert response.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize('cid', [None, CID], ids=['ordinary', 'sync_recording'])
@pytest.mark.parametrize('state', ['completed', 'failed', 'reopenable'])
async def test_a_file_from_an_earlier_go_epoch_is_answered_or_retried(monkeypatch, enabled, cid, state):
    """After a parked owner returns to Go, the ledger holds the old epoch's receipts. Only a file Go would
    transcribe again goes back to admission, at the owner's current epoch."""
    from utils.capture import batch_coverage

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    content, handle = 'a' * 64, 'bp_go_' + 'b' * 64
    receipt = dict(engine='go', engine_epoch=2, job_id=handle, status='go_session_receipt')
    ledger = ('users', UID, 'sync_content_ledger_dev', content)
    rows: dict[tuple[str, ...], dict] = {
        ('users', UID): {'private_cloud_sync_enabled': True},
        ('batch_pipeline_dev_owners', privacy_owner_key(UID)): OWNER,
        ledger: receipt,
        ('users', UID, 'conversations', CID): TARGET,
    }
    client = StrictFirestore(rows)
    _install_store(monkeypatch, intake, client)
    calls = []

    def status(uid, job, *, replay=False):
        assert (uid, job) == (UID, handle)
        reply = dict(job_id=handle, total_files=1, total_segments=1, poll_after_ms=0, lane='fresh')
        if state == 'reopenable':
            return dict(reply, status='failed', reopenable=True)
        return dict(reply, status=state)

    def submit(method, path, uid, body, **kwargs):
        wire = json.loads(body)
        if path == go_session.REPEATS_PATH:
            return dict(version=1, chunks=[])
        calls.append(wire)
        return dict(version=1, disposition='accepted', upload_id='bp_go_' + wire['chunk_keys'][0])

    monkeypatch.setattr(go_session, 'status', status)
    monkeypatch.setattr(go_session, '_call', submit)
    monkeypatch.setattr(batch_coverage, 'decode_for_intake', lambda *a, **kw: iter([UNIT]))
    response = await intake.accept_upload(
        uid=UID,
        job_id='original',
        content_id=content,
        paths=['one'],
        lane='fresh',
        recording_age_seconds=1,
        source='omi',
        should_lock=False,
        conversation_id=cid,
        client_device_id='device',
        client_platform='ios',
        policy=POLICY,
        routing_pin=PIN,
        intake_context={},
    )
    assert response is not None and response.status_code == 202, response and response.body
    body = json.loads(response.body)
    if state == 'reopenable':
        assert body['status'] == 'queued' and [wire['content_id'] for wire in calls] == [content]
        assert calls[0]['chunks'][0]['meta']['engine_epoch'] == PIN.epoch
    else:
        assert (body['status'], body['job_id'], calls) == (state, handle, [])
    assert client.rows[ledger] == receipt
