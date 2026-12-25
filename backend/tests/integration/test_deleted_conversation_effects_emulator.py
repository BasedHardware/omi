"""Nothing is derived from a conversation its owner deleted while a notes run was still busy.

    firebase emulators:exec --only firestore 'cd backend && python -m pytest \
      tests/integration/test_deleted_conversation_effects_emulator.py -m integration'
"""

import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from database import action_items, conversation_tombstones
from database._client import get_firestore_client
from database.conversation_effect_fence import ConversationEffectFenced
from utils.conversations import process_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.memory.memory_service import MemoryService

pytestmark = pytest.mark.integration


@pytest.fixture
def user():
    if not os.getenv('FIRESTORE_EMULATOR_HOST'):
        pytest.skip('needs the Firestore emulator')
    return get_firestore_client().collection('users').document(f'late-effects-{uuid.uuid4().hex}')


def _delete(user):
    user.collection(conversation_tombstones.COLLECTION).document('c').set({'conversation_id': 'c'})


@pytest.mark.parametrize('deleted', [False, True])
def test_extracted_tasks_need_their_conversation(user, deleted):
    if deleted:
        _delete(user)
    task = {'description': 'Buy paint', 'completed': False, 'conversation_id': 'c', 'source': 'conversation'}
    created = action_items.create_action_items_batch(user.id, [task])
    # A task the person typed belongs to them, not to the conversation it links to.
    typed = action_items.create_action_items_batch(user.id, [{**task, 'source': 'manual'}])
    assert len(created) == (0 if deleted else 1) and len(typed) == 1
    assert {row.id for row in user.collection('action_items').stream()} == {*created, *typed}


@pytest.mark.parametrize('deleted', [False, True])
def test_extracted_memories_need_their_conversation(user, deleted):
    if deleted:
        _delete(user)
    now = datetime.now(timezone.utc)
    memory = {
        'id': 'm',
        'uid': user.id,
        'content': 'Likes green paint.',
        'category': 'interesting',
        'created_at': now,
        'updated_at': now,
        'conversation_id': 'c',
        'memory_tier': 'short_term',
        'evidence': [
            {
                'evidence_id': 'e',
                'source_type': 'conversation',
                'source_id': 'c',
                'conversation_id': 'c',
                'source_version': 'v1',
                'source_state': 'active',
            }
        ],
    }
    service = MemoryService(db_client=get_firestore_client())
    if deleted:
        with pytest.raises(ConversationEffectFenced):
            service.replace_conversation_memories(user.id, 'c', [memory])
    else:
        service.replace_conversation_memories(user.id, 'c', [memory])
    assert len(list(user.collection('memory_items').stream())) == (0 if deleted else 1)


@pytest.mark.parametrize('trigger', [ProcessingTrigger.SYNC_UPDATE, ProcessingTrigger.USER_REPROCESS])
@pytest.mark.parametrize('others', [[], ['Call the plumber']], ids=['its only task', 'one of two'])
@pytest.mark.parametrize('change', ['deleted', 'reworded'])
def test_later_notes_do_not_repeat_a_task_a_person_deleted_or_reworded(user, monkeypatch, trigger, others, change):
    monkeypatch.setattr(process_conversation, '_deliver_written_action_items', lambda *args: None)
    monkeypatch.setattr(process_conversation, 'upsert_action_item_vectors_batch', lambda *args: None)
    monkeypatch.setattr(process_conversation, 'delete_action_item_vectors_batch', lambda *args: None)
    user.collection('conversations').document('c').set({'id': 'c', 'sync_content_revision': 1})

    def notes(trigger):
        tasks = [
            {'description': text, 'completed': False, 'conversation_id': 'c', 'source': 'conversation'}
            for text in ['Buy paint', *others]
        ]
        monkeypatch.setattr(process_conversation, 'action_items_for_write', lambda *args: tasks)
        conversation = SimpleNamespace(id='c', sync_content_revision=1)
        process_conversation._write_action_items(user.id, conversation, trigger)

    notes(ProcessingTrigger.CAPTURE_END)
    paint = next(row for row in user.collection('action_items').stream() if row.get('description') == 'Buy paint')
    if change == 'deleted':
        action_items.delete_action_item(user.id, paint.id)
    else:
        action_items.update_action_item(user.id, paint.id, {'description': 'Ask Kim about colours'})
    left = others + (['Ask Kim about colours'] if change == 'reworded' else [])
    for _ in range(2):
        notes(trigger)
        rows = [row.to_dict() for row in user.collection('action_items').stream()]
        assert sorted(row['description'] for row in rows) == sorted(left)


@pytest.mark.parametrize('change', ['finished', 'deleted'])
def test_new_notes_respect_a_change_made_after_they_listed_the_tasks(user, monkeypatch, change):
    monkeypatch.setattr(process_conversation, '_deliver_written_action_items', lambda *args: None)
    monkeypatch.setattr(process_conversation, 'delete_action_item_vectors_batch', lambda *args: None)
    user.collection('conversations').document('c').set({'id': 'c'})
    task = {'description': 'Buy paint', 'completed': False, 'conversation_id': 'c', 'source': 'conversation'}
    [paint] = action_items.create_action_items_batch(user.id, [task])
    listed = action_items.get_action_items_by_conversation

    def list_then_change(*args, **kwargs):
        rows = listed(*args, **kwargs)
        if change == 'finished':
            action_items.update_action_item(user.id, paint, {'completed': True})
        else:
            action_items.delete_action_item(user.id, paint)
        return rows

    monkeypatch.setattr(action_items, 'get_action_items_by_conversation', list_then_change)
    monkeypatch.setattr(process_conversation, 'action_items_for_write', lambda *args: [dict(task)])
    process_conversation._write_action_items(user.id, SimpleNamespace(id='c'), ProcessingTrigger.USER_REPROCESS)
    rows = [(row.id, row.get('completed')) for row in user.collection('action_items').stream()]
    assert rows == ([(paint, True)] if change == 'finished' else [])
