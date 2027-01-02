"""Fence token writes: no rotation for an unchanged authority field, and the batch write budget counts them."""

from types import SimpleNamespace

import pytest
from google.cloud.firestore_v1.types import Document, DocumentMask, Precondition, Write

from database import batch_privacy_write_fence as fence
from database.batch_pipeline_store import FirestoreTransaction
from database.batch_privacy_attempt import CONVERSATION_AUTHORITY_FIELDS, omit_unchanged_conversation_authority

ROOT = 'projects/demo/databases/(default)/documents'
ROW = f'{ROOT}/users/u/conversations/c'


def _update(payload):
    return Write(
        update=Document(name=ROW),
        update_mask=DocumentMask(field_paths=sorted(payload)),
        current_document=Precondition(exists=True),
    )


def test_fence_and_writers_share_one_authority_field_set():
    assert fence._CONVERSATION_FIELDS is CONVERSATION_AUTHORITY_FIELDS
    assert CONVERSATION_AUTHORITY_FIELDS == {
        'deleted',
        'sync_merged_into',
        'record_lane_owner',
        'uses_custom_stt',
        'private_cloud_sync_enabled',
        'deleted_spans',
        'send_blocked_spans',
        'v3_audio_erased',
        'v3_audio_purge_pending',
        'v3_text_erased',
        'v3_recording_text_erased',
        'v3_owner_deleted',
        'is_deleted',
        'is_locked',
        'v3_claims_transferred_to',
        'pre_pairing_quarantined',
        'home_hidden_reason',
        'data_protection_level',
        'owner_uid',
        'capture_time_trust',
    }


@pytest.mark.parametrize('field', sorted(CONVERSATION_AUTHORITY_FIELDS))
def test_only_unchanged_authority_is_omitted(field):
    current = {field: False}
    for stored, expected in [(current, {}), ({}, current), ({field: True}, current), ({field: 0}, current)]:
        payload = {**current, 'claims': []}
        omit_unchanged_conversation_authority(payload, stored)
        assert payload == {**expected, 'claims': []}
        assert bool(fence.authority_tokens([_update(payload)])) == bool(expected)


def test_unchanged_consent_is_omitted_and_does_not_rotate():
    current = {'private_cloud_sync_enabled': True, 'record_lane_owner': 'sync', 'title': 'old'}
    payload = {'private_cloud_sync_enabled': True, 'record_lane_owner': 'sync', 'title': 'new'}
    omit_unchanged_conversation_authority(payload, current)
    assert payload == {'title': 'new'}
    assert fence.authority_tokens([_update(payload)]) == set()


def test_changed_or_newly_explicit_authority_field_still_rotates():
    changed = {'private_cloud_sync_enabled': False, 'title': 'new'}
    omit_unchanged_conversation_authority(changed, {'private_cloud_sync_enabled': True})
    assert 'private_cloud_sync_enabled' in changed
    assert len(fence.authority_tokens([_update(changed)])) == 1

    # Absent consent means enabled, so writing an explicit value is a change.
    explicit = {'private_cloud_sync_enabled': True}
    omit_unchanged_conversation_authority(explicit, {})
    assert explicit == {'private_cloud_sync_enabled': True}
    assert len(fence.authority_tokens([_update(explicit)])) == 1


class _Collection:
    def document(self, key):
        return SimpleNamespace(collection=lambda name: _Collection(), path=key)


def _store(writes: int, owners: list[str]):
    transaction = SimpleNamespace(set=lambda ref, value: None, update=lambda ref, fields: None)
    store = FirestoreTransaction(SimpleNamespace(collection=lambda name: _Collection()), 'bp', transaction)
    store.writes = {('meta', f'k{i}'): {} for i in range(writes)}
    store.patches = {('conversations', f'{uid}/c{i}'): {'record_lane_owner': 'batch'} for i, uid in enumerate(owners)}
    return store


def test_write_budget_counts_one_fence_token_per_patched_owner():
    # 447 writes + 2 patches + 1 token (one owner) = 450: fits.
    _store(447, ['u1', 'u1']).flush()
    # 447 writes + 2 patches + 2 tokens (two owners) = 451: over budget.
    with pytest.raises(RuntimeError, match='write budget'):
        _store(447, ['u1', 'u2']).flush()


def test_write_budget_counts_deferred_outbox_and_fence_writes_together():
    for writes, allowed in ((446, True), (447, False)):
        store = _store(writes, ['u1'])
        for index in range(2):
            store.defer_set(SimpleNamespace(path=f'provider_stt_outbox/row{index}'), {'state': 'pending'})
        # Ordinary writes + one conversation patch + one fence token + two
        # outbox rows: 450 fits, 451 must fail before writing anything.
        if allowed:
            store.flush()
        else:
            with pytest.raises(RuntimeError, match='write budget'):
                store.flush()
