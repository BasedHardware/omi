"""Routes, tools and lists that open one conversation find nothing once it has a deletion marker, on a real database.

A delete commits the marker first and may stop there, so the row of a deleted conversation can still be stored.

Run: firebase emulators:exec --only firestore --project demo-live-reads \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-live-reads ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest tests/integration/test_live_conversation_reads_emulator.py"
"""

import os
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from database import _client, chat_edits, conversation_markers, processing_attention
from database import conversations as conversations_db, folders as folders_db
from database.conversation_markers import ConversationMarkersUnavailable
from models.speaker_tag_prompts import SpeakerTagPrompt, SpeakerTagPromptAnswerRequest
from routers import developer, folders, frame_requests, screen_frames, users
from utils import dream_report, review
from utils.agent_capabilities import reads
from utils.agent_capabilities.errors import AgentRecordUnavailable
from utils.conversations import historical_summary
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.list_budget import ListReadBudgetExhausted
from utils.retrieval.tools import edit_tools
from utils.speaker_tag_prompts import service

NOW = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
BOTH = pytest.mark.parametrize('state', ['deleted', 'unknown'])


def _row(cid, **fields):
    segments = [
        {'id': 's1', 'text': 'Buy the tent', 'start': 0.0, 'end': 2.0, 'speaker': 'SPEAKER_00', 'speaker_id': 0}
    ]
    return {
        'id': cid,
        'status': 'completed',
        'created_at': NOW,
        'started_at': NOW,
        'finished_at': NOW,
        'structured': {'title': 'Camping', 'overview': 'A tent'},
        'transcript_segments': [{**segment, 'is_user': False, 'person_id': None} for segment in segments],
        **fields,
    }


class World:
    """An owner with the conversations ``c1``, whose state changes, and ``c2``, which stays."""

    def __init__(self, client, monkeypatch):
        self.user = client.collection('users').document('live-reads-' + uuid4().hex[:12])
        self.uid, self._monkeypatch = self.user.id, monkeypatch

    def row(self, cid='c1'):
        return self.user.collection('conversations').document(cid)

    def stored(self):
        """Everything of this owner, to see that nothing was written."""
        rows = {'': self.user.get().to_dict()}
        for collection in self.user.collections():
            rows |= {snapshot.reference.path: snapshot.to_dict() for snapshot in collection.stream()}
        return rows

    def becomes(self, state):
        if state == 'deleted':
            self.user.collection('deleted_conversations').document('c1').set({'conversation_id': 'c1'})
        elif state == 'unknown':
            self.check_fails(ConversationMarkersUnavailable('down'))

    def check_fails(self, error):
        checked = conversation_markers.deleted_ids

        def deleted_ids(uid, ids, **kwargs):
            if 'c1' in ids:
                raise error
            return checked(uid, ids, **kwargs)

        self._monkeypatch.setattr(conversation_markers, 'deleted_ids', deleted_ids)


@pytest.fixture
def world(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')
    client = _client.get_firestore_client()
    world = World(client, monkeypatch)
    world.user.set({'time_zone': 'UTC', 'data_protection_level': 'standard'})
    for cid in ('c1', 'c2'):
        world.row(cid).set(_row(cid))
    world.user.collection('folders').document('f').set({'id': 'f', 'name': 'Trips', 'created_at': NOW})
    try:
        yield world
    finally:
        client.recursive_delete(world.user)


# Every route that answers its owner


def _move(uid):
    return folders.move_conversation_to_folder('c1', folders.MoveConversationRequest(folder_id='f'), uid=uid)


def _bulk_move(uid):
    return folders.bulk_move_conversations('f', folders.BulkMoveConversationsRequest(conversation_ids=['c1']), uid=uid)


def _developer_update(uid):
    return developer.update_conversation_endpoint('c1', developer.UpdateConversationRequest(title='New'), uid=uid)


def _frames(uid):
    return {'id': screen_frames._get_owned_conversation(uid, 'c1')['id']}


def _photo(uid):
    return frame_requests.get_conversation_photo_image('c1', 'p1', uid=uid)


def _followup(uid):
    return users.delete_followup_question_endpoint('c1', uid=uid)


def _summary(uid):
    return historical_summary.open_summary(uid, 'c1')


def _answer(call, uid):
    """The answer of the app, with its own handlers for a refused read."""
    app = FastAPI()
    register_account_gate_handlers(app)
    app.add_api_route('/', lambda: call(uid))
    with TestClient(app, raise_server_exceptions=False) as http:
        return http.get('/')


@BOTH
@pytest.mark.parametrize('call', [_move, _bulk_move, _developer_update, _frames, _photo, _followup, _summary])
def test_a_route_answers_404_for_a_deleted_one_and_503_if_nobody_knows(world, state, call):
    world.becomes(state)
    before = world.stored()
    response = _answer(call, world.uid)
    assert response.status_code == {'deleted': 404, 'unknown': 503}[state], response.text
    if state == 'unknown':
        assert int(response.headers['Retry-After']) > 0
    assert world.stored() == before


@pytest.mark.parametrize('call', [_move, _bulk_move, _frames])
def test_a_route_finds_a_living_one(world, call):
    assert _answer(call, world.uid).status_code == 200
    if call is not _frames:
        assert world.row().get(['folder_id']).to_dict() == {'folder_id': 'f'}


@pytest.mark.parametrize(
    'call, module, name',
    [
        (_move, folders_db, 'move_conversation_to_folder'),
        (_developer_update, conversations_db, 'update_conversation_title'),
    ],
    ids=['folder', 'title'],
)
def test_a_deletion_during_a_change_is_the_answer(world, monkeypatch, call, module, name):
    """The route reads the conversation again for its answer."""
    write = getattr(module, name)

    def written(*args, **kwargs):
        world.becomes('deleted')
        return write(*args, **kwargs)

    monkeypatch.setattr(module, name, written)
    assert _answer(call, world.uid).status_code == 404


@BOTH
def test_a_deletion_during_a_summary_ends_it(world, monkeypatch, state):
    ended = []
    monkeypatch.setattr(processing_attention, 'finish', lambda uid, operation, result: ended.append(result))
    monkeypatch.setattr(historical_summary, 'release', ended.append)
    world.becomes(state)
    with pytest.raises(HTTPException) as refusal:
        historical_summary._reread(world.uid, 'c1', {}, ['slot'])
    assert refusal.value.status_code == {'deleted': 404, 'unknown': 503}[state]
    assert ended == ['failed', ['slot']]


@pytest.mark.parametrize('state', ['living', 'deleted', 'unknown'])
def test_shared_pictures_go_with_the_conversation(world, monkeypatch, state):
    world.row().update({'visibility': 'shared'})
    monkeypatch.setattr(screen_frames.redis_db, 'get_conversation_uid', lambda _: world.uid)
    monkeypatch.setattr(screen_frames.enforcement, 'build_frame_set_response', lambda *_: 'pictures')
    world.becomes(state)
    if state == 'unknown':
        with pytest.raises(HTTPException) as refusal:
            screen_frames.get_shared_conversation_screenshots('c1')
        assert refusal.value.status_code == 503
    else:
        expected = {'living': 'pictures', 'deleted': screen_frames.EMPTY_FRAME_SET}[state]
        assert screen_frames.get_shared_conversation_screenshots('c1') == expected


# Writes check inside their transaction


@pytest.mark.parametrize('marker', [None, 'c1', 'former'])
def test_a_chat_edit_of_a_deleted_conversation_writes_nothing(world, marker):
    world.row().update({'id': 'former'})
    expected = chat_edits.encode({'structured': _row('c1')['structured']})
    if marker:
        world.user.collection('deleted_conversations').document(marker).set({'conversation_id': marker})
        with pytest.raises(PermissionError, match='unavailable'):
            chat_edits.apply_update(world.uid, 'conversation', 'c1', expected, {'user_title': 'New'})
    else:
        chat_edits.apply_update(world.uid, 'conversation', 'c1', expected, {'user_title': 'New'})
    assert world.row().get().to_dict().get('user_title') == (None if marker else 'New')


@BOTH
def test_the_chat_edit_tool_says_so(world, state):
    world.becomes(state)
    config = {'configurable': {'user_id': world.uid}}
    answer = edit_tools.update_conversation.func('c1', 'The name was wrong', 'New', config=config)
    assert {'deleted': 'conversation_not_found', 'unknown': 'conversation_unavailable'}[state] in answer


# Lists of the owner's review and the agent's tools leave out one item


def _prompt(cid):
    return SpeakerTagPrompt.model_construct(
        id=f'prompt-{cid}',
        conversation_id=cid,
        segment_ids=['s1'],
        excerpt='Buy the tent',
        conversation_title='Camping',
        clip_start=0,
        clip_end=2,
        candidates=[],
    )


@BOTH
def test_a_speaker_question_waits_alone(world, monkeypatch, state):
    monkeypatch.setattr(review.speakers, 'get_prompts', lambda _: NS(prompts=[_prompt('c1'), _prompt('c2')]))
    ids = lambda: {item.item_id for item in review.get_items(world.uid).items}
    assert ids() == {'speaker:prompt-c1', 'speaker:prompt-c2'}
    world.becomes(state)
    assert ids() == {'speaker:prompt-c2'}


def test_a_task_question_quotes_only_a_living_conversation(world):
    candidate = NS(
        candidate_id='task-c1',
        workstream_id=None,
        created_at=NOW,
        task_change=NS(description='Buy the tent', due_at=None),
        evidence_refs=[NS(kind=NS(value='conversation'), id='c1', transcript_segment_ids=['s1'])],
    )
    assert review._task_item(world.uid, candidate).quote == 'Buy the tent'
    world.becomes('deleted')
    assert review._task_item(world.uid, candidate).quote is None
    world.becomes('unknown')
    kept = []
    with review._left_out_if_unchecked():
        kept.append(review._task_item(world.uid, candidate))
    assert kept == []


@BOTH
def test_a_spelling_question_waits_alone(world, monkeypatch, state):
    """It opens the conversation again, after the list of questions was made."""
    items = [review._speaker_item(world.uid, _prompt(cid)) for cid in ('c1', 'c2')]
    read = []

    def enrich(item, source, *, load_conversation):
        read.append(load_conversation(item.speaker.conversation_id))
        return item

    monkeypatch.setattr(review, '_sources', lambda _: [(item, {}, 'v') for item in items])
    monkeypatch.setattr(review, 'enrich_spelling', enrich)
    world.becomes(state)
    offered = {item.item_id for item in review.get_items(world.uid).items}
    assert offered == {'speaker:prompt-c2'} | ({'speaker:prompt-c1'} if state == 'deleted' else set())
    assert [row and row['id'] for row in read] == ([None, 'c2'] if state == 'deleted' else ['c2'])


def test_an_agent_reads_no_deleted_conversation(world):
    ref = 'conversations/c1'
    assert reads.preview_record(world.uid, ref)['structured']['title'] == 'Camping'
    world.becomes('deleted')
    assert reads.preview_record(world.uid, ref) is None and reads.read_record(world.uid, ref) is None
    world.becomes('unknown')
    for read in (reads.preview_record, reads.read_record):
        with pytest.raises(AgentRecordUnavailable) as refusal:
            read(world.uid, ref)
        assert reads.search_hydration_unavailable(refusal.value) and reads.unavailable_is_transient(refusal.value)


def test_an_agent_out_of_time_is_told_so(world):
    exhausted = ConversationMarkersUnavailable()
    exhausted.__cause__ = ListReadBudgetExhausted('deadline')
    world.check_fails(exhausted)
    with pytest.raises(ListReadBudgetExhausted):
        reads.read_record(world.uid, 'conversations/c1')


def test_a_report_of_the_agent_names_no_conversation_it_cannot_check(world):
    edit = {'key': 'k', 'kind': 'title', 'target': 'conversations/c1', 'before': 'a', 'after': 'b'}
    source = {'proposed': {'edits': [edit]}, 'outcomes': [{'key': 'k', 'status': 'applied'}]}
    report = lambda: str(dream_report.project_run(world.uid, 'run', {'created_at': NOW, 'source': source}))
    assert 'Camping' in report()
    world.becomes('unknown')
    assert 'Deleted item' in report() and 'Camping' not in report()


# Answers about a voice


def _voice(kind, answer, **fields):
    return SpeakerTagPromptAnswerRequest(
        prompt_id='p',
        conversation_id='c1',
        segment_ids=['s1'],
        speaker_id=0,
        kind=kind,
        origin='unnamed',
        answer=answer,
        **fields,
    )


@pytest.mark.parametrize('answer, state', [('skip', 'deleted'), ('me', 'deleted'), ('skip', 'unknown')])
def test_an_answer_about_a_voice_of_a_deleted_conversation_records_nothing(world, answer, state):
    world.becomes(state)
    before = world.stored()
    refused = service.StaleOwnerConfirmation if state == 'deleted' else ConversationMarkersUnavailable
    with pytest.raises(refused):
        service.apply_answer(world.uid, _voice('owner_check', answer, evidence_id='e'))
    assert world.stored() == before


def test_a_name_for_a_voice_waits_until_the_conversation_can_be_checked(world):
    world.becomes('unknown')
    before = world.stored()
    with pytest.raises(ConversationMarkersUnavailable):
        service.apply_answer(world.uid, _voice('identify', 'skip'))
    assert world.stored() == before
