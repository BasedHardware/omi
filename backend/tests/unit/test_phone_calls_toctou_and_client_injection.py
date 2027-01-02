"""Unit tests for phone_calls client injection and idempotent deletion."""

from unittest.mock import MagicMock, patch

import database.phone_calls as phone_calls_db
import routers.phone_calls as phone_router


def test_delete_phone_number_idempotent_with_injected_client():
    mock_doc = MagicMock()
    mock_col = MagicMock()
    mock_col.document.return_value = mock_doc
    mock_user_doc = MagicMock()
    mock_user_doc.collection.return_value = mock_col
    mock_client = MagicMock()
    mock_client.collection.return_value.document.return_value = mock_user_doc

    phone_calls_db.delete_phone_number('uid_1', 'pn_123', client=mock_client)
    mock_doc.delete.assert_called_once()
    mock_doc.get.assert_not_called()

    # Repeated delete via firestore_client alias also calls delete() without extra get()
    phone_calls_db.delete_phone_number('uid_1', 'pn_123', firestore_client=mock_client)
    assert mock_doc.delete.call_count == 2
    mock_doc.get.assert_not_called()


@patch('routers.phone_calls.phone_calls_db')
@patch('routers.phone_calls.delete_caller_id', return_value=True)
@patch('routers.phone_calls.check_call_access')
def test_remove_phone_number_concurrent_delete_returns_success(mock_access, mock_delete_caller, mock_db):
    """If the record exists on lookup and vanishes before DB delete, the endpoint still succeeds."""
    mock_db.get_phone_number.return_value = {'id': 'pn1', 'phone_number': '+15551234567', 'twilio_sid': 'PN123'}
    mock_db.delete_phone_number.return_value = None

    res = phone_router.remove_phone_number('pn1', uid='uid_test')
    assert res == {'success': True}
    mock_delete_caller.assert_called_once_with('PN123')
    mock_db.delete_phone_number.assert_called_once_with('uid_test', 'pn1')


@patch('routers.phone_calls.phone_calls_db')
@patch('routers.phone_calls.delete_caller_id', return_value=True)
@patch('routers.phone_calls.check_call_access')
def test_remove_phone_number_already_absent_returns_404_without_deletes(mock_access, mock_delete_caller, mock_db):
    """HTTP DELETE keeps main's 404 contract when already absent; no Twilio or Firestore delete runs."""
    import pytest
    from fastapi import HTTPException

    mock_db.get_phone_number.return_value = None

    with pytest.raises(HTTPException) as exc:
        phone_router.remove_phone_number('pn1', uid='uid_test')
    assert exc.value.status_code == 404
    mock_access.assert_called_once_with('uid_test')
    mock_delete_caller.assert_not_called()
    mock_db.delete_phone_number.assert_not_called()


def test_delete_pending_verification_with_client():
    mock_doc = MagicMock()
    mock_col = MagicMock()
    mock_col.document.return_value = mock_doc
    mock_client = MagicMock()
    mock_client.collection.return_value = mock_col

    phone_calls_db.delete_pending_verification('+15551234567', firestore_client=mock_client)
    mock_doc.delete.assert_called_once()


def test_upsert_phone_number_with_firestore_client():
    mock_phone_doc = MagicMock()
    mock_phone_col = MagicMock()
    mock_phone_col.document.return_value = mock_phone_doc

    mock_user_doc = MagicMock()
    mock_user_doc.collection.return_value = mock_phone_col
    mock_user_doc.get.return_value.exists = True
    mock_user_doc.get.return_value.to_dict.return_value = {'data_protection_level': 'standard'}

    mock_client = MagicMock()
    mock_client.collection.return_value.document.return_value = mock_user_doc

    phone_data = {'id': 'pn_test', 'phone_number': '+15559876543'}
    phone_calls_db.upsert_phone_number('uid_test', phone_data, firestore_client=mock_client)
    mock_phone_doc.set.assert_called_once()


def test_get_primary_phone_number_forwards_injected_client():
    mock_client = MagicMock()
    mock_query = MagicMock()
    mock_query.stream.return_value = []
    mock_fallback_doc = MagicMock()
    mock_fallback_doc.to_dict.return_value = {'id': 'pn_1', 'phone_number': '+15550001111'}
    mock_col = MagicMock()
    mock_col.where.return_value.limit.return_value = mock_query
    mock_col.stream.return_value = [mock_fallback_doc]
    mock_client.collection.return_value.document.return_value.collection.return_value = mock_col

    original_db = phone_calls_db.db
    mock_global_db = MagicMock()
    phone_calls_db.db = mock_global_db
    try:
        res = phone_calls_db.get_primary_phone_number('uid_1', client=mock_client)
        assert res == {'id': 'pn_1', 'phone_number': '+15550001111'}
        mock_global_db.collection.assert_not_called()
    finally:
        phone_calls_db.db = original_db


def test_client_injection_bypasses_global_db():
    mock_client = MagicMock()
    mock_doc = MagicMock()
    mock_client.collection.return_value.document.return_value.collection.return_value.document.return_value = mock_doc

    original_db = phone_calls_db.db
    mock_global_db = MagicMock()
    phone_calls_db.db = mock_global_db
    try:
        phone_calls_db.delete_phone_number('uid_1', 'pn_123', client=mock_client)
        mock_doc.delete.assert_called_once()
        mock_global_db.collection.assert_not_called()
    finally:
        phone_calls_db.db = original_db
