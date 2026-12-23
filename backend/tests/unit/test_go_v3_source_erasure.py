"""Synthetic card deletion, source closure, and retry of the metadata-only notice."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import (
    _client,
    batch_go_privacy,
    conversation_tombstones as intent,
    go_conversation_purge as notices,
    legal_holds,
)
from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from tests.unit.test_conversations_v3_transactions import AT, R, strict  # noqa: F401

UID = 'synthetic'
CARDS = R[:-1]
TOMBS = ('users', UID, 'deleted_conversations')


def visible(cid, *recordings):
    return {
        'id': cid,
        'v3_derived': True,
        'v3_recording_ids': list(recordings),
        'started_at': AT,
        'finished_at': AT + timedelta(minutes=1),
    }


def recording(rid, *cards):
    return {
        'id': rid,
        'recording': True,
        'status': 'completed',
        'claims': [{'conversation_id': cid, 'start': AT, 'end': AT + timedelta(minutes=1)} for cid in cards],
    }


def release(db, card, *, cascade=True):
    db.rows.setdefault((*TOMBS, card['id']), intent._tombstone_payload(card['id'], card, cascade=cascade))
    store.release_claims(UID, card, firestore_client=db)


def queued(db):
    return sorted(row['conversation_id'] for row in db.rows.values() if 'go_source_due_at' in row)


def test_processing_can_finish_after_delete_before_cleanup(strict, monkeypatch):
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', True)
    card = visible('card', 'r', 'other')
    strict.rows[R] = {**recording('r', 'card'), 'status': 'in_progress', 'v3_pending': True}
    strict.rows[(*CARDS, 'other')] = recording('other', 'card')
    release(strict, card)
    release(strict, card)
    assert not store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert store.claim_audio_purge(UID, 'other', firestore_client=strict)
    assert queued(strict) == ['other']
    strict.rows[R]['status'] = 'completed'
    source = {**strict.rows[R], '_v3_revision': 1}
    token = leases.acquire(UID, 'builder', firestore_client=strict)
    store.commit_projection(UID, token, {'r': source}, {}, [], [], firestore_client=strict)
    strict.rows[R]['claims'] = recording('r', 'new')['claims']
    assert not store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert queued(strict) == ['other']
    release(strict, visible('new', 'r'))
    assert strict.rows[R]['v3_go_source_release'] == 'new'
    assert store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert queued(strict) == ['other', 'r']
    assert strict.rows[(*TOMBS, 'r')]['v3_source_notice'] is True


def test_shared_source_only_after_survivor_is_deleted(strict, monkeypatch):
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', True)
    strict.rows[R] = recording('r', 'a', 'b')
    release(strict, visible('a', 'r'))
    assert not store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert queued(strict) == [] and 'v3_go_source_release' not in strict.rows[R]
    b, joined = visible('b', 'r'), visible('joined', 'r')
    strict.rows[(*CARDS, 'b')] = b.copy()
    strict.rows[(*CARDS, 'joined')] = joined
    store.transfer_claims(UID, [b], joined, firestore_client=strict)
    release(strict, b)
    assert strict.rows[R]['claims'] == recording('r', 'joined')['claims']
    assert not store.claim_audio_purge(UID, 'r', firestore_client=strict)
    release(strict, joined)
    assert store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert queued(strict) == ['r']


@pytest.mark.parametrize('case', ['off', 'old', 'noncascade', 'stale', 'donor'])
def test_no_unrelated_source_notice(case, strict, monkeypatch):
    card = visible('card', 'r')
    if case == 'old':
        strict.rows[(*TOMBS, 'card')] = {'conversation_id': 'card'}
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', case != 'off')
    strict.rows[R] = recording('r', 'card')
    if case == 'stale':
        strict.rows[R]['claims'] = []
    if case == 'donor':
        strict.rows[R]['v3_backfill_run'] = 'backfill'
    release(strict, card, cascade=case != 'noncascade')
    store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert queued(strict) == [] and 'v3_go_source_release' not in strict.rows[R]


def test_retry_failed_notice_and_require_workerd_ack(strict, monkeypatch):
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', True)
    strict.rows[R] = {**recording('r', 'card'), 'sync_batch_session_id': 'go'}
    release(strict, visible('card', 'r'))
    with monkeypatch.context() as scoped:
        scoped.setattr(notices, 'arm_source', Mock(side_effect=RuntimeError('unavailable')))
        with pytest.raises(RuntimeError):
            store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert strict.rows[R]['v3_audio_purge_pending'] and not queued(strict)
    assert store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert not any('go_notice_due_at' in row for row in strict.rows.values())
    [row] = [r for r in strict.rows.values() if 'go_source_due_at' in r]
    db = Mock()
    ref = Mock()
    snapshot = SimpleNamespace(reference=ref, update_time=42, to_dict=lambda: row)
    db.collection.return_value.where.return_value.order_by.return_value.limit.return_value.stream.return_value = [
        snapshot
    ]
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(notices, 'workerd_url', lambda: 'fixture')
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', Mock())
    monkeypatch.setattr(batch_go_privacy, '_target', lambda: ('fixture', 'audience'))
    send = Mock(side_effect=[RuntimeError('lost response'), None])
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    assert notices.reconcile(sources=True) == 0
    ref.delete.assert_not_called()
    assert set(ref.update.call_args.args[0]) == {'go_source_due_at'}
    assert notices.reconcile(sources=True) == 1
    ref.delete.assert_called_once()
    assert all(
        c.args == (('fixture/v3-source-delete', 'audience'), {'uid': UID, 'conversation_id': 'r'})
        for c in send.call_args_list
    )


@pytest.mark.parametrize('field', ['sync_merged_into', 'v3_claims_transferred_to'])
def test_redirect_detected_at_claim_never_falls_back_to_legacy(strict, monkeypatch, field):
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', True)
    strict.rows[R] = {**recording('r', 'original'), 'sync_batch_session_id': 'go'}
    release(strict, visible('original', 'r'))
    strict.rows[R][field] = 'successor'
    assert not store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert not any('go_notice_due_at' in r or 'go_source_due_at' in r for r in strict.rows.values())
    assert not strict.rows[R].get('deleted')


@pytest.mark.parametrize('marker', [None, {}, {'v3_source_notice': True, 'v3_source_card': 'other'}])
def test_new_card_never_adopts_earlier_source_delete(strict, monkeypatch, marker):
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', True)
    strict.rows[R] = {**recording('r', 'new'), 'sync_batch_session_id': 'go'}
    release(strict, visible('new', 'r'))
    # Independent deletion between claim release and source closure.
    strict.rows[R]['deleted'] = True
    if marker is not None:
        strict.rows[(*TOMBS, 'r')] = {'conversation_id': 'r', 'deleted_at': AT, **marker}
    prior = strict.rows.get((*TOMBS, 'r'))
    for _ in range(2):
        assert not store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert strict.rows.get((*TOMBS, 'r')) == prior
    assert strict.rows[R]['v3_audio_purge_pending']
    assert not any('go_notice_due_at' in r or 'go_source_due_at' in r for r in strict.rows.values())


def test_pending_source_before_activation_never_retrofits_notice(strict, monkeypatch):
    strict.rows[R] = recording('r', 'card')
    card = visible('card', 'r')
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', False)
    release(strict, card)
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', True)
    release(strict, card)
    assert store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert not queued(strict)
    assert 'v3_source_notice' not in strict.rows[(*TOMBS, 'r')]


def test_existing_source_delete_is_not_marked_or_upgraded_by_new_card(strict, monkeypatch):
    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', True)
    strict.rows[R] = recording('r', 'new')
    strict.rows[(*TOMBS, 'r')] = {'conversation_id': 'r', 'deleted_at': AT}
    release(strict, visible('new', 'r'))
    assert 'v3_go_source_release' not in strict.rows[R]
    assert store.claim_audio_purge(UID, 'r', firestore_client=strict)
    assert not queued(strict)
    assert strict.rows[(*TOMBS, 'r')] == {'conversation_id': 'r', 'deleted_at': AT}


def test_mixed_receipt_retries_keep_source_and_card_hidden(strict, monkeypatch):
    from fastapi import HTTPException
    from routers import conversations

    monkeypatch.setattr(intent, 'V3_SOURCE_CASCADE', True)
    strict.rows[R] = recording('r', 'card')
    release(strict, visible('card', 'r'))
    assert store.claim_audio_purge(UID, 'r', firestore_client=strict)
    monkeypatch.setattr(conversations.conversations_db, 'get_conversation', lambda *args, **kwargs: strict.rows[R])
    [notice] = [row for row in strict.rows.values() if 'go_source_due_at' in row]
    client, reference = Mock(), Mock()
    snapshot = SimpleNamespace(reference=reference, update_time=7, to_dict=lambda: notice)
    client.collection.return_value.where.return_value.order_by.return_value.limit.return_value.stream.return_value = [
        snapshot
    ]
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(notices, 'workerd_url', lambda: 'fixture')
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', Mock())
    monkeypatch.setattr(batch_go_privacy, 'push_conversation_deletion', Mock(return_value=False))
    for attempt in (1, 2):
        assert notices.reconcile(sources=True) == 0
        assert reference.update.call_count == attempt
        assert 'go_source_due_at' in reference.update.call_args.args[0]
        reference.delete.assert_not_called()
        with pytest.raises(HTTPException) as denied:
            conversations._get_valid_conversation_by_id(UID, 'r', allow_recording=True)
        assert denied.value.status_code == 404
        assert strict.rows[(*TOMBS, 'card')]['v3_source_cascade'] is True
        assert strict.rows[(*TOMBS, 'r')]['v3_source_notice'] is True
