"""An ordinary Go upload and a separate reserved native recording share an owner."""

from copy import deepcopy
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
import json

import pytest

from config import go_batch
from config.policy import BatchUnitPolicy, ProjectionPolicy
from config.record_audio import record_identity
from database import conversations
from database.batch_engine_pin import EXTERNAL_PIN, GoAdmissionRequired, pin_fields, read_pin
from database.batch_pipeline_staging import artifact_id
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_live import recording
from tests.unit.test_batch_pipeline_owner_chain_projection import SUCCESS_PAYLOAD
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import go_session, go_session_intake, intake, live
from utils.batch_pipeline.audio import RATE, audio_unit, with_context
from utils.batch_pipeline.contracts import WorkResult
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.projection import Projector
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.batch_pipeline.source_audio import MAGIC
from utils.observability import batch_rollout
from utils.subscription import TranscriptionAllowance


async def _sync_upload(monkeypatch, uid, store, owner):
    sync_content, posts, response, _ = await _sync_upload_response(monkeypatch, uid, store, owner, lookup='on')
    assert response.status_code == 202
    handle = json.loads(response.body)['job_id']
    assert posts == [handle]
    return sync_content, posts, handle


async def _sync_upload_response(monkeypatch, uid, store, owner, *, lookup, receipt_result='miss'):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    if lookup is None:
        monkeypatch.delenv('GO_BATCH_SESSION_RECEIPT_LOOKUP', raising=False)
    else:
        monkeypatch.setenv('GO_BATCH_SESSION_RECEIPT_LOOKUP', lookup)
    monkeypatch.delenv('GO_BATCH_SESSION_UID_ALLOWLIST', raising=False)
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_ROUTE', raising=False)
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 100)
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda namespace: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'select_intake_route', lambda *a, **kw: (None, False, None))
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store: read_pin(store.rows[owner]))

    def authorize(store, seed, *, snapshots):
        snapshots['user'] = {'private_cloud_sync_enabled': True}
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    sync_content = 'a' * 64
    posts = []
    events = []

    def decode(_):
        events.append('decode')
        return iter([audio_unit(10, bytes(2 * RATE))])

    def workerd(method, path, owner_id, body=None, **kwargs):
        assert owner_id == uid
        if method == 'GET':
            assert path.endswith('/' + posts[0])
            return {'job_id': posts[0], 'status': 'completed'}
        if path == '/internal/batch/session-receipt':
            events.append('lookup')
            assert json.loads(body) == {'epoch': 7, 'content_id': sync_content}
            if receipt_result == 'old_workerd':
                return None  # _call maps a missing route (404) to None.
            if receipt_result == 'unavailable':
                raise go_session.GoAdmissionUnavailable('session workerd request unavailable')
            if receipt_result == 'malformed':
                return {'version': 1, **json.loads(body)}  # Missing receipt is not an explicit miss.
            return {'version': 1, **json.loads(body), 'receipt': None}
        assert path == go_session.ADMISSION_PATH
        events.append('admit')
        wire = json.loads(body)
        assert wire['content_id'] == sync_content and 'kind' not in wire
        assert wire['chunks'][0]['meta']['engine_epoch'] == 7
        posts.append('bp_go_' + wire['chunk_keys'][0])
        return {'version': 1, 'disposition': 'accepted', 'upload_id': posts[0]}

    monkeypatch.setattr(go_session, '_call', workerd)
    response = await intake.accept_upload(
        uid=uid,
        job_id='ordinary',
        content_id=sync_content,
        paths=['capture.bin'],
        lane='fresh',
        recording_age_seconds=1,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
        policy=BatchUnitPolicy(batch_enabled=True),
        decode=decode,
    )
    assert response is not None
    return sync_content, posts, response, events


@pytest.mark.parametrize(
    'lookup,receipt_result,status,expected',
    [
        (None, 'old_workerd', 202, ['decode', 'admit']),
        ('off', 'old_workerd', 202, ['decode', 'admit']),
        ('invalid', 'old_workerd', 202, ['decode', 'admit']),
        ('on', 'old_workerd', 503, ['lookup']),
        ('on', 'unavailable', 503, ['lookup']),
        ('on', 'malformed', 503, ['lookup']),
        ('on', 'miss', 202, ['lookup', 'decode', 'admit']),
    ],
)
async def test_targetless_upload_receipt_lookup(monkeypatch, lookup, receipt_result, status, expected):
    uid = 'synthetic'
    store: Any = MemoryStore()
    store.namespace = 'batch_pipeline_test_live'
    owner = ('owners', owner_key(uid))
    store.rows[owner] = {'batch_engine': 'go', 'batch_engine_epoch': 7, EXTERNAL_PIN: True}
    _, posts, response, events = await _sync_upload_response(
        monkeypatch, uid, store, owner, lookup=lookup, receipt_result=receipt_result
    )
    assert response.status_code == status
    assert events == expected
    assert posts == ([json.loads(response.body)['job_id']] if status == 202 else [])


def _project_twice(monkeypatch, store, uid, content, segment, staged, target, now):
    client = store.client
    owner = ('owners', owner_key(uid))
    # Replay the merged result through the actual record assignment transaction.
    monkeypatch.setattr(conversations, 'index_sync_assignment', lambda *a: None)
    monkeypatch.setattr(conversations, 'find_sync_live_overlap_candidates', lambda *a, **kw: ())
    for table, key in (owner, ('jobs', segment), ('results', segment)):
        client.rows[(f'{store.namespace}_{table}', key)] = deepcopy(store.rows[table, key])
    client.rows[(f'{store.namespace}_jobs', segment)]['policy_parts'] = {'projection': ProjectionPolicy().to_dict()}
    client.rows[sync_content_ledger_ref(client, uid, content).path] = store.rows['content', f'{uid}/{content}']
    projector = Projector(
        store,
        Mock(return_value={**SUCCESS_PAYLOAD, 'audio_seconds': 2}),
        clock=lambda: now + 4,
        fetch_audio=lambda item: staged[item.segment_id],
    )
    for _ in range(2):
        projector._assign(segment, *projector.store.read(segment), finish=False)  # pyright: ignore[reportPrivateUsage]
        assert client.rows[target]['record_projection_revision'] == 1
        # StrictFirestore stores the ArrayUnion transform instead of applying it.
        for table in ('jobs', 'results'):
            saved = client.rows[(f'{store.namespace}_{table}', segment)]
            if 'conversation_ids' in saved and not isinstance(saved['conversation_ids'], list):
                saved['conversation_ids'] = list(saved['conversation_ids'].values)


def _reserve_record(monkeypatch, store, uid, during_stage=None):
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    row = recording(record_audio_closed=True, record_upload_revision=1)
    store.rows['conversations', 'synthetic/record'] = row
    assert live.register_recording(uid, row, store=store, now=0)
    content, segment = record_identity(uid, 'record')
    pending = store.rows['jobs', segment]
    target = ('users', uid, 'conversations', 'record')
    client = StrictFirestore({target: row, ('users', uid): {'data_protection_level': 'standard'}})
    store.client = client

    staged = {}

    def stage(item, body, **kwargs):
        staged[item.segment_id] = with_context(
            audio_unit(100, bytes(4 * RATE)).wav, json.loads(body[len(MAGIC) :])['context']
        )
        if during_stage:
            during_stage()
        uri = 'gs://fixture/manifest#1'
        store.rows['artifacts', artifact_id(item.segment_id, uri)] = {'owner_id': uid, 'privacy_generation': 0}
        return uri

    def retained(*args, **kwargs):
        yield 100, 2, [{'bucket': 'fixture', 'path': 'fixture', 'generation': 1, 'frames': 2 * RATE}]

    monkeypatch.setattr(live, 'create_storage_client', object)
    monkeypatch.setattr(
        live, 'create_artifact_store', lambda *a: SimpleNamespace(key_for_owner=lambda uid: b'x', stage_audio=stage)
    )
    monkeypatch.setattr(
        live, 'authorize_record_language', AsyncMock(return_value=(SimpleNamespace(level='standard'), False))
    )
    chunk = {'bucket': 'fixture', 'path': 'fixture', 'generation': 1, 'timestamp': 100.0, 'size': 4 * RATE}
    monkeypatch.setattr(live, 'list_audio_chunks', lambda *a, **kw: [chunk])
    monkeypatch.setattr(live, 'retained_record_units', retained)
    return content, segment, pending, staged, target


@pytest.mark.parametrize('engine', ['to_go', 'go'])
@pytest.mark.parametrize('rollback', ['open', 'closed', 'parked', 'parking_during_stage'])
async def test_external_go_sync_and_reserved_live_record_finish_independently(monkeypatch, caplog, engine, rollback):
    uid = 'synthetic'
    store: Any = MemoryStore()
    store.namespace = 'batch_pipeline_test_live'
    owner = ('owners', owner_key(uid))
    pin = {'batch_engine': engine, 'batch_engine_epoch': 7, EXTERNAL_PIN: True}
    store.rows[owner] = dict(pin)
    failures = (batch_rollout.go_admission_required, batch_rollout.custody_conflict)
    before = [counter._value.get() for counter in failures]
    sync_content, posts, handle = await _sync_upload(monkeypatch, uid, store, owner)
    if rollback != 'open':
        # No further sync upload to finish handback.
        monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 0)
        monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
        assert go_batch.external_batch_rollback_active()

    def park():
        pin.update(batch_engine='to_python', go_batch_handback_cursor='b' * 64)
        store.rows[owner].update(pin)

    if rollback == 'parked':
        park()
    content, segment, pending, staged, target = _reserve_record(
        monkeypatch, store, uid, park if rollback == 'parking_during_stage' else None
    )
    await live.drain_recordings(store)
    assert 'event=batch_live_admission outcome=retry' not in caplog.text
    assert store.rows['jobs', segment]['state'] == 'ready'
    replay = await live.admit_recording(store, pending)
    assert replay == {'outcome': 'batch', 'job_id': 'bp_' + content}
    assert store.rows['content', f'{uid}/{content}']['job_id'] == replay['job_id']
    assert ('content', f'{uid}/{sync_content}') not in store.rows
    queue = Scheduler(store)
    now = store.rows['jobs', segment]['available_at']
    (lease,) = queue.pull(now)
    # Simulate the compute service granting this lease and returning one result.
    store.rows['jobs', segment]['compute_admission_token'] = lease.token
    assert queue.complete(WorkResult(segment, 'gs://fixture/result'), lease.token, now + 1)
    merger = OrderedMerge(store)
    entry = merger.commit_next(uid, now + 2)
    assert entry is not None and entry['segment_id'] == segment
    assert merger.commit_next(uid, now + 3) is None
    _project_twice(monkeypatch, store, uid, content, segment, staged, target, now)
    assert go_session.status(uid, handle) == {'job_id': handle, 'status': 'completed'}
    assert posts == [handle] and pin_fields(store.rows[owner]) == pin
    assert [counter._value.get() for counter in failures] == before


@pytest.mark.parametrize('race', ['reseal', 'malformed', 'ambiguous'])
async def test_external_pin_rechecks_custody_after_staging(monkeypatch, race):
    uid = 'synthetic'
    store: Any = MemoryStore()
    store.namespace = 'batch_pipeline_test_live'
    owner = ('owners', owner_key(uid))
    store.rows[owner] = {'batch_engine': 'go', 'batch_engine_epoch': 7, EXTERNAL_PIN: True}
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_ROUTE', raising=False)

    def race_with_staging():
        if race == 'reseal':
            store.rows['conversations', 'synthetic/record']['record_upload_revision'] += 1
        elif race == 'malformed':
            store.rows[owner].update(batch_engine='to_python', go_batch_external=1)
        else:
            store.rows[ledger] = {
                'engine': 'go',
                'kind': 'native_record',
                'job_id': 'held',
                'submit_state': 'ambiguous',
            }

    content, segment, pending, _, _ = _reserve_record(monkeypatch, store, uid, race_with_staging)
    ledger = ('content', f'{uid}/{content}')
    if race == 'ambiguous':
        assert await live.admit_recording(store, pending) == {'outcome': 'busy', 'job_id': 'held'}
        assert store.rows[ledger]['submit_state'] == 'ambiguous'
    else:
        refusal = GoAdmissionRequired if race == 'malformed' else ValueError
        with pytest.raises(
            refusal, match='owner admission belongs to Go' if race == 'malformed' else 'barrier changed'
        ):
            await live.admit_recording(store, pending)
        assert ledger not in store.rows
    assert store.rows['jobs', segment]['state'] == 'record_pending'
    assert not any(table in {'queues', 'intakes'} for table, _ in store.rows)


@pytest.mark.parametrize('byok,validated_owner', [(False, None), (True, None), (True, 'synthetic'), (True, 'other')])
async def test_external_native_live_admission_preserves_sync_pin_and_funding(monkeypatch, byok, validated_owner):
    import hashlib
    from utils import byok as funding

    uid = 'synthetic'
    store: Any = MemoryStore()
    store.namespace = 'batch_pipeline_test_live'
    owner = ('owners', owner_key(uid))
    pin = {'batch_engine': 'go', 'batch_engine_epoch': 7, EXTERNAL_PIN: True}
    store.rows[owner] = dict(pin)
    _, posts, sync_handle = await _sync_upload(monkeypatch, uid, store, owner)
    monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'on')
    monkeypatch.setattr(funding, 'has_validated_byok_keys', lambda: validated_owner is not None)
    monkeypatch.setattr(funding, 'get_byok_uid', lambda: validated_owner)
    content, segment, pending, staged, _ = _reserve_record(monkeypatch, store, uid)
    assert pending.get('record_validated_byok', False) == (validated_owner == uid)
    store.client.rows['users', uid]['byok'] = {'active': byok}
    store.rows['users', uid] = store.client.rows['users', uid]
    monkeypatch.setattr(live.go_native_record, 'session_log_configured', lambda: True)
    funded = TranscriptionAllowance('managed', None, 'plan_unlimited', limit_seconds=None)
    monkeypatch.setattr(live.go_native_record, 'resolve_transcription_allowance', lambda uid, **kw: funded)
    pcm = bytes(4 * RATE)
    ref = dict(
        bucket='fixture',
        path='fixture',
        generation=1,
        frames=2 * RATE,
        start_frame=0,
        offset_frame=0,
        pcm_sha256=hashlib.sha256(pcm).hexdigest(),
    )
    monkeypatch.setattr(live, 'retained_record_units', lambda *a, **kw: (unit for unit in [(100, 2, [ref])]))
    monkeypatch.setattr(live, 'read_reference', lambda *a, **kw: pcm)

    def workerd(method, path, owner_id, body=None, **kwargs):
        assert method == 'POST' and path == go_session.ADMISSION_PATH and owner_id == uid
        wire = json.loads(body)
        assert wire['kind'] == 'native_record' and wire['lane'] == 'fresh'
        assert kwargs['byok'] is byok and 'byok' not in wire
        assert wire['chunks'][0]['meta']['engine_epoch'] == 7
        handle = 'bp_go_' + wire['chunk_keys'][0]
        posts.append(handle)
        return {'version': 1, 'disposition': 'accepted', 'upload_id': handle}

    monkeypatch.setattr(go_session, '_call', workerd)
    result = await live.admit_recording(store, pending, now=110)
    fallback = byok and validated_owner != uid
    assert result['outcome'] == ('batch' if fallback else 'go')
    assert posts == ([sync_handle] if fallback else [sync_handle, result['job_id']])
    assert bool(staged) == fallback
    assert store.rows['content', f'{uid}/{content}']['job_id'] == result['job_id']
    assert pin_fields(store.rows[owner]) == pin
