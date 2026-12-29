"""Live late-speech recovery against a real Firestore transaction, on loopback only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
import os
from unittest.mock import Mock
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

pytestmark = pytest.mark.integration


@pytest.fixture
def store(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires a loopback Firestore emulator')
    from testing.hermetic_network import block_outbound_network

    with block_outbound_network():
        import google.auth

        monkeypatch.setenv('PROVIDER_MODE', 'offline')
        monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
        monkeypatch.setenv('DEMAND_PROCESSING_ENABLED', 'false')
        project = 'demo-tail-' + uuid4().hex[:12]
        monkeypatch.setattr(google.auth, 'default', lambda **kw: (AnonymousCredentials(), project))
        client = firestore.Client(project=project, credentials=AnonymousCredentials())
        from database import conversations as db
        from utils.enrichment import outbox, tail_repair

        monkeypatch.setattr(db, 'db', client)
        monkeypatch.setattr(db, 'invalidate_people_stats_cache', Mock())
        monkeypatch.setattr(db, '_sync_conversation_search_index', Mock())
        monkeypatch.setattr(outbox.users_db, 'first_week_stamp_for', lambda *_: None)
        monkeypatch.setattr(outbox, 'get_firestore_client', lambda: client)
        monkeypatch.setattr(outbox, 'dispatch_binding', lambda **kw: None)
        monkeypatch.setattr(tail_repair, 'get_firestore_client', lambda: client)
        tail_repair.SCAN.reset()
        yield client
        client.close()


@pytest.mark.parametrize('concurrent', [False, True])
def test_partial_stage_rollback_then_one_repair_and_one_paid_start(store, monkeypatch, concurrent):
    from database import conversations as db
    from database.outbox import Outcome
    from database.outbox_firestore import FirestoreEnrichmentOutbox
    from routers.listen import transcripts
    from utils.enrichment import outbox, tail_repair
    from utils.enrichment.consumer import EnrichmentConsumer

    uid, cid = 'synthetic', 'live'
    now = datetime.now(timezone.utc)
    source = store.document(f'users/{uid}/conversations/{cid}')
    store.document(f'users/{uid}').set({'id': uid, 'created_at': now})
    source.set(
        db.encode_conversation_for_write(
            uid,
            dict(
                id=cid,
                status='completed',
                started_at=now,
                created_at=now,
                finished_at=now,
                source='omi',
                transcript_segments=[],
                structured={'overview': 'Earlier notes'},
                data_protection_level='standard',
            ),
        )
    )
    key = outbox.key(uid, cid)
    rows = store.collection(outbox.COLLECTION)
    obligation = rows.document(key)
    marker = tail_repair.marker(store, uid, cid)
    real_enqueue = FirestoreEnrichmentOutbox.enqueue

    def fail_after_staging(*args, **kwargs):
        real_enqueue(*args, **kwargs)
        raise TimeoutError()

    with monkeypatch.context() as patch:
        patch.setattr(FirestoreEnrichmentOutbox, 'enqueue', fail_after_staging)
        for i in [1, 1, 2, 2]:
            segment = dict(
                id=str(i), text=f'Speech {i}.', start=i, end=i + 1, speaker='SPEAKER_00', speaker_id=0, is_user=True
            )
            assert db.update_conversation_segments(
                uid,
                cid,
                [],
                live_segments=[segment],
                firestore_client=store,
                stage_tail_rewrite=partial(transcripts._stage_tail_rewrite, uid, cid),
            )
        assert marker.get().exists and not obligation.get().exists
        assert list(rows.where('due_at', '<=', now.timestamp() + 3600).stream()) == []
        raw = source.get().to_dict()
        assert raw['sync_content_revision'] == 2
        segments = db._decode_transcript_segments_strict(uid, raw['transcript_segments'], True)
        text = ' '.join(s['text'] for s in segments)
        assert text.count('Speech 1.') == text.count('Speech 2.') == 1
        at = now.timestamp() + 300
        tail_repair.sweep(now=at)
        assert marker.get().exists and not obligation.get().exists
    at += 120
    wakes = []
    worker = FirestoreEnrichmentOutbox(store, create_wake=lambda *args: wakes.append(args))
    monkeypatch.setattr(tail_repair, 'FirestoreEnrichmentOutbox', lambda _: worker)
    if concurrent:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda _: tail_repair.repair(store, marker, at), range(3)))
    else:
        # Two full pages of permanent failures must not hide the last valid marker.
        batch = store.batch()
        for i in range(40):
            batch.set(rows.document(f'tail-bad-{i}'), {'uid': uid, 'conversation_id': cid, tail_repair.RETRY_AT: i})
        batch.commit()
        tail_repair.sweep(now=at)
        assert marker.get().exists
        tail_repair.SCAN.reset()  # A different pod handles the next pass.
        tail_repair.sweep(now=at + 120)
    assert not marker.get().exists and len(wakes) == 1
    assert obligation.get().get('version') == 1
    paid = []

    def summarize(*args):
        paid.append(True)
        result = dict(
            id=cid,
            status='completed',
            transcript_segments=segments,
            sync_content_revision=2,
            structured={'overview': 'Current notes'},
        )
        assert db.persist_processing_result_with_lifecycle(uid, result)
        return result

    consumer = EnrichmentConsumer(worker, process=summarize)
    token = obligation.get().get('task_token')
    assert consumer.run_push(key, token, now=at).outcome == Outcome.DONE
    assert consumer.run_push(key, token, now=at + 1).outcome == Outcome.STALE
    assert tail_repair.repair(store, marker, at + 2)
    assert len(paid) == len(wakes) == 1
    assert source.get().get('structured.overview') == 'Current notes'
