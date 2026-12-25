"""A manual merge hands its sources' tasks to the merged conversation and does not extract them again.

tests/integration/test_merge_own_audio_firestore.py runs the whole merge on Firestore.
"""

from unittest.mock import MagicMock

import pytest

from database import action_items
from utils.conversations import merge_conversations as merge
from utils.conversations import process_conversation as processing
from utils.conversations.processing_trigger import ProcessingTrigger


@pytest.mark.parametrize('deleted', [False, True], ids=['merged conversation lives', 'its owner deleted it meanwhile'])
def test_source_tasks_move_unless_the_merged_conversation_was_deleted(monkeypatch, deleted):
    calls = MagicMock()
    monkeypatch.setattr(action_items, 'move_action_items_to_conversation', calls.move)
    monkeypatch.setattr(merge.conversation_tombstones, 'is_deleted', lambda uid, cid: deleted and cid == 'merged')
    monkeypatch.setattr(merge, '_delete_tasks', calls.delete)
    done, still_open = {'id': 'done', 'completed': True}, {'id': 'open', 'completed': False}
    monkeypatch.setattr(action_items, 'get_action_items_by_conversation', lambda uid, cid: [done, still_open])
    monkeypatch.setattr(action_items, 'mirror_completion_to_conversation', calls.mirror)
    merge._move_tasks('u', 'source', 'merged')
    names = [name for name, _args, _kwargs in calls.mock_calls]
    # The move comes first: a delete that starts after it finds the tasks itself.
    assert names == (['move', 'delete'] if deleted else ['move', 'mirror'])
    calls.move.assert_called_once_with('u', 'source', 'merged')
    if not deleted:
        calls.mirror.assert_called_once_with('u', 'done', True, done)


@pytest.mark.parametrize(
    'row,extracted',
    [
        ({'structured': {'overview': 'Notes.'}}, True),
        ({'structured': {'overview': 'Notes.'}, 'discarded': True}, False),
        ({'structured': {'title': 'Untitled', 'overview': ''}}, False),
        ({}, False),
    ],
    ids=['with notes', 'hidden fragment', 'notes failed', 'never processed'],
)
def test_tasks_are_extracted_only_when_no_source_had_its_turn(monkeypatch, row, extracted):
    assert merge._tasks_were_extracted(row) is extracted
    write = MagicMock()
    monkeypatch.setattr(processing, '_write_action_items', write)
    monkeypatch.setattr(processing, 'exclude_from_derived', lambda *_a, **_k: False)
    monkeypatch.setattr(processing, '_proposes_task_candidates', lambda _conversation: False)
    conversation = MagicMock(_keeps_source_tasks=extracted, _pending_task_capture=None)
    processing._save_action_items('u', conversation, (), ProcessingTrigger.MERGE)
    assert write.called is not extracted
