"""Open-loop answer authentication, feature gating, input validation and error mapping."""

from typing import get_args
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.open_loops import OPEN_LOOP_ANSWER_STATE, OpenLoopAnswerRequest
from routers import review as router
from utils.open_loops import service as open_loops_service

UID = 'u1'
DATE_STR = '2026-10-26'
# The id formats the pass writes: store.stable_key ids and task-born loop ids.
CARD_ID = 'ol-0123456789abcdef'
TASK_CARD_ID = 'task-550e8400-e29b-41d4-a716-446655440000'


def _stored_card(card_id='ol-1', state='pending', **overrides):
    card = {
        'id': card_id,
        'loop_id': card_id,
        'question': 'Did Maya send the vendor write-up?',
        'context_line': "From Monday's Pricing sync, due Tuesday",
        'source_ref': 'Pricing sync (Monday), 2026-10-20',
        'polished': False,
        'value': 5,
        'state': state,
        'actions': ['done', 'remind', 'drop'],
        'generated_at': '2026-10-26T14:00:00+00:00',
    }
    card.update(overrides)
    return card


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setenv('OPEN_LOOPS_ENABLED', 'on')
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = lambda: UID
    return app, monkeypatch


@pytest.fixture
def client(harness):
    app, _ = harness
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize('card_id', [CARD_ID, TASK_CARD_ID])
@pytest.mark.parametrize('action,state', [('done', 'done'), ('remind', 'remind'), ('drop', 'dropped')])
def test_answer_wires_each_action_into_the_service(client, monkeypatch, card_id, action, state):
    answered = Mock(return_value=_stored_card(card_id, state=state))
    monkeypatch.setattr(router.open_loops_service, 'answer_card', answered)

    response = client.post(f'/v1/review/open-loops/{DATE_STR}/{card_id}/answer', json={'action': action})

    assert response.status_code == 200
    assert response.json() == {'card_id': card_id, 'date': DATE_STR, 'state': state}
    answered.assert_called_once_with(UID, card_id, action, date_str=DATE_STR)


def test_answer_rejects_an_unknown_action_with_422(client, monkeypatch):
    answered = Mock()
    monkeypatch.setattr(router.open_loops_service, 'answer_card', answered)

    response = client.post(f'/v1/review/open-loops/{DATE_STR}/{CARD_ID}/answer', json={'action': 'snooze'})

    assert response.status_code == 422
    answered.assert_not_called()


@pytest.mark.parametrize(
    'bad_date',
    ['2026-13-01', '2026-02-30', '26-10-2026', '2026-1-1', 'not-a-date', '2026-10-26x', '20261026'],
)
def test_answer_rejects_a_malformed_date_with_422_before_any_read(client, monkeypatch, bad_date):
    """The date is the cards document's id: garbage must die as a client error,
    never as a Firestore store failure."""
    answered = Mock()
    monkeypatch.setattr(router.open_loops_service, 'answer_card', answered)

    response = client.post(f'/v1/review/open-loops/{bad_date}/{CARD_ID}/answer', json={'action': 'done'})

    assert response.status_code == 422 and response.json()['detail'] == 'invalid_open_loop_date'
    answered.assert_not_called()


@pytest.mark.parametrize(
    'bad_card_id',
    ['ol-1', 'OL-0123456789abcdef', 'ol-0123456789abcdeff', 'task-', 'tasks-7', 'drop', 'task-' + 'x' * 65],
)
def test_answer_rejects_a_card_id_the_pass_never_writes(client, monkeypatch, bad_card_id):
    """Card ids are loop ids ('ol-<16 hex>' or 'task-<task id>'); anything else
    is a client error before any read."""
    answered = Mock()
    monkeypatch.setattr(router.open_loops_service, 'answer_card', answered)

    response = client.post(f'/v1/review/open-loops/{DATE_STR}/{bad_card_id}/answer', json={'action': 'done'})

    assert response.status_code == 422 and response.json()['detail'] == 'invalid_open_loop_card_id'
    answered.assert_not_called()


def test_answer_wire_actions_match_the_service_contract():
    wire_actions = get_args(OpenLoopAnswerRequest.model_fields['action'].annotation)
    assert set(wire_actions) == set(open_loops_service.CARD_ACTIONS)
    # The typed response map must mirror the state the service actually writes.
    assert OPEN_LOOP_ANSWER_STATE == open_loops_service.CARD_STATE_BY_ACTION


def test_answer_kill_switch_off_returns_404(client, monkeypatch):
    monkeypatch.setenv('OPEN_LOOPS_ENABLED', 'off')
    answered = Mock()
    monkeypatch.setattr(router.open_loops_service, 'answer_card', answered)

    response = client.post(f'/v1/review/open-loops/{DATE_STR}/{CARD_ID}/answer', json={'action': 'done'})

    assert response.status_code == 404 and response.json()['detail'] == 'open_loops_disabled'
    answered.assert_not_called()


def test_answer_missing_card_maps_to_404(client, monkeypatch):
    monkeypatch.setattr(router.open_loops_service, 'answer_card', Mock(return_value=None))
    monkeypatch.setattr(router, 'get_open_loop_cards', Mock(return_value=None))

    response = client.post(f'/v1/review/open-loops/{DATE_STR}/{CARD_ID}/answer', json={'action': 'done'})

    assert response.status_code == 404 and response.json()['detail'] == 'open_loop_card_not_found'


def test_answer_already_answered_card_maps_to_409(client, monkeypatch):
    monkeypatch.setattr(router.open_loops_service, 'answer_card', Mock(return_value=None))
    monkeypatch.setattr(router, 'get_open_loop_cards', Mock(return_value=[_stored_card(CARD_ID, state='done')]))

    response = client.post(f'/v1/review/open-loops/{DATE_STR}/{CARD_ID}/answer', json={'action': 'remind'})

    assert response.status_code == 409 and response.json()['detail'] == 'open_loop_card_already_answered'


def test_review_surface_off_hides_the_open_loop_routes(client, monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'off')

    assert client.post(f'/v1/review/open-loops/{DATE_STR}/{CARD_ID}/answer', json={'action': 'done'}).status_code == 404
