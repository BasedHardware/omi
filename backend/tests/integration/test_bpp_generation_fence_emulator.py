"""Real writer + atomic token proof; explicitly run against a loopback emulator.

No cloud fallback. Outer conversation encryption/cache decorators are bypassed
only in the lifecycle-body cases; the actual transactional persistence owners,
SDK encoding, Commit hooks, and server atomicity are exercised.
"""

from copy import deepcopy
from datetime import datetime, timezone, timedelta
import inspect
import os
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from google.cloud import firestore

from scripts import unlock_soft_cap_locked
from database import recording_cuts
from database.batch_privacy_attempt import CONVERSATION_AUTHORITY_FIELDS

pytestmark = pytest.mark.integration


@pytest.fixture
def world(monkeypatch, tmp_path):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('explicit loopback Firestore emulator required')
    assert host.startswith(('127.0.0.1:', 'localhost:')), 'no cloud fallback'
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import firestore
    from google.cloud.firestore_v1.types import CommitRequest
    from database import _client, batch_pipeline_privacy as privacy, batch_privacy_write_fence as fence
    from database import conversations, users, recording_sessions, fsr_read_cache
    from utils.batch_pipeline import record_wal_erasure
    from utils.other.local_storage import LocalStorageClient
    import fakeredis

    wal_storage = LocalStorageClient(tmp_path / 'wal-storage')
    monkeypatch.setattr(record_wal_erasure, 'create_storage_client', lambda: wal_storage)

    client = firestore.Client(project='demo-wq26', credentials=AnonymousCredentials())
    uid = 'wq26-' + uuid4().hex
    user = client.document(f'users/{uid}')
    source = user.collection('conversations').document('source')
    token = client.document(f'batch_pipeline_privacy/{privacy.privacy_owner_key(uid)}')
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(users, 'get_data_plane_firestore_client', lambda: client)
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(fsr_read_cache, '_redis', lambda: redis)
    for module in (users, conversations):
        monkeypatch.setattr(module, 'db', client)
    for module in (conversations, recording_sessions):
        monkeypatch.setattr(module, 'invalidate_people_stats_cache', lambda *a, **k: None)
        monkeypatch.setattr(module, 'stop_quiet_check_for_conversation', lambda *a, **k: None)
    monkeypatch.setattr(conversations, '_sync_conversation_search_index', lambda *a, **k: None)
    monkeypatch.setattr(conversations, '_delete_conversation_search_index', lambda *a, **k: None)
    monkeypatch.setattr(privacy, 'lever_enabled', lambda name, uid: name == 'bpp_generation_memo')
    user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True})
    source.set({'id': 'source', 'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True})
    token.set({'generation': 7}, merge=True)
    requests = []
    transport = client._firestore_api._transport
    original = transport._wrapped_methods[transport.commit]

    def capture(request, **kwargs):
        requests.append(CommitRequest(request))
        return original(request, **kwargs)

    monkeypatch.setitem(transport._wrapped_methods, transport.commit, capture)

    def check():
        @firestore.transactional
        def authorize(tx):
            return privacy.assert_batch_write_allowed(
                client, tx, uid, conversation_ids=['source'], expected_generation=7
            )

        return authorize(client.transaction())

    yield SimpleNamespace(
        client=client,
        uid=uid,
        user=user,
        source=source,
        token=token,
        check=check,
        requests=requests,
        privacy=privacy,
        fence=fence,
        conversations=conversations,
        users=users,
    )
    client.close()  # Unique synthetic owners live only in this disposable emulator.
    redis.close()


WRITERS = [
    'consent',
    'consent_speaker_only',
    'retraction',
    'tombstone',
    'protection_start',
    'migration_start',
    'migration_complete',
    'lifecycle_upsert',
    'lifecycle_result',
    'lifecycle_create',
    'lifecycle_create_waiting',
    'generic_patch',
    'ownership_cas',
    'account_marker_create',
    'account_marker_complete',
    'account_marker_late_cleanup',
    'grace_intent',
    'grace_promote',
    'grace_actions_complete',
    'grace_restore',
    'sync_merge',
    'smart_merge',
    'recording_delete',
    'hard_delete',
    'legal_hold',
    'legal_gate',
    'epoch_advance',
    'purge_finish',
    'admission_ownership',
]


@pytest.mark.parametrize('writer', WRITERS)
@pytest.mark.parametrize('negative_lookups', [False, True])
def test_actual_writer_rotates_token_in_source_commit_and_revalidates(world, monkeypatch, writer, negative_lookups):
    from google.cloud import firestore
    from database import speaker_auto_enroll, conversation_tombstones, from_segments_chunks, batch_pipeline_purge
    from database import (
        account_deletion_transitions,
        account_deletion_grace,
        legal_holds,
        recording_sessions,
        smart_merge,
    )
    from database.batch_privacy_attempt import batch_privacy_attempt
    from utils.sync.assignment import assign_in_transaction

    w = world
    if negative_lookups:
        w.client.document('ops_kill_switches/privacy_negative_lookup_cache').set({'disabled': False})
        monkeypatch.setattr(w.privacy, 'lever_enabled', lambda name, uid: name == 'privacy_negative_lookup_cache')
    denial = None
    # Establish the before-state without counting setup commits as writer proof.
    if writer.startswith('lifecycle_create'):
        w.source.delete()
    if writer in {'ownership_cas', 'admission_ownership'}:
        w.source.update({'record_lane_owner': firestore.DELETE_FIELD})
        w.user.update({'private_cloud_sync_enabled': False})
    if writer in {'account_marker_complete', 'account_marker_late_cleanup'}:
        w.client.document(f'account_deletions/{w.uid}').set({'wipe_status': 'cancelled'})
    if writer in {'recording_delete', 'hard_delete', 'sync_merge', 'smart_merge'}:
        w.source.update({'deleted': True, 'sync_merged_into': 'target'})
        w.user.collection('conversations').document('target').set({'id': 'target', 'status': 'in_progress'})
    if writer in {'sync_merge', 'smart_merge'}:
        # Merge a target into a denied survivor. A stale cached redirect walk
        # would otherwise keep allowing the source.
        w.user.collection('conversations').document('survivor').set({'id': 'survivor', 'deleted': True})
    if writer == 'smart_merge':
        w.user.collection('conversations').document('target').update({'sync_merged_from': ['ancestor']})
        w.user.collection('conversations').document('ancestor').set(
            {'id': 'ancestor', 'deleted': True, 'sync_merged_into': 'target'}
        )
    before = w.token.get().to_dict()
    w.requests.clear()
    with batch_privacy_attempt():
        assert w.check() == 7  # Warm the cross-transaction decision.
        if writer == 'consent_speaker_only':
            speaker_auto_enroll.update_privacy(w.uid, {}, firestore_client=w.client)
        elif writer == 'consent':
            speaker_auto_enroll.update_privacy(w.uid, {'private_cloud_sync_enabled': False}, firestore_client=w.client)
            denial = 'recording_privacy_changed'
        elif writer == 'retraction':
            speaker_auto_enroll.retract_conversation(w.uid, 'source', firestore_client=w.client)
            denial = 'conversation_deleted'
        elif writer == 'tombstone':
            monkeypatch.setattr(conversation_tombstones, 'db', w.client)
            monkeypatch.setattr(from_segments_chunks, 'purge_chunks', lambda *a, **k: None)

            def failed_cleanup(*a, **k):
                raise RuntimeError('cleanup boundary')

            monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', failed_cleanup)
            with pytest.raises(RuntimeError, match='cleanup boundary'):
                conversation_tombstones.record_deletion(w.uid, 'source')
            denial = 'conversation_deleted'
        elif writer in {'protection_start', 'migration_start'}:

            def failed_purge(*a, **k):
                raise RuntimeError('purge boundary')

            monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', failed_purge)
            call = w.users.set_data_protection_level if writer == 'protection_start' else w.users.set_migration_status
            with pytest.raises(RuntimeError, match='purge boundary'):
                call(w.uid, 'e2ee')
            denial = 'data_protection_changed'
        elif writer == 'migration_complete':
            w.users.finalize_migration(w.uid, 'e2ee')
            denial = 'data_protection_changed'
        elif writer.startswith('lifecycle_'):
            payload = {'id': 'source', 'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': False}
            if writer == 'lifecycle_result':
                # A processing result does not own the cloud sync flag: it never turns a True off.
                payload = {'id': 'source', 'record_lane_owner': 'batch_live_v1', 'uses_custom_stt': True}
            if writer == 'lifecycle_create_waiting':
                payload['processing_deferred'] = True
            function = {
                'lifecycle_upsert': w.conversations.upsert_conversation_with_lifecycle,
                'lifecycle_result': w.conversations.persist_processing_result_with_lifecycle,
                'lifecycle_create': w.conversations.create_conversation_if_absent_with_lifecycle,
                'lifecycle_create_waiting': w.conversations.create_conversation_if_absent_with_lifecycle,
            }[writer]
            # Keep persistence, lifecycle and backlog transactions real. Bypass
            # decorators for encryption/cache/derived notification effects.
            inspect.unwrap(function)(w.uid, payload)
            denial = 'recording_privacy_changed'
        elif writer == 'generic_patch':
            inspect.unwrap(w.conversations.update_conversation)(w.uid, 'source', {'uses_custom_stt': True})
            denial = 'recording_privacy_changed'
        elif writer == 'ownership_cas':
            revision = w.source.get().update_time
            result = w.conversations.claim_record_lane_owner(
                w.uid, 'source', 'batch_live_v1', revision, firestore_client=w.client
            )
            assert result == w.source.get().update_time and result != revision
            denial = 'recording_privacy_changed'
        elif writer == 'admission_ownership':
            from database.batch_pipeline_store import FirestoreStore

            monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
            store = FirestoreStore('batch_pipeline_dev', firestore_client=w.client)
            store.run(
                lambda view: view.patch('conversations', f'{w.uid}/source', {'record_lane_owner': 'batch_live_v1'})
            )
            denial = 'recording_privacy_changed'
        elif writer == 'account_marker_create':
            # Create the marker after the warm-up so the authorization cache is
            # invalidated by the authoritative intent writer, then attach feedback.
            # Feedback is update-only and never creates a marker on its own.
            w.users.mark_user_deletion_wipe_intent(w.uid)
            w.users.set_user_deletion_feedback(w.uid, 'synthetic', None)
            denial = 'account_deleted'
        elif writer == 'account_marker_complete':
            ref = w.client.document(f'account_deletions/{w.uid}')
            assert account_deletion_transitions.mark_wipe_completed(w.client.transaction(), ref, operation_id=writer)
            denial = 'account_deleted'
        elif writer == 'account_marker_late_cleanup':
            ref = w.client.document(f'account_deletions/{w.uid}')
            ref.update({'wipe_status': 'pending'})
            assert account_deletion_transitions.record_late_agent_vm_cleanup(
                w.client.transaction(), ref, 'vm', 'zone', operation_id=writer
            )
            denial = 'account_deleted'
        elif writer.startswith('grace_'):
            result = account_deletion_grace.mark_user_deletion_grace_intent(
                w.uid, datetime.now(timezone.utc) + timedelta(days=1)
            )
            if writer == 'grace_promote':
                assert account_deletion_grace.promote_grace_to_immediate(w.uid)
            elif writer in {'grace_actions_complete', 'grace_restore'}:
                assert account_deletion_grace.mark_user_deletion_grace_actions_complete(w.uid, result['wipe_job_id'])
                if writer == 'grace_restore':
                    assert account_deletion_grace.restore_user_deletion(w.uid) == 'restored'
            denial = None if writer == 'grace_restore' else 'account_deleted'
        elif writer == 'recording_delete':
            assert recording_sessions.tombstone_and_delete_empty_conversation(
                w.uid, 'target', None, firestore_client=w.client
            )
            denial = 'conversation_redirect_missing'
        elif writer == 'hard_delete':
            # The SDK direct-delete surface used after delete_conversation's
            # separately exercised retraction, child cleanup and search effects.
            w.user.collection('conversations').document('target').delete()
            denial = 'conversation_redirect_missing'
        elif writer == 'sync_merge':
            incoming = {
                'id': 'incoming',
                'started_at': datetime.fromtimestamp(1000, timezone.utc),
                'finished_at': datetime.fromtimestamp(1010, timezone.utc),
                'source': 'omi',
                'transcript_segments': [{'start': 0.0, 'end': 10.0, 'text': 'Synthetic test speech.'}],
            }

            # New canonical with a dynamically encoded privacy patch.
            @firestore.transactional
            def assign(tx):
                return assign_in_transaction(
                    tx,
                    w.user,
                    incoming,
                    decode=deepcopy,
                    encode=lambda row: {**row, 'uses_custom_stt': True},
                    invalidate=lambda row: None,
                )

            assign(w.client.transaction())
        elif writer == 'smart_merge':
            target = w.user.collection('conversations').document('target')
            survivor = w.user.collection('conversations').document('survivor')
            survivor.update({'deleted': False})
            # Codec and optional audit discovery are separate from the writer.
            monkeypatch.setattr(smart_merge, '_decode_row', lambda uid, row: (row, []))
            monkeypatch.setattr(smart_merge, 'has_intervening_discarded', lambda *a, **k: False)
            monkeypatch.setattr(smart_merge, 'smart_merge_flatten_enabled', lambda: True)
            monkeypatch.setattr(smart_merge.audit_db, 'gate_skip', lambda *a, **k: 'disabled')

            def plan(*a):
                return (
                    None,
                    {'smart_merge': {'revision': 1}, 'deleted': True},
                    {'deleted': True, 'sync_merged_into': 'survivor'},
                    {'ancestor': {'sync_merged_into': 'survivor'}},
                )

            result = smart_merge.absorb_conversation(
                w.uid, 'survivor', 'target', expected_revision=0, plan=plan, firestore_client=w.client
            )
            assert result.outcome == 'absorbed'
            assert (
                w.user.collection('conversations').document('ancestor').get().to_dict()['sync_merged_into']
                == 'survivor'
            )
            denial = 'conversation_deleted'
        elif writer == 'legal_hold':
            legal_holds.place_legal_hold(w.uid, issuer='admin', firestore_client=w.client)
            with pytest.raises(legal_holds.LegalHoldActive):
                legal_holds.assert_account_deletion_permitted(w.uid, firestore_client=w.client)
        elif writer == 'legal_gate':
            legal_holds.acquire_destructive_operation(
                w.uid, kind='account_deletion', token='synthetic', firestore_client=w.client
            )
        elif writer == 'epoch_advance':
            assert w.privacy.advance_privacy_generation(w.client, w.uid, blocked=True) == 8
            denial = 'privacy_generation_changed'
        elif writer == 'purge_finish':
            w.privacy.finish_privacy_purge(w.client, w.uid, 7)
        else:
            raise AssertionError(writer)
        after = w.token.get().to_dict()
        assert after['memo_token'] != before['memo_token']
        assert after['generation'] == (8 if writer in {'epoch_advance', 'protection_start', 'migration_start'} else 7)
        certified_advances = {
            'consent': 1,
            'protection_start': 1,
            'migration_start': 1,
            'migration_complete': 1,
            'account_marker_create': 1,
            'account_marker_complete': 1,
            'account_marker_late_cleanup': 1,
            'grace_intent': 1,
            'grace_promote': 2,
            'grace_actions_complete': 1,
            'grace_restore': 2,
        }
        advances = certified_advances.get(writer)
        assert after.get('account_epoch') == (7 + advances if advances else None)
        # Every source Commit must contain its token, not an earlier/later RPC.
        changing = [r for r in w.requests if w.fence.authority_tokens(r.writes)]
        assert changing
        for request in changing:
            token_paths = w.fence.authority_tokens(request.writes)
            for path in token_paths:
                assert any(
                    write.update.name == path and 'memo_token' in write.update.fields for write in request.writes
                )
        if denial:
            with pytest.raises(w.privacy.BatchPrivacyBlocked, match=denial):
                w.check()
        else:
            assert w.check() == 7  # Legal holds do not change batch authorization policy.


def test_versioned_metadata_update_preserves_privacy_memo(world):
    from database.batch_privacy_attempt import batch_privacy_attempt

    w = world
    with batch_privacy_attempt():
        assert w.check() == 7
        before = w.token.get().to_dict()
        source = w.source.get()
        w.source.update(
            {'summary_first_pending_at': 75}, option=w.client.write_option(last_update_time=source.update_time)
        )
        assert w.source.get().to_dict()['summary_first_pending_at'] == 75
        assert w.token.get().to_dict() == before
        assert w.check() == 7


def test_a_processing_result_cannot_turn_cloud_sync_off(world, monkeypatch):
    from database.batch_privacy_attempt import batch_privacy_attempt

    w = world
    authority = {
        'data_protection_level': 'standard',
        'is_locked': False,
        'owner_uid': w.uid,
        'home_hidden_reason': None,
    }
    w.source.update(authority)
    invalidate = Mock()
    monkeypatch.setattr(w.fence, 'invalidate_tokenless', invalidate)
    with batch_privacy_attempt():
        assert w.check() == 7
        before = w.token.get().to_dict()
        result = {'id': 'source', 'private_cloud_sync_enabled': False, 'status': 'completed', **authority}
        inspect.unwrap(w.conversations.persist_processing_result_with_lifecycle)(w.uid, result)
        row = w.source.get().to_dict()
        assert row['status'] == 'completed' and row['private_cloud_sync_enabled'] is True
        invalidate.assert_not_called()
        assert w.token.get().to_dict() == before
        assert w.check() == 7


@pytest.mark.parametrize('field', ['deleted', 'is_locked'])
def test_failed_cas_rolls_back_source_and_token(world, monkeypatch, field):
    from google.api_core.exceptions import FailedPrecondition
    from google.cloud import firestore

    w = world
    snapshot = w.source.get()
    before = w.token.get().to_dict()
    invalidate = Mock()
    monkeypatch.setattr(w.fence, 'invalidate_tokenless', invalidate)
    # A false source precondition must not rotate the appended token.
    with pytest.raises(FailedPrecondition):
        w.source.update(
            {field: True},
            option=w.client.write_option(last_update_time=datetime(2000, 1, 1, tzinfo=timezone.utc)),
        )
    invalidate.assert_not_called()
    assert w.source.get().to_dict() == snapshot.to_dict()
    assert w.token.get().to_dict() == before


def test_sync_bridge_fences_canonical_and_donor_together(world):
    from google.cloud import firestore
    from utils.sync.assignment import assign_in_transaction

    w = world

    def chunk(cid, second):
        return {
            'id': cid,
            'started_at': datetime.fromtimestamp(second, timezone.utc),
            'finished_at': datetime.fromtimestamp(second + 9.5, timezone.utc),
            'source': 'omi',
            'client_device_id': 'synthetic',
            'discarded': False,
            'status': 'completed',
            'transcript_segments': [{'start': 0.0, 'end': 9.5, 'text': 'Synthetic bridge speech.', 'speaker_id': 0}],
        }

    def assign(row):
        @firestore.transactional
        def body(tx):
            return assign_in_transaction(tx, w.user, row, decode=deepcopy, encode=deepcopy, invalidate=lambda row: None)

        return body(w.client.transaction())

    assign(chunk('a', 1000))
    assign(chunk('b', 1240))
    w.requests.clear()
    before = w.token.get().to_dict()
    result, created, _ = assign(chunk('bridge', 1120))
    assert result['sync_merged_from'] and not created
    assert w.token.get().to_dict()['memo_token'] != before['memo_token']
    assert len(w.requests) == 1
    request = w.requests[0]
    paths = {write.update.name for write in request.writes}
    assert w.token._document_path in paths
    assert w.user.collection('conversations').document(result['id'])._document_path in paths
    for donor in result['sync_merged_from']:
        assert w.user.collection('conversations').document(donor)._document_path in paths
        assert w.user.collection('conversations').document(donor).get().to_dict()['sync_merged_into'] == result['id']


def test_transport_replay_cannot_restore_a_cached_token(world):
    """Replay the exact wire request, below the fence, as GAPIC Retry does."""
    from database.batch_privacy_attempt import batch_privacy_attempt

    w = world
    # A metadata upsert participates because it can also create the user.
    w.user.set({'name': 'synthetic'}, merge=True)
    prepared = w.requests[-1]
    first = w.token.get()
    with batch_privacy_attempt():
        assert w.check() == 7
        w.user.update({'private_cloud_sync_enabled': False})
        transport = w.client._firestore_api._transport
        transport._wrapped_methods[transport.commit](prepared, metadata=(('authorization', 'Bearer owner'),))
        replayed = w.token.get()
        assert replayed.to_dict()['memo_token'] == first.to_dict()['memo_token']
        assert replayed.update_time != first.update_time
        # The source upsert did not revert the intervening consent denial.
        assert not w.user.get().to_dict()['private_cloud_sync_enabled']
        with pytest.raises(w.privacy.BatchPrivacyBlocked, match='recording_privacy_changed'):
            w.check()


def test_actual_nonatomic_bulk_pairs_each_authority_with_token(world):
    from google.cloud.firestore_v1.types import Write, Document

    w = world
    before = w.token.get().to_dict()
    result = w.client._firestore_api.batch_write(
        metadata=(('authorization', 'Bearer owner'),),  # Emulator-only admin identity.
        request={
            'database': w.client._database_string,
            'writes': [
                Write(
                    update=Document(name=w.source._document_path, fields={'deleted': {'boolean_value': True}}),
                    update_mask={'field_paths': ['deleted']},
                    current_document={'exists': True},
                ),
                Write(
                    delete=w.user.collection('conversations').document('missing')._document_path,
                    current_document={'exists': True},
                ),
                Write(
                    update=Document(
                        name=w.client.document('unrelated/test')._document_path, fields={'ok': {'boolean_value': True}}
                    )
                ),
            ],
        },
    )
    assert [status.code for status in result.status] == [0, 5, 0]  # Preserve server NotFound.
    assert len(result.write_results) == 3
    assert w.token.get().to_dict()['memo_token'] != before['memo_token']
    assert w.source.get().to_dict()['deleted']
    assert len(w.requests) == 2  # One atomic Commit per authority, including failed CAS.
    assert all(request.writes[-1].update.name == w.token._document_path for request in w.requests)


def test_real_account_subtree_wipe_keeps_blocked_token_outside_user_walk(world, monkeypatch):
    from database import batch_pipeline_purge, user_data_deletion, redis_db
    import fakeredis
    from database._client import delete_collection_recursive
    from database.batch_privacy_attempt import batch_privacy_attempt

    w = world
    monkeypatch.setattr(batch_pipeline_purge, 'get_data_plane_firestore_client', lambda: w.client)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: w.client)
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    monkeypatch.delenv('BUCKET_BATCH_PIPELINE', raising=False)
    with batch_privacy_attempt():
        assert w.check() == 7
        before = w.token.get().to_dict()
        # Only the cache wrapper is bypassed; erasure and both namespace scans,
        # recursive deletes, epoch advance and finish use production code.
        result = inspect.unwrap(user_data_deletion.purge_user_subtree)(w.uid, w.client, delete_collection_recursive)
        assert result['status'] == 'ok'
        assert not w.user.get().exists
        after = w.token.get().to_dict()
        assert after['generation'] == 8 and after['blocked'] and not after['purging']
        assert after['account_epoch'] == 9
        assert after['memo_token'] != before['memo_token']
        with pytest.raises(w.privacy.BatchPrivacyBlocked, match='account_missing'):
            w.check()


@pytest.mark.parametrize('bulk', [False, True])
@pytest.mark.parametrize(
    'mutation', ['hard_delete', 'masked_delete', 'replacement', 'nested_state', 'null_state', 'transform']
)
def test_privacy_authority_delete_preserves_blocked_generation_and_purge(world, bulk, mutation):
    from google.cloud import firestore

    w = world
    w.token.set({'generation': 7, 'blocked': True, 'purging': True}, merge=True)
    before = w.token.get().to_dict()
    w.requests.clear()
    batch = w.client.batch()
    batch.delete(w.source)
    if mutation == 'hard_delete':
        batch.delete(w.token)
    elif mutation == 'masked_delete':
        batch.update(w.token, dict.fromkeys(['generation', 'blocked', 'purging'], firestore.DELETE_FIELD))
    elif mutation == 'replacement':
        batch.set(w.token, {'metadata': True})
    elif mutation == 'nested_state':
        batch.update(w.token, {'blocked.nested': firestore.DELETE_FIELD})
    elif mutation == 'null_state':
        batch.update(w.token, {'blocked': None})
    else:
        batch.update(w.token, {'generation': firestore.Increment(1)})
    with pytest.raises(ValueError, match='batch privacy authority'):
        if bulk:
            w.client._firestore_api.batch_write(
                database=w.client._database_string,
                writes=batch._write_pbs,
            )
        else:
            batch.commit()
    assert w.requests == []
    assert w.token.get().to_dict() == before
    assert w.source.get().exists

    @firestore.transactional
    def deny_without_expected_generation(tx):
        return w.privacy.assert_batch_write_allowed(w.client, tx, w.uid, conversation_ids=['source'])

    with pytest.raises(w.privacy.BatchPrivacyBlocked, match='privacy_generation_changed'):
        deny_without_expected_generation(w.client.transaction())


def test_canonical_purge_finish_rejects_stale_generation_and_memo_stays_blocked(world):
    from google.cloud import firestore
    from database.batch_privacy_attempt import batch_privacy_attempt

    w = world

    @firestore.transactional
    def check_generation_eight(tx):
        return w.privacy.assert_batch_write_allowed(
            w.client, tx, w.uid, conversation_ids=['source'], expected_generation=8
        )

    with batch_privacy_attempt():
        assert w.check() == 7  # A prior allowed decision must not survive purge entry.
        assert w.privacy.advance_privacy_generation(w.client, w.uid, blocked=False) == 8
        pending = w.token.get().to_dict()
        assert pending['purging'] is True
        w.privacy.finish_privacy_purge(w.client, w.uid, 7)
        assert w.token.get().to_dict() == pending
        with pytest.raises(w.privacy.BatchPrivacyBlocked, match='privacy_generation_changed'):
            check_generation_eight(w.client.transaction())
        w.privacy.finish_privacy_purge(w.client, w.uid, 8)
        assert check_generation_eight(w.client.transaction()) == 8


@pytest.mark.parametrize('intervening_write', ['none', 'metadata', 'new_purge'])
def test_purge_finish_uses_opening_revision_or_rechecks_generation(world, monkeypatch, intervening_write):
    from google.cloud.firestore_v1.document import DocumentReference

    w = world
    generation, version = w.privacy.begin_privacy_purge(w.client, w.uid, blocked=True)
    if intervening_write == 'metadata':
        w.token.update({'memo_note': 'changed'})
    elif intervening_write == 'new_purge':
        assert w.privacy.advance_privacy_generation(w.client, w.uid, blocked=True) == generation + 1

    reads = []
    original_get = DocumentReference.get

    def get(reference, *args, **kwargs):
        if reference == w.token:
            reads.append(kwargs.get('transaction'))
        return original_get(reference, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(DocumentReference, 'get', get)
        w.privacy.finish_privacy_purge(w.client, w.uid, generation, opened_at_version=version)

    if intervening_write == 'none':
        assert reads == []
    else:
        assert len(reads) == 1 and reads[0] is not None
    final = w.token.get().to_dict()
    assert final['blocked'] is True
    assert final['purging'] is (intervening_write == 'new_purge')
    assert final['generation'] == generation + (intervening_write == 'new_purge')


def test_standalone_platform_backfill_installs_fence_before_admin_client(world, monkeypatch):
    import sys
    from scripts import backfill_user_signup_platform as backfill

    w = world
    w.user.collection('fcm_tokens').document('macos_synthetic').set({'created_at': datetime.now(timezone.utc)})
    before = w.token.get().to_dict()
    w.requests.clear()
    installed = []
    install = w.fence.install_write_fence

    def record_install():
        install()
        installed.append(True)

    monkeypatch.setattr(w.fence, 'install_write_fence', record_install)
    monkeypatch.setattr(
        sys, 'argv', ['backfill', '--apply', '--force', '--confirm-force', '--limit', '1', '--no-scan-conversations']
    )
    monkeypatch.setattr(backfill.fa, 'initialize_app', lambda: None)
    # Limit enumeration to this synthetic owner, retaining the real document
    # reference and writer, protobuf encoding, Commit and server behavior.
    query = SimpleNamespace()
    query.order_by = query.limit = query.start_after = lambda *a: query
    query.stream = lambda: iter([w.user.get()])

    def client(app):
        assert installed, 'standalone producer must install before client construction'
        return SimpleNamespace(collection=lambda name: query)

    monkeypatch.setattr(backfill, 'migration_firestore_client', client)
    backfill.main()
    assert w.user.get().to_dict()['signup_platform'] == 'desktop'
    assert w.token.get().to_dict()['memo_token'] != before['memo_token']
    assert w.token.get().to_dict()['generation'] == 7
    assert len(w.requests) == 1
    assert w.requests[0].writes[-1].update.name == w.token._document_path


def test_absent_cloud_sync_consent_is_allowed_then_explicit_opt_out_invalidates(world):
    from google.cloud import firestore
    from database.batch_privacy_attempt import batch_privacy_attempt

    world.user.update({'private_cloud_sync_enabled': firestore.DELETE_FIELD})
    with batch_privacy_attempt():
        assert world.check() == 7
        assert world.check() == 7
        before = world.token.get().to_dict()
        world.user.update({'private_cloud_sync_enabled': False})
        after = world.token.get().to_dict()
        assert before['memo_token'] != after['memo_token']
        assert before['generation'] == after['generation'] == 7
        with pytest.raises(world.privacy.BatchPrivacyBlocked, match='recording_privacy_changed'):
            world.check()


def test_account_writer_replays_after_later_mutation_and_old_replacement(world):
    from database.privacy_check_metrics import ACCOUNT_AUTHORITY_WRITES

    w = world
    observed = ACCOUNT_AUTHORITY_WRITES.labels('users', 'cloud_sync', 'true')
    before = observed._value.get()
    w.users.set_user_private_cloud_sync_enabled(w.uid, False, operation_id='first')
    w.users.set_user_private_cloud_sync_enabled(w.uid, True, operation_id='second')
    assert observed._value.get() == before + 2
    with pytest.raises(ValueError, match='different mutation kind'):
        w.users.set_data_protection_level(w.uid, 'e2ee', operation_id='first')
    assert w.user.get().to_dict()['data_protection_level'] == 'standard'
    assert w.token.get().to_dict()['account_epoch'] == 9
    # This is the old eraser's replacement, which omits the additive epoch.
    w.token.set({'generation': 8, 'blocked': False, 'purging': False})
    w.users.set_user_private_cloud_sync_enabled(w.uid, False, operation_id='first')
    assert w.user.get().to_dict()['private_cloud_sync_enabled'] is True
    assert observed._value.get() == before + 2
    w.users.set_user_private_cloud_sync_enabled(w.uid, False, operation_id='third')
    assert w.token.get().to_dict()['account_epoch'] == 10
    assert observed._value.get() == before + 3


def test_protection_purge_resumes_committed_intent_and_preserves_epoch(world, monkeypatch):
    from database import batch_pipeline_purge as purge

    w = world
    w.token.set({'memo_blocked': True, 'other_owner_field': 'kept'}, merge=True)
    original_purge = purge.purge_batch_owner

    def crash_before_cleanup(uid, **kwargs):
        assert kwargs['protection_generation'] == 8
        assert w.user.get().to_dict()['data_protection_level'] == 'enhanced'
        assert w.token.get().to_dict()['purging'] is True
        raise RuntimeError('lost purge acknowledgement')

    monkeypatch.setattr(purge, 'purge_batch_owner', crash_before_cleanup)
    with pytest.raises(RuntimeError, match='lost purge acknowledgement'):
        w.users.set_data_protection_level(w.uid, 'enhanced', operation_id='protection')

    # The account mutation between begin and finish leaves the original purge fenced.
    w.users.set_user_private_cloud_sync_enabled(w.uid, False)
    assert w.token.get().to_dict()['account_epoch'] == 9
    monkeypatch.setattr(purge, 'purge_batch_owner', original_purge)
    w.users.set_data_protection_level(w.uid, 'enhanced', operation_id='protection')
    after = w.token.get().to_dict()
    assert after['generation'] == 8 and after['purging'] is False
    assert after['account_epoch'] == 9
    assert after['memo_blocked'] is True and after['other_owner_field'] == 'kept'
    w.users.set_data_protection_level(w.uid, 'enhanced', operation_id='protection')
    assert w.token.get().to_dict() == after
    assert w.privacy.advance_privacy_generation(w.client, w.uid, blocked=False) == 9
    legacy_advance = w.token.get().to_dict()
    assert legacy_advance['account_epoch'] == 9
    assert legacy_advance['memo_blocked'] is True and legacy_advance['other_owner_field'] == 'kept'


def test_grace_restore_keeps_independent_privacy_block(world):
    from database import account_deletion_grace

    w = world
    due = datetime.now(timezone.utc) + timedelta(days=1)
    intent = account_deletion_grace.mark_user_deletion_grace_intent(w.uid, due)
    assert intent['dispatch_claimed']
    assert account_deletion_grace.mark_user_deletion_grace_actions_complete(w.uid, intent['wipe_job_id'])
    assert not account_deletion_grace.mark_user_deletion_grace_intent(w.uid, due)['dispatch_claimed']
    with pytest.raises(w.privacy.BatchPrivacyBlocked, match='account_deleted'):
        w.check()
    assert account_deletion_grace.restore_user_deletion(w.uid) == 'restored'
    assert w.check() == 7
    assert w.token.get().to_dict()['account_epoch'] == 9

    intent = account_deletion_grace.mark_user_deletion_grace_intent(w.uid, due)
    assert intent['dispatch_claimed']
    assert account_deletion_grace.mark_user_deletion_grace_actions_complete(w.uid, intent['wipe_job_id'])
    generation = w.privacy.advance_privacy_generation(w.client, w.uid, blocked=True)
    assert account_deletion_grace.restore_user_deletion(w.uid) == 'restored'
    w.privacy.finish_privacy_purge(w.client, w.uid, generation)
    assert w.token.get().to_dict()['blocked'] is True
    assert w.users.mark_user_deletion_billing_failed(w.uid, None, 'local test') is False
    with pytest.raises(w.privacy.BatchPrivacyBlocked, match='privacy_generation_changed'):
        w.check()


def test_stale_migration_finalizer_cannot_override_newer_protection(world, monkeypatch):
    from database import batch_pipeline_purge

    w = world
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *a, **k: 0)
    w.users.set_migration_status(w.uid, 'enhanced')
    w.users.set_data_protection_level(w.uid, 'e2ee')
    with pytest.raises(w.users.MigrationSuperseded, match='superseded'):
        w.users.finalize_migration(w.uid, 'enhanced')
    assert w.user.get().to_dict()['data_protection_level'] == 'e2ee'


def test_disabled_writers_stay_visible_to_commit_observer(world, monkeypatch):
    from database.privacy_check_metrics import ACCOUNT_AUTHORITY_WRITES

    w = world
    uncertified = ACCOUNT_AUTHORITY_WRITES.labels('users', 'cloud_sync', 'false')
    before = uncertified._value.get()
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'off')
    w.users.set_user_private_cloud_sync_enabled(w.uid, False)
    assert w.user.get().to_dict()['private_cloud_sync_enabled'] is False
    assert 'account_epoch' not in w.token.get().to_dict()
    assert uncertified._value.get() == before + 1


def test_deletion_worker_transitions_advance_without_rewriting_purge_fields(world):
    from google.cloud import firestore
    from database.batch_account_authority import mutate_account_authority
    from database.privacy_check_metrics import ACCOUNT_AUTHORITY_WRITES

    w = world
    marker = w.client.collection('account_deletions').document(w.uid)
    deletion = ACCOUNT_AUTHORITY_WRITES.labels('account_deletions', 'deletion', 'true')
    existence = ACCOUNT_AUTHORITY_WRITES.labels('account_deletions', 'existence', 'true')
    before_deletion, before_existence = deletion._value.get(), existence._value.get()

    @firestore.transactional
    def create(transaction):
        return mutate_account_authority(
            transaction, marker, 'create-marker', {'wipe_status': 'cancelled'}, client=w.client, merge=False
        )

    def assert_epoch(epoch):
        owner = w.token.get().to_dict()
        assert owner['account_epoch'] == epoch
        assert owner['generation'] == 7
        assert not owner.get('blocked') and not owner.get('purging')

    assert create(w.client.transaction()).applied
    assert_epoch(8)
    assert existence._value.get() == before_existence + 1
    assert deletion._value.get() == before_deletion
    w.users.mark_user_deletion_wipe_intent(w.uid)
    assert_epoch(9)
    assert deletion._value.get() == before_deletion + 1
    assert existence._value.get() == before_existence + 1
    assert w.users.mark_user_deletion_billing_failed(w.uid, None, 'synthetic failure')
    assert_epoch(10)
    assert w.check() == 7
    assert w.users.claim_deletion_wipe_for_task(w.uid) == 'claimed'
    assert_epoch(11)
    w.users.mark_user_deletion_wipe_running(w.uid)
    assert_epoch(12)
    w.users.heartbeat_user_deletion_wipe(w.uid)
    assert_epoch(12)
    w.users.mark_user_deletion_auth_deleted(w.uid)
    assert_epoch(13)
    w.users.mark_user_deletion_wipe_failed(w.uid)
    assert marker.get().to_dict()['wipe_attempts'] == 1
    assert_epoch(14)
    assert w.users.claim_deletion_wipe(w.uid) == w.uid
    assert_epoch(15)
    assert w.users.mark_user_deletion_wipe_completed(w.uid)
    assert_epoch(16)


def test_deletion_claim_retries_after_lost_commit_response(world, monkeypatch):
    from database.batch_account_authority import ACCOUNT_OPERATION_RETENTION

    w = world
    w.users.mark_user_deletion_wipe_intent(w.uid)
    claim = w.users._claim_deletion_wipe_task_txn
    before = datetime.now(timezone.utc)

    def retry_after_commit(transaction, *args, **kwargs):
        assert claim(transaction, *args, **kwargs) == 'claimed'
        # Commit succeeded but the response was lost. Rerun the same transaction
        # function with a new SDK transaction and the original operation ID.
        return claim(w.client.transaction(), *args, **kwargs)

    monkeypatch.setattr(w.users, '_claim_deletion_wipe_task_txn', retry_after_commit)
    assert w.users.claim_deletion_wipe_for_task(w.uid) == 'claimed'
    assert w.token.get().to_dict()['account_epoch'] == 9
    receipts = [row.to_dict() for row in w.token.collection('account_operations').stream()]
    assert sorted(receipt['account_epoch'] for receipt in receipts) == [8, 9]
    claim_receipt = next(receipt for receipt in receipts if receipt['account_epoch'] == 9)
    assert before <= claim_receipt['expires_at'] - ACCOUNT_OPERATION_RETENTION <= datetime.now(timezone.utc)


def test_privacy_writers_refuse_to_recreate_erased_user(world):
    from database import voice_profiles
    from database.batch_account_authority import ErasedAccountMutationRefused

    w = world
    w.privacy.advance_privacy_generation(w.client, w.uid, blocked=True)
    w.user.delete()
    for mutate in (
        lambda: w.users.set_user_private_cloud_sync_enabled(w.uid, True),
        lambda: w.users.set_data_protection_level(w.uid, 'e2ee'),
        lambda: voice_profiles.set_voice_profile_settings(w.uid, {'save_other_voice_profiles': False}),
    ):
        with pytest.raises(ErasedAccountMutationRefused):
            mutate()
        assert not w.user.get().exists
    assert 'account_epoch' not in w.token.get().to_dict()
    assert not list(w.token.collection('account_operations').stream())


# SCA-3508 step a: an update_time CAS proves existence, so a metadata-only CAS
# keeps the token; stale or missing-row CAS fails without recreating anything,
# and a CAS that touches an authority field still rotates in the same commit.


def _cas(w, data, snapshot):
    w.source.update(data, option=w.client.write_option(last_update_time=snapshot.update_time))


def test_cas_metadata_update_keeps_token(world, monkeypatch):
    monkeypatch.delenv('BPP_FENCE_PRECONDITION_EXEMPT', raising=False)
    w = world
    before = w.token.get().to_dict()
    _cas(w, {'summary_processing_owner': 'worker-1', 'structured.title': 'kept'}, w.source.get())
    assert w.source.get().get('summary_processing_owner') == 'worker-1'
    assert w.token.get().to_dict() == before
    assert all(not wr.update.name.endswith(w.token.path) for wr in w.requests[-1].writes)


@pytest.mark.parametrize('deleted_row', [False, True])
def test_stale_cas_fails_and_never_recreates(world, monkeypatch, deleted_row):
    from google.api_core.exceptions import FailedPrecondition, NotFound

    monkeypatch.delenv('BPP_FENCE_PRECONDITION_EXEMPT', raising=False)
    w = world
    stale = w.source.get()
    if deleted_row:
        w.source.delete()
    else:
        w.source.update({'title': 'changed by someone else'})
    after_change = w.source.get()
    token = w.token.get().to_dict()
    with pytest.raises((FailedPrecondition, NotFound)):
        _cas(w, {'summary_processing_owner': 'late-worker'}, stale)
    current = w.source.get()
    assert current.exists is (not deleted_row)
    assert (current.to_dict() if current.exists else None) == (after_change.to_dict() if after_change.exists else None)
    assert w.token.get().to_dict() == token


@pytest.mark.parametrize(
    'patch',
    [
        {'deleted': True},
        {'private_cloud_sync_enabled': False},
        {'sync_merged_into': 'canonical', 'deleted': True},
        {'record_lane_owner': '__delete__'},
    ],
)
def test_cas_authority_change_rotates_in_same_commit(world, monkeypatch, patch):
    from google.cloud import firestore

    monkeypatch.delenv('BPP_FENCE_PRECONDITION_EXEMPT', raising=False)
    w = world
    patch = {k: firestore.DELETE_FIELD if v == '__delete__' else v for k, v in patch.items()}
    before = w.token.get().to_dict().get(w.fence.TOKEN_FIELD)
    _cas(w, patch, w.source.get())
    after = w.token.get().to_dict()
    assert after.get(w.fence.TOKEN_FIELD) and after[w.fence.TOKEN_FIELD] != before
    assert after['generation'] == 7
    names = [wr.update.name for wr in w.requests[-1].writes]
    assert any(name.endswith(w.source.path) for name in names) and any(name.endswith(w.token.path) for name in names)


def test_kill_switch_restores_rotation_for_cas_metadata(world, monkeypatch):
    monkeypatch.setenv('BPP_FENCE_PRECONDITION_EXEMPT', 'false')
    w = world
    before = w.token.get().to_dict().get(w.fence.TOKEN_FIELD)
    _cas(w, {'summary_processing_owner': 'worker-1'}, w.source.get())
    assert w.token.get().to_dict().get(w.fence.TOKEN_FIELD) != before


def test_negative_mismatch_survives_authorization_rollback(world, monkeypatch):
    w = world
    cache = w.privacy.negative_cache
    monkeypatch.setattr(cache, 'TRIPPED', threading.Event())
    switch = w.client.document('ops_kill_switches/privacy_negative_lookup_cache')
    switch.set({'disabled': False})
    shadow = False
    monkeypatch.setattr(
        w.privacy,
        'lever_enabled',
        lambda name, uid: name == 'privacy_negative_lookup_cache' or (shadow and name == 'privacy_checks_shadow'),
    )
    hits = w.privacy.metrics.NEGATIVE_LOOKUPS.labels('deleted_conversations', 'enforce', 'hit')
    before = hits._value.get()
    assert w.check() == w.check() == 7
    assert hits._value.get() == before + 1
    # A second replica has the same warm hint. Simulate an unfenced writer
    # only on the disposable loopback emulator, then compare under shadow.
    warm = cache.LOOKUPS
    shadow = True
    monkeypatch.setattr(cache, 'LOOKUPS', w.privacy.BoundedTTLCache())
    assert w.check() == 7
    tombstone = w.user.collection('deleted_conversations').document('source')
    with monkeypatch.context() as writer:
        writer.setattr(w.fence, 'augment_commit', lambda request, **_: (request, len(request['writes'])))
        tombstone.set({'deleted': True})
    with pytest.raises(w.privacy.BatchPrivacyBlocked, match='conversation_deleted'):
        w.check()
    assert switch.get().to_dict() == {'disabled': True}
    shadow = False
    monkeypatch.setattr(cache, 'TRIPPED', threading.Event())
    monkeypatch.setattr(cache, 'LOOKUPS', warm)
    with pytest.raises(w.privacy.BatchPrivacyBlocked, match='conversation_deleted'):
        w.check()
    assert hits._value.get() == before + 1


def _assert_rotates(w, invalidate, patch, version=None):
    before = w.token.get().get('memo_token')
    invalidate.reset_mock()
    w.requests.clear()
    option = w.client.write_option(last_update_time=version) if version else None
    w.source.update(patch, option=option)
    [request] = w.requests
    names = [write.update.name for write in request.writes]
    assert w.source._document_path in names
    assert names.count(w.token._document_path) == 1
    after = w.token.get()
    assert after.get('memo_token') != before and after.get('generation') == 7
    invalidate.assert_called_once_with({w.token._document_path}, after.update_time)


@pytest.mark.parametrize('field', sorted(CONVERSATION_AUTHORITY_FIELDS))
def test_authority_updates_delete_and_transforms_rotate_on_ack(world, monkeypatch, field):
    invalidate = Mock()
    monkeypatch.setattr(world.fence, 'invalidate_tokenless', invalidate)
    for value in (True, firestore.DELETE_FIELD, firestore.ArrayUnion([1]), firestore.ArrayRemove([1])):
        _assert_rotates(world, invalidate, {field: value})


def test_recording_block_and_versioned_cut_fence_source_without_card_write(world, monkeypatch):
    w = world
    w.source.update({'recording': True, 'status': 'completed', 'claims': [{'conversation_id': 'card'}]})
    row = {'started_at': 10, 'finished_at': 20, 'v3_recording_ids': ['source']}
    invalidate = Mock()
    monkeypatch.setattr(w.fence, 'invalidate_tokenless', invalidate)
    [(ref, block, version)] = recording_cuts.plan_send_block(w.client, w.uid, 'card', row)
    assert ref == w.source and version is None and isinstance(block['send_blocked_spans'], firestore.ArrayUnion)
    _assert_rotates(w, invalidate, block)
    blocked = w.source.get().get('send_blocked_spans')
    [(ref, cut, version)] = recording_cuts.plan_cut(w.client, w.uid, 'card', row)
    assert ref == w.source and version and cut['deleted_spans'] == blocked
    _assert_rotates(w, invalidate, cut, version)
    assert w.source.get().get('send_blocked_spans') == []
    assert w.source.get().get('deleted_spans') == blocked


def test_live_append_and_metadata_updates_preserve_token(world, monkeypatch):
    w = world
    w.source.update(
        {
            'status': 'in_progress',
            'data_protection_level': 'standard',
            'is_locked': False,
            'started_at': datetime.now(timezone.utc),
            'transcript_segments': [],
        }
    )
    invalidate = Mock()
    monkeypatch.setattr(w.fence, 'invalidate_tokenless', invalidate)
    before = w.token.get()
    segments = [
        {'id': 'one', 'start': 0.0, 'end': 1.0, 'text': 'Synthetic speech', 'speaker': 'SPEAKER_00', 'is_user': False}
    ]
    assert w.conversations.update_conversation_segments(
        w.uid, w.source.id, [], live_segments=segments, data_protection_level='standard', firestore_client=w.client
    )
    assert w.source.get().get('transcript_segments')
    w.source.update({'structured.title': 'Synthetic', 'updated_at': firestore.SERVER_TIMESTAMP})
    w.source.update({'claims': firestore.ArrayUnion([{'conversation_id': 'card'}])})
    w.source.update({'transcript_segments': [], 'status': 'completed'})
    assert before.update_time == w.token.get().update_time
    invalidate.assert_not_called()


def test_standalone_unlock_installs_fence_and_rotates_once(world, monkeypatch):
    w = world
    w.source.update({'is_locked': True})
    w.user.collection('conversations').document('other').set({'is_locked': True})
    before = w.token.get().get('memo_token')
    install = Mock(wraps=w.fence.install_write_fence)
    invalidate = Mock()
    monkeypatch.setattr(unlock_soft_cap_locked, 'install_write_fence', install)
    monkeypatch.setattr(w.fence, 'invalidate_tokenless', invalidate)
    assert unlock_soft_cap_locked.unlock_collection(w.client, w.uid, 'conversations') == 2
    install.assert_called_once_with()
    assert w.source.get().get('is_locked') is False
    after = w.token.get()
    assert after.get('memo_token') != before
    invalidate.assert_called_once_with({w.token._document_path}, after.update_time)
