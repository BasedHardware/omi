#!/usr/bin/env python3
"""Firestore-emulator contention contract for the #9687 listen lifecycle."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.request import Request, urlopen

PROJECT_ID = os.environ.setdefault('GOOGLE_CLOUD_PROJECT', os.environ.get('GCLOUD_PROJECT', 'demo-listen'))
os.environ.setdefault('GCLOUD_PROJECT', PROJECT_ID)
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_listen_lifecycle_emulator_test_secret_32_bytes')

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from google.cloud import firestore

from config.record_audio import record_identity
from config.server_batch import MARKER
from config import listen_reconnect
from database import listen_audio_writers, listen_batch_reconnect, record_projection_rebuild, server_batch_audio
from database import conversation_finalization_jobs as finalization_jobs_db
from database import conversations as conversations_db
from database import recording_sessions as recording_sessions_db
from database.batch_pipeline_store import FirestoreStore
from models.conversation_photo import ConversationPhoto
from utils.batch_pipeline.live import register_recording
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.live_content import retry_fenced_live_content_once


def _conversation_ref(client: Any, uid: str, conversation_id: str) -> Any:
    return client.collection('users').document(uid).collection('conversations').document(conversation_id)


def _document_name(uid: str, conversation_id: str) -> str:
    return f'projects/{PROJECT_ID}/databases/(default)/documents/users/{uid}/conversations/{conversation_id}'


def _emulator_post(endpoint: str, payload: dict[str, Any]) -> Any:
    host = os.environ['FIRESTORE_EMULATOR_HOST']
    request = Request(
        f'http://{host}/v1/projects/{PROJECT_ID}/databases/(default)/documents{endpoint}',
        data=json.dumps(payload).encode(),
        headers={'authorization': 'Bearer owner', 'content-type': 'application/json'},
        method='POST',
    )
    with urlopen(request, timeout=10) as response:  # nosec B310 - local emulator URL from its test-only env.
        body = response.read().decode()
    return json.loads(body) if body else {}


def _hold_cleanup_parent_lock(uid: str, conversation_id: str) -> str:
    transaction_body = _emulator_post(':beginTransaction', {'options': {'readWrite': {}}})
    transaction = transaction_body.get('transaction') if isinstance(transaction_body, dict) else None
    if not isinstance(transaction, str) or not transaction:
        raise AssertionError(f'Firestore emulator did not return a transaction ID: {transaction_body}')
    read_body = _emulator_post(
        ':batchGet',
        {'documents': [_document_name(uid, conversation_id)], 'transaction': transaction},
    )
    rows = read_body if isinstance(read_body, list) else []
    if not any(isinstance(row, dict) and row.get('found') for row in rows):
        raise AssertionError(f'cleanup transaction did not read its conversation parent: {read_body}')
    return transaction


def _commit_cleanup_parent_delete(uid: str, conversation_id: str, transaction: str) -> None:
    _emulator_post(
        ':commit',
        {'writes': [{'delete': _document_name(uid, conversation_id)}], 'transaction': transaction},
    )


def _seed_empty_live_conversation(client: Any, uid: str, conversation_id: str) -> Any:
    """Write an empty in-progress conversation the way production writes it.

    Segments are stored compressed, so a raw empty list is a document state
    production never produces — seeding one hides encoding-aware guard bugs.
    """
    conversation_ref = _conversation_ref(client, uid, conversation_id)
    conversation_ref.set(
        conversations_db.encode_conversation_for_write(
            uid,
            {
                'id': conversation_id,
                'status': 'in_progress',
                'discarded': False,
                'transcript_segments': [],
                'has_content': False,
                'data_protection_level': 'standard',
            },
        )
    )
    return conversation_ref


def _seed_live_generation(client: Any, uid: str, conversation_id: str, recording_session_id: str) -> Any:
    conversation_ref = _seed_empty_live_conversation(client, uid, conversation_id)
    recording_sessions_db.create_or_get_recording_session(
        uid,
        recording_session_id,
        conversation_id,
        firestore_client=client,
    )
    return conversation_ref


def _assert_cleanup_lock_fences_late_segment_write(client: Any, uid: str) -> None:
    """Exercise the server-mode ordering: cleanup lock → late writer → delete."""
    conversation_id = f'locked-cleanup-{uuid.uuid4().hex}'
    recording_session_id = f'session-{uuid.uuid4().hex}'
    _seed_live_generation(client, uid, conversation_id, recording_session_id)
    cleanup_transaction = _hold_cleanup_parent_lock(uid, conversation_id)
    write_result: dict[str, bool] = {}
    writer_done = threading.Event()

    def write_late_segment() -> None:
        write_result['persisted'] = conversations_db.update_conversation_segments(
            uid,
            conversation_id,
            [{'id': 'blocked-segment', 'text': 'blocked behind cleanup lock'}],
            firestore_client=client,
        )
        writer_done.set()

    writer = threading.Thread(target=write_late_segment, name='listen-lifecycle-emulator-writer')
    writer.start()
    if writer_done.wait(timeout=0.25):
        raise AssertionError('late content write did not block behind the cleanup parent lock')
    _commit_cleanup_parent_delete(uid, conversation_id, cleanup_transaction)
    writer.join(timeout=5)
    if writer.is_alive():
        raise AssertionError('late content write did not finish after cleanup released the parent lock')
    if write_result.get('persisted') is not False:
        raise AssertionError(f'late content write was not fenced after cleanup won: {write_result}')

    discarded = recording_sessions_db.record_lifecycle_event(
        uid,
        recording_session_id,
        conversation_id,
        'discarded',
        firestore_client=client,
    )
    if not discarded['accepted'] or discarded['lifecycle_phase'] != 'discarded':
        raise AssertionError('cleanup-first ordering did not terminalize the old recording generation')


def _assert_live_content_prevents_cleanup(
    client: Any,
    uid: str,
    conversation_id: str,
    recording_session_id: str,
    content_write: Callable[[], bool],
) -> Any:
    """A production content transaction commits its marker before cleanup reads."""
    if not content_write():
        raise AssertionError('content writer unexpectedly lost a live parent')

    deleted = recording_sessions_db.tombstone_and_delete_empty_conversation(
        uid,
        conversation_id,
        recording_session_id,
        firestore_client=client,
    )
    if deleted:
        raise AssertionError('cleanup ignored durable content committed by the late writer')

    conversation_ref = _conversation_ref(client, uid, conversation_id)
    snapshot = conversation_ref.get()
    if not snapshot.exists:
        raise AssertionError('cleanup deleted a conversation after its content transaction committed')
    conversation = snapshot.to_dict() or {}
    if conversation.get('has_content') is not True:
        raise AssertionError('content write did not persist the durable has_content marker')
    session = recording_sessions_db.get_recording_session(uid, recording_session_id, firestore_client=client)
    if session is None or session['lifecycle_phase'] != 'in_progress':
        raise AssertionError('cleanup terminalized the recording session after content committed')
    return conversation_ref


def _assert_cleanup_fences_then_rolls_over(
    client: Any,
    uid: str,
    *,
    content_kind: str,
    content_write: Callable[[str], bool],
    content_present: Callable[[Any], bool],
) -> None:
    """Cleanup-first ordering must move late buffered content to a fresh generation.

    Firestore's server transaction mode serializes a read/write cleanup before
    a concurrent SDK writer. The writer therefore observes the deleted parent;
    production's bounded rollover helper must replay that buffer to a new
    recording generation instead of recreating the terminal parent.
    """
    old_conversation_id = f'{content_kind}-cleanup-first-{uuid.uuid4().hex}'
    old_recording_session_id = f'session-{uuid.uuid4().hex}'
    _seed_live_generation(client, uid, old_conversation_id, old_recording_session_id)

    if not recording_sessions_db.tombstone_and_delete_empty_conversation(
        uid,
        old_conversation_id,
        old_recording_session_id,
        firestore_client=client,
    ):
        raise AssertionError('empty cleanup did not win the required cleanup-first ordering')
    if content_write(old_conversation_id):
        raise AssertionError('late content recreated a terminal conversation instead of being fenced')

    old_session = recording_sessions_db.get_recording_session(
        uid,
        old_recording_session_id,
        firestore_client=client,
    )
    if old_session is None or old_session['lifecycle_phase'] != 'discarded':
        raise AssertionError('cleanup-first ordering did not terminalize the old recording generation')

    fresh_conversation_id = f'{content_kind}-fresh-{uuid.uuid4().hex}'
    fresh_recording_session_id = f'session-{uuid.uuid4().hex}'

    async def rollover() -> None:
        _seed_live_generation(client, uid, fresh_conversation_id, fresh_recording_session_id)

    def write_current() -> str | None:
        return 'old-generation' if content_write(old_conversation_id) else None

    def write_fresh() -> str | None:
        return 'fresh-generation' if content_write(fresh_conversation_id) else None

    result, rolled_over = asyncio.run(
        retry_fenced_live_content_once(
            write_current=write_current,
            rollover=rollover,
            write_fresh=write_fresh,
        )
    )
    if (result, rolled_over) != ('fresh-generation', True):
        raise AssertionError(
            f'late {content_kind} content did not roll over into a fresh generation: {result=}, {rolled_over=}'
        )

    fresh_ref = _conversation_ref(client, uid, fresh_conversation_id)
    if not content_present(fresh_ref):
        raise AssertionError(f'late {content_kind} content did not persist in the fresh conversation')


def _assert_segment_content_contract(client: Any, uid: str) -> None:
    conversation_id = f'segment-{uuid.uuid4().hex}'
    recording_session_id = f'session-{uuid.uuid4().hex}'
    started_at = datetime(2026, 7, 15, 12, 0, tzinfo=timezone.utc)
    _seed_live_generation(client, uid, conversation_id, recording_session_id)

    conversation_ref = _assert_live_content_prevents_cleanup(
        client,
        uid,
        conversation_id,
        recording_session_id,
        lambda: conversations_db.update_conversation_segments(
            uid,
            conversation_id,
            [{'id': 'late-segment', 'text': 'persisted after cleanup read'}],
            started_at=started_at,
            firestore_client=client,
        ),
    )
    conversation = conversation_ref.get().to_dict() or {}
    if not conversation.get('transcript_segments'):
        raise AssertionError('late transcript segments were not preserved')
    if conversation.get('started_at') != started_at:
        raise AssertionError('first-segment started_at did not commit atomically with content')

    def write_segments(target_conversation_id: str) -> bool:
        return conversations_db.update_conversation_segments(
            uid,
            target_conversation_id,
            [{'id': 'fenced-segment', 'text': 'replayed after cleanup'}],
            started_at=started_at,
            firestore_client=client,
        )

    _assert_cleanup_fences_then_rolls_over(
        client,
        uid,
        content_kind='segment',
        content_write=write_segments,
        content_present=lambda ref: (
            bool((ref.get().to_dict() or {}).get('transcript_segments'))
            and (ref.get().to_dict() or {}).get('started_at') == started_at
        ),
    )
    _assert_cleanup_lock_fences_late_segment_write(client, uid)


def _assert_photo_content_contract(client: Any, uid: str) -> None:
    conversation_id = f'photo-{uuid.uuid4().hex}'
    recording_session_id = f'session-{uuid.uuid4().hex}'
    _seed_live_generation(client, uid, conversation_id, recording_session_id)

    def write_photo(target_conversation_id: str) -> bool:
        return conversations_db.store_conversation_photos(
            uid,
            target_conversation_id,
            [ConversationPhoto(id='late-photo', base64='aGVsbG8=', description='late screenshot')],
            firestore_client=client,
        )

    conversation_ref = _assert_live_content_prevents_cleanup(
        client,
        uid,
        conversation_id,
        recording_session_id,
        lambda: write_photo(conversation_id),
    )
    if len(list(conversation_ref.collection('photos').stream())) != 1:
        raise AssertionError('late photo subdocument was not preserved')

    _assert_cleanup_fences_then_rolls_over(
        client,
        uid,
        content_kind='photo',
        content_write=write_photo,
        content_present=lambda ref: len(list(ref.collection('photos').stream())) == 1,
    )


def _assert_photo_only_finalization_is_admitted(client: Any, uid: str) -> None:
    conversation_id = f'photo-finalization-{uuid.uuid4().hex}'
    _seed_empty_live_conversation(client, uid, conversation_id)
    if not conversations_db.store_conversation_photos(
        uid,
        conversation_id,
        [ConversationPhoto(id='only-photo', base64='aGVsbG8=', description='photo-only listen conversation')],
        firestore_client=client,
    ):
        raise AssertionError('photo-only writer unexpectedly lost its conversation parent')

    intent = lifecycle_service.request_finalization(
        uid,
        conversation_id,
        has_byok_keys=False,
        firestore_client=client,
    )
    if intent['status'] != 'queued' or not intent['job_id']:
        raise AssertionError(f'photo-only conversation was not admitted to durable finalization: {intent}')


def _assert_legacy_photo_only_finalization_is_admitted(client: Any, uid: str) -> None:
    """Pre-marker photo children must still admit a durable finalization job."""
    conversation_id = f'legacy-photo-finalization-{uuid.uuid4().hex}'
    conversation_ref = _seed_empty_live_conversation(client, uid, conversation_id)
    conversation_ref.collection('photos').document('legacy-only-photo').set(
        {'id': 'legacy-only-photo', 'description': 'pre-marker photo-only listen conversation'}
    )

    intent = lifecycle_service.request_finalization(
        uid,
        conversation_id,
        has_byok_keys=False,
        firestore_client=client,
    )
    if intent['status'] != 'queued' or not intent['job_id']:
        raise AssertionError(f'legacy photo-only conversation was not admitted to durable finalization: {intent}')


def _assert_restore_fences_fanout_until_record_registration(client: Any, uid: str) -> None:
    """Restore commits while a real claim transaction is paused before its parent read."""
    conversation_id = f'restore-fanout-{uuid.uuid4().hex}'
    job_id = f'finalization-{uuid.uuid4().hex}'
    conversation_ref = _conversation_ref(client, uid, conversation_id)
    client.collection('users').document(uid).set({'data_protection_level': 'standard'})
    conversation_ref.set(
        {
            'id': conversation_id,
            'status': 'completed',
            'discarded': True,
            'record_lane_owner': 'batch_live_v1',
            'private_cloud_sync_enabled': True,
            'finalization_job_id': job_id,
            'finalization_revision': 1,
        }
    )
    discarded_conversation = conversation_ref.get().to_dict()
    job_ref = client.collection(finalization_jobs_db.FINALIZATION_JOBS_COLLECTION).document(job_id)
    job = {
        'uid': uid,
        'conversation_id': conversation_id,
        'status': 'leased',
        'dispatch_generation': 1,
        'lease_epoch': 1,
        'finalization_revision': 1,
        'fanout_status': 'pending',
        'projection_generation': finalization_jobs_db.FINALIZATION_PROJECTION_GENERATION,
        'projection_shard': 0,
    }
    job_ref.set(job)
    # This fixture selects shard zero explicitly; its document identity is the
    # stored projection generation followed by the two-digit shard number.
    projection_ref = client.collection(finalization_jobs_db.FINALIZATION_PROJECTION_COLLECTION).document(
        f"{job['projection_generation']}-{job['projection_shard']:02d}"
    )
    projection_ref.set({'leased': 1, 'completed': 0, 'stale': 0, 'success': 0})
    restore_transaction = _hold_cleanup_parent_lock(uid, conversation_id)
    started, restored_committed = threading.Event(), threading.Event()
    result: dict[str, Any] = {}
    real_document_get = firestore.DocumentReference.get

    def conversation_after_restore(reference: firestore.DocumentReference, *args: Any, **kwargs: Any) -> Any:
        transaction = kwargs.get('transaction', args[1] if len(args) > 1 else None)
        if reference.path == conversation_ref.path and isinstance(transaction, firestore.Transaction):
            # The public claim has already read its job in this real transaction.
            # A parent read lock alone does not serialize two Firestore readers;
            # order the restore before forwarding the conversation snapshot read.
            started.set()
            assert restored_committed.wait(timeout=10), 'restore did not release the conversation read'
        return real_document_get(reference, *args, **kwargs)

    def claim_behind_restore() -> None:
        try:
            with patch.object(firestore.DocumentReference, 'get', conversation_after_restore):
                result['claim'] = lifecycle_service.claim_finalization_fanout(
                    job_id, 1, 1, expected_discarded=True, firestore_client=client
                )
        except BaseException as error:
            result['error'] = error

    claimant = threading.Thread(target=claim_behind_restore, name='listen-restore-fanout-claim')
    claimant.start()
    try:
        assert started.wait(timeout=5), 'fanout claimant did not start'
        _emulator_post(
            ':commit',
            {
                'transaction': restore_transaction,
                'writes': [
                    {
                        'update': {
                            'name': _document_name(uid, conversation_id),
                            'fields': {
                                'discarded': {'booleanValue': False},
                                'sync_relevance_user_kept': {'booleanValue': True},
                            },
                        },
                        'updateMask': {'fieldPaths': ['discarded', 'sync_relevance_user_kept']},
                    }
                ],
            },
        )
        restore_transaction = ''
    finally:
        if restore_transaction:
            _emulator_post(':rollback', {'transaction': restore_transaction})
        restored_committed.set()
        claimant.join(timeout=15)
    assert not claimant.is_alive(), 'fanout claimant did not finish after restore'
    if 'error' in result:
        raise result['error']
    assert result['claim']['status'] == 'lease_conflict'
    assert job_ref.get().to_dict() == job, 'restore conflict mutated the pending job'
    assert projection_ref.get().to_dict() == {'leased': 1, 'completed': 0, 'stale': 0, 'success': 0}

    store = FirestoreStore(f'batch_pipeline_test_{uuid.uuid4().hex}', firestore_client=client)
    _, segment_id = record_identity(uid, conversation_id)
    record_ref = client.collection(f'{store.namespace}_jobs').document(segment_id)
    assert not record_ref.get().exists, 'discarded pass registered an audio obligation'
    assert not register_recording(uid, {**discarded_conversation, 'discarded': True}, store=store, server_flags={})
    assert record_ref.get().exists is False
    restored = conversation_ref.get().to_dict()
    assert register_recording(uid, restored, store=store, server_flags={})
    assert record_ref.get().to_dict()['state'] == 'record_pending'
    assert lifecycle_service.claim_finalization_fanout(job_id, 1, 1, firestore_client=client)['status'] == 'claimed'
    assert finalization_jobs_db.mark_finalization_fanout_completed(job_id, 1, 1, firestore_client=client)
    assert finalization_jobs_db.mark_finalization_completed(job_id, 1, 1, firestore_client=client)
    projection = projection_ref.get().to_dict()
    assert {key: projection[key] for key in ('leased', 'completed', 'stale', 'success')} == {
        'leased': 0,
        'completed': 1,
        'stale': 0,
        'success': 1,
    }
    assert finalization_jobs_db.mark_finalization_completed(job_id, 1, 1, firestore_client=client)
    assert projection_ref.get().to_dict() == projection, 'completion replay double-counted the terminal outcome'


def _assert_batch_reconnect_contention(client: Any, uid: str) -> None:
    """Two sockets contend on a real parent; the loser has no finalization right."""
    now = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)
    user = client.collection('users').document(uid)
    user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True, 'time_zone': 'UTC'})
    row_ref = user.collection('conversations').document('reconnect')
    row_ref.set(
        {
            'id': 'reconnect',
            'source': 'omi',
            'client_device_id': 'synthetic-phone',
            'status': 'in_progress',
            'started_at': now,
            'finished_at': now,
            'has_content': True,
            'private_cloud_sync_enabled': True,
            'record_lane_owner': 'batch_live_v1',
            'server_batch_audio_received': True,
            'server_batch_audio_start': now.timestamp(),
            'server_batch_audio_end': now.timestamp() + 1,
            'external_data': {MARKER: True, 'recording_origin_id': 'origin', 'recording_session_id': 'session'},
        }
    )
    user.collection('recording_sessions').document('session').set(
        {
            'uid': uid,
            'recording_session_id': 'session',
            'conversation_id': 'reconnect',
            'lifecycle_phase': 'in_progress',
            'lease_expires_at': now + timedelta(minutes=5),
        }
    )
    start = threading.Barrier(2)
    results: dict[str, Any] = {}

    def compete(token):
        try:
            start.wait(timeout=10)
            results[token] = listen_batch_reconnect.claim(
                uid,
                'reconnect',
                'session',
                token=token,
                origin_id='origin',
                source='omi',
                device_id='synthetic-phone',
                now=now,
                timeout=1800,
                firestore_client=client,
            )
        except BaseException as error:
            results[token] = error

    threads = [threading.Thread(target=compete, args=(token,)) for token in ('first', 'second')]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), 'producer claim exceeded contention deadline'
    assert sorted(str(result) for result in results.values()) == ['busy', 'claimed'], results
    winner = next(token for token, outcome in results.items() if outcome == 'claimed')
    assert (
        listen_batch_reconnect.disconnect(
            uid,
            'reconnect',
            'session',
            winner,
            disconnected_at=now,
            now=now,
            timeout=1800,
            firestore_client=client,
        )
        == 'held'
    )
    assert (
        listen_batch_reconnect.claim(
            uid,
            'reconnect',
            'session',
            token='successor',
            origin_id='origin',
            source='omi',
            device_id='synthetic-phone',
            now=now + timedelta(seconds=10),
            timeout=1800,
            firestore_client=client,
        )
        == 'claimed'
    )
    assert (
        listen_batch_reconnect.disconnect(
            uid,
            'reconnect',
            'session',
            winner,
            disconnected_at=now,
            now=now,
            timeout=1800,
            firestore_client=client,
        )
        == 'fenced'
    )
    # The replaced socket's last stored window is this open recording's sound. It widens the bounds, nothing else.
    late_window = {'start': now.timestamp(), 'end': now.timestamp() + 10}
    assert server_batch_audio.note_server_batch_audio(
        uid, 'reconnect', *late_window.values(), producer_token=winner, firestore_client=client
    )
    noted = row_ref.get().to_dict()
    assert noted[listen_reconnect.FIELD]['token'] == 'successor'
    assert noted['server_batch_audio_start'] == late_window['start'], noted['server_batch_audio_start']
    assert noted['server_batch_audio_end'] == late_window['end'], noted['server_batch_audio_end']

    def start_after_an_earlier_window():
        assert server_batch_audio.note_server_batch_audio(
            uid,
            'reconnect',
            now.timestamp() - 60,
            now.timestamp() - 55,
            producer_token=winner,
            firestore_client=client,
        )
        return row_ref.get().to_dict()['server_batch_audio_start']

    # The window is kept in each case. The start does not cross another recording of the device or an erased one.
    beside = {'source': 'omi', 'client_device_id': 'synthetic-phone', 'started_at': now - timedelta(seconds=30)}
    neighbour = user.collection('conversations').document('beside')
    neighbour.set({**beside, 'finished_at': now - timedelta(seconds=25)})
    assert start_after_an_earlier_window() == now.timestamp()
    neighbour.delete()
    marker = user.collection('deleted_conversations').document('erased')
    marker.set({'started_at': now - timedelta(seconds=30)})
    assert start_after_an_earlier_window() == now.timestamp()
    marker.delete()
    assert start_after_an_earlier_window() == now.timestamp() - 60
    row_ref.update({'server_batch_audio_closed': True})
    assert not server_batch_audio.note_server_batch_audio(
        uid,
        'reconnect',
        late_window['start'] - 65,
        late_window['end'] + 5,
        producer_token=winner,
        firestore_client=client,
    )
    assert row_ref.get().to_dict()['server_batch_audio_end'] == late_window['end']
    print(
        'PASS: mobile batch competing claims and reconnect ABA are fenced; a late window only widens an open recording'
    )


def _new_pushd_finalization_job(client: Any, uid: str, *, byok: bool = False):
    cid = f'pushd-finalization-{uuid.uuid4().hex}'
    _seed_empty_live_conversation(client, uid, cid)
    assert conversations_db.store_conversation_photos(
        uid,
        cid,
        [ConversationPhoto(id='photo', base64='aGVsbG8=', description='synthetic finalization fixture')],
        firestore_client=client,
    )
    with patch.dict(os.environ, {'LISTEN_FINALIZATION_DISPATCH_MODE': 'inline'}):
        intent = lifecycle_service.request_finalization(
            uid, cid, has_byok_keys=byok, listen_local_byok=byok, firestore_client=client
        )
    assert intent['route'] == ('listen_local' if byok else 'pusher'), intent
    ref = client.collection(finalization_jobs_db.FINALIZATION_JOBS_COLLECTION).document(intent['job_id'])
    return cid, ref, intent['dispatch_generation']


def _assert_pushd_legacy_104_claims_and_replay(client: Any, uid: str) -> None:
    jobs = finalization_jobs_db
    cid, ref, generation = _new_pushd_finalization_job(client, uid)
    ready = threading.Barrier(2)

    def claim_and_finish(*, inline: bool) -> tuple[str, bool]:
        # Pre-P0 Python ignores the route discriminator and supplies the same
        # job coordinates as backend-sync. Exercise their real transaction race.
        ready.wait(timeout=10)
        claim = jobs.claim_finalization_job(
            ref.id,
            generation,
            expected_uid=uid if inline else None,
            expected_conversation_id=cid if inline else None,
            count_worker_claim=not inline,
            firestore_client=client,
        )
        if claim['status'] != 'claimed':
            return claim['status'], False
        epoch = claim['lease_epoch']
        assert epoch is not None
        # Simulate a successful integration delivery on the winning job.
        assert jobs.mark_finalization_fanout_completed(ref.id, generation, epoch, firestore_client=client)
        terminal = jobs.mark_finalization_completed(ref.id, generation, epoch, firestore_client=client)
        return 'claimed', terminal

    with ThreadPoolExecutor(max_workers=2) as pool:
        contenders = [pool.submit(claim_and_finish, inline=inline) for inline in (True, False)]
        results = [contender.result(timeout=15) for contender in contenders]
    assert results.count(('claimed', True)) == 1 and any(
        status in {'leased', 'completed'} for status, _ in results
    ), results
    assert ref.get().to_dict()['status'] == 'completed'

    _, ref, generation = _new_pushd_finalization_job(client, uid)
    # The Go wire test shows the legacy 201 leaves the row untouched. Age
    # that queued row past the recovery threshold without waiting in real time.
    now = datetime.now(timezone.utc)
    with patch.object(jobs, '_now', return_value=now + timedelta(seconds=301)):
        replay = jobs.claim_finalization_replay(ref.id, stale_after=timedelta(seconds=300), firestore_client=client)
    assert replay['status'] == 'queued' and replay['dispatch_generation'] == generation + 1 and replay['created']
    assert jobs.claim_finalization_job(ref.id, generation, firestore_client=client)['status'] == 'stale_generation'
    assert jobs.claim_finalization_job(ref.id, generation + 1, firestore_client=client)['status'] == 'claimed'
    print('PASS: pre-P0 and Cloud Tasks claims have one terminal winner; delayed platform work replays')


def _assert_pushd_listen_local_byok_recovers_after_lease_expiry(client: Any, uid: str) -> None:
    jobs = finalization_jobs_db
    cid, ref, generation = _new_pushd_finalization_job(client, uid, byok=True)
    assert jobs.claim_finalization_job(ref.id, generation, firestore_client=client)['status'] == 'blocked_byok'
    claim = jobs.claim_finalization_job(
        ref.id, generation, allow_byok=True, expected_uid=uid, expected_conversation_id=cid, firestore_client=client
    )
    assert claim['status'] == 'claimed'
    epoch = claim['lease_epoch']
    assert epoch is not None
    expires = ref.get().to_dict()['lease_expires_at']
    # Model process loss by leaving the live lease untouched.
    with patch.object(jobs, '_now', return_value=expires + timedelta(seconds=1)):
        recovery = jobs.recover_stranded_byok_jobs(firestore_client=client)
        assert recovery['blocked'] == 1, recovery
        assert ref.get().to_dict()['status'] == 'blocked_byok'
        assert not jobs.mark_finalization_completed(ref.id, generation, epoch, firestore_client=client)
        assert jobs.claim_finalization_job(ref.id, generation, firestore_client=client)['status'] == 'blocked_byok'
        resumed = lifecycle_service.request_finalization(
            uid, cid, has_byok_keys=True, listen_local_byok=True, firestore_client=client
        )
        assert resumed['route'] == 'listen_local' and resumed['job_id'] == ref.id
        replacement = jobs.claim_finalization_job(
            ref.id, resumed['dispatch_generation'], allow_byok=True, firestore_client=client
        )
        assert replacement['status'] == 'claimed'
        replacement_epoch = replacement['lease_epoch']
        assert replacement_epoch is not None and replacement_epoch > epoch
        assert jobs.mark_finalization_fanout_completed(
            ref.id, resumed['dispatch_generation'], replacement_epoch, firestore_client=client
        )
        assert jobs.mark_finalization_completed(
            ref.id, resumed['dispatch_generation'], replacement_epoch, firestore_client=client
        )
    print('PASS: expired listen-local BYOK lease is fenced, blocked for Cloud Tasks, and resumed by a keyed session')


def _assert_projection_settlement(client, uid):
    cid, token = 'source', 'writer'
    owner = client.collection('users').document(uid)
    owner.set({'private_cloud_sync_enabled': True})
    source = owner.collection('conversations').document(cid)
    source.set({'private_cloud_sync_enabled': True, **listen_audio_writers.initial(token)})
    debt = record_projection_rebuild
    debt.mark_due(uid, cid, firestore_client=client)
    before = debt.pending_version(uid, cid, firestore_client=client)
    assert before is not None

    def finish():
        return listen_audio_writers.settle(uid, cid, token, retry_projection=True, firestore_client=client)

    # Fail after staging the marker but before releasing the writer.
    mark = debt.mark_due

    def abort(*args, **kwargs):
        mark(*args, **kwargs)
        raise OSError('injected settlement failure')

    with patch.object(debt, 'mark_due', abort):
        try:
            finish()
        except OSError:
            pass
        else:
            raise AssertionError('expected settlement to abort')
    assert token in source.get().to_dict()[listen_audio_writers.WRITERS]
    assert debt.pending_version(uid, cid, firestore_client=client) == before

    assert finish()
    after = debt.pending_version(uid, cid, firestore_client=client)
    assert after is not None and after > before
    assert not debt.retire_observed(uid, cid, observed_update_time=before, firestore_client=client)
    assert not finish()
    assert debt.pending_version(uid, cid, firestore_client=client) == after
    assert not source.get().to_dict()[listen_audio_writers.WRITERS]
    print('PASS: writer settlement restores projection debt atomically and fences a stale consumer')


def main() -> int:
    if not os.environ.get('FIRESTORE_EMULATOR_HOST'):
        raise RuntimeError('FIRESTORE_EMULATOR_HOST is required; run through Firebase emulators:exec')

    client: Any = firestore.Client(project=PROJECT_ID)
    uid = f'listen-lifecycle-emulator-{uuid.uuid4().hex}'
    _assert_projection_settlement(client, uid + '-projection')
    with patch.dict(os.environ, {'LISTEN_BATCH_RECONNECT_ENABLED': 'true'}):
        _assert_batch_reconnect_contention(client, uid)
    _assert_segment_content_contract(client, uid)
    _assert_photo_content_contract(client, uid)
    _assert_photo_only_finalization_is_admitted(client, uid)
    _assert_legacy_photo_only_finalization_is_admitted(client, uid)
    _assert_restore_fences_fanout_until_record_registration(client, uid)
    _assert_pushd_legacy_104_claims_and_replay(client, uid)
    _assert_pushd_listen_local_byok_recovers_after_lease_expiry(client, uid)
    print('PASS: Firestore emulator fenced cleanup races and preserved listen content through fresh-generation replay')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
