import asyncio
import json
import logging
from time import monotonic
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from threading import Event, current_thread
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded
from httpx import ASGITransport, AsyncClient
import pytest

from config import refactor_modes
import database.conversations as conversations_db
from database.firestore_read_metrics import FirestoreReadSite
from omi_logging import JsonFormatter, TraceContextMiddleware
import routers.developer as developer
import utils.conversations.meeting_receipt as meeting_receipt
from models.conversation import Conversation, CreateConversation
from models.structured import Structured
from models.conversation_enums import ConversationStatus
from utils.conversations.meeting_treatment import meeting_treatment_verdict
from utils.llm.gateway_error_contract import conversation_processing_http_exception
from utils.other.raise_site import raise_site_of
from utils.other import request_deadline
from utils.other.from_segments_timing import FromSegmentsTiming
from utils.other.request_deadline import FromSegmentsEnrichmentSaturated, RequestDeadlineExceeded
from utils.conversations.transcript_hash import transcript_sha256_for_binding
from utils.conversations.processing_steps import AsyncStep
from utils.conversations import process_conversation as conversation_pipeline
from utils.llm import conversation_processing as notes
from utils.llm.conversation_prompt_context import ConversationPromptPrefix
from utils.llm.usage_tracker import Features, get_current_context
from utils.executors import MonitoredThreadPoolExecutor

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def segment_api_app():
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_current_user_uid] = lambda: 'uid1'
    app.dependency_overrides[developer.get_uid_with_conversations_from_segments_write] = lambda: 'uid1'
    return app


@pytest.fixture
def segment_api_client(segment_api_app):
    """Keep fresh router/auth setup outside the request's fast-unit CPU budget."""
    with TestClient(segment_api_app) as client:
        yield client


@pytest.fixture(autouse=True)
def _passthrough_resolve_geolocation(monkeypatch):
    # utils.conversations.location is stubbed with an AutoMockModule here, so the imported
    # resolve_geolocation is a MagicMock that returns a MagicMock (not None) for a None geolocation,
    # which would fail CreateConversation validation. Patch it to a passthrough so the geolocation flows
    # through unchanged, matching production for the None / already-resolved cases these tests exercise.
    monkeypatch.setattr(developer, 'resolve_geolocation', lambda g: g)
    monkeypatch.setattr(developer.conversation_tombstones, 'is_deleted', lambda uid, cid: False)

    def record_receipt(uid, conversation, **_kwargs):
        external_data = (
            conversation.get('external_data') if isinstance(conversation, dict) else conversation.external_data
        ) or {}
        source = conversation.get('source') if isinstance(conversation, dict) else conversation.source
        source = getattr(source, 'value', source)
        if source != 'desktop' or external_data.get('conversation_role') != 'meeting':
            return None
        verdict = meeting_treatment_verdict(conversation)
        return {
            'status': 'recorded',
            'meeting_treatment_eligible': verdict.eligible,
            'meeting_treatment_reason': verdict.reason,
        }

    monkeypatch.setattr(developer, 'record_finalized_meeting_receipt', record_receipt)


def _segment():
    return {'text': 'hello world', 'speaker': 'SPEAKER_00', 'is_user': True, 'start': 0.0, 'end': 1.5}


def _request(**overrides):
    data = {
        'transcript_segments': [_segment()],
        'source': 'desktop',
        'started_at': NOW,
        'finished_at': NOW.replace(second=2),
        'language': 'en',
    }
    data.update(overrides)
    return developer.CreateConversationFromTranscriptRequest.model_validate(data)


def _eligible_meeting_request(**overrides):
    data = {
        'transcript_segments': [
            {
                'text': 'substantive meeting discussion',
                'speaker': 'SPEAKER_00',
                'is_user': True,
                'start': 0.0,
                'end': 300.0,
            }
        ],
        'started_at': NOW,
        'finished_at': NOW + timedelta(minutes=5),
        'conversation_role': 'meeting',
    }
    data.update(overrides)
    return _request(**data)


def test_no_client_session_id_preserves_create_conversation_path(monkeypatch):
    captured = {}

    def _process(uid, language, conversation, **kwargs):
        captured['uid'] = uid
        captured['language'] = language
        captured['conversation'] = conversation
        return Conversation(
            id='random-process-id',
            created_at=NOW,
            started_at=conversation.started_at,
            finished_at=conversation.finished_at,
            source=conversation.source,
            language=conversation.language,
            structured={'title': 'Design review'},
            transcript_segments=conversation.transcript_segments,
            external_data=None,
            status=ConversationStatus.completed,
        )

    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock())
    claim = MagicMock()
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    monkeypatch.setattr(developer, 'process_conversation', _process)

    response = developer._create_conversation_from_segments('uid1', _eligible_meeting_request())

    assert response.id == 'random-process-id'
    assert isinstance(captured['conversation'], CreateConversation)
    assert captured['conversation'].external_data == {
        'conversation_role': 'meeting',
        'capture_evidence': {
            'version': 1,
            'capability': 'unknown',
            'coverage': 'unknown',
            'origin': 'from_segments',
            'reason': 'missing',
        },
    }
    conversations_db.get_conversation.assert_not_called()
    claim.assert_not_called()


def test_from_segments_runs_as_client_finalize_not_capture_end(monkeypatch):
    # A client-uploaded, already-final transcript must run now, not be swallowed by the
    # freemium desktop capture-time deferral (which stores a title-only placeholder and
    # skips enrichment entirely — BasedHardware/omi#19705).
    captured = {}

    def _process(_uid, _language, conversation, **kwargs):
        captured.update(kwargs)
        return Conversation(
            id='processed',
            created_at=NOW,
            started_at=conversation.started_at,
            finished_at=conversation.finished_at,
            source=conversation.source,
            language=conversation.language,
            structured={'title': 'Real summary'},
            transcript_segments=conversation.transcript_segments,
            external_data=None,
            status=ConversationStatus.completed,
        )

    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock())
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer, 'process_conversation', _process)

    developer._create_conversation_from_segments('uid1', _request())

    assert captured.get('trigger') is developer.ProcessingTrigger.CLIENT_FINALIZE


def test_client_session_id_uses_stable_conversation_id(monkeypatch):
    captured = {}
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    claim = MagicMock(return_value=True)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    persisted = MagicMock()
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', persisted)

    def _process(uid, language, conversation, **kwargs):
        captured['conversation'] = conversation
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', _process)

    response = developer._create_conversation_from_segments('uid1', _request(client_session_id='local-session-1'))
    expected_id = developer._from_segments_conversation_id('uid1', 'local-session-1')

    assert response.id == expected_id
    assert isinstance(captured['conversation'], Conversation)
    assert captured['conversation'].id == expected_id
    assert captured['conversation'].external_data['from_segments_client_session_id'] == 'local-session-1'
    assert isinstance(captured['conversation'].external_data['from_segments_claimed_at'], datetime)
    assert captured['conversation'].status == ConversationStatus.completed
    conversations_db.get_conversation.assert_called_once_with(
        'uid1', expected_id, read_site=FirestoreReadSite.DEVELOPER_FROM_SEGMENTS_IDEMPOTENCY
    )
    claim.assert_called_once()
    assert claim.call_args.args[0] == 'uid1'
    assert claim.call_args.args[1]['id'] == expected_id
    assert claim.call_args.args[1]['status'] == ConversationStatus.processing
    persisted.assert_called_once()


@pytest.mark.parametrize('source', ['workflow', 'external_integration', None])
@pytest.mark.parametrize('client_session_id', [None, 'integration-segments-session'])
@pytest.mark.parametrize('path', ['/v1/conversations/from-segments', '/v1/dev/user/conversations/from-segments'])
def test_from_segments_keeps_transcript_shape_for_integration_sources(
    monkeypatch, source, client_session_id, path, segment_api_client
):
    captured = []
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(
        developer,
        'resolve_client_device_from_request',
        lambda _request: SimpleNamespace(client_device_id=None, platform=None),
    )

    def process(_uid, _language, conversation, *, trigger):
        assert trigger is developer.ProcessingTrigger.CLIENT_FINALIZE
        captured.append(conversation)
        return Conversation(
            **conversation.model_dump(exclude={'id', 'created_at', 'structured', 'status'}),
            id='integration-segments-result',
            created_at=NOW,
            structured={'title': 'Synthetic summary'},
            status=ConversationStatus.completed,
        )

    monkeypatch.setattr(developer, 'process_conversation', process)
    response = segment_api_client.post(
        path, json=_request(source=source, client_session_id=client_session_id).model_dump(mode='json')
    )

    assert response.status_code == 200
    assert len(captured) == 1
    conversation = captured[0]
    assert isinstance(conversation, Conversation if client_session_id else CreateConversation)
    assert conversation.source.value == (source or 'phone')
    assert conversation.transcript_segments[0].text == _segment()['text']
    assert not hasattr(conversation, 'text_source')


@pytest.mark.parametrize('alias', ['client_session_id', 'client_conversation_id', 'session_id', 'client_id'])
@pytest.mark.parametrize('blank', ['', ' ', '   ', ' \t\n '])
def test_blank_client_session_id_gets_server_derived_retry_identity(monkeypatch, alias, blank, segment_api_client):
    # A blank id under any accepted alias must not 422 the upload. Clients that
    # persisted a blank id resend identical bytes on every retry, so a 422 here
    # strands the only copy of the transcript (BasedHardware/omi#15500;
    # ~16k 422s/day against this validator measured 2026-10). And it must not
    # take the unkeyed create path either: a lost 200 followed by the retry
    # would fork a duplicate conversation (Luna review of #23886). The server
    # derives a stable id from the recording's own facts, so retries dedupe
    # like any keyed upload.
    captured = []
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(
        developer,
        'resolve_client_device_from_request',
        lambda _request: SimpleNamespace(client_device_id=None, platform=None),
    )

    def process(_uid, _language, conversation, *, trigger):
        captured.append(conversation)
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', process)
    body = _request().model_dump(mode='json')
    body.pop('client_session_id', None)
    body[alias] = blank
    response = segment_api_client.post('/v1/conversations/from-segments', json=body)

    assert response.status_code == 200, response.text
    assert len(captured) == 1
    # The derived id puts the upload on the keyed idempotency path.
    assert isinstance(captured[0], Conversation)
    derived = captured[0].external_data['from_segments_client_session_id']
    assert derived.startswith('derived:')
    assert response.json()['id'] == developer._from_segments_conversation_id('uid1', derived)


def test_sent_blank_flag_distinguishes_sent_blank_from_absent():
    # Only a blank string that was actually sent derives an identity; an omitted
    # field (or an explicit null) keeps the public create path unchanged.
    blank = developer.CreateConversationFromTranscriptRequest.model_validate(
        {**_request_data(), 'client_session_id': ' '}
    )
    assert blank.client_session_id is None
    assert blank.sent_blank_client_session_id is True

    absent = developer.CreateConversationFromTranscriptRequest.model_validate(_request_data())
    assert absent.client_session_id is None
    assert absent.sent_blank_client_session_id is False

    nulled = developer.CreateConversationFromTranscriptRequest.model_validate(
        {**_request_data(), 'client_session_id': None}
    )
    assert nulled.client_session_id is None
    assert nulled.sent_blank_client_session_id is False


def test_byte_identical_blank_id_retry_returns_first_conversation(monkeypatch):
    # The stuck cohort's retry shape: identical bytes, the first attempt's 200
    # lost while its row landed. The derived id makes the retry an idempotency
    # hit instead of a duplicate conversation.
    rows = {}
    processed = []

    def get(_uid, conversation_id, **_kwargs):
        return rows.get(conversation_id)

    def process(_uid, _language, conversation, **kwargs):
        processed.append(conversation)
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(conversations_db, 'get_conversation', get)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(developer, 'process_conversation', process)

    first = developer._create_conversation_from_segments('uid1', _request(client_session_id=''))
    rows[first.id] = {'id': first.id, 'status': 'completed', 'discarded': False}
    second = developer._create_conversation_from_segments('uid1', _request(client_session_id=''))

    assert second.id == first.id
    assert second.status == 'completed'
    assert len(processed) == 1


def test_blank_id_different_recordings_stay_separate(monkeypatch):
    # Different recording facts derive different ids, so two distinct blank-id
    # uploads still create two conversations.
    processed = []

    def process(_uid, _language, conversation, **kwargs):
        processed.append(conversation)
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(developer, 'process_conversation', process)

    first = developer._create_conversation_from_segments('uid1', _request(client_session_id=''))
    second = developer._create_conversation_from_segments(
        'uid1',
        _request(
            client_session_id=' ',
            started_at=NOW + timedelta(hours=1),
            finished_at=NOW + timedelta(hours=1, seconds=2),
        ),
    )

    assert first.id != second.id
    assert len(processed) == 2


def test_client_session_id_with_content_still_strips_and_dedupes(monkeypatch):
    # The blank-id leniency must not weaken the contract for real ids: a padded
    # id still normalizes to its stripped value and keeps the idempotency path.
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock())
    claim = MagicMock()
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    monkeypatch.setattr(developer, 'process_conversation', MagicMock())

    body = _request().model_dump(mode='json')
    body['client_session_id'] = '  local-session-1  '
    request = developer.CreateConversationFromTranscriptRequest.model_validate(body)

    assert request.client_session_id == 'local-session-1'


def test_client_session_id_persists_when_processor_returns_without_saving(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'local-session-1')
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    persisted = MagicMock()
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', persisted)

    def _process(_uid, _language, conversation, **kwargs):
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', _process)

    response = developer._create_conversation_from_segments('uid1', _request(client_session_id='local-session-1'))

    assert response.id == expected_id
    persisted.assert_called_once()
    assert persisted.call_args.args[0] == 'uid1'
    assert persisted.call_args.args[1]['id'] == expected_id


def test_completed_desktop_meeting_preserves_treatment_projection(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'meeting-session-1')
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())

    def _process(_uid, _language, conversation, **kwargs):
        conversation.status = ConversationStatus.completed
        conversation.structured.title = 'Design review'
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', _process)

    response = developer._create_conversation_from_segments(
        'uid1', _eligible_meeting_request(client_session_id='meeting-session-1')
    )

    assert response.id == expected_id
    assert response.meeting_treatment_eligible is True


def test_real_from_segments_shape_records_audit_without_posting_to_chat(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'production-session-1588')
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock(return_value=True))

    def _process(_uid, _language, conversation, **kwargs):
        conversation.status = ConversationStatus.completed
        conversation.structured.title = 'Hardware startup collaboration'
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', _process)
    record = MagicMock(
        return_value={
            'status': 'recorded',
            'job_id': 'job-production-shape',
            'meeting_treatment_eligible': True,
            'meeting_treatment_reason': 'eligible',
        }
    )
    mark = MagicMock(return_value=True)
    monkeypatch.setattr(meeting_receipt.jobs_db, 'record_meeting_receipt', record)
    monkeypatch.setattr(meeting_receipt.jobs_db, 'mark_meeting_receipt_intent_persisted', mark)
    monkeypatch.setattr(
        developer,
        'record_finalized_meeting_receipt',
        meeting_receipt.record_finalized_meeting_receipt,
    )

    request = _eligible_meeting_request(
        client_session_id='production-session-1588',
        finished_at=NOW + timedelta(seconds=1720),
        conversation_finalization_reason='meeting_ended',
        transcript_segments=[
            {
                'text': 'substantive meeting discussion',
                'speaker': 'SPEAKER_00',
                'is_user': True,
                'start': 0.0,
                'end': 1719.8,
            }
        ],
    )
    response = developer._create_conversation_from_segments('uid1', request)

    assert response.id == expected_id
    assert response.meeting_treatment_eligible is True
    record.assert_called_once()
    mark.assert_not_called()


def test_postprocess_arrival_adapter_failure_does_not_fail_creation(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'meeting-session-1')
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    persisted = MagicMock()
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', persisted)

    def _process(_uid, _language, conversation, **kwargs):
        conversation.status = ConversationStatus.completed
        conversation.structured.title = 'Design review'
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', _process)
    monkeypatch.setattr(developer, 'record_finalized_meeting_receipt', MagicMock(return_value=None))

    response = developer._create_conversation_from_segments(
        'uid1', _request(client_session_id='meeting-session-1', conversation_role='meeting')
    )

    assert response.id == expected_id
    persisted.assert_called_once()


def test_client_session_id_alias_replays_completed_without_processing(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'local-session-1')
    monkeypatch.setattr(
        conversations_db,
        'get_conversation',
        MagicMock(return_value={'id': expected_id, 'status': 'completed', 'discarded': False}),
    )
    process = MagicMock()
    monkeypatch.setattr(developer, 'process_conversation', process)

    response = developer._create_conversation_from_segments('uid1', _request(session_id='local-session-1'))

    assert response.id == expected_id
    assert response.status == 'completed'
    assert response.discarded is False
    process.assert_not_called()


def test_completed_desktop_meeting_retry_preserves_treatment_without_chat_arrival(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'meeting-session-1')
    monkeypatch.setattr(
        conversations_db,
        'get_conversation',
        MagicMock(
            return_value={
                'id': expected_id,
                'source': 'desktop',
                'status': 'completed',
                'discarded': False,
                'started_at': NOW,
                'finished_at': NOW + timedelta(minutes=5),
                'transcript_segments': [
                    {'text': 'opening discussion', 'start': 0.0, 'end': 30.0},
                    {'text': 'closing discussion', 'start': 270.0, 'end': 300.0},
                ],
                'structured': {'title': 'Design review'},
                'external_data': {'conversation_role': 'meeting'},
            }
        ),
    )
    process = MagicMock()
    monkeypatch.setattr(developer, 'process_conversation', process)

    response = developer._create_conversation_from_segments(
        'uid1', _eligible_meeting_request(client_session_id='meeting-session-1')
    )

    assert response.id == expected_id
    assert response.meeting_treatment_eligible is True
    process.assert_not_called()


def test_short_desktop_meeting_stays_ordinary_conversation(monkeypatch):
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock())
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock())

    def _process(_uid, _language, conversation, **kwargs):
        return Conversation(
            id='short-meeting',
            created_at=NOW,
            started_at=conversation.started_at,
            finished_at=conversation.finished_at,
            source=conversation.source,
            language=conversation.language,
            structured={'title': 'Short call'},
            transcript_segments=conversation.transcript_segments,
            external_data=conversation.external_data,
            status=ConversationStatus.completed,
        )

    monkeypatch.setattr(developer, 'process_conversation', _process)

    response = developer._create_conversation_from_segments('uid1', _request(conversation_role='meeting'))

    assert response.status == 'completed'
    assert response.meeting_treatment_eligible is False


def test_completed_ambient_retry_cannot_reclassify_conversation_as_meeting(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'ambient-session-1')
    monkeypatch.setattr(
        conversations_db,
        'get_conversation',
        MagicMock(
            return_value={
                'id': expected_id,
                'source': 'desktop',
                'status': 'completed',
                'discarded': False,
                'structured': {'title': 'Ambient capture'},
                'external_data': {'conversation_role': 'ambient'},
            }
        ),
    )
    monkeypatch.setattr(developer, 'process_conversation', MagicMock())

    developer._create_conversation_from_segments(
        'uid1', _request(client_session_id='ambient-session-1', conversation_role='meeting')
    )


def test_client_session_id_concurrent_claim_loser_retries_without_processing(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'local-session-1')
    monkeypatch.setattr(
        conversations_db,
        'get_conversation',
        MagicMock(side_effect=[None, {'id': expected_id, 'status': 'processing', 'discarded': False}]),
    )
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=False))
    process = MagicMock()
    monkeypatch.setattr(developer, 'process_conversation', process)

    with pytest.raises(HTTPException) as error:
        developer._create_conversation_from_segments('uid1', _request(client_session_id='local-session-1'))

    assert error.value.status_code == 503
    assert raise_site_of(error.value) == 'from_segments_processing_in_flight'
    process.assert_not_called()


@pytest.mark.parametrize(
    'rollout_mode', [pytest.param('off', id='flag-off'), pytest.param('shadow', id='outside-cohort')]
)
@pytest.mark.parametrize('claim_race', [False, True], ids=['existing-claim', 'claim-race'])
@pytest.mark.parametrize(('platform', 'source'), [('ios', 'phone'), ('macos', 'desktop')])
def test_keyed_processing_replay_is_retryable_without_continuation(
    monkeypatch, segment_api_client, caplog, rollout_mode, claim_race, platform, source
):
    session = 'keyed-replay'
    conversation_id = developer._from_segments_conversation_id('uid1', session)
    row = {'id': conversation_id, 'status': ConversationStatus.processing, 'discarded': False}
    monkeypatch.setenv(refactor_modes.FROM_SEGMENTS_CONTINUED_PROCESSING_MODE_ENV, rollout_mode)
    monkeypatch.setenv(refactor_modes.FROM_SEGMENTS_CONTINUED_PROCESSING_SERVE_PERCENT_ENV, '0')
    monkeypatch.setenv(
        refactor_modes.FROM_SEGMENTS_CONTINUED_PROCESSING_SERVE_UID_SHA256S_ENV,
        refactor_modes.uid_digest('another-user'),
    )
    lookup = MagicMock(side_effect=[None, row, row] if claim_race else [row, row])
    claim = MagicMock(return_value=False)
    process = MagicMock()
    monkeypatch.setattr(conversations_db, 'get_conversation', lookup)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    monkeypatch.setattr(developer, 'process_conversation', process)
    body = _request(source=source, client_session_id=session).model_dump(mode='json')
    headers = {'X-App-Platform': platform}
    path = '/v1/conversations/from-segments'

    active = segment_api_client.post(path, headers=headers, json=body)

    assert active.status_code == 503
    assert active.headers['Retry-After'] == '2'
    assert any(getattr(record, 'raise_site', None) == 'from_segments_processing_in_flight' for record in caplog.records)
    assert claim.call_count == int(claim_race)
    assert row['status'] == ConversationStatus.processing

    row['status'] = ConversationStatus.completed
    completed = segment_api_client.post(path, headers=headers, json=body)

    assert completed.status_code == 200
    assert completed.json()['id'] == conversation_id
    assert completed.json()['status'] == 'completed'
    process.assert_not_called()


def test_client_session_id_stale_claim_is_deleted_and_reprocessed(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'local-session-1')
    stale_claim = {
        'id': expected_id,
        'status': 'processing',
        'discarded': False,
        'external_data': {
            'from_segments_client_session_id': 'local-session-1',
            'from_segments_claimed_at': datetime.now(timezone.utc) - timedelta(minutes=30),
        },
    }
    delete = MagicMock()
    process = MagicMock(side_effect=lambda _uid, _language, conversation, **kwargs: conversation)
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=stale_claim))
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(developer, 'process_conversation', process)

    response = developer._create_conversation_from_segments('uid1', _request(client_session_id='local-session-1'))

    assert response.id == expected_id
    delete.assert_called_once_with('uid1', expected_id)
    process.assert_called_once()


@pytest.mark.parametrize(
    'stored_projection',
    [
        pytest.param(
            {
                'schema_version': 1,
                'transcript_sha256': '0' * 64,
                'structure': {'title': 'Local summary'},
                'provenance': {
                    'model_id': 'local-model',
                    'runtime': 'mlx',
                    'device_class': 'mac',
                    'generated_at': NOW.isoformat(),
                },
            },
            id='valid-display-projection',
        ),
        pytest.param({'legacy': 'unparseable'}, id='incompatible-display-projection'),
    ],
)
@pytest.mark.parametrize(
    ('first_failure', 'expected_raise_site'),
    [
        ('budget', 'request_budget_exhausted'),
        ('enrichment_saturation', 'from_segments_enrichment_saturated'),
    ],
)
def test_retryable_cut_keeps_claim_and_next_upload_resumes_same_row(
    monkeypatch, stored_projection, first_failure, expected_raise_site
):
    row = {}
    process_kwargs = []
    persisted_payloads = []
    initial_request = _request(client_session_id='local-session-1')
    if stored_projection.get('schema_version') == 1:
        initial_transcript = [
            developer.stored_transcript_segment(segment) for segment in initial_request.transcript_segments
        ]
        initial_digest = transcript_sha256_for_binding(initial_transcript)
        assert initial_digest is not None
        stored_projection = {**stored_projection, 'transcript_sha256': initial_digest}
        initial_request = _request(client_session_id='local-session-1', client_processing=stored_projection)

    def create(_uid, payload, *, idempotent):
        assert idempotent and not row
        row.update(payload)
        return True

    def rollback(_uid, conversation_id):
        assert row['id'] == conversation_id
        assert row['status'] == ConversationStatus.processing
        row['status'] = ConversationStatus.in_progress
        return True

    def admit_side_effect(_uid, conversation_id, *, extra_updates):
        assert row['id'] == conversation_id
        assert row['status'] == ConversationStatus.in_progress
        row['status'] = ConversationStatus.processing
        return True

    def process(_uid, _language, conversation, **kwargs):
        process_kwargs.append(kwargs)
        if processor.call_count == 1:
            if first_failure == 'budget':
                raise conversation_processing_http_exception(RequestDeadlineExceeded('budget spent'))
            raise FromSegmentsEnrichmentSaturated('pool full')
        assert conversation.id == row['id']
        assert conversation.transcript_segments[0].text == 'hello world'
        assert conversation.client_processing is None
        conversation.status = ConversationStatus.completed
        return conversation

    processor = MagicMock(side_effect=process)
    create_claim = MagicMock(side_effect=create)
    admit = MagicMock(side_effect=admit_side_effect)
    delete = MagicMock()
    event = MagicMock()
    bind_projection = MagicMock(return_value=False)

    def persist(_uid, data):
        persisted_payloads.append(dict(data))
        row.update(data)

    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *_args, **_kwargs: dict(row) or None)
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(conversations_db, 'bind_client_processing', bind_projection)
    monkeypatch.setattr(developer, 'client_summaries_at_cap_enabled', lambda: True)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', create_claim)
    monkeypatch.setattr(developer.lifecycle_service, 'rollback_processing_admission', rollback)
    monkeypatch.setattr(developer.lifecycle_service, 'admit_processing', admit)
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', persist)
    monkeypatch.setattr(developer, 'process_conversation', processor)
    monkeypatch.setattr(developer, 'record_product_event', event)

    with pytest.raises(HTTPException) as cut:
        developer._create_conversation_from_segments('uid1', initial_request)
    assert cut.value.status_code == 503
    assert cut.value.headers == {'Retry-After': '2'}
    assert raise_site_of(cut.value) == expected_raise_site
    assert row['status'] == ConversationStatus.in_progress
    event.assert_not_called()
    if stored_projection.get('schema_version') == 1:
        persisted_projection = row.get('client_processing')
        assert persisted_projection is not None
        assert persisted_projection['transcript_sha256'] == stored_projection['transcript_sha256']
        assert persisted_projection['structure']['title'] == stored_projection['structure']['title']
        stored_projection = persisted_projection
    else:
        row['client_processing'] = dict(stored_projection)

    retry_segments = [{**_segment(), 'text': 'changed on retry'}]
    retry_digest = transcript_sha256_for_binding(retry_segments)
    assert retry_digest is not None
    retry_projection = {
        'schema_version': 1,
        'transcript_sha256': retry_digest,
        'structure': {'title': 'Retry supplied summary'},
        'provenance': {
            'model_id': 'local-model',
            'runtime': 'mlx',
            'device_class': 'mac',
            'generated_at': NOW.isoformat(),
        },
    }
    retry_request = _request(
        client_session_id='local-session-1',
        transcript_segments=retry_segments,
        client_processing=retry_projection,
    )
    assert (
        developer._accepted_client_projection(
            retry_request, [developer.stored_transcript_segment(segment) for segment in retry_segments]
        )
        is not None
    )
    response = developer._create_conversation_from_segments(
        'uid1',
        retry_request,
        client_kind='ios',
        app_build='12574',
    )
    assert response.status == 'completed'
    assert response.id == row['id']
    assert row['status'] == ConversationStatus.completed
    create_claim.assert_called_once()
    admit.assert_called_once_with('uid1', row['id'], extra_updates={'external_data.from_segments_claimed_at': ANY})
    delete.assert_not_called()
    assert len(process_kwargs) == 2
    assert 'client_projection' not in process_kwargs[1]
    assert len(persisted_payloads) == 1
    assert 'client_processing' not in persisted_payloads[0]
    assert row['client_processing'] == stored_projection
    bind_projection.assert_not_called()
    event.assert_called_once_with('conversation_created', client_kind='ios', app_build='12574', uid='uid1')


@pytest.mark.parametrize(
    ('mode', 'platform', 'source', 'client_kind'),
    [
        ('off', 'ios', 'phone', 'mobile_ios'),
        ('off', 'macos', 'desktop', 'desktop_macos'),
        ('serve', 'ios', 'phone', 'mobile_ios'),
        ('serve', 'macos', 'desktop', 'desktop_macos'),
    ],
)
async def test_notes_continue_after_http_deadline_and_same_row_replays(
    monkeypatch, segment_api_app, caplog, mode, platform, source, client_kind
):
    row = {}
    entered_notes = Event()
    release_notes = Event()
    finished = Event()
    worker_timing_finished = Event()
    delete = MagicMock()
    event = MagicMock()
    tasks = []
    monkeypatch.setenv(developer.FROM_SEGMENTS_CONTINUED_PROCESSING_MODE_ENV, mode)
    monkeypatch.setattr(request_deadline, 'FROM_SEGMENTS_REQUEST_BUDGET_SECONDS', 1.0)
    caplog.set_level(logging.INFO, logger='utils.other.from_segments_timing')
    timed_worker = developer._timed_from_segments_steps

    def track_worker(process, timing):
        result = yield from timed_worker(process, timing)
        worker_timing_finished.set()
        return result

    monkeypatch.setattr(developer, '_timed_from_segments_steps', track_worker)

    def create(_uid, payload, *, idempotent):
        assert idempotent and not row
        row.update(payload)
        return True

    worker_threads: list[str] = []

    def process(_uid, _language, conversation, **kwargs):
        # The actual notes mount uses this cap. The injected provider needs
        # more time than the HTTP deadline, even for a replay of this request.
        worker_threads.append(current_thread().name)
        assert request_deadline.capped_deadline_seconds(180.0) == 180.0
        assert conversation.transcript_segments[0].text == _segment()['text']

        def provider():
            with notes.notes_observation():
                entered_notes.set()
                assert release_notes.wait(5)

        yield AsyncStep(lambda: asyncio.to_thread(provider), run_sync=provider)
        conversation.status = ConversationStatus.completed
        return conversation

    def persist(_uid, payload):
        row.update(payload)
        return True

    claim = MagicMock(side_effect=create)
    processor = MagicMock(side_effect=process)
    rollback = MagicMock()
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *_args, **_kwargs: dict(row) or None)
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    monkeypatch.setattr(developer.lifecycle_service, 'rollback_processing_admission', rollback)
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', persist)
    monkeypatch.setattr(developer, 'continued_conversation_steps', processor)
    monkeypatch.setattr(
        developer, 'process_conversation', lambda *args, **kwargs: developer.run_inline(processor(*args, **kwargs))
    )

    def record_event(*args, **kwargs):
        event(*args, **kwargs)
        finished.set()

    monkeypatch.setattr(developer, 'record_product_event', record_event)
    body = _request(source=source, client_session_id='ondevice-test').model_dump(mode='json')
    path = '/v1/conversations/from-segments'
    headers = {'X-App-Platform': platform, 'X-App-Build': '12574'}

    start_background_task = developer.start_background_task

    def track_task(*args, **kwargs):
        task = start_background_task(*args, **kwargs)
        tasks.append(task)
        return task

    monkeypatch.setattr(developer, 'start_background_task', track_task)
    async with AsyncClient(transport=ASGITransport(app=segment_api_app), base_url='http://test') as client:
        try:
            first = await client.post(path, headers=headers, json=body)
            assert first.status_code == 503
            assert first.headers['Retry-After'] == '2'
            assert entered_notes.is_set()
            assert row['status'] == ConversationStatus.processing
            assert len(tasks) == int(mode == 'serve')

            active = await client.post(path, headers=headers, json=body)
            assert active.status_code == 503
            assert active.json() == first.json()
            assert len(tasks) == int(mode == 'serve')
        finally:
            release_notes.set()
            await asyncio.gather(*tasks)
        assert await asyncio.to_thread(finished.wait, 5)
        assert await asyncio.to_thread(worker_timing_finished.wait, 5)

        retry = await client.post(path, headers=headers, json=body)

    assert retry.status_code == 200
    assert retry.json()['status'] == 'completed'
    assert retry.json()['id'] == row['id']
    assert row['status'] == ConversationStatus.completed
    claim.assert_called_once()
    processor.assert_called_once()
    if mode == 'off':
        assert worker_threads and worker_threads[0].startswith(f'{platform}-from-segments')
    event.assert_called_once_with('conversation_created', client_kind=client_kind, app_build='12574', uid='uid1')
    rollback.assert_not_called()
    delete.assert_not_called()
    assert [
        record.raise_site for record in caplog.records if getattr(record, 'event', None) == 'from_segments_503'
    ] == ['request_budget_exhausted', 'from_segments_processing_in_flight']
    timing_entries = [
        json.loads(record.getMessage().split(' ', 1)[1])
        for record in caplog.records
        if getattr(record, 'event', None) == 'from_segments_timing'
    ]
    http_entries = [entry for entry in timing_entries if entry['phase'] == 'http']
    assert [entry['http_status'] for entry in http_entries] == [503, 503, 200]
    initial, active, replay = http_entries
    assert initial['intake_finished_ms'] <= initial['notes_started_ms'] < initial['http_finished_ms']
    assert 'notes_finished_ms' not in initial and 'persisted_ms' not in initial
    assert all('notes_started_ms' not in entry and 'persisted_ms' not in entry for entry in (active, replay))
    assert all(entry['intake_finished_ms'] <= entry['http_finished_ms'] for entry in (active, replay))
    (worker,) = [entry for entry in timing_entries if entry['phase'] == 'worker']
    assert worker['http_status'] == 503
    assert worker['http_finished_ms'] == initial['http_finished_ms']
    assert worker['notes_succeeded'] is True
    assert (
        worker['http_finished_ms']
        < worker['notes_finished_ms']
        <= worker['persisted_ms']
        <= worker['worker_finished_ms']
    )
    allowed_fields = {
        'event',
        'phase',
        'client_kind',
        'keyed',
        'continued',
        'http_status',
        'http_finished_ms',
        'intake_finished_ms',
        'notes_started_ms',
        'notes_finished_ms',
        'notes_succeeded',
        'persisted_ms',
        'worker_finished_ms',
    }
    assert all(entry.keys() <= allowed_fields for entry in timing_entries)
    assert all(entry['client_kind'] == client_kind and entry['keyed'] is True for entry in timing_entries)
    assert all(entry['continued'] is (mode == 'serve') for entry in timing_entries)


def test_timing_emits_closed_label_and_one_http_entry_when_worker_finishes_first(caplog):
    caplog.set_level(logging.INFO, logger='utils.other.from_segments_timing')
    timing = FromSegmentsTiming(monotonic(), 'untrusted-platform', False)

    with timing.worker():
        timing.mark('persisted_ms')
    timing.finish_http(200)

    (record,) = caplog.records
    assert record.phase == 'http'
    assert record.client_kind == 'unknown'
    assert record.keyed is False
    assert record.continued is False
    assert record.persisted_ms <= record.worker_finished_ms <= record.http_finished_ms
    assert 'untrusted-platform' not in record.getMessage()

    async def format_record(_scope, _receive, _send):
        return JsonFormatter('backend', 'test', 'test-project').format(record)

    trace = 'a' * 32
    scope = {'type': 'http', 'headers': [(b'x-cloud-trace-context', f'{trace}/42;o=1'.encode())]}
    formatted = asyncio.run(TraceContextMiddleware(format_record)(scope, None, None))
    assert trace not in formatted
    assert 'logging.googleapis.com/spanId' not in formatted


async def test_eight_waiting_ios_continuations_do_not_starve_a_keyed_android_upload(
    monkeypatch, segment_api_app, caplog
):
    rows = {}
    waiting = 0
    all_waiting = asyncio.Event()
    release_notes = asyncio.Event()
    android_started = []
    monkeypatch.setenv(developer.FROM_SEGMENTS_CONTINUED_PROCESSING_MODE_ENV, 'serve')
    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    caplog.set_level(logging.INFO, logger='utils.other.from_segments_timing')

    def create(_uid, payload, *, idempotent):
        assert idempotent and payload['id'] not in rows
        rows[payload['id']] = dict(payload)
        return True

    def persist(_uid, payload):
        rows[payload['id']].update(payload)
        return True

    def process_android(_uid, _language, conversation, **_kwargs):
        assert request_deadline.request_deadline_remaining_seconds() <= 25.0
        android_started.append(monotonic())
        conversation.status = ConversationStatus.completed
        return conversation

    @asynccontextmanager
    async def use_fake_model(model):
        yield model

    class SlowModel:
        async def ainvoke(self, _messages):
            nonlocal waiting
            assert request_deadline.capped_deadline_seconds(180.0) == 180.0
            assert get_current_context().feature == Features.CONVERSATION_STRUCTURE
            waiting += 1
            if waiting == 8:
                all_waiting.set()
            await release_notes.wait()
            return SimpleNamespace(content='{"title": "Synthetic notes"}')

    def structured_steps(uid, language, conversation, *, async_notes, **_kwargs):
        assert async_notes
        prefix = ConversationPromptPrefix(
            conversation_id=conversation.id,
            context='FULL TRANSCRIPT\nSynthetic conversation for an async model wait.',
            has_usable_content=True,
        )
        with conversation_pipeline.track_usage(uid, Features.CONVERSATION_STRUCTURE):
            structured = yield from notes.conversation_notes_steps(
                prefix,
                uid=uid,
                started_at=conversation.started_at,
                language_code=language,
                tz='UTC',
                task_intelligence_capture=False,
            )
        assert structured.title == 'Synthetic notes'
        return structured, False

    monkeypatch.setattr(notes, 'isolated_notes_model', use_fake_model)
    monkeypatch.setattr(notes, 'get_llm', lambda *_args, **_kwargs: SlowModel())
    monkeypatch.setattr(conversation_pipeline, '_get_structured_steps', structured_steps)
    monkeypatch.setattr(conversation_pipeline, '_enrich_meeting_context', lambda *_args: None)
    monkeypatch.setattr(conversation_pipeline, 'resolve_speakers_for_processing', lambda *_args, **_kwargs: False)
    monkeypatch.setattr(conversation_pipeline.early_abort, 'checkpoint_for', lambda *_args: None)
    monkeypatch.setattr(conversation_pipeline, 'exclude_from_derived', lambda *_args, **_kwargs: True)
    monkeypatch.setattr(conversation_pipeline, 'record_capture_loss', lambda *_args: None)
    monkeypatch.setattr(conversation_pipeline, 'link_duplicate_captures', lambda *_args: None)
    monkeypatch.setattr(conversation_pipeline, 'dispatch_primary_notes_refresh', lambda *_args: None)
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda _uid, cid, **_kwargs: rows.get(cid))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', create)
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', persist)
    monkeypatch.setattr(developer, 'process_conversation', process_android)
    monkeypatch.setattr(developer, 'record_product_event', MagicMock())
    assert request_deadline.FROM_SEGMENTS_REQUEST_BUDGET_SECONDS == 25.0

    with MonitoredThreadPoolExecutor(name='test_from_segments', max_workers=8) as workers:
        # Use a shared pool here so the test also catches a whole pipeline
        # moved to another executor without releasing its slots.
        monkeypatch.setattr(developer, 'from_segments_executor', workers)
        monkeypatch.setattr(developer, 'postprocess_executor', workers)
        async with AsyncClient(transport=ASGITransport(app=segment_api_app), base_url='http://test') as client:

            async def upload(platform, session):
                return await client.post(
                    '/v1/conversations/from-segments',
                    headers={'X-App-Platform': platform},
                    json=_request(source='phone', client_session_id=session).model_dump(mode='json'),
                )

            slow_uploads = [asyncio.create_task(upload('ios', f'slow-notes-{index}')) for index in range(8)]
            try:
                await asyncio.wait_for(all_waiting.wait(), timeout=5)
                assert len(rows) == 8
                assert all(row['status'] == ConversationStatus.processing for row in rows.values())
                assert workers.active_count == 0

                sent = monotonic()
                response = await upload('android', 'independent-android-upload')
                elapsed = monotonic() - sent
                assert response.status_code == 200
                assert response.json()['status'] == 'completed'
                assert len(android_started) == 1
                assert sent <= android_started[0] < sent + 25.0
                assert elapsed < 25.0
                assert not any(upload.done() for upload in slow_uploads)
                print(
                    f'eight iOS continuations waiting; Android started in {android_started[0] - sent:.3f}s '
                    f'and completed in {elapsed:.3f}s (25.0s budget)'
                )
            finally:
                release_notes.set()
                slow_responses = await asyncio.gather(*slow_uploads)

    assert [response.status_code for response in slow_responses] == [200] * 8
    ios_timings = [
        record
        for record in caplog.records
        if getattr(record, 'event', None) == 'from_segments_timing' and record.client_kind == 'mobile_ios'
    ]
    assert len(ios_timings) == 8
    for timing in ios_timings:
        assert timing.phase == 'http'
        assert timing.http_status == 200
        assert timing.notes_succeeded
        assert timing.notes_started_ms <= timing.notes_finished_ms <= timing.persisted_ms <= timing.http_finished_ms


@pytest.mark.parametrize(
    ('mode', 'failure', 'raise_site'),
    [
        ('serve', 'provider', 'conversation_processing_retryable'),
        ('off', 'notes_dependency', 'conversation_processing_retryable'),
        ('off', 'admission_budget', 'request_budget_exhausted'),
    ],
)
@pytest.mark.parametrize(('platform', 'source'), [('ios', 'phone'), ('macos', 'desktop')])
def test_retryable_cut_retains_claim_and_fast_retry_returns_completed(
    monkeypatch, segment_api_client, caplog, mode, failure, raise_site, platform, source
):
    row = {}
    session = 'ondevice-provider-timeout'
    monkeypatch.setenv(developer.FROM_SEGMENTS_CONTINUED_PROCESSING_MODE_ENV, mode)

    def create(_uid, payload, *, idempotent):
        assert idempotent and not row
        row.update(payload)
        return True

    def rollback(_uid, conversation_id):
        assert row['status'] == ConversationStatus.processing
        assert row['id'] == conversation_id
        row['status'] = ConversationStatus.in_progress
        return True

    def admit(_uid, conversation_id, *, extra_updates):
        assert row['status'] == ConversationStatus.in_progress
        assert row['id'] == conversation_id
        row['status'] = ConversationStatus.processing
        row['external_data']['from_segments_claimed_at'] = extra_updates['external_data.from_segments_claimed_at']
        return True

    def process(_uid, _language, conversation, **kwargs):
        if failure == 'notes_dependency' and processor.call_count == 1:
            try:
                notes.get_conversation_notes(MagicMock())
            except Exception as error:
                raise conversation_processing_http_exception(error) from error

        async def provider():
            if failure == 'provider' and processor.call_count == 1:
                raise TimeoutError('synthetic provider timeout')

        yield AsyncStep(provider)
        assert conversation.transcript_segments[0].text == _segment()['text']
        conversation.status = ConversationStatus.completed
        return conversation

    claim = MagicMock(side_effect=create)
    processor = MagicMock(side_effect=process)
    delete = MagicMock()
    if failure == 'notes_dependency':
        monkeypatch.setattr(notes, 'route_for_uid', lambda _uid: 'new')
        monkeypatch.setattr(
            notes,
            '_shaped_conversation_notes_steps',
            MagicMock(side_effect=DeadlineExceeded('synthetic notes timeout')),
        )
    if failure == 'admission_budget':
        guard = developer.lifecycle_service.processing_admission_guard

        @contextmanager
        def cut_first_admission(*args, **kwargs):
            with guard(*args, **kwargs):
                if admit.call_count == 0:
                    raise RequestDeadlineExceeded('synthetic budget cut at admission')
                yield

        monkeypatch.setattr(developer.lifecycle_service, 'processing_admission_guard', cut_first_admission)
    admit = MagicMock(side_effect=admit)
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *_args, **_kwargs: dict(row) or None)
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    monkeypatch.setattr(developer.lifecycle_service, 'rollback_processing_admission', rollback)
    monkeypatch.setattr(developer.lifecycle_service, 'admit_processing', admit)
    monkeypatch.setattr(
        developer.lifecycle_service, 'persist_processed_conversation', lambda _uid, row_data: row.update(row_data)
    )
    monkeypatch.setattr(developer, 'continued_conversation_steps', processor)
    monkeypatch.setattr(
        developer, 'process_conversation', lambda *args, **kwargs: developer.run_inline(processor(*args, **kwargs))
    )

    path = '/v1/conversations/from-segments'
    headers = {'X-App-Platform': platform}
    first = segment_api_client.post(
        path, headers=headers, json=_request(source=source, client_session_id=session).model_dump(mode='json')
    )
    assert first.status_code == 503
    assert first.headers['Retry-After'] == '2'
    assert row['status'] == ConversationStatus.in_progress
    attributions = [
        (record.raise_site, record.failure_class)
        for record in caplog.records
        if getattr(record, 'event', None) == 'from_segments_503'
    ]
    failure_class = 'request_budget_exhausted' if failure == 'admission_budget' else 'timeout'
    assert attributions == [(raise_site, failure_class)]
    assert not any('synthetic' in record.getMessage() or record.exc_info for record in caplog.records)

    replay = _request(
        source=source, client_session_id=session, transcript_segments=[{**_segment(), 'text': 'retry payload'}]
    )
    retry = segment_api_client.post(path, headers=headers, json=replay.model_dump(mode='json'))
    assert retry.status_code == 200
    assert retry.json()['id'] == row['id']
    assert retry.json()['status'] == 'completed'
    claim.assert_called_once()
    admit.assert_called_once()
    assert processor.call_count == (1 if failure == 'admission_budget' else 2)
    delete.assert_not_called()


@pytest.mark.parametrize('mode', ['off', 'serve'])
@pytest.mark.parametrize(('platform', 'source'), [('ios', 'phone'), ('macos', 'desktop')])
def test_stale_claim_reuses_transcript_and_fences_takeover(monkeypatch, segment_api_client, mode, platform, source):
    session = 'ondevice-stale-claim'
    request = _request(source=source, client_session_id=session)
    conversation_id = developer._from_segments_conversation_id('uid1', session)
    old = datetime.now(timezone.utc) - timedelta(minutes=25)
    metadata = {'from_segments_client_session_id': session, 'from_segments_claimed_at': old}
    row = {
        'id': conversation_id,
        'created_at': request.started_at,
        'started_at': request.started_at,
        'finished_at': request.finished_at,
        'source': source,
        'status': 'processing',
        'structured': {},
        'transcript_segments': [_segment()],
        'processing_admitted_at': old,
        'external_data': metadata,
    }
    reclaim = MagicMock(return_value=False)
    delete = MagicMock()
    processor = MagicMock()
    monkeypatch.setenv(developer.FROM_SEGMENTS_CONTINUED_PROCESSING_MODE_ENV, mode)
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *_args, **_kwargs: dict(row))
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(developer.lifecycle_service, 'reclaim_stale_processing', reclaim)
    monkeypatch.setattr(developer, 'process_conversation', processor)

    def upload():
        return segment_api_client.post(
            '/v1/conversations/from-segments',
            json=request.model_dump(mode='json'),
            headers={'X-App-Platform': platform},
        )

    assert upload().status_code == 503
    reclaim.assert_called_once_with(
        'uid1',
        conversation_id,
        expected_fields={'processing_admitted_at': old, 'external_data': metadata},
        extra_updates={'external_data.from_segments_claimed_at': ANY},
    )
    processor.assert_not_called()
    delete.assert_not_called()

    row['processing_admitted_at'] = datetime.now(timezone.utc)
    assert upload().status_code == 503
    reclaim.assert_called_once()  # A fresh heartbeat wins even with an old claim timestamp.


def test_slow_preflight_hits_http_budget_before_any_claim(monkeypatch, segment_api_client, caplog):
    release = Event()
    finished = Event()
    create = MagicMock()

    def lookup(*args, **kwargs):
        try:
            assert release.wait(5)
        finally:
            finished.set()
        return None

    monkeypatch.setattr(request_deadline, 'FROM_SEGMENTS_REQUEST_BUDGET_SECONDS', 1.0)
    monkeypatch.setattr(conversations_db, 'get_conversation', lookup)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', create)
    try:
        response = segment_api_client.post(
            '/v1/conversations/from-segments', json=_request(client_session_id='slow-intake').model_dump(mode='json')
        )
        assert response.status_code == 503
        assert not finished.is_set()
    finally:
        release.set()
    assert finished.wait(3)
    create.assert_not_called()
    assert any(getattr(record, 'raise_site', None) == 'request_budget_exhausted' for record in caplog.records)


def test_client_session_id_claim_is_released_when_processing_fails(monkeypatch):
    expected_id = developer._from_segments_conversation_id('uid1', 'local-session-1')
    delete = MagicMock()
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(developer, 'process_conversation', MagicMock(side_effect=RuntimeError('boom')))

    try:
        developer._create_conversation_from_segments('uid1', _request(client_session_id='local-session-1'))
    except RuntimeError:
        pass
    else:
        raise AssertionError('expected processing failure')

    delete.assert_called_once_with('uid1', expected_id)


@pytest.mark.parametrize('headers', [{}, {'X-App-Platform': 'macos'}], ids=['default', 'macos'])
def test_from_segments_returns_byok_rate_limit_and_releases_idempotent_claim(monkeypatch, headers):
    """Typed processing errors retain the existing idempotent cleanup path."""
    expected_id = developer._from_segments_conversation_id('uid1', 'byok-rate-limited-session')
    delete = MagicMock()
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(
        developer,
        'process_conversation',
        MagicMock(
            side_effect=HTTPException(
                status_code=429,
                detail={
                    'code': 'byok_rate_limit',
                    'message': 'The configured provider account is rate limited. Please retry later or check its limits.',
                },
            )
        ),
    )
    monkeypatch.setattr(
        developer,
        'resolve_client_device_from_request',
        lambda _request: SimpleNamespace(client_device_id=None, platform=None),
    )

    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_current_user_uid] = lambda: 'uid1'
    response = TestClient(app).post(
        '/v1/conversations/from-segments',
        headers=headers,
        json=_request(client_session_id='byok-rate-limited-session').model_dump(mode='json'),
    )

    assert response.status_code == 429
    assert response.json()['detail']['code'] == 'byok_rate_limit'
    assert (
        response.json()['detail']['message']
        == 'The configured provider account is rate limited. Please retry later or check its limits.'
    )
    delete.assert_called_once_with('uid1', expected_id)


async def test_saturated_macos_executor_answers_503_without_claim_and_does_not_block_ios(monkeypatch, segment_api_app):
    """A full macOS worker pool returns 503 with no claim and never holds up iOS."""
    entered = Event()
    release = Event()
    claims: list[str] = []
    monkeypatch.setenv(developer.FROM_SEGMENTS_CONTINUED_PROCESSING_MODE_ENV, 'off')
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        developer.lifecycle_service,
        'create_processing_conversation',
        lambda _uid, payload, *, idempotent: (claims.append(payload['id']), True)[1],
    )
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', lambda *_args, **_kwargs: True)
    monkeypatch.setattr(developer, 'record_product_event', MagicMock())

    def process(_uid, _language, conversation, **_kwargs):
        if getattr(conversation.source, 'value', conversation.source) == 'desktop':
            entered.set()
            release.wait(5)
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', process)
    with MonitoredThreadPoolExecutor(
        name='test_macos_saturated', max_workers=1, max_queue_size=0, wait_on_saturation=True
    ) as tiny_mac_pool:
        monkeypatch.setitem(developer.BACKGROUND_FROM_SEGMENTS_EXECUTORS, 'desktop_macos', tiny_mac_pool)
        async with AsyncClient(transport=ASGITransport(app=segment_api_app), base_url='http://test') as client:
            first_mac = asyncio.create_task(
                client.post(
                    '/v1/conversations/from-segments',
                    headers={'X-App-Platform': 'macos'},
                    json=_request(source='desktop', client_session_id='mac-slot-holder').model_dump(mode='json'),
                )
            )
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                # Only the probes need a short deadline once the macOS worker is occupied.
                monkeypatch.setattr(request_deadline, 'FROM_SEGMENTS_REQUEST_BUDGET_SECONDS', 0.6)
                ios_resp = await client.post(
                    '/v1/conversations/from-segments',
                    headers={'X-App-Platform': 'ios'},
                    json=_request(source='phone', client_session_id='ios-independent').model_dump(mode='json'),
                )
                assert ios_resp.status_code == 200
                assert ios_resp.json()['status'] == 'completed'

                second_mac = await client.post(
                    '/v1/conversations/from-segments',
                    headers={'X-App-Platform': 'macos'},
                    json=_request(source='desktop', client_session_id='mac-overflow').model_dump(mode='json'),
                )
                assert second_mac.status_code == 503
                assert developer._from_segments_conversation_id('uid1', 'mac-overflow') not in claims
            finally:
                release.set()
                await first_mac


def test_client_session_id_atomic_claim_winner_processes_once(monkeypatch):
    process = MagicMock(side_effect=lambda _uid, _language, conversation, **kwargs: conversation)
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(developer, 'process_conversation', process)

    developer._create_conversation_from_segments('uid1', _request(client_session_id='local-session-1'))

    process.assert_called_once()


def test_client_session_id_aliases_and_trimming():
    request = _request(client_id='  local-client-1  ')
    desktop_request = _request(client_conversation_id='local-conversation-1')

    assert request.client_session_id == 'local-client-1'
    assert desktop_request.client_session_id == 'local-conversation-1'


def test_from_segments_renews_processing_lease_during_live_processing(monkeypatch):
    """A from-segments conversation admitted to processing must keep its admission
    lease fresh while process_conversation runs, so the crash-orphan sweep never
    terminalizes active work (#10461 ownership fence for every live producer)."""
    import threading

    lease_renewed = threading.Event()

    def fake_renew(_uid, _conversation_id):
        lease_renewed.set()
        return True

    monkeypatch.setattr(developer.lifecycle_service.jobs_db, 'renew_processing_lease', fake_renew)
    monkeypatch.setattr(developer.lifecycle_service, '_processing_lease_renewal_interval', lambda: 0.001)

    def blocking_process(_uid, _language, conversation, **kwargs):
        assert lease_renewed.wait(timeout=5.0), 'lease not renewed during from-segments processing'
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(developer, 'process_conversation', blocking_process)

    developer._create_conversation_from_segments('uid1', _request(client_session_id='local-session-lease'))

    assert lease_renewed.is_set()


def _upload_with_bad_segments(**overrides):
    segments = [
        {'text': 'early', 'speaker': 'SPEAKER_00', 'is_user': True, 'start': -0.4, 'end': 0.6},
        {'text': 'instant', 'speaker': 'SPEAKER_01', 'is_user': False, 'start': 2.0, 'end': 2.0},
        {'text': '   ', 'speaker': 'SPEAKER_01', 'is_user': False, 'start': 3.0, 'end': 4.0},
        {'text': 'fine', 'speaker': 'SPEAKER_00', 'is_user': True, 'start': 5.0, 'end': 6.5},
        {'text': 'backwards', 'speaker': 'SPEAKER_00', 'is_user': True, 'start': 9.0, 'end': 8.0},
    ]
    body = _request(transcript_segments=segments, client_session_id='stuck-recording').model_dump(mode='json')
    return {**body, **overrides}


@pytest.fixture
def captured_uploads(monkeypatch):
    captured = []
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(
        developer,
        'resolve_client_device_from_request',
        lambda _request: SimpleNamespace(client_device_id=None, platform=None),
    )

    def process(_uid, _language, conversation, **_kwargs):
        captured.append(conversation)
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', process)
    return captured


def test_first_party_upload_lands_when_some_segments_are_unusable(captured_uploads, segment_api_client, caplog):
    """Devices hold the only copy and resend the same bytes, so one bad segment kept a recording out for weeks."""
    with caplog.at_level(logging.WARNING, logger='routers.developer_segments'):
        response = segment_api_client.post('/v1/conversations/from-segments', json=_upload_with_bad_segments())

    assert response.status_code == 200, response.text
    conversation = captured_uploads[0]
    assert [(s.text, s.start, s.end) for s in conversation.transcript_segments] == [
        ('early', 0.0, 0.6),
        ('instant', 2.0, 2.1),
        ('fine', 5.0, 6.5),
        ('backwards', 9.0, 9.1),
    ]
    assert conversation.created_at == conversation.started_at == NOW
    line = next(r.getMessage() for r in caplog.records if 'from_segments_repaired' in r.getMessage())
    assert 'segments=5 kept=4 end_not_after_start=2 negative_start=1 empty_text=1 finished_at=0' in line
    assert 'instant' not in line and 'uid1' not in line and 'stuck-recording' not in line


def test_first_party_upload_recalculates_an_end_that_is_not_after_the_start(captured_uploads, segment_api_client):
    response = segment_api_client.post(
        '/v1/conversations/from-segments', json=_upload_with_bad_segments(finished_at=NOW.isoformat())
    )

    assert response.status_code == 200, response.text
    assert captured_uploads[0].started_at == NOW
    assert captured_uploads[0].finished_at == NOW + timedelta(seconds=9.1)


def test_upload_without_any_text_is_still_refused(captured_uploads, segment_api_client):
    blank = [{**_segment(), 'text': ' '}]
    response = segment_api_client.post(
        '/v1/conversations/from-segments', json=_upload_with_bad_segments(transcript_segments=blank)
    )

    assert response.status_code == 422
    assert captured_uploads == []


def test_public_api_still_reports_an_unusable_segment(captured_uploads, segment_api_client):
    response = segment_api_client.post('/v1/dev/user/conversations/from-segments', json=_upload_with_bad_segments())

    assert response.status_code == 422
    assert captured_uploads == []


def test_repair_keeps_capture_ranges_aligned_and_leaves_valid_uploads_alone():
    valid = _request()
    assert developer.developer_segments.repair_segments(valid, 'desktop_macos') is valid

    request = _request(
        transcript_segments=[{**_segment(), 'text': ''}, _segment()],
        capture_key={'capture_root': 'root'},
        capture_segment_ranges=[{'start': 0, 'end': 10}, {'start': 10, 'end': 20}],
    )
    repaired = developer.developer_segments.repair_segments(request, 'desktop_macos')
    assert [r.start for r in repaired.capture_segment_ranges] == [10]
    assert len(repaired.transcript_segments) == 1


def test_from_segments_rejects_timezone_naive_timestamps_with_422():
    """GH #13505: a naive finished_at against the tz-aware started_at default made
    the handler's finished_at <= started_at check raise TypeError — an uncaught
    500 on a malformed body (the scripted-client failure shape). The shared model
    now rejects offset-naive timestamps at validation, so both the developer and
    first-party from-segments routes answer 422 instead."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match='timezone offset'):
        developer.CreateConversationFromTranscriptRequest.model_validate(
            {**_request_data(), 'finished_at': '2026-01-01T00:00:01'}
        )

    with pytest.raises(ValidationError, match='timezone offset'):
        developer.CreateConversationFromTranscriptRequest.model_validate(
            {**_request_data(), 'started_at': '2026-01-01T00:00:00'}
        )

    # Offset-aware values still validate.
    assert developer.CreateConversationFromTranscriptRequest.model_validate(_request_data()).finished_at is not None


def _request_data():
    return {
        'transcript_segments': [_segment()],
        'source': 'desktop',
        'started_at': NOW,
        'finished_at': NOW.replace(second=2),
        'language': 'en',
    }


@pytest.mark.parametrize(
    'reason',
    [
        'recording_disabled',
        'system_sleep',
        'app_terminated',
        'paywall',
        'microphone_unavailable',
        'device_unavailable',
        'silent_mic_exhausted',
        'rotation_failed',
        'stt_fallback',
        'settings_change',
    ],
)
def test_from_segments_accepts_newer_desktop_finalization_reasons(reason):
    """GH #19328: the desktop client's TranscriptionFinalizationReason enum grew
    these ten cases without the backend's Literal being updated, so every
    local_segments upload carrying one of them 422'd silently and the recording
    was lost. The field is opaque client metadata (only 'max_duration_rotation'
    is ever compared downstream), so it must accept any string, not a closed set."""
    request = developer.CreateConversationFromTranscriptRequest.model_validate(
        {**_request_data(), 'conversation_finalization_reason': reason}
    )
    assert request.conversation_finalization_reason == reason


def test_dev_from_segments_route_uses_the_dedicated_rate_limited_dependency():
    """GH #13505: the developer from-segments route must not ride the bare
    conversations:write dependency — it needs the dedicated
    dev:conversations_from_segments budget on top of the shared ceiling."""
    import inspect

    parameter = inspect.signature(developer.create_conversation_from_segments).parameters['uid']
    # fastapi.Depends is a factory, so assert on the resolved dependency itself.
    assert parameter.default.dependency is developer.get_uid_with_conversations_from_segments_write


@pytest.mark.parametrize(
    'platform,client_kind',
    [('ios', 'mobile_ios'), ('macos', 'desktop_macos'), ('', 'unknown')],
)
@pytest.mark.parametrize('metric_failure', [False, True])
@pytest.mark.parametrize('developer_auth', [False, True])
def test_product_creation_metric_through_http(monkeypatch, platform, client_kind, metric_failure, developer_auth):
    from prometheus_client import CollectorRegistry, Counter
    from utils import product_metrics

    registry = CollectorRegistry()
    counter = Counter(
        'omi_product_event_total',
        'Events',
        ['event', 'client_kind', 'app_build', 'outcome', 'source', 'op'],
        registry=registry,
    )
    if metric_failure:
        counter.labels = MagicMock(side_effect=RuntimeError('metrics unavailable'))
    monkeypatch.setattr(product_metrics, 'OMI_PRODUCT_EVENT_TOTAL', counter)
    monkeypatch.setattr(product_metrics, '_builds', set())
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())
    monkeypatch.setattr(developer, 'process_conversation', lambda _uid, _language, conversation, **kwargs: conversation)
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_current_user_uid] = lambda: 'uid1'
    route = '/v1/conversations/from-segments'
    if developer_auth:
        app.dependency_overrides[developer.get_uid_with_conversations_from_segments_write] = lambda: 'uid1'
        route = '/v1/dev/user/conversations/from-segments'
        client_kind = 'unknown'
    client = TestClient(app)
    payload = _request(client_session_id='metric-session').model_dump(mode='json')
    response = client.post(
        route,
        json=payload,
        headers={'X-App-Version': '0.12.365', 'X-App-Platform': platform},
    )
    assert response.status_code == 200, response.text
    labels = dict(
        event='conversation_created',
        client_kind=client_kind,
        app_build='unknown' if developer_auth else '0.12.365',
        outcome='none',
        source='none',
        op='none',
    )
    if not metric_failure:
        assert registry.get_sample_value('omi_product_event_total', labels) == 1

    # Replaying an existing row must not count a new creation.
    monkeypatch.setattr(
        conversations_db,
        'get_conversation',
        MagicMock(
            return_value={
                'id': response.json()['id'],
                'status': 'completed',
                'discarded': False,
            }
        ),
    )
    replay = client.post(
        route,
        json=payload,
        headers={'X-App-Version': '0.12.365', 'X-App-Platform': platform},
    )
    assert replay.status_code == 200, replay.text
    if not metric_failure:
        assert registry.get_sample_value('omi_product_event_total', labels) == 1


def test_failed_creation_does_not_record_product_metric(monkeypatch):
    record = MagicMock()
    monkeypatch.setattr(developer, 'record_product_event', record)
    monkeypatch.setattr(developer, 'process_conversation', MagicMock(side_effect=RuntimeError('processing failed')))
    with pytest.raises(RuntimeError, match='processing failed'):
        developer._create_conversation_from_segments('uid1', _request())
    record.assert_not_called()


def test_s1_lineage_piggybacks_on_existing_from_segments_claim(monkeypatch):
    claim = MagicMock(return_value=True)
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())

    def _process(_uid, _language, conversation, **kwargs):
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', _process)
    lineage = {
        'version': 1,
        'capability': 'stable_artifact',
        'capture_root': 'local-session-1',
        'clock_domain': 'desktop_session_ms',
        'lineage': 'complete',
        'units': [{'id': '42', 'start_ms': 0, 'end_ms': 1500}],
    }
    request = _request(client_session_id='local-session-1', capture_evidence=lineage)

    developer._create_conversation_from_segments('uid1', request)
    assert claim.call_args.args[1]['external_data']['capture_evidence'] == lineage
    assert claim.call_count == 1  # no new Firestore claim/write operation

    mismatched = _request(client_session_id='local-session-1', capture_evidence={**lineage, 'capture_root': 'foreign'})
    developer._create_conversation_from_segments('uid1', mismatched)
    assert claim.call_args.args[1]['external_data']['capture_evidence']['capability'] == 'unknown'
    assert claim.call_args.args[1]['external_data']['capture_evidence']['reason'] == 'ineligible'

    oversized = _request(
        client_session_id='local-session-1',
        capture_evidence={
            **lineage,
            'units': [
                {'id': f'{index:02d}-' + 'x' * 50, 'start_ms': index, 'end_ms': index + 1} for index in range(64)
            ],
        },
    )
    developer._create_conversation_from_segments('uid1', oversized)
    assert claim.call_args.args[1]['external_data']['capture_evidence']['reason'] == 'overflow'


def test_deleted_session_ack_skips_existing_row_and_processing(monkeypatch):
    cid = developer._from_segments_conversation_id('uid1', 'deleted-session')
    lookup = MagicMock(return_value=True)
    monkeypatch.setattr(developer.conversation_tombstones, 'is_deleted', lookup)
    read = MagicMock()
    process = MagicMock()
    monkeypatch.setattr(conversations_db, 'get_conversation', read)
    monkeypatch.setattr(developer, 'process_conversation', process)
    response = developer._create_conversation_from_segments('uid1', _request(client_session_id='deleted-session'))
    assert response.model_dump() == {
        'id': cid,
        'status': 'deleted',
        'discarded': True,
        'meeting_treatment_eligible': False,
    }
    lookup.assert_called_once_with('uid1', cid)
    read.assert_not_called()
    process.assert_not_called()


@pytest.mark.parametrize('path', ['/v1/conversations/from-segments', '/v1/dev/user/conversations/from-segments'])
def test_deleted_ack_through_both_http_entrypoints(monkeypatch, path):
    monkeypatch.setattr(developer.conversation_tombstones, 'is_deleted', lambda uid, cid: True)
    monkeypatch.setattr(
        developer,
        'resolve_client_device_from_request',
        lambda request: SimpleNamespace(client_device_id=None, platform=None),
    )
    process = MagicMock()
    monkeypatch.setattr(developer, 'process_conversation', process)
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_current_user_uid] = lambda: 'uid1'
    app.dependency_overrides[developer.get_uid_with_conversations_from_segments_write] = lambda: 'uid1'
    payload = _request(client_session_id='deleted-session').model_dump(mode='json')
    for _ in range(2):
        response = TestClient(app).post(path, json=payload)
        assert response.status_code == 200
        assert response.json()['status'] == 'deleted'
        assert response.json()['id'] == developer._from_segments_conversation_id('uid1', 'deleted-session')
    process.assert_not_called()


def test_deleted_ack_also_matches_raw_session_id_tombstone(monkeypatch):
    """A live conversation deleted elsewhere is tombstoned under its raw ws doc id
    (== client_conversation_id alias), not the derived uuid5 — the create guard
    must check both identities."""
    seen = []

    def lookup(uid, key):
        seen.append(key)
        return key == 'raw-ws-doc-id'

    monkeypatch.setattr(developer.conversation_tombstones, 'is_deleted', lookup)
    read = MagicMock()
    process = MagicMock()
    monkeypatch.setattr(conversations_db, 'get_conversation', read)
    monkeypatch.setattr(developer, 'process_conversation', process)
    response = developer._create_conversation_from_segments('uid1', _request(client_session_id='raw-ws-doc-id'))
    assert response.status == 'deleted'
    assert response.id == developer._from_segments_conversation_id('uid1', 'raw-ws-doc-id')
    assert 'raw-ws-doc-id' in seen and developer._from_segments_conversation_id('uid1', 'raw-ws-doc-id') in seen
    read.assert_not_called()
    process.assert_not_called()


def test_pre_persist_tombstone_check_suppresses_delete_race_winner(monkeypatch):
    """A delete committing while processing runs must win: the final persist is
    preceded by a re-check (both identities), and a hit returns the deleted ack,
    purges the processing row, and never reaches the final persist."""
    cid = developer._from_segments_conversation_id('uid1', 'race-session')
    # The tombstone appears only AFTER processing started (the delete committed
    # in that window), so admission passes and the pre-persist re-check fires.
    tombstoned = {'after_process': False}

    def lookup(uid, key):
        return tombstoned['after_process'] and key in (cid, 'race-session')

    monkeypatch.setattr(developer.conversation_tombstones, 'is_deleted', lookup)
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    persisted = MagicMock()
    purged = []

    def fake_process(uid, language, obj, **kwargs):
        # The delete commits while processing runs.
        tombstoned['after_process'] = True
        conv = Conversation(
            id=cid,
            created_at=obj.created_at,
            started_at=obj.started_at,
            finished_at=obj.finished_at,
            language=obj.language,
            source=obj.source,
            structured=Structured(),
        )
        return conv

    monkeypatch.setattr(developer, 'process_conversation', fake_process)
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', persisted)
    # The admission path's create-if-absent must stay hermetic: stub the whole
    # admission so the race window is simulated without Firestore.
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(conversations_db, 'delete_conversation', lambda uid, key: purged.append(key))
    response = developer._create_conversation_from_segments('uid1', _request(client_session_id='race-session'))
    assert response.status == 'deleted'
    persisted.assert_not_called()
    assert purged == [cid]


def test_tombstone_lookup_failure_never_admits_processing(monkeypatch):
    monkeypatch.setattr(
        developer.conversation_tombstones, 'is_deleted', MagicMock(side_effect=RuntimeError('unavailable'))
    )
    process = MagicMock()
    monkeypatch.setattr(developer, 'process_conversation', process)
    with pytest.raises(RuntimeError, match='unavailable'):
        developer._create_conversation_from_segments('uid1', _request(client_session_id='session'))
    process.assert_not_called()


def _calendar_meeting():
    return {
        'calendar_event_id': 'evt-42',
        'title': 'Weekly sync with Acme',
        'participants': [{'name': 'Ana', 'email': 'ana@acme.com'}],
        'start_time': NOW.isoformat(),
        'duration_minutes': 30,
        'notes': 'Agenda: roadmap',
    }


def test_unknown_folder_id_is_rejected_before_processing(monkeypatch):
    get_folder = MagicMock(return_value=None)
    monkeypatch.setattr(developer.folders_db, 'get_folder', get_folder)
    process = MagicMock()
    monkeypatch.setattr(developer, 'process_conversation', process)

    with pytest.raises(HTTPException) as exc:
        developer._create_conversation_from_segments('uid1', _request(folder_id='not-mine'))

    assert exc.value.status_code == 422
    get_folder.assert_called_once_with('uid1', 'not-mine')
    process.assert_not_called()


def test_folder_and_calendar_reach_create_conversation(monkeypatch, segment_api_client):
    captured = {}
    monkeypatch.setattr(developer.folders_db, 'get_folder', MagicMock(return_value={'id': 'folder-1'}))
    refresh = MagicMock()
    monkeypatch.setattr(developer.folders_db, 'update_folder_conversation_count', refresh)
    monkeypatch.setattr(
        developer,
        'resolve_client_device_from_request',
        lambda _request: SimpleNamespace(client_device_id=None, platform=None),
    )

    def process(_uid, _language, conversation, *, trigger):
        assert trigger is developer.ProcessingTrigger.CLIENT_FINALIZE
        captured['conversation'] = conversation
        return Conversation(
            **conversation.model_dump(exclude={'calendar_meeting_context'}),
            id='with-folder',
            created_at=NOW,
            structured={'title': 'Weekly sync'},
            status=ConversationStatus.completed,
        )

    monkeypatch.setattr(developer, 'process_conversation', process)
    body = _request().model_dump(mode='json')
    body.update(folder_id='folder-1', calendar_meeting_context=_calendar_meeting())
    response = segment_api_client.post('/v1/dev/user/conversations/from-segments', json=body)

    assert response.status_code == 200, response.text
    conversation = captured['conversation']
    assert isinstance(conversation, CreateConversation)
    assert conversation.folder_id == 'folder-1'
    context = conversation.calendar_meeting_context
    assert context.title == 'Weekly sync with Acme'
    assert context.participants[0].email == 'ana@acme.com'
    assert context.start_time == NOW
    assert context.calendar_source == 'developer_api'
    refresh.assert_called_once_with('uid1', 'folder-1')


def test_folder_and_calendar_reach_idempotent_conversation(monkeypatch):
    captured = {}
    monkeypatch.setattr(developer.folders_db, 'get_folder', MagicMock(return_value={'id': 'folder-1'}))
    refresh = MagicMock()
    monkeypatch.setattr(developer.folders_db, 'update_folder_conversation_count', refresh)
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    claim = MagicMock(return_value=True)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    monkeypatch.setattr(developer.lifecycle_service, 'persist_processed_conversation', MagicMock())

    def process(_uid, _language, conversation, *, trigger):
        assert trigger is developer.ProcessingTrigger.CLIENT_FINALIZE
        captured['conversation'] = conversation
        conversation.status = ConversationStatus.completed
        return conversation

    monkeypatch.setattr(developer, 'process_conversation', process)

    developer._create_conversation_from_segments(
        'uid1',
        _request(client_session_id='session-1', folder_id='folder-1', calendar_meeting_context=_calendar_meeting()),
    )

    assert claim.call_args.args[1]['folder_id'] == 'folder-1'
    conversation = captured['conversation']
    assert conversation.folder_id == 'folder-1'
    stored = conversation.external_data['calendar_meeting_context']
    assert stored['title'] == 'Weekly sync with Acme'
    assert stored['calendar_source'] == 'developer_api'
    refresh.assert_called_once_with('uid1', 'folder-1')


def test_without_folder_id_ai_assignment_stays_in_charge(monkeypatch):
    captured = {}
    get_folder = MagicMock()
    refresh = MagicMock()
    monkeypatch.setattr(developer.folders_db, 'get_folder', get_folder)
    monkeypatch.setattr(developer.folders_db, 'update_folder_conversation_count', refresh)

    def process(_uid, _language, conversation, *, trigger):
        assert trigger is developer.ProcessingTrigger.CLIENT_FINALIZE
        captured['conversation'] = conversation
        return Conversation(
            **conversation.model_dump(exclude={'calendar_meeting_context'}),
            id='no-folder',
            created_at=NOW,
            structured={'title': 'Chat'},
            status=ConversationStatus.completed,
        )

    monkeypatch.setattr(developer, 'process_conversation', process)

    developer._create_conversation_from_segments('uid1', _request())

    assert captured['conversation'].folder_id is None
    assert captured['conversation'].calendar_meeting_context is None
    get_folder.assert_not_called()
    refresh.assert_not_called()


def _late_request(folder_id=None, calendar_context=None):
    return SimpleNamespace(folder_id=folder_id, calendar_meeting_context=calendar_context)


def _calendar_context(title='Standup'):
    from models.calendar_context import CalendarMeetingContext

    context = CalendarMeetingContext(
        calendar_event_id='event-1',
        title=title,
        participants=[],
        start_time=NOW,
        duration_minutes=30,
        calendar_source='developer_api',
    )
    return SimpleNamespace(to_context=lambda: context)


def test_idempotent_hit_binds_folder_the_retry_carries(monkeypatch):
    """A retried upload must land in the folder it names, not stay in the AI-assigned one."""
    existing = {'id': 'conv-1', 'folder_id': None, 'external_data': {}}
    writes = []
    refreshes = []
    monkeypatch.setattr(
        conversations_db, 'update_conversation', lambda uid, cid, data: writes.append((uid, cid, data)) or True
    )
    monkeypatch.setattr(
        developer.folders_db, 'update_folder_conversation_count', lambda uid, fid: refreshes.append(fid)
    )
    monkeypatch.setattr(developer.folders_db, 'get_folder', MagicMock(return_value={'id': 'folder-2'}))

    updated = developer._apply_late_from_segments_context('uid1', existing, _late_request(folder_id='folder-2'))

    assert writes == [('uid1', 'conv-1', {'folder_id': 'folder-2'})]
    assert refreshes == ['folder-2']
    assert updated['folder_id'] == 'folder-2'


def test_idempotent_hit_moves_folder_and_refreshes_both_counts(monkeypatch):
    """Changing the folder on a retry must refresh the folder it left as well as the one it enters."""
    existing = {'id': 'conv-1', 'folder_id': 'folder-1', 'external_data': {}}
    refreshes = []
    monkeypatch.setattr(conversations_db, 'update_conversation', lambda uid, cid, data: True)
    monkeypatch.setattr(
        developer.folders_db, 'update_folder_conversation_count', lambda uid, fid: refreshes.append(fid)
    )
    monkeypatch.setattr(developer.folders_db, 'get_folder', MagicMock(return_value={'id': 'folder-2'}))

    developer._apply_late_from_segments_context('uid1', existing, _late_request(folder_id='folder-2'))

    assert sorted(refreshes) == ['folder-1', 'folder-2']


def test_idempotent_hit_stores_calendar_context_once(monkeypatch):
    """The meeting block must reach the stored row, and a second retry must not rewrite it."""
    existing = {'id': 'conv-1', 'folder_id': None, 'external_data': {'keep': 'me'}}
    writes = []
    monkeypatch.setattr(conversations_db, 'update_conversation', lambda uid, cid, data: writes.append(data) or True)

    updated = developer._apply_late_from_segments_context(
        'uid1', existing, _late_request(calendar_context=_calendar_context())
    )

    assert len(writes) == 1
    # Dotted write: the retry must not replace the map a concurrent writer owns.
    stored = writes[0]['external_data.calendar_meeting_context']
    assert stored['title'] == 'Standup'
    assert updated['external_data']['keep'] == 'me'
    assert updated['external_data']['calendar_meeting_context']['title'] == 'Standup'

    # The row now carries the context, so a later retry is a no-op.
    writes.clear()
    developer._apply_late_from_segments_context('uid1', updated, _late_request(calendar_context=_calendar_context()))
    assert writes == []


def test_idempotent_hit_skips_a_folder_deleted_between_attempts(monkeypatch):
    """A folder that no longer exists must not be written back as a dangling reference."""
    existing = {'id': 'conv-1', 'folder_id': 'folder-1', 'external_data': {}}
    writes = []
    monkeypatch.setattr(conversations_db, 'update_conversation', lambda uid, cid, data: writes.append(data) or True)
    monkeypatch.setattr(developer.folders_db, 'get_folder', MagicMock(return_value=None))

    updated = developer._apply_late_from_segments_context('uid1', existing, _late_request(folder_id='folder-gone'))

    assert writes == []
    assert updated['folder_id'] == 'folder-1'


def test_idempotent_hit_without_new_context_writes_nothing(monkeypatch):
    existing = {'id': 'conv-1', 'folder_id': 'folder-1', 'external_data': {'calendar_meeting_context': {'title': 'x'}}}
    writes = []
    monkeypatch.setattr(conversations_db, 'update_conversation', lambda uid, cid, data: writes.append(data) or True)

    developer._apply_late_from_segments_context('uid1', existing, _late_request(folder_id='folder-1'))

    assert writes == []


def test_http_continuation_chunk_is_refused_and_never_processed(monkeypatch, segment_api_client):
    """Chunked continuation uploads are retired: the 409 the server gave while the mode was off."""
    processed = MagicMock()
    monkeypatch.setattr(developer, 'process_conversation', processed)
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    for index in range(2):
        body = _request(
            client_session_id='synthetic-continuation',
            chunk_index=index,
            chunk_count=2,
            finished_at=NOW + timedelta(hours=1),
        ).model_dump(mode='json')
        reply = segment_api_client.post('/v1/conversations/from-segments', json=body)
        assert reply.status_code == 409
        assert reply.json()['detail'] == 'Continuation uploads are not enabled'
    processed.assert_not_called()


def test_continuation_chunk_for_a_deleted_conversation_still_acknowledges_deletion(monkeypatch):
    monkeypatch.setattr(developer.conversation_tombstones, 'is_deleted', lambda uid, cid: True)
    request = _request(
        client_session_id='deleted-session', chunk_index=0, chunk_count=2, finished_at=NOW + timedelta(hours=1)
    )
    response = developer._create_conversation_from_segments('uid1', request)
    assert response.status == 'deleted'
    assert response.id == developer._from_segments_conversation_id('uid1', 'deleted-session')
