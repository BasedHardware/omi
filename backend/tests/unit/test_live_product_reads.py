"""One read of one conversation finds nothing once the conversation has a deletion marker."""

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from database import _client, chat_edits, conversation_markers, conversation_mutations
from database.conversation_markers import ConversationMarkersUnavailable
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.conversations.layer import read_live_product
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.list_budget import ListReadBudgetExhausted

BACKEND = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
BOTH = pytest.mark.parametrize('state', ['deleted', 'unknown'])


class Markers:
    """The marker collection of one owner."""

    def __init__(self, *ids, down=False):
        self.ids, self.down, self.asked = set(ids), down, []

    def collection(self, *_):
        return self

    def document(self, key):
        return NS(id=key, collection=self.collection)

    def get_all(self, refs, **_):
        self.asked.append([ref.id for ref in refs])
        if self.down:
            raise ServiceUnavailable('down')
        return [NS(id=ref.id, exists=ref.id in self.ids) for ref in refs]


def _row(**fields):
    segments = [
        {'id': 's1', 'text': 'Buy the tent', 'start': 0.0, 'end': 2.0, 'speaker': 'SPEAKER_00', 'is_user': True}
    ]
    return {
        'id': 'c1',
        'status': 'completed',
        'created_at': NOW,
        'started_at': NOW,
        'finished_at': NOW,
        'structured': {'title': 'Camping', 'overview': 'A tent'},
        'transcript_segments': segments,
        **fields,
    }


@pytest.fixture
def world(monkeypatch):
    """A conversation whose row is still there. ``world.state`` says what the marker check answers."""
    from database import conversations

    world = NS(state='living', row=_row())

    def deleted_ids(uid, ids, **_):
        assert uid == 'owner'
        if world.state == 'unknown':
            raise ConversationMarkersUnavailable('down')
        return {'c1'} & set(ids) if world.state == 'deleted' else set()

    monkeypatch.setattr(conversation_markers, 'deleted_ids', deleted_ids)
    monkeypatch.setattr(conversations, 'get_conversation', lambda uid, cid, **_: dict(world.row))
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda uid, cid, **_: dict(world.row))
    return world


def _refused(state, call):
    """The answer of the app to a refused read."""
    app = FastAPI()
    register_account_gate_handlers(app)
    app.add_api_route('/', lambda: call())
    with TestClient(app, raise_server_exceptions=False) as http:
        response = http.get('/')
    assert response.status_code == {'deleted': 404, 'unknown': 503}[state], response.text
    if state == 'unknown':
        assert int(response.headers['Retry-After']) > 0


# The reader itself


@pytest.mark.parametrize(
    'stored,marker,asked',
    [
        ('c1', None, ['c1']),
        ('c1', 'c1', ['c1']),
        ('former', 'c1', ['c1', 'former']),
        ('former', 'former', ['c1', 'former']),
        (None, 'c1', ['c1']),
        ('a/b', None, ['c1']),
        (7, None, ['c1']),
    ],
)
def test_a_marker_counts_under_both_ids(stored, marker, asked):
    markers = Markers(*filter(None, [marker]))
    row = {'id': stored, 'title': 'Camping'}
    found = read_live_product(lambda uid, cid, **_: row, 'owner', 'c1', firestore_client=markers)
    assert found == (None if marker else row)
    assert markers.asked == [asked]


@pytest.mark.parametrize('row', [None, {'id': 'c1', 'recording': True}, {'id': 'c1', 'deleted': True}])
def test_a_row_that_is_no_conversation_costs_no_second_read(row):
    markers = Markers()
    assert not read_live_product(lambda uid, cid, **_: row, 'owner', 'c1', firestore_client=markers)
    assert markers.asked == []


def test_an_unanswered_check_is_an_error_and_not_an_answer():
    with pytest.raises(ConversationMarkersUnavailable):
        read_live_product(lambda uid, cid, **_: {'id': 'c1'}, 'owner', 'c1', firestore_client=Markers(down=True))


def test_a_projection_also_asks_for_the_stored_id():
    seen = {}

    def reader(uid, cid, *, field_paths, firestore_client):
        seen['fields'] = field_paths
        return {'id': 'former'}

    fields = ['structured.title']
    assert not read_live_product(reader, 'owner', 'c1', field_paths=fields, firestore_client=Markers('former'))
    assert {'id', 'deleted', 'recording', 'structured.title'} <= set(seen['fields']) and fields == ['structured.title']


# Every route that answers its owner


def _move(cid='c1'):
    from routers import folders

    return folders.move_conversation_to_folder(cid, folders.MoveConversationRequest(folder_id=None), uid='owner')


def _bulk_move():
    from routers import folders

    request = folders.BulkMoveConversationsRequest(conversation_ids=['c1'])
    return folders.bulk_move_conversations('f', request, uid='owner')


def _developer_update():
    from routers import developer

    return developer.update_conversation_endpoint('c1', developer.UpdateConversationRequest(title='New'), uid='owner')


def _frames():
    from routers import screen_frames

    return screen_frames._get_owned_conversation('owner', 'c1')


def _photo():
    from routers import frame_requests

    return frame_requests.get_conversation_photo_image('c1', 'p1', uid='owner')


def _followup():
    from routers import users

    return users.delete_followup_question_endpoint('c1', uid='owner')


def _summary():
    from utils.conversations import historical_summary

    return historical_summary.open_summary('owner', 'c1')


@BOTH
@pytest.mark.parametrize('call', [_move, _bulk_move, _developer_update, _frames, _photo, _followup, _summary])
def test_a_route_answers_404_for_a_deleted_one_and_503_if_nobody_knows(world, monkeypatch, state, call):
    from database import folders as folders_db

    def written(*args, **kwargs):
        raise AssertionError('written')

    monkeypatch.setattr(folders_db, 'get_folder', lambda *_: {'id': 'f'})
    monkeypatch.setattr(folders_db, 'move_conversation_to_folder', written)
    monkeypatch.setattr(folders_db, 'bulk_move_conversations_to_folder', written)
    monkeypatch.setattr('database.conversations.update_conversation_title', written)
    monkeypatch.setattr('database.conversations.get_conversation_photos', written)
    monkeypatch.setattr('routers.users.followup_question_prompt', written)
    world.state = state
    _refused(state, call)


def test_the_picture_route_finds_a_living_conversation(world):
    """Its check may not turn a programming error into an answer that nobody can explain."""
    assert _frames()['id'] == 'c1'


def test_a_deletion_during_a_summary_ends_it(world, monkeypatch):
    from utils.conversations import historical_summary as hs

    finished, released = [], []
    monkeypatch.setattr(hs.attention_db, 'finish', lambda uid, operation, result: finished.append(result))
    monkeypatch.setattr(hs, 'release', released.append)
    for state, status in (('deleted', 404), ('unknown', 503)):
        world.state = state
        with pytest.raises(HTTPException) as refusal:
            hs._reread('owner', 'c1', {}, ['slot'])
        assert refusal.value.status_code == status
    assert finished == ['failed'] * 2 and released == [['slot']] * 2


def test_shared_pictures_go_with_the_conversation(world, monkeypatch):
    from routers import screen_frames

    world.row = _row(visibility='shared')
    monkeypatch.setattr(screen_frames.redis_db, 'get_conversation_uid', lambda _: 'owner')
    monkeypatch.setattr(screen_frames, 'account_deletion_blocks_user_work', lambda _: False)
    monkeypatch.setattr(screen_frames, 'pairing_allows', lambda *_: True)
    monkeypatch.setattr(screen_frames, 'project_card', lambda uid, cid, row: row)
    monkeypatch.setattr(screen_frames.screen_frames_db, 'get_conversation_screenshot_sharing_enabled', lambda _: True)
    monkeypatch.setattr(screen_frames.users_db, 'get_meeting_note_screenshots_enabled', lambda _: True)
    monkeypatch.setattr(screen_frames.enforcement, 'build_frame_set_response', lambda *_: 'pictures')
    assert screen_frames.get_shared_conversation_screenshots('c1') == 'pictures'
    world.state = 'deleted'
    assert screen_frames.get_shared_conversation_screenshots('c1') == screen_frames.EMPTY_FRAME_SET
    world.state = 'unknown'
    with pytest.raises(HTTPException) as refusal:
        screen_frames.get_shared_conversation_screenshots('c1')
    assert refusal.value.status_code == 503


# Writes check inside their transaction


@pytest.fixture
def strict(monkeypatch):
    db = StrictFirestore()
    db.rows[('users', 'owner', 'conversations', 'c1')] = _row(id='former')
    monkeypatch.setattr(_client, '_firestore_client', db)
    return db


@pytest.mark.parametrize('marker', ['c1', 'former'])
def test_a_chat_edit_of_a_deleted_conversation_writes_nothing(strict, marker):
    before = dict(strict.rows)
    expected = chat_edits.encode({'structured': _row()['structured']})
    strict.rows[('users', 'owner', 'deleted_conversations', marker)] = {'id': marker}
    with pytest.raises(PermissionError, match='unavailable'):
        chat_edits.apply_update('owner', 'conversation', 'c1', expected, {'user_title': 'New'}, firestore_client=strict)
    assert strict.rows[('users', 'owner', 'conversations', 'c1')] == before[('users', 'owner', 'conversations', 'c1')]


@BOTH
def test_the_chat_edit_tool_says_so(world, monkeypatch, state):
    from utils.retrieval.tools import edit_tools

    monkeypatch.setattr(edit_tools.chat_edits, 'snapshot', lambda *_: pytest.fail('read the title'))
    world.state = state
    config = {'configurable': {'user_id': 'owner'}}
    answer = edit_tools.update_conversation.func('c1', 'The name was wrong', 'New', config=config)
    assert {'deleted': 'conversation_not_found', 'unknown': 'conversation_unavailable'}[state] in answer


# Lists of the owner's review and the agent's tools leave out one item


def _speaker_prompt(cid):
    return NS(
        id=f'prompt-{cid}',
        conversation_id=cid,
        segment_ids=['s1'],
        excerpt='Buy the tent',
        conversation_title='Camping',
        clip_start=0,
        clip_end=2,
        candidates=[],
        model_dump=lambda **_: {'conversation_id': cid},
    )


@pytest.fixture
def review(world, monkeypatch):
    from utils import review

    def deleted_ids(uid, ids, **_):
        if 'c1' in ids and world.state == 'unknown':
            raise ConversationMarkersUnavailable('down')
        return {'c1'} & set(ids) if world.state == 'deleted' else set()

    monkeypatch.setattr(conversation_markers, 'deleted_ids', deleted_ids)
    monkeypatch.setattr(review.conversations, 'get_conversation', lambda uid, cid, **_: _row(id=cid))
    monkeypatch.setattr(review, 'dream_visible', lambda _: False)
    monkeypatch.setattr(review.store, 'list_proposals', lambda _: [])
    monkeypatch.setattr(review.store, 'remaining_today', lambda _: 3)
    monkeypatch.setattr(review.store, 'offer_item', lambda *_: True)
    return review


@BOTH
def test_a_speaker_question_waits_alone(review, world, monkeypatch, state):
    prompts = NS(prompts=[_speaker_prompt('c1'), _speaker_prompt('c2')])
    control = NS(workflow_mode='off', account_generation=0)
    monkeypatch.setattr(review.speakers, 'get_prompts', lambda _: prompts)
    monkeypatch.setattr('database.task_intelligence_control.get_task_workflow_control', lambda _: control)
    monkeypatch.setattr(review.candidates, 'list_candidates', lambda *_, **__: [])
    ids = lambda: {item.item_id for item in review.get_items('owner').items}
    assert ids() == {'speaker:prompt-c1', 'speaker:prompt-c2'}
    world.state = state
    assert ids() == {'speaker:prompt-c2'}


def _candidate(cid):
    return NS(
        candidate_id=f'task-{cid}',
        workstream_id=None,
        created_at=NOW,
        task_change=NS(description='Buy the tent', due_at=None),
        evidence_refs=[NS(kind=NS(value='conversation'), id=cid, transcript_segment_ids=['s1'])],
    )


def test_a_task_question_quotes_only_a_living_conversation(review, world):
    assert review._task_item('owner', _candidate('c1')).quote == 'Buy the tent'
    world.state = 'deleted'
    assert review._task_item('owner', _candidate('c1')).quote is None
    world.state = 'unknown'
    kept = []
    with review._left_out_if_unchecked():
        kept.append(review._task_item('owner', _candidate('c1')))
    assert kept == []


@BOTH
def test_a_spelling_question_waits_alone(review, world, monkeypatch, state):
    asked = []

    def enrich(item, source, *, load_conversation):
        asked.append(load_conversation(item.item_id))
        return item

    items = [NS(kind='speaker', item_id=cid, model_dump=lambda **_: {}) for cid in ('c1', 'c2')]
    offered = []
    monkeypatch.setattr(review, '_sources', lambda _: [(item, {}, 'v') for item in items])
    monkeypatch.setattr(review, 'enrich_spelling', enrich)
    monkeypatch.setattr(review.store, 'offer_item', lambda uid, item, *_: offered.append(item.item_id))
    world.state = state
    review.get_items('owner')
    assert offered == {'deleted': ['c1', 'c2'], 'unknown': ['c2']}[state]
    assert asked[0] is None if state == 'deleted' else asked[0]['id'] == 'c2'


def test_an_agent_reads_no_deleted_conversation(world, monkeypatch):
    from utils.agent_capabilities import reads
    from utils.agent_capabilities.errors import AgentRecordUnavailable

    assert reads.preview_record('owner', 'conversations/c1')['structured']['title'] == 'Camping'
    world.state = 'deleted'
    assert reads.preview_record('owner', 'conversations/c1') is None
    assert reads.read_record('owner', 'conversations/c1') is None
    world.state = 'unknown'
    for read in (reads.preview_record, reads.read_record):
        with pytest.raises(AgentRecordUnavailable) as unavailable:
            read('owner', 'conversations/c1')
        assert reads.search_hydration_unavailable(unavailable.value) and reads.unavailable_is_transient(
            unavailable.value
        )

    def exhausted(*_, **__):
        raise ConversationMarkersUnavailable() from ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(conversation_markers, 'deleted_ids', exhausted)
    with pytest.raises(ListReadBudgetExhausted):
        reads.read_record('owner', 'conversations/c1')


def test_a_report_of_the_agent_names_no_conversation_it_cannot_check(monkeypatch, world):
    from utils import dream_report

    edit = {'key': 'k', 'kind': 'title', 'target': 'conversations/c1', 'before': 'a', 'after': 'b'}
    source = {'proposed': {'edits': [edit]}, 'outcomes': [{'key': 'k', 'status': 'applied'}]}
    monkeypatch.setattr(dream_report.review_store, 'decode_doc', lambda uid, doc: {'source': source})
    world.state = 'unknown'
    run = dream_report.project_run('owner', 'run', {'created_at': NOW})
    assert 'Deleted item' in str(run)


@BOTH
@pytest.mark.parametrize('answer', ['skip', 'me'])
def test_an_answer_about_a_voice_of_a_deleted_conversation_records_nothing(world, monkeypatch, state, answer):
    from models.speaker_tag_prompts import SpeakerTagPromptAnswerRequest
    from utils.speaker_tag_prompts import service

    monkeypatch.setattr(service.owner_confirmation_db, 'record', lambda *_, **__: pytest.fail('recorded'))

    def assigned(*_, **__):
        assert answer == 'me'
        raise LookupError('Conversation not found')

    monkeypatch.setattr(service.conversations_db, 'assign_conversation_speaker', assigned)
    request = SpeakerTagPromptAnswerRequest(
        prompt_id='p',
        evidence_id='e',
        conversation_id='c1',
        segment_ids=['s1'],
        speaker_id=0,
        kind='owner_check',
        origin='unnamed',
        answer=answer,
    )
    world.state = state
    stale = state == 'deleted' or answer == 'me'
    with pytest.raises(service.StaleOwnerConfirmation if stale else ConversationMarkersUnavailable):
        service.apply_answer('owner', request)


def test_a_name_for_a_voice_waits_until_the_conversation_can_be_checked(world, monkeypatch):
    from models.speaker_tag_prompts import SpeakerTagPromptAnswerRequest
    from utils.speaker_tag_prompts import service

    monkeypatch.setattr(service, 'metric_origin', lambda *_: 'unnamed')
    monkeypatch.setattr(service, 'current_ids', lambda *_: set())
    monkeypatch.setattr(service.voice_profiles_db, 'record_tag_prompt_answered', lambda *_: pytest.fail('recorded'))
    request = SpeakerTagPromptAnswerRequest(
        prompt_id='p',
        conversation_id='c1',
        segment_ids=['s1'],
        speaker_id=0,
        kind='identify',
        origin='unnamed',
        answer='skip',
    )
    world.state = 'unknown'
    with pytest.raises(ConversationMarkersUnavailable):
        service.apply_answer('owner', request)


# Who may still read the row alone

ROW_ONLY = {
    # Checks the markers itself, next to the read.
    'routers/action_items.py': 1,
    'routers/developer.py': 3,
    'routers/speaker_tag_prompts.py': 1,
    'utils/developer_item_reads.py': 1,
    'utils/entity_pages.py': 1,
    'utils/recording_speakers.py': 2,
    'utils/speaker_tag_prompts/embedding_cache.py': 1,
    # Answers no text of the conversation: whether a link, a source or a target is usable.
    'routers/chat_first.py': 3,
    'routers/mobile_feedback.py': 3,
    'utils/retrieval/tool_services/action_items.py': 1,
    'utils/retrieval/tools/action_item_tools.py': 1,
    'utils/task_intelligence/task_source_validation.py': 1,
    # Background work on a row that its own writes fence.
    'routers/pending_work.py': 1,
    'utils/conversations/lazy_enrichment.py': 1,
    'utils/conversations/merge_conversations.py': 2,
    'utils/conversations/screen_frame_evidence.py': 1,
    'utils/conversations/summary_auto_retry.py': 1,
    'utils/speaker_auto_enroll.py': 1,
}


def _row_only_reads(path):
    tree = ast.parse(path.read_text())
    names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == 'utils.conversations.layer'
        for alias in node.names
        if alias.name == 'read_product'
    }
    return sum(isinstance(node, ast.Name) and node.id in names for node in ast.walk(tree))


def test_a_new_reader_asks_whether_the_conversation_was_deleted():
    """Use ``read_live_product``. A reader that needs the row alone says here why."""
    found = {
        str(path.relative_to(BACKEND)): count
        for folder in ('database', 'jobs', 'routers', 'services', 'utils')
        for path in (BACKEND / folder).rglob('*.py')
        if path.name != 'layer.py' and (count := _row_only_reads(path))
    }
    assert found == ROW_ONLY
