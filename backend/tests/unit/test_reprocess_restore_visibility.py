"""/reprocess of a discarded batch row: visibility waits for the restore obligation.

The real router, real processor and real restore run against the strict store. Only
the external model and app boundaries are controlled.
"""

import base64
import json
import logging
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import BackgroundTasks, FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from openai import APITimeoutError, AuthenticationError, RateLimitError

import routers.conversations as conv_router
from database import apps as apps_db
from database import notifications as notification_db
from database import conversations as conversations_db
from database import dream_dirty
from database import processing_attention as attention_db
from models.structured import Structured
from tests.unit.test_restore_recording_obligation import CID, JOB_PATH, ROW_PATH, UID, restore_store  # noqa: F401
from utils import apps as utils_apps
from utils.agent_capabilities.transcripts import project
from utils.batch_pipeline import live
from utils.conversations import process_conversation as processor
from utils.llm import conversation_processing as llm_processing
from utils.llm.clients import _LLMErrorCallback
from utils.llm.gateway_error_contract import GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL

APP_ID = 'summary-app'


@pytest.fixture
def reprocess(restore_store, monkeypatch):
    row = restore_store.rows[ROW_PATH]
    row.update(
        {
            'status': 'completed',
            'source': 'omi',
            'language': 'en',
            'created_at': row.get('created_at', '2026-11-01T00:00:00+00:00'),
            'started_at': '2026-11-01T00:00:00+00:00',
            'finished_at': '2026-11-01T00:10:00+00:00',
            'structured': {},
            'transcript_segments': [],
            'photos': [],
        }
    )
    monkeypatch.setattr(
        conv_router, '_get_valid_conversation_by_id', lambda uid, cid: deepcopy(restore_store.rows[ROW_PATH])
    )
    monkeypatch.setattr(conv_router, 'schedule_reprocessed_learning', lambda uid, processed, *a, **k: processed)
    monkeypatch.setattr(
        processor,
        '_get_structured',
        lambda *a, **k: (Structured(title='Synthetic title', overview='Synthetic overview'), False),
    )
    monkeypatch.setattr(processor, 'extract_memories', MagicMock(), raising=False)
    monkeypatch.setattr(processor, 'save_structured_vector', MagicMock(), raising=False)
    # The selected app is validated against the app store and the user's enablement; the
    # app model call returns the summary. The processor's real explicit-selection check runs on it.
    app = SimpleNamespace(
        id=APP_ID,
        name='Synthetic app',
        description='Synthetic description',
        memory_prompt='Summarize this',
        disabled=False,
        enabled=True,
        works_with_memories=lambda: True,
    )
    monkeypatch.setattr(apps_db, 'get_app_by_id_db', lambda app_id: {'id': app_id})
    monkeypatch.setattr(utils_apps, 'get_available_app_model_by_id', lambda *a, **k: app)
    monkeypatch.setattr(utils_apps, 'is_user_app_enabled', lambda *a, **k: True)
    monkeypatch.setattr(processor, 'get_available_apps', lambda uid, **kwargs: [app])
    # The app prompt reads the user's timezone from Firestore; without it the app call fails
    # before the model boundary, which would look like an empty summary.
    monkeypatch.setattr(notification_db, 'get_user_time_zone', lambda uid: '')
    monkeypatch.setattr(processor, 'get_app_result', lambda *a, **k: 'Synthetic app summary.')
    monkeypatch.setattr(processor, 'record_app_usage', MagicMock())
    # Dream dirty marking is out of scope; its marker needs a document update StrictFirestore omits.
    monkeypatch.setattr(dream_dirty, 'mode', lambda: 'off')
    # The app-output write goes through update(), which StrictFirestore omits; merge into the row instead.
    monkeypatch.setattr(
        conversations_db,
        'update_conversation',
        lambda uid, cid, data, **kwargs: restore_store.rows[ROW_PATH].update(deepcopy(data)) or True,
    )
    monkeypatch.setattr(attention_db, 'claim', lambda *a, **k: ({'id': 'operation'}, True))
    monkeypatch.setattr(attention_db, 'owns_live_claim', lambda uid, operation: True)
    monkeypatch.setattr(attention_db, 'finish', lambda *a, **k: None)
    return restore_store


def _call():
    return conv_router.reprocess_conversation(
        conversation_id=CID, app_id=APP_ID, uid=UID, response=Response(), background_tasks=BackgroundTasks()
    )


def _count_restore_registrations(monkeypatch):
    registrations = []
    original = live.register_recording

    def counting(uid, conversation, **kwargs):
        registrations.append(kwargs.get('restoring'))
        return original(uid, conversation, **kwargs)

    monkeypatch.setattr(live, 'register_recording', counting)
    return registrations


def test_successful_reprocess_restores_with_exactly_one_obligation(reprocess, monkeypatch):
    registrations = _count_restore_registrations(monkeypatch)

    processed = _call()

    assert registrations == [True]
    assert reprocess.rows[ROW_PATH]['discarded'] is False
    assert processed.discarded is False
    assert reprocess.rows[JOB_PATH]['state'] == 'record_pending'
    processor.record_app_usage.assert_called_once()


def test_reprocess_retryable_failure_refunds_only_its_hourly_slot(reprocess, monkeypatch):
    usage = 9
    bucket_expiry = 123456789
    # The strict store captures encrypted writes. Supply the decrypted row that
    # the production conversation reader would return on each request.
    initial_row = deepcopy(reprocess.rows[ROW_PATH])
    monkeypatch.setattr(conv_router, '_get_valid_conversation_by_id', lambda uid, cid: deepcopy(initial_row))

    def reserve(uid, policy, limit, window):
        nonlocal usage
        assert (uid, policy, limit, window) == (UID, 'conversations:reprocess', 10, 3600)
        if usage == limit:
            return False, 60, None
        usage += 1
        return True, 60, bucket_expiry

    def release(uid, policy, *, expires_at_ms):
        nonlocal usage
        assert (uid, policy, expires_at_ms) == (UID, 'conversations:reprocess', bucket_expiry)
        usage -= 1

    monkeypatch.setattr(conv_router.redis_db, 'reserve_rate_limit_slot', reserve)
    monkeypatch.setattr(conv_router.redis_db, 'release_rate_limit', release)
    monkeypatch.setattr(conv_router.auth, 'RATE_LIMIT_SHADOW', False)
    monkeypatch.setenv('CONVERSATION_PROCESSING_RETRYABLE_PROVIDER_FAILURE_ENABLED', '1')
    app_result = MagicMock(
        side_effect=[APITimeoutError(request=httpx.Request('POST', 'https://example.invalid')), 'Synthetic summary']
    )
    monkeypatch.setattr(processor, 'get_app_result', app_result)
    app = FastAPI()
    app.include_router(conv_router.router)
    app.dependency_overrides[conv_router.auth.get_current_user_uid] = lambda: UID
    url = f'/v1/conversations/{CID}/reprocess?app_id={APP_ID}'
    with TestClient(app) as client:
        first = client.post(url)
        assert first.status_code == 503
        assert first.json()['detail']['code'] == 'conversation_processing_retryable'
        assert usage == 9

        retry = client.post(url)
        assert retry.status_code == 200
        assert usage == 10

        exhausted = client.post(url)
        assert exhausted.status_code == 429
        assert exhausted.json() == {'detail': 'Rate limit exceeded. Try again in 60s.'}
        assert exhausted.headers['Retry-After'] == '60'
        assert usage == 10
    assert app_result.call_count == 2
    processor.record_app_usage.assert_called_once()


@pytest.mark.parametrize(
    ('outcome', 'status', 'code', 'logged_class'),
    [
        ('quota', 429, 'byok_quota', 'byok_quota'),
        ('rate_limit', 429, 'byok_rate_limit', 'byok_rate_limit'),
        ('rejected_key', 429, 'byok_invalid_key', 'byok_invalid_key'),
        ('timeout', 503, 'conversation_processing_retryable', 'timeout'),
        ('timeout_switch_off', 500, None, 'APITimeoutError'),
        ('empty_model_output', 502, 'app_result_failed', 'empty_model_output'),
        ('empty_context', 502, 'app_result_failed', 'empty_context'),
        ('bug', 500, None, 'RuntimeError'),
    ],
)
def test_reprocess_app_result_failure_keeps_the_row_hidden(
    reprocess, monkeypatch, caplog, outcome, status, code, logged_class
):
    registrations = _count_restore_registrations(monkeypatch)
    monkeypatch.setattr(processor, 'get_app_result', llm_processing.get_app_result)
    transcript = '' if outcome == 'empty_context' else 'Synthetic transcript.'
    monkeypatch.setattr(processor, 'conversation_transcript_for_llm', lambda *a, **k: transcript)
    monkeypatch.setenv(
        'CONVERSATION_PROCESSING_RETRYABLE_PROVIDER_FAILURE_ENABLED', '0' if outcome.endswith('_off') else '1'
    )
    request = httpx.Request('POST', 'https://example.invalid')
    private_message = 'raw provider message'
    provider_classes = {'quota': 'byok_quota', 'rate_limit': 'byok_rate_limit', 'rejected_key': 'byok_auth'}
    original = None
    if outcome in provider_classes:
        sdk_status = 401 if outcome == 'rejected_key' else 429
        error_type = AuthenticationError if sdk_status == 401 else RateLimitError
        original = error_type(
            private_message,
            response=httpx.Response(sdk_status, request=request),
            body={'error': {'code': 'credential_failure', 'failure_class': provider_classes[outcome]}},
        )
    elif outcome.startswith('timeout'):
        original = APITimeoutError(request=request)
    elif outcome == 'bug':
        original = RuntimeError(private_message)

    def invoke(_messages):
        if original is not None:
            _LLMErrorCallback('openai', feature='conv_app_result').on_llm_error(original)
            raise original
        return SimpleNamespace(content=' ``` ``` ')

    model = MagicMock()
    model.invoke.side_effect = invoke
    monkeypatch.setattr(llm_processing, 'get_llm', lambda *a, **k: model)

    with pytest.raises(HTTPException) as error:
        _call()

    assert error.value.status_code == status
    if code:
        assert error.value.detail['code'] == code
    else:
        assert error.value.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL
    assert (error.value.headers or {}).get('Retry-After') == ('2' if status == 503 else None)
    assert isinstance(error.value.__cause__, processor.ExplicitAppSelectionFailedError)
    assert error.value.__cause__.__cause__ is original
    assert model.invoke.call_count == (0 if outcome == 'empty_context' else 1)
    gateway_logs = [record for record in caplog.records if record.name.endswith('gateway_error_contract')]
    assert len(gateway_logs) == 1
    record = gateway_logs[0]
    assert logged_class in record.getMessage()
    if code:
        assert 'route=conversation_processing/app_result' in record.getMessage()
    if status == 502:
        assert error.value.detail['failure_class'] == logged_class
        assert 'conversation_id' not in error.value.detail
        assert record.levelno == logging.WARNING
        assert record.getMessage().endswith(f'conversation_id={CID}')
        processor.record_app_usage.assert_not_called()
    assert private_message not in caplog.text
    assert private_message not in str(error.value.detail)
    assert registrations == []
    assert reprocess.rows[ROW_PATH]['discarded'] is True
    assert JOB_PATH not in reprocess.rows


def _corrected_request(reprocess, monkeypatch, source, stream, tasks, *, outage=False):
    row = reprocess.rows[ROW_PATH]
    old = [{'description': 'Send the budget', 'target_task_id': 'accepted'}, {'description': 'Book a room'}]
    row.update(
        source=source,
        discarded=False,
        data_protection_level='standard',
        structured={
            'title': 'Previous',
            'overview': 'Friday',
            'action_items': deepcopy(old) if tasks is not None else [],
        },
        transcript_segments=[dict(id='one', text='Friday', start=0, end=6, is_user=True)],
        has_transcript_corrections=True,
        transcript_correction_overlay={
            'source': [
                dict(
                    kind='transcript',
                    segment_id='one',
                    segment_index=0,
                    start=0,
                    before='Friday',
                    after='Monday',
                    undone=False,
                )
            ]
        },
        user_events_revision='cleared',
    )
    if outage:
        from google.api_core.exceptions import ServiceUnavailable
        from utils.agent_capabilities import transcripts

        overlay = row.pop('transcript_correction_overlay')

        def read(uid, cid, *, transaction=None, **kwargs):
            if transaction is not None:
                raise ServiceUnavailable('synthetic outage')
            return deepcopy(overlay)

        monkeypatch.setattr(transcripts, 'load_overlay_document', read)
    reprocess.rows[('users', UID)]['data_protection_level'] = 'standard'
    monkeypatch.setattr(conv_router, '_get_valid_conversation_by_id', lambda *a: project(UID, deepcopy(row)))
    generated = Structured(
        title='Updated',
        overview='Monday',
        action_items=[{'description': d} for d in (['Unlinked'] if tasks is None else tasks)],
        events=[dict(title='New', start='2026-12-28T00:00:00Z')],
    )
    monkeypatch.setattr(processor, '_get_structured', lambda *a, **kw: (generated, False))
    monkeypatch.setattr(processor.demand_processing, 'lazy_enrichment_enabled', lambda uid: False)
    monkeypatch.setattr(processor, 'known_deleted', lambda *a: False)
    for name in ('trigger_conversation_apps', '_extract_memories', 'update_goal_progress', 'record_usage'):
        monkeypatch.setattr(processor, name, MagicMock())
    monkeypatch.setattr(processor.ai_profile_refresh, 'schedule_refresh', MagicMock())
    writes = MagicMock()
    monkeypatch.setattr(processor, '_save_action_items', writes)
    app = FastAPI()
    app.include_router(conv_router.router)
    app.dependency_overrides[conv_router.auth.get_current_user_uid] = lambda: UID
    app.dependency_overrides[conv_router._reserve_reprocess_slot] = lambda: None
    with TestClient(app) as client:
        response = client.post(f'/v1/conversations/{CID}/reprocess' + ('/stream' if stream else ''))
    return response, writes


@pytest.mark.parametrize('change', ['deleted', 'removed', 'revision'])
@pytest.mark.parametrize('stream', [True, False])
def test_refused_legacy_write_never_returns_generated_notes(reprocess, monkeypatch, stream, change):
    persist = processor.lifecycle_service.persist_processed_conversation

    def concurrent_change(*args, **kwargs):
        if change == 'removed':
            del reprocess.rows[ROW_PATH]
        elif change == 'deleted':
            reprocess.rows[ROW_PATH]['deleted'] = True
        else:
            reprocess.rows[ROW_PATH]['sync_content_revision'] = 4
        return persist(*args, **kwargs)

    learning = MagicMock()
    monkeypatch.setattr(conv_router, 'schedule_reprocessed_learning', learning)
    monkeypatch.setattr(processor.lifecycle_service, 'persist_processed_conversation', concurrent_change)
    response, writes = _corrected_request(reprocess, monkeypatch, 'omi', stream, [])
    if stream:
        last = response.text.strip().split('\n\n')[-1]
        assert last.startswith('error: ')
        assert json.loads(last[7:])['status_code'] == 409
        assert 'done: ' not in response.text
    else:
        assert response.status_code == 409
        assert response.json()['detail']['code'] == 'reprocess_input_changed'
    if change == 'removed':
        assert ROW_PATH not in reprocess.rows
    else:
        assert reprocess.rows[ROW_PATH]['structured']['overview'] == 'Friday'
    learning.assert_not_called()
    writes.assert_not_called()


@pytest.mark.parametrize('source', ['omi', 'desktop'])
@pytest.mark.parametrize('stream', [True, False])
@pytest.mark.parametrize('tasks', [['Send it'], ['Send the budget'], [], None])
def test_corrected_response_and_task_effects_follow_the_saved_list(reprocess, monkeypatch, source, stream, tasks):
    response, writes = _corrected_request(reprocess, monkeypatch, source, stream, tasks)
    assert response.status_code == 200
    if stream:
        last = response.text.strip().split('\n\n')[-1]
        assert last.startswith('done: ')
        result = json.loads(base64.b64decode(last[6:]))['conversation']
    else:
        result = response.json()
    for notes in (result['structured'], reprocess.rows[ROW_PATH]['structured']):
        assert notes['overview'] == 'Monday'
        assert notes['events'] == []
        expected = [('Unlinked', None)] if tasks is None else [('Send the budget', 'accepted'), ('Book a room', None)]
        assert [(item['description'], item.get('target_task_id')) for item in notes['action_items']] == expected
    if tasks is None:
        writes.assert_called_once()
    else:
        writes.assert_not_called()


@pytest.mark.parametrize('corrected,linked,expected_calls', [(True, True, 0), (False, True, 1), (True, False, 1)])
def test_delayed_task_writer_respects_a_corrected_link(monkeypatch, corrected, linked, expected_calls):
    card = SimpleNamespace(
        id=CID,
        transcript_segments=[SimpleNamespace(original_text='Friday' if corrected else None)],
        structured=Structured(
            action_items=[dict(description='Send it', target_task_id='accepted' if linked else None)]
        ),
    )
    writer = MagicMock()
    monkeypatch.setattr(processor, '_save_action_items', writer)
    monkeypatch.setattr(processor, 'extract_memories', MagicMock())
    finished = []

    def step(name, run):
        run()
        finished.append(name)

    processor.apply_settled_enrichment(UID, card, include_vector=False, people=[], step=step)
    assert writer.call_count == expected_calls
    assert finished == ['memories', 'tasks']


@pytest.mark.parametrize('stream', [True, False])
def test_legacy_edit_read_outage_at_save_is_retryable(reprocess, monkeypatch, stream):
    response, writes = _corrected_request(reprocess, monkeypatch, 'omi', stream, [], outage=True)
    if stream:
        last = response.text.strip().split('\n\n')[-1]
        assert last.startswith('error: ')
        assert json.loads(last[7:])['status_code'] == 503
    else:
        assert response.status_code == 503
        assert response.headers['Retry-After'] == '2'
    assert 'conversation_processing_retryable' in response.text
    assert reprocess.rows[ROW_PATH]['structured']['overview'] == 'Friday'
    writes.assert_not_called()
