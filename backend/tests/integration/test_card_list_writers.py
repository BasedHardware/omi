"""Loopback proofs for publication races, full cards and retaining review across writers."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import _client, card_list_review, conversations, merged_sources
from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones, conversations_v3 as store
from tests.integration import test_card_delete_atomic_firestore as atomic
from tests.integration.test_conversations_v3_unchanged_writes_firestore import projection_pass, projection_rows
from tests.integration.test_integration_deleted_pieces_emulator import _row
from tests.integration.test_list_projection_firestore import page as page, seed

FIELD = 'v3_list_review'


@pytest.mark.parametrize('first', ['publication', 'delete'])
def test_concurrent_projection(page, first, monkeypatch):
    user, _ = page
    seed(user, 0, 2, 10)
    client = _client.get_firestore_client()
    row = {**projection_rows(1)[0], 'v3_recording_ids': ['source']}
    target = user.collection('conversations').document(row['id'])
    ready, committed = Event(), Event()
    lookup, snapshots = getattr(card_list_review, '_listings'), getattr(store, '_projection_snapshots')

    def pause():
        if not ready.is_set():
            ready.set()
            assert committed.wait(35)

    def scan(*args):
        hits = list(lookup(*args))
        if first == 'publication':
            pause()
        return hits

    def publishing(*args, **kwargs):
        if first == 'delete':
            pause()
        return snapshots(*args, **kwargs)

    def publish():
        try:
            projection_pass((client, user), [row], [], ['source'])
        except store.Conflict as error:
            assert first == 'delete' and 'source_changed' in str(error)
            projection_pass((client, user), [row], [], ['source'])

    def delete():
        tombstones.accept_deletion(user.id, 'other')

    monkeypatch.setattr(card_list_review, '_listings', scan)
    monkeypatch.setattr(store, '_projection_snapshots', publishing)
    monkeypatch.setattr(tombstones, 'DELETE_RETRY_SECONDS', 60)
    winner, other = (publish, delete) if first == 'publication' else (delete, publish)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(other)
        try:
            assert ready.wait(15)
            winner()
        finally:
            committed.set()
        pending.result(timeout=45)
    assert target.get().get(FIELD)


def test_purge_waits_for_card_capacity(page, monkeypatch):
    user, _ = page
    seed(user, 0, 2, 10)
    client = _client.get_firestore_client()
    rows = user.collection('conversations')
    small = rows.document('small')
    small.set({**rows.document('card').get().to_dict(), 'id': 'small'})
    card = getattr(atomic, '_fill')(monkeypatch, SimpleNamespace(client=client, uid=user.id), 'card')
    tombstones.record_deletion(user.id, 'other')
    assert rows.document('source').get().get('deleted_spans')
    job = jobs.job_ref(client, user.id, 'other')
    assert job.get().exists
    monkeypatch.setattr('database.batch_pipeline_conversation_purge.purge_conversation', MagicMock())
    monkeypatch.setattr('database.batch_go_privacy.push_conversation_deletion', MagicMock(return_value=True))
    jobs.run_job(job.id, 0, firestore_client=client)
    assert job.get().get('last_outcome') == 'failed'
    assert small.get().get(FIELD)
    assert job.get().get('review_cards') == ['card']
    assert job.get().get('review_sources') == []
    card.update({'transcript': ''})
    assert jobs.run_job(job.id, 0, firestore_client=client) == 'purged'
    assert not job.get().exists and card.get().get(FIELD)


@pytest.mark.parametrize('write', ['notes', 'upsert', 'link'])
def test_publish_keeps_review(page, monkeypatch, write):
    user, _ = page
    ref = user.collection('conversations').document('published')
    row = _row(ref.id, 0)
    row.pop('transcript_segments_compressed')
    row.update(transcript_segments=[], source='external_integration')
    ref.set({**row, FIELD: write != 'link'})
    if write == 'link':
        row.update(v3_recording_ids=['unobserved'])
    monkeypatch.setattr(conversations, '_sync_conversation_search_index', MagicMock())
    monkeypatch.setattr(conversations, 'stop_quiet_check_for_conversation', MagicMock())
    monkeypatch.setattr(conversations.summary_delivery, 'emit_result', MagicMock())
    if write == 'notes':
        assert conversations.persist_processing_result_with_lifecycle(user.id, row)
    else:
        conversations.upsert_conversation_with_lifecycle(user.id, row)
    assert ref.get().get(FIELD) is True


def test_erased_merge_donor_marks_its_neighbour(page):
    user, _ = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    rows.document('other').update({'sync_merged_into': 'survivor', 'deleted': True})
    assert merged_sources.claim(user.id, 'survivor', ['other']) == ['other']
    assert rows.document('card').get().get(FIELD) is True
