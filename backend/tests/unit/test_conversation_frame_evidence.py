import os
import subprocess
import sys
from types import ModuleType

import pytest

from services import conversation_frame_evidence


def test_conversation_frame_evidence_keeps_merge_off_import_graph():
    # A fresh interpreter: in a shared pytest process an earlier test file may have loaded merge.
    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    code = (
        "import sys, services.conversation_frame_evidence; "
        "print('utils.conversations.merge_conversations' in sys.modules)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=backend, capture_output=True, text=True, timeout=120, check=True
    )
    assert out.stdout.strip().splitlines()[-1] == "False"


def test_conversation_frame_read_requires_owner_conversation_and_photo(monkeypatch):
    monkeypatch.setattr(conversation_frame_evidence.conversations_db, "get_conversation", lambda uid, cid: {"id": cid})
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        "get_conversation_photos",
        lambda uid, cid: [{"id": "photo-1", "storage_id": "permanent/uid/frame", "content_type": "image/webp"}],
    )
    reads = []
    monkeypatch.setattr(
        conversation_frame_evidence,
        "download_frame_request_pixels",
        lambda uid, storage_id: reads.append((uid, storage_id)) or b"pixels",
    )

    payload, content_type = conversation_frame_evidence.read_conversation_frame("uid-1", "conv-1", "photo-1")

    assert (payload, content_type) == (b"pixels", "image/webp")
    assert reads == [("uid-1", "permanent/uid/frame")]


def test_conversation_frame_read_rejects_soft_deleted_tombstone(monkeypatch):
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        "get_conversation",
        lambda uid, cid: {"id": cid, "deleted": True},
    )
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        "get_conversation_photos",
        lambda uid, cid: [{"id": "photo-1", "storage_id": "permanent/uid/frame", "content_type": "image/webp"}],
    )
    reads = []
    monkeypatch.setattr(
        conversation_frame_evidence,
        "download_frame_request_pixels",
        lambda uid, storage_id: reads.append((uid, storage_id)) or b"pixels",
    )

    with pytest.raises(KeyError, match="conversation frame not found"):
        conversation_frame_evidence.read_conversation_frame("uid-1", "conv-1", "photo-1")

    assert reads == []


def test_conversation_frame_read_rejects_missing_conversation(monkeypatch):
    monkeypatch.setattr(conversation_frame_evidence.conversations_db, "get_conversation", lambda uid, cid: None)
    with pytest.raises(KeyError, match="conversation frame not found"):
        conversation_frame_evidence.read_conversation_frame("uid-1", "conv-1", "photo-1")


def test_conversation_frame_deletion_outboxes_before_metadata_and_retries_failed_pixels(monkeypatch):
    from utils.other import lake_wipe

    monkeypatch.setattr(lake_wipe, 'purge_conversation_lake_objects', lambda *args: None)
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: {}
    )
    events = []
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        "get_conversation_photos",
        lambda *_args: [{"storage_id": "permanent/photo"}],
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "list_all_frame_request_storage_ids",
        lambda *_args, **_kwargs: ["permanent/photo", "temporary/request"],
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "persist_conversation_frame_deletion_outbox",
        lambda uid, cid, ids: events.append(("outbox", uid, cid, ids)),
    )
    monkeypatch.setattr(
        conversation_frame_evidence,
        "delete_frame_request_pixels_for_user",
        lambda uid, ids: (
            (_ for _ in ()).throw(RuntimeError("transient"))
            if ids == ["temporary/request"]
            else events.append(("pixels", uid, ids))
        ),
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "acknowledge_conversation_frame_deletion",
        lambda uid, cid, sid: events.append(("ack", uid, cid, sid)),
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "delete_frame_requests_for_conversation",
        lambda uid, cid: events.append(("request-metadata", uid, cid)),
    )

    conversation_frame_evidence.delete_conversation_and_frame_evidence(
        "uid-1", "conv-1", delete_conversation=lambda uid, cid: events.append(("conversation", uid, cid))
    )

    assert events == [
        ("outbox", "uid-1", "conv-1", ["permanent/photo", "temporary/request"]),
        ("conversation", "uid-1", "conv-1"),
        ("pixels", "uid-1", ["permanent/photo"]),
        ("ack", "uid-1", "conv-1", "permanent/photo"),
        ("request-metadata", "uid-1", "conv-1"),
    ]


def test_conversation_frame_deletion_defaults_to_sync_sources_deleter(monkeypatch):
    from utils.other import lake_wipe

    monkeypatch.setattr(lake_wipe, 'purge_conversation_lake_objects', lambda *args: None)
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: {}
    )
    events = []
    merge_mod = ModuleType("utils.conversations.merge_conversations")
    merge_mod.delete_conversation_with_sync_sources = lambda uid, cid, **kwargs: events.append(
        ("sync-sources", uid, cid)
    )
    monkeypatch.setitem(sys.modules, "utils.conversations.merge_conversations", merge_mod)
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        "get_conversation_photos",
        lambda *_args: [],
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "list_all_frame_request_storage_ids",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "persist_conversation_frame_deletion_outbox",
        lambda uid, cid, ids: events.append(("outbox", uid, cid, ids)),
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "delete_frame_requests_for_conversation",
        lambda uid, cid: events.append(("request-metadata", uid, cid)),
    )

    conversation_frame_evidence.delete_conversation_and_frame_evidence("uid-1", "conv-1")

    assert events == [
        ("outbox", "uid-1", "conv-1", []),
        ("sync-sources", "uid-1", "conv-1"),
        ("request-metadata", "uid-1", "conv-1"),
    ]


def _stub_frame_delete(monkeypatch, events):
    from utils.other import lake_wipe

    monkeypatch.setattr(lake_wipe, '_fence_conversation_uploads', lambda *args: None)
    monkeypatch.setattr(conversation_frame_evidence.conversations_db, 'get_conversation_photos', lambda *args: [])
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db, 'list_all_frame_request_storage_ids', lambda *args, **kwargs: []
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        'persist_conversation_frame_deletion_outbox',
        lambda *args: events.append('outbox'),
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        'delete_frame_requests_for_conversation',
        lambda *args: events.append('requests'),
    )


def test_lake_purge_precedes_doc_delete_and_includes_deduped_donors(monkeypatch):
    from utils.other import object_lake

    events = []
    _stub_frame_delete(monkeypatch, events)
    monkeypatch.setenv('BUCKET_OBJECT_LAKE', 'synthetic-lake')
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        'get_conversation_raw_snapshot',
        lambda *args: {'sync_merged_from': ['c', 'd', 'd', 'e']},
    )
    # The claim leaves out the conversation itself and repeats.
    monkeypatch.setattr(conversation_frame_evidence.merged_sources, 'claim', lambda *args: ['d', 'e'])
    monkeypatch.setattr(object_lake, 'delete_space_entity', lambda uid, cid: events.append(('lake', uid, cid)) or 1)
    monkeypatch.setattr(
        object_lake,
        'delete_entity_upload_candidates',
        lambda uid, cid, **kw: events.append(('candidates', uid, cid)) or 1,
    )
    conversation_frame_evidence.delete_conversation_and_frame_evidence(
        'u', 'c', delete_conversation=lambda *args: events.append('delete')
    )
    assert events == [
        'outbox',
        ('lake', 'u', 'c'),
        ('candidates', 'u', 'c'),
        ('lake', 'u', 'd'),
        ('candidates', 'u', 'd'),
        ('lake', 'u', 'e'),
        ('candidates', 'u', 'e'),
        'delete',
        'requests',
    ]


def test_lake_dark_deletion_still_purges_candidate_bindings(monkeypatch):
    from utils.other import object_lake

    events = []
    _stub_frame_delete(monkeypatch, events)
    monkeypatch.delenv('BUCKET_OBJECT_LAKE', raising=False)

    def forbidden(*args):
        raise AssertionError('lake-dark delete performed IO')

    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: {}
    )
    monkeypatch.setattr(
        object_lake,
        'delete_entity_upload_candidates',
        lambda uid, cid, **kw: events.append(('candidates', uid, cid)) or 0,
    )
    monkeypatch.setattr(object_lake, 'delete_space_entity', forbidden)
    conversation_frame_evidence.delete_conversation_and_frame_evidence(
        'u', 'c', delete_conversation=lambda *args: events.append('delete')
    )
    assert events == ['outbox', ('candidates', 'u', 'c'), 'delete', 'requests']


def test_lake_failure_prevents_doc_delete(monkeypatch):
    import pytest
    from utils.other import object_lake

    events = []
    _stub_frame_delete(monkeypatch, events)
    monkeypatch.setenv('BUCKET_OBJECT_LAKE', 'synthetic-lake')
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: {}
    )

    def unavailable(*args):
        raise object_lake.LakeFetchError('lake down')

    monkeypatch.setattr(object_lake, 'delete_space_entity', unavailable)
    with pytest.raises(object_lake.LakeFetchError):
        conversation_frame_evidence.delete_conversation_and_frame_evidence(
            'u', 'c', delete_conversation=lambda *args: events.append('delete')
        )
    assert events == ['outbox']


@pytest.mark.parametrize('row', [{'v3_derived': True}, {'recording_pieces': [{}]}, {}])
def test_conversations_beside_a_deleted_one_are_woken_after_the_last_erasure(monkeypatch, row):
    from database import conversations_v3_beside_deletion as beside
    from utils.other import lake_wipe

    events = []
    _stub_frame_delete(monkeypatch, events)
    monkeypatch.setattr(lake_wipe, 'purge_conversation_lake_objects', lambda *args: events.append('lake'))
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: row
    )
    monkeypatch.setattr(beside, 'wake_neighbours', lambda uid, ids: events.append(('wake', uid, ids)))
    conversation_frame_evidence.delete_conversation_and_frame_evidence(
        'u', 'c', delete_conversation=lambda *args: events.append('row')
    )
    assert events == ['outbox', 'lake', 'row', 'requests', *([('wake', 'u', ['c'])] if row else [])]


def test_an_erasure_that_fails_wakes_nobody(monkeypatch):
    from database import conversations_v3_beside_deletion as beside
    from utils.other import lake_wipe

    _stub_frame_delete(monkeypatch, [])
    monkeypatch.setattr(lake_wipe, 'purge_conversation_lake_objects', lambda *args: None)
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        'get_conversation_raw_snapshot',
        lambda *args, **kwargs: {'v3_derived': True},
    )
    monkeypatch.setattr(beside, 'wake_neighbours', lambda *args: pytest.fail('woken before the erasure'))

    def refuse(*_args):
        raise RuntimeError('busy')

    with pytest.raises(RuntimeError):
        conversation_frame_evidence.delete_conversation_and_frame_evidence('u', 'c', delete_conversation=refuse)
