"""Released Finish bodies can carry display text. Only stored speech is authoritative."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from google.cloud import firestore

from database import conversations_v3_manual_cuts as cuts_db
from models.conversation import ProcessConversationRequest


@pytest.mark.parametrize('tail', [None, 'malformed', {'v': 1, 'lines': [[['draft', 1, 2]]]}])
@pytest.mark.parametrize('window', [{}, {'live_conversation_id': 'window'}])
def test_legacy_display_words_do_not_become_processing_input(tail, window):
    request = ProcessConversationRequest.model_validate({**window, 'live_tail': tail})
    assert request.finish_only_body
    assert not request.empty_body
    assert request.model_dump(exclude_unset=True) == window


def test_other_fields_still_disqualify_finish_only():
    request = ProcessConversationRequest.model_validate({'live_tail': {}, 'extra': True})
    assert not request.finish_only_body


def test_expiry_removes_only_legacy_display_fields_and_preserves_end_instants(monkeypatch):
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=2)
    expired, fresh, ordinary, failed = Mock(), Mock(), Mock(), Mock()
    expired.to_dict.return_value = {'at': old, 'live_tail': 'encrypted', 'live_tail_words': 8}
    fresh.to_dict.return_value = {'at': now, 'live_tail': 'encrypted'}
    ordinary.to_dict.return_value = {'at': old}
    failed.to_dict.return_value = {'at': old, 'live_tail_words': 4}
    failed.reference.update.side_effect = RuntimeError('unavailable')
    cuts = Mock()
    cuts.where.return_value.order_by.return_value.limit.return_value.stream.return_value = [
        expired,
        failed,
        ordinary,
        fresh,
    ]
    monkeypatch.setattr(cuts_db, '_cuts', lambda client, uid: cuts)
    assert cuts_db.load('u', old, firestore_client=Mock()) == [old, old, old, now]
    patch = {'live_tail': firestore.DELETE_FIELD, 'live_tail_words': firestore.DELETE_FIELD}
    expired.reference.update.assert_called_once_with(patch)
    failed.reference.update.assert_called_once_with(patch)
    ordinary.reference.update.assert_not_called()
    fresh.reference.update.assert_not_called()

    cuts.where.return_value.limit.return_value.stream.return_value = [fresh]
    cuts_db.clear_tail('u', now, firestore_client=Mock())
    fresh.reference.update.assert_called_once_with(patch)
