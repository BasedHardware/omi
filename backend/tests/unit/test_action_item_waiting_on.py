"""Synthetic promises through the production policy, task transaction and list projection."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import config.conversations_v3 as v3_config
import database.action_items as action_items_db
from config.action_item_extraction_policy import waiting_on_enabled
from database import chat_edits
from models.action_item import ActionItemResponse, ActionItemUpdateRequest
from models.conversation import Conversation
from models.structured import ActionItem, Structured
from tests.unit.test_action_item_identity_reprocess import _REAL_CANONICAL_FIELDS, TaskFirestore
from tests.unit.test_action_item_refresh import UID, conv_path, item, task_path, world  # noqa: F401
from tests.unit import test_conversations_followups_and_voice_work as notes_fixture
from tests.unit.test_conversations_v3_quality_levers import seg
from utils.conversations import (
    action_item_extraction as extraction,
    llm_input_dedupe as dedupe,
    quality_levers,
    waiting_on,
)
from utils.conversations import process_conversation as pc
from utils.conversations.llm_input_dedupe import NOTES_OUTPUT_HASH, output_fingerprint
from utils.conversations.processing_trigger import ProcessingTrigger as Trigger
from utils.llm import conversation_processing
from utils.llm.conversation_notes_prompts import PROMISED_TO_OWNER_RULE

FLAG = 'ACTION_ITEM_WAITING_ON_ENABLED'
NOW = datetime.now(timezone.utc)  # Keep the conversation inside the automatic task creation and export window.
PERSON = SimpleNamespace(id='contact', name='Supplier Team')
TITLE = 'Get the quote from Supplier Team'
PROMISE = dict(
    description=TITLE,
    owner_name=' supplier   TEAM ',
    capture_owner='other',
    capture_kind='clear_commitment',
    concrete_deliverable=True,
    source_segment_ids=['offer', 'reply'],
)
LIST = action_items_db.get_action_items_by_conversation
PREFIX = SimpleNamespace(
    shaped_context='Discussion',
    account_owner_name='Account Owner',
    call_identity_ambiguous=False,
    speaker_names=(('0', PERSON.name), ('1', 'Account Owner')),
)


@pytest.fixture(autouse=True)
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.delenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, raising=False)
    monkeypatch.setattr(extraction, 'get_user_full_name', lambda uid: 'Account Owner')


def _segments(offer='I will send you the quote'):
    return [
        dict(seg(offer), id='offer', person_id='contact', speaker_label_source='manual'),
        dict(seg('Thanks', speaker='SPEAKER_01', is_user=True, start=1), id='reply', speaker_label_source='manual'),
    ]


def _conversation(*, segments=None, claims=None, prepare=True, person=PERSON):
    conversation = Conversation(
        id='survivor',
        created_at=NOW,
        started_at=NOW,
        finished_at=NOW,
        sync_content_revision=1,
        transcript_segments=segments or _segments(),
        structured=Structured(action_items=claims or [ActionItem(**PROMISE)]),
    )
    if prepare and (contact := _contact(conversation, person)):
        conversation.structured._waiting_on_prompted = True
        waiting_on.prepare_promises(conversation.structured, conversation, contact)
    return conversation


def _contact(row, person=PERSON, **extra):
    inputs = {**quality_levers.notes_inputs(row), **extra}
    return waiting_on.contact_for_notes(row, [person], PREFIX, inputs)


def _rows(conversation):
    return extraction.action_items_for_write(UID, conversation, NOW, _REAL_CANONICAL_FIELDS)


@pytest.mark.parametrize(
    'value, enabled', [(None, False), ('', False), ('maybe', False), ('false', False), ('true', True)]
)
def test_flag_is_off_unless_set_true(monkeypatch, value, enabled):
    if value is not None:
        monkeypatch.setenv(FLAG, value)
    assert waiting_on_enabled() is enabled


def test_disabled_prompts_and_ordinary_rows(monkeypatch):
    assert not _contact(_conversation())
    own = ActionItem(description='Review the budget', capture_owner='user')
    rows = _rows(_conversation(claims=[own, ActionItem(**PROMISE)]))
    assert [row['description'] for row in rows] == [own.description]
    assert 'waiting_on' not in rows[0]


def test_only_a_known_pair_qualifies(monkeypatch):
    monkeypatch.setenv(FLAG, 'true')
    row = _conversation()
    assert _contact(row) == PERSON.name
    for patch in ({'kind': 'voice_work'}, {'kind': 'media'}, {'content_kind': 'noise'}, {'source': 'desktop'}):
        assert not _contact(row.model_copy(update=patch))
    assert not _contact(row, roster=object())
    assert not _contact(row, capture_sources=['phone', 'desktop'])
    assert not _contact(row, task_intelligence_capture=True)
    assert not _contact(row, screen_frames=['frame'])
    assert not waiting_on.contact_for_notes(row, [], PREFIX, quality_levers.notes_inputs(row))
    with monkeypatch.context() as anonymous:
        anonymous.setattr(PREFIX, 'speaker_names', ())
        assert not _contact(row)
    with monkeypatch.context() as long:
        long.setattr(PREFIX, 'shaped_context', 'word ' * 1500)
        assert not _contact(row)
    monkeypatch.setenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, 'false')
    assert not _contact(row) and not _rows(row)


@pytest.mark.parametrize('third', [None, 'another', 'contact'])
def test_even_an_explicit_recipient_does_not_enable_group_capture(monkeypatch, third):
    monkeypatch.setenv(FLAG, 'true')
    extra = dict(seg('Next topic', speaker_id=3), person_id=third, id='third')
    group = _conversation(segments=[*_segments('I will send you the quote, Account Owner'), extra])
    assert not _contact(group) and not _rows(group)


@pytest.mark.parametrize('packet_mode', ['off', 'serve'])
@pytest.mark.parametrize('lane', ['ordinary', 'agent', 'recovered', 'off'])
def test_only_the_prompted_one_shot_can_authorize_a_task(monkeypatch, lane, packet_mode):
    from utils.conversations import transcript_for_llm

    monkeypatch.setenv(FLAG, 'false' if lane == 'off' else 'true')
    row = _conversation(prepare=False)
    inputs = quality_levers.notes_inputs(row)
    monkeypatch.setattr(transcript_for_llm, 'get_user_name', lambda *a, **kw: 'Account Owner')
    monkeypatch.setenv('NOTES_PACKET_V2_MODE', packet_mode)
    monkeypatch.setattr('utils.llm.notes_packet.get_evidence', lambda *args: None)
    transcript, speakers = transcript_for_llm.conversation_transcript_and_speaker_map(UID, row, [PERSON])
    prefix = pc.build_conversation_prompt_prefix(
        conversation_id=row.id,
        transcript=transcript,
        started_at=NOW,
        timezone_name='UTC',
        language_code='en',
        speaker_map=speakers,
        transcript_segment_ids=[s.id for s in row.transcript_segments],
    )
    if contact := waiting_on.contact_for_notes(row, [PERSON], prefix, inputs):
        inputs['waiting_on_contact'] = contact
    reply = dict(
        title='Supplier review',
        overview='Quote',
        emoji='📝',
        category='work',
        sections=[],
        action_items=[PROMISE],
        events=[],
    )
    if lane == 'agent':
        monkeypatch.setattr(conversation_processing, 'agentic_notes_payload', lambda **kw: reply)
    elif lane == 'recovered':
        monkeypatch.setattr(conversation_processing, 'recovered_notes_text', lambda *_: json.dumps(reply))
    monkeypatch.setattr(notes_fixture, 'ConversationPromptPrefix', lambda **kw: prefix)
    messages, row.structured = notes_fixture._notes(monkeypatch, reply, **inputs)
    if lane in ('ordinary', 'off'):
        assert (PROMISED_TO_OWNER_RULE in messages[0]['content'][0]['text']) == (lane == 'ordinary')
    if contact:
        waiting_on.prepare_promises(row.structured, row, contact)
    if lane == 'ordinary':
        assert _rows(row)[0]['waiting_on'] == PERSON.name
    else:
        assert not _rows(row)


def test_short_task_writer_remains_owner_only(monkeypatch):
    monkeypatch.setenv(FLAG, 'true')
    seen, structured = notes_fixture._short_tasks_prompt(monkeypatch, 'conversation', [PROMISE])
    row = _conversation(prepare=False)
    row.structured = structured
    assert PROMISED_TO_OWNER_RULE not in seen['system'] and not _rows(row)


def test_reuse_requires_a_proof_from_the_matching_saved_notes(monkeypatch):
    monkeypatch.setenv(FLAG, 'true')
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'true')
    row = _conversation()
    row.structured.title = 'Supplier review'
    row.structured.overview = 'Waiting for a quote.'
    saved = {}
    monkeypatch.setattr(dedupe, '_stored', lambda *a, **kw: saved)

    def notes(generate):
        return dedupe.notes(UID, row, {'context': 'Discussion'}, generate, saved, waiting_on_contact=PERSON.name)

    notes(lambda *a, **kw: row.structured)
    saved.update(pc._normal_persist_payload(row, clear_terminal_marker=False))
    for proof in (saved['waiting_on_input_hash'], None):
        saved['waiting_on_input_hash'] = proof
        row.structured = notes(lambda *a, **kw: pytest.fail('unexpected regeneration'))
        waiting_on.prepare_promises(row.structured, row, PERSON.name)
        assert bool(_rows(row)) == bool(proof)


@pytest.mark.parametrize(
    'label',
    [
        'Speaker A',
        '说话人甲',
        'SPEAKER_00',
        'a speaker',
        'the client',
        'Speaker 2',
        'someone else',
        'You',
        'Unknown',
        'x' * 121,
        'x@invalid',
        '',
    ],
)
def test_an_anonymous_or_unusable_promiser_is_dropped(monkeypatch, label):
    monkeypatch.setenv(FLAG, 'true')
    claim = ActionItem(**{**PROMISE, 'owner_name': label, 'description': f'Get a quote from {label}'})
    monkeypatch.setattr(PREFIX, 'speaker_names', (('0', label), ('1', 'Account Owner')))
    assert not _rows(_conversation(claims=[claim], person=SimpleNamespace(id='contact', name=label)))


@pytest.mark.parametrize(
    'patch',
    [
        {'source_segment_ids': []},
        {'source_segment_ids': ['offer', 'bad']},
        {'owner_name': 'Unrelated'},
        {'capture_kind': 'direct_request'},
        {'concrete_deliverable': False},
        {'description': 'Supplier is working on the quote'},
        {'reminder_intent': {'kind': 'status'}},
    ],
)
def test_requires_a_named_grounded_commitment(monkeypatch, patch):
    monkeypatch.setenv(FLAG, 'true')
    row = _conversation(claims=[ActionItem(**{**PROMISE, **patch})])
    assert not row.structured.action_items and not _rows(row)


@pytest.mark.parametrize(
    'text',
    [
        "I won't send you the quote",
        'I might send you the quote',
        'Should I send you the quote?',
        '我不会给你发报价',
        '我可能会发给你',
        '我会发给你的客户',
    ],
)
def test_mislabeled_ambiguous_or_negative_offer_is_rejected(monkeypatch, text):
    monkeypatch.setenv(FLAG, 'true')
    assert not _rows(_conversation(segments=_segments(text)))


def test_receiver_and_speaker_must_be_grounded(monkeypatch):
    monkeypatch.setenv(FLAG, 'true')
    assert not _rows(_conversation(segments=_segments('I will send the quote to the buyer')))
    turns = _segments()
    turns[0]['person_id'] = None
    assert not _rows(_conversation(segments=turns))
    claim = ActionItem(**PROMISE, reminder_intent={'kind': 'waiting_on'})
    assert _rows(_conversation(claims=[claim], segments=_segments('周五我会把报价发给你')))[0]['owner'] == 'other'


def test_old_and_changed_extractions_cannot_gain_permission_at_write(monkeypatch):
    before = _conversation()
    monkeypatch.setenv(FLAG, 'true')
    assert _rows(before) == []
    current = _conversation()
    payload = pc._normal_persist_payload(current, clear_terminal_marker=False)
    assert 'waiting_on_input_hash' not in current.model_dump()
    restored = Conversation(**payload)
    assert _rows(restored)[0]['waiting_on'] == PERSON.name
    restored.transcript_segments[0].text = 'I will send the quote to another buyer'
    assert not _rows(restored)
    current.structured.action_items[0].description = 'An unrelated task'
    assert not _rows(current)


def test_replacement_without_verification_clears_old_proof(monkeypatch):
    monkeypatch.setenv(FLAG, 'true')
    prior = Conversation(**pc._normal_persist_payload(_conversation(), clear_terminal_marker=False))
    same = pc._get_conversation_obj(UID, prior.structured, prior, relevance_discarded=None)
    assert _rows(same)
    replacement = Structured.model_validate(same.structured.model_dump())
    current = pc._get_conversation_obj(UID, replacement, same)
    assert pc._normal_persist_payload(current, clear_terminal_marker=False)['waiting_on_input_hash'] is None
    assert not _rows(current)


def test_reprocess_with_same_revision_rejects_stale_promise(world, monkeypatch):  # noqa: F811
    from database.action_item_refresh import RefreshRevisionChanged

    monkeypatch.setenv(FLAG, 'true')
    monkeypatch.setattr(pc.conversation_capture, 'canonical_conversation_fields', _REAL_CANONICAL_FIELDS)
    conversation = _conversation()
    source = world.store.rows[conv_path(conversation.id)]
    source.update(pc._normal_persist_payload(conversation, clear_terminal_marker=False))
    source['waiting_on_input_hash'] = 'newer-notes'
    with pytest.raises(RefreshRevisionChanged):
        pc._save_action_items(UID, conversation, trigger=Trigger.USER_REPROCESS)
    assert not world.external
    assert [path for path in world.store.rows if path[-2] == 'action_items'] == [task_path('original')]


def test_desktop_filter_never_opts_in(monkeypatch):
    monkeypatch.setenv(FLAG, 'true')
    assert extraction.filter_extracted_items(UID, _conversation().structured.action_items) == []


@pytest.mark.parametrize('trigger', [Trigger.CAPTURE_END, Trigger.USER_REPROCESS, Trigger.SYNC_UPDATE])
def test_real_write_links_summary_preserves_existing_tasks_and_delivers_once(world, monkeypatch, trigger):  # noqa: F811
    monkeypatch.setenv(FLAG, 'true')
    monkeypatch.setattr(pc.conversation_capture, 'canonical_conversation_fields', _REAL_CANONICAL_FIELDS)
    conv = _conversation()
    source = world.store.rows[conv_path(conv.id)]
    source.update(pc._normal_persist_payload(conv, clear_terminal_marker=False))
    source[NOTES_OUTPUT_HASH] = output_fingerprint(conv.structured)
    manual = item('Call the venue', source='manual')
    world.store.rows[task_path('original')] = manual
    for _ in range(2):
        pc._save_action_items(UID, conv, trigger=trigger)
        world.drain()
    stored = world.store.rows
    assert stored[task_path('original')] == manual
    assert len(world.external) == 1
    saved = stored[conv_path(conv.id)]
    linked = Structured.model_validate(saved['structured'])
    assert linked.action_items[0].target_task_id == world.external[0]
    assert saved[NOTES_OUTPUT_HASH] == output_fingerprint(linked)
    # Exercise the real list query against a fixture that honors Firestore's select fields.
    db = TaskFirestore()
    db.docs = {'/'.join(path): value for path, value in stored.items()}
    monkeypatch.setattr(action_items_db, 'db', db)
    listed = {row['description']: ActionItemResponse(**row) for row in LIST(UID, conv.id)}
    assert sorted(listed) == ['Call the venue', TITLE]
    assert listed[TITLE].owner == 'other' and listed[TITLE].model_dump()['waiting_on'] == PERSON.name


def test_client_edits_and_chat_undo_never_write_the_field():
    assert 'waiting_on' not in ActionItemUpdateRequest(description='Reworded', waiting_on='Hidden').storage_payload()
    assert 'waiting_on' not in chat_edits.FIELDS['task']


@pytest.mark.parametrize(
    'stored, shown',
    [
        ({}, None),
        ({'waiting_on': PERSON.name, 'owner': 'other'}, PERSON.name),
        ({'waiting_on': 7, 'owner': 'other'}, None),
        ({'waiting_on': PERSON.name, 'owner': 'user'}, None),
        ({'waiting_on': PERSON.name}, None),
    ],
)
def test_response_carries_the_field_and_old_rows_still_parse(stored, shown):
    response = ActionItemResponse(id='t1', description=TITLE, completed=False, **stored)
    assert response.waiting_on == shown


def test_summary_retry_cannot_create_a_second_task_while_linking(monkeypatch):
    from database.ports.action_items import TaskRelationshipConflictError
    from utils.retrieval.tool_services import action_items
    from utils.task_intelligence import task_source_validation

    monkeypatch.setenv(FLAG, 'true')
    payload = pc._normal_persist_payload(_conversation(), clear_terminal_marker=False)
    monkeypatch.setattr(task_source_validation, 'read_product_conversation', lambda *args: payload)
    monkeypatch.setattr(action_items_db, 'create_action_item', lambda *a, **k: 'manual')
    with pytest.raises(TaskRelationshipConflictError):
        action_items.create_action_item(UID, item(TITLE), idempotency_key='conversation-action-item:key')
    assert action_items.create_action_item(UID, item(TITLE), idempotency_key='manual') == 'manual'
