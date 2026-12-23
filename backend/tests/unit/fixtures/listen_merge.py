"""Real merge copy and transaction fences with local storage and no downstream side effects."""

import pytest

from database import conversation_merge_jobs as jobs, go_conversation_purge, raw_live_routes
from database.conversation_merge_policy import UploadPending
from database.record_audio import fence_record_audio_removal
from models.audio_file import AudioFile
from tests.unit.fixtures.single_pcm_world import CountingBlob
from tests.unit.test_audio_durable_outbox import Blob
from tests.unit.test_raw_live_receipt_recovery import CID, UID
from utils import notification_dispatch
from utils.conversations import merge_conversations as merge, merge_conversations_job as coordinator
from utils.other import storage

SOURCES = [CID, 'other']


@pytest.fixture
def attempt(recording, monkeypatch):
    db = recording.db
    monkeypatch.setattr(Blob, 'open', CountingBlob.open, raising=False)
    monkeypatch.setattr(Blob, '_stored', lambda blob: None, raising=False)
    conversations = recording.ref.parent
    monkeypatch.setattr(merge, '_get_storage_client', lambda: recording.private.client)
    monkeypatch.setattr(merge, 'private_cloud_sync_bucket', recording.private.name)
    monkeypatch.setattr(merge, 'firestore_db', db)
    monkeypatch.setattr(
        merge.conversations_db, 'get_conversation', lambda uid, cid: conversations.document(cid).get().to_dict()
    )
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *args: [])
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge, 'canonical_intake_is_fenced', lambda: False)
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *args: None)
    monkeypatch.setattr(
        merge.lifecycle_service,
        'create_processing_conversation',
        lambda uid, row: conversations.document(row['id']).create(row),
    )
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', lambda *args: None)
    monkeypatch.setattr(
        merge.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid: [AudioFile(id='file', uid=uid, conversation_id=cid, chunk_timestamps=[1000], duration=1)],
    )

    def remove(uid, cid, *, merged_into, merge_claim=None, **kwargs):
        # Keep the real audio and document fences without purging any objects.
        assert not fence_record_audio_removal(uid, cid, firestore_client=db, merge_claim=merge_claim)
        source = db.rows[conversations.document(cid).path]
        job = db.rows[(jobs.COLLECTION, source['merge_job_id'])]
        assert (merge_claim is not None) == jobs.enforces_audio(job)
        if merge_claim is None:
            # The baseline Go redirect projection is outside StrictFirestore's field masks.
            # These synthetic sources have no Go binding and their transfer already committed.
            row = db.rows.pop(conversations.document(cid).path)
            assert go_conversation_purge.GO_SESSION_BINDING not in row
            assert row['transcript_corrections_moved_to'] == merged_into
            return
        go_conversation_purge.delete_document(
            db, conversations.document(cid), uid, cid, merged_into, merge_claim=merge_claim
        )

    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', remove)
    # The reused route fixture knows only the first source.
    for name in ('committed_receipts', 'committed_and_pending_routes'):
        lookup = getattr(raw_live_routes, name)
        monkeypatch.setattr(
            raw_live_routes, name, lambda uid, cid, lookup=lookup, **kw: lookup(uid, cid, **kw) if cid == CID else []
        )

    def run(job):
        claimed = jobs.claim(job['job_id'])
        target = job['merge_target_id']
        try:
            result = merge.perform_merge_async(
                UID,
                SOURCES,
                reprocess=False,
                merge_job_id=job['job_id'],
                merge_lease_epoch=claimed['lease_epoch'],
                merge_target_id=target,
                enforce_audio=jobs.enforces_audio(claimed),
            )
        except UploadPending:
            assert all(conversations.document(cid).get().exists for cid in SOURCES)
            assert not conversations.document(target).get().exists
            assert jobs.wait_for_audio(
                job['job_id'], claimed['lease_epoch'], delay=coordinator.AUDIO_WAIT_STEP, limit=coordinator.AUDIO_WAIT
            )
            return 'wait'
        assert result and all(not conversations.document(cid).get().exists for cid in SOURCES)
        assert conversations.document(target).get().to_dict()['audio_files']
        assert storage.list_audio_chunks(UID, target)
        return 'merged'

    return run
