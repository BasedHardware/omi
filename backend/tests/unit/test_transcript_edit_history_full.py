"""Every owner edit of a transcript whose edit history is full answers the same 409."""

from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import conversations as conversations_db, transcript_multipart, transcript_part_retirement as retirement
from routers import conversations, review, speaker_labels, speaker_tag_prompts
from utils.other.account_gate_app import register_account_gate_handlers
from utils.speaker_tag_prompts.owner_confirmation import StaleOwnerConfirmation

DETAIL = {'detail': 'Transcript correction history is full'}
FULL = retirement.TranscriptRetirementQueueFull('transcript retirement queue is full')
INVALID = transcript_multipart.InvalidMultipartTranscript('multipart transcript edit unavailable')
OWNER = {'assign_type': 'is_user', 'value': 'true'}
ASSIGNMENTS = [
    ('/v1/conversations/c/segments/0/assign', {'params': OWNER}),
    ('/v1/conversations/c/assign-speaker/0', {'params': OWNER}),
    ('/v1/conversations/c/segments/assign-bulk', {'json': {'segment_ids': ['s'], **OWNER}}),
]
TAG_ANSWER = {
    'prompt_id': 'p',
    'kind': 'identify',
    'origin': 'unnamed',
    'conversation_id': 'c',
    'speaker_id': 1,
    'segment_ids': ['s'],
    'answer': 'me',
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', lambda *_, **__: object())
    app = FastAPI()
    register_account_gate_handlers(app)
    for module in (conversations, review, speaker_labels, speaker_tag_prompts):
        app.include_router(module.router)
        for route in module.router.routes:
            for dependency in route.dependant.dependencies:
                if dependency.name == 'uid':
                    app.dependency_overrides[dependency.call] = lambda: 'u'
    return TestClient(app, raise_server_exceptions=False)


def _edit_text(client):
    return client.patch('/v1/conversations/c/segments/text', json={'segment_id': 's', 'text': 'Corrected line'})


def test_full_marker_has_its_own_error():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    queued = {f'{number:064x}': now for number in range(retirement.MAX_QUEUED_PARTS)}
    card = Mock()
    card.collection().document().get().to_dict.return_value = {'parts': queued, retirement.DUE_FIELD: now}

    retirement.plan_marker(Mock(), card, frozenset(queued))
    with pytest.raises(retirement.TranscriptRetirementQueueFull):
        retirement.plan_marker(Mock(), card, frozenset({'f' * 64}))


def test_segment_edit_with_full_history(client, monkeypatch):
    monkeypatch.setattr(conversations_db, 'update_conversation_segment_text', lambda *_: 'correction_limit')
    returned = _edit_text(client)
    monkeypatch.setattr(conversations_db, 'update_conversation_segment_text', Mock(side_effect=FULL))
    raised = _edit_text(client)
    assert [(r.status_code, r.json()) for r in (returned, raised)] == [(409, DETAIL)] * 2


@pytest.mark.parametrize('path,request_args', ASSIGNMENTS)
def test_speaker_assignment_with_full_history(client, monkeypatch, path, request_args):
    monkeypatch.setattr(conversations_db, 'assign_conversation_speaker', Mock(side_effect=FULL))
    response = client.patch(path, **request_args)
    assert (response.status_code, response.json()) == (409, DETAIL)


def test_speaker_rejection_with_full_history(client, monkeypatch):
    monkeypatch.setattr(conversations_db, 'assign_conversation_speaker', Mock(side_effect=FULL))
    response = client.post('/v1/conversations/c/speakers/1/reject', json={'kind': 'not_me'})
    assert (response.status_code, response.json()) == (409, DETAIL)


@pytest.mark.parametrize('owner_question', [False, True])
def test_tag_answer_with_full_history(client, monkeypatch, owner_question):
    def refused(*_, **__):
        if not owner_question:
            raise FULL
        raise StaleOwnerConfirmation('Owner question is stale; refresh the conversation') from FULL

    monkeypatch.setattr(speaker_tag_prompts.service, 'apply_answer', refused)
    response = client.post('/v1/speaker-tag-prompts/answer', json=TAG_ANSWER)
    assert (response.status_code, response.json()) == (409, DETAIL)


def test_review_answer_with_full_history(client, monkeypatch):
    monkeypatch.setattr(review.review, 'answer_item', Mock(side_effect=FULL))
    response = client.post('/v2/review/items/speaker:p/answer', json={'speaker': {'is_me': True}})
    assert (response.status_code, response.json()) == (409, DETAIL)


def test_another_invalid_transcript_keeps_its_answers(client, monkeypatch):
    monkeypatch.setattr(conversations_db, 'update_conversation_segment_text', Mock(side_effect=INVALID))
    monkeypatch.setattr(conversations_db, 'assign_conversation_speaker', Mock(side_effect=INVALID))
    assert _edit_text(client).status_code == 500
    path, request_args = ASSIGNMENTS[0]
    response = client.patch(path, **request_args)
    assert (response.status_code, response.json()) == (409, {'detail': str(INVALID)})
