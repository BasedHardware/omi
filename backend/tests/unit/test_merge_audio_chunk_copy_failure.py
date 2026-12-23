"""A failed audio-chunk copy during merge must abort, not silently drop a source's audio.

perform_merge_async copies every source conversation's audio chunks to the merged conversation
(_copy_audio_chunks_for_merge), then in step 9 unconditionally deletes every source's original
chunks. The copy helper used to wrap each conversation's copy in a try/except that only logged the
error. Because `has_chunks` could already be True from an earlier source that copied fine, a later
source whose copy threw (a transient GCS error, no adversarial input) left the helper returning a
normal non-empty result. The merge then completed and deleted that source's original audio, which
was never copied anywhere: the user's raw recording is destroyed with a merge-completed
notification and only a log line as the record.

The fix lets the failure propagate so perform_merge_async aborts into _handle_merge_failure before
any source is deleted. These tests assert the propagation happens even after an earlier source
copied successfully, which is the case the swallowing except masked.
"""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from unittest.mock import MagicMock

import pytest

import utils.conversations.merge_conversations as merge


class _FakeBucket:
    """copy_blob raises when the source path belongs to a conversation in fail_for."""

    def __init__(self, fail_for=(), existing=()):
        self._fail_for = set(fail_for)
        self._existing = list(existing)

    def blob(self, path):
        b = MagicMock()
        b.path = path
        return b

    def copy_blob(self, source_blob, _bucket, _new_path, **kwargs):
        for conv_id in self._fail_for:
            if f'/{conv_id}/' in getattr(source_blob, 'path', ''):
                raise Exception(f"simulated transient GCS copy error for {conv_id}")

    def list_blobs(self, prefix, **kwargs):
        # skip_existing lists the destination prefix once per merge.
        return iter(self._existing)


def _install(monkeypatch, *, chunks_by_conv, bucket, list_raises_for=()):
    storage_client = MagicMock()
    storage_client.bucket.return_value = bucket
    monkeypatch.setattr(merge, "_get_storage_client", lambda: storage_client)

    def _list_audio_chunks(uid, conv_id, **kwargs):
        # Source deletion follows the copy: only a complete listing may drive it.
        assert kwargs.get('require_archive') is True
        assert set(kwargs) <= {'require_archive', 'source_identity'}
        if conv_id in list_raises_for:
            raise Exception(f"simulated transient GCS listing error for {conv_id}")
        return chunks_by_conv.get(conv_id, [])

    monkeypatch.setattr(merge, "list_audio_chunks", _list_audio_chunks)
    monkeypatch.setattr(
        merge.conversations_db,
        "create_audio_files_from_chunks",
        lambda uid, new_id: ["audio-file-record"],
    )


_CONVS = [{'id': 'conv_a'}, {'id': 'conv_b'}]
_CHUNKS = {
    'conv_a': [{'path': 'chunks/u1/conv_a/100.bin'}],
    'conv_b': [{'path': 'chunks/u1/conv_b/200.bin'}],
}


def test_later_conversation_list_failure_propagates(monkeypatch):
    # conv_a lists+copies fine (has_chunks becomes True), conv_b's listing throws.
    _install(monkeypatch, chunks_by_conv=_CHUNKS, bucket=_FakeBucket(), list_raises_for={'conv_b'})

    with pytest.raises(Exception):
        merge._copy_audio_chunks_for_merge('u1', _CONVS, 'merged_1')


def test_later_conversation_copy_failure_propagates(monkeypatch):
    # conv_a copies fine, conv_b's copy_blob throws.
    _install(monkeypatch, chunks_by_conv=_CHUNKS, bucket=_FakeBucket(fail_for={'conv_b'}))

    with pytest.raises(Exception):
        merge._copy_audio_chunks_for_merge('u1', _CONVS, 'merged_1')


def test_all_conversations_copy_successfully_returns_audio_files(monkeypatch):
    # No failure anywhere: the helper still returns the created audio-file records unchanged.
    _install(monkeypatch, chunks_by_conv=_CHUNKS, bucket=_FakeBucket())

    result = merge._copy_audio_chunks_for_merge('u1', _CONVS, 'merged_1')

    assert result == ["audio-file-record"]


def test_no_chunks_anywhere_returns_empty(monkeypatch):
    # A source with genuinely no chunks is not a failure and must not abort the merge.
    _install(monkeypatch, chunks_by_conv={}, bucket=_FakeBucket())

    assert merge._copy_audio_chunks_for_merge('u1', _CONVS, 'merged_1') == []


def test_merge_propagates_custom_stt_marker_from_any_source(monkeypatch):
    """Regression for #7690: a merged conversation must carry `uses_custom_stt=True`
    when ANY source was custom-STT, so the merged row keeps accurate custom-STT
    provenance. A custom-STT source must not shed the marker by merging with a
    normal-STT one (default False would misreport the merged row)."""
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    sources = [
        {
            'id': 'conv_custom',
            'created_at': now - timedelta(minutes=2),
            'started_at': now - timedelta(minutes=2),
            'finished_at': now - timedelta(minutes=1),
            'language': 'en',
            'source': 'omi',
            'transcript_segments': [],
            'uses_custom_stt': True,
        },
        {
            'id': 'conv_normal',
            'created_at': now - timedelta(minutes=1),
            'started_at': now - timedelta(minutes=1),
            'finished_at': now,
            'language': 'en',
            'source': 'omi',
            'transcript_segments': [],
            'uses_custom_stt': False,
        },
    ]
    monkeypatch.setattr(
        merge.conversations_db,
        'get_conversation',
        lambda _uid, conv_id: next(c for c in sources if c['id'] == conv_id),
    )
    _install(monkeypatch, chunks_by_conv={}, bucket=_FakeBucket())
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *_a, **_k: [])
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *_a, **_k: None)
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda *_a, **_k: None)
    # send_merge_completed_message is imported inside perform_merge_async, so
    # patch it at its source module.
    import utils.notifications as notifications

    monkeypatch.setattr(notifications, 'send_merge_completed_message', lambda *_a, **_k: None)

    created = {}

    def _capture_creation(uid, data):
        created['uid'] = uid
        created['data'] = data

    monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', _capture_creation)

    merge.perform_merge_async('u1', ['conv_custom', 'conv_normal'], reprocess=False)

    assert (
        created['data']['uses_custom_stt'] is True
    ), f"merged conversation lost the custom-STT marker: {created['data'].get('uses_custom_stt')}"


def test_perform_merge_copies_skip_existing(monkeypatch):
    """GCS-6: the merge path copies idempotently.

    An unconditional re-copy (merge retries, re-processing campaigns) creates
    one superseded generation per destination object per run; the bridge copy
    skips a destination already holding the same bytes and preconditions
    concurrent writers, so the merge path must pass skip_existing=True.
    """
    captured = {}

    def _capture_copy(uid, convs, new_id, **kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', _capture_copy)

    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    sources = [
        {
            'id': 'conv_a',
            'created_at': now,
            'started_at': now,
            'finished_at': now,
            'language': 'en',
            'source': 'omi',
            'transcript_segments': [],
        },
        {
            'id': 'conv_b',
            'created_at': now,
            'started_at': now,
            'finished_at': now,
            'language': 'en',
            'source': 'omi',
            'transcript_segments': [],
        },
    ]
    monkeypatch.setattr(
        merge.conversations_db,
        'get_conversation',
        lambda _uid, conv_id: next(c for c in sources if c['id'] == conv_id),
    )
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *_a, **_k: [])
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *_a, **_k: None)
    monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', lambda uid, data: None)
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda *_a, **_k: None)

    import utils.notifications as notifications

    monkeypatch.setattr(notifications, 'send_merge_completed_message', lambda *_a, **_k: None)

    merge.perform_merge_async('u1', ['conv_a', 'conv_b'], reprocess=False)

    assert captured.get('skip_existing') is True, 'the merge copy must be idempotent'
    assert captured.get('require_uploaded') is True, 'a merge that deletes its sources must wait for their audio'


@pytest.mark.parametrize('case', ['arrived_after_copy', 'still_uploading'])
def test_merge_keeps_every_source_when_audio_is_missing_from_the_copy(monkeypatch, case):
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    base = {'created_at': now, 'started_at': now, 'finished_at': now, 'source': 'omi', 'transcript_segments': []}
    paths = {'conv_a': {'first'}, 'conv_b': set()}
    deleted = []

    def copy(*_a, **_k):
        if case == 'still_uploading':
            raise merge.UploadPending('reserved regional audio may still be uploading')
        paths['conv_a'] = {'first', 'late'}
        return []

    monkeypatch.setattr(merge.conversations_db, 'get_conversation', lambda _uid, cid: {'id': cid, **base})
    monkeypatch.setattr(merge, 'regional_pack_paths', lambda _uid, cid: set(paths[cid]))
    monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', copy)
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *_a, **_k: [])
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *_a, **_k: None)
    monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', lambda *_a: None)
    monkeypatch.setattr(merge.lifecycle_service.merge_jobs, 'checkpoint', lambda *_a: None)
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda *a, **_k: deleted.append(a))

    def perform():
        return merge.perform_merge_async('u1', ['conv_a', 'conv_b'], reprocess=False, merge_job_id='merge-1')

    if case == 'still_uploading':
        with pytest.raises(merge.UploadPending):  # The job queues itself again.
            perform()
    else:
        assert perform() is False  # Recovery removes the target and releases the sources.
    assert deleted == []


def _raise_create_audio_files(uid, new_id):
    raise Exception("simulated AudioFile record creation failure")


def test_strict_audio_file_record_failure_propagates(monkeypatch):
    # Chunks copied, but building the merged AudioFile records fails: strict must raise.
    _install(monkeypatch, chunks_by_conv=_CHUNKS, bucket=_FakeBucket())
    monkeypatch.setattr(merge.conversations_db, "create_audio_files_from_chunks", _raise_create_audio_files)

    with pytest.raises(Exception, match="AudioFile record creation"):
        merge._copy_audio_chunks_for_merge('u1', _CONVS, 'merged_1', strict=True, skip_existing=True)


def test_merge_aborts_before_deleting_sources_when_audio_file_records_fail(monkeypatch):
    """T2-BE2-05: a create_audio_files_from_chunks failure must not save the merged
    conversation with audio_files=[] and then delete every source's audio in step 9.
    The merge aborts into _handle_merge_failure before any source is touched."""
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    sources = [
        {
            'id': cid,
            'created_at': now,
            'started_at': now,
            'finished_at': now,
            'language': 'en',
            'source': 'omi',
            'transcript_segments': [],
        }
        for cid in ('conv_a', 'conv_b')
    ]
    monkeypatch.setattr(
        merge.conversations_db,
        'get_conversation',
        lambda _uid, conv_id: next(c for c in sources if c['id'] == conv_id),
    )
    _install(monkeypatch, chunks_by_conv=_CHUNKS, bucket=_FakeBucket())
    monkeypatch.setattr(merge.conversations_db, "create_audio_files_from_chunks", _raise_create_audio_files)
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *_a, **_k: [])
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *_a, **_k: None)

    created, deleted, failures = [], [], []
    monkeypatch.setattr(
        merge.lifecycle_service, 'create_processing_conversation', lambda uid, data: created.append(data)
    )
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda *a, **_k: deleted.append(a))
    monkeypatch.setattr(merge, '_handle_merge_failure', lambda uid, ids, **kw: failures.append((ids, kw)))

    import utils.notifications as notifications

    monkeypatch.setattr(notifications, 'send_merge_completed_message', lambda *_a, **_k: None)

    merge.perform_merge_async('u1', ['conv_a', 'conv_b'], reprocess=False)

    assert deleted == [], 'source conversations/audio must survive a failed AudioFile record build'
    assert created == [], 'the merged conversation must not be saved with audio_files=[]'
    assert len(failures) == 1
    assert failures[0][0] == ['conv_a', 'conv_b']
    assert failures[0][1].get('failure_phase') == merge.MergeFailurePhase.BEFORE_SOURCE_DELETION


def test_primary_raw_live_digest_is_decoded_not_copied(monkeypatch):
    """PB-01: a primary-bucket raw-live chunk (no `bucket`) is named by its digest. A plain
    copy lands under chunks/{uid}/{new}/{digest}.bin, which audio_chunk_entry cannot parse,
    so the merged conversation has no AudioFile. It must be decoded and re-uploaded instead."""
    import utils.other.storage as storage

    digest = 'a' * 64
    chunk = {
        'path': f'raw-live/u1/conv_a/{digest}.bin',
        'timestamp': 10.0,
        'span': {'start': 10.0, 'samples': 160, 'sample_rate': 16000},
    }
    copied = []

    class _RecordingBucket(_FakeBucket):
        def copy_blob(self, source_blob, _bucket, new_path, **kwargs):
            copied.append(new_path)

    _install(monkeypatch, chunks_by_conv={'conv_a': [chunk]}, bucket=_RecordingBucket())
    monkeypatch.setattr(storage, 'download_audio_chunks_and_merge', lambda *_a, **_k: b'\x00' * 320)
    uploaded = []
    monkeypatch.setattr(storage, 'upload_audio_chunks_batch', lambda items, uid, cid: uploaded.extend(items))

    result = merge._copy_audio_chunks_for_merge('u1', [{'id': 'conv_a'}], 'merged_1')

    assert result == ["audio-file-record"]
    assert len(uploaded) == 1
    assert uploaded[0]['timestamp'] == 10.0
    assert len(uploaded[0]['data']) == 320
    assert f'chunks/u1/merged_1/{digest}.bin' not in copied


def _return_no_audio_files(uid, new_id):
    return []


def test_strict_empty_audio_files_aborts_before_source_delete(monkeypatch):
    """PB-01: copied chunks that produce no AudioFile must abort a strict merge before step 9."""
    from datetime import datetime, timezone

    _install(monkeypatch, chunks_by_conv=_CHUNKS, bucket=_FakeBucket())
    monkeypatch.setattr(merge.conversations_db, "create_audio_files_from_chunks", _return_no_audio_files)
    with pytest.raises(RuntimeError, match="merge copied audio but produced no playable AudioFile"):
        merge._copy_audio_chunks_for_merge('u1', _CONVS, 'merged_1', strict=True, skip_existing=True)

    now = datetime.now(timezone.utc)
    sources = [
        {
            'id': cid,
            'created_at': now,
            'started_at': now,
            'finished_at': now,
            'language': 'en',
            'source': 'omi',
            'transcript_segments': [],
        }
        for cid in ('conv_a', 'conv_b')
    ]
    monkeypatch.setattr(
        merge.conversations_db,
        'get_conversation',
        lambda _uid, conv_id: next(c for c in sources if c['id'] == conv_id),
    )
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *_a, **_k: [])
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *_a, **_k: None)

    created, deleted, failures = [], [], []
    monkeypatch.setattr(
        merge.lifecycle_service, 'create_processing_conversation', lambda uid, data: created.append(data)
    )
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda *a, **_k: deleted.append(a))
    monkeypatch.setattr(merge, '_handle_merge_failure', lambda uid, ids, **kw: failures.append((ids, kw)))

    import utils.notifications as notifications

    monkeypatch.setattr(notifications, 'send_merge_completed_message', lambda *_a, **_k: None)

    merge.perform_merge_async('u1', ['conv_a', 'conv_b'], reprocess=False)

    assert deleted == []
    assert created == []
    assert len(failures) == 1
    assert failures[0][1].get('failure_phase') == merge.MergeFailurePhase.BEFORE_SOURCE_DELETION
