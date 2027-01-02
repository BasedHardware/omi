"""A spoken date, from the finished notes to the task app, on a loopback Firestore emulator.

firebase emulators:exec --only firestore --project demo-task-dates \
  'PYTHONPATH=backend backend/.venv/bin/pytest -q backend/tests/integration/test_task_dates_emulator.py'
"""

from datetime import datetime, timedelta, timezone
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlparse
import uuid

import fakeredis
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client, action_item_refresh as refresh_db, action_items as tasks_db, redis_db
from database.action_item_refresh_policy import protected_donor
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from models.structured import ActionItem, Structured
from testing.hermetic_network import block_outbound_network
from utils import task_sync
from utils.conversations import action_item_refresh as refresh, process_conversation as writer, task_dates
from utils.conversations import llm_input_dedupe as dedupe
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.llm import conversation_processing as notes

START = datetime.now(timezone.utc).replace(hour=10, minute=0, second=0, microsecond=0) - timedelta(days=1)
THE_DAY = (START + timedelta(days=2)).replace(hour=9)
OTHER_DAY = THE_DAY + timedelta(days=9)
WORDS = "I'll call her the day after tomorrow."
ANSWER = {'task': 1, 'words': 'the day after tomorrow', 'day': 'day after tomorrow', 'date': None, 'time': None}


@pytest.fixture(scope='session', autouse=True)
def initialize_firebase():
    """Nothing here needs Firebase."""
    yield


@pytest.fixture
def world(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if urlparse(f'//{host}').hostname not in {'localhost', '127.0.0.1', '::1'}:
        pytest.fail('This proof requires a loopback Firestore emulator')
    db = firestore.Client(project='demo-task-dates', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis(decode_responses=True))
    monkeypatch.delenv(task_dates.KILL_SWITCH_ENV, raising=False)
    uid = uuid.uuid4().hex
    user = db.collection('users').document(uid)
    user.set({'default_task_integration': 'todoist', 'time_zone': 'UTC'})
    user.collection('task_integrations').document('todoist').set({'connected': True, 'access_token': 'invented'})
    user.collection('conversations').document('c').set({'id': 'c', 'status': 'completed'})
    world = SimpleNamespace(uid=uid, user=user, asked=[], exported=[], reminded=[], jobs=[], meanwhile=None)

    class Model:
        def invoke(self, messages):
            world.asked.append(messages[-1][1])
            if world.meanwhile:
                world.meanwhile()
            return SimpleNamespace(content=json.dumps({'due': [ANSWER]}))

    async def create(**task):
        world.exported.append((task['title'], task['due_date']))
        return {'success': True, 'external_task_id': 'x1'}

    submit = writer.submit_with_context
    for module in (writer, refresh):
        monkeypatch.setattr(module, 'submit_with_context', lambda *a, **k: world.jobs.append(submit(*a, **k)))
    for quiet in ('emit_product_event', 'upsert_action_item_vectors_batch', 'delete_action_item_vectors_batch'):
        monkeypatch.setattr(writer, quiet, lambda *_a, **_k: None)
    monkeypatch.setattr(writer, 'send_action_item_data_message', lambda **m: world.reminded.append(m['due_at']))
    monkeypatch.setattr(refresh, 'dispatch_action_item_reminder', lambda **m: world.reminded.append(m['due_at']))
    monkeypatch.setattr(task_sync, 'create_task_internal', create)
    monkeypatch.setattr(task_dates, 'get_llm', lambda *_a, **_k: Model())
    world.rows = lambda: [{**row.to_dict(), 'id': row.id} for row in user.collection('action_items').stream()]

    def write(*descriptions, trigger=ProcessingTrigger.CAPTURE_END):
        # The notes stamp created_at when they are finished; the writer stamps updated_at later.
        items = [ActionItem(description=text, source_segment_ids=['s0']) for text in descriptions or ('Call Ana',)]
        prefix = SimpleNamespace(
            transcript_segment_ids=['s0'], title_people=(), transcript_body=WORDS, context=WORDS, people=()
        )
        finished = notes._finish_shaped_notes(
            Structured(title='Ana', overview='A call.', action_items=items),
            prefix,
            True,
            'UTC',
            inputs={'notes_identity': SimpleNamespace()},
        )
        segment = SimpleNamespace(id='s0', text=WORDS, start=0.0, end=5.0, is_user=True, speaker='SPEAKER_0')
        conversation = SimpleNamespace(
            id='c',
            started_at=START,
            finished_at=START,
            language='en',
            is_locked=False,
            transcript_segments=[segment],
            structured=finished,
            sync_content_revision=None,
        )
        writer._write_action_items(uid, conversation, trigger)
        for job in world.jobs:
            job.result(timeout=60)

    world.write = write
    monkeypatch.setattr(notes, 'finish_notes_contract', lambda structured, **_k: structured)
    with block_outbound_network():
        yield world
    db.close()


def test_a_new_task_gets_the_date_and_takes_it_to_the_reminder_and_the_task_app(world):
    world.write()
    [row] = world.rows()
    assert row['created_at'] < row['updated_at']  # the notes' clock, and since then a write
    assert len(world.asked) == 1 and row['due_at'] == THE_DAY
    assert world.reminded == [THE_DAY.isoformat()] and world.exported == [('Call Ana', THE_DAY)]


@pytest.mark.parametrize('added', [(), ('Pay rent',)])
def test_rewording_a_dated_task_updates_each_reminder_once(world, monkeypatch, added):
    world.user.update({'default_task_integration': None})
    world.write()
    [first] = world.rows()
    messages = []
    monkeypatch.setattr(writer, 'send_action_item_data_message', lambda **m: messages.append(m))
    world.write('Call Ana today', *added, trigger=ProcessingTrigger.USER_REPROCESS)
    assert len(world.asked) == 1
    assert [m['description'] for m in messages] == ['Call Ana today']
    assert {r['description'] for r in world.rows() if not r.get('due_at')} == set(added)
    assert next(m for m in messages if m['action_item_id'] == first['id'])['due_at'] == THE_DAY.isoformat()


def test_a_spoken_date_keeps_the_notes_checkpoint_reusable(world, monkeypatch):
    world.user.update({'default_task_integration': None})
    world.write()
    ref = world.user.collection('conversations').document('c')
    conversation = SimpleNamespace(id='c')
    prefix = {'context': WORDS}
    generate = Mock(
        return_value=Structured(
            title='Call', overview='A call.', action_items=[ActionItem(description='Call Ana today')]
        )
    )
    hashes = {}
    monkeypatch.setattr(dedupe, '_stored', lambda *_: ref.get().to_dict())
    structured = dedupe.notes(world.uid, conversation, prefix, generate, hashes)
    ref.update({'structured': structured.model_dump(), **hashes})
    world.write('Call Ana today', trigger=ProcessingTrigger.USER_REPROCESS)
    dedupe.notes(world.uid, conversation, prefix, generate, {})
    assert generate.call_count == 1
    assert 'user_action_items_revision' not in ref.get().to_dict()
    assert world.rows()[0]['due_at'] == THE_DAY

    # A date changed by the person still belongs in the notes.
    tasks_db.update_action_item(world.uid, world.rows()[0]['id'], {'due_at': OTHER_DAY})
    world.write('Call Ana today', trigger=ProcessingTrigger.USER_REPROCESS)
    assert ref.get().to_dict()['structured']['action_items'][0]['due_at'] == OTHER_DAY


def test_the_date_is_not_a_change_by_the_person(world):
    # Without a task app nothing is written after the date.
    world.user.update({'default_task_integration': None})
    world.write()
    [row] = world.rows()
    assert row['updated_at'] == row['spoken_date_at'] and not protected_donor(row, [])
    tasks_db.update_action_item(world.uid, row['id'], {'description': 'Call Ana today'})
    [row] = world.rows()
    assert row['updated_at'] > row['spoken_date_at'] and protected_donor(row, [])


def change(patch):
    return lambda world, task_id: tasks_db.update_action_item(world.uid, task_id, patch)


def conversation_is(patch):
    def apply(world, _id):
        target = patch.get('sync_merged_into')
        if target:
            world.user.collection('conversations').document(target).set(
                {'id': target, 'status': 'completed', 'transcript_segments': []}
            )
        world.user.collection('conversations').document('c').update(patch)

    return apply


@pytest.mark.parametrize(
    'act,due,exported',
    [
        (change({'description': 'Call Ana Silva'}), None, [('Call Ana Silva', None)]),
        (change({'completed': True}), None, []),
        (lambda world, task_id: tasks_db.delete_action_item(world.uid, task_id), None, []),
        (change({'due_at': OTHER_DAY}), OTHER_DAY, [('Call Ana', OTHER_DAY)]),
        (change({'apple_reminder_id': 'a1'}), None, []),
        (conversation_is({'deleted': True}), None, []),
        (conversation_is({'sync_merged_into': 'd'}), None, [('Call Ana', None)]),
        (lambda world, _id: world.user.collection('conversations').document('c').delete(), None, [('Call Ana', None)]),
        (change({'conversation_id': 'd'}), None, [('Call Ana', None)]),
    ],
    ids='edited completed deleted dated linked source-deleted source-merged source-gone moved'.split(),
)
def test_what_happens_during_the_question_stands(world, act, due, exported):
    world.meanwhile = lambda: act(world, world.rows()[0]['id'])
    world.write()
    assert len(world.asked) == 1 and [row.get('due_at') for row in world.rows() if not row.get('deleted')] in (
        [due],
        [],
    )
    assert world.exported == exported and world.reminded == []


def test_a_task_moved_without_an_edit_is_not_dated(world):
    # A merge moves tasks and leaves updated_at alone.
    world.meanwhile = (
        lambda: world.user.collection('action_items').document(world.rows()[0]['id']).update({'conversation_id': 'd'})
    )
    world.write()
    assert world.rows()[0]['due_at'] is None and world.exported == [('Call Ana', None)]


@pytest.mark.parametrize(
    'patch,expected_exported',
    [({'deleted': True}, []), ({'sync_merged_into': 'd'}, [('Call Ana', None)])],
    ids=['deleted', 'merged'],
)
def test_nothing_is_asked_about_a_conversation_that_is_gone(world, monkeypatch, patch, expected_exported):
    create = refresh_db.replace

    def then_gone(*args, **kwargs):
        ids = create(*args, **kwargs)
        conversation_is(patch)(world, None)
        return ids

    monkeypatch.setattr(refresh_db, 'replace', then_gone)
    world.write()
    assert world.asked == [] and world.exported == expected_exported


def test_nothing_leaves_when_the_conversation_is_deleted_during_the_question(world):
    world.write('Buy bread')
    world.exported.clear(), world.reminded.clear(), world.jobs.clear()
    marker = world.user.collection(TOMBSTONES).document('c')
    world.meanwhile = lambda: marker.set({'deleted_at': datetime.now(timezone.utc)})
    # The marker comes first and the rows go later, so the task itself still looks deliverable.
    world.write('Buy bread', 'Call Ana', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert len(world.asked) == 2 and world.exported == [] and world.reminded == []
    assert next(row for row in world.rows() if row['description'] == 'Call Ana')['due_at'] is None


def test_nothing_leaves_when_a_first_conversation_is_deleted_during_the_question(world):
    marker = world.user.collection(TOMBSTONES).document('c')
    world.meanwhile = lambda: marker.set({'deleted_at': datetime.now(timezone.utc)})
    world.write()
    assert len(world.asked) == 1 and world.exported == [] and world.reminded == []
    assert world.rows()[0]['due_at'] is None


@pytest.mark.parametrize(
    'trigger',
    [ProcessingTrigger.USER_REPROCESS, ProcessingTrigger.SERVER_RECOVERY, ProcessingTrigger.MERGE],
)
def test_rewrites_do_not_ask_and_leave_the_old_dates(world, trigger):
    world.user.update({'default_task_integration': None})  # An export would make it the person's.
    world.write('Call Ana')
    [first] = world.rows()
    rows = lambda: {row['description']: row for row in world.rows()}
    merged = trigger is ProcessingTrigger.MERGE
    reworded = 'Call Ana' if merged else 'Call Ana today'
    # Twice: the second time the notes have written the first task anew.
    for said, added in ((reworded, 'Pay the rent'), ('Call Ana', 'Mow the lawn')):
        world.asked.clear(), world.reminded.clear(), world.jobs.clear()
        world.write(said, added, trigger=trigger)
        assert not world.asked
        kept = rows()[said]
        assert (kept['id'], kept['due_at'], kept['due_confidence']) == (first['id'], THE_DAY, 1.0)
        assert not rows()[added].get('due_at') and world.reminded == ([] if merged else [THE_DAY.isoformat()])
    # The date is no touch, so a reprocess took the task it left out away. What the person touches stays.
    assert ('Pay the rent' in rows()) == merged  # A manual merge only adds new tasks.
    tasks_db.update_action_item(world.uid, first['id'], {'completed': True})
    world.write('Mow the lawn', trigger=trigger)
    assert rows()['Call Ana']['completed'] and rows()['Call Ana']['due_at'] == THE_DAY


@pytest.mark.parametrize('trigger', [ProcessingTrigger.USER_REPROCESS, ProcessingTrigger.MERGE])
def test_manual_processing_leaves_even_the_first_task_undated(world, trigger):
    world.write(trigger=trigger)
    assert not world.asked and not world.reminded and not world.rows()[0].get('due_at')
    assert world.exported == [('Call Ana', None)]


@pytest.mark.parametrize('trigger', [ProcessingTrigger.CAPTURE_END, ProcessingTrigger.SYNC_UPDATE])
def test_switch_off_skips_the_model_and_delivers_without_a_date(world, monkeypatch, trigger):
    monkeypatch.setenv('SPOKEN_TASK_DATES_ENABLED', 'false')
    model = Mock()
    monkeypatch.setattr(task_dates, 'get_llm', model)
    world.write(trigger=trigger)
    model.assert_not_called()
    assert not world.reminded and not world.rows()[0].get('due_at')
    assert world.exported == [('Call Ana', None)]


def test_a_task_that_a_later_sync_adds(world):
    world.write('Buy bread')
    world.asked.clear(), world.exported.clear(), world.reminded.clear(), world.jobs.clear()
    world.write('Buy bread', 'Call Ana', trigger=ProcessingTrigger.SYNC_UPDATE)
    assert len(world.asked) == 1 and 'Buy bread' not in world.asked[0]
    assert world.exported == [('Call Ana', THE_DAY)] and world.reminded == [THE_DAY.isoformat()]

    # Edited between its creation and the question: it is not the version that was written.
    claim = refresh_db.claim_delivery

    def edited(uid, conversation_id, ids):
        rows = claim(uid, conversation_id, ids)
        tasks_db.update_action_item(uid, rows[0]['id'], {'description': 'Pay the rent now'})
        return rows

    world.asked.clear(), world.exported.clear(), world.jobs.clear()
    refresh_db.claim_delivery = edited
    try:
        world.write('Buy bread', 'Call Ana', 'Pay rent', trigger=ProcessingTrigger.SYNC_UPDATE)
    finally:
        refresh_db.claim_delivery = claim
    assert world.asked == [] and world.exported == [('Pay the rent now', None)]


def test_a_date_the_owner_set_stays_on_the_next_rewording(world):
    world.user.update({'default_task_integration': None})
    world.write()
    [row] = world.rows()
    tasks_db.update_action_item(world.uid, row['id'], {'due_at': OTHER_DAY})
    world.write('Call Ana today', trigger=ProcessingTrigger.USER_REPROCESS)
    [after] = world.rows()
    assert (after['id'], after['description'], after['due_at']) == (row['id'], 'Call Ana', OTHER_DAY)
    assert len(world.asked) == 1
