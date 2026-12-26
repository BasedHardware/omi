"""Unit tests for delete_account domain exception mapping and memory_summary ownership guard."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from database.legal_holds import (
    DestructiveGateTakeover,
    DestructiveOperationInProgress,
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
)
from routers import account_deletion as deletion_router
from routers import users as users_router
from services.users import account_deletion as account_deletion_service
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.account_gate_http import ACCOUNT_GATE_BUSY_DETAIL, ACCOUNT_GATE_BUSY_RETRY_AFTER_SECONDS


def _make_users_client(*, uid: str = 'owner-uid', with_gate_handlers: bool = False) -> TestClient:
    app = FastAPI()
    if with_gate_handlers:
        register_account_gate_handlers(app)
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: uid
    app.dependency_overrides[users_router.auth.get_current_user_uid_for_deletion_status] = lambda: uid
    return TestClient(app, raise_server_exceptions=False)


class TestDeleteAccountExceptionMapping:
    """DELETE /v1/users/delete-account must preserve HTTPException and map domain errors."""

    @pytest.mark.parametrize('with_gate_handlers', [False, True])
    def test_legal_hold_active_returns_409_without_leaking_error_text(self, monkeypatch, with_gate_handlers):
        monkeypatch.setattr(deletion_router.auth, 'enforce_account_deletion_http_access', lambda *_a, **_kw: None)
        monkeypatch.setattr(
            deletion_router,
            'start_account_deletion',
            MagicMock(side_effect=LegalHoldActive('sensitive hold ticket #999')),
        )

        with _make_users_client(with_gate_handlers=with_gate_handlers) as client:
            response = client.request('DELETE', '/v1/users/delete-account')

        assert response.status_code == 409
        assert response.json() == {'detail': 'Account deletion is blocked by an active legal hold.'}
        assert 'sensitive hold ticket' not in response.text

    @pytest.mark.parametrize('with_gate_handlers', [False, True])
    def test_legal_hold_authority_unavailable_returns_503_with_retry_after(self, monkeypatch, with_gate_handlers):
        monkeypatch.setattr(deletion_router.auth, 'enforce_account_deletion_http_access', lambda *_a, **_kw: None)
        monkeypatch.setattr(
            deletion_router,
            'start_account_deletion',
            MagicMock(side_effect=LegalHoldAuthorityUnavailable('internal firestore endpoint down')),
        )

        with _make_users_client(with_gate_handlers=with_gate_handlers) as client:
            response = client.request('DELETE', '/v1/users/delete-account')

        assert response.status_code == 503
        assert response.headers.get('retry-after') == '2'
        assert response.json() == {'detail': 'Could not verify account deletion eligibility. Please try again.'}
        assert 'internal firestore endpoint' not in response.text

    @pytest.mark.parametrize('exc_cls', [DestructiveOperationInProgress, DestructiveGateTakeover])
    @pytest.mark.parametrize('with_gate_handlers', [False, True])
    def test_destructive_gate_contention_returns_503_account_gate_busy(self, monkeypatch, exc_cls, with_gate_handlers):
        monkeypatch.setattr(deletion_router.auth, 'enforce_account_deletion_http_access', lambda *_a, **_kw: None)
        monkeypatch.setattr(
            deletion_router,
            'start_account_deletion',
            MagicMock(side_effect=exc_cls('gate held by peer')),
        )

        with _make_users_client(with_gate_handlers=with_gate_handlers) as client:
            response = client.request('DELETE', '/v1/users/delete-account')

        assert response.status_code == 503
        assert response.headers.get('retry-after') == str(ACCOUNT_GATE_BUSY_RETRY_AFTER_SECONDS)
        assert response.json() == {'detail': ACCOUNT_GATE_BUSY_DETAIL}

    def test_http_exception_is_reraised_verbatim(self, monkeypatch):
        monkeypatch.setattr(deletion_router.auth, 'enforce_account_deletion_http_access', lambda *_a, **_kw: None)
        monkeypatch.setattr(
            deletion_router,
            'start_account_deletion',
            MagicMock(
                side_effect=HTTPException(status_code=429, detail='Too many requests', headers={'Retry-After': '5'})
            ),
        )

        with _make_users_client() as client:
            response = client.request('DELETE', '/v1/users/delete-account')

        assert response.status_code == 429
        assert response.headers.get('retry-after') == '5'
        assert response.json() == {'detail': 'Too many requests'}

    def test_unexpected_exception_remains_sanitized_500(self, monkeypatch):
        monkeypatch.setattr(deletion_router.auth, 'enforce_account_deletion_http_access', lambda *_a, **_kw: None)
        monkeypatch.setattr(
            deletion_router,
            'start_account_deletion',
            MagicMock(side_effect=RuntimeError('postgres://user:secret@db.internal/omi')),
        )

        with _make_users_client() as client:
            response = client.request('DELETE', '/v1/users/delete-account')

        assert response.status_code == 500
        assert response.json() == {'detail': 'Could not delete account. Please try again.'}
        assert 'secret' not in response.text

    @pytest.mark.parametrize(
        ('hold_exc', 'expected_status'),
        [
            (LegalHoldActive('active hold'), 409),
            (LegalHoldAuthorityUnavailable('authority unreadable'), 503),
        ],
    )
    def test_start_account_deletion_hold_errors_map_end_to_end_before_marker_write(
        self, monkeypatch, hold_exc, expected_status
    ):
        monkeypatch.setattr(deletion_router.auth, 'enforce_account_deletion_http_access', lambda *_a, **_kw: None)
        monkeypatch.setattr(deletion_router, 'start_account_deletion', account_deletion_service.start_account_deletion)
        monkeypatch.setattr(
            account_deletion_service, 'assert_account_deletion_permitted', MagicMock(side_effect=hold_exc)
        )
        wipe_marker = MagicMock()
        grace_marker = MagicMock()
        monkeypatch.setattr(account_deletion_service.users_db, 'mark_user_deletion_wipe_intent', wipe_marker)
        monkeypatch.setattr(account_deletion_service.deletion_grace_db, 'mark_user_deletion_grace_intent', grace_marker)

        with _make_users_client() as client:
            response = client.request('DELETE', '/v1/users/delete-account', json={'erase_now': True})

        assert response.status_code == expected_status
        wipe_marker.assert_not_called()
        grace_marker.assert_not_called()


class TestMemorySummaryRatingGuard:
    """GET /v1/users/analytics/memory_summary enforces caller auth and ownership."""

    def test_openapi_schema_preserves_memory_id_query_and_response_model(self):
        app = FastAPI()
        app.include_router(users_router.router)
        schema = app.openapi()
        op = schema['paths']['/v1/users/analytics/memory_summary']['get']
        params = {param['name']: param for param in op['parameters']}
        assert params['memory_id']['in'] == 'query'
        assert params['memory_id']['required'] is True
        response_ref = op['responses']['200']['content']['application/json']['schema']['$ref']
        assert response_ref.endswith('/MemorySummaryRatingResponse')

    def test_unauthenticated_request_is_rejected(self):
        app = FastAPI()
        app.include_router(users_router.router)

        def _reject():
            raise HTTPException(status_code=401, detail='Unauthorized')

        app.dependency_overrides[users_router.auth.get_current_user_uid] = _reject
        with TestClient(app) as client:
            response = client.get('/v1/users/analytics/memory_summary', params={'memory_id': 'mem-1'})

        assert response.status_code == 401

    def test_foreign_rating_is_hidden_without_reading_conversation(self, monkeypatch):
        monkeypatch.setattr(
            users_router,
            'get_conversation_summary_rating_score',
            MagicMock(return_value={'uid': 'victim-uid', 'value': 1}),
        )
        snapshot_mock = MagicMock()
        monkeypatch.setattr(users_router.conversations_db, 'get_conversation_raw_snapshot', snapshot_mock)

        with _make_users_client(uid='attacker-uid') as client:
            response = client.get('/v1/users/analytics/memory_summary', params={'memory_id': 'victim-mem'})

        assert response.status_code == 200
        assert response.json() == {'has_rating': False, 'rating': None}
        snapshot_mock.assert_not_called()

    @pytest.mark.parametrize('owner_snapshot', [None, {'deleted': True}])
    def test_missing_or_soft_deleted_conversation_returns_no_rating(self, monkeypatch, owner_snapshot):
        monkeypatch.setattr(
            users_router,
            'get_conversation_summary_rating_score',
            MagicMock(return_value={'uid': 'owner-uid', 'value': 1}),
        )
        snapshot_mock = MagicMock(return_value=owner_snapshot)
        monkeypatch.setattr(users_router.conversations_db, 'get_conversation_raw_snapshot', snapshot_mock)

        with _make_users_client(uid='owner-uid') as client:
            response = client.get('/v1/users/analytics/memory_summary', params={'memory_id': 'mem-1'})

        assert response.status_code == 200
        assert response.json() == {'has_rating': False, 'rating': None}
        snapshot_mock.assert_called_once_with('owner-uid', 'mem-1', field_paths=['deleted'])

    @pytest.mark.parametrize(('stored_value', 'expected_has_rating'), [(1, True), (0, True), (-1, False)])
    def test_active_owned_rating_returns_expected_payload(self, monkeypatch, stored_value, expected_has_rating):
        monkeypatch.setattr(
            users_router,
            'get_conversation_summary_rating_score',
            MagicMock(return_value={'uid': 'owner-uid', 'value': stored_value}),
        )
        monkeypatch.setattr(
            users_router.conversations_db,
            'get_conversation_raw_snapshot',
            MagicMock(return_value={'deleted': False}),
        )

        with _make_users_client(uid='owner-uid') as client:
            response = client.get('/v1/users/analytics/memory_summary', params={'memory_id': 'mem-1'})

        assert response.status_code == 200
        assert response.json() == {'has_rating': expected_has_rating, 'rating': stored_value}
