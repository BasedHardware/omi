"""A task ticked outside its conversation is ticked in the conversation's own copy too."""

import copy
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

from google.api_core.exceptions import Aborted

from database import action_items as items
from database import chat_edits, conversations
from utils import notifications
from utils.messaging import undo

TASK = {'id': 't', 'description': 'Buy water', 'conversation_id': 'c'}


class _Conversation:
    """One conversation document, with Firestore's rule for transactions: a commit whose read went stale aborts."""

    def __init__(self, data):
        self.data, self.version, self.after_read = data, 0, None

    def get(self, transaction=None):
        transaction.seen = self.version
        snapshot = SimpleNamespace(to_dict=lambda data=copy.deepcopy(self.data): data)
        hook, self.after_read = self.after_read, None
        if hook:
            hook()
        return snapshot

    @property
    def done(self):
        return [row['completed'] for row in self.data['structured']['action_items']]


class _Transaction:
    _read_only, _max_attempts, _id = False, 5, b'tx'

    def __init__(self, doc):
        self.doc, self.patch, self.seen, self.attempts = doc, None, None, 0

    def _clean_up(self):
        self.patch = None

    def _begin(self, retry_id=None):
        self.attempts += 1

    def _rollback(self):
        pass

    def update(self, ref, patch):
        self.patch = patch

    def _commit(self):
        if self.patch is None:
            return
        if self.seen != self.doc.version:
            raise Aborted('the document changed after this transaction read it')
        self.doc.data['structured']['action_items'] = self.patch['structured.action_items']
        self.doc.version += 1


def _store(monkeypatch, data):
    doc, transactions = _Conversation(data), []
    user = SimpleNamespace(collection=lambda _: SimpleNamespace(document=lambda _: doc))
    db = SimpleNamespace(
        collection=lambda _: SimpleNamespace(document=lambda _: user),
        transaction=lambda: transactions.append(_Transaction(doc)) or transactions[-1],
    )
    monkeypatch.setattr(conversations, 'db', db)
    monkeypatch.setattr(conversations, 'invalidate_people_stats_cache', lambda uid: None)
    monkeypatch.setattr(conversations, '_sync_conversation_search_index', lambda uid, cid: None)
    return doc, transactions


def _rows(*rows):
    return {'structured': {'action_items': [dict(row) for row in rows]}}


def test_ticking_a_task_ticks_the_conversations_copy(monkeypatch):
    doc, _ = _store(
        monkeypatch,
        _rows(
            {'description': 'Buy water', 'completed': False},
            {'description': 'Call Dan', 'completed': False},
            {'description': 'Buy water', 'completed': False, 'target_task_id': 'another'},
        ),
    )
    monkeypatch.setattr(items, 'get_action_item', lambda uid, key: dict(TASK))
    mirror = items.mirror_completion_to_conversation

    mirror('u', 't', True)
    # The row with the task's wording follows it; a row linked to another task does not.
    assert doc.done == [True, False, False]
    assert doc.data['structured']['action_items'][0]['completed_at'] is not None

    # Already in step, or a write that was not about completion: the conversation is left alone.
    mirror('u', 't', True)
    mirror('u', 't', None)
    assert doc.version == 1

    # The store hands over the row it had already read, and the task is not read again.
    monkeypatch.setattr(items, 'get_action_item', lambda uid, key: 1 / 0)
    mirror('u', 't', False, dict(TASK))
    assert doc.done == [False, False, False] and doc.data['structured']['action_items'][0]['completed_at'] is None

    # A task of no conversation, a recording row, a deleted conversation and one that cannot be read:
    # nothing is written, nothing raised.
    mirror('u', 't', True, {'id': 't', 'description': 'Buy water'})
    for stored in ({'recording': True}, {'deleted': True}):
        doc.data.update(stored)
        mirror('u', 't', True, dict(TASK))
        del doc.data[next(iter(stored))]
    monkeypatch.setattr(doc, 'get', lambda transaction=None: 1 / 0)
    mirror('u', 't', True, dict(TASK))
    assert doc.version == 2 and doc.done == [False, False, False]


def test_two_tasks_of_one_conversation_completed_at_once_both_stay_ticked(monkeypatch):
    doc, transactions = _store(
        monkeypatch,
        _rows({'description': 'Buy water', 'completed': False}, {'description': 'Call Dan', 'completed': False}),
    )
    other = {'id': 'o', 'description': 'Call Dan', 'conversation_id': 'c'}

    def complete_the_other_task():
        request = Thread(target=items.mirror_completion_to_conversation, args=('u', 'o', True, other))
        request.start()
        request.join()

    # The second request lands between this one's read of the list and its write.
    doc.after_read = complete_the_other_task
    items.mirror_completion_to_conversation('u', 't', True, dict(TASK))

    # The first write was refused as stale and ran again on the latest list: neither tick is lost.
    assert doc.done == [True, True]
    assert [transaction.attempts for transaction in transactions] == [2, 1]


def test_completing_a_task_through_the_store_updates_its_conversation(monkeypatch):
    row = {'description': 'Buy water', 'completed': False, 'conversation_id': 'c'}
    ref = Mock()
    ref.get.side_effect = lambda **kwargs: SimpleNamespace(exists=True, to_dict=lambda: dict(row))

    class _TaskTx:
        _read_only, _max_attempts, _id = False, 5, b'tx'

        def __init__(self):
            self._ops = []

        def _clean_up(self):
            self._ops.clear()

        def _begin(self, retry_id=None):
            pass

        def _rollback(self):
            pass

        def update(self, target_ref, patch):
            self._ops.append((target_ref, patch))

        def _commit(self):
            for target_ref, patch in self._ops:
                target_ref.update(patch)
            self._ops.clear()

    fake = SimpleNamespace(
        collection=lambda _: SimpleNamespace(
            document=lambda _: SimpleNamespace(collection=lambda _: SimpleNamespace(document=lambda _: ref))
        ),
        transaction=_TaskTx,
    )
    monkeypatch.setattr(items, 'db', fake)
    monkeypatch.setattr(items, 'bump_action_items_list_version', Mock())
    monkeypatch.setattr(items, '_record_followup_completion', Mock())
    written = Mock()
    monkeypatch.setattr(conversations, 'set_task_completion_on_action_items', written)

    assert items.mark_action_item_completed('owner', 'task', True) is True

    ref.update.assert_called_once()
    written.assert_called_once_with('owner', 'c', 'task', 'Buy water', True)


def test_undoing_a_chat_completion_unticks_the_conversations_copy(monkeypatch):
    doc, _ = _store(monkeypatch, _rows({'description': 'Buy water', 'completed': True, 'completed_at': 'then'}))
    task = {**TASK, 'completed': True}
    monkeypatch.setattr(chat_edits, 'restore', lambda uid, kind, key, expected, previous: task.update(previous))
    monkeypatch.setattr(items, 'get_action_item', lambda uid, key: dict(task))
    monkeypatch.setattr(items, 'bump_action_items_list_version', lambda uid: None)
    monkeypatch.setattr(notifications, 'sync_action_item_reminder', lambda *args, **kwargs: None)

    def undo_edit(before, after):
        payload = dict(kind='task', object_id='t', before=chat_edits.envelope(before, 'Task'))
        undo.apply_inverse('u', {**payload, 'after': chat_edits.envelope(after, 'Task')})

    # An edit that did not touch completion: its undo leaves the conversation's copy alone.
    undo_edit({'description': 'Buy water', 'completed': False}, {'description': 'Buy milk', 'completed': False})
    assert doc.done == [True] and doc.version == 0

    undo_edit({'description': 'Buy water', 'completed': False}, {'description': 'Buy water', 'completed': True})
    assert task['completed'] is False
    assert doc.done == [False] and doc.data['structured']['action_items'][0]['completed_at'] is None
