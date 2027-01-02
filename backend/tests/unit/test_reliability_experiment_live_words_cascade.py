"""Released Finish bodies can carry display text. Only stored speech is authoritative."""

import json
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from google.cloud import firestore

from database import conversations_v3_manual_cuts as cuts_db
from models.conversation import ProcessConversationRequest
from utils.conversations.v3 import end_record, planner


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


def test_legacy_drafts_without_summary_markers_use_actual_coverage_per_retry(monkeypatch):
    now = datetime.now(timezone.utc)
    covered, gap, ordinary = Mock(), Mock(), Mock()
    word = now.timestamp() - 8
    covered.to_dict.return_value = {'at': now, 'live_tail': 'first', 'live_tail_words': 1}
    gap.to_dict.return_value = {'at': now, 'live_tail': 'second', 'live_tail_words': 1}
    ordinary.to_dict.return_value = {'at': now}
    cuts = Mock()
    cuts.where.return_value.limit.return_value.stream.return_value = [covered, gap, ordinary]
    monkeypatch.setattr(cuts_db, '_cuts', lambda client, uid: cuts)
    monkeypatch.setattr(cuts_db, 'get_firestore_client', Mock())
    times = {'first': word, 'second': word + 6}
    monkeypatch.setattr(
        cuts_db.encryption, 'decrypt', lambda key, uid: json.dumps([[['word', times[key], times[key] + 1]]])
    )
    prior = {'id': 'c', planner.CUT_FIELD: now, 'started_at': datetime.fromtimestamp(word, timezone.utc)}
    row = {**prior, 'transcript_segments': [{'start': 0, 'end': 1, 'text': 'stored'}]}
    end_record.cleanup_drafts('u', {'c': prior}, [row])
    patch = {'live_tail': firestore.DELETE_FIELD, 'live_tail_words': firestore.DELETE_FIELD}
    covered.reference.update.assert_called_once_with(patch)
    gap.reference.update.assert_not_called()
    ordinary.reference.update.assert_not_called()
    # Deletion does not require an expected-word timestamp or further speech.
    end_record.cleanup_drafts('u', {'c': {**prior, 'deleted': True}}, [])
    gap.reference.update.assert_called_once_with(patch)
    ordinary.reference.update.assert_not_called()
