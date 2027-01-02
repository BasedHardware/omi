"""Universal memory source retraction in merge conversation cleanup."""

from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from tests.unit.memory_import_isolation import (
    AutoMockModule,
    install_database_client_stub,
    install_ws_i_heavy_import_stubs,
    restore_sys_modules,
    snapshot_sys_modules,
)

_ORIGINAL_ATTRS: dict[tuple[str, str], object] = {}
_STUBBED_ATTRS = (
    ("database.conversations", "delete_conversation"),
    ("database.conversations", "delete_conversation_photos"),
    ("database.action_items", "delete_action_items_for_conversation"),
)


def _remember_original_attrs() -> None:
    for module_name, attr in _STUBBED_ATTRS:
        key = (module_name, attr)
        if key in _ORIGINAL_ATTRS:
            continue
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, attr):
            _ORIGINAL_ATTRS[key] = getattr(module, attr)


def _restore_original_attrs() -> None:
    for module_name, attr in _STUBBED_ATTRS:
        module = sys.modules.get(module_name)
        original = _ORIGINAL_ATTRS.get((module_name, attr))
        if module is not None and original is not None:
            setattr(module, attr, original)


def _install_merge_conversations_stubs() -> list[str]:
    touched = install_ws_i_heavy_import_stubs()
    _remember_original_attrs()
    conversations_mod = sys.modules["database.conversations"]
    conversations_mod.delete_conversation = MagicMock()
    conversations_mod.delete_conversation_photos = MagicMock()
    action_items_mod = sys.modules["database.action_items"]
    action_items_mod.delete_action_items_for_conversation = MagicMock()

    sys.modules["utils.other.storage"] = AutoMockModule("utils.other.storage")
    touched.append("utils.other.storage")

    for _modname in ["utils.conversations", "utils.conversations.merge_conversations"]:
        _existing = sys.modules.get(_modname)
        if _existing is not None and not getattr(_existing, "__file__", None):
            del sys.modules[_modname]
    return list(dict.fromkeys(touched))


@pytest.fixture(scope="module", autouse=True)
def _merge_conversations_import_isolation():
    saved = snapshot_sys_modules(["database._client"])
    install_database_client_stub()
    touched = _install_merge_conversations_stubs()
    saved.update(snapshot_sys_modules(touched))
    from utils.conversations.merge_conversations import (
        _delete_conversation_and_related_data,
    )

    globals()["_delete_conversation_and_related_data"] = _delete_conversation_and_related_data
    yield
    # These stubs replace *attributes* on real modules; restore_sys_modules
    # cannot undo that, so without this any later suite calling the real
    # database.conversations helpers fails. CI only escapes it because
    # collection is alphabetical and this file sorts after them.
    _restore_original_attrs()
    restore_sys_modules(saved)


@pytest.fixture(autouse=True)
def _reinstall_merge_conversations_stubs():
    _install_merge_conversations_stubs()


@pytest.fixture(autouse=True)
def _source_has_memories_to_retract():
    """These cases all describe a source that *has* canonical memories.

    Retraction is skipped when a source has none (nothing can dangle), so the
    precondition is stated here rather than rewriting each assertion below.
    See test_merge_skips_retraction_without_canonical_memories.py.
    """
    with patch(
        "utils.conversations.merge_conversations.retraction_can_be_skipped",
        return_value=False,
    ):
        yield


@pytest.fixture(autouse=True)
def _sources_without_touched_tasks():
    """No case here is about the tasks a merge keeps, but one, which replaces this."""
    with patch("utils.conversations.merge_conversations._keep_touched_tasks", return_value=[]):
        yield


def test_delete_conversation_related_data_always_retracts_through_universal_service():
    service = MagicMock()

    with patch("utils.conversations.merge_conversations.MemoryService", return_value=service):
        _delete_conversation_and_related_data("uid-any", "conv-1")

    service.retract_conversation_memories.assert_called_once_with("uid-any", "conv-1")


def test_canonical_retraction_failure_stops_source_cleanup():
    service = MagicMock()
    service.retract_conversation_memories.side_effect = RuntimeError("canonical unavailable")
    delete_conversation = sys.modules["database.conversations"].delete_conversation
    delete_conversation.reset_mock()

    with patch("utils.conversations.merge_conversations.MemoryService", return_value=service):
        with pytest.raises(RuntimeError, match="canonical unavailable"):
            _delete_conversation_and_related_data("uid-any", "conv-1")

    delete_conversation.assert_not_called()


def test_source_deletion_fence_stays_clear_when_canonical_retraction_never_commits():
    service = MagicMock()
    service.retract_conversation_memories.side_effect = RuntimeError("transaction aborted")
    committed = False

    def mark_committed():
        nonlocal committed
        committed = True

    with patch("utils.conversations.merge_conversations.MemoryService", return_value=service):
        with pytest.raises(RuntimeError, match="transaction aborted"):
            _delete_conversation_and_related_data(
                "uid-any",
                "conv-1",
                on_authoritative_retraction=mark_committed,
            )

    assert committed is False


def test_source_deletion_fence_advances_after_authoritative_commit_even_if_later_step_fails():
    """Merge advances the fence only when MemoryService reports authoritative commit.

    MemoryService calls the callback immediately after irreversible canonical
    retraction, before later historical suppression/cleanup work. This test
    covers the merge wiring once that signal has already been raised.
    """
    service = MagicMock()
    committed = False

    def mark_committed():
        nonlocal committed
        committed = True

    def retract_then_fail(_uid, _conversation_id, *, on_authoritative_commit):
        on_authoritative_commit()
        raise RuntimeError("best-effort cleanup unavailable")

    service.retract_conversation_memories.side_effect = retract_then_fail

    with patch("utils.conversations.merge_conversations.MemoryService", return_value=service):
        with pytest.raises(RuntimeError, match="best-effort cleanup unavailable"):
            _delete_conversation_and_related_data(
                "uid-any",
                "conv-1",
                on_authoritative_retraction=mark_committed,
            )

    assert committed is True


def test_source_deletion_fence_stays_clear_when_service_fails_before_irreversible_callback():
    service = MagicMock()
    committed = False

    def mark_committed():
        nonlocal committed
        committed = True

    def retract_without_callback(_uid, _conversation_id, *, on_authoritative_commit):
        del on_authoritative_commit
        raise RuntimeError("Canonical memory suppression unavailable")

    service.retract_conversation_memories.side_effect = retract_without_callback

    with patch("utils.conversations.merge_conversations.MemoryService", return_value=service):
        with pytest.raises(RuntimeError, match="suppression unavailable"):
            _delete_conversation_and_related_data(
                "uid-any",
                "conv-1",
                on_authoritative_retraction=mark_committed,
            )

    assert committed is False


def test_merge_failure_tombstones_merged_target_before_restoring_sources():
    service = MagicMock()
    delete_conversation = sys.modules["database.conversations"].delete_conversation
    delete_photos = sys.modules["database.conversations"].delete_conversation_photos
    delete_conversation.reset_mock()
    delete_photos.reset_mock()

    from utils.conversations import merge_conversations as merge_mod

    with patch.object(merge_mod, "MemoryService", return_value=service):
        with patch.object(merge_mod, "delete_conversation_audio_files"):
            with patch.object(merge_mod, "delete_vector"):
                with patch.object(merge_mod.lifecycle_service, "complete") as complete:
                    merge_mod._handle_merge_failure(
                        "uid-merge",
                        ["src-1", "src-2"],
                        merged_conversation_id="merged-1",
                        failure_phase=merge_mod.MergeFailurePhase.BEFORE_SOURCE_DELETION,
                    )

    service.retract_conversation_memories.assert_called_once_with("uid-merge", "merged-1")
    delete_conversation.assert_called_once_with("uid-merge", "merged-1")
    assert complete.call_count == 2


def test_merge_failure_preserves_merged_target_after_source_deletion_started():
    service = MagicMock()
    delete_conversation = sys.modules["database.conversations"].delete_conversation
    delete_conversation.reset_mock()

    from utils.conversations import merge_conversations as merge_mod

    with patch.object(merge_mod, "MemoryService", return_value=service):
        with patch.object(merge_mod.lifecycle_service, "complete"):
            merge_mod._handle_merge_failure(
                "uid-merge",
                ["src-1", "src-2"],
                merged_conversation_id="merged-1",
                failure_phase=merge_mod.MergeFailurePhase.SOURCE_DELETION_STARTED,
            )

    service.retract_conversation_memories.assert_not_called()
    delete_conversation.assert_not_called()


def test_merge_failure_aborts_target_cleanup_when_canonical_retraction_fails():
    service = MagicMock()
    service.retract_conversation_memories.side_effect = RuntimeError("canonical unavailable")
    delete_conversation = sys.modules["database.conversations"].delete_conversation
    delete_photos = sys.modules["database.conversations"].delete_conversation_photos
    delete_conversation.reset_mock()
    delete_photos.reset_mock()

    from utils.conversations import merge_conversations as merge_mod

    with patch.object(merge_mod, "MemoryService", return_value=service):
        with patch.object(merge_mod, "delete_conversation_audio_files") as delete_audio:
            with patch.object(merge_mod, "delete_vector") as delete_vector:
                merge_mod._handle_merge_failure(
                    "uid-merge",
                    ["src-1"],
                    merged_conversation_id="merged-1",
                    failure_phase=merge_mod.MergeFailurePhase.BEFORE_SOURCE_DELETION,
                )

    delete_photos.assert_not_called()
    delete_audio.assert_not_called()
    delete_vector.assert_not_called()
    delete_conversation.assert_not_called()


@pytest.mark.parametrize('merged_into', ['merged', None])
def test_bridge_ancestor_cleanup_never_implies_canonical_erasure(merged_into):
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    reader = 'get_conversation_raw_snapshot' if merged_into else 'get_conversation'
    with (
        patch.object(merge_mod.conversations_db, reader, return_value={'sync_merged_from': ['donor']}),
        patch.object(merge_mod.merged_sources, 'claim', return_value=['donor']),
        patch.object(merge_mod, '_delete_conversation_and_related_data') as cleanup,
        patch.object(merge_mod.conversation_tombstones, 'record_deletion'),
        patch.object(merge_mod, 'record_survivor_deleted'),
    ):
        merge_mod.delete_conversation_with_sync_sources('u', 'source', merged_into=merged_into)
    cleanup.assert_called_once_with('u', 'donor', purge_sync_sources=False, merged_into=merged_into, source_of='source')


def test_canonical_link_failure_aborts_source_deletion():
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    with (
        patch.object(merge_mod, 'MemoryService', return_value=MagicMock()),
        patch.object(merge_mod, 'fence_record_audio_removal', return_value=False),
        patch.object(merge_mod, 'delete_conversation_audio_files', side_effect=RuntimeError('link unavailable')),
        patch.object(merge_mod, 'delete_conversation_with_sync_sources') as delete_parent,
    ):
        with pytest.raises(RuntimeError, match='link unavailable'):
            merge_mod._delete_conversation_and_related_data('u', 'source', merged_into='merged')
    delete_parent.assert_not_called()


@pytest.mark.parametrize('purge_sync_sources', [False, True])
def test_merge_source_document_delete_failure_propagates_on_current_main(purge_sync_sources):
    """The merged_into path must withhold completion; nonmerge cleanup stays best effort."""
    service = MagicMock()
    with (
        patch('utils.conversations.merge_conversations.MemoryService', return_value=service),
        patch('utils.conversations.merge_conversations.fence_record_audio_removal', return_value=False),
        patch(
            'utils.conversations.merge_conversations.conversations_db.delete_conversation',
            side_effect=RuntimeError('synthetic document unavailable'),
        ),
    ):
        with pytest.raises(RuntimeError, match='synthetic document unavailable'):
            _delete_conversation_and_related_data(
                'owner', 'source', purge_sync_sources=purge_sync_sources, merged_into='retained-target'
            )


def test_deleting_a_live_rederived_conversation_purges_its_undo_copies_first():
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    row = {'sync_merged_from': ['bridge'], 'v3_rederive_live_run': 'run-1'}
    calls = []
    with (
        patch.object(merge_mod.conversations_db, 'get_conversation', return_value=row),
        patch.object(merge_mod.merged_sources, 'claim', return_value=['bridge']),
        patch.object(
            merge_mod, '_delete_conversation_and_related_data', side_effect=lambda *a, **kw: calls.append('bridge')
        ),
        patch.object(merge_mod.conversation_tombstones, 'record_deletion'),
        patch.object(merge_mod, 'record_survivor_deleted'),
        patch.object(merge_mod, '_purge_rederive_priors', side_effect=lambda *a: calls.append(a)),
    ):
        merge_mod.delete_conversation_with_sync_sources('u', 'survivor')
    assert calls[0] == ('u', ['survivor', 'bridge']) and calls[1] == 'bridge'


def test_deleting_a_conversation_without_a_rederive_stamp_still_checks_for_priors():
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    with (
        patch.object(merge_mod.conversations_db, 'get_conversation', return_value={}),
        patch.object(merge_mod, 'record_survivor_deleted'),
        patch.object(merge_mod, '_purge_rederive_priors') as purge,
    ):
        merge_mod.delete_conversation_with_sync_sources('u', 'plain')
    purge.assert_called_once_with('u', ['plain'])


def test_donor_tombstone_failure_prevents_prefix_cleanup():
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    with (
        patch.object(merge_mod, '_purge_rederive_priors'),
        patch.object(merge_mod.merged_sources, 'claim', return_value=['donor']),
        patch.object(
            merge_mod.conversation_tombstones, 'record_deletion', side_effect=RuntimeError('tombstone unavailable')
        ),
        patch.object(merge_mod, '_delete_conversation_and_related_data') as cleanup,
        patch.object(merge_mod, 'delete_conversation_audio_files') as delete_prefixes,
    ):
        with pytest.raises(RuntimeError, match='tombstone unavailable'):
            merge_mod.delete_conversation_with_sync_sources(
                'owner', 'survivor', conversation_row={'sync_merged_from': ['donor']}
            )
    cleanup.assert_not_called()
    delete_prefixes.assert_not_called()


def test_merge_removal_fence_failure_prevents_prefix_cleanup():
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    with (
        patch.object(merge_mod, 'MemoryService', return_value=MagicMock()),
        patch.object(
            merge_mod, 'fence_record_audio_removal', side_effect=RuntimeError('removal fence unavailable')
        ) as fence,
        patch.object(merge_mod, 'delete_conversation_audio_files') as delete_prefixes,
    ):
        with pytest.raises(RuntimeError, match='removal fence unavailable'):
            merge_mod.delete_merged_source('owner', 'donor', 'survivor')
    fence.assert_called_once_with('owner', 'donor')
    delete_prefixes.assert_not_called()


def test_retained_merge_cleanup_skips_donor_prefixes_and_row():
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    with (
        patch.object(merge_mod, 'MemoryService', return_value=MagicMock()),
        patch.object(merge_mod, 'fence_record_audio_removal', return_value=True),
        patch.object(merge_mod, 'delete_vector'),
        patch.object(merge_mod.conversations_db, '_delete_conversation_search_index'),
        patch.object(merge_mod, 'delete_conversation_audio_files') as delete_prefixes,
        patch.object(merge_mod, 'delete_conversation_with_sync_sources') as delete_source,
    ):
        merge_mod._delete_conversation_and_related_data('owner', 'donor', merged_into='successor')
    delete_prefixes.assert_not_called()
    delete_source.assert_not_called()


@pytest.mark.parametrize('setting, kept', [(None, True), ('false', False)])
@pytest.mark.parametrize('path', ['donor of a deleted conversation', 'merge source', 'failed merge target'])
def test_every_merge_cleanup_leaves_shared_originals_while_the_audio_purge_is_paused(monkeypatch, path, setting, kept):
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    monkeypatch.delenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', raising=False)
    if setting:
        monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', setting)
    with (
        patch.object(merge_mod, 'MemoryService', return_value=MagicMock()),
        patch.object(merge_mod, 'fence_record_audio_removal', return_value=False),
        patch.object(merge_mod, '_keep_touched_tasks'),
        patch.object(merge_mod, 'delete_vector'),
        patch.object(merge_mod, 'delete_conversation_with_sync_sources'),
        patch.object(merge_mod, 'delete_conversation_audio_files') as delete_audio,
    ):
        if path == 'failed merge target':
            refresh, tasks = MagicMock(), MagicMock()
            refresh.undo_merge.return_value = []
            with (
                patch.dict(sys.modules, {'database.action_item_refresh': refresh, 'database.action_items': tasks}),
                patch.object(sys.modules['database'], 'action_item_refresh', refresh, create=True),
                patch.object(sys.modules['database'], 'action_items', tasks, create=True),
            ):
                merge_mod.cleanup_failed_merge_target('u', 'c', ['a', 'b'])
            merged = {}
        else:
            merged = {'merged_into': 'survivor'} if path == 'merge source' else {}
            merge_mod._delete_conversation_and_related_data('u', 'c', purge_sync_sources=False, **merged)
    delete_audio.assert_called_once_with('u', 'c', **merged, keep_shared_originals=kept)


def test_a_merge_source_stays_until_its_owners_tasks_have_moved():
    merge_mod = sys.modules['utils.conversations.merge_conversations']
    with (
        patch.object(merge_mod, 'MemoryService', return_value=MagicMock()),
        patch.object(merge_mod, 'fence_record_audio_removal', return_value=False),
        patch.object(merge_mod, '_keep_touched_tasks', side_effect=RuntimeError('store unavailable')) as keep,
        patch.object(merge_mod, 'delete_conversation_audio_files') as delete_audio,
        patch.object(merge_mod, 'delete_conversation_with_sync_sources') as delete_source,
    ):
        with pytest.raises(RuntimeError, match='store unavailable'):
            merge_mod.delete_merged_source('owner', 'source', 'merged')
    keep.assert_called_once_with('owner', 'source', 'merged', removing=True)
    delete_audio.assert_not_called()
    delete_source.assert_not_called()


@pytest.mark.parametrize('fails', ['nothing', 'choice', 'tasks', 'row', 'summary', 'chunks'])
def test_a_rollback_is_not_complete_while_a_task_or_the_row_of_the_target_is_left(fails):
    from utils.conversations import merge_conversations as merge_mod

    broken = lambda name: RuntimeError('store unavailable') if fails == name else None
    refresh, tasks = MagicMock(), MagicMock()
    refresh.undo_merge.return_value = [{'id': 'task', 'due_at': 'tomorrow', 'completed': False}]
    refresh.undo_merge.side_effect = broken('choice')
    tasks.delete_action_items_for_conversation.side_effect = broken('tasks')
    with (
        patch.dict(sys.modules, {'database.action_item_refresh': refresh, 'database.action_items': tasks}),
        patch.object(sys.modules['database'], 'action_item_refresh', refresh, create=True),
        patch.object(sys.modules['database'], 'action_items', tasks, create=True),
        patch.object(merge_mod, 'MemoryService', return_value=MagicMock()),
        patch.object(merge_mod, 'delete_conversation_audio_files'),
        patch.object(merge_mod, 'delete_vector', side_effect=broken('summary')),
        patch.object(merge_mod, 'delete_transcript_chunk_vectors', side_effect=broken('chunks')),
        patch.object(merge_mod, 'delete_action_item_vectors_batch') as task_vectors,
        patch.object(merge_mod, '_sync_source_task_reminder') as reminder,
        patch.object(merge_mod.conversations_db, 'delete_conversation', side_effect=broken('row')) as delete_row,
    ):
        assert merge_mod.cleanup_failed_merge_target('u', 'merged', ['a', 'b']) is (fails == 'nothing')
    # The row leads the next attempt to the tasks, so it goes last.
    assert delete_row.called is (fails in ('nothing', 'row'))
    assert tasks.delete_action_items_for_conversation.called is (fails != 'choice')
    if fails != 'choice':  # Also when the tasks' own deletion fails: it may have gone through, and is not found again.
        task_vectors.assert_called_once_with('u', ['task'])
        assert reminder.call_args.kwargs['action_item_id'] == 'task' and reminder.call_args.kwargs['completed']


@pytest.mark.parametrize(
    'named, sources, says',
    [
        (['a1'], {'a': None, 'b': ['b1']}, True),
        (['b1', 'a1'], {'a': None, 'b': ['b1']}, True),
        (['a1'], {'a': None, 'b': None}, True),
        (['b1'], {'a': None, 'b': ['b1']}, False),
        ([], {'a': None, 'b': ['b1']}, None),
        (['a1'], {'a': ['a1'], 'b': ['b1']}, False),
        (['x'], {'a': ['a1'], 'b': ['b1']}, False),
        ([], {'a': ['a1'], 'b': ['b1']}, False),
        (['x'], {'a': None, 'b': ['b1', None]}, None),
        (['x'], {'a': None, 'b': 'gone'}, None),
    ],
    ids=[
        'deleted',
        'both',
        'all deleted',
        'living',
        'unnamed',
        'none deleted',
        'unknown',
        'unnamed, none deleted',
        'no ids',
        'row gone',
    ],
)
def test_a_task_repeats_deleted_words_only_if_it_names_some_that_no_source_has(named, sources, says):
    from utils.conversations import merge_conversations as merge_mod

    def row(uid, cid):
        words = sources[cid]
        return None if words == 'gone' else {'transcript_segments': [{'id': word} for word in words]}

    with (
        patch.object(merge_mod.conversation_tombstones, 'is_deleted', lambda uid, cid: sources[cid] is None),
        patch.object(merge_mod.conversations_db, 'get_conversation', row),
    ):
        said = merge_mod._says_deleted_words('u', 'merged', list(sources))
        here = {'id': 'merged', 'transcript_segment_ids': named}
        assert said({'provenance': [here]}) is says
        # The owner had this task from another conversation, and added it to the merged one too.
        assert said({'provenance': [{'id': 'unrelated', 'transcript_segment_ids': ['u1']}, here]}) is says
        assert said({'source': 'manual'}) is False


def test_an_owner_delete_retries_a_source_when_its_tasks_fail():
    with (
        patch('utils.conversations.merge_conversations.MemoryService'),
        patch('utils.conversations.merge_conversations._delete_conversation_tasks', side_effect=RuntimeError('tasks')),
        pytest.raises(RuntimeError, match='tasks'),
    ):
        _delete_conversation_and_related_data('owner', 'source', purge_sync_sources=False)


@pytest.mark.parametrize('failure', ['delete_vector', 'delete_transcript_chunk_vectors'])
@pytest.mark.parametrize('retain', [True, False])
def test_merge_requires_both_search_deletes_before_finishing_source(failure, retain):
    from utils.conversations import merge_conversations as merge

    with (
        patch.object(merge, 'MemoryService'),
        patch.object(merge, '_delete_conversation_tasks'),
        patch.object(merge, 'delete_vector') as summary,
        patch.object(merge, 'delete_transcript_chunk_vectors') as chunks,
        patch.object(merge, 'delete_conversation_with_sync_sources') as delete,
    ):
        getattr(merge, failure).side_effect = TimeoutError()
        with pytest.raises(TimeoutError):
            merge._delete_conversation_and_related_data('uid', 'cid', retain_capture=retain)
    summary.assert_called_once_with('uid', 'cid')
    if failure != 'delete_vector':
        chunks.assert_called_once_with('uid', 'cid', raise_on_failure=True)
    delete.assert_not_called()


def test_merge_cleanup_keeps_task_ids_for_retry_on_vector_failure():
    from utils.conversations import merge_conversations as merge

    tasks = sys.modules['database.action_items']
    with (
        patch.object(merge, 'MemoryService'),
        patch.object(tasks, 'get_action_items_by_conversation', return_value=[{'id': 'a'}, {'id': 'b'}]),
        patch.object(tasks, 'delete_action_items_for_conversation') as delete,
        patch.object(merge, 'delete_action_item_vectors_batch', side_effect=TimeoutError) as vectors,
        pytest.raises(TimeoutError),
    ):
        merge._delete_conversation_and_related_data('uid', 'cid')
    vectors.assert_called_once_with('uid', ['a', 'b'])
    delete.assert_not_called()
