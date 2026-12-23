"""Ratings kept after account deletion carry no account, id or target (SCA-8483)."""

import logging
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

import database.feedback as feedback_db
from routers import feedback_admin
from scripts import nps as nps_script

DAY = datetime(2026, 9, 1, tzinfo=timezone.utc)

# Exactly the `keep` fields of `feedback_events` and `analytics` in the storage retention registry.
UNLINKED_EVENT = {
    'surface': 'chat_text',
    'target_kind': 'chat_message',
    'feedback_kind': 'summary_helpfulness',
    'value': -1,
    'created_at': DAY,
    'model_name': 'model-a',
    'model_version': '1',
    'prompt_name': 'prompt-a',
    'prompt_commit': 'abc123',
}
UNLINKED_RATING = {'type': 'chat_message', 'value': -1, 'created_at': DAY, 'notification_kind': 'focus'}


def _snapshot(data):
    snapshot = MagicMock(exists=True, id='random-id')
    snapshot.to_dict.return_value = dict(data)
    return snapshot


@pytest.mark.parametrize('optional_kept', [True, False])
def test_unlinked_event_is_counted_without_a_malformed_warning(caplog, optional_kept):
    row = UNLINKED_EVENT if optional_kept else {k: UNLINKED_EVENT[k] for k in ('surface', 'target_kind', 'value')}
    row = {**row, 'created_at': DAY}
    client = MagicMock()
    query = MagicMock()
    query.order_by.return_value.limit.return_value.stream.return_value = [_snapshot(row)]
    with patch.object(feedback_db, 'get_firestore_client', return_value=client), patch.object(
        feedback_db.NEGATIVE_FEEDBACK_EVENTS_QUERY.__class__, 'build', return_value=query
    ), caplog.at_level(logging.WARNING):
        events = feedback_db.list_negative_events(DAY, DAY)

    assert [(event.value, event.uid, event.target_id) for event in events] == [(-1, None, None)]
    assert 'Malformed' not in caplog.text


def test_admin_context_answers_not_found_for_an_unlinked_event(caplog):
    client = MagicMock()
    client.collection.return_value.document.return_value.get.return_value = _snapshot(UNLINKED_EVENT)
    with patch.object(feedback_db, 'get_firestore_client', return_value=client), patch.object(
        feedback_admin, 'hydrate_context'
    ) as hydrate, caplog.at_level(logging.WARNING):
        with pytest.raises(HTTPException) as error:
            feedback_admin.get_feedback_event_context('random-id', report_date=None, admin_id='admin')

    assert error.value.status_code == 404
    hydrate.assert_not_called()
    assert 'Malformed' not in caplog.text


def test_nps_counts_unlinked_ratings(capsys):
    with patch.object(nps_script, 'get_all_ratings', return_value=[UNLINKED_RATING, {**UNLINKED_RATING, 'value': 1}]):
        nps_script.calculate_nps()

    assert 'Shown: 2, Good: 1, Bad: 1' in capsys.readouterr().out
