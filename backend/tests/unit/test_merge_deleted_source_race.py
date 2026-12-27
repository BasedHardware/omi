"""A source soft-deleted after admission must not be merged by the background worker.

validate_merge_compatibility rejects a soft-deleted source at admission, but
perform_merge_async re-fetches the sources later in the background task. If a source
becomes a soft-deleted tombstone between admission and that fetch (the delete-vs-merge
race), the worker must abort — otherwise it resurrects the deleted source's
transcript/photos/audio into a new visible conversation and then re-deletes the sources.
"""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from unittest.mock import MagicMock

import pytest

import utils.conversations.merge_conversations as merge


@pytest.fixture(scope='module', autouse=True)
def _warm_merge_imports():
    """perform_merge_async does heavy local imports (process_conversation) at call
    time. Charge them to module setup so the fast-unit CPU-time guard measures only
    the call phase (mirrors test_modulate_stt.py's warm fixture)."""
    import utils.conversations.process_conversation  # noqa: F401
    import utils.notifications  # noqa: F401


def _install(monkeypatch, sources):
    monkeypatch.setattr(merge.conversations_db, "get_conversation", lambda uid, cid: sources.get(cid))
    fail = MagicMock()
    monkeypatch.setattr(merge, "_handle_merge_failure", fail)
    create = MagicMock()
    monkeypatch.setattr(merge.lifecycle_service, "create_processing_conversation", create)
    return fail, create


def test_merge_aborts_when_a_source_is_deleted_after_admission(monkeypatch):
    # c1 became a soft-deleted tombstone between admission and this background fetch.
    fail, create = _install(
        monkeypatch,
        {
            'c1': {'id': 'c1', 'status': 'completed', 'deleted': True},
            'c2': {'id': 'c2', 'status': 'completed'},
        },
    )

    merge.perform_merge_async('u1', ['c1', 'c2'])

    fail.assert_called_once()
    # The deleted source's content never reached a new visible conversation.
    create.assert_not_called()


@pytest.mark.parametrize('ids, holds', [(['said'], True), (['other'], False)])
def test_a_source_that_names_a_line_it_still_holds_is_not_merged(monkeypatch, no_regional_merge_routes, ids, holds):
    """The merged row would keep the deleted line and lose the note that hides it."""
    lines = [{'id': 'said', 'text': 'deleted beside it', 'start': 0, 'end': 1}]
    named = {'id': 'c1', 'status': 'completed', 'transcript_segments': lines, 'started_at': None}
    named['v3_beside_unmarked'] = [{'conversation_id': 'gone', 'ids': ids}]
    other = {'id': 'c2', 'status': 'completed', 'started_at': None}
    fail, create = _install(monkeypatch, {'c1': named, 'c2': other})
    create.side_effect = RuntimeError('stop at build')
    monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', lambda uid, convs, new_id, **_kw: [])
    monkeypatch.setattr(merge, '_collect_all_photos', lambda uid, convs: [])
    monkeypatch.setattr(merge, 'Conversation', lambda **kw: MagicMock(**{'model_dump.return_value': {}}))

    ok, message, _ = merge.validate_merge_compatibility([named, other])
    assert ok is not holds and ('Try again' in (message or '')) is holds
    merge.perform_merge_async('u1', ['c1', 'c2'])
    fail.assert_called_once()
    assert create.called is not holds


def test_merge_does_not_abort_when_no_source_is_deleted(monkeypatch, no_regional_merge_routes):
    # The guard must not reject a legitimate merge: two live sources reach the build step
    # (create_processing_conversation) rather than _handle_merge_failure. Downstream build
    # is stubbed to raise right there so the test stays on the guard boundary.
    fail, create = _install(
        monkeypatch,
        {
            'c1': {'id': 'c1', 'status': 'completed', 'started_at': None},
            'c2': {'id': 'c2', 'status': 'completed', 'started_at': None},
        },
    )
    monkeypatch.setattr(merge, "_normalize_conversation_timestamps", lambda convs: convs)
    monkeypatch.setattr(merge, "_merge_transcript_segments_with_placements", lambda convs: ([], [[] for _ in convs]))
    monkeypatch.setattr(merge, "_collect_all_photos", lambda uid, convs: [])
    monkeypatch.setattr(merge, "_copy_audio_chunks_for_merge", lambda uid, convs, new_id, **_kw: [])
    monkeypatch.setattr(merge, "Conversation", lambda **kw: MagicMock(**{'model_dump.return_value': {}}))
    create.side_effect = RuntimeError("stop at build; the guard already let us through")

    merge.perform_merge_async('u1', ['c1', 'c2'])

    create.assert_called_once()  # got past the deleted guard into the build step


def test_merge_renews_processing_lease_during_live_processing(monkeypatch, no_regional_merge_routes):
    """A merged conversation admitted to processing must keep its admission lease
    fresh while process_conversation runs (#10461 ownership fence for every live
    producer). Behavioral test through perform_merge_async, not the context manager."""
    import sys
    import threading

    lease_renewed = threading.Event()

    def fake_renew(_uid, _conversation_id):
        lease_renewed.set()
        return True

    monkeypatch.setattr(merge.lifecycle_service.jobs_db, 'renew_processing_lease', fake_renew)
    monkeypatch.setattr(merge.lifecycle_service, '_processing_lease_renewal_interval', lambda: 0.001)

    sources = {
        'c1': {'id': 'c1', 'status': 'completed', 'started_at': None},
        'c2': {'id': 'c2', 'status': 'completed', 'started_at': None},
    }
    monkeypatch.setattr(merge.conversations_db, "get_conversation", lambda uid, cid: sources.get(cid))
    monkeypatch.setattr(merge, "_handle_merge_failure", MagicMock())
    monkeypatch.setattr(merge, "_normalize_conversation_timestamps", lambda convs: convs)
    monkeypatch.setattr(merge, "_merge_transcript_segments_with_placements", lambda convs: ([], [[] for _ in convs]))
    monkeypatch.setattr(merge, "_collect_all_photos", lambda uid, convs: [])
    monkeypatch.setattr(merge, "_copy_audio_chunks_for_merge", lambda uid, convs, new_id, **_kw: [])
    monkeypatch.setattr(merge, "_determine_visibility", lambda convs: 'private')
    monkeypatch.setattr(merge, "_shared_client_device_provenance", lambda convs: (None, None))
    monkeypatch.setattr(
        merge,
        "Conversation",
        lambda **kw: MagicMock(
            **{
                'model_dump.return_value': {'id': 'new-merge-id', 'language': 'en'},
                'id': 'new-merge-id',
                'language': 'en',
            }
        ),
    )
    monkeypatch.setattr(merge.lifecycle_service, "create_processing_conversation", MagicMock(return_value=True))
    monkeypatch.setattr(merge, "is_audio_merge_dispatch_enabled", lambda: False)
    monkeypatch.setattr(merge, "_delete_conversation_and_related_data", MagicMock())
    from database import review_overlay_merge

    monkeypatch.setattr(review_overlay_merge, 'transfer', lambda *args, **kwargs: True)

    import utils.notifications as notif_mod

    monkeypatch.setattr(notif_mod, 'send_merge_completed_message', MagicMock())

    def blocking_process(uid, language, conversation, **kwargs):
        assert lease_renewed.wait(timeout=5.0), 'lease not renewed during merge processing'
        return conversation

    pc_mod = sys.modules['utils.conversations.process_conversation']
    monkeypatch.setattr(pc_mod, 'process_conversation', blocking_process)

    merge.perform_merge_async('u1', ['c1', 'c2'], reprocess=True)

    assert lease_renewed.is_set()


def test_already_incorporated_source_is_rejected_at_admission_and_worker_recheck(monkeypatch):
    sources = {
        'c1': {'id': 'c1', 'status': 'completed', 'transcript_corrections_moved_to': 'retained-target'},
        'c2': {'id': 'c2', 'status': 'completed'},
    }
    assert merge.validate_merge_compatibility(list(sources.values()))[0] is False
    fail, create = _install(monkeypatch, sources)
    merge.perform_merge_async('u1', ['c1', 'c2'])
    fail.assert_called_once()
    create.assert_not_called()


def test_semantic_duplicate_hint_does_not_claim_content_was_already_merged():
    rows = [
        {'id': 'a', 'status': 'completed', 'dream_duplicate_of': 'similar-conversation'},
        {'id': 'b', 'status': 'completed'},
    ]
    assert merge.validate_merge_compatibility(rows)[0] is True


def test_merge_defers_foreign_source_before_building_target(monkeypatch):
    fail, create = _install(
        monkeypatch,
        {
            'c1': {'id': 'c1', 'status': 'completed', 'finalization_engine': 'go', 'finalization_owner_epoch': 1},
            'c2': {'id': 'c2', 'status': 'completed'},
        },
    )

    merge.perform_merge_async('u1', ['c1', 'c2'])

    fail.assert_called_once_with('u1', ['c1', 'c2'])
    create.assert_not_called()
