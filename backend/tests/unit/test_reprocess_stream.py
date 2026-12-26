"""Exercise the real POST /reprocess/stream route with synthetic model tokens."""

import asyncio
import base64
import json
from datetime import datetime, timezone
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk

from database import processing_attention as attention
from models.conversation import Conversation
from models.structured import Structured
from routers import conversations as routes
from utils.conversations.v3 import models
from utils.llm import conversation_processing as llm
from utils.llm.gateway_error_contract import RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
from utils.other.request_deadline import RequestDeadlineExceeded, request_deadline_remaining_seconds

AT = datetime(2026, 12, 23, tzinfo=timezone.utc)
URL = '/v1/conversations/c/reprocess/stream'
ROW = dict(id='c', created_at=AT, started_at=AT, finished_at=AT, structured={'title': 'Original'})
SECTION = {'heading': 'Plan', 'body_markdown': 'One\nTwo'}
DATA = 'data: ## Plan__CRLF____CRLF__One__CRLF__Two'


@pytest.fixture
def stream(monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: 'u'
    app.dependency_overrides[routes._reserve_reprocess_slot] = lambda: 42

    row = dict(ROW)
    released, finished = [], []
    state = SimpleNamespace(
        row=row,
        released=released,
        finished=finished,
        claimed=True,
        on_process=None,
        on_app=None,
        retry_pending=False,
        retry_wire_pending=False,
    )

    monkeypatch.setattr(routes.redis_db, 'release_rate_limit', lambda *a, **kw: released.append((a, kw)))
    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', lambda *a: row)
    monkeypatch.setattr(routes, 'deserialize_conversation', lambda raw: Conversation(**raw))
    monkeypatch.setattr(routes.historical_projection, 'admit_reprocess', lambda *a: [])
    monkeypatch.setattr(attention, 'claim', lambda *a, **kw: ('op', state.claimed))
    monkeypatch.setattr(attention, 'owns_live_claim', lambda *a: True)
    monkeypatch.setattr(attention, 'finish', lambda uid, op, outcome: finished.append(outcome))
    monkeypatch.setattr(routes, 'schedule_reprocessed_learning', lambda uid, result, *a, **kw: result)
    monkeypatch.setattr(routes, 'process_conversation', lambda *a, **kw: state.on_process(*a, **kw))
    monkeypatch.setattr(routes, '_validate_reprocess_app_selection', lambda *a: state.on_app(*a))
    monkeypatch.setattr(routes.transcribing_hold, 'retry_pending', lambda _row: state.retry_pending)
    monkeypatch.setattr(
        routes.transcribing_hold,
        'retry_wire',
        lambda r: dict(r, status='processing') if state.retry_wire_pending else None,
    )

    client = TestClient(app)

    def post(**params):
        response = client.post(URL, params=params)
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('text/event-stream')
        assert response.headers['cache-control'] == 'no-cache'
        assert response.text.endswith('\n\n')
        return [line for line in response.text.split('\n\n') if line and not line.startswith(':')]

    state.client = client
    state.post = post
    return state


@pytest.mark.parametrize('locked', [True, False])
def test_notes_stream(stream, monkeypatch, locked):
    monkeypatch.setattr(models, 'require_current_generated_compute', lambda *a, **kw: None)
    model = SimpleNamespace(callbacks=None, model_copy=lambda update: SimpleNamespace(**update))
    monkeypatch.setattr(models, 'get_or_create_omi_gateway_llm', lambda *a, **kw: model)
    stream.row['title_locked'] = locked

    def process(uid, language, conversation, **kwargs):
        assert kwargs['first_party_only'] and language == 'fr'
        assert request_deadline_remaining_seconds() > 0
        with models.notes_mode(uid, foreground=True):
            handler = models.notes_client().callbacks[-1]
            handler.on_llm_new_token('{"title":"Plans"')
            handler.on_llm_new_token(', "sections": [' + json.dumps(SECTION) + ']}')
            notes = Structured(title='Plans', overview='Summary', sections=[SECTION])
        if locked:
            notes.title = conversation.structured.title
        conversation.structured = notes
        return conversation

    stream.on_process = process
    frames = stream.post(source='omi', language_code='fr')
    title = [] if locked else ['title: Plans']
    assert frames[:-1] == ['stage: reading', 'stage: writing', *title, DATA, 'stage: finalizing']
    done = json.loads(base64.b64decode(frames[-1].removeprefix('done: ')))
    assert done['conversation']['id'] == 'c'
    assert done['conversation']['structured']['title'] == ('Original' if locked else 'Plans')
    assert stream.finished == ['succeeded']


@pytest.mark.parametrize('prefix', [None, SimpleNamespace(messages=lambda **kw: [])])
def test_template_stream(stream, monkeypatch, prefix):
    app = SimpleNamespace(id='a', name='Plan', description='D', memory_prompt='Summarize')
    stream.on_app = lambda *a: app
    chunks = ['# Plan\n', 'Speaker 1 Do it']
    model = SimpleNamespace(stream=lambda messages: (AIMessageChunk(content=c) for c in chunks))
    monkeypatch.setattr(llm, 'get_llm', lambda *a, **kw: model)

    def process(uid, language, conversation, **kwargs):
        content = llm.get_app_result('hello', [], kwargs['explicit_app'], prompt_prefix=prefix)
        return Conversation(**stream.row, apps_results=[dict(app_id='a', content=content)])

    stream.on_process = process
    frames = stream.post(app_id='a')
    assert frames[:-1] == [
        'stage: reading',
        'stage: writing',
        'chunk: # Plan__CRLF__',
        'chunk: Speaker 1 Do it',
        'stage: finalizing',
    ]
    done = json.loads(base64.b64decode(frames[-1].removeprefix('done: ')))
    expected = Conversation(**stream.row, apps_results=[dict(app_id='a', content='# Plan\nDo it')])
    assert done == {'conversation': expected.model_dump(mode='json', by_alias=True)}
    assert stream.finished == ['succeeded']


def test_retryable_failure_refunds_slot(stream):
    def timeout(*args, **kwargs):
        raise RequestDeadlineExceeded('budget')

    stream.on_process = timeout
    frames = stream.post()
    assert json.loads(frames[-1].removeprefix('error: ')) == {
        'status_code': 503,
        'detail': RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL,
    }
    assert stream.finished == ['failed']
    assert stream.released == [(('u', 'conversations:reprocess'), {'expires_at_ms': 42})]


def test_stream_preserves_provider_account_error(stream):
    def failed(*args, **kwargs):
        raise HTTPException(429, {'code': 'provider_account'})

    stream.on_process = failed
    frames = stream.post()
    assert json.loads(frames[-1].removeprefix('error: ')) == {
        'status_code': 429,
        'detail': {'code': 'provider_account'},
    }
    assert stream.finished == ['failed']
    assert stream.released == []


def test_invalid_selection_before_headers(stream):
    def reject(*args):
        raise HTTPException(403, 'App is not available to this user')

    stream.on_app = reject
    response = stream.client.post(URL, params={'app_id': 'private'})
    assert response.status_code == 403
    assert response.json() == {'detail': 'App is not available to this user'}
    assert stream.finished == []


def test_busy_before_headers(stream):
    stream.claimed = False
    response = stream.client.post(URL)
    assert response.status_code == 409
    assert response.json() == {'detail': routes.REPROCESS_IN_PROGRESS_ERROR_DETAIL}
    assert stream.finished == []


@pytest.mark.parametrize('pending', [True, False])
def test_transcription_pending_before_headers(stream, pending):
    stream.retry_pending = True
    stream.retry_wire_pending = pending
    response = stream.client.post(URL)
    assert response.headers['content-type'] == 'application/json'
    if pending:
        assert response.status_code == 200
        assert response.json()['status'] == 'processing'
    else:
        assert response.status_code == 409
        assert response.json()['detail']['code'] == 'transcription_pending'
    assert stream.finished == []


@pytest.mark.asyncio
async def test_disconnect_settles_retryable_failure(stream):
    started, release = asyncio.Event(), Event()
    loop = asyncio.get_running_loop()

    def processing(*args, **kwargs):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(timeout=5)
        raise RequestDeadlineExceeded('budget')

    stream.on_process = processing
    response = await routes.reprocess_conversation_stream('c', uid='u', rate_limit_expiry=42)
    frames = response.body_iterator
    assert await anext(frames) == 'stage: reading\n\n'
    await asyncio.wait_for(started.wait(), timeout=2)
    read = asyncio.create_task(anext(frames))
    await asyncio.sleep(0)
    read.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await read
    assert stream.finished == ['failed']
    assert stream.released == [(('u', 'conversations:reprocess'), {'expires_at_ms': 42})]


def test_reprocess_reads_corrected_words_and_stops_on_new_edit(stream):
    from utils.agent_capabilities.transcripts import project
    from utils.conversations.processing_retry import ProcessingNotCompleted
    from utils.conversations.speaker_resolution_inputs import transcript_membership

    segments = [dict(id='one', text='Friday', start=0, end=6, is_user=False)]
    stream.row.update(
        transcript_segments=segments,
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
    )
    project('u', stream.row)

    def changed(uid, language, conversation, **kwargs):
        words = conversation.get_transcript(False)
        assert 'Monday' in words and 'Friday' not in words
        assert kwargs['reprocess_input'].captured == transcript_membership(segments)
        raise ProcessingNotCompleted('reprocess_input_changed')

    stream.on_process = changed
    frames = stream.post()
    error = json.loads(frames[-1].removeprefix('error: '))
    assert error['status_code'] == 409
    assert error['detail']['code'] == 'reprocess_input_changed'
    assert stream.finished == ['failed']


def test_fallback_to_original_text_never_reaches_the_model(stream):
    stream.row.update(
        has_transcript_corrections=True,
        transcript_segments=[dict(id='s', text='unavailable projection', start=0, end=5)],
    )
    stream.on_process = lambda *args, **kwargs: pytest.fail('unexpected model call')
    response = stream.client.post(URL)
    assert response.status_code == 503
    assert response.json()['detail'] == RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL
    assert response.headers['Retry-After'] == '2'
    assert stream.finished == []
    assert stream.released == [(('u', 'conversations:reprocess'), {'expires_at_ms': 42})]
