"""One map answers typed storage and deadline errors, and one deadline is passed down (SCA-12014)."""

import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted, DeadlineExceeded

from database.conversation_markers import ConversationMarkersUnavailable
from database.legal_holds import DestructiveOperationInProgress
from database.rpc_deadline import RpcDeadlineExceeded
from database.transcript_part_retirement import TranscriptRetirementQueueFull
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.list_budget import ListReadBudgetExhausted
from utils.other.request_deadline import (
    RequestDeadlineExceeded,
    deadline_within_request,
    request_deadline_absolute,
    request_deadline_at,
    request_deadline_remaining_seconds,
    require_request_budget,
)
from utils.other.timeout import TimeoutMiddleware

UNAVAILABLE = {'detail': 'Service temporarily unavailable'}
EXPIRED = {'detail': 'request_deadline_exceeded'}
TASK = '/v1/speaker-learning-jobs/run'


def caused(error, cause):
    error.__cause__ = cause
    return error


def answer(endpoint, *, method='GET', path='/x'):
    app = FastAPI()
    register_account_gate_handlers(app)
    app.add_api_route(path, endpoint, methods=[method])
    with TestClient(app, raise_server_exceptions=False) as client:
        return client.request(method, path)


def raising(error, swallowed=None):
    def endpoint():
        if swallowed is None:
            raise error
        try:
            raise error
        except Exception as caught:
            raise HTTPException(swallowed, detail='Failed') from caught

    return endpoint


@pytest.mark.parametrize('swallowed', [None, 500], ids=['escapes', 'caught-by-a-catch-all'])
@pytest.mark.parametrize(
    'error,status,body,retry_after',
    [
        (RequestDeadlineExceeded('spent'), 504, EXPIRED, None),
        (RpcDeadlineExceeded('not sent'), 504, EXPIRED, None),
        (ListReadBudgetExhausted('deadline'), 504, EXPIRED, None),
        (ListReadBudgetExhausted('documents'), 503, UNAVAILABLE, '2'),
        (ListReadBudgetExhausted('scan_cap'), 503, UNAVAILABLE, '2'),
        (DestructiveOperationInProgress('held'), 503, {'detail': 'account_gate_busy'}, '2'),
        (Aborted('contention'), 503, UNAVAILABLE, '2'),
        # The marker answer wins over the budget that caused it.
        (
            caused(ConversationMarkersUnavailable('unread'), ListReadBudgetExhausted('deadline')),
            503,
            {'detail': 'Conversation temporarily unavailable'},
            '2',
        ),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else None,
)
def test_typed_errors_have_one_answer(error, status, body, retry_after, swallowed):
    response = answer(raising(error, swallowed))
    assert (response.status_code, response.json()) == (status, body)
    assert response.headers.get('retry-after') == retry_after


@pytest.mark.parametrize('swallowed', [None, 409])
def test_a_full_edit_history_is_a_client_error(swallowed):
    response = answer(raising(TranscriptRetirementQueueFull('full'), swallowed))
    assert (response.status_code, response.json()) == (409, {'detail': 'Transcript correction history is full'})


@pytest.mark.parametrize('error', [TimeoutError('provider'), DeadlineExceeded('not Firestore'), KeyError('bug')])
@pytest.mark.parametrize('swallowed', [None, 500])
def test_unexpected_errors_stay_500(error, swallowed):
    assert answer(raising(error, swallowed)).status_code == 500


def test_a_bug_while_handling_a_spent_budget_stays_500():
    def endpoint():
        try:
            try:
                raise RequestDeadlineExceeded('spent')
            except RequestDeadlineExceeded:
                raise KeyError('bug')
        except Exception as caught:
            raise HTTPException(500, detail='Failed') from caught

    response = answer(endpoint)
    assert (response.status_code, response.json()) == (500, {'detail': 'Failed'})


@pytest.mark.parametrize('status', [400, 404, 429, 503])
def test_a_routes_own_answer_for_a_spent_budget_is_kept(status):
    """SCA-12014: GET /v1/conversations keeps its own 503 when no verified prefix exists."""
    response = answer(raising(ListReadBudgetExhausted('deadline'), status))
    assert (response.status_code, response.json()) == (status, {'detail': 'Failed'})


@pytest.mark.parametrize('error', [RequestDeadlineExceeded('spent'), ListReadBudgetExhausted('documents')])
def test_a_queue_target_answers_the_worker_retry_shape(error):
    response = answer(raising(error), method='POST', path=TASK)
    assert (response.status_code, response.json()) == (409, {'status': 'retry', 'reason': 'dependency_warming'})


def test_deadline_counts_from_arrival_and_stays_inside_the_cutoff():
    state = SimpleNamespace(omi_request_started_monotonic=100.0, omi_request_deadline_monotonic=130.0)
    assert deadline_within_request(state, 20, reserve=2) == 120.0
    assert deadline_within_request(state, 60, reserve=2) == 128.0
    before = time.monotonic()
    assert before + 20 <= deadline_within_request(SimpleNamespace(), 20, reserve=2) <= time.monotonic() + 20


def test_a_nested_scope_only_tightens():
    with request_deadline_at(100.0):
        with request_deadline_at(200.0):
            assert request_deadline_absolute() == 100.0
        with request_deadline_at(50.0):
            assert request_deadline_absolute() == 50.0
        assert request_deadline_absolute() == 100.0
    assert request_deadline_absolute() is None


def test_middleware_budget_reaches_the_step_and_its_expiry_answers_504():
    seen = []
    app = FastAPI()
    register_account_gate_handlers(app)
    app.add_middleware(TimeoutMiddleware, methods_timeout={'GET': 10})

    @app.get('/step')
    def step(request: Request, seconds: float):
        with request_deadline_at(deadline_within_request(request.state, seconds, reserve=2)):
            seen.append(request_deadline_remaining_seconds())
            require_request_budget()
        return 'done'

    with TestClient(app) as client:
        assert client.get('/step', params={'seconds': 60}).json() == 'done'
        expired = client.get('/step', params={'seconds': 0})
    assert 0 < seen[0] <= 8 and seen[1] == 0
    assert (expired.status_code, expired.json()) == (504, EXPIRED)
