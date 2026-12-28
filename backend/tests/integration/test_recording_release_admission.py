"""Document lifetimes and retry decisions on loopback Firestore."""

import asyncio
import logging
import time
from datetime import timedelta
from unittest.mock import patch

import pytest
from google.cloud import firestore

from database import conversation_tombstones as marks, legal_holds, merged_sources
from database.conversation_headroom import account_deletion_document
from tests.integration.test_recording_release_policy import START, mark
from tests.integration.test_recording_release_queue import (
    _card,
    _row,
    debts,
    jobs,
    release,
    plane,
    route,
    bucket,
    run,
    store,
)  # noqa: F401
from utils.conversations import deleted_upload
from utils.conversations.v3 import service
from utils.other.local_storage import LocalBlob

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    'before,expected',
    [('rec', 'older_recording'), ('second', 'older_source'), ('missing', 'missing_source'), ('recreated', None)],
)
def test_document_lifetime(release, monkeypatch, before, expected, caplog):
    w = release
    # The mark is newer than all three original documents. Recreate selected rows after it.
    start = mark(w, 'card').get().get('recording_release_at')
    monkeypatch.setenv(START, start.isoformat())
    for cid in ('rec', 'source', 'second'):
        ref = _row(w, cid)
        snap = ref.get()
        if cid == before:
            ref.update({'created_at': firestore.SERVER_TIMESTAMP})
            assert ref.get().create_time < start <= ref.get().get('created_at')
        else:
            ref.delete()
            if cid != 'second' or before != 'missing':
                ref.set({**snap.to_dict(), 'created_at': start - timedelta(days=1)})
                assert ref.get().create_time >= start
    with caplog.at_level(logging.INFO, logger=service.logger.name):
        asyncio.run(service._sweep_audio_purges(w.client, jobs._now()))
    if expected:
        assert w.root.get().get('recording_release_outcome') == expected
        assert 'refused=1 cap=1024' in caplog.text
        assert all(blob.exists() for blob in w.audio.values()) and not debts(w)
        assert not store.claim_release(w.uid, 'rec')
    else:
        assert not w.audio['rec'].exists() and set(debts(w)) == {'source', 'second'}


def test_missing_after_claim(release):
    w = release
    claim = store.claim_release(w.uid, 'rec')
    _row(w, 'source').delete()
    with pytest.raises(marks.SourcesUndecided):
        store.check_release(w.uid, 'rec', claim)
    assert run(w, 'source') == 'undecided' and w.audio['source'].exists()


def test_claimed_source_has_no_owner_stamp(release):
    w = release
    # The source projection currently omits card fields. Require explicit suppression even if that changes.
    with patch.object(marks, '_tombstone_payload', wraps=marks._tombstone_payload) as payload:
        assert merged_sources.claim(w.uid, 'gone', ['absent']) == ['absent']
    assert payload.call_args.kwargs['release_mark'] == {}
    assert 'recording_release_at' not in mark(w, 'absent').get().to_dict()


def test_held_upload_inherits_session(release):
    w = release
    _row(w, 'upload').set(dict(_card('upload', 1, 2), external_data={'from_segments_client_session_id': 'session'}))
    mark(w, 'session').set({'deleted_at': jobs._now()})
    with patch.object(deleted_upload, 'assert_account_deletion_permitted', side_effect=legal_holds.LegalHoldActive):
        deleted_upload.remove_deleted_upload(w.uid, 'upload')
    assert 'recording_release_at' not in mark(w, 'upload').get().to_dict()


def test_busy_is_not_older(release):
    w = release
    now = jobs._now()
    w.root.update({'v3_pending': True})
    asyncio.run(service._sweep_audio_purges(w.client, now))
    assert w.root.get().get('recording_checked_from') is None
    w.root.update({'v3_pending': False})
    asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(days=1)))
    assert not w.audio['rec'].exists()


def test_date_changes_during_check(release, monkeypatch):
    w = release

    def change(*args):
        monkeypatch.setenv(START, '2021-01-01T00:00:00Z')
        return 'prior'

    monkeypatch.setattr(service, 'purge_audio', change)
    before = w.root.get().update_time
    asyncio.run(service._sweep_audio_purges(w.client, jobs._now()))
    assert w.root.get().update_time == before


def test_lift_pause_after_prior(release, monkeypatch):
    w = release
    mark(w, 'card').update({'recording_release_at': firestore.DELETE_FIELD})
    now = jobs._now()
    asyncio.run(service._sweep_audio_purges(w.client, now))
    assert w.root.get().get('recording_checked_from')
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(minutes=30)))
    assert not w.audio['rec'].exists()


def test_running_wipe(release):
    w = release
    service.purge_audio(w.uid, 'rec')
    account_deletion_document(w.uid, firestore_client=w.client).set({'uid': w.uid, 'wipe_status': 'running'})
    assert run(w, 'source') == 'undecided' and 'source' in debts(w)


def test_spent_budget_releases_gate(release, monkeypatch):
    w = release

    bounded = []

    def spend(*args, **kwargs):
        budget = service.request_read_budget.get()
        bounded.append(budget.require_bounded_queries)
        budget.mark_exhausted('documents')
        raise service.ListReadBudgetExhausted('documents')

    monkeypatch.setattr(service.storage, 'delete_privacy_conversation_audio', spend)
    asyncio.run(service._sweep_audio_purges(w.client, jobs._now()))
    assert bounded == [True]
    with legal_holds.external_write_fence(w.uid, firestore_client=w.client):
        assert w.root.get().get('v3_audio_purge_pending')


@pytest.mark.parametrize('limit', ['deadline', 'documents'])
def test_budget_ending_during_storage_delete(release, monkeypatch, limit):
    w = release
    monkeypatch.setattr(service.storage, 'uses_real_gcs_bucket', lambda _: True)
    monkeypatch.setattr(LocalBlob, 'metageneration', 1, raising=False)
    delete = LocalBlob.delete

    def last(blob, **_):
        delete(blob)
        budget = service.request_read_budget.get()
        if limit == 'deadline':
            budget._deadline = 0.0
        else:
            budget.charge(budget.remaining_documents)

    monkeypatch.setattr(LocalBlob, 'delete', last)
    asyncio.run(service._sweep_audio_purges(w.client, jobs._now()))
    assert not w.audio['rec'].exists() and w.root.get().get('v3_audio_purge_pending')
    with legal_holds.external_write_fence(w.uid, firestore_client=w.client):
        pass


def test_folded_card_uses_survivor(release):
    w = release
    _row(w, 'old').set(dict(_card('old', 1, 2), deleted=True, sync_merged_into='card', v3_recording_ids=['rec']))
    service.purge_audio(w.uid, 'rec')
    assert not w.audio['rec'].exists()


def test_completed_wipe_allows_later_pass(release):
    w = release
    service.purge_audio(w.uid, 'rec')
    account_deletion_document(w.uid, firestore_client=w.client).set({'uid': w.uid, 'wipe_status': 'completed'})
    w.root.delete()
    mark(w, 'rec').delete()
    later = next(
        doc.reference
        for doc in w.client.collection(jobs.SESSION_AUDIO_COLLECTION).stream()
        if doc.get('conversation_ids') == ['rec']
    )
    later.update({'release_generation': 3, 'armed_at': jobs._now() - timedelta(days=2)})
    erased = []
    store.session_audio_purge_jobs.run(later.id, 3, erase=lambda uid, ids: erased.extend(ids))
    assert erased == ['rec'] and not later.get().exists


def test_inclusive_start(release, monkeypatch):
    w = release
    monkeypatch.setenv(START, w.root.get().create_time.isoformat())
    service.purge_audio(w.uid, 'rec')
    assert not w.audio['rec'].exists()


def test_moving_start_does_not_switch_claimed_work(release, monkeypatch):
    w = release
    assert store.claim_release(w.uid, 'rec')
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    monkeypatch.setenv(START, (jobs._now() + timedelta(days=1)).isoformat())
    assert service.purge_audio(w.uid, 'rec') == 'older_recording'
    assert all(blob.exists() for blob in w.audio.values())
    assert set(debts(w)) == {'source', 'second'}


def test_cleared_later_pass_skips_ownership(release, monkeypatch):
    w = release
    monkeypatch.delenv(START)
    with patch.object(store, 'check_recording_ownership', side_effect=AssertionError):
        assert store.check_later_release(w.client, w.client.transaction(), w.uid, 'rec', 'rec') is None


def test_new_document_still_needs_new_cut(release):
    w = release
    mark(w, 'card').update({'recording_release_at': service.recording_release_from() - timedelta(days=1)})
    assert service.purge_audio(w.uid, 'rec') == 'prior'
    assert not debts(w) and w.audio['rec'].exists()


def test_present_source_with_another_owner(release):
    w = release
    service.purge_audio(w.uid, 'rec')
    mark(w, 'source').set({'recording_source': 'other'})
    assert run(w, 'source') == 'undecided'
    assert w.audio['source'].exists() and 'source' in debts(w)


def test_changed_source_list_with_new_documents(release):
    w = release
    claim = store.claim_release(w.uid, 'rec')
    _row(w, 'new').set({'recording': True, 'deleted': True})
    w.root.update({'sync_merged_from': ['new']})
    with pytest.raises(marks.SourcesUndecided):
        store.check_release(w.uid, 'rec', claim, finish=True)
    assert w.root.get().get('v3_audio_purge_pending')


def test_missing_source_retried_while_paused(release, monkeypatch):
    w = release
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    source = _row(w, 'source')
    contents = source.get().to_dict()
    source.delete()
    now = jobs._now()
    asyncio.run(service._sweep_audio_purges(w.client, now))
    assert w.root.get().get('recording_release_outcome') == 'missing_source'
    assert w.audio['rec'].exists() and not debts(w)
    source.set(contents)
    asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(hours=23)))
    assert w.audio['rec'].exists() and not debts(w)
    asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(days=1)))
    assert not w.audio['rec'].exists() and set(debts(w)) == {'source', 'second'}


@pytest.mark.parametrize('status', ['running', 'pending_deletion', 'pending'])
def test_later_pass_requires_completed_wipe(release, status):
    w = release
    service.purge_audio(w.uid, 'rec')
    account_deletion_document(w.uid, firestore_client=w.client).set({'uid': w.uid, 'wipe_status': status})
    w.root.delete()
    mark(w, 'rec').delete()
    later = next(
        doc.reference
        for doc in w.client.collection(jobs.SESSION_AUDIO_COLLECTION).stream()
        if doc.get('conversation_ids') == ['rec']
    )
    later.update({'release_generation': 3, 'armed_at': jobs._now() - timedelta(days=2)})
    assert store.session_audio_purge_jobs.run(later.id, 3, erase=pytest.fail) == 'kept'
    assert later.get().get('waiting_ids') == ['rec']


def test_fold_chain_uses_final_card(release):
    w = release
    _row(w, 'first').set(dict(_card('first', 1, 2), deleted=True, sync_merged_into='middle', v3_recording_ids=['rec']))
    _row(w, 'middle').set({'deleted': True, 'sync_merged_into': 'card'})
    service.purge_audio(w.uid, 'rec')
    assert not w.audio['rec'].exists() and set(debts(w)) == {'source', 'second'}


def test_undecided_count_includes_daily_wait(release, caplog):
    w = release
    now = jobs._now()
    mark(w, 'rec').set({'deleted_at': now})
    with caplog.at_level(logging.INFO, logger=service.logger.name):
        for elapsed in (0, 1, 24):
            asyncio.run(service._sweep_audio_purges(w.client, now + timedelta(hours=elapsed)))
    assert caplog.messages.count('event=v3_audio_purge refused=0 cap=1024 undecided=1') == 3
    assert w.root.get().get('recording_release_outcome') == 'undecided'


def test_starting_storage_delete_still_consumes_allowance(release):
    w = release
    budget = service.ListReadBudget(deadline_monotonic=time.monotonic() + 30, max_documents=1, strict_documents=True)
    with legal_holds.destructive_operation_gate(
        w.uid, kind=legal_holds.AUDIO_GATE_KIND, firestore_client=w.client, recoverable_audio=True
    ) as token:
        reset = service.request_read_budget.set(budget)
        try:
            with pytest.raises(service.ListReadBudgetExhausted):
                legal_holds.mark_remote_erasure(
                    w.uid, kind=legal_holds.AUDIO_GATE_KIND, token=token, inflight=True, firestore_client=w.client
                )
            assert budget.remaining_documents == 0
        finally:
            service.request_read_budget.reset(reset)
