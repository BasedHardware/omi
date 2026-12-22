"""No mutating route answers 500 for a held account gate or a contended transaction (SCA-6490)."""

from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted, InvalidArgument

from app_roles import AppRole, mount_routers
from database.firestore_transaction_retry import FirestoreContentionExhausted
from database.legal_holds import (
    DestructiveGateTakeover,
    DestructiveOperationInProgress,
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
)
from utils.other.account_gate_app import ROUTES_ANSWERING_409, register_account_gate_handlers

pytestmark = pytest.mark.slow  # imports every router

MUTATING = {'POST', 'PUT', 'PATCH', 'DELETE'}
ERRORS = [
    DestructiveOperationInProgress('held'),
    DestructiveGateTakeover('held'),
    LegalHoldActive('held'),
    LegalHoldAuthorityUnavailable('held'),
    FirestoreContentionExhausted('contended'),
    Aborted('contention'),
    ValueError('Failed to commit transaction in 5 attempts.'),
    InvalidArgument('The referenced transaction has expired or is no longer valid'),
]


@pytest.fixture(scope='module')
def mutating_routes():
    app = FastAPI()
    mount_routers(app, AppRole.ALL)
    return [
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in sorted(route.methods & MUTATING)
    ]


def _client(routes, endpoint) -> TestClient:
    app = FastAPI()
    register_account_gate_handlers(app)
    for method, path in routes:
        app.add_api_route(path, endpoint, methods=[method])
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(scope='module')
def stubbed_table(mutating_routes):
    """Every mutating route, its body replaced by whatever ``raising`` currently does."""

    raising = []

    def endpoint():
        raising[0]()

    # One app and one event loop for the whole matrix; both are slow to build per case.
    with _client(mutating_routes, endpoint) as client:
        yield client, raising


@pytest.mark.parametrize('swallowed', [False, True], ids=['escapes', 'caught-by-a-catch-all'])
@pytest.mark.parametrize('error', ERRORS, ids=lambda error: type(error).__name__)
def test_every_mutating_route_answers_retryable(mutating_routes, stubbed_table, error, swallowed):
    def raise_it():
        if not swallowed:
            raise error
        try:
            raise error
        except Exception as caught:
            raise HTTPException(status_code=500, detail='Failed') from caught

    client, raising = stubbed_table
    raising[:] = [raise_it]
    assert len(mutating_routes) > 200
    wrong = []
    for method, path in mutating_routes:
        response = client.request(method, path.replace('{', '').replace('}', ''))
        expected = 409 if (method, path) in ROUTES_ANSWERING_409 else 503
        if response.status_code != expected or 'retry-after' not in response.headers:
            wrong.append((method, path, response.status_code))
    assert wrong == []


def test_409_routes_exist(mutating_routes):
    assert ROUTES_ANSWERING_409 <= set(mutating_routes)


@pytest.mark.parametrize('error', [ValueError('bad input'), InvalidArgument('bad field'), KeyError('x')])
def test_other_failures_stay_500(error):
    def endpoint():
        raise error

    client = _client([('POST', '/x')], endpoint)
    assert client.post('/x').status_code == 500


def test_the_served_app_registers_the_mapping():
    main = (Path(__file__).resolve().parents[2] / 'main.py').read_text(encoding='utf-8')
    assert 'register_account_gate_handlers(app)' in main
