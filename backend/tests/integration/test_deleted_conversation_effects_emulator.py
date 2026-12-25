"""Nothing is derived from a conversation its owner deleted while a notes run was still busy.

    firebase emulators:exec --only firestore 'cd backend && python -m pytest \
      tests/integration/test_deleted_conversation_effects_emulator.py -m integration'
"""

import os
import uuid
from datetime import datetime, timezone

import pytest

from database import action_items, conversation_tombstones
from database._client import get_firestore_client
from database.conversation_effect_fence import ConversationEffectFenced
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
