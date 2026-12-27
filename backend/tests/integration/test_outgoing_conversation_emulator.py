"""What an app or a recap gets of conversations that a real database keeps, when nothing was deleted from them.

Run: firebase emulators:exec --only firestore --project demo-app-reads \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-app-reads .venv/bin/python -m pytest \\
      tests/integration/test_outgoing_conversation_emulator.py"
"""

import copy
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from database import _client, conversations as conversations_db
from models.conversation import AppResult, Conversation
from models.conversation_photo import ConversationPhoto
from models.structured import ActionItem, Event, Structured
from models.transcript_segment import TranscriptSegment
from utils.app_integrations import _delivery_payload
from utils.conversations.action_item_extraction import keep_only
from utils.conversations.outgoing import as_sent
from utils.other import recap_window

AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
TASKS = 2000


@pytest.fixture
def user():
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')
    client = _client.get_firestore_client()
    user = client.collection('users').document('app-sends-' + uuid4().hex[:12])
    user.set({'time_zone': 'UTC'})
    try:
        yield user
    finally:
        client.recursive_delete(user)


def _made(at=AT, **fields):
    """A conversation as its sender made it, before anything was stored."""
    return Conversation(
        id=uuid4().hex,
        created_at=AT,
        started_at=at,
        finished_at=at + timedelta(minutes=1),
        source='external_integration',
        # The database gives a title of its own to a conversation whose title says nothing.
        structured=Structured(
            title='Planning the garden fence',
            overview='A plan for the fence.',
            action_items=[
                ActionItem(description=said, due_at=at, owner_name=owner, source_segment_ids=['line'])
                for said, owner in (('Buy wood', 'Alex'), ('Buy wood', 'Sam'), ('Paint it', 'Alex'))
            ],
            events=[Event(title='Delivery', start=at)],
        ),
        transcript_segments=[TranscriptSegment(text='We plan the garden fence.', is_user=True, start=0, end=3)],
        **fields,
    )


@pytest.mark.parametrize('level', [None, 'standard', 'enhanced'])
@pytest.mark.parametrize('zone', [timezone.utc, timezone(timedelta(hours=5, minutes=30)), None])
def test_a_stored_conversation_is_sent_in_the_form_its_sender_holds(user, level, zone):
    user.set({'data_protection_level': level}, merge=True)
    at = AT.astimezone(zone) if zone else AT.replace(tzinfo=None)
    conversation = _made(at, apps_results=[AppResult(app_id='first', content='synthetic')])
    conversation.apps_results.append(AppResult(app_id='later', content='synthetic'))
    conversations_db.upsert_conversation_with_lifecycle(user.id, conversation.dict())
    # The database gives photos by id. A merge puts them in the order in which they were taken.
    conversation.photos = [ConversationPhoto(id=name, base64=name, created_at=at) for name in ('z', 'a')]
    conversations_db.store_conversation_photos(user.id, conversation.id, conversation.photos)
    # Its sender leaves out the task of somebody else after it was stored.
    keep_only(conversation, [conversation.structured.action_items[n] for n in (2, 0)])
    held = copy.deepcopy(_delivery_payload(conversation))
    assert held['started_at'] == at.isoformat()
    stored = conversations_db.get_conversation(user.id, conversation.id)
    assert stored['updated_at'] and conversation.updated_at is None
    sent = _delivery_payload(as_sent(user.id, conversation))
    assert {name: sent[name] for name in sent if sent[name] != held[name]} == {}
    assert sent == held
    # The owner corrects the line that both tasks of Alex, and the one that was left out, come from.
    lines = conversations_db.summary_source_reference_invalidations(stored['structured'], 'line')
    user.collection('conversations').document(conversation.id).update(lines)
    tasks = _delivery_payload(as_sent(user.id, conversation))['structured']['action_items']
    assert tasks == [{**task, 'source_segment_ids': []} for task in held['structured']['action_items']]


def test_a_recap_of_as_many_tasks_as_it_can_list_is_made(user):
    client = _client.get_firestore_client()
    writer = client.bulk_writer()
    rows = user.collection('conversations')
    whole = dict(created_at=AT, started_at=AT, finished_at=AT + timedelta(minutes=1), status='completed', source='omi')
    line = dict(id='line', start=0, end=1, is_user=True, text='synthetic')
    whole.update(discarded=False, structured={'title': 'synthetic'}, transcript_segments=[line])
    for n in range(TASKS):
        card, source = f'card{n:04}', f'source{n:04}'
        claim = dict(conversation_id=card, start=whole['started_at'], end=whole['finished_at'])
        writer.set(rows.document(card), {**whole, 'id': card, 'v3_derived': True, 'v3_recording_ids': [source]})
        writer.set(rows.document(source), {**whole, 'id': source, 'recording': True, 'claims': [claim]})
    # A deletion of long ago, so that no marker can be taken as missing without a look.
    writer.set(user.collection('deleted_conversations').document('unrelated'), {'deleted_at': AT})
    writer.close()
    tasks = [{'id': str(n), 'conversation_id': f'card{n:04}'} for n in range(TASKS)]
    assert recap_window.tasks_as_shown(user.id, tasks) == tasks
