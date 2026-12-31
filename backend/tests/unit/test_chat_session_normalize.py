"""Legacy Firestore chat session normalization (issue #9099)."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

from database import chat as chat_db
from database.chat import _normalize_chat_session, get_chat_session_by_id


def test_normalize_none_passthrough():
    assert _normalize_chat_session(None, 'uid-1') is None


def test_normalize_fills_missing_required_fields():
    # A doc as returned by the list query: only id + updated_at + plugin_id are
    # guaranteed present; title/created_at/message_count/starred are missing.
    now = datetime.now(timezone.utc)
    raw = {'id': 'sess-1', 'updated_at': now, 'plugin_id': None}

    normalized = _normalize_chat_session(raw, 'uid-1')

    assert normalized['title'] == 'New Chat'
    assert normalized['message_count'] == 0
    assert normalized['starred'] is False
    assert normalized['created_at'] == now  # falls back to updated_at


def test_normalize_fills_missing_timestamps_with_utc_now():
    raw = {'id': 'sess-legacy', 'plugin_id': None}

    normalized = _normalize_chat_session(raw, 'uid-1')

    assert normalized['created_at'] is not None
    assert normalized['updated_at'] is not None
    assert normalized['created_at'] == normalized['updated_at']


def test_get_chat_session_by_id_injects_document_id(monkeypatch):
    session_id = 'doc-key-123'
    now = datetime.now(timezone.utc)
    session_data = {'updated_at': now, 'plugin_id': None}

    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = session_data

    mock_session_ref = MagicMock()
    mock_session_ref.get.return_value = mock_doc

    mock_sessions_col = MagicMock()
    mock_sessions_col.document.return_value = mock_session_ref

    mock_user_ref = MagicMock()
    mock_user_ref.collection.return_value = mock_sessions_col

    mock_users_col = MagicMock()
    mock_users_col.document.return_value = mock_user_ref

    monkeypatch.setattr(chat_db, 'db', MagicMock(collection=MagicMock(return_value=mock_users_col)))

    result = get_chat_session_by_id('uid-1', session_id)

    assert result['id'] == session_id


def test_normalize_preserves_existing_values():
    now = datetime.now(timezone.utc)
    raw = {
        'id': 'sess-2',
        'title': 'My chat',
        'preview': 'hello',
        'created_at': now,
        'updated_at': now,
        'message_count': 7,
        'starred': True,
    }

    normalized = _normalize_chat_session(raw, 'uid-1')

    assert normalized['title'] == 'My chat'
    assert normalized['message_count'] == 7
    assert normalized['starred'] is True
