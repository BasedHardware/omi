import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded
import pytest

import database.conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_read_metrics import FirestoreReadSite
import routers.developer as developer
import utils.conversations.meeting_receipt as meeting_receipt
from models.conversation import Conversation, CreateConversation
from models.structured import Structured
from models.conversation_enums import ConversationStatus
from config.deleted_time import Account
from tests.unit.fixtures.deleted_time import before, nothing_can_be_listed, switch_on, switch_on_unreadable
from utils.conversations.meeting_treatment import meeting_treatment_verdict
from utils.llm.gateway_error_contract import conversation_processing_http_exception
from utils.observability.deleted_time import VERDICTS
from utils.other.raise_site import raise_site_of
from utils.conversations.transcript_hash import transcript_sha256_for_binding
from utils.llm import conversation_processing as notes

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
    # The user route gives every upload a retry identity; the developer API keeps its own.
    keyed = client_session_id or path == '/v1/conversations/from-segments'
    assert isinstance(conversation, Conversation if keyed else CreateConversation)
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
    ('failure', 'raise_site'),
    [('provider', 'conversation_processing_retryable'), ('notes_dependency', 'conversation_processing_retryable')],
)
@pytest.mark.parametrize(('platform', 'source'), [('ios', 'phone'), ('macos', 'desktop')])
def test_retryable_cut_retains_claim_and_fast_retry_returns_completed(
    monkeypatch, segment_api_client, caplog, failure, raise_site, platform, source
):
    row = {}
    session = 'ondevice-provider-timeout'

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
        if processor.call_count == 1:
            if failure == 'provider':
                raise TimeoutError('synthetic provider timeout')
            try:
                notes.get_conversation_notes(MagicMock())
            except Exception as error:
                raise conversation_processing_http_exception(error) from error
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
    admit = MagicMock(side_effect=admit)
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *_args, **_kwargs: dict(row) or None)
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', claim)
    monkeypatch.setattr(developer.lifecycle_service, 'rollback_processing_admission', rollback)
    monkeypatch.setattr(developer.lifecycle_service, 'admit_processing', admit)
    monkeypatch.setattr(
        developer.lifecycle_service, 'persist_processed_conversation', lambda _uid, row_data: row.update(row_data)
    )
    monkeypatch.setattr(developer, 'process_conversation', processor)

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
    assert attributions == [(raise_site, 'timeout')]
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
    assert processor.call_count == 2
    delete.assert_not_called()


@pytest.mark.parametrize(('platform', 'source'), [('ios', 'phone'), ('macos', 'desktop')])
def test_stale_claim_reuses_transcript_and_fences_takeover(monkeypatch, segment_api_client, platform, source):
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

    # Only now: with no wait, the first upload can answer before its worker reaches the claim.
    monkeypatch.setattr(developer, 'FROM_SEGMENTS_RESPONSE_WAIT_SECONDS', 0.0)
    row['processing_admitted_at'] = datetime.now(timezone.utc)
    assert upload().status_code == 503
    reclaim.assert_called_once()  # A fresh heartbeat wins even with an old claim timestamp.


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


@pytest.mark.parametrize('path', ['/v1/conversations/from-segments', '/v1/dev/user/conversations/from-segments'])
def test_an_unreadable_deletion_marker_keeps_the_upload_for_its_retry(monkeypatch, segment_api_client, path):
    delete, rollback = MagicMock(), MagicMock(return_value=True)
    monkeypatch.setattr(conversations_db, 'get_conversation', MagicMock(return_value=None))
    monkeypatch.setattr(conversations_db, 'delete_conversation', delete)
    monkeypatch.setattr(developer.lifecycle_service, 'create_processing_conversation', MagicMock(return_value=True))
    monkeypatch.setattr(developer.lifecycle_service, 'rollback_processing_admission', rollback)
    monkeypatch.setattr(
        developer, 'process_conversation', MagicMock(side_effect=ConversationMarkersUnavailable('synthetic'))
    )

    response = segment_api_client.post(path, json=_request(client_session_id='marker-outage').model_dump(mode='json'))

    assert response.status_code == 503 and response.headers['Retry-After'] == '2'
    rollback.assert_called_once_with('uid1', developer._from_segments_conversation_id('uid1', 'marker-outage'))
    delete.assert_not_called()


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
    monkeypatch.setattr(conversations_db, 'get_conversation_raw_snapshot', MagicMock(return_value=None))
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

    monkeypatch.setattr('utils.conversations.deleted_upload.assert_account_deletion_permitted', lambda _uid: None)
    monkeypatch.setattr(developer.conversation_tombstones, 'is_deleted', lookup)
    monkeypatch.setattr(developer.conversation_tombstones, 'erases_voice_samples', lambda *_ids: False)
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
    monkeypatch.setattr(conversations_db, 'get_conversation_raw_snapshot', MagicMock(return_value={}))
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


def _goes_on(monkeypatch):
    """What is not refused ends here. The answer is the stored conversation, which a refusal must come before."""
    stored = MagicMock(return_value={'id': 'stored', 'status': 'completed'})
    monkeypatch.setattr(conversations_db, 'get_conversation', stored)
    made = developer.ConversationResponse(id='c', status='completed', discarded=False)
    monkeypatch.setattr(
        developer.developer_segments, 'admit_segments', lambda _uid, request, _response: (request, made)
    )
    return stored


MAC = {'X-App-Platform': 'macos'}


@pytest.mark.parametrize(
    'mode,border,status',
    [('on', 60, 422), ('on', -86399, 422), ('on', -86400, 200), ('off', 60, 200)],
)
def test_text_from_a_deleted_time_makes_no_conversation(monkeypatch, segment_api_client, mode, border, status):
    owner = 'uid1'
    held = switch_on(monkeypatch, {owner: before((NOW + timedelta(seconds=border)).timestamp())}, mode=mode)
    stored = _goes_on(monkeypatch)
    body = {**_request(client_session_id='seen before').model_dump(mode='json'), 'source': 'desktop'}
    for place in ('/v1/conversations/from-segments', '/v1/dev/user/conversations/from-segments'):
        assert segment_api_client.post(place, json=body, headers=MAC).status_code == status
    if status == 422:
        stored.assert_not_called()  # also not as the replay of a stored one
        assert {row['reason'] for row in held.of(owner)} == {'deleted_time'}


@pytest.mark.parametrize(
    'platform,source,status',
    [
        ('ios', 'phone', 422),
        ('android', 'omi', 422),
        ('ios', 'desktop', 422),
        ('macos', 'desktop', 200),
        ('macos', 'omi', 422),  # a recorder that is connected to the computer
        ('windows', 'desktop', 200),
        ('web', 'desktop', 422),
        ('', 'desktop', 422),
        (None, 'desktop', 422),
    ],
)
def test_only_a_desktop_that_names_itself_proves_a_time(monkeypatch, segment_api_client, platform, source, status):
    """A phone's text can come from a recorder that lost its clock. A desktop writes down what it hears itself."""
    held = switch_on(monkeypatch, {'uid1': before((NOW - timedelta(days=90)).timestamp())})
    _goes_on(monkeypatch)
    body = {**_request().model_dump(mode='json'), 'source': source}
    headers = {} if platform is None else {'X-App-Platform': platform}
    for place in ('/v1/conversations/from-segments', '/v1/dev/user/conversations/from-segments'):
        assert segment_api_client.post(place, json=body, headers=headers).status_code == status
    assert {row['reason'] for row in held.of('uid1')} == ({'no_sure_date'} if status == 422 else set())


@pytest.mark.parametrize(
    'begun,first,last,status',
    [
        (0, 0.0, 2.0, 200),
        (9 * 60, 0.0, 30.0, 200),
        (9 * 60, 0.0, 90.0, 422),  # ends more than ten minutes ahead
        (2 * 86400, 0.0, 2.0, 422),
        (0, -5.0, 2.0, 422),
        (-3 * 365 * 86400, 0.0, 2.0, 422),  # no recorder of ours is that old
    ],
)
def test_a_clock_that_cannot_be_right_proves_nothing_on_a_desktop_either(monkeypatch, begun, first, last, status):
    held = switch_on(monkeypatch, {'uid1': before(1.0)})
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    monkeypatch.setattr(developer.developer_segments, 'time', SimpleNamespace(time=now.timestamp))
    segment = SimpleNamespace(start=first, end=last, text='line')
    request = SimpleNamespace(
        transcript_segments=[segment],
        started_at=now + timedelta(seconds=begun),
        client_session_id='s',
        source='desktop',
    )
    ask = lambda: developer.developer_segments.refuse_deleted_time('uid1', request, device='mac', platform='macos')
    if status == 200:
        ask()
    else:
        with pytest.raises(HTTPException) as refused:
            ask()
        assert refused.value.status_code == status
    assert [row['reason'] for row in held.of('uid1')] == ([] if status == 200 else ['no_sure_date'])


@pytest.mark.parametrize('named', [True, False])
@pytest.mark.parametrize('begun', [None, datetime(2001, 1, 1, tzinfo=timezone.utc)])
def test_one_approval_opens_one_text_without_a_date(monkeypatch, segment_api_client, named, begun):
    """Reviewer's case: two texts with the same lines in time. A clock that was lost gives no date either."""
    owner, border = 'uid1', before((NOW - timedelta(days=90)).timestamp())
    held = switch_on(monkeypatch, {owner: border})
    _goes_on(monkeypatch)

    def send(words, session, device='a' * 8):
        body = _request(started_at=begun, finished_at=None, source='phone').model_dump(mode='json')
        body['transcript_segments'][0]['text'] = words
        if named:
            body['client_session_id'] = session
        headers = {'X-App-Platform': 'ios', 'X-Device-Id-Hash': device}
        return segment_api_client.post('/v1/conversations/from-segments', json=body, headers=headers).status_code

    first, second = ('one', 'session-1'), ('one' if named else 'two', 'session-2')
    assert [send(*first), send(*second), send(*first)] == [422, 422, 422]
    assert [row['start'] for row in held.of(owner)] == [None, None]
    (_, item), _ = held.rows
    switch_on(monkeypatch, {owner: Account(border.spans, items=frozenset({item}))})
    assert [send(*first), send(*second), send(*first, device='b' * 8)] == [200, 422, 422]


def test_text_that_no_person_would_find_comes_again_soon(monkeypatch, segment_api_client):
    switch_on(monkeypatch, {'uid1': before((NOW + timedelta(days=1)).timestamp())})
    nothing_can_be_listed(monkeypatch)
    answer = segment_api_client.post('/v1/conversations/from-segments', json=_request().model_dump(mode='json'))
    assert answer.status_code == 503 and answer.headers['Retry-After'] == '60'


def test_text_without_a_date_waits_and_an_unread_time_asks_to_come_back(monkeypatch, segment_api_client):
    held = switch_on(monkeypatch, {'uid1': before(1.0)})
    counts = [VERDICTS.labels('text', verdict) for verdict in ('hold', 'unreadable')]
    earlier = [count._value.get() for count in counts]
    body = _request().model_dump(mode='json')
    body['started_at'] = body['finished_at'] = None
    assert segment_api_client.post('/v1/conversations/from-segments', json=body).status_code == 422
    assert [row['reason'] for row in held.of('uid1')] == ['no_sure_date']
    switch_on_unreadable(monkeypatch)
    answer = segment_api_client.post('/v1/conversations/from-segments', json=body)
    assert answer.status_code == 503 and answer.headers['Retry-After'] == '60'
    assert [count._value.get() for count in counts] == [value + 1 for value in earlier]


def test_same_named_session_at_two_starts_lists_two_recordings(monkeypatch):
    held = switch_on(monkeypatch, {'uid1': before(NOW.timestamp())})
    for days in (3, 4, 3):
        request = SimpleNamespace(
            transcript_segments=[SimpleNamespace(start=0, end=2, text='same')],
            started_at=NOW - timedelta(days=days),
            client_session_id='same',
            source='desktop',
        )
        with pytest.raises(HTTPException) as refused:
            developer.developer_segments.refuse_deleted_time('uid1', request, device='mac', platform='macos')
        assert refused.value.status_code == 422
    assert [row['start'] for row in held.of('uid1')] == [NOW.timestamp() - days * 86400 for days in (3, 4)]
